#include <cmath>
#include <cstring>
#include <iostream>
#include <mutex>

#include "core/backpressure.hpp"
#include "core/layout.hpp"
#include "worker/pressure_authority.hpp"

namespace {

void reset_evict_state() {
    std::lock_guard<std::mutex> guard(g_bench_q3_backpressure_evict_state.mutex);
    g_bench_q3_backpressure_evict_state.active = false;
    g_bench_q3_backpressure_evict_state.active_episode_id = 0;
    g_bench_q3_backpressure_evict_state.enter_throttled_ts_ns = 0;
    g_bench_q3_backpressure_evict_state.used_pages_enter_throttled = 0;
    g_bench_q3_backpressure_evict_state.gate_episode_count = 0;
    g_bench_q3_backpressure_evict_state.gate_episode_duration_ns_total = 0;
    g_bench_q3_backpressure_evict_state.gate_episode_duration_ns_max = 0;
    g_bench_q3_backpressure_evict_state.evicted_pages_during_gate_episode_total = 0;
    g_bench_q3_backpressure_evict_state.evicted_pages_during_gate_episode_max = 0;
    g_bench_q3_backpressure_evict_state.mu_evict_observed_mib_per_s = 0.0;
    g_bench_q3_backpressure_evict_state.notify_open_source[0] = '\0';
}

bool case_notify_open_records_effective_pool_evict_rate() {
    reset_evict_state();

    SuperBlock sb{};
    sb.page_size = 4 * 1024 * 1024;
    sb.total_pages = 128;
    sb.used_pages = 90;
    sb.backpressure_high_watermark_pages.store(90, std::memory_order_release);
    sb.backpressure_low_watermark_pages.store(70, std::memory_order_release);
    sb.backpressure_gate_state.store(BackpressureGateState::THROTTLED, std::memory_order_release);
    sb.backpressure_wakeup_seq.store(0, std::memory_order_release);
    initialize_pressure_authority_state(&sb.pressure_authority);

    maybe_begin_pressure_authority_throttled_episode(&sb, "test_enter");
    {
        std::lock_guard<std::mutex> guard(g_bench_q3_backpressure_evict_state.mutex);
        g_bench_q3_backpressure_evict_state.enter_throttled_ts_ns =
            pressure_authority_now_ns() - 84'000'000ULL;
    }

    sb.used_pages = 69;
    maybe_notify_backpressure_gate_open(&sb, nullptr, "adaptive_uploaded_clean");

    std::lock_guard<std::mutex> guard(g_bench_q3_backpressure_evict_state.mutex);
    const double expected_mu = 1000.0;
    return sb.backpressure_gate_state.load(std::memory_order_acquire) ==
               BackpressureGateState::OPEN &&
           g_bench_q3_backpressure_evict_state.gate_episode_count == 1 &&
           g_bench_q3_backpressure_evict_state.evicted_pages_during_gate_episode_total == 21 &&
           g_bench_q3_backpressure_evict_state.gate_episode_duration_ns_total >= 84'000'000ULL &&
           std::fabs(g_bench_q3_backpressure_evict_state.mu_evict_observed_mib_per_s -
                     expected_mu) < 50.0 &&
           std::strcmp(g_bench_q3_backpressure_evict_state.notify_open_source,
                       "adaptive_uploaded_clean") == 0;
}

bool case_recovery_reopens_stale_throttled_gate_when_pressure_is_resolved() {
    reset_evict_state();

    SuperBlock sb{};
    sb.page_size = 4 * 1024 * 1024;
    sb.total_pages = 128;
    sb.used_pages = 0;
    sb.backpressure_high_watermark_pages.store(4, std::memory_order_release);
    sb.backpressure_low_watermark_pages.store(2, std::memory_order_release);
    sb.backpressure_gate_state.store(BackpressureGateState::THROTTLED, std::memory_order_release);
    sb.backpressure_wakeup_seq.store(0, std::memory_order_release);
    initialize_pressure_authority_state(&sb.pressure_authority);

    maybe_begin_pressure_authority_throttled_episode(&sb, "restart_stale_gate");
    const uint64_t notify_before =
        g_bench_q3_backpressure_notify_open_total.load(std::memory_order_acquire);

    if (!maybe_reopen_backpressure_gate_if_pressure_resolved(
            &sb,
            nullptr,
            "restart_pressure_resolved")) {
        return false;
    }

    const PressureAuthoritySnapshot authority = read_pressure_authority_snapshot(&sb);
    const uint64_t notify_after =
        g_bench_q3_backpressure_notify_open_total.load(std::memory_order_acquire);

    return sb.backpressure_gate_state.load(std::memory_order_acquire) ==
               BackpressureGateState::OPEN &&
           sb.backpressure_wakeup_seq.load(std::memory_order_acquire) == 1 &&
           notify_after == notify_before + 1 &&
           authority.phase == PressureAuthorityPhase::TERMINAL &&
           authority.terminal_outcome == PressureAuthorityTerminalOutcome::OPEN &&
           authority.episode_id == 1;
}

}  // namespace

int main() {
    if (!case_recovery_reopens_stale_throttled_gate_when_pressure_is_resolved()) {
        std::cerr << "[FAIL] restart recovery left a stale THROTTLED gate closed after "
                     "pool pressure had already cleared."
                  << std::endl;
        return 1;
    }

    if (!case_notify_open_records_effective_pool_evict_rate()) {
        std::cerr << "[FAIL] pressure evict telemetry did not record gate episode pages, "
                     "duration, and mu_evict."
                  << std::endl;
        return 1;
    }
    return 0;
}
