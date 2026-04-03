#pragma once

#include <cstdint>
#include <vector>

namespace tachyon::worker {

struct ActiveMpuPageVisibility {
    bool active_mpu_present{false};
    bool overlaps_uploaded_part{false};
};

struct ActiveMpuPressureInputs {
    bool gate_throttled{false};
    bool allow_pending_mpu_work{false};
    bool has_pending_mpu_part_work{false};
    bool has_inflight_parts{false};
    uint32_t pending_parts{0};
    uint32_t pinned_pages{0};
};

bool active_mpu_page_must_stay_resident(const ActiveMpuPageVisibility& inputs);
bool active_mpu_page_runtime_evictable(const ActiveMpuPageVisibility& inputs);
bool active_mpu_page_overlaps_committed_parts(uint64_t file_offset,
                                              uint64_t data_len,
                                              uint64_t part_size,
                                              const std::vector<bool>& committed_parts);
bool active_mpu_can_force_finalize_under_pressure(const ActiveMpuPressureInputs& inputs);

}
