#include <atomic>
#include <cstdint>
#include <ostream>
#include <string>
#include <vector>

#include "core/layout.hpp"
#include "worker/background_task_pool.hpp"
#include "worker/manifest_journal.hpp"
#include "worker/manifest_range_materialization.hpp"
#include "worker/pressure_authority.hpp"
#include "worker/s3_read_miss.hpp"

std::atomic<bool> g_running{true};
std::atomic<int> g_worker_forced_exit_code{0};
std::atomic<uint64_t> g_bench_q3_backpressure_notify_open_total{0};
std::atomic<uint64_t> g_bench_q3_backpressure_enter_throttled_total{0};
std::atomic<uint64_t> g_bench_q3_backpressure_exit_throttled_total{0};
std::atomic<uint64_t> g_bench_q3_backpressure_wait_wakeup_total{0};
std::atomic<uint64_t> g_bench_q3_backpressure_wait_timeout_total{0};
std::atomic<uint64_t> g_bench_q3_event_write_total{0};
std::atomic<uint64_t> g_bench_q3_event_read_miss_total{0};
std::atomic<uint64_t> g_bench_q3_range_get_requests{0};
std::atomic<uint64_t> g_bench_q3_range_get_bytes{0};
std::atomic<uint64_t> g_bench_q3_event_fsync_total{0};
std::atomic<uint64_t> g_bench_q3_event_close_total{0};
std::atomic<uint64_t> g_bench_q3_emergency_local_durable_stage_total{0};
std::atomic<uint64_t> g_bench_q3_emergency_finalize_total{0};
std::atomic<uint64_t> g_bench_q3_emergency_no_progress_total{0};
std::atomic<uint64_t> g_bench_q3_emergency_abort_total{0};
std::atomic<uint64_t> g_bench_q3_dispatcher_fsync_wait_pending_ms_max{0};
std::atomic<uint64_t> g_bench_q3_dispatcher_fsync_total_ms_max{0};
std::atomic<uint64_t> g_bench_q3_dispatcher_file_close_wait_pending_ms_max{0};
std::atomic<uint64_t> g_bench_q3_dispatcher_file_close_total_ms_max{0};
std::atomic<uint64_t> g_bench_q3_dispatcher_eviction_pressure_ms_max{0};
std::atomic<BackgroundTaskPool*> g_bench_q3_read_miss_pool_observer{nullptr};
BenchQ3BackpressureObserverState g_bench_q3_backpressure_observer_state;
BenchQ3BackpressureEvictState g_bench_q3_backpressure_evict_state;

std::string sanitize_obs_value(const std::string& raw) {
    return raw;
}

bool should_trace_lt2_read_miss(const FileMeta*) {
    return false;
}

void emit_lt2_read_miss_trace(std::ostream&,
                              const char*,
                              const char*,
                              const FileMeta*,
                              uint32_t,
                              const Page*,
                              uint32_t,
                              bool,
                              const std::string&) {}

bool plan_read_miss_from_visible_manifest(uint32_t,
                                          uint64_t,
                                          uint64_t,
                                          ReadMissManifestPlan* out_plan,
                                          std::string*) {
    if (out_plan) {
        *out_plan = ReadMissManifestPlan{};
    }
    return false;
}

void release_read_miss_manifest_pin(uint32_t, uint64_t) {}

namespace tachyon::worker {

bool materialize_visible_manifest_segments(
    const std::vector<manifest_journal::ManifestReadSegment>&,
    uint64_t,
    uint64_t,
    const PersistedBaseRangeReader&,
    const WalRangeReader&,
    std::vector<char>* out_bytes,
    std::string*) {
    if (out_bytes) {
        out_bytes->clear();
    }
    return false;
}

bool materialize_visible_manifest_segments(
    const std::vector<manifest_journal::ManifestReadSegment>& segments,
    uint64_t requested_offset,
    uint64_t requested_length,
    const PersistedBaseRangeReader& persisted_base_reader,
    std::vector<char>* out_bytes,
    std::string* error) {
    return materialize_visible_manifest_segments(
        segments,
        requested_offset,
        requested_length,
        persisted_base_reader,
        nullptr,
        out_bytes,
        error);
}

}  // namespace tachyon::worker
