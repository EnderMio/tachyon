#include <iostream>

#include "worker/active_mpu_policy.hpp"

using tachyon::worker::ActiveMpuPageVisibility;
using tachyon::worker::ActiveMpuPressureInputs;
using tachyon::worker::active_mpu_can_force_finalize_under_pressure;
using tachyon::worker::active_mpu_page_must_stay_resident;
using tachyon::worker::active_mpu_page_runtime_evictable;

bool forbids_reclaim_before_base_object_visibility() {
    return active_mpu_page_must_stay_resident({
        .active_mpu_present = true,
        .base_object_ready = false,
        .overlaps_uploaded_part = true,
    });
}

bool forbids_runtime_evict_for_overlap_with_committed_part() {
    return !active_mpu_page_runtime_evictable({
        .active_mpu_present = true,
        .base_object_ready = true,
        .overlaps_uploaded_part = true,
    });
}

bool allows_pressure_finalize_only_for_narrow_escape_hatch() {
    const bool narrow_escape_allowed = active_mpu_can_force_finalize_under_pressure({
        .gate_throttled = true,
        .allow_pending_mpu_work = true,
        .has_pending_mpu_part_work = false,
        .has_committed_parts = true,
        .has_inflight_parts = false,
        .pending_parts = 0,
        .pinned_pages = 1,
    });

    const bool broad_escape_blocked = !active_mpu_can_force_finalize_under_pressure({
        .gate_throttled = true,
        .allow_pending_mpu_work = false,
        .has_pending_mpu_part_work = false,
        .has_committed_parts = true,
        .has_inflight_parts = false,
        .pending_parts = 0,
        .pinned_pages = 1,
    });

    return narrow_escape_allowed && broad_escape_blocked;
}

int main() {
    if (!forbids_reclaim_before_base_object_visibility()) {
        std::cerr << "[FAIL] active MPU uploaded-part pages must stay resident before base object visibility." << std::endl;
        return 1;
    }
    if (!forbids_runtime_evict_for_overlap_with_committed_part()) {
        std::cerr << "[FAIL] overlapping uploaded-part pages must not be runtime-evictable." << std::endl;
        return 1;
    }
    if (!allows_pressure_finalize_only_for_narrow_escape_hatch()) {
        std::cerr << "[FAIL] throttled pressure finalize must stay limited to the narrow escape hatch." << std::endl;
        return 1;
    }
    return 0;
}
