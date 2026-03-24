#pragma once

#include <cstdint>

namespace tachyon::worker {

struct ActiveMpuPageVisibility {
    bool active_mpu_present{false};
    bool base_object_ready{false};
    bool overlaps_uploaded_part{false};
};

struct ActiveMpuPressureInputs {
    bool gate_throttled{false};
    bool allow_pending_mpu_work{false};
    bool has_pending_mpu_part_work{false};
    bool base_object_ready{false};
    bool has_committed_parts{false};
    bool has_inflight_parts{false};
    uint32_t pending_parts{0};
    uint32_t pinned_pages{0};
};

bool active_mpu_page_must_stay_resident(const ActiveMpuPageVisibility& inputs);
bool active_mpu_page_runtime_evictable(const ActiveMpuPageVisibility& inputs);
bool active_mpu_can_force_finalize_under_pressure(const ActiveMpuPressureInputs& inputs);

}
