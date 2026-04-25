#pragma once

#include <iostream>
#include <cstdint>
#include <string>

#include "core/config.hpp"
#include "core/layout.hpp"
#include "worker/background_task_pool.hpp"
#include "worker/manifest_publication_runtime.hpp"

namespace Aws::S3 {
class S3Client;
}

class SharedMemoryManager;
struct MPURuntimeContext;
struct SuperBlock;

enum class RemoteCloseoutCoalesceResult : uint8_t {
    NOT_STALE = 0,
    COALESCED = 1,
    FAILED = 2,
};

inline bool enqueue_claimed_remote_closeout(BackgroundTaskPool& remote_closeout_pool,
                                            uint32_t meta_offset,
                                            uint64_t generation,
                                            const char* reason_tag,
                                            const char* filename) {
    if (meta_offset == TachyonConfig::NULL_OFFSET || generation == 0) {
        return false;
    }

    WorkerTask task{};
    task.kind = WorkerTaskKind::REMOTE_CLOSEOUT;
    task.page_offset = meta_offset;
    task.meta_offset = meta_offset;
    task.generation = generation;
    const WorkerTaskSubmitResult submit_result = remote_closeout_pool.submit(task);
    if (submit_result != WorkerTaskSubmitResult::ACCEPTED &&
        submit_result != WorkerTaskSubmitResult::DUPLICATE) {
        std::cerr << "[Upload][" << (reason_tag ? reason_tag : "REMOTE_CLOSEOUT")
                  << "] Failed to enqueue remote closeout"
                  << " file=" << (filename ? filename : "")
                  << " meta_offset=" << meta_offset
                  << " generation=" << generation
                  << " submit_result=" << worker_task_submit_result_to_cstr(submit_result)
                  << std::endl;
        return false;
    }
    return true;
}

inline bool enqueue_remote_closeout_best_effort(BackgroundTaskPool& remote_closeout_pool,
                                                uint32_t meta_offset,
                                                FileMeta* meta,
                                                const char* reason_tag) {
    if (!meta || meta_offset == TachyonConfig::NULL_OFFSET) {
        return false;
    }

    RemoteCloseoutClaim claim{};
    std::string claim_error;
    if (!claim_remote_closeout_generation(meta_offset, meta, &claim, &claim_error)) {
        if (!claim_error.empty()) {
            std::cerr << "[Upload][" << (reason_tag ? reason_tag : "REMOTE_CLOSEOUT")
                      << "] Failed to claim remote closeout"
                      << " file=" << meta->filename
                      << " meta_offset=" << meta_offset
                      << " detail=" << claim_error
                      << std::endl;
        }
        return false;
    }

    const bool enqueued = enqueue_claimed_remote_closeout(
        remote_closeout_pool,
        meta_offset,
        claim.generation,
        reason_tag,
        meta->filename);
    if (!enqueued) {
        (void)cancel_remote_closeout_generation_claim(meta_offset, meta, claim.generation);
    }
    return enqueued;
}

inline RemoteCloseoutCoalesceResult coalesce_stale_remote_closeout_claim(
    BackgroundTaskPool& remote_closeout_pool,
    uint32_t meta_offset,
    FileMeta* meta,
    uint64_t claimed_generation,
    const char* reason_tag) {
    if (!meta || meta_offset == TachyonConfig::NULL_OFFSET || claimed_generation == 0) {
        return RemoteCloseoutCoalesceResult::NOT_STALE;
    }

    const uint64_t reserved_generation =
        meta->remote_closeout_reserved_generation.load(std::memory_order_acquire);
    const uint64_t local_visible_generation =
        meta->local_visible_generation.load(std::memory_order_acquire);
    if (reserved_generation != claimed_generation ||
        local_visible_generation <= claimed_generation) {
        return RemoteCloseoutCoalesceResult::NOT_STALE;
    }

    if (!cancel_remote_closeout_generation_claim(meta_offset, meta, claimed_generation)) {
        return RemoteCloseoutCoalesceResult::FAILED;
    }

    const uint64_t latest_visible_generation =
        meta->local_visible_generation.load(std::memory_order_acquire);
    if (latest_visible_generation == 0 ||
        has_remote_object_store_completion_reached_generation(meta, latest_visible_generation)) {
        return RemoteCloseoutCoalesceResult::COALESCED;
    }

    if (!enqueue_remote_closeout_best_effort(
            remote_closeout_pool,
            meta_offset,
            meta,
            reason_tag)) {
        if (meta->remote_closeout_reserved_generation.load(std::memory_order_acquire) != 0) {
            return RemoteCloseoutCoalesceResult::COALESCED;
        }
        return RemoteCloseoutCoalesceResult::FAILED;
    }

    return RemoteCloseoutCoalesceResult::COALESCED;
}

inline bool complete_failed_remote_closeout_and_requeue_latest(
    BackgroundTaskPool& remote_closeout_pool,
    uint32_t meta_offset,
    FileMeta* meta,
    uint64_t claimed_generation,
    const char* reason_tag) {
    if (!meta || meta_offset == TachyonConfig::NULL_OFFSET || claimed_generation == 0) {
        return false;
    }

    (void)complete_remote_closeout_generation(meta_offset, meta, claimed_generation, false);
    const uint64_t local_visible_generation =
        meta->local_visible_generation.load(std::memory_order_acquire);
    const uint64_t reserved_after =
        meta->remote_closeout_reserved_generation.load(std::memory_order_acquire);
    if (reserved_after != 0 ||
        local_visible_generation <= claimed_generation ||
        has_remote_object_store_completion_reached_generation(meta, local_visible_generation)) {
        return true;
    }

    return enqueue_remote_closeout_best_effort(
        remote_closeout_pool,
        meta_offset,
        meta,
        reason_tag);
}

inline bool drain_remote_object_store_completion_to_generation(
    BackgroundTaskPool& remote_closeout_pool,
    uint32_t meta_offset,
    FileMeta* meta,
    uint64_t target_generation,
    const char* reason_tag,
    std::string* error) {
    if (error) {
        error->clear();
    }
    if (!meta) {
        if (error) {
            *error = "file metadata unavailable for remote closeout drain";
        }
        return false;
    }
    if (meta_offset == TachyonConfig::NULL_OFFSET) {
        if (error) {
            *error = "meta offset unavailable for remote closeout drain";
        }
        return false;
    }
    if (target_generation == 0 ||
        has_remote_object_store_completion_reached_generation(meta, target_generation)) {
        return true;
    }

    const uint64_t local_visible_generation =
        meta->local_visible_generation.load(std::memory_order_acquire);
    if (target_generation > local_visible_generation) {
        if (error) {
            *error = "target generation exceeds current foreground-visible generation";
        }
        return false;
    }

    const uint64_t reserved_generation =
        meta->remote_closeout_reserved_generation.load(std::memory_order_acquire);
    const bool target_already_reserved =
        reserved_generation != 0 && reserved_generation >= target_generation;

    if (!target_already_reserved &&
        !enqueue_remote_closeout_best_effort(
            remote_closeout_pool,
            meta_offset,
            meta,
            reason_tag)) {
        const uint64_t reserved_after_submit =
            meta->remote_closeout_reserved_generation.load(std::memory_order_acquire);
        const bool target_reserved_after_submit =
            reserved_after_submit != 0 && reserved_after_submit >= target_generation;
        if (!has_remote_object_store_completion_reached_generation(meta, target_generation) &&
            !target_reserved_after_submit) {
            if (error) {
                *error = "failed to enqueue remote closeout drain";
            }
            return false;
        }
    }

    while (!has_remote_object_store_completion_reached_generation(meta, target_generation)) {
        remote_closeout_pool.wait_for_file(meta_offset);
        if (has_remote_object_store_completion_reached_generation(meta, target_generation)) {
            break;
        }
        const uint64_t reserved_generation_after_wait =
            meta->remote_closeout_reserved_generation.load(std::memory_order_acquire);
        if (reserved_generation_after_wait != 0 &&
            reserved_generation_after_wait >= target_generation) {
            continue;
        }
        if (!enqueue_remote_closeout_best_effort(
                remote_closeout_pool,
                meta_offset,
                meta,
                reason_tag)) {
            if (error) {
                *error = "remote closeout drain stalled before target generation";
            }
            return false;
        }
    }
    return true;
}

inline bool drain_remote_object_store_completion_to_current_tip(
    BackgroundTaskPool& remote_closeout_pool,
    uint32_t meta_offset,
    FileMeta* meta,
    const char* reason_tag,
    ForegroundVisibleGenerationCheckpoint* out_checkpoint,
    std::string* error) {
    const auto checkpoint = capture_foreground_visible_generation_checkpoint(meta);
    if (out_checkpoint) {
        *out_checkpoint = checkpoint;
    }
    return drain_remote_object_store_completion_to_generation(
        remote_closeout_pool,
        meta_offset,
        meta,
        checkpoint.generation,
        reason_tag,
        error);
}

void handle_remote_closeout_task(Aws::S3::S3Client& s3_client,
                                 SharedMemoryManager& shm,
                                 const SuperBlock* sb,
                                 const std::string& bucket_name,
                                 BackgroundTaskPool& remote_closeout_pool,
                                 FileMeta* meta,
                                 uint32_t meta_offset,
                                 uint64_t claimed_generation);
