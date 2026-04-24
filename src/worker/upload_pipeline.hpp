#pragma once

#include <cstddef>
#include <cstdint>
#include <memory>
#include <string>
#include <vector>

#include "worker/background_task_pool.hpp"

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

enum class DirtyPlanSelection : uint8_t {
    REMOTE_UNCOMMITTED = 0,
    NON_LOCAL_DURABLE = 1,
};

bool collect_dirty_part_plans(SharedMemoryManager& shm,
                              const SuperBlock* sb,
                              FileMeta* meta,
                              uint64_t part_size,
                              bool allow_sub_min_tail_part,
                              bool include_clean_parts,
                              DirtyPlanSelection selection,
                              std::vector<DirtyPartPlan>& out_plans,
                              std::string* err_msg);

void mark_uploaded_pages_clean(SharedMemoryManager& shm,
                               const SuperBlock* sb,
                               const std::vector<DirtyPageCommitInfo>& dirty_pages);

bool remote_base_object_covers_range(uint64_t remote_base_object_size,
                                     uint64_t range_start,
                                     uint64_t range_size);

bool schedule_file_local_durable_work(SharedMemoryManager& shm,
                                      const SuperBlock* sb,
                                      FileMeta* meta,
                                      BackgroundTaskPool* local_durable_pool,
                                      const char* reason_tag,
                                      bool* out_scheduled_dirty_work = nullptr,
                                      bool wait_for_local_durable = false);

bool dispatch_publish_intent_to_local_durable_work(SharedMemoryManager& shm,
                                                   const SuperBlock* sb,
                                                   uint32_t payload_offset,
                                                   uint32_t meta_offset,
                                                   BackgroundTaskPool* local_durable_pool,
                                                   bool* out_scheduled_dirty_work = nullptr);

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
                       BackgroundTaskPool* mpu_part_pool,
                       MPURuntimeContext& mpu_ctx,
                       const char* reason_tag,
                       FinalizeFailureInfo* out_finalize_failure = nullptr,
                       bool* out_scheduled_dirty_work = nullptr);
