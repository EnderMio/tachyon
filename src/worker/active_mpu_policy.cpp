#include "worker/active_mpu_policy.hpp"

#include <algorithm>
#include <limits>

namespace tachyon::worker {

bool active_mpu_page_must_stay_resident(const ActiveMpuPageVisibility& inputs) {
    return inputs.active_mpu_present && inputs.overlaps_uploaded_part;
}

bool active_mpu_page_runtime_evictable(const ActiveMpuPageVisibility& inputs) {
    return !active_mpu_page_must_stay_resident(inputs);
}

bool active_mpu_page_overlaps_committed_parts(uint64_t file_offset,
                                              uint64_t data_len,
                                              uint64_t part_size,
                                              const std::vector<bool>& committed_parts) {
    if (part_size == 0 || data_len == 0 || committed_parts.empty()) {
        return false;
    }
    if (file_offset > (std::numeric_limits<uint64_t>::max() - data_len)) {
        return true;
    }

    const uint64_t range_end = file_offset + data_len - 1;
    const uint64_t first_part_idx = file_offset / part_size;
    const uint64_t last_part_idx = range_end / part_size;
    if (first_part_idx >= committed_parts.size()) {
        return false;
    }

    const uint64_t last_in_bounds =
        std::min<uint64_t>(last_part_idx, static_cast<uint64_t>(committed_parts.size() - 1));
    for (uint64_t idx = first_part_idx; idx <= last_in_bounds; ++idx) {
        if (committed_parts[static_cast<size_t>(idx)]) {
            return true;
        }
    }
    return false;
}

bool active_mpu_can_force_finalize_under_pressure(const ActiveMpuPressureInputs& inputs) {
    if (!inputs.gate_throttled) {
        return false;
    }

    const bool has_pending_mpu_work = inputs.has_pending_mpu_part_work ||
                                      inputs.has_inflight_parts ||
                                      inputs.pending_parts > 0;
    if (!has_pending_mpu_work) {
        return false;
    }

    if (!inputs.allow_pending_mpu_work) {
        return inputs.pinned_pages == 0;
    }

    return true;
}

}
