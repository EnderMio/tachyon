#pragma once

#include <cstdint>
#include <string>

namespace Aws::S3 {
class S3Client;
}

class BackgroundTaskPool;
class PageAllocator;
class PerFileRWLockTable;
class SharedMemoryManager;
struct FileMeta;
enum class ManifestEventType : uint32_t;
struct MPURuntimeContext;
struct SuperBlock;

struct WorkerCloseoutContext {
    Aws::S3::S3Client& s3_client;
    SharedMemoryManager& shm;
    SuperBlock* sb;
    const std::string& bucket_name;
    PageAllocator& allocator;
    BackgroundTaskPool& read_miss_pool;
    BackgroundTaskPool& prefetch_pool;
    BackgroundTaskPool& local_durable_pool;
    BackgroundTaskPool& remote_closeout_pool;
    PerFileRWLockTable& per_file_lock_table;
    MPURuntimeContext& mpu_ctx;
};

void acknowledge_sync_request(FileMeta* meta, uint32_t req_seq, int ack_errno);
void handle_fsync_event(WorkerCloseoutContext& ctx, uint32_t meta_offset, uint32_t req_seq);
void handle_file_close_event(WorkerCloseoutContext& ctx, uint32_t meta_offset, uint32_t req_seq);
bool handle_remote_commit_request_event(WorkerCloseoutContext& ctx, uint32_t meta_offset);
