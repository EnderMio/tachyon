#include <filesystem>
#include <iostream>
#include <string>
#include <system_error>
#include <vector>

#include <unistd.h>

#include "worker/active_mpu_policy.hpp"
#include "worker/manifest_journal.hpp"

namespace {

using namespace tachyon::worker::manifest_journal;
using tachyon::worker::ImmutableExtentCatalog;
using tachyon::worker::ActiveMpuPressureInputs;
using tachyon::worker::ActiveMpuPressureReclaimability;
using tachyon::worker::PressureRescueOutcome;
using tachyon::worker::active_mpu_choose_pressure_rescue_outcome;
using tachyon::worker::active_mpu_can_force_finalize_under_pressure;

std::filesystem::path make_unique_catalog_journal_path(const char* case_name) {
    const auto base = std::filesystem::temp_directory_path();
    const auto pid = static_cast<unsigned long long>(::getpid());
    const auto tick = static_cast<unsigned long long>(
        std::filesystem::file_time_type::clock::now().time_since_epoch().count());
    return base / (std::string("tachyon_pressure_reclaim_ledger_") + case_name + "_" +
                   std::to_string(pid) + "_" + std::to_string(tick) + ".bin");
}

void cleanup_file(const std::filesystem::path& path) {
    std::error_code ec;
    std::filesystem::remove(path, ec);
}

bool stage_literal(ImmutableExtentCatalog& catalog,
                   uint32_t meta_offset,
                   uint64_t logical_offset,
                   const std::string& payload,
                   uint64_t* out_extent_id) {
    std::string error;
    return catalog.stage_extent(
        meta_offset,
        logical_offset,
        logical_offset,
        payload.data(),
        payload.size(),
        out_extent_id,
        &error);
}

bool case_active_mpu_data_stays_non_reader_visible_before_publish() {
    const auto journal_path = make_unique_catalog_journal_path("non_visible_before_publish");
    cleanup_file(journal_path);

    ImmutableExtentCatalog catalog(journal_path);
    ManifestPublicationState publication(journal_path, &catalog);
    uint64_t extent_id = 0;
    if (!stage_literal(catalog, 701, 0, "ABCD", &extent_id)) {
        cleanup_file(journal_path);
        return false;
    }

    std::vector<ManifestReadSegment> read_segments;
    std::string error;
    const bool ok = resolve_read_segments_for_visible_manifest(
        publication.visible_head(),
        0,
        4,
        &read_segments,
        &error);

    cleanup_file(journal_path);
    return !ok && error.find("visible generation") != std::string::npos;
}

bool case_uploaded_clean_finalize_requires_explicit_reclaim_ledger() {
    const bool count_only_finalize_allowed = active_mpu_can_force_finalize_under_pressure(
        ActiveMpuPressureInputs{
            .gate_throttled = true,
            .allow_pending_mpu_work = true,
            .has_pending_mpu_part_work = true,
            .has_inflight_parts = false,
            .pending_parts = 0,
            .pinned_pages = 1,
            .reclaimability = ActiveMpuPressureReclaimability{
                .has_reclaimability_metadata = true,
                .reader_visible_extents = 0,
                .active_mpu_non_visible_extents = 1,
                .reclaimable_uploaded_clean_pages = 1,
                .reclaim_blocked_pages = 0,
            },
        });
    return !count_only_finalize_allowed;
}

bool case_reclaim_blocked_finalize_requires_explicit_failure_path() {
    const bool blocked_finalize_allowed = active_mpu_can_force_finalize_under_pressure(
        ActiveMpuPressureInputs{
            .gate_throttled = true,
            .allow_pending_mpu_work = true,
            .has_pending_mpu_part_work = true,
            .has_inflight_parts = false,
            .pending_parts = 0,
            .pinned_pages = 1,
            .reclaimability = ActiveMpuPressureReclaimability{
                .has_reclaimability_metadata = true,
                .reader_visible_extents = 0,
                .active_mpu_non_visible_extents = 1,
                .reclaimable_uploaded_clean_pages = 0,
                .reclaim_blocked_pages = 2,
            },
        });
    return !blocked_finalize_allowed;
}

bool case_non_visible_active_mpu_can_finalize_when_reclaim_ledger_clear() {
    const bool finalize_allowed = active_mpu_can_force_finalize_under_pressure(
        ActiveMpuPressureInputs{
            .gate_throttled = true,
            .allow_pending_mpu_work = true,
            .has_pending_mpu_part_work = true,
            .has_inflight_parts = false,
            .pending_parts = 1,
            .pinned_pages = 1,
            .reclaimability = ActiveMpuPressureReclaimability{
                .has_reclaimability_metadata = true,
                .reader_visible_extents = 0,
                .active_mpu_non_visible_extents = 1,
                .reclaimable_uploaded_clean_pages = 0,
                .reclaim_blocked_pages = 0,
            },
        });
    return finalize_allowed;
}

bool case_lease_exhausted_with_illegal_reclaim_requires_explicit_failure_metadata() {
    const auto decision = active_mpu_choose_pressure_rescue_outcome({
        .gate_throttled = true,
        .free_pages = 4,
        .target_free_pages = 32,
        .reclaimed_clean_pages = 0,
        .reclaimed_uploaded_clean_pages = 0,
        .finalized_files = 0,
        .now_ns = 5000,
        .lease_deadline_ns = 1000,
        .finalize_inputs = ActiveMpuPressureInputs{
            .gate_throttled = true,
            .allow_pending_mpu_work = false,
            .has_pending_mpu_part_work = true,
            .has_inflight_parts = false,
            .pending_parts = 1,
            .pinned_pages = 2,
            .reclaimability = ActiveMpuPressureReclaimability{
                .has_reclaimability_metadata = true,
                .reader_visible_extents = 0,
                .active_mpu_non_visible_extents = 1,
                .reclaimable_uploaded_clean_pages = 0,
                .reclaim_blocked_pages = 1,
            },
        },
    });

    return decision.outcome == PressureRescueOutcome::EXPLICIT_FAIL &&
           decision.failure.reclaim_illegal &&
           decision.failure.finalize_illegal_or_insufficient &&
           decision.failure.reopen_impossible_within_lease;
}

bool case_lease_active_with_illegal_reclaim_defers_explicit_failure() {
    const auto decision = active_mpu_choose_pressure_rescue_outcome({
        .gate_throttled = true,
        .free_pages = 4,
        .target_free_pages = 32,
        .reclaimed_clean_pages = 0,
        .reclaimed_uploaded_clean_pages = 0,
        .finalized_files = 0,
        .now_ns = 500,
        .lease_deadline_ns = 1000,
        .finalize_inputs = ActiveMpuPressureInputs{
            .gate_throttled = true,
            .allow_pending_mpu_work = false,
            .has_pending_mpu_part_work = true,
            .has_inflight_parts = false,
            .pending_parts = 1,
            .pinned_pages = 2,
            .reclaimability = ActiveMpuPressureReclaimability{
                .has_reclaimability_metadata = true,
                .reader_visible_extents = 0,
                .active_mpu_non_visible_extents = 1,
                .reclaimable_uploaded_clean_pages = 0,
                .reclaim_blocked_pages = 1,
            },
        },
    });

    return decision.outcome == PressureRescueOutcome::OPEN &&
           !decision.failure.reclaim_illegal &&
           !decision.failure.finalize_illegal_or_insufficient &&
           !decision.failure.reopen_impossible_within_lease;
}

bool case_missing_parts_finalize_work_keeps_finalize_legal_without_queue_counters() {
    const bool finalize_allowed = active_mpu_can_force_finalize_under_pressure(
        ActiveMpuPressureInputs{
            .gate_throttled = true,
            .allow_pending_mpu_work = true,
            .has_pending_mpu_part_work = false,
            .has_dirty_tail_or_missing_parts_work = true,
            .has_inflight_parts = false,
            .pending_parts = 0,
            .pinned_pages = 0,
            .reclaimability = ActiveMpuPressureReclaimability{
                .has_reclaimability_metadata = true,
                .reader_visible_extents = 0,
                .active_mpu_non_visible_extents = 0,
                .reclaimable_uploaded_clean_pages = 0,
                .reclaim_blocked_pages = 0,
            },
        });

    const auto decision = active_mpu_choose_pressure_rescue_outcome({
        .gate_throttled = true,
        .free_pages = 4,
        .target_free_pages = 32,
        .reclaimed_clean_pages = 0,
        .reclaimed_uploaded_clean_pages = 0,
        .finalized_files = 0,
        .now_ns = 100,
        .lease_deadline_ns = 1000,
        .finalize_inputs = ActiveMpuPressureInputs{
            .gate_throttled = true,
            .allow_pending_mpu_work = true,
            .has_pending_mpu_part_work = false,
            .has_dirty_tail_or_missing_parts_work = true,
            .has_inflight_parts = false,
            .pending_parts = 0,
            .pinned_pages = 0,
            .reclaimability = ActiveMpuPressureReclaimability{
                .has_reclaimability_metadata = true,
                .reader_visible_extents = 0,
                .active_mpu_non_visible_extents = 0,
                .reclaimable_uploaded_clean_pages = 0,
                .reclaim_blocked_pages = 0,
            },
        },
    });

    return finalize_allowed && decision.outcome == PressureRescueOutcome::FINALIZE;
}

bool case_worker_open_requires_reclaim_closure_before_publish() {
    const auto decision = active_mpu_choose_pressure_rescue_outcome({
        .gate_throttled = true,
        .free_pages = 40,
        .target_free_pages = 32,
        .reclaimed_clean_pages = 0,
        .reclaimed_uploaded_clean_pages = 0,
        .finalized_files = 0,
        .now_ns = 800,
        .lease_deadline_ns = 2000,
        .finalize_inputs = ActiveMpuPressureInputs{
            .gate_throttled = true,
            .allow_pending_mpu_work = true,
            .has_pending_mpu_part_work = true,
            .has_inflight_parts = false,
            .pending_parts = 1,
            .pinned_pages = 0,
            .reclaimability = ActiveMpuPressureReclaimability{
                .has_reclaimability_metadata = true,
                .reader_visible_extents = 0,
                .active_mpu_non_visible_extents = 1,
                .reclaimable_uploaded_clean_pages = 0,
                .reclaim_blocked_pages = 1,
            },
        },
    });

    return decision.outcome != PressureRescueOutcome::OPEN;
}

bool case_ready_clean_unpinned_pages_require_reclaim_or_original_failure_provenance() {
    const auto decision = active_mpu_choose_pressure_rescue_outcome({
        .gate_throttled = true,
        .free_pages = 48,
        .target_free_pages = 32,
        .reclaimed_clean_pages = 0,
        .reclaimed_uploaded_clean_pages = 0,
        .finalized_files = 0,
        .now_ns = 600,
        .lease_deadline_ns = 3000,
        .finalize_inputs = ActiveMpuPressureInputs{
            .gate_throttled = true,
            .allow_pending_mpu_work = true,
            .has_pending_mpu_part_work = true,
            .has_inflight_parts = false,
            .pending_parts = 1,
            .pinned_pages = 0,
            .reclaimability = ActiveMpuPressureReclaimability{
                .has_reclaimability_metadata = true,
                .reader_visible_extents = 1,
                .active_mpu_non_visible_extents = 0,
                .reclaimable_uploaded_clean_pages = 3,
                .reclaim_blocked_pages = 0,
            },
        },
    });

    return decision.outcome == PressureRescueOutcome::RECLAIM ||
           decision.outcome == PressureRescueOutcome::EXPLICIT_FAIL;
}

}

int main() {
    if (!case_active_mpu_data_stays_non_reader_visible_before_publish()) {
        std::cerr << "[FAIL] active MPU contract violated: non-published MPU data became reader-visible." << std::endl;
        return 1;
    }

    if (!case_uploaded_clean_finalize_requires_explicit_reclaim_ledger()) {
        std::cerr << "[FAIL] reclaim ledger contract missing: count-only uploaded-clean pages can force finalize under pressure." << std::endl;
        return 1;
    }
    if (!case_reclaim_blocked_finalize_requires_explicit_failure_path()) {
        std::cerr << "[FAIL] reclaim-blocked ledger state must block force-finalize and require explicit failure path." << std::endl;
        return 1;
    }
    if (!case_non_visible_active_mpu_can_finalize_when_reclaim_ledger_clear()) {
        std::cerr << "[FAIL] active MPU non-visible extents should not be used as visibility proxy when reclaim ledger is clear." << std::endl;
        return 1;
    }
    if (!case_lease_exhausted_with_illegal_reclaim_requires_explicit_failure_metadata()) {
        std::cerr << "[FAIL] reclaim ledger contract missing: lease-exhausted pressure path did not expose explicit failure causes." << std::endl;
        return 1;
    }
    if (!case_lease_active_with_illegal_reclaim_defers_explicit_failure()) {
        std::cerr << "[FAIL] reclaim ledger contract missing: lease-active pressure path should defer EXPLICIT_FAIL until deadline." << std::endl;
        return 1;
    }
    if (!case_missing_parts_finalize_work_keeps_finalize_legal_without_queue_counters()) {
        std::cerr << "[FAIL] missing-parts finalize work should remain legal and prefer FINALIZE when queue counters are zero." << std::endl;
        return 1;
    }
    if (!case_worker_open_requires_reclaim_closure_before_publish()) {
        std::cerr << "[FAIL] worker publication contract missing: worker published OPEN before reclaim closure for the live pressure episode." << std::endl;
        return 1;
    }
    if (!case_ready_clean_unpinned_pages_require_reclaim_or_original_failure_provenance()) {
        std::cerr << "[FAIL] reclaim provenance contract missing: durable READY clean pages reopened without reclaim progress or original_failure provenance." << std::endl;
        return 1;
    }

    return 0;
}
