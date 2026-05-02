#pragma once

#include <cstdint>
#include <filesystem>
#include <functional>
#include <string>

#include "worker/manifest_journal.hpp"

class BackgroundTaskPool;
class PageAllocator;
class SharedMemoryManager;
struct FileMeta;
struct Page;
struct SuperBlock;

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

struct StartupReadMissRecoveryStats {
    uint32_t scanned_files = 0;
    uint32_t fetching_pages = 0;
    uint32_t recovered_pages = 0;
    uint32_t failed_pages = 0;
};

using StartupReadMissRecoveryFn = std::function<bool(uint32_t page_offset,
                                                     uint32_t meta_offset,
                                                     Page* page)>;

StartupDirtyOrphanRecoveryStats recover_dirty_orphan_files_on_startup(
    SharedMemoryManager& shm,
    const SuperBlock* sb,
    PageAllocator& allocator,
    BackgroundTaskPool* remote_closeout_pool);

StartupCleanCacheRecoveryStats recover_clean_file_cache_on_startup(
    SharedMemoryManager& shm,
    const SuperBlock* sb,
    PageAllocator& allocator);

StartupReadMissRecoveryStats recover_stale_read_miss_pages_on_startup(
    SharedMemoryManager& shm,
    const SuperBlock* sb,
    const StartupReadMissRecoveryFn& recover_page);

bool validate_recovered_manifest_wal_refs_against_shared_memory(
    SharedMemoryManager& shm,
    const SuperBlock* sb,
    const tachyon::worker::manifest_journal::ManifestJournalRecoveryState& recovery_state,
    const std::filesystem::path& wal_path,
    std::string* error);
