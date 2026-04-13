#include "worker/mpu_finalize.hpp"

#include <chrono>
#include <cstring>
#include <iostream>
#include <string>
#include <vector>

#include <aws/s3/S3Client.h>
#include <aws/s3/model/CompleteMultipartUploadRequest.h>
#include <aws/s3/model/CompletedMultipartUpload.h>
#include <aws/s3/model/CompletedPart.h>

#include "core/allocator.hpp"
#include "core/config.hpp"
#include "core/per_file_rwlock.hpp"
#include "worker/active_mpu_runtime.hpp"
#include "worker/cache_pressure_policy.hpp"
#include "worker/manifest_publication_runtime.hpp"
#include "worker/mpu_part_upload.hpp"
#include "worker/page_cache_state.hpp"
#include "worker/shared_memory_owner.hpp"
#include "worker/timing_utils.hpp"
#include "worker/upload_pipeline.hpp"
#include "worker/worker_file_locking.hpp"
#include "worker/worker_runtime_tuning.hpp"

bool finalize_active_mpu_upload(MPUFinalizeContext& ctx,
                                FinalizeFailureInfo* out_finalize_failure) {
    auto& state = ctx.state;
    uint64_t finalize_dirty_phase_ms = 0;
    uint64_t finalize_materialize_missing_ms = 0;
    uint64_t finalize_complete_mpu_ms = 0;
    uint64_t finalize_missing_parts = 0;
    uint64_t finalize_reclaimed_uploaded_clean_pages = 0;
    bool finalize_dirty_phase_recorded = false;
    const auto finalize_begin = std::chrono::steady_clock::now();

    auto emit_finalize_timing = [&](std::ostream& os) {
        os << "[Upload][" << ctx.reason_tag << "] Finalize timing"
           << " dirty_phase_ms=" << finalize_dirty_phase_ms
           << " materialize_missing_ms=" << finalize_materialize_missing_ms
           << " complete_mpu_ms=" << finalize_complete_mpu_ms
           << " missing_parts=" << finalize_missing_parts
           << " reclaimed_uploaded_clean_pages=" << finalize_reclaimed_uploaded_clean_pages
           << std::endl;
    };
    auto emit_classified_finalize_failure =
        [&](const FinalizeFailureInfo& failure_info, const std::string& message) -> bool {
            record_active_mpu_finalize_failure(state, failure_info, message);
            if (out_finalize_failure) {
                *out_finalize_failure = failure_info;
            }
            ctx.emit_bench_q3(std::cerr, "failure");
            emit_finalize_timing(std::cerr);
            std::cerr << "[Upload][" << ctx.reason_tag << "] " << message << std::endl;
            return false;
        };

    std::string preexisting_finalize_failure;
    {
        std::lock_guard<std::mutex> guard(state->mutex);
        if (state->failed) {
            preexisting_finalize_failure = state->error_message.empty()
                                               ? "active MPU state already failed before finalize"
                                               : state->error_message;
        }
    }
    if (!preexisting_finalize_failure.empty()) {
        FinalizeFailureInfo failure_info = snapshot_mpu_state_failure_info(state);
        if (!failure_info.has_failure()) {
            failure_info.failure_class = FinalizeFailureClass::GENERAL;
            failure_info.detail = preexisting_finalize_failure;
        }
        return emit_classified_finalize_failure(
            failure_info,
            "Active MPU state already failed before finalize for " + ctx.key_name_str +
                ": " + failure_info.detail);
    }

    {
        std::lock_guard<std::mutex> guard(state->mutex);
        state->finalize_closure_pending = true;
    }

    constexpr int kFinalizeRounds = 128;
    for (int round = 0; round < kFinalizeRounds; ++round) {
        std::string wait_err;
        if (!wait_for_all_mpu_parts(state, &wait_err)) {
            FinalizeFailureInfo failure_info = snapshot_mpu_state_failure_info(state);
            if (!failure_info.has_failure()) {
                failure_info.failure_class = FinalizeFailureClass::GENERAL;
                failure_info.detail = wait_err;
            }
            return emit_classified_finalize_failure(
                failure_info,
                "MPU wait failed for " + ctx.key_name_str + ": " + wait_err);
        }

        std::string dirty_schedule_err;
        FinalizeFailureInfo dirty_schedule_failure_info;
        if (!ctx.schedule_dirty_once(&dirty_schedule_failure_info, &dirty_schedule_err, nullptr)) {
            if (dirty_schedule_err.empty()) {
                dirty_schedule_err = "finalize dirty scan or scheduling failed";
            }
            if (!dirty_schedule_failure_info.has_failure()) {
                dirty_schedule_failure_info.failure_class = FinalizeFailureClass::GENERAL;
                dirty_schedule_failure_info.detail = dirty_schedule_err;
            }
            return emit_classified_finalize_failure(
                dirty_schedule_failure_info,
                "Finalize dirty scan failed for " + ctx.key_name_str + ": " + dirty_schedule_err);
        }

        std::string sticky_finalize_failure;
        {
            std::lock_guard<std::mutex> guard(state->mutex);
            if (state->pending_parts > 0) {
                continue;
            }
            if (state->failed) {
                sticky_finalize_failure = state->error_message.empty()
                                              ? "active MPU state failed during finalize"
                                              : state->error_message;
            }
        }
        if (!sticky_finalize_failure.empty()) {
            FinalizeFailureInfo failure_info = snapshot_mpu_state_failure_info(state);
            if (!failure_info.has_failure()) {
                failure_info.failure_class = FinalizeFailureClass::GENERAL;
                failure_info.detail = sticky_finalize_failure;
            }
            return emit_classified_finalize_failure(
                failure_info,
                failure_info.detail + " for " + ctx.key_name_str);
        }

        bool still_dirty = false;
        {
            PerFileRWLockTable lock_table(ctx.shm.get_base());
            PerFileWriteGuard finalize_dirty_guard;
            if (!acquire_per_file_write_guard(
                    &lock_table,
                    ctx.sb,
                    ctx.meta_offset,
                    ctx.reason_tag,
                    &finalize_dirty_guard)) {
                FinalizeFailureInfo failure_info;
                failure_info.failure_class = FinalizeFailureClass::GENERAL;
                failure_info.retryable = finalize_errno_is_retryable(errno);
                failure_info.detail =
                    std::string("Failed to acquire per-file lock for finalize dirty-check: ") +
                    std::strerror(errno) + " (meta_offset=" + std::to_string(ctx.meta_offset) + ")";
                return emit_classified_finalize_failure(failure_info, failure_info.detail);
            }
            still_dirty = file_has_dirty_pages(ctx.shm, ctx.sb, ctx.meta);
        }

        if (still_dirty) {
            continue;
        }
        if (!finalize_dirty_phase_recorded) {
            finalize_dirty_phase_ms = elapsed_wait_ms(finalize_begin);
            finalize_dirty_phase_recorded = true;
        }

        bool remote_base_ready = state->base_object_ready.load(std::memory_order_acquire);
        uint64_t remote_base_object_size = 0;
        {
            std::lock_guard<std::mutex> guard(state->mutex);
            remote_base_object_size = state->base_object_size;
        }
        if (!remote_base_ready) {
            bool probed_remote_ready = false;
            uint64_t probed_remote_size = 0;
            std::string probe_err;
            FinalizeFailureInfo probe_failure_info;
            if (!probe_remote_base_object_ready(
                    ctx.s3_client,
                    ctx.bucket_name,
                    ctx.key_name,
                    state,
                    ctx.reason_tag,
                    &probed_remote_ready,
                    &probed_remote_size,
                    &probe_err,
                    &probe_failure_info)) {
                if (!probe_failure_info.has_failure()) {
                    probe_failure_info.failure_class = FinalizeFailureClass::REMOTE_BASE_PROBE;
                    probe_failure_info.detail = probe_err;
                }
                return emit_classified_finalize_failure(
                    probe_failure_info,
                    "Failed to probe remote base object for " + ctx.key_name_str + ": " + probe_err);
            }
            remote_base_ready = probed_remote_ready;
            remote_base_object_size = probed_remote_size;
            std::cout << "[Probe] Remote base probe results for file=" << ctx.key_name_str
                      << " bucket=" << ctx.bucket_name
                      << " remote_ready=" << (probed_remote_ready ? 1 : 0)
                      << " remote_size=" << probed_remote_size
                      << " probe_err=" << probe_err
                      << std::endl;
        }

        std::vector<MissingFinalizePart> missing_parts;
        std::string missing_parts_err;
        if (!collect_missing_finalize_parts(ctx.meta, state, &missing_parts, &missing_parts_err)) {
            FinalizeFailureInfo failure_info;
            failure_info.failure_class = FinalizeFailureClass::GENERAL;
            failure_info.detail = missing_parts_err;
            return emit_classified_finalize_failure(
                failure_info,
                "Failed to collect missing finalize parts for " + ctx.key_name_str + ": " + missing_parts_err);
        }
        if (!missing_parts.empty()) {
            const auto materialize_begin = std::chrono::steady_clock::now();
            finalize_missing_parts += missing_parts.size();
            std::cerr << "[Upload][" << ctx.reason_tag << "] Finalize missing part count=" << missing_parts.size()
                      << " remote_base_ready=" << (remote_base_ready ? 1 : 0)
                      << " remote_base_size=" << remote_base_object_size << std::endl;
            for (const auto& missing_part : missing_parts) {
                bool part_ok = false;
                FinalizeFailureInfo materialize_failure_info;
                const bool remote_copy_eligible =
                    remote_base_ready &&
                    remote_base_object_covers_range(
                        remote_base_object_size,
                        missing_part.part_offset,
                        missing_part.part_size);
                if (remote_copy_eligible) {
                    part_ok = upload_missing_finalize_part_from_remote_copy(
                        ctx.s3_client,
                        ctx.bucket_name,
                        state,
                        missing_part.part_number,
                        missing_part.part_offset,
                        missing_part.part_size,
                        ctx.reason_tag,
                        &missing_parts_err,
                        &materialize_failure_info);
                } else {
                    part_ok = upload_missing_finalize_part_from_resident(
                        ctx.s3_client,
                        ctx.shm,
                        ctx.sb,
                        ctx.bucket_name,
                        state,
                        ctx.meta_offset,
                        missing_part.part_number,
                        missing_part.part_offset,
                        missing_part.part_size,
                        handle_mpu_upload_part,
                        &missing_parts_err,
                        &materialize_failure_info);
                }

                if (!part_ok) {
                    if (materialize_failure_info.failure_class == FinalizeFailureClass::NONE) {
                        materialize_failure_info.failure_class = FinalizeFailureClass::GENERAL;
                        materialize_failure_info.part_number = missing_part.part_number;
                        materialize_failure_info.part_offset = missing_part.part_offset;
                        materialize_failure_info.part_size = missing_part.part_size;
                        materialize_failure_info.detail = missing_parts_err;
                    }
                    return emit_classified_finalize_failure(
                        materialize_failure_info,
                        "Failed to materialize finalize part " +
                            std::to_string(missing_part.part_number) + " for " + ctx.key_name_str +
                            ": " + missing_parts_err);
                }
            }
            finalize_materialize_missing_ms += elapsed_wait_ms(materialize_begin);
            continue;
        }

        std::string part_count_err;
        const uint32_t required_parts =
            compute_part_count_for_file(ctx.meta->file_size, state->part_size, &part_count_err);
        if (required_parts == 0) {
            FinalizeFailureInfo failure_info;
            failure_info.failure_class = FinalizeFailureClass::GENERAL;
            failure_info.detail = part_count_err;
            return emit_classified_finalize_failure(
                failure_info,
                part_count_err + " for " + ctx.key_name_str);
        }

        Aws::Vector<Aws::S3::Model::CompletedPart> completed_parts;
        completed_parts.reserve(required_parts);
        bool complete_validation_failed = false;
        FinalizeFailureInfo complete_validation_failure;
        std::string complete_validation_message;
        {
            std::lock_guard<std::mutex> guard(state->mutex);
            if (!ensure_part_trackers_unlocked(*state, required_parts, &part_count_err)) {
                complete_validation_failed = true;
                complete_validation_failure.failure_class = FinalizeFailureClass::GENERAL;
                complete_validation_failure.detail = part_count_err;
                complete_validation_message = part_count_err + " for " + ctx.key_name_str;
            }

            for (uint32_t part_number = 1; !complete_validation_failed && part_number <= required_parts;
                 ++part_number) {
                const Aws::String& part_etag = state->etags_by_part[part_number - 1];
                if (part_etag.empty()) {
                    complete_validation_failed = true;
                    complete_validation_failure.failure_class = FinalizeFailureClass::GENERAL;
                    complete_validation_failure.part_number = part_number;
                    complete_validation_failure.detail = "Missing ETag";
                    complete_validation_message =
                        "Missing ETag for part " + std::to_string(part_number) + " of " + ctx.key_name_str;
                    break;
                }
                if (part_number < required_parts &&
                    state->uploaded_part_sizes[part_number - 1] < kS3MultipartMinPartSize) {
                    complete_validation_failed = true;
                    complete_validation_failure.failure_class = FinalizeFailureClass::GENERAL;
                    complete_validation_failure.part_number = part_number;
                    complete_validation_failure.detail =
                        "Invalid non-final part size: uploaded_bytes=" +
                        std::to_string(state->uploaded_part_sizes[part_number - 1]) +
                        " (< " + std::to_string(kS3MultipartMinPartSize) + ")";
                    complete_validation_message =
                        "Invalid non-final part size for part " + std::to_string(part_number) +
                        " of " + ctx.key_name_str + ": " + complete_validation_failure.detail;
                    break;
                }

                Aws::S3::Model::CompletedPart part;
                part.SetPartNumber(static_cast<int>(part_number));
                part.SetETag(part_etag);
                completed_parts.push_back(part);
            }
        }
        if (complete_validation_failed) {
            return emit_classified_finalize_failure(
                complete_validation_failure,
                complete_validation_message);
        }

        Aws::S3::Model::CompletedMultipartUpload completed_upload;
        completed_upload.SetParts(completed_parts);

        Aws::S3::Model::CompleteMultipartUploadRequest complete_req;
        complete_req.SetBucket(ctx.bucket_name.c_str());
        complete_req.SetKey(ctx.key_name);
        complete_req.SetUploadId(state->upload_id);
        complete_req.SetMultipartUpload(completed_upload);

        if (!verify_network_call_outside_allocator_lock(ctx.reason_tag, "CompleteMultipartUpload")) {
            FinalizeFailureInfo failure_info;
            failure_info.failure_class = FinalizeFailureClass::GENERAL;
            failure_info.detail = "CompleteMultipartUpload blocked by lock-order check";
            return emit_classified_finalize_failure(
                failure_info,
                "CompleteMultipartUpload blocked by lock-order check for " + ctx.key_name_str);
        }

        {
            std::lock_guard<std::mutex> guard(state->mutex);
            state->bench_q3.complete_multipart_upload_requests++;
        }

        const auto complete_begin = std::chrono::steady_clock::now();
        const auto complete_outcome = ctx.s3_client.CompleteMultipartUpload(complete_req);
        finalize_complete_mpu_ms += elapsed_wait_ms(complete_begin);
        if (!complete_outcome.IsSuccess()) {
            errno = EIO;
            FinalizeFailureInfo failure_info;
            failure_info.failure_class = FinalizeFailureClass::GENERAL;
            failure_info.http_code =
                static_cast<int>(complete_outcome.GetError().GetResponseCode());
            failure_info.retryable = s3_request_error_is_retryable(
                failure_info.http_code,
                complete_outcome.GetError().GetExceptionName(),
                complete_outcome.GetError().GetMessage());
            failure_info.detail =
                "CompleteMultipartUpload failed: " + complete_outcome.GetError().GetMessage();
            return emit_classified_finalize_failure(
                failure_info,
                "CompleteMultipartUpload failed for " + ctx.key_name_str + ": " +
                    complete_outcome.GetError().GetMessage());
        }

        uint64_t successful_upload_parts = 0;
        uint64_t successful_upload_bytes = 0;
        {
            std::lock_guard<std::mutex> guard(state->mutex);
            successful_upload_parts = state->successful_upload_parts;
            successful_upload_bytes = state->successful_upload_bytes;
        }

        const bool pressure_finalize =
            ctx.reason_tag && std::strcmp(ctx.reason_tag, "EMERGENCY_FINALIZE") == 0;
        if (pressure_finalize) {
            const uint32_t reclaimed_uploaded_clean_pages =
                reclaim_uploaded_clean_pages_for_uploaded_state(
                    ctx.shm,
                    ctx.sb,
                    ctx.meta,
                    state,
                    true,
                    worker_eviction_batch_pages(),
                    true);
            if (reclaimed_uploaded_clean_pages > 0) {
                finalize_reclaimed_uploaded_clean_pages += reclaimed_uploaded_clean_pages;
                std::cout << "[Upload][" << ctx.reason_tag << "] Reclaimed uploaded clean pages after finalize"
                          << " reclaimed_pages=" << reclaimed_uploaded_clean_pages
                          << " pool_free_pages=" << PageAllocator(ctx.shm.get_base()).get_free_count()
                          << std::endl;
            }
        }

        std::string manifest_publish_error;
        const bool manifest_publish_ok =
            maybe_publish_manifest_generation(
                ctx.meta_offset,
                ctx.meta,
                ctx.reason_tag,
                &manifest_publish_error);
        unregister_active_mpu_state(ctx.mpu_ctx, ctx.meta_offset);
        if (!manifest_publish_ok) {
            errno = EIO;
            FinalizeFailureInfo failure_info;
            failure_info.failure_class = FinalizeFailureClass::GENERAL;
            failure_info.detail = "Manifest publish failed: " + manifest_publish_error;
            return emit_classified_finalize_failure(
                failure_info,
                "Manifest publish failed for " + ctx.key_name_str + ": " + manifest_publish_error);
        }
        const double logical_mib = static_cast<double>(ctx.meta->file_size) / (1024.0 * 1024.0);
        const double physical_mib = static_cast<double>(successful_upload_bytes) / (1024.0 * 1024.0);
        const double write_amplification =
            (ctx.meta->file_size == 0)
                ? 0.0
                : (static_cast<double>(successful_upload_bytes) / static_cast<double>(ctx.meta->file_size));

        ctx.emit_bench_q3(std::cout, "success");
        emit_finalize_timing(std::cout);
        std::cout << "[Upload][" << ctx.reason_tag << "] MPU Stats for " << ctx.key_name
                  << ": logical_parts=" << required_parts
                  << ", successful_upload_parts=" << successful_upload_parts
                  << ", logical_mib=" << logical_mib
                  << ", physical_mib=" << physical_mib
                  << ", write_amp=" << write_amplification
                  << std::endl;
        std::cout << "[Upload][" << ctx.reason_tag << "] Success: " << ctx.key_name
                  << " (MPU parts=" << required_parts << ")" << std::endl;
        return true;
    }

    FinalizeFailureInfo failure_info;
    failure_info.failure_class = FinalizeFailureClass::GENERAL;
    failure_info.detail = "Finalization rounds exceeded";
    return emit_classified_finalize_failure(
        failure_info,
        "Finalization rounds exceeded for " + ctx.key_name_str);
}
