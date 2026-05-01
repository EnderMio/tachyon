#pragma once

#include <atomic>
#include <cstdint>
#include <thread>
#include <vector>

#include "core/config.hpp"
#include "core/layout.hpp"
#include "core/shm_manager.hpp"
#include "worker/background_task_pool.hpp"

extern thread_local uint32_t g_worker_allocator_lock_depth;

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

uint64_t worker_realtime_now_ns();
bool read_proc_start_time_ticks(uint32_t pid, uint64_t* out_ticks);
uint32_t page_desc_area_start(const SuperBlock* sb);
bool is_valid_page_offset(const SuperBlock* sb, uint32_t page_offset);
bool is_valid_meta_offset(const SuperBlock* sb, uint32_t meta_offset);
FileMeta* meta_from_offset(SharedMemoryManager& shm, const SuperBlock* sb, uint32_t meta_offset);
inline bool page_has_pending_remote_commit_writes(const Page* page) {
    const uint32_t write_epoch = page->write_epoch.load(std::memory_order_acquire);
    const uint32_t committed_epoch = page->committed_epoch.load(std::memory_order_acquire);
    return write_epoch != committed_epoch;
}
inline bool page_has_non_local_durable_writes(const Page* page) {
    const uint32_t write_epoch = page->write_epoch.load(std::memory_order_acquire);
    const uint32_t local_durable_epoch =
        page->local_durable_epoch.load(std::memory_order_acquire);
    return write_epoch != local_durable_epoch;
}
inline bool page_has_remote_commit_debt(const Page* page) {
    const uint32_t local_durable_epoch =
        page->local_durable_epoch.load(std::memory_order_acquire);
    const uint32_t committed_epoch = page->committed_epoch.load(std::memory_order_acquire);
    return local_durable_epoch != committed_epoch;
}
void mark_pages_locally_durable(SharedMemoryManager& shm,
                                const SuperBlock* sb,
                                const std::vector<DirtyPageCommitInfo>& dirty_pages);
void mark_pages_remote_committed_to_local_durable_epoch(
    SharedMemoryManager& shm,
    const SuperBlock* sb,
    const std::vector<DirtyPageCommitInfo>& dirty_pages);
bool resolve_meta_offset(SharedMemoryManager& shm,
                         const SuperBlock* sb,
                         FileMeta* meta,
                         uint32_t* out_meta_offset);
uint32_t read_used_pages_with_allocator_lock(const SuperBlock* sb);
uint32_t count_file_resident_pages(SharedMemoryManager& shm, const SuperBlock* sb, FileMeta* meta);
uint32_t count_file_pending_remote_commit_pages(SharedMemoryManager& shm,
                                                const SuperBlock* sb,
                                                FileMeta* meta);
uint32_t count_file_pinned_pages(SharedMemoryManager& shm, const SuperBlock* sb, FileMeta* meta);
uint64_t resolve_worker_startup_session_id(bool is_creator,
                                           uint64_t existing_session_id,
                                           uint64_t generated_session_id);
void mark_worker_startup_syncing_after_owner_claim(SuperBlock* sb);
uint64_t worker_lock_owner_session_id(const SuperBlock* sb);
bool file_contains_page(SharedMemoryManager& shm,
                        const SuperBlock* sb,
                        const FileMeta* meta,
                        uint32_t page_offset);
uint32_t find_meta_offset_for_page(SharedMemoryManager& shm,
                                   const SuperBlock* sb,
                                   uint32_t page_offset);

struct PerFileLockObsSnapshot {
    uint64_t owner_session = 0;
    uint64_t lock_epoch = 0;
};

PerFileLockObsSnapshot snapshot_per_file_lock_obs(const SuperBlock* sb, uint32_t meta_offset);
bool verify_per_file_lock_order(const char* reason_tag, uint32_t meta_offset);
bool verify_network_call_outside_allocator_lock(const char* reason_tag, const char* op_name);

bool claim_shared_memory_owner(SuperBlock* sb,
                               bool is_creator,
                               uint32_t self_pid,
                               uint64_t self_start_time_ticks,
                               uint64_t self_heartbeat_ns);

class SharedMemoryOwnerHeartbeatLoop {
public:
    SharedMemoryOwnerHeartbeatLoop(SuperBlock* sb,
                                   uint32_t self_pid,
                                   uint64_t self_start_time_ticks);
    ~SharedMemoryOwnerHeartbeatLoop();

    SharedMemoryOwnerHeartbeatLoop(const SharedMemoryOwnerHeartbeatLoop&) = delete;
    SharedMemoryOwnerHeartbeatLoop& operator=(const SharedMemoryOwnerHeartbeatLoop&) = delete;

private:
    SuperBlock* sb_ = nullptr;
    uint32_t self_pid_ = 0;
    uint64_t self_start_time_ticks_ = 0;
    std::atomic<bool> running_{false};
    std::thread thread_;
};
