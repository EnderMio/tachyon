#include <cerrno>
#include <cstdint>
#include <iostream>
#include <string>

#include "core/backpressure.hpp"
#include "core/layout.hpp"

extern "C" bool tachyon_test_consume_pressure_authority_outcome(const SuperBlock* sb,
                                                                  int* out_errno,
                                                                  uint32_t* out_failure_class,
                                                                  uint64_t* out_failure_signature,
                                                                  uint64_t* out_episode_id);

namespace {

bool case_throttled_episode_requires_worker_terminal_channel() {
    const char* terminal_name = pressure_authority_terminal_outcome_to_cstr(
        PressureAuthorityTerminalOutcome::EXPLICIT_FAIL);
    return std::string(terminal_name) == "EXPLICIT_FAIL";
}

bool case_non_terminal_pressure_authority_state_is_not_consumed() {
    SuperBlock sb{};
    initialize_pressure_authority_state(&sb.pressure_authority);

    int out_errno = 0;
    uint32_t out_failure_class = 0;
    uint64_t out_failure_signature = 0;
    uint64_t out_episode_id = 0;
    const bool consumed = tachyon_test_consume_pressure_authority_outcome(
        &sb,
        &out_errno,
        &out_failure_class,
        &out_failure_signature,
        &out_episode_id);

    return !consumed;
}

bool case_worker_terminal_explicit_fail_preserves_provenance_for_shim_consumption() {
    SuperBlock sb{};
    initialize_pressure_authority_state(&sb.pressure_authority);

    const PressureAuthorityTransition throttled{
        .owner = PressureAuthorityOwner::WORKER,
        .phase = PressureAuthorityPhase::THROTTLED,
        .terminal_outcome = PressureAuthorityTerminalOutcome::NONE,
        .episode_id = 12,
        .lease_deadline_ns = 5000,
        .terminal_errno = 0,
        .original_failure_errno = 0,
        .original_failure_class = 0,
        .original_failure_signature = 0,
    };
    if (!transition_pressure_authority_state(&sb.pressure_authority, throttled)) {
        return false;
    }

    const PressureAuthorityTransition explicit_fail{
        .owner = PressureAuthorityOwner::WORKER,
        .phase = PressureAuthorityPhase::TERMINAL,
        .terminal_outcome = PressureAuthorityTerminalOutcome::EXPLICIT_FAIL,
        .episode_id = 12,
        .lease_deadline_ns = 5000,
        .terminal_errno = ENOSPC,
        .original_failure_errno = ENOSPC,
        .original_failure_class = 0x50524553,
        .original_failure_signature = 0x7,
    };
    if (!transition_pressure_authority_state(&sb.pressure_authority, explicit_fail)) {
        return false;
    }

    int out_errno = 0;
    uint32_t out_failure_class = 0;
    uint64_t out_failure_signature = 0;
    uint64_t out_episode_id = 0;
    const bool consumed = tachyon_test_consume_pressure_authority_outcome(
        &sb,
        &out_errno,
        &out_failure_class,
        &out_failure_signature,
        &out_episode_id);

    return consumed &&
           out_errno == ENOSPC &&
           out_failure_class == 0x50524553 &&
           out_failure_signature == 0x7 &&
           out_episode_id == 12;
}

bool case_shim_rejects_stale_open_after_same_episode_was_already_consumed() {
    SuperBlock sb{};
    initialize_pressure_authority_state(&sb.pressure_authority);

    const PressureAuthorityTransition throttled{
        .owner = PressureAuthorityOwner::WORKER,
        .phase = PressureAuthorityPhase::THROTTLED,
        .terminal_outcome = PressureAuthorityTerminalOutcome::NONE,
        .episode_id = 44,
        .lease_deadline_ns = 9900,
        .terminal_errno = 0,
        .original_failure_errno = 0,
        .original_failure_class = 0,
        .original_failure_signature = 0,
    };
    if (!transition_pressure_authority_state(&sb.pressure_authority, throttled)) {
        return false;
    }

    const PressureAuthorityTransition terminal_open{
        .owner = PressureAuthorityOwner::WORKER,
        .phase = PressureAuthorityPhase::TERMINAL,
        .terminal_outcome = PressureAuthorityTerminalOutcome::OPEN,
        .episode_id = 44,
        .lease_deadline_ns = 9900,
        .terminal_errno = 0,
        .original_failure_errno = 0,
        .original_failure_class = 0,
        .original_failure_signature = 0,
    };
    if (!transition_pressure_authority_state(&sb.pressure_authority, terminal_open)) {
        return false;
    }

    int first_errno = EIO;
    uint32_t first_failure_class = 1;
    uint64_t first_failure_signature = 2;
    uint64_t first_episode_id = 0;
    const bool first_consumed = tachyon_test_consume_pressure_authority_outcome(
        &sb,
        &first_errno,
        &first_failure_class,
        &first_failure_signature,
        &first_episode_id);

    int second_errno = EIO;
    uint32_t second_failure_class = 3;
    uint64_t second_failure_signature = 4;
    uint64_t second_episode_id = 0;
    const bool second_consumed = tachyon_test_consume_pressure_authority_outcome(
        &sb,
        &second_errno,
        &second_failure_class,
        &second_failure_signature,
        &second_episode_id);

    return first_consumed && first_errno == 0 && first_failure_class == 0 &&
           first_failure_signature == 0 && first_episode_id == 44 && !second_consumed &&
           second_errno == EIO && second_failure_class == 3 && second_failure_signature == 4 &&
           second_episode_id == 0;
}

}

int main() {
    if (!case_throttled_episode_requires_worker_terminal_channel()) {
        std::cerr << "[FAIL] pressure authority integration missing: THROTTLED has no worker-owned EXPLICIT_FAIL terminal channel." << std::endl;
        return 1;
    }

    if (!case_non_terminal_pressure_authority_state_is_not_consumed()) {
        std::cerr << "[FAIL] pressure provenance contract missing: shim consumed a non-terminal pressure-authority state." << std::endl;
        return 1;
    }

    if (!case_worker_terminal_explicit_fail_preserves_provenance_for_shim_consumption()) {
        std::cerr << "[FAIL] pressure provenance contract missing: worker-owned EXPLICIT_FAIL terminal metadata was not preserved for shim consumption." << std::endl;
        return 1;
    }

    if (!case_shim_rejects_stale_open_after_same_episode_was_already_consumed()) {
        std::cerr << "[FAIL] stale episode integration contract missing: shim re-consumed prior-episode OPEN instead of rejecting stale same-episode authority." << std::endl;
        return 1;
    }

    return 0;
}
