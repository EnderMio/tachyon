#pragma once

#include <cstdint>

class BackgroundTaskPool;
class SharedMemoryManager;
struct FileMeta;
struct SuperBlock;

struct RuntimeMechanismSnapshot {
    uint64_t multipart_part_size_bytes = 0;
    uint64_t upload_parallelism = 0;
    uint32_t pool_total_pages = 0;
    uint32_t pool_used_pages = 0;
    uint32_t pool_free_pages = 0;
    uint32_t file_pending_remote_commit_pages = 0;
    uint32_t file_pinned_pages = 0;
    uint64_t mpu_queue_pending = 0;
    uint64_t mpu_queue_inflight = 0;
    uint64_t mpu_queue_pending_peak = 0;
    uint64_t mpu_queue_inflight_peak = 0;
    uint64_t mpu_queue_depth_samples = 0;
    uint64_t mpu_queue_depth_sum = 0;
    uint64_t mpu_queue_depth_nonzero_samples = 0;
    uint64_t mpu_queue_depth_ge_2_samples = 0;
    uint64_t mpu_queue_depth_ge_4_samples = 0;
    uint64_t mpu_queue_depth_peak = 0;
    bool remote_closeout_queue_observed = false;
    uint64_t remote_closeout_queue_pending = 0;
    uint64_t remote_closeout_queue_inflight = 0;
    uint64_t remote_closeout_queue_pending_peak = 0;
    uint64_t remote_closeout_queue_inflight_peak = 0;
    uint64_t remote_closeout_queue_depth_samples = 0;
    uint64_t remote_closeout_queue_depth_sum = 0;
    uint64_t remote_closeout_queue_depth_nonzero_samples = 0;
    uint64_t remote_closeout_queue_depth_ge_2_samples = 0;
    uint64_t remote_closeout_queue_depth_ge_4_samples = 0;
    uint64_t remote_closeout_queue_depth_peak = 0;
    uint32_t backpressure_high_pages = 0;
    uint32_t backpressure_low_pages = 0;
    const char* backpressure_gate_state = "DISABLED";
    uint64_t backpressure_notify_open_total = 0;
    uint64_t backpressure_enter_throttled_total = 0;
    uint64_t backpressure_exit_throttled_total = 0;
    uint64_t backpressure_wait_wakeup_total = 0;
    uint64_t backpressure_wait_timeout_total = 0;
    uint64_t gate_episode_count = 0;
    uint64_t gate_episode_duration_ns_total = 0;
    uint64_t gate_episode_duration_ns_max = 0;
    uint64_t gate_episode_duration_ns_mean = 0;
    uint64_t evicted_pages_during_gate_episode_total = 0;
    uint64_t evicted_pages_during_gate_episode_max = 0;
    double evicted_pages_during_gate_episode_mean = 0.0;
    double mu_evict_observed_mib_per_s = 0.0;
    const char* notify_open_source = "";
    uint64_t event_write_total = 0;
    uint64_t event_read_miss_total = 0;
    uint64_t range_get_requests = 0;
    uint64_t range_get_bytes = 0;
    uint64_t event_fsync_total = 0;
    uint64_t event_close_total = 0;
    uint64_t emergency_local_durable_stage_total = 0;
    uint64_t emergency_finalize_total = 0;
    uint64_t emergency_no_progress_total = 0;
    uint64_t emergency_abort_total = 0;
    uint64_t read_miss_pool_pending = 0;
    uint64_t read_miss_pool_inflight = 0;
    uint64_t read_miss_pool_pending_peak = 0;
    uint64_t read_miss_pool_inflight_peak = 0;
    uint64_t dispatcher_fsync_wait_pending_ms_max = 0;
    uint64_t dispatcher_fsync_total_ms_max = 0;
    uint64_t dispatcher_file_close_wait_pending_ms_max = 0;
    uint64_t dispatcher_file_close_total_ms_max = 0;
    uint64_t dispatcher_eviction_pressure_ms_max = 0;
};

using BenchQ3MechanismSnapshot = RuntimeMechanismSnapshot;

RuntimeMechanismSnapshot capture_runtime_mechanism_snapshot(
    SharedMemoryManager& shm,
    const SuperBlock* sb,
    FileMeta* meta,
    BackgroundTaskPool* remote_mpu_upload_pool = nullptr,
    BackgroundTaskPool* remote_closeout_pool = nullptr);
