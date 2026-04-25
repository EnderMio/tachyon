#include <chrono>
#include <cstdint>
#include <cerrno>
#include <iostream>
#include <thread>

#include "core/layout.hpp"

namespace {

using namespace std::chrono_literals;

extern "C" bool tachyon_test_consume_read_miss_worker_outcome(PageState state,
                                                                int* out_errno,
                                                                bool* out_ready);

extern "C" bool tachyon_test_consume_sync_worker_outcome(const FileMeta* meta,
                                                           uint32_t req_seq,
                                                           ManifestBarrierBookkeeping* barrier,
                                                           int* out_sync_errno,
                                                           uint32_t* out_observed_ack_seq);

extern "C" bool tachyon_test_should_enqueue_publish_intent_after_write(PageState page_state,
                                                                        uint32_t write_epoch,
                                                                        uint32_t local_durable_epoch);

extern "C" void tachyon_test_merge_page_local_durable_dirty_range(Page* page,
                                                                  uint32_t start,
                                                                  uint32_t end);

extern "C" bool tachyon_test_shim_close_should_wait_for_worker_ack();

extern "C" bool tachyon_test_shim_sync_event_should_wait_for_worker_ack(ManifestEventType event_type);

int wait_sync_outcome_with_timeout(const FileMeta* meta,
                                   uint32_t req_seq,
                                   ManifestBarrierBookkeeping* barrier,
                                   std::chrono::milliseconds timeout,
                                   uint64_t* out_acked_generation) {
    const auto start = std::chrono::steady_clock::now();
    const auto deadline = start + timeout;
    while (true) {
        int sync_errno = 0;
        uint32_t observed_ack_seq = 0;
        const bool consumed = tachyon_test_consume_sync_worker_outcome(
            meta,
            req_seq,
            barrier,
            &sync_errno,
            &observed_ack_seq);
        if (consumed) {
            if (out_acked_generation) {
                *out_acked_generation = barrier ? barrier->acked_generation : 0;
            }
            return sync_errno;
        }

        if (std::chrono::steady_clock::now() >= deadline) {
            return ETIMEDOUT;
        }
        std::this_thread::sleep_for(100us);
    }
}

bool case_read_miss_completion_consumes_worker_state() {
    int read_errno = 0;
    bool ready = false;

    const bool fetching_consumed = tachyon_test_consume_read_miss_worker_outcome(
        PageState::FETCHING,
        &read_errno,
        &ready);
    if (fetching_consumed || ready) {
        return false;
    }

    const bool ready_consumed = tachyon_test_consume_read_miss_worker_outcome(
        PageState::READY,
        &read_errno,
        &ready);
    if (!ready_consumed || !ready || read_errno != 0) {
        return false;
    }

    const bool rollback_consumed = tachyon_test_consume_read_miss_worker_outcome(
        PageState::ALLOCATED,
        &read_errno,
        &ready);
    return rollback_consumed && !ready && read_errno == EAGAIN;
}

bool case_timeout_retry_and_recovery_preserve_generation_authority() {
    FileMeta meta{};
    meta.sync_ack_seq.store(0, std::memory_order_release);
    meta.sync_ack_errno.store(0, std::memory_order_release);
    meta.sync_requested_generation.store(80, std::memory_order_release);
    meta.sync_acked_generation.store(80, std::memory_order_release);

    ManifestBarrierBookkeeping barrier{0, 0, 0, 0, 0, 80};

    const uint32_t req1 = 1;
    const int timeout_rc = wait_sync_outcome_with_timeout(&meta, req1, &barrier, 2ms, nullptr);
    if (timeout_rc != ETIMEDOUT) {
        return false;
    }

    meta.sync_ack_seq.store(req1, std::memory_order_release);
    meta.sync_ack_errno.store(ECONNRESET, std::memory_order_release);
    meta.sync_requested_generation.store(100, std::memory_order_release);
    meta.sync_acked_generation.store(80, std::memory_order_release);
    const int recovery_errno = wait_sync_outcome_with_timeout(&meta, req1, &barrier, 5ms, nullptr);
    if (recovery_errno != ECONNRESET) {
        return false;
    }
    if (barrier.request_seq != req1 || barrier.ack_seq != req1 ||
        barrier.ack_errno != ECONNRESET ||
        barrier.requested_generation != 100 ||
        barrier.acked_generation != 80) {
        return false;
    }

    const uint32_t req2 = 2;
    meta.sync_ack_seq.store(req2, std::memory_order_release);
    meta.sync_ack_errno.store(0, std::memory_order_release);
    meta.sync_requested_generation.store(101, std::memory_order_release);
    meta.sync_acked_generation.store(101, std::memory_order_release);
    uint64_t retry_acked_generation = 0;
    const int retry_rc = wait_sync_outcome_with_timeout(
        &meta,
        req2,
        &barrier,
        5ms,
        &retry_acked_generation);
    return retry_rc == 0 &&
           barrier.request_seq == req2 &&
           barrier.ack_seq == req2 &&
           barrier.ack_errno == 0 &&
           barrier.requested_generation == 101 &&
           barrier.acked_generation == 101 &&
           retry_acked_generation == 101;
}

bool case_ready_page_rewrite_requires_local_durable_publish_intent() {
    const bool ready_rewrite_needs_intent =
        tachyon_test_should_enqueue_publish_intent_after_write(PageState::READY, 8, 7);
    const bool ready_already_durable_skips_intent =
        tachyon_test_should_enqueue_publish_intent_after_write(PageState::READY, 8, 8);
    const bool allocated_write_skips_intent_until_visible =
        tachyon_test_should_enqueue_publish_intent_after_write(PageState::ALLOCATED, 8, 7);

    return ready_rewrite_needs_intent &&
           !ready_already_durable_skips_intent &&
           !allocated_write_skips_intent_until_visible;
}

bool case_write_path_merges_local_durable_dirty_range() {
    Page page{};
    page.local_durable_dirty_start.store(0, std::memory_order_release);
    page.local_durable_dirty_end.store(0, std::memory_order_release);

    tachyon_test_merge_page_local_durable_dirty_range(&page, 64, 128);
    const bool first_range =
        page.local_durable_dirty_start.load(std::memory_order_acquire) == 64 &&
        page.local_durable_dirty_end.load(std::memory_order_acquire) == 128;

    tachyon_test_merge_page_local_durable_dirty_range(&page, 128, 192);
    const bool appended_range =
        page.local_durable_dirty_start.load(std::memory_order_acquire) == 64 &&
        page.local_durable_dirty_end.load(std::memory_order_acquire) == 192;

    tachyon_test_merge_page_local_durable_dirty_range(&page, 16, 32);
    const bool left_extended_range =
        page.local_durable_dirty_start.load(std::memory_order_acquire) == 16 &&
        page.local_durable_dirty_end.load(std::memory_order_acquire) == 192;

    return first_range && appended_range && left_extended_range;
}

bool case_write_path_preserves_dirty_range_starting_at_zero() {
    Page page{};
    page.local_durable_dirty_start.store(0, std::memory_order_release);
    page.local_durable_dirty_end.store(0, std::memory_order_release);

    tachyon_test_merge_page_local_durable_dirty_range(&page, 0, 64);
    const bool first_range =
        page.local_durable_dirty_start.load(std::memory_order_acquire) == 0 &&
        page.local_durable_dirty_end.load(std::memory_order_acquire) == 64;

    tachyon_test_merge_page_local_durable_dirty_range(&page, 64, 128);
    const bool appended_range =
        page.local_durable_dirty_start.load(std::memory_order_acquire) == 0 &&
        page.local_durable_dirty_end.load(std::memory_order_acquire) == 128;

    return first_range && appended_range;
}

bool case_close_accept_does_not_wait_for_worker_ack() {
    return !tachyon_test_shim_close_should_wait_for_worker_ack();
}

bool case_sync_events_do_not_wait_for_worker_ack() {
    return !tachyon_test_shim_sync_event_should_wait_for_worker_ack(
               ManifestEventType::BARRIER_BOOKKEEPING) &&
           !tachyon_test_shim_sync_event_should_wait_for_worker_ack(
               ManifestEventType::PUBLISH_RESULT);
}

}

int main() {
    if (!case_read_miss_completion_consumes_worker_state()) {
        std::cerr << "[FAIL] READ_MISS completion did not consume worker page-state outcomes." << std::endl;
        return 1;
    }

    if (!case_timeout_retry_and_recovery_preserve_generation_authority()) {
        std::cerr << "[FAIL] Sync barrier outcome consumption violated timeout/retry/recovery generation contract." << std::endl;
        return 1;
    }

    if (!case_ready_page_rewrite_requires_local_durable_publish_intent()) {
        std::cerr << "[FAIL] READY page rewrites must enqueue local durable publish intent." << std::endl;
        return 1;
    }
    if (!case_write_path_merges_local_durable_dirty_range()) {
        std::cerr << "[FAIL] shim writes must merge the page-local durable dirty byte range." << std::endl;
        return 1;
    }
    if (!case_write_path_preserves_dirty_range_starting_at_zero()) {
        std::cerr << "[FAIL] shim writes must preserve a dirty byte range that starts at page offset zero." << std::endl;
        return 1;
    }
    if (!case_close_accept_does_not_wait_for_worker_ack()) {
        std::cerr << "[FAIL] close should return after local accept instead of waiting for worker ack." << std::endl;
        return 1;
    }
    if (!case_sync_events_do_not_wait_for_worker_ack()) {
        std::cerr << "[FAIL] fsync and close should no longer wait for worker ack under local WAL semantics." << std::endl;
        return 1;
    }

    std::cout << "[PASS] shim outcome consumers honor read-miss completion and generation-linked barrier outcomes." << std::endl;
    return 0;
}
