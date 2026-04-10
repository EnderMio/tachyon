#include <iostream>
#include <vector>

#include "worker/active_mpu_policy.hpp"

using tachyon::worker::ActiveMpuPageVisibility;
using tachyon::worker::ActiveMpuPressureInputs;
using tachyon::worker::ActiveMpuPressureReclaimability;
using tachyon::worker::PressureRescueOutcome;
using tachyon::worker::PressureRescuePolicyInputs;
using tachyon::worker::active_mpu_can_force_finalize_under_pressure;
using tachyon::worker::active_mpu_choose_pressure_rescue_outcome;
using tachyon::worker::active_mpu_page_overlaps_committed_parts;
using tachyon::worker::active_mpu_page_must_stay_resident;
using tachyon::worker::active_mpu_page_runtime_evictable;

bool case_active_overlap_must_stay_resident() {
    return active_mpu_page_must_stay_resident({
        .active_mpu_present = true,
        .overlaps_uploaded_part = true,
    });
}

bool case_active_overlap_not_runtime_evictable() {
    return !active_mpu_page_runtime_evictable({
        .active_mpu_present = true,
        .overlaps_uploaded_part = true,
    });
}

bool case_worker_callsite_overlap_committed_part_not_runtime_evictable() {
    const uint64_t part_size = 8 * 1024 * 1024;
    const std::vector<bool> committed_parts{true, false};
    const bool overlaps_uploaded_part = active_mpu_page_overlaps_committed_parts(
        4096,
        4096,
        part_size,
        committed_parts);
    return !active_mpu_page_runtime_evictable({
        .active_mpu_present = true,
        .overlaps_uploaded_part = overlaps_uploaded_part,
    });
}

bool case_worker_callsite_non_overlap_runtime_evictable() {
    const uint64_t part_size = 8 * 1024 * 1024;
    const std::vector<bool> committed_parts{true, false};
    const bool overlaps_uploaded_part = active_mpu_page_overlaps_committed_parts(
        part_size + 4096,
        4096,
        part_size,
        committed_parts);
    return active_mpu_page_runtime_evictable({
        .active_mpu_present = true,
        .overlaps_uploaded_part = overlaps_uploaded_part,
    });
}

bool case_no_active_mpu_runtime_evictable() {
    return active_mpu_page_runtime_evictable({
        .active_mpu_present = false,
        .overlaps_uploaded_part = true,
    });
}

bool case_gate_not_throttled_cannot_force_finalize() {
    return !active_mpu_can_force_finalize_under_pressure({
        .gate_throttled = false,
        .allow_pending_mpu_work = true,
        .has_pending_mpu_part_work = true,
        .has_inflight_parts = true,
        .pending_parts = 1,
        .pinned_pages = 0,
    });
}

bool case_gate_throttled_without_pending_work_cannot_force_finalize() {
    return !active_mpu_can_force_finalize_under_pressure({
        .gate_throttled = true,
        .allow_pending_mpu_work = true,
        .has_pending_mpu_part_work = false,
        .has_inflight_parts = false,
        .pending_parts = 0,
        .pinned_pages = 0,
    });
}

bool case_pending_work_disabled_pinned_page_blocks_finalize() {
    return !active_mpu_can_force_finalize_under_pressure({
        .gate_throttled = true,
        .allow_pending_mpu_work = false,
        .has_pending_mpu_part_work = true,
        .has_inflight_parts = false,
        .pending_parts = 1,
        .pinned_pages = 1,
    });
}

bool case_pending_work_disabled_without_pins_can_force_finalize() {
    return active_mpu_can_force_finalize_under_pressure({
        .gate_throttled = true,
        .allow_pending_mpu_work = false,
        .has_pending_mpu_part_work = true,
        .has_inflight_parts = false,
        .pending_parts = 1,
        .pinned_pages = 0,
    });
}

bool case_pending_work_enabled_with_pending_parts_can_force_finalize() {
    return active_mpu_can_force_finalize_under_pressure({
        .gate_throttled = true,
        .allow_pending_mpu_work = true,
        .has_pending_mpu_part_work = false,
        .has_inflight_parts = false,
        .pending_parts = 1,
        .pinned_pages = 3,
    });
}

bool case_pending_work_enabled_with_inflight_parts_can_force_finalize() {
    return active_mpu_can_force_finalize_under_pressure({
        .gate_throttled = true,
        .allow_pending_mpu_work = true,
        .has_pending_mpu_part_work = false,
        .has_inflight_parts = true,
        .pending_parts = 0,
        .pinned_pages = 2,
    });
}

bool case_dirty_tail_missing_parts_work_can_force_finalize_without_pending_counters() {
    return active_mpu_can_force_finalize_under_pressure({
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
}

bool case_missing_parts_work_can_force_finalize_without_dirty_or_pending_counters() {
    return active_mpu_can_force_finalize_under_pressure({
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
}

bool case_reclaimability_metadata_blocks_finalize_for_uploaded_clean() {
    return !active_mpu_can_force_finalize_under_pressure({
        .gate_throttled = true,
        .allow_pending_mpu_work = true,
        .has_pending_mpu_part_work = true,
        .has_inflight_parts = false,
        .pending_parts = 1,
        .pinned_pages = 0,
        .reclaimability = ActiveMpuPressureReclaimability{
            .has_reclaimability_metadata = true,
            .reader_visible_extents = 0,
            .active_mpu_non_visible_extents = 2,
            .reclaimable_uploaded_clean_pages = 3,
            .reclaim_blocked_pages = 0,
        },
    });
}

bool case_reclaimability_metadata_blocks_finalize_for_reclaim_blocked() {
    return !active_mpu_can_force_finalize_under_pressure({
        .gate_throttled = true,
        .allow_pending_mpu_work = true,
        .has_pending_mpu_part_work = true,
        .has_inflight_parts = false,
        .pending_parts = 1,
        .pinned_pages = 0,
        .reclaimability = ActiveMpuPressureReclaimability{
            .has_reclaimability_metadata = true,
            .reader_visible_extents = 1,
            .active_mpu_non_visible_extents = 1,
            .reclaimable_uploaded_clean_pages = 0,
            .reclaim_blocked_pages = 2,
        },
    });
}

bool case_reclaimability_metadata_allows_finalize_without_visibility_proxy() {
    return active_mpu_can_force_finalize_under_pressure({
        .gate_throttled = true,
        .allow_pending_mpu_work = true,
        .has_pending_mpu_part_work = true,
        .has_inflight_parts = false,
        .pending_parts = 2,
        .pinned_pages = 4,
        .reclaimability = ActiveMpuPressureReclaimability{
            .has_reclaimability_metadata = true,
            .reader_visible_extents = 0,
            .active_mpu_non_visible_extents = 4,
            .reclaimable_uploaded_clean_pages = 0,
            .reclaim_blocked_pages = 0,
        },
    });
}

bool case_pressure_rescue_outcome_reports_reclaim_progress() {
    const auto decision = active_mpu_choose_pressure_rescue_outcome({
        .gate_throttled = true,
        .free_pages = 10,
        .target_free_pages = 32,
        .reclaimed_clean_pages = 2,
        .reclaimed_uploaded_clean_pages = 0,
        .finalized_files = 0,
        .now_ns = 100,
        .lease_deadline_ns = 1000,
        .finalize_inputs = ActiveMpuPressureInputs{
            .gate_throttled = true,
            .allow_pending_mpu_work = true,
            .has_pending_mpu_part_work = true,
            .has_inflight_parts = false,
            .pending_parts = 1,
            .pinned_pages = 0,
        },
    });

    return decision.outcome == PressureRescueOutcome::RECLAIM &&
           !decision.failure.reclaim_illegal &&
           !decision.failure.finalize_illegal_or_insufficient &&
           !decision.failure.reopen_impossible_within_lease;
}

bool case_pressure_rescue_outcome_reports_finalize_progress() {
    const auto decision = active_mpu_choose_pressure_rescue_outcome({
        .gate_throttled = true,
        .free_pages = 9,
        .target_free_pages = 32,
        .reclaimed_clean_pages = 0,
        .reclaimed_uploaded_clean_pages = 0,
        .finalized_files = 1,
        .now_ns = 100,
        .lease_deadline_ns = 1000,
        .finalize_inputs = ActiveMpuPressureInputs{
            .gate_throttled = true,
            .allow_pending_mpu_work = true,
            .has_pending_mpu_part_work = true,
            .has_inflight_parts = false,
            .pending_parts = 1,
            .pinned_pages = 0,
        },
    });

    return decision.outcome == PressureRescueOutcome::FINALIZE;
}

bool case_pressure_rescue_outcome_reports_open_when_target_reached() {
    const auto decision = active_mpu_choose_pressure_rescue_outcome({
        .gate_throttled = true,
        .free_pages = 48,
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
            .has_inflight_parts = false,
            .pending_parts = 0,
            .pinned_pages = 0,
        },
    });

    return decision.outcome == PressureRescueOutcome::OPEN;
}

bool case_pressure_rescue_outcome_does_not_auto_open_when_gate_not_throttled_but_pressure_persists() {
    const auto decision = active_mpu_choose_pressure_rescue_outcome({
        .gate_throttled = false,
        .free_pages = 8,
        .target_free_pages = 32,
        .reclaimed_clean_pages = 0,
        .reclaimed_uploaded_clean_pages = 0,
        .finalized_files = 1,
        .now_ns = 100,
        .lease_deadline_ns = 1000,
        .finalize_inputs = ActiveMpuPressureInputs{
            .gate_throttled = false,
            .allow_pending_mpu_work = true,
            .has_pending_mpu_part_work = true,
            .has_inflight_parts = false,
            .pending_parts = 1,
            .pinned_pages = 0,
        },
    });

    return decision.outcome == PressureRescueOutcome::FINALIZE;
}

bool case_pressure_rescue_outcome_reports_explicit_fail_causal_metadata() {
    const auto decision = active_mpu_choose_pressure_rescue_outcome({
        .gate_throttled = true,
        .free_pages = 8,
        .target_free_pages = 32,
        .reclaimed_clean_pages = 0,
        .reclaimed_uploaded_clean_pages = 0,
        .finalized_files = 0,
        .now_ns = 2000,
        .lease_deadline_ns = 1000,
        .finalize_inputs = ActiveMpuPressureInputs{
            .gate_throttled = true,
            .allow_pending_mpu_work = false,
            .has_pending_mpu_part_work = true,
            .has_inflight_parts = false,
            .pending_parts = 1,
            .pinned_pages = 3,
            .reclaimability = ActiveMpuPressureReclaimability{
                .has_reclaimability_metadata = true,
                .reader_visible_extents = 0,
                .active_mpu_non_visible_extents = 2,
                .reclaimable_uploaded_clean_pages = 0,
                .reclaim_blocked_pages = 3,
            },
        },
    });

    return decision.outcome == PressureRescueOutcome::EXPLICIT_FAIL &&
           decision.failure.reclaim_illegal &&
           decision.failure.finalize_illegal_or_insufficient &&
           decision.failure.reopen_impossible_within_lease;
}

bool case_pressure_rescue_lease_expired_marks_finalize_insufficient() {
    const auto decision = active_mpu_choose_pressure_rescue_outcome({
        .gate_throttled = true,
        .free_pages = 8,
        .target_free_pages = 32,
        .reclaimed_clean_pages = 0,
        .reclaimed_uploaded_clean_pages = 0,
        .finalized_files = 1,
        .now_ns = 2000,
        .lease_deadline_ns = 1000,
        .finalize_inputs = ActiveMpuPressureInputs{
            .gate_throttled = true,
            .allow_pending_mpu_work = true,
            .has_pending_mpu_part_work = true,
            .has_inflight_parts = false,
            .pending_parts = 1,
            .pinned_pages = 0,
        },
    });

    return decision.outcome == PressureRescueOutcome::EXPLICIT_FAIL &&
           !decision.failure.reclaim_illegal &&
           decision.failure.finalize_illegal_or_insufficient &&
           decision.failure.reopen_impossible_within_lease;
}

bool case_pressure_rescue_lease_expired_prefers_finalize_when_finalize_still_legal() {
    const auto decision = active_mpu_choose_pressure_rescue_outcome({
        .gate_throttled = true,
        .free_pages = 8,
        .target_free_pages = 32,
        .reclaimed_clean_pages = 0,
        .reclaimed_uploaded_clean_pages = 0,
        .finalized_files = 0,
        .now_ns = 2000,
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

    return decision.outcome == PressureRescueOutcome::FINALIZE &&
           !decision.failure.reclaim_illegal &&
           !decision.failure.finalize_illegal_or_insufficient &&
           !decision.failure.reopen_impossible_within_lease;
}

bool case_pressure_rescue_lease_expired_after_reclaim_progress_prefers_finalize() {
    const auto decision = active_mpu_choose_pressure_rescue_outcome({
        .gate_throttled = true,
        .free_pages = 8,
        .target_free_pages = 32,
        .reclaimed_clean_pages = 1,
        .reclaimed_uploaded_clean_pages = 7,
        .finalized_files = 0,
        .now_ns = 2000,
        .lease_deadline_ns = 1000,
        .finalize_inputs = ActiveMpuPressureInputs{
            .gate_throttled = true,
            .allow_pending_mpu_work = false,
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

    return decision.outcome == PressureRescueOutcome::FINALIZE &&
           !decision.failure.reclaim_illegal &&
           !decision.failure.finalize_illegal_or_insufficient &&
           !decision.failure.reopen_impossible_within_lease;
}

bool case_pressure_rescue_prefill_window_defers_explicit_fail_until_lease_expiry() {
    const auto decision = active_mpu_choose_pressure_rescue_outcome({
        .gate_throttled = true,
        .free_pages = 8,
        .target_free_pages = 32,
        .reclaimed_clean_pages = 0,
        .reclaimed_uploaded_clean_pages = 0,
        .finalized_files = 0,
        .now_ns = 200,
        .lease_deadline_ns = 2000,
        .finalize_inputs = ActiveMpuPressureInputs{
            .gate_throttled = true,
            .allow_pending_mpu_work = false,
            .has_pending_mpu_part_work = true,
            .has_inflight_parts = true,
            .pending_parts = 6,
            .pinned_pages = 1,
            .reclaimability = ActiveMpuPressureReclaimability{
                .has_reclaimability_metadata = true,
                .reader_visible_extents = 0,
                .active_mpu_non_visible_extents = 6,
                .reclaimable_uploaded_clean_pages = 0,
                .reclaim_blocked_pages = 6,
            },
        },
    });

    return decision.outcome == PressureRescueOutcome::OPEN &&
           !decision.failure.reclaim_illegal &&
           !decision.failure.finalize_illegal_or_insufficient &&
           !decision.failure.reopen_impossible_within_lease;
}

bool case_pressure_rescue_prefers_finalize_when_only_dirty_tail_missing_parts_work_remains() {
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

    return decision.outcome == PressureRescueOutcome::FINALIZE;
}

int main() {
    if (!case_active_overlap_must_stay_resident()) {
        std::cerr << "[FAIL] active + overlap should force residency" << std::endl;
        return 1;
    }
    if (!case_active_overlap_not_runtime_evictable()) {
        std::cerr << "[FAIL] active + overlap should block runtime eviction" << std::endl;
        return 1;
    }
    if (!case_worker_callsite_overlap_committed_part_not_runtime_evictable()) {
        std::cerr << "[FAIL] worker-callsite overlap with committed part should block runtime eviction" << std::endl;
        return 1;
    }
    if (!case_worker_callsite_non_overlap_runtime_evictable()) {
        std::cerr << "[FAIL] worker-callsite non-overlap should remain runtime-evictable" << std::endl;
        return 1;
    }
    if (!case_no_active_mpu_runtime_evictable()) {
        std::cerr << "[FAIL] !active_mpu_present => runtime_evictable=true" << std::endl;
        return 1;
    }
    if (!case_gate_not_throttled_cannot_force_finalize()) {
        std::cerr << "[FAIL] gate_throttled=false => can_force_finalize=false" << std::endl;
        return 1;
    }
    if (!case_gate_throttled_without_pending_work_cannot_force_finalize()) {
        std::cerr << "[FAIL] gate_throttled=true + no pending work => can_force_finalize=false" << std::endl;
        return 1;
    }
    if (!case_pending_work_disabled_pinned_page_blocks_finalize()) {
        std::cerr << "[FAIL] allow_pending_mpu_work=false + pinned_pages=1 => can_force_finalize=false" << std::endl;
        return 1;
    }
    if (!case_pending_work_disabled_without_pins_can_force_finalize()) {
        std::cerr << "[FAIL] allow_pending_mpu_work=false + pinned_pages=0 + pending => can_force_finalize=true" << std::endl;
        return 1;
    }
    if (!case_pending_work_enabled_with_pending_parts_can_force_finalize()) {
        std::cerr << "[FAIL] allow_pending_mpu_work=true + pending_parts>0 => can_force_finalize=true" << std::endl;
        return 1;
    }
    if (!case_pending_work_enabled_with_inflight_parts_can_force_finalize()) {
        std::cerr << "[FAIL] allow_pending_mpu_work=true + inflight_parts => can_force_finalize=true" << std::endl;
        return 1;
    }
    if (!case_dirty_tail_missing_parts_work_can_force_finalize_without_pending_counters()) {
        std::cerr << "[FAIL] dirty-tail/missing-parts finalize work should remain legal even when pending counters drop to zero." << std::endl;
        return 1;
    }
    if (!case_missing_parts_work_can_force_finalize_without_dirty_or_pending_counters()) {
        std::cerr << "[FAIL] missing-parts finalize work should remain legal when dirty/pending/inflight are all zero." << std::endl;
        return 1;
    }
    if (!case_reclaimability_metadata_blocks_finalize_for_uploaded_clean()) {
        std::cerr << "[FAIL] reclaimability metadata with uploaded-clean pages must block force-finalize" << std::endl;
        return 1;
    }
    if (!case_reclaimability_metadata_blocks_finalize_for_reclaim_blocked()) {
        std::cerr << "[FAIL] reclaimability metadata with reclaim-blocked pages must block force-finalize" << std::endl;
        return 1;
    }
    if (!case_reclaimability_metadata_allows_finalize_without_visibility_proxy()) {
        std::cerr << "[FAIL] finalize legality should come from reclaimability metadata, not reader-visibility proxy" << std::endl;
        return 1;
    }
    if (!case_pressure_rescue_outcome_reports_reclaim_progress()) {
        std::cerr << "[FAIL] pressure rescue policy should emit RECLAIM when reclaim path made progress." << std::endl;
        return 1;
    }
    if (!case_pressure_rescue_outcome_reports_finalize_progress()) {
        std::cerr << "[FAIL] pressure rescue policy should emit FINALIZE when finalize path made progress." << std::endl;
        return 1;
    }
    if (!case_pressure_rescue_outcome_reports_open_when_target_reached()) {
        std::cerr << "[FAIL] pressure rescue policy should emit OPEN when free pages reached target." << std::endl;
        return 1;
    }
    if (!case_pressure_rescue_outcome_does_not_auto_open_when_gate_not_throttled_but_pressure_persists()) {
        std::cerr << "[FAIL] pressure rescue policy should not auto-emit OPEN when gate is not throttled but pressure still persists." << std::endl;
        return 1;
    }
    if (!case_pressure_rescue_outcome_reports_explicit_fail_causal_metadata()) {
        std::cerr << "[FAIL] pressure rescue policy should emit EXPLICIT_FAIL with causal metadata when lease is exhausted." << std::endl;
        return 1;
    }
    if (!case_pressure_rescue_lease_expired_marks_finalize_insufficient()) {
        std::cerr << "[FAIL] pressure rescue policy should mark finalize as insufficient after lease deadline expires." << std::endl;
        return 1;
    }
    if (!case_pressure_rescue_lease_expired_prefers_finalize_when_finalize_still_legal()) {
        std::cerr << "[FAIL] pressure rescue policy should keep FINALIZE legal after lease expiry when no finalize attempt has yet failed." << std::endl;
        return 1;
    }
    if (!case_pressure_rescue_lease_expired_after_reclaim_progress_prefers_finalize()) {
        std::cerr << "[FAIL] pressure rescue policy should prefer FINALIZE over EXPLICIT_FAIL after successful reclaim progress when finalize is now legal." << std::endl;
        return 1;
    }
    if (!case_pressure_rescue_prefill_window_defers_explicit_fail_until_lease_expiry()) {
        std::cerr << "[FAIL] pressure rescue policy should defer EXPLICIT_FAIL during prefill oversubscription until lease expires." << std::endl;
        return 1;
    }
    if (!case_pressure_rescue_prefers_finalize_when_only_dirty_tail_missing_parts_work_remains()) {
        std::cerr << "[FAIL] pressure rescue policy should emit FINALIZE when dirty-tail/missing-parts work remains with zero queue counters." << std::endl;
        return 1;
    }
    return 0;
}
