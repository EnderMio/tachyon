#pragma once

#include <cstdint>
class BackgroundTaskPool;
class PageAllocator;
class SharedMemoryManager;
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
