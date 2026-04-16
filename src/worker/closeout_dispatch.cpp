#include "worker/closeout_dispatch.hpp"

#include <cerrno>
#include <chrono>
#include <cstring>
#include <iostream>
#include <memory>
#include <string>

#include "core/allocator.hpp"
#include "core/config.hpp"
#include "core/layout.hpp"
#include "core/per_file_rwlock.hpp"
#include "core/shm_manager.hpp"
#include "worker/active_mpu_runtime.hpp"
#include "worker/manifest_publication_runtime.hpp"
#include "worker/page_cache_state.hpp"
#include "worker/pressure_authority.hpp"
#include "worker/shared_memory_owner.hpp"
#include "worker/timing_utils.hpp"
#include "worker/upload_pipeline.hpp"
#include "worker/worker_file_locking.hpp"

namespace {

uint64_t wait_for_file_quiescence(WorkerCloseoutContext& ctx, uint32_t meta_offset) {
    const auto begin = std::chrono::steady_clock::now();
    ctx.flush_pool.wait_for_file(meta_offset);
    ctx.read_miss_pool.wait_for_file(meta_offset);
    ctx.prefetch_pool.wait_for_file(meta_offset);
    ctx.mpu_part_pool.wait_for_file(meta_offset);
    return elapsed_wait_ms(begin);
}

}  // namespace

void acknowledge_sync_request(FileMeta* meta, uint32_t req_seq, int ack_errno) {
    if (!meta || req_seq == 0) {
        return;
    }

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

void handle_fsync_event(WorkerCloseoutContext& ctx, uint32_t meta_offset, uint32_t req_seq) {
    FileMeta* meta = meta_from_offset(ctx.shm, ctx.sb, meta_offset);
    if (!meta || !meta->is_valid) {
        std::cerr << "[Worker] Warning: FSYNC received invalid meta offset: "
                  << meta_offset << std::endl;
        if (meta) {
            acknowledge_sync_request(meta, req_seq, ENOENT);
        }
        return;
    }

    ScopedTimingMaxRecorder fsync_total_timer(&g_bench_q3_dispatcher_fsync_total_ms_max);
    const uint64_t wait_pending_ms = wait_for_file_quiescence(ctx, meta_offset);
    update_atomic_max(g_bench_q3_dispatcher_fsync_wait_pending_ms_max, wait_pending_ms);

    bool success = true;
    int sync_errno = 0;
    bool has_active_upload = false;
    bool is_file_dirty = false;
    bool publish_committed_via_upload = false;
    uint64_t sync_upload_ms = 0;
    const bool frontend_managed_off_enabled = experimental_frontend_managed_off(TachyonConfig::Get());
    const bool upload_done_ack_enabled = experimental_upload_done_ack_enabled(TachyonConfig::Get());
    bool ack_emitted = false;
    const std::string fsync_obs_path = meta->filename;
    constexpr int kFsyncPrecheckRetryMax = 2;
    constexpr int kFsyncPrecheckRetryBackoffMs = 10;
    {
        PerFileWriteGuard fsync_guard;
        if (!acquire_per_file_write_guard_with_obs_retry(
                &ctx.per_file_lock_table,
                ctx.sb,
                meta_offset,
                "FSYNC",
                "FSYNC",
                "fsync_precheck",
                fsync_obs_path,
                kFsyncPrecheckRetryMax,
                kFsyncPrecheckRetryBackoffMs,
                &fsync_guard)) {
            success = false;
            sync_errno = errno;
            std::cerr << "[Upload][FSYNC] Failed to acquire per-file lock for precheck: "
                      << std::strerror(sync_errno)
                      << " (meta_offset=" << meta_offset << ")" << std::endl;
        } else {
            has_active_upload =
                frontend_managed_off_enabled
                    ? false
                    : (!cleanup_terminal_failed_active_mpu_state(
                           ctx.mpu_ctx,
                           meta_offset,
                           "FSYNC_PRECHECK") &&
                       static_cast<bool>(find_active_mpu_state(ctx.mpu_ctx, meta_offset)));
            is_file_dirty =
                frontend_managed_off_enabled
                    ? (meta->file_size > 0)
                    : ((meta->file_size > 0 &&
                        meta->first_page_offset != TachyonConfig::NULL_OFFSET) &&
                       file_has_dirty_pages(ctx.shm, ctx.sb, meta));
        }
    }

    if (success && (is_file_dirty || has_active_upload)) {
        const auto sync_begin = std::chrono::steady_clock::now();
        success = upload_file_to_s3(
            ctx.s3_client,
            ctx.shm,
            ctx.sb,
            ctx.bucket_name,
            meta,
            &ctx.mpu_part_pool,
            ctx.mpu_ctx,
            "FSYNC",
            true);
        sync_upload_ms = elapsed_wait_ms(sync_begin);
        if (!success) {
            sync_errno = (errno != 0) ? errno : EIO;
        } else {
            publish_committed_via_upload = true;
        }
    } else if (success) {
        sync_errno = 0;
    }

    if (success) {
        if (upload_done_ack_enabled) {
            acknowledge_sync_request(meta, req_seq, 0);
            ack_emitted = true;
        }

        PerFileWriteGuard ack_guard;
        if (!acquire_per_file_write_guard_with_obs(
                &ctx.per_file_lock_table,
                ctx.sb,
                meta_offset,
                "FSYNC_ACK",
                "FSYNC",
                "fsync_ack",
                fsync_obs_path,
                0,
                0,
                &ack_guard)) {
            success = false;
            sync_errno = errno;
            std::cerr << "[Upload][FSYNC] Failed to acquire per-file lock for ack: "
                      << std::strerror(sync_errno)
                      << " (meta_offset=" << meta_offset << ")" << std::endl;
        } else if (!publish_committed_via_upload) {
            std::string publish_error;
            if (!maybe_publish_manifest_generation(
                    meta_offset,
                    meta,
                    "FSYNC",
                    &publish_error)) {
                success = false;
                sync_errno = EIO;
                if (ack_emitted) {
                    std::cerr << "[Upload][FSYNC] Manifest publish failed after upload_done_ack for "
                              << meta->filename
                              << ": " << publish_error << std::endl;
                } else {
                    std::cerr << "[Upload][FSYNC] Manifest publish failed for "
                              << meta->filename
                              << ": " << publish_error << std::endl;
                }
            }
        }
    }

    if (!ack_emitted) {
        acknowledge_sync_request(meta, req_seq, success ? 0 : sync_errno);
    }
    std::cout << "[Upload][FSYNC] Timing"
              << " wait_pending_ms=" << wait_pending_ms
              << " sync_upload_ms=" << sync_upload_ms
              << " total_ms=" << fsync_total_timer.elapsed_ms()
              << " success=" << (success ? 1 : 0)
              << std::endl;
    if (!success) {
        std::cerr << "[Upload][FSYNC] Failed for " << meta->filename
                  << " (seq=" << req_seq
                  << ", errno=" << (sync_errno ? sync_errno : EIO)
                  << ")" << std::endl;
    }
}

void handle_file_close_event(WorkerCloseoutContext& ctx, uint32_t meta_offset, uint32_t req_seq) {
    FileMeta* meta = meta_from_offset(ctx.shm, ctx.sb, meta_offset);
    if (!meta || !meta->is_valid) {
        std::cerr << "[Worker] Warning: FILE_CLOSE received invalid meta offset: "
                  << meta_offset << std::endl;
        if (meta) {
            acknowledge_sync_request(meta, req_seq, ENOENT);
        }
        return;
    }

    ScopedTimingMaxRecorder file_close_total_timer(&g_bench_q3_dispatcher_file_close_total_ms_max);
    const uint64_t wait_pending_ms = wait_for_file_quiescence(ctx, meta_offset);
    update_atomic_max(g_bench_q3_dispatcher_file_close_wait_pending_ms_max, wait_pending_ms);

    bool has_cached_pages = false;
    bool is_file_dirty = false;
    bool has_active_upload = false;
    bool reclaimed_pages = false;
    bool publish_committed_via_upload = false;
    uint64_t sync_upload_ms = 0;
    uint64_t reclaim_ms = 0;
    const bool frontend_managed_off_enabled = experimental_frontend_managed_off(TachyonConfig::Get());
    const bool upload_done_ack_enabled = experimental_upload_done_ack_enabled(TachyonConfig::Get());
    bool ack_emitted = false;
    const std::string file_close_obs_path = meta->filename;
    const auto fail_or_warn_after_ack =
        [&](const char* stage, int err, const std::string& detail) {
            if (ack_emitted) {
                std::cerr << "[Upload][FILE_CLOSE] Late failure after upload_done_ack"
                          << " stage=" << (stage ? stage : "unknown")
                          << " errno=" << err
                          << " detail=" << detail << std::endl;
                return;
            }
            acknowledge_sync_request(meta, req_seq, err);
        };
    constexpr int kFileClosePrecheckRetryMax = 2;
    constexpr int kFileClosePrecheckRetryBackoffMs = 10;
    {
        PerFileWriteGuard close_guard;
        if (!acquire_per_file_write_guard_with_obs_retry(
                &ctx.per_file_lock_table,
                ctx.sb,
                meta_offset,
                "FILE_CLOSE",
                "FILE_CLOSE",
                "file_close_precheck",
                file_close_obs_path,
                kFileClosePrecheckRetryMax,
                kFileClosePrecheckRetryBackoffMs,
                &close_guard)) {
            const int close_errno = (errno != 0) ? errno : EIO;
            std::cerr << "[Upload][FILE_CLOSE] Failed to acquire per-file lock for precheck: "
                      << std::strerror(close_errno)
                      << " (meta_offset=" << meta_offset << ")" << std::endl;
            acknowledge_sync_request(meta, req_seq, close_errno);
            return;
        }

        has_cached_pages =
            frontend_managed_off_enabled
                ? (meta->file_size > 0)
                : (meta->file_size > 0 &&
                   meta->first_page_offset != TachyonConfig::NULL_OFFSET);
        if (has_cached_pages) {
            is_file_dirty =
                frontend_managed_off_enabled ? true : file_has_dirty_pages(ctx.shm, ctx.sb, meta);
            has_active_upload =
                frontend_managed_off_enabled
                    ? false
                    : (!cleanup_terminal_failed_active_mpu_state(
                           ctx.mpu_ctx,
                           meta_offset,
                           "FILE_CLOSE_PRECHECK") &&
                       static_cast<bool>(find_active_mpu_state(ctx.mpu_ctx, meta_offset)));
        }
    }

    if (has_cached_pages) {
        if (is_file_dirty || has_active_upload) {
            std::cout << "[Upload][FILE_CLOSE] Syncing " << meta->filename
                      << " (" << meta->file_size << " bytes)..." << std::endl;

            const auto sync_begin = std::chrono::steady_clock::now();
            const bool success = upload_file_to_s3(
                ctx.s3_client,
                ctx.shm,
                ctx.sb,
                ctx.bucket_name,
                meta,
                &ctx.mpu_part_pool,
                ctx.mpu_ctx,
                "FILE_CLOSE",
                true);
            sync_upload_ms = elapsed_wait_ms(sync_begin);
            if (!success) {
                const int upload_errno = (errno != 0) ? errno : EIO;
                std::cerr << "[Upload][FILE_CLOSE] CRITICAL FAILED: data remains in RAM (dirty)."
                          << " errno=" << upload_errno
                          << std::endl;
                acknowledge_sync_request(meta, req_seq, upload_errno);
                return;
            }
            publish_committed_via_upload = true;
        } else {
            std::cout << "[Evict] Cache evicted for clean file: " << meta->filename << std::endl;
        }

        if (upload_done_ack_enabled) {
            acknowledge_sync_request(meta, req_seq, 0);
            ack_emitted = true;
        }

        if (!publish_committed_via_upload) {
            PerFileWriteGuard publish_guard;
            if (!acquire_per_file_write_guard_with_obs(
                    &ctx.per_file_lock_table,
                    ctx.sb,
                    meta_offset,
                    "FILE_CLOSE_PUBLISH",
                    "FILE_CLOSE",
                    "file_close_publish",
                    file_close_obs_path,
                    0,
                    0,
                    &publish_guard)) {
                const int publish_errno = (errno != 0) ? errno : EIO;
                std::cerr << "[Upload][FILE_CLOSE] Failed to acquire per-file lock for publish: "
                          << std::strerror(publish_errno)
                          << " (meta_offset=" << meta_offset << ")" << std::endl;
                fail_or_warn_after_ack("publish_lock", publish_errno, "per-file publish lock");
                return;
            }

            std::string publish_error;
            if (!maybe_publish_manifest_generation(
                    meta_offset,
                    meta,
                    "FILE_CLOSE",
                    &publish_error)) {
                std::cerr << "[Upload][FILE_CLOSE] Manifest publish failed for "
                          << meta->filename
                          << ": " << publish_error << std::endl;
                fail_or_warn_after_ack("publish_manifest", EIO, publish_error);
                return;
            }
        }

        ctx.mpu_part_pool.wait_for_file(meta_offset);

        const auto reclaim_begin = std::chrono::steady_clock::now();
        {
            PerFileWriteGuard reclaim_guard;
            if (!acquire_per_file_write_guard_with_obs(
                    &ctx.per_file_lock_table,
                    ctx.sb,
                    meta_offset,
                    "FILE_CLOSE_RECLAIM",
                    "FILE_CLOSE",
                    "file_close_reclaim",
                    file_close_obs_path,
                    0,
                    0,
                    &reclaim_guard)) {
                const int reclaim_errno = (errno != 0) ? errno : EIO;
                std::cerr << "[Upload][FILE_CLOSE] Failed to acquire per-file lock for reclaim: "
                          << std::strerror(reclaim_errno)
                          << " (meta_offset=" << meta_offset << ")" << std::endl;
                fail_or_warn_after_ack("reclaim_lock", reclaim_errno, "per-file reclaim lock");
                return;
            }

            const bool still_dirty =
                (meta->first_page_offset != TachyonConfig::NULL_OFFSET) &&
                file_has_dirty_pages(ctx.shm, ctx.sb, meta);
            const bool cleaned_terminal_failed_state =
                cleanup_terminal_failed_active_mpu_state(
                    ctx.mpu_ctx,
                    meta_offset,
                    "FILE_CLOSE_RECLAIM");
            const std::shared_ptr<MPUState> still_active_state =
                cleaned_terminal_failed_state
                    ? nullptr
                    : find_active_mpu_state(ctx.mpu_ctx, meta_offset);
            const ActiveMPULifecycleSnapshot still_active_snapshot =
                snapshot_active_mpu_lifecycle_state(still_active_state);
            if (still_active_snapshot.failed) {
                std::cerr << "[Upload][FILE_CLOSE] Active MPU state remained failed at reclaim"
                          << " meta_offset=" << meta_offset
                          << " detail="
                          << (still_active_snapshot.error_message.empty()
                                  ? "unknown"
                                  : still_active_snapshot.error_message)
                          << std::endl;
                fail_or_warn_after_ack(
                    "reclaim_failed_mpu",
                    EIO,
                    still_active_snapshot.error_message.empty()
                        ? std::string("unknown active MPU failure")
                        : still_active_snapshot.error_message);
                return;
            }
            const bool still_active_upload = still_active_snapshot.has_state;
            const bool still_pinned =
                (meta->first_page_offset != TachyonConfig::NULL_OFFSET) &&
                file_has_pinned_pages(ctx.shm, ctx.sb, meta);
            if (still_dirty || still_active_upload || still_pinned) {
                std::cerr << "[Upload][FILE_CLOSE] Skip reclaim due to pending dirty state"
                          << " (dirty=" << still_dirty
                          << ", active_upload=" << still_active_upload
                          << ", pinned=" << still_pinned << ")." << std::endl;
                fail_or_warn_after_ack("reclaim_busy", EBUSY, "dirty/active_upload/pinned remained");
                return;
            }

            if (meta->first_page_offset != TachyonConfig::NULL_OFFSET) {
                ctx.allocator.deallocate_chain(meta->first_page_offset);
                meta->first_page_offset = TachyonConfig::NULL_OFFSET;
                meta->last_page_offset = TachyonConfig::NULL_OFFSET;
                reclaimed_pages = true;
            }
        }
        reclaim_ms = elapsed_wait_ms(reclaim_begin);

        if (reclaimed_pages) {
            maybe_notify_backpressure_gate_open(ctx.sb, &ctx.mpu_ctx, "file_close");
        }

        std::cout << "[Upload][FILE_CLOSE] Close timing"
                  << " wait_pending_ms=" << wait_pending_ms
                  << " sync_upload_ms=" << sync_upload_ms
                  << " reclaim_ms=" << reclaim_ms
                  << " total_ms=" << file_close_total_timer.elapsed_ms()
                  << " reclaimed_pages=" << (reclaimed_pages ? 1 : 0)
                  << std::endl;
        std::cout << "[Resource] Memory Pool: " << ctx.allocator.get_free_count()
                  << "/" << ctx.allocator.get_total_count()
                  << " pages free." << std::endl;
    }

    if (!has_cached_pages && !publish_committed_via_upload) {
        if (upload_done_ack_enabled) {
            acknowledge_sync_request(meta, req_seq, 0);
            ack_emitted = true;
        }

        PerFileWriteGuard publish_guard;
        if (!acquire_per_file_write_guard_with_obs(
                &ctx.per_file_lock_table,
                ctx.sb,
                meta_offset,
                "FILE_CLOSE_PUBLISH",
                "FILE_CLOSE",
                "file_close_publish",
                file_close_obs_path,
                0,
                0,
                &publish_guard)) {
            const int publish_errno = (errno != 0) ? errno : EIO;
            std::cerr << "[Upload][FILE_CLOSE] Failed to acquire per-file lock for publish: "
                      << std::strerror(publish_errno)
                      << " (meta_offset=" << meta_offset << ")" << std::endl;
            fail_or_warn_after_ack("publish_lock", publish_errno, "per-file publish lock");
            return;
        }

        std::string publish_error;
        if (!maybe_publish_manifest_generation(
                meta_offset,
                meta,
                "FILE_CLOSE",
                &publish_error)) {
            std::cerr << "[Upload][FILE_CLOSE] Manifest publish failed for "
                      << meta->filename
                      << ": " << publish_error << std::endl;
            fail_or_warn_after_ack("publish_manifest", EIO, publish_error);
            return;
        }
    }

    if (!ack_emitted) {
        acknowledge_sync_request(meta, req_seq, 0);
    }
}
