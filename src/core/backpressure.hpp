#pragma once

#include <algorithm>
#include <chrono>
#include <climits>
#include <cstdint>
#include <thread>

#ifdef __linux__
#include <linux/futex.h>
#include <sys/syscall.h>
#include <unistd.h>
#endif

#include "core/layout.hpp"

struct BackpressureSnapshot {
    uint32_t high_watermark_pages;
    uint32_t low_watermark_pages;
    BackpressureGateState gate_state;
};

struct PressureAuthoritySnapshot {
    uint32_t transition_seq = 0;
    PressureAuthorityOwner owner = PressureAuthorityOwner::NONE;
    PressureAuthorityPhase phase = PressureAuthorityPhase::IDLE;
    PressureAuthorityTerminalOutcome terminal_outcome = PressureAuthorityTerminalOutcome::NONE;
    uint64_t episode_id = 0;
    uint64_t lease_deadline_ns = 0;
    int32_t terminal_errno = 0;
    int32_t original_failure_errno = 0;
    uint32_t original_failure_class = 0;
    uint64_t original_failure_signature = 0;
};

struct PressureAuthorityTransition {
    PressureAuthorityOwner owner = PressureAuthorityOwner::NONE;
    PressureAuthorityPhase phase = PressureAuthorityPhase::IDLE;
    PressureAuthorityTerminalOutcome terminal_outcome = PressureAuthorityTerminalOutcome::NONE;
    uint64_t episode_id = 0;
    uint64_t lease_deadline_ns = 0;
    int32_t terminal_errno = 0;
    int32_t original_failure_errno = 0;
    uint32_t original_failure_class = 0;
    uint64_t original_failure_signature = 0;
};

inline BackpressureSnapshot read_backpressure_snapshot(const SuperBlock* sb) {
    if (!sb) {
        return {
            0,
            0,
            BackpressureGateState::DISABLED,
        };
    }

    return {
        sb->backpressure_high_watermark_pages.load(std::memory_order_acquire),
        sb->backpressure_low_watermark_pages.load(std::memory_order_acquire),
        sb->backpressure_gate_state.load(std::memory_order_acquire),
    };
}

inline const char* backpressure_gate_state_to_cstr(BackpressureGateState state) {
    switch (state) {
        case BackpressureGateState::DISABLED:
            return "DISABLED";
        case BackpressureGateState::OPEN:
            return "OPEN";
        case BackpressureGateState::THROTTLED:
            return "THROTTLED";
        default:
            return "INVALID";
    }
}

inline const char* pressure_authority_owner_to_cstr(PressureAuthorityOwner owner) {
    switch (owner) {
        case PressureAuthorityOwner::NONE:
            return "NONE";
        case PressureAuthorityOwner::WORKER:
            return "WORKER";
        default:
            return "INVALID";
    }
}

inline const char* pressure_authority_phase_to_cstr(PressureAuthorityPhase phase) {
    switch (phase) {
        case PressureAuthorityPhase::IDLE:
            return "IDLE";
        case PressureAuthorityPhase::THROTTLED:
            return "THROTTLED";
        case PressureAuthorityPhase::TERMINAL:
            return "TERMINAL";
        default:
            return "INVALID";
    }
}

inline const char* pressure_authority_terminal_outcome_to_cstr(
    PressureAuthorityTerminalOutcome outcome) {
    switch (outcome) {
        case PressureAuthorityTerminalOutcome::NONE:
            return "NONE";
        case PressureAuthorityTerminalOutcome::OPEN:
            return "OPEN";
        case PressureAuthorityTerminalOutcome::EXPLICIT_FAIL:
            return "EXPLICIT_FAIL";
        default:
            return "INVALID";
    }
}

inline void initialize_pressure_authority_state(PressureAuthorityState* state) {
    if (!state) {
        return;
    }

    state->transition_seq.store(0, std::memory_order_relaxed);
    state->owner.store(PressureAuthorityOwner::NONE, std::memory_order_relaxed);
    state->phase.store(PressureAuthorityPhase::IDLE, std::memory_order_relaxed);
    state->terminal_outcome.store(PressureAuthorityTerminalOutcome::NONE, std::memory_order_relaxed);
    state->episode_id.store(0, std::memory_order_relaxed);
    state->lease_deadline_ns.store(0, std::memory_order_relaxed);
    state->terminal_errno.store(0, std::memory_order_relaxed);
    state->original_failure_errno.store(0, std::memory_order_relaxed);
    state->original_failure_class.store(0, std::memory_order_relaxed);
    state->reserved0 = 0;
    state->original_failure_signature.store(0, std::memory_order_relaxed);
}

inline PressureAuthoritySnapshot read_pressure_authority_snapshot(const PressureAuthorityState* state) {
    PressureAuthoritySnapshot snapshot;
    if (!state) {
        return snapshot;
    }

    while (true) {
        const uint32_t begin_seq = state->transition_seq.load(std::memory_order_acquire);
        if ((begin_seq & 1U) != 0U) {
            std::this_thread::yield();
            continue;
        }

        snapshot.transition_seq = begin_seq;
        snapshot.owner = state->owner.load(std::memory_order_acquire);
        snapshot.phase = state->phase.load(std::memory_order_acquire);
        snapshot.terminal_outcome = state->terminal_outcome.load(std::memory_order_acquire);
        snapshot.episode_id = state->episode_id.load(std::memory_order_acquire);
        snapshot.lease_deadline_ns = state->lease_deadline_ns.load(std::memory_order_acquire);
        snapshot.terminal_errno = state->terminal_errno.load(std::memory_order_acquire);
        snapshot.original_failure_errno =
            state->original_failure_errno.load(std::memory_order_acquire);
        snapshot.original_failure_class =
            state->original_failure_class.load(std::memory_order_acquire);
        snapshot.original_failure_signature =
            state->original_failure_signature.load(std::memory_order_acquire);

        const uint32_t end_seq = state->transition_seq.load(std::memory_order_acquire);
        if (begin_seq == end_seq && (end_seq & 1U) == 0U) {
            snapshot.transition_seq = end_seq;
            return snapshot;
        }
    }
}

inline PressureAuthoritySnapshot read_pressure_authority_snapshot(const SuperBlock* sb) {
    return sb ? read_pressure_authority_snapshot(&sb->pressure_authority)
              : PressureAuthoritySnapshot{};
}

inline bool pressure_authority_has_terminal_outcome(const PressureAuthoritySnapshot& snapshot) {
    return snapshot.phase == PressureAuthorityPhase::TERMINAL &&
           snapshot.terminal_outcome != PressureAuthorityTerminalOutcome::NONE;
}

inline bool pressure_authority_has_failure_provenance(const PressureAuthorityTransition& transition) {
    return transition.terminal_errno != 0 || transition.original_failure_errno != 0 ||
           transition.original_failure_class != 0 ||
           transition.original_failure_signature != 0;
}

inline bool pressure_authority_transition_is_valid(const PressureAuthoritySnapshot& current,
                                                   const PressureAuthorityTransition& next) {
    if (next.owner != PressureAuthorityOwner::WORKER) {
        return false;
    }

    switch (next.phase) {
        case PressureAuthorityPhase::IDLE:
            return false;
        case PressureAuthorityPhase::THROTTLED:
            if (next.terminal_outcome != PressureAuthorityTerminalOutcome::NONE ||
                next.terminal_errno != 0 ||
                next.original_failure_errno != 0 ||
                next.original_failure_class != 0 ||
                next.original_failure_signature != 0 ||
                next.lease_deadline_ns == 0) {
                return false;
            }
            if (current.phase == PressureAuthorityPhase::THROTTLED) {
                return next.episode_id == current.episode_id &&
                       next.lease_deadline_ns > current.lease_deadline_ns;
            }
            if (next.episode_id <= current.episode_id) {
                return false;
            }
            return current.phase == PressureAuthorityPhase::IDLE ||
                   current.phase == PressureAuthorityPhase::TERMINAL;
        case PressureAuthorityPhase::TERMINAL:
            if (current.phase != PressureAuthorityPhase::THROTTLED ||
                next.episode_id != current.episode_id ||
                next.terminal_outcome == PressureAuthorityTerminalOutcome::NONE) {
                return false;
            }
            if (next.terminal_outcome == PressureAuthorityTerminalOutcome::OPEN) {
                return next.terminal_errno == 0 && next.original_failure_errno == 0 &&
                       next.original_failure_class == 0 &&
                       next.original_failure_signature == 0;
            }
            return pressure_authority_has_failure_provenance(next);
    }

    return false;
}

inline bool transition_pressure_authority_state(PressureAuthorityState* state,
                                                const PressureAuthorityTransition& transition) {
    if (!state) {
        return false;
    }

    const PressureAuthoritySnapshot current = read_pressure_authority_snapshot(state);
    if (!pressure_authority_transition_is_valid(current, transition)) {
        return false;
    }

    uint32_t begin_seq = state->transition_seq.load(std::memory_order_relaxed);
    if ((begin_seq & 1U) != 0U) {
        begin_seq += 1U;
    }

    state->transition_seq.store(begin_seq + 1U, std::memory_order_release);
    state->owner.store(transition.owner, std::memory_order_release);
    state->episode_id.store(transition.episode_id, std::memory_order_release);
    state->lease_deadline_ns.store(transition.lease_deadline_ns, std::memory_order_release);
    state->terminal_errno.store(transition.terminal_errno, std::memory_order_release);
    state->original_failure_errno.store(transition.original_failure_errno,
                                        std::memory_order_release);
    state->original_failure_class.store(transition.original_failure_class,
                                        std::memory_order_release);
    state->original_failure_signature.store(transition.original_failure_signature,
                                            std::memory_order_release);
    state->terminal_outcome.store(transition.terminal_outcome, std::memory_order_release);
    state->phase.store(transition.phase, std::memory_order_release);
    state->transition_seq.store(begin_seq + 2U, std::memory_order_release);
    return true;
}

inline bool transition_pressure_authority_state(SuperBlock* sb,
                                                const PressureAuthorityTransition& transition) {
    return sb ? transition_pressure_authority_state(&sb->pressure_authority, transition) : false;
}

inline uint32_t read_backpressure_wakeup_seq(const SuperBlock* sb) {
    if (!sb) {
        return 0;
    }
    return sb->backpressure_wakeup_seq.load(std::memory_order_acquire);
}

inline uint32_t notify_backpressure_waiters(SuperBlock* sb) {
    if (!sb) {
        return 0;
    }

    const uint32_t next_seq =
        sb->backpressure_wakeup_seq.fetch_add(1, std::memory_order_acq_rel) + 1;
#ifdef __linux__
    auto* futex_addr = reinterpret_cast<uint32_t*>(&sb->backpressure_wakeup_seq);
    (void)::syscall(SYS_futex, futex_addr, FUTEX_WAKE, INT_MAX, nullptr, nullptr, 0);
#endif
    sb->backpressure_wakeup_seq.notify_all();
    return next_seq;
}

inline bool wait_for_backpressure_wakeup(SuperBlock* sb,
                                         uint32_t observed_seq,
                                         std::chrono::milliseconds wait_timeout) {
    if (!sb || wait_timeout <= std::chrono::milliseconds(0)) {
        return false;
    }

    if (sb->backpressure_wakeup_seq.load(std::memory_order_acquire) != observed_seq) {
        return true;
    }

#ifdef __linux__
    const auto timeout_ns = std::chrono::duration_cast<std::chrono::nanoseconds>(wait_timeout);
    timespec ts{};
    ts.tv_sec = static_cast<time_t>(timeout_ns.count() / 1000000000LL);
    ts.tv_nsec = static_cast<long>(timeout_ns.count() % 1000000000LL);

    auto* futex_addr = reinterpret_cast<uint32_t*>(&sb->backpressure_wakeup_seq);
    const int saved_errno = errno;
    (void)::syscall(SYS_futex, futex_addr, FUTEX_WAIT, observed_seq, &ts, nullptr, 0);
    errno = saved_errno;
#else
    std::this_thread::sleep_for(std::min(wait_timeout, std::chrono::milliseconds(1)));
#endif

    return sb->backpressure_wakeup_seq.load(std::memory_order_acquire) != observed_seq;
}
