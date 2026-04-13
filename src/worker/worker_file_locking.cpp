#include "worker/worker_file_locking.hpp"

#include <cctype>
#include <cerrno>

#include <algorithm>
#include <chrono>
#include <cstdlib>
#include <cstring>
#include <iostream>
#include <thread>

#include "core/per_file_lock_tuning.hpp"
#include "worker/s3_read_miss.hpp"
#include "worker/shared_memory_owner.hpp"
#include "worker/timing_utils.hpp"

namespace {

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

}  // namespace

void print_worker_lock_timing() {
    const auto& timing = worker_lock_timing();
    std::cout << "[Worker][PerFileLock] component=worker"
              << " timeout_ms=" << PerFileLockTuning::ns_to_ms(timing.timeout_ns)
              << " lease_ms=" << PerFileLockTuning::ns_to_ms(timing.lease_ns)
              << " source=" << PerFileLockTuning::timing_source_to_cstr(timing.source)
              << std::endl;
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
