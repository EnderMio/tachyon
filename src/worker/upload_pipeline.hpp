#pragma once

#include <cstddef>
#include <cstdint>
#include <memory>
#include <string>
#include <vector>

#include "worker/background_flush_pool.hpp"

namespace Aws::S3 {
class S3Client;
}

class SharedMemoryManager;
struct FileMeta;
struct FinalizeFailureInfo;
struct MPURuntimeContext;
struct MPUState;
struct SuperBlock;

struct DirtyPartPlan {
    uint32_t part_number = 0;
    uint64_t part_offset = 0;
    uint64_t part_size = 0;
    uint64_t logical_dirty_bytes = 0;
    std::vector<DirtyPageCommitInfo> dirty_pages;
};

bool collect_dirty_part_plans(SharedMemoryManager& shm,
                              const SuperBlock* sb,
                              FileMeta* meta,
                              uint64_t part_size,
                              bool allow_sub_min_tail_part,
                              bool include_clean_parts,
                              std::vector<DirtyPartPlan>& out_plans,
                              std::string* err_msg);

void mark_uploaded_pages_clean(SharedMemoryManager& shm,
                               const SuperBlock* sb,
                               const std::vector<DirtyPageCommitInfo>& dirty_pages);

size_t enqueue_dirty_part_tasks(BackgroundFlushPool* mpu_part_pool,
                                uint32_t meta_offset,
                                const std::shared_ptr<MPUState>& state,
                                const std::vector<DirtyPartPlan>& plans);

bool remote_base_object_covers_range(uint64_t remote_base_object_size,
                                     uint64_t range_start,
                                     uint64_t range_size);

uint32_t reclaim_uploaded_clean_pages_for_uploaded_state(SharedMemoryManager& shm,
                                                         const SuperBlock* sb,
                                                         FileMeta* meta,
                                                         const std::shared_ptr<MPUState>& state,
                                                         bool preserve_partial_tail_part,
                                                         uint32_t max_reclaim_pages,
                                                         bool low_value_only);

bool upload_file_to_s3(Aws::S3::S3Client& s3_client,
                       SharedMemoryManager& shm,
                       const SuperBlock* sb,
                       const std::string& bucket_name,
                       FileMeta* meta,
                       BackgroundFlushPool* mpu_part_pool,
                       MPURuntimeContext& mpu_ctx,
                       const char* reason_tag,
                       bool finalize_upload,
                       FinalizeFailureInfo* out_finalize_failure = nullptr,
                       bool* out_scheduled_dirty_work = nullptr);
