#include <atomic>
#include <chrono>
#include <cstdint>
#include <cerrno>
#include <iostream>
#include <thread>
#include <vector>

#include "core/layout.hpp"
#include "core/sync_barrier_recovery.hpp"

namespace {

using namespace std::chrono_literals;

void init_meta(FileMeta* meta) {
    meta->is_valid = true;
    meta->sync_request_seq.store(0, std::memory_order_relaxed);
    meta->sync_ack_seq.store(0, std::memory_order_relaxed);
    meta->sync_ack_errno.store(0, std::memory_order_relaxed);
    meta->sync_requested_generation.store(0, std::memory_order_relaxed);
    meta->sync_acked_generation.store(0, std::memory_order_relaxed);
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

void acknowledge_sync_request(FileMeta* meta, uint32_t req_seq, int ack_errno) {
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

bool reproduce_restart_stall_and_recovery_unblock() {
    std::vector<std::byte> storage(sizeof(SuperBlock) + 2 * sizeof(FileMeta));
    auto* base = storage.data();
    auto* sb = reinterpret_cast<SuperBlock*>(base);
    sb->meta_area_offset = sizeof(SuperBlock);
    sb->max_files = 2;
    auto* metas = reinterpret_cast<FileMeta*>(reinterpret_cast<char*>(base) + sb->meta_area_offset);

    init_meta(&metas[0]);
    init_meta(&metas[1]);

    metas[0].sync_request_seq.store(7, std::memory_order_release);
    metas[0].sync_ack_seq.store(6, std::memory_order_release);
    metas[0].sync_ack_errno.store(0, std::memory_order_release);
    metas[0].sync_requested_generation.store(55, std::memory_order_release);
    metas[0].sync_acked_generation.store(55, std::memory_order_release);

    std::atomic<bool> queued{false};
    uint32_t new_req_seq = 0;
    std::thread waiter([&]() {
        if (queue_fsync_serialized(&metas[0], &new_req_seq)) {
            queued.store(true, std::memory_order_release);
        }
    });

    std::this_thread::sleep_for(3ms);
    const bool stalled_before_recovery = !queued.load(std::memory_order_acquire);

    const SyncBarrierRecoveryStats stats = abort_stale_sync_barriers(base, ECONNRESET);
    const int recovered_errno = metas[0].sync_ack_errno.load(std::memory_order_acquire);
    const uint32_t recovered_ack = metas[0].sync_ack_seq.load(std::memory_order_acquire);

    auto deadline = std::chrono::steady_clock::now() + 100ms;
    while (!queued.load(std::memory_order_acquire) &&
           std::chrono::steady_clock::now() < deadline) {
        std::this_thread::sleep_for(100us);
    }

    const bool queued_after_recovery = queued.load(std::memory_order_acquire);
    if (queued_after_recovery) {
        acknowledge_sync_request(&metas[0], new_req_seq, 0);
    }
    waiter.join();

    return stalled_before_recovery &&
           stats.scanned_valid_files == 2 &&
           stats.stale_barriers_aborted == 1 &&
           recovered_ack == 7 &&
           recovered_errno == ECONNRESET &&
           metas[0].sync_requested_generation.load(std::memory_order_acquire) == 55 &&
           metas[0].sync_acked_generation.load(std::memory_order_acquire) == 55 &&
           queued_after_recovery &&
           new_req_seq == 8;
}

bool already_acknowledged_barriers_are_not_mutated() {
    std::vector<std::byte> storage(sizeof(SuperBlock) + 2 * sizeof(FileMeta));
    auto* base = storage.data();
    auto* sb = reinterpret_cast<SuperBlock*>(base);
    sb->meta_area_offset = sizeof(SuperBlock);
    sb->max_files = 2;
    auto* metas = reinterpret_cast<FileMeta*>(reinterpret_cast<char*>(base) + sb->meta_area_offset);

    init_meta(&metas[0]);
    init_meta(&metas[1]);

    metas[0].sync_request_seq.store(4, std::memory_order_release);
    metas[0].sync_ack_seq.store(4, std::memory_order_release);
    metas[0].sync_ack_errno.store(0, std::memory_order_release);

    metas[1].sync_request_seq.store(8, std::memory_order_release);
    metas[1].sync_ack_seq.store(9, std::memory_order_release);
    metas[1].sync_ack_errno.store(0, std::memory_order_release);

    const SyncBarrierRecoveryStats stats = abort_stale_sync_barriers(base, ECONNRESET);

    return stats.scanned_valid_files == 2 &&
           stats.stale_barriers_aborted == 0 &&
           metas[0].sync_ack_seq.load(std::memory_order_acquire) == 4 &&
           metas[0].sync_ack_errno.load(std::memory_order_acquire) == 0 &&
           metas[1].sync_ack_seq.load(std::memory_order_acquire) == 9 &&
           metas[1].sync_ack_errno.load(std::memory_order_acquire) == 0;
}

}  // namespace

int main() {
    if (!reproduce_restart_stall_and_recovery_unblock()) {
        std::cerr << "[FAIL] Expected crash-recovery sweep to unblock stale fsync barrier." << std::endl;
        return 1;
    }

    if (!already_acknowledged_barriers_are_not_mutated()) {
        std::cerr << "[FAIL] Expected crash-recovery sweep to keep already-acked barriers unchanged." << std::endl;
        return 1;
    }

    std::cout << "[PASS] crash-recovery sync barrier sweep model: old stall reproduced and recovery unblocks future fsync." << std::endl;
    return 0;
}
