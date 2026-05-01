#include "worker/runtime_mechanism_snapshot.hpp"

#include <atomic>
#include <mutex>

#include "core/backpressure.hpp"
#include "worker/pressure_authority.hpp"
#include "worker/shared_memory_owner.hpp"
#include "worker/worker_runtime_tuning.hpp"

RuntimeMechanismSnapshot capture_runtime_mechanism_snapshot(
    SharedMemoryManager& shm,
    const SuperBlock* sb,
    FileMeta* meta,
    BackgroundTaskPool* remote_mpu_upload_pool,
    BackgroundTaskPool* remote_closeout_pool) {
    RuntimeMechanismSnapshot snapshot;
    snapshot.multipart_part_size_bytes = g_worker_runtime_tuning.s3_multipart_part_size_bytes.value;
    snapshot.upload_parallelism =
        static_cast<uint64_t>(g_worker_runtime_tuning.upload_parallelism.value);
    if (!sb) {
        return snapshot;
    }

    snapshot.pool_total_pages = sb->total_pages;
    snapshot.pool_used_pages = read_used_pages_with_allocator_lock(sb);
    snapshot.pool_free_pages =
        (snapshot.pool_used_pages <= snapshot.pool_total_pages)
            ? (snapshot.pool_total_pages - snapshot.pool_used_pages)
            : 0;

    if (meta) {
        snapshot.file_pending_remote_commit_pages =
            count_file_pending_remote_commit_pages(shm, sb, meta);
        snapshot.file_pinned_pages = count_file_pinned_pages(shm, sb, meta);
    }

    if (remote_mpu_upload_pool) {
        const BackgroundTaskPoolStats pool_stats = remote_mpu_upload_pool->stats();
        snapshot.mpu_queue_pending = pool_stats.pending;
        snapshot.mpu_queue_inflight = pool_stats.inflight;
        snapshot.mpu_queue_pending_peak = pool_stats.pending_peak;
        snapshot.mpu_queue_inflight_peak = pool_stats.inflight_peak;
        snapshot.mpu_queue_depth_samples = pool_stats.depth_samples;
        snapshot.mpu_queue_depth_sum = pool_stats.depth_sum;
        snapshot.mpu_queue_depth_nonzero_samples = pool_stats.depth_nonzero_samples;
        snapshot.mpu_queue_depth_ge_2_samples = pool_stats.depth_ge_2_samples;
        snapshot.mpu_queue_depth_ge_4_samples = pool_stats.depth_ge_4_samples;
        snapshot.mpu_queue_depth_peak = pool_stats.depth_peak;
    }
    if (remote_closeout_pool) {
        const BackgroundTaskPoolStats pool_stats = remote_closeout_pool->stats();
        snapshot.remote_closeout_queue_observed = true;
        snapshot.remote_closeout_queue_pending = pool_stats.pending;
        snapshot.remote_closeout_queue_inflight = pool_stats.inflight;
        snapshot.remote_closeout_queue_pending_peak = pool_stats.pending_peak;
        snapshot.remote_closeout_queue_inflight_peak = pool_stats.inflight_peak;
        snapshot.remote_closeout_queue_depth_samples = pool_stats.depth_samples;
        snapshot.remote_closeout_queue_depth_sum = pool_stats.depth_sum;
        snapshot.remote_closeout_queue_depth_nonzero_samples = pool_stats.depth_nonzero_samples;
        snapshot.remote_closeout_queue_depth_ge_2_samples = pool_stats.depth_ge_2_samples;
        snapshot.remote_closeout_queue_depth_ge_4_samples = pool_stats.depth_ge_4_samples;
        snapshot.remote_closeout_queue_depth_peak = pool_stats.depth_peak;
    }

    const BackpressureSnapshot backpressure = read_backpressure_snapshot(sb);
    snapshot.backpressure_high_pages = backpressure.high_watermark_pages;
    snapshot.backpressure_low_pages = backpressure.low_watermark_pages;
    snapshot.backpressure_gate_state = backpressure_gate_state_to_cstr(backpressure.gate_state);
    snapshot.backpressure_notify_open_total =
        g_bench_q3_backpressure_notify_open_total.load(std::memory_order_acquire);
    snapshot.backpressure_enter_throttled_total =
        g_bench_q3_backpressure_enter_throttled_total.load(std::memory_order_acquire);
    snapshot.backpressure_exit_throttled_total =
        g_bench_q3_backpressure_exit_throttled_total.load(std::memory_order_acquire);
    snapshot.backpressure_wait_wakeup_total =
        g_bench_q3_backpressure_wait_wakeup_total.load(std::memory_order_acquire);
    snapshot.backpressure_wait_timeout_total =
        g_bench_q3_backpressure_wait_timeout_total.load(std::memory_order_acquire);
    {
        std::lock_guard<std::mutex> guard(g_bench_q3_backpressure_evict_state.mutex);
        snapshot.gate_episode_count = g_bench_q3_backpressure_evict_state.gate_episode_count;
        snapshot.gate_episode_duration_ns_total =
            g_bench_q3_backpressure_evict_state.gate_episode_duration_ns_total;
        snapshot.gate_episode_duration_ns_max =
            g_bench_q3_backpressure_evict_state.gate_episode_duration_ns_max;
        snapshot.gate_episode_duration_ns_mean =
            snapshot.gate_episode_count == 0
                ? 0
                : (snapshot.gate_episode_duration_ns_total / snapshot.gate_episode_count);
        snapshot.evicted_pages_during_gate_episode_total =
            g_bench_q3_backpressure_evict_state.evicted_pages_during_gate_episode_total;
        snapshot.evicted_pages_during_gate_episode_max =
            g_bench_q3_backpressure_evict_state.evicted_pages_during_gate_episode_max;
        snapshot.evicted_pages_during_gate_episode_mean =
            snapshot.gate_episode_count == 0
                ? 0.0
                : (static_cast<double>(snapshot.evicted_pages_during_gate_episode_total) /
                   static_cast<double>(snapshot.gate_episode_count));
        snapshot.mu_evict_observed_mib_per_s =
            g_bench_q3_backpressure_evict_state.mu_evict_observed_mib_per_s;
        snapshot.notify_open_source = g_bench_q3_backpressure_evict_state.notify_open_source;
    }
    snapshot.event_write_total = g_bench_q3_event_write_total.load(std::memory_order_acquire);
    snapshot.event_read_miss_total = g_bench_q3_event_read_miss_total.load(std::memory_order_acquire);
    snapshot.range_get_requests = g_bench_q3_range_get_requests.load(std::memory_order_acquire);
    snapshot.range_get_bytes = g_bench_q3_range_get_bytes.load(std::memory_order_acquire);
    snapshot.event_fsync_total = g_bench_q3_event_fsync_total.load(std::memory_order_acquire);
    snapshot.event_close_total = g_bench_q3_event_close_total.load(std::memory_order_acquire);
    snapshot.emergency_local_durable_stage_total =
        g_bench_q3_emergency_local_durable_stage_total.load(std::memory_order_acquire);
    snapshot.emergency_finalize_total =
        g_bench_q3_emergency_finalize_total.load(std::memory_order_acquire);
    snapshot.emergency_no_progress_total =
        g_bench_q3_emergency_no_progress_total.load(std::memory_order_acquire);
    snapshot.emergency_abort_total = g_bench_q3_emergency_abort_total.load(std::memory_order_acquire);
    if (BackgroundTaskPool* read_miss_pool =
            g_bench_q3_read_miss_pool_observer.load(std::memory_order_acquire)) {
        const BackgroundTaskPoolStats read_miss_stats = read_miss_pool->stats();
        snapshot.read_miss_pool_pending = read_miss_stats.pending;
        snapshot.read_miss_pool_inflight = read_miss_stats.inflight;
        snapshot.read_miss_pool_pending_peak = read_miss_stats.pending_peak;
        snapshot.read_miss_pool_inflight_peak = read_miss_stats.inflight_peak;
    }
    snapshot.dispatcher_fsync_wait_pending_ms_max =
        g_bench_q3_dispatcher_fsync_wait_pending_ms_max.load(std::memory_order_acquire);
    snapshot.dispatcher_fsync_total_ms_max =
        g_bench_q3_dispatcher_fsync_total_ms_max.load(std::memory_order_acquire);
    snapshot.dispatcher_file_close_wait_pending_ms_max =
        g_bench_q3_dispatcher_file_close_wait_pending_ms_max.load(std::memory_order_acquire);
    snapshot.dispatcher_file_close_total_ms_max =
        g_bench_q3_dispatcher_file_close_total_ms_max.load(std::memory_order_acquire);
    snapshot.dispatcher_eviction_pressure_ms_max =
        g_bench_q3_dispatcher_eviction_pressure_ms_max.load(std::memory_order_acquire);
    return snapshot;
}
