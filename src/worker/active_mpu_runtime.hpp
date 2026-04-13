#pragma once

#include <atomic>
#include <condition_variable>
#include <cstdint>
#include <memory>
#include <mutex>
#include <string>
#include <unordered_map>
#include <vector>

#include <aws/core/utils/memory/stl/AWSString.h>

#include "core/config.hpp"

namespace Aws::S3 {
class S3Client;
}

struct FileMeta;
struct MPURuntimeContext;
class SharedMemoryManager;
struct SuperBlock;
struct PageFlushTask;

struct BenchQ3UploadCounters {
    uint64_t put_object_requests = 0;
    uint64_t create_multipart_upload_requests = 0;
    uint64_t upload_part_requests = 0;
    uint64_t complete_multipart_upload_requests = 0;
    uint64_t abort_multipart_upload_requests = 0;
    uint64_t logical_dirty_bytes = 0;
    int retry_max = 0;
    int retries_triggered = 0;
};

enum class FinalizeFailureClass : uint8_t {
    NONE = 0,
    REMOTE_BASE_PROBE = 1,
    GENERAL = 2,
};

const char* finalize_failure_class_to_cstr(FinalizeFailureClass failure_class);

struct FinalizeFailureInfo {
    FinalizeFailureClass failure_class = FinalizeFailureClass::NONE;
    bool retryable = false;
    uint32_t part_number = 0;
    uint64_t part_offset = 0;
    uint64_t part_size = 0;
    int http_code = 0;
    std::string detail;

    bool has_failure() const {
        return failure_class != FinalizeFailureClass::NONE;
    }
};

void set_finalize_failure_info(FinalizeFailureInfo* failure_info,
                               FinalizeFailureClass failure_class,
                               bool retryable,
                               const std::string& detail,
                               uint32_t part_number = 0,
                               uint64_t part_offset = 0,
                               uint64_t part_size = 0,
                               int http_code = 0);

struct MPUState {
    uint32_t meta_offset = TachyonConfig::NULL_OFFSET;
    Aws::String key;
    Aws::String upload_id;
    uint64_t file_size = 0;
    uint64_t part_size = 0;
    uint64_t base_object_size = 0;
    uint32_t expected_parts = 0;
    uint32_t pending_parts = 0;
    std::atomic<bool> base_object_ready{false};
    bool base_object_probe_attempted = false;
    bool remote_base_reprobe_required = false;
    bool finalize_closure_pending = false;
    bool failed = false;
    std::string error_message;
    FinalizeFailureInfo last_failure_info;
    std::vector<Aws::String> etags_by_part;
    std::vector<bool> committed_parts;
    std::vector<bool> inflight_parts;
    std::vector<uint64_t> uploaded_part_sizes;
    uint64_t successful_upload_parts = 0;
    uint64_t successful_upload_bytes = 0;
    BenchQ3UploadCounters bench_q3;
    std::mutex mutex;
    std::condition_variable cv;
};

struct BenchQ3UploadSnapshot {
    BenchQ3UploadCounters counters;
    uint64_t file_size = 0;
    uint64_t upload_bytes = 0;
};

int bench_q3_retry_max();
Aws::String key_from_meta(const FileMeta* meta);
bool ensure_part_trackers_unlocked(MPUState& state, uint32_t required_parts, std::string* err_msg);
std::shared_ptr<MPUState> find_active_mpu_state(MPURuntimeContext& mpu_ctx, uint32_t meta_offset);
uint32_t compute_part_count_for_file(uint64_t file_size, uint64_t part_size, std::string* err_msg);
bool s3_request_error_is_retryable(int http_code,
                                   const std::string& exception_name,
                                   const std::string& error_message);

struct MissingFinalizePart {
    uint32_t part_number = 0;
    uint64_t part_offset = 0;
    uint64_t part_size = 0;
};

bool collect_missing_finalize_parts(const FileMeta* meta,
                                    const std::shared_ptr<MPUState>& state,
                                    std::vector<MissingFinalizePart>* out_parts,
                                    std::string* err_msg);
bool active_mpu_has_materializable_missing_finalize_parts_work(
    const FileMeta* meta,
    const std::shared_ptr<MPUState>& state);
bool any_file_has_materializable_missing_finalize_parts_work(
    SharedMemoryManager& shm,
    const SuperBlock* sb,
    MPURuntimeContext& mpu_ctx);
bool probe_remote_base_object_ready(Aws::S3::S3Client& s3_client,
                                    const std::string& bucket_name,
                                    const Aws::String& key_name,
                                    const std::shared_ptr<MPUState>& state,
                                    const char* reason_tag,
                                    bool* out_ready,
                                    uint64_t* out_size,
                                    std::string* err_msg,
                                    FinalizeFailureInfo* out_failure = nullptr);
bool ensure_active_mpu_state(Aws::S3::S3Client& s3_client,
                             const std::string& bucket_name,
                             uint32_t meta_offset,
                             FileMeta* meta,
                             uint64_t part_size,
                             MPURuntimeContext& mpu_ctx,
                             const char* reason_tag,
                             BenchQ3UploadCounters* bench_q3_counters,
                             std::shared_ptr<MPUState>* out_state,
                             std::string* err_msg,
                             FinalizeFailureInfo* out_failure = nullptr);
bool upload_part_copy_error_is_retryable(int http_code,
                                         const std::string& exception_name,
                                         const std::string& error_message);
bool finalize_errno_is_retryable(int error_code);
using ResidentFinalizePartUploadFn = void (*)(
    Aws::S3::S3Client&,
    SharedMemoryManager&,
    const SuperBlock*,
    const std::string&,
    const PageFlushTask&);
bool upload_missing_finalize_part_from_resident(Aws::S3::S3Client& s3_client,
                                                SharedMemoryManager& shm,
                                                const SuperBlock* sb,
                                                const std::string& bucket_name,
                                                const std::shared_ptr<MPUState>& state,
                                                uint32_t meta_offset,
                                                uint32_t part_number,
                                                uint64_t part_offset,
                                                uint64_t part_size,
                                                ResidentFinalizePartUploadFn upload_part_fn,
                                                std::string* err_msg,
                                                FinalizeFailureInfo* failure_info);
bool upload_missing_finalize_part_from_remote_copy(Aws::S3::S3Client& s3_client,
                                                   const std::string& bucket_name,
                                                   const std::shared_ptr<MPUState>& state,
                                                   uint32_t part_number,
                                                   uint64_t part_offset,
                                                   uint64_t part_size,
                                                   const char* reason_tag,
                                                   std::string* err_msg,
                                                   FinalizeFailureInfo* failure_info);

enum class MPUPartFailureDisposition : uint8_t {
    STICKY_FATAL = 0,
    RETRYABLE_ATTEMPT = 1,
};

BenchQ3UploadSnapshot snapshot_bench_q3_upload(const std::shared_ptr<MPUState>& state);
FinalizeFailureInfo snapshot_mpu_state_failure_info(const std::shared_ptr<MPUState>& state);
void record_active_mpu_finalize_failure(const std::shared_ptr<MPUState>& state,
                                        FinalizeFailureInfo failure_info,
                                        const std::string& fallback_detail);
bool should_persist_finalize_failure_info(const FinalizeFailureInfo& failure_info);
void finish_mpu_part_task(const std::shared_ptr<MPUState>& state,
                          uint32_t part_number,
                          bool success,
                          const Aws::String& etag,
                          uint64_t uploaded_part_size,
                          const std::string& error_message,
                          MPUPartFailureDisposition failure_disposition,
                          const FinalizeFailureInfo* failure_info = nullptr);
bool wait_for_all_mpu_parts(const std::shared_ptr<MPUState>& state, std::string* err_msg);

struct MPURuntimeContext {
    std::unordered_map<uint32_t, std::shared_ptr<MPUState>> active_states;
    std::mutex active_states_mutex;

    std::unordered_map<uint32_t, std::shared_ptr<std::mutex>> file_upload_locks;
    std::mutex file_upload_locks_mutex;
};

struct ActiveMPULifecycleSnapshot {
    bool has_state = false;
    bool finalize_closure_pending = false;
    bool failed = false;
    bool has_inflight_parts = false;
    uint32_t pending_parts = 0;
    std::string error_message;
};

ActiveMPULifecycleSnapshot snapshot_active_mpu_lifecycle_state(
    const std::shared_ptr<MPUState>& state);
bool active_mpu_terminal_failure_cleanup_safe(const ActiveMPULifecycleSnapshot& snapshot);
bool cleanup_terminal_failed_active_mpu_state(MPURuntimeContext& mpu_ctx,
                                              uint32_t meta_offset,
                                              const char* source_tag);
bool active_mpu_states_block_pressure_open(MPURuntimeContext& mpu_ctx, const char* source_tag);
void unregister_active_mpu_state(MPURuntimeContext& mpu_ctx, uint32_t meta_offset);
bool abort_mpu_upload(Aws::S3::S3Client& s3_client,
                      const std::string& bucket_name,
                      const std::shared_ptr<MPUState>& state,
                      const char* reason_tag);
