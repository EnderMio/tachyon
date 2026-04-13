#pragma once

#include <cstdint>
#include <string>

namespace Aws::S3 {
class S3Client;
}

class BackgroundFlushPool;
class PageAllocator;
class SharedMemoryManager;
struct FileMeta;
struct FinalizeFailureInfo;
struct MPURuntimeContext;
struct SuperBlock;

using WorkerStartupUploadFileFn = bool (*)(
    Aws::S3::S3Client&,
    SharedMemoryManager&,
    const SuperBlock*,
    const std::string&,
    FileMeta*,
    BackgroundFlushPool*,
    MPURuntimeContext&,
    const char*,
    bool,
    FinalizeFailureInfo*,
    bool*);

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
    MPURuntimeContext& mpu_ctx,
    WorkerStartupUploadFileFn upload_file_fn);

StartupCleanCacheRecoveryStats recover_clean_file_cache_on_startup(
    SharedMemoryManager& shm,
    const SuperBlock* sb,
    PageAllocator& allocator);
