#include <iostream>
#include <thread>
#include <chrono>
#include <atomic>
#include <csignal>
#include <fstream>
#include <signal.h>
#include <sstream>
#include <streambuf>
#include <random>
#include <array>
#include <algorithm>
#include <cassert>
#include <cctype>
#include <cmath>
#include <climits>
#include <condition_variable>
#include <cstddef>
#include <cstdint>
#include <cerrno>
#include <cstdlib>
#include <functional>
#include <cstring>
#include <iomanip>
#include <mutex>
#include <queue>
#include <unordered_map>
#include <unordered_set>
#include <vector>
#include <memory>
#include <limits>
#include <unistd.h>
// AWS SDK Headers
#include <aws/core/Aws.h>
#include <aws/s3/S3Client.h>
#include <aws/s3/model/PutObjectRequest.h>
#include <aws/s3/model/ListObjectsV2Request.h>
#include <aws/s3/model/ListObjectsV2Result.h>
#include <aws/s3/model/HeadBucketRequest.h>
#include <aws/s3/model/HeadObjectRequest.h>
#include <aws/s3/model/CreateBucketRequest.h>
#include <aws/core/auth/AWSCredentialsProvider.h>
#include <aws/core/http/HttpTypes.h>
#include <aws/s3/model/GetObjectRequest.h>
#include <aws/s3/model/CreateMultipartUploadRequest.h>
#include <aws/s3/model/UploadPartRequest.h>
#include <aws/s3/model/UploadPartCopyRequest.h>
#include <aws/s3/model/CompleteMultipartUploadRequest.h>
#include <aws/s3/model/CompletedMultipartUpload.h>
#include <aws/s3/model/CompletedPart.h>
#include <aws/s3/model/AbortMultipartUploadRequest.h>

// Core Headers
#include "core/shm_manager.hpp"
#include "core/layout.hpp"
#include "core/ring_buffer.hpp"
#include "core/config.hpp"
#include "core/allocator.hpp" 
#include "core/file_registry.hpp"
#include "core/file_crc32.hpp"
#include "core/per_file_rwlock.hpp"
#include "core/sync_barrier_recovery.hpp"
#include "core/per_file_lock_tuning.hpp"
#include "core/backpressure.hpp"
#include "worker/active_mpu_policy.hpp"
#include "worker/immutable_extent_catalog.hpp"
#include "worker/manifest_journal.hpp"
#include "worker/remote_base_fetch_guard.hpp"

class BackgroundFlushPool;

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
std::atomic<uint64_t> g_bench_q3_emergency_flush_total{0};
std::atomic<uint64_t> g_bench_q3_emergency_finalize_total{0};
std::atomic<uint64_t> g_bench_q3_emergency_no_progress_total{0};
std::atomic<uint64_t> g_bench_q3_emergency_abort_total{0};
std::atomic<uint64_t> g_bench_q3_dispatcher_fsync_wait_pending_ms_max{0};
std::atomic<uint64_t> g_bench_q3_dispatcher_fsync_total_ms_max{0};
std::atomic<uint64_t> g_bench_q3_dispatcher_file_close_wait_pending_ms_max{0};
std::atomic<uint64_t> g_bench_q3_dispatcher_file_close_total_ms_max{0};
std::atomic<uint64_t> g_bench_q3_dispatcher_eviction_pressure_ms_max{0};
std::atomic<BackgroundFlushPool*> g_bench_q3_read_miss_pool_observer{nullptr};
std::atomic<tachyon::worker::ImmutableExtentCatalog*> g_immutable_extent_catalog{nullptr};

struct ManifestPublicationRegistry {
    std::mutex mutex;
    std::filesystem::path journal_path;
    tachyon::worker::ImmutableExtentCatalog* catalog{nullptr};
    std::unordered_map<uint32_t, std::unique_ptr<tachyon::worker::manifest_journal::ManifestPublicationState>>
        states_by_meta_offset;
    std::unordered_map<uint32_t, tachyon::worker::manifest_journal::ManifestRecoveredFileState>
        bootstrap_recovery_states_by_meta_offset;
};

std::atomic<ManifestPublicationRegistry*> g_manifest_publication_registry{nullptr};

struct ReadMissManifestPlan {
    std::vector<tachyon::worker::manifest_journal::ManifestReadSegment> segments;
    uint64_t planned_bytes{0};
    uint64_t reader_pin_token{0};
};

tachyon::worker::manifest_journal::ManifestPublicationState* ensure_manifest_publication_state_locked(
    ManifestPublicationRegistry* publication_registry,
    uint32_t meta_offset) {
    if (!publication_registry) {
        return nullptr;
    }

    auto [it, inserted] = publication_registry->states_by_meta_offset.try_emplace(
        meta_offset,
        std::make_unique<tachyon::worker::manifest_journal::ManifestPublicationState>(
            publication_registry->journal_path,
            publication_registry->catalog));
    auto* publication_state = it->second.get();
    if (inserted && publication_state) {
        const auto recovery_it =
            publication_registry->bootstrap_recovery_states_by_meta_offset.find(meta_offset);
        if (recovery_it != publication_registry->bootstrap_recovery_states_by_meta_offset.end()) {
            publication_state->seed_visible_head(recovery_it->second);
        }
    }
    return publication_state;
}

struct BenchQ3BackpressureObserverState {
    std::mutex mutex;
    bool initialized = false;
    BackpressureGateState last_gate_state = BackpressureGateState::DISABLED;
    uint32_t last_wakeup_seq = 0;
};

BenchQ3BackpressureObserverState g_bench_q3_backpressure_observer_state;

void signal_handler(int) {
    g_running.store(false, std::memory_order_relaxed);
}

constexpr int kDefaultUploadRetryCount = 3;
constexpr int kDefaultUploadRetryBaseDelayMs = 200;
constexpr size_t kDefaultBackgroundFlushMinThreads = 10;
constexpr size_t kDefaultBackgroundFlushMaxThreads = 16;
constexpr int kDefaultBackgroundFlushDebounceMs = 200;
constexpr unsigned kDefaultS3ClientMaxConnections = 64;
constexpr uint32_t kSpearMinConfidence = 2;
constexpr uint32_t kSpearPrefetchPages = 4;
constexpr double kSpearMinFreeHeadroomRatio = 0.30;
constexpr double kEvictionTriggerFreeRatio = 0.15;
constexpr double kEvictionTargetFreeRatio = 0.35;
constexpr uint32_t kEvictionBatchPages = 128;
constexpr uint32_t kSpearKeepWindowPages = 8;
constexpr uint32_t kFallbackKeepWindowPages = 2;
constexpr int kEvictionTickMs = 100;
constexpr uint32_t kEmergencyFlushMaxFilesPerPass = 2;
constexpr int kEmergencyFinalizeMinIntervalMs = 1000;
constexpr int kEmergencyContendedMaintenanceMinIntervalMs = 250;
constexpr int kEmergencyFinalizeForegroundQuietMs = 1000;
constexpr uint32_t kEmergencyFinalizeNoProgressCooldownStreak = 2;
constexpr int kEmergencyFinalizeNoProgressCooldownMs = 1500;
constexpr uint32_t kEmergencyNoProgressAbortStreak = 20;
constexpr uint32_t kEmergencyFinalizeStormAbortStreak = 6;
// Protocol boundary: multipart sizing must continue to obey S3 min-part and part-count limits.
constexpr uint64_t kS3MultipartMinPartSize = 5ULL * 1024ULL * 1024ULL;
constexpr uint64_t kS3MultipartPreferredPartSize = 8ULL * 1024ULL * 1024ULL;
// Security boundary: owner tag domains lock ownership semantics; runtime override is forbidden.
constexpr uint64_t kWorkerPerFileOwnerTag = 0x574F524B45520000ULL; // "WORKER"
constexpr uint64_t kSharedMemoryOwnerTakeoverThresholdNs = 5ULL * 1000ULL * 1000ULL * 1000ULL;

thread_local uint32_t g_worker_allocator_lock_depth = 0;

enum class WorkerEnvSource : uint8_t {
    DEFAULT = 0,
    ENV = 1,
    DERIVED = 2
};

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

bool maybe_publish_manifest_generation(uint32_t meta_offset,
                                       const FileMeta* meta,
                                       const char* reason_tag,
                                       std::string* error) {
    auto* publication_registry = g_manifest_publication_registry.load(std::memory_order_acquire);
    auto* extent_catalog = g_immutable_extent_catalog.load(std::memory_order_acquire);
    if (!publication_registry) {
        if (error) {
            *error = "manifest publication registry unavailable";
        }
        return false;
    }
    if (!extent_catalog) {
        if (error) {
            *error = "immutable extent catalog unavailable";
        }
        return false;
    }
    if (!meta) {
        if (error) {
            *error = "file metadata unavailable for manifest publish";
        }
        return false;
    }

    tachyon::worker::manifest_journal::ManifestPublicationState* publication_state = nullptr;
    {
        std::lock_guard<std::mutex> guard(publication_registry->mutex);
        publication_state = ensure_manifest_publication_state_locked(publication_registry, meta_offset);
    }
    if (!publication_state) {
        if (error) {
            *error = "manifest publication state unavailable";
        }
        return false;
    }

    const auto staged_extents = extent_catalog->snapshot_staged_extents(meta_offset);
    const auto& visible_head = publication_state->visible_head();
    const bool needs_initial_base_visibility_publish =
        !visible_head.has_visible_generation &&
        staged_extents.empty() &&
        meta->file_size > 0;
    const bool needs_publish =
        needs_initial_base_visibility_publish ||
        !staged_extents.empty() ||
        (visible_head.has_visible_generation && visible_head.visible_file_size != meta->file_size);
    if (!needs_publish) {
        return true;
    }

    if (staged_extents.size() > UINT32_MAX ||
        visible_head.visible_extents.size() > UINT32_MAX) {
        if (error) {
            *error = "manifest publish extent count overflow";
        }
        return false;
    }

    uint64_t staged_bytes = 0;
    for (const auto& staged : staged_extents) {
        if (staged_bytes > UINT64_MAX - staged.record.logical_length) {
            if (error) {
                *error = "manifest publish staged byte count overflow";
            }
            return false;
        }
        staged_bytes += staged.record.logical_length;
    }

    const uint64_t parent_generation =
        visible_head.has_visible_generation ? visible_head.generation.generation : 0;
    if (parent_generation == std::numeric_limits<uint64_t>::max()) {
        if (error) {
            *error = "manifest generation overflow";
        }
        return false;
    }

    ManifestGenerationId generation{};
    generation.parent_generation = parent_generation;
    generation.generation = parent_generation + 1;

    ManifestStageBudgetReservation reservation{};
    reservation.reserved_bytes = staged_bytes;
    reservation.validated_bytes = staged_bytes;
    reservation.reserved_extent_count = static_cast<uint32_t>(staged_extents.size());
    reservation.staged_extent_count = static_cast<uint32_t>(staged_extents.size());
    reservation.retired_extent_count = static_cast<uint32_t>(visible_head.visible_extents.size());
    reservation.reclaimable_extent_count = reservation.retired_extent_count;

    if (!publication_state->publish(meta_offset, generation, meta->file_size, reservation, error)) {
        return false;
    }

    const auto& committed_head = publication_state->visible_head();
    std::cout << "[Worker] Manifest publish committed"
              << " reason=" << (reason_tag ? reason_tag : "UNKNOWN")
              << " file=" << meta->filename
              << " meta_offset=" << meta_offset
              << " generation=" << committed_head.generation.generation
              << " parent_generation=" << committed_head.generation.parent_generation
              << " visible_file_size=" << committed_head.visible_file_size
              << " visible_extent_count=" << committed_head.visible_extents.size()
              << " staged_extent_count=" << staged_extents.size()
              << " retired_extent_count=" << committed_head.retired_extent_ids.size()
              << std::endl;
    return true;
}

bool plan_read_miss_from_visible_manifest(uint32_t meta_offset,
                                          uint64_t logical_offset,
                                          uint64_t max_length,
                                          ReadMissManifestPlan* out_plan,
                                          std::string* error) {
    if (!out_plan) {
        if (error) {
            *error = "manifest read plan output is null";
        }
        return false;
    }
    *out_plan = ReadMissManifestPlan{};

    auto* publication_registry = g_manifest_publication_registry.load(std::memory_order_acquire);
    if (!publication_registry) {
        if (error) {
            *error = "manifest publication registry unavailable";
        }
        return false;
    }

    std::lock_guard<std::mutex> guard(publication_registry->mutex);
    auto* publication_state = ensure_manifest_publication_state_locked(publication_registry, meta_offset);
    if (!publication_state) {
        if (error) {
            *error = "manifest publication state unavailable";
        }
        return false;
    }

    std::vector<tachyon::worker::manifest_journal::ManifestReadSegment> segments;
    if (!tachyon::worker::manifest_journal::resolve_read_segments_for_visible_manifest(
            publication_state->visible_head(),
            logical_offset,
            max_length,
            &segments,
            error)) {
        return false;
    }

    uint64_t planned_bytes = 0;
    for (const auto& segment : segments) {
        if (segment.logical_length > (std::numeric_limits<uint64_t>::max() - planned_bytes)) {
            if (error) {
                *error = "manifest read planned byte count overflow";
            }
            return false;
        }
        planned_bytes += segment.logical_length;
    }

    uint64_t reader_pin_token = 0;
    if (!segments.empty() &&
        !publication_state->pin_visible_generation(&reader_pin_token, nullptr)) {
        if (error) {
            *error = "manifest read failed to pin visible generation";
        }
        return false;
    }

    out_plan->segments = std::move(segments);
    out_plan->planned_bytes = planned_bytes;
    out_plan->reader_pin_token = reader_pin_token;
    return true;
}

void release_read_miss_manifest_pin(uint32_t meta_offset, uint64_t pin_token) {
    if (pin_token == 0) {
        return;
    }

    auto* publication_registry = g_manifest_publication_registry.load(std::memory_order_acquire);
    if (!publication_registry) {
        return;
    }

    std::lock_guard<std::mutex> guard(publication_registry->mutex);
    const auto it = publication_registry->states_by_meta_offset.find(meta_offset);
    if (it == publication_registry->states_by_meta_offset.end() || !it->second) {
        return;
    }

    it->second->unpin_visible_generation(pin_token, nullptr);
}

template <typename T>
struct WorkerRuntimeSetting {
    T value;
    WorkerEnvSource source;
};

struct WorkerRuntimeTuning {
    WorkerRuntimeSetting<int> upload_retry_count;
    WorkerRuntimeSetting<int> upload_retry_base_delay_ms;
    WorkerRuntimeSetting<size_t> background_flush_min_threads;
    WorkerRuntimeSetting<size_t> background_flush_max_threads;
    WorkerRuntimeSetting<int> background_flush_debounce_ms;
    WorkerRuntimeSetting<size_t> upload_parallelism;
    WorkerRuntimeSetting<uint64_t> s3_multipart_part_size_bytes;
    WorkerRuntimeSetting<unsigned> s3_max_connections;
};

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

struct WorkerCachePolicyReservedTuning {
    WorkerRuntimeSetting<uint32_t> spear_min_confidence;
    WorkerRuntimeSetting<uint32_t> spear_prefetch_pages;
    WorkerRuntimeSetting<double> spear_min_free_headroom_ratio_pct;
    WorkerRuntimeSetting<double> eviction_trigger_free_ratio_pct;
    WorkerRuntimeSetting<double> eviction_target_free_ratio_pct;
    WorkerRuntimeSetting<uint32_t> eviction_batch_pages;
    WorkerRuntimeSetting<int> eviction_tick_ms;
    WorkerRuntimeSetting<uint32_t> emergency_flush_max_files_per_pass;
    WorkerRuntimeSetting<int> emergency_finalize_min_interval_ms;
    WorkerRuntimeSetting<uint32_t> emergency_no_progress_abort_streak;
    WorkerRuntimeSetting<uint32_t> emergency_finalize_storm_abort_streak;
};

WorkerRuntimeTuning make_default_worker_runtime_tuning() {
    return WorkerRuntimeTuning{
        {kDefaultUploadRetryCount, WorkerEnvSource::DEFAULT},
        {kDefaultUploadRetryBaseDelayMs, WorkerEnvSource::DEFAULT},
        {kDefaultBackgroundFlushMinThreads, WorkerEnvSource::DEFAULT},
        {kDefaultBackgroundFlushMaxThreads, WorkerEnvSource::DEFAULT},
        {kDefaultBackgroundFlushDebounceMs, WorkerEnvSource::DEFAULT},
        {
            derive_default_upload_parallelism(
                static_cast<size_t>(std::thread::hardware_concurrency()),
                kDefaultBackgroundFlushMinThreads,
                kDefaultBackgroundFlushMaxThreads
            ),
            WorkerEnvSource::DERIVED
        },
        {
            derive_default_mpu_part_size_bytes(TachyonConfig::DEFAULT_PAGE_SIZE),
            WorkerEnvSource::DERIVED
        },
        {kDefaultS3ClientMaxConnections, WorkerEnvSource::DEFAULT}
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
        {kEmergencyFlushMaxFilesPerPass, WorkerEnvSource::DEFAULT},
        {kEmergencyFinalizeMinIntervalMs, WorkerEnvSource::DEFAULT},
        {kEmergencyNoProgressAbortStreak, WorkerEnvSource::DEFAULT},
        {kEmergencyFinalizeStormAbortStreak, WorkerEnvSource::DEFAULT}
    };
}

WorkerRuntimeTuning g_worker_runtime_tuning = make_default_worker_runtime_tuning();
WorkerCachePolicyReservedTuning g_worker_cache_policy_reserved_tuning =
    make_default_worker_cache_policy_reserved_tuning();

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
    tuning.background_flush_min_threads = resolve_worker_integral_env<size_t>(
        "TACHYON_BACKGROUND_FLUSH_MIN_THREADS",
        kDefaultBackgroundFlushMinThreads,
        1,
        std::numeric_limits<int>::max()
    );
    tuning.background_flush_max_threads = resolve_worker_integral_env<size_t>(
        "TACHYON_BACKGROUND_FLUSH_MAX_THREADS",
        kDefaultBackgroundFlushMaxThreads,
        1,
        std::numeric_limits<int>::max()
    );
    tuning.background_flush_debounce_ms = resolve_worker_integral_env<int>(
        "TACHYON_BACKGROUND_FLUSH_DEBOUNCE_MS",
        kDefaultBackgroundFlushDebounceMs,
        1,
        std::numeric_limits<int>::max()
    );
    tuning.s3_max_connections = resolve_worker_integral_env<unsigned>(
        "TACHYON_S3_MAX_CONNECTIONS",
        kDefaultS3ClientMaxConnections,
        1,
        std::numeric_limits<int>::max()
    );

    if (tuning.background_flush_max_threads.value < tuning.background_flush_min_threads.value) {
        std::ostringstream reason;
        reason << "must be >= TACHYON_BACKGROUND_FLUSH_MIN_THREADS("
               << tuning.background_flush_min_threads.value
               << ")";
        log_worker_env_warning(
            "TACHYON_BACKGROUND_FLUSH_MAX_THREADS",
            trim_copy(std::getenv("TACHYON_BACKGROUND_FLUSH_MAX_THREADS")),
            reason.str()
        );
        tuning.background_flush_min_threads =
            WorkerRuntimeSetting<size_t>{kDefaultBackgroundFlushMinThreads, WorkerEnvSource::DEFAULT};
        tuning.background_flush_max_threads =
            WorkerRuntimeSetting<size_t>{kDefaultBackgroundFlushMaxThreads, WorkerEnvSource::DEFAULT};
    }

    const WorkerRuntimeSetting<size_t> derived_upload_parallelism{
        derive_default_upload_parallelism(
            hardware_threads,
            tuning.background_flush_min_threads.value,
            tuning.background_flush_max_threads.value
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
    tuning.emergency_flush_max_files_per_pass = resolve_worker_integral_env<uint32_t>(
        "TACHYON_EMERGENCY_FLUSH_MAX_FILES_PER_PASS",
        kEmergencyFlushMaxFilesPerPass,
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

template <typename T>
void print_worker_runtime_setting(const char* key, const WorkerRuntimeSetting<T>& setting) {
    std::cout << "[Worker][Config] component=worker"
              << " key=" << key
              << " value=" << setting.value
              << " source=" << worker_env_source_to_cstr(setting.source)
              << std::endl;
}

void print_worker_runtime_tuning(const WorkerRuntimeTuning& tuning,
                                 size_t page_size,
                                 size_t hardware_threads) {
    print_worker_runtime_setting("TACHYON_UPLOAD_RETRY_COUNT", tuning.upload_retry_count);
    print_worker_runtime_setting("TACHYON_UPLOAD_RETRY_BASE_DELAY_MS", tuning.upload_retry_base_delay_ms);
    print_worker_runtime_setting("TACHYON_BACKGROUND_FLUSH_MIN_THREADS", tuning.background_flush_min_threads);
    print_worker_runtime_setting("TACHYON_BACKGROUND_FLUSH_MAX_THREADS", tuning.background_flush_max_threads);
    print_worker_runtime_setting("TACHYON_BACKGROUND_FLUSH_DEBOUNCE_MS", tuning.background_flush_debounce_ms);
    std::cout << "[Worker][Config] component=worker"
              << " key=TACHYON_UPLOAD_PARALLELISM"
              << " value=" << tuning.upload_parallelism.value
              << " source=" << worker_env_source_to_cstr(tuning.upload_parallelism.source)
              << " hardware_threads=" << hardware_threads
              << " background_flush_min_threads=" << tuning.background_flush_min_threads.value
              << " background_flush_max_threads=" << tuning.background_flush_max_threads.value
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
        "TACHYON_EMERGENCY_FLUSH_MAX_FILES_PER_PASS",
        tuning.emergency_flush_max_files_per_pass);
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

bool parse_obs_env_flag(const char* value) {
    if (!value || value[0] == '\0') {
        return false;
    }

    std::string normalized(value);
    std::transform(
        normalized.begin(),
        normalized.end(),
        normalized.begin(),
        [](unsigned char ch) { return static_cast<char>(std::tolower(ch)); });
    return normalized == "1" || normalized == "true" || normalized == "yes" || normalized == "on";
}

bool lock_obs_enabled() {
    static const bool enabled = parse_obs_env_flag(std::getenv("TACHYON_LOCK_OBS_ENABLE"));
    return enabled;
}

const PerFileLockTuning::ResolvedPerFileLockTiming& worker_lock_timing() {
    return PerFileLockTuning::WorkerRuntime();
}

void print_worker_lock_timing() {
    const auto& timing = worker_lock_timing();
    std::cout << "[Worker][PerFileLock] component=worker"
              << " timeout_ms=" << PerFileLockTuning::ns_to_ms(timing.timeout_ns)
              << " lease_ms=" << PerFileLockTuning::ns_to_ms(timing.lease_ns)
              << " source=" << PerFileLockTuning::timing_source_to_cstr(timing.source)
              << std::endl;
}

uint64_t elapsed_wait_ms(const std::chrono::steady_clock::time_point& begin) {
    const auto delta = std::chrono::steady_clock::now() - begin;
    return static_cast<uint64_t>(std::chrono::duration_cast<std::chrono::milliseconds>(delta).count());
}

void update_atomic_max(std::atomic<uint64_t>& target, uint64_t candidate) {
    uint64_t observed = target.load(std::memory_order_acquire);
    while (candidate > observed &&
           !target.compare_exchange_weak(
               observed,
               candidate,
               std::memory_order_acq_rel,
               std::memory_order_acquire)) {
    }
}

class ScopedTimingMaxRecorder {
public:
    explicit ScopedTimingMaxRecorder(std::atomic<uint64_t>* target, bool enabled = true)
        : target_(target),
          enabled_(enabled && target != nullptr),
          begin_(std::chrono::steady_clock::now()) {}

    ~ScopedTimingMaxRecorder() {
        if (!enabled_) {
            return;
        }
        update_atomic_max(*target_, elapsed_wait_ms(begin_));
    }

    uint64_t elapsed_ms() const {
        return elapsed_wait_ms(begin_);
    }

private:
    std::atomic<uint64_t>* target_ = nullptr;
    bool enabled_ = false;
    std::chrono::steady_clock::time_point begin_;
};

std::string sanitize_obs_value(const std::string& raw) {
    if (raw.empty()) {
        return "NA";
    }

    std::string sanitized;
    sanitized.reserve(raw.size());
    for (unsigned char ch : raw) {
        if (std::isalnum(ch) || ch == '/' || ch == '.' || ch == '_' || ch == '-' || ch == ':') {
            sanitized.push_back(static_cast<char>(ch));
        } else {
            sanitized.push_back('_');
        }
    }
    return sanitized.empty() ? "NA" : sanitized;
}

const char* worker_page_state_to_cstr(PageState state) {
    switch (state) {
        case PageState::FREE:
            return "FREE";
        case PageState::ALLOCATED:
            return "ALLOCATED";
        case PageState::FETCHING:
            return "FETCHING";
        case PageState::READY:
            return "READY";
    }
    return "UNKNOWN";
}

bool is_lt2_single_bench_path(const char* path) {
    static constexpr char kPrefix[] = "/tachyon/h6b2_single_bench_";
    if (!path) {
        return false;
    }
    return std::strncmp(path, kPrefix, sizeof(kPrefix) - 1) == 0;
}

bool should_trace_lt2_read_miss(const FileMeta* meta) {
    return meta && meta->is_valid && is_lt2_single_bench_path(meta->filename);
}

void emit_lt2_read_miss_trace(std::ostream& os,
                              const char* stage,
                              const char* pool_name,
                              const FileMeta* meta,
                              uint32_t meta_offset,
                              const Page* page,
                              uint32_t page_offset,
                              bool is_speculative,
                              const std::string& extra = std::string()) {
    if (!should_trace_lt2_read_miss(meta)) {
        return;
    }

    const PageState page_state =
        page ? page->state.load(std::memory_order_acquire) : PageState::FREE;
    const uint64_t file_offset = page ? page->file_offset : 0;
    const uint64_t data_len = page ? page->data_len : 0;
    const uint32_t pin_count =
        page ? page->pin_count.load(std::memory_order_acquire) : 0;

    os << "lt2_read_miss_v1"
       << " stage=" << (stage ? stage : "unknown")
       << " pool=" << (pool_name ? pool_name : "unknown")
       << " path=" << sanitize_obs_value(meta->filename)
       << " meta_offset=" << meta_offset
       << " page_offset=" << page_offset
       << " file_offset=" << file_offset
       << " data_len=" << data_len
       << " pin_count=" << pin_count
       << " page_state=" << worker_page_state_to_cstr(page_state)
       << " meta_file_size=" << meta->file_size
       << " speculative=" << (is_speculative ? 1 : 0);
    if (!extra.empty()) {
        os << extra;
    }
    os << std::endl;
}

void emit_obs_v1(std::ostream& os,
                 const std::string& legacy_prefix,
                 const char* component,
                 const std::string& path,
                 const char* phase,
                 const char* op,
                 uint32_t meta_offset,
                 uint64_t owner_session,
                 uint64_t lock_epoch,
                 uint64_t wait_ms,
                 int timeout,
                 int retry_idx,
                 int retry_max,
                 const char* result,
                 int err_code) {
    if (!lock_obs_enabled()) {
        return;
    }

    os << legacy_prefix
       << " | obs_v1 component=" << (component ? component : "unknown")
       << " path=" << sanitize_obs_value(path)
       << " phase=" << (phase ? phase : "unknown")
       << " op=" << (op ? op : "unknown")
       << " meta_offset=" << meta_offset
       << " owner_session=" << owner_session
       << " lock_epoch=" << lock_epoch
       << " wait_ms=" << wait_ms
       << " timeout=" << timeout
       << " retry_idx=" << retry_idx
       << " retry_max=" << retry_max
       << " result=" << (result ? result : "unknown")
       << " errno=" << err_code
       << std::endl;
}

struct BenchQ3UploadCounters {
    uint64_t put_object_requests = 0;
    uint64_t create_multipart_upload_requests = 0;
    uint64_t upload_part_requests = 0;
    uint64_t complete_multipart_upload_requests = 0;
    uint64_t abort_multipart_upload_requests = 0;
    uint64_t logical_dirty_bytes = 0;
    int retry_max = 0;
    int retries_triggered = 0;
};

enum class FinalizeFailureClass : uint8_t {
    NONE = 0,
    REMOTE_BASE_PROBE = 1,
    GENERAL = 2,
};

const char* finalize_failure_class_to_cstr(FinalizeFailureClass failure_class) {
    switch (failure_class) {
        case FinalizeFailureClass::NONE:
            return "NA";
        case FinalizeFailureClass::REMOTE_BASE_PROBE:
            return "remote_base_probe";
        case FinalizeFailureClass::GENERAL:
            return "general";
    }
    return "unknown";
}

struct FinalizeFailureInfo {
    FinalizeFailureClass failure_class = FinalizeFailureClass::NONE;
    bool retryable = false;
    uint32_t part_number = 0;
    uint64_t part_offset = 0;
    uint64_t part_size = 0;
    int http_code = 0;
    std::string detail;

    bool has_failure() const {
        return failure_class != FinalizeFailureClass::NONE;
    }
};

void set_finalize_failure_info(FinalizeFailureInfo* failure_info,
                               FinalizeFailureClass failure_class,
                               bool retryable,
                               const std::string& detail,
                               uint32_t part_number = 0,
                               uint64_t part_offset = 0,
                               uint64_t part_size = 0,
                               int http_code = 0) {
    if (!failure_info) {
        return;
    }
    failure_info->failure_class = failure_class;
    failure_info->retryable = retryable;
    failure_info->part_number = part_number;
    failure_info->part_offset = part_offset;
    failure_info->part_size = part_size;
    failure_info->http_code = http_code;
    failure_info->detail = detail;
}

struct BenchQ3MechanismSnapshot {
    uint64_t multipart_part_size_bytes = 0;
    uint64_t upload_parallelism = 0;
    uint32_t pool_total_pages = 0;
    uint32_t pool_used_pages = 0;
    uint32_t pool_free_pages = 0;
    uint32_t file_dirty_pages = 0;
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
    uint32_t backpressure_high_pages = 0;
    uint32_t backpressure_low_pages = 0;
    const char* backpressure_gate_state = "DISABLED";
    uint64_t backpressure_notify_open_total = 0;
    uint64_t backpressure_enter_throttled_total = 0;
    uint64_t backpressure_exit_throttled_total = 0;
    uint64_t backpressure_wait_wakeup_total = 0;
    uint64_t backpressure_wait_timeout_total = 0;
    uint64_t event_write_total = 0;
    uint64_t event_read_miss_total = 0;
    uint64_t range_get_requests = 0;
    uint64_t range_get_bytes = 0;
    uint64_t event_fsync_total = 0;
    uint64_t event_close_total = 0;
    uint64_t emergency_flush_total = 0;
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

struct BackgroundFlushPoolStats {
    uint64_t pending = 0;
    uint64_t inflight = 0;
    uint64_t pending_peak = 0;
    uint64_t inflight_peak = 0;
    uint64_t depth_samples = 0;
    uint64_t depth_sum = 0;
    uint64_t depth_nonzero_samples = 0;
    uint64_t depth_ge_2_samples = 0;
    uint64_t depth_ge_4_samples = 0;
    uint64_t depth_peak = 0;
};

void record_bench_q3_event(ManifestEventType type) {
    switch (type) {
        case ManifestEventType::PUBLISH_INTENT:
            g_bench_q3_event_write_total.fetch_add(1, std::memory_order_acq_rel);
            break;
        case ManifestEventType::READER_PIN_ACCOUNTING:
            g_bench_q3_event_read_miss_total.fetch_add(1, std::memory_order_acq_rel);
            break;
        case ManifestEventType::BARRIER_BOOKKEEPING:
            g_bench_q3_event_fsync_total.fetch_add(1, std::memory_order_acq_rel);
            break;
        case ManifestEventType::PUBLISH_RESULT:
            g_bench_q3_event_close_total.fetch_add(1, std::memory_order_acq_rel);
            break;
        default:
            break;
    }
}

void initialize_bench_q3_backpressure_observer(const SuperBlock* sb) {
    std::lock_guard<std::mutex> guard(g_bench_q3_backpressure_observer_state.mutex);
    g_bench_q3_backpressure_observer_state.initialized = true;
    if (!sb) {
        g_bench_q3_backpressure_observer_state.last_gate_state = BackpressureGateState::DISABLED;
        g_bench_q3_backpressure_observer_state.last_wakeup_seq = 0;
        return;
    }

    const BackpressureSnapshot snapshot = read_backpressure_snapshot(sb);
    g_bench_q3_backpressure_observer_state.last_gate_state = snapshot.gate_state;
    g_bench_q3_backpressure_observer_state.last_wakeup_seq = read_backpressure_wakeup_seq(sb);
}

constexpr uint64_t kPressureAuthorityDefaultLeaseNs = 30ULL * 1000ULL * 1000ULL * 1000ULL;
constexpr int32_t kPressureAuthorityRescueTerminalErrno = ENOSPC;
constexpr uint32_t kPressureAuthorityFailureClassRescueExhausted = 0x50524553U;
constexpr uint64_t kPressureFailureCauseReclaimIllegalBit = 1ULL << 0;
constexpr uint64_t kPressureFailureCauseFinalizeIllegalOrInsufficientBit = 1ULL << 1;
constexpr uint64_t kPressureFailureCauseReopenLeaseBit = 1ULL << 2;

uint32_t clamp_u64_to_u32(uint64_t value) {
    return static_cast<uint32_t>(
        std::min<uint64_t>(value, static_cast<uint64_t>(std::numeric_limits<uint32_t>::max())));
}

uint64_t pressure_authority_now_ns() {
    const auto now = std::chrono::steady_clock::now().time_since_epoch();
    return static_cast<uint64_t>(
        std::chrono::duration_cast<std::chrono::nanoseconds>(now).count());
}

uint64_t encode_pressure_rescue_failure_signature(
    const tachyon::worker::PressureRescueFailureMetadata& failure,
    uint32_t free_pages,
    uint32_t target_free_pages) {
    uint64_t signature = 0;
    if (failure.reclaim_illegal) {
        signature |= kPressureFailureCauseReclaimIllegalBit;
    }
    if (failure.finalize_illegal_or_insufficient) {
        signature |= kPressureFailureCauseFinalizeIllegalOrInsufficientBit;
    }
    if (failure.reopen_impossible_within_lease) {
        signature |= kPressureFailureCauseReopenLeaseBit;
    }
    signature |= (static_cast<uint64_t>(free_pages & 0xFFFFU) << 16);
    signature |= (static_cast<uint64_t>(target_free_pages & 0xFFFFU) << 32);
    return signature;
}

void maybe_begin_pressure_authority_throttled_episode(SuperBlock* sb, const char* source_tag) {
    if (!sb) {
        return;
    }

    const PressureAuthoritySnapshot authority = read_pressure_authority_snapshot(sb);
    if (authority.phase == PressureAuthorityPhase::THROTTLED) {
        return;
    }

    const PressureAuthorityTransition transition{
        .owner = PressureAuthorityOwner::WORKER,
        .phase = PressureAuthorityPhase::THROTTLED,
        .terminal_outcome = PressureAuthorityTerminalOutcome::NONE,
        .episode_id = authority.episode_id + 1,
        .lease_deadline_ns = pressure_authority_now_ns() + kPressureAuthorityDefaultLeaseNs,
        .terminal_errno = 0,
        .original_failure_errno = 0,
        .original_failure_class = 0,
        .original_failure_signature = 0,
    };

    if (!transition_pressure_authority_state(sb, transition)) {
        return;
    }

    std::cout << "[Worker][PressureAuthority] event=enter_throttled"
              << " source=" << (source_tag ? source_tag : "unknown")
              << " owner=" << pressure_authority_owner_to_cstr(transition.owner)
              << " phase=" << pressure_authority_phase_to_cstr(transition.phase)
              << " episode_id=" << transition.episode_id
              << " lease_deadline_ns=" << transition.lease_deadline_ns
              << std::endl;
}

void maybe_publish_pressure_authority_open(SuperBlock* sb, const char* source_tag) {
    if (!sb) {
        return;
    }

    const PressureAuthoritySnapshot authority = read_pressure_authority_snapshot(sb);
    if (authority.phase != PressureAuthorityPhase::THROTTLED) {
        return;
    }

    const PressureAuthorityTransition transition{
        .owner = PressureAuthorityOwner::WORKER,
        .phase = PressureAuthorityPhase::TERMINAL,
        .terminal_outcome = PressureAuthorityTerminalOutcome::OPEN,
        .episode_id = authority.episode_id,
        .lease_deadline_ns = authority.lease_deadline_ns,
        .terminal_errno = 0,
        .original_failure_errno = 0,
        .original_failure_class = 0,
        .original_failure_signature = 0,
    };

    if (!transition_pressure_authority_state(sb, transition)) {
        return;
    }

    std::cout << "[Worker][PressureAuthority] event=terminal_open"
              << " source=" << (source_tag ? source_tag : "unknown")
              << " owner=" << pressure_authority_owner_to_cstr(transition.owner)
              << " phase=" << pressure_authority_phase_to_cstr(transition.phase)
              << " terminal_outcome="
              << pressure_authority_terminal_outcome_to_cstr(transition.terminal_outcome)
              << " episode_id=" << transition.episode_id
              << std::endl;
}

void maybe_publish_pressure_authority_explicit_fail(
    SuperBlock* sb,
    const tachyon::worker::PressureRescuePolicyDecision& decision,
    uint32_t free_pages,
    uint32_t target_free_pages,
    const char* source_tag) {
    if (!sb || decision.outcome != tachyon::worker::PressureRescueOutcome::EXPLICIT_FAIL) {
        return;
    }

    const PressureAuthoritySnapshot authority = read_pressure_authority_snapshot(sb);
    if (authority.phase != PressureAuthorityPhase::THROTTLED) {
        return;
    }

    const uint64_t failure_signature = encode_pressure_rescue_failure_signature(
        decision.failure,
        free_pages,
        target_free_pages);
    const PressureAuthorityTransition transition{
        .owner = PressureAuthorityOwner::WORKER,
        .phase = PressureAuthorityPhase::TERMINAL,
        .terminal_outcome = PressureAuthorityTerminalOutcome::EXPLICIT_FAIL,
        .episode_id = authority.episode_id,
        .lease_deadline_ns = authority.lease_deadline_ns,
        .terminal_errno = kPressureAuthorityRescueTerminalErrno,
        .original_failure_errno = kPressureAuthorityRescueTerminalErrno,
        .original_failure_class = kPressureAuthorityFailureClassRescueExhausted,
        .original_failure_signature = failure_signature,
    };

    if (!transition_pressure_authority_state(sb, transition)) {
        return;
    }

    const uint32_t wakeup_seq = notify_backpressure_waiters(sb);
    std::cerr << "[Worker][PressureAuthority] event=terminal_explicit_fail"
              << " source=" << (source_tag ? source_tag : "unknown")
              << " owner=" << pressure_authority_owner_to_cstr(transition.owner)
              << " phase=" << pressure_authority_phase_to_cstr(transition.phase)
              << " terminal_outcome="
              << pressure_authority_terminal_outcome_to_cstr(transition.terminal_outcome)
              << " episode_id=" << transition.episode_id
              << " terminal_errno=" << transition.terminal_errno
              << " original_failure_errno=" << transition.original_failure_errno
              << " original_failure_class=" << transition.original_failure_class
              << " original_failure_signature=" << transition.original_failure_signature
              << " reclaim_illegal=" << (decision.failure.reclaim_illegal ? 1 : 0)
              << " finalize_illegal_or_insufficient="
              << (decision.failure.finalize_illegal_or_insufficient ? 1 : 0)
              << " reopen_impossible_within_lease="
              << (decision.failure.reopen_impossible_within_lease ? 1 : 0)
              << " free_pages=" << free_pages
              << " target_free_pages=" << target_free_pages
              << " wakeup_seq=" << wakeup_seq
              << std::endl;
}

void observe_bench_q3_backpressure(const SuperBlock* sb) {
    if (!sb) {
        return;
    }

    const BackpressureSnapshot snapshot = read_backpressure_snapshot(sb);
    const uint32_t wakeup_seq = read_backpressure_wakeup_seq(sb);

    std::lock_guard<std::mutex> guard(g_bench_q3_backpressure_observer_state.mutex);
    if (!g_bench_q3_backpressure_observer_state.initialized) {
        g_bench_q3_backpressure_observer_state.initialized = true;
        g_bench_q3_backpressure_observer_state.last_gate_state = snapshot.gate_state;
        g_bench_q3_backpressure_observer_state.last_wakeup_seq = wakeup_seq;
        return;
    }

    if (snapshot.gate_state != g_bench_q3_backpressure_observer_state.last_gate_state) {
        if (snapshot.gate_state == BackpressureGateState::THROTTLED) {
            g_bench_q3_backpressure_enter_throttled_total.fetch_add(1, std::memory_order_acq_rel);
            maybe_begin_pressure_authority_throttled_episode(const_cast<SuperBlock*>(sb),
                                                             "transport_enter");
        } else if (g_bench_q3_backpressure_observer_state.last_gate_state == BackpressureGateState::THROTTLED &&
                   snapshot.gate_state == BackpressureGateState::OPEN) {
            g_bench_q3_backpressure_exit_throttled_total.fetch_add(1, std::memory_order_acq_rel);
        }
        g_bench_q3_backpressure_observer_state.last_gate_state = snapshot.gate_state;
    }

    const uint64_t wakeup_delta =
        static_cast<uint64_t>(static_cast<uint32_t>(wakeup_seq - g_bench_q3_backpressure_observer_state.last_wakeup_seq));
    if (wakeup_delta != 0) {
        g_bench_q3_backpressure_wait_wakeup_total.fetch_add(wakeup_delta, std::memory_order_acq_rel);
        g_bench_q3_backpressure_observer_state.last_wakeup_seq = wakeup_seq;
    }
}

int bench_q3_retry_max() {
    return std::max(0, g_worker_runtime_tuning.upload_retry_count.value - 1);
}

std::string format_bench_q3_ratio(uint64_t numerator, uint64_t denominator) {
    std::ostringstream os;
    os << std::fixed << std::setprecision(6)
       << ((denominator == 0)
               ? 0.0
               : (static_cast<double>(numerator) / static_cast<double>(denominator)));
    return os.str();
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
       << " file_dirty_pages=" << mechanism.file_dirty_pages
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
       << " backpressure_gate_state=" << (mechanism.backpressure_gate_state ? mechanism.backpressure_gate_state : "DISABLED")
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
       << " emergency_flush_total=" << mechanism.emergency_flush_total
       << " emergency_finalize_total=" << mechanism.emergency_finalize_total
       << " emergency_no_progress_total=" << mechanism.emergency_no_progress_total
       << " emergency_abort_total=" << mechanism.emergency_abort_total
       << " read_miss_pool_pending=" << mechanism.read_miss_pool_pending
       << " read_miss_pool_inflight=" << mechanism.read_miss_pool_inflight
       << " read_miss_pool_pending_peak=" << mechanism.read_miss_pool_pending_peak
       << " read_miss_pool_inflight_peak=" << mechanism.read_miss_pool_inflight_peak
       << " dispatcher_fsync_wait_pending_ms_max=" << mechanism.dispatcher_fsync_wait_pending_ms_max
       << " dispatcher_fsync_total_ms_max=" << mechanism.dispatcher_fsync_total_ms_max
       << " dispatcher_file_close_wait_pending_ms_max=" << mechanism.dispatcher_file_close_wait_pending_ms_max
       << " dispatcher_file_close_total_ms_max=" << mechanism.dispatcher_file_close_total_ms_max
       << " dispatcher_eviction_pressure_ms_max=" << mechanism.dispatcher_eviction_pressure_ms_max
       << std::endl;
}

class WorkerAllocatorLockGuard {
public:
    explicit WorkerAllocatorLockGuard(SpinLock& lock) : lock_(lock) {
        lock_.lock();
        ++g_worker_allocator_lock_depth;
    }

    WorkerAllocatorLockGuard(const WorkerAllocatorLockGuard&) = delete;
    WorkerAllocatorLockGuard& operator=(const WorkerAllocatorLockGuard&) = delete;

    ~WorkerAllocatorLockGuard() {
        if (g_worker_allocator_lock_depth > 0) {
            --g_worker_allocator_lock_depth;
        }
        lock_.unlock();
    }

private:
    SpinLock& lock_;
};

struct MPUState {
    uint32_t meta_offset = TachyonConfig::NULL_OFFSET;
    Aws::String key;
    Aws::String upload_id;
    uint64_t file_size = 0;
    uint64_t part_size = 0;
    uint64_t base_object_size = 0;
    uint32_t expected_parts = 0;
    uint32_t pending_parts = 0;
    std::atomic<bool> base_object_ready{false};
    bool base_object_probe_attempted = false;
    bool remote_base_reprobe_required = false;
    bool finalize_closure_pending = false;
    bool failed = false;
    std::string error_message;
    FinalizeFailureInfo last_failure_info;
    std::vector<Aws::String> etags_by_part;
    std::vector<bool> committed_parts;
    std::vector<bool> inflight_parts;
    std::vector<uint64_t> uploaded_part_sizes;
    uint64_t successful_upload_parts = 0;
    uint64_t successful_upload_bytes = 0;
    BenchQ3UploadCounters bench_q3;
    std::mutex mutex;
    std::condition_variable cv;
};

enum class MPUPartFailureDisposition : uint8_t {
    STICKY_FATAL = 0,
    RETRYABLE_ATTEMPT = 1,
};

struct BenchQ3UploadSnapshot {
    BenchQ3UploadCounters counters;
    uint64_t file_size = 0;
    uint64_t upload_bytes = 0;
};

class BackgroundFlushPool;

BenchQ3UploadSnapshot snapshot_bench_q3_upload(const std::shared_ptr<MPUState>& state) {
    BenchQ3UploadSnapshot snapshot;
    if (!state) {
        return snapshot;
    }

    std::lock_guard<std::mutex> guard(state->mutex);
    snapshot.counters = state->bench_q3;
    snapshot.file_size = state->file_size;
    snapshot.upload_bytes = state->successful_upload_bytes;
    return snapshot;
}

FinalizeFailureInfo snapshot_mpu_state_failure_info(const std::shared_ptr<MPUState>& state) {
    if (!state) {
        return FinalizeFailureInfo{};
    }

    std::lock_guard<std::mutex> guard(state->mutex);
    return state->last_failure_info;
}

void record_active_mpu_finalize_failure(const std::shared_ptr<MPUState>& state,
                                        FinalizeFailureInfo failure_info,
                                        const std::string& fallback_detail) {
    if (!state) {
        return;
    }

    std::lock_guard<std::mutex> guard(state->mutex);
    state->finalize_closure_pending = false;
    state->failed = true;
    if (!failure_info.has_failure()) {
        failure_info.failure_class = FinalizeFailureClass::GENERAL;
    }
    if (failure_info.detail.empty()) {
        failure_info.detail = fallback_detail;
    }
    state->last_failure_info = failure_info;
    state->error_message = failure_info.detail;
}

bool should_persist_finalize_failure_info(const FinalizeFailureInfo& failure_info) {
    return failure_info.failure_class == FinalizeFailureClass::REMOTE_BASE_PROBE;
}

struct DirtyPageCommitInfo {
    uint32_t page_offset = TachyonConfig::NULL_OFFSET;
    uint32_t write_epoch = 0;
};

enum class FlushTaskKind : uint8_t {
    DEFAULT = 0,
    MPU_UPLOAD_PART = 1
};

enum class FlushTaskSubmitResult : uint8_t {
    ACCEPTED = 0,
    DUPLICATE = 1,
    STOPPING = 2,
    INVALID = 3,
};

const char* flush_task_submit_result_to_cstr(FlushTaskSubmitResult result) {
    switch (result) {
        case FlushTaskSubmitResult::ACCEPTED:
            return "ACCEPTED";
        case FlushTaskSubmitResult::DUPLICATE:
            return "DUPLICATE";
        case FlushTaskSubmitResult::STOPPING:
            return "STOPPING";
        case FlushTaskSubmitResult::INVALID:
            return "INVALID";
    }
    return "UNKNOWN";
}

struct PageFlushTask {
    FlushTaskKind kind = FlushTaskKind::DEFAULT;
    uint32_t page_offset = TachyonConfig::NULL_OFFSET;
    uint32_t meta_offset = TachyonConfig::NULL_OFFSET;
    bool is_speculative = false;
    std::shared_ptr<MPUState> mpu_state;
    uint32_t part_number = 0;
    uint64_t part_offset = 0;
    uint64_t part_size = 0;
    std::vector<DirtyPageCommitInfo> dirty_pages_for_commit;
};

struct MPURuntimeContext {
    std::unordered_map<uint32_t, std::shared_ptr<MPUState>> active_states;
    std::mutex active_states_mutex;

    std::unordered_map<uint32_t, std::shared_ptr<std::mutex>> file_upload_locks;
    std::mutex file_upload_locks_mutex;
};

struct ActiveMPULifecycleSnapshot {
    bool has_state = false;
    bool finalize_closure_pending = false;
    bool failed = false;
    bool has_inflight_parts = false;
    uint32_t pending_parts = 0;
    std::string error_message;
};

ActiveMPULifecycleSnapshot snapshot_active_mpu_lifecycle_state(
    const std::shared_ptr<MPUState>& state) {
    ActiveMPULifecycleSnapshot snapshot;
    if (!state) {
        return snapshot;
    }

    snapshot.has_state = true;
    std::lock_guard<std::mutex> guard(state->mutex);
    snapshot.finalize_closure_pending = state->finalize_closure_pending;
    snapshot.failed = state->failed;
    snapshot.pending_parts = state->pending_parts;
    snapshot.has_inflight_parts = std::any_of(
        state->inflight_parts.begin(),
        state->inflight_parts.end(),
        [](bool inflight) { return inflight; });
    snapshot.error_message = state->error_message;
    return snapshot;
}

bool active_mpu_terminal_failure_cleanup_safe(const ActiveMPULifecycleSnapshot& snapshot) {
    return snapshot.has_state && snapshot.failed && !snapshot.finalize_closure_pending &&
           !snapshot.has_inflight_parts && snapshot.pending_parts == 0;
}

bool cleanup_terminal_failed_active_mpu_state(MPURuntimeContext& mpu_ctx,
                                              uint32_t meta_offset,
                                              const char* source_tag) {
    std::shared_ptr<MPUState> state;
    {
        std::lock_guard<std::mutex> guard(mpu_ctx.active_states_mutex);
        auto it = mpu_ctx.active_states.find(meta_offset);
        if (it == mpu_ctx.active_states.end()) {
            return false;
        }
        state = it->second;
    }

    const ActiveMPULifecycleSnapshot snapshot = snapshot_active_mpu_lifecycle_state(state);
    if (!active_mpu_terminal_failure_cleanup_safe(snapshot)) {
        return false;
    }

    {
        std::lock_guard<std::mutex> guard(mpu_ctx.active_states_mutex);
        auto it = mpu_ctx.active_states.find(meta_offset);
        if (it == mpu_ctx.active_states.end() || it->second != state) {
            return false;
        }
        mpu_ctx.active_states.erase(it);
    }

    std::cerr << "[Upload][" << (source_tag ? source_tag : "unknown")
              << "] Cleaned terminal failed active MPU state"
              << " meta_offset=" << meta_offset
              << " detail=" << (snapshot.error_message.empty() ? "unknown" : snapshot.error_message)
              << std::endl;
    return true;
}

bool active_mpu_states_block_pressure_open(MPURuntimeContext& mpu_ctx, const char* source_tag) {
    std::vector<std::pair<uint32_t, std::shared_ptr<MPUState>>> active_states;
    {
        std::lock_guard<std::mutex> guard(mpu_ctx.active_states_mutex);
        active_states.reserve(mpu_ctx.active_states.size());
        for (const auto& entry : mpu_ctx.active_states) {
            active_states.push_back(entry);
        }
    }

    for (const auto& entry : active_states) {
        const uint32_t meta_offset = entry.first;
        const ActiveMPULifecycleSnapshot snapshot =
            snapshot_active_mpu_lifecycle_state(entry.second);
        if (active_mpu_terminal_failure_cleanup_safe(snapshot)) {
            (void)cleanup_terminal_failed_active_mpu_state(
                mpu_ctx,
                meta_offset,
                source_tag ? source_tag : "pressure_open_cleanup");
            continue;
        }
        if (snapshot.finalize_closure_pending || snapshot.failed) {
            return true;
        }
    }

    return false;
}

class BackgroundFlushPool {
public:
    using FlushTaskHandler = std::function<void(const PageFlushTask&)>;

    BackgroundFlushPool(size_t thread_count, FlushTaskHandler handler)
        : handler_(std::move(handler)) {
        record_queue_depth_sample_unlocked();
        const size_t actual_threads = std::max<size_t>(1, thread_count);
        workers_.reserve(actual_threads);
        for (size_t i = 0; i < actual_threads; ++i) {
            workers_.emplace_back([this]() { worker_loop(); });
        }
    }

    ~BackgroundFlushPool() {
        stop();
    }

    FlushTaskSubmitResult submit(const PageFlushTask& task) {
        if (task.page_offset == TachyonConfig::NULL_OFFSET || task.meta_offset == TachyonConfig::NULL_OFFSET) {
            return FlushTaskSubmitResult::INVALID;
        }

        std::lock_guard<std::mutex> guard(mutex_);
        if (stopping_) {
            return FlushTaskSubmitResult::STOPPING;
        }

        const uint64_t dedupe_key =
            (static_cast<uint64_t>(task.meta_offset) << 32) | static_cast<uint64_t>(task.page_offset);
        if (dedupe_keys_.find(dedupe_key) != dedupe_keys_.end()) {
            return FlushTaskSubmitResult::DUPLICATE;
        }

        queue_.push(task);
        dedupe_keys_.insert(dedupe_key);
        pending_by_meta_[task.meta_offset]++;
        pending_total_++;
        pending_peak_ = std::max<uint64_t>(pending_peak_, pending_total_);
        record_queue_depth_sample_unlocked();
        cv_.notify_one();
        return FlushTaskSubmitResult::ACCEPTED;
    }

    BackgroundFlushPoolStats stats() {
        std::lock_guard<std::mutex> guard(mutex_);
        return BackgroundFlushPoolStats{
            pending_total_,
            inflight_total_,
            pending_peak_,
            inflight_peak_,
            queue_depth_samples_,
            queue_depth_sum_,
            queue_depth_nonzero_samples_,
            queue_depth_ge_2_samples_,
            queue_depth_ge_4_samples_,
            queue_depth_peak_,
        };
    }

    void wait_for_file(uint32_t meta_offset) {
        if (meta_offset == TachyonConfig::NULL_OFFSET) {
            return;
        }

        std::unique_lock<std::mutex> lock(mutex_);
        idle_cv_.wait(lock, [this, meta_offset]() {
            return get_count_unlocked(pending_by_meta_, meta_offset) == 0 &&
                   get_count_unlocked(inflight_by_meta_, meta_offset) == 0;
        });
    }

    bool has_pending_or_inflight(uint32_t meta_offset) {
        std::lock_guard<std::mutex> guard(mutex_);
        return get_count_unlocked(pending_by_meta_, meta_offset) > 0 ||
               get_count_unlocked(inflight_by_meta_, meta_offset) > 0;
    }

    bool has_pending_or_inflight() {
        std::lock_guard<std::mutex> guard(mutex_);
        return pending_total_ > 0 || inflight_total_ > 0;
    }

    void stop() {
        {
            std::lock_guard<std::mutex> guard(mutex_);
            if (stopping_) {
                return;
            }
            stopping_ = true;
        }
        cv_.notify_all();
        for (auto& worker : workers_) {
            if (worker.joinable()) {
                worker.join();
            }
        }
        workers_.clear();
    }

private:
    static size_t get_count_unlocked(const std::unordered_map<uint32_t, size_t>& m, uint32_t key) {
        auto it = m.find(key);
        return (it == m.end()) ? 0 : it->second;
    }

    static void dec_and_cleanup_unlocked(std::unordered_map<uint32_t, size_t>& m, uint32_t key) {
        auto it = m.find(key);
        if (it == m.end()) {
            return;
        }
        if (it->second <= 1) {
            m.erase(it);
        } else {
            it->second--;
        }
    }

    void record_queue_depth_sample_unlocked() {
        const uint64_t depth = pending_total_ + inflight_total_;
        queue_depth_samples_++;
        queue_depth_sum_ += depth;
        if (depth != 0) {
            queue_depth_nonzero_samples_++;
        }
        if (depth >= 2) {
            queue_depth_ge_2_samples_++;
        }
        if (depth >= 4) {
            queue_depth_ge_4_samples_++;
        }
        queue_depth_peak_ = std::max<uint64_t>(queue_depth_peak_, depth);
    }

    void worker_loop() {
        while (true) {
            PageFlushTask task{};
            {
                std::unique_lock<std::mutex> lock(mutex_);
                cv_.wait(lock, [this]() { return stopping_ || !queue_.empty(); });
                if (queue_.empty()) {
                    if (stopping_) {
                        return;
                    }
                    continue;
                }

                task = queue_.front();
                queue_.pop();
                if (pending_total_ > 0) {
                    pending_total_--;
                }

                const uint64_t dedupe_key =
                    (static_cast<uint64_t>(task.meta_offset) << 32) | static_cast<uint64_t>(task.page_offset);
                dedupe_keys_.erase(dedupe_key);
                dec_and_cleanup_unlocked(pending_by_meta_, task.meta_offset);
                inflight_by_meta_[task.meta_offset]++;
                inflight_total_++;
                inflight_peak_ = std::max<uint64_t>(inflight_peak_, inflight_total_);
            }

            handler_(task);

            {
                std::lock_guard<std::mutex> guard(mutex_);
                dec_and_cleanup_unlocked(inflight_by_meta_, task.meta_offset);
                if (inflight_total_ > 0) {
                    inflight_total_--;
                }
                record_queue_depth_sample_unlocked();
                if (get_count_unlocked(pending_by_meta_, task.meta_offset) == 0 &&
                    get_count_unlocked(inflight_by_meta_, task.meta_offset) == 0) {
                    idle_cv_.notify_all();
                }
            }
        }
    }

    FlushTaskHandler handler_;
    std::vector<std::thread> workers_;
    std::queue<PageFlushTask> queue_;
    std::unordered_set<uint64_t> dedupe_keys_;
    std::unordered_map<uint32_t, size_t> pending_by_meta_;
    std::unordered_map<uint32_t, size_t> inflight_by_meta_;
    std::mutex mutex_;
    std::condition_variable cv_;
    std::condition_variable idle_cv_;
    uint64_t pending_total_ = 0;
    uint64_t inflight_total_ = 0;
    uint64_t pending_peak_ = 0;
    uint64_t inflight_peak_ = 0;
    uint64_t queue_depth_samples_ = 0;
    uint64_t queue_depth_sum_ = 0;
    uint64_t queue_depth_nonzero_samples_ = 0;
    uint64_t queue_depth_ge_2_samples_ = 0;
    uint64_t queue_depth_ge_4_samples_ = 0;
    uint64_t queue_depth_peak_ = 0;
    bool stopping_ = false;
};

// ---------------------------------------------------------
// 自定义 Streambuf：实现零拷贝链表读取
// ---------------------------------------------------------
class TachyonPageStreambuf : public std::streambuf {
public:
    TachyonPageStreambuf(SharedMemoryManager& shm, uint32_t first_page_offset, size_t total_size)
        : shm_(shm), current_page_offset_(first_page_offset), bytes_remaining_(total_size) {
        load_current_page();
    }

private:
    int_type underflow() override {
        if (bytes_remaining_ == 0) return traits_type::eof();

        // 移动到下一页
        if (current_page_ptr_) {
            current_page_offset_ = current_page_ptr_->next_offset;
        }

        if (current_page_offset_ == TachyonConfig::NULL_OFFSET) return traits_type::eof();

        load_current_page();

        if (this->gptr() == this->egptr()) return traits_type::eof();

        return traits_type::to_int_type(*this->gptr());
    }

    void load_current_page() {
        if (current_page_offset_ == TachyonConfig::NULL_OFFSET || bytes_remaining_ == 0) {
            setg(nullptr, nullptr, nullptr);
            return;
        }

        current_page_ptr_ = reinterpret_cast<Page*>(shm_.get_ptr(current_page_offset_));
        char* data_start = static_cast<char*>(shm_.get_ptr(current_page_ptr_->data_offset));
        
        // 计算当前页有效读取长度
        size_t bytes_in_page = std::min((size_t)current_page_ptr_->data_len, bytes_remaining_);
        
        setg(data_start, data_start, data_start + bytes_in_page);
        bytes_remaining_ -= bytes_in_page;
    }

    SharedMemoryManager& shm_;
    uint32_t current_page_offset_;
    Page* current_page_ptr_ = nullptr;
    size_t bytes_remaining_;
};

// ---------------------------------------------------------
// 辅助类：绑定 Streambuf 和 IOStream 的生命周期
// ---------------------------------------------------------
class TachyonStream : public Aws::IOStream {
public:
    TachyonStream(SharedMemoryManager& shm, uint32_t first_page_offset, size_t total_size)
        : Aws::IOStream(&buffer_), 
          buffer_(shm, first_page_offset, total_size) {}

private:
    TachyonPageStreambuf buffer_;
};

namespace {

[[maybe_unused]] BenchQ3MechanismSnapshot capture_bench_q3_mechanism_snapshot(SharedMemoryManager& shm,
                                                             const SuperBlock* sb,
                                                             FileMeta* meta,
                                                             BackgroundFlushPool* mpu_part_pool);

struct SharedMemoryOwnerSnapshot {
    uint32_t pid = 0;
    uint64_t start_time_ticks = 0;
    uint64_t heartbeat_ns = 0;
};

enum class SharedMemoryOwnerStatus : uint8_t {
    Unowned = 0,
    Alive = 1,
    Dead = 2,
    ReusedPid = 3,
    Unknown = 4,
};

const char* shared_memory_owner_status_to_cstr(SharedMemoryOwnerStatus status) {
    switch (status) {
        case SharedMemoryOwnerStatus::Unowned: return "unowned";
        case SharedMemoryOwnerStatus::Alive: return "alive";
        case SharedMemoryOwnerStatus::Dead: return "dead";
        case SharedMemoryOwnerStatus::ReusedPid: return "reused_pid";
        case SharedMemoryOwnerStatus::Unknown: return "unknown";
    }
    return "unknown";
}

uint64_t worker_realtime_now_ns() {
    return static_cast<uint64_t>(
        std::chrono::duration_cast<std::chrono::nanoseconds>(
            std::chrono::system_clock::now().time_since_epoch()).count());
}

bool read_proc_start_time_ticks(uint32_t pid, uint64_t* out_ticks) {
    if (pid == 0 || !out_ticks) {
        return false;
    }

    std::ifstream stat_file("/proc/" + std::to_string(pid) + "/stat");
    if (!stat_file.is_open()) {
        return false;
    }

    std::string line;
    std::getline(stat_file, line);
    if (line.empty()) {
        return false;
    }

    const size_t rparen = line.rfind(')');
    if (rparen == std::string::npos || rparen + 2 >= line.size()) {
        return false;
    }

    std::istringstream iss(line.substr(rparen + 2));
    std::string token;
    for (size_t idx = 0; iss >> token; ++idx) {
        if (idx == 19) {
            try {
                *out_ticks = static_cast<uint64_t>(std::stoull(token));
                return true;
            } catch (const std::exception&) {
                return false;
            }
        }
    }

    return false;
}

SharedMemoryOwnerSnapshot read_shared_memory_owner_snapshot(const SuperBlock* sb) {
    SharedMemoryOwnerSnapshot snapshot;
    if (!sb) {
        return snapshot;
    }

    for (int attempt = 0; attempt < 4; ++attempt) {
        const uint32_t pid_before = sb->owner_pid.load(std::memory_order_acquire);
        const uint64_t start_time_ticks =
            sb->owner_start_time_ticks.load(std::memory_order_acquire);
        const uint64_t heartbeat_ns =
            sb->owner_heartbeat_ns.load(std::memory_order_acquire);
        const uint32_t pid_after = sb->owner_pid.load(std::memory_order_acquire);
        if (pid_before == pid_after) {
            snapshot.pid = pid_after;
            snapshot.start_time_ticks = start_time_ticks;
            snapshot.heartbeat_ns = heartbeat_ns;
            return snapshot;
        }
    }

    snapshot.pid = sb->owner_pid.load(std::memory_order_acquire);
    snapshot.start_time_ticks = sb->owner_start_time_ticks.load(std::memory_order_acquire);
    snapshot.heartbeat_ns = sb->owner_heartbeat_ns.load(std::memory_order_acquire);
    return snapshot;
}

void publish_shared_memory_owner_snapshot(SuperBlock* sb,
                                          uint32_t pid,
                                          uint64_t start_time_ticks,
                                          uint64_t heartbeat_ns) {
    if (!sb) {
        return;
    }

    sb->owner_start_time_ticks.store(start_time_ticks, std::memory_order_relaxed);
    sb->owner_heartbeat_ns.store(heartbeat_ns, std::memory_order_relaxed);
    sb->owner_pid.store(pid, std::memory_order_release);
}

void publish_shared_memory_owner_heartbeat(SuperBlock* sb, uint64_t heartbeat_ns) {
    if (!sb) {
        return;
    }
    sb->owner_heartbeat_ns.store(heartbeat_ns, std::memory_order_release);
}

bool release_shared_memory_owner_if_owned(SuperBlock* sb,
                                          uint32_t self_pid,
                                          uint64_t self_start_time_ticks) {
    if (!sb || self_pid == 0 || self_start_time_ticks == 0) {
        return false;
    }

    const SharedMemoryOwnerSnapshot snapshot = read_shared_memory_owner_snapshot(sb);
    if (snapshot.pid != self_pid || snapshot.start_time_ticks != self_start_time_ticks) {
        return false;
    }

    sb->owner_start_time_ticks.store(0, std::memory_order_relaxed);
    sb->owner_heartbeat_ns.store(0, std::memory_order_relaxed);

    uint32_t expected_pid = self_pid;
    if (!sb->owner_pid.compare_exchange_strong(
            expected_pid,
            0,
            std::memory_order_acq_rel,
            std::memory_order_acquire)) {
        return false;
    }

    std::cout << "[Worker][Owner] Cleared shared memory owner metadata on shutdown"
              << " owner_pid=" << self_pid
              << " owner_start_time_ticks=" << self_start_time_ticks
              << std::endl;
    return true;
}

SharedMemoryOwnerStatus inspect_shared_memory_owner(const SharedMemoryOwnerSnapshot& snapshot,
                                                    uint64_t* live_start_time_ticks) {
    if (live_start_time_ticks) {
        *live_start_time_ticks = 0;
    }
    if (snapshot.pid == 0) {
        return SharedMemoryOwnerStatus::Unowned;
    }

    errno = 0;
    const int kill_rc = ::kill(static_cast<pid_t>(snapshot.pid), 0);
    if (kill_rc != 0 && errno != EPERM) {
        return (errno == ESRCH) ? SharedMemoryOwnerStatus::Dead : SharedMemoryOwnerStatus::Unknown;
    }

    if (snapshot.start_time_ticks == 0) {
        return SharedMemoryOwnerStatus::Unknown;
    }

    uint64_t observed_start_time_ticks = 0;
    if (!read_proc_start_time_ticks(snapshot.pid, &observed_start_time_ticks)) {
        return SharedMemoryOwnerStatus::Unknown;
    }
    if (live_start_time_ticks) {
        *live_start_time_ticks = observed_start_time_ticks;
    }

    return (observed_start_time_ticks == snapshot.start_time_ticks)
        ? SharedMemoryOwnerStatus::Alive
        : SharedMemoryOwnerStatus::ReusedPid;
}

bool claim_shared_memory_owner(SuperBlock* sb,
                               bool is_creator,
                               uint32_t self_pid,
                               uint64_t self_start_time_ticks,
                               uint64_t self_heartbeat_ns) {
    if (!sb || self_pid == 0) {
        errno = EINVAL;
        return false;
    }

    if (is_creator) {
        publish_shared_memory_owner_snapshot(sb, self_pid, self_start_time_ticks, self_heartbeat_ns);
        std::cout << "[Worker][Owner] Initialized new shared memory owner"
                  << " owner_pid=" << self_pid
                  << " owner_start_time_ticks=" << self_start_time_ticks
                  << " owner_heartbeat_ns=" << self_heartbeat_ns
                  << std::endl;
        return true;
    }

    for (int attempt = 0; attempt < 4; ++attempt) {
        const SharedMemoryOwnerSnapshot snapshot = read_shared_memory_owner_snapshot(sb);
        uint64_t live_start_time_ticks = 0;
        const SharedMemoryOwnerStatus status =
            inspect_shared_memory_owner(snapshot, &live_start_time_ticks);

        if (status == SharedMemoryOwnerStatus::Unowned) {
            uint32_t expected_pid = 0;
            if (!sb->owner_pid.compare_exchange_strong(
                    expected_pid,
                    self_pid,
                    std::memory_order_acq_rel,
                    std::memory_order_acquire)) {
                continue;
            }

            publish_shared_memory_owner_snapshot(sb, self_pid, self_start_time_ticks, self_heartbeat_ns);
            std::cout << "[Worker][Owner] Claimed cleared shared memory ownership"
                      << " owner_pid=" << self_pid
                      << " owner_start_time_ticks=" << self_start_time_ticks
                      << " owner_heartbeat_ns=" << self_heartbeat_ns
                      << std::endl;
            return true;
        }

        if (status == SharedMemoryOwnerStatus::Alive) {
            errno = EBUSY;
            std::cerr << "[Worker][Owner] Refusing startup: shared memory owner is still alive"
                      << " owner_pid=" << snapshot.pid
                      << " owner_start_time_ticks=" << snapshot.start_time_ticks
                      << " owner_heartbeat_ns=" << snapshot.heartbeat_ns
                      << " observed_start_time_ticks=" << live_start_time_ticks
                      << std::endl;
            return false;
        }

        const uint64_t now_ns = worker_realtime_now_ns();
        const bool owner_age_known =
            (snapshot.heartbeat_ns != 0 && snapshot.heartbeat_ns <= now_ns);
        const uint64_t owner_age_ns =
            owner_age_known ? (now_ns - snapshot.heartbeat_ns) : 0;

        if (status == SharedMemoryOwnerStatus::Unknown || !owner_age_known) {
            errno = EAGAIN;
            std::cerr << "[Worker][Owner] Refusing startup: owner heartbeat age is unavailable"
                      << " owner_status=" << shared_memory_owner_status_to_cstr(status)
                      << " owner_pid=" << snapshot.pid
                      << " owner_start_time_ticks=" << snapshot.start_time_ticks
                      << " owner_heartbeat_ns=" << snapshot.heartbeat_ns
                      << " takeover_threshold_ms="
                      << (kSharedMemoryOwnerTakeoverThresholdNs / 1000000ULL)
                      << " age_ms=NA"
                      << std::endl;
            return false;
        }

        if (owner_age_ns < kSharedMemoryOwnerTakeoverThresholdNs) {
            errno = EAGAIN;
            std::cerr << "[Worker][Owner] Refusing startup: previous owner is stale but below takeover threshold"
                      << " owner_status=" << shared_memory_owner_status_to_cstr(status)
                      << " owner_pid=" << snapshot.pid
                      << " owner_start_time_ticks=" << snapshot.start_time_ticks
                      << " owner_heartbeat_ns=" << snapshot.heartbeat_ns
                      << " age_ms=" << (owner_age_ns / 1000000ULL)
                      << " takeover_threshold_ms="
                      << (kSharedMemoryOwnerTakeoverThresholdNs / 1000000ULL)
                      << std::endl;
            return false;
        }

        uint32_t expected_pid = snapshot.pid;
        if (!sb->owner_pid.compare_exchange_strong(
                expected_pid,
                self_pid,
                std::memory_order_acq_rel,
                std::memory_order_acquire)) {
            continue;
        }

        publish_shared_memory_owner_snapshot(sb, self_pid, self_start_time_ticks, self_heartbeat_ns);
        std::cout << "[Worker][Owner] Took over existing shared memory ownership"
                  << " previous_owner_pid=" << snapshot.pid
                  << " previous_owner_status=" << shared_memory_owner_status_to_cstr(status)
                  << " previous_owner_start_time_ticks=" << snapshot.start_time_ticks
                  << " previous_owner_heartbeat_ns=" << snapshot.heartbeat_ns
                  << " previous_owner_age_ms=" << (owner_age_ns / 1000000ULL)
                  << " takeover_threshold_ms="
                  << (kSharedMemoryOwnerTakeoverThresholdNs / 1000000ULL)
                  << " owner_pid=" << self_pid
                  << " owner_start_time_ticks=" << self_start_time_ticks
                  << " owner_heartbeat_ns=" << self_heartbeat_ns
                  << std::endl;
        return true;
    }

    errno = EBUSY;
    std::cerr << "[Worker][Owner] Refusing startup: owner metadata changed during takeover attempt."
              << std::endl;
    return false;
}

class SharedMemoryOwnerHeartbeatLoop {
public:
    SharedMemoryOwnerHeartbeatLoop(SuperBlock* sb,
                                   uint32_t self_pid,
                                   uint64_t self_start_time_ticks)
        : sb_(sb),
          self_pid_(self_pid),
          self_start_time_ticks_(self_start_time_ticks),
          running_(sb != nullptr) {
        if (!running_) {
            return;
        }
        publish_shared_memory_owner_heartbeat(sb_, worker_realtime_now_ns());
        thread_ = std::thread([this]() {
            while (running_.load(std::memory_order_relaxed)) {
                publish_shared_memory_owner_heartbeat(sb_, worker_realtime_now_ns());
                std::this_thread::sleep_for(std::chrono::milliseconds(250));
            }
        });
    }

    ~SharedMemoryOwnerHeartbeatLoop() {
        if (!running_.exchange(false, std::memory_order_relaxed)) {
            return;
        }
        if (thread_.joinable()) {
            thread_.join();
        }
        release_shared_memory_owner_if_owned(sb_, self_pid_, self_start_time_ticks_);
    }

    SharedMemoryOwnerHeartbeatLoop(const SharedMemoryOwnerHeartbeatLoop&) = delete;
    SharedMemoryOwnerHeartbeatLoop& operator=(const SharedMemoryOwnerHeartbeatLoop&) = delete;

private:
    SuperBlock* sb_ = nullptr;
    uint32_t self_pid_ = 0;
    uint64_t self_start_time_ticks_ = 0;
    std::atomic<bool> running_{false};
    std::thread thread_;
};

uint32_t page_desc_area_start(const SuperBlock* sb) {
    return sb->file_index_offset + sb->file_index_capacity * sizeof(uint32_t);
}

bool is_valid_meta_offset(const SuperBlock* sb, uint32_t meta_offset) {
    const uint64_t start = sb->meta_area_offset;
    const uint64_t end = start + static_cast<uint64_t>(sb->max_files) * sizeof(FileMeta);
    const uint64_t candidate_end = static_cast<uint64_t>(meta_offset) + sizeof(FileMeta);

    if (meta_offset < start || candidate_end > end) {
        return false;
    }

    return ((meta_offset - static_cast<uint32_t>(start)) % sizeof(FileMeta)) == 0;
}

uint64_t worker_lock_owner_session_id(const SuperBlock* sb) {
    if (!sb) {
        return kWorkerPerFileOwnerTag;
    }
    const uint64_t session_id = sb->session_id.load(std::memory_order_acquire);
    return session_id ^ kWorkerPerFileOwnerTag;
}

struct PerFileLockObsSnapshot {
    uint64_t owner_session = 0;
    uint64_t lock_epoch = 0;
};

PerFileLockObsSnapshot snapshot_per_file_lock_obs(const SuperBlock* sb, uint32_t meta_offset) {
    PerFileLockObsSnapshot snapshot;
    if (!sb || meta_offset == TachyonConfig::NULL_OFFSET) {
        return snapshot;
    }
    if (sb->per_file_locking_enabled.load(std::memory_order_acquire) == 0 ||
        sb->per_file_lock_area_offset == TachyonConfig::NULL_OFFSET ||
        sb->per_file_lock_area_capacity == 0) {
        return snapshot;
    }
    if (!is_valid_meta_offset(sb, meta_offset)) {
        return snapshot;
    }

    const uint32_t delta = meta_offset - sb->meta_area_offset;
    if (delta % sizeof(FileMeta) != 0) {
        return snapshot;
    }
    const uint32_t slot = delta / sizeof(FileMeta);
    if (slot >= sb->per_file_lock_area_capacity || slot >= sb->max_files) {
        return snapshot;
    }

    const auto* base = reinterpret_cast<const char*>(sb);
    const auto* table = reinterpret_cast<const PerFileRWLock*>(base + sb->per_file_lock_area_offset);
    const PerFileRWLock* lock = table + slot;
    snapshot.owner_session = lock->owner_session_id.load(std::memory_order_acquire);
    snapshot.lock_epoch = lock->lock_epoch.load(std::memory_order_acquire);
    return snapshot;
}

bool verify_per_file_lock_order(const char* reason_tag, uint32_t meta_offset) {
    if (g_worker_allocator_lock_depth == 0) {
        return true;
    }

    errno = EDEADLK;
    std::cerr << "[Worker][" << (reason_tag ? reason_tag : "UNKNOWN")
              << "] Lock order violation: attempted to wait per-file lock while allocator_lock held"
              << " (meta_offset=" << meta_offset << ")." << std::endl;
    return false;
}

bool verify_network_call_outside_allocator_lock(const char* reason_tag, const char* op_name) {
    if (g_worker_allocator_lock_depth == 0) {
        return true;
    }

    errno = EDEADLK;
    std::cerr << "[Worker][" << (reason_tag ? reason_tag : "UNKNOWN")
              << "] allocator_lock is unexpectedly held before network call "
              << (op_name ? op_name : "UNKNOWN") << "." << std::endl;
    return false;
}

bool resolve_meta_offset(SharedMemoryManager& shm,
                         const SuperBlock* sb,
                         FileMeta* meta,
                         uint32_t* out_meta_offset) {
    if (!sb || !meta || !out_meta_offset) {
        errno = EIO;
        return false;
    }

    const size_t raw_offset = shm.get_offset(meta);
    if (raw_offset == TachyonConfig::NULL_OFFSET ||
        raw_offset > static_cast<size_t>(std::numeric_limits<uint32_t>::max())) {
        errno = EOVERFLOW;
        return false;
    }

    const uint32_t meta_offset = static_cast<uint32_t>(raw_offset);
    if (!is_valid_meta_offset(sb, meta_offset)) {
        errno = EINVAL;
        return false;
    }

    *out_meta_offset = meta_offset;
    return true;
}

bool acquire_per_file_write_guard(PerFileRWLockTable* lock_table,
                                  const SuperBlock* sb,
                                  uint32_t meta_offset,
                                  const char* reason_tag,
                                  PerFileWriteGuard* out_guard) {
    if (!lock_table || !sb || !out_guard) {
        errno = EIO;
        return false;
    }
    if (!is_valid_meta_offset(sb, meta_offset)) {
        errno = EINVAL;
        return false;
    }
    if (!verify_per_file_lock_order(reason_tag, meta_offset)) {
        return false;
    }

    if (lock_table->try_acquire_write(meta_offset,
                                      worker_lock_owner_session_id(sb),
                                      worker_lock_timing().timeout_ns,
                                      worker_lock_timing().lease_ns,
                                      out_guard)) {
        return true;
    }

    errno = ETIMEDOUT;
    return false;
}

bool acquire_per_file_write_guard_with_obs(PerFileRWLockTable* lock_table,
                                           const SuperBlock* sb,
                                           uint32_t meta_offset,
                                           const char* reason_tag,
                                           const char* legacy_tag,
                                           const char* phase,
                                           const std::string& path,
                                           int retry_idx,
                                           int retry_max,
                                           PerFileWriteGuard* out_guard) {
    if (!lock_obs_enabled()) {
        return acquire_per_file_write_guard(lock_table, sb, meta_offset, reason_tag, out_guard);
    }

    const uint64_t requested_owner_session = worker_lock_owner_session_id(sb);
    const auto begin = std::chrono::steady_clock::now();
    const bool acquired =
        acquire_per_file_write_guard(lock_table, sb, meta_offset, reason_tag, out_guard);
    const int lock_errno = acquired ? 0 : errno;
    const int timeout = (!acquired && lock_errno == ETIMEDOUT) ? 1 : 0;
    const PerFileLockObsSnapshot snapshot = snapshot_per_file_lock_obs(sb, meta_offset);
    const uint64_t owner_session =
        (snapshot.owner_session != 0) ? snapshot.owner_session : (acquired ? requested_owner_session : 0);
    const char* prefix_tag = legacy_tag ? legacy_tag : reason_tag;
    const std::string prefix = std::string("[Upload][") + (prefix_tag ? prefix_tag : "UNKNOWN") + "]";
    emit_obs_v1(acquired ? std::cout : std::cerr,
                prefix,
                "worker",
                path,
                phase,
                "per_file_write_lock",
                meta_offset,
                owner_session,
                snapshot.lock_epoch,
                elapsed_wait_ms(begin),
                timeout,
                retry_idx,
                retry_max,
                acquired ? "ok" : "fail",
                lock_errno);
    if (!acquired) {
        errno = lock_errno;
    }
    return acquired;
}

bool acquire_per_file_write_guard_with_obs_retry(PerFileRWLockTable* lock_table,
                                                 const SuperBlock* sb,
                                                 uint32_t meta_offset,
                                                 const char* reason_tag,
                                                 const char* legacy_tag,
                                                 const char* phase,
                                                 const std::string& path,
                                                 int retry_max,
                                                 int retry_backoff_ms,
                                                 PerFileWriteGuard* out_guard) {
    const int capped_retry_max = std::max(0, retry_max);
    const int capped_retry_backoff_ms = std::max(0, retry_backoff_ms);
    for (int retry_idx = 0; retry_idx <= capped_retry_max; ++retry_idx) {
        if (acquire_per_file_write_guard_with_obs(
                lock_table,
                sb,
                meta_offset,
                reason_tag,
                legacy_tag,
                phase,
                path,
                retry_idx,
                capped_retry_max,
                out_guard)) {
            return true;
        }

        if (retry_idx >= capped_retry_max || errno != ETIMEDOUT) {
            return false;
        }

        if (capped_retry_backoff_ms > 0) {
            const int shift = std::min(retry_idx, 10);
            const int backoff_ms = capped_retry_backoff_ms * (1 << shift);
            std::this_thread::sleep_for(std::chrono::milliseconds(backoff_ms));
        } else {
            std::this_thread::yield();
        }
    }
    return false;
}

bool is_valid_page_offset(const SuperBlock* sb, uint32_t page_offset) {
    const uint64_t start = page_desc_area_start(sb);
    const uint64_t end = start + static_cast<uint64_t>(sb->total_pages) * sizeof(Page);
    const uint64_t candidate_end = static_cast<uint64_t>(page_offset) + sizeof(Page);

    if (page_offset < start || candidate_end > end) {
        return false;
    }

    return ((page_offset - static_cast<uint32_t>(start)) % sizeof(Page)) == 0;
}

FileMeta* meta_from_offset(SharedMemoryManager& shm, const SuperBlock* sb, uint32_t meta_offset) {
    if (!is_valid_meta_offset(sb, meta_offset)) {
        return nullptr;
    }
    return reinterpret_cast<FileMeta*>(shm.get_ptr(meta_offset));
}

bool file_contains_page(SharedMemoryManager& shm, const SuperBlock* sb, const FileMeta* meta, uint32_t page_offset) {
    uint32_t current = meta->first_page_offset;
    size_t hop_count = 0;

    while (current != TachyonConfig::NULL_OFFSET) {
        if (++hop_count > sb->total_pages + 1) {
            std::cerr << "[Worker] CRITICAL: Page chain loop detected while resolving WRITE_PAGE." << std::endl;
#ifndef NDEBUG
            std::abort();
#endif
            return false;
        }

        if (!is_valid_page_offset(sb, current)) {
            std::cerr << "[Worker] CRITICAL: Invalid page offset in file chain: " << current << std::endl;
#ifndef NDEBUG
            std::abort();
#endif
            return false;
        }

        if (current == page_offset) {
            return true;
        }

        Page* page = reinterpret_cast<Page*>(shm.get_ptr(current));
        current = page->next_offset;
    }

    return false;
}

uint32_t find_meta_offset_for_page(SharedMemoryManager& shm, const SuperBlock* sb, uint32_t page_offset) {
    if (!is_valid_page_offset(sb, page_offset)) {
        return TachyonConfig::NULL_OFFSET;
    }

    auto* metas = reinterpret_cast<FileMeta*>(static_cast<char*>(shm.get_base()) + sb->meta_area_offset);
    for (uint32_t i = 0; i < sb->max_files; ++i) {
        FileMeta* meta = &metas[i];
        if (!meta->is_valid || meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
            continue;
        }
        if (file_contains_page(shm, sb, meta, page_offset)) {
            return static_cast<uint32_t>(shm.get_offset(meta));
        }
    }

    return TachyonConfig::NULL_OFFSET;
}

inline bool page_has_unflushed_writes(const Page* page) {
    const uint32_t write_epoch = page->write_epoch.load(std::memory_order_acquire);
    const uint32_t committed_epoch = page->committed_epoch.load(std::memory_order_acquire);
    return write_epoch != committed_epoch;
}

inline bool page_is_reclaimable_allocated_placeholder(const Page* page) {
    if (!page) {
        return false;
    }
    const PageState page_state = page->state.load(std::memory_order_acquire);
    if (page_state != PageState::ALLOCATED) {
        return false;
    }
    if (page->data_len != 0) {
        return false;
    }
    if (page->pin_count.load(std::memory_order_acquire) != 0) {
        return false;
    }
    return !page_has_unflushed_writes(page);
}

uint64_t logical_bytes_for_page(const FileMeta* meta, const Page* page, size_t page_size) {
    if (!meta || !page || page_size == 0 || page->file_offset >= meta->file_size) {
        return 0;
    }

    const uint64_t remaining = meta->file_size - page->file_offset;
    return std::min<uint64_t>(static_cast<uint64_t>(page_size), remaining);
}

uint64_t compute_file_logical_dirty_bytes(SharedMemoryManager& shm,
                                          const SuperBlock* sb,
                                          FileMeta* meta,
                                          size_t page_size) {
    if (!meta || meta->first_page_offset == TachyonConfig::NULL_OFFSET || meta->file_size == 0) {
        return 0;
    }

    uint64_t logical_dirty_bytes = 0;
    uint32_t current = meta->first_page_offset;
    size_t hop_count = 0;

    while (current != TachyonConfig::NULL_OFFSET) {
        if (++hop_count > sb->total_pages + 1) {
            std::cerr << "[Worker] CRITICAL: Page chain loop detected during logical dirty-byte scan." << std::endl;
#ifndef NDEBUG
            std::abort();
#endif
            return logical_dirty_bytes;
        }

        if (!is_valid_page_offset(sb, current)) {
            std::cerr << "[Worker] CRITICAL: Invalid page offset in logical dirty-byte scan: " << current
                      << std::endl;
#ifndef NDEBUG
            std::abort();
#endif
            return logical_dirty_bytes;
        }

        Page* page = reinterpret_cast<Page*>(shm.get_ptr(current));
        if (page_has_unflushed_writes(page)) {
            logical_dirty_bytes += logical_bytes_for_page(meta, page, page_size);
        }
        current = page->next_offset;
    }

    return logical_dirty_bytes;
}

uint32_t compute_part_count_for_file(uint64_t file_size, uint64_t part_size, std::string* err_msg);
bool ensure_part_trackers_unlocked(MPUState& state, uint32_t required_parts, std::string* err_msg);
std::shared_ptr<MPUState> find_active_mpu_state(MPURuntimeContext& mpu_ctx, uint32_t meta_offset);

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

bool file_has_dirty_pages(SharedMemoryManager& shm, const SuperBlock* sb, FileMeta* meta) {
    uint32_t current = meta->first_page_offset;
    size_t hop_count = 0;

    while (current != TachyonConfig::NULL_OFFSET) {
        if (++hop_count > sb->total_pages + 1) {
            std::cerr << "[Worker] CRITICAL: Page chain loop detected during dirty scan." << std::endl;
#ifndef NDEBUG
            std::abort();
#endif
            return false;
        }

        if (!is_valid_page_offset(sb, current)) {
            std::cerr << "[Worker] CRITICAL: Invalid page offset in dirty scan: " << current << std::endl;
#ifndef NDEBUG
            std::abort();
#endif
            return false;
        }

        Page* page = reinterpret_cast<Page*>(shm.get_ptr(current));
        if (page_has_unflushed_writes(page)) {
            return true;
        }
        current = page->next_offset;
    }

    return false;
}

bool any_file_has_dirty_pages(SharedMemoryManager& shm, const SuperBlock* sb) {
    if (!sb) {
        return false;
    }

    auto* metas = reinterpret_cast<FileMeta*>(static_cast<char*>(shm.get_base()) + sb->meta_area_offset);
    for (uint32_t i = 0; i < sb->max_files; ++i) {
        FileMeta* meta = &metas[i];
        if (!meta->is_valid || meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
            continue;
        }
        if (file_has_dirty_pages(shm, sb, meta)) {
            return true;
        }
    }

    return false;
}

bool active_mpu_has_materializable_missing_finalize_parts_work(
    const FileMeta* meta,
    const std::shared_ptr<MPUState>& state) {
    if (!meta || !state || state->part_size == 0 || meta->file_size == 0) {
        return false;
    }

    uint32_t required_parts = 0;
    std::vector<Aws::String> etags_by_part;
    {
        std::lock_guard<std::mutex> guard(state->mutex);
        std::string part_count_err;
        required_parts = compute_part_count_for_file(meta->file_size, state->part_size, &part_count_err);
        if (required_parts == 0 || !part_count_err.empty()) {
            return false;
        }
        if (!ensure_part_trackers_unlocked(*state, required_parts, &part_count_err)) {
            return false;
        }
        etags_by_part = state->etags_by_part;
    }

    for (uint32_t part_number = 1; part_number <= required_parts; ++part_number) {
        const size_t idx = static_cast<size_t>(part_number - 1);
        if (idx < etags_by_part.size() && etags_by_part[idx].empty()) {
            return true;
        }
    }

    return false;
}

bool any_file_has_materializable_missing_finalize_parts_work(
    SharedMemoryManager& shm,
    const SuperBlock* sb,
    MPURuntimeContext& mpu_ctx) {
    if (!sb) {
        return false;
    }

    auto* metas = reinterpret_cast<FileMeta*>(static_cast<char*>(shm.get_base()) + sb->meta_area_offset);
    for (uint32_t i = 0; i < sb->max_files; ++i) {
        FileMeta* meta = &metas[i];
        if (!meta->is_valid || meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
            continue;
        }

        const uint32_t meta_offset = static_cast<uint32_t>(shm.get_offset(meta));
        const auto active_state = find_active_mpu_state(mpu_ctx, meta_offset);
        if (active_mpu_has_materializable_missing_finalize_parts_work(meta, active_state)) {
            return true;
        }
    }

    return false;
}

bool file_has_pinned_pages(SharedMemoryManager& shm, const SuperBlock* sb, FileMeta* meta) {
    uint32_t current = meta->first_page_offset;
    size_t hop_count = 0;

    while (current != TachyonConfig::NULL_OFFSET) {
        if (++hop_count > sb->total_pages + 1) {
            std::cerr << "[Worker] CRITICAL: Page chain loop detected during pin scan." << std::endl;
#ifndef NDEBUG
            std::abort();
#endif
            return false;
        }

        if (!is_valid_page_offset(sb, current)) {
            std::cerr << "[Worker] CRITICAL: Invalid page offset in pin scan: " << current << std::endl;
#ifndef NDEBUG
            std::abort();
#endif
            return false;
        }

        Page* page = reinterpret_cast<Page*>(shm.get_ptr(current));
        if (page->pin_count.load(std::memory_order_acquire) != 0) {
            return true;
        }
        current = page->next_offset;
    }

    return false;
}

bool try_reclaim_clean_file_cache(SharedMemoryManager& shm,
                                  const SuperBlock* sb,
                                  PageAllocator& allocator,
                                  FileMeta* meta) {
    if (!meta || meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
        return false;
    }
    if (file_has_dirty_pages(shm, sb, meta) || file_has_pinned_pages(shm, sb, meta)) {
        return false;
    }

    allocator.deallocate_chain(meta->first_page_offset);
    meta->first_page_offset = TachyonConfig::NULL_OFFSET;
    meta->last_page_offset = TachyonConfig::NULL_OFFSET;
    return true;
}

uint32_t count_file_resident_pages(SharedMemoryManager& shm, const SuperBlock* sb, FileMeta* meta) {
    if (!meta || meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
        return 0;
    }

    uint32_t current = meta->first_page_offset;
    size_t hop_count = 0;
    uint32_t resident_pages = 0;

    while (current != TachyonConfig::NULL_OFFSET) {
        if (++hop_count > sb->total_pages + 1) {
            std::cerr << "[Worker] CRITICAL: Page chain loop detected during resident-page count."
                      << std::endl;
#ifndef NDEBUG
            std::abort();
#endif
            return resident_pages;
        }

        if (!is_valid_page_offset(sb, current)) {
            std::cerr << "[Worker] CRITICAL: Invalid page offset during resident-page count: "
                      << current << std::endl;
#ifndef NDEBUG
            std::abort();
#endif
            return resident_pages;
        }

        resident_pages++;
        Page* page = reinterpret_cast<Page*>(shm.get_ptr(current));
        current = page->next_offset;
    }

    return resident_pages;
}

uint32_t count_file_dirty_pages(SharedMemoryManager& shm, const SuperBlock* sb, FileMeta* meta) {
    if (!meta || meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
        return 0;
    }

    uint32_t current = meta->first_page_offset;
    size_t hop_count = 0;
    uint32_t dirty_pages = 0;

    while (current != TachyonConfig::NULL_OFFSET) {
        if (++hop_count > sb->total_pages + 1) {
            std::cerr << "[Worker] CRITICAL: Page chain loop detected during dirty-page count." << std::endl;
#ifndef NDEBUG
            std::abort();
#endif
            return dirty_pages;
        }

        if (!is_valid_page_offset(sb, current)) {
            std::cerr << "[Worker] CRITICAL: Invalid page offset during dirty-page count: " << current << std::endl;
#ifndef NDEBUG
            std::abort();
#endif
            return dirty_pages;
        }

        Page* page = reinterpret_cast<Page*>(shm.get_ptr(current));
        if (page_has_unflushed_writes(page)) {
            dirty_pages++;
        }
        current = page->next_offset;
    }

    return dirty_pages;
}

uint32_t count_file_pinned_pages(SharedMemoryManager& shm, const SuperBlock* sb, FileMeta* meta) {
    if (!meta || meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
        return 0;
    }

    uint32_t current = meta->first_page_offset;
    size_t hop_count = 0;
    uint32_t pinned_pages = 0;

    while (current != TachyonConfig::NULL_OFFSET) {
        if (++hop_count > sb->total_pages + 1) {
            std::cerr << "[Worker] CRITICAL: Page chain loop detected during pinned-page count." << std::endl;
#ifndef NDEBUG
            std::abort();
#endif
            return pinned_pages;
        }

        if (!is_valid_page_offset(sb, current)) {
            std::cerr << "[Worker] CRITICAL: Invalid page offset during pinned-page count: " << current << std::endl;
#ifndef NDEBUG
            std::abort();
#endif
            return pinned_pages;
        }

        Page* page = reinterpret_cast<Page*>(shm.get_ptr(current));
        if (page->pin_count.load(std::memory_order_acquire) != 0) {
            pinned_pages++;
        }
        current = page->next_offset;
    }

    return pinned_pages;
}

Aws::String key_from_meta(const FileMeta* meta) {
    if (!meta) {
        return Aws::String();
    }
    const char* key_name = (meta->filename[0] == '/') ? meta->filename + 1 : meta->filename;
    return Aws::String(key_name);
}

bool verify_file_crc32_before_upload(SharedMemoryManager& shm,
                                     const SuperBlock* sb,
                                     FileMeta* meta,
                                     const char* reason_tag,
                                     const Aws::String& key_name) {
    if (!sb || !meta) {
        errno = EIO;
        return false;
    }

    uint32_t computed_crc32 = 0;
    bool resident_snapshot_complete = true;
    std::string crc_err;
    if (!compute_file_crc32_snapshot(shm, sb, meta, &computed_crc32, &crc_err, &resident_snapshot_complete)) {
        errno = EIO;
        std::cerr << "[Upload][" << reason_tag << "][CRC32] Failed to compute CRC32 for "
                  << key_name << ": " << crc_err << std::endl;
        return false;
    }

    if (!resident_snapshot_complete) {
        std::cout << "[Upload][" << reason_tag << "][CRC32] Resident snapshot incomplete for "
                  << key_name << "; skipping strict CRC verification. detail=" << crc_err << std::endl;
        return true;
    }

    uint32_t expected_crc32 = 0;
    uint64_t expected_size = 0;
    if (!load_file_crc32_metadata(meta, &expected_crc32, &expected_size)) {
        publish_file_crc32_metadata(meta, computed_crc32, meta->file_size);
        std::cout << "[Upload][" << reason_tag << "][CRC32] Seeded CRC32 metadata for "
                  << key_name << " (crc32=" << computed_crc32
                  << ", expected_size=" << meta->file_size
                  << ", actual_size=" << meta->file_size
                  << ", size_match=1)" << std::endl;
        return true;
    }

    const bool size_match = (expected_size == meta->file_size);
    if (!size_match || expected_crc32 != computed_crc32) {
        errno = EILSEQ;
        std::cerr << "[Upload][" << reason_tag << "][CRC32] MISMATCH for "
                  << key_name
                  << " (expected_crc32=" << expected_crc32
                  << ", expected_size=" << expected_size
                  << ", actual_crc32=" << computed_crc32
                  << ", actual_size=" << meta->file_size
                  << ", size_match=" << (size_match ? 1 : 0)
                  << ")" << std::endl;
        return false;
    }

    std::cout << "[Upload][" << reason_tag << "][CRC32] verified for "
              << key_name
              << " (crc32=" << computed_crc32
              << ", expected_size=" << expected_size
              << ", actual_size=" << meta->file_size
              << ", size_match=1)" << std::endl;
    return true;
}

uint64_t compute_mpu_part_size_bytes() {
    return g_worker_runtime_tuning.s3_multipart_part_size_bytes.value;
}

std::shared_ptr<std::mutex> get_or_create_upload_lock(MPURuntimeContext& mpu_ctx, uint32_t meta_offset) {
    std::lock_guard<std::mutex> guard(mpu_ctx.file_upload_locks_mutex);
    auto it = mpu_ctx.file_upload_locks.find(meta_offset);
    if (it != mpu_ctx.file_upload_locks.end()) {
        return it->second;
    }

    auto lock_ptr = std::make_shared<std::mutex>();
    mpu_ctx.file_upload_locks.emplace(meta_offset, lock_ptr);
    return lock_ptr;
}

struct PinnedPageSnapshot {
    uint32_t page_offset = TachyonConfig::NULL_OFFSET;
    uint32_t data_offset = TachyonConfig::NULL_OFFSET;
    uint32_t data_len = 0;
    uint64_t file_offset = 0;
};

struct ScatterGatherSegment {
    const char* data = nullptr;
    size_t len = 0;
    bool is_zero_fill = false;
    std::shared_ptr<std::vector<char>> owned_buffer;
};

class ScatterGatherPageStreamBuf final : public std::streambuf {
public:
    explicit ScatterGatherPageStreamBuf(std::vector<ScatterGatherSegment> segments)
        : segments_(std::move(segments)) {
        total_len_ = 0;
        for (const auto& seg : segments_) {
            total_len_ += seg.len;
        }
        setg(nullptr, nullptr, nullptr);
    }

protected:
    int_type underflow() override {
        if (gptr() && gptr() < egptr()) {
            return traits_type::to_int_type(*gptr());
        }

        sync_consumed_bytes();
        if (position_ >= total_len_) {
            setg(nullptr, nullptr, nullptr);
            return traits_type::eof();
        }

        size_t seg_idx = 0;
        size_t seg_offset = 0;
        if (!locate(position_, &seg_idx, &seg_offset)) {
            return traits_type::eof();
        }

        const ScatterGatherSegment& seg = segments_[seg_idx];
        if (seg.is_zero_fill) {
            const size_t chunk_len = std::min(seg.len - seg_offset, zero_chunk_.size());
            char* z = zero_chunk_.data();
            std::memset(z, 0, chunk_len);
            setg(z, z, z + chunk_len);
        } else {
            char* p = const_cast<char*>(seg.data + seg_offset);
            setg(p, p, p + (seg.len - seg_offset));
        }
        return traits_type::to_int_type(*gptr());
    }

    int_type uflow() override {
        const int_type ch = underflow();
        if (traits_type::eq_int_type(ch, traits_type::eof())) {
            return ch;
        }
        gbump(1);
        ++position_;
        return ch;
    }

    std::streamsize xsgetn(char* s, std::streamsize n) override {
        if (!s || n <= 0) {
            return 0;
        }

        sync_consumed_bytes();
        setg(nullptr, nullptr, nullptr);

        const size_t requested = static_cast<size_t>(n);
        const size_t available_total = total_len_ - position_;
        const size_t target = std::min(requested, available_total);
        size_t copied = 0;

        while (copied < target) {
            size_t seg_idx = 0;
            size_t seg_offset = 0;
            if (!locate(position_, &seg_idx, &seg_offset)) {
                break;
            }

            const ScatterGatherSegment& seg = segments_[seg_idx];
            const size_t seg_remaining = seg.len - seg_offset;
            const size_t take = std::min(seg_remaining, target - copied);

            if (seg.is_zero_fill) {
                std::memset(s + copied, 0, take);
            } else {
                std::memcpy(s + copied, seg.data + seg_offset, take);
            }

            copied += take;
            position_ += take;
        }

        return static_cast<std::streamsize>(copied);
    }

    pos_type seekoff(off_type off,
                     std::ios_base::seekdir dir,
                     std::ios_base::openmode which) override {
        if ((which & std::ios_base::in) == 0) {
            return pos_type(off_type(-1));
        }

        sync_consumed_bytes();

        int64_t base = 0;
        if (dir == std::ios_base::beg) {
            base = 0;
        } else if (dir == std::ios_base::cur) {
            base = static_cast<int64_t>(position_);
        } else if (dir == std::ios_base::end) {
            base = static_cast<int64_t>(total_len_);
        } else {
            return pos_type(off_type(-1));
        }

        const int64_t next = base + static_cast<int64_t>(off);
        if (next < 0 || static_cast<size_t>(next) > total_len_) {
            return pos_type(off_type(-1));
        }

        position_ = static_cast<size_t>(next);
        setg(nullptr, nullptr, nullptr);
        return pos_type(static_cast<off_type>(position_));
    }

    pos_type seekpos(pos_type sp, std::ios_base::openmode which) override {
        return seekoff(static_cast<off_type>(sp), std::ios_base::beg, which);
    }

    std::streamsize showmanyc() override {
        sync_consumed_bytes();
        return static_cast<std::streamsize>(total_len_ - position_);
    }

private:
    void sync_consumed_bytes() {
        if (!eback() || !gptr()) {
            return;
        }
        const ptrdiff_t consumed = gptr() - eback();
        if (consumed > 0) {
            position_ += static_cast<size_t>(consumed);
        }
        setg(nullptr, nullptr, nullptr);
    }

    bool locate(size_t abs_pos, size_t* out_seg_idx, size_t* out_seg_offset) const {
        size_t consumed = 0;
        for (size_t i = 0; i < segments_.size(); ++i) {
            const size_t next = consumed + segments_[i].len;
            if (abs_pos < next) {
                *out_seg_idx = i;
                *out_seg_offset = abs_pos - consumed;
                return true;
            }
            consumed = next;
        }
        return false;
    }

    std::vector<ScatterGatherSegment> segments_;
    std::array<char, 64 * 1024> zero_chunk_{};
    size_t total_len_ = 0;
    size_t position_ = 0;
};

void release_pinned_pages(SharedMemoryManager& shm,
                          const SuperBlock* sb,
                          const std::vector<PinnedPageSnapshot>& pinned_pages) {
    SuperBlock* sb_mut = static_cast<SuperBlock*>(shm.get_base());
    WorkerAllocatorLockGuard guard(sb_mut->allocator_lock);
    for (const auto& snap : pinned_pages) {
        if (!is_valid_page_offset(sb, snap.page_offset)) {
            continue;
        }
        Page* page = reinterpret_cast<Page*>(shm.get_ptr(snap.page_offset));
        const uint32_t prev = page->pin_count.fetch_sub(1, std::memory_order_acq_rel);
        if (prev == 0) {
            std::cerr << "[Worker] CRITICAL: pin_count underflow while releasing pinned page." << std::endl;
#ifndef NDEBUG
            std::abort();
#endif
            page->pin_count.store(0, std::memory_order_relaxed);
        }
    }
}

bool collect_pinned_pages_for_range(SharedMemoryManager& shm,
                                    const SuperBlock* sb,
                                    FileMeta* meta,
                                    uint64_t range_start,
                                    uint64_t range_end,
                                    std::vector<PinnedPageSnapshot>& out_pages,
                                    std::string* err_msg) {
    if (!meta || range_start >= range_end) {
        if (err_msg) *err_msg = "invalid range while pinning pages";
        return false;
    }

    const uint64_t page_size = static_cast<uint64_t>(TachyonConfig::Get().page_size);
    SuperBlock* sb_mut = static_cast<SuperBlock*>(shm.get_base());
    WorkerAllocatorLockGuard guard(sb_mut->allocator_lock);

    uint32_t current = meta->first_page_offset;
    size_t hop_count = 0;
    while (current != TachyonConfig::NULL_OFFSET) {
        if (++hop_count > sb->total_pages + 1) {
            if (err_msg) *err_msg = "page chain loop detected while pinning upload range";
            return false;
        }
        if (!is_valid_page_offset(sb, current)) {
            if (err_msg) *err_msg = "invalid page offset while pinning upload range";
            return false;
        }

        Page* page = reinterpret_cast<Page*>(shm.get_ptr(current));
        const uint64_t page_start = page->file_offset;
        const uint64_t page_end = page_start + page_size;
        if (page_end <= range_start) {
            current = page->next_offset;
            continue;
        }
        if (page_start >= range_end) {
            break;
        }

        page->pin_count.fetch_add(1, std::memory_order_acq_rel);
        out_pages.push_back(PinnedPageSnapshot{
            .page_offset = current,
            .data_offset = page->data_offset,
            .data_len = page->data_len,
            .file_offset = page_start
        });
        current = page->next_offset;
    }

    return true;
}

bool s3_request_error_is_retryable(int http_code,
                                   const std::string& exception_name,
                                   const std::string& error_message);

bool fetch_object_range_into_buffer(Aws::S3::S3Client& s3_client,
                                    const std::string& bucket_name,
                                    const Aws::String& key_name,
                                    uint64_t range_start,
                                    size_t range_len,
                                    char* dst,
                                    std::string* err_msg,
                                    FinalizeFailureInfo* out_failure = nullptr) {
    if (range_len == 0) {
        return true;
    }
    if (!dst) {
        if (err_msg) *err_msg = "null destination buffer for GetObject range";
        return false;
    }
    if (!verify_network_call_outside_allocator_lock("MPU_PART", "GetObject")) {
        if (err_msg) *err_msg = "GetObject blocked by allocator_lock guard";
        return false;
    }

    Aws::S3::Model::GetObjectRequest request;
    request.SetBucket(bucket_name.c_str());
    request.SetKey(key_name);

    std::stringstream range_ss;
    range_ss << "bytes=" << range_start << "-" << (range_start + range_len - 1);
    request.SetRange(range_ss.str().c_str());

    const auto outcome = s3_client.GetObject(request);
    if (!outcome.IsSuccess()) {
        const auto& error = outcome.GetError();
        const int http_code = static_cast<int>(error.GetResponseCode());
        const std::string error_message = error.GetMessage();
        const std::string exception_name = error.GetExceptionName();
        if (err_msg) *err_msg = "GetObject failed: " + error_message;
        set_finalize_failure_info(
            out_failure,
            FinalizeFailureClass::REMOTE_BASE_PROBE,
            tachyon::worker::remote_base_fetch_should_retry(http_code, exception_name, error_message),
            err_msg ? *err_msg : "GetObject failed",
            0,
            range_start,
            range_len,
            http_code);
        return false;
    }

    auto& stream = outcome.GetResult().GetBody();
    stream.read(dst, static_cast<std::streamsize>(range_len));
    const size_t bytes_read = static_cast<size_t>(stream.gcount());
    if (bytes_read != range_len) {
        if (err_msg) {
            std::ostringstream oss;
            oss << "short GetObject read: expected=" << range_len << " actual=" << bytes_read;
            *err_msg = oss.str();
        }
        set_finalize_failure_info(
            out_failure,
            FinalizeFailureClass::REMOTE_BASE_PROBE,
            false,
            err_msg ? *err_msg : "short GetObject read",
            0,
            range_start,
            range_len);
        return false;
    }
    g_bench_q3_range_get_bytes.fetch_add(static_cast<uint64_t>(bytes_read), std::memory_order_acq_rel);
    g_bench_q3_range_get_requests.fetch_add(1, std::memory_order_acq_rel);
    return true;
}

bool build_upload_part_segments(Aws::S3::S3Client& s3_client,
                                SharedMemoryManager& shm,
                                const SuperBlock* sb,
                                const std::string& bucket_name,
                                const Aws::String& key_name,
                                FileMeta* meta,
                                uint64_t range_start,
                                uint64_t part_size,
                                uint64_t remote_base_object_size,
                                bool require_remote_baseline_when_gap,
                                std::vector<PinnedPageSnapshot>& out_pinned_pages,
                                std::vector<ScatterGatherSegment>& out_segments,
                                std::string* err_msg,
                                FinalizeFailureInfo* out_failure = nullptr) {
    if (part_size == 0) {
        if (err_msg) *err_msg = "part size is zero";
        return false;
    }
    if (range_start > (UINT64_MAX - part_size)) {
        if (err_msg) *err_msg = "range overflow while building MPU part";
        return false;
    }

    const uint64_t range_end = range_start + part_size;
    out_pinned_pages.clear();
    out_segments.clear();

    if (!collect_pinned_pages_for_range(
            shm, sb, meta, range_start, range_end, out_pinned_pages, err_msg)) {
        release_pinned_pages(shm, sb, out_pinned_pages);
        out_pinned_pages.clear();
        return false;
    }

    std::sort(
        out_pinned_pages.begin(),
        out_pinned_pages.end(),
        [](const PinnedPageSnapshot& a, const PinnedPageSnapshot& b) {
            return a.file_offset < b.file_offset;
        });

    const uint64_t page_size = static_cast<uint64_t>(TachyonConfig::Get().page_size);

    uint64_t cursor = range_start;
    bool has_gap = out_pinned_pages.empty();

    for (const auto& snap : out_pinned_pages) {
        const uint64_t page_data_end = snap.file_offset + std::min<uint64_t>(snap.data_len, page_size);
        const uint64_t copy_start = std::max<uint64_t>(range_start, snap.file_offset);
        const uint64_t copy_end = std::min<uint64_t>(range_end, page_data_end);
        if (copy_end <= copy_start) {
            continue;
        }
        if (copy_start > cursor) {
            has_gap = true;
            break;
        }
        cursor = copy_end;
    }
    if (cursor < range_end) {
        has_gap = true;
    }

    const bool use_remote_baseline = has_gap;

    if (!use_remote_baseline) {
        out_segments.reserve(out_pinned_pages.size());
        for (const auto& snap : out_pinned_pages) {
            const uint64_t page_data_end = snap.file_offset + std::min<uint64_t>(snap.data_len, page_size);
            const uint64_t copy_start = std::max<uint64_t>(range_start, snap.file_offset);
            const uint64_t copy_end = std::min<uint64_t>(range_end, page_data_end);
            if (copy_end <= copy_start) {
                continue;
            }

            const size_t src_offset = static_cast<size_t>(copy_start - snap.file_offset);
            const size_t copy_len = static_cast<size_t>(copy_end - copy_start);
            const char* src_ptr = static_cast<const char*>(shm.get_ptr(snap.data_offset));
            out_segments.push_back(ScatterGatherSegment{
                .data = src_ptr + src_offset,
                .len = copy_len,
                .is_zero_fill = false,
                .owned_buffer = nullptr
            });
        }
        return true;
    }

    auto merged_buffer = std::make_shared<std::vector<char>>(static_cast<size_t>(part_size), static_cast<char>(0));
    const uint64_t baseline_len =
        (remote_base_object_size > range_start)
            ? std::min<uint64_t>(part_size, remote_base_object_size - range_start)
            : 0;
    if (require_remote_baseline_when_gap && baseline_len == 0) {
        if (err_msg) {
            *err_msg = "remote base object is not ready for gap-backed MPU part";
        }
        set_finalize_failure_info(
            out_failure,
            FinalizeFailureClass::REMOTE_BASE_PROBE,
            true,
            err_msg ? *err_msg : "remote base object is not ready for gap-backed MPU part",
            0,
            range_start,
            part_size);
        release_pinned_pages(shm, sb, out_pinned_pages);
        out_pinned_pages.clear();
        return false;
    }
    if (baseline_len > 0 && !fetch_object_range_into_buffer(
            s3_client,
            bucket_name,
            key_name,
            range_start,
            static_cast<size_t>(baseline_len),
            merged_buffer->data(),
            err_msg,
            out_failure)) {
        if (!has_gap) {
            out_segments.reserve(out_pinned_pages.size());
            for (const auto& snap : out_pinned_pages) {
                const uint64_t page_data_end = snap.file_offset + std::min<uint64_t>(snap.data_len, page_size);
                const uint64_t copy_start = std::max<uint64_t>(range_start, snap.file_offset);
                const uint64_t copy_end = std::min<uint64_t>(range_end, page_data_end);
                if (copy_end <= copy_start) {
                    continue;
                }
                const size_t src_offset = static_cast<size_t>(copy_start - snap.file_offset);
                const size_t copy_len = static_cast<size_t>(copy_end - copy_start);
                const char* src_ptr = static_cast<const char*>(shm.get_ptr(snap.data_offset));
                out_segments.push_back(ScatterGatherSegment{
                    .data = src_ptr + src_offset,
                    .len = copy_len,
                    .is_zero_fill = false,
                    .owned_buffer = nullptr
                });
            }
            if (err_msg) {
                err_msg->clear();
            }
            return true;
        }
        release_pinned_pages(shm, sb, out_pinned_pages);
        out_pinned_pages.clear();
        return false;
    }

    for (const auto& snap : out_pinned_pages) {
        const uint64_t page_data_end = snap.file_offset + std::min<uint64_t>(snap.data_len, page_size);
        const uint64_t copy_start = std::max<uint64_t>(range_start, snap.file_offset);
        const uint64_t copy_end = std::min<uint64_t>(range_end, page_data_end);
        if (copy_end <= copy_start) {
            continue;
        }

        const size_t src_offset = static_cast<size_t>(copy_start - snap.file_offset);
        const size_t dst_offset = static_cast<size_t>(copy_start - range_start);
        const size_t copy_len = static_cast<size_t>(copy_end - copy_start);
        const char* src_ptr = static_cast<const char*>(shm.get_ptr(snap.data_offset));
        std::memcpy(merged_buffer->data() + dst_offset, src_ptr + src_offset, copy_len);
    }

    release_pinned_pages(shm, sb, out_pinned_pages);
    out_pinned_pages.clear();
    out_segments.push_back(ScatterGatherSegment{
        .data = merged_buffer->data(),
        .len = static_cast<size_t>(part_size),
        .is_zero_fill = false,
        .owned_buffer = merged_buffer
    });
    return true;
}

bool materialize_upload_segments(const std::vector<ScatterGatherSegment>& segments,
                                 uint64_t expected_length,
                                 std::shared_ptr<std::vector<char>>* out_payload,
                                 std::string* err_msg) {
    if (!out_payload) {
        if (err_msg) {
            *err_msg = "immutable extent staging output pointer is null";
        }
        return false;
    }

    uint64_t total_length = 0;
    for (const auto& seg : segments) {
        if (seg.len > 0 && !seg.is_zero_fill && seg.data == nullptr) {
            if (err_msg) {
                *err_msg = "immutable extent staging observed null payload segment";
            }
            return false;
        }
        if (total_length > UINT64_MAX - static_cast<uint64_t>(seg.len)) {
            if (err_msg) {
                *err_msg = "immutable extent staging segment length overflow";
            }
            return false;
        }
        total_length += static_cast<uint64_t>(seg.len);
    }

    if (total_length != expected_length) {
        if (err_msg) {
            *err_msg = "immutable extent staging length mismatch";
        }
        return false;
    }

    auto payload = std::make_shared<std::vector<char>>(static_cast<size_t>(total_length), 0);
    size_t cursor = 0;
    for (const auto& seg : segments) {
        if (seg.len == 0) {
            continue;
        }
        if (seg.is_zero_fill) {
            std::memset(payload->data() + cursor, 0, seg.len);
        } else {
            std::memcpy(payload->data() + cursor, seg.data, seg.len);
        }
        cursor += seg.len;
    }
    *out_payload = std::move(payload);
    return true;
}

class ScatterGatherUploadStream final : public Aws::IOStream {
public:
    ScatterGatherUploadStream(SharedMemoryManager& shm,
                              const SuperBlock* sb,
                              std::vector<PinnedPageSnapshot> pinned_pages,
                              std::vector<ScatterGatherSegment> segments)
        : Aws::IOStream(nullptr),
          shm_(shm),
          sb_(sb),
          pinned_pages_(std::move(pinned_pages)),
          buffer_(std::move(segments)) {
        rdbuf(&buffer_);
        clear();
        seekg(0, std::ios::beg);
    }

    ~ScatterGatherUploadStream() override {
        release();
    }

private:
    void release() {
        if (released_) {
            return;
        }
        release_pinned_pages(shm_, sb_, pinned_pages_);
        released_ = true;
    }

    SharedMemoryManager& shm_;
    const SuperBlock* sb_;
    std::vector<PinnedPageSnapshot> pinned_pages_;
    ScatterGatherPageStreamBuf buffer_;
    bool released_ = false;
};

struct DirtyPartPlan {
    uint32_t part_number = 0;
    uint64_t part_offset = 0;
    uint64_t part_size = 0;
    uint64_t logical_dirty_bytes = 0;
    std::vector<DirtyPageCommitInfo> dirty_pages;
};

uint32_t compute_part_count_for_file(uint64_t file_size, uint64_t part_size, std::string* err_msg) {
    if (part_size == 0) {
        if (err_msg) *err_msg = "part size is zero while computing part count";
        return 0;
    }
    if (file_size == 0) {
        return 0;
    }
    const uint64_t part_count64 = (file_size + part_size - 1) / part_size;
    if (part_count64 == 0 || part_count64 > 10000) {
        if (err_msg) *err_msg = "invalid MPU part count";
        return 0;
    }
    return static_cast<uint32_t>(part_count64);
}

bool ensure_part_trackers_unlocked(MPUState& state, uint32_t required_parts, std::string* err_msg) {
    if (required_parts > 10000) {
        if (err_msg) *err_msg = "required MPU parts exceed S3 limit";
        return false;
    }

    const size_t want = static_cast<size_t>(required_parts);
    if (state.etags_by_part.size() < want) {
        state.etags_by_part.resize(want);
    }
    if (state.committed_parts.size() < want) {
        state.committed_parts.resize(want, false);
    }
    if (state.inflight_parts.size() < want) {
        state.inflight_parts.resize(want, false);
    }
    if (state.uploaded_part_sizes.size() < want) {
        state.uploaded_part_sizes.resize(want, 0);
    }
    state.expected_parts = std::max<uint32_t>(state.expected_parts, required_parts);
    return true;
}

std::shared_ptr<MPUState> find_active_mpu_state(MPURuntimeContext& mpu_ctx, uint32_t meta_offset) {
    std::lock_guard<std::mutex> guard(mpu_ctx.active_states_mutex);
    auto it = mpu_ctx.active_states.find(meta_offset);
    if (it == mpu_ctx.active_states.end()) {
        return nullptr;
    }
    return it->second;
}

bool load_materialized_base_object_size(const FileMeta* meta, uint64_t* out_file_size) {
    uint32_t crc32 = 0;
    uint64_t file_size = 0;
    if (!meta || !out_file_size) {
        return false;
    }
    if (!load_file_crc32_metadata(meta, &crc32, &file_size) || file_size == 0) {
        return false;
    }
    *out_file_size = file_size;
    return true;
}

bool s3_request_error_is_retryable(int http_code,
                                   const std::string& exception_name,
                                   const std::string& error_message);

bool probe_remote_base_object_ready(Aws::S3::S3Client& s3_client,
                                    const std::string& bucket_name,
                                    const Aws::String& key_name,
                                    const std::shared_ptr<MPUState>& state,
                                    const char* reason_tag,
                                    bool* out_ready,
                                    uint64_t* out_size,
                                    std::string* err_msg,
                                    FinalizeFailureInfo* out_failure = nullptr) {
    if (!state || !out_ready) {
        if (err_msg) *err_msg = "invalid args for remote base-object probe";
        return false;
    }

    {
        std::lock_guard<std::mutex> guard(state->mutex);
        const bool base_object_ready = state->base_object_ready.load(std::memory_order_acquire);
        if (tachyon::worker::remote_base_probe_cache_can_short_circuit(
                base_object_ready,
                state->base_object_probe_attempted,
                state->remote_base_reprobe_required)) {
            *out_ready = true;
            if (!base_object_ready) {
                *out_ready = false;
                if (out_size) {
                    *out_size = 0;
                }
                return true;
            }
            if (out_size) {
                *out_size = state->base_object_size;
            }
            return true;
        }
        if (base_object_ready) {
            *out_ready = true;
            if (out_size) {
                *out_size = state->base_object_size;
            }
            return true;
        }
        if (state->base_object_probe_attempted && !state->remote_base_reprobe_required) {
            *out_ready = false;
            if (out_size) {
                *out_size = 0;
            }
            return true;
        }
    }

    Aws::S3::Model::HeadObjectRequest head_req;
    head_req.SetBucket(bucket_name.c_str());
    head_req.SetKey(key_name);

    if (!verify_network_call_outside_allocator_lock(reason_tag, "HeadObject")) {
        if (err_msg) *err_msg = "HeadObject blocked by allocator_lock guard";
        set_finalize_failure_info(
            out_failure,
            FinalizeFailureClass::REMOTE_BASE_PROBE,
            false,
            "HeadObject blocked by allocator_lock guard");
        return false;
    }

    const auto head_outcome = s3_client.HeadObject(head_req);
    bool remote_ready = false;
    uint64_t remote_size = 0;
    bool remote_base_reprobe_required = false;
    if (head_outcome.IsSuccess()) {
        remote_size = static_cast<uint64_t>(head_outcome.GetResult().GetContentLength());
        remote_ready = remote_size > 0;
    } else {
        const auto response_code = head_outcome.GetError().GetResponseCode();
        if (response_code != Aws::Http::HttpResponseCode::NOT_FOUND) {
            if (err_msg) {
                *err_msg = "HeadObject failed: " + head_outcome.GetError().GetMessage();
            }
            set_finalize_failure_info(
                out_failure,
                FinalizeFailureClass::REMOTE_BASE_PROBE,
                tachyon::worker::remote_base_fetch_should_retry(
                    static_cast<int>(response_code),
                    head_outcome.GetError().GetExceptionName(),
                    head_outcome.GetError().GetMessage()),
                err_msg ? *err_msg : "HeadObject failed",
                0,
                0,
                0,
                static_cast<int>(response_code));
            return false;
        }
        remote_base_reprobe_required = tachyon::worker::remote_base_probe_miss_requires_reprobe(
            static_cast<int>(response_code),
            head_outcome.GetError().GetExceptionName(),
            head_outcome.GetError().GetMessage());
    }

    {
        std::lock_guard<std::mutex> guard(state->mutex);
        state->base_object_probe_attempted = true;
        state->remote_base_reprobe_required = remote_base_reprobe_required;
        state->base_object_size = remote_ready ? remote_size : 0;
        state->base_object_ready.store(remote_ready, std::memory_order_release);
    }
    *out_ready = remote_ready;
    if (out_size) {
        *out_size = remote_ready ? remote_size : 0;
    }
    return true;
}

bool ensure_active_mpu_state(Aws::S3::S3Client& s3_client,
                             const std::string& bucket_name,
                             uint32_t meta_offset,
                             FileMeta* meta,
                             uint64_t part_size,
                             MPURuntimeContext& mpu_ctx,
                             const char* reason_tag,
                             BenchQ3UploadCounters* bench_q3_counters,
                             std::shared_ptr<MPUState>* out_state,
                             std::string* err_msg,
                             FinalizeFailureInfo* out_failure = nullptr) {
    if (!meta || !out_state) {
        if (err_msg) *err_msg = "invalid args for ensure_active_mpu_state";
        return false;
    }

    if (auto existing = find_active_mpu_state(mpu_ctx, meta_offset)) {
        uint64_t materialized_base_size = 0;
        const bool materialized_base_ready =
            load_materialized_base_object_size(meta, &materialized_base_size);
        if (!materialized_base_ready) {
            bool remote_ready = false;
            uint64_t remote_size = 0;
            std::string probe_err;
            if (!probe_remote_base_object_ready(
                    s3_client,
                    bucket_name,
                    existing->key,
                    existing,
                    reason_tag,
                    &remote_ready,
                    &remote_size,
                    &probe_err,
                    out_failure)) {
                if (err_msg) *err_msg = probe_err;
                return false;
            }
        }
        std::lock_guard<std::mutex> guard(existing->mutex);
        existing->file_size = std::max<uint64_t>(existing->file_size, meta->file_size);
        if (materialized_base_ready) {
            existing->base_object_ready.store(true, std::memory_order_release);
            existing->base_object_probe_attempted = true;
            existing->base_object_size = materialized_base_size;
            std::cout << "[ProbeFlip] materialized-base flip: file="
                      << (meta ? meta->filename : "<unknown>")
                      << " bucket=" << bucket_name
                      << " meta_offset=" << meta_offset
                      << " base_object_size=" << materialized_base_size
                      << std::endl;
        }
        existing->bench_q3.retry_max = std::max(existing->bench_q3.retry_max, bench_q3_retry_max());
        if (!ensure_part_trackers_unlocked(
                *existing,
                compute_part_count_for_file(existing->file_size, existing->part_size, err_msg),
                err_msg)) {
            existing->failed = true;
            if (err_msg) existing->error_message = *err_msg;
            return false;
        }
        *out_state = existing;
        return true;
    }

    Aws::S3::Model::CreateMultipartUploadRequest create_req;
    create_req.SetBucket(bucket_name.c_str());
    const Aws::String key_name = key_from_meta(meta);
    create_req.SetKey(key_name);

    if (!verify_network_call_outside_allocator_lock(reason_tag, "CreateMultipartUpload")) {
        if (err_msg) {
            *err_msg = "CreateMultipartUpload blocked by allocator_lock guard";
        }
        set_finalize_failure_info(
            out_failure,
            FinalizeFailureClass::GENERAL,
            false,
            err_msg ? *err_msg : "CreateMultipartUpload blocked by allocator_lock guard");
        return false;
    }

    if (bench_q3_counters) {
        bench_q3_counters->create_multipart_upload_requests++;
        bench_q3_counters->retry_max = std::max(bench_q3_counters->retry_max, bench_q3_retry_max());
    }

    const auto create_outcome = s3_client.CreateMultipartUpload(create_req);
    if (!create_outcome.IsSuccess()) {
        if (err_msg) {
            *err_msg = "CreateMultipartUpload failed: " + create_outcome.GetError().GetMessage();
        }
        set_finalize_failure_info(
            out_failure,
            FinalizeFailureClass::GENERAL,
            s3_request_error_is_retryable(
                static_cast<int>(create_outcome.GetError().GetResponseCode()),
                create_outcome.GetError().GetExceptionName(),
                create_outcome.GetError().GetMessage()),
            err_msg ? *err_msg : "CreateMultipartUpload failed",
            0,
            0,
            0,
            static_cast<int>(create_outcome.GetError().GetResponseCode()));
        return false;
    }

    auto state = std::make_shared<MPUState>();
    state->meta_offset = meta_offset;
    state->key = key_name;
    state->upload_id = create_outcome.GetResult().GetUploadId();
    state->file_size = meta->file_size;
    state->part_size = part_size;
    uint64_t materialized_base_size = 0;
    const bool materialized_base_ready =
        load_materialized_base_object_size(meta, &materialized_base_size);
    state->base_object_size = materialized_base_ready ? materialized_base_size : 0;
    state->base_object_ready.store(materialized_base_ready, std::memory_order_release);
    state->base_object_probe_attempted = materialized_base_ready;
    state->bench_q3.retry_max = bench_q3_retry_max();
    if (bench_q3_counters) {
        state->bench_q3 = *bench_q3_counters;
    }

    if (!state->base_object_ready.load(std::memory_order_acquire)) {
        bool remote_ready = false;
        uint64_t remote_size = 0;
        std::string probe_err;
        if (!probe_remote_base_object_ready(
                s3_client,
                bucket_name,
                state->key,
                state,
                reason_tag,
                &remote_ready,
                &remote_size,
                &probe_err,
                out_failure)) {
            if (err_msg) *err_msg = probe_err;
            return false;
        }
    }

    const uint32_t part_count = compute_part_count_for_file(meta->file_size, part_size, err_msg);
    {
        std::lock_guard<std::mutex> guard(state->mutex);
        if (!ensure_part_trackers_unlocked(*state, part_count, err_msg)) {
            state->failed = true;
            if (err_msg) state->error_message = *err_msg;
            return false;
        }
    }

    {
        std::lock_guard<std::mutex> guard(mpu_ctx.active_states_mutex);
        mpu_ctx.active_states[meta_offset] = state;
    }

    *out_state = state;
    return true;
}

bool collect_dirty_part_plans(SharedMemoryManager& shm,
                              const SuperBlock* sb,
                              FileMeta* meta,
                              uint64_t part_size,
                              bool allow_sub_min_tail_part,
                              bool include_clean_parts,
                              std::vector<DirtyPartPlan>& out_plans,
                              std::string* err_msg) {
    out_plans.clear();
    if (!meta || meta->file_size == 0) {
        return true;
    }
    if (part_size == 0) {
        if (err_msg) *err_msg = "part size is zero while scanning dirty plans";
        return false;
    }

    std::unordered_map<uint32_t, size_t> plan_index_by_part;
    if (include_clean_parts) {
        const uint32_t required_parts = compute_part_count_for_file(meta->file_size, part_size, err_msg);
        if (required_parts == 0 && meta->file_size > 0) {
            return false;
        }
        for (uint32_t part_number = 1; part_number <= required_parts; ++part_number) {
            const uint64_t part_offset = static_cast<uint64_t>(part_number - 1) * part_size;
            const uint64_t remain = meta->file_size - part_offset;
            const uint64_t this_part_size = std::min<uint64_t>(part_size, remain);
            if (this_part_size < kS3MultipartMinPartSize && !allow_sub_min_tail_part) {
                continue;
            }
            plan_index_by_part.emplace(part_number, out_plans.size());
            out_plans.push_back(DirtyPartPlan{
                .part_number = part_number,
                .part_offset = part_offset,
                .part_size = this_part_size,
                .logical_dirty_bytes = 0,
                .dirty_pages = {}
            });
        }
    }
    if (meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
        return true;
    }

    const size_t page_size = TachyonConfig::Get().page_size;

    SuperBlock* sb_mut = static_cast<SuperBlock*>(shm.get_base());
    WorkerAllocatorLockGuard guard(sb_mut->allocator_lock);

    uint32_t current = meta->first_page_offset;
    size_t hop_count = 0;
    while (current != TachyonConfig::NULL_OFFSET) {
        if (++hop_count > sb->total_pages + 1) {
            if (err_msg) *err_msg = "page chain loop detected while scanning dirty MPU plans";
            return false;
        }
        if (!is_valid_page_offset(sb, current)) {
            if (err_msg) *err_msg = "invalid page offset while scanning dirty MPU plans";
            return false;
        }

        Page* page = reinterpret_cast<Page*>(shm.get_ptr(current));
        current = page->next_offset;

        if (!page_has_unflushed_writes(page)) {
            continue;
        }
        if (page->state.load(std::memory_order_acquire) != PageState::READY) {
            continue;
        }
        if (page->file_offset >= meta->file_size) {
            continue;
        }

        const uint64_t part_idx64 = page->file_offset / part_size;
        if (part_idx64 > UINT32_MAX) {
            if (err_msg) *err_msg = "part index overflow while scanning dirty MPU plans";
            return false;
        }
        const uint32_t part_number = static_cast<uint32_t>(part_idx64 + 1);
        if (part_number > 10000) {
            if (err_msg) *err_msg = "part number exceeds S3 MPU limits";
            return false;
        }

        size_t plan_idx = 0;
        auto it = plan_index_by_part.find(part_number);
        if (it == plan_index_by_part.end()) {
            const uint64_t part_offset = static_cast<uint64_t>(part_number - 1) * part_size;
            const uint64_t remain = meta->file_size - part_offset;
            const uint64_t this_part_size = std::min<uint64_t>(part_size, remain);
            if (this_part_size < kS3MultipartMinPartSize && !allow_sub_min_tail_part) {
                continue;
            }
            out_plans.push_back(DirtyPartPlan{
                .part_number = part_number,
                .part_offset = part_offset,
                .part_size = this_part_size,
                .logical_dirty_bytes = 0,
                .dirty_pages = {}
            });
            plan_idx = out_plans.size() - 1;
            plan_index_by_part.emplace(part_number, plan_idx);
        } else {
            plan_idx = it->second;
        }
        out_plans[plan_idx].logical_dirty_bytes += logical_bytes_for_page(meta, page, page_size);
        out_plans[plan_idx].dirty_pages.push_back(DirtyPageCommitInfo{
            .page_offset = static_cast<uint32_t>(shm.get_offset(page)),
            .write_epoch = page->write_epoch.load(std::memory_order_acquire)
        });
    }

    std::sort(
        out_plans.begin(),
        out_plans.end(),
        [](const DirtyPartPlan& a, const DirtyPartPlan& b) {
            return a.part_number < b.part_number;
        });

    return true;
}

void mark_uploaded_pages_clean(SharedMemoryManager& shm,
                               const SuperBlock* sb,
                               const std::vector<DirtyPageCommitInfo>& dirty_pages) {
    if (dirty_pages.empty()) {
        return;
    }

    SuperBlock* sb_mut = static_cast<SuperBlock*>(shm.get_base());
    WorkerAllocatorLockGuard guard(sb_mut->allocator_lock);
    for (const DirtyPageCommitInfo& info : dirty_pages) {
        const uint32_t page_offset = info.page_offset;
        if (!is_valid_page_offset(sb, page_offset)) {
            std::cerr << "[Worker] CRITICAL: Invalid page offset while marking uploaded pages clean: "
                      << page_offset << std::endl;
#ifndef NDEBUG
            std::abort();
#endif
            continue;
        }
        Page* page = reinterpret_cast<Page*>(shm.get_ptr(page_offset));
        uint32_t expected = info.write_epoch;
        if (!page->write_epoch.compare_exchange_strong(
                expected,
                expected,
                std::memory_order_acq_rel,
                std::memory_order_acquire)) {
            continue;
        }

        uint32_t committed = page->committed_epoch.load(std::memory_order_acquire);
        while (committed < info.write_epoch) {
            if (page->committed_epoch.compare_exchange_weak(
                    committed,
                    info.write_epoch,
                    std::memory_order_acq_rel,
                    std::memory_order_acquire)) {
                break;
            }
        }
    }
}

size_t enqueue_dirty_part_tasks(BackgroundFlushPool* mpu_part_pool,
                                uint32_t meta_offset,
                                const std::shared_ptr<MPUState>& state,
                                const std::vector<DirtyPartPlan>& plans) {
    if (!mpu_part_pool || !state) {
        return 0;
    }

    size_t scheduled = 0;
    for (const auto& plan : plans) {
        bool should_submit = false;
        {
            std::lock_guard<std::mutex> guard(state->mutex);
            if (state->failed) {
                break;
            }
            std::string part_count_err;
            if (plan.part_number == 0 ||
                !ensure_part_trackers_unlocked(*state, plan.part_number, &part_count_err)) {
                state->failed = true;
                state->error_message = part_count_err.empty()
                    ? "invalid part number while scheduling dirty MPU plans"
                    : part_count_err;
                break;
            }

            const size_t idx = static_cast<size_t>(plan.part_number - 1);
            if (state->inflight_parts[idx]) {
                continue;
            }

            state->inflight_parts[idx] = true;
            state->pending_parts++;
            state->bench_q3.logical_dirty_bytes += plan.logical_dirty_bytes;
            should_submit = true;
        }

        if (!should_submit) {
            continue;
        }

        PageFlushTask task;
        task.kind = FlushTaskKind::MPU_UPLOAD_PART;
        task.page_offset = plan.part_number;  // dedupe by part number
        task.meta_offset = meta_offset;
        task.mpu_state = state;
        task.part_number = plan.part_number;
        task.part_offset = plan.part_offset;
        task.part_size = plan.part_size;
        task.dirty_pages_for_commit = plan.dirty_pages;

        if (mpu_part_pool->submit(task) != FlushTaskSubmitResult::ACCEPTED) {
            std::lock_guard<std::mutex> guard(state->mutex);
            const size_t idx = static_cast<size_t>(plan.part_number - 1);
            state->inflight_parts[idx] = false;
            if (state->pending_parts == 0) {
                std::cerr << "[Worker] CRITICAL: pending_parts underflow while reverting unscheduled MPU task."
                          << std::endl;
#ifndef NDEBUG
                std::abort();
#endif
            } else {
                state->pending_parts--;
            }
            if (state->bench_q3.logical_dirty_bytes >= plan.logical_dirty_bytes) {
                state->bench_q3.logical_dirty_bytes -= plan.logical_dirty_bytes;
            } else {
                state->bench_q3.logical_dirty_bytes = 0;
            }
            continue;
        }

        scheduled++;
    }

    return scheduled;
}

void finish_mpu_part_task(const std::shared_ptr<MPUState>& state,
                          uint32_t part_number,
                          bool success,
                          const Aws::String& etag,
                          uint64_t uploaded_part_size,
                          const std::string& error_message,
                          MPUPartFailureDisposition failure_disposition,
                          const FinalizeFailureInfo* failure_info = nullptr);
void handle_mpu_upload_part(Aws::S3::S3Client& s3_client,
                            SharedMemoryManager& shm,
                            const SuperBlock* sb,
                            const std::string& bucket_name,
                            const PageFlushTask& task);
bool wait_for_all_mpu_parts(const std::shared_ptr<MPUState>& state, std::string* err_msg);

struct MissingFinalizePart {
    uint32_t part_number = 0;
    uint64_t part_offset = 0;
    uint64_t part_size = 0;
};

bool collect_missing_finalize_parts(const FileMeta* meta,
                                    const std::shared_ptr<MPUState>& state,
                                    std::vector<MissingFinalizePart>* out_parts,
                                    std::string* err_msg) {
    if (!meta || !state || !out_parts) {
        if (err_msg) *err_msg = "invalid args while collecting missing finalize parts";
        return false;
    }

    out_parts->clear();
    const uint32_t required_parts = compute_part_count_for_file(meta->file_size, state->part_size, err_msg);
    if (required_parts == 0) {
        return meta->file_size == 0;
    }

    std::lock_guard<std::mutex> guard(state->mutex);
    if (!ensure_part_trackers_unlocked(*state, required_parts, err_msg)) {
        return false;
    }

    for (uint32_t part_number = 1; part_number <= required_parts; ++part_number) {
        const size_t idx = static_cast<size_t>(part_number - 1);
        if (!state->etags_by_part[idx].empty()) {
            continue;
        }
        const uint64_t part_offset = static_cast<uint64_t>(part_number - 1) * state->part_size;
        const uint64_t remain = meta->file_size - part_offset;
        out_parts->push_back(MissingFinalizePart{
            .part_number = part_number,
            .part_offset = part_offset,
            .part_size = std::min<uint64_t>(state->part_size, remain)
        });
    }

    return true;
}

void maybe_notify_backpressure_gate_open(SuperBlock* sb,
                                         MPURuntimeContext* mpu_ctx,
                                         const char* source_tag);
bool is_low_value_page_for_eviction(const FileMeta* meta, uint32_t page_idx);
uint32_t worker_eviction_batch_pages();
uint32_t target_free_pages_for_adaptive_eviction(const SuperBlock* sb, uint32_t total_pages);

bool page_range_fully_within_uploaded_part(uint64_t file_offset,
                                           uint64_t data_len,
                                           uint64_t part_size,
                                           uint64_t file_size,
                                           const std::vector<bool>& committed_parts,
                                           bool preserve_partial_tail_part) {
    if (part_size == 0 || data_len == 0 || committed_parts.empty()) {
        return false;
    }

    const uint64_t range_end = file_offset + data_len - 1;
    const uint64_t first_part_idx = file_offset / part_size;
    const uint64_t last_part_idx = range_end / part_size;
    if (first_part_idx != last_part_idx) {
        return false;
    }
    if (first_part_idx >= committed_parts.size()) {
        return false;
    }
    if (!committed_parts[static_cast<size_t>(first_part_idx)]) {
        return false;
    }
    if (preserve_partial_tail_part && file_size > 0) {
        const uint64_t tail_part_size = file_size % part_size;
        if (tail_part_size != 0) {
            const uint64_t tail_part_idx = (file_size - 1) / part_size;
            if (first_part_idx == tail_part_idx) {
                return false;
            }
        }
    }
    return true;
}

bool page_range_overlaps_uploaded_part(uint64_t file_offset,
                                       uint64_t data_len,
                                       uint64_t part_size,
                                       const std::vector<bool>& committed_parts) {
    if (part_size == 0 || data_len == 0 || committed_parts.empty()) {
        return false;
    }
    if (file_offset > (std::numeric_limits<uint64_t>::max() - data_len)) {
        return true;
    }

    const uint64_t range_end = file_offset + data_len - 1;
    const uint64_t first_part_idx = file_offset / part_size;
    const uint64_t last_part_idx = range_end / part_size;
    if (first_part_idx >= committed_parts.size()) {
        return false;
    }

    const uint64_t last_in_bounds =
        std::min<uint64_t>(last_part_idx, static_cast<uint64_t>(committed_parts.size() - 1));
    for (uint64_t idx = first_part_idx; idx <= last_in_bounds; ++idx) {
        if (committed_parts[static_cast<size_t>(idx)]) {
            return true;
        }
    }
    return false;
}

struct ActiveMPUReclaimSnapshot {
    bool has_state = false;
    uint64_t part_size = 0;
    std::vector<bool> committed_parts;
};

ActiveMPUReclaimSnapshot snapshot_active_mpu_reclaim_state(const std::shared_ptr<MPUState>& state) {
    ActiveMPUReclaimSnapshot snapshot;
    if (!state) {
        return snapshot;
    }

    snapshot.has_state = true;
    std::lock_guard<std::mutex> guard(state->mutex);
    snapshot.part_size = state->part_size;
    snapshot.committed_parts = state->committed_parts;
    return snapshot;
}

bool page_is_runtime_evictable_with_active_mpu(const Page* page,
                                               const ActiveMPUReclaimSnapshot& snapshot) {
    if (!page) {
        return false;
    }
    const bool overlaps_uploaded_part = page_range_overlaps_uploaded_part(
        page->file_offset,
        std::max<uint64_t>(1, page->data_len),
        snapshot.part_size,
        snapshot.committed_parts);
    return tachyon::worker::active_mpu_page_runtime_evictable({
        .active_mpu_present = snapshot.has_state,
        .overlaps_uploaded_part = overlaps_uploaded_part,
    });
}

struct ActiveMPUPressureSnapshot {
    bool has_state = false;
    bool has_inflight_parts = false;
    uint32_t pending_parts = 0;
};

ActiveMPUPressureSnapshot snapshot_active_mpu_pressure_state(const std::shared_ptr<MPUState>& state) {
    ActiveMPUPressureSnapshot snapshot;
    if (!state) {
        return snapshot;
    }

    snapshot.has_state = true;
    std::lock_guard<std::mutex> guard(state->mutex);
    snapshot.pending_parts = state->pending_parts;
    snapshot.has_inflight_parts = std::any_of(
        state->inflight_parts.begin(),
        state->inflight_parts.end(),
        [](bool inflight) { return inflight; });
    return snapshot;
}

bool active_mpu_needs_pressure_finalize(const ActiveMPUPressureSnapshot& snapshot) {
    return snapshot.has_state &&
           tachyon::worker::active_mpu_can_force_finalize_under_pressure({
               .gate_throttled = true,
               .allow_pending_mpu_work = true,
               .has_pending_mpu_part_work = snapshot.pending_parts > 0 || snapshot.has_inflight_parts,
               .has_inflight_parts = snapshot.has_inflight_parts,
               .pending_parts = snapshot.pending_parts,
               .pinned_pages = 0,
           });
}

uint32_t reclaim_uploaded_clean_pages_for_uploaded_state(SharedMemoryManager& shm,
                                                         const SuperBlock* sb,
                                                         FileMeta* meta,
                                                         const std::shared_ptr<MPUState>& state,
                                                         bool preserve_partial_tail_part,
                                                         uint32_t max_reclaim_pages,
                                                         bool low_value_only) {
    if (!meta || !state || !sb || meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
        return 0;
    }
    if (max_reclaim_pages == 0) {
        return 0;
    }

    uint64_t part_size = 0;
    std::vector<bool> committed_parts;
    {
        std::lock_guard<std::mutex> guard(state->mutex);
        part_size = state->part_size;
        committed_parts = state->committed_parts;
    }
    if (part_size == 0 || committed_parts.empty()) {
        return 0;
    }

    PageAllocator allocator(shm.get_base());
    SuperBlock* sb_mut = static_cast<SuperBlock*>(shm.get_base());
    uint32_t reclaimed = 0;
    const uint64_t page_size = static_cast<uint64_t>(TachyonConfig::Get().page_size);
    WorkerAllocatorLockGuard guard(sb_mut->allocator_lock);

    uint32_t prev = TachyonConfig::NULL_OFFSET;
    uint32_t current = meta->first_page_offset;
    size_t hop_count = 0;
    while (current != TachyonConfig::NULL_OFFSET) {
        if (++hop_count > sb->total_pages + 1) {
            std::cerr << "[Upload][FILE_CLOSE] CRITICAL: Page chain loop detected while reclaiming uploaded clean pages."
                      << std::endl;
#ifndef NDEBUG
            std::abort();
#endif
            break;
        }
        if (!is_valid_page_offset(sb, current)) {
            std::cerr << "[Upload][FILE_CLOSE] CRITICAL: Invalid page offset while reclaiming uploaded clean pages: "
                      << current << std::endl;
#ifndef NDEBUG
            std::abort();
#endif
            break;
        }

        Page* page = reinterpret_cast<Page*>(shm.get_ptr(current));
        const uint32_t next = page->next_offset;
        const PageState page_state = page->state.load(std::memory_order_acquire);
        const uint32_t pin_count = page->pin_count.load(std::memory_order_acquire);
        const uint32_t page_idx = static_cast<uint32_t>(page->file_offset / page_size);
        const bool can_reclaim = (page_state == PageState::READY) &&
                                 !page_has_unflushed_writes(page) &&
                                 (pin_count == 0) &&
                                 (!low_value_only || is_low_value_page_for_eviction(meta, page_idx)) &&
                                 page_range_fully_within_uploaded_part(
                                     page->file_offset,
                                     std::max<uint64_t>(1, page->data_len),
                                     part_size,
                                     meta->file_size,
                                     committed_parts,
                                     preserve_partial_tail_part);
        if (!can_reclaim) {
            prev = current;
            current = next;
            continue;
        }

        if (prev == TachyonConfig::NULL_OFFSET) {
            meta->first_page_offset = next;
        } else {
            Page* prev_page = reinterpret_cast<Page*>(shm.get_ptr(prev));
            prev_page->next_offset = next;
        }
        if (meta->last_page_offset == current) {
            meta->last_page_offset = prev;
        }
        allocator.deallocate_under_lock(current);
        reclaimed++;
        if (reclaimed >= max_reclaim_pages) {
            current = next;
            break;
        }
        current = next;
    }

    if (meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
        meta->last_page_offset = TachyonConfig::NULL_OFFSET;
    }
    return reclaimed;
}

bool reserve_sync_finalize_part_task(const std::shared_ptr<MPUState>& state,
                                     uint32_t part_number,
                                     std::string* err_msg) {
    if (!state || part_number == 0) {
        if (err_msg) *err_msg = "invalid args while reserving finalize part task";
        return false;
    }

    std::lock_guard<std::mutex> guard(state->mutex);
    std::string part_count_err;
    if (!ensure_part_trackers_unlocked(*state, part_number, &part_count_err)) {
        state->failed = true;
        state->error_message = part_count_err;
        if (err_msg) *err_msg = part_count_err;
        return false;
    }

    const size_t idx = static_cast<size_t>(part_number - 1);
    if (!state->etags_by_part[idx].empty()) {
        return true;
    }
    if (state->inflight_parts[idx]) {
        if (err_msg) *err_msg = "part already inflight while reserving finalize part task";
        return false;
    }

    state->inflight_parts[idx] = true;
    state->pending_parts++;
    return true;
}

bool upload_missing_finalize_part_from_resident(Aws::S3::S3Client& s3_client,
                                                SharedMemoryManager& shm,
                                                const SuperBlock* sb,
                                                const std::string& bucket_name,
                                                const std::shared_ptr<MPUState>& state,
                                                uint32_t meta_offset,
                                                uint32_t part_number,
                                                uint64_t part_offset,
                                                uint64_t part_size,
                                                std::string* err_msg,
                                                FinalizeFailureInfo* failure_info) {
    if (!reserve_sync_finalize_part_task(state, part_number, err_msg)) {
        set_finalize_failure_info(
            failure_info,
            FinalizeFailureClass::GENERAL,
            false,
            err_msg ? *err_msg : "failed to reserve finalize resident-upload task",
            part_number,
            part_offset,
            part_size);
        return false;
    }

    PageFlushTask task;
    task.kind = FlushTaskKind::MPU_UPLOAD_PART;
    task.page_offset = part_number;
    task.meta_offset = meta_offset;
    task.mpu_state = state;
    task.part_number = part_number;
    task.part_offset = part_offset;
    task.part_size = part_size;
    handle_mpu_upload_part(s3_client, shm, sb, bucket_name, task);
    if (!wait_for_all_mpu_parts(state, err_msg)) {
        FinalizeFailureInfo resident_failure = snapshot_mpu_state_failure_info(state);
        if (resident_failure.has_failure()) {
            resident_failure.failure_class = FinalizeFailureClass::GENERAL;
            resident_failure.part_number = part_number;
            resident_failure.part_offset = part_offset;
            resident_failure.part_size = part_size;
            if (failure_info) {
                *failure_info = resident_failure;
            }
        } else {
            set_finalize_failure_info(
                failure_info,
                FinalizeFailureClass::GENERAL,
                false,
                err_msg ? *err_msg : "resident finalize upload failed",
                part_number,
                part_offset,
                part_size);
        }
        return false;
    }
    return true;
}

bool s3_request_error_is_retryable(int http_code,
                                   const std::string& exception_name,
                                   const std::string& error_message) {
    if (http_code == 408 || http_code == 429 ||
        http_code == 500 || http_code == 502 ||
        http_code == 503 || http_code == 504) {
        return true;
    }

    const std::string combined =
        tachyon::worker::remote_base_fetch_guard_lowercase_copy(exception_name + " " + error_message);
    return combined.find("timeout") != std::string::npos ||
           combined.find("throttl") != std::string::npos ||
           combined.find("slowdown") != std::string::npos ||
           combined.find("internal error") != std::string::npos ||
           combined.find("temporar") != std::string::npos ||
           combined.find("service unavailable") != std::string::npos;
}

bool upload_part_copy_error_is_retryable(int http_code,
                                         const std::string& exception_name,
                                         const std::string& error_message) {
    return s3_request_error_is_retryable(http_code, exception_name, error_message);
}

bool finalize_errno_is_retryable(int error_code) {
    return error_code == EAGAIN ||
           error_code == EBUSY ||
           error_code == EINTR ||
           error_code == ETIMEDOUT;
}

bool upload_missing_finalize_part_from_remote_copy(Aws::S3::S3Client& s3_client,
                                                   const std::string& bucket_name,
                                                   const std::shared_ptr<MPUState>& state,
                                                   uint32_t part_number,
                                                   uint64_t part_offset,
                                                   uint64_t part_size,
                                                   const char* reason_tag,
                                                   std::string* err_msg,
                                                   FinalizeFailureInfo* failure_info) {
    set_finalize_failure_info(
        failure_info,
        FinalizeFailureClass::GENERAL,
        false,
        std::string(),
        part_number,
        part_offset,
        part_size);

    if (!reserve_sync_finalize_part_task(state, part_number, err_msg)) {
        set_finalize_failure_info(
            failure_info,
            FinalizeFailureClass::GENERAL,
            false,
            err_msg ? *err_msg : "failed to reserve finalize remote-copy task",
            part_number,
            part_offset,
            part_size);
        return false;
    }

    Aws::S3::Model::UploadPartCopyRequest request;
    request.SetBucket(bucket_name.c_str());
    request.SetKey(state->key);
    request.SetUploadId(state->upload_id);
    request.SetPartNumber(static_cast<int>(part_number));

    Aws::String copy_source(bucket_name.c_str());
    copy_source += "/";
    copy_source += state->key;
    request.SetCopySource(copy_source);

    std::ostringstream range_stream;
    range_stream << "bytes=" << part_offset << "-" << (part_offset + part_size - 1);
    request.SetCopySourceRange(range_stream.str().c_str());

    if (!verify_network_call_outside_allocator_lock(reason_tag, "UploadPartCopy")) {
        const std::string copy_err = "UploadPartCopy blocked by allocator_lock guard";
        finish_mpu_part_task(
            state,
            part_number,
            false,
            Aws::String(),
            0,
            copy_err,
            MPUPartFailureDisposition::STICKY_FATAL
        );
        if (err_msg) {
            *err_msg = copy_err;
        }
        set_finalize_failure_info(
            failure_info,
            FinalizeFailureClass::GENERAL,
            false,
            copy_err,
            part_number,
            part_offset,
            part_size);
        return false;
    }

    const int retry_limit = std::max(1, g_worker_runtime_tuning.upload_retry_count.value);
    const int retry_base_delay_ms = std::max(0, g_worker_runtime_tuning.upload_retry_base_delay_ms.value);
    std::string copy_err;
    int last_http_code = 0;
    bool last_retryable = false;
    int attempts_performed = 0;
    for (int attempt = 0; attempt < retry_limit; ++attempt) {
        attempts_performed = attempt + 1;
        if (attempt > 0 && retry_base_delay_ms > 0) {
            const int backoff_shift = std::min(attempt - 1, 20);
            const uint64_t scaled_delay_ms =
                static_cast<uint64_t>(retry_base_delay_ms) * (1ULL << backoff_shift);
            const int backoff_ms = static_cast<int>(std::min<uint64_t>(
                scaled_delay_ms,
                static_cast<uint64_t>(std::numeric_limits<int>::max())));
            std::this_thread::sleep_for(std::chrono::milliseconds(backoff_ms));
        }

        {
            std::lock_guard<std::mutex> guard(state->mutex);
            state->bench_q3.upload_part_requests++;
        }

        const auto outcome = s3_client.UploadPartCopy(request);
        if (outcome.IsSuccess()) {
            if (attempt > 0) {
                std::lock_guard<std::mutex> guard(state->mutex);
                state->bench_q3.retries_triggered =
                    std::max(state->bench_q3.retries_triggered, attempt);
            }
            finish_mpu_part_task(
                state,
                part_number,
                true,
                outcome.GetResult().GetCopyPartResult().GetETag(),
                part_size,
                std::string(),
                MPUPartFailureDisposition::STICKY_FATAL
            );
            return wait_for_all_mpu_parts(state, err_msg);
        }

        const auto& error = outcome.GetError();
        last_http_code = static_cast<int>(error.GetResponseCode());
        last_retryable = upload_part_copy_error_is_retryable(
            last_http_code,
            error.GetExceptionName(),
            error.GetMessage());
        copy_err = "UploadPartCopy failed: " + error.GetMessage();
        if (!last_retryable || attempt + 1 >= retry_limit) {
            break;
        }
    }

    finish_mpu_part_task(
        state,
        part_number,
        false,
        Aws::String(),
        0,
        copy_err,
        last_retryable
            ? MPUPartFailureDisposition::RETRYABLE_ATTEMPT
            : MPUPartFailureDisposition::STICKY_FATAL
    );
    if (err_msg) {
        *err_msg = copy_err;
    }
    if (attempts_performed > 1) {
        std::lock_guard<std::mutex> guard(state->mutex);
        state->bench_q3.retries_triggered =
            std::max(state->bench_q3.retries_triggered, attempts_performed - 1);
    }
    set_finalize_failure_info(
        failure_info,
        FinalizeFailureClass::GENERAL,
        last_retryable,
        copy_err,
        part_number,
        part_offset,
        part_size,
        last_http_code);
    if (last_retryable) {
        return false;
    }

    return wait_for_all_mpu_parts(state, err_msg);
}

bool remote_base_object_covers_range(uint64_t remote_base_object_size,
                                     uint64_t range_start,
                                     uint64_t range_size) {
    if (range_size == 0) {
        return true;
    }
    if (range_start >= remote_base_object_size) {
        return false;
    }
    return range_size <= (remote_base_object_size - range_start);
}

void finish_mpu_part_task(const std::shared_ptr<MPUState>& state,
                          uint32_t part_number,
                          bool success,
                          const Aws::String& etag,
                          uint64_t uploaded_part_size,
                          const std::string& error_message,
                          MPUPartFailureDisposition failure_disposition,
                          const FinalizeFailureInfo* failure_info) {
    if (!state) {
        return;
    }

    {
        std::lock_guard<std::mutex> guard(state->mutex);
        if (part_number == 0 ||
            part_number > state->etags_by_part.size() ||
            part_number > state->inflight_parts.size() ||
            part_number > state->uploaded_part_sizes.size()) {
            if (!state->failed) {
                state->failed = true;
                state->error_message = "invalid MPU part number while finishing part task";
                if (failure_info && failure_info->has_failure() &&
                    should_persist_finalize_failure_info(*failure_info)) {
                    state->last_failure_info = *failure_info;
                }
            }
        } else {
            const size_t idx = static_cast<size_t>(part_number - 1);
            state->inflight_parts[idx] = false;
            if (success) {
                state->etags_by_part[idx] = etag;
                state->committed_parts[idx] = true;
                state->uploaded_part_sizes[idx] = uploaded_part_size;
                state->successful_upload_parts++;
                state->successful_upload_bytes += uploaded_part_size;
            } else if (failure_disposition == MPUPartFailureDisposition::STICKY_FATAL &&
                       !state->failed) {
                state->failed = true;
                state->error_message = error_message.empty()
                    ? "MPU part task failed"
                    : error_message;
                if (failure_info && failure_info->has_failure() &&
                    should_persist_finalize_failure_info(*failure_info)) {
                    state->last_failure_info = *failure_info;
                }
            } else if (state->failed && !error_message.empty() && state->error_message.empty()) {
                state->error_message = error_message;
                if (failure_info && failure_info->has_failure() &&
                    should_persist_finalize_failure_info(*failure_info) &&
                    state->last_failure_info.failure_class == FinalizeFailureClass::NONE) {
                    state->last_failure_info = *failure_info;
                }
            }
        }

        if (state->pending_parts == 0) {
            std::cerr << "[Worker] CRITICAL: pending_parts underflow while finishing MPU part task."
                      << std::endl;
#ifndef NDEBUG
            std::abort();
#endif
        } else {
            state->pending_parts--;
        }
    }
    state->cv.notify_all();
}

void handle_mpu_upload_part(Aws::S3::S3Client& s3_client,
                            SharedMemoryManager& shm,
                            const SuperBlock* sb,
                            const std::string& bucket_name,
                            const PageFlushTask& task) {
    if (task.kind != FlushTaskKind::MPU_UPLOAD_PART || !task.mpu_state) {
        return;
    }
    auto state = task.mpu_state;

    {
        std::lock_guard<std::mutex> guard(state->mutex);
        if (state->failed) {
            if (task.part_number > 0 && task.part_number <= state->inflight_parts.size()) {
                state->inflight_parts[task.part_number - 1] = false;
            }
            if (state->pending_parts == 0) {
                std::cerr << "[Worker] CRITICAL: pending_parts underflow while dropping failed MPU task."
                          << std::endl;
#ifndef NDEBUG
                std::abort();
#endif
            } else {
                state->pending_parts--;
            }
            state->cv.notify_all();
            return;
        }
    }

    FileMeta* meta = meta_from_offset(shm, sb, task.meta_offset);
    if (!meta || !meta->is_valid) {
        FinalizeFailureInfo failure_info;
        set_finalize_failure_info(
            &failure_info,
            FinalizeFailureClass::GENERAL,
            false,
            "invalid file meta while uploading MPU part",
            task.part_number,
            task.part_offset,
            task.part_size);
        finish_mpu_part_task(state, task.part_number, false, Aws::String(),
                             0,
                             failure_info.detail,
                             MPUPartFailureDisposition::STICKY_FATAL,
                             &failure_info);
        return;
    }

    std::vector<PinnedPageSnapshot> pinned_pages;
    std::vector<ScatterGatherSegment> segments;
    uint64_t remote_base_object_size = 0;
    bool remote_base_reprobe_required = false;
    {
        std::lock_guard<std::mutex> guard(state->mutex);
        remote_base_object_size = state->base_object_ready.load(std::memory_order_acquire)
            ? state->base_object_size
            : 0;
        remote_base_reprobe_required = state->remote_base_reprobe_required;
    }
    if (remote_base_reprobe_required && remote_base_object_size == 0) {
        const int reprobe_delay_ms =
            std::max(0, g_worker_runtime_tuning.upload_retry_base_delay_ms.value);
        if (reprobe_delay_ms > 0) {
            std::this_thread::sleep_for(std::chrono::milliseconds(reprobe_delay_ms));
        }
        bool remote_base_ready = false;
        uint64_t reprobed_remote_base_size = 0;
        std::string probe_err;
        FinalizeFailureInfo probe_failure_info;
        if (!probe_remote_base_object_ready(
                s3_client,
                bucket_name,
                state->key,
                state,
                "MPU_PART",
                &remote_base_ready,
                &reprobed_remote_base_size,
                &probe_err,
                &probe_failure_info)) {
            finish_mpu_part_task(
                state,
                task.part_number,
                false,
                Aws::String(),
                0,
                probe_err,
                probe_failure_info.retryable
                    ? MPUPartFailureDisposition::RETRYABLE_ATTEMPT
                    : MPUPartFailureDisposition::STICKY_FATAL,
                &probe_failure_info);
            return;
        }
        remote_base_object_size = remote_base_ready ? reprobed_remote_base_size : 0;
    }
    std::string payload_err;
    FinalizeFailureInfo payload_failure_info;
    if (!build_upload_part_segments(
            s3_client,
            shm,
            sb,
            bucket_name,
            state->key,
            meta,
            task.part_offset,
            task.part_size,
            remote_base_object_size,
            remote_base_reprobe_required,
            pinned_pages,
            segments,
            &payload_err,
            &payload_failure_info)) {
        FinalizeFailureInfo failure_info = payload_failure_info;
        if (!failure_info.has_failure()) {
            set_finalize_failure_info(
                &failure_info,
                FinalizeFailureClass::GENERAL,
                false,
                "failed to build MPU part scatter-gather segments: " + payload_err,
                task.part_number,
                task.part_offset,
                task.part_size);
        } else {
            failure_info.part_number = task.part_number;
            failure_info.part_offset = task.part_offset;
            failure_info.part_size = task.part_size;
            if (failure_info.detail.empty()) {
                failure_info.detail = "failed to build MPU part scatter-gather segments: " + payload_err;
            }
        }
        if (failure_info.failure_class == FinalizeFailureClass::REMOTE_BASE_PROBE &&
            failure_info.retryable) {
            std::lock_guard<std::mutex> guard(state->mutex);
            state->base_object_ready.store(false, std::memory_order_release);
            state->base_object_probe_attempted = false;
            state->base_object_size = 0;
            state->remote_base_reprobe_required = true;
            state->last_failure_info = failure_info;
        }
        finish_mpu_part_task(state, task.part_number, false, Aws::String(),
                             0,
                             failure_info.detail,
                             (failure_info.failure_class == FinalizeFailureClass::REMOTE_BASE_PROBE &&
                              failure_info.retryable)
                                 ? MPUPartFailureDisposition::RETRYABLE_ATTEMPT
                                 : MPUPartFailureDisposition::STICKY_FATAL,
                              &failure_info);
        return;
    }

    std::shared_ptr<std::vector<char>> staged_payload;
    if (!materialize_upload_segments(segments, task.part_size, &staged_payload, &payload_err)) {
        FinalizeFailureInfo failure_info;
        set_finalize_failure_info(
            &failure_info,
            FinalizeFailureClass::GENERAL,
            false,
            "failed to materialize immutable MPU extent payload: " + payload_err,
            task.part_number,
            task.part_offset,
            task.part_size);
        finish_mpu_part_task(state,
                             task.part_number,
                             false,
                             Aws::String(),
                             0,
                             failure_info.detail,
                             MPUPartFailureDisposition::STICKY_FATAL,
                             &failure_info);
        return;
    }

    release_pinned_pages(shm, sb, pinned_pages);
    pinned_pages.clear();
    segments.clear();

    auto* extent_catalog = g_immutable_extent_catalog.load(std::memory_order_acquire);
    if (!extent_catalog) {
        FinalizeFailureInfo failure_info;
        set_finalize_failure_info(
            &failure_info,
            FinalizeFailureClass::GENERAL,
            false,
            "immutable extent catalog is not initialized",
            task.part_number,
            task.part_offset,
            task.part_size);
        finish_mpu_part_task(state,
                             task.part_number,
                             false,
                             Aws::String(),
                             0,
                             failure_info.detail,
                             MPUPartFailureDisposition::STICKY_FATAL,
                             &failure_info);
        return;
    }

    uint64_t staged_extent_id = 0;
    std::string stage_error;
    if (!extent_catalog->stage_extent(task.meta_offset,
                                      task.part_offset,
                                      task.part_offset,
                                      staged_payload->data(),
                                      staged_payload->size(),
                                      &staged_extent_id,
                                      &stage_error)) {
        FinalizeFailureInfo failure_info;
        set_finalize_failure_info(
            &failure_info,
            FinalizeFailureClass::GENERAL,
            false,
            "failed to stage immutable MPU extent: " + stage_error,
            task.part_number,
            task.part_offset,
            task.part_size);
        finish_mpu_part_task(state,
                             task.part_number,
                             false,
                             Aws::String(),
                             0,
                             failure_info.detail,
                             MPUPartFailureDisposition::STICKY_FATAL,
                             &failure_info);
        return;
    }

    tachyon::worker::ImmutableExtentView staged_extent;
    if (!extent_catalog->try_get_extent(staged_extent_id, &staged_extent) ||
        !staged_extent.payload) {
        FinalizeFailureInfo failure_info;
        set_finalize_failure_info(
            &failure_info,
            FinalizeFailureClass::GENERAL,
            false,
            "failed to materialize staged immutable extent view",
            task.part_number,
            task.part_offset,
            task.part_size);
        finish_mpu_part_task(state,
                             task.part_number,
                             false,
                             Aws::String(),
                             0,
                             failure_info.detail,
                             MPUPartFailureDisposition::STICKY_FATAL,
                             &failure_info);
        return;
    }

    if (staged_extent.record.logical_length != task.part_size) {
        FinalizeFailureInfo failure_info;
        set_finalize_failure_info(
            &failure_info,
            FinalizeFailureClass::GENERAL,
            false,
            "staged immutable extent length mismatch",
            task.part_number,
            task.part_offset,
            task.part_size);
        finish_mpu_part_task(state,
                             task.part_number,
                             false,
                             Aws::String(),
                             0,
                             failure_info.detail,
                             MPUPartFailureDisposition::STICKY_FATAL,
                             &failure_info);
        return;
    }

    const size_t staged_extent_offset = static_cast<size_t>(staged_extent.payload_offset);
    const size_t staged_extent_length = static_cast<size_t>(staged_extent.record.logical_length);
    if (staged_extent_offset > staged_extent.payload->size() ||
        staged_extent_length > staged_extent.payload->size() - staged_extent_offset) {
        FinalizeFailureInfo failure_info;
        set_finalize_failure_info(
            &failure_info,
            FinalizeFailureClass::GENERAL,
            false,
            "staged immutable extent payload bounds are invalid",
            task.part_number,
            task.part_offset,
            task.part_size);
        finish_mpu_part_task(state,
                             task.part_number,
                             false,
                             Aws::String(),
                             0,
                             failure_info.detail,
                             MPUPartFailureDisposition::STICKY_FATAL,
                             &failure_info);
        return;
    }

    bool upload_success = false;
    Aws::String upload_etag;
    std::string upload_error_message;
    FinalizeFailureInfo upload_failure_info;
    {
        Aws::S3::Model::UploadPartRequest request;
        request.SetBucket(bucket_name.c_str());
        request.SetKey(state->key);
        request.SetUploadId(state->upload_id);
        request.SetPartNumber(static_cast<int>(task.part_number));
        request.SetContentLength(static_cast<long long>(staged_extent_length));

        const char* staged_extent_data =
            staged_extent.payload->data() + staged_extent_offset;
        auto body = Aws::MakeShared<Aws::StringStream>("TachyonImmutableExtentBody");
        body->write(staged_extent_data, static_cast<std::streamsize>(staged_extent_length));
        body->seekg(0, std::ios::beg);
        request.SetBody(body);

        if (!verify_network_call_outside_allocator_lock("MPU_PART", "UploadPart")) {
            upload_error_message = "UploadPart blocked by allocator_lock guard";
            set_finalize_failure_info(
                &upload_failure_info,
                FinalizeFailureClass::GENERAL,
                false,
                upload_error_message,
                task.part_number,
                task.part_offset,
                task.part_size);
        } else {
            {
                std::lock_guard<std::mutex> guard(state->mutex);
                state->bench_q3.upload_part_requests++;
            }
            const auto outcome = s3_client.UploadPart(request);
            if (outcome.IsSuccess()) {
                upload_success = true;
                upload_etag = outcome.GetResult().GetETag();
            } else {
                upload_error_message = "UploadPart failed: " + outcome.GetError().GetMessage();
                set_finalize_failure_info(
                    &upload_failure_info,
                    FinalizeFailureClass::GENERAL,
                    s3_request_error_is_retryable(
                        static_cast<int>(outcome.GetError().GetResponseCode()),
                        outcome.GetError().GetExceptionName(),
                        outcome.GetError().GetMessage()),
                    upload_error_message,
                    task.part_number,
                    task.part_offset,
                    task.part_size,
                    static_cast<int>(outcome.GetError().GetResponseCode()));
            }
        }
    }

    if (!upload_success) {
        finish_mpu_part_task(
            state,
            task.part_number,
            false,
            Aws::String(),
            0,
            upload_error_message,
            MPUPartFailureDisposition::STICKY_FATAL,
            &upload_failure_info
        );
        return;
    }

    PerFileRWLockTable lock_table(shm.get_base());
    PerFileWriteGuard commit_guard;
    if (!acquire_per_file_write_guard(&lock_table, sb, task.meta_offset, "MPU_COMMIT", &commit_guard)) {
        FinalizeFailureInfo failure_info;
        set_finalize_failure_info(
            &failure_info,
            FinalizeFailureClass::GENERAL,
            finalize_errno_is_retryable(errno),
            std::string("failed to acquire per-file lock for commit: ") + std::strerror(errno),
            task.part_number,
            task.part_offset,
            task.part_size);
        finish_mpu_part_task(
            state,
            task.part_number,
            false,
            Aws::String(),
            0,
            failure_info.detail,
            MPUPartFailureDisposition::STICKY_FATAL,
            &failure_info
        );
        return;
    }

    mark_uploaded_pages_clean(shm, sb, task.dirty_pages_for_commit);

    finish_mpu_part_task(
        state,
        task.part_number,
        true,
        upload_etag,
        task.part_size,
        std::string(),
        MPUPartFailureDisposition::STICKY_FATAL
    );
    if (remote_base_reprobe_required && remote_base_object_size > 0) {
        std::lock_guard<std::mutex> guard(state->mutex);
        state->remote_base_reprobe_required = false;
    }
}

bool wait_for_all_mpu_parts(const std::shared_ptr<MPUState>& state, std::string* err_msg) {
    if (!state) {
        if (err_msg) *err_msg = "null MPU state";
        return false;
    }

    std::unique_lock<std::mutex> lock(state->mutex);
    state->cv.wait(lock, [&state]() { return state->pending_parts == 0; });
    if (state->failed) {
        if (err_msg) *err_msg = state->error_message;
        return false;
    }

    return true;
}

void unregister_active_mpu_state(MPURuntimeContext& mpu_ctx, uint32_t meta_offset) {
    std::lock_guard<std::mutex> guard(mpu_ctx.active_states_mutex);
    mpu_ctx.active_states.erase(meta_offset);
}

[[maybe_unused]] bool abort_mpu_upload(Aws::S3::S3Client& s3_client,
                                       const std::string& bucket_name,
                                       const std::shared_ptr<MPUState>& state,
                                       const char* reason_tag) {
    if (!state || state->upload_id.empty()) {
        return true;
    }

    Aws::S3::Model::AbortMultipartUploadRequest abort_req;
    abort_req.SetBucket(bucket_name.c_str());
    abort_req.SetKey(state->key);
    abort_req.SetUploadId(state->upload_id);

    {
        std::lock_guard<std::mutex> guard(state->mutex);
        state->bench_q3.abort_multipart_upload_requests++;
    }

    auto abort_outcome = s3_client.AbortMultipartUpload(abort_req);
    if (!abort_outcome.IsSuccess()) {
        std::cerr << "[Upload][" << reason_tag << "] AbortMultipartUpload failed for "
                  << state->key << ": " << abort_outcome.GetError().GetMessage() << std::endl;
        return false;
    }
    return true;
}

bool upload_file_to_s3(Aws::S3::S3Client& s3_client,
                       SharedMemoryManager& shm,
                       const SuperBlock* sb,
                       const std::string& bucket_name,
                       FileMeta* meta,
                       BackgroundFlushPool* mpu_part_pool,
                       MPURuntimeContext& mpu_ctx,
                       const char* reason_tag,
                       bool finalize_upload,
                       FinalizeFailureInfo* out_finalize_failure = nullptr,
                       bool* out_scheduled_dirty_work = nullptr) {
    errno = 0;
    if (out_finalize_failure) {
        *out_finalize_failure = FinalizeFailureInfo{};
    }
    if (out_scheduled_dirty_work) {
        *out_scheduled_dirty_work = false;
    }

    if (!meta || meta->file_size == 0 || meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
        return true;
    }
    BenchQ3UploadCounters local_bench_q3;
    local_bench_q3.retry_max = bench_q3_retry_max();
    if (!mpu_part_pool) {
        errno = EIO;
        std::cerr << "[Upload][" << reason_tag << "] MPU part pool is not available." << std::endl;
        return false;
    }

    uint32_t meta_offset = TachyonConfig::NULL_OFFSET;
    if (!resolve_meta_offset(shm, sb, meta, &meta_offset)) {
        const int resolve_errno = errno;
        std::cerr << "[Upload][" << reason_tag << "] Invalid meta offset for file "
                  << meta->filename << ": " << std::strerror(resolve_errno) << std::endl;
        errno = resolve_errno;
        return false;
    }

    std::shared_ptr<std::mutex> upload_lock = get_or_create_upload_lock(mpu_ctx, meta_offset);
    std::lock_guard<std::mutex> upload_guard(*upload_lock);
    auto capture_mechanism_snapshot = [&]() {
        return capture_bench_q3_mechanism_snapshot(shm, sb, meta, mpu_part_pool);
    };

    PerFileRWLockTable lock_table(shm.get_base());
    const std::string obs_path = meta->filename;
    PerFileWriteGuard precheck_guard;
    if (!acquire_per_file_write_guard_with_obs(
            &lock_table,
            sb,
            meta_offset,
            reason_tag,
            reason_tag,
            "upload_precheck",
            obs_path,
            0,
            0,
            &precheck_guard)) {
        const int precheck_errno = errno;
        std::cerr << "[Upload][" << reason_tag << "] Failed to acquire per-file lock for precheck: "
                  << std::strerror(precheck_errno) << " (meta_offset=" << meta_offset << ")" << std::endl;
        errno = precheck_errno;
        return false;
    }

    const Aws::String key_name = key_from_meta(meta);
    const std::string key_name_str = key_name.c_str();
    const uint64_t file_size = meta->file_size;
    const bool has_active_mpu = static_cast<bool>(find_active_mpu_state(mpu_ctx, meta_offset));
    const bool has_dirty_pages = file_has_dirty_pages(shm, sb, meta);
    const uint64_t logical_dirty_bytes =
        has_dirty_pages ? compute_file_logical_dirty_bytes(shm, sb, meta, TachyonConfig::Get().page_size) : 0;
    local_bench_q3.logical_dirty_bytes = logical_dirty_bytes;
    if (!has_dirty_pages && !has_active_mpu) {
        precheck_guard.release();
        return true;
    }

    if (finalize_upload && !verify_file_crc32_before_upload(shm, sb, meta, reason_tag, key_name)) {
        return false;
    }

    // 小文件仅在 FILE_CLOSE/EMERGENCY_FLUSH 时同步，避免后台频繁 PutObject。
    std::vector<DirtyPageCommitInfo> small_file_dirty_pages;
    if (file_size < kS3MultipartMinPartSize) {
        const bool force_small_file_sync =
            finalize_upload || (reason_tag && std::strcmp(reason_tag, "EMERGENCY_FLUSH") == 0);
        if (!force_small_file_sync) {
            precheck_guard.release();
            return true;
        }

        std::vector<DirtyPartPlan> small_file_plans;
        std::string small_file_scan_err;
        if (!collect_dirty_part_plans(
                shm,
                sb,
                meta,
                file_size,
                true,
                true,
                small_file_plans,
                &small_file_scan_err)) {
            errno = EIO;
            std::cerr << "[Upload][" << reason_tag << "] Failed to snapshot small-file dirty pages for "
                      << key_name << ": " << small_file_scan_err << std::endl;
            return false;
        }

        if (!small_file_plans.empty()) {
            small_file_dirty_pages = std::move(small_file_plans.front().dirty_pages);
        }
    }

    precheck_guard.release();

    if (file_size < kS3MultipartMinPartSize) {
        const int retry_limit = g_worker_runtime_tuning.upload_retry_count.value;
        const int retry_base_delay_ms = g_worker_runtime_tuning.upload_retry_base_delay_ms.value;
        for (int attempt = 0; attempt < retry_limit; ++attempt) {
            local_bench_q3.retries_triggered = attempt;
            if (attempt > 0) {
                const int backoff_shift = std::min(attempt, 20);
                const uint64_t scaled_delay_ms =
                    static_cast<uint64_t>(retry_base_delay_ms) * (1ULL << backoff_shift);
                const int backoff_ms = static_cast<int>(std::min<uint64_t>(
                    scaled_delay_ms,
                    static_cast<uint64_t>(std::numeric_limits<int>::max())
                ));
                std::this_thread::sleep_for(std::chrono::milliseconds(backoff_ms));
            }

            Aws::S3::Model::PutObjectRequest request;
            request.SetBucket(bucket_name.c_str());
            request.SetKey(key_name);

            auto stream_ptr = Aws::MakeShared<TachyonStream>(
                "PutObjectInputStream",
                shm,
                meta->first_page_offset,
                meta->file_size
            );
            request.SetBody(stream_ptr);
            request.SetContentLength(static_cast<long long>(meta->file_size));

            if (!verify_network_call_outside_allocator_lock(reason_tag, "PutObject")) {
                std::cerr << "[Upload][" << reason_tag << "] PutObject blocked by lock-order check for "
                          << key_name << std::endl;
                return false;
            }

            local_bench_q3.put_object_requests++;
            auto outcome = s3_client.PutObject(request);
            if (outcome.IsSuccess()) {
                mark_uploaded_pages_clean(shm, sb, small_file_dirty_pages);
                emit_bench_q3_v1(
                    std::cout,
                    reason_tag,
                    "success",
                    "put_object",
                    key_name,
                    meta_offset,
                    finalize_upload,
                    local_bench_q3,
                    capture_mechanism_snapshot(),
                    meta->file_size,
                    meta->file_size
                );
                std::cout << "[Upload][" << reason_tag << "] Success: " << key_name << " (PutObject)" << std::endl;
                return true;
            }
            errno = EIO;
            const auto& error = outcome.GetError();
            std::cerr << "[Upload][" << reason_tag << "] Attempt " << (attempt + 1)
                      << " failed: " << error.GetMessage() << std::endl;
        }
        errno = EIO;
        emit_bench_q3_v1(
            std::cerr,
            reason_tag,
            "failure",
            "put_object",
            key_name,
            meta_offset,
            finalize_upload,
            local_bench_q3,
            capture_mechanism_snapshot(),
            meta->file_size,
            0
        );
        return false;
    }

    const uint64_t part_size = compute_mpu_part_size_bytes();
    std::shared_ptr<MPUState> state;
    std::string ensure_state_err;
    FinalizeFailureInfo ensure_state_failure_info;
    if (!ensure_active_mpu_state(
            s3_client,
            bucket_name,
            meta_offset,
            meta,
            part_size,
            mpu_ctx,
            reason_tag,
            &local_bench_q3,
            &state,
            &ensure_state_err,
            &ensure_state_failure_info)) {
        if (finalize_upload && out_finalize_failure) {
            if (!ensure_state_failure_info.has_failure()) {
                const FinalizeFailureClass failure_class =
                    ensure_state_err.find("HeadObject failed:") != std::string::npos
                        ? FinalizeFailureClass::REMOTE_BASE_PROBE
                        : FinalizeFailureClass::GENERAL;
                set_finalize_failure_info(
                    &ensure_state_failure_info,
                    failure_class,
                    false,
                    ensure_state_err);
            }
            *out_finalize_failure = ensure_state_failure_info;
        }
        emit_bench_q3_v1(
            std::cerr,
            reason_tag,
            "failure",
            "mpu",
            key_name,
            meta_offset,
            finalize_upload,
            local_bench_q3,
            capture_mechanism_snapshot(),
            meta->file_size,
            0
        );
        std::cerr << "[Upload][" << reason_tag << "] " << ensure_state_err
                  << " for " << key_name << std::endl;
        return false;
    }

    std::string ensure_state_failure;
    {
        std::lock_guard<std::mutex> guard(state->mutex);
        state->file_size = std::max<uint64_t>(state->file_size, file_size);
        std::string part_count_err;
        const uint32_t part_count =
            compute_part_count_for_file(state->file_size, state->part_size, &part_count_err);
        if (!ensure_part_trackers_unlocked(*state, part_count, &part_count_err)) {
            state->failed = true;
            state->error_message = part_count_err;
        }
        if (state->failed) {
            ensure_state_failure = state->error_message;
        }
    }
    if (!ensure_state_failure.empty() && !finalize_upload) {
        std::cerr << "[Upload][" << reason_tag << "] " << ensure_state_failure
                  << " for " << key_name << std::endl;
        return false;
    }

    auto schedule_dirty_once = [&](FinalizeFailureInfo* out_failure = nullptr,
                                  std::string* out_err = nullptr,
                                  size_t* out_scheduled_parts = nullptr) -> bool {
        if (out_scheduled_parts) {
            *out_scheduled_parts = 0;
        }
        PerFileWriteGuard dirty_scan_guard;
        if (!acquire_per_file_write_guard(&lock_table, sb, meta_offset, reason_tag, &dirty_scan_guard)) {
            if (out_err) {
                *out_err = std::string("Failed to acquire per-file lock for dirty scan: ") +
                           std::strerror(errno) + " (meta_offset=" + std::to_string(meta_offset) + ")";
            }
            set_finalize_failure_info(
                out_failure,
                FinalizeFailureClass::GENERAL,
                finalize_errno_is_retryable(errno),
                out_err ? *out_err : "Failed to acquire per-file lock for dirty scan");
            std::cerr << "[Upload][" << reason_tag << "] Failed to acquire per-file lock for dirty scan: "
                      << std::strerror(errno) << " (meta_offset=" << meta_offset << ")" << std::endl;
            return false;
        }

        std::vector<DirtyPartPlan> plans;
        std::string scan_err;
        if (!collect_dirty_part_plans(
                shm,
                sb,
                meta,
                state->part_size,
                finalize_upload,
                false,
                plans,
                &scan_err)) {
            if (out_err) {
                *out_err = "Failed to scan dirty MPU parts for " + key_name_str + ": " + scan_err;
            }
            std::cerr << "[Upload][" << reason_tag << "] Failed to scan dirty MPU parts for "
                      << key_name << ": " << scan_err << std::endl;
            return false;
        }

        dirty_scan_guard.release();
        if (plans.empty()) {
            return true;
        }
        if (finalize_upload) {
            std::cerr << "[Upload][" << reason_tag << "] Finalize dirty plan count=" << plans.size() << std::endl;
            size_t scheduled_parts = 0;
            for (const auto& plan : plans) {
                {
                    std::lock_guard<std::mutex> guard(state->mutex);
                    if (state->failed) {
                        const FinalizeFailureInfo state_failure_info = state->last_failure_info;
                        if (out_failure && state_failure_info.has_failure()) {
                            *out_failure = state_failure_info;
                        }
                        if (out_err) {
                            *out_err = state->error_message.empty()
                                           ? "finalize dirty scheduling observed sticky MPU failure"
                                           : state->error_message;
                        }
                        return false;
                    }
                    std::string part_count_err;
                    if (plan.part_number == 0 ||
                        !ensure_part_trackers_unlocked(*state, plan.part_number, &part_count_err)) {
                        state->failed = true;
                        state->error_message = part_count_err.empty()
                            ? "invalid part number while scheduling finalize MPU plans"
                            : part_count_err;
                        if (out_failure) {
                            set_finalize_failure_info(
                                out_failure,
                                FinalizeFailureClass::GENERAL,
                                false,
                                state->error_message,
                                plan.part_number,
                                plan.part_offset,
                                plan.part_size);
                        }
                        if (out_err) {
                            *out_err = state->error_message;
                        }
                        return false;
                    }
                    const size_t idx = static_cast<size_t>(plan.part_number - 1);
                    state->inflight_parts[idx] = true;
                    state->pending_parts++;
                    state->bench_q3.logical_dirty_bytes += plan.logical_dirty_bytes;
                }

                PageFlushTask task;
                task.kind = FlushTaskKind::MPU_UPLOAD_PART;
                task.page_offset = plan.part_number;
                task.meta_offset = meta_offset;
                task.mpu_state = state;
                task.part_number = plan.part_number;
                task.part_offset = plan.part_offset;
                task.part_size = plan.part_size;
                task.dirty_pages_for_commit = plan.dirty_pages;
                handle_mpu_upload_part(s3_client, shm, sb, bucket_name, task);

                std::lock_guard<std::mutex> guard(state->mutex);
                if (state->failed) {
                    if (out_failure && state->last_failure_info.has_failure()) {
                        *out_failure = state->last_failure_info;
                    }
                    if (out_err) {
                        *out_err = state->error_message.empty()
                                       ? "finalize dirty scheduling left MPU state failed"
                                       : state->error_message;
                    }
                    return false;
                }
                scheduled_parts++;
            }
            if (out_scheduled_parts) {
                *out_scheduled_parts = scheduled_parts;
            }
            return true;
        }
        const size_t scheduled_parts = enqueue_dirty_part_tasks(mpu_part_pool, meta_offset, state, plans);
        if (out_scheduled_parts) {
            *out_scheduled_parts = scheduled_parts;
        }
        return true;
    };

    if (!finalize_upload) {
        size_t scheduled_dirty_parts = 0;
        if (!schedule_dirty_once(nullptr, nullptr, &scheduled_dirty_parts)) {
            return false;
        }
        if (out_scheduled_dirty_work) {
            *out_scheduled_dirty_work = scheduled_dirty_parts > 0;
        }
        const BenchQ3UploadSnapshot snapshot = snapshot_bench_q3_upload(state);
        emit_bench_q3_v1(
            std::cout,
            reason_tag,
            "scheduled",
            "mpu",
            key_name,
            meta_offset,
            finalize_upload,
            snapshot.counters,
            capture_mechanism_snapshot(),
            snapshot.file_size,
            snapshot.upload_bytes
        );
        std::lock_guard<std::mutex> guard(state->mutex);
        return !state->failed;
    }

    const bool file_close_finalize =
        reason_tag && std::strcmp(reason_tag, "FILE_CLOSE") == 0;
    const auto finalize_begin = std::chrono::steady_clock::now();
    bool finalize_dirty_phase_recorded = false;
    uint64_t finalize_dirty_phase_ms = 0;
    uint64_t finalize_materialize_missing_ms = 0;
    uint64_t finalize_complete_mpu_ms = 0;
    uint64_t finalize_missing_parts = 0;
    uint64_t finalize_reclaimed_uploaded_clean_pages = 0;
    auto emit_finalize_timing = [&](std::ostream& os) {
        os << "[Upload][" << reason_tag << "] Finalize timing"
           << " dirty_phase_ms=" << finalize_dirty_phase_ms
           << " materialize_missing_ms=" << finalize_materialize_missing_ms
           << " complete_mpu_ms=" << finalize_complete_mpu_ms
           << " missing_parts=" << finalize_missing_parts
           << " reclaimed_uploaded_clean_pages=" << finalize_reclaimed_uploaded_clean_pages
           << std::endl;
    };
    auto emit_classified_finalize_failure =
        [&](const FinalizeFailureInfo& failure_info, const std::string& message) -> bool {
            record_active_mpu_finalize_failure(state, failure_info, message);
            if (out_finalize_failure) {
                *out_finalize_failure = failure_info;
            }
            BenchQ3UploadSnapshot snapshot = snapshot_bench_q3_upload(state);
            emit_bench_q3_v1(
                std::cerr,
                reason_tag,
                "failure",
                "mpu",
                key_name,
                meta_offset,
                finalize_upload,
                snapshot.counters,
                capture_mechanism_snapshot(),
                snapshot.file_size,
                snapshot.upload_bytes
            );
            emit_finalize_timing(std::cerr);
            std::cerr << "[Upload][" << reason_tag << "] " << message << std::endl;
            return false;
        };

    std::string preexisting_finalize_failure;
    {
        std::lock_guard<std::mutex> guard(state->mutex);
        if (state->failed) {
            preexisting_finalize_failure = state->error_message.empty()
                                               ? "active MPU state already failed before finalize"
                                               : state->error_message;
        }
    }
    if (!preexisting_finalize_failure.empty()) {
        FinalizeFailureInfo failure_info = snapshot_mpu_state_failure_info(state);
        if (!failure_info.has_failure()) {
            failure_info.failure_class = FinalizeFailureClass::GENERAL;
            failure_info.detail = preexisting_finalize_failure;
        }
        return emit_classified_finalize_failure(
            failure_info,
            "Active MPU state already failed before finalize for " + key_name_str +
                ": " + failure_info.detail);
    }

    {
        std::lock_guard<std::mutex> guard(state->mutex);
        state->finalize_closure_pending = true;
    }

    constexpr int kFinalizeRounds = 128;
    for (int round = 0; round < kFinalizeRounds; ++round) {
        std::string wait_err;
        if (!wait_for_all_mpu_parts(state, &wait_err)) {
            FinalizeFailureInfo failure_info = snapshot_mpu_state_failure_info(state);
            if (!failure_info.has_failure()) {
                failure_info.failure_class = FinalizeFailureClass::GENERAL;
                failure_info.detail = wait_err;
            }
            return emit_classified_finalize_failure(
                failure_info,
                "MPU wait failed for " + key_name_str + ": " + wait_err);
        }

        (void)file_close_finalize;

        std::string dirty_schedule_err;
        FinalizeFailureInfo dirty_schedule_failure_info;
        if (!schedule_dirty_once(&dirty_schedule_failure_info, &dirty_schedule_err)) {
            if (dirty_schedule_err.empty()) {
                dirty_schedule_err = "finalize dirty scan or scheduling failed";
            }
            if (!dirty_schedule_failure_info.has_failure()) {
                dirty_schedule_failure_info.failure_class = FinalizeFailureClass::GENERAL;
                dirty_schedule_failure_info.detail = dirty_schedule_err;
            }
            return emit_classified_finalize_failure(
                dirty_schedule_failure_info,
                "Finalize dirty scan failed for " + key_name_str + ": " + dirty_schedule_err);
        }

        std::string sticky_finalize_failure;
        {
            std::lock_guard<std::mutex> guard(state->mutex);
            if (state->pending_parts > 0) {
                continue;
            }
            if (state->failed) {
                sticky_finalize_failure = state->error_message.empty()
                                              ? "active MPU state failed during finalize"
                                              : state->error_message;
            }
        }
        if (!sticky_finalize_failure.empty()) {
            FinalizeFailureInfo failure_info = snapshot_mpu_state_failure_info(state);
            if (!failure_info.has_failure()) {
                failure_info.failure_class = FinalizeFailureClass::GENERAL;
                failure_info.detail = sticky_finalize_failure;
            }
            return emit_classified_finalize_failure(
                failure_info,
                failure_info.detail + " for " + key_name_str);
        }

        bool still_dirty = false;
        {
            PerFileWriteGuard finalize_dirty_guard;
            if (!acquire_per_file_write_guard(
                    &lock_table,
                    sb,
                    meta_offset,
                    reason_tag,
                    &finalize_dirty_guard)) {
                FinalizeFailureInfo failure_info;
                failure_info.failure_class = FinalizeFailureClass::GENERAL;
                failure_info.retryable = finalize_errno_is_retryable(errno);
                failure_info.detail =
                    std::string("Failed to acquire per-file lock for finalize dirty-check: ") +
                    std::strerror(errno) + " (meta_offset=" + std::to_string(meta_offset) + ")";
                return emit_classified_finalize_failure(
                    failure_info,
                    failure_info.detail);
            }
            still_dirty = file_has_dirty_pages(shm, sb, meta);
        }

        if (still_dirty) {
            continue;
        }
        if (!finalize_dirty_phase_recorded) {
            finalize_dirty_phase_ms = elapsed_wait_ms(finalize_begin);
            finalize_dirty_phase_recorded = true;
        }

        bool remote_base_ready = state->base_object_ready.load(std::memory_order_acquire);
        uint64_t remote_base_object_size = 0;
        {
            std::lock_guard<std::mutex> guard(state->mutex);
            remote_base_object_size = state->base_object_size;
        }
        if (!remote_base_ready) {
            bool probed_remote_ready = false;
            uint64_t probed_remote_size = 0;
            std::string probe_err;
            FinalizeFailureInfo probe_failure_info;
            if (!probe_remote_base_object_ready(
                    s3_client,
                    bucket_name,
                    key_name,
                    state,
                    reason_tag,
                    &probed_remote_ready,
                    &probed_remote_size,
                    &probe_err,
                    &probe_failure_info)) {
                if (!probe_failure_info.has_failure()) {
                    probe_failure_info.failure_class = FinalizeFailureClass::REMOTE_BASE_PROBE;
                    probe_failure_info.detail = probe_err;
                }
                return emit_classified_finalize_failure(
                    probe_failure_info,
                    "Failed to probe remote base object for " + key_name_str + ": " + probe_err);
            }
            remote_base_ready = probed_remote_ready;
            remote_base_object_size = probed_remote_size;
            std::cout << "[Probe] Remote base probe results for file=" << key_name_str
                      << " bucket=" << bucket_name
                      << " remote_ready=" << (probed_remote_ready ? 1 : 0)
                      << " remote_size=" << probed_remote_size
                      << " probe_err=" << probe_err
                      << std::endl;
        }

        std::vector<MissingFinalizePart> missing_parts;
        std::string missing_parts_err;
        if (!collect_missing_finalize_parts(meta, state, &missing_parts, &missing_parts_err)) {
            FinalizeFailureInfo failure_info;
            failure_info.failure_class = FinalizeFailureClass::GENERAL;
            failure_info.detail = missing_parts_err;
            return emit_classified_finalize_failure(
                failure_info,
                "Failed to collect missing finalize parts for " + key_name_str + ": " + missing_parts_err);
        }
        if (!missing_parts.empty()) {
            const auto materialize_begin = std::chrono::steady_clock::now();
            finalize_missing_parts += missing_parts.size();
            std::cerr << "[Upload][" << reason_tag << "] Finalize missing part count=" << missing_parts.size()
                      << " remote_base_ready=" << (remote_base_ready ? 1 : 0)
                      << " remote_base_size=" << remote_base_object_size << std::endl;
            for (const auto& missing_part : missing_parts) {
                bool part_ok = false;
                FinalizeFailureInfo materialize_failure_info;
                const bool remote_copy_eligible =
                    remote_base_ready &&
                    remote_base_object_covers_range(
                        remote_base_object_size,
                        missing_part.part_offset,
                        missing_part.part_size);
                if (remote_copy_eligible) {
                    part_ok = upload_missing_finalize_part_from_remote_copy(
                        s3_client,
                        bucket_name,
                        state,
                        missing_part.part_number,
                        missing_part.part_offset,
                        missing_part.part_size,
                        reason_tag,
                        &missing_parts_err,
                        &materialize_failure_info
                    );
                } else {
                    part_ok = upload_missing_finalize_part_from_resident(
                        s3_client,
                        shm,
                        sb,
                        bucket_name,
                        state,
                        meta_offset,
                        missing_part.part_number,
                        missing_part.part_offset,
                        missing_part.part_size,
                        &missing_parts_err,
                        &materialize_failure_info
                    );
                }

                if (!part_ok) {
                    if (materialize_failure_info.failure_class == FinalizeFailureClass::NONE) {
                        materialize_failure_info.failure_class = FinalizeFailureClass::GENERAL;
                        materialize_failure_info.part_number = missing_part.part_number;
                        materialize_failure_info.part_offset = missing_part.part_offset;
                        materialize_failure_info.part_size = missing_part.part_size;
                        materialize_failure_info.detail = missing_parts_err;
                    }
                    return emit_classified_finalize_failure(
                        materialize_failure_info,
                        "Failed to materialize finalize part " +
                            std::to_string(missing_part.part_number) + " for " + key_name_str +
                            ": " + missing_parts_err);
                }
            }
            finalize_materialize_missing_ms += elapsed_wait_ms(materialize_begin);
            continue;
        }

        std::string part_count_err;
        const uint32_t required_parts =
            compute_part_count_for_file(meta->file_size, state->part_size, &part_count_err);
        if (required_parts == 0) {
            FinalizeFailureInfo failure_info;
            failure_info.failure_class = FinalizeFailureClass::GENERAL;
            failure_info.detail = part_count_err;
            return emit_classified_finalize_failure(
                failure_info,
                part_count_err + " for " + key_name_str);
        }

        Aws::Vector<Aws::S3::Model::CompletedPart> completed_parts;
        completed_parts.reserve(required_parts);
        bool complete_validation_failed = false;
        FinalizeFailureInfo complete_validation_failure;
        std::string complete_validation_message;
        {
            std::lock_guard<std::mutex> guard(state->mutex);
            if (!ensure_part_trackers_unlocked(*state, required_parts, &part_count_err)) {
                complete_validation_failed = true;
                complete_validation_failure.failure_class =
                    FinalizeFailureClass::GENERAL;
                complete_validation_failure.detail = part_count_err;
                complete_validation_message = part_count_err + " for " + key_name_str;
            }

            for (uint32_t part_number = 1;
                 !complete_validation_failed && part_number <= required_parts;
                 ++part_number) {
                const Aws::String& part_etag = state->etags_by_part[part_number - 1];
                if (part_etag.empty()) {
                    complete_validation_failed = true;
                    complete_validation_failure.failure_class =
                        FinalizeFailureClass::GENERAL;
                    complete_validation_failure.part_number = part_number;
                    complete_validation_failure.detail = "Missing ETag";
                    complete_validation_message =
                        "Missing ETag for part " + std::to_string(part_number) + " of " + key_name_str;
                    break;
                }
                if (part_number < required_parts &&
                    state->uploaded_part_sizes[part_number - 1] < kS3MultipartMinPartSize) {
                    complete_validation_failed = true;
                    complete_validation_failure.failure_class =
                        FinalizeFailureClass::GENERAL;
                    complete_validation_failure.part_number = part_number;
                    complete_validation_failure.detail =
                        "Invalid non-final part size: uploaded_bytes=" +
                        std::to_string(state->uploaded_part_sizes[part_number - 1]) +
                        " (< " + std::to_string(kS3MultipartMinPartSize) + ")";
                    complete_validation_message =
                        "Invalid non-final part size for part " + std::to_string(part_number) +
                        " of " + key_name_str + ": " + complete_validation_failure.detail;
                    break;
                }

                Aws::S3::Model::CompletedPart part;
                part.SetPartNumber(static_cast<int>(part_number));
                part.SetETag(part_etag);
                completed_parts.push_back(part);
            }
        }
        if (complete_validation_failed) {
            return emit_classified_finalize_failure(
                complete_validation_failure,
                complete_validation_message);
        }

        Aws::S3::Model::CompletedMultipartUpload completed_upload;
        completed_upload.SetParts(completed_parts);

        Aws::S3::Model::CompleteMultipartUploadRequest complete_req;
        complete_req.SetBucket(bucket_name.c_str());
        complete_req.SetKey(key_name);
        complete_req.SetUploadId(state->upload_id);
        complete_req.SetMultipartUpload(completed_upload);

        if (!verify_network_call_outside_allocator_lock(reason_tag, "CompleteMultipartUpload")) {
            FinalizeFailureInfo failure_info;
            failure_info.failure_class = FinalizeFailureClass::GENERAL;
            failure_info.detail = "CompleteMultipartUpload blocked by lock-order check";
            return emit_classified_finalize_failure(
                failure_info,
                "CompleteMultipartUpload blocked by lock-order check for " + key_name_str);
        }

        {
            std::lock_guard<std::mutex> guard(state->mutex);
            state->bench_q3.complete_multipart_upload_requests++;
        }

        const auto complete_begin = std::chrono::steady_clock::now();
        const auto complete_outcome = s3_client.CompleteMultipartUpload(complete_req);
        finalize_complete_mpu_ms += elapsed_wait_ms(complete_begin);
        if (!complete_outcome.IsSuccess()) {
            errno = EIO;
            FinalizeFailureInfo failure_info;
            failure_info.failure_class = FinalizeFailureClass::GENERAL;
            failure_info.http_code =
                static_cast<int>(complete_outcome.GetError().GetResponseCode());
            failure_info.retryable = s3_request_error_is_retryable(
                failure_info.http_code,
                complete_outcome.GetError().GetExceptionName(),
                complete_outcome.GetError().GetMessage());
            failure_info.detail =
                "CompleteMultipartUpload failed: " + complete_outcome.GetError().GetMessage();
            return emit_classified_finalize_failure(
                failure_info,
                "CompleteMultipartUpload failed for " + key_name_str + ": " +
                    complete_outcome.GetError().GetMessage());
        }

        uint64_t successful_upload_parts = 0;
        uint64_t successful_upload_bytes = 0;
        {
            std::lock_guard<std::mutex> guard(state->mutex);
            successful_upload_parts = state->successful_upload_parts;
            successful_upload_bytes = state->successful_upload_bytes;
        }

        const bool pressure_finalize =
            reason_tag && std::strcmp(reason_tag, "EMERGENCY_FINALIZE") == 0;
        if (pressure_finalize) {
            const uint32_t reclaimed_uploaded_clean_pages =
                reclaim_uploaded_clean_pages_for_uploaded_state(
                    shm,
                    sb,
                    meta,
                    state,
                    true,
                    worker_eviction_batch_pages(),
                    true);
            if (reclaimed_uploaded_clean_pages > 0) {
                finalize_reclaimed_uploaded_clean_pages += reclaimed_uploaded_clean_pages;
                std::cout << "[Upload][" << reason_tag << "] Reclaimed uploaded clean pages after finalize"
                          << " reclaimed_pages=" << reclaimed_uploaded_clean_pages
                          << " pool_free_pages=" << PageAllocator(shm.get_base()).get_free_count()
                          << std::endl;
            }
        }

        std::string manifest_publish_error;
        const bool manifest_publish_ok =
            maybe_publish_manifest_generation(meta_offset, meta, reason_tag, &manifest_publish_error);
        const BenchQ3UploadSnapshot snapshot = snapshot_bench_q3_upload(state);
        unregister_active_mpu_state(mpu_ctx, meta_offset);
        if (!manifest_publish_ok) {
            errno = EIO;
            FinalizeFailureInfo failure_info;
            failure_info.failure_class = FinalizeFailureClass::GENERAL;
            failure_info.detail = "Manifest publish failed: " + manifest_publish_error;
            return emit_classified_finalize_failure(
                failure_info,
                "Manifest publish failed for " + key_name_str + ": " + manifest_publish_error);
        }
        const double logical_mib = static_cast<double>(meta->file_size) / (1024.0 * 1024.0);
        const double physical_mib = static_cast<double>(successful_upload_bytes) / (1024.0 * 1024.0);
        const double write_amplification =
            (meta->file_size == 0)
                ? 0.0
                : (static_cast<double>(successful_upload_bytes) / static_cast<double>(meta->file_size));

        emit_bench_q3_v1(
            std::cout,
            reason_tag,
            "success",
            "mpu",
            key_name,
            meta_offset,
            finalize_upload,
            snapshot.counters,
            capture_mechanism_snapshot(),
            snapshot.file_size,
            snapshot.upload_bytes
        );
        emit_finalize_timing(std::cout);
        std::cout << "[Upload][" << reason_tag << "] MPU Stats for " << key_name
                  << ": logical_parts=" << required_parts
                  << ", successful_upload_parts=" << successful_upload_parts
                  << ", logical_mib=" << logical_mib
                  << ", physical_mib=" << physical_mib
                  << ", write_amp=" << write_amplification
                  << std::endl;
        std::cout << "[Upload][" << reason_tag << "] Success: " << key_name
                  << " (MPU parts=" << required_parts << ")" << std::endl;
        return true;
    }

    FinalizeFailureInfo failure_info;
    failure_info.failure_class = FinalizeFailureClass::GENERAL;
    failure_info.detail = "Finalization rounds exceeded";
    return emit_classified_finalize_failure(
        failure_info,
        "Finalization rounds exceeded for " + key_name_str);
}

struct StartupDirtyOrphanRecoveryStats {
    uint32_t dirty_orphan_files = 0;
    uint32_t recovered_files = 0;
    uint32_t failed_files = 0;
    uint32_t reclaimed_files = 0;
    uint32_t residual_dirty_orphan_files = 0;
};

struct StartupCleanCacheRecoveryStats {
    uint32_t reclaimable_clean_files = 0;
    uint32_t reclaimed_files = 0;
    uint32_t reclaimed_pages = 0;
    uint32_t blocked_clean_pinned_files = 0;
    uint32_t blocked_clean_pinned_pages = 0;
    uint32_t blocked_clean_pinned_resident_pages = 0;
};

StartupDirtyOrphanRecoveryStats recover_dirty_orphan_files_on_startup(
    Aws::S3::S3Client& s3_client,
    SharedMemoryManager& shm,
    const SuperBlock* sb,
    PageAllocator& allocator,
    const std::string& bucket_name,
    BackgroundFlushPool* mpu_part_pool,
    MPURuntimeContext& mpu_ctx) {
    StartupDirtyOrphanRecoveryStats stats;
    if (!sb || !mpu_part_pool) {
        return stats;
    }

    auto* metas = reinterpret_cast<FileMeta*>(static_cast<char*>(shm.get_base()) + sb->meta_area_offset);
    for (uint32_t i = 0; i < sb->max_files; ++i) {
        FileMeta* meta = &metas[i];
        if (!meta->is_valid || meta->file_size == 0 ||
            meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
            continue;
        }
        if (!file_has_dirty_pages(shm, sb, meta)) {
            continue;
        }

        stats.dirty_orphan_files++;
        std::cout << "[Worker] Crash recovery syncing dirty orphan file: "
                  << meta->filename << std::endl;
        if (!upload_file_to_s3(
                s3_client,
                shm,
                sb,
                bucket_name,
                meta,
                mpu_part_pool,
                mpu_ctx,
                "CRASH_RECOVERY_ORPHAN",
                true)) {
            stats.failed_files++;
            std::cerr << "[Worker] Crash recovery failed for dirty orphan file: "
                      << meta->filename << " errno=" << ((errno != 0) ? errno : EIO)
                      << std::endl;
            continue;
        }

        if (file_has_dirty_pages(shm, sb, meta)) {
            stats.failed_files++;
            std::cerr << "[Worker] Crash recovery upload completed but file is still dirty: "
                      << meta->filename << std::endl;
            continue;
        }

        stats.recovered_files++;
        if (try_reclaim_clean_file_cache(shm, sb, allocator, meta)) {
            stats.reclaimed_files++;
        }
    }

    for (uint32_t i = 0; i < sb->max_files; ++i) {
        FileMeta* meta = &metas[i];
        if (!meta->is_valid || meta->file_size == 0 ||
            meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
            continue;
        }
        if (file_has_dirty_pages(shm, sb, meta)) {
            stats.residual_dirty_orphan_files++;
        }
    }

    return stats;
}

StartupCleanCacheRecoveryStats recover_clean_file_cache_on_startup(
    SharedMemoryManager& shm,
    const SuperBlock* sb,
    PageAllocator& allocator) {
    StartupCleanCacheRecoveryStats stats;
    if (!sb) {
        return stats;
    }

    auto* metas = reinterpret_cast<FileMeta*>(static_cast<char*>(shm.get_base()) + sb->meta_area_offset);
    for (uint32_t i = 0; i < sb->max_files; ++i) {
        FileMeta* meta = &metas[i];
        if (!meta->is_valid || meta->file_size == 0 ||
            meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
            continue;
        }
        if (file_has_dirty_pages(shm, sb, meta)) {
            continue;
        }

        const uint32_t resident_pages = count_file_resident_pages(shm, sb, meta);
        if (resident_pages == 0) {
            continue;
        }

        const uint32_t pinned_pages = count_file_pinned_pages(shm, sb, meta);
        if (pinned_pages != 0) {
            stats.blocked_clean_pinned_files++;
            stats.blocked_clean_pinned_pages += pinned_pages;
            stats.blocked_clean_pinned_resident_pages += resident_pages;
            std::cerr << "[Worker] Crash recovery detected clean-but-pinned cache residue"
                      << " file=" << meta->filename
                      << " resident_pages=" << resident_pages
                      << " pinned_pages=" << pinned_pages
                      << std::endl;
            continue;
        }

        stats.reclaimable_clean_files++;
        if (try_reclaim_clean_file_cache(shm, sb, allocator, meta)) {
            stats.reclaimed_files++;
            stats.reclaimed_pages += resident_pages;
        }
    }

    return stats;
}

uint32_t ensure_page_for_index(SharedMemoryManager& shm,
                               PageAllocator& allocator,
                               FileMeta* meta,
                               uint32_t target_idx,
                               size_t page_size) {
    SuperBlock* sb = static_cast<SuperBlock*>(shm.get_base());
    WorkerAllocatorLockGuard guard(sb->allocator_lock);

    const uint64_t target_offset = static_cast<uint64_t>(target_idx) * page_size;
    uint32_t prev = TachyonConfig::NULL_OFFSET;
    uint32_t current = meta->first_page_offset;

    while (current != TachyonConfig::NULL_OFFSET) {
        Page* page = reinterpret_cast<Page*>(shm.get_ptr(current));
        if (page->file_offset >= target_offset) {
            break;
        }
        prev = current;
        current = page->next_offset;
    }

    if (current != TachyonConfig::NULL_OFFSET) {
        Page* page = reinterpret_cast<Page*>(shm.get_ptr(current));
        if (page->file_offset == target_offset) {
            return current;
        }
    }

    const uint32_t new_page_offset = allocator.allocate_under_lock();
    if (new_page_offset == TachyonConfig::NULL_OFFSET) {
        return TachyonConfig::NULL_OFFSET;
    }

    Page* new_page = reinterpret_cast<Page*>(shm.get_ptr(new_page_offset));
    new_page->next_offset = current;
    new_page->data_len = 0;
    new_page->write_epoch.store(0, std::memory_order_relaxed);
    new_page->committed_epoch.store(0, std::memory_order_relaxed);
    new_page->pin_count.store(0, std::memory_order_relaxed);
    new_page->file_offset = target_offset;

    if (prev == TachyonConfig::NULL_OFFSET) {
        meta->first_page_offset = new_page_offset;
    } else {
        Page* prev_page = reinterpret_cast<Page*>(shm.get_ptr(prev));
        prev_page->next_offset = new_page_offset;
    }

    if (current == TachyonConfig::NULL_OFFSET ||
        meta->last_page_offset == TachyonConfig::NULL_OFFSET) {
        meta->last_page_offset = new_page_offset;
    }

    return new_page_offset;
}


void maybe_issue_spear_prefetch(SharedMemoryManager& shm,
                                PageAllocator& allocator,
                                BackgroundFlushPool* prefetch_pool,
                                FileMeta* meta,
                                uint32_t meta_offset,
                                uint32_t current_page_idx,
                                size_t page_size) {
    if (!prefetch_pool || !meta) {
        return;
    }

    if (meta->last_page_idx == TachyonConfig::NULL_OFFSET) {
        meta->last_page_idx = current_page_idx;
        meta->last_stride = 0;
        meta->stride_confidence = 0;
        return;
    }

    int64_t stride64 = static_cast<int64_t>(current_page_idx) - static_cast<int64_t>(meta->last_page_idx);
    if (stride64 > static_cast<int64_t>(INT32_MAX)) stride64 = INT32_MAX;
    if (stride64 < static_cast<int64_t>(INT32_MIN)) stride64 = INT32_MIN;
    const int32_t current_stride = static_cast<int32_t>(stride64);

    if (current_stride == meta->last_stride) {
        if (meta->stride_confidence < UINT32_MAX) {
            meta->stride_confidence++;
        }
    } else {
        meta->last_stride = current_stride;
        meta->stride_confidence = 0;
    }
    meta->last_page_idx = current_page_idx;

    if (meta->stride_confidence < kSpearMinConfidence || current_stride == 0) {
        return;
    }

    const uint32_t total_pages = allocator.get_total_count();
    const uint32_t free_pages = allocator.get_free_count();
    if (total_pages == 0) {
        return;
    }

    const auto* sb = static_cast<const SuperBlock*>(shm.get_base());
    const uint32_t target_free_pages = target_free_pages_for_adaptive_eviction(sb, total_pages);
    if (free_pages < target_free_pages) {
        return;
    }

    const double free_ratio = static_cast<double>(free_pages) / static_cast<double>(total_pages);
    if (free_ratio <= kSpearMinFreeHeadroomRatio) {
        return;
    }

    uint32_t issued = 0;
    for (uint32_t i = 1; i <= kSpearPrefetchPages; ++i) {
        const int64_t predicted_idx64 =
            static_cast<int64_t>(current_page_idx) + static_cast<int64_t>(current_stride) * static_cast<int64_t>(i);
        if (predicted_idx64 < 0 || predicted_idx64 > static_cast<int64_t>(UINT32_MAX)) {
            continue;
        }

        const uint32_t predicted_idx = static_cast<uint32_t>(predicted_idx64);
        const uint64_t predicted_offset = static_cast<uint64_t>(predicted_idx) * page_size;
        if (predicted_offset >= meta->file_size) {
            if (current_stride > 0) {
                break;
            }
            continue;
        }

        const uint32_t predicted_page_offset = ensure_page_for_index(shm, allocator, meta, predicted_idx, page_size);
        if (predicted_page_offset == TachyonConfig::NULL_OFFSET) {
            break;
        }

        Page* predicted_page = reinterpret_cast<Page*>(shm.get_ptr(predicted_page_offset));
        predicted_page->file_offset = predicted_offset;

        const PageState state = predicted_page->state.load(std::memory_order_acquire);
        if (state == PageState::READY || state == PageState::FETCHING) {
            continue;
        }

        PageState expected = PageState::ALLOCATED;
        if (!predicted_page->state.compare_exchange_strong(
                expected,
                PageState::FETCHING,
                std::memory_order_acq_rel,
                std::memory_order_acquire)) {
            continue;
        }

        PageFlushTask prefetch_task;
        prefetch_task.page_offset = predicted_page_offset;
        prefetch_task.meta_offset = meta_offset;
        prefetch_task.is_speculative = true;
        const FlushTaskSubmitResult submit_result = prefetch_pool->submit(prefetch_task);
        if (should_trace_lt2_read_miss(meta)) {
            const BackgroundFlushPoolStats prefetch_stats = prefetch_pool->stats();
            std::ostringstream trace_extra;
            trace_extra << " submit_result=" << flush_task_submit_result_to_cstr(submit_result)
                        << " queue_pending=" << prefetch_stats.pending
                        << " queue_inflight=" << prefetch_stats.inflight
                        << " queue_pending_peak=" << prefetch_stats.pending_peak
                        << " queue_inflight_peak=" << prefetch_stats.inflight_peak;
            emit_lt2_read_miss_trace(
                std::cout,
                "prefetch_submit",
                "prefetch_pool",
                meta,
                meta_offset,
                predicted_page,
                predicted_page_offset,
                true,
                trace_extra.str());
        }
        if (submit_result != FlushTaskSubmitResult::ACCEPTED) {
            PageState rollback_expected = PageState::FETCHING;
            if (predicted_page->state.compare_exchange_strong(
                    rollback_expected,
                    PageState::ALLOCATED,
                    std::memory_order_acq_rel,
                    std::memory_order_acquire)) {
                predicted_page->data_len = 0;
            }
            emit_lt2_read_miss_trace(
                std::cout,
                "prefetch_rollback",
                "prefetch_pool",
                meta,
                meta_offset,
                predicted_page,
                predicted_page_offset,
                true,
                std::string(" reason=submit_") +
                    sanitize_obs_value(flush_task_submit_result_to_cstr(submit_result)));
            continue;
        }
        issued++;
    }

    if (issued > 0) {
        std::cout << "[SPEAR] Pattern detected for " << meta->filename
                  << ": stride=" << current_stride
                  << ", confidence=" << meta->stride_confidence
                  << ", prefetching " << issued << " pages" << std::endl;
    }
}

bool is_low_value_page_for_eviction(const FileMeta* meta, uint32_t page_idx) {
    if (!meta) {
        return false;
    }

    if (meta->last_page_idx == TachyonConfig::NULL_OFFSET) {
        return true;
    }

    const int64_t delta =
        static_cast<int64_t>(page_idx) - static_cast<int64_t>(meta->last_page_idx);
    const uint64_t abs_delta = (delta >= 0)
        ? static_cast<uint64_t>(delta)
        : static_cast<uint64_t>(-delta);

    if (meta->stride_confidence >= kSpearMinConfidence) {
        if (meta->last_stride > 0) {
            return static_cast<int64_t>(page_idx) + static_cast<int64_t>(kSpearKeepWindowPages) <
                   static_cast<int64_t>(meta->last_page_idx);
        }
        if (meta->last_stride < 0) {
            return static_cast<int64_t>(page_idx) >
                   static_cast<int64_t>(meta->last_page_idx) + static_cast<int64_t>(kSpearKeepWindowPages);
        }
        return abs_delta > kSpearKeepWindowPages;
    }

    return abs_delta > kFallbackKeepWindowPages;
}

double worker_eviction_trigger_free_ratio() {
    return std::clamp(
        g_worker_cache_policy_reserved_tuning.eviction_trigger_free_ratio_pct.value / 100.0,
        0.0,
        1.0);
}

double worker_eviction_target_free_ratio() {
    return std::clamp(
        g_worker_cache_policy_reserved_tuning.eviction_target_free_ratio_pct.value / 100.0,
        0.0,
        1.0);
}

uint32_t worker_eviction_batch_pages() {
    return std::max<uint32_t>(1, g_worker_cache_policy_reserved_tuning.eviction_batch_pages.value);
}

uint32_t worker_emergency_flush_max_files_per_pass() {
    return std::max<uint32_t>(
        1,
        g_worker_cache_policy_reserved_tuning.emergency_flush_max_files_per_pass.value);
}

std::chrono::milliseconds worker_eviction_tick_interval() {
    return std::chrono::milliseconds(
        std::max(1, g_worker_cache_policy_reserved_tuning.eviction_tick_ms.value));
}

std::chrono::milliseconds worker_emergency_finalize_min_interval() {
    return std::chrono::milliseconds(
        std::max(0, g_worker_cache_policy_reserved_tuning.emergency_finalize_min_interval_ms.value));
}

struct AdaptiveEvictionEmergencyState {
    bool initialized = false;
    uint32_t no_progress_streak = 0;
    uint32_t finalize_storm_streak = 0;
    uint32_t last_free_pages = 0;
    uint64_t last_pending = 0;
    uint64_t last_inflight = 0;
    std::chrono::steady_clock::time_point last_finalize_attempt = std::chrono::steady_clock::time_point::min();
    std::chrono::steady_clock::time_point last_contended_maintenance = std::chrono::steady_clock::time_point::min();
    std::chrono::steady_clock::time_point last_foreground_busy = std::chrono::steady_clock::time_point::min();
    struct FinalizeMetaState {
        uint64_t last_logical_dirty_bytes = std::numeric_limits<uint64_t>::max();
        uint32_t no_progress_streak = 0;
        std::chrono::steady_clock::time_point cooldown_until = std::chrono::steady_clock::time_point::min();
    };
    std::unordered_map<uint32_t, FinalizeMetaState> finalize_meta_state;
};

void snapshot_adaptive_eviction_state(AdaptiveEvictionEmergencyState& emergency_state,
                                      uint32_t free_pages,
                                      const BackgroundFlushPoolStats& pool_stats) {
    emergency_state.last_free_pages = free_pages;
    emergency_state.last_pending = pool_stats.pending;
    emergency_state.last_inflight = pool_stats.inflight;
}

void reset_adaptive_eviction_episode(AdaptiveEvictionEmergencyState& emergency_state,
                                     uint32_t free_pages,
                                     const BackgroundFlushPoolStats& pool_stats) {
    emergency_state.no_progress_streak = 0;
    emergency_state.finalize_storm_streak = 0;
    emergency_state.last_finalize_attempt = std::chrono::steady_clock::time_point::min();
    emergency_state.last_contended_maintenance = std::chrono::steady_clock::time_point::min();
    emergency_state.last_foreground_busy = std::chrono::steady_clock::time_point::min();
    emergency_state.finalize_meta_state.clear();
    snapshot_adaptive_eviction_state(emergency_state, free_pages, pool_stats);
}

void request_worker_forced_abort(SuperBlock* sb,
                                 int exit_code,
                                 const char* reason,
                                 uint32_t no_progress_streak,
                                 uint32_t finalize_storm_streak,
                                 uint32_t free_pages,
                                 uint32_t target_free_pages,
                                 uint64_t pending_queue,
                                 uint64_t inflight_queue) {
    int expected = 0;
    if (!g_worker_forced_exit_code.compare_exchange_strong(
            expected,
            exit_code,
            std::memory_order_acq_rel,
            std::memory_order_acquire)) {
        return;
    }

    g_bench_q3_emergency_abort_total.fetch_add(1, std::memory_order_acq_rel);
    if (sb) {
        sb->last_error.store(static_cast<uint32_t>(TachyonError::WORKER_CRASHED),
                             std::memory_order_release);
        sb->state.store(SharedMemoryState::CORRUPTED, std::memory_order_release);
    }
    std::cerr << "[SPEAR][Evict] Forced abort to stop sustained emergency reclaim loop"
              << " reason=" << (reason ? reason : "unknown")
              << " exit_code=" << exit_code
              << " no_progress_streak=" << no_progress_streak
              << " finalize_storm_streak=" << finalize_storm_streak
              << " free_pages=" << free_pages
              << " target_free_pages=" << target_free_pages
              << " pending_queue=" << pending_queue
              << " inflight_queue=" << inflight_queue
              << std::endl;
    g_running.store(false, std::memory_order_release);
}

uint32_t read_used_pages_with_allocator_lock(const SuperBlock* sb) {
    if (!sb) {
        return 0;
    }
    SuperBlock* mutable_sb = const_cast<SuperBlock*>(sb);
    WorkerAllocatorLockGuard guard(mutable_sb->allocator_lock);
    return mutable_sb->used_pages;
}

[[maybe_unused]] BenchQ3MechanismSnapshot capture_bench_q3_mechanism_snapshot(SharedMemoryManager& shm,
                                                             const SuperBlock* sb,
                                                             FileMeta* meta,
                                                             BackgroundFlushPool* mpu_part_pool) {
    BenchQ3MechanismSnapshot snapshot;
    snapshot.multipart_part_size_bytes = g_worker_runtime_tuning.s3_multipart_part_size_bytes.value;
    snapshot.upload_parallelism = static_cast<uint64_t>(g_worker_runtime_tuning.upload_parallelism.value);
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
        snapshot.file_dirty_pages = count_file_dirty_pages(shm, sb, meta);
        snapshot.file_pinned_pages = count_file_pinned_pages(shm, sb, meta);
    }

    if (mpu_part_pool) {
        const BackgroundFlushPoolStats pool_stats = mpu_part_pool->stats();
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

    observe_bench_q3_backpressure(sb);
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
    snapshot.event_write_total = g_bench_q3_event_write_total.load(std::memory_order_acquire);
    snapshot.event_read_miss_total = g_bench_q3_event_read_miss_total.load(std::memory_order_acquire);
    snapshot.range_get_requests = g_bench_q3_range_get_requests.load(std::memory_order_acquire);
    snapshot.range_get_bytes = g_bench_q3_range_get_bytes.load(std::memory_order_acquire);
    snapshot.event_fsync_total = g_bench_q3_event_fsync_total.load(std::memory_order_acquire);
    snapshot.event_close_total = g_bench_q3_event_close_total.load(std::memory_order_acquire);
    snapshot.emergency_flush_total = g_bench_q3_emergency_flush_total.load(std::memory_order_acquire);
    snapshot.emergency_finalize_total = g_bench_q3_emergency_finalize_total.load(std::memory_order_acquire);
    snapshot.emergency_no_progress_total =
        g_bench_q3_emergency_no_progress_total.load(std::memory_order_acquire);
    snapshot.emergency_abort_total = g_bench_q3_emergency_abort_total.load(std::memory_order_acquire);
    if (BackgroundFlushPool* read_miss_pool =
            g_bench_q3_read_miss_pool_observer.load(std::memory_order_acquire)) {
        const BackgroundFlushPoolStats read_miss_stats = read_miss_pool->stats();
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

void maybe_notify_backpressure_gate_open(SuperBlock* sb,
                                         MPURuntimeContext* mpu_ctx,
                                         const char* source_tag) {
    if (!sb) {
        return;
    }

    if (mpu_ctx && active_mpu_states_block_pressure_open(*mpu_ctx, source_tag)) {
        return;
    }

    const BackpressureSnapshot snapshot = read_backpressure_snapshot(sb);
    if (snapshot.gate_state != BackpressureGateState::THROTTLED) {
        return;
    }

    const uint32_t used_pages = read_used_pages_with_allocator_lock(sb);
    if (used_pages >= snapshot.low_watermark_pages) {
        return;
    }

    BackpressureGateState expected = BackpressureGateState::THROTTLED;
    if (!sb->backpressure_gate_state.compare_exchange_strong(expected,
                                                             BackpressureGateState::OPEN,
                                                             std::memory_order_acq_rel,
                                                             std::memory_order_acquire)) {
        return;
    }

    maybe_publish_pressure_authority_open(sb, source_tag);
    const uint32_t wakeup_seq = notify_backpressure_waiters(sb);
    const uint64_t notify_open_total =
        g_bench_q3_backpressure_notify_open_total.fetch_add(1, std::memory_order_acq_rel) + 1;
    std::cout << "[Worker][Backpressure] event=notify_open source="
              << (source_tag ? source_tag : "unknown")
              << " used_pages=" << used_pages
              << " high_pages=" << snapshot.high_watermark_pages
              << " low_pages=" << snapshot.low_watermark_pages
              << " wakeup_seq=" << wakeup_seq
              << " notify_open_total=" << notify_open_total
              << " gate_state=" << backpressure_gate_state_to_cstr(BackpressureGateState::OPEN)
              << std::endl;
}

uint32_t evict_low_value_clean_pages(SharedMemoryManager& shm,
                                     SuperBlock* sb,
                                     PageAllocator& allocator,
                                     BackgroundFlushPool* flush_pool,
                                     BackgroundFlushPool* prefetch_pool,
                                     BackgroundFlushPool* mpu_part_pool,
                                     MPURuntimeContext& mpu_ctx,
                                     uint32_t target_reclaim_pages,
                                     size_t page_size,
                                     bool allow_hot_pages = false) {
    (void)prefetch_pool;
    (void)mpu_part_pool;
    if (target_reclaim_pages == 0) {
        return 0;
    }

    auto* metas = reinterpret_cast<FileMeta*>(static_cast<char*>(shm.get_base()) + sb->meta_area_offset);
    uint32_t reclaimed = 0;

    WorkerAllocatorLockGuard guard(sb->allocator_lock);
    for (uint32_t i = 0; i < sb->max_files && reclaimed < target_reclaim_pages; ++i) {
        FileMeta* meta = &metas[i];
        if (!meta->is_valid || meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
            continue;
        }

        const uint32_t meta_offset = static_cast<uint32_t>(shm.get_offset(meta));
        if (flush_pool && flush_pool->has_pending_or_inflight(meta_offset)) {
            continue;
        }
        const auto active_state = find_active_mpu_state(mpu_ctx, meta_offset);
        const ActiveMPUReclaimSnapshot reclaim_snapshot =
            snapshot_active_mpu_reclaim_state(active_state);

        uint32_t prev = TachyonConfig::NULL_OFFSET;
        uint32_t current = meta->first_page_offset;
        size_t hop_count = 0;
        while (current != TachyonConfig::NULL_OFFSET && reclaimed < target_reclaim_pages) {
            if (++hop_count > sb->total_pages + 1) {
                std::cerr << "[Worker] CRITICAL: Page chain loop detected during adaptive eviction." << std::endl;
#ifndef NDEBUG
                std::abort();
#endif
                break;
            }
            if (!is_valid_page_offset(sb, current)) {
                std::cerr << "[Worker] CRITICAL: Invalid page offset during adaptive eviction: " << current << std::endl;
#ifndef NDEBUG
                std::abort();
#endif
                break;
            }

            Page* page = reinterpret_cast<Page*>(shm.get_ptr(current));
            const uint32_t next = page->next_offset;

            const PageState state = page->state.load(std::memory_order_acquire);
            const uint32_t pin_count = page->pin_count.load(std::memory_order_acquire);
            const uint32_t page_idx = static_cast<uint32_t>(page->file_offset / page_size);

            const bool is_allocated_placeholder =
                (state == PageState::ALLOCATED) &&
                page_is_reclaimable_allocated_placeholder(page);
            const bool can_evict_ready_page =
                (state == PageState::READY) &&
                !page_has_unflushed_writes(page) &&
                (pin_count == 0) &&
                (allow_hot_pages || is_low_value_page_for_eviction(meta, page_idx)) &&
                page_is_runtime_evictable_with_active_mpu(page, reclaim_snapshot);
            const bool can_evict = is_allocated_placeholder || can_evict_ready_page;

            if (can_evict) {
                if (prev == TachyonConfig::NULL_OFFSET) {
                    meta->first_page_offset = next;
                } else {
                    Page* prev_page = reinterpret_cast<Page*>(shm.get_ptr(prev));
                    prev_page->next_offset = next;
                }
                if (meta->last_page_offset == current) {
                    meta->last_page_offset = prev;
                }
                allocator.deallocate_under_lock(current);
                reclaimed++;
                current = next;
                continue;
            }

            prev = current;
            current = next;
        }

        if (meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
            meta->last_page_offset = TachyonConfig::NULL_OFFSET;
        }
    }

    return reclaimed;
}

uint32_t evict_pressure_clean_pages_any_value(SharedMemoryManager& shm,
                                              SuperBlock* sb,
                                              PageAllocator& allocator,
                                              BackgroundFlushPool* flush_pool,
                                              BackgroundFlushPool* prefetch_pool,
                                              BackgroundFlushPool* mpu_part_pool,
                                              MPURuntimeContext& mpu_ctx,
                                              uint32_t target_reclaim_pages,
                                              size_t page_size) {
    return evict_low_value_clean_pages(
        shm,
        sb,
        allocator,
        flush_pool,
        prefetch_pool,
        mpu_part_pool,
        mpu_ctx,
        target_reclaim_pages,
        page_size,
        true);
}

std::vector<uint32_t> clear_dirty_bits_for_emergency_flush(SharedMemoryManager& shm,
                                                           const SuperBlock* sb,
                                                           FileMeta* meta) {
    std::vector<uint32_t> dirty_pages;
    if (!meta || meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
        return dirty_pages;
    }

    SuperBlock* sb_mut = static_cast<SuperBlock*>(shm.get_base());
    WorkerAllocatorLockGuard guard(sb_mut->allocator_lock);

    uint32_t current = meta->first_page_offset;
    size_t hop_count = 0;
    while (current != TachyonConfig::NULL_OFFSET) {
        if (++hop_count > sb->total_pages + 1) {
            std::cerr << "[Worker] CRITICAL: Page chain loop detected while preparing emergency flush." << std::endl;
#ifndef NDEBUG
            std::abort();
#endif
            dirty_pages.clear();
            return dirty_pages;
        }
        if (!is_valid_page_offset(sb, current)) {
            std::cerr << "[Worker] CRITICAL: Invalid page offset while preparing emergency flush: "
                      << current << std::endl;
#ifndef NDEBUG
            std::abort();
#endif
            dirty_pages.clear();
            return dirty_pages;
        }

        Page* page = reinterpret_cast<Page*>(shm.get_ptr(current));
        if (page_has_unflushed_writes(page)) {
            dirty_pages.push_back(current);
        }
        current = page->next_offset;
    }

    return dirty_pages;
}

void restore_dirty_bits_after_failed_flush(SharedMemoryManager& shm,
                                           const SuperBlock* sb,
                                           FileMeta* meta,
                                           const std::vector<uint32_t>& dirty_pages) {
    (void)shm;
    (void)sb;
    (void)meta;
    (void)dirty_pages;
}

struct EmergencyNoopFlushCandidateSnapshot {
    bool detected = false;
    bool has_active_mpu_state = false;
    bool has_inflight_parts = false;
    bool has_materializable_missing_parts_work = false;
    uint32_t pending_parts = 0;
    uint32_t pinned_pages = 0;
    uint32_t dirty_pages = 0;
};

uint32_t emergency_flush_dirty_files(Aws::S3::S3Client& s3_client,
                                     SharedMemoryManager& shm,
                                     const SuperBlock* sb,
                                     const std::string& bucket_name,
                                     BackgroundFlushPool* flush_pool,
                                     BackgroundFlushPool* read_miss_pool,
                                     BackgroundFlushPool* prefetch_pool,
                                     BackgroundFlushPool* mpu_part_pool,
                                     MPURuntimeContext& mpu_ctx,
                                     bool* out_noop_flush_detected = nullptr,
                                     EmergencyNoopFlushCandidateSnapshot* out_noop_flush_candidate = nullptr) {
    if (out_noop_flush_detected) {
        *out_noop_flush_detected = false;
    }
    if (out_noop_flush_candidate) {
        *out_noop_flush_candidate = EmergencyNoopFlushCandidateSnapshot{};
    }
    auto* metas = reinterpret_cast<FileMeta*>(static_cast<char*>(shm.get_base()) + sb->meta_area_offset);
    uint32_t flushed_files = 0;
    const uint32_t max_files_per_pass = worker_emergency_flush_max_files_per_pass();

    for (uint32_t i = 0; i < sb->max_files && flushed_files < max_files_per_pass; ++i) {
        FileMeta* meta = &metas[i];
        if (!meta->is_valid || meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
            continue;
        }

        if (!file_has_dirty_pages(shm, sb, meta)) {
            continue;
        }

        const uint32_t meta_offset = static_cast<uint32_t>(shm.get_offset(meta));
        // Do not block the main event loop on emergency maintenance. If a file still
        // has foreground/background worker activity, leave it for a later pass so
        // READ_MISS events can keep draining instead of sitting in FETCHING.
        if ((flush_pool && flush_pool->has_pending_or_inflight(meta_offset)) ||
            (read_miss_pool && read_miss_pool->has_pending_or_inflight(meta_offset)) ||
            (prefetch_pool && prefetch_pool->has_pending_or_inflight(meta_offset)) ||
            (mpu_part_pool && mpu_part_pool->has_pending_or_inflight(meta_offset))) {
            continue;
        }

        std::vector<uint32_t> flushed_dirty_pages =
            clear_dirty_bits_for_emergency_flush(shm, sb, meta);
        if (flushed_dirty_pages.empty()) {
            continue;
        }

        std::cout << "[SPEAR][Evict] Emergency flush for dirty file: "
                  << meta->filename << std::endl;
        bool scheduled_dirty_work = false;
        const bool success = upload_file_to_s3(
            s3_client,
            shm,
            sb,
            bucket_name,
            meta,
            mpu_part_pool,
            mpu_ctx,
            "EMERGENCY_FLUSH",
            false,
            nullptr,
            &scheduled_dirty_work
        );
        if (!success) {
            std::cerr << "[SPEAR][Evict] Emergency flush failed for " << meta->filename << std::endl;
            restore_dirty_bits_after_failed_flush(shm, sb, meta, flushed_dirty_pages);
            continue;
        }
        if (!scheduled_dirty_work) {
            if (out_noop_flush_detected) {
                *out_noop_flush_detected = true;
            }
            if (out_noop_flush_candidate && !out_noop_flush_candidate->detected) {
                const std::shared_ptr<MPUState> active_state = find_active_mpu_state(mpu_ctx, meta_offset);
                const ActiveMPUPressureSnapshot pressure_snapshot =
                    snapshot_active_mpu_pressure_state(active_state);
                out_noop_flush_candidate->detected = true;
                out_noop_flush_candidate->has_active_mpu_state = pressure_snapshot.has_state;
                out_noop_flush_candidate->has_inflight_parts = pressure_snapshot.has_inflight_parts;
                out_noop_flush_candidate->has_materializable_missing_parts_work =
                    active_mpu_has_materializable_missing_finalize_parts_work(meta, active_state);
                out_noop_flush_candidate->pending_parts = pressure_snapshot.pending_parts;
                out_noop_flush_candidate->pinned_pages = count_file_pinned_pages(shm, sb, meta);
                out_noop_flush_candidate->dirty_pages = count_file_dirty_pages(shm, sb, meta);
            }
            std::cout << "[SPEAR][Evict] Emergency flush skipped: no dirty MPU part was schedulable"
                      << " file=" << meta->filename
                      << std::endl;
            restore_dirty_bits_after_failed_flush(shm, sb, meta, flushed_dirty_pages);
            continue;
        }

        const uint64_t emergency_flush_total =
            g_bench_q3_emergency_flush_total.fetch_add(1, std::memory_order_acq_rel) + 1;
        flushed_files++;
        std::cout << "[SPEAR][Evict] Emergency flush completed"
                  << " file=" << meta->filename
                  << " emergency_flush_total=" << emergency_flush_total
                  << std::endl;
    }

    return flushed_files;
}

uint32_t target_free_pages_for_adaptive_eviction(const SuperBlock* sb, uint32_t total_pages) {
    uint32_t target_free_pages = std::max<uint32_t>(
        1,
        static_cast<uint32_t>(static_cast<double>(total_pages) * worker_eviction_target_free_ratio())
    );

    const BackpressureSnapshot snapshot = read_backpressure_snapshot(sb);
    if (snapshot.gate_state != BackpressureGateState::DISABLED) {
        const uint32_t min_free_pages_for_open =
            (snapshot.low_watermark_pages == 0)
                ? total_pages
                : ((snapshot.low_watermark_pages >= total_pages)
                       ? 1
                       : (total_pages - snapshot.low_watermark_pages + 1));
        target_free_pages = std::max(target_free_pages, min_free_pages_for_open);
    }

    return std::min(target_free_pages, total_pages);
}

uint32_t emergency_finalize_active_mpu_files(Aws::S3::S3Client& s3_client,
                                             SharedMemoryManager& shm,
                                             SuperBlock* sb,
                                             PageAllocator& allocator,
                                             const std::string& bucket_name,
                                             BackgroundFlushPool* flush_pool,
                                             BackgroundFlushPool* read_miss_pool,
                                             BackgroundFlushPool* prefetch_pool,
                                             BackgroundFlushPool* mpu_part_pool,
                                             MPURuntimeContext& mpu_ctx,
                                             uint32_t target_free_pages,
                                             AdaptiveEvictionEmergencyState* emergency_state,
                                             bool allow_dispatch_contended_finalize,
                                             bool allow_pending_mpu_work) {
    if (!sb || !mpu_part_pool || target_free_pages == 0) {
        return 0;
    }

    const auto min_interval = worker_emergency_finalize_min_interval();
    const auto now = std::chrono::steady_clock::now();
    if (emergency_state &&
        emergency_state->last_finalize_attempt != std::chrono::steady_clock::time_point::min() &&
        min_interval.count() > 0 &&
        (now - emergency_state->last_finalize_attempt) < min_interval) {
        return 0;
    }

    auto* metas = reinterpret_cast<FileMeta*>(static_cast<char*>(shm.get_base()) + sb->meta_area_offset);
    const size_t page_size = TachyonConfig::Get().page_size;
    const auto no_progress_cooldown = std::chrono::milliseconds(kEmergencyFinalizeNoProgressCooldownMs);
    uint32_t finalized_files = 0;
    bool finalize_attempted = false;

    for (uint32_t i = 0; i < sb->max_files && allocator.get_free_count() < target_free_pages; ++i) {
        if (!allow_dispatch_contended_finalize && !sb->ring_buffer.is_empty()) {
            break;
        }

        FileMeta* meta = &metas[i];
        if (!meta->is_valid || meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
            continue;
        }

        const uint32_t meta_offset = static_cast<uint32_t>(shm.get_offset(meta));
        const auto active_state = find_active_mpu_state(mpu_ctx, meta_offset);
        const ActiveMPUPressureSnapshot pressure_snapshot =
            snapshot_active_mpu_pressure_state(active_state);
        const bool meta_has_dirty_pages = file_has_dirty_pages(shm, sb, meta);
        const bool meta_has_missing_finalize_parts_work =
            active_mpu_has_materializable_missing_finalize_parts_work(meta, active_state);
        const bool needs_pressure_finalize = active_mpu_needs_pressure_finalize(pressure_snapshot);
        const bool needs_finalize_rescue_work =
            allow_pending_mpu_work && (meta_has_dirty_pages || meta_has_missing_finalize_parts_work);
        if (!needs_pressure_finalize && !needs_finalize_rescue_work) {
            continue;
        }

        if ((flush_pool && flush_pool->has_pending_or_inflight(meta_offset)) ||
            (read_miss_pool && read_miss_pool->has_pending_or_inflight(meta_offset)) ||
            (prefetch_pool && prefetch_pool->has_pending_or_inflight(meta_offset)) ||
            ((!allow_pending_mpu_work) &&
             mpu_part_pool && mpu_part_pool->has_pending_or_inflight(meta_offset))) {
            continue;
        }

        const bool meta_has_pending_mpu_work =
            mpu_part_pool && mpu_part_pool->has_pending_or_inflight(meta_offset);
        const uint32_t pinned_pages = count_file_pinned_pages(shm, sb, meta);
        // In the throttled pressure-scan mode we must tolerate the smallest residual pin window,
        // otherwise finalize can never run on the hot file that is causing pressure. Keep the
        // exception narrow: allow a single residual pin, or the pins that clearly belong to
        // pending/in-flight MPU work for this same file.
        const bool allow_pinned_pressure_finalize = tachyon::worker::active_mpu_can_force_finalize_under_pressure({
            .gate_throttled = true,
            .allow_pending_mpu_work = allow_pending_mpu_work,
            .has_pending_mpu_part_work = meta_has_pending_mpu_work,
            .has_dirty_tail_or_missing_parts_work =
                meta_has_dirty_pages || meta_has_missing_finalize_parts_work,
            .has_inflight_parts = pressure_snapshot.has_inflight_parts,
            .pending_parts = pressure_snapshot.pending_parts,
            .pinned_pages = pinned_pages,
        });
        std::cout << "[SPEAR][Evict] pressure-finalize decision for file="
                  << (meta ? meta->filename : std::string("<unknown>"))
                  << " meta_offset=" << meta_offset
                  << " bucket=" << bucket_name
                  << " gate_throttled=1"
                  << " has_inflight_parts=" << (pressure_snapshot.has_inflight_parts ? 1 : 0)
                  << " pending_parts=" << pressure_snapshot.pending_parts
                  << " pinned_pages=" << pinned_pages
                  << " result=" << (allow_pinned_pressure_finalize ? 1 : 0)
                  << std::endl;
        if (pinned_pages != 0 && !allow_pinned_pressure_finalize) {
            continue;
        }

        AdaptiveEvictionEmergencyState::FinalizeMetaState* per_meta_state = nullptr;
        const auto candidate_now = std::chrono::steady_clock::now();
        const uint64_t logical_dirty_before =
            compute_file_logical_dirty_bytes(shm, sb, meta, page_size);
        if (emergency_state) {
            per_meta_state = &emergency_state->finalize_meta_state[meta_offset];
            const bool dirty_not_advanced_since_last =
                (per_meta_state->last_logical_dirty_bytes != std::numeric_limits<uint64_t>::max()) &&
                (logical_dirty_before <= per_meta_state->last_logical_dirty_bytes);
            if (per_meta_state->cooldown_until != std::chrono::steady_clock::time_point::min() &&
                candidate_now < per_meta_state->cooldown_until &&
                dirty_not_advanced_since_last) {
                const auto remaining_ms = std::chrono::duration_cast<std::chrono::milliseconds>(
                    per_meta_state->cooldown_until - candidate_now);
                std::cout << "[SPEAR][Evict] Emergency finalize cooldown skip"
                          << " file=" << meta->filename
                          << " logical_dirty_before=" << logical_dirty_before
                          << " logical_dirty_last=" << per_meta_state->last_logical_dirty_bytes
                          << " no_progress_streak=" << per_meta_state->no_progress_streak
                          << " cooldown_remaining_ms=" << remaining_ms.count()
                          << std::endl;
                continue;
            }
        }

        std::cout << "[SPEAR][Evict] Emergency finalize for active MPU file: "
                  << meta->filename
                  << " pending_parts=" << pressure_snapshot.pending_parts
                  << " inflight_parts=" << (pressure_snapshot.has_inflight_parts ? 1 : 0)
                  << " pinned_pages=" << pinned_pages
                  << " meta_has_pending_mpu=" << (meta_has_pending_mpu_work ? 1 : 0)
                  << " allow_dispatch_contended=" << (allow_dispatch_contended_finalize ? 1 : 0)
                  << " allow_pending_mpu=" << (allow_pending_mpu_work ? 1 : 0)
                  << std::endl;
        if (emergency_state && !finalize_attempted) {
            emergency_state->last_finalize_attempt = candidate_now;
        }
        finalize_attempted = true;
        const uint64_t emergency_finalize_total =
            g_bench_q3_emergency_finalize_total.fetch_add(1, std::memory_order_acq_rel) + 1;

        FinalizeFailureInfo finalize_failure_info;
        const bool success = upload_file_to_s3(
            s3_client,
            shm,
            sb,
            bucket_name,
            meta,
            mpu_part_pool,
            mpu_ctx,
            "EMERGENCY_FINALIZE",
            true,
            &finalize_failure_info
        );
        if (!success) {
            std::cerr << "[SPEAR][Evict] Emergency finalize failed for "
                      << meta->filename
                      << " failure_class="
                      << finalize_failure_class_to_cstr(finalize_failure_info.failure_class)
                      << " retryable=" << (finalize_failure_info.retryable ? 1 : 0)
                      << " part_number=" << finalize_failure_info.part_number
                      << " part_offset=" << finalize_failure_info.part_offset
                      << " part_size=" << finalize_failure_info.part_size
                      << std::endl;
            if (per_meta_state) {
                if (finalize_failure_info.retryable) {
                    per_meta_state->no_progress_streak = 0;
                    per_meta_state->cooldown_until = std::chrono::steady_clock::time_point::min();
                    per_meta_state->last_logical_dirty_bytes = logical_dirty_before;
                    std::cout << "[SPEAR][Evict] Emergency finalize retryable failure"
                              << " file=" << meta->filename
                              << " failure_class="
                              << finalize_failure_class_to_cstr(finalize_failure_info.failure_class)
                              << " logical_dirty_before=" << logical_dirty_before
                              << " no_progress_streak=" << per_meta_state->no_progress_streak
                              << " cooldown_until_set=0"
                              << std::endl;
                    continue;
                }
                const bool dirty_advanced_since_last =
                    (per_meta_state->last_logical_dirty_bytes == std::numeric_limits<uint64_t>::max()) ||
                    (logical_dirty_before > per_meta_state->last_logical_dirty_bytes);
                per_meta_state->no_progress_streak = dirty_advanced_since_last
                                                         ? 0
                                                         : (per_meta_state->no_progress_streak + 1);
                per_meta_state->last_logical_dirty_bytes = logical_dirty_before;
                if (per_meta_state->no_progress_streak >=
                    kEmergencyFinalizeNoProgressCooldownStreak) {
                    per_meta_state->cooldown_until = candidate_now + no_progress_cooldown;
                }
                std::cout << "[SPEAR][Evict] Emergency finalize no-progress tracking"
                          << " file=" << meta->filename
                          << " failure_class="
                          << finalize_failure_class_to_cstr(finalize_failure_info.failure_class)
                          << " logical_dirty_before=" << logical_dirty_before
                          << " logical_dirty_after=NA"
                          << " no_progress_streak=" << per_meta_state->no_progress_streak
                          << " cooldown_until_set="
                          << ((per_meta_state->cooldown_until !=
                               std::chrono::steady_clock::time_point::min())
                                  ? 1
                                  : 0)
                          << std::endl;
            }
            continue;
        }

        const uint64_t logical_dirty_after =
            compute_file_logical_dirty_bytes(shm, sb, meta, page_size);
        if (per_meta_state) {
            const bool dirty_advanced_since_last =
                (per_meta_state->last_logical_dirty_bytes == std::numeric_limits<uint64_t>::max()) ||
                (logical_dirty_before > per_meta_state->last_logical_dirty_bytes);
            const bool attempt_reduced_dirty = logical_dirty_after < logical_dirty_before;
            if (dirty_advanced_since_last || attempt_reduced_dirty) {
                per_meta_state->no_progress_streak = 0;
                per_meta_state->cooldown_until = std::chrono::steady_clock::time_point::min();
            } else {
                per_meta_state->no_progress_streak++;
                if (per_meta_state->no_progress_streak >=
                    kEmergencyFinalizeNoProgressCooldownStreak) {
                    per_meta_state->cooldown_until = candidate_now + no_progress_cooldown;
                }
            }
            per_meta_state->last_logical_dirty_bytes = logical_dirty_after;
            std::cout << "[SPEAR][Evict] Emergency finalize dirty progress"
                      << " file=" << meta->filename
                      << " logical_dirty_before=" << logical_dirty_before
                      << " logical_dirty_after=" << logical_dirty_after
                      << " no_progress_streak=" << per_meta_state->no_progress_streak
                      << " cooldown_until_set="
                      << ((per_meta_state->cooldown_until !=
                           std::chrono::steady_clock::time_point::min())
                              ? 1
                              : 0)
                      << std::endl;
        }

        finalized_files++;
        std::cout << "[SPEAR][Evict] Emergency finalize completed"
                  << " file=" << meta->filename
                  << " emergency_finalize_total=" << emergency_finalize_total
                  << std::endl;

        const uint32_t free_after_finalize = allocator.get_free_count();
        uint32_t reclaim_after_finalize =
            (free_after_finalize < target_free_pages) ? (target_free_pages - free_after_finalize) : 0;
        if (reclaim_after_finalize > 0) {
            reclaim_after_finalize =
                std::min<uint32_t>(reclaim_after_finalize, worker_eviction_batch_pages());
            const uint32_t reclaimed_after_finalize = evict_low_value_clean_pages(
                shm,
                sb,
                allocator,
                flush_pool,
                prefetch_pool,
                mpu_part_pool,
                mpu_ctx,
                reclaim_after_finalize,
                TachyonConfig::Get().page_size,
                true
            );
            if (reclaimed_after_finalize > 0) {
                std::cout << "[SPEAR][Evict] Reclaimed " << reclaimed_after_finalize
                          << " pages after emergency finalize. Free pool: "
                          << allocator.get_free_count()
                          << "/" << allocator.get_total_count() << std::endl;
            }
        }

        maybe_notify_backpressure_gate_open(sb, &mpu_ctx, "adaptive_emergency_finalize");
        break;
    }

    return finalized_files;
}

uint32_t reclaim_low_value_uploaded_clean_pages_under_pressure(
    SharedMemoryManager& shm,
    const SuperBlock* sb,
    MPURuntimeContext& mpu_ctx,
    uint32_t target_reclaim_pages) {
    if (!sb || target_reclaim_pages == 0) {
        return 0;
    }

    auto* metas = reinterpret_cast<FileMeta*>(static_cast<char*>(shm.get_base()) + sb->meta_area_offset);
    PageAllocator allocator(shm.get_base());
    uint32_t reclaimed_pages = 0;
    const uint64_t page_size = static_cast<uint64_t>(TachyonConfig::Get().page_size);
    SuperBlock* sb_mut = static_cast<SuperBlock*>(shm.get_base());
    WorkerAllocatorLockGuard guard(sb_mut->allocator_lock);

    for (uint32_t i = 0; i < sb->max_files && reclaimed_pages < target_reclaim_pages; ++i) {
        FileMeta* meta = &metas[i];
        if (!meta->is_valid || meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
            continue;
        }

        const uint32_t meta_offset = static_cast<uint32_t>(shm.get_offset(meta));
        const auto active_state = find_active_mpu_state(mpu_ctx, meta_offset);
        const ActiveMPUReclaimSnapshot reclaim_snapshot =
            snapshot_active_mpu_reclaim_state(active_state);

        uint32_t prev = TachyonConfig::NULL_OFFSET;
        uint32_t current = meta->first_page_offset;
        size_t hop_count = 0;
        uint32_t reclaimed_for_meta = 0;
        while (current != TachyonConfig::NULL_OFFSET && reclaimed_pages < target_reclaim_pages) {
            if (++hop_count > sb->total_pages + 1) {
                std::cerr << "[Worker] CRITICAL: Page chain loop detected during pressure uploaded-clean reclaim." << std::endl;
#ifndef NDEBUG
                std::abort();
#endif
                break;
            }
            if (!is_valid_page_offset(sb, current)) {
                std::cerr << "[Worker] CRITICAL: Invalid page offset during pressure uploaded-clean reclaim: " << current << std::endl;
#ifndef NDEBUG
                std::abort();
#endif
                break;
            }

            Page* page = reinterpret_cast<Page*>(shm.get_ptr(current));
            const uint32_t next = page->next_offset;
            const PageState page_state = page->state.load(std::memory_order_acquire);
            const uint32_t pin_count = page->pin_count.load(std::memory_order_acquire);
            const uint32_t page_idx = static_cast<uint32_t>(page->file_offset / page_size);
            const bool is_allocated_placeholder =
                (page_state == PageState::ALLOCATED) &&
                page_is_reclaimable_allocated_placeholder(page);
            const bool can_reclaim_ready_page =
                (page_state == PageState::READY) &&
                !page_has_unflushed_writes(page) &&
                (pin_count == 0) &&
                is_low_value_page_for_eviction(meta, page_idx) &&
                page_is_runtime_evictable_with_active_mpu(page, reclaim_snapshot);
            const bool can_reclaim = is_allocated_placeholder || can_reclaim_ready_page;

            if (!can_reclaim) {
                prev = current;
                current = next;
                continue;
            }

            if (prev == TachyonConfig::NULL_OFFSET) {
                meta->first_page_offset = next;
            } else {
                Page* prev_page = reinterpret_cast<Page*>(shm.get_ptr(prev));
                prev_page->next_offset = next;
            }
            if (meta->last_page_offset == current) {
                meta->last_page_offset = prev;
            }
            allocator.deallocate_under_lock(current);
            reclaimed_pages++;
            reclaimed_for_meta++;
            current = next;
        }

        if (meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
            meta->last_page_offset = TachyonConfig::NULL_OFFSET;
        }

        if (reclaimed_for_meta > 0) {
            std::cout << "[SPEAR][Evict] Pressure reclaimed uploaded-clean pages"
                      << " file=" << meta->filename
                      << " meta_offset=" << meta_offset
                      << " active_mpu_present=" << (reclaim_snapshot.has_state ? 1 : 0)
                      << " reclaimed_pages=" << reclaimed_for_meta
                      << " remaining_budget=" << (target_reclaim_pages - reclaimed_pages)
                      << std::endl;
        }
    }

    return reclaimed_pages;
}

void maybe_run_adaptive_eviction(Aws::S3::S3Client& s3_client,
                                 SharedMemoryManager& shm,
                                 SuperBlock* sb,
                                 PageAllocator& allocator,
                                 const std::string& bucket_name,
                                 BackgroundFlushPool* flush_pool,
                                 BackgroundFlushPool* read_miss_pool,
                                 BackgroundFlushPool* prefetch_pool,
                                 BackgroundFlushPool* mpu_part_pool,
                                 MPURuntimeContext& mpu_ctx) {
    static AdaptiveEvictionEmergencyState emergency_state;
    const uint32_t total_pages = allocator.get_total_count();
    if (total_pages == 0) {
        return;
    }

    const uint32_t free_pages = allocator.get_free_count();
    const BackgroundFlushPoolStats pool_stats =
        mpu_part_pool ? mpu_part_pool->stats() : BackgroundFlushPoolStats{};
    const BackpressureSnapshot backpressure_snapshot = read_backpressure_snapshot(sb);
    const bool gate_throttled =
        backpressure_snapshot.gate_state == BackpressureGateState::THROTTLED;
    if (gate_throttled) {
        maybe_begin_pressure_authority_throttled_episode(sb, "adaptive_tick");
    }
    const uint32_t target_free_pages = target_free_pages_for_adaptive_eviction(sb, total_pages);
    const bool within_pressure_window = free_pages < target_free_pages;
    ScopedTimingMaxRecorder eviction_pressure_timer(
        &g_bench_q3_dispatcher_eviction_pressure_ms_max,
        within_pressure_window || gate_throttled);
    const bool demand_read_miss_active =
        (read_miss_pool && read_miss_pool->has_pending_or_inflight());
    const bool pending_dispatch_events = sb && !sb->ring_buffer.is_empty();
    const bool dispatch_contended = demand_read_miss_active || pending_dispatch_events;
    const auto eviction_now = std::chrono::steady_clock::now();
    const bool foreground_quiet =
        emergency_state.last_foreground_busy == std::chrono::steady_clock::time_point::min() ||
        (eviction_now - emergency_state.last_foreground_busy) >=
            std::chrono::milliseconds(kEmergencyFinalizeForegroundQuietMs);
    if (dispatch_contended) {
        emergency_state.last_foreground_busy = eviction_now;
    }
    const bool prethrottle_finalize_only = false;
    if (!emergency_state.initialized) {
        emergency_state.initialized = true;
        snapshot_adaptive_eviction_state(emergency_state, free_pages, pool_stats);
    }
    const double free_ratio = static_cast<double>(free_pages) / static_cast<double>(total_pages);
    if (!within_pressure_window &&
        free_ratio > worker_eviction_trigger_free_ratio() &&
        !gate_throttled) {
        reset_adaptive_eviction_episode(emergency_state, free_pages, pool_stats);
        return;
    }

    uint32_t need_reclaim = (free_pages < target_free_pages) ? (target_free_pages - free_pages) : 0;
    if (need_reclaim == 0) {
        reset_adaptive_eviction_episode(emergency_state, free_pages, pool_stats);
        return;
    }
    need_reclaim = std::min<uint32_t>(need_reclaim, worker_eviction_batch_pages());

    uint32_t reclaimed_clean = 0;
    const bool allow_runtime_clean_reclaim =
        !gate_throttled &&
        (free_ratio <= worker_eviction_trigger_free_ratio());
    if (allow_runtime_clean_reclaim) {
        reclaimed_clean = evict_low_value_clean_pages(
            shm,
            sb,
            allocator,
            flush_pool,
            prefetch_pool,
            mpu_part_pool,
            mpu_ctx,
            need_reclaim,
            TachyonConfig::Get().page_size
        );

        if (reclaimed_clean > 0) {
            std::cout << "[SPEAR][Evict] Reclaimed " << reclaimed_clean
                      << " clean pages. Free pool: " << allocator.get_free_count()
                      << "/" << total_pages << std::endl;
            maybe_notify_backpressure_gate_open(sb, &mpu_ctx, "adaptive_clean");
        }
    } else if (gate_throttled) {
        std::cout << "[SPEAR][Evict] Throttled gate; deferring clean reclaim in favor of finalize"
                  << " free_pages=" << free_pages
                  << " target_free_pages=" << target_free_pages
                  << std::endl;
    } else if (within_pressure_window && !foreground_quiet) {
        std::cout << "[SPEAR][Evict] Pre-throttle pressure window; foreground recently busy so prefer flush over finalize"
                  << " free_pages=" << free_pages
                  << " target_free_pages=" << target_free_pages
                  << std::endl;
    } else if (within_pressure_window) {
        std::cout << "[SPEAR][Evict] Pre-throttle pressure window; favoring flush/finalize over clean reclaim"
                  << " free_pages=" << free_pages
                  << " target_free_pages=" << target_free_pages
                  << std::endl;
    }

    uint32_t reclaimed_uploaded_clean = 0;
    if (allocator.get_free_count() < target_free_pages && within_pressure_window) {
        const uint32_t free_now = allocator.get_free_count();
        const uint32_t uploaded_clean_need_reclaim =
            std::min<uint32_t>(target_free_pages - free_now, worker_eviction_batch_pages());
        reclaimed_uploaded_clean = reclaim_low_value_uploaded_clean_pages_under_pressure(
            shm,
            sb,
            mpu_ctx,
            uploaded_clean_need_reclaim);
        if (reclaimed_uploaded_clean > 0) {
            std::cout << "[SPEAR][Evict] Pressure reclaimed " << reclaimed_uploaded_clean
                      << " uploaded clean pages. Free pool: " << allocator.get_free_count()
                      << "/" << total_pages << std::endl;
            maybe_notify_backpressure_gate_open(sb, &mpu_ctx, "adaptive_uploaded_clean");
        }
    }

    if (allocator.get_free_count() < target_free_pages && gate_throttled) {
        const uint32_t free_now = allocator.get_free_count();
        const uint32_t pressure_clean_need_reclaim =
            std::min<uint32_t>(target_free_pages - free_now, worker_eviction_batch_pages());
        const uint32_t reclaimed_pressure_clean = evict_pressure_clean_pages_any_value(
            shm,
            sb,
            allocator,
            flush_pool,
            prefetch_pool,
            mpu_part_pool,
            mpu_ctx,
            pressure_clean_need_reclaim,
            TachyonConfig::Get().page_size);
        if (reclaimed_pressure_clean > 0) {
            reclaimed_clean += reclaimed_pressure_clean;
            std::cout << "[SPEAR][Evict] Throttled pressure reclaimed "
                      << reclaimed_pressure_clean
                      << " clean pages (hot-page reclaim enabled). Free pool: "
                      << allocator.get_free_count() << "/" << total_pages << std::endl;
            maybe_notify_backpressure_gate_open(sb, &mpu_ctx, "adaptive_pressure_clean_any");
        }
    }

    if (allocator.get_free_count() >= target_free_pages) {
        reset_adaptive_eviction_episode(
            emergency_state,
            allocator.get_free_count(),
            pool_stats);
        return;
    }

    // Under normal contention, let dispatcher/read-miss drain first.
    // Once the live foreground queues are actually empty, do not keep blocking pressure finalize
    // solely because the quiet-window hysteresis has not elapsed yet.
    const bool foreground_dispatch_quiet = !dispatch_contended;
    // Under critical pressure, allow bounded emergency maintenance to avoid deadlock.
    const bool allow_pressure_finalize_scan =
        gate_throttled && (foreground_quiet || foreground_dispatch_quiet);
    if (dispatch_contended) {
        if (allow_pressure_finalize_scan) {
            std::cout << "[SPEAR][Evict] Pressure window allowing bounded finalize scan under contention"
                      << " free_pages=" << allocator.get_free_count()
                      << " target_free_pages=" << target_free_pages
                      << " demand_read_miss_active=" << (demand_read_miss_active ? 1 : 0)
                      << " pending_dispatch_events=" << (pending_dispatch_events ? 1 : 0)
                      << std::endl;
        } else {
            const uint32_t free_now = allocator.get_free_count();
            const uint32_t critical_free_floor = target_free_pages;
            const bool critical_pressure = free_now <= critical_free_floor;
            if (!critical_pressure) {
                // Leaving the critical-pressure episode should drop finalize cooldown state so
                // future pressure spikes can re-evaluate from fresh dirty-byte observations.
                reset_adaptive_eviction_episode(emergency_state, free_now, pool_stats);
                return;
            }

            const auto now_contended = std::chrono::steady_clock::now();
            const auto contended_interval =
                std::chrono::milliseconds(kEmergencyContendedMaintenanceMinIntervalMs);
            if (emergency_state.last_contended_maintenance != std::chrono::steady_clock::time_point::min() &&
                contended_interval.count() > 0 &&
                (now_contended - emergency_state.last_contended_maintenance) < contended_interval) {
                snapshot_adaptive_eviction_state(emergency_state, free_now, pool_stats);
                return;
            }
            emergency_state.last_contended_maintenance = now_contended;

            std::cout << "[SPEAR][Evict] Critical pressure under contention, allowing bounded emergency maintenance"
                      << " free_pages=" << free_now
                      << " critical_floor=" << critical_free_floor
                      << " target_free_pages=" << target_free_pages
                      << " demand_read_miss_active=" << (demand_read_miss_active ? 1 : 0)
                      << " pending_dispatch_events=" << (pending_dispatch_events ? 1 : 0)
                      << std::endl;
        }
    }

    bool noop_flush_detected = false;
    EmergencyNoopFlushCandidateSnapshot noop_flush_candidate;
    uint32_t flushed_files = 0;
    if (!prethrottle_finalize_only) {
        flushed_files = emergency_flush_dirty_files(
            s3_client,
            shm,
            sb,
            bucket_name,
            flush_pool,
            read_miss_pool,
            prefetch_pool,
            mpu_part_pool,
            mpu_ctx,
            &noop_flush_detected,
            &noop_flush_candidate
        );
    } else {
        std::cout << "[SPEAR][Evict] Pre-throttle pressure window; skipping emergency flush and waiting for a cheaper finalize candidate"
                  << " free_pages=" << allocator.get_free_count()
                  << " target_free_pages=" << target_free_pages
                  << " foreground_quiet=" << (foreground_quiet ? 1 : 0)
                  << std::endl;
    }

    uint32_t finalized_files = 0;
    if (allocator.get_free_count() < target_free_pages) {
        finalized_files = emergency_finalize_active_mpu_files(
            s3_client,
            shm,
            sb,
            allocator,
            bucket_name,
            flush_pool,
            read_miss_pool,
            prefetch_pool,
            mpu_part_pool,
            mpu_ctx,
            target_free_pages,
            &emergency_state,
            allow_pressure_finalize_scan,
            allow_pressure_finalize_scan
        );
        if (allocator.get_free_count() >= target_free_pages) {
            reset_adaptive_eviction_episode(
                emergency_state,
                allocator.get_free_count(),
                pool_stats);
            return;
        }
    }

    if (flushed_files == 0 && finalized_files == 0) {
        if (noop_flush_detected) {
            PressureAuthoritySnapshot authority_snapshot = read_pressure_authority_snapshot(sb);
            const bool terminal_explicit_fail_already_published =
                authority_snapshot.phase == PressureAuthorityPhase::TERMINAL &&
                authority_snapshot.terminal_outcome == PressureAuthorityTerminalOutcome::EXPLICIT_FAIL;
            if (!terminal_explicit_fail_already_published) {
                if (authority_snapshot.phase != PressureAuthorityPhase::THROTTLED) {
                    maybe_begin_pressure_authority_throttled_episode(sb, "adaptive_noop_flush");
                    authority_snapshot = read_pressure_authority_snapshot(sb);
                }

                if (authority_snapshot.phase == PressureAuthorityPhase::THROTTLED) {
                    const uint32_t candidate_pending_parts = noop_flush_candidate.pending_parts;
                    const bool candidate_has_tail_or_missing_work =
                        noop_flush_candidate.dirty_pages > 0 ||
                        noop_flush_candidate.has_materializable_missing_parts_work;
                    const bool candidate_has_pending_work =
                        (candidate_pending_parts > 0) || noop_flush_candidate.has_inflight_parts;
                    const uint64_t rescue_now_ns = pressure_authority_now_ns();
                    const tachyon::worker::PressureRescuePolicyDecision rescue_decision =
                        tachyon::worker::active_mpu_choose_pressure_rescue_outcome({
                            .gate_throttled = true,
                            .free_pages = allocator.get_free_count(),
                            .target_free_pages = target_free_pages,
                            .reclaimed_clean_pages = reclaimed_clean,
                            .reclaimed_uploaded_clean_pages = reclaimed_uploaded_clean,
                            .finalized_files = 0,
                            .now_ns = rescue_now_ns,
                            .lease_deadline_ns = authority_snapshot.lease_deadline_ns,
                            .finalize_inputs = tachyon::worker::ActiveMpuPressureInputs{
                                .gate_throttled = true,
                                .allow_pending_mpu_work = true,
                                .has_pending_mpu_part_work = candidate_has_pending_work,
                                .has_dirty_tail_or_missing_parts_work = candidate_has_tail_or_missing_work,
                                .has_inflight_parts = noop_flush_candidate.has_inflight_parts,
                                .pending_parts = candidate_pending_parts,
                                .pinned_pages = noop_flush_candidate.pinned_pages,
                                .reclaimability = tachyon::worker::ActiveMpuPressureReclaimability{
                                    .has_reclaimability_metadata = true,
                                    .reader_visible_extents = 0,
                                    .active_mpu_non_visible_extents = candidate_pending_parts,
                                    // Reclaim progress is carried separately via
                                    // reclaimed_uploaded_clean_pages. Feeding the reclaimed count
                                    // back as a remaining blocker would incorrectly suppress a
                                    // legal pressure finalize after successful reclaim.
                                    .reclaimable_uploaded_clean_pages = 0,
                                    .reclaim_blocked_pages =
                                        clamp_u64_to_u32(pool_stats.pending + pool_stats.inflight),
                                },
                            },
                        });

                    std::cout << "[SPEAR][Evict] No-op flush rescue decision"
                              << " free_pages=" << allocator.get_free_count()
                              << " target_free_pages=" << target_free_pages
                              << " candidate_dirty_pages=" << noop_flush_candidate.dirty_pages
                              << " candidate_pinned_pages=" << noop_flush_candidate.pinned_pages
                              << " candidate_pending_parts=" << candidate_pending_parts
                              << " candidate_inflight_parts="
                              << (noop_flush_candidate.has_inflight_parts ? 1 : 0)
                              << " candidate_missing_parts_work="
                              << (noop_flush_candidate.has_materializable_missing_parts_work ? 1 : 0)
                              << " rescue_outcome="
                              << tachyon::worker::pressure_rescue_outcome_to_cstr(
                                     rescue_decision.outcome)
                              << std::endl;

                    if (rescue_decision.outcome ==
                        tachyon::worker::PressureRescueOutcome::RECLAIM) {
                        const uint32_t free_now = allocator.get_free_count();
                        if (free_now < target_free_pages) {
                            const uint32_t rescue_reclaim_need = std::min<uint32_t>(
                                target_free_pages - free_now,
                                worker_eviction_batch_pages());
                            const uint32_t rescue_reclaimed_uploaded_clean =
                                reclaim_low_value_uploaded_clean_pages_under_pressure(
                                    shm,
                                    sb,
                                    mpu_ctx,
                                    rescue_reclaim_need);
                            if (rescue_reclaimed_uploaded_clean > 0) {
                                reclaimed_uploaded_clean += rescue_reclaimed_uploaded_clean;
                                std::cout << "[SPEAR][Evict] No-op rescue reclaimed "
                                          << rescue_reclaimed_uploaded_clean
                                          << " uploaded-clean pages."
                                          << " free_pages=" << allocator.get_free_count()
                                          << std::endl;
                                maybe_notify_backpressure_gate_open(
                                    sb,
                                    &mpu_ctx,
                                    "adaptive_noop_reclaim");
                                snapshot_adaptive_eviction_state(
                                    emergency_state,
                                    allocator.get_free_count(),
                                    mpu_part_pool ? mpu_part_pool->stats() : BackgroundFlushPoolStats{});
                                return;
                            }
                        }
                    } else if (rescue_decision.outcome ==
                               tachyon::worker::PressureRescueOutcome::FINALIZE) {
                        const uint32_t rescue_finalized_files = emergency_finalize_active_mpu_files(
                            s3_client,
                            shm,
                            sb,
                            allocator,
                            bucket_name,
                            flush_pool,
                            read_miss_pool,
                            prefetch_pool,
                            mpu_part_pool,
                            mpu_ctx,
                            target_free_pages,
                            &emergency_state,
                            true,
                            true);
                        if (rescue_finalized_files > 0) {
                            std::cout << "[SPEAR][Evict] No-op rescue finalized active MPU files="
                                      << rescue_finalized_files
                                      << " free_pages=" << allocator.get_free_count()
                                      << std::endl;
                            maybe_notify_backpressure_gate_open(
                                sb,
                                &mpu_ctx,
                                "adaptive_noop_finalize");
                            snapshot_adaptive_eviction_state(
                                emergency_state,
                                allocator.get_free_count(),
                                mpu_part_pool ? mpu_part_pool->stats() : BackgroundFlushPoolStats{});
                            return;
                        }
                    } else if (rescue_decision.outcome ==
                               tachyon::worker::PressureRescueOutcome::EXPLICIT_FAIL) {
                        maybe_publish_pressure_authority_explicit_fail(
                            sb,
                            rescue_decision,
                            allocator.get_free_count(),
                            target_free_pages,
                            "adaptive_noop_flush");
                    }
                }
            }

            snapshot_adaptive_eviction_state(
                emergency_state,
                allocator.get_free_count(),
                mpu_part_pool ? mpu_part_pool->stats() : BackgroundFlushPoolStats{});
            return;
        }

        if (gate_throttled) {
            const bool dirty_tail_work_present = any_file_has_dirty_pages(shm, sb);
            const bool missing_parts_work_present =
                any_file_has_materializable_missing_finalize_parts_work(shm, sb, mpu_ctx);
            const PressureAuthoritySnapshot authority_snapshot =
                read_pressure_authority_snapshot(sb);
            const uint64_t rescue_now_ns = pressure_authority_now_ns();
            const uint64_t lease_deadline_ns =
                authority_snapshot.phase == PressureAuthorityPhase::THROTTLED
                    ? authority_snapshot.lease_deadline_ns
                    : (rescue_now_ns + kPressureAuthorityDefaultLeaseNs);

            const tachyon::worker::PressureRescuePolicyDecision rescue_decision =
                tachyon::worker::active_mpu_choose_pressure_rescue_outcome({
                    .gate_throttled = true,
                    .free_pages = allocator.get_free_count(),
                    .target_free_pages = target_free_pages,
                    .reclaimed_clean_pages = reclaimed_clean,
                    .reclaimed_uploaded_clean_pages = reclaimed_uploaded_clean,
                    .finalized_files = finalized_files,
                    .now_ns = rescue_now_ns,
                    .lease_deadline_ns = lease_deadline_ns,
                    .finalize_inputs = tachyon::worker::ActiveMpuPressureInputs{
                        .gate_throttled = true,
                        .allow_pending_mpu_work = allow_pressure_finalize_scan,
                        .has_pending_mpu_part_work =
                            (pool_stats.pending > 0) || (pool_stats.inflight > 0),
                        .has_dirty_tail_or_missing_parts_work =
                            dirty_tail_work_present || missing_parts_work_present,
                        .has_inflight_parts = pool_stats.inflight > 0,
                        .pending_parts = clamp_u64_to_u32(pool_stats.pending),
                        .pinned_pages = 0,
                        .reclaimability = tachyon::worker::ActiveMpuPressureReclaimability{
                            .has_reclaimability_metadata = true,
                            .reader_visible_extents = 0,
                            .active_mpu_non_visible_extents =
                                clamp_u64_to_u32(pool_stats.pending + pool_stats.inflight),
                            // This field means remaining reclaim blockers, not reclaim progress.
                            // The reclaimed count is already exposed via
                            // reclaimed_uploaded_clean_pages above.
                            .reclaimable_uploaded_clean_pages = 0,
                            .reclaim_blocked_pages =
                                clamp_u64_to_u32(pool_stats.pending + pool_stats.inflight),
                        },
                    },
                });

            std::cout << "[SPEAR][Evict] Throttled gate persisted; no safe finalize candidate yet."
                      << " free_pages=" << allocator.get_free_count()
                      << " target_free_pages=" << target_free_pages
                      << " demand_read_miss_active=" << (demand_read_miss_active ? 1 : 0)
                      << " pending_dispatch_events=" << (pending_dispatch_events ? 1 : 0)
                      << " foreground_quiet=" << (foreground_quiet ? 1 : 0)
                      << " rescue_outcome="
                      << tachyon::worker::pressure_rescue_outcome_to_cstr(rescue_decision.outcome)
                      << std::endl;
            if (rescue_decision.outcome ==
                tachyon::worker::PressureRescueOutcome::RECLAIM) {
                const uint32_t free_now = allocator.get_free_count();
                if (free_now < target_free_pages) {
                    const uint32_t rescue_reclaim_need = std::min<uint32_t>(
                        target_free_pages - free_now,
                        worker_eviction_batch_pages());
                    const uint32_t rescue_reclaimed_uploaded_clean =
                        reclaim_low_value_uploaded_clean_pages_under_pressure(
                            shm,
                            sb,
                            mpu_ctx,
                            rescue_reclaim_need);
                    if (rescue_reclaimed_uploaded_clean > 0) {
                        std::cout << "[SPEAR][Evict] Throttled rescue reclaimed "
                                  << rescue_reclaimed_uploaded_clean
                                  << " uploaded-clean pages."
                                  << " free_pages=" << allocator.get_free_count()
                                  << std::endl;
                        maybe_notify_backpressure_gate_open(
                            sb,
                            &mpu_ctx,
                            "adaptive_rescue_reclaim");
                        snapshot_adaptive_eviction_state(
                            emergency_state,
                            allocator.get_free_count(),
                            mpu_part_pool ? mpu_part_pool->stats() : BackgroundFlushPoolStats{});
                        return;
                    }
                }
            } else if (rescue_decision.outcome ==
                       tachyon::worker::PressureRescueOutcome::FINALIZE) {
                const uint32_t rescue_finalized_files = emergency_finalize_active_mpu_files(
                    s3_client,
                    shm,
                    sb,
                    allocator,
                    bucket_name,
                    flush_pool,
                    read_miss_pool,
                    prefetch_pool,
                    mpu_part_pool,
                    mpu_ctx,
                    target_free_pages,
                    &emergency_state,
                    true,
                    true);
                if (rescue_finalized_files > 0) {
                    std::cout << "[SPEAR][Evict] Throttled rescue finalized active MPU files="
                              << rescue_finalized_files
                              << " free_pages=" << allocator.get_free_count()
                              << std::endl;
                    maybe_notify_backpressure_gate_open(
                        sb,
                        &mpu_ctx,
                        "adaptive_rescue_finalize");
                    snapshot_adaptive_eviction_state(
                        emergency_state,
                        allocator.get_free_count(),
                        mpu_part_pool ? mpu_part_pool->stats() : BackgroundFlushPoolStats{});
                    return;
                }
            } else if (rescue_decision.outcome ==
                       tachyon::worker::PressureRescueOutcome::EXPLICIT_FAIL) {
                maybe_publish_pressure_authority_explicit_fail(
                    sb,
                    rescue_decision,
                    allocator.get_free_count(),
                    target_free_pages,
                    "adaptive_rescue");
            }
            snapshot_adaptive_eviction_state(emergency_state, allocator.get_free_count(), pool_stats);
            return;
        }
        if (prethrottle_finalize_only) {
            std::cout << "[SPEAR][Evict] Pre-throttle pressure window persisted; no safe finalize candidate yet."
                      << " free_pages=" << allocator.get_free_count()
                      << " target_free_pages=" << target_free_pages
                      << " demand_read_miss_active=" << (demand_read_miss_active ? 1 : 0)
                      << " pending_dispatch_events=" << (pending_dispatch_events ? 1 : 0)
                      << " foreground_quiet=" << (foreground_quiet ? 1 : 0)
                      << std::endl;
            snapshot_adaptive_eviction_state(emergency_state, allocator.get_free_count(), pool_stats);
            return;
        }
        const uint32_t emergency_reclaimed_clean = evict_low_value_clean_pages(
            shm,
            sb,
            allocator,
            flush_pool,
            prefetch_pool,
            mpu_part_pool,
            mpu_ctx,
            need_reclaim,
            TachyonConfig::Get().page_size,
            true
        );
        if (emergency_reclaimed_clean > 0) {
            std::cout << "[SPEAR][Evict] Emergency reclaimed " << emergency_reclaimed_clean
                      << " clean pages. Free pool: " << allocator.get_free_count()
                      << "/" << total_pages << std::endl;
            maybe_notify_backpressure_gate_open(sb, &mpu_ctx, "adaptive_emergency_clean");
            return;
        }
        std::cout << "[SPEAR][Evict] Low-memory pressure persists; no dirty file could be flushed now."
                  << std::endl;
        snapshot_adaptive_eviction_state(emergency_state, allocator.get_free_count(), pool_stats);
        return;
    }

    const uint32_t free_after_flush = allocator.get_free_count();
    uint32_t reclaim_after_flush =
        (free_after_flush < target_free_pages) ? (target_free_pages - free_after_flush) : 0;
    if (reclaim_after_flush == 0) {
        reset_adaptive_eviction_episode(
            emergency_state,
            allocator.get_free_count(),
            pool_stats);
        return;
    }
    reclaim_after_flush = std::min<uint32_t>(reclaim_after_flush, worker_eviction_batch_pages());

    const uint32_t reclaimed_after_flush = evict_low_value_clean_pages(
        shm,
        sb,
        allocator,
        flush_pool,
        prefetch_pool,
        mpu_part_pool,
        mpu_ctx,
        reclaim_after_flush,
        TachyonConfig::Get().page_size
    );

    if (reclaimed_after_flush > 0) {
        std::cout << "[SPEAR][Evict] Reclaimed " << reclaimed_after_flush
                  << " pages after emergency flush. Free pool: " << allocator.get_free_count()
                  << "/" << total_pages << std::endl;
        maybe_notify_backpressure_gate_open(sb, &mpu_ctx, "adaptive_after_flush");
    }

    const BackgroundFlushPoolStats pool_stats_after =
        mpu_part_pool ? mpu_part_pool->stats() : BackgroundFlushPoolStats{};
    const uint32_t free_after = allocator.get_free_count();
    const bool still_critical = free_after < target_free_pages;
    const bool maintenance_attempted =
        (reclaimed_clean > 0) || (reclaimed_uploaded_clean > 0) ||
        (flushed_files > 0) || (finalized_files > 0);
    const bool made_progress =
        (free_after > free_pages) ||
        (pool_stats_after.pending < pool_stats.pending) ||
        (pool_stats_after.inflight < pool_stats.inflight);

    if (still_critical && maintenance_attempted && !made_progress) {
        emergency_state.no_progress_streak++;
        g_bench_q3_emergency_no_progress_total.fetch_add(1, std::memory_order_acq_rel);
    } else {
        emergency_state.no_progress_streak = 0;
    }

    if (still_critical && finalized_files > 0) {
        emergency_state.finalize_storm_streak++;
    } else if (made_progress || !still_critical || finalized_files == 0) {
        emergency_state.finalize_storm_streak = 0;
    }

    emergency_state.last_free_pages = free_after;
    emergency_state.last_pending = pool_stats_after.pending;
    emergency_state.last_inflight = pool_stats_after.inflight;

    if (still_critical &&
        emergency_state.no_progress_streak >=
            g_worker_cache_policy_reserved_tuning.emergency_no_progress_abort_streak.value) {
        request_worker_forced_abort(
            sb,
            70,
            "emergency_no_progress",
            emergency_state.no_progress_streak,
            emergency_state.finalize_storm_streak,
            free_after,
            target_free_pages,
            pool_stats_after.pending,
            pool_stats_after.inflight);
        return;
    }

    if (still_critical &&
        emergency_state.finalize_storm_streak >=
            g_worker_cache_policy_reserved_tuning.emergency_finalize_storm_abort_streak.value) {
        request_worker_forced_abort(
            sb,
            71,
            "emergency_finalize_storm",
            emergency_state.no_progress_streak,
            emergency_state.finalize_storm_streak,
            free_after,
            target_free_pages,
            pool_stats_after.pending,
            pool_stats_after.inflight);
    }
}

}  // namespace

// =========================================================
// S3 辅助函数
// =========================================================

TachyonError map_http_code_to_tachyon_error(Aws::Http::HttpResponseCode code) {
    switch (code) {
        case Aws::Http::HttpResponseCode::FORBIDDEN:
        case Aws::Http::HttpResponseCode::UNAUTHORIZED:
            return TachyonError::S3_AUTH_FAILED;
        case Aws::Http::HttpResponseCode::NOT_FOUND:
            return TachyonError::S3_BUCKET_NOT_FOUND;
        default:
            return TachyonError::S3_NETWORK_ERROR;
    }
}

// 检查并确保 Bucket 存在
bool ensure_bucket_exists(Aws::S3::S3Client& client,
                          const std::string& bucket,
                          TachyonError* out_error) {
    if (out_error) {
        *out_error = TachyonError::S3_NETWORK_ERROR;
    }

    Aws::S3::Model::HeadBucketRequest head_req;
    head_req.SetBucket(bucket.c_str());

    auto head_outcome = client.HeadBucket(head_req);
    
    if (head_outcome.IsSuccess()) {
        std::cout << "[Worker] Bucket '" << bucket << "' exists." << std::endl;
        if (out_error) {
            *out_error = TachyonError::NONE;
        }
        return true;
    }

    const auto& head_error = head_outcome.GetError();
    std::cerr << "[Worker] HeadBucket failed for '" << bucket << "': "
              << head_error.GetExceptionName() << " - " << head_error.GetMessage() << std::endl;
    if (out_error) {
        *out_error = map_http_code_to_tachyon_error(head_error.GetResponseCode());
    }

    if (head_error.GetResponseCode() != Aws::Http::HttpResponseCode::NOT_FOUND) {
        return false;
    }

    // 如果不存在 (404 Not Found)，尝试创建
    std::cout << "[Worker] Bucket '" << bucket << "' not found. Attempting to create..." << std::endl;
    
    Aws::S3::Model::CreateBucketRequest create_req;
    create_req.SetBucket(bucket.c_str());
    
    auto create_outcome = client.CreateBucket(create_req);
    if (create_outcome.IsSuccess()) {
        std::cout << "[Worker] Successfully created bucket '" << bucket << "'." << std::endl;
        if (out_error) {
            *out_error = TachyonError::NONE;
        }
        return true;
    }

    const auto& create_error = create_outcome.GetError();
    std::cerr << "[Worker] CreateBucket failed for '" << bucket << "': "
              << create_error.GetExceptionName() << " - " << create_error.GetMessage() << std::endl;
    if (out_error) {
        *out_error = map_http_code_to_tachyon_error(create_error.GetResponseCode());
    }
    return false;
}

// 同步 S3 元数据到共享内存
void sync_s3_to_registry(Aws::S3::S3Client& client, const std::string& bucket, FileRegistry& registry) {
    std::cout << "[Worker] Syncing metadata from S3 bucket: " << bucket << "..." << std::endl;

    // Reserve headroom for runtime writes/read-miss flows so startup preloading
    // does not consume all FileRegistry slots and trigger EMFILE on new files.
    const uint32_t max_files = TachyonConfig::Get().max_files;
    const uint32_t reserve_slots = (max_files == 0)
        ? 0
        : std::min<uint32_t>(std::max<uint32_t>(64u, max_files / 4), max_files - 1);
    const uint32_t preload_budget = max_files - reserve_slots;

    Aws::S3::Model::ListObjectsV2Request request;
    request.WithBucket(bucket.c_str());

    bool is_truncated = true;
    size_t count = 0;
    size_t created_slots = 0;
    bool preload_budget_hit = false;

    while (is_truncated) {
        auto outcome = client.ListObjectsV2(request);
        if (!outcome.IsSuccess()) {
            std::cerr << "[Worker] Failed to list objects: " 
                      << outcome.GetError().GetMessage() << std::endl;
            return;
        }

        const auto& result = outcome.GetResult();
        const auto& objects = result.GetContents();

        for (const auto& obj : objects) {
            // S3 Key 通常包含路径，我们这里直接作为文件名
            // 注意：如果 Key 很长超过 FileMeta::filename 限制，会被截断 (strncp)

            // const char* filename = obj.GetKey().c_str();
            // 路径归一化：确保以 / 开头
            std::string key = obj.GetKey();
            std::string filename;
            
            // 如果 S3 Key 不以 / 开头（S3 标准行为），我们需要补上
            // 这样才能匹配 Shim 中的绝对路径 /tachyon/...
            if (!key.empty() && key[0] != '/') {
                filename = "/" + key;
            } else {
                filename = key;
            }

            int64_t size = obj.GetSize();

            // 先查找已有条目，避免重复占用预算。
            FileMeta* meta = registry.find(filename.c_str());
            if (!meta) {
                if (created_slots >= preload_budget) {
                    preload_budget_hit = true;
                    break;
                }
                // 在注册表中创建新文件条目；create_or_get 内部有锁，是线程安全的。
                meta = registry.create_or_get(filename.c_str());
                if (meta) {
                    created_slots++;
                }
            }
            
            if (meta) {
                // 【核心】只同步元数据，不分配数据页
                // 只有当 meta 是新创建的（valid 但 size=0 且无 page）才更新
                // 防止覆盖正在写入的文件（虽然 worker 启动时通常没有 active writer）
                if (meta->file_size == 0 && meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
                    meta->file_size = static_cast<uint64_t>(size);
                    // 显式确保 offset 为空，表示"数据在云端"
                    meta->first_page_offset = TachyonConfig::NULL_OFFSET; 
                    meta->last_page_offset = TachyonConfig::NULL_OFFSET;
                    invalidate_file_crc32_metadata(meta);
                    count++;
                }
            } else {
                std::cerr << "[Worker] Warning: FileRegistry full, skipping " << filename << std::endl;
            }
        }

        if (preload_budget_hit) {
            break;
        }

        is_truncated = result.GetIsTruncated();
        if (is_truncated) {
            request.SetContinuationToken(result.GetNextContinuationToken());
        }
    }

    if (preload_budget_hit) {
        std::cout << "[Worker] Metadata preload budget reached; preserving runtime slots. "
                  << "created_slots=" << created_slots
                  << " preload_budget=" << preload_budget
                  << " reserve_slots=" << reserve_slots
                  << " max_files=" << max_files
                  << std::endl;
    }

    std::cout << "[Worker] Synced " << count << " files from S3." << std::endl;
}

// =========================================================
// S3 下载处理逻辑 (Read Miss Handler)
// =========================================================
void handle_read_miss(Aws::S3::S3Client& s3_client, 
                      SharedMemoryManager& shm,
                      const std::string& bucket_name,
                      uint32_t page_offset,
                      uint32_t meta_offset,
                      PageAllocator& allocator,
                      BackgroundFlushPool* prefetch_pool,
                      bool enable_spear_prefetch) {
    
    auto& config = TachyonConfig::Get();
    Page* page = reinterpret_cast<Page*>(shm.get_ptr(page_offset));
    FileMeta* meta = reinterpret_cast<FileMeta*>(shm.get_ptr(meta_offset));
    if (!page || !meta) {
        return;
    }

    const char* key_name = (meta->filename[0] == '/') ? meta->filename + 1 : meta->filename;

    emit_lt2_read_miss_trace(
        std::cout,
        "handler_start",
        enable_spear_prefetch ? "read_miss_pool" : "prefetch_pool",
        meta,
        meta_offset,
        page,
        page_offset,
        !enable_spear_prefetch,
        std::string(" key=") + sanitize_obs_value(key_name));

    auto rollback_fetching_page = [&](const char* reason) {
        // 失败回退：仅允许 FETCHING -> ALLOCATED，避免覆盖并发方已经写入的新状态。
        PageState expected = PageState::FETCHING;
        bool rolled_back = false;
        if (page->state.compare_exchange_strong(
                expected,
                PageState::ALLOCATED,
                std::memory_order_acq_rel,
                std::memory_order_acquire)) {
            page->data_len = 0;
            rolled_back = true;
        }

        std::ostringstream trace_extra;
        trace_extra << " reason=" << sanitize_obs_value(reason ? reason : "unknown")
                    << " rollback_applied=" << (rolled_back ? 1 : 0);
        emit_lt2_read_miss_trace(
            std::cerr,
            "rollback",
            enable_spear_prefetch ? "read_miss_pool" : "prefetch_pool",
            meta,
            meta_offset,
            page,
            page_offset,
            !enable_spear_prefetch,
            trace_extra.str());
    };

    const uint64_t start_byte = page->file_offset;
    ReadMissManifestPlan manifest_plan;
    std::string manifest_plan_error;
    if (!plan_read_miss_from_visible_manifest(
            meta_offset,
            start_byte,
            static_cast<uint64_t>(config.page_size),
            &manifest_plan,
            &manifest_plan_error)) {
        std::cerr << "[Worker] Manifest read plan failed for " << meta->filename
                  << ": " << manifest_plan_error << std::endl;
        emit_lt2_read_miss_trace(
            std::cerr,
            "manifest_plan_error",
            enable_spear_prefetch ? "read_miss_pool" : "prefetch_pool",
            meta,
            meta_offset,
            page,
            page_offset,
            !enable_spear_prefetch,
            std::string(" detail=") + sanitize_obs_value(manifest_plan_error));
        rollback_fetching_page("manifest_plan_error");
        return;
    }

    uint64_t reader_pin_token = manifest_plan.reader_pin_token;
    auto release_reader_pin = [&]() {
        if (reader_pin_token != 0) {
            release_read_miss_manifest_pin(meta_offset, reader_pin_token);
            reader_pin_token = 0;
        }
    };

    {
        std::ostringstream trace_extra;
        trace_extra << " planned_bytes=" << manifest_plan.planned_bytes
                    << " segment_count=" << manifest_plan.segments.size()
                    << " reader_pin_token=" << manifest_plan.reader_pin_token;
        emit_lt2_read_miss_trace(
            std::cout,
            "manifest_plan_done",
            enable_spear_prefetch ? "read_miss_pool" : "prefetch_pool",
            meta,
            meta_offset,
            page,
            page_offset,
            !enable_spear_prefetch,
            trace_extra.str());
    }

    if (manifest_plan.planned_bytes == 0) {
        page->data_len = 0;
        const uint32_t current_epoch = page->write_epoch.load(std::memory_order_acquire);
        page->committed_epoch.store(current_epoch, std::memory_order_release);
        page->state.store(PageState::READY, std::memory_order_release);
        emit_lt2_read_miss_trace(
            std::cout,
            "ready",
            enable_spear_prefetch ? "read_miss_pool" : "prefetch_pool",
            meta,
            meta_offset,
            page,
            page_offset,
            !enable_spear_prefetch,
            " zero_length=1");
        release_reader_pin();
        return;
    }

    char* data_ptr = static_cast<char*>(shm.get_ptr(page->data_offset));
    if (!data_ptr) {
        rollback_fetching_page("manifest_data_ptr_null");
        release_reader_pin();
        return;
    }

    uint64_t bytes_copied = 0;
    for (const auto& segment : manifest_plan.segments) {
        if (segment.logical_length > (std::numeric_limits<uint64_t>::max() - bytes_copied)) {
            rollback_fetching_page("manifest_copy_overflow");
            release_reader_pin();
            return;
        }

        if (segment.source ==
            tachyon::worker::manifest_journal::ManifestReadSource::EXTENT) {
            if (!segment.payload) {
                rollback_fetching_page("manifest_extent_payload_missing");
                release_reader_pin();
                return;
            }

            const uint64_t payload_size = static_cast<uint64_t>(segment.payload->size());
            if (segment.payload_offset >
                (std::numeric_limits<uint64_t>::max() - segment.logical_length)) {
                rollback_fetching_page("manifest_extent_payload_bounds");
                release_reader_pin();
                return;
            }
            const uint64_t payload_end = segment.payload_offset + segment.logical_length;
            if (payload_end > payload_size) {
                rollback_fetching_page("manifest_extent_payload_bounds");
                release_reader_pin();
                return;
            }

            std::memcpy(
                data_ptr + bytes_copied,
                segment.payload->data() + segment.payload_offset,
                static_cast<size_t>(segment.logical_length));
            bytes_copied += segment.logical_length;
            continue;
        }

        if (segment.logical_offset >
            (std::numeric_limits<uint64_t>::max() - segment.logical_length) ||
            segment.logical_length == 0) {
            rollback_fetching_page("manifest_base_range_overflow");
            release_reader_pin();
            return;
        }
        uint64_t segment_end = segment.logical_offset + segment.logical_length - 1;

        Aws::S3::Model::GetObjectRequest request;
        request.SetBucket(bucket_name.c_str());
        request.SetKey(key_name);

        std::stringstream range_ss;
        range_ss << "bytes=" << segment.logical_offset << "-" << segment_end;
        request.SetRange(range_ss.str().c_str());

        {
            std::ostringstream trace_extra;
            trace_extra << " range_start=" << segment.logical_offset
                        << " range_end=" << segment_end
                        << " source=manifest_base";
            emit_lt2_read_miss_trace(
                std::cout,
                "get_start",
                enable_spear_prefetch ? "read_miss_pool" : "prefetch_pool",
                meta,
                meta_offset,
                page,
                page_offset,
                !enable_spear_prefetch,
                trace_extra.str());
        }

        auto outcome = s3_client.GetObject(request);
        if (!outcome.IsSuccess()) {
            std::cerr << "[Worker] S3 GetObject Failed: " << outcome.GetError().GetMessage() << std::endl;
            std::ostringstream trace_extra;
            trace_extra << " result=error"
                        << " http_code=" << static_cast<int>(outcome.GetError().GetResponseCode())
                        << " error=" << sanitize_obs_value(outcome.GetError().GetMessage());
            emit_lt2_read_miss_trace(
                std::cerr,
                "get_done",
                enable_spear_prefetch ? "read_miss_pool" : "prefetch_pool",
                meta,
                meta_offset,
                page,
                page_offset,
                !enable_spear_prefetch,
                trace_extra.str());
            rollback_fetching_page("manifest_base_get_error");
            release_reader_pin();
            return;
        }

        auto& stream = outcome.GetResult().GetBody();
        stream.read(
            data_ptr + bytes_copied,
            static_cast<std::streamsize>(segment.logical_length));
        const uint64_t bytes_read = static_cast<uint64_t>(stream.gcount());
        if (bytes_read != segment.logical_length) {
            rollback_fetching_page("manifest_base_short_read");
            release_reader_pin();
            return;
        }

        g_bench_q3_range_get_bytes.fetch_add(bytes_read, std::memory_order_acq_rel);
        g_bench_q3_range_get_requests.fetch_add(1, std::memory_order_acq_rel);
        bytes_copied += bytes_read;

        {
            std::ostringstream trace_extra;
            trace_extra << " result=success"
                        << " expected_bytes=" << segment.logical_length
                        << " bytes_read=" << bytes_read
                        << " source=manifest_base";
            emit_lt2_read_miss_trace(
                std::cout,
                "get_done",
                enable_spear_prefetch ? "read_miss_pool" : "prefetch_pool",
                meta,
                meta_offset,
                page,
                page_offset,
                !enable_spear_prefetch,
                trace_extra.str());
        }
    }

    if (bytes_copied != manifest_plan.planned_bytes) {
        rollback_fetching_page("manifest_planned_length_mismatch");
        release_reader_pin();
        return;
    }

    page->data_len = static_cast<uint32_t>(bytes_copied);
    const uint32_t current_epoch = page->write_epoch.load(std::memory_order_acquire);
    page->committed_epoch.store(current_epoch, std::memory_order_release);

    // 标记为 READY，唤醒 Shim
    page->state.store(PageState::READY, std::memory_order_release);
    emit_lt2_read_miss_trace(
        std::cout,
        "ready",
        enable_spear_prefetch ? "read_miss_pool" : "prefetch_pool",
        meta,
        meta_offset,
        page,
        page_offset,
        !enable_spear_prefetch);
    if (enable_spear_prefetch) {
        const uint32_t current_page_idx = static_cast<uint32_t>(page->file_offset / config.page_size);
        maybe_issue_spear_prefetch(
            shm,
            allocator,
            prefetch_pool,
            meta,
            meta_offset,
            current_page_idx,
            config.page_size
        );
    }
    release_reader_pin();
}

bool is_shm_only_persistence_mode(const TachyonConfig& config) {
    return config.persistence_mode == "shm_only";
}

void rollback_shm_only_read_miss_page(SharedMemoryManager& shm, const SuperBlock* sb, uint32_t page_offset) {
    if (!is_valid_page_offset(sb, page_offset)) {
        return;
    }

    auto* page = reinterpret_cast<Page*>(shm.get_ptr(page_offset));
    PageState expected = PageState::FETCHING;
    if (page->state.compare_exchange_strong(
            expected,
            PageState::ALLOCATED,
            std::memory_order_acq_rel,
            std::memory_order_acquire)) {
        page->data_len = 0;
    }
}

void rollback_fetching_read_miss_page(SharedMemoryManager& shm, const SuperBlock* sb, uint32_t page_offset) {
    rollback_shm_only_read_miss_page(shm, sb, page_offset);
}

void run_shm_only_event_loop(SharedMemoryManager& shm, SuperBlock* sb) {
    while (g_running.load(std::memory_order_relaxed)) {
        ManifestBufferEvent evt;
        if (!sb->ring_buffer.pop(evt)) {
            std::this_thread::sleep_for(std::chrono::milliseconds(1));
            continue;
        }

        const ManifestEventType type = evt.type.load(std::memory_order_relaxed);
        record_bench_q3_event(type);
        if (type == ManifestEventType::BARRIER_BOOKKEEPING) {
            const uint32_t meta_offset = evt.payload_offset;
            const uint32_t req_seq = evt.meta_offset;
            FileMeta* meta = meta_from_offset(shm, sb, meta_offset);
            if (!meta || !meta->is_valid) {
                std::cerr << "[Worker][shm_only] Warning: FSYNC received invalid meta offset: "
                          << meta_offset << std::endl;
                if (meta) {
                    acknowledge_sync_request(meta, req_seq, ENOENT);
                }
                continue;
            }
            acknowledge_sync_request(meta, req_seq, 0);
        } else if (type == ManifestEventType::PUBLISH_RESULT) {
            continue;
        } else if (type == ManifestEventType::PUBLISH_INTENT) {
            continue;
        } else if (type == ManifestEventType::READER_PIN_ACCOUNTING) {
            rollback_shm_only_read_miss_page(shm, sb, evt.payload_offset);
            std::cerr << "[Worker][shm_only] READ_MISS unsupported without persistence; rolling page back."
                      << std::endl;
        }
    }
}

// ---------------------------------------------------------
// Main Worker Loop
// ---------------------------------------------------------
int main() {
    Aws::SDKOptions options;
    Aws::InitAPI(options);
    std::signal(SIGINT, signal_handler);

    try {
        auto& config = TachyonConfig::Get(); 
        const size_t hardware_threads = static_cast<size_t>(std::thread::hardware_concurrency());
        print_worker_lock_timing();
        g_worker_runtime_tuning = resolve_worker_runtime_tuning(config.page_size, hardware_threads);
        print_worker_runtime_tuning(g_worker_runtime_tuning, config.page_size, hardware_threads);
        g_worker_cache_policy_reserved_tuning = resolve_worker_cache_policy_reserved_tuning();
        print_worker_cache_policy_reserved_tuning(g_worker_cache_policy_reserved_tuning);
        
        std::cout << "[Worker] Connecting to Shared Memory..." << std::endl;
        SharedMemoryManager shm(config.shm_name, config.pool_size);

        auto* sb = static_cast<SuperBlock*>(shm.get_base());
        const uint32_t self_pid = static_cast<uint32_t>(::getpid());
        const uint64_t self_heartbeat_ns = worker_realtime_now_ns();
        uint64_t self_start_time_ticks = 0;
        if (!read_proc_start_time_ticks(self_pid, &self_start_time_ticks)) {
            std::cerr << "[Worker][Owner] FATAL: failed to read self start token from /proc."
                      << " owner_pid=" << self_pid << std::endl;
            Aws::ShutdownAPI(options);
            return 1;
        }

        if (shm.is_creator()) {
            std::cout << "[Worker] Initializing Shared Memory Layout..." << std::endl;
            format_shared_memory(shm.get_base());
            sb = static_cast<SuperBlock*>(shm.get_base());
        }

        if (sb->magic != TACHYON_MAGIC) {
            std::cerr << "[Worker] Error: Invalid Magic Number!" << std::endl;
            Aws::ShutdownAPI(options);
            return 1;
        }

        if (!claim_shared_memory_owner(
                sb,
                shm.is_creator(),
                self_pid,
                self_start_time_ticks,
                self_heartbeat_ns)) {
            Aws::ShutdownAPI(options);
            return 1;
        }
        SharedMemoryOwnerHeartbeatLoop owner_heartbeat_loop(sb, self_pid, self_start_time_ticks);

        // =========================================================
        // 1. 生成新的 Session ID (Epoch)
        // =========================================================
        std::random_device rd;
        std::mt19937_64 gen(rd());
        std::uniform_int_distribution<uint64_t> dis;
        uint64_t new_session_id = dis(gen);

        // =========================================================
        // 2. 状态与锁的强制重置 (Crash Recovery Logic)
        // =========================================================
        if (!shm.is_creator()) {
            std::cout << "[Worker] Restart detected. Performing Crash Recovery..." << std::endl;

            // 强制解锁 allocator_lock
            // 防止上一个 Worker 崩溃时死锁
            sb->allocator_lock.force_unlock();
            std::cout << "[Worker] Allocator lock forced reset." << std::endl;

            // 重置 RingBuffer
            // 丢弃旧时代的未处理事件，避免数据污染
            sb->ring_buffer.init();
            std::cout << "[Worker] RingBuffer reset." << std::endl;

            // // 检查当前状态
            // auto current_state = sb->state.load(std::memory_order_acquire);

            // // 如果之前是 READY，说明我们要重新 Sync S3，必须把状态拉回 SYNCING
            // // 这是一个 "Stop-the-World" 操作，会暂时阻塞 Shim
            // if (current_state == SharedMemoryState::READY) {
            //     std::cout << "[Worker] Restart detected. Resetting state to SYNCING..." << std::endl;
            //     sb->state.store(SharedMemoryState::SYNCING, std::memory_order_release);
            // }
            // // 如果之前是 FORMATTING 或 SYNCING，说明之前的 Worker 挂在了半路，我们接着干
            // else if (current_state != SharedMemoryState::SYNCING) {
            //     // 防御性编程：强制设为 SYNCING
            //     sb->state.store(SharedMemoryState::SYNCING, std::memory_order_release);
            // }
        }

        // 更新 Epoch (使所有旧 Shim Handle 失效)
        sb->session_id.store(new_session_id, std::memory_order_release);
        std::cout << "[Worker] New Session ID: " << new_session_id << std::endl;

        // 重置状态机
        sb->last_error.store(static_cast<uint32_t>(TachyonError::NONE), std::memory_order_release);
        sb->state.store(SharedMemoryState::SYNCING, std::memory_order_release);

        // 实例化 Allocator 用于回收内存
        PageAllocator allocator(shm.get_base());
        FileRegistry registry(shm.get_base());
        const auto manifest_journal_path =
            tachyon::worker::manifest_journal::default_manifest_journal_path(config.shm_name);
        tachyon::worker::ImmutableExtentCatalog immutable_extent_catalog(manifest_journal_path);
        tachyon::worker::manifest_journal::ManifestJournalRecoveryState manifest_recovery_state;
        ManifestPublicationRegistry manifest_publication_registry;
        manifest_publication_registry.journal_path = manifest_journal_path;
        manifest_publication_registry.catalog = &immutable_extent_catalog;
        g_immutable_extent_catalog.store(&immutable_extent_catalog, std::memory_order_release);
        g_manifest_publication_registry.store(&manifest_publication_registry, std::memory_order_release);
        if (!shm.is_creator()) {
            const auto manifest_recovery = tachyon::worker::manifest_journal::load_manifest_recovery_state(
                manifest_journal_path,
                &manifest_recovery_state);
            if (manifest_recovery.status !=
                tachyon::worker::manifest_journal::ManifestJournalLoadStatus::OK) {
                std::cerr << "[Worker] Crash recovery manifest journal load failed; refusing READY transition."
                          << " path=" << manifest_journal_path
                          << " status=" << static_cast<uint32_t>(manifest_recovery.status)
                          << " detail=" << manifest_recovery.message << std::endl;
                sb->last_error.store(static_cast<uint32_t>(TachyonError::WORKER_CRASHED),
                                     std::memory_order_release);
                sb->state.store(SharedMemoryState::CORRUPTED, std::memory_order_release);
                Aws::ShutdownAPI(options);
                return 1;
            }

            std::cout << "[Worker] Crash recovery manifest journal: path=" << manifest_journal_path
                      << " has_visible_generation="
                      << (manifest_recovery_state.has_visible_generation ? 1 : 0)
                      << " visible_generation=" << manifest_recovery_state.visible_generation.generation
                      << " visible_parent_generation="
                      << manifest_recovery_state.visible_generation.parent_generation
                      << " visible_file_size=" << manifest_recovery_state.visible_file_size
                      << " visible_extent_count=" << manifest_recovery_state.visible_extent_ids.size()
                      << " retired_extent_count=" << manifest_recovery_state.retired_extent_ids.size()
                      << " durable_records_replayed="
                      << manifest_recovery_state.durable_records_replayed
                      << " published_generation_records_replayed="
                      << manifest_recovery_state.published_generation_records_replayed
                      << " ignored_torn_tail=" << (manifest_recovery.ignored_torn_tail ? 1 : 0)
                      << std::endl;

            manifest_publication_registry.bootstrap_recovery_states_by_meta_offset =
                manifest_recovery_state.visible_heads_by_meta_offset;

            const SyncBarrierRecoveryStats barrier_recovery =
                abort_stale_sync_barriers(shm.get_base(), ECONNRESET);
            std::cout << "[Worker] Crash recovery sync barrier sweep: scanned_valid_files="
                      << barrier_recovery.scanned_valid_files
                      << " stale_barriers_aborted="
                      << barrier_recovery.stale_barriers_aborted << std::endl;
        }

        std::cout << "[Worker] Manifest publish state: has_visible_generation="
                  << (!manifest_publication_registry.bootstrap_recovery_states_by_meta_offset.empty() ? 1 : 0)
                  << " visible_generation="
                  << manifest_recovery_state.visible_generation.generation
                  << " visible_parent_generation="
                  << manifest_recovery_state.visible_generation.parent_generation
                  << " visible_file_size="
                  << manifest_recovery_state.visible_file_size
                  << " visible_extent_count="
                  << manifest_recovery_state.visible_extent_ids.size()
                  << " recovered_file_heads="
                  << manifest_publication_registry.bootstrap_recovery_states_by_meta_offset.size()
                  << std::endl;

        std::cout << "[Worker] Persistence mode: " << config.persistence_mode << std::endl;
        if (is_shm_only_persistence_mode(config)) {
            sb->state.store(SharedMemoryState::READY, std::memory_order_release);
            std::cout << "[Worker] State transitioned to READY. System fully operational." << std::endl;
            std::cout << "[Worker] SHM-only mode ready; S3 disabled." << std::endl;
            initialize_bench_q3_backpressure_observer(sb);
            run_shm_only_event_loop(shm, sb);
            Aws::ShutdownAPI(options);
            return 0;
        }

        Aws::S3::S3ClientConfiguration clientConfig;
        clientConfig.endpointOverride = config.s3_endpoint.c_str();
        clientConfig.region = config.s3_region.c_str();
        if (config.s3_force_http_scheme) {
            clientConfig.scheme = Aws::Http::Scheme::HTTP;
        }
        clientConfig.useVirtualAddressing = config.s3_use_virtual_addressing;
        clientConfig.maxConnections = g_worker_runtime_tuning.s3_max_connections.value;

        std::cout << "[Worker] Configuring S3 Client..." << std::endl;

        Aws::S3::S3Client s3_client(
            Aws::Auth::AWSCredentials(
                config.s3_access_key.c_str(),
                config.s3_secret_key.c_str()
            ),
            nullptr, 
            clientConfig
        );

        // 1. 启动前检查 Bucket, 在检查 Bucket 失败时，写入错误码
        TachyonError startup_s3_error = TachyonError::NONE;
        if (!ensure_bucket_exists(s3_client, config.s3_bucket, &startup_s3_error)) {
             sb->last_error.store(static_cast<uint32_t>(startup_s3_error), std::memory_order_release);
             sb->state.store(SharedMemoryState::CORRUPTED, std::memory_order_release);
             std::cerr << "[Worker] FATAL: S3 Error. State set to CORRUPTED." << std::endl;
             Aws::ShutdownAPI(options);
             return 1;
        }

        const size_t upload_parallelism = g_worker_runtime_tuning.upload_parallelism.value;
        const size_t background_threads = derive_default_upload_parallelism(
            hardware_threads,
            g_worker_runtime_tuning.background_flush_min_threads.value,
            g_worker_runtime_tuning.background_flush_max_threads.value
        );
        std::cout << "[Worker] Upload runtime knobs:"
                  << " upload_parallelism=" << upload_parallelism
                  << " background_threads_default=" << background_threads
                  << " multipart_part_size_bytes="
                  << g_worker_runtime_tuning.s3_multipart_part_size_bytes.value
                  << " s3_max_connections=" << g_worker_runtime_tuning.s3_max_connections.value
                  << std::endl;

        MPURuntimeContext mpu_ctx;
        PerFileRWLockTable per_file_lock_table(shm.get_base());
        per_file_lock_table.set_enabled(true);
        std::cout << "__PER_FILE_RWLOCK_ENABLED="
                  << (per_file_lock_table.is_enabled() ? 1 : 0) << std::endl;
        if (!per_file_lock_table.is_enabled()) {
            std::cerr << "[Worker][PerFileRWLock] WARNING: lock table cannot be enabled"
                      << " (offset=" << sb->per_file_lock_area_offset
                      << ", capacity=" << sb->per_file_lock_area_capacity
                      << ")." << std::endl;
        } else if (!shm.is_creator()) {
            const uint32_t reset_slots = per_file_lock_table.force_reset_all();
            std::cout << "[Worker] Crash recovery per-file lock sweep: reset_slots="
                      << reset_slots << std::endl;
        }

        BackgroundFlushPool* mpu_part_pool_ptr = nullptr;
        BackgroundFlushPool mpu_part_pool(
            upload_parallelism,
            [&](const PageFlushTask& task) {
                handle_mpu_upload_part(
                    s3_client,
                    shm,
                    sb,
                    config.s3_bucket,
                    task
                );
            }
        );
        mpu_part_pool_ptr = &mpu_part_pool;

        if (!shm.is_creator()) {
            const StartupDirtyOrphanRecoveryStats orphan_recovery =
                recover_dirty_orphan_files_on_startup(
                    s3_client,
                    shm,
                    sb,
                    allocator,
                    config.s3_bucket,
                    mpu_part_pool_ptr,
                    mpu_ctx);
            std::cout << "[Worker] Crash recovery orphan sweep: dirty_orphan_files="
                      << orphan_recovery.dirty_orphan_files
                      << " recovered_files=" << orphan_recovery.recovered_files
                      << " failed_files=" << orphan_recovery.failed_files
                      << " reclaimed_files=" << orphan_recovery.reclaimed_files
                      << " residual_dirty_orphan_files="
                      << orphan_recovery.residual_dirty_orphan_files << std::endl;
            if (orphan_recovery.failed_files > 0 ||
                orphan_recovery.residual_dirty_orphan_files > 0) {
                std::cerr << "[Worker] Crash recovery orphan sweep incomplete; refusing READY transition."
                          << " failed_files=" << orphan_recovery.failed_files
                          << " residual_dirty_orphan_files="
                          << orphan_recovery.residual_dirty_orphan_files << std::endl;
                sb->last_error.store(static_cast<uint32_t>(TachyonError::WORKER_CRASHED),
                                     std::memory_order_release);
                sb->state.store(SharedMemoryState::CORRUPTED, std::memory_order_release);
                Aws::ShutdownAPI(options);
                return 1;
            }

            const StartupCleanCacheRecoveryStats clean_cache_recovery =
                recover_clean_file_cache_on_startup(shm, sb, allocator);
            std::cout << "[Worker] Crash recovery clean cache sweep: reclaimable_clean_files="
                      << clean_cache_recovery.reclaimable_clean_files
                      << " reclaimed_files=" << clean_cache_recovery.reclaimed_files
                      << " reclaimed_pages=" << clean_cache_recovery.reclaimed_pages
                      << " blocked_clean_pinned_files="
                      << clean_cache_recovery.blocked_clean_pinned_files
                      << " blocked_clean_pinned_pages="
                      << clean_cache_recovery.blocked_clean_pinned_pages
                      << " blocked_clean_pinned_resident_pages="
                      << clean_cache_recovery.blocked_clean_pinned_resident_pages
                      << std::endl;
            if (clean_cache_recovery.blocked_clean_pinned_files > 0) {
                std::cerr << "[Worker] Crash recovery clean cache sweep blocked; refusing READY transition."
                          << " blocked_clean_pinned_files="
                          << clean_cache_recovery.blocked_clean_pinned_files
                          << " blocked_clean_pinned_pages="
                          << clean_cache_recovery.blocked_clean_pinned_pages
                          << " blocked_clean_pinned_resident_pages="
                          << clean_cache_recovery.blocked_clean_pinned_resident_pages << std::endl;
                sb->last_error.store(static_cast<uint32_t>(TachyonError::WORKER_CRASHED),
                                     std::memory_order_release);
                sb->state.store(SharedMemoryState::CORRUPTED, std::memory_order_release);
                Aws::ShutdownAPI(options);
                return 1;
            }
        }

        // 2. 同步元数据
        sync_s3_to_registry(s3_client, config.s3_bucket, registry);

        // 3. 发布同步屏障
        sb->state.store(SharedMemoryState::READY, std::memory_order_release);
        std::cout << "[Worker] State transitioned to READY. System fully operational." << std::endl;
        std::cout << "[Worker] S3 Client Ready. Watching RingBuffer..." << std::endl;

        std::mutex flush_debounce_mutex;
        std::unordered_map<uint32_t, std::chrono::steady_clock::time_point> last_flush_time_by_meta;
        std::unordered_map<uint32_t, std::chrono::steady_clock::time_point> last_pressure_defer_time_by_meta;

        initialize_bench_q3_backpressure_observer(sb);

        BackgroundFlushPool* read_miss_pool_ptr = nullptr;
        BackgroundFlushPool flush_pool(
            upload_parallelism,
            [&](const PageFlushTask& task) {
                if (!is_valid_page_offset(sb, task.page_offset)) {
                    return;
                }

                FileMeta* meta = meta_from_offset(shm, sb, task.meta_offset);
                if (!meta || !meta->is_valid) {
                    return;
                }

                if (!file_contains_page(shm, sb, meta, task.page_offset)) {
                    return;
                }

                Page* page = reinterpret_cast<Page*>(shm.get_ptr(task.page_offset));
                const PageState page_state = page->state.load(std::memory_order_acquire);
                if (page_state != PageState::READY || !page_has_unflushed_writes(page)) {
                    return;
                }

                const auto now = std::chrono::steady_clock::now();
                const uint32_t total_pages = allocator.get_total_count();
                const uint32_t free_pages = allocator.get_free_count();
                const uint32_t target_free_pages =
                    target_free_pages_for_adaptive_eviction(sb, total_pages);
                const bool pressure_window = total_pages > 0 && free_pages < target_free_pages;
                const bool same_file_demand_read_miss_active =
                    read_miss_pool_ptr && read_miss_pool_ptr->has_pending_or_inflight(task.meta_offset);
                if (pressure_window && same_file_demand_read_miss_active) {
                    bool emit_log = false;
                    {
                        std::lock_guard<std::mutex> guard(flush_debounce_mutex);
                        auto& last_defer = last_pressure_defer_time_by_meta[task.meta_offset];
                        if (last_defer == std::chrono::steady_clock::time_point::min() ||
                            (now - last_defer) >= std::chrono::seconds(1)) {
                            last_defer = now;
                            emit_log = true;
                        }
                    }
                    if (emit_log) {
                        std::cout << "[Upload][BACKGROUND] Deferring same-file background flush under read-miss pressure"
                                  << " file=" << meta->filename
                                  << " free_pages=" << free_pages
                                  << " target_free_pages=" << target_free_pages
                                  << std::endl;
                    }
                    return;
                }
                {
                    std::lock_guard<std::mutex> guard(flush_debounce_mutex);
                    auto it = last_flush_time_by_meta.find(task.meta_offset);
                    if (it != last_flush_time_by_meta.end() &&
                        (now - it->second) <
                            std::chrono::milliseconds(g_worker_runtime_tuning.background_flush_debounce_ms.value)) {
                        return;
                    }
                    last_flush_time_by_meta[task.meta_offset] = now;
                }

                const bool success = upload_file_to_s3(
                    s3_client,
                    shm,
                    sb,
                    config.s3_bucket,
                    meta,
                    mpu_part_pool_ptr,
                    mpu_ctx,
                    "BACKGROUND",
                    false
                );
                if (!success) {
                    std::cerr << "[Upload][BACKGROUND] Deferred flush failed for " << meta->filename
                              << ". Dirty data remains in memory." << std::endl;
                }
            }
        );

        BackgroundFlushPool* prefetch_pool_ptr = nullptr;
        BackgroundFlushPool prefetch_pool(
            background_threads,
            [&](const PageFlushTask& task) {
                FileMeta* trace_meta = meta_from_offset(shm, sb, task.meta_offset);
                Page* trace_page = is_valid_page_offset(sb, task.page_offset)
                    ? reinterpret_cast<Page*>(shm.get_ptr(task.page_offset))
                    : nullptr;
                if (trace_meta) {
                    const BackgroundFlushPoolStats prefetch_stats =
                        prefetch_pool_ptr ? prefetch_pool_ptr->stats() : BackgroundFlushPoolStats{};
                    std::ostringstream trace_extra;
                    trace_extra << " queue_pending=" << prefetch_stats.pending
                                << " queue_inflight=" << prefetch_stats.inflight
                                << " queue_pending_peak=" << prefetch_stats.pending_peak
                                << " queue_inflight_peak=" << prefetch_stats.inflight_peak;
                    emit_lt2_read_miss_trace(
                        std::cout,
                        "pool_dequeue",
                        "prefetch_pool",
                        trace_meta,
                        task.meta_offset,
                        trace_page,
                        task.page_offset,
                        task.is_speculative,
                        trace_extra.str());
                }
                handle_read_miss(
                    s3_client,
                    shm,
                    config.s3_bucket,
                    task.page_offset,
                    task.meta_offset,
                    allocator,
                    nullptr,
                    false
                );
            }
        );
        prefetch_pool_ptr = &prefetch_pool;
        BackgroundFlushPool read_miss_pool(
            background_threads,
            [&](const PageFlushTask& task) {
                FileMeta* trace_meta = meta_from_offset(shm, sb, task.meta_offset);
                Page* trace_page = is_valid_page_offset(sb, task.page_offset)
                    ? reinterpret_cast<Page*>(shm.get_ptr(task.page_offset))
                    : nullptr;
                if (trace_meta) {
                    const BackgroundFlushPoolStats read_miss_stats =
                        read_miss_pool_ptr ? read_miss_pool_ptr->stats() : BackgroundFlushPoolStats{};
                    std::ostringstream trace_extra;
                    trace_extra << " queue_pending=" << read_miss_stats.pending
                                << " queue_inflight=" << read_miss_stats.inflight
                                << " queue_pending_peak=" << read_miss_stats.pending_peak
                                << " queue_inflight_peak=" << read_miss_stats.inflight_peak;
                    emit_lt2_read_miss_trace(
                        std::cout,
                        "pool_dequeue",
                        "read_miss_pool",
                        trace_meta,
                        task.meta_offset,
                        trace_page,
                        task.page_offset,
                        task.is_speculative,
                        trace_extra.str());
                }
                handle_read_miss(
                    s3_client,
                    shm,
                    config.s3_bucket,
                    task.page_offset,
                    task.meta_offset,
                    allocator,
                    prefetch_pool_ptr,
                    true
                );
            }
        );
        read_miss_pool_ptr = &read_miss_pool;
        g_bench_q3_read_miss_pool_observer.store(&read_miss_pool, std::memory_order_release);
        auto last_eviction_tick = std::chrono::steady_clock::now();
        
        while (g_running.load(std::memory_order_relaxed)) {
            ManifestBufferEvent evt;
            if (sb->ring_buffer.pop(evt)) {
                const ManifestEventType type = evt.type.load(std::memory_order_relaxed);
                record_bench_q3_event(type);

                if (type == ManifestEventType::BARRIER_BOOKKEEPING) {
                    const uint32_t meta_offset = evt.payload_offset;
                    const uint32_t req_seq = evt.meta_offset;
                    FileMeta* meta = meta_from_offset(shm, sb, meta_offset);
                    if (!meta || !meta->is_valid) {
                        std::cerr << "[Worker] Warning: FSYNC received invalid meta offset: "
                                  << meta_offset << std::endl;
                        if (meta) {
                            acknowledge_sync_request(meta, req_seq, ENOENT);
                        }
                        continue;
                    }

                    ScopedTimingMaxRecorder fsync_total_timer(
                        &g_bench_q3_dispatcher_fsync_total_ms_max);
                    const auto wait_pending_begin = std::chrono::steady_clock::now();
                    flush_pool.wait_for_file(meta_offset);
                    read_miss_pool.wait_for_file(meta_offset);
                    prefetch_pool.wait_for_file(meta_offset);
                    mpu_part_pool.wait_for_file(meta_offset);
                    const uint64_t wait_pending_ms = elapsed_wait_ms(wait_pending_begin);
                    update_atomic_max(
                        g_bench_q3_dispatcher_fsync_wait_pending_ms_max,
                        wait_pending_ms);

                    bool success = true;
                    int sync_errno = 0;
                    bool has_active_upload = false;
                    bool is_file_dirty = false;
                    bool publish_committed_via_upload = false;
                    uint64_t sync_upload_ms = 0;
                    const std::string fsync_obs_path = meta->filename;
                    constexpr int kFsyncPrecheckRetryMax = 2;
                    constexpr int kFsyncPrecheckRetryBackoffMs = 10;
                    {
                        PerFileWriteGuard fsync_guard;
                        if (!acquire_per_file_write_guard_with_obs_retry(
                                &per_file_lock_table,
                                sb,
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
                                !cleanup_terminal_failed_active_mpu_state(
                                    mpu_ctx,
                                    meta_offset,
                                    "FSYNC_PRECHECK") &&
                                static_cast<bool>(find_active_mpu_state(mpu_ctx, meta_offset));
                            is_file_dirty =
                                (meta->file_size > 0 &&
                                 meta->first_page_offset != TachyonConfig::NULL_OFFSET) &&
                                file_has_dirty_pages(shm, sb, meta);
                        }
                    }

                    if (success && (is_file_dirty || has_active_upload)) {
                        const auto sync_begin = std::chrono::steady_clock::now();
                        success = upload_file_to_s3(
                            s3_client,
                            shm,
                            sb,
                            config.s3_bucket,
                            meta,
                            mpu_part_pool_ptr,
                            mpu_ctx,
                            "FSYNC",
                            true
                        );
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
                        PerFileWriteGuard ack_guard;
                        if (!acquire_per_file_write_guard_with_obs(
                                &per_file_lock_table,
                                sb,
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
                                std::cerr << "[Upload][FSYNC] Manifest publish failed for "
                                          << meta->filename
                                          << ": " << publish_error << std::endl;
                            }
                        }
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
                else if (type == ManifestEventType::PUBLISH_RESULT) {
                    const uint32_t meta_offset = evt.payload_offset;
                    const uint32_t req_seq = evt.meta_offset;
                    FileMeta* meta = meta_from_offset(shm, sb, meta_offset);
                    if (!meta || !meta->is_valid) {
                        std::cerr << "[Worker] Warning: FILE_CLOSE received invalid meta offset: "
                                  << meta_offset << std::endl;
                        if (meta) {
                            acknowledge_sync_request(meta, req_seq, ENOENT);
                        }
                        continue;
                    }

                    ScopedTimingMaxRecorder file_close_total_timer(
                        &g_bench_q3_dispatcher_file_close_total_ms_max);
                    const auto wait_pending_begin = std::chrono::steady_clock::now();
                    // 确保不会在后台线程仍在读取页面时回收链表，避免 UAF。
                    flush_pool.wait_for_file(meta_offset);
                    read_miss_pool.wait_for_file(meta_offset);
                    prefetch_pool.wait_for_file(meta_offset);
                    mpu_part_pool.wait_for_file(meta_offset);
                    const uint64_t wait_pending_ms = elapsed_wait_ms(wait_pending_begin);
                    update_atomic_max(
                        g_bench_q3_dispatcher_file_close_wait_pending_ms_max,
                        wait_pending_ms);

                    bool has_cached_pages = false;
                    bool is_file_dirty = false;
                    bool has_active_upload = false;
                    bool reclaimed_pages = false;
                    bool publish_committed_via_upload = false;
                    uint64_t sync_upload_ms = 0;
                    uint64_t reclaim_ms = 0;
                    const std::string file_close_obs_path = meta->filename;
                    constexpr int kFileClosePrecheckRetryMax = 2;
                    constexpr int kFileClosePrecheckRetryBackoffMs = 10;
                    {
                        PerFileWriteGuard close_guard;
                        if (!acquire_per_file_write_guard_with_obs_retry(
                                &per_file_lock_table,
                                sb,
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
                            continue;
                        }

                        has_cached_pages =
                            (meta->file_size > 0 &&
                             meta->first_page_offset != TachyonConfig::NULL_OFFSET);
                        if (has_cached_pages) {
                            is_file_dirty = file_has_dirty_pages(shm, sb, meta);
                            has_active_upload =
                                !cleanup_terminal_failed_active_mpu_state(
                                    mpu_ctx,
                                    meta_offset,
                                    "FILE_CLOSE_PRECHECK") &&
                                static_cast<bool>(find_active_mpu_state(mpu_ctx, meta_offset));
                        }
                    }

                    if (has_cached_pages) {
                        if (is_file_dirty || has_active_upload) {
                            std::cout << "[Upload][FILE_CLOSE] Syncing " << meta->filename
                                      << " (" << meta->file_size << " bytes)..." << std::endl;

                            const auto sync_begin = std::chrono::steady_clock::now();
                            const bool success = upload_file_to_s3(
                                s3_client,
                                shm,
                                sb,
                                config.s3_bucket,
                                meta,
                                mpu_part_pool_ptr,
                                mpu_ctx,
                                "FILE_CLOSE",
                                true
                            );
                            sync_upload_ms = elapsed_wait_ms(sync_begin);
                            if (!success) {
                                const int upload_errno = (errno != 0) ? errno : EIO;
                                std::cerr << "[Upload][FILE_CLOSE] CRITICAL FAILED: data remains in RAM (dirty)."
                                          << " errno=" << upload_errno
                                          << std::endl;
                                // 上传失败时保持链表不回收，防止数据丢失。
                                acknowledge_sync_request(meta, req_seq, upload_errno);
                                continue;
                            } else {
                                publish_committed_via_upload = true;
                            }
                        } else {
                            std::cout << "[Evict] Cache evicted for clean file: " << meta->filename << std::endl;
                        }

                        if (!publish_committed_via_upload) {
                            PerFileWriteGuard publish_guard;
                            if (!acquire_per_file_write_guard_with_obs(
                                    &per_file_lock_table,
                                    sb,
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
                                acknowledge_sync_request(meta, req_seq, publish_errno);
                                continue;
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
                                acknowledge_sync_request(meta, req_seq, EIO);
                                continue;
                            }
                        }

                        // upload_file_to_s3() may return after MPU pending_parts reaches 0.
                        // Enforce worker-pool quiescence so all part-body destructors have
                        // released page pins before eviction/deallocation.
                        mpu_part_pool.wait_for_file(meta_offset);

                        const auto reclaim_begin = std::chrono::steady_clock::now();
                        {
                            PerFileWriteGuard reclaim_guard;
                            if (!acquire_per_file_write_guard_with_obs(
                                    &per_file_lock_table,
                                    sb,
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
                                acknowledge_sync_request(meta, req_seq, reclaim_errno);
                                continue;
                            }

                            const bool still_dirty =
                                (meta->first_page_offset != TachyonConfig::NULL_OFFSET) &&
                                file_has_dirty_pages(shm, sb, meta);
                            const bool cleaned_terminal_failed_state =
                                cleanup_terminal_failed_active_mpu_state(
                                    mpu_ctx,
                                    meta_offset,
                                    "FILE_CLOSE_RECLAIM");
                            const std::shared_ptr<MPUState> still_active_state =
                                cleaned_terminal_failed_state
                                    ? nullptr
                                    : find_active_mpu_state(mpu_ctx, meta_offset);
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
                                acknowledge_sync_request(meta, req_seq, EIO);
                                continue;
                            }
                            const bool still_active_upload = still_active_snapshot.has_state;
                            const bool still_pinned =
                                (meta->first_page_offset != TachyonConfig::NULL_OFFSET) &&
                                file_has_pinned_pages(shm, sb, meta);
                            if (still_dirty || still_active_upload || still_pinned) {
                                std::cerr << "[Upload][FILE_CLOSE] Skip reclaim due to pending dirty state"
                                          << " (dirty=" << still_dirty
                                          << ", active_upload=" << still_active_upload
                                          << ", pinned=" << still_pinned << ")." << std::endl;
                                acknowledge_sync_request(meta, req_seq, EBUSY);
                                continue;
                            }

                            if (meta->first_page_offset != TachyonConfig::NULL_OFFSET) {
                                allocator.deallocate_chain(meta->first_page_offset);
                                meta->first_page_offset = TachyonConfig::NULL_OFFSET;
                                meta->last_page_offset = TachyonConfig::NULL_OFFSET;
                                reclaimed_pages = true;
                            }
                        }
                        reclaim_ms = elapsed_wait_ms(reclaim_begin);

                        if (reclaimed_pages) {
                            maybe_notify_backpressure_gate_open(sb, &mpu_ctx, "file_close");
                        }

                        std::cout << "[Upload][FILE_CLOSE] Close timing"
                                  << " wait_pending_ms=" << wait_pending_ms
                                  << " sync_upload_ms=" << sync_upload_ms
                                  << " reclaim_ms=" << reclaim_ms
                                  << " total_ms=" << file_close_total_timer.elapsed_ms()
                                  << " reclaimed_pages=" << (reclaimed_pages ? 1 : 0)
                                  << std::endl;
                        std::cout << "[Resource] Memory Pool: " << allocator.get_free_count()
                                  << "/" << allocator.get_total_count()
                                  << " pages free." << std::endl;
                    }

                    if (!has_cached_pages && !publish_committed_via_upload) {
                        PerFileWriteGuard publish_guard;
                        if (!acquire_per_file_write_guard_with_obs(
                                &per_file_lock_table,
                                sb,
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
                            acknowledge_sync_request(meta, req_seq, publish_errno);
                            continue;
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
                            acknowledge_sync_request(meta, req_seq, EIO);
                            continue;
                        }
                    }

                    acknowledge_sync_request(meta, req_seq, 0);
                }
                else if (type == ManifestEventType::READER_PIN_ACCOUNTING) {
                    PageFlushTask read_miss_task;
                    read_miss_task.page_offset = evt.payload_offset;
                    read_miss_task.meta_offset = evt.meta_offset;
                    read_miss_task.is_speculative = false;
                    FileMeta* trace_meta = meta_from_offset(shm, sb, evt.meta_offset);
                    Page* trace_page = is_valid_page_offset(sb, evt.payload_offset)
                        ? reinterpret_cast<Page*>(shm.get_ptr(evt.payload_offset))
                        : nullptr;
                    emit_lt2_read_miss_trace(
                        std::cout,
                        "dispatcher_pop",
                        "dispatcher",
                        trace_meta,
                        evt.meta_offset,
                        trace_page,
                        evt.payload_offset,
                        false);
                    const FlushTaskSubmitResult submit_result = read_miss_pool.submit(read_miss_task);
                    if (trace_meta) {
                        const BackgroundFlushPoolStats read_miss_stats = read_miss_pool.stats();
                        std::ostringstream trace_extra;
                        trace_extra << " submit_result="
                                    << flush_task_submit_result_to_cstr(submit_result)
                                    << " queue_pending=" << read_miss_stats.pending
                                    << " queue_inflight=" << read_miss_stats.inflight
                                    << " queue_pending_peak=" << read_miss_stats.pending_peak
                                    << " queue_inflight_peak=" << read_miss_stats.inflight_peak;
                        emit_lt2_read_miss_trace(
                            std::cout,
                            "submit_result",
                            "read_miss_pool",
                            trace_meta,
                            evt.meta_offset,
                            trace_page,
                            evt.payload_offset,
                            false,
                            trace_extra.str());
                    }
                    if (submit_result == FlushTaskSubmitResult::INVALID ||
                        submit_result == FlushTaskSubmitResult::STOPPING) {
                        rollback_fetching_read_miss_page(shm, sb, evt.payload_offset);
                    }
                }
                else if (type == ManifestEventType::PUBLISH_INTENT) {
                    uint32_t resolved_meta_offset = evt.meta_offset;
                    if (!is_valid_meta_offset(sb, resolved_meta_offset)) {
                        resolved_meta_offset = find_meta_offset_for_page(shm, sb, evt.payload_offset);
                    }

                    if (resolved_meta_offset == TachyonConfig::NULL_OFFSET) {
                        continue;
                    }

                    PageFlushTask write_page_task;
                    write_page_task.page_offset = evt.payload_offset;
                    write_page_task.meta_offset = resolved_meta_offset;
                    flush_pool.submit(write_page_task);
                }
            } else {
                std::this_thread::sleep_for(std::chrono::milliseconds(1));
            }

            observe_bench_q3_backpressure(sb);
            const auto now = std::chrono::steady_clock::now();
            if ((now - last_eviction_tick) >= worker_eviction_tick_interval()) {
                maybe_run_adaptive_eviction(
                    s3_client,
                    shm,
                    sb,
                    allocator,
                    config.s3_bucket,
                    &flush_pool,
                    &read_miss_pool,
                    &prefetch_pool,
                    &mpu_part_pool,
                    mpu_ctx
                );
                last_eviction_tick = now;
            }
        }

        g_bench_q3_read_miss_pool_observer.store(nullptr, std::memory_order_release);
        g_manifest_publication_registry.store(nullptr, std::memory_order_release);
        g_immutable_extent_catalog.store(nullptr, std::memory_order_release);
        read_miss_pool.stop();
        prefetch_pool.stop();
        flush_pool.stop();
        mpu_part_pool.stop();

    } catch (const std::exception& e) {
        std::cerr << "[Worker] Exception: " << e.what() << std::endl;
        Aws::ShutdownAPI(options);
        return 1;
    }

    Aws::ShutdownAPI(options);
    const int forced_exit_code = g_worker_forced_exit_code.load(std::memory_order_acquire);
    return (forced_exit_code != 0) ? forced_exit_code : 0;
}
