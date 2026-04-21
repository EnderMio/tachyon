#include "worker/manifest_publication_runtime.hpp"

#include <iostream>
#include <limits>

#include "core/file_crc32.hpp"
#include "core/layout.hpp"

std::atomic<tachyon::worker::ImmutableExtentCatalog*> g_immutable_extent_catalog{nullptr};
std::atomic<ManifestPublicationRegistry*> g_manifest_publication_registry{nullptr};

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
            publication_state->seed_visible_head(recovery_it->second);
        }
    }
    return publication_state;
}

bool maybe_publish_manifest_generation(uint32_t meta_offset,
                                       FileMeta* meta,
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

    tachyon::worker::manifest_journal::ManifestPublicationState* publication_state = nullptr;
    {
        std::lock_guard<std::mutex> guard(publication_registry->mutex);
        publication_state = ensure_manifest_publication_state_locked(publication_registry, meta_offset);
    }
    if (!publication_state) {
        if (error) {
            *error = "manifest publication state unavailable";
        }
        return false;
    }

    const auto staged_extents = extent_catalog->snapshot_staged_extents(meta_offset);
    const auto& visible_head = publication_state->visible_head();
    const bool needs_initial_base_visibility_publish =
        !visible_head.has_visible_generation &&
        staged_extents.empty() &&
        meta->file_size > 0;
    const bool needs_publish =
        needs_initial_base_visibility_publish ||
        !staged_extents.empty() ||
        (visible_head.has_visible_generation && visible_head.visible_file_size != meta->file_size);
    if (!needs_publish) {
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

    if (!publication_state->publish(meta_offset, generation, meta->file_size, reservation, error)) {
        return false;
    }

    const auto& committed_head = publication_state->visible_head();
    meta->sync_requested_generation.store(
        committed_head.generation.generation,
        std::memory_order_release);
    meta->sync_acked_generation.store(
        committed_head.generation.generation,
        std::memory_order_release);
    meta->file_crc32_file_size.store(committed_head.visible_file_size, std::memory_order_release);
    std::cout << "[Worker] Manifest publish committed"
              << " reason=" << (reason_tag ? reason_tag : "UNKNOWN")
              << " file=" << meta->filename
              << " meta_offset=" << meta_offset
              << " generation=" << committed_head.generation.generation
              << " parent_generation=" << committed_head.generation.parent_generation
              << " visible_file_size=" << committed_head.visible_file_size
              << " visible_extent_count=" << committed_head.visible_extents.size()
              << " staged_extent_count=" << staged_extents.size()
              << " retired_extent_count=" << committed_head.retired_extent_ids.size()
              << std::endl;
    return true;
}
