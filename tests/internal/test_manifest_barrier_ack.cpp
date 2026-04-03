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

    std::cout << "[PASS] shim outcome consumers honor read-miss completion and generation-linked barrier outcomes." << std::endl;
    return 0;
}
