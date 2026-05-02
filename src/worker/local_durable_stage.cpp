#include "worker/local_durable_stage.hpp"

#include <algorithm>
#include <cerrno>
#include <cstring>
#include <iostream>
#include <limits>
#include <utility>
#include <vector>

#include "core/config.hpp"
#include "core/layout.hpp"
#include "core/local_wal.hpp"
#include "core/per_file_lock_tuning.hpp"
#include "core/per_file_rwlock.hpp"
#include "core/shm_manager.hpp"
#include "worker/immutable_extent_catalog.hpp"
#include "worker/manifest_publication_runtime.hpp"
#include "worker/page_cache_state.hpp"
#include "worker/remote_closeout.hpp"
#include "worker/runtime_mechanism_snapshot.hpp"
#include "worker/runtime_mechanism_telemetry.hpp"
#include "worker/shared_memory_owner.hpp"
#include "worker/wal_reference_registry.hpp"

namespace tachyon::worker {
namespace {

bool checked_range_end(uint64_t start, uint64_t length, uint64_t* out_end) {
    if (!out_end || start > UINT64_MAX - length) {
        return false;
    }
    *out_end = start + length;
    return true;
}

const char* configured_wal_retention_mode() {
    const char* mode = std::getenv("TACHYON_LOCAL_WAL_RETENTION_MODE");
    return mode ? mode : "";
}

void emit_local_durable_runtime_mechanism(SharedMemoryManager& shm,
                                          const SuperBlock* sb,
                                          FileMeta* meta,
                                          uint32_t meta_offset,
                                          const char* reason_tag,
                                          const LocalDurableStageResult& result) {
    RuntimeMechanismDurableSnapshot durable{};
    durable.local_durable_bytes = result.staged_bytes;
    durable.local_durable_extent_count = result.staged_extent_count;
    if (meta) {
        durable.manifest_visible_generation =
            meta->local_visible_generation.load(std::memory_order_acquire);
    }

    tachyon::core::local_wal::SegmentStats wal_stats{};
    std::string wal_stats_error;
    if (tachyon::core::local_wal::read_segment_stats(
            TachyonConfig::Get().local_wal_path,
            &wal_stats,
            &wal_stats_error)) {
        durable.wal_segment_count = wal_stats.segment_count;
        durable.wal_logical_bytes = wal_stats.logical_bytes;
        durable.wal_allocated_bytes = wal_stats.allocated_bytes;
        durable.wal_active_segment_base_offset = wal_stats.active_segment_base_offset;
    } else if (!wal_stats_error.empty()) {
        std::cerr << "[Worker] Local durable WAL stats failed"
                  << " reason=" << (reason_tag ? reason_tag : "UNKNOWN")
                  << " path=" << TachyonConfig::Get().local_wal_path
                  << " detail=" << wal_stats_error
                  << std::endl;
    }

    std::vector<tachyon::core::local_wal::DurableRangeRef> pending_refs;
    global_wal_reference_registry().snapshot_pending_refs(&pending_refs);
    durable.wal_pending_ref_count = pending_refs.size();
    durable.wal_retention_mode = configured_wal_retention_mode();

    const RuntimeMechanismSnapshot mechanism =
        capture_runtime_mechanism_snapshot(shm, sb, meta, nullptr, nullptr);
    emit_runtime_mechanism_v1(std::cout,
                              reason_tag,
                              "published",
                              "local_durable",
                              meta_offset,
                              mechanism,
                              durable);
}

bool snapshot_non_local_durable_spans(SharedMemoryManager& shm,
                                      const SuperBlock* sb,
                                      FileMeta* meta,
                                      PreparedFileLocalDurableSnapshot* out_snapshot,
                                      std::string* error) {
    if (!sb || !meta || !out_snapshot) {
        if (error) {
            *error = "invalid arguments for local durable page snapshot";
        }
        return false;
    }

    out_snapshot->spans.clear();
    out_snapshot->dirty_pages.clear();
    out_snapshot->visible_file_size = meta->file_size;
    const uint64_t visible_file_size = out_snapshot->visible_file_size;
    if (meta->first_page_offset == TachyonConfig::NULL_OFFSET || visible_file_size == 0) {
        return true;
    }

    const uint64_t page_size = static_cast<uint64_t>(TachyonConfig::Get().page_size);
    uint32_t current = meta->first_page_offset;
    size_t hop_count = 0;
    while (current != TachyonConfig::NULL_OFFSET) {
        if (++hop_count > static_cast<size_t>(sb->total_pages) + 1) {
            if (error) {
                *error = "page chain loop detected while snapshotting local durable spans";
            }
            return false;
        }
        if (!is_valid_page_offset(sb, current)) {
            if (error) {
                *error = "invalid page offset while snapshotting local durable spans";
            }
            return false;
        }

        Page* page = reinterpret_cast<Page*>(shm.get_ptr(current));
        current = page->next_offset;

        if (page->state.load(std::memory_order_acquire) != PageState::READY) {
            continue;
        }
        if (!page_has_non_local_durable_writes(page)) {
            continue;
        }
        if (page->file_offset >= visible_file_size) {
            continue;
        }

        const uint32_t data_len = page->data_len;
        const uint64_t page_visible_end =
            std::min<uint64_t>(visible_file_size, page->file_offset + page_size);
        if (page_visible_end <= page->file_offset) {
            continue;
        }

        std::vector<std::pair<uint32_t, uint32_t>> dirty_ranges;
        const uint32_t chunk_count = tachyon_local_durable_dirty_chunk_count(page_size);
        uint64_t dirty_chunk_words[TACHYON_LOCAL_DURABLE_DIRTY_CHUNK_WORDS]{};
        bool has_dirty_chunks = false;
        for (uint32_t word = 0; word < TACHYON_LOCAL_DURABLE_DIRTY_CHUNK_WORDS; ++word) {
            dirty_chunk_words[word] =
                page->local_durable_dirty_chunks[word].load(std::memory_order_acquire);
            has_dirty_chunks = has_dirty_chunks || dirty_chunk_words[word] != 0;
        }
        if (has_dirty_chunks && chunk_count != 0) {
            uint32_t chunk = 0;
            while (chunk < chunk_count) {
                const uint32_t word = chunk / 64;
                const uint32_t bit = chunk % 64;
                if ((dirty_chunk_words[word] & (1ULL << bit)) == 0) {
                    ++chunk;
                    continue;
                }
                const uint32_t range_start =
                    chunk * TACHYON_LOCAL_DURABLE_DIRTY_CHUNK_BYTES;
                uint32_t end_chunk = chunk + 1;
                while (end_chunk < chunk_count) {
                    const uint32_t end_word = end_chunk / 64;
                    const uint32_t end_bit = end_chunk % 64;
                    if ((dirty_chunk_words[end_word] & (1ULL << end_bit)) == 0) {
                        break;
                    }
                    ++end_chunk;
                }
                const uint32_t range_end = std::min<uint32_t>(
                    data_len,
                    end_chunk * TACHYON_LOCAL_DURABLE_DIRTY_CHUNK_BYTES);
                if (range_start < range_end) {
                    dirty_ranges.emplace_back(range_start, range_end);
                }
                chunk = end_chunk;
            }
        } else {
            uint32_t dirty_start =
                page->local_durable_dirty_start.load(std::memory_order_acquire);
            uint32_t dirty_end =
                page->local_durable_dirty_end.load(std::memory_order_acquire);
            if (dirty_start >= dirty_end) {
                dirty_start = 0;
                dirty_end = data_len;
            }
            dirty_end = std::min<uint32_t>(dirty_end, data_len);
            if (dirty_start < dirty_end) {
                dirty_ranges.emplace_back(dirty_start, dirty_end);
            }
        }

        if (dirty_ranges.empty()) {
            continue;
        }

        const char* page_data = static_cast<const char*>(shm.get_ptr(page->data_offset));
        const uint32_t page_offset = static_cast<uint32_t>(shm.get_offset(page));
        const uint32_t write_epoch = page->write_epoch.load(std::memory_order_acquire);
        bool staged_page_bytes = false;
        for (const auto& dirty_range : dirty_ranges) {
            const uint32_t dirty_start = dirty_range.first;
            const uint32_t dirty_end = dirty_range.second;
            const uint64_t dirty_file_offset = page->file_offset + dirty_start;
            if (dirty_file_offset >= page_visible_end) {
                continue;
            }
            const uint64_t visible_len64 =
                std::min<uint64_t>(dirty_end - dirty_start, page_visible_end - dirty_file_offset);
            if (visible_len64 == 0) {
                continue;
            }
            if (visible_len64 > std::numeric_limits<uint32_t>::max()) {
                if (error) {
                    *error = "local durable page span length overflow";
                }
                return false;
            }

            PreparedFileLocalDurableSpan span{};
            span.page_offset = page_offset;
            span.file_offset = dirty_file_offset;
            span.write_epoch = write_epoch;
            span.data.assign(page_data + dirty_start,
                             page_data + dirty_start + static_cast<size_t>(visible_len64));
            out_snapshot->spans.push_back(std::move(span));
            staged_page_bytes = true;
        }
        if (!staged_page_bytes) {
            continue;
        }
        out_snapshot->dirty_pages.push_back(DirtyPageCommitInfo{
            .page_offset = page_offset,
            .write_epoch = write_epoch,
        });
    }

    std::sort(
        out_snapshot->spans.begin(),
        out_snapshot->spans.end(),
        [](const PreparedFileLocalDurableSpan& lhs, const PreparedFileLocalDurableSpan& rhs) {
            return lhs.file_offset < rhs.file_offset;
        });
    return true;
}

bool snapshot_local_durable_resident_spans(SharedMemoryManager& shm,
                                           const SuperBlock* sb,
                                           FileMeta* meta,
                                           uint32_t meta_offset,
                                           PreparedFileLocalDurableSnapshot* out_snapshot,
                                           std::string* error) {
    if (!sb || !meta || !out_snapshot) {
        if (error) {
            *error = "invalid arguments for local durable resident snapshot";
        }
        return false;
    }

    out_snapshot->spans.clear();
    out_snapshot->dirty_pages.clear();
    out_snapshot->meta_offset = meta_offset;
    out_snapshot->visible_file_size = meta->file_size;
    std::string wal_ref_error;
    const bool loaded_wal_refs = global_wal_reference_registry().reload_from_wal(
        TachyonConfig::Get().local_wal_path,
        &wal_ref_error);
    const uint64_t visible_file_size = out_snapshot->visible_file_size;
    if (meta->first_page_offset == TachyonConfig::NULL_OFFSET || visible_file_size == 0) {
        return true;
    }

    const uint64_t page_size = static_cast<uint64_t>(TachyonConfig::Get().page_size);
    uint32_t current = meta->first_page_offset;
    size_t hop_count = 0;
    while (current != TachyonConfig::NULL_OFFSET) {
        if (++hop_count > static_cast<size_t>(sb->total_pages) + 1) {
            if (error) {
                *error = "page chain loop detected while snapshotting local durable resident spans";
            }
            return false;
        }
        if (!is_valid_page_offset(sb, current)) {
            if (error) {
                *error = "invalid page offset while snapshotting local durable resident spans";
            }
            return false;
        }

        Page* page = reinterpret_cast<Page*>(shm.get_ptr(current));
        current = page->next_offset;

        if (page->state.load(std::memory_order_acquire) != PageState::READY) {
            continue;
        }
        if (page_has_non_local_durable_writes(page)) {
            continue;
        }
        if (page->file_offset >= visible_file_size) {
            continue;
        }

        const uint64_t page_visible_end =
            std::min<uint64_t>(visible_file_size, page->file_offset + page_size);
        if (page_visible_end <= page->file_offset) {
            continue;
        }
        const uint64_t visible_len64 = page_visible_end - page->file_offset;
        if (visible_len64 == 0) {
            continue;
        }
        if (visible_len64 > std::numeric_limits<uint32_t>::max()) {
            if (error) {
                *error = "local durable resident span length overflow";
            }
            return false;
        }
        const uint32_t visible_len = static_cast<uint32_t>(visible_len64);
        if (page->data_len < visible_len) {
            if (error) {
                *error = "local durable resident page does not cover the visible file range";
            }
            return false;
        }

        const char* page_data = static_cast<const char*>(shm.get_ptr(page->data_offset));
        PreparedFileLocalDurableSpan span{};
        span.page_offset = static_cast<uint32_t>(shm.get_offset(page));
        span.file_offset = page->file_offset;
        span.write_epoch = page->write_epoch.load(std::memory_order_acquire);
        span.data.assign(page_data, page_data + visible_len);
        if (loaded_wal_refs) {
            tachyon::core::local_wal::DurableRangeRef ref{};
            if (global_wal_reference_registry().lookup(
                    meta->id,
                    span.file_offset,
                    static_cast<uint64_t>(visible_len),
                    span.write_epoch,
                    &ref)) {
                span.has_wal_ref = true;
                span.wal_ref = ref;
            }
        }
        out_snapshot->spans.push_back(std::move(span));
    }

    std::sort(
        out_snapshot->spans.begin(),
        out_snapshot->spans.end(),
        [](const PreparedFileLocalDurableSpan& lhs, const PreparedFileLocalDurableSpan& rhs) {
            return lhs.file_offset < rhs.file_offset;
        });
    return true;
}

}  // namespace

bool prepare_file_local_durable_stage_snapshot(SharedMemoryManager& shm,
                                               const SuperBlock* sb,
                                               FileMeta* meta,
                                               uint32_t meta_offset,
                                               PreparedFileLocalDurableSnapshot* out_snapshot,
                                               std::string* error) {
    if (out_snapshot) {
        *out_snapshot = PreparedFileLocalDurableSnapshot{};
    }
    if (!sb || !meta || !out_snapshot) {
        if (error) {
            *error = "invalid arguments for file local durable stage";
        }
        return false;
    }
    if (!is_valid_meta_offset(sb, meta_offset)) {
        errno = EINVAL;
        if (error) {
            *error = "invalid meta offset for file local durable stage";
        }
        return false;
    }

    if (!verify_per_file_lock_order("LOCAL_DURABLE_STAGE", meta_offset)) {
        if (error) {
            *error = "local durable stage lock order violation";
        }
        return false;
    }
    PerFileRWLockTable lock_table(shm.get_base());
    PerFileWriteGuard write_guard;
    const auto& lock_timing = PerFileLockTuning::WorkerRuntime();
    if (!lock_table.try_acquire_write(meta_offset,
                                      worker_lock_owner_session_id(sb),
                                      lock_timing.timeout_ns,
                                      lock_timing.lease_ns,
                                      &write_guard)) {
        errno = ETIMEDOUT;
        if (error) {
            *error = "timed out acquiring per-file write lock for local durable stage";
        }
        return false;
    }

    PreparedFileLocalDurableSnapshot snapshot{};
    snapshot.meta_offset = meta_offset;
    if (!snapshot_non_local_durable_spans(shm, sb, meta, &snapshot, error)) {
        return false;
    }
    *out_snapshot = std::move(snapshot);
    if (error) {
        error->clear();
    }
    return true;
}

bool stage_prepared_file_local_durable_extents(ImmutableExtentCatalog& catalog,
                                               const PreparedFileLocalDurableSnapshot& snapshot,
                                               LocalDurableStageResult* out_result,
                                               std::string* error) {
    if (out_result) {
        *out_result = LocalDurableStageResult{};
    }
    LocalDurableStageResult result{};
    std::vector<ImmutableExtentStageRequest> requests;
    std::vector<ImmutableExtentAliasRequest> wal_alias_requests;
    requests.reserve(snapshot.spans.size());
    wal_alias_requests.reserve(snapshot.spans.size());
    for (const PreparedFileLocalDurableSpan& span : snapshot.spans) {
        if (span.data.empty()) {
            if (error) {
                *error = "local durable span length is zero";
            }
            return false;
        }
        uint64_t range_end = 0;
        if (!checked_range_end(span.file_offset, span.data.size(), &range_end)) {
            if (error) {
                *error = "local durable span range overflow";
            }
            return false;
        }
        (void)range_end;
        if (span.has_wal_ref) {
            wal_alias_requests.push_back(ImmutableExtentAliasRequest{
                .logical_offset = span.file_offset,
                .logical_length = static_cast<uint64_t>(span.data.size()),
                .storage_offset = span.file_offset,
                .storage_length = static_cast<uint64_t>(span.data.size()),
                .durable_payload_offset = span.wal_ref.wal_record_offset + span.wal_ref.wal_payload_offset,
                .durable_payload_length = span.wal_ref.wal_payload_length,
                .source = ManifestExtentSource::WAL,
                .source_offset = span.wal_ref.wal_record_offset + span.wal_ref.wal_payload_offset,
                .source_length = span.wal_ref.wal_payload_length,
                .wal_tx_id = span.wal_ref.tx_id,
                .wal_record_offset = span.wal_ref.wal_record_offset,
                .wal_payload_offset = span.wal_ref.wal_payload_offset,
                .wal_payload_length = span.wal_ref.wal_payload_length,
                .write_epoch = span.wal_ref.write_epoch,
                .payload_offset = 0,
                .payload = nullptr,
            });
        } else {
            requests.push_back(ImmutableExtentStageRequest{
                .logical_offset = span.file_offset,
                .storage_offset = span.file_offset,
                .bytes = span.data.data(),
                .length = span.data.size(),
                .write_epoch = span.write_epoch,
            });
        }
        result.staged_extent_count++;
        result.staged_bytes += span.data.size();
    }
    std::vector<uint64_t> extent_ids;
    if (!catalog.stage_extents_deferred_journal(snapshot.meta_offset, requests, &extent_ids, error)) {
        return false;
    }
    std::vector<ImmutableExtentView> wal_aliases;
    if (!catalog.create_extent_aliases(
            snapshot.meta_offset,
            wal_alias_requests,
            &wal_aliases,
            error)) {
        return false;
    }
    if (extent_ids.size() + wal_aliases.size() != snapshot.spans.size()) {
        if (error) {
            *error = "local durable batch staged extent count mismatch";
        }
        return false;
    }
    if (out_result) {
        *out_result = result;
    }
    if (error) {
        error->clear();
    }
    return true;
}

bool stage_file_pages_locally_durable(SharedMemoryManager& shm,
                                      const SuperBlock* sb,
                                      FileMeta* meta,
                                      uint32_t meta_offset,
                                      LocalDurableStageResult* out_result,
                                      std::string* error) {
    if (out_result) {
        *out_result = LocalDurableStageResult{};
    }
    if (!sb || !meta) {
        if (error) {
            *error = "invalid arguments for file local durable stage";
        }
        return false;
    }
    if (!is_valid_meta_offset(sb, meta_offset)) {
        errno = EINVAL;
        if (error) {
            *error = "invalid meta offset for file local durable stage";
        }
        return false;
    }

    auto* extent_catalog = g_immutable_extent_catalog.load(std::memory_order_acquire);
    if (!extent_catalog) {
        if (error) {
            *error = "immutable extent catalog unavailable";
        }
        return false;
    }

    PreparedFileLocalDurableSnapshot snapshot{};
    if (!prepare_file_local_durable_stage_snapshot(
            shm,
            sb,
            meta,
            meta_offset,
            &snapshot,
            error)) {
        return false;
    }

    LocalDurableStageResult result{};
    if (!stage_prepared_file_local_durable_extents(*extent_catalog, snapshot, &result, error)) {
        return false;
    }

    std::string publish_error;
    if (!maybe_publish_manifest_generation_for_file_size(
            meta_offset,
            meta,
            snapshot.visible_file_size,
            "LOCAL_DURABLE_STAGE",
            &publish_error)) {
        if (error) {
            *error = publish_error;
        }
        return false;
    }
    mark_pages_locally_durable(shm, sb, snapshot.dirty_pages);
    result.published_manifest = true;
    emit_local_durable_runtime_mechanism(
        shm,
        sb,
        meta,
        meta_offset,
        "LOCAL_DURABLE_STAGE",
        result);
    if (out_result) {
        *out_result = result;
    }
    if (error) {
        error->clear();
    }
    return true;
}

bool publish_file_local_durable_resident_pages(SharedMemoryManager& shm,
                                               const SuperBlock* sb,
                                               FileMeta* meta,
                                               uint32_t meta_offset,
                                               LocalDurableStageResult* out_result,
                                               std::string* error) {
    if (out_result) {
        *out_result = LocalDurableStageResult{};
    }
    if (!sb || !meta) {
        if (error) {
            *error = "invalid arguments for local durable resident publish";
        }
        return false;
    }
    if (!is_valid_meta_offset(sb, meta_offset)) {
        errno = EINVAL;
        if (error) {
            *error = "invalid meta offset for local durable resident publish";
        }
        return false;
    }

    auto* extent_catalog = g_immutable_extent_catalog.load(std::memory_order_acquire);
    if (!extent_catalog) {
        if (error) {
            *error = "immutable extent catalog unavailable";
        }
        return false;
    }

    if (!verify_per_file_lock_order("LOCAL_DURABLE_RESIDENT_PUBLISH", meta_offset)) {
        if (error) {
            *error = "local durable resident publish lock order violation";
        }
        return false;
    }
    PerFileRWLockTable lock_table(shm.get_base());
    PerFileWriteGuard write_guard;
    const auto& lock_timing = PerFileLockTuning::WorkerRuntime();
    if (!lock_table.try_acquire_write(meta_offset,
                                      worker_lock_owner_session_id(sb),
                                      lock_timing.timeout_ns,
                                      lock_timing.lease_ns,
                                      &write_guard)) {
        errno = ETIMEDOUT;
        if (error) {
            *error = "timed out acquiring per-file write lock for local durable resident publish";
        }
        return false;
    }

    if (file_has_non_local_durable_pages(shm, sb, meta)) {
        if (error) {
            *error = "local durable resident publish requires all resident pages to be local durable";
        }
        return false;
    }

    PreparedFileLocalDurableSnapshot snapshot{};
    if (!snapshot_local_durable_resident_spans(
            shm,
            sb,
            meta,
            meta_offset,
            &snapshot,
            error)) {
        return false;
    }

    LocalDurableStageResult result{};
    if (!stage_prepared_file_local_durable_extents(*extent_catalog, snapshot, &result, error)) {
        return false;
    }

    std::string publish_error;
    if (!maybe_publish_manifest_generation_for_file_size(
            meta_offset,
            meta,
            snapshot.visible_file_size,
            "LOCAL_DURABLE_RESIDENT_PUBLISH",
            &publish_error)) {
        if (error) {
            *error = publish_error;
        }
        return false;
    }

    result.published_manifest = true;
    emit_local_durable_runtime_mechanism(
        shm,
        sb,
        meta,
        meta_offset,
        "LOCAL_DURABLE_RESIDENT_PUBLISH",
        result);
    if (out_result) {
        *out_result = result;
    }
    if (error) {
        error->clear();
    }
    return true;
}

bool stage_file_pages_locally_durable_and_enqueue_remote_closeout(
    SharedMemoryManager& shm,
    const SuperBlock* sb,
    BackgroundTaskPool* remote_closeout_pool,
    FileMeta* meta,
    uint32_t meta_offset,
    const char* reason_tag,
    LocalDurableStageResult* out_result,
    std::string* error) {
    if (!stage_file_pages_locally_durable(
            shm,
            sb,
            meta,
            meta_offset,
            out_result,
            error)) {
        return false;
    }

    if (!remote_closeout_pool || !meta || !meta->is_valid) {
        return true;
    }

    const auto checkpoint = capture_foreground_visible_generation_checkpoint(meta);
    if (checkpoint.generation == 0 ||
        has_remote_object_store_completion_reached_checkpoint(meta, checkpoint)) {
        return true;
    }

    if (!enqueue_remote_closeout_best_effort(
            *remote_closeout_pool,
            meta_offset,
            meta,
            reason_tag)) {
        if (meta->remote_closeout_reserved_generation.load(std::memory_order_acquire) != 0) {
            if (error) {
                error->clear();
            }
            return true;
        }
        if (error) {
            if (!error->empty()) {
                error->append("; ");
            }
            error->append("failed to enqueue remote closeout after local durable stage");
        }
        return false;
    }

    return true;
}

}  // namespace tachyon::worker
