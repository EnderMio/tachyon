#pragma once

#include <atomic>
#include <cstdint>
#include <mutex>

#include "core/backpressure.hpp"
#include "core/shm_manager.hpp"
#include "core/ring_buffer.hpp"
#include "worker/active_mpu_policy.hpp"
#include "worker/background_task_pool.hpp"

class BackgroundTaskPool;
struct MPURuntimeContext;

struct BenchQ3MechanismSnapshot {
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

struct BenchQ3BackpressureObserverState {
    std::mutex mutex;
    bool initialized = false;
    BackpressureGateState last_gate_state = BackpressureGateState::DISABLED;
    uint32_t last_wakeup_seq = 0;
};

struct BenchQ3BackpressureEvictState {
    std::mutex mutex;
    bool active = false;
    uint64_t active_episode_id = 0;
    uint64_t enter_throttled_ts_ns = 0;
    uint32_t used_pages_enter_throttled = 0;
    uint64_t gate_episode_count = 0;
    uint64_t gate_episode_duration_ns_total = 0;
    uint64_t gate_episode_duration_ns_max = 0;
    uint64_t evicted_pages_during_gate_episode_total = 0;
    uint64_t evicted_pages_during_gate_episode_max = 0;
    double mu_evict_observed_mib_per_s = 0.0;
    char notify_open_source[64] = "";
};

extern std::atomic<uint64_t> g_bench_q3_backpressure_notify_open_total;
extern std::atomic<uint64_t> g_bench_q3_backpressure_enter_throttled_total;
extern std::atomic<uint64_t> g_bench_q3_backpressure_exit_throttled_total;
extern std::atomic<uint64_t> g_bench_q3_backpressure_wait_wakeup_total;
extern std::atomic<uint64_t> g_bench_q3_backpressure_wait_timeout_total;
extern std::atomic<uint64_t> g_bench_q3_event_write_total;
extern std::atomic<uint64_t> g_bench_q3_event_read_miss_total;
extern std::atomic<uint64_t> g_bench_q3_range_get_requests;
extern std::atomic<uint64_t> g_bench_q3_range_get_bytes;
extern std::atomic<uint64_t> g_bench_q3_event_fsync_total;
extern std::atomic<uint64_t> g_bench_q3_event_close_total;
extern std::atomic<uint64_t> g_bench_q3_emergency_local_durable_stage_total;
extern std::atomic<uint64_t> g_bench_q3_emergency_finalize_total;
extern std::atomic<uint64_t> g_bench_q3_emergency_no_progress_total;
extern std::atomic<uint64_t> g_bench_q3_emergency_abort_total;
extern std::atomic<uint64_t> g_bench_q3_dispatcher_fsync_wait_pending_ms_max;
extern std::atomic<uint64_t> g_bench_q3_dispatcher_fsync_total_ms_max;
extern std::atomic<uint64_t> g_bench_q3_dispatcher_file_close_wait_pending_ms_max;
extern std::atomic<uint64_t> g_bench_q3_dispatcher_file_close_total_ms_max;
extern std::atomic<uint64_t> g_bench_q3_dispatcher_eviction_pressure_ms_max;
extern std::atomic<BackgroundTaskPool*> g_bench_q3_read_miss_pool_observer;
extern BenchQ3BackpressureObserverState g_bench_q3_backpressure_observer_state;
extern BenchQ3BackpressureEvictState g_bench_q3_backpressure_evict_state;

uint32_t clamp_u64_to_u32(uint64_t value);
uint64_t pressure_authority_now_ns();
BenchQ3MechanismSnapshot capture_bench_q3_mechanism_snapshot(SharedMemoryManager& shm,
                                                             const SuperBlock* sb,
                                                             FileMeta* meta,
                                                             BackgroundTaskPool* remote_mpu_upload_pool,
                                                             BackgroundTaskPool* remote_closeout_pool = nullptr);

void record_bench_q3_event(ManifestEventType type);
void initialize_bench_q3_backpressure_observer(const SuperBlock* sb);
void observe_bench_q3_backpressure(const SuperBlock* sb);
void maybe_begin_pressure_authority_throttled_episode(SuperBlock* sb, const char* source_tag);
void maybe_publish_pressure_authority_open(SuperBlock* sb, const char* source_tag);
bool maybe_reopen_backpressure_gate_if_pressure_resolved(SuperBlock* sb,
                                                         MPURuntimeContext* mpu_ctx,
                                                         const char* source_tag);
void maybe_notify_backpressure_gate_open(SuperBlock* sb,
                                         MPURuntimeContext* mpu_ctx,
                                         const char* source_tag);
void maybe_publish_pressure_authority_explicit_fail(
    SuperBlock* sb,
    const tachyon::worker::PressureRescuePolicyDecision& decision,
    uint32_t free_pages,
    uint32_t target_free_pages,
    const char* source_tag);

inline constexpr uint64_t kPressureAuthorityDefaultLeaseNs = 30ULL * 1000ULL * 1000ULL * 1000ULL;
