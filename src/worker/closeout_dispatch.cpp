#include "worker/closeout_dispatch.hpp"

#include <algorithm>
#include <cerrno>
#include <chrono>
#include <cstring>
#include <iostream>
#include <limits>
#include <memory>
#include <string>

#include "core/allocator.hpp"
#include "core/layout.hpp"
#include "core/per_file_rwlock.hpp"
#include "core/shm_manager.hpp"
#include "worker/closeout_policy.hpp"
#include "worker/local_durable_closeout_wait.hpp"
#include "worker/local_durable_stage.hpp"
#include "worker/page_cache_state.hpp"
#include "worker/remote_closeout.hpp"
#include "worker/shared_memory_owner.hpp"
#include "worker/timing_utils.hpp"
#include "worker/worker_file_locking.hpp"

extern std::atomic<uint64_t> g_bench_q3_dispatcher_fsync_wait_pending_ms_max;
extern std::atomic<uint64_t> g_bench_q3_dispatcher_fsync_total_ms_max;
extern std::atomic<uint64_t> g_bench_q3_dispatcher_file_close_wait_pending_ms_max;
extern std::atomic<uint64_t> g_bench_q3_dispatcher_file_close_total_ms_max;

namespace {

bool visible_head_covers_range_at_epoch(
    const tachyon::worker::manifest_journal::ManifestVisibleHead& visible_head,
    uint64_t range_start,
    uint64_t range_end,
    uint32_t write_epoch) {
    uint64_t cursor = range_start;
    while (cursor < range_end) {
        const tachyon::worker::manifest_journal::ManifestVisibleExtent* covering = nullptr;
        uint64_t covering_end = cursor;
        for (const auto& extent : visible_head.visible_extents) {
            const uint64_t extent_start = extent.extent.logical_offset;
            if (extent.extent.logical_length == 0 ||
                extent_start > cursor ||
                extent.write_epoch != write_epoch ||
                extent.extent.logical_length >
                    std::numeric_limits<uint64_t>::max() - extent_start) {
                continue;
            }
            const uint64_t extent_end = extent_start + extent.extent.logical_length;
            if (cursor >= extent_end) {
                continue;
            }
            if (!covering || extent_end > covering_end) {
                covering = &extent;
                covering_end = extent_end;
            }
        }
        if (!covering) {
            return false;
        }
        cursor = std::min(range_end, covering_end);
    }
    return true;
}

bool file_local_visible_manifest_matches_resident_pages(WorkerCloseoutContext& ctx,
                                                        FileMeta* meta,
                                                        uint32_t meta_offset) {
    if (!meta) {
        return false;
    }
    if (meta->file_size == 0 || meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
        return true;
    }

    auto* publication_registry = g_manifest_publication_registry.load(std::memory_order_acquire);
    if (!publication_registry) {
        return false;
    }

    tachyon::worker::manifest_journal::ManifestVisibleHead visible_head;
    {
        std::lock_guard<std::mutex> guard(publication_registry->mutex);
        auto* publication_state =
            ensure_manifest_publication_state_locked(publication_registry, meta_offset);
        if (!publication_state) {
            return false;
        }
        visible_head = publication_state->visible_head();
    }
    hydrate_file_local_visible_state_from_visible_head(meta, visible_head);

    if (!visible_head.has_visible_generation ||
        visible_head.visible_file_size != meta->file_size) {
        return false;
    }

    const uint64_t page_size = static_cast<uint64_t>(TachyonConfig::Get().page_size);
    uint32_t current = meta->first_page_offset;
    size_t hop_count = 0;
    while (current != TachyonConfig::NULL_OFFSET) {
        if (++hop_count > static_cast<size_t>(ctx.sb->total_pages) + 1 ||
            !is_valid_page_offset(ctx.sb, current)) {
            return false;
        }

        Page* page = reinterpret_cast<Page*>(ctx.shm.get_ptr(current));
        current = page->next_offset;
        if (page->state.load(std::memory_order_acquire) != PageState::READY) {
            return false;
        }
        if (page_has_non_local_durable_writes(page)) {
            return false;
        }
        if (page->file_offset >= meta->file_size) {
            continue;
        }
        const uint64_t visible_end =
            std::min<uint64_t>(meta->file_size, page->file_offset + page_size);
        if (visible_end <= page->file_offset) {
            continue;
        }
        const uint64_t visible_len = visible_end - page->file_offset;
        if (visible_len > page->data_len) {
            return false;
        }
        if (!visible_head_covers_range_at_epoch(
                visible_head,
                page->file_offset,
                visible_end,
                page->write_epoch.load(std::memory_order_acquire))) {
            return false;
        }
    }
    return true;
}

bool ensure_file_local_durable_ready(WorkerCloseoutContext& ctx,
                                     FileMeta* meta,
                                     uint32_t meta_offset,
                                     const char* reason_tag,
                                     int* out_errno) {
    if (out_errno) {
        *out_errno = 0;
    }
    if (!meta) {
        if (out_errno) {
            *out_errno = EINVAL;
        }
        errno = EINVAL;
        return false;
    }

    if (meta->file_size == 0 || meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
        return true;
    }
    if (!closeout_requires_local_durable_work(ctx.shm, ctx.sb, meta)) {
        return true;
    }

    tachyon::worker::LocalDurableStageResult stage_result{};
    std::string stage_error;
    if (!tachyon::worker::stage_file_pages_locally_durable(
            ctx.shm,
            ctx.sb,
            meta,
            meta_offset,
            &stage_result,
            &stage_error)) {
        errno = EIO;
        if (out_errno) {
            *out_errno = EIO;
        }
        std::cerr << "[Upload][" << (reason_tag ? reason_tag : "CLOSEOUT")
                  << "] Local durable stage failed"
                  << " file=" << meta->filename
                  << " meta_offset=" << meta_offset
                  << " detail=" << stage_error
                  << std::endl;
        return false;
    }

    if (file_has_non_local_durable_pages(ctx.shm, ctx.sb, meta)) {
        errno = EIO;
        if (out_errno) {
            *out_errno = EIO;
        }
        std::cerr << "[Upload][" << (reason_tag ? reason_tag : "CLOSEOUT")
                  << "] Local durable stage returned but file still has non-local-durable pages"
                  << " file=" << meta->filename
                  << " meta_offset=" << meta_offset
                  << std::endl;
        return false;
    }

    return true;
}

bool ensure_file_local_visible_manifest_ready(WorkerCloseoutContext& ctx,
                                              FileMeta* meta,
                                              uint32_t meta_offset,
                                              const char* reason_tag,
                                              int* out_errno) {
    if (out_errno) {
        *out_errno = 0;
    }
    if (!meta) {
        if (out_errno) {
            *out_errno = EINVAL;
        }
        errno = EINVAL;
        return false;
    }
    if (meta->file_size == 0 || meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
        return true;
    }
    if (file_has_non_local_durable_pages(ctx.shm, ctx.sb, meta)) {
        if (!ensure_file_local_durable_ready(ctx, meta, meta_offset, reason_tag, out_errno)) {
            return false;
        }
    }

    tachyon::worker::LocalDurableStageResult publish_result{};
    std::string publish_error;
    if (!tachyon::worker::publish_file_local_durable_resident_pages(
            ctx.shm,
            ctx.sb,
            meta,
            meta_offset,
            &publish_result,
            &publish_error)) {
        errno = EIO;
        if (out_errno) {
            *out_errno = EIO;
        }
        std::cerr << "[Upload][" << (reason_tag ? reason_tag : "CLOSEOUT")
                  << "] Local visible manifest publish failed"
                  << " file=" << meta->filename
                  << " meta_offset=" << meta_offset
                  << " detail=" << publish_error
                  << std::endl;
        return false;
    }
    return true;
}

bool ensure_file_local_visible_manifest_current(WorkerCloseoutContext& ctx,
                                                FileMeta* meta,
                                                uint32_t meta_offset,
                                                const char* reason_tag,
                                                int* out_errno) {
    if (file_local_visible_manifest_matches_resident_pages(ctx, meta, meta_offset)) {
        if (out_errno) {
            *out_errno = 0;
        }
        return true;
    }
    return ensure_file_local_visible_manifest_ready(
        ctx,
        meta,
        meta_offset,
        reason_tag,
        out_errno);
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
    const uint64_t wait_pending_ms =
        wait_for_file_closeout_ready(
            ctx.read_miss_pool,
            ctx.prefetch_pool,
            ctx.local_durable_pool,
            meta_offset);
    update_atomic_max(g_bench_q3_dispatcher_fsync_wait_pending_ms_max, wait_pending_ms);

    bool success = true;
    int sync_errno = 0;
    bool requires_local_durable_stage = false;
    uint64_t sync_upload_ms = 0;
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
            requires_local_durable_stage =
                meta->file_size > 0 &&
                meta->first_page_offset != TachyonConfig::NULL_OFFSET &&
                closeout_requires_local_durable_work(ctx.shm, ctx.sb, meta);
        }
    }

    if (success && requires_local_durable_stage) {
        const auto sync_begin = std::chrono::steady_clock::now();
        success = ensure_file_local_durable_ready(ctx, meta, meta_offset, "FSYNC", &sync_errno);
        sync_upload_ms = elapsed_wait_ms(sync_begin);
        if (!success) {
            sync_errno = (errno != 0) ? errno : EIO;
        }
    } else if (success) {
        sync_errno = 0;
    }

    if (success &&
        meta->file_size > 0 &&
        meta->first_page_offset != TachyonConfig::NULL_OFFSET) {
        const auto sync_begin = std::chrono::steady_clock::now();
        success = ensure_file_local_visible_manifest_current(
            ctx,
            meta,
            meta_offset,
            "FSYNC",
            &sync_errno);
        sync_upload_ms += elapsed_wait_ms(sync_begin);
        if (!success) {
            sync_errno = (errno != 0) ? errno : EIO;
        }
    }

    if (success) {
        sync_errno = 0;
    }
    acknowledge_sync_request(meta, req_seq, success ? 0 : sync_errno);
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
    const uint64_t wait_pending_ms =
        wait_for_file_closeout_ready(
            ctx.read_miss_pool,
            ctx.prefetch_pool,
            ctx.local_durable_pool,
            meta_offset);
    update_atomic_max(g_bench_q3_dispatcher_file_close_wait_pending_ms_max, wait_pending_ms);

    bool has_cached_pages = false;
    bool requires_local_durable_stage = false;
    uint64_t sync_upload_ms = 0;
    const std::string file_close_obs_path = meta->filename;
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
            meta->file_size > 0 &&
            meta->first_page_offset != TachyonConfig::NULL_OFFSET;
        if (has_cached_pages) {
            requires_local_durable_stage =
                closeout_requires_local_durable_work(ctx.shm, ctx.sb, meta);
        }
    }

    if (has_cached_pages) {
        if (requires_local_durable_stage) {
            std::cout << "[Upload][FILE_CLOSE] Waiting for local durable readiness"
                      << " file=" << meta->filename
                      << " file_size=" << meta->file_size
                      << std::endl;

            const auto sync_begin = std::chrono::steady_clock::now();
            int closeout_errno = 0;
            const bool success =
                ensure_file_local_durable_ready(ctx, meta, meta_offset, "FILE_CLOSE", &closeout_errno);
            sync_upload_ms = elapsed_wait_ms(sync_begin);
            if (!success) {
                const int upload_errno = closeout_errno != 0 ? closeout_errno : ((errno != 0) ? errno : EIO);
                std::cerr << "[Upload][FILE_CLOSE] Local durable stage failed."
                          << " errno=" << upload_errno
                          << std::endl;
                acknowledge_sync_request(meta, req_seq, upload_errno);
                return;
            }
        } else {
            std::cout << "[Upload][FILE_CLOSE] Local durable state already ready"
                      << " file=" << meta->filename
                      << std::endl;
        }

        const auto sync_begin = std::chrono::steady_clock::now();
        int closeout_errno = 0;
        if (!ensure_file_local_visible_manifest_current(
                ctx,
                meta,
                meta_offset,
                "FILE_CLOSE",
                &closeout_errno)) {
            const int publish_errno = closeout_errno != 0 ? closeout_errno : ((errno != 0) ? errno : EIO);
            std::cerr << "[Upload][FILE_CLOSE] Local visible manifest publish failed."
                      << " errno=" << publish_errno
                      << std::endl;
            acknowledge_sync_request(meta, req_seq, publish_errno);
            return;
        }
        sync_upload_ms += elapsed_wait_ms(sync_begin);

        std::cout << "[Upload][FILE_CLOSE] Close timing"
                  << " wait_pending_ms=" << wait_pending_ms
                  << " sync_upload_ms=" << sync_upload_ms
                  << " total_ms=" << file_close_total_timer.elapsed_ms()
                  << " local_durable_ack=1"
                  << std::endl;
        std::cout << "[Resource] Memory Pool: " << ctx.allocator.get_free_count()
                  << "/" << ctx.allocator.get_total_count()
                  << " pages free." << std::endl;
    }

    acknowledge_sync_request(meta, req_seq, 0);
}

bool handle_remote_commit_request_event(WorkerCloseoutContext& ctx, uint32_t meta_offset) {
    FileMeta* meta = meta_from_offset(ctx.shm, ctx.sb, meta_offset);
    if (!meta || !meta->is_valid) {
        std::cerr << "[Worker] Warning: REMOTE_COMMIT received invalid meta offset: "
                  << meta_offset << std::endl;
        return false;
    }

    (void)wait_for_file_closeout_ready(
        ctx.read_miss_pool,
        ctx.prefetch_pool,
        ctx.local_durable_pool,
        meta_offset);

    bool has_cached_pages = false;
    bool requires_local_durable_stage = false;
    const std::string remote_commit_obs_path = meta->filename;
    constexpr int kRemoteCommitPrecheckRetryMax = 2;
    constexpr int kRemoteCommitPrecheckRetryBackoffMs = 10;
    {
        PerFileWriteGuard remote_commit_guard;
        if (!acquire_per_file_write_guard_with_obs_retry(
                &ctx.per_file_lock_table,
                ctx.sb,
                meta_offset,
                "REMOTE_COMMIT",
                "REMOTE_COMMIT",
                "remote_commit_precheck",
                remote_commit_obs_path,
                kRemoteCommitPrecheckRetryMax,
                kRemoteCommitPrecheckRetryBackoffMs,
                &remote_commit_guard)) {
            const int commit_errno = (errno != 0) ? errno : EIO;
            std::cerr << "[Upload][REMOTE_COMMIT] Failed to acquire per-file lock for precheck: "
                      << std::strerror(commit_errno)
                      << " (meta_offset=" << meta_offset << ")" << std::endl;
            return false;
        }

        has_cached_pages =
            meta->file_size > 0 &&
            meta->first_page_offset != TachyonConfig::NULL_OFFSET;
        if (has_cached_pages) {
            requires_local_durable_stage =
                closeout_requires_local_durable_work(ctx.shm, ctx.sb, meta);
        }
    }

    if (requires_local_durable_stage) {
        int closeout_errno = 0;
        if (!ensure_file_local_durable_ready(
                ctx,
                meta,
                meta_offset,
                "REMOTE_COMMIT",
                &closeout_errno)) {
            const int upload_errno = closeout_errno != 0 ? closeout_errno : ((errno != 0) ? errno : EIO);
            std::cerr << "[Upload][REMOTE_COMMIT] Local durable stage failed."
                      << " errno=" << upload_errno << std::endl;
            return false;
        }
    }

    if (has_cached_pages) {
        int publish_errno = 0;
        if (!ensure_file_local_visible_manifest_current(
                ctx,
                meta,
                meta_offset,
                "REMOTE_COMMIT",
                &publish_errno)) {
            std::cerr << "[Upload][REMOTE_COMMIT] Local visible manifest publish failed."
                      << " errno=" << (publish_errno != 0 ? publish_errno : ((errno != 0) ? errno : EIO))
                      << std::endl;
            return false;
        }
    }

    const uint64_t local_visible_generation =
        meta->local_visible_generation.load(std::memory_order_acquire);
    if (local_visible_generation == 0 ||
        has_remote_object_store_completion_reached_generation(meta, local_visible_generation)) {
        return true;
    }

    if (!enqueue_remote_closeout_best_effort(
            ctx.remote_closeout_pool,
            meta_offset,
            meta,
            "REMOTE_COMMIT")) {
        return meta->remote_closeout_reserved_generation.load(std::memory_order_acquire) != 0;
    }
    return true;
}
