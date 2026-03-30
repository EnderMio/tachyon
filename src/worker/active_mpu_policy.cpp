#include "worker/active_mpu_policy.hpp"

namespace tachyon::worker {

bool active_mpu_page_must_stay_resident(const ActiveMpuPageVisibility& inputs) {
    return inputs.active_mpu_present &&
           inputs.overlaps_uploaded_part &&
           !inputs.base_object_ready;
}

bool active_mpu_page_runtime_evictable(const ActiveMpuPageVisibility& inputs) {
    if (!inputs.active_mpu_present) {
        return true;
    }
    if (!inputs.base_object_ready) {
        return false;
    }
    return !inputs.overlaps_uploaded_part;
}

bool active_mpu_can_force_finalize_under_pressure(const ActiveMpuPressureInputs& inputs) {
    if (!inputs.gate_throttled) {
        return false;
    }

    const bool needs_finalize = !inputs.base_object_ready ||
                                 inputs.has_committed_parts ||
                                 inputs.has_inflight_parts ||
                                 inputs.pending_parts > 0 ||
                                 inputs.has_pending_mpu_part_work;
    if (!needs_finalize) {
        return false;
    }

    if (!inputs.allow_pending_mpu_work) {
        return inputs.pinned_pages == 0;
    }

    return inputs.pinned_pages <= 1 ||
           inputs.pending_parts > 0 ||
           inputs.has_inflight_parts ||
           inputs.has_pending_mpu_part_work;
}

}
