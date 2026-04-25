#include <atomic>
#include <chrono>
#include <cstdint>
#include <cerrno>
#include <iostream>
#include <thread>

#include "core/layout.hpp"

namespace {

using namespace std::chrono_literals;

void init_meta(FileMeta* meta) {
    meta->sync_request_seq.store(0, std::memory_order_relaxed);
    meta->sync_ack_seq.store(0, std::memory_order_relaxed);
    meta->sync_ack_errno.store(0, std::memory_order_relaxed);
}

void init_barrier(ManifestBarrierBookkeeping* barrier) {
    if (!barrier) {
        return;
    }
    *barrier = ManifestBarrierBookkeeping{0, 0, 0, 0};
}

void model_acknowledge_sync_request(FileMeta* meta, uint32_t req_seq, int ack_errno) {
    uint32_t observed = meta->sync_ack_seq.load(std::memory_order_acquire);
    while (observed < req_seq) {
        if (meta->sync_ack_seq.compare_exchange_weak(
                observed,
                req_seq,
                std::memory_order_acq_rel,
                std::memory_order_acquire)) {
            meta->sync_ack_errno.store(static_cast<int32_t>(ack_errno), std::memory_order_release);
            return;
        }
    }

    if (observed == req_seq) {
        meta->sync_ack_errno.store(static_cast<int32_t>(ack_errno), std::memory_order_release);
    }
}

int model_wait_ack_errno(FileMeta* meta, uint32_t req_seq) {
    while (meta->sync_ack_seq.load(std::memory_order_acquire) < req_seq) {
        std::this_thread::sleep_for(50us);
    }
    return meta->sync_ack_errno.load(std::memory_order_acquire);
}

bool demonstrate_old_two_inflight_errno_smear() {
    FileMeta meta{};
    init_meta(&meta);

    const uint32_t req1 = meta.sync_request_seq.fetch_add(1, std::memory_order_acq_rel) + 1;
    const uint32_t req2 = meta.sync_request_seq.fetch_add(1, std::memory_order_acq_rel) + 1;

    // Worker acks req1 success, then req2 fail.
    model_acknowledge_sync_request(&meta, req1, 0);
    model_acknowledge_sync_request(&meta, req2, EIO);

    // Old wait logic only checks ack_seq >= req_seq and reads one shared errno field.
    // req1 now incorrectly observes req2's errno (smear).
    const int req1_errno = model_wait_ack_errno(&meta, req1);
    return req1_errno == EIO;
}

bool queue_fsync_serialized(FileMeta* meta, uint32_t* out_req_seq) {
    if (!meta || !out_req_seq) {
        return false;
    }

    while (true) {
        const uint32_t req = meta->sync_request_seq.load(std::memory_order_acquire);
        const uint32_t ack = meta->sync_ack_seq.load(std::memory_order_acquire);
        if (ack < req) {
            std::this_thread::sleep_for(50us);
            continue;
        }

        uint32_t expected = req;
        if (meta->sync_request_seq.compare_exchange_weak(
                expected,
                req + 1,
                std::memory_order_acq_rel,
                std::memory_order_acquire)) {
            *out_req_seq = req + 1;
            return true;
        }
    }
}

bool demonstrate_serialized_queue_avoids_smear() {
    FileMeta meta{};
    init_meta(&meta);

    uint32_t req1 = 0;
    if (!queue_fsync_serialized(&meta, &req1)) {
        return false;
    }

    std::atomic<bool> queued_second{false};
    uint32_t req2 = 0;
    std::thread t([&]() {
        if (queue_fsync_serialized(&meta, &req2)) {
            queued_second.store(true, std::memory_order_release);
        }
    });

    std::this_thread::sleep_for(2ms);
    const bool queued_before_ack1 = queued_second.load(std::memory_order_acquire);

    model_acknowledge_sync_request(&meta, req1, 0);

    // In serialized mode, req1 must observe its own completion before req2 exists.
    const int req1_errno = model_wait_ack_errno(&meta, req1);

    auto deadline = std::chrono::steady_clock::now() + 100ms;
    while (!queued_second.load(std::memory_order_acquire) &&
           std::chrono::steady_clock::now() < deadline) {
        std::this_thread::sleep_for(100us);
    }

    if (!queued_second.load(std::memory_order_acquire)) {
        t.join();
        return false;
    }

    model_acknowledge_sync_request(&meta, req2, EIO);
    const int req2_errno = model_wait_ack_errno(&meta, req2);
    t.join();

    return !queued_before_ack1 && req1_errno == 0 && req2_errno == EIO;
}

void model_acknowledge_sync_barrier(ManifestBarrierBookkeeping* barrier,
                                    uint32_t req_seq,
                                    uint32_t reader_pins_observed,
                                    int ack_errno) {
    if (!barrier) {
        return;
    }
    barrier->request_seq = req_seq;
    barrier->ack_seq = req_seq;
    barrier->ack_errno = ack_errno;
    barrier->reader_pins_observed = reader_pins_observed;
}

bool demonstrate_barrier_ack_tracks_only_seq_errno_and_reader_pins() {
    ManifestBarrierBookkeeping barrier{};
    init_barrier(&barrier);
    barrier.ack_seq = 7;
    barrier.reader_pins_observed = 3;

    model_acknowledge_sync_barrier(&barrier, 8, 5, EIO);
    if (barrier.request_seq != 8 || barrier.ack_seq != 8 ||
        barrier.ack_errno != EIO || barrier.reader_pins_observed != 5) {
        return false;
    }

    model_acknowledge_sync_barrier(&barrier, 9, 1, 0);
    return barrier.request_seq == 9 &&
           barrier.ack_seq == 9 &&
           barrier.ack_errno == 0 &&
           barrier.reader_pins_observed == 1;
}

}  // namespace

int main() {
    const bool smear_reproduced = demonstrate_old_two_inflight_errno_smear();
    const bool serialization_ok = demonstrate_serialized_queue_avoids_smear();
    const bool barrier_ack_ok = demonstrate_barrier_ack_tracks_only_seq_errno_and_reader_pins();

    if (!smear_reproduced) {
        std::cerr << "[FAIL] Expected to reproduce old two-inflight errno smear model." << std::endl;
        return 1;
    }
    if (!serialization_ok) {
        std::cerr << "[FAIL] Serialized queue model did not preserve per-request errno." << std::endl;
        return 1;
    }
    if (!barrier_ack_ok) {
        std::cerr << "[FAIL] Barrier ack model did not preserve the seq/errno/reader-pin contract." << std::endl;
        return 1;
    }

    std::cout << "[PASS] fsync ack serialization model preserves per-request errno using seq/errno barrier state only." << std::endl;
    return 0;
}
