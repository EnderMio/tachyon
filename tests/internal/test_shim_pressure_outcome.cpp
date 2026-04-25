#include <cerrno>
#include <cstdint>
#include <iostream>

#include "core/backpressure.hpp"
#include "core/layout.hpp"

extern "C" bool tachyon_test_consume_read_miss_worker_outcome(PageState state,
                                                                 int* out_errno,
                                                                 bool* out_ready);

extern "C" bool tachyon_test_consume_pressure_authority_outcome(const SuperBlock* sb,
                                                                   int* out_errno,
                                                                   uint32_t* out_failure_class,
                                                                   uint64_t* out_failure_signature,
                                                                   uint64_t* out_episode_id);

extern "C" bool tachyon_test_consume_read_miss_pressure_outcome(const SuperBlock* sb,
                                                                     int* out_errno,
                                                                     uint32_t* out_failure_class,
                                                                     uint64_t* out_failure_signature,
                                                                     uint64_t* out_episode_id);

extern "C" bool tachyon_test_handle_wait_budget_exhausted_without_terminal_outcome(int* out_errno);

extern "C" bool tachyon_test_wait_for_backpressure_gate_open(SuperBlock* sb,
                                                              uint32_t used_pages,
                                                              uint64_t wait_timeout_ms,
                                                              int* out_errno);

extern "C" bool tachyon_test_resolve_shim_backpressure_mode(uint32_t total_pages,
                                                             const char* persistence_mode,
                                                             bool mode_off,
                                                             bool has_explicit_watermarks,
                                                             uint32_t explicit_high_pages,
                                                             uint32_t explicit_low_pages,
                                                             double liveness_target_free_ratio_pct,
                                                             int* out_enabled,
                                                             uint32_t* out_high_pages,
                                                             uint32_t* out_low_pages);

extern "C" bool tachyon_test_missing_page_maps_to_implicit_zeros(FileMeta* meta,
                                                                  uint64_t page_file_offset);

namespace {

bool case_fetching_state_stays_pending_without_terminal_signal() {
    int read_errno = 0;
    bool ready = false;
    const bool consumed = tachyon_test_consume_read_miss_worker_outcome(
        PageState::FETCHING,
        &read_errno,
        &ready);
    return !consumed && !ready;
}

bool case_gate_wait_consumes_worker_open_terminal_outcome() {
    SuperBlock sb{};
    initialize_pressure_authority_state(&sb.pressure_authority);

    const PressureAuthorityTransition throttled{
        .owner = PressureAuthorityOwner::WORKER,
        .phase = PressureAuthorityPhase::THROTTLED,
        .terminal_outcome = PressureAuthorityTerminalOutcome::NONE,
        .episode_id = 21,
        .lease_deadline_ns = 5000,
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
        .episode_id = 21,
        .lease_deadline_ns = 5000,
        .terminal_errno = 0,
        .original_failure_errno = 0,
        .original_failure_class = 0,
        .original_failure_signature = 0,
    };
    if (!transition_pressure_authority_state(&sb.pressure_authority, terminal_open)) {
        return false;
    }

    int out_errno = EIO;
    uint32_t out_failure_class = 11;
    uint64_t out_failure_signature = 13;
    uint64_t out_episode_id = 0;
    const bool consumed = tachyon_test_consume_pressure_authority_outcome(
        &sb,
        &out_errno,
        &out_failure_class,
        &out_failure_signature,
        &out_episode_id);

    return consumed && out_errno == 0 && out_failure_class == 0 &&
           out_failure_signature == 0 && out_episode_id == 21;
}

bool case_read_miss_consumes_worker_explicit_fail_and_preserves_provenance() {
    SuperBlock sb{};
    initialize_pressure_authority_state(&sb.pressure_authority);

    const PressureAuthorityTransition throttled{
        .owner = PressureAuthorityOwner::WORKER,
        .phase = PressureAuthorityPhase::THROTTLED,
        .terminal_outcome = PressureAuthorityTerminalOutcome::NONE,
        .episode_id = 33,
        .lease_deadline_ns = 7000,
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
        .episode_id = 33,
        .lease_deadline_ns = 7000,
        .terminal_errno = ENOSPC,
        .original_failure_errno = ENOSPC,
        .original_failure_class = 0x50524553,
        .original_failure_signature = 0x12340007ULL,
    };
    if (!transition_pressure_authority_state(&sb.pressure_authority, explicit_fail)) {
        return false;
    }

    int out_errno = 0;
    uint32_t out_failure_class = 0;
    uint64_t out_failure_signature = 0;
    uint64_t out_episode_id = 0;
    const bool consumed = tachyon_test_consume_read_miss_pressure_outcome(
        &sb,
        &out_errno,
        &out_failure_class,
        &out_failure_signature,
        &out_episode_id);

    return consumed && out_errno == ENOSPC && out_failure_class == 0x50524553 &&
           out_failure_signature == 0x12340007ULL && out_episode_id == 33;
}

bool case_wait_budget_exhausted_without_terminal_outcome_fails_bounded() {
    int out_errno = EIO;
    const bool should_continue_wait =
        tachyon_test_handle_wait_budget_exhausted_without_terminal_outcome(&out_errno);
    return !should_continue_wait && out_errno == EAGAIN;
}

bool case_retry_requires_live_gate_recheck_before_sleep_churn() {
    SuperBlock sb{};
    initialize_pressure_authority_state(&sb.pressure_authority);
    sb.session_id.store(7, std::memory_order_release);
    sb.backpressure_high_watermark_pages.store(100, std::memory_order_release);
    sb.backpressure_low_watermark_pages.store(80, std::memory_order_release);
    sb.backpressure_gate_state.store(BackpressureGateState::THROTTLED, std::memory_order_release);

    const PressureAuthorityTransition throttled{
        .owner = PressureAuthorityOwner::WORKER,
        .phase = PressureAuthorityPhase::THROTTLED,
        .terminal_outcome = PressureAuthorityTerminalOutcome::NONE,
        .episode_id = 55,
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
        .episode_id = 55,
        .lease_deadline_ns = 9000,
        .terminal_errno = 0,
        .original_failure_errno = 0,
        .original_failure_class = 0,
        .original_failure_signature = 0,
    };
    if (!transition_pressure_authority_state(&sb.pressure_authority, terminal_open)) {
        return false;
    }

    int consume_errno = EIO;
    uint32_t failure_class = 9;
    uint64_t failure_signature = 10;
    uint64_t episode_id = 0;
    const bool first_open_consumed = tachyon_test_consume_pressure_authority_outcome(
        &sb,
        &consume_errno,
        &failure_class,
        &failure_signature,
        &episode_id);
    if (!first_open_consumed || consume_errno != 0 || failure_class != 0 ||
        failure_signature != 0 || episode_id != 55) {
        return false;
    }

    int out_errno = 0;
    const bool gate_open =
        tachyon_test_wait_for_backpressure_gate_open(&sb, 100, 1, &out_errno);
    return !gate_open && out_errno == EAGAIN &&
           sb.backpressure_gate_state.load(std::memory_order_acquire) ==
               BackpressureGateState::THROTTLED;
}

bool case_mode_off_keeps_critical_liveness_floor_enabled() {
    int enabled = 0;
    uint32_t high_pages = 0;
    uint32_t low_pages = 0;
    const bool resolved = tachyon_test_resolve_shim_backpressure_mode(100,
                                                                      "local",
                                                                      true,
                                                                      false,
                                                                      0,
                                                                      0,
                                                                      35.0,
                                                                      &enabled,
                                                                      &high_pages,
                                                                      &low_pages);
    return resolved && enabled == 1 && high_pages == 66 && low_pages == 66;
}

bool case_backpressure_wakeup_timeout_preserves_errno() {
    SuperBlock sb{};
    sb.backpressure_wakeup_seq.store(0, std::memory_order_release);

    errno = EBUSY;
    const bool woke = wait_for_backpressure_wakeup(&sb, 0, std::chrono::milliseconds(1));
    return !woke && errno == EBUSY;
}

bool case_reclaimed_durable_page_triggers_read_miss_instead_of_zero_fill() {
    FileMeta brand_new_sparse_meta{};
    brand_new_sparse_meta.file_size = 8192;
    brand_new_sparse_meta.sync_acked_generation.store(0, std::memory_order_release);
    brand_new_sparse_meta.local_visible_generation.store(0, std::memory_order_release);
    brand_new_sparse_meta.file_crc32_file_size.store(0, std::memory_order_release);
    if (!tachyon_test_missing_page_maps_to_implicit_zeros(&brand_new_sparse_meta, 0)) {
        return false;
    }

    FileMeta meta{};
    meta.file_size = 8192;
    meta.sync_acked_generation.store(1, std::memory_order_release);
    meta.local_visible_generation.store(1, std::memory_order_release);
    meta.file_crc32_file_size.store(0, std::memory_order_release);

    return !tachyon_test_missing_page_maps_to_implicit_zeros(&meta, 0);
}

}

int main() {
    if (!case_fetching_state_stays_pending_without_terminal_signal()) {
        std::cerr << "[FAIL] shim read-miss contract violated: FETCHING state should remain pending." << std::endl;
        return 1;
    }

    if (!case_gate_wait_consumes_worker_open_terminal_outcome()) {
        std::cerr << "[FAIL] shim gate contract missing: worker-owned OPEN terminal outcome was not consumed." << std::endl;
        return 1;
    }

    if (!case_read_miss_consumes_worker_explicit_fail_and_preserves_provenance()) {
        std::cerr << "[FAIL] shim read-miss pressure contract missing: worker-owned EXPLICIT_FAIL provenance was not preserved." << std::endl;
        return 1;
    }

    if (!case_wait_budget_exhausted_without_terminal_outcome_fails_bounded()) {
        std::cerr << "[FAIL] shim backpressure wait contract missing: wait_budget_exhausted did not fail bounded with retry-visible errno after live gate re-check." << std::endl;
        return 1;
    }

    if (!case_retry_requires_live_gate_recheck_before_sleep_churn()) {
        std::cerr << "[FAIL] retry contract missing: stale OPEN still bypassed real wait_for_backpressure_gate_open(...) while local pressure remained THROTTLED." << std::endl;
        return 1;
    }

    if (!case_mode_off_keeps_critical_liveness_floor_enabled()) {
        std::cerr << "[FAIL] shim mode=off contract missing: critical liveness floor must remain enabled instead of mapping to DISABLED." << std::endl;
        return 1;
    }

    if (!case_backpressure_wakeup_timeout_preserves_errno()) {
        std::cerr << "[FAIL] shim backpressure wait leaked futex timeout errno into a successful foreground I/O path." << std::endl;
        return 1;
    }

    if (!case_reclaimed_durable_page_triggers_read_miss_instead_of_zero_fill()) {
        std::cerr << "[FAIL] shim treated a reclaimed local-durable page as implicit zeros instead of a read miss." << std::endl;
        return 1;
    }

    return 0;
}
