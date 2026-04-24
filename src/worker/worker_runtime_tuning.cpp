#include "worker/worker_runtime_tuning.hpp"

#include <algorithm>
#include <cerrno>
#include <cmath>
#include <cctype>
#include <cstdlib>
#include <iostream>
#include <limits>
#include <sstream>
#include <string>
#include <thread>

#include "core/config.hpp"

namespace {

void log_worker_env_warning(const char* key,
                            const std::string& raw,
                            const std::string& reason,
                            WorkerEnvSource fallback_source = WorkerEnvSource::DEFAULT) {
    std::cerr << "[Worker][Config] WARNING: invalid env override"
              << " key=" << (key ? key : "UNKNOWN")
              << " raw=" << (raw.empty() ? "<EMPTY>" : raw)
              << " reason=" << reason
              << " fallback=" << worker_env_source_to_cstr(fallback_source)
              << std::endl;
}

std::string trim_copy(const char* raw) {
    if (!raw) {
        return std::string();
    }

    const std::string value(raw);
    size_t begin = 0;
    while (begin < value.size() &&
           std::isspace(static_cast<unsigned char>(value[begin])) != 0) {
        ++begin;
    }
    size_t end = value.size();
    while (end > begin &&
           std::isspace(static_cast<unsigned char>(value[end - 1])) != 0) {
        --end;
    }
    return value.substr(begin, end - begin);
}

bool parse_int64_strict(const std::string& raw, int64_t* value, std::string* reason) {
    if (!value) {
        if (reason) {
            *reason = "internal null output pointer";
        }
        return false;
    }
    if (raw.empty()) {
        if (reason) {
            *reason = "empty value";
        }
        return false;
    }

    errno = 0;
    char* end_ptr = nullptr;
    const long long parsed = std::strtoll(raw.c_str(), &end_ptr, 10);
    if (end_ptr == raw.c_str()) {
        if (reason) {
            *reason = "not an integer";
        }
        return false;
    }
    if (*end_ptr != '\0') {
        if (reason) {
            *reason = "contains non-integer suffix";
        }
        return false;
    }
    if (errno == ERANGE) {
        if (reason) {
            *reason = "integer out of range";
        }
        return false;
    }

    *value = static_cast<int64_t>(parsed);
    return true;
}

bool parse_double_strict(const std::string& raw, double* value, std::string* reason) {
    if (!value) {
        if (reason) {
            *reason = "internal null output pointer";
        }
        return false;
    }
    if (raw.empty()) {
        if (reason) {
            *reason = "empty value";
        }
        return false;
    }

    errno = 0;
    char* end_ptr = nullptr;
    const double parsed = std::strtod(raw.c_str(), &end_ptr);
    if (end_ptr == raw.c_str()) {
        if (reason) {
            *reason = "not a number";
        }
        return false;
    }
    if (*end_ptr != '\0') {
        if (reason) {
            *reason = "contains non-numeric suffix";
        }
        return false;
    }
    if (errno == ERANGE || !std::isfinite(parsed)) {
        if (reason) {
            *reason = "floating-point out of range";
        }
        return false;
    }

    *value = parsed;
    return true;
}

template <typename T>
WorkerRuntimeSetting<T> resolve_worker_integral_env_with_fallback(const char* key,
                                                                  const WorkerRuntimeSetting<T>& fallback,
                                                                  int64_t min_value,
                                                                  int64_t max_value) {
    const char* raw_env = std::getenv(key);
    if (!raw_env || raw_env[0] == '\0') {
        return fallback;
    }

    const std::string trimmed = trim_copy(raw_env);
    int64_t parsed = 0;
    std::string reason;
    if (!parse_int64_strict(trimmed, &parsed, &reason)) {
        log_worker_env_warning(key, raw_env, reason, fallback.source);
        return fallback;
    }

    if (parsed < min_value || parsed > max_value) {
        std::ostringstream oss;
        oss << "out_of_range[" << min_value << "," << max_value << "]";
        log_worker_env_warning(key, raw_env, oss.str(), fallback.source);
        return fallback;
    }

    return WorkerRuntimeSetting<T>{static_cast<T>(parsed), WorkerEnvSource::ENV};
}

template <typename T>
WorkerRuntimeSetting<T> resolve_worker_integral_env(const char* key,
                                                    T default_value,
                                                    int64_t min_value,
                                                    int64_t max_value) {
    return resolve_worker_integral_env_with_fallback(
        key,
        WorkerRuntimeSetting<T>{default_value, WorkerEnvSource::DEFAULT},
        min_value,
        max_value
    );
}

WorkerRuntimeSetting<double> resolve_worker_double_env(const char* key,
                                                       double default_value,
                                                       double min_value,
                                                       double max_value) {
    const char* raw_env = std::getenv(key);
    if (!raw_env || raw_env[0] == '\0') {
        return WorkerRuntimeSetting<double>{default_value, WorkerEnvSource::DEFAULT};
    }

    const std::string trimmed = trim_copy(raw_env);
    double parsed = 0.0;
    std::string reason;
    if (!parse_double_strict(trimmed, &parsed, &reason)) {
        log_worker_env_warning(key, raw_env, reason);
        return WorkerRuntimeSetting<double>{default_value, WorkerEnvSource::DEFAULT};
    }

    if (parsed < min_value || parsed > max_value) {
        std::ostringstream oss;
        oss << "out_of_range[" << min_value << "," << max_value << "]";
        log_worker_env_warning(key, raw_env, oss.str());
        return WorkerRuntimeSetting<double>{default_value, WorkerEnvSource::DEFAULT};
    }

    return WorkerRuntimeSetting<double>{parsed, WorkerEnvSource::ENV};
}

template <typename T>
void print_worker_runtime_setting(const char* key, const WorkerRuntimeSetting<T>& setting) {
    std::cout << "[Worker][Config] component=worker"
              << " key=" << key
              << " value=" << setting.value
              << " source=" << worker_env_source_to_cstr(setting.source)
              << std::endl;
}

template <typename T>
void print_worker_cache_policy_reserved_setting(const char* key, const WorkerRuntimeSetting<T>& setting) {
    std::cout << "[Worker][Config] component=worker"
              << " group=cache_policy_reserved"
              << " key=" << key
              << " value=" << setting.value
              << " source=" << worker_env_source_to_cstr(setting.source)
              << std::endl;
}

}  // namespace

WorkerRuntimeTuning g_worker_runtime_tuning = make_default_worker_runtime_tuning();
WorkerCachePolicyReservedTuning g_worker_cache_policy_reserved_tuning =
    make_default_worker_cache_policy_reserved_tuning();

const char* worker_env_source_to_cstr(WorkerEnvSource source) {
    switch (source) {
        case WorkerEnvSource::DEFAULT:
            return "default";
        case WorkerEnvSource::ENV:
            return "env";
        case WorkerEnvSource::DERIVED:
            return "derived";
    }
    return "unknown";
}

uint64_t derive_default_mpu_part_size_bytes(size_t page_size) {
    uint64_t part_size = std::max<uint64_t>(kS3MultipartMinPartSize, static_cast<uint64_t>(page_size));
    if (part_size < kS3MultipartPreferredPartSize) {
        const uint64_t aligned_preferred =
            ((kS3MultipartPreferredPartSize + static_cast<uint64_t>(page_size) - 1) /
             static_cast<uint64_t>(page_size)) *
            static_cast<uint64_t>(page_size);
        part_size = std::max(part_size, aligned_preferred);
    }
    return std::max<uint64_t>(part_size, kS3MultipartMinPartSize);
}

size_t derive_default_upload_parallelism(size_t hardware_threads,
                                         size_t min_threads,
                                         size_t max_threads) {
    return std::clamp<size_t>(
        (hardware_threads == 0 ? min_threads : hardware_threads / 2),
        min_threads,
        max_threads
    );
}

WorkerRuntimeTuning make_default_worker_runtime_tuning() {
    return WorkerRuntimeTuning{
        {kDefaultUploadRetryCount, WorkerEnvSource::DEFAULT},
        {kDefaultUploadRetryBaseDelayMs, WorkerEnvSource::DEFAULT},
        {kDefaultBackgroundTaskMinThreads, WorkerEnvSource::DEFAULT},
        {kDefaultBackgroundTaskMaxThreads, WorkerEnvSource::DEFAULT},
        {
            derive_default_upload_parallelism(
                static_cast<size_t>(std::thread::hardware_concurrency()),
                kDefaultBackgroundTaskMinThreads,
                kDefaultBackgroundTaskMaxThreads
            ),
            WorkerEnvSource::DERIVED
        },
        {
            derive_default_mpu_part_size_bytes(TachyonConfig::DEFAULT_PAGE_SIZE),
            WorkerEnvSource::DERIVED
        },
        {kDefaultS3ClientMaxConnections, WorkerEnvSource::DEFAULT},
        {kDefaultLocalDurablePublishIntentCoalesceMs, WorkerEnvSource::DEFAULT}
    };
}

WorkerCachePolicyReservedTuning make_default_worker_cache_policy_reserved_tuning() {
    return WorkerCachePolicyReservedTuning{
        {kSpearMinConfidence, WorkerEnvSource::DEFAULT},
        {kSpearPrefetchPages, WorkerEnvSource::DEFAULT},
        {kSpearMinFreeHeadroomRatio * 100.0, WorkerEnvSource::DEFAULT},
        {kEvictionTriggerFreeRatio * 100.0, WorkerEnvSource::DEFAULT},
        {kEvictionTargetFreeRatio * 100.0, WorkerEnvSource::DEFAULT},
        {kEvictionBatchPages, WorkerEnvSource::DEFAULT},
        {kEvictionTickMs, WorkerEnvSource::DEFAULT},
        {kEmergencyLocalDurableStageMaxFilesPerPass, WorkerEnvSource::DEFAULT},
        {kEmergencyFinalizeMinIntervalMs, WorkerEnvSource::DEFAULT},
        {kEmergencyNoProgressAbortStreak, WorkerEnvSource::DEFAULT},
        {kEmergencyFinalizeStormAbortStreak, WorkerEnvSource::DEFAULT}
    };
}

WorkerRuntimeTuning resolve_worker_runtime_tuning(size_t page_size, size_t hardware_threads) {
    WorkerRuntimeTuning tuning = make_default_worker_runtime_tuning();

    tuning.upload_retry_count = resolve_worker_integral_env<int>(
        "TACHYON_UPLOAD_RETRY_COUNT",
        kDefaultUploadRetryCount,
        0,
        std::numeric_limits<int>::max()
    );
    tuning.upload_retry_base_delay_ms = resolve_worker_integral_env<int>(
        "TACHYON_UPLOAD_RETRY_BASE_DELAY_MS",
        kDefaultUploadRetryBaseDelayMs,
        1,
        std::numeric_limits<int>::max()
    );
    tuning.background_task_min_threads = resolve_worker_integral_env<size_t>(
        "TACHYON_BACKGROUND_TASK_MIN_THREADS",
        kDefaultBackgroundTaskMinThreads,
        1,
        std::numeric_limits<int>::max()
    );
    tuning.background_task_max_threads = resolve_worker_integral_env<size_t>(
        "TACHYON_BACKGROUND_TASK_MAX_THREADS",
        kDefaultBackgroundTaskMaxThreads,
        1,
        std::numeric_limits<int>::max()
    );
    tuning.s3_max_connections = resolve_worker_integral_env<unsigned>(
        "TACHYON_S3_MAX_CONNECTIONS",
        kDefaultS3ClientMaxConnections,
        1,
        std::numeric_limits<int>::max()
    );
    tuning.local_durable_publish_intent_coalesce_ms = resolve_worker_integral_env<int>(
        "TACHYON_LOCAL_DURABLE_PUBLISH_INTENT_COALESCE_MS",
        kDefaultLocalDurablePublishIntentCoalesceMs,
        0,
        std::numeric_limits<int>::max()
    );

    if (tuning.background_task_max_threads.value < tuning.background_task_min_threads.value) {
        std::ostringstream reason;
        reason << "must be >= TACHYON_BACKGROUND_TASK_MIN_THREADS("
               << tuning.background_task_min_threads.value
               << ")";
        log_worker_env_warning(
            "TACHYON_BACKGROUND_TASK_MAX_THREADS",
            trim_copy(std::getenv("TACHYON_BACKGROUND_TASK_MAX_THREADS")),
            reason.str()
        );
        tuning.background_task_min_threads =
            WorkerRuntimeSetting<size_t>{kDefaultBackgroundTaskMinThreads, WorkerEnvSource::DEFAULT};
        tuning.background_task_max_threads =
            WorkerRuntimeSetting<size_t>{kDefaultBackgroundTaskMaxThreads, WorkerEnvSource::DEFAULT};
    }

    const WorkerRuntimeSetting<size_t> derived_upload_parallelism{
        derive_default_upload_parallelism(
            hardware_threads,
            tuning.background_task_min_threads.value,
            tuning.background_task_max_threads.value
        ),
        WorkerEnvSource::DERIVED
    };
    tuning.upload_parallelism = resolve_worker_integral_env_with_fallback<size_t>(
        "TACHYON_UPLOAD_PARALLELISM",
        derived_upload_parallelism,
        1,
        std::numeric_limits<int>::max()
    );

    const WorkerRuntimeSetting<uint64_t> derived_multipart_part_size{
        derive_default_mpu_part_size_bytes(page_size),
        WorkerEnvSource::DERIVED
    };
    tuning.s3_multipart_part_size_bytes = resolve_worker_integral_env_with_fallback<uint64_t>(
        "TACHYON_S3_MULTIPART_PART_SIZE_BYTES",
        derived_multipart_part_size,
        static_cast<int64_t>(kS3MultipartMinPartSize),
        std::numeric_limits<int64_t>::max()
    );

    return tuning;
}

WorkerCachePolicyReservedTuning resolve_worker_cache_policy_reserved_tuning() {
    WorkerCachePolicyReservedTuning tuning = make_default_worker_cache_policy_reserved_tuning();

    tuning.spear_min_confidence = resolve_worker_integral_env<uint32_t>(
        "TACHYON_SPEAR_MIN_CONFIDENCE",
        kSpearMinConfidence,
        0,
        static_cast<int64_t>(std::numeric_limits<uint32_t>::max())
    );
    tuning.spear_prefetch_pages = resolve_worker_integral_env<uint32_t>(
        "TACHYON_SPEAR_PREFETCH_PAGES",
        kSpearPrefetchPages,
        1,
        static_cast<int64_t>(std::numeric_limits<uint32_t>::max())
    );
    tuning.spear_min_free_headroom_ratio_pct = resolve_worker_double_env(
        "TACHYON_SPEAR_MIN_FREE_HEADROOM_RATIO_PCT",
        kSpearMinFreeHeadroomRatio * 100.0,
        0.0,
        100.0
    );
    tuning.eviction_trigger_free_ratio_pct = resolve_worker_double_env(
        "TACHYON_EVICTION_TRIGGER_FREE_RATIO_PCT",
        kEvictionTriggerFreeRatio * 100.0,
        0.0,
        100.0
    );
    tuning.eviction_target_free_ratio_pct = resolve_worker_double_env(
        "TACHYON_EVICTION_TARGET_FREE_RATIO_PCT",
        kEvictionTargetFreeRatio * 100.0,
        0.0,
        100.0
    );
    tuning.eviction_batch_pages = resolve_worker_integral_env<uint32_t>(
        "TACHYON_EVICTION_BATCH_PAGES",
        kEvictionBatchPages,
        1,
        static_cast<int64_t>(std::numeric_limits<uint32_t>::max())
    );
    tuning.eviction_tick_ms = resolve_worker_integral_env<int>(
        "TACHYON_EVICTION_TICK_MS",
        kEvictionTickMs,
        1,
        std::numeric_limits<int>::max()
    );
    tuning.emergency_local_durable_stage_max_files_per_pass = resolve_worker_integral_env<uint32_t>(
        "TACHYON_EMERGENCY_LOCAL_DURABLE_STAGE_MAX_FILES_PER_PASS",
        kEmergencyLocalDurableStageMaxFilesPerPass,
        1,
        static_cast<int64_t>(std::numeric_limits<uint32_t>::max())
    );
    tuning.emergency_finalize_min_interval_ms = resolve_worker_integral_env<int>(
        "TACHYON_EMERGENCY_FINALIZE_MIN_INTERVAL_MS",
        kEmergencyFinalizeMinIntervalMs,
        0,
        std::numeric_limits<int>::max()
    );
    tuning.emergency_no_progress_abort_streak = resolve_worker_integral_env<uint32_t>(
        "TACHYON_EMERGENCY_NO_PROGRESS_ABORT_STREAK",
        kEmergencyNoProgressAbortStreak,
        1,
        static_cast<int64_t>(std::numeric_limits<uint32_t>::max())
    );
    tuning.emergency_finalize_storm_abort_streak = resolve_worker_integral_env<uint32_t>(
        "TACHYON_EMERGENCY_FINALIZE_STORM_ABORT_STREAK",
        kEmergencyFinalizeStormAbortStreak,
        1,
        static_cast<int64_t>(std::numeric_limits<uint32_t>::max())
    );

    return tuning;
}

void print_worker_runtime_tuning(const WorkerRuntimeTuning& tuning,
                                 size_t page_size,
                                 size_t hardware_threads) {
    print_worker_runtime_setting("TACHYON_UPLOAD_RETRY_COUNT", tuning.upload_retry_count);
    print_worker_runtime_setting("TACHYON_UPLOAD_RETRY_BASE_DELAY_MS", tuning.upload_retry_base_delay_ms);
    print_worker_runtime_setting("TACHYON_BACKGROUND_TASK_MIN_THREADS", tuning.background_task_min_threads);
    print_worker_runtime_setting("TACHYON_BACKGROUND_TASK_MAX_THREADS", tuning.background_task_max_threads);
    std::cout << "[Worker][Config] component=worker"
              << " key=TACHYON_UPLOAD_PARALLELISM"
              << " value=" << tuning.upload_parallelism.value
              << " source=" << worker_env_source_to_cstr(tuning.upload_parallelism.source)
              << " hardware_threads=" << hardware_threads
              << " background_task_min_threads=" << tuning.background_task_min_threads.value
              << " background_task_max_threads=" << tuning.background_task_max_threads.value
              << std::endl;
    std::cout << "[Worker][Config] component=worker"
              << " key=TACHYON_S3_MULTIPART_PART_SIZE_BYTES"
              << " value=" << tuning.s3_multipart_part_size_bytes.value
              << " source=" << worker_env_source_to_cstr(tuning.s3_multipart_part_size_bytes.source)
              << " page_size=" << page_size
              << " s3_min_part_size=" << kS3MultipartMinPartSize
              << " s3_preferred_part_size=" << kS3MultipartPreferredPartSize
              << std::endl;
    print_worker_runtime_setting("TACHYON_S3_MAX_CONNECTIONS", tuning.s3_max_connections);
    print_worker_runtime_setting(
        "TACHYON_LOCAL_DURABLE_PUBLISH_INTENT_COALESCE_MS",
        tuning.local_durable_publish_intent_coalesce_ms);
}

void print_worker_cache_policy_reserved_tuning(const WorkerCachePolicyReservedTuning& tuning) {
    print_worker_cache_policy_reserved_setting(
        "TACHYON_SPEAR_MIN_CONFIDENCE",
        tuning.spear_min_confidence);
    print_worker_cache_policy_reserved_setting(
        "TACHYON_SPEAR_PREFETCH_PAGES",
        tuning.spear_prefetch_pages);
    print_worker_cache_policy_reserved_setting(
        "TACHYON_SPEAR_MIN_FREE_HEADROOM_RATIO_PCT",
        tuning.spear_min_free_headroom_ratio_pct);
    print_worker_cache_policy_reserved_setting(
        "TACHYON_EVICTION_TRIGGER_FREE_RATIO_PCT",
        tuning.eviction_trigger_free_ratio_pct);
    print_worker_cache_policy_reserved_setting(
        "TACHYON_EVICTION_TARGET_FREE_RATIO_PCT",
        tuning.eviction_target_free_ratio_pct);
    print_worker_cache_policy_reserved_setting(
        "TACHYON_EVICTION_BATCH_PAGES",
        tuning.eviction_batch_pages);
    print_worker_cache_policy_reserved_setting(
        "TACHYON_EVICTION_TICK_MS",
        tuning.eviction_tick_ms);
    print_worker_cache_policy_reserved_setting(
        "TACHYON_EMERGENCY_LOCAL_DURABLE_STAGE_MAX_FILES_PER_PASS",
        tuning.emergency_local_durable_stage_max_files_per_pass);
    print_worker_cache_policy_reserved_setting(
        "TACHYON_EMERGENCY_FINALIZE_MIN_INTERVAL_MS",
        tuning.emergency_finalize_min_interval_ms);
    print_worker_cache_policy_reserved_setting(
        "TACHYON_EMERGENCY_NO_PROGRESS_ABORT_STREAK",
        tuning.emergency_no_progress_abort_streak);
    print_worker_cache_policy_reserved_setting(
        "TACHYON_EMERGENCY_FINALIZE_STORM_ABORT_STREAK",
        tuning.emergency_finalize_storm_abort_streak);
}
