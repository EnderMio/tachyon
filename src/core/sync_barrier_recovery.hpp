#pragma once

#include <cerrno>
#include <cstdint>

#include "core/layout.hpp"

struct SyncBarrierRecoveryStats {
    uint32_t scanned_valid_files = 0;
    uint32_t stale_barriers_aborted = 0;
};

inline bool abort_stale_sync_barrier(FileMeta* meta, int ack_errno = ECONNRESET) {
    if (meta == nullptr) {
        return false;
    }

    const uint32_t req_seq = meta->sync_request_seq.load(std::memory_order_acquire);
    uint32_t ack_seq = meta->sync_ack_seq.load(std::memory_order_acquire);
    while (ack_seq < req_seq) {
        if (meta->sync_ack_seq.compare_exchange_weak(
                ack_seq,
                req_seq,
                std::memory_order_acq_rel,
                std::memory_order_acquire)) {
            const uint64_t stable_generation =
                meta->sync_acked_generation.load(std::memory_order_acquire);
            meta->sync_requested_generation.store(stable_generation, std::memory_order_release);
            meta->sync_acked_generation.store(stable_generation, std::memory_order_release);
            meta->sync_ack_errno.store(static_cast<int32_t>(ack_errno), std::memory_order_release);
            return true;
        }
    }

    return false;
}

inline SyncBarrierRecoveryStats abort_stale_sync_barriers(void* base_ptr,
                                                          int ack_errno = ECONNRESET) {
    SyncBarrierRecoveryStats stats;
    if (base_ptr == nullptr) {
        return stats;
    }

    auto* sb = static_cast<SuperBlock*>(base_ptr);
    auto* metas = reinterpret_cast<FileMeta*>(
        static_cast<char*>(base_ptr) + sb->meta_area_offset);

    for (uint32_t i = 0; i < sb->max_files; ++i) {
        FileMeta* meta = &metas[i];
        if (!meta->is_valid) {
            continue;
        }
        stats.scanned_valid_files += 1;
        if (abort_stale_sync_barrier(meta, ack_errno)) {
            stats.stale_barriers_aborted += 1;
        }
    }

    return stats;
}
