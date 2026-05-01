#include "worker/upload_telemetry.hpp"

#include <iomanip>
#include <ostream>
#include <sstream>

#include "worker/s3_read_miss.hpp"

std::string format_bench_q3_ratio(uint64_t numerator, uint64_t denominator) {
    std::ostringstream os;
    os << std::fixed << std::setprecision(6)
       << ((denominator == 0)
               ? 0.0
               : (static_cast<double>(numerator) / static_cast<double>(denominator)));
    return os.str();
}

void emit_runtime_mechanism_v1(std::ostream& os,
                               const char* reason_tag,
                               const char* result,
                               const char* mode,
                               uint32_t meta_offset,
                               const BenchQ3MechanismSnapshot& mechanism,
                               const RuntimeMechanismDurableSnapshot& durable) {
    os << "runtime_mechanism_v1"
       << " reason_tag=" << (reason_tag ? reason_tag : "UNKNOWN")
       << " result=" << (result ? result : "unknown")
       << " mode=" << (mode ? mode : "unknown")
       << " meta_offset=" << meta_offset
       << " multipart_part_size_bytes=" << mechanism.multipart_part_size_bytes
       << " upload_parallelism=" << mechanism.upload_parallelism
       << " pool_total_pages=" << mechanism.pool_total_pages
       << " pool_used_pages=" << mechanism.pool_used_pages
       << " pool_free_pages=" << mechanism.pool_free_pages
       << " file_pending_remote_commit_pages=" << mechanism.file_pending_remote_commit_pages
       << " file_pinned_pages=" << mechanism.file_pinned_pages
       << " mpu_queue_pending=" << mechanism.mpu_queue_pending
       << " mpu_queue_inflight=" << mechanism.mpu_queue_inflight
       << " mpu_queue_pending_peak=" << mechanism.mpu_queue_pending_peak
       << " mpu_queue_inflight_peak=" << mechanism.mpu_queue_inflight_peak
       << " mpu_queue_depth_samples=" << mechanism.mpu_queue_depth_samples
       << " mpu_queue_depth_sum=" << mechanism.mpu_queue_depth_sum
       << " mpu_queue_depth_nonzero_samples=" << mechanism.mpu_queue_depth_nonzero_samples
       << " mpu_queue_depth_ge_2_samples=" << mechanism.mpu_queue_depth_ge_2_samples
       << " mpu_queue_depth_ge_4_samples=" << mechanism.mpu_queue_depth_ge_4_samples
       << " mpu_queue_depth_peak=" << mechanism.mpu_queue_depth_peak
       << " remote_closeout_queue_observed=" << (mechanism.remote_closeout_queue_observed ? 1 : 0)
       << " remote_closeout_queue_pending=" << mechanism.remote_closeout_queue_pending
       << " remote_closeout_queue_inflight=" << mechanism.remote_closeout_queue_inflight
       << " remote_closeout_queue_pending_peak=" << mechanism.remote_closeout_queue_pending_peak
       << " remote_closeout_queue_inflight_peak=" << mechanism.remote_closeout_queue_inflight_peak
       << " remote_closeout_queue_depth_samples=" << mechanism.remote_closeout_queue_depth_samples
       << " remote_closeout_queue_depth_sum=" << mechanism.remote_closeout_queue_depth_sum
       << " remote_closeout_queue_depth_nonzero_samples="
       << mechanism.remote_closeout_queue_depth_nonzero_samples
       << " remote_closeout_queue_depth_ge_2_samples="
       << mechanism.remote_closeout_queue_depth_ge_2_samples
       << " remote_closeout_queue_depth_ge_4_samples="
       << mechanism.remote_closeout_queue_depth_ge_4_samples
       << " remote_closeout_queue_depth_peak=" << mechanism.remote_closeout_queue_depth_peak
       << " backpressure_gate_state="
       << (mechanism.backpressure_gate_state ? mechanism.backpressure_gate_state : "DISABLED")
       << " backpressure_high_pages=" << mechanism.backpressure_high_pages
       << " backpressure_low_pages=" << mechanism.backpressure_low_pages
       << " backpressure_notify_open_total=" << mechanism.backpressure_notify_open_total
       << " backpressure_enter_throttled_total=" << mechanism.backpressure_enter_throttled_total
       << " backpressure_exit_throttled_total=" << mechanism.backpressure_exit_throttled_total
       << " backpressure_wait_wakeup_total=" << mechanism.backpressure_wait_wakeup_total
       << " backpressure_wait_timeout_total=" << mechanism.backpressure_wait_timeout_total
       << " event_write_total=" << mechanism.event_write_total
       << " event_read_miss_total=" << mechanism.event_read_miss_total
       << " range_get_requests=" << mechanism.range_get_requests
       << " range_get_bytes=" << mechanism.range_get_bytes
       << " event_fsync_total=" << mechanism.event_fsync_total
       << " event_close_total=" << mechanism.event_close_total
       << " emergency_local_durable_stage_total=" << mechanism.emergency_local_durable_stage_total
       << " emergency_finalize_total=" << mechanism.emergency_finalize_total
       << " emergency_no_progress_total=" << mechanism.emergency_no_progress_total
       << " emergency_abort_total=" << mechanism.emergency_abort_total
       << " read_miss_pool_pending=" << mechanism.read_miss_pool_pending
       << " read_miss_pool_inflight=" << mechanism.read_miss_pool_inflight
       << " read_miss_pool_pending_peak=" << mechanism.read_miss_pool_pending_peak
       << " read_miss_pool_inflight_peak=" << mechanism.read_miss_pool_inflight_peak
       << " dispatcher_fsync_wait_pending_ms_max=" << mechanism.dispatcher_fsync_wait_pending_ms_max
       << " dispatcher_fsync_total_ms_max=" << mechanism.dispatcher_fsync_total_ms_max
       << " dispatcher_file_close_wait_pending_ms_max="
       << mechanism.dispatcher_file_close_wait_pending_ms_max
       << " dispatcher_file_close_total_ms_max="
       << mechanism.dispatcher_file_close_total_ms_max
       << " dispatcher_eviction_pressure_ms_max="
       << mechanism.dispatcher_eviction_pressure_ms_max
       << " local_durable_bytes=" << durable.local_durable_bytes
       << " local_durable_extent_count=" << durable.local_durable_extent_count
       << " manifest_visible_generation=" << durable.manifest_visible_generation
       << " manifest_retained_wal_ref_count=" << durable.manifest_retained_wal_ref_count
       << " wal_retention_mode=" << (durable.wal_retention_mode ? durable.wal_retention_mode : "")
       << " wal_segment_count=" << durable.wal_segment_count
       << " wal_logical_bytes=" << durable.wal_logical_bytes
       << " wal_allocated_bytes=" << durable.wal_allocated_bytes
       << " wal_segments_examined=" << durable.wal_segments_examined
       << " wal_segments_removed=" << durable.wal_segments_removed
       << " wal_bytes_removed=" << durable.wal_bytes_removed
       << " wal_active_segment_base_offset=" << durable.wal_active_segment_base_offset
       << " wal_protected_ref_count=" << durable.wal_protected_ref_count
       << " wal_pending_ref_count=" << durable.wal_pending_ref_count
       << std::endl;
}

void emit_bench_q3_v1(std::ostream& os,
                      const char* reason_tag,
                      const char* result,
                      const char* mode,
                      const Aws::String& key_name,
                      uint32_t meta_offset,
                      bool finalize_upload,
                      const BenchQ3UploadCounters& counters,
                      const BenchQ3MechanismSnapshot& mechanism,
                      uint64_t logical_file_bytes,
                      uint64_t upload_bytes) {
    os << "bench_q3_v1"
       << " reason_tag=" << (reason_tag ? reason_tag : "UNKNOWN")
       << " result=" << (result ? result : "unknown")
       << " mode=" << (mode ? mode : "unknown")
       << " key=" << sanitize_obs_value(key_name.c_str())
       << " meta_offset=" << meta_offset
       << " finalize_upload=" << (finalize_upload ? 1 : 0)
       << " multipart_part_size_bytes=" << mechanism.multipart_part_size_bytes
       << " upload_parallelism=" << mechanism.upload_parallelism
       << " put_object_requests=" << counters.put_object_requests
       << " create_multipart_upload_requests=" << counters.create_multipart_upload_requests
       << " upload_part_requests=" << counters.upload_part_requests
       << " complete_multipart_upload_requests=" << counters.complete_multipart_upload_requests
       << " abort_multipart_upload_requests=" << counters.abort_multipart_upload_requests
       << " logical_file_bytes=" << logical_file_bytes
       << " logical_dirty_bytes=" << counters.logical_dirty_bytes
       << " upload_bytes=" << upload_bytes
       << " write_amplification="
       << format_bench_q3_ratio(upload_bytes, logical_file_bytes)
       << " dirty_write_amplification="
       << format_bench_q3_ratio(upload_bytes, counters.logical_dirty_bytes)
       << " retry_max=" << counters.retry_max
       << " retries_triggered=" << counters.retries_triggered
       << " pool_total_pages=" << mechanism.pool_total_pages
       << " pool_used_pages=" << mechanism.pool_used_pages
       << " pool_free_pages=" << mechanism.pool_free_pages
       << " file_pending_remote_commit_pages=" << mechanism.file_pending_remote_commit_pages
       << " file_pinned_pages=" << mechanism.file_pinned_pages
       << " mpu_queue_pending=" << mechanism.mpu_queue_pending
       << " mpu_queue_inflight=" << mechanism.mpu_queue_inflight
       << " mpu_queue_pending_peak=" << mechanism.mpu_queue_pending_peak
       << " mpu_queue_inflight_peak=" << mechanism.mpu_queue_inflight_peak
       << " mpu_queue_depth_samples=" << mechanism.mpu_queue_depth_samples
       << " mpu_queue_depth_sum=" << mechanism.mpu_queue_depth_sum
       << " mpu_queue_depth_nonzero_samples=" << mechanism.mpu_queue_depth_nonzero_samples
       << " mpu_queue_depth_ge_2_samples=" << mechanism.mpu_queue_depth_ge_2_samples
       << " mpu_queue_depth_ge_4_samples=" << mechanism.mpu_queue_depth_ge_4_samples
       << " mpu_queue_depth_peak=" << mechanism.mpu_queue_depth_peak
       << " remote_closeout_queue_observed=" << (mechanism.remote_closeout_queue_observed ? 1 : 0)
       << " remote_closeout_queue_pending=" << mechanism.remote_closeout_queue_pending
       << " remote_closeout_queue_inflight=" << mechanism.remote_closeout_queue_inflight
       << " remote_closeout_queue_pending_peak=" << mechanism.remote_closeout_queue_pending_peak
       << " remote_closeout_queue_inflight_peak=" << mechanism.remote_closeout_queue_inflight_peak
       << " remote_closeout_queue_depth_samples=" << mechanism.remote_closeout_queue_depth_samples
       << " remote_closeout_queue_depth_sum=" << mechanism.remote_closeout_queue_depth_sum
       << " remote_closeout_queue_depth_nonzero_samples="
       << mechanism.remote_closeout_queue_depth_nonzero_samples
       << " remote_closeout_queue_depth_ge_2_samples="
       << mechanism.remote_closeout_queue_depth_ge_2_samples
       << " remote_closeout_queue_depth_ge_4_samples="
       << mechanism.remote_closeout_queue_depth_ge_4_samples
       << " remote_closeout_queue_depth_peak=" << mechanism.remote_closeout_queue_depth_peak
       << " backpressure_gate_state="
       << (mechanism.backpressure_gate_state ? mechanism.backpressure_gate_state : "DISABLED")
       << " backpressure_high_pages=" << mechanism.backpressure_high_pages
       << " backpressure_low_pages=" << mechanism.backpressure_low_pages
       << " backpressure_notify_open_total=" << mechanism.backpressure_notify_open_total
       << " backpressure_enter_throttled_total=" << mechanism.backpressure_enter_throttled_total
       << " backpressure_exit_throttled_total=" << mechanism.backpressure_exit_throttled_total
       << " backpressure_wait_wakeup_total=" << mechanism.backpressure_wait_wakeup_total
       << " backpressure_wait_timeout_total=" << mechanism.backpressure_wait_timeout_total
       << " gate_episode_count=" << mechanism.gate_episode_count
       << " gate_episode_duration_ns_total=" << mechanism.gate_episode_duration_ns_total
       << " gate_episode_duration_ns_max=" << mechanism.gate_episode_duration_ns_max
       << " gate_episode_duration_ns_mean=" << mechanism.gate_episode_duration_ns_mean
       << " evicted_pages_during_gate_episode_total="
       << mechanism.evicted_pages_during_gate_episode_total
       << " evicted_pages_during_gate_episode_max="
       << mechanism.evicted_pages_during_gate_episode_max
       << " evicted_pages_during_gate_episode_mean="
       << mechanism.evicted_pages_during_gate_episode_mean
       << " mu_evict_observed_mib_per_s=" << mechanism.mu_evict_observed_mib_per_s
       << " notify_open_source="
       << (mechanism.notify_open_source ? mechanism.notify_open_source : "")
       << " event_write_total=" << mechanism.event_write_total
       << " event_read_miss_total=" << mechanism.event_read_miss_total
       << " range_get_requests=" << mechanism.range_get_requests
       << " range_get_bytes=" << mechanism.range_get_bytes
       << " event_fsync_total=" << mechanism.event_fsync_total
       << " event_close_total=" << mechanism.event_close_total
       << " emergency_local_durable_stage_total=" << mechanism.emergency_local_durable_stage_total
       << " emergency_finalize_total=" << mechanism.emergency_finalize_total
       << " emergency_no_progress_total=" << mechanism.emergency_no_progress_total
       << " emergency_abort_total=" << mechanism.emergency_abort_total
       << " read_miss_pool_pending=" << mechanism.read_miss_pool_pending
       << " read_miss_pool_inflight=" << mechanism.read_miss_pool_inflight
       << " read_miss_pool_pending_peak=" << mechanism.read_miss_pool_pending_peak
       << " read_miss_pool_inflight_peak=" << mechanism.read_miss_pool_inflight_peak
       << " dispatcher_fsync_wait_pending_ms_max=" << mechanism.dispatcher_fsync_wait_pending_ms_max
       << " dispatcher_fsync_total_ms_max=" << mechanism.dispatcher_fsync_total_ms_max
       << " dispatcher_file_close_wait_pending_ms_max="
       << mechanism.dispatcher_file_close_wait_pending_ms_max
       << " dispatcher_file_close_total_ms_max="
       << mechanism.dispatcher_file_close_total_ms_max
       << " dispatcher_eviction_pressure_ms_max="
       << mechanism.dispatcher_eviction_pressure_ms_max
       << std::endl;
}
