#include "worker/shared_memory_owner.hpp"

#include <chrono>
#include <csignal>
#include <cerrno>
#include <cstdlib>
#include <fstream>
#include <iostream>
#include <limits>
#include <sstream>
#include <string>
#include <thread>

#include "core/config.hpp"
#include "core/per_file_rwlock.hpp"

thread_local uint32_t g_worker_allocator_lock_depth = 0;

namespace {

constexpr uint64_t kSharedMemoryOwnerTakeoverThresholdNs = 5ULL * 1000ULL * 1000ULL * 1000ULL;
constexpr uint64_t kWorkerPerFileOwnerTag = 0x574F524B45520000ULL;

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

}  // namespace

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

FileMeta* meta_from_offset(SharedMemoryManager& shm, const SuperBlock* sb, uint32_t meta_offset) {
    if (!is_valid_meta_offset(sb, meta_offset)) {
        return nullptr;
    }
    return reinterpret_cast<FileMeta*>(shm.get_ptr(meta_offset));
}

void mark_pages_locally_durable(SharedMemoryManager& shm,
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
            std::cerr << "[Worker] CRITICAL: Invalid page offset while marking local durable pages: "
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

void mark_pages_remote_committed_to_local_durable_epoch(
    SharedMemoryManager& shm,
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
            std::cerr << "[Worker] CRITICAL: Invalid page offset while marking remote committed pages: "
                      << page_offset << std::endl;
#ifndef NDEBUG
            std::abort();
#endif
            continue;
        }

        Page* page = reinterpret_cast<Page*>(shm.get_ptr(page_offset));
        const uint32_t local_durable_epoch =
            page->local_durable_epoch.load(std::memory_order_acquire);
        if (local_durable_epoch < info.write_epoch) {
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

uint32_t read_used_pages_with_allocator_lock(const SuperBlock* sb) {
    if (!sb) {
        return 0;
    }
    SuperBlock* mutable_sb = const_cast<SuperBlock*>(sb);
    WorkerAllocatorLockGuard guard(mutable_sb->allocator_lock);
    return mutable_sb->used_pages;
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

uint32_t count_file_pending_remote_commit_pages(SharedMemoryManager& shm,
                                                const SuperBlock* sb,
                                                FileMeta* meta) {
    if (!meta || meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
        return 0;
    }

    uint32_t current = meta->first_page_offset;
    size_t hop_count = 0;
    uint32_t pending_remote_commit_pages = 0;

    while (current != TachyonConfig::NULL_OFFSET) {
        if (++hop_count > sb->total_pages + 1) {
            std::cerr << "[Worker] CRITICAL: Page chain loop detected during pending-remote-commit page count."
                      << std::endl;
#ifndef NDEBUG
            std::abort();
#endif
            return pending_remote_commit_pages;
        }

        if (!is_valid_page_offset(sb, current)) {
            std::cerr << "[Worker] CRITICAL: Invalid page offset during pending-remote-commit page count: "
                      << current << std::endl;
#ifndef NDEBUG
            std::abort();
#endif
            return pending_remote_commit_pages;
        }

        Page* page = reinterpret_cast<Page*>(shm.get_ptr(current));
        if (page_has_pending_remote_commit_writes(page)) {
            pending_remote_commit_pages++;
        }
        current = page->next_offset;
    }

    return pending_remote_commit_pages;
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
            std::cerr << "[Worker] CRITICAL: Page chain loop detected during pinned-page count."
                      << std::endl;
#ifndef NDEBUG
            std::abort();
#endif
            return pinned_pages;
        }

        if (!is_valid_page_offset(sb, current)) {
            std::cerr << "[Worker] CRITICAL: Invalid page offset during pinned-page count: "
                      << current << std::endl;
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

uint64_t worker_lock_owner_session_id(const SuperBlock* sb) {
    if (!sb) {
        return kWorkerPerFileOwnerTag;
    }
    const uint64_t session_id = sb->session_id.load(std::memory_order_acquire);
    return session_id ^ kWorkerPerFileOwnerTag;
}

uint64_t resolve_worker_startup_session_id(bool is_creator,
                                           uint64_t existing_session_id,
                                           uint64_t generated_session_id) {
    if (is_creator || existing_session_id == 0) {
        return generated_session_id;
    }
    return existing_session_id;
}

void mark_worker_startup_syncing_after_owner_claim(SuperBlock* sb) {
    if (!sb) {
        return;
    }
    sb->last_error.store(static_cast<uint32_t>(TachyonError::NONE), std::memory_order_release);
    sb->state.store(SharedMemoryState::SYNCING, std::memory_order_release);
}

bool file_contains_page(SharedMemoryManager& shm,
                        const SuperBlock* sb,
                        const FileMeta* meta,
                        uint32_t page_offset) {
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

uint32_t find_meta_offset_for_page(SharedMemoryManager& shm,
                                   const SuperBlock* sb,
                                   uint32_t page_offset) {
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

SharedMemoryOwnerHeartbeatLoop::SharedMemoryOwnerHeartbeatLoop(SuperBlock* sb,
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

SharedMemoryOwnerHeartbeatLoop::~SharedMemoryOwnerHeartbeatLoop() {
    if (!running_.exchange(false, std::memory_order_relaxed)) {
        return;
    }
    if (thread_.joinable()) {
        thread_.join();
    }
    release_shared_memory_owner_if_owned(sb_, self_pid_, self_start_time_ticks_);
}
