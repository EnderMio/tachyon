#include "worker/startup_recovery.hpp"

#include <cerrno>
#include <cstdlib>
#include <iostream>

#include "core/allocator.hpp"
#include "core/config.hpp"
#include "core/layout.hpp"
#include "core/local_wal.hpp"
#include "core/shm_manager.hpp"
#include "worker/local_durable_stage.hpp"
#include "worker/manifest_publication_runtime.hpp"
#include "worker/page_cache_state.hpp"
#include "worker/remote_closeout.hpp"
#include "worker/shared_memory_owner.hpp"

namespace {

bool file_has_unfinished_object_store_completion(FileMeta* meta) {
    if (!meta || !meta->is_valid) {
        return false;
    }
    const auto checkpoint = capture_foreground_visible_generation_checkpoint(meta);
    return checkpoint.generation != 0 &&
           !has_remote_object_store_completion_reached_checkpoint(meta, checkpoint);
}

bool enqueue_startup_remote_closeout_if_needed(SharedMemoryManager& shm,
                                               const SuperBlock* sb,
                                               BackgroundTaskPool* remote_closeout_pool,
                                               FileMeta* meta,
                                               const char* reason_tag,
                                               std::string* error) {
    if (error) {
        error->clear();
    }
    if (!file_has_unfinished_object_store_completion(meta)) {
        return true;
    }
    if (!remote_closeout_pool) {
        if (error) {
            *error = "remote closeout pool unavailable";
        }
        return false;
    }

    uint32_t meta_offset = TachyonConfig::NULL_OFFSET;
    if (!resolve_meta_offset(shm, sb, meta, &meta_offset)) {
        if (error) {
            *error = "failed to resolve meta offset";
        }
        return false;
    }

    const auto checkpoint = capture_foreground_visible_generation_checkpoint(meta);
    if (!enqueue_remote_closeout_best_effort(
            *remote_closeout_pool,
            meta_offset,
            meta,
            reason_tag) &&
        !has_remote_object_store_completion_reached_checkpoint(meta, checkpoint)) {
        if (error) {
            *error = "failed to queue unfinished object-store completion";
        }
        return false;
    }

    std::cout << "[Worker] Crash recovery requeued unfinished object-store completion"
              << " file=" << meta->filename
              << " meta_offset=" << meta_offset
              << " target_generation=" << checkpoint.generation
              << " remote_committed_generation="
              << meta->remote_committed_generation.load(std::memory_order_acquire)
              << std::endl;
    return true;
}

}  // namespace

bool validate_recovered_manifest_wal_refs_against_shared_memory(
    SharedMemoryManager& shm,
    const SuperBlock* sb,
    const tachyon::worker::manifest_journal::ManifestJournalRecoveryState& recovery_state,
    const std::filesystem::path& wal_path,
    std::string* error) {
    if (error) {
        error->clear();
    }
    if (!sb) {
        if (error) {
            *error = "shared memory superblock unavailable";
        }
        return false;
    }

    return tachyon::worker::manifest_journal::validate_manifest_recovery_wal_references(
        recovery_state,
        wal_path,
        [&shm, sb](uint32_t meta_offset, uint32_t* out_file_id, std::string* resolver_error) {
            if (!out_file_id) {
                if (resolver_error) {
                    *resolver_error = "file id output is null";
                }
                return false;
            }
            FileMeta* meta = meta_from_offset(shm, sb, meta_offset);
            if (!meta || !meta->is_valid) {
                if (resolver_error) {
                    *resolver_error = "manifest meta offset does not resolve to a valid file";
                }
                return false;
            }
            *out_file_id = meta->id;
            if (resolver_error) {
                resolver_error->clear();
            }
            return true;
        },
        error);
}

StartupDirtyOrphanRecoveryStats recover_dirty_orphan_files_on_startup(
    SharedMemoryManager& shm,
    const SuperBlock* sb,
    PageAllocator& allocator,
    BackgroundTaskPool* remote_closeout_pool) {
    StartupDirtyOrphanRecoveryStats stats;
    if (!sb) {
        return stats;
    }

    auto* metas = reinterpret_cast<FileMeta*>(static_cast<char*>(shm.get_base()) + sb->meta_area_offset);
    tachyon::core::local_wal::ApplyResult wal_apply_result{};
    std::string wal_error;
    if (!tachyon::core::local_wal::load_and_replay_to_shared_memory(
            TachyonConfig::Get().local_wal_path,
            shm,
            sb,
            metas,
            allocator,
            &wal_apply_result,
            &wal_error)) {
        stats.failed_files++;
        std::cerr << "[Worker] Crash recovery local WAL replay failed"
                  << " path=" << TachyonConfig::Get().local_wal_path
                  << " detail=" << wal_error << std::endl;
        return stats;
    }
    if (wal_apply_result.transaction_count > 0) {
        std::cout << "[Worker] Crash recovery replayed committed local WAL"
                  << " path=" << TachyonConfig::Get().local_wal_path
                  << " tx_count=" << wal_apply_result.transaction_count
                  << " ignored_torn_tail=" << (wal_apply_result.ignored_torn_tail ? 1 : 0)
                  << std::endl;
    }

    for (uint32_t i = 0; i < sb->max_files; ++i) {
        FileMeta* meta = &metas[i];
        if (!meta->is_valid || meta->file_size == 0 ||
            meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
            continue;
        }
        if (!file_has_non_local_durable_pages(shm, sb, meta)) {
            continue;
        }

        stats.dirty_orphan_files++;
        std::cout << "[Worker] Crash recovery staging non-local-durable orphan file: "
                  << meta->filename << std::endl;

        uint32_t meta_offset = TachyonConfig::NULL_OFFSET;
        if (!resolve_meta_offset(shm, sb, meta, &meta_offset)) {
            stats.failed_files++;
            std::cerr << "[Worker] Crash recovery failed to resolve meta offset for non-local-durable orphan file: "
                      << meta->filename << std::endl;
            continue;
        }

        tachyon::worker::LocalDurableStageResult stage_result{};
        std::string stage_error;
        if (!tachyon::worker::stage_file_pages_locally_durable(
                shm,
                sb,
                meta,
                meta_offset,
                &stage_result,
                &stage_error)) {
            stats.failed_files++;
            std::cerr << "[Worker] Crash recovery failed for non-local-durable orphan file: "
                      << meta->filename
                      << " detail=" << stage_error
                      << std::endl;
            continue;
        }

        if (file_has_non_local_durable_pages(shm, sb, meta)) {
            stats.failed_files++;
            std::cerr << "[Worker] Crash recovery local durable stage completed but file still has"
                      << " non-local-durable pages: "
                      << meta->filename << std::endl;
            continue;
        }

        stats.recovered_files++;
        if (try_reclaim_clean_file_cache(shm, sb, allocator, meta)) {
            stats.reclaimed_files++;
        }
    }

    for (uint32_t i = 0; i < sb->max_files; ++i) {
        FileMeta* meta = &metas[i];
        if (!meta->is_valid) {
            continue;
        }

        std::string enqueue_error;
        if (!enqueue_startup_remote_closeout_if_needed(
                shm,
                sb,
                remote_closeout_pool,
                meta,
                "STARTUP_REMOTE_CLOSEOUT",
                &enqueue_error)) {
            stats.failed_files++;
            std::cerr << "[Worker] Crash recovery could not queue background object-store completion"
                      << " file=" << meta->filename
                      << " detail=" << enqueue_error
                      << " local_visible_generation="
                      << meta->local_visible_generation.load(std::memory_order_acquire)
                      << " remote_committed_generation="
                      << meta->remote_committed_generation.load(std::memory_order_acquire)
                      << std::endl;
        }
    }

    for (uint32_t i = 0; i < sb->max_files; ++i) {
        FileMeta* meta = &metas[i];
        if (!meta->is_valid || meta->file_size == 0 ||
            meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
            continue;
        }
        if (file_has_non_local_durable_pages(shm, sb, meta)) {
            stats.residual_dirty_orphan_files++;
        }
    }

    return stats;
}

StartupCleanCacheRecoveryStats recover_clean_file_cache_on_startup(
    SharedMemoryManager& shm,
    const SuperBlock* sb,
    PageAllocator& allocator) {
    StartupCleanCacheRecoveryStats stats;
    if (!sb) {
        return stats;
    }

    auto* metas = reinterpret_cast<FileMeta*>(static_cast<char*>(shm.get_base()) + sb->meta_area_offset);
    for (uint32_t i = 0; i < sb->max_files; ++i) {
        FileMeta* meta = &metas[i];
        if (!meta->is_valid || meta->file_size == 0 ||
            meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
            continue;
        }
        if (file_has_non_local_durable_pages(shm, sb, meta)) {
            continue;
        }
        if (file_has_remote_commit_debt_pages(shm, sb, meta)) {
            continue;
        }

        const uint32_t resident_pages = count_file_resident_pages(shm, sb, meta);
        if (resident_pages == 0) {
            continue;
        }

        const uint32_t pinned_pages = count_file_pinned_pages(shm, sb, meta);
        if (pinned_pages != 0) {
            stats.blocked_clean_pinned_files++;
            stats.blocked_clean_pinned_pages += pinned_pages;
            stats.blocked_clean_pinned_resident_pages += resident_pages;
            std::cerr << "[Worker] Crash recovery detected local-durable cache residue blocked by pins"
                      << " file=" << meta->filename
                      << " resident_pages=" << resident_pages
                      << " pinned_pages=" << pinned_pages
                      << std::endl;
            continue;
        }

        stats.reclaimable_clean_files++;
        if (try_reclaim_clean_file_cache(shm, sb, allocator, meta)) {
            stats.reclaimed_files++;
            stats.reclaimed_pages += resident_pages;
        }
    }

    return stats;
}

StartupReadMissRecoveryStats recover_stale_read_miss_pages_on_startup(
    SharedMemoryManager& shm,
    const SuperBlock* sb,
    const StartupReadMissRecoveryFn& recover_page) {
    StartupReadMissRecoveryStats stats;
    if (!sb || !recover_page) {
        return stats;
    }

    auto* metas = reinterpret_cast<FileMeta*>(static_cast<char*>(shm.get_base()) + sb->meta_area_offset);
    for (uint32_t i = 0; i < sb->max_files; ++i) {
        FileMeta* meta = &metas[i];
        if (!meta->is_valid || meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
            continue;
        }
        stats.scanned_files++;

        const uint32_t meta_offset = static_cast<uint32_t>(shm.get_offset(meta));
        uint32_t current = meta->first_page_offset;
        size_t hop_count = 0;
        while (current != TachyonConfig::NULL_OFFSET) {
            if (++hop_count > sb->total_pages + 1) {
                std::cerr << "[Worker] CRITICAL: Page chain loop detected during stale read-miss recovery."
                          << std::endl;
#ifndef NDEBUG
                std::abort();
#endif
                stats.failed_pages++;
                break;
            }
            if (!is_valid_page_offset(sb, current)) {
                std::cerr << "[Worker] CRITICAL: Invalid page offset during stale read-miss recovery: "
                          << current << std::endl;
#ifndef NDEBUG
                std::abort();
#endif
                stats.failed_pages++;
                break;
            }

            Page* page = reinterpret_cast<Page*>(shm.get_ptr(current));
            const uint32_t next = page->next_offset;
            if (page->state.load(std::memory_order_acquire) == PageState::FETCHING) {
                stats.fetching_pages++;
                const bool recovered = recover_page(current, meta_offset, page) &&
                    page->state.load(std::memory_order_acquire) == PageState::READY;
                if (recovered) {
                    stats.recovered_pages++;
                } else {
                    PageState expected = PageState::FETCHING;
                    if (page->state.compare_exchange_strong(
                            expected,
                            PageState::ALLOCATED,
                            std::memory_order_acq_rel,
                            std::memory_order_acquire)) {
                        page->data_len = 0;
                    }
                    stats.failed_pages++;
                }
            }
            current = next;
        }
    }

    return stats;
}
