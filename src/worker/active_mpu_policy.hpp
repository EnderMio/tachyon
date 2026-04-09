#pragma once

#include <cstdint>
#include <vector>

namespace tachyon::worker {

struct ActiveMpuPageVisibility {
    bool active_mpu_present{false};
    bool overlaps_uploaded_part{false};
};

struct ActiveMpuPressureReclaimability {
    bool has_reclaimability_metadata{false};
    uint32_t reader_visible_extents{0};
    uint32_t active_mpu_non_visible_extents{0};
    uint32_t reclaimable_uploaded_clean_pages{0};
    uint32_t reclaim_blocked_pages{0};
};

struct ActiveMpuPressureInputs {
    bool gate_throttled{false};
    bool allow_pending_mpu_work{false};
    bool has_pending_mpu_part_work{false};
    bool has_dirty_tail_or_missing_parts_work{false};
    bool has_inflight_parts{false};
    uint32_t pending_parts{0};
    uint32_t pinned_pages{0};
    ActiveMpuPressureReclaimability reclaimability{};
};

enum class PressureRescueOutcome : uint32_t {
    RECLAIM = 0,
    FINALIZE = 1,
    OPEN = 2,
    EXPLICIT_FAIL = 3,
};

struct PressureRescueFailureMetadata {
    bool reclaim_illegal{false};
    bool finalize_illegal_or_insufficient{false};
    bool reopen_impossible_within_lease{false};
};

struct PressureRescuePolicyInputs {
    bool gate_throttled{false};
    uint32_t free_pages{0};
    uint32_t target_free_pages{0};
    uint32_t reclaimed_clean_pages{0};
    uint32_t reclaimed_uploaded_clean_pages{0};
    uint32_t finalized_files{0};
    uint64_t now_ns{0};
    uint64_t lease_deadline_ns{0};
    ActiveMpuPressureInputs finalize_inputs{};
};

struct PressureRescuePolicyDecision {
    PressureRescueOutcome outcome{PressureRescueOutcome::OPEN};
    PressureRescueFailureMetadata failure{};
};

bool active_mpu_page_must_stay_resident(const ActiveMpuPageVisibility& inputs);
bool active_mpu_page_runtime_evictable(const ActiveMpuPageVisibility& inputs);
bool active_mpu_page_overlaps_committed_parts(uint64_t file_offset,
                                              uint64_t data_len,
                                              uint64_t part_size,
                                              const std::vector<bool>& committed_parts);
bool active_mpu_can_force_finalize_under_pressure(const ActiveMpuPressureInputs& inputs);
PressureRescuePolicyDecision active_mpu_choose_pressure_rescue_outcome(
    const PressureRescuePolicyInputs& inputs);
const char* pressure_rescue_outcome_to_cstr(PressureRescueOutcome outcome);

}
