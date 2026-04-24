#pragma once

#include <string>

namespace Aws::S3 {
class S3Client;
}

class BackgroundTaskPool;
class PageAllocator;
class SharedMemoryManager;
struct FileMeta;
struct FinalizeFailureInfo;
struct MPURuntimeContext;
struct SuperBlock;

using WorkerFinalizeUploadFn = bool (*)(
    Aws::S3::S3Client&,
    SharedMemoryManager&,
    const SuperBlock*,
    const std::string&,
    FileMeta*,
    BackgroundTaskPool*,
    MPURuntimeContext&,
    const char*,
    FinalizeFailureInfo*,
    bool*);

void maybe_run_adaptive_eviction(Aws::S3::S3Client& s3_client,
                                 SharedMemoryManager& shm,
                                 SuperBlock* sb,
                                 PageAllocator& allocator,
                                 const std::string& bucket_name,
                                 BackgroundTaskPool* read_miss_pool,
                                 BackgroundTaskPool* prefetch_pool,
                                 BackgroundTaskPool* local_durable_pool,
                                 BackgroundTaskPool* remote_mpu_upload_pool,
                                 MPURuntimeContext& mpu_ctx,
                                 WorkerFinalizeUploadFn finalize_upload_fn);
