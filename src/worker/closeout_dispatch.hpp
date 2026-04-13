#pragma once

#include <cstdint>
#include <string>

namespace Aws::S3 {
class S3Client;
}

class BackgroundFlushPool;
class PageAllocator;
class PerFileRWLockTable;
class SharedMemoryManager;
struct FileMeta;
struct MPURuntimeContext;
struct SuperBlock;

struct WorkerCloseoutContext {
    Aws::S3::S3Client& s3_client;
    SharedMemoryManager& shm;
    SuperBlock* sb;
    const std::string& bucket_name;
    PageAllocator& allocator;
    BackgroundFlushPool& flush_pool;
    BackgroundFlushPool& read_miss_pool;
    BackgroundFlushPool& prefetch_pool;
    BackgroundFlushPool& mpu_part_pool;
    PerFileRWLockTable& per_file_lock_table;
    MPURuntimeContext& mpu_ctx;
};

void acknowledge_sync_request(FileMeta* meta, uint32_t req_seq, int ack_errno);
void handle_fsync_event(WorkerCloseoutContext& ctx, uint32_t meta_offset, uint32_t req_seq);
void handle_file_close_event(WorkerCloseoutContext& ctx, uint32_t meta_offset, uint32_t req_seq);
