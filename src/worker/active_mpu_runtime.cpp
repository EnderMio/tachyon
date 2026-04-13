#include "worker/active_mpu_runtime.hpp"

#include <algorithm>
#include <cerrno>
#include <chrono>
#include <cstdlib>
#include <iostream>
#include <limits>
#include <sstream>
#include <thread>
#include <utility>

#include <aws/core/http/HttpTypes.h>
#include <aws/s3/S3Client.h>
#include <aws/s3/model/AbortMultipartUploadRequest.h>
#include <aws/s3/model/CreateMultipartUploadRequest.h>
#include <aws/s3/model/HeadObjectRequest.h>
#include <aws/s3/model/UploadPartCopyRequest.h>

#include "core/file_crc32.hpp"
#include "core/layout.hpp"
#include "core/s3_multipart_limits.hpp"
#include "core/shm_manager.hpp"
#include "worker/background_flush_pool.hpp"
#include "worker/remote_base_fetch_guard.hpp"
#include "worker/shared_memory_owner.hpp"
#include "worker/worker_runtime_tuning.hpp"

namespace {

bool load_materialized_base_object_size(const FileMeta* meta, uint64_t* out_file_size) {
    uint32_t crc32 = 0;
    uint64_t file_size = 0;
    if (!meta || !out_file_size) {
        return false;
    }
    if (!load_file_crc32_metadata(meta, &crc32, &file_size) || file_size == 0) {
        return false;
    }
    *out_file_size = file_size;
    return true;
}

bool reserve_sync_finalize_part_task(const std::shared_ptr<MPUState>& state,
                                     uint32_t part_number,
                                     std::string* err_msg) {
    if (!state || part_number == 0) {
        if (err_msg) {
            *err_msg = "invalid args while reserving finalize part task";
        }
        return false;
    }

    std::lock_guard<std::mutex> guard(state->mutex);
    std::string part_count_err;
    if (!ensure_part_trackers_unlocked(*state, part_number, &part_count_err)) {
        state->failed = true;
        state->error_message = part_count_err;
        if (err_msg) {
            *err_msg = part_count_err;
        }
        return false;
    }

    const size_t idx = static_cast<size_t>(part_number - 1);
    if (!state->etags_by_part[idx].empty()) {
        return true;
    }
    if (state->inflight_parts[idx]) {
        if (err_msg) {
            *err_msg = "part already inflight while reserving finalize part task";
        }
        return false;
    }

    state->inflight_parts[idx] = true;
    state->pending_parts++;
    return true;
}

}  // namespace

const char* finalize_failure_class_to_cstr(FinalizeFailureClass failure_class) {
    switch (failure_class) {
        case FinalizeFailureClass::NONE:
            return "NA";
        case FinalizeFailureClass::REMOTE_BASE_PROBE:
            return "remote_base_probe";
        case FinalizeFailureClass::GENERAL:
            return "general";
    }
    return "unknown";
}

void set_finalize_failure_info(FinalizeFailureInfo* failure_info,
                               FinalizeFailureClass failure_class,
                               bool retryable,
                               const std::string& detail,
                               uint32_t part_number,
                               uint64_t part_offset,
                               uint64_t part_size,
                               int http_code) {
    if (!failure_info) {
        return;
    }
    failure_info->failure_class = failure_class;
    failure_info->retryable = retryable;
    failure_info->part_number = part_number;
    failure_info->part_offset = part_offset;
    failure_info->part_size = part_size;
    failure_info->http_code = http_code;
    failure_info->detail = detail;
}

int bench_q3_retry_max() {
    return std::max(0, g_worker_runtime_tuning.upload_retry_count.value - 1);
}

Aws::String key_from_meta(const FileMeta* meta) {
    if (!meta) {
        return Aws::String();
    }
    const char* key_name = (meta->filename[0] == '/') ? meta->filename + 1 : meta->filename;
    return Aws::String(key_name);
}

bool ensure_part_trackers_unlocked(MPUState& state, uint32_t required_parts, std::string* err_msg) {
    if (required_parts > tachyon::s3::kMultipartMaxParts) {
        if (err_msg) {
            *err_msg = "required MPU parts exceed S3 limit";
        }
        return false;
    }

    const size_t want = static_cast<size_t>(required_parts);
    if (state.etags_by_part.size() < want) {
        state.etags_by_part.resize(want);
    }
    if (state.committed_parts.size() < want) {
        state.committed_parts.resize(want, false);
    }
    if (state.inflight_parts.size() < want) {
        state.inflight_parts.resize(want, false);
    }
    if (state.uploaded_part_sizes.size() < want) {
        state.uploaded_part_sizes.resize(want, 0);
    }
    state.expected_parts = std::max<uint32_t>(state.expected_parts, required_parts);
    return true;
}

std::shared_ptr<MPUState> find_active_mpu_state(MPURuntimeContext& mpu_ctx, uint32_t meta_offset) {
    std::lock_guard<std::mutex> guard(mpu_ctx.active_states_mutex);
    auto it = mpu_ctx.active_states.find(meta_offset);
    if (it == mpu_ctx.active_states.end()) {
        return nullptr;
    }
    return it->second;
}

uint32_t compute_part_count_for_file(uint64_t file_size, uint64_t part_size, std::string* err_msg) {
    if (part_size == 0) {
        if (err_msg) {
            *err_msg = "part size is zero while computing part count";
        }
        return 0;
    }
    if (file_size == 0) {
        return 0;
    }

    const uint64_t part_count64 = (file_size + part_size - 1) / part_size;
    if (part_count64 == 0 ||
        part_count64 > static_cast<uint64_t>(tachyon::s3::kMultipartMaxParts)) {
        if (err_msg) {
            *err_msg = "invalid MPU part count";
        }
        return 0;
    }
    return static_cast<uint32_t>(part_count64);
}

bool s3_request_error_is_retryable(int http_code,
                                   const std::string& exception_name,
                                   const std::string& error_message) {
    if (http_code == 408 || http_code == 429 ||
        http_code == 500 || http_code == 502 ||
        http_code == 503 || http_code == 504) {
        return true;
    }

    const std::string combined =
        tachyon::worker::remote_base_fetch_guard_lowercase_copy(exception_name + " " + error_message);
    return combined.find("timeout") != std::string::npos ||
           combined.find("throttl") != std::string::npos ||
           combined.find("slowdown") != std::string::npos ||
           combined.find("internal error") != std::string::npos ||
           combined.find("temporar") != std::string::npos ||
           combined.find("service unavailable") != std::string::npos;
}

bool collect_missing_finalize_parts(const FileMeta* meta,
                                    const std::shared_ptr<MPUState>& state,
                                    std::vector<MissingFinalizePart>* out_parts,
                                    std::string* err_msg) {
    if (!meta || !state || !out_parts) {
        if (err_msg) {
            *err_msg = "invalid args while collecting missing finalize parts";
        }
        return false;
    }

    out_parts->clear();
    const uint32_t required_parts =
        compute_part_count_for_file(meta->file_size, state->part_size, err_msg);
    if (required_parts == 0) {
        return meta->file_size == 0;
    }

    std::lock_guard<std::mutex> guard(state->mutex);
    if (!ensure_part_trackers_unlocked(*state, required_parts, err_msg)) {
        return false;
    }

    for (uint32_t part_number = 1; part_number <= required_parts; ++part_number) {
        const size_t idx = static_cast<size_t>(part_number - 1);
        if (!state->etags_by_part[idx].empty()) {
            continue;
        }
        const uint64_t part_offset = static_cast<uint64_t>(part_number - 1) * state->part_size;
        const uint64_t remain = meta->file_size - part_offset;
        out_parts->push_back(MissingFinalizePart{
            .part_number = part_number,
            .part_offset = part_offset,
            .part_size = std::min<uint64_t>(state->part_size, remain),
        });
    }

    return true;
}

bool active_mpu_has_materializable_missing_finalize_parts_work(
    const FileMeta* meta,
    const std::shared_ptr<MPUState>& state) {
    if (!meta || !state || state->part_size == 0 || meta->file_size == 0) {
        return false;
    }

    uint32_t required_parts = 0;
    std::vector<Aws::String> etags_by_part;
    {
        std::lock_guard<std::mutex> guard(state->mutex);
        std::string part_count_err;
        required_parts = compute_part_count_for_file(meta->file_size, state->part_size, &part_count_err);
        if (required_parts == 0 || !part_count_err.empty()) {
            return false;
        }
        if (!ensure_part_trackers_unlocked(*state, required_parts, &part_count_err)) {
            return false;
        }
        etags_by_part = state->etags_by_part;
    }

    for (uint32_t part_number = 1; part_number <= required_parts; ++part_number) {
        const size_t idx = static_cast<size_t>(part_number - 1);
        if (idx < etags_by_part.size() && etags_by_part[idx].empty()) {
            return true;
        }
    }

    return false;
}

bool any_file_has_materializable_missing_finalize_parts_work(
    SharedMemoryManager& shm,
    const SuperBlock* sb,
    MPURuntimeContext& mpu_ctx) {
    if (!sb) {
        return false;
    }

    auto* metas =
        reinterpret_cast<FileMeta*>(static_cast<char*>(shm.get_base()) + sb->meta_area_offset);
    for (uint32_t i = 0; i < sb->max_files; ++i) {
        FileMeta* meta = &metas[i];
        if (!meta->is_valid || meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
            continue;
        }

        const uint32_t meta_offset = static_cast<uint32_t>(shm.get_offset(meta));
        const auto active_state = find_active_mpu_state(mpu_ctx, meta_offset);
        if (active_mpu_has_materializable_missing_finalize_parts_work(meta, active_state)) {
            return true;
        }
    }

    return false;
}

bool probe_remote_base_object_ready(Aws::S3::S3Client& s3_client,
                                    const std::string& bucket_name,
                                    const Aws::String& key_name,
                                    const std::shared_ptr<MPUState>& state,
                                    const char* reason_tag,
                                    bool* out_ready,
                                    uint64_t* out_size,
                                    std::string* err_msg,
                                    FinalizeFailureInfo* out_failure) {
    if (!state || !out_ready) {
        if (err_msg) {
            *err_msg = "invalid args for remote base-object probe";
        }
        return false;
    }

    {
        std::lock_guard<std::mutex> guard(state->mutex);
        const bool base_object_ready = state->base_object_ready.load(std::memory_order_acquire);
        if (tachyon::worker::remote_base_probe_cache_can_short_circuit(
                base_object_ready,
                state->base_object_probe_attempted,
                state->remote_base_reprobe_required)) {
            *out_ready = true;
            if (!base_object_ready) {
                *out_ready = false;
                if (out_size) {
                    *out_size = 0;
                }
                return true;
            }
            if (out_size) {
                *out_size = state->base_object_size;
            }
            return true;
        }
        if (base_object_ready) {
            *out_ready = true;
            if (out_size) {
                *out_size = state->base_object_size;
            }
            return true;
        }
        if (state->base_object_probe_attempted && !state->remote_base_reprobe_required) {
            *out_ready = false;
            if (out_size) {
                *out_size = 0;
            }
            return true;
        }
    }

    Aws::S3::Model::HeadObjectRequest head_req;
    head_req.SetBucket(bucket_name.c_str());
    head_req.SetKey(key_name);

    if (!verify_network_call_outside_allocator_lock(reason_tag, "HeadObject")) {
        if (err_msg) {
            *err_msg = "HeadObject blocked by allocator_lock guard";
        }
        set_finalize_failure_info(
            out_failure,
            FinalizeFailureClass::REMOTE_BASE_PROBE,
            false,
            "HeadObject blocked by allocator_lock guard");
        return false;
    }

    const auto head_outcome = s3_client.HeadObject(head_req);
    bool remote_ready = false;
    uint64_t remote_size = 0;
    bool remote_base_reprobe_required = false;
    if (head_outcome.IsSuccess()) {
        remote_size = static_cast<uint64_t>(head_outcome.GetResult().GetContentLength());
        remote_ready = remote_size > 0;
    } else {
        const auto response_code = head_outcome.GetError().GetResponseCode();
        if (response_code != Aws::Http::HttpResponseCode::NOT_FOUND) {
            if (err_msg) {
                *err_msg = "HeadObject failed: " + head_outcome.GetError().GetMessage();
            }
            set_finalize_failure_info(
                out_failure,
                FinalizeFailureClass::REMOTE_BASE_PROBE,
                tachyon::worker::remote_base_fetch_should_retry(
                    static_cast<int>(response_code),
                    head_outcome.GetError().GetExceptionName(),
                    head_outcome.GetError().GetMessage()),
                err_msg ? *err_msg : "HeadObject failed",
                0,
                0,
                0,
                static_cast<int>(response_code));
            return false;
        }
        remote_base_reprobe_required = tachyon::worker::remote_base_probe_miss_requires_reprobe(
            static_cast<int>(response_code),
            head_outcome.GetError().GetExceptionName(),
            head_outcome.GetError().GetMessage());
    }

    {
        std::lock_guard<std::mutex> guard(state->mutex);
        state->base_object_probe_attempted = true;
        state->remote_base_reprobe_required = remote_base_reprobe_required;
        state->base_object_size = remote_ready ? remote_size : 0;
        state->base_object_ready.store(remote_ready, std::memory_order_release);
    }
    *out_ready = remote_ready;
    if (out_size) {
        *out_size = remote_ready ? remote_size : 0;
    }
    return true;
}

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
                             FinalizeFailureInfo* out_failure) {
    if (!meta || !out_state) {
        if (err_msg) {
            *err_msg = "invalid args for ensure_active_mpu_state";
        }
        return false;
    }

    if (auto existing = find_active_mpu_state(mpu_ctx, meta_offset)) {
        uint64_t materialized_base_size = 0;
        const bool materialized_base_ready =
            load_materialized_base_object_size(meta, &materialized_base_size);
        if (!materialized_base_ready) {
            bool remote_ready = false;
            uint64_t remote_size = 0;
            std::string probe_err;
            if (!probe_remote_base_object_ready(
                    s3_client,
                    bucket_name,
                    existing->key,
                    existing,
                    reason_tag,
                    &remote_ready,
                    &remote_size,
                    &probe_err,
                    out_failure)) {
                if (err_msg) {
                    *err_msg = probe_err;
                }
                return false;
            }
        }
        std::lock_guard<std::mutex> guard(existing->mutex);
        existing->file_size = std::max<uint64_t>(existing->file_size, meta->file_size);
        if (materialized_base_ready) {
            existing->base_object_ready.store(true, std::memory_order_release);
            existing->base_object_probe_attempted = true;
            existing->base_object_size = materialized_base_size;
            std::cout << "[ProbeFlip] materialized-base flip: file="
                      << (meta ? meta->filename : "<unknown>")
                      << " bucket=" << bucket_name
                      << " meta_offset=" << meta_offset
                      << " base_object_size=" << materialized_base_size
                      << std::endl;
        }
        existing->bench_q3.retry_max = std::max(existing->bench_q3.retry_max, bench_q3_retry_max());
        if (!ensure_part_trackers_unlocked(
                *existing,
                compute_part_count_for_file(existing->file_size, existing->part_size, err_msg),
                err_msg)) {
            existing->failed = true;
            if (err_msg) {
                existing->error_message = *err_msg;
            }
            return false;
        }
        *out_state = existing;
        return true;
    }

    Aws::S3::Model::CreateMultipartUploadRequest create_req;
    create_req.SetBucket(bucket_name.c_str());
    const Aws::String key_name = key_from_meta(meta);
    create_req.SetKey(key_name);

    if (!verify_network_call_outside_allocator_lock(reason_tag, "CreateMultipartUpload")) {
        if (err_msg) {
            *err_msg = "CreateMultipartUpload blocked by allocator_lock guard";
        }
        set_finalize_failure_info(
            out_failure,
            FinalizeFailureClass::GENERAL,
            false,
            err_msg ? *err_msg : "CreateMultipartUpload blocked by allocator_lock guard");
        return false;
    }

    if (bench_q3_counters) {
        bench_q3_counters->create_multipart_upload_requests++;
        bench_q3_counters->retry_max = std::max(bench_q3_counters->retry_max, bench_q3_retry_max());
    }

    const auto create_outcome = s3_client.CreateMultipartUpload(create_req);
    if (!create_outcome.IsSuccess()) {
        if (err_msg) {
            *err_msg = "CreateMultipartUpload failed: " + create_outcome.GetError().GetMessage();
        }
        set_finalize_failure_info(
            out_failure,
            FinalizeFailureClass::GENERAL,
            s3_request_error_is_retryable(
                static_cast<int>(create_outcome.GetError().GetResponseCode()),
                create_outcome.GetError().GetExceptionName(),
                create_outcome.GetError().GetMessage()),
            err_msg ? *err_msg : "CreateMultipartUpload failed",
            0,
            0,
            0,
            static_cast<int>(create_outcome.GetError().GetResponseCode()));
        return false;
    }

    auto state = std::make_shared<MPUState>();
    state->meta_offset = meta_offset;
    state->key = key_name;
    state->upload_id = create_outcome.GetResult().GetUploadId();
    state->file_size = meta->file_size;
    state->part_size = part_size;
    uint64_t materialized_base_size = 0;
    const bool materialized_base_ready =
        load_materialized_base_object_size(meta, &materialized_base_size);
    state->base_object_size = materialized_base_ready ? materialized_base_size : 0;
    state->base_object_ready.store(materialized_base_ready, std::memory_order_release);
    state->base_object_probe_attempted = materialized_base_ready;
    state->bench_q3.retry_max = bench_q3_retry_max();
    if (bench_q3_counters) {
        state->bench_q3 = *bench_q3_counters;
    }

    if (!state->base_object_ready.load(std::memory_order_acquire)) {
        bool remote_ready = false;
        uint64_t remote_size = 0;
        std::string probe_err;
        if (!probe_remote_base_object_ready(
                s3_client,
                bucket_name,
                state->key,
                state,
                reason_tag,
                &remote_ready,
                &remote_size,
                &probe_err,
                out_failure)) {
            if (err_msg) {
                *err_msg = probe_err;
            }
            return false;
        }
    }

    const uint32_t part_count = compute_part_count_for_file(meta->file_size, part_size, err_msg);
    {
        std::lock_guard<std::mutex> guard(state->mutex);
        if (!ensure_part_trackers_unlocked(*state, part_count, err_msg)) {
            state->failed = true;
            if (err_msg) {
                state->error_message = *err_msg;
            }
            return false;
        }
    }

    {
        std::lock_guard<std::mutex> guard(mpu_ctx.active_states_mutex);
        mpu_ctx.active_states[meta_offset] = state;
    }

    *out_state = state;
    return true;
}

bool upload_part_copy_error_is_retryable(int http_code,
                                         const std::string& exception_name,
                                         const std::string& error_message) {
    return s3_request_error_is_retryable(http_code, exception_name, error_message);
}

bool finalize_errno_is_retryable(int error_code) {
    return error_code == EAGAIN ||
           error_code == EBUSY ||
           error_code == EINTR ||
           error_code == ETIMEDOUT;
}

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
                                                FinalizeFailureInfo* failure_info) {
    if (!upload_part_fn) {
        if (err_msg) {
            *err_msg = "null resident finalize upload handler";
        }
        set_finalize_failure_info(
            failure_info,
            FinalizeFailureClass::GENERAL,
            false,
            err_msg ? *err_msg : "null resident finalize upload handler",
            part_number,
            part_offset,
            part_size);
        return false;
    }
    if (!reserve_sync_finalize_part_task(state, part_number, err_msg)) {
        set_finalize_failure_info(
            failure_info,
            FinalizeFailureClass::GENERAL,
            false,
            err_msg ? *err_msg : "failed to reserve finalize resident-upload task",
            part_number,
            part_offset,
            part_size);
        return false;
    }

    PageFlushTask task;
    task.kind = FlushTaskKind::MPU_UPLOAD_PART;
    task.page_offset = part_number;
    task.meta_offset = meta_offset;
    task.mpu_state = state;
    task.part_number = part_number;
    task.part_offset = part_offset;
    task.part_size = part_size;
    upload_part_fn(s3_client, shm, sb, bucket_name, task);
    if (!wait_for_all_mpu_parts(state, err_msg)) {
        FinalizeFailureInfo resident_failure = snapshot_mpu_state_failure_info(state);
        if (resident_failure.has_failure()) {
            resident_failure.failure_class = FinalizeFailureClass::GENERAL;
            resident_failure.part_number = part_number;
            resident_failure.part_offset = part_offset;
            resident_failure.part_size = part_size;
            if (failure_info) {
                *failure_info = resident_failure;
            }
        } else {
            set_finalize_failure_info(
                failure_info,
                FinalizeFailureClass::GENERAL,
                false,
                err_msg ? *err_msg : "resident finalize upload failed",
                part_number,
                part_offset,
                part_size);
        }
        return false;
    }
    return true;
}

bool upload_missing_finalize_part_from_remote_copy(Aws::S3::S3Client& s3_client,
                                                   const std::string& bucket_name,
                                                   const std::shared_ptr<MPUState>& state,
                                                   uint32_t part_number,
                                                   uint64_t part_offset,
                                                   uint64_t part_size,
                                                   const char* reason_tag,
                                                   std::string* err_msg,
                                                   FinalizeFailureInfo* failure_info) {
    set_finalize_failure_info(
        failure_info,
        FinalizeFailureClass::GENERAL,
        false,
        std::string(),
        part_number,
        part_offset,
        part_size);

    if (!reserve_sync_finalize_part_task(state, part_number, err_msg)) {
        set_finalize_failure_info(
            failure_info,
            FinalizeFailureClass::GENERAL,
            false,
            err_msg ? *err_msg : "failed to reserve finalize remote-copy task",
            part_number,
            part_offset,
            part_size);
        return false;
    }

    Aws::S3::Model::UploadPartCopyRequest request;
    request.SetBucket(bucket_name.c_str());
    request.SetKey(state->key);
    request.SetUploadId(state->upload_id);
    request.SetPartNumber(static_cast<int>(part_number));

    Aws::String copy_source(bucket_name.c_str());
    copy_source += "/";
    copy_source += state->key;
    request.SetCopySource(copy_source);

    std::ostringstream range_stream;
    range_stream << "bytes=" << part_offset << "-" << (part_offset + part_size - 1);
    request.SetCopySourceRange(range_stream.str().c_str());

    if (!verify_network_call_outside_allocator_lock(reason_tag, "UploadPartCopy")) {
        const std::string copy_err = "UploadPartCopy blocked by allocator_lock guard";
        finish_mpu_part_task(
            state,
            part_number,
            false,
            Aws::String(),
            0,
            copy_err,
            MPUPartFailureDisposition::STICKY_FATAL);
        if (err_msg) {
            *err_msg = copy_err;
        }
        set_finalize_failure_info(
            failure_info,
            FinalizeFailureClass::GENERAL,
            false,
            copy_err,
            part_number,
            part_offset,
            part_size);
        return false;
    }

    const int retry_limit = std::max(1, g_worker_runtime_tuning.upload_retry_count.value);
    const int retry_base_delay_ms =
        std::max(0, g_worker_runtime_tuning.upload_retry_base_delay_ms.value);
    std::string copy_err;
    int last_http_code = 0;
    bool last_retryable = false;
    int attempts_performed = 0;
    for (int attempt = 0; attempt < retry_limit; ++attempt) {
        attempts_performed = attempt + 1;
        if (attempt > 0 && retry_base_delay_ms > 0) {
            const int backoff_shift = std::min(attempt - 1, 20);
            const uint64_t scaled_delay_ms =
                static_cast<uint64_t>(retry_base_delay_ms) * (1ULL << backoff_shift);
            const int backoff_ms = static_cast<int>(std::min<uint64_t>(
                scaled_delay_ms,
                static_cast<uint64_t>(std::numeric_limits<int>::max())));
            std::this_thread::sleep_for(std::chrono::milliseconds(backoff_ms));
        }

        {
            std::lock_guard<std::mutex> guard(state->mutex);
            state->bench_q3.upload_part_requests++;
        }

        const auto outcome = s3_client.UploadPartCopy(request);
        if (outcome.IsSuccess()) {
            if (attempt > 0) {
                std::lock_guard<std::mutex> guard(state->mutex);
                state->bench_q3.retries_triggered =
                    std::max(state->bench_q3.retries_triggered, attempt);
            }
            finish_mpu_part_task(
                state,
                part_number,
                true,
                outcome.GetResult().GetCopyPartResult().GetETag(),
                part_size,
                std::string(),
                MPUPartFailureDisposition::STICKY_FATAL);
            return wait_for_all_mpu_parts(state, err_msg);
        }

        const auto& error = outcome.GetError();
        last_http_code = static_cast<int>(error.GetResponseCode());
        last_retryable = upload_part_copy_error_is_retryable(
            last_http_code,
            error.GetExceptionName(),
            error.GetMessage());
        copy_err = "UploadPartCopy failed: " + error.GetMessage();
        if (!last_retryable || attempt + 1 >= retry_limit) {
            break;
        }
    }

    finish_mpu_part_task(
        state,
        part_number,
        false,
        Aws::String(),
        0,
        copy_err,
        last_retryable
            ? MPUPartFailureDisposition::RETRYABLE_ATTEMPT
            : MPUPartFailureDisposition::STICKY_FATAL);
    if (err_msg) {
        *err_msg = copy_err;
    }
    if (attempts_performed > 1) {
        std::lock_guard<std::mutex> guard(state->mutex);
        state->bench_q3.retries_triggered =
            std::max(state->bench_q3.retries_triggered, attempts_performed - 1);
    }
    set_finalize_failure_info(
        failure_info,
        FinalizeFailureClass::GENERAL,
        last_retryable,
        copy_err,
        part_number,
        part_offset,
        part_size,
        last_http_code);
    if (last_retryable) {
        return false;
    }

    return wait_for_all_mpu_parts(state, err_msg);
}

BenchQ3UploadSnapshot snapshot_bench_q3_upload(const std::shared_ptr<MPUState>& state) {
    BenchQ3UploadSnapshot snapshot;
    if (!state) {
        return snapshot;
    }

    std::lock_guard<std::mutex> guard(state->mutex);
    snapshot.counters = state->bench_q3;
    snapshot.file_size = state->file_size;
    snapshot.upload_bytes = state->successful_upload_bytes;
    return snapshot;
}

FinalizeFailureInfo snapshot_mpu_state_failure_info(const std::shared_ptr<MPUState>& state) {
    if (!state) {
        return FinalizeFailureInfo{};
    }

    std::lock_guard<std::mutex> guard(state->mutex);
    return state->last_failure_info;
}

void record_active_mpu_finalize_failure(const std::shared_ptr<MPUState>& state,
                                        FinalizeFailureInfo failure_info,
                                        const std::string& fallback_detail) {
    if (!state) {
        return;
    }

    std::lock_guard<std::mutex> guard(state->mutex);
    state->finalize_closure_pending = false;
    state->failed = true;
    if (!failure_info.has_failure()) {
        failure_info.failure_class = FinalizeFailureClass::GENERAL;
    }
    if (failure_info.detail.empty()) {
        failure_info.detail = fallback_detail;
    }
    state->last_failure_info = failure_info;
    state->error_message = failure_info.detail;
}

bool should_persist_finalize_failure_info(const FinalizeFailureInfo& failure_info) {
    return failure_info.failure_class == FinalizeFailureClass::REMOTE_BASE_PROBE;
}

void finish_mpu_part_task(const std::shared_ptr<MPUState>& state,
                          uint32_t part_number,
                          bool success,
                          const Aws::String& etag,
                          uint64_t uploaded_part_size,
                          const std::string& error_message,
                          MPUPartFailureDisposition failure_disposition,
                          const FinalizeFailureInfo* failure_info) {
    if (!state) {
        return;
    }

    {
        std::lock_guard<std::mutex> guard(state->mutex);
        if (part_number == 0 ||
            part_number > state->etags_by_part.size() ||
            part_number > state->inflight_parts.size() ||
            part_number > state->uploaded_part_sizes.size()) {
            if (!state->failed) {
                state->failed = true;
                state->error_message = "invalid MPU part number while finishing part task";
                if (failure_info && failure_info->has_failure() &&
                    should_persist_finalize_failure_info(*failure_info)) {
                    state->last_failure_info = *failure_info;
                }
            }
        } else {
            const size_t idx = static_cast<size_t>(part_number - 1);
            state->inflight_parts[idx] = false;
            if (success) {
                state->etags_by_part[idx] = etag;
                state->committed_parts[idx] = true;
                state->uploaded_part_sizes[idx] = uploaded_part_size;
                state->successful_upload_parts++;
                state->successful_upload_bytes += uploaded_part_size;
            } else if (failure_disposition == MPUPartFailureDisposition::STICKY_FATAL &&
                       !state->failed) {
                state->failed = true;
                state->error_message = error_message.empty()
                    ? "MPU part task failed"
                    : error_message;
                if (failure_info && failure_info->has_failure() &&
                    should_persist_finalize_failure_info(*failure_info)) {
                    state->last_failure_info = *failure_info;
                }
            } else if (state->failed && !error_message.empty() && state->error_message.empty()) {
                state->error_message = error_message;
                if (failure_info && failure_info->has_failure() &&
                    should_persist_finalize_failure_info(*failure_info) &&
                    state->last_failure_info.failure_class == FinalizeFailureClass::NONE) {
                    state->last_failure_info = *failure_info;
                }
            }
        }

        if (state->pending_parts == 0) {
            std::cerr << "[Worker] CRITICAL: pending_parts underflow while finishing MPU part task."
                      << std::endl;
#ifndef NDEBUG
            std::abort();
#endif
        } else {
            state->pending_parts--;
        }
    }
    state->cv.notify_all();
}

bool wait_for_all_mpu_parts(const std::shared_ptr<MPUState>& state, std::string* err_msg) {
    if (!state) {
        if (err_msg) {
            *err_msg = "null MPU state";
        }
        return false;
    }

    std::unique_lock<std::mutex> lock(state->mutex);
    state->cv.wait(lock, [&state]() { return state->pending_parts == 0; });
    if (state->failed) {
        if (err_msg) {
            *err_msg = state->error_message;
        }
        return false;
    }

    return true;
}

ActiveMPULifecycleSnapshot snapshot_active_mpu_lifecycle_state(
    const std::shared_ptr<MPUState>& state) {
    ActiveMPULifecycleSnapshot snapshot;
    if (!state) {
        return snapshot;
    }

    snapshot.has_state = true;
    std::lock_guard<std::mutex> guard(state->mutex);
    snapshot.finalize_closure_pending = state->finalize_closure_pending;
    snapshot.failed = state->failed;
    snapshot.pending_parts = state->pending_parts;
    snapshot.has_inflight_parts = std::any_of(
        state->inflight_parts.begin(),
        state->inflight_parts.end(),
        [](bool inflight) { return inflight; });
    snapshot.error_message = state->error_message;
    return snapshot;
}

bool active_mpu_terminal_failure_cleanup_safe(const ActiveMPULifecycleSnapshot& snapshot) {
    return snapshot.has_state && snapshot.failed && !snapshot.finalize_closure_pending &&
           !snapshot.has_inflight_parts && snapshot.pending_parts == 0;
}

bool cleanup_terminal_failed_active_mpu_state(MPURuntimeContext& mpu_ctx,
                                              uint32_t meta_offset,
                                              const char* source_tag) {
    std::shared_ptr<MPUState> state;
    {
        std::lock_guard<std::mutex> guard(mpu_ctx.active_states_mutex);
        auto it = mpu_ctx.active_states.find(meta_offset);
        if (it == mpu_ctx.active_states.end()) {
            return false;
        }
        state = it->second;
    }

    const ActiveMPULifecycleSnapshot snapshot = snapshot_active_mpu_lifecycle_state(state);
    if (!active_mpu_terminal_failure_cleanup_safe(snapshot)) {
        return false;
    }

    {
        std::lock_guard<std::mutex> guard(mpu_ctx.active_states_mutex);
        auto it = mpu_ctx.active_states.find(meta_offset);
        if (it == mpu_ctx.active_states.end() || it->second != state) {
            return false;
        }
        mpu_ctx.active_states.erase(it);
    }

    std::cerr << "[Upload][" << (source_tag ? source_tag : "unknown")
              << "] Cleaned terminal failed active MPU state"
              << " meta_offset=" << meta_offset
              << " detail=" << (snapshot.error_message.empty() ? "unknown" : snapshot.error_message)
              << std::endl;
    return true;
}

bool active_mpu_states_block_pressure_open(MPURuntimeContext& mpu_ctx, const char* source_tag) {
    std::vector<std::pair<uint32_t, std::shared_ptr<MPUState>>> active_states;
    {
        std::lock_guard<std::mutex> guard(mpu_ctx.active_states_mutex);
        active_states.reserve(mpu_ctx.active_states.size());
        for (const auto& entry : mpu_ctx.active_states) {
            active_states.push_back(entry);
        }
    }

    for (const auto& entry : active_states) {
        const uint32_t meta_offset = entry.first;
        const ActiveMPULifecycleSnapshot snapshot =
            snapshot_active_mpu_lifecycle_state(entry.second);
        if (active_mpu_terminal_failure_cleanup_safe(snapshot)) {
            (void)cleanup_terminal_failed_active_mpu_state(
                mpu_ctx,
                meta_offset,
                source_tag ? source_tag : "pressure_open_cleanup");
            continue;
        }
        if (snapshot.finalize_closure_pending || snapshot.failed) {
            return true;
        }
    }

    return false;
}

bool abort_mpu_upload(Aws::S3::S3Client& s3_client,
                      const std::string& bucket_name,
                      const std::shared_ptr<MPUState>& state,
                      const char* reason_tag) {
    if (!state || state->upload_id.empty()) {
        return true;
    }

    Aws::S3::Model::AbortMultipartUploadRequest abort_req;
    abort_req.SetBucket(bucket_name.c_str());
    abort_req.SetKey(state->key);
    abort_req.SetUploadId(state->upload_id);

    {
        std::lock_guard<std::mutex> guard(state->mutex);
        state->bench_q3.abort_multipart_upload_requests++;
    }

    auto abort_outcome = s3_client.AbortMultipartUpload(abort_req);
    if (!abort_outcome.IsSuccess()) {
        std::cerr << "[Upload][" << reason_tag << "] AbortMultipartUpload failed for "
                  << state->key << ": " << abort_outcome.GetError().GetMessage() << std::endl;
        return false;
    }
    return true;
}

void unregister_active_mpu_state(MPURuntimeContext& mpu_ctx, uint32_t meta_offset) {
    std::lock_guard<std::mutex> guard(mpu_ctx.active_states_mutex);
    mpu_ctx.active_states.erase(meta_offset);
}
