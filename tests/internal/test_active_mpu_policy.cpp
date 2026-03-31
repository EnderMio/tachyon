#include <iostream>

#include "worker/active_mpu_policy.hpp"

using tachyon::worker::ActiveMpuPageVisibility;
using tachyon::worker::ActiveMpuPressureInputs;
using tachyon::worker::active_mpu_can_force_finalize_under_pressure;
using tachyon::worker::active_mpu_page_must_stay_resident;
using tachyon::worker::active_mpu_page_runtime_evictable;

bool case_active_overlap_not_base_ready_must_stay_resident() {
    return active_mpu_page_must_stay_resident({
        .active_mpu_present = true,
        .base_object_ready = false,
        .overlaps_uploaded_part = true,
    });
}

bool case_active_base_ready_overlap_not_runtime_evictable() {
    return !active_mpu_page_runtime_evictable({
        .active_mpu_present = true,
        .base_object_ready = true,
        .overlaps_uploaded_part = true,
    });
}

bool case_no_active_mpu_runtime_evictable() {
    return active_mpu_page_runtime_evictable({
        .active_mpu_present = false,
        .base_object_ready = false,
        .overlaps_uploaded_part = true,
    });
}

bool case_active_base_ready_non_overlap_runtime_evictable() {
    return active_mpu_page_runtime_evictable({
        .active_mpu_present = true,
        .base_object_ready = true,
        .overlaps_uploaded_part = false,
    });
}

bool case_gate_not_throttled_cannot_force_finalize() {
    return !active_mpu_can_force_finalize_under_pressure({
        .gate_throttled = false,
        .allow_pending_mpu_work = true,
        .has_pending_mpu_part_work = true,
        .base_object_ready = false,
        .has_committed_parts = true,
        .has_inflight_parts = true,
        .pending_parts = 1,
        .pinned_pages = 0,
    });
}

bool case_gate_throttled_base_ready_no_finalize_motive_cannot_force_finalize() {
    return !active_mpu_can_force_finalize_under_pressure({
        .gate_throttled = true,
        .allow_pending_mpu_work = true,
        .has_pending_mpu_part_work = false,
        .base_object_ready = true,
        .has_committed_parts = false,
        .has_inflight_parts = false,
        .pending_parts = 0,
        .pinned_pages = 0,
    });
}

bool case_pending_work_disabled_pinned_page_blocks_finalize() {
    return !active_mpu_can_force_finalize_under_pressure({
        .gate_throttled = true,
        .allow_pending_mpu_work = false,
        .has_pending_mpu_part_work = false,
        .base_object_ready = false,
        .has_committed_parts = true,
        .has_inflight_parts = false,
        .pending_parts = 0,
        .pinned_pages = 1,
    });
}

bool case_pending_work_enabled_two_pins_without_pending_or_inflight_blocks_finalize() {
    return !active_mpu_can_force_finalize_under_pressure({
        .gate_throttled = true,
        .allow_pending_mpu_work = true,
        .has_pending_mpu_part_work = false,
        .base_object_ready = false,
        .has_committed_parts = true,
        .has_inflight_parts = false,
        .pending_parts = 0,
        .pinned_pages = 2,
    });
}

bool case_pending_work_enabled_one_pin_with_committed_parts_can_force_finalize() {
    return active_mpu_can_force_finalize_under_pressure({
        .gate_throttled = true,
        .allow_pending_mpu_work = true,
        .has_pending_mpu_part_work = false,
        .base_object_ready = false,
        .has_committed_parts = true,
        .has_inflight_parts = false,
        .pending_parts = 0,
        .pinned_pages = 1,
    });
}

bool case_pending_work_enabled_one_pin_with_pending_parts_can_force_finalize() {
    return active_mpu_can_force_finalize_under_pressure({
        .gate_throttled = true,
        .allow_pending_mpu_work = true,
        .has_pending_mpu_part_work = false,
        .base_object_ready = true,
        .has_committed_parts = false,
        .has_inflight_parts = false,
        .pending_parts = 1,
        .pinned_pages = 1,
    });
}

bool case_pending_parts_can_force_finalize_even_with_two_pins() {
    return active_mpu_can_force_finalize_under_pressure({
        .gate_throttled = true,
        .allow_pending_mpu_work = true,
        .has_pending_mpu_part_work = false,
        .base_object_ready = true,
        .has_committed_parts = false,
        .has_inflight_parts = false,
        .pending_parts = 1,
        .pinned_pages = 2,
    });
}

bool case_pending_mpu_part_work_can_force_finalize_even_with_two_pins() {
    return active_mpu_can_force_finalize_under_pressure({
        .gate_throttled = true,
        .allow_pending_mpu_work = true,
        .has_pending_mpu_part_work = true,
        .base_object_ready = false,
        .has_committed_parts = false,
        .has_inflight_parts = false,
        .pending_parts = 0,
        .pinned_pages = 2,
    });
}

int main() {
    if (!case_active_overlap_not_base_ready_must_stay_resident()) {
        std::cerr << "[FAIL] active + overlap + !base_ready => must_stay_resident=true" << std::endl;
        return 1;
    }
    if (!case_active_base_ready_overlap_not_runtime_evictable()) {
        std::cerr << "[FAIL] active + base_ready + overlap => runtime_evictable=false" << std::endl;
        return 1;
    }
    if (!case_no_active_mpu_runtime_evictable()) {
        std::cerr << "[FAIL] !active_mpu_present => runtime_evictable=true" << std::endl;
        return 1;
    }
    if (!case_active_base_ready_non_overlap_runtime_evictable()) {
        std::cerr << "[FAIL] active + base_ready + !overlap => runtime_evictable=true" << std::endl;
        return 1;
    }
    if (!case_gate_not_throttled_cannot_force_finalize()) {
        std::cerr << "[FAIL] gate_throttled=false => can_force_finalize=false" << std::endl;
        return 1;
    }
    if (!case_gate_throttled_base_ready_no_finalize_motive_cannot_force_finalize()) {
        std::cerr << "[FAIL] gate_throttled=true + base_ready=true + no committed/inflight/pending => can_force_finalize=false" << std::endl;
        return 1;
    }
    if (!case_pending_work_disabled_pinned_page_blocks_finalize()) {
        std::cerr << "[FAIL] allow_pending_mpu_work=false + pinned_pages=1 => can_force_finalize=false" << std::endl;
        return 1;
    }
    if (!case_pending_work_enabled_two_pins_without_pending_or_inflight_blocks_finalize()) {
        std::cerr << "[FAIL] allow_pending_mpu_work=true + pinned_pages=2 + no pending/inflight => can_force_finalize=false" << std::endl;
        return 1;
    }
    if (!case_pending_work_enabled_one_pin_with_committed_parts_can_force_finalize()) {
        std::cerr << "[FAIL] allow_pending_mpu_work=true + pinned_pages=1 + has_committed_parts=true => can_force_finalize=true" << std::endl;
        return 1;
    }
    if (!case_pending_work_enabled_one_pin_with_pending_parts_can_force_finalize()) {
        std::cerr << "[FAIL] allow_pending_mpu_work=true + pinned_pages=1 + pending_parts>0 => can_force_finalize=true" << std::endl;
        return 1;
    }
    if (!case_pending_parts_can_force_finalize_even_with_two_pins()) {
        std::cerr << "[FAIL] allow_pending_mpu_work=true + pending_parts>0 + pinned_pages=2 => can_force_finalize=true" << std::endl;
        return 1;
    }
    if (!case_pending_mpu_part_work_can_force_finalize_even_with_two_pins()) {
        std::cerr << "[FAIL] allow_pending_mpu_work=true + has_pending_mpu_part_work=true + pinned_pages=2 => can_force_finalize=true" << std::endl;
        return 1;
    }
    return 0;
}
