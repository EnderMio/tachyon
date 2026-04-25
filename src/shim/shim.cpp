#include <cstdio>
#include <cstdlib>
#include <cmath>
#include <string>
#include <cstring>
#include <cstdarg>
#include <dlfcn.h>
#include <cstdint>
#include <cerrno>
#include <atomic>
#include <algorithm>
#include <limits>
#include <memory>
#include <mutex>
#include <chrono>
#include <thread>
#include <unordered_map>
#include <unordered_set>
#include <filesystem>
#include <sys/stat.h>
#include <unistd.h>
#include <fcntl.h>

#ifdef __clang__
#pragma clang diagnostic ignored "-Wreturn-type-c-linkage"
#endif

// 引入核心组件
#include "core/config.hpp"
#include "core/shm_manager.hpp"
#include "core/allocator.hpp"
#include "core/file_registry.hpp"
#include "core/local_wal.hpp"
#include "core/layout.hpp"
#include "core/per_file_rwlock.hpp"
#include "core/per_file_lock_tuning.hpp"
#include "core/file_crc32.hpp"
#include "core/backpressure.hpp"

// ==========================================
// 1. 异常防火墙宏 (Exception Firewall)
// ==========================================
#define SHIM_EXCEPTION_GUARD_BEGIN try {

#define SHIM_EXCEPTION_GUARD_END_RETURN(err_return) \
    } catch (const std::exception& e) { \
        fprintf(stderr, "[Tachyon] Exception caught in shim: %s\n", e.what()); \
        errno = EIO; \
        return (err_return); \
    } catch (...) { \
        fprintf(stderr, "[Tachyon] Unknown exception caught in shim.\n"); \
        errno = EIO; \
        return (err_return); \
    }

#ifdef TACHYON_BUILD_SHIM
extern "C" {

namespace {
extern "C++" const PerFileLockTuning::ResolvedPerFileLockTiming& shim_lock_timing();
extern "C++" void print_shim_lock_timing();
std::mutex g_deleted_paths_mutex;
std::unordered_set<std::string> g_deleted_paths;

enum class PosixProbeApi : uint8_t {
    Fopen = 0,
    Fopen64,
    Open,
    Open64,
    Read,
    Write,
    Lseek,
    Lseek64,
    Close,
    Fsync,
    Fdatasync,
    Unlink,
    Unlinkat,
    Remove,
    Access,
    Fstat,
    Fstat64,
    Stat,
    Count,
};

constexpr size_t kPosixProbeApiCount = static_cast<size_t>(PosixProbeApi::Count);
constexpr const char* kPosixProbeApiNames[kPosixProbeApiCount] = {
    "fopen",
    "fopen64",
    "open",
    "open64",
    "read",
    "write",
    "lseek",
    "lseek64",
    "close",
    "fsync",
    "fdatasync",
    "unlink",
    "unlinkat",
    "remove",
    "access",
    "fstat",
    "fstat64",
    "stat",
};

struct PosixProbeCounters {
    std::atomic<uint64_t> values[kPosixProbeApiCount]{};
};

PosixProbeCounters g_posix_probe_counters;

bool posix_probe_env_enabled() {
    const char* raw = std::getenv("TACHYON_POSIX_PROBE");
    if (!raw || raw[0] == '\0') {
        return false;
    }
    return std::strcmp(raw, "1") == 0 ||
           std::strcmp(raw, "true") == 0 ||
           std::strcmp(raw, "TRUE") == 0 ||
           std::strcmp(raw, "yes") == 0 ||
           std::strcmp(raw, "on") == 0;
}

void posix_probe_increment(PosixProbeApi api, uint64_t delta = 1) {
    const size_t index = static_cast<size_t>(api);
    if (index >= kPosixProbeApiCount || delta == 0) {
        return;
    }
    g_posix_probe_counters.values[index].fetch_add(delta, std::memory_order_relaxed);
}

bool posix_probe_counting_enabled() {
    static const bool enabled = posix_probe_env_enabled();
    return enabled;
}

void posix_probe_record(PosixProbeApi api) {
    if (posix_probe_counting_enabled()) {
        posix_probe_increment(api);
    }
}

bool posix_probe_format(char* buffer, size_t buffer_size) {
    if (!buffer || buffer_size == 0) {
        return false;
    }

    size_t used = 0;
    int written = std::snprintf(buffer,
                                buffer_size,
                                "tachyon_posix_probe_v1 pid=%ld",
                                static_cast<long>(::getpid()));
    if (written < 0 || static_cast<size_t>(written) >= buffer_size) {
        buffer[0] = '\0';
        return false;
    }
    used = static_cast<size_t>(written);

    for (size_t index = 0; index < kPosixProbeApiCount; ++index) {
        const uint64_t value =
            g_posix_probe_counters.values[index].load(std::memory_order_relaxed);
        written = std::snprintf(buffer + used,
                                buffer_size - used,
                                " %s=%llu",
                                kPosixProbeApiNames[index],
                                static_cast<unsigned long long>(value));
        if (written < 0 || static_cast<size_t>(written) >= buffer_size - used) {
            buffer[0] = '\0';
            return false;
        }
        used += static_cast<size_t>(written);
    }
    return true;
}

void posix_probe_print_if_enabled() {
    if (!posix_probe_env_enabled()) {
        return;
    }

    char buffer[2048] = {};
    if (posix_probe_format(buffer, sizeof(buffer))) {
        std::fprintf(stderr, "%s\n", buffer);
    }
}

bool posix_probe_api_from_name(const char* api_name, PosixProbeApi* out_api) {
    if (!api_name || !out_api) {
        return false;
    }
    for (size_t index = 0; index < kPosixProbeApiCount; ++index) {
        if (std::strcmp(api_name, kPosixProbeApiNames[index]) == 0) {
            *out_api = static_cast<PosixProbeApi>(index);
            return true;
        }
    }
    return false;
}

struct ConsumedPressureOpenCursor {
    uint64_t session_id = 0;
    uint32_t transition_seq = 0;
    uint64_t episode_id = 0;
    uint64_t lease_deadline_ns = 0;
};
std::mutex g_consumed_pressure_open_mutex;
std::unordered_map<const SuperBlock*, ConsumedPressureOpenCursor> g_consumed_pressure_open;
constexpr ManifestEventType kReadMissTransportEvent = ManifestEventType::READER_PIN_ACCOUNTING;

void erase_consumed_pressure_open_cursor(const SuperBlock* sb) {
    if (!sb) {
        return;
    }
    std::lock_guard<std::mutex> guard(g_consumed_pressure_open_mutex);
    g_consumed_pressure_open.erase(sb);
}

bool shim_consume_read_miss_worker_outcome(PageState state,
                                           int* out_errno,
                                           bool* out_ready) {
    if (!out_errno || !out_ready) {
        return false;
    }

    switch (state) {
        case PageState::READY:
            *out_errno = 0;
            *out_ready = true;
            return true;
        case PageState::FREE:
            *out_errno = EIO;
            *out_ready = false;
            return true;
        case PageState::ALLOCATED:
            *out_errno = EAGAIN;
            *out_ready = false;
            return true;
        case PageState::FETCHING:
            return false;
    }

    return false;
}

bool should_enqueue_publish_intent_after_write(PageState page_state,
                                               uint32_t write_epoch,
                                               uint32_t local_durable_epoch) {
    (void)page_state;
    (void)write_epoch;
    (void)local_durable_epoch;
    return false;
}

struct ShimDirtyPageCommitInfo {
    uint32_t page_offset{TachyonConfig::NULL_OFFSET};
    uint32_t write_epoch{0};
};

struct ShimLocalWalSnapshot {
    uint64_t visible_file_size{0};
    std::vector<tachyon::core::local_wal::WriteRange> writes;
    std::vector<ShimDirtyPageCommitInfo> dirty_pages;
};

struct ShimPendingLocalWalWrite {
    uint32_t page_offset{TachyonConfig::NULL_OFFSET};
    uint32_t offset_in_page{0};
    uint32_t length{0};
    uint32_t write_epoch{0};
};

struct ShimPendingLocalWalSet {
    std::vector<ShimPendingLocalWalWrite> writes;
    std::vector<ShimDirtyPageCommitInfo> dirty_pages;
};

int shim_append_local_wal_snapshot(FileMeta* meta,
                                   uint32_t req_seq,
                                   const ShimLocalWalSnapshot& snapshot,
                                   const std::filesystem::path& wal_path);

uint32_t shim_page_desc_area_start(const SuperBlock* sb) {
    return sb->file_index_offset + sb->file_index_capacity * sizeof(uint32_t);
}

bool shim_is_valid_page_offset(const SuperBlock* sb, uint32_t page_offset) {
    const uint64_t start = shim_page_desc_area_start(sb);
    const uint64_t end = start + static_cast<uint64_t>(sb->total_pages) * sizeof(Page);
    const uint64_t candidate_end = static_cast<uint64_t>(page_offset) + sizeof(Page);
    if (page_offset < start || candidate_end > end) {
        return false;
    }
    return ((page_offset - static_cast<uint32_t>(start)) % sizeof(Page)) == 0;
}

bool shim_is_valid_meta_offset(const SuperBlock* sb, uint32_t meta_offset) {
    const uint64_t start = sb->meta_area_offset;
    const uint64_t end = start + static_cast<uint64_t>(sb->max_files) * sizeof(FileMeta);
    const uint64_t candidate_end = static_cast<uint64_t>(meta_offset) + sizeof(FileMeta);
    if (meta_offset < start || candidate_end > end) {
        return false;
    }
    return ((meta_offset - static_cast<uint32_t>(start)) % sizeof(FileMeta)) == 0;
}

void merge_page_local_durable_dirty_range(Page* page, uint32_t start, uint32_t end) {
    if (!page || end <= start) {
        return;
    }

    tachyon_merge_local_durable_dirty_chunks(page, start, end, TachyonConfig::Get().page_size);

    const uint32_t current_end_for_empty =
        page->local_durable_dirty_end.load(std::memory_order_acquire);
    uint32_t current_start = page->local_durable_dirty_start.load(std::memory_order_acquire);
    while (current_end_for_empty == 0 || start < current_start) {
        if (page->local_durable_dirty_start.compare_exchange_weak(
                current_start,
                start,
                std::memory_order_acq_rel,
                std::memory_order_acquire)) {
            break;
        }
    }

    uint32_t current_end = page->local_durable_dirty_end.load(std::memory_order_acquire);
    while (end > current_end) {
        if (page->local_durable_dirty_end.compare_exchange_weak(
                current_end,
                end,
                std::memory_order_acq_rel,
                std::memory_order_acquire)) {
            break;
        }
    }
}

bool shim_consume_sync_worker_outcome(const FileMeta* meta,
                                      uint32_t req_seq,
                                      ManifestBarrierBookkeeping* barrier,
                                      int* out_sync_errno,
                                      uint32_t* out_observed_ack_seq) {
    if (!meta || !barrier || !out_sync_errno || !out_observed_ack_seq) {
        return false;
    }

    barrier->request_seq = req_seq;

    const uint32_t ack_seq = meta->sync_ack_seq.load(std::memory_order_acquire);
    *out_observed_ack_seq = ack_seq;
    if (ack_seq < req_seq) {
        return false;
    }

    const int sync_errno = meta->sync_ack_errno.load(std::memory_order_acquire);
    barrier->ack_seq = ack_seq;
    barrier->ack_errno = sync_errno;
    barrier->reader_pins_observed = 0;

    *out_sync_errno = sync_errno;
    return true;
}

bool shim_sync_event_should_wait_for_worker_ack(ManifestEventType event_type) {
    (void)event_type;
    return false;
}

void shim_mark_pages_locally_durable(SharedMemoryManager& shm,
                                     const SuperBlock* sb,
                                     const std::vector<ShimDirtyPageCommitInfo>& dirty_pages) {
    if (dirty_pages.empty()) {
        return;
    }

    for (const ShimDirtyPageCommitInfo& info : dirty_pages) {
        if (!shim_is_valid_page_offset(sb, info.page_offset)) {
            continue;
        }
        Page* page = reinterpret_cast<Page*>(shm.get_ptr(info.page_offset));
        uint32_t expected = info.write_epoch;
        if (!page->write_epoch.compare_exchange_strong(
                expected,
                expected,
                std::memory_order_acq_rel,
                std::memory_order_acquire)) {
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
                break;
            }
        }
    }
}

bool shim_collect_local_wal_snapshot(SharedMemoryManager& shm,
                                     const SuperBlock* sb,
                                     FileMeta* meta,
                                     ShimLocalWalSnapshot* out_snapshot,
                                     std::string* error) {
    if (out_snapshot) {
        *out_snapshot = ShimLocalWalSnapshot{};
    }
    if (!sb || !meta || !out_snapshot) {
        if (error) {
            *error = "invalid local wal snapshot arguments";
        }
        errno = EINVAL;
        return false;
    }

    out_snapshot->visible_file_size = meta->file_size;
    const uint64_t visible_file_size = out_snapshot->visible_file_size;
    if (meta->first_page_offset == TachyonConfig::NULL_OFFSET || visible_file_size == 0) {
        return true;
    }

    const uint64_t page_size = static_cast<uint64_t>(TachyonConfig::Get().page_size);
    uint32_t current = meta->first_page_offset;
    size_t hop_count = 0;
    while (current != TachyonConfig::NULL_OFFSET) {
        if (++hop_count > static_cast<size_t>(sb->total_pages) + 1) {
            if (error) {
                *error = "page chain loop detected while collecting local wal snapshot";
            }
            errno = EIO;
            return false;
        }
        if (!shim_is_valid_page_offset(sb, current)) {
            if (error) {
                *error = "invalid page offset while collecting local wal snapshot";
            }
            errno = EIO;
            return false;
        }

        Page* page = reinterpret_cast<Page*>(shm.get_ptr(current));
        current = page->next_offset;

        if (page->state.load(std::memory_order_acquire) != PageState::READY) {
            continue;
        }
        const uint32_t write_epoch = page->write_epoch.load(std::memory_order_acquire);
        const uint32_t local_durable_epoch =
            page->local_durable_epoch.load(std::memory_order_acquire);
        if (write_epoch == local_durable_epoch) {
            continue;
        }
        if (page->file_offset >= visible_file_size) {
            continue;
        }

        const uint32_t data_len = page->data_len;
        const uint64_t page_visible_end =
            std::min<uint64_t>(visible_file_size, page->file_offset + page_size);
        if (page_visible_end <= page->file_offset || data_len == 0) {
            continue;
        }

        uint32_t dirty_start = page->local_durable_dirty_start.load(std::memory_order_acquire);
        uint32_t dirty_end = page->local_durable_dirty_end.load(std::memory_order_acquire);
        if (dirty_start >= dirty_end) {
            dirty_start = 0;
            dirty_end = data_len;
        }
        dirty_end = std::min<uint32_t>(dirty_end, data_len);
        if (dirty_start >= dirty_end) {
            continue;
        }

        const uint64_t dirty_file_offset = page->file_offset + dirty_start;
        if (dirty_file_offset >= page_visible_end) {
            continue;
        }
        const uint64_t visible_len64 =
            std::min<uint64_t>(dirty_end - dirty_start, page_visible_end - dirty_file_offset);
        if (visible_len64 == 0 || visible_len64 > std::numeric_limits<uint32_t>::max()) {
            continue;
        }

        const char* page_data = static_cast<const char*>(shm.get_ptr(page->data_offset));
        tachyon::core::local_wal::WriteRange write{};
        write.file_offset = dirty_file_offset;
        write.write_epoch = write_epoch;
        write.data.assign(page_data + dirty_start,
                          page_data + dirty_start + static_cast<size_t>(visible_len64));
        out_snapshot->writes.push_back(std::move(write));
        out_snapshot->dirty_pages.push_back(ShimDirtyPageCommitInfo{
            .page_offset = static_cast<uint32_t>(shm.get_offset(page)),
            .write_epoch = write_epoch,
        });
    }

    std::sort(out_snapshot->writes.begin(),
              out_snapshot->writes.end(),
              [](const auto& lhs, const auto& rhs) {
                  return lhs.file_offset < rhs.file_offset;
              });
    return true;
}

bool shim_file_has_non_local_durable_pages(SharedMemoryManager& shm,
                                           const SuperBlock* sb,
                                           FileMeta* meta) {
    if (!sb || !meta || meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
        return false;
    }

    uint32_t current = meta->first_page_offset;
    size_t hop_count = 0;
    while (current != TachyonConfig::NULL_OFFSET) {
        if (++hop_count > static_cast<size_t>(sb->total_pages) + 1 ||
            !shim_is_valid_page_offset(sb, current)) {
            return true;
        }

        Page* page = reinterpret_cast<Page*>(shm.get_ptr(current));
        current = page->next_offset;
        if (page->state.load(std::memory_order_acquire) != PageState::READY) {
            continue;
        }
        const uint32_t write_epoch = page->write_epoch.load(std::memory_order_acquire);
        const uint32_t local_durable_epoch =
            page->local_durable_epoch.load(std::memory_order_acquire);
        if (write_epoch != local_durable_epoch) {
            return true;
        }
    }
    return false;
}

int shim_commit_meta_to_local_wal_impl(SharedMemoryManager& shm,
                                       const SuperBlock* sb,
                                       FileMeta* meta,
                                       uint32_t meta_offset,
                                       uint64_t owner_session_id,
                                       const std::filesystem::path& wal_path,
                                       uint64_t* out_tx_id) {
    if (out_tx_id) {
        *out_tx_id = 0;
    }
    if (!sb || !meta || !shim_is_valid_meta_offset(sb, meta_offset)) {
        errno = EINVAL;
        return -1;
    }

    PerFileRWLockTable lock_table(shm.get_base());
    PerFileWriteGuard write_guard;
    const auto& timing = shim_lock_timing();
    if (!lock_table.try_acquire_write(meta_offset,
                                      owner_session_id,
                                      timing.timeout_ns,
                                      timing.lease_ns,
                                      &write_guard)) {
        errno = ETIMEDOUT;
        return -1;
    }

    const uint32_t req_seq =
        meta->sync_request_seq.fetch_add(1, std::memory_order_acq_rel) + 1;

    ShimLocalWalSnapshot snapshot{};
    std::string snapshot_error;
    if (!shim_collect_local_wal_snapshot(shm, sb, meta, &snapshot, &snapshot_error)) {
        meta->sync_ack_errno.store(errno != 0 ? errno : EIO, std::memory_order_release);
        meta->sync_ack_seq.store(req_seq, std::memory_order_release);
        return -1;
    }

    if (!snapshot.writes.empty()) {
        if (shim_append_local_wal_snapshot(meta, req_seq, snapshot, wal_path) != 0) {
            meta->sync_ack_errno.store(errno, std::memory_order_release);
            meta->sync_ack_seq.store(req_seq, std::memory_order_release);
            return -1;
        }
        shim_mark_pages_locally_durable(shm, sb, snapshot.dirty_pages);
    }

    meta->sync_ack_errno.store(0, std::memory_order_release);
    meta->sync_ack_seq.store(req_seq, std::memory_order_release);
    if (out_tx_id) {
        *out_tx_id = req_seq;
    }
    return 0;
}

bool shim_consume_pressure_authority_outcome(const SuperBlock* sb,
                                             PressureAuthoritySnapshot* out_snapshot,
                                             int* out_errno) {
    if (!sb || !out_snapshot || !out_errno) {
        return false;
    }

    const PressureAuthoritySnapshot snapshot = read_pressure_authority_snapshot(sb);
    if (snapshot.owner != PressureAuthorityOwner::WORKER ||
        !pressure_authority_has_terminal_outcome(snapshot)) {
        erase_consumed_pressure_open_cursor(sb);
        return false;
    }

    *out_snapshot = snapshot;
    switch (snapshot.terminal_outcome) {
        case PressureAuthorityTerminalOutcome::OPEN:
            {
                const uint64_t current_session_id = sb->session_id.load(std::memory_order_acquire);
                std::lock_guard<std::mutex> guard(g_consumed_pressure_open_mutex);
                auto& cursor = g_consumed_pressure_open[sb];
                if (cursor.session_id != current_session_id) {
                    cursor = ConsumedPressureOpenCursor{current_session_id, 0, 0, 0};
                }
                if (cursor.transition_seq == snapshot.transition_seq &&
                    cursor.episode_id == snapshot.episode_id &&
                    cursor.lease_deadline_ns == snapshot.lease_deadline_ns) {
                    return false;
                }
                cursor.session_id = current_session_id;
                cursor.transition_seq = snapshot.transition_seq;
                cursor.episode_id = snapshot.episode_id;
                cursor.lease_deadline_ns = snapshot.lease_deadline_ns;
            }
            *out_errno = 0;
            return true;
        case PressureAuthorityTerminalOutcome::EXPLICIT_FAIL:
            erase_consumed_pressure_open_cursor(sb);
            *out_errno = snapshot.terminal_errno != 0
                             ? snapshot.terminal_errno
                             : (snapshot.original_failure_errno != 0 ? snapshot.original_failure_errno
                                                                     : EIO);
            return true;
        case PressureAuthorityTerminalOutcome::NONE:
            return false;
    }

    return false;
}

bool shim_consume_read_miss_pressure_outcome(const SuperBlock* sb,
                                             PressureAuthoritySnapshot* out_snapshot,
                                             int* out_errno) {
    if (!out_snapshot || !out_errno) {
        return false;
    }

    if (!shim_consume_pressure_authority_outcome(sb, out_snapshot, out_errno)) {
        return false;
    }

    return out_snapshot->terminal_outcome == PressureAuthorityTerminalOutcome::EXPLICIT_FAIL;
}

bool is_path_tombstoned(const char* normalized_path) {
    if (!normalized_path) {
        return false;
    }
    std::lock_guard<std::mutex> guard(g_deleted_paths_mutex);
    return g_deleted_paths.find(normalized_path) != g_deleted_paths.end();
}

void mark_path_tombstoned(const char* normalized_path) {
    if (!normalized_path) {
        return;
    }
    std::lock_guard<std::mutex> guard(g_deleted_paths_mutex);
    g_deleted_paths.insert(normalized_path);
}

void clear_path_tombstoned(const char* normalized_path) {
    if (!normalized_path) {
        return;
    }
    std::lock_guard<std::mutex> guard(g_deleted_paths_mutex);
    g_deleted_paths.erase(normalized_path);
}
}

extern "C" bool tachyon_test_consume_read_miss_worker_outcome(PageState state,
                                                                int* out_errno,
                                                                bool* out_ready) {
    return shim_consume_read_miss_worker_outcome(state, out_errno, out_ready);
}

extern "C" void tachyon_test_posix_probe_reset() {
    for (size_t index = 0; index < kPosixProbeApiCount; ++index) {
        g_posix_probe_counters.values[index].store(0, std::memory_order_relaxed);
    }
}

extern "C" void tachyon_test_posix_probe_increment(const char* api_name, uint64_t delta) {
    PosixProbeApi api = PosixProbeApi::Count;
    if (posix_probe_api_from_name(api_name, &api)) {
        posix_probe_increment(api, delta);
    }
}

extern "C" bool tachyon_test_posix_probe_format(char* buffer, size_t buffer_size) {
    return posix_probe_format(buffer, buffer_size);
}

__attribute__((destructor)) static void tachyon_posix_probe_destructor() {
    posix_probe_print_if_enabled();
}

extern "C" bool tachyon_test_should_enqueue_publish_intent_after_write(PageState page_state,
                                                                        uint32_t write_epoch,
                                                                        uint32_t local_durable_epoch) {
    return should_enqueue_publish_intent_after_write(
        page_state,
        write_epoch,
        local_durable_epoch);
}

extern "C" void tachyon_test_merge_page_local_durable_dirty_range(Page* page,
                                                                  uint32_t start,
                                                                  uint32_t end) {
    merge_page_local_durable_dirty_range(page, start, end);
}

extern "C" bool tachyon_test_consume_sync_worker_outcome(const FileMeta* meta,
                                                            uint32_t req_seq,
                                                            ManifestBarrierBookkeeping* barrier,
                                                            int* out_sync_errno,
                                                            uint32_t* out_observed_ack_seq) {
    return shim_consume_sync_worker_outcome(
        meta,
        req_seq,
        barrier,
        out_sync_errno,
        out_observed_ack_seq);
}

extern "C" bool tachyon_test_shim_close_should_wait_for_worker_ack() {
    return shim_sync_event_should_wait_for_worker_ack(ManifestEventType::PUBLISH_RESULT);
}

extern "C" bool tachyon_test_shim_sync_event_should_wait_for_worker_ack(ManifestEventType event_type) {
    return shim_sync_event_should_wait_for_worker_ack(event_type);
}

extern "C" int tachyon_test_commit_meta_to_local_wal(SharedMemoryManager* shm,
                                                     const SuperBlock* sb,
                                                     FileMeta* meta,
                                                     uint32_t meta_offset,
                                                     uint64_t owner_session_id,
                                                     uint64_t* out_tx_id) {
    if (!shm) {
        errno = EINVAL;
        return -1;
    }
    return shim_commit_meta_to_local_wal_impl(
        *shm,
        sb,
        meta,
        meta_offset,
        owner_session_id,
        TachyonConfig::Get().local_wal_path,
        out_tx_id);
}

extern "C" bool tachyon_test_consume_pressure_authority_outcome(const SuperBlock* sb,
                                                                    int* out_errno,
                                                                    uint32_t* out_failure_class,
                                                                    uint64_t* out_failure_signature,
                                                                    uint64_t* out_episode_id) {
    PressureAuthoritySnapshot snapshot;
    if (!shim_consume_pressure_authority_outcome(sb, &snapshot, out_errno)) {
        return false;
    }
    if (out_failure_class) {
        *out_failure_class = snapshot.original_failure_class;
    }
    if (out_failure_signature) {
        *out_failure_signature = snapshot.original_failure_signature;
    }
    if (out_episode_id) {
        *out_episode_id = snapshot.episode_id;
    }
    return true;
}

extern "C" bool tachyon_test_consume_read_miss_pressure_outcome(const SuperBlock* sb,
                                                                     int* out_errno,
                                                                     uint32_t* out_failure_class,
                                                                     uint64_t* out_failure_signature,
                                                                     uint64_t* out_episode_id) {
    PressureAuthoritySnapshot snapshot;
    if (!shim_consume_read_miss_pressure_outcome(sb, &snapshot, out_errno)) {
        return false;
    }
    if (out_failure_class) {
        *out_failure_class = snapshot.original_failure_class;
    }
    if (out_failure_signature) {
        *out_failure_signature = snapshot.original_failure_signature;
    }
    if (out_episode_id) {
        *out_episode_id = snapshot.episode_id;
    }
    return true;
}

// ==========================================
// 2. 全局上下文 (Singleton)
// 管理共享内存的生命周期
// ==========================================
struct TachyonShimContext {
    std::unique_ptr<SharedMemoryManager> shm;
    std::unique_ptr<FileRegistry> registry;
    std::unique_ptr<PageAllocator> allocator;
    SuperBlock* sb = nullptr;
    bool ready = false;

    static TachyonShimContext& Get() {
        static TachyonShimContext ctx;
        return ctx;
    }

    TachyonShimContext() {
        try {
            auto& config = TachyonConfig::Get();
            print_shim_lock_timing();
            shm = std::make_unique<SharedMemoryManager>(config.shm_name, config.pool_size);

            // 如果我是创建者，我必须负责格式化
            if (shm->is_creator()) {
                fprintf(stderr, "[Tachyon] Initializing Shared Memory Layout...\n");
                format_shared_memory(shm->get_base());
            }

            sb = static_cast<SuperBlock*>(shm->get_base());
            erase_consumed_pressure_open_cursor(sb);

            if (sb->magic != TACHYON_MAGIC) {
                throw std::runtime_error("shared memory magic mismatch");
            }
            if (sb->version != TACHYON_SHM_ABI_VERSION) {
                throw std::runtime_error(
                    "shared memory ABI version mismatch: expected " +
                    std::to_string(TACHYON_SHM_ABI_VERSION) +
                    " got " + std::to_string(sb->version));
            }

            registry = std::make_unique<FileRegistry>(shm->get_base());
            allocator = std::make_unique<PageAllocator>(shm->get_base());
            ready = true;
            
            fprintf(stderr, "[Tachyon] Shim Context Ready. Pool Size: %zu\n", config.pool_size);

        } catch (const std::exception& e) {
            fprintf(stderr, "[Tachyon] Failed to initialize shim context: %s\n", e.what());
            ready = false;
        }
    }

    ~TachyonShimContext() {
        erase_consumed_pressure_open_cursor(sb);
    }
    
    // 辅助：将偏移量转为指针
    void* get_ptr(size_t offset) {
        if (offset == TachyonConfig::NULL_OFFSET) return nullptr;
        return shm->get_ptr(offset);
    }
};

// ==========================================
// 3. 文件句柄 (TachyonHandle)
// 替代原本的 RamBlock
// ==========================================
struct TachyonHandle {
    FileMeta* meta;      // 指向共享内存中的元数据
    size_t cursor;       // 当前文件读写指针 (Cursor)
    uint64_t session_id; // 绑定的 Epoch

    TachyonHandle(FileMeta* m, uint64_t sid)
        : meta(m), cursor(0), session_id(sid) {}
};

constexpr uint64_t kShimPerFileOwnerTag = 0x5348494D00000000ULL; // "SHIM"

uint64_t shim_lock_owner_session_id(const TachyonHandle* handle) {
    if (!handle) {
        return kShimPerFileOwnerTag;
    }
    return handle->session_id ^ kShimPerFileOwnerTag;
}

std::mutex g_pending_local_wal_mutex;
std::unordered_map<FileMeta*, ShimPendingLocalWalSet> g_pending_local_wal_by_meta;

void shim_clear_pending_local_wal_for_meta(FileMeta* meta) {
    if (!meta) {
        return;
    }
    std::lock_guard<std::mutex> guard(g_pending_local_wal_mutex);
    g_pending_local_wal_by_meta.erase(meta);
}

void shim_record_local_wal_span_for_meta(FileMeta* meta,
                                         Page* page,
                                         uint32_t page_offset,
                                         uint32_t offset_in_page,
                                         uint32_t length,
                                         uint32_t write_epoch) {
    if (!meta || !page || length == 0) {
        return;
    }

    std::lock_guard<std::mutex> guard(g_pending_local_wal_mutex);
    ShimPendingLocalWalSet& pending = g_pending_local_wal_by_meta[meta];
    pending.writes.push_back(ShimPendingLocalWalWrite{
        .page_offset = page_offset,
        .offset_in_page = offset_in_page,
        .length = length,
        .write_epoch = write_epoch,
    });
    pending.dirty_pages.push_back(ShimDirtyPageCommitInfo{
        .page_offset = page_offset,
        .write_epoch = write_epoch,
    });
}

bool shim_materialize_pending_local_wal_snapshot(SharedMemoryManager& shm,
                                                 const SuperBlock* sb,
                                                 FileMeta* meta,
                                                 const ShimPendingLocalWalSet& pending,
                                                 ShimLocalWalSnapshot* out_snapshot) {
    if (!sb || !meta || !out_snapshot) {
        errno = EINVAL;
        return false;
    }

    ShimLocalWalSnapshot snapshot{};
    snapshot.visible_file_size = meta->file_size;

    struct Span {
        uint32_t page_offset{TachyonConfig::NULL_OFFSET};
        uint32_t start{0};
        uint32_t end{0};
        uint32_t write_epoch{0};
    };

    std::vector<Span> spans;
    spans.reserve(pending.writes.size());
    for (const ShimPendingLocalWalWrite& pending_write : pending.writes) {
        if (pending_write.length == 0 ||
            !shim_is_valid_page_offset(sb, pending_write.page_offset)) {
            continue;
        }
        Page* page = reinterpret_cast<Page*>(shm.get_ptr(pending_write.page_offset));
        const uint64_t write_file_offset =
            page->file_offset + static_cast<uint64_t>(pending_write.offset_in_page);
        if (write_file_offset >= snapshot.visible_file_size) {
            continue;
        }
        const uint32_t data_len = page->data_len;
        if (pending_write.offset_in_page >= data_len) {
            continue;
        }
        const uint32_t available_len = data_len - pending_write.offset_in_page;
        const uint64_t visible_len64 = std::min<uint64_t>(
            std::min<uint32_t>(pending_write.length, available_len),
            snapshot.visible_file_size - write_file_offset);
        if (visible_len64 == 0 || visible_len64 > std::numeric_limits<uint32_t>::max()) {
            continue;
        }

        spans.push_back(Span{
            .page_offset = pending_write.page_offset,
            .start = pending_write.offset_in_page,
            .end = static_cast<uint32_t>(pending_write.offset_in_page + visible_len64),
            .write_epoch = pending_write.write_epoch,
        });
    }

    std::sort(spans.begin(),
              spans.end(),
              [](const Span& lhs, const Span& rhs) {
                  if (lhs.page_offset != rhs.page_offset) {
                      return lhs.page_offset < rhs.page_offset;
                  }
                  if (lhs.start != rhs.start) {
                      return lhs.start < rhs.start;
                  }
                  return lhs.end < rhs.end;
              });

    auto append_span = [&](const Span& span) {
        if (span.end <= span.start ||
            !shim_is_valid_page_offset(sb, span.page_offset)) {
            return;
        }
        Page* page = reinterpret_cast<Page*>(shm.get_ptr(span.page_offset));
        if (span.start >= page->data_len) {
            return;
        }
        const uint32_t end = std::min<uint32_t>(span.end, page->data_len);
        if (end <= span.start) {
            return;
        }
        const uint64_t file_offset = page->file_offset + span.start;
        if (file_offset >= snapshot.visible_file_size) {
            return;
        }
        const uint64_t visible_len64 = std::min<uint64_t>(
            end - span.start,
            snapshot.visible_file_size - file_offset);
        if (visible_len64 == 0 || visible_len64 > std::numeric_limits<uint32_t>::max()) {
            return;
        }
        const char* data_ptr = static_cast<const char*>(shm.get_ptr(page->data_offset));
        tachyon::core::local_wal::WriteRange write{};
        write.file_offset = file_offset;
        write.write_epoch = span.write_epoch;
        write.data.assign(data_ptr + span.start,
                          data_ptr + span.start +
                              static_cast<size_t>(visible_len64));
        snapshot.writes.push_back(std::move(write));

        auto dirty_it = std::find_if(
            snapshot.dirty_pages.begin(),
            snapshot.dirty_pages.end(),
            [&](const ShimDirtyPageCommitInfo& info) {
                return info.page_offset == span.page_offset;
            });
        if (dirty_it == snapshot.dirty_pages.end()) {
            snapshot.dirty_pages.push_back(ShimDirtyPageCommitInfo{
                .page_offset = span.page_offset,
                .write_epoch = span.write_epoch,
            });
        } else {
            dirty_it->write_epoch = std::max(dirty_it->write_epoch, span.write_epoch);
        }
    };

    Span current{};
    bool has_current = false;
    for (const Span& span : spans) {
        if (!has_current) {
            current = span;
            has_current = true;
            continue;
        }
        if (span.page_offset == current.page_offset && span.start <= current.end) {
            current.end = std::max(current.end, span.end);
            current.write_epoch = std::max(current.write_epoch, span.write_epoch);
            continue;
        }
        append_span(current);
        current = span;
    }
    if (has_current) {
        append_span(current);
    }

    *out_snapshot = std::move(snapshot);
    return true;
}

void shim_restore_pending_local_wal_for_meta(FileMeta* meta, ShimPendingLocalWalSet pending_set) {
    if (!meta || pending_set.writes.empty()) {
        return;
    }

    std::lock_guard<std::mutex> guard(g_pending_local_wal_mutex);
    ShimPendingLocalWalSet& pending = g_pending_local_wal_by_meta[meta];
    if (pending.writes.empty() && pending.dirty_pages.empty()) {
        pending = std::move(pending_set);
        return;
    }

    pending_set.writes.insert(pending_set.writes.end(),
                              pending.writes.begin(),
                              pending.writes.end());
    pending_set.dirty_pages.insert(pending_set.dirty_pages.end(),
                                   pending.dirty_pages.begin(),
                                   pending.dirty_pages.end());
    pending = std::move(pending_set);
}

int shim_append_local_wal_snapshot(FileMeta* meta,
                                   uint32_t req_seq,
                                   const ShimLocalWalSnapshot& snapshot,
                                   const std::filesystem::path& wal_path) {
    if (snapshot.writes.empty()) {
        return 0;
    }

    std::string wal_error;
    const bool append_ok = tachyon::core::local_wal::append_transaction(
        wal_path,
        tachyon::core::local_wal::AppendRequest{
            .file_id = meta->id,
            .tx_id = req_seq,
            .visible_file_size = snapshot.visible_file_size,
            .writes = snapshot.writes,
        },
        &wal_error);
    if (!append_ok) {
        errno = errno != 0 ? errno : EIO;
        return -1;
    }
    return 0;
}

int shim_commit_pending_local_wal_for_meta_impl(SharedMemoryManager& shm,
                                                const SuperBlock* sb,
                                                FileMeta* meta,
                                                uint32_t meta_offset,
                                                uint64_t owner_session_id,
                                                const std::filesystem::path& wal_path,
                                                uint64_t* out_tx_id) {
    if (out_tx_id) {
        *out_tx_id = 0;
    }
    if (!sb || !meta || !shim_is_valid_meta_offset(sb, meta_offset)) {
        errno = EINVAL;
        return -1;
    }

    PerFileRWLockTable lock_table(shm.get_base());
    PerFileWriteGuard write_guard;
    const auto& timing = shim_lock_timing();
    if (!lock_table.try_acquire_write(meta_offset,
                                      owner_session_id,
                                      timing.timeout_ns,
                                      timing.lease_ns,
                                      &write_guard)) {
        errno = ETIMEDOUT;
        return -1;
    }

    const uint32_t req_seq =
        meta->sync_request_seq.fetch_add(1, std::memory_order_acq_rel) + 1;

    ShimPendingLocalWalSet pending_set{};
    ShimLocalWalSnapshot snapshot{};
    bool used_precise_pending = false;
    {
        std::lock_guard<std::mutex> guard(g_pending_local_wal_mutex);
        auto it = g_pending_local_wal_by_meta.find(meta);
        if (it != g_pending_local_wal_by_meta.end()) {
            pending_set = std::move(it->second);
            g_pending_local_wal_by_meta.erase(it);
            used_precise_pending = true;
        }
    }

    if (used_precise_pending) {
        if (!shim_materialize_pending_local_wal_snapshot(
                shm,
                sb,
                meta,
                pending_set,
                &snapshot)) {
            meta->sync_ack_errno.store(errno != 0 ? errno : EIO, std::memory_order_release);
            meta->sync_ack_seq.store(req_seq, std::memory_order_release);
            return -1;
        }
    } else {
        std::string snapshot_error;
        if (!shim_collect_local_wal_snapshot(shm, sb, meta, &snapshot, &snapshot_error)) {
            meta->sync_ack_errno.store(errno != 0 ? errno : EIO, std::memory_order_release);
            meta->sync_ack_seq.store(req_seq, std::memory_order_release);
            return -1;
        }
    }

    snapshot.visible_file_size = meta->file_size;
    if (shim_append_local_wal_snapshot(meta, req_seq, snapshot, wal_path) != 0) {
        const int append_errno = errno != 0 ? errno : EIO;
        if (used_precise_pending) {
            shim_restore_pending_local_wal_for_meta(meta, std::move(pending_set));
        }
        errno = append_errno;
        meta->sync_ack_errno.store(errno, std::memory_order_release);
        meta->sync_ack_seq.store(req_seq, std::memory_order_release);
        return -1;
    }

    shim_mark_pages_locally_durable(shm, sb, snapshot.dirty_pages);

    if (used_precise_pending && shim_file_has_non_local_durable_pages(shm, sb, meta)) {
        ShimLocalWalSnapshot fallback_snapshot{};
        std::string snapshot_error;
        if (!shim_collect_local_wal_snapshot(shm, sb, meta, &fallback_snapshot, &snapshot_error)) {
            meta->sync_ack_errno.store(errno != 0 ? errno : EIO, std::memory_order_release);
            meta->sync_ack_seq.store(req_seq, std::memory_order_release);
            return -1;
        }
        if (shim_append_local_wal_snapshot(meta, req_seq, fallback_snapshot, wal_path) != 0) {
            meta->sync_ack_errno.store(errno != 0 ? errno : EIO, std::memory_order_release);
            meta->sync_ack_seq.store(req_seq, std::memory_order_release);
            return -1;
        }
        shim_mark_pages_locally_durable(shm, sb, fallback_snapshot.dirty_pages);
    }

    meta->sync_ack_errno.store(0, std::memory_order_release);
    meta->sync_ack_seq.store(req_seq, std::memory_order_release);
    if (out_tx_id) {
        *out_tx_id = req_seq;
    }
    return 0;
}

extern "C" void* tachyon_test_create_handle_for_meta(FileMeta* meta, uint64_t session_id) {
    if (!meta) {
        return nullptr;
    }
    return new TachyonHandle(meta, session_id);
}

extern "C" void tachyon_test_destroy_handle(void* handle) {
    delete static_cast<TachyonHandle*>(handle);
}

extern "C" void tachyon_test_record_local_wal_write_for_meta(FileMeta* meta,
                                                              SharedMemoryManager* shm,
                                                              Page* page,
                                                              uint32_t page_offset,
                                                              uint32_t offset_in_page,
                                                              uint32_t length,
                                                              uint32_t write_epoch) {
    if (!meta || !shm) {
        return;
    }
    (void)shm;
    shim_record_local_wal_span_for_meta(
        meta,
        page,
        page_offset,
        offset_in_page,
        length,
        write_epoch);
}

extern "C" int tachyon_test_commit_pending_local_wal_for_meta(SharedMemoryManager* shm,
                                                               const SuperBlock* sb,
                                                               FileMeta* meta,
                                                               uint32_t meta_offset,
                                                               uint64_t owner_session_id,
                                                               uint64_t* out_tx_id) {
    if (!shm) {
        errno = EINVAL;
        return -1;
    }
    return shim_commit_pending_local_wal_for_meta_impl(
        *shm,
        sb,
        meta,
        meta_offset,
        owner_session_id,
        TachyonConfig::Get().local_wal_path,
        out_tx_id);
}

bool shim_close_trace_enabled() {
    static const bool enabled = []() {
        const char* raw = std::getenv("TACHYON_SHIM_CLOSE_TRACE");
        return raw && raw[0] != '\0' && std::strcmp(raw, "0") != 0;
    }();
    return enabled;
}

bool shim_io_trace_enabled() {
    static const bool enabled = []() {
        const char* raw = std::getenv("TACHYON_SHIM_IO_TRACE");
        return raw && raw[0] != '\0' && std::strcmp(raw, "0") != 0;
    }();
    return enabled;
}

void trace_shim_io(const char* op,
                   TachyonHandle* handle,
                   size_t requested,
                   ssize_t result,
                   int whence,
                   off64_t offset_value,
                   int saved_errno) {
    if (!shim_io_trace_enabled()) {
        return;
    }
    const char* path =
        (handle && handle->meta && handle->meta->filename[0] != '\0') ? handle->meta->filename : "<null>";
    const uint64_t file_size =
        (handle && handle->meta) ? handle->meta->file_size : 0;
    const uint64_t cursor = handle ? handle->cursor : 0;
    std::fprintf(stderr,
                 "[Shim][IOTrace] op=%s pid=%lld requested=%zu result=%lld whence=%d offset=%lld "
                 "cursor=%llu file_size=%llu errno=%d path=%s\n",
                 op ? op : "<null>",
                 static_cast<long long>(::getpid()),
                 requested,
                 static_cast<long long>(result),
                 whence,
                 static_cast<long long>(offset_value),
                 static_cast<unsigned long long>(cursor),
                 static_cast<unsigned long long>(file_size),
                 saved_errno,
                 path);
}

void trace_shim_close(const char* phase,
                      TachyonHandle* handle,
                      uint32_t meta_offset,
                      uint32_t req_seq) {
    if (!shim_close_trace_enabled()) {
        return;
    }
    const char* path =
        (handle && handle->meta && handle->meta->filename[0] != '\0') ? handle->meta->filename : "<null>";
    const uint64_t session_id = handle ? handle->session_id : 0;
    std::fprintf(stderr,
                 "[Shim][fclose] phase=%s pid=%lld session_id=%llu meta_offset=%u req_seq=%u errno=%d path=%s\n",
                 phase ? phase : "<null>",
                 static_cast<long long>(::getpid()),
                 static_cast<unsigned long long>(session_id),
                 meta_offset,
                 req_seq,
                 errno,
                 path);
}

bool is_tachyon_intercept_path(const char* path) {
    if (!path) return false;

    const char* normalized = path;
    if (normalized[0] == '!') {
        ++normalized;
    }

    static constexpr const char* kFileScheme = "file://";
    if (std::strncmp(normalized, kFileScheme, std::strlen(kFileScheme)) == 0) {
        normalized += std::strlen(kFileScheme);
        if (std::strncmp(normalized, "localhost", 9) == 0 && normalized[9] == '/') {
            normalized += 9;
        }
    }

    const std::string& prefix = TachyonConfig::Get().intercept_prefix;
    return std::strncmp(normalized, prefix.c_str(), prefix.length()) == 0;
}

const char* canonical_tachyon_path(const char* path) {
    const char* normalized = path;
    if (normalized[0] == '!') {
        ++normalized;
    }

    static constexpr const char* kFileScheme = "file://";
    if (std::strncmp(normalized, kFileScheme, std::strlen(kFileScheme)) == 0) {
        normalized += std::strlen(kFileScheme);
        if (std::strncmp(normalized, "localhost", 9) == 0 && normalized[9] == '/') {
            normalized += 9;
        }
    }

    return normalized;
}

// Protocol/security boundary: reserve virtual FD namespace to avoid host-FD collisions; runtime override is forbidden.
constexpr int kVirtualFdStart = 10000;

class VirtualFDPool {
public:
    static VirtualFDPool& Get() {
        static VirtualFDPool pool;
        return pool;
    }

    int allocate(TachyonHandle* handle) {
        std::lock_guard<std::mutex> guard(mutex_);
        int fd = next_fd_++;
        table_[fd] = handle;
        return fd;
    }

    TachyonHandle* get(int fd) {
        std::lock_guard<std::mutex> guard(mutex_);
        auto it = table_.find(fd);
        if (it == table_.end()) return nullptr;
        return it->second;
    }

    FileMeta* get_meta(int fd) {
        std::lock_guard<std::mutex> guard(mutex_);
        auto it = table_.find(fd);
        if (it == table_.end() || !it->second) return nullptr;
        return it->second->meta;
    }

    TachyonHandle* remove(int fd) {
        std::lock_guard<std::mutex> guard(mutex_);
        auto it = table_.find(fd);
        if (it == table_.end()) return nullptr;
        TachyonHandle* handle = it->second;
        table_.erase(it);
        return handle;
    }

private:
    std::mutex mutex_;
    std::unordered_map<int, TachyonHandle*> table_;
    int next_fd_ = kVirtualFdStart;
};

namespace {
constexpr uint64_t kDefaultBackpressureWaitTimeoutMs = 3000ULL;
constexpr uint64_t kDefaultShimReadMissWaitTimeoutMs = 5000ULL;
constexpr uint64_t kDefaultShimSyncWaitTimeoutMs = 15000ULL;
constexpr uint64_t kUnknownRemoteFileSize = std::numeric_limits<uint64_t>::max();
thread_local uint32_t g_allocator_lock_depth = 0;

inline bool is_unknown_remote_file_size(uint64_t size) {
    return size == kUnknownRemoteFileSize;
}

const char* page_state_to_cstr(PageState state) {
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

const char* shared_memory_state_to_cstr(SharedMemoryState state) {
    switch (state) {
        case SharedMemoryState::UNKNOWN:
            return "UNKNOWN";
        case SharedMemoryState::FORMATTING:
            return "FORMATTING";
        case SharedMemoryState::SYNCING:
            return "SYNCING";
        case SharedMemoryState::READY:
            return "READY";
        case SharedMemoryState::DRAINING:
            return "DRAINING";
        case SharedMemoryState::CORRUPTED:
            return "CORRUPTED";
    }
    return "INVALID";
}

const char* shim_handle_path_for_log(const TachyonHandle* handle) {
    if (!handle || !handle->meta || handle->meta->filename[0] == '\0') {
        return "<null>";
    }
    return handle->meta->filename;
}

uint64_t shim_elapsed_ms(const std::chrono::steady_clock::time_point& start,
                         const std::chrono::steady_clock::time_point& end) {
    return static_cast<uint64_t>(
        std::chrono::duration_cast<std::chrono::milliseconds>(end - start).count());
}

uint64_t shim_pressure_authority_now_ns() {
    const auto now = std::chrono::steady_clock::now().time_since_epoch();
    return static_cast<uint64_t>(
        std::chrono::duration_cast<std::chrono::nanoseconds>(now).count());
}

bool shim_wait_detect_connection_reset(TachyonHandle* handle,
                                       TachyonShimContext& ctx,
                                       SharedMemoryState* out_state,
                                       uint64_t* out_session_id) {
    SharedMemoryState shm_state = SharedMemoryState::UNKNOWN;
    uint64_t current_session_id = 0;
    if (ctx.sb) {
        shm_state = ctx.sb->state.load(std::memory_order_acquire);
        current_session_id = ctx.sb->session_id.load(std::memory_order_acquire);
    }
    if (out_state) {
        *out_state = shm_state;
    }
    if (out_session_id) {
        *out_session_id = current_session_id;
    }
    return ctx.sb &&
           (shm_state == SharedMemoryState::CORRUPTED ||
            (handle && current_session_id != handle->session_id));
}

void log_read_miss_wait_timeout(const char* phase,
                                TachyonHandle* handle,
                                Page* page,
                                uint64_t timeout_ms,
                                uint64_t waited_ms,
                                uint32_t page_offset,
                                uint32_t meta_offset,
                                SharedMemoryState shm_state,
                                uint64_t current_session_id,
                                uint32_t queue_retries) {
    const PageState page_state = page ? page->state.load(std::memory_order_acquire) : PageState::FREE;
    const uint64_t file_offset = page ? static_cast<uint64_t>(page->file_offset) : 0;
    std::fprintf(
        stderr,
        "[Shim][ReadMissWait] event=timeout phase=%s timeout_ms=%llu waited_ms=%llu "
        "page_offset=%u meta_offset=%u page_state=%s shm_state=%s handle_session_id=%llu "
        "shm_session_id=%llu cursor=%zu file_offset=%llu queue_retries=%u path=%s\n",
        phase ? phase : "<null>",
        static_cast<unsigned long long>(timeout_ms),
        static_cast<unsigned long long>(waited_ms),
        page_offset,
        meta_offset,
        page_state_to_cstr(page_state),
        shared_memory_state_to_cstr(shm_state),
        static_cast<unsigned long long>(handle ? handle->session_id : 0),
        static_cast<unsigned long long>(current_session_id),
        static_cast<size_t>(handle ? handle->cursor : 0),
        static_cast<unsigned long long>(file_offset),
        queue_retries,
        shim_handle_path_for_log(handle));
}

void log_read_miss_pressure_authority_fail(const char* wait_phase,
                                           TachyonHandle* handle,
                                           Page* page,
                                           uint32_t page_offset,
                                           uint32_t meta_offset,
                                           const PressureAuthoritySnapshot& authority_snapshot,
                                           int authority_errno) {
    const uint64_t file_offset = page ? static_cast<uint64_t>(page->file_offset) : 0;
    std::fprintf(
        stderr,
        "[Shim][ReadMissWait] event=authority_fail wait_phase=%s episode_id=%llu owner=%s authority_phase=%s terminal_outcome=%s terminal_errno=%d authority_errno=%d original_failure_errno=%d original_failure_class=%u original_failure_signature=%llu page_offset=%u meta_offset=%u cursor=%zu file_offset=%llu path=%s\n",
        wait_phase ? wait_phase : "<null>",
        static_cast<unsigned long long>(authority_snapshot.episode_id),
        pressure_authority_owner_to_cstr(authority_snapshot.owner),
        pressure_authority_phase_to_cstr(authority_snapshot.phase),
        pressure_authority_terminal_outcome_to_cstr(authority_snapshot.terminal_outcome),
        authority_snapshot.terminal_errno,
        authority_errno,
        authority_snapshot.original_failure_errno,
        authority_snapshot.original_failure_class,
        static_cast<unsigned long long>(authority_snapshot.original_failure_signature),
        page_offset,
        meta_offset,
        static_cast<size_t>(handle ? handle->cursor : 0),
        static_cast<unsigned long long>(file_offset),
        shim_handle_path_for_log(handle));
}

void log_sync_wait_timeout(const char* wait_name,
                           TachyonHandle* handle,
                           uint64_t timeout_ms,
                           uint64_t waited_ms,
                           uint32_t req_seq,
                           uint32_t ack_seq,
                           SharedMemoryState shm_state,
                           uint64_t current_session_id) {
    std::fprintf(stderr,
                 "[Shim][SyncWait] event=timeout wait=%s timeout_ms=%llu waited_ms=%llu "
                 "req_seq=%u ack_seq=%u shm_state=%s handle_session_id=%llu "
                 "shm_session_id=%llu path=%s\n",
                 wait_name ? wait_name : "<null>",
                 static_cast<unsigned long long>(timeout_ms),
                 static_cast<unsigned long long>(waited_ms),
                 req_seq,
                 ack_seq,
                 shared_memory_state_to_cstr(shm_state),
                 static_cast<unsigned long long>(handle ? handle->session_id : 0),
                 static_cast<unsigned long long>(current_session_id),
                 shim_handle_path_for_log(handle));
}

extern "C++" const PerFileLockTuning::ResolvedPerFileLockTiming& shim_lock_timing() {
    return PerFileLockTuning::ShimRuntime();
}

extern "C++" void print_shim_lock_timing() {
    const auto& timing = shim_lock_timing();
    fprintf(stderr,
            "[Shim][PerFileLock] component=shim timeout_ms=%llu lease_ms=%llu source=%s\n",
            static_cast<unsigned long long>(PerFileLockTuning::ns_to_ms(timing.timeout_ns)),
            static_cast<unsigned long long>(PerFileLockTuning::ns_to_ms(timing.lease_ns)),
            PerFileLockTuning::timing_source_to_cstr(timing.source));
}

class ShimAllocatorLockGuard {
public:
    explicit ShimAllocatorLockGuard(SpinLock& lock) : lock_(lock) {
        lock_.lock();
        ++g_allocator_lock_depth;
    }

    ShimAllocatorLockGuard(const ShimAllocatorLockGuard&) = delete;
    ShimAllocatorLockGuard& operator=(const ShimAllocatorLockGuard&) = delete;

    ~ShimAllocatorLockGuard() {
        if (g_allocator_lock_depth > 0) {
            --g_allocator_lock_depth;
        }
        lock_.unlock();
    }

private:
    SpinLock& lock_;
};

bool verify_per_file_lock_order() {
    if (g_allocator_lock_depth == 0) {
        return true;
    }
    errno = EDEADLK;
    fprintf(stderr,
            "[Shim] Lock order violation: attempted to wait per-file lock while allocator_lock held.\n");
    return false;
}

bool resolve_meta_offset(TachyonShimContext& ctx, TachyonHandle* handle, uint32_t* out_meta_offset);
bool acquire_per_file_read_guard(PerFileRWLockTable* lock_table,
                                 TachyonHandle* handle,
                                 uint32_t meta_offset,
                                 PerFileReadGuard* out_guard);
bool acquire_per_file_write_guard(PerFileRWLockTable* lock_table,
                                  TachyonHandle* handle,
                                  uint32_t meta_offset,
                                  PerFileWriteGuard* out_guard);
bool wait_until_ready(TachyonShimContext& ctx);
bool wait_for_backpressure_gate_open(TachyonShimContext& ctx);
void unpin_page_for_io(Page* page);

uint32_t get_page_for_cursor(TachyonHandle* handle,
                             bool allocate_if_missing,
                             Page** out_page,
                             size_t* out_offset_in_page);
uint32_t try_get_page_for_cursor(TachyonHandle* handle,
                                 bool allocate_if_missing,
                                 Page** out_page,
                                 size_t* out_offset_in_page,
                                 bool* out_allocation_failed);
bool trigger_read_miss_and_wait(TachyonHandle* handle,
                                Page* page,
                                uint32_t page_offset,
                                uint32_t meta_offset);

uint64_t shim_bounded_retry_timeout_ms() {
    const char* raw = std::getenv("TACHYON_BP_WAIT_TIMEOUT_MS");
    if (!raw || raw[0] == '\0') {
        return std::max<uint64_t>(kDefaultBackpressureWaitTimeoutMs, 1ULL);
    }

    errno = 0;
    char* end = nullptr;
    const unsigned long long parsed = std::strtoull(raw, &end, 10);
    if (errno != 0 || !end || *end != '\0') {
        errno = 0;
        return std::max<uint64_t>(kDefaultBackpressureWaitTimeoutMs, 1ULL);
    }
    return std::max<uint64_t>(static_cast<uint64_t>(parsed), 1ULL);
}

bool shim_retry_budget_exhausted(const char* event_name,
                                 int retry_count,
                                 const std::chrono::steady_clock::time_point& start,
                                 uint64_t timeout_ms) {
    const auto now = std::chrono::steady_clock::now();
    if (now - start < std::chrono::milliseconds(timeout_ms)) {
        return false;
    }

    std::fprintf(stderr,
                 "[Shim][Backpressure] event=%s retry_count=%d wait_timeout_ms=%llu classification=transport_retry retry_errno=%d action=fail_wait\n",
                 event_name,
                 retry_count,
                 static_cast<unsigned long long>(timeout_ms),
                 EAGAIN);
    errno = EAGAIN;
    return true;
}

bool wait_for_page_reclaim_retry(TachyonShimContext& ctx,
                                 int retry_count,
                                 const char* event_name,
                                 const std::chrono::steady_clock::time_point& start) {
    if (!wait_for_backpressure_gate_open(ctx)) {
        return false;
    }

    const uint64_t timeout_ms = shim_bounded_retry_timeout_ms();
    if (shim_retry_budget_exhausted(event_name, retry_count, start, timeout_ms)) {
        return false;
    }

    if (retry_count % 200 == 0) {
        fprintf(stderr, "[Tachyon-Shim] Memory Pool Full! Blocking application to wait for reclaim...\n");
    }
    std::this_thread::sleep_for(std::chrono::milliseconds(10));
    return true;
}

uint64_t shim_last_committed_file_size(const FileMeta* meta) {
    if (!meta) {
        return 0;
    }
    return meta->file_crc32_file_size.load(std::memory_order_acquire);
}

bool shim_has_no_committed_file_baseline(const FileMeta* meta) {
    if (!meta) {
        return true;
    }
    if (meta->local_visible_generation.load(std::memory_order_acquire) != 0) {
        return false;
    }
    return shim_last_committed_file_size(meta) == 0;
}

bool buffer_is_all_zero(const char* buf, size_t len) {
    if (!buf) {
        return false;
    }
    for (size_t i = 0; i < len; ++i) {
        if (buf[i] != '\0') {
            return false;
        }
    }
    return true;
}

bool shim_missing_page_maps_to_implicit_zeros(const FileMeta* meta,
                                              uint64_t page_file_offset) {
    if (!meta) {
        return true;
    }
    if (!is_unknown_remote_file_size(meta->file_size) &&
        page_file_offset >= meta->file_size) {
        return true;
    }

    const uint64_t committed_file_size = shim_last_committed_file_size(meta);
    if (committed_file_size > 0) {
        return page_file_offset >= committed_file_size;
    }

    return shim_has_no_committed_file_baseline(meta);
}

bool shim_can_skip_sparse_zero_write(const FileMeta* meta,
                                     uint64_t page_file_offset,
                                     const char* buf,
                                     size_t len) {
    return len > 0 &&
           shim_missing_page_maps_to_implicit_zeros(meta, page_file_offset) &&
           buffer_is_all_zero(buf, len);
}

bool shim_push_ring_event_bounded(TachyonShimContext& ctx,
                                  ManifestEventType event_type,
                                  uint32_t arg0,
                                  uint32_t arg1,
                                  const char* event_name) {
    const auto start = std::chrono::steady_clock::now();
    const uint64_t timeout_ms = shim_bounded_retry_timeout_ms();
    int retries = 0;
    while (!ctx.sb->ring_buffer.push(event_type, arg0, arg1)) {
        if (shim_retry_budget_exhausted(event_name, retries, start, timeout_ms)) {
            return false;
        }
        if (++retries % 100 == 0) {
            std::this_thread::yield();
        } else {
            std::this_thread::sleep_for(std::chrono::microseconds(100));
        }
    }
    return true;
}

bool resolve_readonly_meta_presence(TachyonShimContext& ctx, FileMeta* meta) {
    if (!meta) {
        errno = ENOENT;
        return false;
    }

    if (!is_unknown_remote_file_size(meta->file_size)) {
        return true;
    }

    TachyonHandle probe_handle(meta, ctx.sb->session_id.load(std::memory_order_acquire));
    uint32_t meta_offset = TachyonConfig::NULL_OFFSET;
    if (!resolve_meta_offset(ctx, &probe_handle, &meta_offset)) {
        return false;
    }

    PerFileRWLockTable lock_table(ctx.shm->get_base());
    int allocation_retry_count = 0;
    const auto retry_start = std::chrono::steady_clock::now();
    while (true) {
        PerFileReadGuard read_guard;
        if (!acquire_per_file_read_guard(&lock_table, &probe_handle, meta_offset, &read_guard)) {
            return false;
        }

        if (!is_unknown_remote_file_size(meta->file_size)) {
            return true;
        }

        Page* page = nullptr;
        size_t offset_in_page = 0;
        bool allocation_failed = false;
        const uint32_t page_addr = try_get_page_for_cursor(
            &probe_handle,
            true,
            &page,
            &offset_in_page,
            &allocation_failed);
        if (page_addr != TachyonConfig::NULL_OFFSET && page) {
            read_guard.release();
            const bool ok = trigger_read_miss_and_wait(&probe_handle, page, page_addr, meta_offset);
            unpin_page_for_io(page);
            if (ok) {
                return true;
            }
            if (errno == EAGAIN) {
                errno = ENOENT;
            }
            return false;
        }

        read_guard.release();
        if (!allocation_failed) {
            errno = ENOMEM;
            return false;
        }
        if (!wait_for_page_reclaim_retry(ctx,
                                         allocation_retry_count,
                                         "readonly_probe_reclaim_retry",
                                         retry_start)) {
            return false;
        }
        allocation_retry_count += 1;
    }
}

void rollback_readonly_registration(TachyonShimContext& ctx, FileMeta* meta) {
    if (!meta || !meta->is_valid) {
        return;
    }

    if (meta->first_page_offset != TachyonConfig::NULL_OFFSET) {
        ctx.allocator->deallocate_chain(meta->first_page_offset);
    }
    shim_clear_pending_local_wal_for_meta(meta);
    meta->first_page_offset = TachyonConfig::NULL_OFFSET;
    meta->last_page_offset = TachyonConfig::NULL_OFFSET;
    meta->file_size = 0;
    reset_file_remote_debt_state(meta);
    invalidate_file_crc32_metadata(meta);
    ctx.registry->release_file(meta);
}

bool unlink_tachyon_path(const char* pathname) {
    auto& ctx = TachyonShimContext::Get();
    if (!ctx.ready) {
        errno = ENOENT;
        return false;
    }

    if (!wait_until_ready(ctx)) {
        return false;
    }

    const char* normalized_path = canonical_tachyon_path(pathname);
    FileMeta* meta = ctx.registry->find(normalized_path);
    if (!meta) {
        mark_path_tombstoned(normalized_path);
        return true;
    }

    TachyonHandle handle(meta, ctx.sb->session_id.load(std::memory_order_acquire));
    uint32_t meta_offset = TachyonConfig::NULL_OFFSET;
    if (!resolve_meta_offset(ctx, &handle, &meta_offset)) {
        return false;
    }

    PerFileRWLockTable lock_table(ctx.shm->get_base());
    PerFileWriteGuard write_guard;
    if (!acquire_per_file_write_guard(&lock_table, &handle, meta_offset, &write_guard)) {
        return false;
    }

    rollback_readonly_registration(ctx, meta);
    mark_path_tombstoned(normalized_path);
    return true;
}

bool resolve_meta_offset(TachyonShimContext& ctx, TachyonHandle* handle, uint32_t* out_meta_offset) {
    if (!out_meta_offset || !handle || !handle->meta || !ctx.shm) {
        errno = EIO;
        return false;
    }

    const size_t raw_offset = ctx.shm->get_offset(handle->meta);
    if (raw_offset == TachyonConfig::NULL_OFFSET ||
        raw_offset > static_cast<size_t>(std::numeric_limits<uint32_t>::max())) {
        errno = EOVERFLOW;
        return false;
    }

    *out_meta_offset = static_cast<uint32_t>(raw_offset);
    return true;
}

bool acquire_per_file_read_guard(PerFileRWLockTable* lock_table,
                                 TachyonHandle* handle,
                                 uint32_t meta_offset,
                                 PerFileReadGuard* out_guard) {
    if (!lock_table || !handle || !out_guard) {
        errno = EIO;
        return false;
    }
    if (!verify_per_file_lock_order()) {
        return false;
    }
    if (lock_table->try_acquire_read(meta_offset,
                                     handle->session_id,
                                     shim_lock_timing().timeout_ns,
                                     out_guard)) {
        return true;
    }
    errno = ETIMEDOUT;
    return false;
}

bool acquire_per_file_write_guard(PerFileRWLockTable* lock_table,
                                  TachyonHandle* handle,
                                  uint32_t meta_offset,
                                  PerFileWriteGuard* out_guard) {
    if (!lock_table || !handle || !out_guard) {
        errno = EIO;
        return false;
    }
    if (!verify_per_file_lock_order()) {
        return false;
    }
    if (lock_table->try_acquire_write(meta_offset,
                                      shim_lock_owner_session_id(handle),
                                      shim_lock_timing().timeout_ns,
                                      shim_lock_timing().lease_ns,
                                      out_guard)) {
        return true;
    }
    errno = ETIMEDOUT;
    return false;
}

bool parse_env_u32(const char* env_name, uint32_t* out_value) {
    if (!env_name || !out_value) {
        return false;
    }

    const char* raw = std::getenv(env_name);
    if (!raw || raw[0] == '\0') {
        return false;
    }

    errno = 0;
    char* end = nullptr;
    const unsigned long long parsed = std::strtoull(raw, &end, 10);
    if (errno != 0 || !end || *end != '\0' ||
        parsed > static_cast<unsigned long long>(std::numeric_limits<uint32_t>::max())) {
        fprintf(stderr,
                "[Shim][Backpressure] event=invalid_config key=%s raw=%s\n",
                env_name,
                raw);
        return false;
    }

    *out_value = static_cast<uint32_t>(parsed);
    return true;
}

uint64_t parse_env_u64_or_default(const char* env_name, uint64_t default_value) {
    if (!env_name) {
        return default_value;
    }

    const char* raw = std::getenv(env_name);
    if (!raw || raw[0] == '\0') {
        return default_value;
    }

    errno = 0;
    char* end = nullptr;
    const unsigned long long parsed = std::strtoull(raw, &end, 10);
    if (errno != 0 || !end || *end != '\0') {
        fprintf(stderr,
                "[Shim][Backpressure] event=invalid_config key=%s raw=%s using_default=%llu\n",
                env_name,
                raw,
                static_cast<unsigned long long>(default_value));
        return default_value;
    }
    return static_cast<uint64_t>(parsed);
}

uint64_t parse_shim_wait_timeout_ms_or_default(const char* env_name, uint64_t default_value) {
    if (!env_name) {
        return default_value;
    }

    const char* raw = std::getenv(env_name);
    if (!raw || raw[0] == '\0') {
        return default_value;
    }

    errno = 0;
    char* end = nullptr;
    const unsigned long long parsed = std::strtoull(raw, &end, 10);
    if (errno != 0 || !end || *end != '\0') {
        std::fprintf(stderr,
                     "[Shim][Wait] event=invalid_config key=%s raw=%s using_default=%llu\n",
                     env_name,
                     raw,
                     static_cast<unsigned long long>(default_value));
        return default_value;
    }
    return static_cast<uint64_t>(parsed);
}

struct ShimWaitEnvConfig {
    uint64_t read_miss_timeout_ms = kDefaultShimReadMissWaitTimeoutMs;
    uint64_t sync_wait_timeout_ms = kDefaultShimSyncWaitTimeoutMs;
};

extern "C++" const ShimWaitEnvConfig& get_shim_wait_env_config() {
    static const ShimWaitEnvConfig config = []() {
        ShimWaitEnvConfig cfg;
        cfg.read_miss_timeout_ms = parse_shim_wait_timeout_ms_or_default(
            "TACHYON_SHIM_READ_MISS_TIMEOUT_MS",
            kDefaultShimReadMissWaitTimeoutMs);
        cfg.sync_wait_timeout_ms = parse_shim_wait_timeout_ms_or_default(
            "TACHYON_SHIM_SYNC_WAIT_TIMEOUT_MS",
            kDefaultShimSyncWaitTimeoutMs);
        std::fprintf(stderr,
                     "[Shim][Wait] event=config read_miss_timeout_ms=%llu sync_wait_timeout_ms=%llu\n",
                     static_cast<unsigned long long>(cfg.read_miss_timeout_ms),
                     static_cast<unsigned long long>(cfg.sync_wait_timeout_ms));
        return cfg;
    }();
    return config;
}

struct ShimBackpressureEnvConfig {
    enum class Mode {
        AUTO,
        OFF,
    };

    Mode mode = Mode::AUTO;
    bool has_explicit_watermarks = false;
    uint32_t explicit_high_watermark_pages = 0;
    uint32_t explicit_low_watermark_pages = 0;
    double liveness_target_free_ratio_pct = 35.0;
    uint64_t wait_timeout_ms = kDefaultBackpressureWaitTimeoutMs;
    const char* mode_source = "default_auto";
};

constexpr double kDefaultLivenessTargetFreeRatioPct = 35.0;

double parse_env_double_or_default(const char* env_name, double default_value) {
    if (!env_name) {
        return default_value;
    }

    const char* raw = std::getenv(env_name);
    if (!raw || raw[0] == '\0') {
        return default_value;
    }

    errno = 0;
    char* end = nullptr;
    const double parsed = std::strtod(raw, &end);
    if (errno != 0 || !end || *end != '\0' || !std::isfinite(parsed)) {
        std::fprintf(stderr,
                     "[Shim][Backpressure] event=invalid_config key=%s raw=%s using_default=%.3f\n",
                     env_name,
                     raw,
                     default_value);
        return default_value;
    }

    return parsed;
}

extern "C++" const ShimBackpressureEnvConfig& get_shim_backpressure_env_config() {
    static const ShimBackpressureEnvConfig config = []() {
        ShimBackpressureEnvConfig cfg;
        cfg.wait_timeout_ms =
            parse_env_u64_or_default("TACHYON_BP_WAIT_TIMEOUT_MS", kDefaultBackpressureWaitTimeoutMs);
        cfg.liveness_target_free_ratio_pct =
            parse_env_double_or_default("TACHYON_EVICTION_TARGET_FREE_RATIO_PCT",
                                        kDefaultLivenessTargetFreeRatioPct);

        const char* raw_mode = std::getenv("TACHYON_BP_MODE");
        if (raw_mode && raw_mode[0] != '\0') {
            if (std::strcmp(raw_mode, "auto") == 0) {
                cfg.mode = ShimBackpressureEnvConfig::Mode::AUTO;
                cfg.mode_source = "env_auto";
            } else if (std::strcmp(raw_mode, "off") == 0) {
                cfg.mode = ShimBackpressureEnvConfig::Mode::OFF;
                cfg.mode_source = "env_off";
            } else {
                std::fprintf(stderr,
                             "[Shim][Backpressure] event=invalid_config key=TACHYON_BP_MODE raw=%s using_default=auto\n",
                             raw_mode);
                cfg.mode_source = "invalid_env_default_auto";
            }
        }

        uint32_t high_pages = 0;
        uint32_t low_pages = 0;
        const bool has_high = parse_env_u32("TACHYON_BP_HIGH_PAGES", &high_pages);
        const bool has_low = parse_env_u32("TACHYON_BP_LOW_PAGES", &low_pages);

        if (has_high && has_low) {
            cfg.has_explicit_watermarks = true;
            cfg.explicit_high_watermark_pages = high_pages;
            cfg.explicit_low_watermark_pages = low_pages;
        } else if (has_high || has_low) {
            fprintf(stderr,
                    "[Shim][Backpressure] event=partial_config_ignored requires_high_and_low=1\n");
        }

        return cfg;
    }();
    return config;
}

struct ResolvedShimBackpressureConfig {
    bool enabled = false;
    uint32_t high_watermark_pages = 0;
    uint32_t low_watermark_pages = 0;
    const char* watermarks_source = "disabled";
};

uint32_t clamp_backpressure_watermark(uint32_t total_pages, uint32_t desired_pages) {
    if (total_pages == 0) {
        return 0;
    }
    return std::min(std::max<uint32_t>(desired_pages, 1U), total_pages);
}

uint32_t compute_liveness_target_free_pages(uint32_t total_pages, double target_free_ratio_pct) {
    if (total_pages == 0) {
        return 0;
    }

    const double clamped_ratio_pct = std::clamp(target_free_ratio_pct, 0.0, 100.0);
    const double target_pages_double =
        (static_cast<double>(total_pages) * clamped_ratio_pct) / 100.0;
    const uint32_t target_free_pages = std::max<uint32_t>(
        1U,
        static_cast<uint32_t>(target_pages_double));
    return std::min<uint32_t>(target_free_pages, total_pages);
}

uint32_t compute_critical_liveness_watermark_pages(uint32_t total_pages,
                                                   double target_free_ratio_pct) {
    if (total_pages == 0) {
        return 0;
    }

    const uint32_t target_free_pages =
        compute_liveness_target_free_pages(total_pages, target_free_ratio_pct);
    if (target_free_pages >= total_pages) {
        return 1;
    }

    return clamp_backpressure_watermark(total_pages, total_pages - target_free_pages + 1U);
}

ResolvedShimBackpressureConfig resolve_shim_backpressure_config_from_env(
    uint32_t total_pages,
    const char* persistence_mode,
    const ShimBackpressureEnvConfig& env_cfg) {
    ResolvedShimBackpressureConfig resolved;
    if (total_pages == 0) {
        resolved.watermarks_source = "empty_pool";
        return resolved;
    }

    if (env_cfg.mode == ShimBackpressureEnvConfig::Mode::OFF) {
        const uint32_t critical_watermark_pages = compute_critical_liveness_watermark_pages(
            total_pages,
            env_cfg.liveness_target_free_ratio_pct);
        resolved.enabled = true;
        resolved.high_watermark_pages = critical_watermark_pages;
        resolved.low_watermark_pages = critical_watermark_pages;
        resolved.watermarks_source = "mode_off_liveness_floor";
        return resolved;
    }

    uint32_t high_pages = 0;
    uint32_t low_pages = 0;
    if (env_cfg.has_explicit_watermarks) {
        high_pages = clamp_backpressure_watermark(total_pages, env_cfg.explicit_high_watermark_pages);
        low_pages = clamp_backpressure_watermark(total_pages, env_cfg.explicit_low_watermark_pages);
        resolved.watermarks_source = "explicit_env";
    } else if (persistence_mode && std::strcmp(persistence_mode, "shm_only") != 0) {
        // Align shim auto mode with the longtest >SHM defaults so persistence runs
        // reserve enough headroom for read-miss refill instead of throttling at ~95% usage.
        high_pages = (total_pages * 85U) / 100U;
        low_pages = (total_pages * 70U) / 100U;
        high_pages = clamp_backpressure_watermark(total_pages, high_pages);
        low_pages = clamp_backpressure_watermark(total_pages, low_pages);
        resolved.watermarks_source = "auto_persistence";
    } else {
        resolved.watermarks_source = "auto_shm_only_disabled";
        return resolved;
    }

    if (low_pages > high_pages) {
        low_pages = high_pages;
        std::fprintf(stderr,
                     "[Shim][Backpressure] event=clamp_low_watermark source=%s high_pages=%u low_pages=%u total_pages=%u\n",
                     resolved.watermarks_source,
                     high_pages,
                     low_pages,
                     total_pages);
    }

    resolved.enabled = true;
    resolved.high_watermark_pages = high_pages;
    resolved.low_watermark_pages = low_pages;
    return resolved;
}

extern "C++" ResolvedShimBackpressureConfig resolve_shim_backpressure_config(TachyonShimContext& ctx) {
    ResolvedShimBackpressureConfig resolved;
    if (!ctx.sb) {
        return resolved;
    }

    const ShimBackpressureEnvConfig& env_cfg = get_shim_backpressure_env_config();

    const uint32_t total_pages = ctx.sb->total_pages;
    return resolve_shim_backpressure_config_from_env(total_pages,
                                                     TachyonConfig::Get().persistence_mode.c_str(),
                                                     env_cfg);
}

extern "C++" uint32_t read_used_pages_from_superblock_with_allocator_lock(SuperBlock* sb) {
    if (!sb) {
        return 0;
    }
    ShimAllocatorLockGuard guard(sb->allocator_lock);
    return sb->used_pages;
}

extern "C++" uint32_t read_used_pages_with_allocator_lock(TachyonShimContext& ctx) {
    return read_used_pages_from_superblock_with_allocator_lock(ctx.sb);
}

void maybe_apply_backpressure_env_config(TachyonShimContext& ctx) {
    if (!ctx.sb) {
        return;
    }

    static std::once_flag apply_once;
    std::call_once(apply_once, [&ctx]() {
        const ShimBackpressureEnvConfig& env_cfg = get_shim_backpressure_env_config();
        const ResolvedShimBackpressureConfig resolved = resolve_shim_backpressure_config(ctx);
        const uint32_t total_pages = ctx.sb->total_pages;
        if (!resolved.enabled) {
            ctx.sb->backpressure_high_watermark_pages.store(total_pages, std::memory_order_release);
            ctx.sb->backpressure_low_watermark_pages.store(total_pages, std::memory_order_release);
            ctx.sb->backpressure_gate_state.store(BackpressureGateState::DISABLED, std::memory_order_release);
            const uint32_t wakeup_seq = notify_backpressure_waiters(ctx.sb);
            std::fprintf(stderr,
                         "[Shim][Backpressure] event=config_disabled mode_source=%s watermarks_source=%s wait_timeout_ms=%llu "
                         "persistence_mode=%s total_pages=%u wakeup_seq=%u gate_state=%s\n",
                         env_cfg.mode_source,
                         resolved.watermarks_source,
                         static_cast<unsigned long long>(env_cfg.wait_timeout_ms),
                         TachyonConfig::Get().persistence_mode.c_str(),
                         total_pages,
                         wakeup_seq,
                         backpressure_gate_state_to_cstr(BackpressureGateState::DISABLED));
            return;
        }

        ctx.sb->backpressure_high_watermark_pages.store(resolved.high_watermark_pages,
                                                        std::memory_order_release);
        ctx.sb->backpressure_low_watermark_pages.store(resolved.low_watermark_pages,
                                                       std::memory_order_release);

        const uint32_t used_pages = read_used_pages_with_allocator_lock(ctx);
        const BackpressureGateState initial_gate_state =
            used_pages >= resolved.high_watermark_pages ? BackpressureGateState::THROTTLED
                                                        : BackpressureGateState::OPEN;
        ctx.sb->backpressure_gate_state.store(initial_gate_state, std::memory_order_release);

        std::fprintf(stderr,
                     "[Shim][Backpressure] event=config mode_source=%s watermarks_source=%s high_pages=%u low_pages=%u total_pages=%u "
                     "wait_timeout_ms=%llu gate_state=%s persistence_mode=%s\n",
                     env_cfg.mode_source,
                     resolved.watermarks_source,
                     resolved.high_watermark_pages,
                     resolved.low_watermark_pages,
                     ctx.sb->total_pages,
                     static_cast<unsigned long long>(env_cfg.wait_timeout_ms),
                     backpressure_gate_state_to_cstr(initial_gate_state),
                     TachyonConfig::Get().persistence_mode.c_str());
    });
}

bool handle_wait_budget_exhausted_without_terminal_outcome(uint32_t used_pages,
                                                           const BackpressureSnapshot& snapshot,
                                                           const PressureAuthoritySnapshot* authority_snapshot,
                                                           BackpressureGateState observed_state,
                                                           uint64_t wait_timeout_ms) {
    const bool worker_throttle_lease_active =
        authority_snapshot &&
        authority_snapshot->owner == PressureAuthorityOwner::WORKER &&
        authority_snapshot->phase == PressureAuthorityPhase::THROTTLED &&
        authority_snapshot->terminal_outcome == PressureAuthorityTerminalOutcome::NONE &&
        authority_snapshot->lease_deadline_ns != 0 &&
        shim_pressure_authority_now_ns() < authority_snapshot->lease_deadline_ns;
    if (worker_throttle_lease_active) {
        std::fprintf(stderr,
                     "[Shim][Backpressure] event=wait_budget_exhausted_continue used_pages=%u high_pages=%u low_pages=%u "
                     "wait_timeout_ms=%llu gate_state=%s owner=%s authority_phase=%s episode_id=%llu lease_deadline_ns=%llu action=continue_wait\n",
                     used_pages,
                     snapshot.high_watermark_pages,
                     snapshot.low_watermark_pages,
                     static_cast<unsigned long long>(wait_timeout_ms),
                     backpressure_gate_state_to_cstr(observed_state),
                     pressure_authority_owner_to_cstr(authority_snapshot->owner),
                     pressure_authority_phase_to_cstr(authority_snapshot->phase),
                     static_cast<unsigned long long>(authority_snapshot->episode_id),
                     static_cast<unsigned long long>(authority_snapshot->lease_deadline_ns));
        return true;
    }

    errno = EAGAIN;
    std::fprintf(stderr,
                 "[Shim][Backpressure] event=wait_budget_exhausted used_pages=%u high_pages=%u low_pages=%u "
                 "wait_timeout_ms=%llu gate_state=%s classification=transport_retry retry_errno=%d action=fail_wait\n",
                 used_pages,
                 snapshot.high_watermark_pages,
                 snapshot.low_watermark_pages,
                 static_cast<unsigned long long>(wait_timeout_ms),
                 backpressure_gate_state_to_cstr(observed_state),
                 EAGAIN);
    return false;
}

using WaitForBackpressureReadUsedPagesFn = uint32_t (*)(void*);

extern "C++" uint32_t read_used_pages_from_context_arg(void* arg) {
    return arg ? read_used_pages_with_allocator_lock(*static_cast<TachyonShimContext*>(arg)) : 0;
}

extern "C++" uint32_t read_used_pages_from_value_arg(void* arg) {
    return arg ? *static_cast<uint32_t*>(arg) : 0;
}

extern "C++" bool wait_for_backpressure_gate_open_impl(
    SuperBlock* sb,
    uint64_t wait_timeout_ms,
    WaitForBackpressureReadUsedPagesFn read_used_pages_fn,
    void* read_used_pages_arg) {
    if (!sb) {
        return true;
    }

    const auto configured_wait_timeout =
        std::chrono::milliseconds(std::max<uint64_t>(wait_timeout_ms, 1ULL));
    auto deadline = std::chrono::steady_clock::now() + configured_wait_timeout;
    const auto wait_start = std::chrono::steady_clock::now();
    bool waited = false;
    uint64_t wakeup_count = 0;
    uint64_t timeout_count = 0;
    auto emit_wait_complete = [&](const char* outcome,
                                  const BackpressureSnapshot& final_snapshot,
                                  BackpressureGateState final_state) {
        if (!waited) {
            return;
        }
        const auto elapsed_ns = std::chrono::duration_cast<std::chrono::nanoseconds>(
            std::chrono::steady_clock::now() - wait_start);
        std::fprintf(stderr,
                     "[Shim][Backpressure] event=wait_complete outcome=%s duration_ns=%llu wakeups=%llu timeouts=%llu "
                     "final_gate_state=%s high_pages=%u low_pages=%u\n",
                     outcome ? outcome : "unknown",
                     static_cast<unsigned long long>(elapsed_ns.count()),
                     static_cast<unsigned long long>(wakeup_count),
                     static_cast<unsigned long long>(timeout_count),
                     backpressure_gate_state_to_cstr(final_state),
                     final_snapshot.high_watermark_pages,
                     final_snapshot.low_watermark_pages);
    };

    while (true) {
        const BackpressureSnapshot snapshot = read_backpressure_snapshot(sb);
        if (snapshot.gate_state == BackpressureGateState::DISABLED) {
            emit_wait_complete("disabled", snapshot, snapshot.gate_state);
            return true;
        }

        const PressureAuthoritySnapshot authority_state_snapshot =
            read_pressure_authority_snapshot(sb);
        PressureAuthoritySnapshot authority_snapshot{};
        int authority_errno = 0;
        const bool have_authority_terminal = shim_consume_pressure_authority_outcome(sb,
                                                                                      &authority_snapshot,
                                                                                      &authority_errno);
        const bool have_authority_open = have_authority_terminal &&
                                         authority_snapshot.terminal_outcome ==
                                             PressureAuthorityTerminalOutcome::OPEN;
        if (have_authority_terminal && !have_authority_open) {
            errno = authority_errno;
            fprintf(stderr,
                    "[Shim][Backpressure] event=authority_fail episode_id=%llu owner=%s phase=%s terminal_outcome=%s terminal_errno=%d original_failure_errno=%d original_failure_class=%u original_failure_signature=%llu\n",
                    static_cast<unsigned long long>(authority_snapshot.episode_id),
                    pressure_authority_owner_to_cstr(authority_snapshot.owner),
                    pressure_authority_phase_to_cstr(authority_snapshot.phase),
                    pressure_authority_terminal_outcome_to_cstr(
                        authority_snapshot.terminal_outcome),
                    authority_snapshot.terminal_errno,
                    authority_snapshot.original_failure_errno,
                    authority_snapshot.original_failure_class,
                    static_cast<unsigned long long>(
                        authority_snapshot.original_failure_signature));
            emit_wait_complete("authority_fail", snapshot, snapshot.gate_state);
            return false;
        }

        const uint32_t used_pages = read_used_pages_fn ? read_used_pages_fn(read_used_pages_arg) : 0;
        BackpressureGateState observed_state = snapshot.gate_state;
        BackpressureGateState desired_state = observed_state;

        if (observed_state == BackpressureGateState::OPEN &&
            used_pages >= snapshot.high_watermark_pages) {
            desired_state = BackpressureGateState::THROTTLED;
        } else if (observed_state == BackpressureGateState::THROTTLED &&
                   used_pages < snapshot.low_watermark_pages) {
            desired_state = BackpressureGateState::OPEN;
        }

        if (desired_state != observed_state) {
            if (sb->backpressure_gate_state.compare_exchange_strong(observed_state,
                                                                    desired_state,
                                                                    std::memory_order_acq_rel,
                                                                    std::memory_order_acquire)) {
                uint32_t wakeup_seq = read_backpressure_wakeup_seq(sb);
                if (desired_state == BackpressureGateState::OPEN) {
                    wakeup_seq = notify_backpressure_waiters(sb);
                }
                fprintf(stderr,
                        "[Shim][Backpressure] event=%s used_pages=%u high_pages=%u low_pages=%u wakeup_seq=%u gate_state=%s\n",
                        desired_state == BackpressureGateState::THROTTLED ? "enter_throttled"
                                                                          : "exit_throttled",
                        used_pages,
                        snapshot.high_watermark_pages,
                        snapshot.low_watermark_pages,
                        wakeup_seq,
                        backpressure_gate_state_to_cstr(desired_state));
            }
            continue;
        }

        if (have_authority_open) {
            if (observed_state == BackpressureGateState::OPEN) {
                fprintf(stderr,
                        "[Shim][Backpressure] event=authority_open episode_id=%llu owner=%s phase=%s terminal_outcome=%s used_pages=%u high_pages=%u low_pages=%u gate_state=%s\n",
                        static_cast<unsigned long long>(authority_snapshot.episode_id),
                        pressure_authority_owner_to_cstr(authority_snapshot.owner),
                        pressure_authority_phase_to_cstr(authority_snapshot.phase),
                        pressure_authority_terminal_outcome_to_cstr(
                            authority_snapshot.terminal_outcome),
                        used_pages,
                        snapshot.high_watermark_pages,
                        snapshot.low_watermark_pages,
                        backpressure_gate_state_to_cstr(observed_state));
                emit_wait_complete("authority_open", snapshot, observed_state);
                return true;
            }

            fprintf(stderr,
                    "[Shim][Backpressure] event=authority_open_recheck_retry episode_id=%llu owner=%s phase=%s terminal_outcome=%s used_pages=%u high_pages=%u low_pages=%u gate_state=%s\n",
                    static_cast<unsigned long long>(authority_snapshot.episode_id),
                    pressure_authority_owner_to_cstr(authority_snapshot.owner),
                    pressure_authority_phase_to_cstr(authority_snapshot.phase),
                    pressure_authority_terminal_outcome_to_cstr(
                        authority_snapshot.terminal_outcome),
                    used_pages,
                    snapshot.high_watermark_pages,
                    snapshot.low_watermark_pages,
                    backpressure_gate_state_to_cstr(observed_state));
        }

        if (observed_state == BackpressureGateState::OPEN) {
            emit_wait_complete("open", snapshot, observed_state);
            return true;
        }

        waited = true;

        if (std::chrono::steady_clock::now() >= deadline) {
            ++timeout_count;
            if (!handle_wait_budget_exhausted_without_terminal_outcome(used_pages,
                                                                       snapshot,
                                                                       &authority_state_snapshot,
                                                                       observed_state,
                                                                       wait_timeout_ms)) {
                emit_wait_complete("timeout_fail", snapshot, observed_state);
                return false;
            }
            deadline = std::chrono::steady_clock::now() + configured_wait_timeout;
        }

        const auto now = std::chrono::steady_clock::now();
        const auto remaining = deadline - now;
        const auto wait_budget =
            std::min(std::chrono::duration_cast<std::chrono::milliseconds>(remaining),
                     std::chrono::milliseconds(5));
        const uint32_t observed_wakeup_seq = read_backpressure_wakeup_seq(sb);
        if (wait_for_backpressure_wakeup(sb, observed_wakeup_seq, wait_budget)) {
            ++wakeup_count;
            const uint32_t new_wakeup_seq = read_backpressure_wakeup_seq(sb);
            fprintf(stderr,
                    "[Shim][Backpressure] event=wakeup used_pages=%u high_pages=%u low_pages=%u wakeup_seq=%u gate_state=%s\n",
                    used_pages,
                    snapshot.high_watermark_pages,
                    snapshot.low_watermark_pages,
                    new_wakeup_seq,
                    backpressure_gate_state_to_cstr(observed_state));
        }
    }
}

bool wait_for_backpressure_gate_open(TachyonShimContext& ctx) {
    if (!ctx.sb) {
        return true;
    }

    maybe_apply_backpressure_env_config(ctx);
    const ShimBackpressureEnvConfig& env_cfg = get_shim_backpressure_env_config();
    return wait_for_backpressure_gate_open_impl(ctx.sb,
                                                env_cfg.wait_timeout_ms,
                                                read_used_pages_from_context_arg,
                                                &ctx);
}

extern "C" bool tachyon_test_handle_wait_budget_exhausted_without_terminal_outcome(int* out_errno) {
    errno = 0;
    const BackpressureSnapshot snapshot{
        .high_watermark_pages = 100,
        .low_watermark_pages = 80,
        .gate_state = BackpressureGateState::THROTTLED,
    };
    const bool retryable_without_terminal_outcome =
        handle_wait_budget_exhausted_without_terminal_outcome(100,
                                                              snapshot,
                                                              nullptr,
                                                              BackpressureGateState::THROTTLED,
                                                              3000);
    if (out_errno) {
        *out_errno = errno;
    }
    return retryable_without_terminal_outcome;
}

extern "C" bool tachyon_test_wait_for_backpressure_gate_open(SuperBlock* sb,
                                                              uint32_t used_pages,
                                                              uint64_t wait_timeout_ms,
                                                              int* out_errno) {
    errno = 0;
    const bool gate_open = wait_for_backpressure_gate_open_impl(sb,
                                                                wait_timeout_ms,
                                                                read_used_pages_from_value_arg,
                                                                &used_pages);
    if (out_errno) {
        *out_errno = errno;
    }
    return gate_open;
}

extern "C" bool tachyon_test_resolve_shim_backpressure_mode(uint32_t total_pages,
                                                             const char* persistence_mode,
                                                             bool mode_off,
                                                             bool has_explicit_watermarks,
                                                             uint32_t explicit_high_pages,
                                                             uint32_t explicit_low_pages,
                                                             double liveness_target_free_ratio_pct,
                                                             int* out_enabled,
                                                             uint32_t* out_high_pages,
                                                             uint32_t* out_low_pages) {
    if (!out_enabled || !out_high_pages || !out_low_pages) {
        return false;
    }

    const ShimBackpressureEnvConfig env_cfg{
        .mode = mode_off ? ShimBackpressureEnvConfig::Mode::OFF
                         : ShimBackpressureEnvConfig::Mode::AUTO,
        .has_explicit_watermarks = has_explicit_watermarks,
        .explicit_high_watermark_pages = explicit_high_pages,
        .explicit_low_watermark_pages = explicit_low_pages,
        .liveness_target_free_ratio_pct = liveness_target_free_ratio_pct,
        .wait_timeout_ms = kDefaultBackpressureWaitTimeoutMs,
        .mode_source = mode_off ? "test_off" : "test_auto",
    };

    const ResolvedShimBackpressureConfig resolved = resolve_shim_backpressure_config_from_env(
        total_pages,
        persistence_mode,
        env_cfg);
    *out_enabled = resolved.enabled ? 1 : 0;
    *out_high_pages = resolved.high_watermark_pages;
    *out_low_pages = resolved.low_watermark_pages;
    return true;
}

extern "C" bool tachyon_test_missing_page_maps_to_implicit_zeros(FileMeta* meta,
                                                                  uint64_t page_file_offset) {
    return shim_missing_page_maps_to_implicit_zeros(meta, page_file_offset);
}
} // namespace

bool wait_until_ready(TachyonShimContext& ctx) {
    if (!ctx.sb) return true;

    auto state = ctx.sb->state.load(std::memory_order_acquire);
    while (state != SharedMemoryState::READY) {
        if (state == SharedMemoryState::CORRUPTED) {
            uint32_t err = ctx.sb->last_error.load(std::memory_order_relaxed);
            fprintf(stderr, "[Shim] FATAL: System Corrupted! Error Code: %u\n", err);
            errno = ECONNREFUSED;
            return false;
        }
        std::this_thread::sleep_for(std::chrono::milliseconds(10));
        state = ctx.sb->state.load(std::memory_order_acquire);
    }

    return true;
}

FileMeta* find_or_register_readonly_meta(TachyonShimContext& ctx, const char* normalized_path) {
    if (is_path_tombstoned(normalized_path)) {
        errno = ENOENT;
        return nullptr;
    }

    FileMeta* meta = ctx.registry->find(normalized_path);
    bool created_unknown_sentinel = false;
    if (meta) {
        if (resolve_readonly_meta_presence(ctx, meta)) {
            return meta;
        }
        return nullptr;
    }

    // Preserve preload-budget lazy semantics, but immediately verify
    // existence so missing keys never become visible through access/stat/open.
    meta = ctx.registry->create_or_get(normalized_path);
    if (meta) {
        meta->file_size = kUnknownRemoteFileSize;
        meta->first_page_offset = TachyonConfig::NULL_OFFSET;
        meta->last_page_offset = TachyonConfig::NULL_OFFSET;
        invalidate_file_crc32_metadata(meta);
        created_unknown_sentinel = true;
    }

    if (!meta) {
        return nullptr;
    }

    if (!resolve_readonly_meta_presence(ctx, meta)) {
        if (created_unknown_sentinel) {
            rollback_readonly_registration(ctx, meta);
        }
        if (errno == 0) {
            errno = ENOENT;
        }
        return nullptr;
    }

    return meta;
}

TachyonHandle* open_tachyon_handle(const char* path,
                                   bool create_or_write_mode,
                                   bool append_mode,
                                   bool truncate_mode) {
    auto& ctx = TachyonShimContext::Get();
    if (!ctx.ready) {
        errno = EIO;
        return nullptr;
    }

    if (!wait_until_ready(ctx)) {
        return nullptr;
    }

    const uint64_t current_sid = ctx.sb->session_id.load(std::memory_order_acquire);
    const char* normalized_path = canonical_tachyon_path(path);
    if (create_or_write_mode) {
        clear_path_tombstoned(normalized_path);
    }

    FileMeta* meta = nullptr;
    if (create_or_write_mode) {
        meta = ctx.registry->create_or_get(normalized_path);
    } else {
        meta = find_or_register_readonly_meta(ctx, normalized_path);
    }

    if (!meta) {
        errno = create_or_write_mode ? EMFILE : ENOENT;
        return nullptr;
    }

    TachyonHandle* handle = new TachyonHandle(meta, current_sid);

    if (append_mode || truncate_mode) {
        uint32_t meta_offset = TachyonConfig::NULL_OFFSET;
        if (!resolve_meta_offset(ctx, handle, &meta_offset)) {
            delete handle;
            return nullptr;
        }

        PerFileRWLockTable lock_table(ctx.shm->get_base());
        if (truncate_mode) {
            PerFileWriteGuard write_guard;
            if (!acquire_per_file_write_guard(&lock_table, handle, meta_offset, &write_guard)) {
                delete handle;
                return nullptr;
            }

            if (append_mode) {
                handle->cursor = is_unknown_remote_file_size(meta->file_size) ? 0 : meta->file_size;
            }

            if (meta->first_page_offset != TachyonConfig::NULL_OFFSET) {
                ctx.allocator->deallocate_chain(meta->first_page_offset);
            }
            shim_clear_pending_local_wal_for_meta(meta);
            meta->first_page_offset = TachyonConfig::NULL_OFFSET;
            meta->last_page_offset = TachyonConfig::NULL_OFFSET;
            meta->file_size = 0;
            reset_file_remote_debt_state(meta);
            reset_file_crc32_metadata(meta);
            handle->cursor = 0;
        } else {
            PerFileReadGuard read_guard;
            if (!acquire_per_file_read_guard(&lock_table, handle, meta_offset, &read_guard)) {
                delete handle;
                return nullptr;
            }
            handle->cursor = meta->file_size;
        }
    }

    return handle;
}

bool open_flags_need_mode_arg(int flags) {
    if (flags & O_CREAT) return true;
#ifdef O_TMPFILE
    if ((flags & O_TMPFILE) == O_TMPFILE) return true;
#endif
    return false;
}

// ==========================================
// 4. I/O 核心逻辑实现
// ==========================================

inline void pin_page_for_io(Page* page) {
    page->pin_count.fetch_add(1, std::memory_order_acq_rel);
}

inline void unpin_page_for_io(Page* page) {
    const uint32_t prev = page->pin_count.fetch_sub(1, std::memory_order_acq_rel);
    if (prev == 0) {
        fprintf(stderr, "[Shim] CRITICAL: page pin_count underflow detected.\n");
#ifndef NDEBUG
        std::abort();
#endif
        page->pin_count.store(0, std::memory_order_relaxed);
    }
}

// 辅助：获取 Cursor 所在页的各种信息
// 返回: 当前页的 File Offset
// 注意：返回的 Page 已经被 pin，调用方必须在使用完成后 unpin。
uint32_t try_get_page_for_cursor(TachyonHandle* handle,
                                 bool allocate_if_missing,
                                 Page** out_page,
                                 size_t* out_offset_in_page,
                                 bool* out_allocation_failed) {
    auto& ctx = TachyonShimContext::Get();
    auto& config = TachyonConfig::Get();
    size_t page_size = config.page_size;

    if (out_page) {
        *out_page = nullptr;
    }
    if (out_allocation_failed) {
        *out_allocation_failed = false;
    }

    const uint64_t target_page_offset = (handle->cursor / page_size) * page_size;
    *out_offset_in_page = handle->cursor % page_size;

    bool allocation_failed = false;
    uint32_t selected_page_offset = TachyonConfig::NULL_OFFSET;
    Page* page_ptr = nullptr;

    {
        ShimAllocatorLockGuard guard(ctx.sb->allocator_lock);

        uint32_t prev_page_offset = TachyonConfig::NULL_OFFSET;
        uint32_t current_page_offset = handle->meta->first_page_offset;
        while (current_page_offset != TachyonConfig::NULL_OFFSET) {
            Page* current_page = static_cast<Page*>(ctx.get_ptr(current_page_offset));
            if (current_page->file_offset >= target_page_offset) {
                break;
            }
            prev_page_offset = current_page_offset;
            current_page_offset = current_page->next_offset;
        }

        if (current_page_offset != TachyonConfig::NULL_OFFSET) {
            Page* current_page = static_cast<Page*>(ctx.get_ptr(current_page_offset));
            if (current_page->file_offset == target_page_offset) {
                selected_page_offset = current_page_offset;
                page_ptr = current_page;
            }
        }

        if (!page_ptr) {
            if (!allocate_if_missing) {
                return TachyonConfig::NULL_OFFSET;
            }

            const uint32_t new_page_offset = ctx.allocator->allocate_under_lock();
            if (new_page_offset == TachyonConfig::NULL_OFFSET) {
                allocation_failed = true;
            } else {
                Page* new_page = static_cast<Page*>(ctx.get_ptr(new_page_offset));
                new_page->file_offset = target_page_offset;
                new_page->next_offset = current_page_offset;

                if (prev_page_offset == TachyonConfig::NULL_OFFSET) {
                    handle->meta->first_page_offset = new_page_offset;
                } else {
                    Page* prev_page = static_cast<Page*>(ctx.get_ptr(prev_page_offset));
                    prev_page->next_offset = new_page_offset;
                }

                if (current_page_offset == TachyonConfig::NULL_OFFSET ||
                    handle->meta->last_page_offset == TachyonConfig::NULL_OFFSET) {
                    handle->meta->last_page_offset = new_page_offset;
                }

                selected_page_offset = new_page_offset;
                page_ptr = new_page;
            }
        }

        if (!allocation_failed && selected_page_offset != TachyonConfig::NULL_OFFSET) {
            pin_page_for_io(page_ptr);
        }
    }

    if (out_allocation_failed) {
        *out_allocation_failed = allocation_failed;
    }
    if (!allocation_failed && selected_page_offset != TachyonConfig::NULL_OFFSET) {
        if (out_page) {
            *out_page = page_ptr;
        }
        return selected_page_offset;
    }

    if (allocate_if_missing && allocation_failed) {
        errno = ENOMEM;
    }
    return TachyonConfig::NULL_OFFSET;
}

uint32_t get_page_for_cursor(TachyonHandle* handle, bool allocate_if_missing, Page** out_page, size_t* out_offset_in_page) {
    auto& ctx = TachyonShimContext::Get();
    int retry_count = 0;
    const auto retry_start = std::chrono::steady_clock::now();
    while (true) {
        bool allocation_failed = false;
        const uint32_t page_offset = try_get_page_for_cursor(
            handle,
            allocate_if_missing,
            out_page,
            out_offset_in_page,
            &allocation_failed);
        if (page_offset != TachyonConfig::NULL_OFFSET || !allocate_if_missing || !allocation_failed) {
            return page_offset;
        }
        if (!wait_for_page_reclaim_retry(ctx,
                                         retry_count,
                                         "page_lookup_reclaim_retry",
                                         retry_start)) {
            return TachyonConfig::NULL_OFFSET;
        }
        retry_count += 1;
    }
}

// 触发缺页并阻塞等待
bool trigger_read_miss_and_wait(TachyonHandle* handle,
                                Page* page,
                                uint32_t page_offset,
                                uint32_t meta_offset) {
    auto& ctx = TachyonShimContext::Get();
    const auto& wait_cfg = get_shim_wait_env_config();
    const auto start = std::chrono::steady_clock::now();
    const auto deadline =
        start + std::chrono::milliseconds(wait_cfg.read_miss_timeout_ms);
    uint32_t queue_retries = 0;
    
    // 1. 设置 Page 元数据 (对齐到页边界)
    page->file_offset = (handle->cursor / TachyonConfig::Get().page_size) * TachyonConfig::Get().page_size;

    bool queued_read_miss = false;
    // 2. CAS 修改状态: ALLOCATED -> FETCHING
    PageState expected = PageState::ALLOCATED;
    if (page->state.compare_exchange_strong(expected, PageState::FETCHING, std::memory_order_acquire)) {
        queued_read_miss = true;
    } else if (expected == PageState::FETCHING) {
        // A speculative prefetch may already own FETCHING. Re-queue as an urgent demand miss so
        // the worker can prioritize actual application reads.
        queued_read_miss = true;
    }
    if (queued_read_miss) {
        // 推送事件: arg1=page, arg2=meta
        while (!ctx.sb->ring_buffer.push(kReadMissTransportEvent, page_offset, meta_offset)) {
            SharedMemoryState shm_state = SharedMemoryState::UNKNOWN;
            uint64_t current_session_id = 0;
            if (shim_wait_detect_connection_reset(handle, ctx, &shm_state, &current_session_id)) {
                errno = ECONNRESET;
                return false;
            }

            PressureAuthoritySnapshot authority_snapshot;
            int authority_errno = 0;
            if (shim_consume_read_miss_pressure_outcome(ctx.sb,
                                                        &authority_snapshot,
                                                        &authority_errno)) {
                errno = authority_errno;
                log_read_miss_pressure_authority_fail("queue_read_miss",
                                                      handle,
                                                      page,
                                                      page_offset,
                                                      meta_offset,
                                                      authority_snapshot,
                                                      authority_errno);
                return false;
            }

            const auto now = std::chrono::steady_clock::now();
            if (now >= deadline) {
                if (shim_wait_detect_connection_reset(handle, ctx, &shm_state, &current_session_id)) {
                    errno = ECONNRESET;
                    return false;
                }
                log_read_miss_wait_timeout("queue_read_miss",
                                           handle,
                                           page,
                                           wait_cfg.read_miss_timeout_ms,
                                           shim_elapsed_ms(start, now),
                                           page_offset,
                                           meta_offset,
                                           shm_state,
                                           current_session_id,
                                           queue_retries);
                errno = ETIMEDOUT;
                return false;
            }
            queue_retries += 1;
            std::this_thread::yield();
        }
        std::fprintf(stderr,
                     "[Shim][ReadMissWait] event=queue_read_miss timeout_ms=%llu page_offset=%u "
                     "meta_offset=%u cursor=%zu file_offset=%llu path=%s\n",
                     static_cast<unsigned long long>(wait_cfg.read_miss_timeout_ms),
                     page_offset,
                     meta_offset,
                     static_cast<size_t>(handle ? handle->cursor : 0),
                     static_cast<unsigned long long>(page->file_offset),
                     shim_handle_path_for_log(handle));
    }
    
    // 3. 自旋等待
    while (true) {
        PageState s = page->state.load(std::memory_order_acquire);
        int read_miss_errno = 0;
        bool page_ready = false;
        if (shim_consume_read_miss_worker_outcome(s, &read_miss_errno, &page_ready)) {
            if (page_ready) {
                return true;
            }
            errno = read_miss_errno;
            return false;
        }

        PressureAuthoritySnapshot authority_snapshot;
        int authority_errno = 0;
        if (shim_consume_read_miss_pressure_outcome(ctx.sb,
                                                    &authority_snapshot,
                                                    &authority_errno)) {
            errno = authority_errno;
            log_read_miss_pressure_authority_fail("wait_page_ready",
                                                  handle,
                                                  page,
                                                  page_offset,
                                                  meta_offset,
                                                  authority_snapshot,
                                                  authority_errno);
            return false;
        }

        // 熔断与 Epoch 检查
        if (ctx.sb->state.load(std::memory_order_relaxed) == SharedMemoryState::CORRUPTED ||
            ctx.sb->session_id.load(std::memory_order_relaxed) != handle->session_id) {
            errno = ECONNRESET; return false;
        }
        const auto now = std::chrono::steady_clock::now();
        if (now >= deadline) {
            s = page->state.load(std::memory_order_acquire);
            if (shim_consume_read_miss_worker_outcome(s, &read_miss_errno, &page_ready)) {
                if (page_ready) {
                    return true;
                }
                errno = read_miss_errno;
                return false;
            }

            SharedMemoryState shm_state = SharedMemoryState::UNKNOWN;
            uint64_t current_session_id = 0;
            if (shim_wait_detect_connection_reset(handle, ctx, &shm_state, &current_session_id)) {
                errno = ECONNRESET;
                return false;
            }
            log_read_miss_wait_timeout("wait_page_ready",
                                       handle,
                                       page,
                                       wait_cfg.read_miss_timeout_ms,
                                       shim_elapsed_ms(start, now),
                                       page_offset,
                                       meta_offset,
                                       shm_state,
                                       current_session_id,
                                       queue_retries);
            errno = ETIMEDOUT;
            return false;
        }
        std::this_thread::sleep_for(std::chrono::microseconds(100));
    }
}

ssize_t shim_fwrite(void* cookie, const char* buf, size_t size) {
    SHIM_EXCEPTION_GUARD_BEGIN

    posix_probe_record(PosixProbeApi::Write);
    auto* handle = static_cast<TachyonHandle*>(cookie);
    auto& ctx = TachyonShimContext::Get();
    const auto cookie_write_error_result = [handle, size](size_t bytes_written, int fallback_errno) -> ssize_t {
        if (fallback_errno != 0 && errno == 0) {
            errno = fallback_errno;
        }
        // fopencookie() write hooks must not return a negative value.
        trace_shim_io("write_error_return",
                      handle,
                      size,
                      bytes_written > 0 ? static_cast<ssize_t>(bytes_written) : 0,
                      -1,
                      0,
                      errno);
        return bytes_written > 0 ? static_cast<ssize_t>(bytes_written) : 0;
    };

    if (!ctx.ready) {
        errno = EIO;
        return 0;
    }
    if (!handle || !handle->meta) {
        errno = EBADF;
        return 0;
    }

    // Check 1: 入口检查僵尸写入
    if (handle->session_id != ctx.sb->session_id.load(std::memory_order_relaxed)) {
        fprintf(stderr, "[Shim] Error: Stale file handle (Epoch mismatch)!\n");
        errno = EIO; 
        return 0;
    }

    uint32_t meta_offset = TachyonConfig::NULL_OFFSET;
    if (!resolve_meta_offset(ctx, handle, &meta_offset)) {
        return 0;
    }

    PerFileRWLockTable lock_table(ctx.shm->get_base());
    size_t bytes_written = 0;
    const char* src = buf;
    size_t remaining = size;
    size_t page_size = TachyonConfig::Get().page_size;
    bool crc_metadata_invalidated = false;

    while (remaining > 0) {
        // Do not hold the per-file write lock while waiting for backpressure relief;
        // worker-side reclaim paths (for example EMERGENCY_LOCAL_DURABLE_STAGE / FSYNC) need the same lock.
        if (!wait_for_backpressure_gate_open(ctx)) {
            return cookie_write_error_result(bytes_written, 0);
        }

        const uint64_t target_page_offset = (handle->cursor / page_size) * page_size;
        const size_t initial_offset_in_page = handle->cursor % page_size;
        const size_t space_in_page = page_size - initial_offset_in_page;
        const size_t requested_write_bytes = std::min(remaining, space_in_page);

        Page* page = nullptr;
        size_t offset_in_page = 0;
        uint32_t page_addr_offset = TachyonConfig::NULL_OFFSET;
        int allocation_retry_count = 0;
        const auto allocation_retry_start = std::chrono::steady_clock::now();
        bool skipped_sparse_zero_write = false;
        PerFileWriteGuard write_guard;
        while (true) {
            if (!acquire_per_file_write_guard(&lock_table, handle, meta_offset, &write_guard)) {
                return cookie_write_error_result(bytes_written, 0);
            }

            bool allocation_failed = false;
            page_addr_offset = try_get_page_for_cursor(
                handle,
                false,
                &page,
                &offset_in_page,
                &allocation_failed);
            if (page_addr_offset == TachyonConfig::NULL_OFFSET &&
                shim_can_skip_sparse_zero_write(
                    handle->meta,
                    target_page_offset,
                    src,
                    requested_write_bytes)) {
                if (!crc_metadata_invalidated) {
                    invalidate_file_crc32_metadata(handle->meta);
                    crc_metadata_invalidated = true;
                }
                handle->cursor += requested_write_bytes;
                bytes_written += requested_write_bytes;
                remaining -= requested_write_bytes;
                src += requested_write_bytes;
                if (handle->cursor > handle->meta->file_size) {
                    handle->meta->file_size = handle->cursor;
                }
                write_guard.release();
                skipped_sparse_zero_write = true;
                break;
            }
            if (page_addr_offset == TachyonConfig::NULL_OFFSET) {
                page_addr_offset = try_get_page_for_cursor(
                    handle,
                    true,
                    &page,
                    &offset_in_page,
                    &allocation_failed);
            }
            if (page_addr_offset != TachyonConfig::NULL_OFFSET) {
                break;
            }

            write_guard.release();
            if (!allocation_failed) {
                break;
            }
            if (!wait_for_page_reclaim_retry(ctx,
                                             allocation_retry_count,
                                             "write_alloc_reclaim_retry",
                                             allocation_retry_start)) {
                return cookie_write_error_result(bytes_written, 0);
            }
            allocation_retry_count += 1;
        }

        if (skipped_sparse_zero_write) {
            continue;
        }

        // 获取或创建页
        if (page_addr_offset == TachyonConfig::NULL_OFFSET) {
            break; // 可能是 OOM
        }

        // Check 2: 分配后双重检查 (TOCTOU 防护)
        // 防止在 allocate() 阻塞期间 Worker 重启了
        if (ctx.sb->session_id.load(std::memory_order_relaxed) != handle->session_id) {
             unpin_page_for_io(page);
             errno = EIO;
             return cookie_write_error_result(bytes_written, EIO);
        }

        // 计算当前页能写多少
        size_t to_write = std::min(remaining, page_size - offset_in_page);

        if (to_write > 0 && !crc_metadata_invalidated) {
            invalidate_file_crc32_metadata(handle->meta);
            crc_metadata_invalidated = true;
        }

        const uint64_t page_file_offset = (handle->cursor / page_size) * page_size;
        page->file_offset = page_file_offset;

        const uint64_t committed_file_size = shim_last_committed_file_size(handle->meta);
        const uint64_t existing_page_bytes =
            page_file_offset >= committed_file_size
                ? 0
                : std::min<uint64_t>(page_size, committed_file_size - page_file_offset);

        PageState page_state = page->state.load(std::memory_order_acquire);
        const bool overwrites_existing_page =
            offset_in_page == 0 && static_cast<uint64_t>(to_write) >= existing_page_bytes;
        const bool needs_read_modify_write =
            existing_page_bytes > 0 && !overwrites_existing_page;

        if (page_state == PageState::FETCHING ||
            (page_state == PageState::ALLOCATED && needs_read_modify_write)) {
            // Do not hold the per-file write lock while waiting for remote read-miss completion.
            write_guard.release();
            if (!trigger_read_miss_and_wait(handle, page, page_addr_offset, meta_offset)) {
                unpin_page_for_io(page);
                return cookie_write_error_result(bytes_written, 0);
            }
            if (!acquire_per_file_write_guard(&lock_table, handle, meta_offset, &write_guard)) {
                unpin_page_for_io(page);
                return cookie_write_error_result(bytes_written, 0);
            }
            if (ctx.sb->session_id.load(std::memory_order_relaxed) != handle->session_id) {
                unpin_page_for_io(page);
                errno = EIO;
                return cookie_write_error_result(bytes_written, EIO);
            }
            page_state = page->state.load(std::memory_order_acquire);
        }

        char* data_ptr = static_cast<char*>(ctx.get_ptr(page->data_offset));
        if (page_state == PageState::ALLOCATED) {
            std::memset(data_ptr, 0, page_size);
            page->data_len = 0;
        }

        std::memcpy(data_ptr + offset_in_page, src, to_write);
        const uint32_t write_epoch_after =
            page->write_epoch.fetch_add(1, std::memory_order_acq_rel) + 1;
        page->data_len = std::max(page->data_len, static_cast<uint32_t>(offset_in_page + to_write));
        merge_page_local_durable_dirty_range(
            page,
            static_cast<uint32_t>(offset_in_page),
            static_cast<uint32_t>(offset_in_page + to_write));
        if (TachyonConfig::Get().persistence_mode != "shm_only") {
            shim_record_local_wal_span_for_meta(
                handle->meta,
                page,
                page_addr_offset,
                static_cast<uint32_t>(offset_in_page),
                static_cast<uint32_t>(to_write),
                write_epoch_after);
        }

        page_state = page->state.load(std::memory_order_acquire);
        if (page_state != PageState::READY) {
            if (page->state.compare_exchange_strong(page_state, PageState::READY, std::memory_order_acquire)) {
                page_state = PageState::READY;
            }
        }

        src += to_write;
        handle->cursor += to_write;
        bytes_written += to_write;
        remaining -= to_write;

        // 更新文件大小
        if (handle->cursor > handle->meta->file_size) {
            handle->meta->file_size = handle->cursor;
        }

        unpin_page_for_io(page);
    }

    trace_shim_io("write_return",
                  handle,
                  size,
                  static_cast<ssize_t>(bytes_written),
                  -1,
                  0,
                  errno);
    return bytes_written;

    SHIM_EXCEPTION_GUARD_END_RETURN(-1)
}

ssize_t shim_fread(void* cookie, char* buf, size_t size) {
    SHIM_EXCEPTION_GUARD_BEGIN

    posix_probe_record(PosixProbeApi::Read);
    auto* handle = static_cast<TachyonHandle*>(cookie);
    auto& ctx = TachyonShimContext::Get();
    if (!ctx.ready) return -1;
    if (!handle || !handle->meta) {
        errno = EBADF;
        return -1;
    }

    uint32_t meta_offset = TachyonConfig::NULL_OFFSET;
    if (!resolve_meta_offset(ctx, handle, &meta_offset)) {
        return -1;
    }

    PerFileRWLockTable lock_table(ctx.shm->get_base());
    size_t bytes_read = 0;
    char* dst = buf;
    size_t remaining = size;
    size_t page_size = TachyonConfig::Get().page_size;

    {
        PerFileReadGuard initial_read_guard;
        if (!acquire_per_file_read_guard(&lock_table, handle, meta_offset, &initial_read_guard)) {
            return -1;
        }

        const uint64_t initial_file_size = handle->meta->file_size;
        if (!is_unknown_remote_file_size(initial_file_size)) {
            // 1. 边界检查：不能超过文件逻辑大小
            if (handle->cursor >= initial_file_size) return 0;

            // 如果请求读超过文件末尾，截断 remaining
            if (handle->cursor + remaining > initial_file_size) {
                remaining = initial_file_size - handle->cursor;
            }
        }
    }

    while (remaining > 0) {
        PerFileReadGuard read_guard;
        if (!acquire_per_file_read_guard(&lock_table, handle, meta_offset, &read_guard)) {
            if (bytes_read > 0) {
                return bytes_read;
            }
            return -1;
        }

        const uint64_t target_page_offset = (handle->cursor / page_size) * page_size;
        const size_t initial_offset_in_page = handle->cursor % page_size;
        const size_t to_process_total =
            std::min(remaining, page_size - initial_offset_in_page);
        if (to_process_total == 0) {
            read_guard.release();
            break;
        }

        Page* page = nullptr;
        size_t offset_in_page = 0;
        uint32_t page_addr = TachyonConfig::NULL_OFFSET;
        int allocation_retry_count = 0;
        const auto allocation_retry_start = std::chrono::steady_clock::now();
        bool sparse_zero_read = false;
        while (true) {
            bool allocation_failed = false;
            page_addr = try_get_page_for_cursor(
                handle,
                false,
                &page,
                &offset_in_page,
                &allocation_failed);
            if (page_addr == TachyonConfig::NULL_OFFSET &&
                shim_missing_page_maps_to_implicit_zeros(handle->meta, target_page_offset)) {
                sparse_zero_read = true;
                break;
            }
            if (page_addr == TachyonConfig::NULL_OFFSET) {
                page_addr = try_get_page_for_cursor(
                    handle,
                    true,
                    &page,
                    &offset_in_page,
                    &allocation_failed);
            }
            if (page_addr != TachyonConfig::NULL_OFFSET) {
                break;
            }

            read_guard.release();
            if (!allocation_failed) {
                break;
            }
            if (!wait_for_page_reclaim_retry(ctx,
                                             allocation_retry_count,
                                             "read_alloc_reclaim_retry",
                                             allocation_retry_start)) {
                if (bytes_read > 0) {
                    return bytes_read;
                }
                return -1;
            }
            allocation_retry_count += 1;
            if (!acquire_per_file_read_guard(&lock_table, handle, meta_offset, &read_guard)) {
                if (bytes_read > 0) {
                    return bytes_read;
                }
                return -1;
            }
        }

        if (sparse_zero_read) {
            read_guard.release();
            std::memset(dst, 0, to_process_total);
            dst += to_process_total;
            handle->cursor += to_process_total;
            bytes_read += to_process_total;
            remaining -= to_process_total;
            continue;
        }

        // OOM 检查
        if (page_addr == TachyonConfig::NULL_OFFSET) {
            fprintf(stderr, "[Shim] OOM in fread, stopping read.\n");
            break; 
        }

        // ---------------------------------------------------------
        // A. 按需下载 (Read Miss Handling)
        // ---------------------------------------------------------
        PageState s = page->state.load(std::memory_order_acquire);
        
        // 如果页还没准备好，触发下载并等待
        if (s == PageState::ALLOCATED || s == PageState::FETCHING) {
            // Release read lock before waiting on remote fetch to avoid writer starvation.
            read_guard.release();
            if (!wait_for_backpressure_gate_open(ctx)) {
                unpin_page_for_io(page);
                if (bytes_read > 0) {
                    return bytes_read;
                }
                return -1;
            }
            fprintf(stderr, "[Shim] Read Miss! Triggering download for page at offset %lu\n", page->file_offset);
            if (!trigger_read_miss_and_wait(handle, page, page_addr, meta_offset)) {
                // 下载失败 (可能是 S3 404 或者网络错误)
                // 此时 errno 已经被 trigger 函数设置了
                unpin_page_for_io(page);
                if (bytes_read > 0) {
                    return bytes_read;
                }
                return -1;
            }
            if (!acquire_per_file_read_guard(&lock_table, handle, meta_offset, &read_guard)) {
                unpin_page_for_io(page);
                if (bytes_read > 0) {
                    return bytes_read;
                }
                return -1;
            }
            // 等待回来后，状态必为 READY，重新加载状态以防万一
            // (虽然 trigger 保证了 READY，但防御性编程不嫌多)
            s = page->state.load(std::memory_order_acquire);
        }

        const uint64_t visible_file_size = handle->meta->file_size;
        if (!is_unknown_remote_file_size(visible_file_size)) {
            if (handle->cursor >= visible_file_size) {
                unpin_page_for_io(page);
                break;
            }
            const uint64_t bytes_left = visible_file_size - handle->cursor;
            if (bytes_left == 0) {
                unpin_page_for_io(page);
                break;
            }
            if (bytes_left < remaining) {
                remaining = static_cast<size_t>(bytes_left);
            }
        }

        // ---------------------------------------------------------
        // B. 鲁棒的数据拷贝 (Robust Data Copying)
        // ---------------------------------------------------------
        // 此时我们假设状态是 READY。
        // 但我们不再假设 page->data_len 完美覆盖了我们要读的区域。
        
        // 计算物理内存中实际有多少有效数据
        // 如果 offset_in_page 已经超过了 data_len，说明我们读到了页内的"空洞"区域
        size_t bytes_actually_available = 0;
        if (s == PageState::READY && offset_in_page < page->data_len) {
            bytes_actually_available = page->data_len - offset_in_page;
        }

        // 分离出 "拷贝区" 和 "填零区"
        // 1. 拷贝区：既在请求范围内，又有实际数据的部分
        size_t to_copy = std::min(to_process_total, bytes_actually_available);
        
        // 2. 填零区：请求范围中，没有实际数据的部分 (Implicit Zeros)
        size_t to_zero = to_process_total - to_copy;

        // 执行操作
        if (to_copy > 0) {
            char* ptr = static_cast<char*>(ctx.get_ptr(page->data_offset));
            std::memcpy(dst, ptr + offset_in_page, to_copy);
        }

        if (to_zero > 0) {
            std::memset(dst + to_copy, 0, to_zero);
        }

        // ---------------------------------------------------------
        // C. 更新指针 (推进总量，包含填零的部分)
        // ---------------------------------------------------------
        dst += to_process_total;
        handle->cursor += to_process_total;
        bytes_read += to_process_total;
        remaining -= to_process_total;

        unpin_page_for_io(page);
    }

    trace_shim_io("read_return",
                  handle,
                  size,
                  static_cast<ssize_t>(bytes_read),
                  -1,
                  0,
                  errno);
    return bytes_read;

    SHIM_EXCEPTION_GUARD_END_RETURN(-1)
}

int shim_fseek(void* cookie, off64_t *offset, int whence) {
    SHIM_EXCEPTION_GUARD_BEGIN

    auto* handle = static_cast<TachyonHandle*>(cookie);
    off64_t target_pos = 0;

    switch (whence) {
        case SEEK_SET: target_pos = *offset; break;
        case SEEK_CUR: target_pos = (off64_t)handle->cursor + *offset; break;
        case SEEK_END:
            target_pos = (off64_t)(is_unknown_remote_file_size(handle->meta->file_size)
                                        ? 0
                                        : handle->meta->file_size) +
                         *offset;
            break;
        default: return -1;
    }

    if (target_pos < 0) {
        errno = EINVAL;
        return -1;
    }

    handle->cursor = (size_t)target_pos;
    *offset = target_pos;
    trace_shim_io("seek_return", handle, 0, 0, whence, target_pos, errno);
    return 0;

    SHIM_EXCEPTION_GUARD_END_RETURN(-1)
}

int shim_cookie_fseek(void* cookie, off64_t *offset, int whence) {
    posix_probe_record(PosixProbeApi::Lseek);
    return shim_fseek(cookie, offset, whence);
}

static int shim_queue_sync_request_locked(TachyonHandle* handle,
                                          TachyonShimContext& ctx,
                                          ManifestEventType event_type,
                                          uint32_t meta_offset,
                                          uint32_t* out_req_seq) {
    if (!out_req_seq) {
        errno = EINVAL;
        return -1;
    }

    const uint32_t req_seq =
        handle->meta->sync_request_seq.fetch_add(1, std::memory_order_acq_rel) + 1;

    if (!shim_push_ring_event_bounded(ctx,
                                      event_type,
                                      meta_offset,
                                      req_seq,
                                      "sync_request_retry")) {
        return -1;
    }

    *out_req_seq = req_seq;
    return 0;
}

static int shim_queue_sync_request_accept_only(TachyonHandle* handle,
                                               TachyonShimContext& ctx,
                                               ManifestEventType event_type,
                                               uint32_t meta_offset,
                                               uint32_t* out_req_seq) {
    if (!out_req_seq) {
        errno = EINVAL;
        return -1;
    }

    PerFileRWLockTable lock_table(ctx.shm->get_base());
    PerFileWriteGuard write_guard;
    if (!acquire_per_file_write_guard(&lock_table, handle, meta_offset, &write_guard)) {
        return -1;
    }

    return shim_queue_sync_request_locked(handle, ctx, event_type, meta_offset, out_req_seq);
}

static bool shim_has_fsync_inflight(TachyonHandle* handle) {
    if (!handle || !handle->meta) {
        return false;
    }
    const uint32_t req_seq = handle->meta->sync_request_seq.load(std::memory_order_acquire);
    const uint32_t ack_seq = handle->meta->sync_ack_seq.load(std::memory_order_acquire);
    return ack_seq < req_seq;
}

static int shim_wait_no_fsync_inflight(TachyonHandle* handle,
                                       TachyonShimContext& ctx) {
    const auto& wait_cfg = get_shim_wait_env_config();
    const auto start = std::chrono::steady_clock::now();
    const auto deadline =
        start + std::chrono::milliseconds(wait_cfg.sync_wait_timeout_ms);
    while (true) {
        const uint32_t req_seq = handle->meta->sync_request_seq.load(std::memory_order_acquire);
        const uint32_t ack_seq = handle->meta->sync_ack_seq.load(std::memory_order_acquire);
        if (ack_seq >= req_seq) {
            return 0;
        }

        SharedMemoryState shm_state = SharedMemoryState::UNKNOWN;
        uint64_t current_session_id = 0;
        if (shim_wait_detect_connection_reset(handle, ctx, &shm_state, &current_session_id)) {
            errno = ECONNRESET;
            return -1;
        }

        const auto now = std::chrono::steady_clock::now();
        if (now >= deadline) {
            const uint32_t latest_req_seq =
                handle->meta->sync_request_seq.load(std::memory_order_acquire);
            const uint32_t latest_ack_seq =
                handle->meta->sync_ack_seq.load(std::memory_order_acquire);
            if (latest_ack_seq >= latest_req_seq) {
                return 0;
            }
            if (shim_wait_detect_connection_reset(handle, ctx, &shm_state, &current_session_id)) {
                errno = ECONNRESET;
                return -1;
            }
            log_sync_wait_timeout("no_fsync_inflight",
                                  handle,
                                  wait_cfg.sync_wait_timeout_ms,
                                  shim_elapsed_ms(start, now),
                                  latest_req_seq,
                                  latest_ack_seq,
                                  shm_state,
                                  current_session_id);
            errno = ETIMEDOUT;
            return -1;
        }
        std::this_thread::sleep_for(std::chrono::microseconds(100));
    }
}

[[maybe_unused]] static int shim_queue_sync_request_serialized(TachyonHandle* handle,
                                                               TachyonShimContext& ctx,
                                                               ManifestEventType event_type,
                                                               uint32_t meta_offset,
                                                               uint32_t* out_req_seq) {
    if (!out_req_seq) {
        errno = EINVAL;
        return -1;
    }

    while (true) {
        if (shim_wait_no_fsync_inflight(handle, ctx) != 0) {
            return -1;
        }

        PerFileRWLockTable lock_table(ctx.shm->get_base());
        PerFileWriteGuard write_guard;
        if (!acquire_per_file_write_guard(&lock_table, handle, meta_offset, &write_guard)) {
            return -1;
        }

        // Re-check under write lock: another writer may have queued between the no-inflight
        // check and lock acquisition.
        if (shim_has_fsync_inflight(handle)) {
            std::this_thread::yield();
            continue;
        }

        return shim_queue_sync_request_locked(handle, ctx, event_type, meta_offset, out_req_seq);
    }
}

static int shim_wait_fsync_ack(TachyonHandle* handle,
                               TachyonShimContext& ctx,
                               uint32_t req_seq) {
    ManifestBarrierBookkeeping barrier{0, 0, 0, 0};
    const auto& wait_cfg = get_shim_wait_env_config();
    const auto start = std::chrono::steady_clock::now();
    const auto deadline =
        start + std::chrono::milliseconds(wait_cfg.sync_wait_timeout_ms);
    while (true) {
        int sync_errno = 0;
        uint32_t observed_ack_seq = 0;
        if (shim_consume_sync_worker_outcome(handle->meta,
                                             req_seq,
                                             &barrier,
                                             &sync_errno,
                                             &observed_ack_seq)) {
            if (sync_errno != 0) {
                errno = sync_errno;
                return -1;
            }
            return 0;
        }

        SharedMemoryState shm_state = SharedMemoryState::UNKNOWN;
        uint64_t current_session_id = 0;
        if (shim_wait_detect_connection_reset(handle, ctx, &shm_state, &current_session_id)) {
            errno = ECONNRESET;
            return -1;
        }

        const auto now = std::chrono::steady_clock::now();
        if (now >= deadline) {
            int latest_sync_errno = 0;
            uint32_t latest_ack_seq = 0;
            if (shim_consume_sync_worker_outcome(handle->meta,
                                                 req_seq,
                                                 &barrier,
                                                 &latest_sync_errno,
                                                 &latest_ack_seq)) {
                if (latest_sync_errno != 0) {
                    errno = latest_sync_errno;
                    return -1;
                }
                return 0;
            }
            if (shim_wait_detect_connection_reset(handle, ctx, &shm_state, &current_session_id)) {
                errno = ECONNRESET;
                return -1;
            }
            log_sync_wait_timeout("fsync_ack",
                                  handle,
                                  wait_cfg.sync_wait_timeout_ms,
                                  shim_elapsed_ms(start, now),
                                  req_seq,
                                  latest_ack_seq,
                                  shm_state,
                                  current_session_id);
            errno = ETIMEDOUT;
            return -1;
        }
        std::this_thread::sleep_for(std::chrono::microseconds(100));
    }
}

int shim_fsync_handle(TachyonHandle* handle) {
    SHIM_EXCEPTION_GUARD_BEGIN

    auto& ctx = TachyonShimContext::Get();
    if (!ctx.ready || !handle || !handle->meta) {
        errno = EIO;
        return -1;
    }

    if (!wait_until_ready(ctx)) {
        return -1;
    }

    const uint64_t current_sid = ctx.sb->session_id.load(std::memory_order_acquire);
    if (handle->session_id != current_sid) {
        errno = EIO;
        return -1;
    }

    uint32_t meta_offset = TachyonConfig::NULL_OFFSET;
    if (!resolve_meta_offset(ctx, handle, &meta_offset)) {
        return -1;
    }

    if (TachyonConfig::Get().persistence_mode == "shm_only") {
        const uint32_t req_seq =
            handle->meta->sync_request_seq.fetch_add(1, std::memory_order_acq_rel) + 1;
        handle->meta->sync_ack_errno.store(0, std::memory_order_release);
        handle->meta->sync_ack_seq.store(req_seq, std::memory_order_release);
        return 0;
    }

    uint64_t tx_id = 0;
    return shim_commit_pending_local_wal_for_meta_impl(*ctx.shm,
                                                       ctx.sb,
                                                       handle->meta,
                                                       meta_offset,
                                                       shim_lock_owner_session_id(handle),
                                                       TachyonConfig::Get().local_wal_path,
                                                       &tx_id);

    SHIM_EXCEPTION_GUARD_END_RETURN(-1)
}

int shim_fclose(void* cookie) {
    SHIM_EXCEPTION_GUARD_BEGIN

    posix_probe_record(PosixProbeApi::Close);
    auto* handle = static_cast<TachyonHandle*>(cookie);
    // 1. 获取上下文以访问 RingBuffer 和 SHM 管理器
    auto& ctx = TachyonShimContext::Get();
    int sync_rc = 0;

    // 仅当上下文就绪且 Handle 有效时才执行同步与推送事件
    if (ctx.ready && handle && handle->meta) {
        if (!wait_until_ready(ctx)) {
            sync_rc = -1;
        } else {
            const uint64_t current_sid = ctx.sb->session_id.load(std::memory_order_acquire);
            if (handle->session_id != current_sid) {
                errno = EIO;
                sync_rc = -1;
            } else {
                uint32_t meta_offset = TachyonConfig::NULL_OFFSET;
                if (!resolve_meta_offset(ctx, handle, &meta_offset)) {
                    sync_rc = -1;
                } else {
                    if (TachyonConfig::Get().persistence_mode != "shm_only") {
                        uint64_t tx_id = 0;
                        sync_rc = shim_commit_pending_local_wal_for_meta_impl(
                            *ctx.shm,
                            ctx.sb,
                            handle->meta,
                            meta_offset,
                            shim_lock_owner_session_id(handle),
                            TachyonConfig::Get().local_wal_path,
                            &tx_id);
                    }

                    uint32_t req_seq = 0;
                    bool fsync_queued = false;
                    trace_shim_close("before_queue_file_close", handle, meta_offset, req_seq);
                    if (sync_rc == 0 &&
                        shim_queue_sync_request_accept_only(
                            handle,
                            ctx,
                            ManifestEventType::PUBLISH_RESULT,
                            meta_offset,
                            &req_seq) != 0) {
                        trace_shim_close("queue_file_close_failed", handle, meta_offset, req_seq);
                        sync_rc = -1;
                    } else {
                        if (sync_rc == 0) {
                            fsync_queued = true;
                            trace_shim_close("after_queue_file_close", handle, meta_offset, req_seq);
                        }
                    }

                    if (fsync_queued &&
                        shim_sync_event_should_wait_for_worker_ack(ManifestEventType::PUBLISH_RESULT)) {
                        trace_shim_close("before_wait_file_close_ack", handle, meta_offset, req_seq);
                        sync_rc = shim_wait_fsync_ack(handle, ctx, req_seq);
                        trace_shim_close("after_wait_file_close_ack", handle, meta_offset, req_seq);
                    }
                }
            }
        }
    }

    // 3. 原有逻辑：清理进程内的句柄对象
    // 注意：不要在这里释放 shared memory 里的 FileMeta，那是由 Worker 处理完上传后负责的
    delete handle;
    return sync_rc;

    SHIM_EXCEPTION_GUARD_END_RETURN(-1)
}

static cookie_io_functions_t shim_funcs = {
    .read  = shim_fread,
    .write = shim_fwrite,
    .seek  = shim_cookie_fseek,
    .close = shim_fclose
};

FILE* open_tachyon_cookie_file(const char* path, const char* mode) {
    if (!mode) {
        errno = EINVAL;
        return nullptr;
    }

    const bool create_or_write_mode = (std::strchr(mode, 'w') != nullptr) ||
                                      (std::strchr(mode, 'a') != nullptr) ||
                                      (std::strchr(mode, '+') != nullptr) ||
                                      (std::strchr(mode, 'x') != nullptr);
    TachyonHandle* handle = open_tachyon_handle(
        path,
        create_or_write_mode,
        (std::strchr(mode, 'a') != nullptr),
        (std::strchr(mode, 'w') != nullptr)
    );
    if (!handle) {
        return nullptr;
    }

    FILE* fp = fopencookie(handle, mode, shim_funcs);
    if (!fp) {
        delete handle;
        return nullptr;
    }
    return fp;
}

int open_tachyon_virtual_fd(const char* pathname, int flags) {
    const int access_mode = flags & O_ACCMODE;
    const bool write_access = (access_mode == O_WRONLY) || (access_mode == O_RDWR);
    const bool create_or_write_mode = write_access ||
                                      ((flags & O_CREAT) != 0) ||
                                      ((flags & O_TRUNC) != 0) ||
                                      ((flags & O_APPEND) != 0);

    TachyonHandle* handle = open_tachyon_handle(
        pathname,
        create_or_write_mode,
        ((flags & O_APPEND) != 0),
        ((flags & O_TRUNC) != 0)
    );
    if (!handle) {
        return -1;
    }

    return VirtualFDPool::Get().allocate(handle);
}

// ==========================================
// 5. 拦截入口 fopen
// ==========================================
FILE* fopen(const char* path, const char* mode) {
    using fopen_t = FILE* (*)(const char*, const char*);
    static fopen_t real_fopen = (fopen_t)dlsym(RTLD_NEXT, "fopen");
    
    // 安全检查：防止 dlsym 失败
    if (!real_fopen) return nullptr;

    // 异常防火墙 (fopen 不能直接用 SHIM_EXCEPTION_GUARD_END_RETURN 因为返回值类型不同)
    try {
        if (is_tachyon_intercept_path(path)) {
            posix_probe_record(PosixProbeApi::Fopen);
            return open_tachyon_cookie_file(path, mode);
        }
    } catch (...) {
        errno = EIO;
        return nullptr;
    }

    return real_fopen(path, mode);
}

FILE* fopen64(const char* pathname, const char* mode) {
    SHIM_EXCEPTION_GUARD_BEGIN
    using fopen64_t = FILE* (*)(const char*, const char*);
    static fopen64_t real_fopen64 = reinterpret_cast<fopen64_t>(dlsym(RTLD_NEXT, "fopen64"));
    if (!is_tachyon_intercept_path(pathname)) {
        if (!real_fopen64) {
            errno = EIO;
            return nullptr;
        }
        return real_fopen64(pathname, mode);
    }
    posix_probe_record(PosixProbeApi::Fopen64);
    return open_tachyon_cookie_file(pathname, mode);
    SHIM_EXCEPTION_GUARD_END_RETURN(nullptr)
}

int open(const char* pathname, int flags, ...) {
    SHIM_EXCEPTION_GUARD_BEGIN

    using open_t = int (*)(const char*, int, ...);
    static open_t real_open = reinterpret_cast<open_t>(dlsym(RTLD_NEXT, "open"));
    if (!real_open) {
        errno = EIO;
        return -1;
    }

    mode_t create_mode = 0;
    const bool need_mode_arg = open_flags_need_mode_arg(flags);
    if (need_mode_arg) {
        va_list args;
        va_start(args, flags);
        create_mode = static_cast<mode_t>(va_arg(args, int));
        va_end(args);
    }

    if (!is_tachyon_intercept_path(pathname)) {
        return need_mode_arg ? real_open(pathname, flags, create_mode)
                             : real_open(pathname, flags);
    }

    posix_probe_record(PosixProbeApi::Open);
    return open_tachyon_virtual_fd(pathname, flags);

    SHIM_EXCEPTION_GUARD_END_RETURN(-1)
}

int open64(const char* pathname, int flags, ...) {
    SHIM_EXCEPTION_GUARD_BEGIN

    mode_t create_mode = 0;
    const bool need_mode_arg = open_flags_need_mode_arg(flags);
    if (need_mode_arg) {
        va_list args;
        va_start(args, flags);
        create_mode = static_cast<mode_t>(va_arg(args, int));
        va_end(args);
    }

    using open64_t = int (*)(const char*, int, ...);
    static open64_t real_open64 = reinterpret_cast<open64_t>(dlsym(RTLD_NEXT, "open64"));
    if (!is_tachyon_intercept_path(pathname)) {
        if (!real_open64) {
            errno = EIO;
            return -1;
        }
        return need_mode_arg ? real_open64(pathname, flags, create_mode)
                             : real_open64(pathname, flags);
    }

    posix_probe_record(PosixProbeApi::Open64);
    return open_tachyon_virtual_fd(pathname, flags);

    SHIM_EXCEPTION_GUARD_END_RETURN(-1)
}

ssize_t read(int fd, void* buf, size_t count) {
    SHIM_EXCEPTION_GUARD_BEGIN

    using read_t = ssize_t (*)(int, void*, size_t);
    static read_t real_read = reinterpret_cast<read_t>(dlsym(RTLD_NEXT, "read"));
    if (!real_read) {
        errno = EIO;
        return -1;
    }

    if (fd < kVirtualFdStart) {
        return real_read(fd, buf, count);
    }

    TachyonHandle* handle = VirtualFDPool::Get().get(fd);
    if (!handle) {
        errno = EBADF;
        return -1;
    }

    return shim_fread(handle, static_cast<char*>(buf), count);

    SHIM_EXCEPTION_GUARD_END_RETURN(-1)
}

ssize_t write(int fd, const void* buf, size_t count) {
    SHIM_EXCEPTION_GUARD_BEGIN

    using write_t = ssize_t (*)(int, const void*, size_t);
    static write_t real_write = reinterpret_cast<write_t>(dlsym(RTLD_NEXT, "write"));
    if (!real_write) {
        errno = EIO;
        return -1;
    }

    if (fd < kVirtualFdStart) {
        return real_write(fd, buf, count);
    }

    TachyonHandle* handle = VirtualFDPool::Get().get(fd);
    if (!handle) {
        errno = EBADF;
        return -1;
    }

    return shim_fwrite(handle, static_cast<const char*>(buf), count);

    SHIM_EXCEPTION_GUARD_END_RETURN(-1)
}

off_t lseek(int fd, off_t offset, int whence) {
    SHIM_EXCEPTION_GUARD_BEGIN

    using lseek_t = off_t (*)(int, off_t, int);
    static lseek_t real_lseek = reinterpret_cast<lseek_t>(dlsym(RTLD_NEXT, "lseek"));
    if (!real_lseek) {
        errno = EIO;
        return static_cast<off_t>(-1);
    }

    if (fd < kVirtualFdStart) {
        return real_lseek(fd, offset, whence);
    }

    TachyonHandle* handle = VirtualFDPool::Get().get(fd);
    if (!handle) {
        errno = EBADF;
        return static_cast<off_t>(-1);
    }

    posix_probe_record(PosixProbeApi::Lseek);
    off64_t off64 = static_cast<off64_t>(offset);
    if (shim_fseek(handle, &off64, whence) != 0) {
        return static_cast<off_t>(-1);
    }

    return static_cast<off_t>(off64);

    SHIM_EXCEPTION_GUARD_END_RETURN(static_cast<off_t>(-1))
}

off64_t lseek64(int fd, off64_t offset, int whence) {
    SHIM_EXCEPTION_GUARD_BEGIN

    using lseek64_t = off64_t (*)(int, off64_t, int);
    static lseek64_t real_lseek64 = reinterpret_cast<lseek64_t>(dlsym(RTLD_NEXT, "lseek64"));
    if (!real_lseek64) {
        errno = EIO;
        return static_cast<off64_t>(-1);
    }

    if (fd < kVirtualFdStart) {
        return real_lseek64(fd, offset, whence);
    }

    TachyonHandle* handle = VirtualFDPool::Get().get(fd);
    if (!handle) {
        errno = EBADF;
        return static_cast<off64_t>(-1);
    }

    posix_probe_record(PosixProbeApi::Lseek64);
    off64_t off64 = offset;
    if (shim_fseek(handle, &off64, whence) != 0) {
        return static_cast<off64_t>(-1);
    }

    return off64;

    SHIM_EXCEPTION_GUARD_END_RETURN(static_cast<off64_t>(-1))
}

int close(int fd) {
    SHIM_EXCEPTION_GUARD_BEGIN

    using close_t = int (*)(int);
    static close_t real_close = reinterpret_cast<close_t>(dlsym(RTLD_NEXT, "close"));
    if (!real_close) {
        errno = EIO;
        return -1;
    }

    if (fd < kVirtualFdStart) {
        return real_close(fd);
    }

    TachyonHandle* handle = VirtualFDPool::Get().remove(fd);
    if (!handle) {
        errno = EBADF;
        return -1;
    }

    return shim_fclose(handle);

    SHIM_EXCEPTION_GUARD_END_RETURN(-1)
}

int fsync(int fd) {
    SHIM_EXCEPTION_GUARD_BEGIN

    using fsync_t = int (*)(int);
    static fsync_t real_fsync = reinterpret_cast<fsync_t>(dlsym(RTLD_NEXT, "fsync"));
    if (!real_fsync) {
        errno = EIO;
        return -1;
    }

    if (fd < kVirtualFdStart) {
        return real_fsync(fd);
    }

    TachyonHandle* handle = VirtualFDPool::Get().get(fd);
    if (!handle) {
        errno = EBADF;
        return -1;
    }
    posix_probe_record(PosixProbeApi::Fsync);
    return shim_fsync_handle(handle);

    SHIM_EXCEPTION_GUARD_END_RETURN(-1)
}

int fdatasync(int fd) {
    SHIM_EXCEPTION_GUARD_BEGIN

    using fdatasync_t = int (*)(int);
    static fdatasync_t real_fdatasync = reinterpret_cast<fdatasync_t>(dlsym(RTLD_NEXT, "fdatasync"));
    if (!real_fdatasync) {
        errno = EIO;
        return -1;
    }

    if (fd < kVirtualFdStart) {
        return real_fdatasync(fd);
    }

    TachyonHandle* handle = VirtualFDPool::Get().get(fd);
    if (!handle) {
        errno = EBADF;
        return -1;
    }
    posix_probe_record(PosixProbeApi::Fdatasync);
    return shim_fsync_handle(handle);
    SHIM_EXCEPTION_GUARD_END_RETURN(-1)
}

int unlink(const char* pathname) {
    SHIM_EXCEPTION_GUARD_BEGIN

    using unlink_t = int (*)(const char*);
    static unlink_t real_unlink = reinterpret_cast<unlink_t>(dlsym(RTLD_NEXT, "unlink"));
    if (!real_unlink) {
        errno = EIO;
        return -1;
    }

    if (!is_tachyon_intercept_path(pathname)) {
        return real_unlink(pathname);
    }

    posix_probe_record(PosixProbeApi::Unlink);
    return unlink_tachyon_path(pathname) ? 0 : -1;

    SHIM_EXCEPTION_GUARD_END_RETURN(-1)
}

int unlinkat(int dirfd, const char* pathname, int flags) {
    SHIM_EXCEPTION_GUARD_BEGIN

    using unlinkat_t = int (*)(int, const char*, int);
    static unlinkat_t real_unlinkat = reinterpret_cast<unlinkat_t>(dlsym(RTLD_NEXT, "unlinkat"));
    if (!real_unlinkat) {
        errno = EIO;
        return -1;
    }

    if ((flags & AT_REMOVEDIR) != 0 || !is_tachyon_intercept_path(pathname)) {
        return real_unlinkat(dirfd, pathname, flags);
    }

    posix_probe_record(PosixProbeApi::Unlinkat);
    return unlink_tachyon_path(pathname) ? 0 : -1;

    SHIM_EXCEPTION_GUARD_END_RETURN(-1)
}

int remove(const char* pathname) {
    SHIM_EXCEPTION_GUARD_BEGIN

    using remove_t = int (*)(const char*);
    static remove_t real_remove = reinterpret_cast<remove_t>(dlsym(RTLD_NEXT, "remove"));
    if (!real_remove) {
        errno = EIO;
        return -1;
    }

    if (!is_tachyon_intercept_path(pathname)) {
        return real_remove(pathname);
    }

    posix_probe_record(PosixProbeApi::Remove);
    return unlink_tachyon_path(pathname) ? 0 : -1;
    SHIM_EXCEPTION_GUARD_END_RETURN(-1)
}

int access(const char* pathname, int mode) {
    SHIM_EXCEPTION_GUARD_BEGIN

    using access_t = int (*)(const char*, int);
    static access_t real_access = reinterpret_cast<access_t>(dlsym(RTLD_NEXT, "access"));
    if (!real_access) {
        errno = EIO;
        return -1;
    }

    if (!is_tachyon_intercept_path(pathname)) {
        return real_access(pathname, mode);
    }

    posix_probe_record(PosixProbeApi::Access);
    auto& ctx = TachyonShimContext::Get();
    if (!ctx.ready) {
        errno = ENOENT;
        return -1;
    }

    const char* normalized_path = canonical_tachyon_path(pathname);
    FileMeta* meta = find_or_register_readonly_meta(ctx, normalized_path);
    if (!meta) {
        errno = ENOENT;
        return -1;
    }

    return 0;

    SHIM_EXCEPTION_GUARD_END_RETURN(-1)
}

int fill_virtual_stat(FileMeta* meta, struct stat* statbuf) {
    if (!meta || !statbuf) {
        errno = EINVAL;
        return -1;
    }

    const uint64_t logical_file_size = is_unknown_remote_file_size(meta->file_size)
        ? 0
        : meta->file_size;

    std::memset(statbuf, 0, sizeof(*statbuf));
    statbuf->st_mode = static_cast<mode_t>(S_IFREG | 0644);
    statbuf->st_nlink = 1;
    statbuf->st_size = static_cast<off_t>(logical_file_size);
    statbuf->st_blksize = static_cast<blksize_t>(TachyonConfig::Get().page_size);
    statbuf->st_blocks = static_cast<blkcnt_t>((logical_file_size + 511) / 512);
    if (shim_io_trace_enabled()) {
        std::fprintf(stderr,
                     "[Shim][IOTrace] op=stat_return pid=%lld requested=0 result=0 whence=-1 offset=0 "
                     "cursor=0 file_size=%llu errno=%d path=%s\n",
                     static_cast<long long>(::getpid()),
                     static_cast<unsigned long long>(logical_file_size),
                     errno,
                     meta->filename);
    }
    return 0;
}

int fstat(int fd, struct stat* statbuf) {
    SHIM_EXCEPTION_GUARD_BEGIN

    using fstat_t = int (*)(int, struct stat*);
    static fstat_t real_fstat = reinterpret_cast<fstat_t>(dlsym(RTLD_NEXT, "fstat"));
    if (!real_fstat) {
        errno = EIO;
        return -1;
    }

    if (fd < kVirtualFdStart) {
        return real_fstat(fd, statbuf);
    }

    FileMeta* meta = VirtualFDPool::Get().get_meta(fd);
    if (!meta) {
        errno = EBADF;
        return -1;
    }

    posix_probe_record(PosixProbeApi::Fstat);
    return fill_virtual_stat(meta, statbuf);

    SHIM_EXCEPTION_GUARD_END_RETURN(-1)
}

#ifdef __USE_LARGEFILE64
int fstat64(int fd, struct stat64* statbuf) {
    SHIM_EXCEPTION_GUARD_BEGIN

    using fstat64_t = int (*)(int, struct stat64*);
    static fstat64_t real_fstat64 = reinterpret_cast<fstat64_t>(dlsym(RTLD_NEXT, "fstat64"));
    if (!real_fstat64) {
        errno = EIO;
        return -1;
    }

    if (fd < kVirtualFdStart) {
        return real_fstat64(fd, statbuf);
    }

    FileMeta* meta = VirtualFDPool::Get().get_meta(fd);
    if (!meta) {
        errno = EBADF;
        return -1;
    }

    posix_probe_record(PosixProbeApi::Fstat64);
    struct stat local_stat {};
    if (fill_virtual_stat(meta, &local_stat) != 0) {
        return -1;
    }
    std::memset(statbuf, 0, sizeof(*statbuf));
    statbuf->st_mode = local_stat.st_mode;
    statbuf->st_nlink = local_stat.st_nlink;
    statbuf->st_size = static_cast<off64_t>(local_stat.st_size);
    statbuf->st_blksize = static_cast<blksize_t>(local_stat.st_blksize);
    statbuf->st_blocks = static_cast<blkcnt64_t>(local_stat.st_blocks);
    return 0;

    SHIM_EXCEPTION_GUARD_END_RETURN(-1)
}
#endif

int stat(const char* pathname, struct stat* statbuf) {
    SHIM_EXCEPTION_GUARD_BEGIN

    using stat_t = int (*)(const char*, struct stat*);
    static stat_t real_stat = reinterpret_cast<stat_t>(dlsym(RTLD_NEXT, "stat"));
    if (!real_stat) {
        errno = EIO;
        return -1;
    }

    if (!is_tachyon_intercept_path(pathname)) {
        return real_stat(pathname, statbuf);
    }

    posix_probe_record(PosixProbeApi::Stat);
    auto& ctx = TachyonShimContext::Get();
    if (!ctx.ready) {
        errno = ENOENT;
        return -1;
    }

    const char* normalized_path = canonical_tachyon_path(pathname);
    FileMeta* meta = find_or_register_readonly_meta(ctx, normalized_path);
    if (!meta) {
        errno = ENOENT;
        return -1;
    }
    const uint64_t logical_file_size = is_unknown_remote_file_size(meta->file_size)
        ? 0
        : meta->file_size;

    std::memset(statbuf, 0, sizeof(*statbuf));
    statbuf->st_mode = static_cast<mode_t>(S_IFREG | 0644);
    statbuf->st_nlink = 1;
    statbuf->st_size = static_cast<off_t>(logical_file_size);
    statbuf->st_blksize = static_cast<blksize_t>(TachyonConfig::Get().page_size);
    statbuf->st_blocks = static_cast<blkcnt_t>((logical_file_size + 511) / 512);
    return 0;

    SHIM_EXCEPTION_GUARD_END_RETURN(-1)
}

} // extern "C"
#endif
