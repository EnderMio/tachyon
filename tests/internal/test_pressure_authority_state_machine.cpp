#include <cerrno>
#include <iostream>
#include <string>

#include "core/backpressure.hpp"

namespace {

bool case_pressure_authority_contract_names_explicit_fail_terminal_outcome() {
    return std::string(pressure_authority_terminal_outcome_to_cstr(
                           PressureAuthorityTerminalOutcome::EXPLICIT_FAIL)) == "EXPLICIT_FAIL";
}

bool case_illegal_terminal_transition_requires_worker_owned_throttled_episode() {
    SuperBlock sb{};
    initialize_pressure_authority_state(&sb.pressure_authority);

    const PressureAuthorityTransition illegal_terminal{
        .owner = PressureAuthorityOwner::WORKER,
        .phase = PressureAuthorityPhase::TERMINAL,
        .terminal_outcome = PressureAuthorityTerminalOutcome::EXPLICIT_FAIL,
        .episode_id = 1,
        .lease_deadline_ns = 101,
        .terminal_errno = ETIMEDOUT,
        .original_failure_errno = ETIMEDOUT,
        .original_failure_class = 7,
        .original_failure_signature = 0xABCDEFULL,
    };

    return !transition_pressure_authority_state(&sb.pressure_authority, illegal_terminal);
}

bool case_terminal_explicit_fail_preserves_worker_failure_metadata() {
    SuperBlock sb{};
    initialize_pressure_authority_state(&sb.pressure_authority);

    const PressureAuthorityTransition throttled{
        .owner = PressureAuthorityOwner::WORKER,
        .phase = PressureAuthorityPhase::THROTTLED,
        .terminal_outcome = PressureAuthorityTerminalOutcome::NONE,
        .episode_id = 1,
        .lease_deadline_ns = 424242ULL,
        .terminal_errno = 0,
        .original_failure_errno = 0,
        .original_failure_class = 0,
        .original_failure_signature = 0,
    };
    if (!transition_pressure_authority_state(&sb.pressure_authority, throttled)) {
        return false;
    }

    const PressureAuthoritySnapshot pending_snapshot = read_pressure_authority_snapshot(&sb);
    if (pressure_authority_has_terminal_outcome(pending_snapshot)) {
        return false;
    }

    const PressureAuthorityTransition explicit_fail{
        .owner = PressureAuthorityOwner::WORKER,
        .phase = PressureAuthorityPhase::TERMINAL,
        .terminal_outcome = PressureAuthorityTerminalOutcome::EXPLICIT_FAIL,
        .episode_id = 1,
        .lease_deadline_ns = 424242ULL,
        .terminal_errno = ETIMEDOUT,
        .original_failure_errno = ETIMEDOUT,
        .original_failure_class = 7,
        .original_failure_signature = 0x1234ULL,
    };
    if (!transition_pressure_authority_state(&sb.pressure_authority, explicit_fail)) {
        return false;
    }

    const PressureAuthoritySnapshot snapshot = read_pressure_authority_snapshot(&sb);
    if (snapshot.owner != PressureAuthorityOwner::WORKER ||
        snapshot.phase != PressureAuthorityPhase::TERMINAL ||
        snapshot.terminal_outcome != PressureAuthorityTerminalOutcome::EXPLICIT_FAIL ||
        snapshot.episode_id != 1 || snapshot.lease_deadline_ns != 424242ULL ||
        snapshot.terminal_errno != ETIMEDOUT ||
        snapshot.original_failure_errno != ETIMEDOUT ||
        snapshot.original_failure_class != 7 ||
        snapshot.original_failure_signature != 0x1234ULL) {
        return false;
    }

    return pressure_authority_has_terminal_outcome(snapshot);
}

bool case_terminal_open_requires_fresh_episode_not_terminal_bit_only() {
    SuperBlock sb{};
    initialize_pressure_authority_state(&sb.pressure_authority);

    const PressureAuthorityTransition throttled{
        .owner = PressureAuthorityOwner::WORKER,
        .phase = PressureAuthorityPhase::THROTTLED,
        .terminal_outcome = PressureAuthorityTerminalOutcome::NONE,
        .episode_id = 9,
        .lease_deadline_ns = 9000,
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
        .episode_id = 9,
        .lease_deadline_ns = 9000,
        .terminal_errno = 0,
        .original_failure_errno = 0,
        .original_failure_class = 0,
        .original_failure_signature = 0,
    };
    if (!transition_pressure_authority_state(&sb.pressure_authority, terminal_open)) {
        return false;
    }

    const PressureAuthoritySnapshot snapshot = read_pressure_authority_snapshot(&sb);
    return pressure_authority_has_terminal_outcome(snapshot) &&
           snapshot.owner == PressureAuthorityOwner::WORKER &&
           snapshot.phase == PressureAuthorityPhase::TERMINAL &&
           snapshot.terminal_outcome == PressureAuthorityTerminalOutcome::OPEN &&
           snapshot.episode_id == 9 && snapshot.lease_deadline_ns == 9000 &&
           snapshot.terminal_errno == 0 && snapshot.original_failure_errno == 0 &&
           snapshot.original_failure_class == 0 && snapshot.original_failure_signature == 0;
}

bool case_throttled_episode_can_extend_its_lease_without_opening_new_episode() {
    SuperBlock sb{};
    initialize_pressure_authority_state(&sb.pressure_authority);

    const PressureAuthorityTransition throttled{
        .owner = PressureAuthorityOwner::WORKER,
        .phase = PressureAuthorityPhase::THROTTLED,
        .terminal_outcome = PressureAuthorityTerminalOutcome::NONE,
        .episode_id = 2,
        .lease_deadline_ns = 1000,
        .terminal_errno = 0,
        .original_failure_errno = 0,
        .original_failure_class = 0,
        .original_failure_signature = 0,
    };
    if (!transition_pressure_authority_state(&sb.pressure_authority, throttled)) {
        return false;
    }

    const PressureAuthorityTransition renewed{
        .owner = PressureAuthorityOwner::WORKER,
        .phase = PressureAuthorityPhase::THROTTLED,
        .terminal_outcome = PressureAuthorityTerminalOutcome::NONE,
        .episode_id = 2,
        .lease_deadline_ns = 2000,
        .terminal_errno = 0,
        .original_failure_errno = 0,
        .original_failure_class = 0,
        .original_failure_signature = 0,
    };
    if (!transition_pressure_authority_state(&sb.pressure_authority, renewed)) {
        return false;
    }

    const PressureAuthoritySnapshot snapshot = read_pressure_authority_snapshot(&sb);
    return snapshot.owner == PressureAuthorityOwner::WORKER &&
           snapshot.phase == PressureAuthorityPhase::THROTTLED &&
           snapshot.terminal_outcome == PressureAuthorityTerminalOutcome::NONE &&
           snapshot.episode_id == 2 &&
           snapshot.lease_deadline_ns == 2000;
}

}

int main() {
    if (!case_throttled_episode_can_extend_its_lease_without_opening_new_episode()) {
        std::cerr << "[FAIL] pressure authority lease contract missing: worker could not renew the lease for an in-flight THROTTLED episode." << std::endl;
        return 1;
    }

    if (!case_terminal_open_requires_fresh_episode_not_terminal_bit_only()) {
        std::cerr << "[FAIL] pressure authority state machine contract missing: worker-owned OPEN terminal snapshot did not preserve same-episode zero-provenance metadata for shim freshness checks." << std::endl;
        return 1;
    }

    if (!case_pressure_authority_contract_names_explicit_fail_terminal_outcome()) {
        std::cerr << "[FAIL] pressure authority contract missing: THROTTLED episode has no EXPLICIT_FAIL terminal outcome." << std::endl;
        return 1;
    }

    if (!case_illegal_terminal_transition_requires_worker_owned_throttled_episode()) {
        std::cerr << "[FAIL] pressure authority transition contract missing: terminal outcome was accepted without a worker-owned THROTTLED episode." << std::endl;
        return 1;
    }

    if (!case_terminal_explicit_fail_preserves_worker_failure_metadata()) {
        std::cerr << "[FAIL] pressure authority metadata contract missing: EXPLICIT_FAIL did not preserve worker-owned failure provenance." << std::endl;
        return 1;
    }

    return 0;
}
