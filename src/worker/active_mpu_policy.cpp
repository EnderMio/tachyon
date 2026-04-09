#include "worker/active_mpu_policy.hpp"

#include <algorithm>
#include <limits>

namespace tachyon::worker {

namespace {

bool active_mpu_has_pending_pressure_work(const ActiveMpuPressureInputs& inputs) {
    return inputs.has_pending_mpu_part_work ||
           inputs.has_dirty_tail_or_missing_parts_work ||
           inputs.has_inflight_parts ||
           inputs.pending_parts > 0;
}

bool active_mpu_pressure_finalize_blocked_by_reclaimability(
    const ActiveMpuPressureReclaimability& reclaimability) {
    if (!reclaimability.has_reclaimability_metadata) {
        return false;
    }

    return reclaimability.reclaimable_uploaded_clean_pages > 0 ||
           reclaimability.reclaim_blocked_pages > 0;
}

bool pressure_rescue_reclaim_legal(const ActiveMpuPressureInputs& finalize_inputs) {
    if (!finalize_inputs.reclaimability.has_reclaimability_metadata) {
        return true;
    }

    return finalize_inputs.reclaimability.reclaimable_uploaded_clean_pages > 0;
}

bool pressure_rescue_lease_expired(const PressureRescuePolicyInputs& inputs) {
    return inputs.lease_deadline_ns != 0 && inputs.now_ns >= inputs.lease_deadline_ns;
}

PressureRescuePolicyDecision make_pressure_rescue_explicit_fail(
    const PressureRescuePolicyInputs& inputs,
    bool reclaim_legal,
    bool finalize_legal) {
    PressureRescuePolicyDecision decision;
    decision.outcome = PressureRescueOutcome::EXPLICIT_FAIL;
    decision.failure.reclaim_illegal = !reclaim_legal;
    decision.failure.finalize_illegal_or_insufficient =
        !finalize_legal || inputs.finalized_files > 0 ||
        inputs.reclaimed_clean_pages > 0 || inputs.reclaimed_uploaded_clean_pages > 0;
    decision.failure.reopen_impossible_within_lease = true;
    return decision;
}

}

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

    if (!active_mpu_has_pending_pressure_work(inputs)) {
        return false;
    }

    if (active_mpu_pressure_finalize_blocked_by_reclaimability(inputs.reclaimability)) {
        return false;
    }

    if (!inputs.allow_pending_mpu_work) {
        return inputs.pinned_pages == 0;
    }

    return true;
}

PressureRescuePolicyDecision active_mpu_choose_pressure_rescue_outcome(
    const PressureRescuePolicyInputs& inputs) {
    PressureRescuePolicyDecision decision;

    const bool reclaim_legal = pressure_rescue_reclaim_legal(inputs.finalize_inputs);
    const bool finalize_legal =
        active_mpu_can_force_finalize_under_pressure(inputs.finalize_inputs);
    const bool lease_expired = pressure_rescue_lease_expired(inputs);
    const bool pending_pressure_work = active_mpu_has_pending_pressure_work(inputs.finalize_inputs);
    const bool reclaim_closure_open =
        inputs.finalize_inputs.reclaimability.has_reclaimability_metadata &&
        (inputs.finalize_inputs.reclaimability.reclaimable_uploaded_clean_pages > 0 ||
         inputs.finalize_inputs.reclaimability.reclaim_blocked_pages > 0);

    if (inputs.free_pages >= inputs.target_free_pages) {
        if (inputs.reclaimed_clean_pages > 0 || inputs.reclaimed_uploaded_clean_pages > 0) {
            decision.outcome = PressureRescueOutcome::RECLAIM;
            return decision;
        }

        if (inputs.finalized_files > 0) {
            decision.outcome = PressureRescueOutcome::FINALIZE;
            return decision;
        }

        if (!pending_pressure_work && !reclaim_closure_open) {
            decision.outcome = PressureRescueOutcome::OPEN;
            return decision;
        }

        if (reclaim_legal) {
            decision.outcome = PressureRescueOutcome::RECLAIM;
            return decision;
        }

        if (finalize_legal || pending_pressure_work) {
            decision.outcome = PressureRescueOutcome::FINALIZE;
            return decision;
        }

        decision.outcome = PressureRescueOutcome::OPEN;
        return decision;
    }

    if (inputs.reclaimed_clean_pages > 0 || inputs.reclaimed_uploaded_clean_pages > 0) {
        if (lease_expired && finalize_legal) {
            decision.outcome = PressureRescueOutcome::FINALIZE;
            return decision;
        }
        decision.outcome = PressureRescueOutcome::RECLAIM;
        return decision;
    }

    if (inputs.finalized_files > 0) {
        if (lease_expired) {
            return make_pressure_rescue_explicit_fail(inputs, reclaim_legal, finalize_legal);
        }
        decision.outcome = PressureRescueOutcome::FINALIZE;
        return decision;
    }

    if (lease_expired) {
        if (finalize_legal) {
            decision.outcome = PressureRescueOutcome::FINALIZE;
            return decision;
        }

        if (reclaim_legal) {
            decision.outcome = PressureRescueOutcome::RECLAIM;
            return decision;
        }

        return make_pressure_rescue_explicit_fail(inputs, reclaim_legal, finalize_legal);
    }

    if (reclaim_legal) {
        decision.outcome = PressureRescueOutcome::RECLAIM;
        return decision;
    }

    if (finalize_legal) {
        decision.outcome = PressureRescueOutcome::FINALIZE;
        return decision;
    }

    decision.outcome = PressureRescueOutcome::OPEN;
    return decision;
}

const char* pressure_rescue_outcome_to_cstr(PressureRescueOutcome outcome) {
    switch (outcome) {
        case PressureRescueOutcome::RECLAIM:
            return "RECLAIM";
        case PressureRescueOutcome::FINALIZE:
            return "FINALIZE";
        case PressureRescueOutcome::OPEN:
            return "OPEN";
        case PressureRescueOutcome::EXPLICIT_FAIL:
            return "EXPLICIT_FAIL";
    }

    return "UNKNOWN";
}

}
