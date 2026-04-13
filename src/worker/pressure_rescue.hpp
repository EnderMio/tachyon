#pragma once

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

using WorkerUploadFileToS3Fn = bool (*)(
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

void maybe_run_adaptive_eviction(Aws::S3::S3Client& s3_client,
                                 SharedMemoryManager& shm,
                                 SuperBlock* sb,
                                 PageAllocator& allocator,
                                 const std::string& bucket_name,
                                 BackgroundFlushPool* flush_pool,
                                 BackgroundFlushPool* read_miss_pool,
                                 BackgroundFlushPool* prefetch_pool,
                                 BackgroundFlushPool* mpu_part_pool,
                                 MPURuntimeContext& mpu_ctx,
                                 WorkerUploadFileToS3Fn upload_file_fn);
