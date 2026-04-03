#include <iostream>
#include <vector>

#include "worker/active_mpu_policy.hpp"

using tachyon::worker::ActiveMpuPageVisibility;
using tachyon::worker::ActiveMpuPressureInputs;
using tachyon::worker::active_mpu_can_force_finalize_under_pressure;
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
    return 0;
}
