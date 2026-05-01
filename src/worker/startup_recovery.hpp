#pragma once

#include <cstdint>
#include <filesystem>
#include <string>

#include "worker/manifest_journal.hpp"

class BackgroundTaskPool;
class PageAllocator;
class SharedMemoryManager;
struct FileMeta;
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

StartupDirtyOrphanRecoveryStats recover_dirty_orphan_files_on_startup(
    SharedMemoryManager& shm,
    const SuperBlock* sb,
    PageAllocator& allocator,
    BackgroundTaskPool* remote_closeout_pool);

StartupCleanCacheRecoveryStats recover_clean_file_cache_on_startup(
    SharedMemoryManager& shm,
    const SuperBlock* sb,
    PageAllocator& allocator);

bool validate_recovered_manifest_wal_refs_against_shared_memory(
    SharedMemoryManager& shm,
    const SuperBlock* sb,
    const tachyon::worker::manifest_journal::ManifestJournalRecoveryState& recovery_state,
    const std::filesystem::path& wal_path,
    std::string* error);
