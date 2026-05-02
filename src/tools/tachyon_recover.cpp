#include <algorithm>
#include <cerrno>
#include <chrono>
#include <cstdlib>
#include <cstdint>
#include <cstring>
#include <cctype>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <limits>
#include <memory>
#include <signal.h>
#include <sstream>
#include <string>
#include <thread>
#include <utility>
#include <vector>

#include "core/allocator.hpp"
#include "core/backpressure.hpp"
#include "core/config.hpp"
#include "core/file_crc32.hpp"
#include "core/local_wal.hpp"
#include "core/layout.hpp"
#include "core/per_file_lock_tuning.hpp"
#include "core/per_file_rwlock.hpp"
#include "core/ring_buffer.hpp"
#include "core/shm_manager.hpp"
#include "worker/immutable_extent_catalog.hpp"
#include "worker/manifest_journal.hpp"
#include "worker/manifest_publication_runtime.hpp"

// Security boundary: owner tag domains lock ownership semantics; runtime override is forbidden.
constexpr uint64_t kRecoverPerFileOwnerTag = 0x5245434F56455200ULL; // "RECOVER"
constexpr int kRecoverOrphansCommitRetryMax = 2;
constexpr uint64_t kRecoverOrphansCommitBackoffBaseMs = 25ULL;
constexpr uint64_t kSharedMemoryOwnerTakeoverThresholdNs = 5ULL * 1000ULL * 1000ULL * 1000ULL;

thread_local uint32_t g_recover_allocator_lock_depth = 0;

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

uint64_t recover_realtime_now_ns() {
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

    snapshot.pid = sb->owner_pid.load(std::memory_order_acquire);
    snapshot.start_time_ticks = sb->owner_start_time_ticks.load(std::memory_order_acquire);
    snapshot.heartbeat_ns = sb->owner_heartbeat_ns.load(std::memory_order_acquire);
    return snapshot;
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

const PerFileLockTuning::ResolvedPerFileLockTiming& recover_lock_timing() {
    return PerFileLockTuning::RecoverRuntime();
}

enum class RecoverCommitRetrySource : uint8_t {
    kDefault = 0,
    kEnv = 1,
};

const char* recover_commit_retry_source_to_cstr(RecoverCommitRetrySource source) {
    return source == RecoverCommitRetrySource::kEnv ? "env" : "default";
}

struct RecoverCommitRetryConfig {
    int retry_max;
    uint64_t backoff_base_ms;
    RecoverCommitRetrySource source;
};

bool parse_recover_retry_max_env(const char* env_name, int* out_value) {
    if (!env_name || !out_value) {
        return false;
    }

    const char* raw = std::getenv(env_name);
    if (!raw) {
        return false;
    }
    if (raw[0] == '\0' || raw[0] == '-') {
        std::cerr << "[Recover][CommitRetry] event=invalid_env key=" << env_name
                  << " raw=" << (raw[0] == '\0' ? "<EMPTY>" : raw)
                  << " reason=empty_or_negative" << std::endl;
        return false;
    }

    errno = 0;
    char* end = nullptr;
    const long long parsed = std::strtoll(raw, &end, 10);
    if (errno != 0 || !end || *end != '\0' || parsed < 0 ||
        parsed > static_cast<long long>(std::numeric_limits<int>::max())) {
        std::cerr << "[Recover][CommitRetry] event=invalid_env key=" << env_name
                  << " raw=" << raw
                  << " reason=parse_or_range" << std::endl;
        return false;
    }

    *out_value = static_cast<int>(parsed);
    return true;
}

bool parse_recover_backoff_ms_env(const char* env_name, uint64_t* out_value) {
    if (!env_name || !out_value) {
        return false;
    }

    const char* raw = std::getenv(env_name);
    if (!raw) {
        return false;
    }
    if (raw[0] == '\0' || raw[0] == '-') {
        std::cerr << "[Recover][CommitRetry] event=invalid_env key=" << env_name
                  << " raw=" << (raw[0] == '\0' ? "<EMPTY>" : raw)
                  << " reason=empty_or_negative" << std::endl;
        return false;
    }

    errno = 0;
    char* end = nullptr;
    const unsigned long long parsed = std::strtoull(raw, &end, 10);
    if (errno != 0 || !end || *end != '\0' || parsed == 0ULL) {
        std::cerr << "[Recover][CommitRetry] event=invalid_env key=" << env_name
                  << " raw=" << raw
                  << " reason=parse_or_range" << std::endl;
        return false;
    }

    *out_value = static_cast<uint64_t>(parsed);
    return true;
}

const RecoverCommitRetryConfig& recover_commit_retry_config() {
    static const RecoverCommitRetryConfig cfg = []() {
        constexpr const char* kRetryMaxEnv = "TACHYON_RECOVER_COMMIT_RETRY_MAX";
        constexpr const char* kBackoffEnv = "TACHYON_RECOVER_COMMIT_BACKOFF_BASE_MS";

        int retry_max = kRecoverOrphansCommitRetryMax;
        uint64_t backoff_base_ms = kRecoverOrphansCommitBackoffBaseMs;

        const bool retry_env_present = std::getenv(kRetryMaxEnv) != nullptr;
        const bool backoff_env_present = std::getenv(kBackoffEnv) != nullptr;

        bool retry_from_env = false;
        bool backoff_from_env = false;
        bool invalid_env = false;

        if (retry_env_present) {
            if (parse_recover_retry_max_env(kRetryMaxEnv, &retry_max)) {
                retry_from_env = true;
            } else {
                invalid_env = true;
            }
        }
        if (backoff_env_present) {
            if (parse_recover_backoff_ms_env(kBackoffEnv, &backoff_base_ms)) {
                backoff_from_env = true;
            } else {
                invalid_env = true;
            }
        }

        if (invalid_env) {
            std::cerr << "[Recover][CommitRetry] event=fallback_to_default"
                      << " retry_max=" << kRecoverOrphansCommitRetryMax
                      << " backoff_base_ms=" << kRecoverOrphansCommitBackoffBaseMs
                      << std::endl;
            return RecoverCommitRetryConfig{
                kRecoverOrphansCommitRetryMax,
                kRecoverOrphansCommitBackoffBaseMs,
                RecoverCommitRetrySource::kDefault,
            };
        }

        const bool any_env = retry_from_env || backoff_from_env;
        return RecoverCommitRetryConfig{
            retry_max,
            backoff_base_ms,
            any_env ? RecoverCommitRetrySource::kEnv : RecoverCommitRetrySource::kDefault,
        };
    }();
    return cfg;
}

void print_recover_runtime_settings() {
    const auto& lock_timing = recover_lock_timing();
    const auto& retry_cfg = recover_commit_retry_config();
    std::cout << "[Recover][PerFileLock] component=recover"
              << " timeout_ms=" << PerFileLockTuning::ns_to_ms(lock_timing.timeout_ns)
              << " lease_ms=" << PerFileLockTuning::ns_to_ms(lock_timing.lease_ns)
              << " source=" << PerFileLockTuning::timing_source_to_cstr(lock_timing.source)
              << std::endl;
    std::cout << "[Recover][CommitRetry] component=recover"
              << " retry_max=" << retry_cfg.retry_max
              << " backoff_base_ms=" << retry_cfg.backoff_base_ms
              << " source=" << recover_commit_retry_source_to_cstr(retry_cfg.source)
              << std::endl;
}

void print_recover_runtime_settings(std::ostream& os) {
    const auto& lock_timing = recover_lock_timing();
    const auto& retry_cfg = recover_commit_retry_config();
    os << "[Recover][PerFileLock] component=recover"
       << " timeout_ms=" << PerFileLockTuning::ns_to_ms(lock_timing.timeout_ns)
       << " lease_ms=" << PerFileLockTuning::ns_to_ms(lock_timing.lease_ns)
       << " source=" << PerFileLockTuning::timing_source_to_cstr(lock_timing.source)
       << std::endl;
    os << "[Recover][CommitRetry] component=recover"
       << " retry_max=" << retry_cfg.retry_max
       << " backoff_base_ms=" << retry_cfg.backoff_base_ms
       << " source=" << recover_commit_retry_source_to_cstr(retry_cfg.source)
       << std::endl;
}

uint64_t elapsed_wait_ms(const std::chrono::steady_clock::time_point& begin) {
    const auto delta = std::chrono::steady_clock::now() - begin;
    return static_cast<uint64_t>(std::chrono::duration_cast<std::chrono::milliseconds>(delta).count());
}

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

void emit_obs_v1(std::ostream& os,
                 const char* legacy_prefix,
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

    os << (legacy_prefix ? legacy_prefix : "[Recover]")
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

uint64_t recover_lock_owner_session_id(const SuperBlock* sb) {
    if (!sb) {
        return kRecoverPerFileOwnerTag;
    }
    const uint64_t session_id = sb->session_id.load(std::memory_order_acquire);
    return session_id ^ kRecoverPerFileOwnerTag;
}

bool is_valid_meta_offset(const SuperBlock* sb, uint32_t meta_offset);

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

void emit_recover_commit_retry_obs(const SuperBlock* sb,
                                   const std::string& path,
                                   uint32_t meta_offset,
                                   int retry_idx,
                                   int retry_max,
                                   uint64_t backoff_ms,
                                   const char* result,
                                   int err_code) {
    const PerFileLockObsSnapshot snapshot = snapshot_per_file_lock_obs(sb, meta_offset);
    std::cerr << "[Recover] | obs_v1 component=recover"
              << " path=" << sanitize_obs_value(path)
              << " phase=recover_orphans_commit"
              << " op=per_file_write_lock_backoff"
              << " meta_offset=" << meta_offset
              << " owner_session=" << snapshot.owner_session
              << " lock_epoch=" << snapshot.lock_epoch
              << " wait_ms=" << backoff_ms
              << " timeout=1"
              << " retry_idx=" << retry_idx
              << " retry_max=" << retry_max
              << " backoff_ms=" << backoff_ms
              << " result=" << (result ? result : "retry")
              << " errno=" << err_code
              << std::endl;
}

bool verify_per_file_lock_order(const char* stage, uint32_t meta_offset) {
    if (g_recover_allocator_lock_depth == 0) {
        return true;
    }

    errno = EDEADLK;
    std::cerr << "[Recover][" << (stage ? stage : "UNKNOWN")
              << "] Lock order violation: attempted to wait per-file lock while allocator_lock held"
              << " (meta_offset=" << meta_offset << ")." << std::endl;
    return false;
}

std::string get_state_string(SharedMemoryState state_val) {
    switch (state_val) {
        case SharedMemoryState::UNKNOWN: return "UNKNOWN";
        case SharedMemoryState::FORMATTING: return "FORMATTING";
        case SharedMemoryState::SYNCING: return "SYNCING";
        case SharedMemoryState::READY: return "READY";
        case SharedMemoryState::DRAINING: return "DRAINING";
        case SharedMemoryState::CORRUPTED: return "CORRUPTED";
        default: return "INVALID(" + std::to_string(static_cast<int>(state_val)) + ")";
    }
}

uint32_t page_desc_area_start(const SuperBlock* sb) {
    return sb->file_index_offset + sb->file_index_capacity * sizeof(uint32_t);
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

bool is_valid_meta_offset(const SuperBlock* sb, uint32_t meta_offset) {
    const uint64_t start = sb->meta_area_offset;
    const uint64_t end = start + static_cast<uint64_t>(sb->max_files) * sizeof(FileMeta);
    const uint64_t candidate_end = static_cast<uint64_t>(meta_offset) + sizeof(FileMeta);

    if (meta_offset < start || candidate_end > end) {
        return false;
    }

    return ((meta_offset - static_cast<uint32_t>(start)) % sizeof(FileMeta)) == 0;
}

bool acquire_per_file_write_guard(PerFileRWLockTable* lock_table,
                                  const SuperBlock* sb,
                                  uint32_t meta_offset,
                                  const char* stage,
                                  PerFileWriteGuard* out_guard) {
    if (!lock_table || !sb || !out_guard) {
        errno = EIO;
        return false;
    }
    if (!is_valid_meta_offset(sb, meta_offset)) {
        errno = EINVAL;
        return false;
    }
    if (!verify_per_file_lock_order(stage, meta_offset)) {
        return false;
    }

    if (lock_table->try_acquire_write(meta_offset,
                                      recover_lock_owner_session_id(sb),
                                      recover_lock_timing().timeout_ns,
                                      recover_lock_timing().lease_ns,
                                      out_guard)) {
        return true;
    }

    errno = ETIMEDOUT;
    return false;
}

bool acquire_per_file_write_guard_with_obs(PerFileRWLockTable* lock_table,
                                           const SuperBlock* sb,
                                           uint32_t meta_offset,
                                           const char* stage,
                                           const std::string& path,
                                           const char* phase,
                                           int retry_idx,
                                           int retry_max,
                                           PerFileWriteGuard* out_guard) {
    if (!lock_obs_enabled()) {
        return acquire_per_file_write_guard(lock_table, sb, meta_offset, stage, out_guard);
    }

    const uint64_t requested_owner_session = recover_lock_owner_session_id(sb);
    const auto begin = std::chrono::steady_clock::now();
    const bool acquired =
        acquire_per_file_write_guard(lock_table, sb, meta_offset, stage, out_guard);
    const int lock_errno = acquired ? 0 : errno;
    const int timeout = (!acquired && lock_errno == ETIMEDOUT) ? 1 : 0;
    const PerFileLockObsSnapshot snapshot = snapshot_per_file_lock_obs(sb, meta_offset);
    const uint64_t owner_session =
        (snapshot.owner_session != 0) ? snapshot.owner_session : (acquired ? requested_owner_session : 0);
    emit_obs_v1(acquired ? std::cout : std::cerr,
                "[Recover]",
                "recover",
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

inline bool recover_page_has_non_local_durable_writes(const Page* page) {
    const uint32_t write_epoch = page->write_epoch.load(std::memory_order_acquire);
    const uint32_t local_durable_epoch =
        page->local_durable_epoch.load(std::memory_order_acquire);
    return write_epoch != local_durable_epoch;
}

bool file_has_non_local_durable_pages(SharedMemoryManager& shm,
                                      const SuperBlock* sb,
                                      const FileMeta* meta) {
    uint32_t current = meta->first_page_offset;
    size_t hop_count = 0;

    while (current != TachyonConfig::NULL_OFFSET) {
        if (++hop_count > sb->total_pages + 1) {
            std::cerr << "[Recover] CRITICAL: Page chain loop detected while scanning non-local-durable pages."
                      << std::endl;
            std::abort();
        }

        if (!is_valid_page_offset(sb, current)) {
            std::cerr << "[Recover] CRITICAL: Invalid page offset while scanning non-local-durable pages: "
                      << current << std::endl;
            std::abort();
        }

        Page* page = reinterpret_cast<Page*>(shm.get_ptr(current));
        if (recover_page_has_non_local_durable_writes(page)) {
            return true;
        }

        current = page->next_offset;
    }

    return false;
}

bool file_has_pinned_pages(SharedMemoryManager& shm, const SuperBlock* sb, const FileMeta* meta) {
    uint32_t current = meta->first_page_offset;
    size_t hop_count = 0;

    while (current != TachyonConfig::NULL_OFFSET) {
        if (++hop_count > sb->total_pages + 1) {
            std::cerr << "[Recover] CRITICAL: Page chain loop detected while scanning pinned pages." << std::endl;
            std::abort();
        }

        if (!is_valid_page_offset(sb, current)) {
            std::cerr << "[Recover] CRITICAL: Invalid page offset while scanning pinned pages: "
                      << current << std::endl;
            std::abort();
        }

        Page* page = reinterpret_cast<Page*>(shm.get_ptr(current));
        if (page->pin_count.load(std::memory_order_acquire) != 0) {
            return true;
        }

        current = page->next_offset;
    }

    return false;
}

bool file_has_remote_commit_debt_pages(SharedMemoryManager& shm,
                                       const SuperBlock* sb,
                                       const FileMeta* meta) {
    uint32_t current = meta->first_page_offset;
    size_t hop_count = 0;

    while (current != TachyonConfig::NULL_OFFSET) {
        if (++hop_count > sb->total_pages + 1) {
            std::cerr << "[Recover] CRITICAL: Page chain loop detected while scanning remote commit debt."
                      << std::endl;
            std::abort();
        }

        if (!is_valid_page_offset(sb, current)) {
            std::cerr << "[Recover] CRITICAL: Invalid page offset while scanning remote commit debt: "
                      << current << std::endl;
            std::abort();
        }

        Page* page = reinterpret_cast<Page*>(shm.get_ptr(current));
        const uint32_t local_durable_epoch =
            page->local_durable_epoch.load(std::memory_order_acquire);
        const uint32_t committed_epoch = page->committed_epoch.load(std::memory_order_acquire);
        if (local_durable_epoch != committed_epoch) {
            return true;
        }

        current = page->next_offset;
    }

    return false;
}

void mark_file_pages_locally_durable(SharedMemoryManager& shm, const SuperBlock* sb, FileMeta* meta) {
    uint32_t current = meta->first_page_offset;
    size_t hop_count = 0;

    while (current != TachyonConfig::NULL_OFFSET) {
        if (++hop_count > sb->total_pages + 1) {
            std::cerr << "[Recover] CRITICAL: Page chain loop detected while committing dirty pages." << std::endl;
            std::abort();
        }

        if (!is_valid_page_offset(sb, current)) {
            std::cerr << "[Recover] CRITICAL: Invalid page offset while committing dirty pages: "
                      << current << std::endl;
            std::abort();
        }

        Page* page = reinterpret_cast<Page*>(shm.get_ptr(current));
        const uint32_t write_epoch = page->write_epoch.load(std::memory_order_acquire);
        page->local_durable_epoch.store(write_epoch, std::memory_order_release);
        page->local_durable_dirty_start.store(0, std::memory_order_release);
        page->local_durable_dirty_end.store(0, std::memory_order_release);
        tachyon_clear_local_durable_dirty_chunks(page, std::memory_order_release);
        current = page->next_offset;
    }
}

bool try_reclaim_clean_file_cache(SharedMemoryManager& shm,
                                  const SuperBlock* sb,
                                  PageAllocator* allocator,
                                  FileMeta* meta) {
    if (!allocator || !meta || meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
        return false;
    }
    if (file_has_non_local_durable_pages(shm, sb, meta) ||
        file_has_remote_commit_debt_pages(shm, sb, meta) ||
        file_has_pinned_pages(shm, sb, meta)) {
        return false;
    }

    allocator->deallocate_chain(meta->first_page_offset);
    meta->first_page_offset = TachyonConfig::NULL_OFFSET;
    meta->last_page_offset = TachyonConfig::NULL_OFFSET;
    return true;
}

uint32_t count_dirty_orphan_files(SharedMemoryManager& shm, SuperBlock* sb, FileMeta* metas) {
    uint32_t count = 0;
    for (uint32_t i = 0; i < sb->max_files; ++i) {
        FileMeta* meta = &metas[i];
        if (!meta->is_valid || meta->file_size == 0 ||
            meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
            continue;
        }

        if (file_has_non_local_durable_pages(shm, sb, meta)) {
            ++count;
        }
    }
    return count;
}

struct PoolGlobalStats {
    uint32_t total_pages = 0;
    uint32_t used_pages = 0;
    uint32_t free_pages = 0;
    uint32_t dirty_pages = 0;
    uint32_t pinned_pages = 0;
    uint32_t dirty_orphan_files = 0;
    bool ring_has_data = false;
    SharedMemoryState state = SharedMemoryState::UNKNOWN;
    BackpressureSnapshot backpressure{};
};

struct FileRuntimeStats {
    uint32_t slot_id = 0;
    uint32_t meta_offset = TachyonConfig::NULL_OFFSET;
    std::string filename;
    bool is_valid = false;
    uint64_t file_size = 0;
    uint32_t first_page_offset = TachyonConfig::NULL_OFFSET;
    uint32_t last_page_offset = TachyonConfig::NULL_OFFSET;
    uint32_t sync_request_seq = 0;
    uint32_t sync_ack_seq = 0;
    int32_t sync_ack_errno = 0;
    uint64_t local_visible_generation = 0;
    uint64_t remote_committed_generation = 0;
    uint64_t remote_closeout_reserved_generation = 0;
    uint32_t file_crc32 = 0;
    uint64_t file_crc32_file_size = 0;
    uint32_t file_crc32_state = 0;
    uint32_t resident_pages = 0;
    uint32_t dirty_pages = 0;
    uint32_t pinned_pages = 0;
    uint32_t max_write_epoch = 0;
    uint32_t max_committed_epoch = 0;
    bool dirty_orphan = false;
    bool page_chain_valid = true;
};

PoolGlobalStats collect_pool_global_stats(SharedMemoryManager& shm, SuperBlock* sb, FileMeta* metas) {
    PageAllocator allocator(shm.get_base());

    PoolGlobalStats stats;
    stats.total_pages = allocator.get_total_count();
    stats.used_pages = allocator.get_used_count();
    stats.free_pages = allocator.get_free_count();
    stats.dirty_orphan_files = count_dirty_orphan_files(shm, sb, metas);
    stats.ring_has_data = !sb->ring_buffer.is_empty();
    stats.state = sb->state.load(std::memory_order_acquire);
    stats.backpressure = read_backpressure_snapshot(sb);

    const uint32_t page_area_start = page_desc_area_start(sb);
    for (uint32_t page_idx = 0; page_idx < sb->total_pages; ++page_idx) {
        const uint32_t page_offset = page_area_start + page_idx * sizeof(Page);
        Page* page = reinterpret_cast<Page*>(shm.get_ptr(page_offset));
        if (recover_page_has_non_local_durable_writes(page)) {
            ++stats.dirty_pages;
        }
        if (page->pin_count.load(std::memory_order_acquire) != 0) {
            ++stats.pinned_pages;
        }
    }

    return stats;
}

FileRuntimeStats collect_file_runtime_stats(SharedMemoryManager& shm,
                                            const SuperBlock* sb,
                                            const FileMeta* meta,
                                            uint32_t slot_id) {
    FileRuntimeStats stats;
    if (!sb || !meta) {
        stats.page_chain_valid = false;
        return stats;
    }

    stats.slot_id = slot_id;
    stats.meta_offset = sb->meta_area_offset + slot_id * sizeof(FileMeta);
    stats.filename = meta->filename;
    stats.is_valid = meta->is_valid;
    stats.file_size = meta->file_size;
    stats.first_page_offset = meta->first_page_offset;
    stats.last_page_offset = meta->last_page_offset;
    stats.sync_request_seq = meta->sync_request_seq.load(std::memory_order_acquire);
    stats.sync_ack_seq = meta->sync_ack_seq.load(std::memory_order_acquire);
    stats.sync_ack_errno = meta->sync_ack_errno.load(std::memory_order_acquire);
    stats.local_visible_generation =
        meta->local_visible_generation.load(std::memory_order_acquire);
    stats.remote_committed_generation =
        meta->remote_committed_generation.load(std::memory_order_acquire);
    stats.remote_closeout_reserved_generation =
        meta->remote_closeout_reserved_generation.load(std::memory_order_acquire);
    stats.file_crc32 = meta->file_crc32.load(std::memory_order_acquire);
    stats.file_crc32_file_size =
        meta->file_crc32_file_size.load(std::memory_order_acquire);
    stats.file_crc32_state = meta->file_crc32_state.load(std::memory_order_acquire);

    uint32_t current = meta->first_page_offset;
    size_t hop_count = 0;
    while (current != TachyonConfig::NULL_OFFSET) {
        if (++hop_count > sb->total_pages + 1) {
            stats.page_chain_valid = false;
            break;
        }
        if (!is_valid_page_offset(sb, current)) {
            stats.page_chain_valid = false;
            break;
        }

        Page* page = reinterpret_cast<Page*>(shm.get_ptr(current));
        ++stats.resident_pages;
        const uint32_t write_epoch = page->write_epoch.load(std::memory_order_acquire);
        stats.max_write_epoch = std::max(stats.max_write_epoch, write_epoch);
        stats.max_committed_epoch = std::max(
            stats.max_committed_epoch,
            page->committed_epoch.load(std::memory_order_acquire));
        if (recover_page_has_non_local_durable_writes(page)) {
            ++stats.dirty_pages;
        }
        if (page->pin_count.load(std::memory_order_acquire) != 0) {
            ++stats.pinned_pages;
        }

        current = page->next_offset;
    }

    stats.dirty_orphan = stats.resident_pages > 0 && stats.dirty_pages > 0;
    return stats;
}

bool should_track_file_for_stats(const FileMeta& meta) {
    return meta.is_valid || meta.file_size > 0 ||
           meta.first_page_offset != TachyonConfig::NULL_OFFSET ||
           meta.last_page_offset != TachyonConfig::NULL_OFFSET;
}

std::string escape_json_string(const std::string& input) {
    std::ostringstream escaped;
    for (unsigned char ch : input) {
        switch (ch) {
            case '\\':
                escaped << "\\\\";
                break;
            case '"':
                escaped << "\\\"";
                break;
            case '\b':
                escaped << "\\b";
                break;
            case '\f':
                escaped << "\\f";
                break;
            case '\n':
                escaped << "\\n";
                break;
            case '\r':
                escaped << "\\r";
                break;
            case '\t':
                escaped << "\\t";
                break;
            default:
                if (ch < 0x20) {
                    escaped << "\\u"
                            << std::hex << std::setw(4) << std::setfill('0')
                            << static_cast<unsigned int>(ch)
                            << std::dec << std::setfill(' ');
                } else {
                    escaped << static_cast<char>(ch);
                }
                break;
        }
    }
    return escaped.str();
}

void print_help(const char* prog) {
    std::cout << "Usage: " << prog
              << " [list|recover <file_id>|drain <file_id>|fence <file_id>"
              << "|commit_complete <file_id> [generation]|recover-orphans|stats [--json]]"
              << std::endl;
}

void list_files(SharedMemoryManager& shm, SuperBlock* sb, FileMeta* metas) {
    std::cout << "\n[Tachyon Recovery] Active Files in SHM:\n";
    std::cout << std::string(80, '-') << std::endl;
    std::cout << std::left << std::setw(8) << "ID"
              << std::setw(40) << "Filename"
              << std::setw(15) << "Size (Bytes)"
              << "Status" << std::endl;
    std::cout << std::string(80, '-') << std::endl;

    int count = 0;
    for (uint32_t i = 0; i < sb->max_files; ++i) {
        if (metas[i].file_size > 0 || metas[i].first_page_offset != TachyonConfig::NULL_OFFSET) {
            FileMeta& meta = metas[i];
            const uint64_t local_visible_generation =
                meta.local_visible_generation.load(std::memory_order_acquire);
            const uint64_t remote_committed_generation =
                meta.remote_committed_generation.load(std::memory_order_acquire);

            std::string status;
            if (meta.first_page_offset != TachyonConfig::NULL_OFFSET &&
                file_has_non_local_durable_pages(shm, sb, &meta)) {
                status = "Foreground Pending Local Durable";
            } else if (local_visible_generation > remote_committed_generation) {
                status = "Local Durable, Background Pending";
            } else {
                status = "Foreground Complete, Background Complete";
            }

            std::cout << std::left << std::setw(8) << i
                      << std::setw(50) << meta.filename
                      << std::setw(15) << meta.file_size
                      << status << std::endl;
            count++;
        }
    }

    if (count == 0) {
        std::cout << "(No active files found)" << std::endl;
    }
    std::cout << std::string(80, '-') << std::endl;
}

bool trigger_recovery(SuperBlock* sb, FileMeta* metas, uint32_t target_id) {
    if (target_id >= sb->max_files || !metas[target_id].is_valid) {
        std::cerr << "Error: Invalid or empty File ID " << target_id << std::endl;
        return false;
    }

    FileMeta& target = metas[target_id];
    const uint64_t local_visible_generation =
        target.local_visible_generation.load(std::memory_order_acquire);
    const uint64_t remote_committed_generation =
        target.remote_committed_generation.load(std::memory_order_acquire);
    const bool has_background_object_store_gap =
        local_visible_generation > remote_committed_generation;

    if (target.first_page_offset == TachyonConfig::NULL_OFFSET &&
        !has_background_object_store_gap) {
        std::cout << "[Recover] Skip: File " << target.filename
                  << " has no resident pages and no pending background object-store completion."
                  << std::endl;
        return true;
    }

    std::cout << "[Recover] Scheduling background object-store completion for: "
              << target.filename
              << " (ID: " << target_id
              << ", resident_pages="
              << (target.first_page_offset == TachyonConfig::NULL_OFFSET ? 0 : 1)
              << ", local_visible_generation=" << local_visible_generation
              << ", remote_committed_generation=" << remote_committed_generation
              << ")..." << std::endl;

    const size_t meta_offset = sb->meta_area_offset + (target_id * sizeof(FileMeta));
    int retries = 0;
    while (!sb->ring_buffer.push(ManifestEventType::PUBLISH_RESULT, static_cast<uint32_t>(meta_offset))) {
        if (++retries > 100) {
            std::cerr << "Error: Ring Buffer Full! Is the Worker running?" << std::endl;
            return false;
        }
        std::this_thread::sleep_for(std::chrono::milliseconds(10));
    }

    std::cout << "[Recover] Signal sent. Check Worker logs." << std::endl;
    return true;
}

bool drain_background_object_store_completion(SuperBlock* sb,
                                              FileMeta* metas,
                                              uint32_t target_id,
                                              uint64_t timeout_ms) {
    if (target_id >= sb->max_files || !metas[target_id].is_valid) {
        std::cerr << "Error: Invalid or empty File ID " << target_id << std::endl;
        return false;
    }

    FileMeta& target = metas[target_id];
    const uint64_t target_generation =
        target.local_visible_generation.load(std::memory_order_acquire);
    const uint64_t initial_remote_generation =
        target.remote_committed_generation.load(std::memory_order_acquire);

    if (target_generation == 0 || initial_remote_generation >= target_generation) {
        std::cout << "[Recover][drain] Already complete for " << target.filename
                  << " (target_generation=" << target_generation
                  << ", remote_committed_generation=" << initial_remote_generation
                  << ")" << std::endl;
        return true;
    }

    if (!trigger_recovery(sb, metas, target_id)) {
        return false;
    }

    const auto begin = std::chrono::steady_clock::now();
    while (true) {
        const uint64_t remote_generation =
            target.remote_committed_generation.load(std::memory_order_acquire);
        if (remote_generation >= target_generation) {
            std::cout << "[Recover][drain] Completed for " << target.filename
                      << " (target_generation=" << target_generation
                      << ", remote_committed_generation=" << remote_generation
                      << ", wait_ms="
                      << std::chrono::duration_cast<std::chrono::milliseconds>(
                             std::chrono::steady_clock::now() - begin)
                             .count()
                      << ")" << std::endl;
            return true;
        }

        const auto elapsed =
            std::chrono::duration_cast<std::chrono::milliseconds>(
                std::chrono::steady_clock::now() - begin)
                .count();
        if (elapsed >= static_cast<long long>(timeout_ms)) {
            std::cerr << "[Recover][drain] Timed out waiting for background object-store completion"
                      << " file=" << target.filename
                      << " target_generation=" << target_generation
                      << " remote_committed_generation=" << remote_generation
                      << " timeout_ms=" << timeout_ms
                      << std::endl;
            return false;
        }

        std::this_thread::sleep_for(std::chrono::milliseconds(10));
    }
}

bool print_foreground_completion_fence(FileMeta* metas,
                                       uint32_t max_files,
                                       uint32_t target_id) {
    if (!metas || target_id >= max_files || !metas[target_id].is_valid) {
        std::cerr << "Error: Invalid or empty File ID " << target_id << std::endl;
        return false;
    }

    FileMeta& target = metas[target_id];
    const uint64_t target_generation =
        target.local_visible_generation.load(std::memory_order_acquire);
    const uint64_t remote_committed_generation =
        target.remote_committed_generation.load(std::memory_order_acquire);

    std::cout << "[Recover][fence] file=" << target.filename
              << " target_generation=" << target_generation
              << " remote_committed_generation=" << remote_committed_generation
              << std::endl;
    return true;
}

bool wait_background_object_store_completion_to_generation(SuperBlock* sb,
                                                           FileMeta* metas,
                                                           uint32_t target_id,
                                                           uint64_t target_generation,
                                                           uint64_t timeout_ms) {
    if (target_id >= sb->max_files || !metas[target_id].is_valid) {
        std::cerr << "Error: Invalid or empty File ID " << target_id << std::endl;
        return false;
    }

    FileMeta& target = metas[target_id];
    const uint64_t local_visible_generation =
        target.local_visible_generation.load(std::memory_order_acquire);
    if (target_generation == 0) {
        std::cerr << "[Recover][commit_complete] target generation must be non-zero"
                  << " file=" << target.filename
                  << std::endl;
        return false;
    }
    if (target_generation > local_visible_generation) {
        std::cerr << "[Recover][commit_complete] target generation exceeds current foreground tip"
                  << " file=" << target.filename
                  << " target_generation=" << target_generation
                  << " local_visible_generation=" << local_visible_generation
                  << std::endl;
        return false;
    }

    const uint64_t initial_remote_generation =
        target.remote_committed_generation.load(std::memory_order_acquire);
    if (initial_remote_generation >= target_generation) {
        std::cout << "[Recover][commit_complete] Already complete for " << target.filename
                  << " (target_generation=" << target_generation
                  << ", remote_committed_generation=" << initial_remote_generation
                  << ")" << std::endl;
        return true;
    }

    if (!trigger_recovery(sb, metas, target_id)) {
        return false;
    }

    const auto begin = std::chrono::steady_clock::now();
    while (true) {
        const uint64_t remote_generation =
            target.remote_committed_generation.load(std::memory_order_acquire);
        if (remote_generation >= target_generation) {
            std::cout << "[Recover][commit_complete] Completed for " << target.filename
                      << " (target_generation=" << target_generation
                      << ", remote_committed_generation=" << remote_generation
                      << ", wait_ms="
                      << std::chrono::duration_cast<std::chrono::milliseconds>(
                             std::chrono::steady_clock::now() - begin)
                             .count()
                      << ")" << std::endl;
            return true;
        }

        const auto elapsed =
            std::chrono::duration_cast<std::chrono::milliseconds>(
                std::chrono::steady_clock::now() - begin)
                .count();
        if (elapsed >= static_cast<long long>(timeout_ms)) {
            std::cerr << "[Recover][commit_complete] Timed out waiting for background object-store completion"
                      << " file=" << target.filename
                      << " target_generation=" << target_generation
                      << " remote_committed_generation=" << remote_generation
                      << " timeout_ms=" << timeout_ms
                      << std::endl;
            return false;
        }

        std::this_thread::sleep_for(std::chrono::milliseconds(10));
    }
}

void show_stats(SharedMemoryManager& shm, SuperBlock* sb, FileMeta* metas) {
    const PoolGlobalStats pool_stats = collect_pool_global_stats(shm, sb, metas);
    const std::string state_str = get_state_string(pool_stats.state);
    const SharedMemoryOwnerSnapshot owner = read_shared_memory_owner_snapshot(sb);
    uint64_t live_start_time_ticks = 0;
    const SharedMemoryOwnerStatus owner_status =
        inspect_shared_memory_owner(owner, &live_start_time_ticks);
    const uint64_t now_ns = recover_realtime_now_ns();
    const bool owner_age_known = (owner.heartbeat_ns != 0 && owner.heartbeat_ns <= now_ns);
    const std::string owner_heartbeat_age_ms =
        owner_age_known
            ? std::to_string((now_ns - owner.heartbeat_ns) / 1000000ULL)
            : std::string("NA");
    const bool owner_takeover_eligible =
        owner_age_known &&
        (now_ns - owner.heartbeat_ns) >= kSharedMemoryOwnerTakeoverThresholdNs;

    std::string color_code = "\033[0m";
    if (pool_stats.state == SharedMemoryState::READY) color_code = "\033[1;32m";
    else if (pool_stats.state == SharedMemoryState::SYNCING) color_code = "\033[1;33m";
    else if (pool_stats.state == SharedMemoryState::CORRUPTED) color_code = "\033[1;31m";

    std::cout << "[Stats] System State: " << color_code << state_str << "\033[0m" << std::endl;
    std::cout << "[Stats] Pool Usage: " << pool_stats.used_pages << "/" << pool_stats.total_pages
              << " Pages (Free: " << pool_stats.free_pages << ")" << std::endl;
    std::cout << "[Stats] Ring Buffer: "
              << (pool_stats.ring_has_data ? "Has Data" : "Empty") << std::endl;
    std::cout << "[Stats] Dirty Orphan Files: " << pool_stats.dirty_orphan_files << std::endl;
    std::cout << "[Stats] Owner: pid=" << owner.pid
              << " status=" << shared_memory_owner_status_to_cstr(owner_status)
              << " start_time_ticks=" << owner.start_time_ticks
              << " heartbeat_ns=" << owner.heartbeat_ns
              << std::endl;
    std::cout << "[Stats][PoolGlobal] state=" << state_str
              << " state_code=" << static_cast<uint32_t>(pool_stats.state)
              << " ring_has_data=" << (pool_stats.ring_has_data ? 1 : 0)
              << " total_pages=" << pool_stats.total_pages
              << " used_pages=" << pool_stats.used_pages
              << " free_pages=" << pool_stats.free_pages
              << " dirty_pages=" << pool_stats.dirty_pages
              << " pinned_pages=" << pool_stats.pinned_pages
              << " dirty_orphan_files=" << pool_stats.dirty_orphan_files
              << " backpressure_high_pages=" << pool_stats.backpressure.high_watermark_pages
              << " backpressure_low_pages=" << pool_stats.backpressure.low_watermark_pages
              << " backpressure_gate_state="
              << backpressure_gate_state_to_cstr(pool_stats.backpressure.gate_state)
              << " backpressure_gate_state_code="
              << static_cast<uint32_t>(pool_stats.backpressure.gate_state)
              << std::endl;
    std::cout << "[Stats][Backpressure] high_pages=" << pool_stats.backpressure.high_watermark_pages
              << " low_pages=" << pool_stats.backpressure.low_watermark_pages
              << " gate_state="
              << backpressure_gate_state_to_cstr(pool_stats.backpressure.gate_state)
              << " gate_state_code=" << static_cast<uint32_t>(pool_stats.backpressure.gate_state)
              << " no_op="
              << (pool_stats.backpressure.gate_state == BackpressureGateState::DISABLED ? 1 : 0)
              << std::endl;
    const PressureAuthoritySnapshot pressure_authority = read_pressure_authority_snapshot(sb);
    std::cout << "[Stats][PressureAuthority] owner="
              << pressure_authority_owner_to_cstr(pressure_authority.owner)
              << " phase=" << pressure_authority_phase_to_cstr(pressure_authority.phase)
              << " terminal_outcome="
              << pressure_authority_terminal_outcome_to_cstr(
                     pressure_authority.terminal_outcome)
              << " episode_id=" << pressure_authority.episode_id
              << " lease_deadline_ns=" << pressure_authority.lease_deadline_ns
              << " terminal_errno=" << pressure_authority.terminal_errno
              << " original_failure_errno=" << pressure_authority.original_failure_errno
              << " original_failure_class=" << pressure_authority.original_failure_class
              << " original_failure_signature="
              << pressure_authority.original_failure_signature
              << std::endl;
    std::cout << "[Stats][Owner] pid=" << owner.pid
              << " status=" << shared_memory_owner_status_to_cstr(owner_status)
              << " start_time_ticks=" << owner.start_time_ticks
              << " observed_start_time_ticks=" << live_start_time_ticks
              << " heartbeat_ns=" << owner.heartbeat_ns
              << " heartbeat_age_ms=" << owner_heartbeat_age_ms
              << " takeover_threshold_ms="
              << (kSharedMemoryOwnerTakeoverThresholdNs / 1000000ULL)
              << " takeover_eligible=" << (owner_takeover_eligible ? 1 : 0)
              << " session_id=" << sb->session_id.load(std::memory_order_acquire)
              << std::endl;
}

void show_stats_json(SharedMemoryManager& shm, SuperBlock* sb, FileMeta* metas) {
    const PoolGlobalStats pool_stats = collect_pool_global_stats(shm, sb, metas);
    const std::string state_str = get_state_string(pool_stats.state);
    const SharedMemoryOwnerSnapshot owner = read_shared_memory_owner_snapshot(sb);
    uint64_t live_start_time_ticks = 0;
    const SharedMemoryOwnerStatus owner_status =
        inspect_shared_memory_owner(owner, &live_start_time_ticks);
    const uint64_t now_ns = recover_realtime_now_ns();
    const bool owner_age_known = (owner.heartbeat_ns != 0 && owner.heartbeat_ns <= now_ns);
    const uint64_t owner_heartbeat_age_ms =
        owner_age_known ? ((now_ns - owner.heartbeat_ns) / 1000000ULL) : 0;
    const bool owner_takeover_eligible =
        owner_age_known &&
        (now_ns - owner.heartbeat_ns) >= kSharedMemoryOwnerTakeoverThresholdNs;
    const PressureAuthoritySnapshot pressure_authority = read_pressure_authority_snapshot(sb);

    std::vector<FileRuntimeStats> tracked_files;
    tracked_files.reserve(sb->max_files);
    for (uint32_t slot = 0; slot < sb->max_files; ++slot) {
        if (!should_track_file_for_stats(metas[slot])) {
            continue;
        }
        tracked_files.push_back(collect_file_runtime_stats(shm, sb, &metas[slot], slot));
    }

    std::cout << "{\n"
              << "  \"schema_version\": 1,\n"
              << "  \"system_state\": {\n"
              << "    \"name\": \"" << escape_json_string(state_str) << "\",\n"
              << "    \"code\": " << static_cast<uint32_t>(pool_stats.state) << "\n"
              << "  },\n"
              << "  \"pool\": {\n"
              << "    \"ring_has_data\": " << (pool_stats.ring_has_data ? "true" : "false") << ",\n"
              << "    \"total_pages\": " << pool_stats.total_pages << ",\n"
              << "    \"used_pages\": " << pool_stats.used_pages << ",\n"
              << "    \"free_pages\": " << pool_stats.free_pages << ",\n"
              << "    \"dirty_pages\": " << pool_stats.dirty_pages << ",\n"
              << "    \"pinned_pages\": " << pool_stats.pinned_pages << ",\n"
              << "    \"dirty_orphan_files\": " << pool_stats.dirty_orphan_files << "\n"
              << "  },\n"
              << "  \"backpressure\": {\n"
              << "    \"high_pages\": " << pool_stats.backpressure.high_watermark_pages << ",\n"
              << "    \"low_pages\": " << pool_stats.backpressure.low_watermark_pages << ",\n"
              << "    \"gate_state\": \""
              << escape_json_string(
                     backpressure_gate_state_to_cstr(pool_stats.backpressure.gate_state))
              << "\",\n"
              << "    \"gate_state_code\": "
              << static_cast<uint32_t>(pool_stats.backpressure.gate_state) << ",\n"
              << "    \"disabled\": "
              << (pool_stats.backpressure.gate_state == BackpressureGateState::DISABLED
                      ? "true"
                      : "false")
              << "\n"
              << "  },\n"
              << "  \"pressure_authority\": {\n"
              << "    \"transition_seq\": " << pressure_authority.transition_seq << ",\n"
              << "    \"owner\": \""
              << escape_json_string(
                     pressure_authority_owner_to_cstr(pressure_authority.owner))
              << "\",\n"
              << "    \"phase\": \""
              << escape_json_string(
                     pressure_authority_phase_to_cstr(pressure_authority.phase))
              << "\",\n"
              << "    \"terminal_outcome\": \""
              << escape_json_string(pressure_authority_terminal_outcome_to_cstr(
                     pressure_authority.terminal_outcome))
              << "\",\n"
              << "    \"episode_id\": " << pressure_authority.episode_id << ",\n"
              << "    \"lease_deadline_ns\": " << pressure_authority.lease_deadline_ns << ",\n"
              << "    \"terminal_errno\": " << pressure_authority.terminal_errno << ",\n"
              << "    \"original_failure_errno\": " << pressure_authority.original_failure_errno
              << ",\n"
              << "    \"original_failure_class\": "
              << pressure_authority.original_failure_class << ",\n"
              << "    \"original_failure_signature\": "
              << pressure_authority.original_failure_signature << "\n"
              << "  },\n"
              << "  \"owner\": {\n"
              << "    \"pid\": " << owner.pid << ",\n"
              << "    \"status\": \""
              << escape_json_string(shared_memory_owner_status_to_cstr(owner_status))
              << "\",\n"
              << "    \"status_code\": " << static_cast<uint32_t>(owner_status) << ",\n"
              << "    \"start_time_ticks\": " << owner.start_time_ticks << ",\n"
              << "    \"observed_start_time_ticks\": " << live_start_time_ticks << ",\n"
              << "    \"heartbeat_ns\": " << owner.heartbeat_ns << ",\n"
              << "    \"heartbeat_age_ms\": "
              << (owner_age_known ? std::to_string(owner_heartbeat_age_ms) : std::string("null"))
              << ",\n"
              << "    \"takeover_threshold_ms\": "
              << (kSharedMemoryOwnerTakeoverThresholdNs / 1000000ULL) << ",\n"
              << "    \"takeover_eligible\": "
              << (owner_takeover_eligible ? "true" : "false") << "\n"
              << "  },\n"
              << "  \"session_id\": " << sb->session_id.load(std::memory_order_acquire) << ",\n"
              << "  \"tracked_file_count\": " << tracked_files.size() << ",\n"
              << "  \"tracked_files\": [\n";

    for (size_t idx = 0; idx < tracked_files.size(); ++idx) {
        const FileRuntimeStats& file = tracked_files[idx];
        std::cout << "    {\n"
                  << "      \"slot_id\": " << file.slot_id << ",\n"
                  << "      \"meta_offset\": " << file.meta_offset << ",\n"
                  << "      \"filename\": \"" << escape_json_string(file.filename) << "\",\n"
                  << "      \"is_valid\": " << (file.is_valid ? "true" : "false") << ",\n"
                  << "      \"file_size\": " << file.file_size << ",\n"
                  << "      \"first_page_offset\": " << file.first_page_offset << ",\n"
                  << "      \"last_page_offset\": " << file.last_page_offset << ",\n"
                  << "      \"sync_request_seq\": " << file.sync_request_seq << ",\n"
                  << "      \"sync_ack_seq\": " << file.sync_ack_seq << ",\n"
                  << "      \"sync_ack_errno\": " << file.sync_ack_errno << ",\n"
                  << "      \"local_visible_generation\": " << file.local_visible_generation
                  << ",\n"
                  << "      \"remote_committed_generation\": "
                  << file.remote_committed_generation << ",\n"
                  << "      \"remote_closeout_reserved_generation\": "
                  << file.remote_closeout_reserved_generation << ",\n"
                  << "      \"file_crc32\": " << file.file_crc32 << ",\n"
                  << "      \"file_crc32_file_size\": " << file.file_crc32_file_size << ",\n"
                  << "      \"file_crc32_state\": " << file.file_crc32_state << ",\n"
                  << "      \"resident_pages\": " << file.resident_pages << ",\n"
                  << "      \"dirty_pages\": " << file.dirty_pages << ",\n"
                  << "      \"pinned_pages\": " << file.pinned_pages << ",\n"
                  << "      \"max_write_epoch\": " << file.max_write_epoch << ",\n"
                  << "      \"max_committed_epoch\": " << file.max_committed_epoch << ",\n"
                  << "      \"dirty_orphan\": " << (file.dirty_orphan ? "true" : "false")
                  << ",\n"
                  << "      \"page_chain_valid\": "
                  << (file.page_chain_valid ? "true" : "false") << "\n"
                  << "    }" << (idx + 1 < tracked_files.size() ? "," : "") << "\n";
    }

    std::cout << "  ]\n"
              << "}" << std::endl;
}

bool recover_orphans_owner_gate(const SuperBlock* sb) {
    if (!sb) {
        errno = EIO;
        return false;
    }

    const SharedMemoryOwnerSnapshot owner = read_shared_memory_owner_snapshot(sb);
    uint64_t live_start_time_ticks = 0;
    const SharedMemoryOwnerStatus owner_status =
        inspect_shared_memory_owner(owner, &live_start_time_ticks);

    if (owner_status != SharedMemoryOwnerStatus::Alive &&
        owner_status != SharedMemoryOwnerStatus::Unknown) {
        return true;
    }

    errno = (owner_status == SharedMemoryOwnerStatus::Alive) ? EBUSY : EAGAIN;
    std::cerr << "[Recover][Owner] Refusing recover-orphans: owner gate blocked"
              << " owner_status=" << shared_memory_owner_status_to_cstr(owner_status)
              << " owner_pid=" << owner.pid
              << " owner_start_time_ticks=" << owner.start_time_ticks
              << " owner_heartbeat_ns=" << owner.heartbeat_ns
              << " observed_start_time_ticks=" << live_start_time_ticks
              << std::endl;
    return false;
}

struct RecoverManifestRuntime {
    explicit RecoverManifestRuntime(const std::string& shm_name)
        : journal_path(tachyon::worker::manifest_journal::default_manifest_journal_path(shm_name)),
          catalog(journal_path) {
        registry.journal_path = journal_path;
        registry.catalog = &catalog;
        previous_catalog = g_immutable_extent_catalog.exchange(&catalog, std::memory_order_acq_rel);
        previous_registry =
            g_manifest_publication_registry.exchange(&registry, std::memory_order_acq_rel);
    }

    ~RecoverManifestRuntime() {
        g_manifest_publication_registry.store(previous_registry, std::memory_order_release);
        g_immutable_extent_catalog.store(previous_catalog, std::memory_order_release);
    }

    std::filesystem::path journal_path;
    tachyon::worker::ImmutableExtentCatalog catalog;
    ManifestPublicationRegistry registry{};
    tachyon::worker::ImmutableExtentCatalog* previous_catalog{nullptr};
    ManifestPublicationRegistry* previous_registry{nullptr};
};

bool initialize_recover_manifest_runtime(RecoverManifestRuntime& runtime,
                                         SharedMemoryManager& shm,
                                         const SuperBlock* sb,
                                         std::string* error) {
    tachyon::worker::manifest_journal::ManifestJournalRecoveryState recovery_state;
    const auto load_result = tachyon::worker::manifest_journal::load_manifest_recovery_state(
        runtime.journal_path,
        &recovery_state);
    if (load_result.status != tachyon::worker::manifest_journal::ManifestJournalLoadStatus::OK) {
        if (error) {
            *error = "manifest journal load failed path=" + runtime.journal_path.string() +
                     " status=" + std::to_string(static_cast<uint32_t>(load_result.status)) +
                     " detail=" + load_result.message;
        }
        return false;
    }

    if (!tachyon::worker::manifest_journal::validate_manifest_recovery_wal_references(
            recovery_state,
            TachyonConfig::Get().local_wal_path,
            [&shm, sb](uint32_t meta_offset, uint32_t* out_file_id, std::string* resolver_error) {
                if (!out_file_id) {
                    if (resolver_error) {
                        *resolver_error = "file id output is null";
                    }
                    return false;
                }
                if (!sb || !is_valid_meta_offset(sb, meta_offset)) {
                    if (resolver_error) {
                        *resolver_error = "manifest meta offset is invalid";
                    }
                    return false;
                }
                FileMeta* meta = reinterpret_cast<FileMeta*>(shm.get_ptr(meta_offset));
                if (!meta || !meta->is_valid) {
                    if (resolver_error) {
                        *resolver_error = "manifest meta offset does not resolve to a valid file";
                    }
                    return false;
                }
                *out_file_id = meta->id;
                if (resolver_error) {
                    resolver_error->clear();
                }
                return true;
            },
            error)) {
        return false;
    }

    runtime.registry.bootstrap_recovery_states_by_meta_offset =
        std::move(recovery_state.visible_heads_by_meta_offset);
    if (error) {
        error->clear();
    }
    return true;
}

bool replay_committed_local_wal_for_recover(SharedMemoryManager& shm,
                                            const SuperBlock* sb,
                                            FileMeta* metas,
                                            PageAllocator* allocator,
                                            std::string* error) {
    if (error) {
        error->clear();
    }
    if (!sb || !metas || !allocator) {
        if (error) {
            *error = "invalid arguments for recover local wal replay";
        }
        return false;
    }

    tachyon::core::local_wal::ApplyResult apply_result{};
    if (!tachyon::core::local_wal::load_and_replay_to_shared_memory(
            TachyonConfig::Get().local_wal_path,
            shm,
            sb,
            metas,
            *allocator,
            &apply_result,
            error)) {
        return false;
    }
    if (apply_result.transaction_count == 0) {
        return true;
    }

    std::cout << "[Recover] Replayed committed local WAL transactions"
              << " path=" << TachyonConfig::Get().local_wal_path
              << " tx_count=" << apply_result.transaction_count
              << " ignored_torn_tail=" << (apply_result.ignored_torn_tail ? 1 : 0)
              << std::endl;
    return true;
}

struct RecoverDirtyPageCommitInfo {
    uint32_t page_offset{TachyonConfig::NULL_OFFSET};
    uint32_t write_epoch{0};
};

struct RecoverResidentPageSpan {
    uint32_t page_offset{TachyonConfig::NULL_OFFSET};
    uint64_t file_offset{0};
    uint32_t page_dirty_start{0};
    uint32_t data_len{0};
    uint32_t write_epoch{0};
    const char* data{nullptr};
};

bool collect_recover_non_local_durable_spans(SharedMemoryManager& shm,
                                             const SuperBlock* sb,
                                             FileMeta* meta,
                                             std::vector<RecoverResidentPageSpan>* out_spans,
                                             std::string* error) {
    if (!sb || !meta || !out_spans) {
        if (error) {
            *error = "invalid arguments for recover local durable span collection";
        }
        return false;
    }

    out_spans->clear();
    if (meta->first_page_offset == TachyonConfig::NULL_OFFSET || meta->file_size == 0) {
        return true;
    }

    const uint64_t page_size = static_cast<uint64_t>(sb->page_size);
    uint32_t current = meta->first_page_offset;
    size_t hop_count = 0;
    while (current != TachyonConfig::NULL_OFFSET) {
        if (++hop_count > static_cast<size_t>(sb->total_pages) + 1) {
            if (error) {
                *error = "page chain loop detected while collecting recover local durable spans";
            }
            return false;
        }
        if (!is_valid_page_offset(sb, current)) {
            if (error) {
                *error = "invalid page offset while collecting recover local durable spans";
            }
            return false;
        }

        Page* page = reinterpret_cast<Page*>(shm.get_ptr(current));
        current = page->next_offset;

        if (page->state.load(std::memory_order_acquire) != PageState::READY) {
            continue;
        }
        if (!recover_page_has_non_local_durable_writes(page)) {
            continue;
        }
        if (page->file_offset >= meta->file_size) {
            continue;
        }

        const uint32_t data_len = page->data_len;
        const uint64_t visible_end =
            std::min<uint64_t>(meta->file_size, page->file_offset + page_size);
        if (visible_end <= page->file_offset) {
            continue;
        }

        std::vector<std::pair<uint32_t, uint32_t>> dirty_ranges;
        const uint32_t chunk_count = tachyon_local_durable_dirty_chunk_count(page_size);
        uint64_t dirty_chunk_words[TACHYON_LOCAL_DURABLE_DIRTY_CHUNK_WORDS]{};
        bool has_dirty_chunks = false;
        for (uint32_t word = 0; word < TACHYON_LOCAL_DURABLE_DIRTY_CHUNK_WORDS; ++word) {
            dirty_chunk_words[word] =
                page->local_durable_dirty_chunks[word].load(std::memory_order_acquire);
            has_dirty_chunks = has_dirty_chunks || dirty_chunk_words[word] != 0;
        }
        if (has_dirty_chunks && chunk_count != 0) {
            uint32_t chunk = 0;
            while (chunk < chunk_count) {
                const uint32_t word = chunk / 64;
                const uint32_t bit = chunk % 64;
                if ((dirty_chunk_words[word] & (1ULL << bit)) == 0) {
                    ++chunk;
                    continue;
                }
                const uint32_t range_start =
                    chunk * TACHYON_LOCAL_DURABLE_DIRTY_CHUNK_BYTES;
                uint32_t end_chunk = chunk + 1;
                while (end_chunk < chunk_count) {
                    const uint32_t end_word = end_chunk / 64;
                    const uint32_t end_bit = end_chunk % 64;
                    if ((dirty_chunk_words[end_word] & (1ULL << end_bit)) == 0) {
                        break;
                    }
                    ++end_chunk;
                }
                const uint32_t range_end = std::min<uint32_t>(
                    data_len,
                    end_chunk * TACHYON_LOCAL_DURABLE_DIRTY_CHUNK_BYTES);
                if (range_start < range_end) {
                    dirty_ranges.emplace_back(range_start, range_end);
                }
                chunk = end_chunk;
            }
        } else {
            uint32_t dirty_start = page->local_durable_dirty_start.load(std::memory_order_acquire);
            uint32_t dirty_end = page->local_durable_dirty_end.load(std::memory_order_acquire);
            if (dirty_start >= dirty_end) {
                dirty_start = 0;
                dirty_end = data_len;
            }
            dirty_end = std::min<uint32_t>(dirty_end, data_len);
            if (dirty_start < dirty_end) {
                dirty_ranges.emplace_back(dirty_start, dirty_end);
            }
        }
        if (dirty_ranges.empty()) {
            continue;
        }

        const char* page_data = static_cast<const char*>(shm.get_ptr(page->data_offset));
        for (const auto& dirty_range : dirty_ranges) {
            const uint32_t dirty_start = dirty_range.first;
            const uint32_t dirty_end = dirty_range.second;
            const uint64_t dirty_file_offset = page->file_offset + dirty_start;
            if (dirty_file_offset >= visible_end) {
                continue;
            }
            const uint64_t visible_len64 =
                std::min<uint64_t>(dirty_end - dirty_start, visible_end - dirty_file_offset);
            if (visible_len64 == 0 || visible_len64 > static_cast<uint64_t>(UINT32_MAX)) {
                continue;
            }

            out_spans->push_back(RecoverResidentPageSpan{
                .page_offset = static_cast<uint32_t>(shm.get_offset(page)),
                .file_offset = dirty_file_offset,
                .page_dirty_start = dirty_start,
                .data_len = static_cast<uint32_t>(visible_len64),
                .write_epoch = page->write_epoch.load(std::memory_order_acquire),
                .data = page_data,
            });
        }
    }

    std::sort(
        out_spans->begin(),
        out_spans->end(),
        [](const RecoverResidentPageSpan& lhs, const RecoverResidentPageSpan& rhs) {
            return lhs.file_offset < rhs.file_offset;
        });
    return true;
}

bool collect_recover_local_durable_resident_spans(SharedMemoryManager& shm,
                                                  const SuperBlock* sb,
                                                  FileMeta* meta,
                                                  std::vector<RecoverResidentPageSpan>* out_spans,
                                                  std::string* error) {
    if (!sb || !meta || !out_spans) {
        if (error) {
            *error = "invalid arguments for recover local durable resident collection";
        }
        return false;
    }

    out_spans->clear();
    if (meta->first_page_offset == TachyonConfig::NULL_OFFSET || meta->file_size == 0) {
        return true;
    }

    const uint64_t page_size = static_cast<uint64_t>(sb->page_size);
    uint32_t current = meta->first_page_offset;
    size_t hop_count = 0;
    while (current != TachyonConfig::NULL_OFFSET) {
        if (++hop_count > static_cast<size_t>(sb->total_pages) + 1) {
            if (error) {
                *error = "page chain loop detected while collecting recover resident manifest spans";
            }
            return false;
        }
        if (!is_valid_page_offset(sb, current)) {
            if (error) {
                *error = "invalid page offset while collecting recover resident manifest spans";
            }
            return false;
        }

        Page* page = reinterpret_cast<Page*>(shm.get_ptr(current));
        current = page->next_offset;

        if (page->state.load(std::memory_order_acquire) != PageState::READY ||
            recover_page_has_non_local_durable_writes(page) ||
            page->file_offset >= meta->file_size) {
            continue;
        }

        const uint64_t visible_end =
            std::min<uint64_t>(meta->file_size, page->file_offset + page_size);
        if (visible_end <= page->file_offset) {
            continue;
        }
        const uint64_t visible_len64 = visible_end - page->file_offset;
        if (visible_len64 == 0 ||
            visible_len64 > static_cast<uint64_t>(UINT32_MAX) ||
            visible_len64 > page->data_len) {
            continue;
        }

        out_spans->push_back(RecoverResidentPageSpan{
            .page_offset = static_cast<uint32_t>(shm.get_offset(page)),
            .file_offset = page->file_offset,
            .page_dirty_start = 0,
            .data_len = static_cast<uint32_t>(visible_len64),
            .write_epoch = page->write_epoch.load(std::memory_order_acquire),
            .data = static_cast<const char*>(shm.get_ptr(page->data_offset)),
        });
    }

    std::sort(
        out_spans->begin(),
        out_spans->end(),
        [](const RecoverResidentPageSpan& lhs, const RecoverResidentPageSpan& rhs) {
            return lhs.file_offset < rhs.file_offset;
        });
    return true;
}

bool stage_recover_spans_to_manifest_catalog(
    tachyon::worker::ImmutableExtentCatalog& catalog,
    uint32_t meta_offset,
    const std::vector<RecoverResidentPageSpan>& spans,
    std::string* error) {
    std::vector<tachyon::worker::ImmutableExtentStageRequest> requests;
    requests.reserve(spans.size());
    for (const RecoverResidentPageSpan& span : spans) {
        if (!span.data || span.data_len == 0) {
            continue;
        }
        requests.push_back(tachyon::worker::ImmutableExtentStageRequest{
            .logical_offset = span.file_offset,
            .storage_offset = span.file_offset,
            .bytes = span.data + span.page_dirty_start,
            .length = span.data_len,
            .write_epoch = span.write_epoch,
        });
    }
    if (requests.empty()) {
        if (error) {
            error->clear();
        }
        return true;
    }

    std::vector<uint64_t> extent_ids;
    return catalog.stage_extents(meta_offset, requests, &extent_ids, error);
}

bool publish_recover_local_durable_resident_manifest(SharedMemoryManager& shm,
                                                     const SuperBlock* sb,
                                                     uint32_t meta_offset,
                                                     FileMeta* meta,
                                                     const char* reason_tag,
                                                     std::string* error) {
    auto* extent_catalog = g_immutable_extent_catalog.load(std::memory_order_acquire);
    if (!extent_catalog) {
        if (error) {
            *error = "immutable extent catalog unavailable for recover resident publish";
        }
        return false;
    }

    std::vector<RecoverResidentPageSpan> spans;
    if (!collect_recover_local_durable_resident_spans(shm, sb, meta, &spans, error)) {
        return false;
    }
    if (spans.empty()) {
        if (error) {
            error->clear();
        }
        return true;
    }

    if (!stage_recover_spans_to_manifest_catalog(
            *extent_catalog,
            meta_offset,
            spans,
            error)) {
        return false;
    }

    std::string publish_error;
    if (!maybe_publish_manifest_generation(
            meta_offset,
            meta,
            reason_tag,
            &publish_error)) {
        if (error) {
            *error = publish_error;
        }
        return false;
    }
    if (error) {
        error->clear();
    }
    return true;
}

void mark_recover_pages_locally_durable(SharedMemoryManager& shm,
                                        const SuperBlock* sb,
                                        const std::vector<RecoverDirtyPageCommitInfo>& dirty_pages) {
    for (const RecoverDirtyPageCommitInfo& info : dirty_pages) {
        if (!is_valid_page_offset(sb, info.page_offset)) {
            std::cerr << "[Recover] CRITICAL: Invalid page offset while marking recover local durable pages: "
                      << info.page_offset << std::endl;
            std::abort();
        }

        Page* page = reinterpret_cast<Page*>(shm.get_ptr(info.page_offset));
        uint32_t observed = page->write_epoch.load(std::memory_order_acquire);
        if (observed != info.write_epoch) {
            continue;
        }

        uint32_t local_durable = page->local_durable_epoch.load(std::memory_order_acquire);
        while (local_durable < info.write_epoch) {
            if (page->local_durable_epoch.compare_exchange_weak(
                    local_durable,
                    info.write_epoch,
                    std::memory_order_acq_rel,
                    std::memory_order_acquire)) {
                page->local_durable_dirty_start.store(0, std::memory_order_release);
                page->local_durable_dirty_end.store(0, std::memory_order_release);
                tachyon_clear_local_durable_dirty_chunks(page, std::memory_order_release);
                break;
            }
        }
    }
}

bool stage_orphan_file_to_local_durable(SharedMemoryManager& shm,
                                        const SuperBlock* sb,
                                        uint32_t meta_offset,
                                        FileMeta* meta,
                                        std::string* error) {
    auto* extent_catalog = g_immutable_extent_catalog.load(std::memory_order_acquire);
    if (!extent_catalog) {
        if (error) {
            *error = "immutable extent catalog unavailable for recover-orphans";
        }
        return false;
    }

    std::vector<RecoverResidentPageSpan> spans;
    if (!collect_recover_non_local_durable_spans(shm, sb, meta, &spans, error)) {
        return false;
    }
    if (spans.empty()) {
        if (error) {
            error->clear();
        }
        return true;
    }

    std::vector<RecoverDirtyPageCommitInfo> dirty_pages;
    dirty_pages.reserve(spans.size());
    if (!stage_recover_spans_to_manifest_catalog(
            *extent_catalog,
            meta_offset,
            spans,
            error)) {
        return false;
    }
    for (const RecoverResidentPageSpan& span : spans) {
        dirty_pages.push_back(RecoverDirtyPageCommitInfo{
            .page_offset = span.page_offset,
            .write_epoch = span.write_epoch,
        });
    }

    std::string publish_error;
    if (!maybe_publish_manifest_generation(
            meta_offset,
            meta,
            "RECOVER_ORPHANS_LOCAL_DURABLE",
            &publish_error)) {
        if (error) {
            *error = publish_error;
        }
        return false;
    }

    mark_recover_pages_locally_durable(shm, sb, dirty_pages);
    if (error) {
        error->clear();
    }
    return true;
}

bool verify_file_crc32_before_upload(SharedMemoryManager& shm,
                                     const SuperBlock* sb,
                                     FileMeta* meta,
                                     const char* stage_tag) {
    if (!sb || !meta) {
        errno = EIO;
        return false;
    }

    uint32_t computed_crc32 = 0;
    std::string crc_err;
    if (!compute_file_crc32_snapshot(shm, sb, meta, &computed_crc32, &crc_err)) {
        errno = EIO;
        std::cerr << "[Recover][" << stage_tag << "][CRC32] Failed to compute CRC32 for "
                  << meta->filename << ": " << crc_err << std::endl;
        return false;
    }

    uint32_t expected_crc32 = 0;
    uint64_t expected_size = 0;
    if (!load_file_crc32_metadata(meta, &expected_crc32, &expected_size)) {
        publish_file_crc32_metadata(meta, computed_crc32, meta->file_size);
        std::cout << "[Recover][" << stage_tag << "][CRC32] Seeded CRC32 metadata for "
                  << meta->filename
                  << " (crc32=" << computed_crc32
                  << ", expected_size=" << meta->file_size
                  << ", actual_size=" << meta->file_size
                  << ", size_match=1)" << std::endl;
        return true;
    }

    const bool size_match = (expected_size == meta->file_size);
    if (!size_match || expected_crc32 != computed_crc32) {
        errno = EILSEQ;
        std::cerr << "[Recover][" << stage_tag << "][CRC32] MISMATCH for "
                  << meta->filename
                  << " (expected_crc32=" << expected_crc32
                  << ", expected_size=" << expected_size
                  << ", actual_crc32=" << computed_crc32
                  << ", actual_size=" << meta->file_size
                  << ", size_match=" << (size_match ? 1 : 0)
                  << ")" << std::endl;
        return false;
    }

    std::cout << "[Recover][" << stage_tag << "][CRC32] verified for "
              << meta->filename
              << " (crc32=" << computed_crc32
              << ", expected_size=" << expected_size
              << ", actual_size=" << meta->file_size
              << ", size_match=1)" << std::endl;
    return true;
}

bool recover_orphan_file_to_local_durable(SharedMemoryManager& shm,
                                          const SuperBlock* sb,
                                          PageAllocator* allocator,
                                          PerFileRWLockTable* lock_table,
                                          uint32_t meta_offset,
                                          FileMeta* meta) {
    if (!allocator || !lock_table || !meta) {
        errno = EIO;
        return false;
    }

    const std::string filename = meta->filename;
    PerFileWriteGuard precheck_guard;
    if (!acquire_per_file_write_guard_with_obs(
            lock_table,
            sb,
            meta_offset,
            "RECOVER_ORPHAN_PRECHECK",
            filename,
            "recover_orphans_precheck",
            0,
            0,
            &precheck_guard)) {
        std::cerr << "[Recover] Failed to acquire per-file lock for precheck: "
                  << std::strerror(errno)
                  << " (meta_offset=" << meta_offset << ")" << std::endl;
        return false;
    }

    if (!meta->is_valid || meta->file_size == 0 ||
        meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
        return true;
    }
    const bool file_needs_local_durable = file_has_non_local_durable_pages(shm, sb, meta);
    if (!file_needs_local_durable) {
        std::string publish_error;
        if (!publish_recover_local_durable_resident_manifest(
                shm,
                sb,
                meta_offset,
                meta,
                "RECOVER_ORPHANS_LOCAL_DURABLE_RESIDENT",
                &publish_error)) {
            errno = EIO;
            std::cerr << "[Recover] Failed to publish resident local-durable manifest: "
                      << filename << " detail=" << publish_error << std::endl;
            return false;
        }
        return true;
    }
    if (!verify_file_crc32_before_upload(shm, sb, meta, "RECOVER_ORPHAN_PRECHECK")) {
        return false;
    }
    precheck_guard.release();

    PerFileWriteGuard commit_guard;
    int commit_lock_errno = 0;
    bool commit_lock_acquired = false;
    const RecoverCommitRetryConfig& retry_cfg = recover_commit_retry_config();
    for (int retry_idx = 0; retry_idx <= retry_cfg.retry_max; ++retry_idx) {
        if (acquire_per_file_write_guard_with_obs(
                lock_table,
                sb,
                meta_offset,
                "RECOVER_ORPHAN_COMMIT",
                filename,
                "recover_orphans_commit",
                retry_idx,
                retry_cfg.retry_max,
                &commit_guard)) {
            commit_lock_acquired = true;
            break;
        }

        commit_lock_errno = errno;
        if (commit_lock_errno != ETIMEDOUT || retry_idx == retry_cfg.retry_max) {
            break;
        }

        const uint64_t backoff_ms =
            retry_cfg.backoff_base_ms * static_cast<uint64_t>(retry_idx + 1);
        emit_recover_commit_retry_obs(
            sb,
            filename,
            meta_offset,
            retry_idx,
            retry_cfg.retry_max,
            backoff_ms,
            "retry",
            commit_lock_errno);
        std::this_thread::sleep_for(std::chrono::milliseconds(backoff_ms));
    }

    if (!commit_lock_acquired) {
        if (commit_lock_errno != 0) {
            errno = commit_lock_errno;
        }
        std::cerr << "[Recover] Failed to acquire per-file lock for commit: "
                  << std::strerror(errno)
                  << " (meta_offset=" << meta_offset << ")" << std::endl;
        return false;
    }

    std::string stage_error;
    if (!stage_orphan_file_to_local_durable(shm, sb, meta_offset, meta, &stage_error)) {
        errno = EIO;
        std::cerr << "[Recover] Failed to stage orphan file into local durable storage: "
                  << filename << " detail=" << stage_error << std::endl;
        return false;
    }
    if (file_has_non_local_durable_pages(shm, sb, meta)) {
        errno = EIO;
        std::cerr << "[Recover] Local durable stage completed but file still has non-local-durable pages: "
                  << filename << std::endl;
        return false;
    }
    std::string publish_error;
    if (!publish_recover_local_durable_resident_manifest(
            shm,
            sb,
            meta_offset,
            meta,
            "RECOVER_ORPHANS_LOCAL_DURABLE_RESIDENT",
            &publish_error)) {
        errno = EIO;
        std::cerr << "[Recover] Failed to publish resident local-durable manifest: "
                  << filename << " detail=" << publish_error << std::endl;
        return false;
    }

    (void)try_reclaim_clean_file_cache(shm, sb, allocator, meta);
    std::cout << "[Recover] Recovered orphan file into local durable storage: " << filename
              << " (" << meta->file_size << " bytes)"
              << " local_visible_generation="
              << meta->local_visible_generation.load(std::memory_order_acquire)
              << " remote_committed_generation="
              << meta->remote_committed_generation.load(std::memory_order_acquire)
              << std::endl;
    return true;
}

bool recover_orphans(SharedMemoryManager& shm,
                     SuperBlock* sb,
                     FileMeta* metas,
                     const std::string& shm_name) {
    if (!recover_orphans_owner_gate(sb)) {
        return false;
    }

    bool all_ok = true;
    uint32_t recovered = 0;
    uint32_t failed = 0;
    PageAllocator allocator(shm.get_base());
    PerFileRWLockTable lock_table(shm.get_base());
    std::string wal_error;
    if (!replay_committed_local_wal_for_recover(shm, sb, metas, &allocator, &wal_error)) {
        errno = EIO;
        std::cerr << "[Recover] Failed to replay committed local WAL before recover-orphans: "
                  << wal_error << std::endl;
        return false;
    }
    RecoverManifestRuntime manifest_runtime(shm_name);
    std::string manifest_error;
    if (!initialize_recover_manifest_runtime(manifest_runtime, shm, sb, &manifest_error)) {
        errno = EIO;
        std::cerr << "[Recover] Failed to initialize local durable runtime for recover-orphans: "
                  << manifest_error << std::endl;
        return false;
    }

    for (uint32_t i = 0; i < sb->max_files; ++i) {
        FileMeta* meta = &metas[i];
        if (!meta->is_valid || meta->file_size == 0 ||
            meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
            continue;
        }

        const uint64_t raw_meta_offset =
            static_cast<uint64_t>(sb->meta_area_offset) + static_cast<uint64_t>(i) * sizeof(FileMeta);
        if (raw_meta_offset > static_cast<uint64_t>(std::numeric_limits<uint32_t>::max())) {
            errno = EOVERFLOW;
            std::cerr << "[Recover] Invalid meta offset overflow for slot " << i << std::endl;
            ++failed;
            all_ok = false;
            continue;
        }
        const uint32_t meta_offset = static_cast<uint32_t>(raw_meta_offset);
        if (!is_valid_meta_offset(sb, meta_offset)) {
            errno = EINVAL;
            std::cerr << "[Recover] Invalid meta offset for slot " << i
                      << ": " << meta_offset << std::endl;
            ++failed;
            all_ok = false;
            continue;
        }

        if (recover_orphan_file_to_local_durable(
                shm,
                sb,
                &allocator,
                &lock_table,
                meta_offset,
                meta)) {
            ++recovered;
        } else {
            ++failed;
            all_ok = false;
        }
    }

    std::cout << "[Recover] recover-orphans summary: recovered=" << recovered
              << ", failed=" << failed << std::endl;
    return all_ok;
}

int main(int argc, char** argv) {
    if (argc < 2) {
        print_help(argv[0]);
        return 1;
    }

    const std::string cmd = argv[1];
    if (cmd != "list" && cmd != "recover" && cmd != "drain" &&
        cmd != "fence" && cmd != "commit_complete" &&
        cmd != "recover-orphans" && cmd != "stats") {
        print_help(argv[0]);
        return 1;
    }

    bool stats_json = false;
    if (cmd == "stats") {
        if (argc >= 3) {
            if (argc == 3 && std::string(argv[2]) == "--json") {
                stats_json = true;
            } else {
                print_help(argv[0]);
                return 1;
            }
        }
    }

    try {
        const auto& config = TachyonConfig::Get();
        if (cmd == "stats" && stats_json) {
            print_recover_runtime_settings(std::cerr);
        } else {
            print_recover_runtime_settings(std::cout);
        }

        SharedMemoryManager::OpenOptions shm_options;
        if (cmd == "stats" || cmd == "recover-orphans") {
            shm_options.create_if_missing = false;
            shm_options.resize_if_needed = false;
            if (cmd == "stats") {
                shm_options.writable = false;
                shm_options.quiet_logs = stats_json;
            }
        }

        std::unique_ptr<SharedMemoryManager> shm_holder;
        try {
            shm_holder = std::make_unique<SharedMemoryManager>(
                config.shm_name,
                config.pool_size,
                shm_options
            );
        } catch (const std::exception& e) {
            if (cmd == "stats") {
                std::cerr << "[Recover][stats] Failed to open existing shared memory read-only: "
                          << e.what()
                          << ". Refusing to create or format shared memory for stats."
                          << std::endl;
                return 1;
            }
            if (cmd == "recover-orphans") {
                std::cerr << "[Recover][recover-orphans] Failed to open existing shared memory: "
                          << e.what()
                          << ". Refusing to create or format shared memory for recover-orphans."
                          << std::endl;
                return 1;
            }
            throw;
        }

        SharedMemoryManager& shm = *shm_holder;
        auto* sb = static_cast<SuperBlock*>(shm.get_base());
        if (shm.is_creator()) {
            if (cmd == "recover-orphans") {
                std::cerr << "[Recover][recover-orphans] Shared memory missing; refusing to create or format shared memory."
                          << std::endl;
                return 1;
            }
            std::cerr << "[Recover] Shared memory missing; formatting fresh layout before command."
                      << std::endl;
            format_shared_memory(shm.get_base());
            sb = static_cast<SuperBlock*>(shm.get_base());
        }
        if (sb->magic != TACHYON_MAGIC) {
            std::cerr << "Error: Invalid Shared Memory Magic! (Is it formatted?)" << std::endl;
            return 1;
        }
        if (sb->version != TACHYON_SHM_ABI_VERSION) {
            std::cerr << "Error: Shared Memory ABI version mismatch! expected="
                      << TACHYON_SHM_ABI_VERSION
                      << " actual=" << sb->version << std::endl;
            return 1;
        }

        FileMeta* metas = reinterpret_cast<FileMeta*>(
            static_cast<char*>(shm.get_base()) + sb->meta_area_offset
        );

        if (cmd == "list") {
            list_files(shm, sb, metas);
            return 0;
        }

        if (cmd == "recover" || cmd == "drain" || cmd == "fence" || cmd == "commit_complete") {
            if (argc < 3) {
                if (cmd == "commit_complete") {
                    std::cerr << "Usage: commit_complete <file_id> [generation]" << std::endl;
                } else {
                    std::cerr << "Usage: " << cmd << " <file_id>" << std::endl;
                }
                return 1;
            }
            const uint32_t id = static_cast<uint32_t>(std::stoul(argv[2]));
            if (cmd == "recover") {
                return trigger_recovery(sb, metas, id) ? 0 : 1;
            }
            if (cmd == "drain") {
                return drain_background_object_store_completion(sb, metas, id, 30000) ? 0 : 1;
            }
            if (cmd == "fence") {
                return print_foreground_completion_fence(metas, sb->max_files, id) ? 0 : 1;
            }
            uint64_t target_generation =
                metas[id].local_visible_generation.load(std::memory_order_acquire);
            if (argc >= 4) {
                target_generation = std::stoull(argv[3]);
            }
            return wait_background_object_store_completion_to_generation(
                       sb,
                       metas,
                       id,
                       target_generation,
                       30000)
                       ? 0
                       : 1;
        }

        if (cmd == "stats") {
            if (stats_json) {
                show_stats_json(shm, sb, metas);
            } else {
                show_stats(shm, sb, metas);
            }
            return 0;
        }

        if (cmd == "recover-orphans") {
            return recover_orphans(shm, sb, metas, config.shm_name) ? 0 : 1;
        }

        print_help(argv[0]);
        return 1;
    } catch (const std::exception& e) {
        std::cerr << "Error: " << e.what() << std::endl;
        return 1;
    }
}
