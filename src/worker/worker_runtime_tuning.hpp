#pragma once

#include <cstddef>
#include <cstdint>

inline constexpr int kDefaultUploadRetryCount = 3;
inline constexpr int kDefaultUploadRetryBaseDelayMs = 200;
inline constexpr size_t kDefaultBackgroundTaskMinThreads = 10;
inline constexpr size_t kDefaultBackgroundTaskMaxThreads = 16;
inline constexpr unsigned kDefaultS3ClientMaxConnections = 64;
inline constexpr uint32_t kSpearMinConfidence = 2;
inline constexpr uint32_t kSpearPrefetchPages = 4;
inline constexpr double kSpearMinFreeHeadroomRatio = 0.30;
inline constexpr double kEvictionTriggerFreeRatio = 0.15;
inline constexpr double kEvictionTargetFreeRatio = 0.35;
inline constexpr uint32_t kEvictionBatchPages = 128;
inline constexpr int kEvictionTickMs = 100;
inline constexpr uint32_t kEmergencyLocalDurableStageMaxFilesPerPass = 2;
inline constexpr int kEmergencyFinalizeMinIntervalMs = 1000;
inline constexpr uint32_t kEmergencyNoProgressAbortStreak = 20;
inline constexpr uint32_t kEmergencyFinalizeStormAbortStreak = 6;
inline constexpr int kDefaultLocalDurablePublishIntentCoalesceMs = 5;
inline constexpr uint64_t kS3MultipartMinPartSize = 5ULL * 1024ULL * 1024ULL;
inline constexpr uint64_t kS3MultipartPreferredPartSize = 8ULL * 1024ULL * 1024ULL;

enum class WorkerEnvSource : uint8_t {
    DEFAULT = 0,
    ENV = 1,
    DERIVED = 2
};

const char* worker_env_source_to_cstr(WorkerEnvSource source);

template <typename T>
struct WorkerRuntimeSetting {
    T value;
    WorkerEnvSource source;
};

struct WorkerRuntimeTuning {
    WorkerRuntimeSetting<int> upload_retry_count;
    WorkerRuntimeSetting<int> upload_retry_base_delay_ms;
    WorkerRuntimeSetting<size_t> background_task_min_threads;
    WorkerRuntimeSetting<size_t> background_task_max_threads;
    WorkerRuntimeSetting<size_t> upload_parallelism;
    WorkerRuntimeSetting<uint64_t> s3_multipart_part_size_bytes;
    WorkerRuntimeSetting<unsigned> s3_max_connections;
    WorkerRuntimeSetting<int> local_durable_publish_intent_coalesce_ms;
};

struct WorkerCachePolicyReservedTuning {
    WorkerRuntimeSetting<uint32_t> spear_min_confidence;
    WorkerRuntimeSetting<uint32_t> spear_prefetch_pages;
    WorkerRuntimeSetting<double> spear_min_free_headroom_ratio_pct;
    WorkerRuntimeSetting<double> eviction_trigger_free_ratio_pct;
    WorkerRuntimeSetting<double> eviction_target_free_ratio_pct;
    WorkerRuntimeSetting<uint32_t> eviction_batch_pages;
    WorkerRuntimeSetting<int> eviction_tick_ms;
    WorkerRuntimeSetting<uint32_t> emergency_local_durable_stage_max_files_per_pass;
    WorkerRuntimeSetting<int> emergency_finalize_min_interval_ms;
    WorkerRuntimeSetting<uint32_t> emergency_no_progress_abort_streak;
    WorkerRuntimeSetting<uint32_t> emergency_finalize_storm_abort_streak;
};

uint64_t derive_default_mpu_part_size_bytes(size_t page_size);
size_t derive_default_upload_parallelism(size_t hardware_threads,
                                         size_t min_threads,
                                         size_t max_threads);

WorkerRuntimeTuning make_default_worker_runtime_tuning();
WorkerCachePolicyReservedTuning make_default_worker_cache_policy_reserved_tuning();
WorkerRuntimeTuning resolve_worker_runtime_tuning(size_t page_size, size_t hardware_threads);
WorkerCachePolicyReservedTuning resolve_worker_cache_policy_reserved_tuning();

void print_worker_runtime_tuning(const WorkerRuntimeTuning& tuning,
                                 size_t page_size,
                                 size_t hardware_threads);
void print_worker_cache_policy_reserved_tuning(const WorkerCachePolicyReservedTuning& tuning);

extern WorkerRuntimeTuning g_worker_runtime_tuning;
extern WorkerCachePolicyReservedTuning g_worker_cache_policy_reserved_tuning;
