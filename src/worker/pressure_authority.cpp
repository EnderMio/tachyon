#include "worker/pressure_authority.hpp"

#include <algorithm>
#include <cerrno>
#include <chrono>
#include <cstdio>
#include <cstring>
#include <iostream>
#include <limits>

#include "worker/active_mpu_runtime.hpp"
#include "core/backpressure.hpp"
#include "worker/shared_memory_owner.hpp"
#include "worker/worker_runtime_tuning.hpp"

namespace {

constexpr int32_t kPressureAuthorityRescueTerminalErrno = ENOSPC;
constexpr uint32_t kPressureAuthorityFailureClassRescueExhausted = 0x50524553U;
constexpr uint64_t kPressureFailureCauseReclaimIllegalBit = 1ULL << 0;
constexpr uint64_t kPressureFailureCauseFinalizeIllegalOrInsufficientBit = 1ULL << 1;
constexpr uint64_t kPressureFailureCauseReopenLeaseBit = 1ULL << 2;

uint64_t encode_pressure_rescue_failure_signature(
    const tachyon::worker::PressureRescueFailureMetadata& failure,
    uint32_t free_pages,
    uint32_t target_free_pages) {
    uint64_t signature = 0;
    if (failure.reclaim_illegal) {
        signature |= kPressureFailureCauseReclaimIllegalBit;
    }
    if (failure.finalize_illegal_or_insufficient) {
        signature |= kPressureFailureCauseFinalizeIllegalOrInsufficientBit;
    }
    if (failure.reopen_impossible_within_lease) {
        signature |= kPressureFailureCauseReopenLeaseBit;
    }
    signature |= (static_cast<uint64_t>(free_pages & 0xFFFFU) << 16);
    signature |= (static_cast<uint64_t>(target_free_pages & 0xFFFFU) << 32);
    return signature;
}

void copy_notify_open_source(char* destination, std::size_t destination_size, const char* source_tag) {
    if (!destination || destination_size == 0) {
        return;
    }
    const char* source = source_tag ? source_tag : "unknown";
    std::snprintf(destination, destination_size, "%s", source);
}

}  // namespace

uint32_t clamp_u64_to_u32(uint64_t value) {
    return static_cast<uint32_t>(
        std::min<uint64_t>(value, static_cast<uint64_t>(std::numeric_limits<uint32_t>::max())));
}

uint64_t pressure_authority_now_ns() {
    const auto now = std::chrono::steady_clock::now().time_since_epoch();
    return static_cast<uint64_t>(
        std::chrono::duration_cast<std::chrono::nanoseconds>(now).count());
}

void record_bench_q3_event(ManifestEventType type) {
    switch (type) {
        case ManifestEventType::PUBLISH_INTENT:
            g_bench_q3_event_write_total.fetch_add(1, std::memory_order_acq_rel);
            break;
        case ManifestEventType::READER_PIN_ACCOUNTING:
            g_bench_q3_event_read_miss_total.fetch_add(1, std::memory_order_acq_rel);
            break;
        case ManifestEventType::BARRIER_BOOKKEEPING:
            g_bench_q3_event_fsync_total.fetch_add(1, std::memory_order_acq_rel);
            break;
        case ManifestEventType::PUBLISH_RESULT:
            g_bench_q3_event_close_total.fetch_add(1, std::memory_order_acq_rel);
            break;
        default:
            break;
    }
}

void initialize_bench_q3_backpressure_observer(const SuperBlock* sb) {
    std::lock_guard<std::mutex> guard(g_bench_q3_backpressure_observer_state.mutex);
    g_bench_q3_backpressure_observer_state.initialized = true;
    if (!sb) {
        g_bench_q3_backpressure_observer_state.last_gate_state = BackpressureGateState::DISABLED;
        g_bench_q3_backpressure_observer_state.last_wakeup_seq = 0;
        return;
    }

    const BackpressureSnapshot snapshot = read_backpressure_snapshot(sb);
    g_bench_q3_backpressure_observer_state.last_gate_state = snapshot.gate_state;
    g_bench_q3_backpressure_observer_state.last_wakeup_seq = read_backpressure_wakeup_seq(sb);
}

void maybe_begin_pressure_authority_throttled_episode(SuperBlock* sb, const char* source_tag) {
    if (!sb) {
        return;
    }

    const PressureAuthoritySnapshot authority = read_pressure_authority_snapshot(sb);
    const uint32_t used_pages_enter = read_used_pages_with_allocator_lock(sb);
    if (authority.phase == PressureAuthorityPhase::THROTTLED) {
        const uint64_t now_ns = pressure_authority_now_ns();
        if (authority.lease_deadline_ns > now_ns &&
            authority.lease_deadline_ns - now_ns >= (kPressureAuthorityDefaultLeaseNs / 2U)) {
            return;
        }

        const PressureAuthorityTransition renewed{
            .owner = PressureAuthorityOwner::WORKER,
            .phase = PressureAuthorityPhase::THROTTLED,
            .terminal_outcome = PressureAuthorityTerminalOutcome::NONE,
            .episode_id = authority.episode_id,
            .lease_deadline_ns = now_ns + kPressureAuthorityDefaultLeaseNs,
            .terminal_errno = 0,
            .original_failure_errno = 0,
            .original_failure_class = 0,
            .original_failure_signature = 0,
        };
        if (!transition_pressure_authority_state(sb, renewed)) {
            return;
        }

        std::cout << "[Worker][PressureAuthority] event=renew_throttled"
                  << " source=" << (source_tag ? source_tag : "unknown")
                  << " owner=" << pressure_authority_owner_to_cstr(renewed.owner)
                  << " phase=" << pressure_authority_phase_to_cstr(renewed.phase)
                  << " episode_id=" << renewed.episode_id
                  << " lease_deadline_ns=" << renewed.lease_deadline_ns
                  << std::endl;
        return;
    }

    const PressureAuthorityTransition transition{
        .owner = PressureAuthorityOwner::WORKER,
        .phase = PressureAuthorityPhase::THROTTLED,
        .terminal_outcome = PressureAuthorityTerminalOutcome::NONE,
        .episode_id = authority.episode_id + 1,
        .lease_deadline_ns = pressure_authority_now_ns() + kPressureAuthorityDefaultLeaseNs,
        .terminal_errno = 0,
        .original_failure_errno = 0,
        .original_failure_class = 0,
        .original_failure_signature = 0,
    };

    if (!transition_pressure_authority_state(sb, transition)) {
        return;
    }

    {
        std::lock_guard<std::mutex> guard(g_bench_q3_backpressure_evict_state.mutex);
        g_bench_q3_backpressure_evict_state.active = true;
        g_bench_q3_backpressure_evict_state.active_episode_id = transition.episode_id;
        g_bench_q3_backpressure_evict_state.enter_throttled_ts_ns =
            transition.lease_deadline_ns - kPressureAuthorityDefaultLeaseNs;
        g_bench_q3_backpressure_evict_state.used_pages_enter_throttled = used_pages_enter;
    }

    std::cout << "[Worker][PressureAuthority] event=enter_throttled"
              << " source=" << (source_tag ? source_tag : "unknown")
              << " owner=" << pressure_authority_owner_to_cstr(transition.owner)
              << " phase=" << pressure_authority_phase_to_cstr(transition.phase)
              << " episode_id=" << transition.episode_id
              << " used_pages_enter_throttled=" << used_pages_enter
              << " lease_deadline_ns=" << transition.lease_deadline_ns
              << std::endl;
}

void maybe_publish_pressure_authority_open(SuperBlock* sb, const char* source_tag) {
    if (!sb) {
        return;
    }

    const PressureAuthoritySnapshot authority = read_pressure_authority_snapshot(sb);
    if (authority.phase != PressureAuthorityPhase::THROTTLED) {
        return;
    }

    const PressureAuthorityTransition transition{
        .owner = PressureAuthorityOwner::WORKER,
        .phase = PressureAuthorityPhase::TERMINAL,
        .terminal_outcome = PressureAuthorityTerminalOutcome::OPEN,
        .episode_id = authority.episode_id,
        .lease_deadline_ns = authority.lease_deadline_ns,
        .terminal_errno = 0,
        .original_failure_errno = 0,
        .original_failure_class = 0,
        .original_failure_signature = 0,
    };

    if (!transition_pressure_authority_state(sb, transition)) {
        return;
    }

    std::cout << "[Worker][PressureAuthority] event=terminal_open"
              << " source=" << (source_tag ? source_tag : "unknown")
              << " owner=" << pressure_authority_owner_to_cstr(transition.owner)
              << " phase=" << pressure_authority_phase_to_cstr(transition.phase)
              << " terminal_outcome="
              << pressure_authority_terminal_outcome_to_cstr(transition.terminal_outcome)
              << " episode_id=" << transition.episode_id
              << std::endl;
}

bool maybe_reopen_backpressure_gate_if_pressure_resolved(SuperBlock* sb,
                                                         MPURuntimeContext* mpu_ctx,
                                                         const char* source_tag) {
    if (!sb) {
        return false;
    }

    const BackpressureSnapshot snapshot = read_backpressure_snapshot(sb);
    if (snapshot.gate_state != BackpressureGateState::THROTTLED) {
        return false;
    }

    const uint32_t used_pages = read_used_pages_with_allocator_lock(sb);
    if (used_pages >= snapshot.low_watermark_pages) {
        return false;
    }

    maybe_notify_backpressure_gate_open(sb, mpu_ctx, source_tag);
    return sb->backpressure_gate_state.load(std::memory_order_acquire) ==
           BackpressureGateState::OPEN;
}

void maybe_notify_backpressure_gate_open(SuperBlock* sb,
                                         MPURuntimeContext* mpu_ctx,
                                         const char* source_tag) {
    if (!sb) {
        return;
    }

    if (mpu_ctx && active_mpu_states_block_pressure_open(*mpu_ctx, source_tag)) {
        return;
    }

    const BackpressureSnapshot snapshot = read_backpressure_snapshot(sb);
    if (snapshot.gate_state != BackpressureGateState::THROTTLED) {
        return;
    }

    const uint32_t used_pages = read_used_pages_with_allocator_lock(sb);
    if (used_pages >= snapshot.low_watermark_pages) {
        return;
    }

    BackpressureGateState expected = BackpressureGateState::THROTTLED;
    if (!sb->backpressure_gate_state.compare_exchange_strong(expected,
                                                             BackpressureGateState::OPEN,
                                                             std::memory_order_acq_rel,
                                                             std::memory_order_acquire)) {
        return;
    }

    const PressureAuthoritySnapshot authority_before_open = read_pressure_authority_snapshot(sb);
    const uint64_t notify_open_ts_ns = pressure_authority_now_ns();
    uint64_t gate_episode_duration_ns = 0;
    uint32_t used_pages_enter_throttled = used_pages;
    uint64_t evicted_pages_during_gate_episode = 0;
    uint64_t gate_episode_id = authority_before_open.episode_id;
    double mu_evict_observed_mib_per_s = 0.0;

    {
        std::lock_guard<std::mutex> guard(g_bench_q3_backpressure_evict_state.mutex);
        if (g_bench_q3_backpressure_evict_state.active) {
            gate_episode_id = g_bench_q3_backpressure_evict_state.active_episode_id;
            used_pages_enter_throttled =
                g_bench_q3_backpressure_evict_state.used_pages_enter_throttled;
            gate_episode_duration_ns =
                notify_open_ts_ns > g_bench_q3_backpressure_evict_state.enter_throttled_ts_ns
                    ? (notify_open_ts_ns -
                       g_bench_q3_backpressure_evict_state.enter_throttled_ts_ns)
                    : 0;
        }
        evicted_pages_during_gate_episode =
            used_pages_enter_throttled > used_pages
                ? static_cast<uint64_t>(used_pages_enter_throttled - used_pages)
                : 0;
        if (gate_episode_duration_ns > 0) {
            const double evicted_mib =
                (static_cast<double>(evicted_pages_during_gate_episode) *
                 static_cast<double>(sb->page_size)) /
                (1024.0 * 1024.0);
            const double duration_seconds =
                static_cast<double>(gate_episode_duration_ns) / 1000000000.0;
            mu_evict_observed_mib_per_s =
                duration_seconds > 0.0 ? (evicted_mib / duration_seconds) : 0.0;
        }
        if (g_bench_q3_backpressure_evict_state.active) {
            g_bench_q3_backpressure_evict_state.active = false;
            g_bench_q3_backpressure_evict_state.gate_episode_count += 1;
            g_bench_q3_backpressure_evict_state.gate_episode_duration_ns_total +=
                gate_episode_duration_ns;
            g_bench_q3_backpressure_evict_state.gate_episode_duration_ns_max =
                std::max(g_bench_q3_backpressure_evict_state.gate_episode_duration_ns_max,
                         gate_episode_duration_ns);
            g_bench_q3_backpressure_evict_state.evicted_pages_during_gate_episode_total +=
                evicted_pages_during_gate_episode;
            g_bench_q3_backpressure_evict_state.evicted_pages_during_gate_episode_max =
                std::max(g_bench_q3_backpressure_evict_state.evicted_pages_during_gate_episode_max,
                         evicted_pages_during_gate_episode);
            g_bench_q3_backpressure_evict_state.mu_evict_observed_mib_per_s =
                mu_evict_observed_mib_per_s;
            copy_notify_open_source(
                g_bench_q3_backpressure_evict_state.notify_open_source,
                sizeof(g_bench_q3_backpressure_evict_state.notify_open_source),
                source_tag);
        }
    }

    maybe_publish_pressure_authority_open(sb, source_tag);
    const uint32_t wakeup_seq = notify_backpressure_waiters(sb);
    const uint64_t notify_open_total =
        g_bench_q3_backpressure_notify_open_total.fetch_add(1, std::memory_order_acq_rel) + 1;
    std::cout << "[Worker][Backpressure] event=notify_open source="
              << (source_tag ? source_tag : "unknown")
              << " episode_id=" << gate_episode_id
              << " used_pages_enter_throttled=" << used_pages_enter_throttled
              << " used_pages_notify_open=" << used_pages
              << " evicted_pages_during_gate_episode=" << evicted_pages_during_gate_episode
              << " gate_episode_duration_ns=" << gate_episode_duration_ns
              << " mu_evict_observed_mib_per_s=" << mu_evict_observed_mib_per_s
              << " used_pages=" << used_pages
              << " high_pages=" << snapshot.high_watermark_pages
              << " low_pages=" << snapshot.low_watermark_pages
              << " wakeup_seq=" << wakeup_seq
              << " notify_open_total=" << notify_open_total
              << " gate_state=" << backpressure_gate_state_to_cstr(BackpressureGateState::OPEN)
              << std::endl;
}

void maybe_publish_pressure_authority_explicit_fail(
    SuperBlock* sb,
    const tachyon::worker::PressureRescuePolicyDecision& decision,
    uint32_t free_pages,
    uint32_t target_free_pages,
    const char* source_tag) {
    if (!sb || decision.outcome != tachyon::worker::PressureRescueOutcome::EXPLICIT_FAIL) {
        return;
    }

    const PressureAuthoritySnapshot authority = read_pressure_authority_snapshot(sb);
    if (authority.phase != PressureAuthorityPhase::THROTTLED) {
        return;
    }

    const uint64_t failure_signature = encode_pressure_rescue_failure_signature(
        decision.failure,
        free_pages,
        target_free_pages);
    const PressureAuthorityTransition transition{
        .owner = PressureAuthorityOwner::WORKER,
        .phase = PressureAuthorityPhase::TERMINAL,
        .terminal_outcome = PressureAuthorityTerminalOutcome::EXPLICIT_FAIL,
        .episode_id = authority.episode_id,
        .lease_deadline_ns = authority.lease_deadline_ns,
        .terminal_errno = kPressureAuthorityRescueTerminalErrno,
        .original_failure_errno = kPressureAuthorityRescueTerminalErrno,
        .original_failure_class = kPressureAuthorityFailureClassRescueExhausted,
        .original_failure_signature = failure_signature,
    };

    if (!transition_pressure_authority_state(sb, transition)) {
        return;
    }

    const uint32_t wakeup_seq = notify_backpressure_waiters(sb);
    std::cerr << "[Worker][PressureAuthority] event=terminal_explicit_fail"
              << " source=" << (source_tag ? source_tag : "unknown")
              << " owner=" << pressure_authority_owner_to_cstr(transition.owner)
              << " phase=" << pressure_authority_phase_to_cstr(transition.phase)
              << " terminal_outcome="
              << pressure_authority_terminal_outcome_to_cstr(transition.terminal_outcome)
              << " episode_id=" << transition.episode_id
              << " terminal_errno=" << transition.terminal_errno
              << " original_failure_errno=" << transition.original_failure_errno
              << " original_failure_class=" << transition.original_failure_class
              << " original_failure_signature=" << transition.original_failure_signature
              << " reclaim_illegal=" << (decision.failure.reclaim_illegal ? 1 : 0)
              << " finalize_illegal_or_insufficient="
              << (decision.failure.finalize_illegal_or_insufficient ? 1 : 0)
              << " reopen_impossible_within_lease="
              << (decision.failure.reopen_impossible_within_lease ? 1 : 0)
              << " free_pages=" << free_pages
              << " target_free_pages=" << target_free_pages
              << " wakeup_seq=" << wakeup_seq
              << std::endl;
}

void observe_bench_q3_backpressure(const SuperBlock* sb) {
    if (!sb) {
        return;
    }

    const BackpressureSnapshot snapshot = read_backpressure_snapshot(sb);
    const uint32_t wakeup_seq = read_backpressure_wakeup_seq(sb);

    std::lock_guard<std::mutex> guard(g_bench_q3_backpressure_observer_state.mutex);
    if (!g_bench_q3_backpressure_observer_state.initialized) {
        g_bench_q3_backpressure_observer_state.initialized = true;
        g_bench_q3_backpressure_observer_state.last_gate_state = snapshot.gate_state;
        g_bench_q3_backpressure_observer_state.last_wakeup_seq = wakeup_seq;
        return;
    }

    if (snapshot.gate_state != g_bench_q3_backpressure_observer_state.last_gate_state) {
        if (snapshot.gate_state == BackpressureGateState::THROTTLED) {
            g_bench_q3_backpressure_enter_throttled_total.fetch_add(1, std::memory_order_acq_rel);
            maybe_begin_pressure_authority_throttled_episode(
                const_cast<SuperBlock*>(sb),
                "transport_enter");
        } else if (g_bench_q3_backpressure_observer_state.last_gate_state ==
                       BackpressureGateState::THROTTLED &&
                   snapshot.gate_state == BackpressureGateState::OPEN) {
            g_bench_q3_backpressure_exit_throttled_total.fetch_add(1, std::memory_order_acq_rel);
        }
        g_bench_q3_backpressure_observer_state.last_gate_state = snapshot.gate_state;
    }

    const uint64_t wakeup_delta = static_cast<uint64_t>(
        static_cast<uint32_t>(
            wakeup_seq - g_bench_q3_backpressure_observer_state.last_wakeup_seq));
    if (wakeup_delta != 0) {
        g_bench_q3_backpressure_wait_wakeup_total.fetch_add(
            wakeup_delta,
            std::memory_order_acq_rel);
        g_bench_q3_backpressure_observer_state.last_wakeup_seq = wakeup_seq;
    }
}
