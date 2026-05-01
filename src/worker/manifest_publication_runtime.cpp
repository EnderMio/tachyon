#include "worker/manifest_publication_runtime.hpp"

#include <cstdlib>
#include <iostream>
#include <limits>
#include <ostream>
#include <string>
#include <vector>

#include "core/config.hpp"
#include "core/file_crc32.hpp"
#include "core/layout.hpp"
#include "core/local_wal.hpp"
#include "worker/manifest_extent_source.hpp"
#include "worker/runtime_mechanism_telemetry.hpp"
#include "worker/wal_reference_registry.hpp"

std::atomic<tachyon::worker::ImmutableExtentCatalog*> g_immutable_extent_catalog{nullptr};
std::atomic<ManifestPublicationRegistry*> g_manifest_publication_registry{nullptr};

namespace {

void reset_file_remote_completion_state_to_visible_gap(FileMeta* meta) {
    if (!meta) {
        return;
    }
    meta->remote_committed_generation.store(0, std::memory_order_release);
    meta->remote_closeout_reserved_generation.store(0, std::memory_order_release);
}

void release_remote_closeout_generation_retention(uint32_t meta_offset, uint64_t generation) {
    if (meta_offset == TachyonConfig::NULL_OFFSET || generation == 0) {
        return;
    }

    auto* publication_registry = g_manifest_publication_registry.load(std::memory_order_acquire);
    if (!publication_registry) {
        return;
    }

    std::lock_guard<std::mutex> guard(publication_registry->mutex);
    const auto state_it = publication_registry->states_by_meta_offset.find(meta_offset);
    if (state_it == publication_registry->states_by_meta_offset.end() || !state_it->second) {
        return;
    }
    state_it->second->release_remote_closeout_generation(generation);
}

bool bounded_wal_retention_enabled() {
    const char* mode = std::getenv("TACHYON_LOCAL_WAL_RETENTION_MODE");
    return mode && std::string(mode) == "bounded";
}

const char* configured_wal_retention_mode() {
    const char* mode = std::getenv("TACHYON_LOCAL_WAL_RETENTION_MODE");
    return mode ? mode : "";
}

void collect_wal_refs_from_staged_extents(
    const std::vector<tachyon::worker::ImmutableExtentView>& staged_extents,
    uint32_t file_id,
    std::vector<tachyon::core::local_wal::DurableRangeRef>* out_refs) {
    if (!out_refs) {
        return;
    }
    for (const auto& staged : staged_extents) {
        if (tachyon::worker::normalize_manifest_extent_source(staged.record.source) !=
                tachyon::worker::ManifestExtentSource::WAL ||
            staged.record.wal_payload_length == 0) {
            continue;
        }
        out_refs->push_back(tachyon::core::local_wal::DurableRangeRef{
            .file_id = file_id,
            .tx_id = staged.record.wal_tx_id,
            .wal_record_offset = staged.record.wal_record_offset,
            .wal_payload_offset = staged.record.wal_payload_offset,
            .wal_payload_length = staged.record.wal_payload_length,
            .logical_offset = staged.record.logical_offset,
            .logical_length = staged.record.logical_length,
            .write_epoch = staged.record.write_epoch,
        });
    }
}

}  // namespace

void run_bounded_wal_retention_maintenance(const char* trigger_tag) {
    if (!bounded_wal_retention_enabled()) {
        return;
    }

    auto* publication_registry = g_manifest_publication_registry.load(std::memory_order_acquire);
    if (!publication_registry) {
        return;
    }

    std::vector<tachyon::core::local_wal::DurableRangeRef> protected_refs;
    {
        std::lock_guard<std::mutex> guard(publication_registry->mutex);
        for (const auto& entry : publication_registry->states_by_meta_offset) {
            if (!entry.second) {
                continue;
            }
            std::vector<tachyon::core::local_wal::DurableRangeRef> retained_refs;
            entry.second->collect_retained_wal_refs(&retained_refs);
            protected_refs.insert(
                protected_refs.end(),
                retained_refs.begin(),
                retained_refs.end());
        }
    }

    std::vector<tachyon::core::local_wal::DurableRangeRef> pending_refs;
    tachyon::worker::global_wal_reference_registry().snapshot_pending_refs(&pending_refs);
    protected_refs.insert(protected_refs.end(), pending_refs.begin(), pending_refs.end());

    tachyon::core::local_wal::RetentionResult result{};
    std::string prune_error;
    if (!tachyon::core::local_wal::prune_reclaimable_segments(
            TachyonConfig::Get().local_wal_path,
            protected_refs,
            &result,
            &prune_error)) {
        std::cerr << "[Worker] Bounded WAL retention failed"
                  << " trigger=" << (trigger_tag ? trigger_tag : "UNKNOWN")
                  << " path=" << TachyonConfig::Get().local_wal_path
                  << " detail=" << prune_error
                  << std::endl;
        return;
    }
    tachyon::core::local_wal::SegmentStats segment_stats{};
    std::string stats_error;
    if (!tachyon::core::local_wal::read_segment_stats(
            TachyonConfig::Get().local_wal_path,
            &segment_stats,
            &stats_error)) {
        std::cerr << "[Worker] Bounded WAL stats failed"
                  << " trigger=" << (trigger_tag ? trigger_tag : "UNKNOWN")
                  << " path=" << TachyonConfig::Get().local_wal_path
                  << " detail=" << stats_error
                  << std::endl;
    }
    RuntimeMechanismDurableSnapshot durable{};
    durable.wal_retention_mode = configured_wal_retention_mode();
    durable.wal_segment_count = segment_stats.segment_count;
    durable.wal_logical_bytes = segment_stats.logical_bytes;
    durable.wal_allocated_bytes = segment_stats.allocated_bytes;
    durable.wal_segments_examined = result.segments_examined;
    durable.wal_segments_removed = result.segments_removed;
    durable.wal_bytes_removed = result.bytes_removed;
    durable.wal_active_segment_base_offset = result.active_segment_base_offset;
    durable.wal_protected_ref_count = protected_refs.size();
    durable.wal_pending_ref_count = pending_refs.size();
    emit_runtime_mechanism_v1(std::cout,
                              trigger_tag,
                              "ok",
                              "wal_retention",
                              TachyonConfig::NULL_OFFSET,
                              RuntimeMechanismSnapshot{},
                              durable);
    if (result.segments_removed > 0) {
        std::cout << "[Worker] Bounded WAL retention pruned"
                  << " trigger=" << (trigger_tag ? trigger_tag : "UNKNOWN")
                  << " segments_examined=" << result.segments_examined
                  << " segments_removed=" << result.segments_removed
                  << " bytes_removed=" << result.bytes_removed
                  << " active_segment_base_offset=" << result.active_segment_base_offset
                  << " protected_ref_count=" << protected_refs.size()
                  << std::endl;
    }
}

void hydrate_file_local_visible_state_from_recovered_manifest(
    FileMeta* meta,
    const tachyon::worker::manifest_journal::ManifestRecoveredFileState& recovered_state) {
    if (!meta) {
        return;
    }

    const uint64_t visible_generation =
        recovered_state.has_visible_generation ? recovered_state.visible_generation.generation : 0;
    meta->local_visible_generation.store(visible_generation, std::memory_order_release);
}

void hydrate_file_local_visible_state_from_visible_head(
    FileMeta* meta,
    const tachyon::worker::manifest_journal::ManifestVisibleHead& visible_head) {
    if (!meta) {
        return;
    }

    const uint64_t visible_generation =
        visible_head.has_visible_generation ? visible_head.generation.generation : 0;
    meta->local_visible_generation.store(visible_generation, std::memory_order_release);
}

void hydrate_file_remote_completion_state_from_recovered_manifest(
    FileMeta* meta,
    const tachyon::worker::manifest_journal::ManifestRecoveredFileState& recovered_state) {
    hydrate_file_local_visible_state_from_recovered_manifest(meta, recovered_state);
    reset_file_remote_completion_state_to_visible_gap(meta);
}

ForegroundVisibleGenerationCheckpoint capture_foreground_visible_generation_checkpoint(FileMeta* meta) {
    if (!meta) {
        return {};
    }

    return ForegroundVisibleGenerationCheckpoint{
        meta->local_visible_generation.load(std::memory_order_acquire),
    };
}

bool has_remote_object_store_completion_reached_generation(FileMeta* meta, uint64_t generation) {
    if (generation == 0) {
        return true;
    }
    if (!meta) {
        return false;
    }

    return meta->remote_committed_generation.load(std::memory_order_acquire) >= generation;
}

bool has_remote_object_store_completion_reached_checkpoint(
    FileMeta* meta,
    ForegroundVisibleGenerationCheckpoint checkpoint) {
    return has_remote_object_store_completion_reached_generation(meta, checkpoint.generation);
}

tachyon::worker::manifest_journal::ManifestPublicationState* ensure_manifest_publication_state_locked(
    ManifestPublicationRegistry* publication_registry,
    uint32_t meta_offset) {
    if (!publication_registry) {
        return nullptr;
    }

    auto [it, inserted] = publication_registry->states_by_meta_offset.try_emplace(
        meta_offset,
        std::make_unique<tachyon::worker::manifest_journal::ManifestPublicationState>(
            publication_registry->journal_path,
            publication_registry->catalog));
    auto* publication_state = it->second.get();
    if (inserted && publication_state) {
        const auto recovery_it =
            publication_registry->bootstrap_recovery_states_by_meta_offset.find(meta_offset);
        if (recovery_it != publication_registry->bootstrap_recovery_states_by_meta_offset.end()) {
            std::string seed_error;
            if (!publication_state->seed_visible_head(recovery_it->second, &seed_error)) {
                std::cerr << "[Worker] Manifest bootstrap hydrate failed for meta_offset="
                          << meta_offset << ": " << seed_error << std::endl;
                publication_registry->states_by_meta_offset.erase(it);
                return nullptr;
            }
        }
    }
    return publication_state;
}

bool maybe_publish_manifest_generation_for_file_size(uint32_t meta_offset,
                                                     FileMeta* meta,
                                                     uint64_t visible_file_size,
                                                     const char* reason_tag,
                                                     std::string* error) {
    auto* publication_registry = g_manifest_publication_registry.load(std::memory_order_acquire);
    auto* extent_catalog = g_immutable_extent_catalog.load(std::memory_order_acquire);
    if (!publication_registry) {
        if (error) {
            *error = "manifest publication registry unavailable";
        }
        return false;
    }
    if (!extent_catalog) {
        if (error) {
            *error = "immutable extent catalog unavailable";
        }
        return false;
    }
    if (!meta) {
        if (error) {
            *error = "file metadata unavailable for manifest publish";
        }
        return false;
    }

    const auto staged_extents = extent_catalog->snapshot_staged_extents(meta_offset);
    std::vector<tachyon::core::local_wal::DurableRangeRef> published_wal_refs;
    collect_wal_refs_from_staged_extents(staged_extents, meta->id, &published_wal_refs);
    tachyon::worker::manifest_journal::ManifestVisibleHead published_visible_head;
    {
        std::lock_guard<std::mutex> guard(publication_registry->mutex);
        auto* publication_state =
            ensure_manifest_publication_state_locked(publication_registry, meta_offset);
        if (!publication_state) {
            if (error) {
                *error = "manifest publication state unavailable";
            }
            return false;
        }

        const auto visible_head = publication_state->visible_head();
        hydrate_file_local_visible_state_from_visible_head(meta, visible_head);
        const bool needs_initial_base_visibility_publish =
            !visible_head.has_visible_generation &&
            staged_extents.empty() &&
            visible_file_size > 0;
        const bool needs_publish =
            needs_initial_base_visibility_publish ||
            !staged_extents.empty() ||
            (visible_head.has_visible_generation &&
             visible_head.visible_file_size != visible_file_size);
        if (!needs_publish) {
            hydrate_file_local_visible_state_from_visible_head(meta, visible_head);
            return true;
        }

        if (staged_extents.size() > UINT32_MAX ||
            visible_head.visible_extents.size() > UINT32_MAX) {
            if (error) {
                *error = "manifest publish extent count overflow";
            }
            return false;
        }

        uint64_t staged_bytes = 0;
        for (const auto& staged : staged_extents) {
            if (staged_bytes > UINT64_MAX - staged.record.logical_length) {
                if (error) {
                    *error = "manifest publish staged byte count overflow";
                }
                return false;
            }
            staged_bytes += staged.record.logical_length;
        }

        const uint64_t parent_generation =
            visible_head.has_visible_generation ? visible_head.generation.generation : 0;
        if (parent_generation == std::numeric_limits<uint64_t>::max()) {
            if (error) {
                *error = "manifest generation overflow";
            }
            return false;
        }

        ManifestGenerationId generation{};
        generation.parent_generation = parent_generation;
        generation.generation = parent_generation + 1;

        ManifestStageBudgetReservation reservation{};
        reservation.reserved_bytes = staged_bytes;
        reservation.validated_bytes = staged_bytes;
        reservation.reserved_extent_count = static_cast<uint32_t>(staged_extents.size());
        reservation.staged_extent_count = static_cast<uint32_t>(staged_extents.size());
        reservation.retired_extent_count = static_cast<uint32_t>(visible_head.visible_extents.size());
        reservation.reclaimable_extent_count = reservation.retired_extent_count;

        if (!publication_state->publish(meta_offset, generation, visible_file_size, reservation, error)) {
            return false;
        }

        published_visible_head = publication_state->visible_head();
    }

    hydrate_file_local_visible_state_from_visible_head(meta, published_visible_head);
    if (!published_wal_refs.empty()) {
        tachyon::worker::global_wal_reference_registry().mark_refs_published(published_wal_refs);
    }
    run_bounded_wal_retention_maintenance(reason_tag);
    std::cout << "[Worker] Manifest publish committed"
              << " reason=" << (reason_tag ? reason_tag : "UNKNOWN")
              << " file=" << meta->filename
              << " meta_offset=" << meta_offset
              << " generation=" << published_visible_head.generation.generation
              << " parent_generation=" << published_visible_head.generation.parent_generation
              << " visible_file_size=" << published_visible_head.visible_file_size
              << " visible_extent_count=" << published_visible_head.visible_extents.size()
              << " remote_committed_generation="
              << meta->remote_committed_generation.load(std::memory_order_acquire)
              << " remote_closeout_reserved_generation="
              << meta->remote_closeout_reserved_generation.load(std::memory_order_acquire)
              << " staged_extent_count=" << staged_extents.size()
              << " retired_extent_count=" << published_visible_head.retired_extent_ids.size()
              << std::endl;
    return true;
}

bool maybe_publish_manifest_generation(uint32_t meta_offset,
                                       FileMeta* meta,
                                       const char* reason_tag,
                                       std::string* error) {
    if (!meta) {
        if (error) {
            *error = "file metadata unavailable for manifest publish";
        }
        return false;
    }
    return maybe_publish_manifest_generation_for_file_size(
        meta_offset,
        meta,
        meta->file_size,
        reason_tag,
        error);
}

bool claim_remote_closeout_generation(uint32_t meta_offset,
                                      FileMeta* meta,
                                      RemoteCloseoutClaim* out_claim,
                                      std::string* error) {
    if (out_claim) {
        *out_claim = RemoteCloseoutClaim{};
    }
    if (!meta) {
        if (error) {
            *error = "file metadata unavailable for remote closeout claim";
        }
        return false;
    }

    const uint64_t local_visible_generation =
        meta->local_visible_generation.load(std::memory_order_acquire);
    const uint64_t remote_committed_generation =
        meta->remote_committed_generation.load(std::memory_order_acquire);
    const uint64_t reserved_generation =
        meta->remote_closeout_reserved_generation.load(std::memory_order_acquire);
    if (local_visible_generation == 0 || local_visible_generation <= remote_committed_generation) {
        if (error) {
            error->clear();
        }
        return false;
    }
    if (reserved_generation != 0) {
        if (error) {
            error->clear();
        }
        return false;
    }

    auto* publication_registry = g_manifest_publication_registry.load(std::memory_order_acquire);
    if (!publication_registry) {
        if (error) {
            *error = "manifest publication registry unavailable for visible-generation closeout claim";
        }
        return false;
    }

    std::lock_guard<std::mutex> guard(publication_registry->mutex);
    auto* publication_state = ensure_manifest_publication_state_locked(publication_registry, meta_offset);
    if (!publication_state) {
        if (error) {
            *error = "manifest publication state unavailable for visible-generation closeout claim";
        }
        return false;
    }

    const uint64_t refreshed_local_visible =
        meta->local_visible_generation.load(std::memory_order_acquire);
    const uint64_t refreshed_remote_committed =
        meta->remote_committed_generation.load(std::memory_order_acquire);
    const uint64_t refreshed_reserved =
        meta->remote_closeout_reserved_generation.load(std::memory_order_acquire);
    if (refreshed_local_visible == 0 ||
        refreshed_local_visible <= refreshed_remote_committed ||
        refreshed_reserved != 0) {
        if (error) {
            error->clear();
        }
        return false;
    }

    RemoteCloseoutClaim claim{};
    claim.meta_offset = meta_offset;
    claim.generation = refreshed_local_visible;
    if (!publication_state->copy_visible_generation(claim.generation, &claim.visible_head, error)) {
        return false;
    }
    if (!publication_state->retain_remote_closeout_generation(claim.generation, error)) {
        return false;
    }

    meta->remote_closeout_reserved_generation.store(claim.generation, std::memory_order_release);
    if (out_claim) {
        *out_claim = std::move(claim);
    }
    if (error) {
        error->clear();
    }
    return true;
}

bool cancel_remote_closeout_generation_claim(uint32_t meta_offset,
                                             FileMeta* meta,
                                             uint64_t claimed_generation) {
    if (!meta || claimed_generation == 0) {
        return false;
    }

    const uint64_t reserved_generation =
        meta->remote_closeout_reserved_generation.load(std::memory_order_acquire);
    if (reserved_generation == 0) {
        return true;
    }
    if (reserved_generation != claimed_generation) {
        return false;
    }

    meta->remote_closeout_reserved_generation.store(0, std::memory_order_release);
    release_remote_closeout_generation_retention(meta_offset, claimed_generation);
    run_bounded_wal_retention_maintenance("REMOTE_CLOSEOUT_CANCEL");
    return true;
}

bool cancel_remote_closeout_generation_claim(FileMeta* meta,
                                             uint64_t claimed_generation) {
    return cancel_remote_closeout_generation_claim(
        TachyonConfig::NULL_OFFSET,
        meta,
        claimed_generation);
}

bool complete_remote_closeout_generation(uint32_t meta_offset,
                                         FileMeta* meta,
                                         uint64_t claimed_generation,
                                         bool success) {
    if (!meta || claimed_generation == 0) {
        return false;
    }

    const uint64_t reserved_generation =
        meta->remote_closeout_reserved_generation.load(std::memory_order_acquire);
    const uint64_t committed_generation =
        meta->remote_committed_generation.load(std::memory_order_acquire);

    if (reserved_generation == 0) {
        return success ? claimed_generation <= committed_generation : false;
    }
    if (reserved_generation != claimed_generation) {
        return false;
    }

    if (success && claimed_generation > committed_generation) {
        meta->remote_committed_generation.store(claimed_generation, std::memory_order_release);
    }
    meta->remote_closeout_reserved_generation.store(0, std::memory_order_release);
    release_remote_closeout_generation_retention(meta_offset, claimed_generation);
    run_bounded_wal_retention_maintenance(
        success ? "REMOTE_CLOSEOUT_COMPLETE" : "REMOTE_CLOSEOUT_FAILED");
    return true;
}

bool complete_remote_closeout_generation(FileMeta* meta,
                                         uint64_t claimed_generation,
                                         bool success) {
    return complete_remote_closeout_generation(
        TachyonConfig::NULL_OFFSET,
        meta,
        claimed_generation,
        success);
}
