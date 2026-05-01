#include "worker/mpu_part_upload.hpp"

#include <algorithm>
#include <cerrno>
#include <chrono>
#include <cstring>
#include <cstdlib>
#include <iostream>
#include <memory>
#include <mutex>
#include <sstream>
#include <string>
#include <thread>
#include <vector>

#include <aws/core/utils/memory/stl/AWSStringStream.h>
#include <aws/s3/S3Client.h>
#include <aws/s3/model/GetObjectRequest.h>
#include <aws/s3/model/UploadPartRequest.h>

#include "core/allocator.hpp"
#include "core/config.hpp"
#include "core/local_wal.hpp"
#include "core/layout.hpp"
#include "core/shm_manager.hpp"
#include "worker/active_mpu_runtime.hpp"
#include "worker/manifest_publication_runtime.hpp"
#include "worker/manifest_range_materialization.hpp"
#include "worker/pressure_authority.hpp"
#include "worker/remote_base_fetch_guard.hpp"
#include "worker/s3_read_miss.hpp"
#include "worker/shared_memory_owner.hpp"
#include "worker/upload_pipeline.hpp"
#include "worker/worker_file_locking.hpp"
#include "worker/worker_runtime_tuning.hpp"

namespace {

struct PinnedPageSnapshot {
    uint32_t page_offset = TachyonConfig::NULL_OFFSET;
    uint32_t data_offset = TachyonConfig::NULL_OFFSET;
    uint32_t data_len = 0;
    uint64_t file_offset = 0;
};

struct ScatterGatherSegment {
    const char* data = nullptr;
    size_t len = 0;
    bool is_zero_fill = false;
    std::shared_ptr<std::vector<char>> owned_buffer;
};

void release_pinned_pages(SharedMemoryManager& shm,
                          const SuperBlock* sb,
                          const std::vector<PinnedPageSnapshot>& pinned_pages) {
    SuperBlock* sb_mut = static_cast<SuperBlock*>(shm.get_base());
    WorkerAllocatorLockGuard guard(sb_mut->allocator_lock);
    for (const auto& snap : pinned_pages) {
        if (!is_valid_page_offset(sb, snap.page_offset)) {
            continue;
        }
        Page* page = reinterpret_cast<Page*>(shm.get_ptr(snap.page_offset));
        const uint32_t prev = page->pin_count.fetch_sub(1, std::memory_order_acq_rel);
        if (prev == 0) {
            std::cerr << "[Worker] CRITICAL: pin_count underflow while releasing pinned page."
                      << std::endl;
#ifndef NDEBUG
            std::abort();
#endif
            page->pin_count.store(0, std::memory_order_relaxed);
        }
    }
}

bool collect_pinned_pages_for_range(SharedMemoryManager& shm,
                                    const SuperBlock* sb,
                                    FileMeta* meta,
                                    uint64_t range_start,
                                    uint64_t range_end,
                                    std::vector<PinnedPageSnapshot>& out_pages,
                                    std::string* err_msg) {
    if (!meta || range_start >= range_end) {
        if (err_msg) {
            *err_msg = "invalid range while pinning pages";
        }
        return false;
    }

    const uint64_t page_size = static_cast<uint64_t>(TachyonConfig::Get().page_size);
    SuperBlock* sb_mut = static_cast<SuperBlock*>(shm.get_base());
    WorkerAllocatorLockGuard guard(sb_mut->allocator_lock);

    uint32_t current = meta->first_page_offset;
    size_t hop_count = 0;
    while (current != TachyonConfig::NULL_OFFSET) {
        if (++hop_count > sb->total_pages + 1) {
            if (err_msg) {
                *err_msg = "page chain loop detected while pinning upload range";
            }
            return false;
        }
        if (!is_valid_page_offset(sb, current)) {
            if (err_msg) {
                *err_msg = "invalid page offset while pinning upload range";
            }
            return false;
        }

        Page* page = reinterpret_cast<Page*>(shm.get_ptr(current));
        const uint64_t page_start = page->file_offset;
        const uint64_t page_end = page_start + page_size;
        if (page_end <= range_start) {
            current = page->next_offset;
            continue;
        }
        if (page_start >= range_end) {
            break;
        }

        page->pin_count.fetch_add(1, std::memory_order_acq_rel);
        out_pages.push_back(PinnedPageSnapshot{
            .page_offset = current,
            .data_offset = page->data_offset,
            .data_len = page->data_len,
            .file_offset = page_start,
        });
        current = page->next_offset;
    }

    return true;
}

}  // namespace

bool fetch_object_range_into_buffer(Aws::S3::S3Client& s3_client,
                                    const std::string& bucket_name,
                                    const Aws::String& key_name,
                                    uint64_t range_start,
                                    size_t range_len,
                                    char* dst,
                                    std::string* err_msg,
                                    FinalizeFailureInfo* out_failure) {
    if (range_len == 0) {
        return true;
    }
    if (!dst) {
        if (err_msg) {
            *err_msg = "null destination buffer for GetObject range";
        }
        return false;
    }
    if (!verify_network_call_outside_allocator_lock("MPU_PART", "GetObject")) {
        if (err_msg) {
            *err_msg = "GetObject blocked by allocator_lock guard";
        }
        return false;
    }

    Aws::S3::Model::GetObjectRequest request;
    request.SetBucket(bucket_name.c_str());
    request.SetKey(key_name);

    std::stringstream range_ss;
    range_ss << "bytes=" << range_start << "-" << (range_start + range_len - 1);
    request.SetRange(range_ss.str().c_str());

    const auto outcome = s3_client.GetObject(request);
    if (!outcome.IsSuccess()) {
        const auto& error = outcome.GetError();
        const int http_code = static_cast<int>(error.GetResponseCode());
        const std::string error_message = error.GetMessage();
        const std::string exception_name = error.GetExceptionName();
        if (err_msg) {
            *err_msg = "GetObject failed: " + error_message;
        }
        set_finalize_failure_info(
            out_failure,
            FinalizeFailureClass::REMOTE_BASE_PROBE,
            tachyon::worker::remote_base_fetch_should_retry(http_code, exception_name, error_message),
            err_msg ? *err_msg : "GetObject failed",
            0,
            range_start,
            range_len,
            http_code);
        return false;
    }

    auto& stream = outcome.GetResult().GetBody();
    stream.read(dst, static_cast<std::streamsize>(range_len));
    const size_t bytes_read = static_cast<size_t>(stream.gcount());
    if (bytes_read != range_len) {
        if (err_msg) {
            std::ostringstream oss;
            oss << "short GetObject read: expected=" << range_len << " actual=" << bytes_read;
            *err_msg = oss.str();
        }
        set_finalize_failure_info(
            out_failure,
            FinalizeFailureClass::REMOTE_BASE_PROBE,
            false,
            err_msg ? *err_msg : "short GetObject read",
            0,
            range_start,
            range_len);
        return false;
    }
    g_bench_q3_range_get_bytes.fetch_add(static_cast<uint64_t>(bytes_read), std::memory_order_acq_rel);
    g_bench_q3_range_get_requests.fetch_add(1, std::memory_order_acq_rel);
    return true;
}

namespace {

bool build_upload_part_segments(Aws::S3::S3Client& s3_client,
                                SharedMemoryManager& shm,
                                const SuperBlock* sb,
                                const std::string& bucket_name,
                                const Aws::String& key_name,
                                FileMeta* meta,
                                uint64_t range_start,
                                uint64_t part_size,
                                uint64_t remote_base_object_size,
                                bool require_remote_baseline_when_gap,
                                std::vector<PinnedPageSnapshot>& out_pinned_pages,
                                std::vector<ScatterGatherSegment>& out_segments,
                                std::string* err_msg,
                                FinalizeFailureInfo* out_failure = nullptr) {
    if (part_size == 0) {
        if (err_msg) {
            *err_msg = "part size is zero";
        }
        return false;
    }
    if (range_start > (UINT64_MAX - part_size)) {
        if (err_msg) {
            *err_msg = "range overflow while building MPU part";
        }
        return false;
    }

    const uint64_t range_end = range_start + part_size;
    out_pinned_pages.clear();
    out_segments.clear();

    if (!collect_pinned_pages_for_range(
            shm, sb, meta, range_start, range_end, out_pinned_pages, err_msg)) {
        release_pinned_pages(shm, sb, out_pinned_pages);
        out_pinned_pages.clear();
        return false;
    }

    std::sort(
        out_pinned_pages.begin(),
        out_pinned_pages.end(),
        [](const PinnedPageSnapshot& a, const PinnedPageSnapshot& b) {
            return a.file_offset < b.file_offset;
        });

    const uint64_t page_size = static_cast<uint64_t>(TachyonConfig::Get().page_size);

    uint64_t cursor = range_start;
    bool has_gap = out_pinned_pages.empty();

    for (const auto& snap : out_pinned_pages) {
        const uint64_t page_data_end = snap.file_offset + std::min<uint64_t>(snap.data_len, page_size);
        const uint64_t copy_start = std::max<uint64_t>(range_start, snap.file_offset);
        const uint64_t copy_end = std::min<uint64_t>(range_end, page_data_end);
        if (copy_end <= copy_start) {
            continue;
        }
        if (copy_start > cursor) {
            has_gap = true;
            break;
        }
        cursor = copy_end;
    }
    if (cursor < range_end) {
        has_gap = true;
    }

    const bool use_remote_baseline = has_gap;

    if (!use_remote_baseline) {
        out_segments.reserve(out_pinned_pages.size());
        for (const auto& snap : out_pinned_pages) {
            const uint64_t page_data_end = snap.file_offset + std::min<uint64_t>(snap.data_len, page_size);
            const uint64_t copy_start = std::max<uint64_t>(range_start, snap.file_offset);
            const uint64_t copy_end = std::min<uint64_t>(range_end, page_data_end);
            if (copy_end <= copy_start) {
                continue;
            }

            const size_t src_offset = static_cast<size_t>(copy_start - snap.file_offset);
            const size_t copy_len = static_cast<size_t>(copy_end - copy_start);
            const char* src_ptr = static_cast<const char*>(shm.get_ptr(snap.data_offset));
            out_segments.push_back(ScatterGatherSegment{
                .data = src_ptr + src_offset,
                .len = copy_len,
                .is_zero_fill = false,
                .owned_buffer = nullptr,
            });
        }
        return true;
    }

    auto merged_buffer =
        std::make_shared<std::vector<char>>(static_cast<size_t>(part_size), static_cast<char>(0));
    const uint64_t baseline_len =
        (remote_base_object_size > range_start)
            ? std::min<uint64_t>(part_size, remote_base_object_size - range_start)
            : 0;
    if (require_remote_baseline_when_gap && baseline_len == 0) {
        if (err_msg) {
            *err_msg = "remote base object is not ready for gap-backed MPU part";
        }
        set_finalize_failure_info(
            out_failure,
            FinalizeFailureClass::REMOTE_BASE_PROBE,
            true,
            err_msg ? *err_msg : "remote base object is not ready for gap-backed MPU part",
            0,
            range_start,
            part_size);
        release_pinned_pages(shm, sb, out_pinned_pages);
        out_pinned_pages.clear();
        return false;
    }
    if (baseline_len > 0 && !fetch_object_range_into_buffer(
            s3_client,
            bucket_name,
            key_name,
            range_start,
            static_cast<size_t>(baseline_len),
            merged_buffer->data(),
            err_msg,
            out_failure)) {
        if (!has_gap) {
            out_segments.reserve(out_pinned_pages.size());
            for (const auto& snap : out_pinned_pages) {
                const uint64_t page_data_end = snap.file_offset + std::min<uint64_t>(snap.data_len, page_size);
                const uint64_t copy_start = std::max<uint64_t>(range_start, snap.file_offset);
                const uint64_t copy_end = std::min<uint64_t>(range_end, page_data_end);
                if (copy_end <= copy_start) {
                    continue;
                }
                const size_t src_offset = static_cast<size_t>(copy_start - snap.file_offset);
                const size_t copy_len = static_cast<size_t>(copy_end - copy_start);
                const char* src_ptr = static_cast<const char*>(shm.get_ptr(snap.data_offset));
                out_segments.push_back(ScatterGatherSegment{
                    .data = src_ptr + src_offset,
                    .len = copy_len,
                    .is_zero_fill = false,
                    .owned_buffer = nullptr,
                });
            }
            if (err_msg) {
                err_msg->clear();
            }
            return true;
        }
        release_pinned_pages(shm, sb, out_pinned_pages);
        out_pinned_pages.clear();
        return false;
    }

    for (const auto& snap : out_pinned_pages) {
        const uint64_t page_data_end = snap.file_offset + std::min<uint64_t>(snap.data_len, page_size);
        const uint64_t copy_start = std::max<uint64_t>(range_start, snap.file_offset);
        const uint64_t copy_end = std::min<uint64_t>(range_end, page_data_end);
        if (copy_end <= copy_start) {
            continue;
        }

        const size_t src_offset = static_cast<size_t>(copy_start - snap.file_offset);
        const size_t dst_offset = static_cast<size_t>(copy_start - range_start);
        const size_t copy_len = static_cast<size_t>(copy_end - copy_start);
        const char* src_ptr = static_cast<const char*>(shm.get_ptr(snap.data_offset));
        std::memcpy(merged_buffer->data() + dst_offset, src_ptr + src_offset, copy_len);
    }

    release_pinned_pages(shm, sb, out_pinned_pages);
    out_pinned_pages.clear();
    out_segments.push_back(ScatterGatherSegment{
        .data = merged_buffer->data(),
        .len = static_cast<size_t>(part_size),
        .is_zero_fill = false,
        .owned_buffer = merged_buffer,
    });
    return true;
}

bool materialize_upload_segments(const std::vector<ScatterGatherSegment>& segments,
                                 uint64_t expected_length,
                                 std::shared_ptr<std::vector<char>>* out_payload,
                                 std::string* err_msg) {
    if (!out_payload) {
        if (err_msg) {
            *err_msg = "immutable extent staging output pointer is null";
        }
        return false;
    }

    uint64_t total_length = 0;
    for (const auto& seg : segments) {
        if (seg.len > 0 && !seg.is_zero_fill && seg.data == nullptr) {
            if (err_msg) {
                *err_msg = "immutable extent staging observed null payload segment";
            }
            return false;
        }
        if (total_length > UINT64_MAX - static_cast<uint64_t>(seg.len)) {
            if (err_msg) {
                *err_msg = "immutable extent staging segment length overflow";
            }
            return false;
        }
        total_length += static_cast<uint64_t>(seg.len);
    }

    if (total_length != expected_length) {
        if (err_msg) {
            *err_msg = "immutable extent staging length mismatch";
        }
        return false;
    }

    auto payload = std::make_shared<std::vector<char>>(static_cast<size_t>(total_length), 0);
    size_t cursor = 0;
    for (const auto& seg : segments) {
        if (seg.len == 0) {
            continue;
        }
        if (seg.is_zero_fill) {
            std::memset(payload->data() + cursor, 0, seg.len);
        } else {
            std::memcpy(payload->data() + cursor, seg.data, seg.len);
        }
        cursor += seg.len;
    }
    *out_payload = std::move(payload);
    return true;
}

bool materialize_visible_manifest_range(Aws::S3::S3Client& s3_client,
                                        const std::string& bucket_name,
                                        const Aws::String& key_name,
                                        uint32_t meta_offset,
                                        uint64_t range_start,
                                        uint64_t range_size,
                                        std::shared_ptr<std::vector<char>>* out_payload,
                                        std::string* err_msg,
                                        FinalizeFailureInfo* out_failure = nullptr) {
    if (!out_payload) {
        if (err_msg) {
            *err_msg = "visible manifest range output pointer is null";
        }
        return false;
    }
    out_payload->reset();
    if (range_size == 0) {
        *out_payload = std::make_shared<std::vector<char>>();
        return true;
    }
    if (range_size > static_cast<uint64_t>(SIZE_MAX)) {
        if (err_msg) {
            *err_msg = "visible manifest range exceeds addressable memory";
        }
        return false;
    }

    ReadMissManifestPlan plan;
    std::string plan_error;
    if (!plan_read_miss_from_visible_manifest(
            meta_offset,
            range_start,
            range_size,
            &plan,
            &plan_error)) {
        if (err_msg) {
            *err_msg = plan_error;
        }
        return false;
    }

    std::string local_error;
    std::vector<char> materialized;
    const tachyon::worker::PersistedBaseRangeReader persisted_base_reader =
        [&](uint64_t logical_offset, size_t length, char* dst, std::string* error) {
            return fetch_object_range_into_buffer(
                s3_client,
                bucket_name,
                key_name,
                logical_offset,
                length,
                dst,
                error,
                out_failure);
        };
    const tachyon::worker::WalRangeReader wal_reader =
        [](const tachyon::worker::manifest_journal::ManifestReadSegment& segment,
           size_t length,
           char* dst,
           std::string* error) {
            tachyon::core::local_wal::DurableRangeRef ref{};
            ref.tx_id = segment.wal_tx_id;
            ref.wal_record_offset = segment.wal_record_offset;
            ref.wal_payload_offset = segment.wal_payload_offset;
            ref.wal_payload_length = static_cast<uint64_t>(length);
            ref.logical_offset = segment.logical_offset;
            ref.logical_length = static_cast<uint64_t>(length);
            ref.write_epoch = segment.write_epoch;
            std::vector<char> bytes;
            if (!tachyon::core::local_wal::read_durable_range_ref(
                    TachyonConfig::Get().local_wal_path,
                    ref,
                    &bytes,
                    error)) {
                return false;
            }
            if (bytes.size() != length) {
                if (error) {
                    *error = "MPU part WAL read length mismatch";
                }
                return false;
            }
            std::memcpy(dst, bytes.data(), length);
            return true;
        };
    const bool ok = tachyon::worker::materialize_visible_manifest_segments(
        plan.segments,
        range_start,
        range_size,
        persisted_base_reader,
        wal_reader,
        &materialized,
        &local_error);

    release_read_miss_manifest_pin(meta_offset, plan.reader_pin_token);
    if (!ok) {
        if (err_msg) {
            *err_msg = local_error;
        }
        return false;
    }
    if (plan.planned_bytes != range_size) {
        if (err_msg) {
            *err_msg = "visible manifest range did not cover requested upload part";
        }
        return false;
    }
    *out_payload = std::make_shared<std::vector<char>>(std::move(materialized));
    if (err_msg) {
        err_msg->clear();
    }
    return true;
}

}  // namespace

void handle_mpu_upload_part(Aws::S3::S3Client& s3_client,
                            SharedMemoryManager& shm,
                            const SuperBlock* sb,
                            const std::string& bucket_name,
                            const WorkerTask& task) {
    if (task.kind != WorkerTaskKind::MPU_UPLOAD_PART || !task.mpu_state) {
        return;
    }
    auto state = task.mpu_state;

    {
        std::lock_guard<std::mutex> guard(state->mutex);
        if (state->failed) {
            if (task.part_number > 0 && task.part_number <= state->inflight_parts.size()) {
                state->inflight_parts[task.part_number - 1] = false;
            }
            if (state->pending_parts == 0) {
                std::cerr << "[Worker] CRITICAL: pending_parts underflow while dropping failed MPU task."
                          << std::endl;
#ifndef NDEBUG
                std::abort();
#endif
            } else {
                state->pending_parts--;
            }
            state->cv.notify_all();
            return;
        }
    }

    FileMeta* meta = meta_from_offset(shm, sb, task.meta_offset);
    if (!meta || !meta->is_valid) {
        FinalizeFailureInfo failure_info;
        set_finalize_failure_info(
            &failure_info,
            FinalizeFailureClass::GENERAL,
            false,
            "invalid file meta while uploading MPU part",
            task.part_number,
            task.part_offset,
            task.part_size);
        finish_mpu_part_task(state, task.part_number, false, Aws::String(),
                             0,
                             failure_info.detail,
                             MPUPartFailureDisposition::STICKY_FATAL,
                             &failure_info);
        return;
    }

    uint64_t remote_base_object_size = 0;
    bool remote_base_reprobe_required = false;
    {
        std::lock_guard<std::mutex> guard(state->mutex);
        remote_base_object_size = state->base_object_ready.load(std::memory_order_acquire)
            ? state->base_object_size
            : 0;
        remote_base_reprobe_required = state->remote_base_reprobe_required;
    }
    if (remote_base_reprobe_required && remote_base_object_size == 0) {
        const int reprobe_delay_ms =
            std::max(0, g_worker_runtime_tuning.upload_retry_base_delay_ms.value);
        if (reprobe_delay_ms > 0) {
            std::this_thread::sleep_for(std::chrono::milliseconds(reprobe_delay_ms));
        }
        bool remote_base_ready = false;
        uint64_t reprobed_remote_base_size = 0;
        std::string probe_err;
        FinalizeFailureInfo probe_failure_info;
        if (!probe_remote_base_object_ready(
                s3_client,
                bucket_name,
                state->key,
                state,
                "MPU_PART",
                &remote_base_ready,
                &reprobed_remote_base_size,
                &probe_err,
                &probe_failure_info)) {
            finish_mpu_part_task(
                state,
                task.part_number,
                false,
                Aws::String(),
                0,
                probe_err,
                probe_failure_info.retryable
                    ? MPUPartFailureDisposition::RETRYABLE_ATTEMPT
                    : MPUPartFailureDisposition::STICKY_FATAL,
                &probe_failure_info);
            return;
        }
        remote_base_object_size = remote_base_ready ? reprobed_remote_base_size : 0;
    }

    std::shared_ptr<std::vector<char>> upload_payload;
    std::string staged_range_error;
    FinalizeFailureInfo staged_failure_info;
    if (!materialize_visible_manifest_range(s3_client,
                                            bucket_name,
                                            state->key,
                                            task.meta_offset,
                                            task.part_offset,
                                            task.part_size,
                                            &upload_payload,
                                            &staged_range_error,
                                            &staged_failure_info)) {
        upload_payload.reset();
    }

    std::vector<PinnedPageSnapshot> pinned_pages;
    std::vector<ScatterGatherSegment> segments;
    std::string payload_err = staged_range_error;
    FinalizeFailureInfo payload_failure_info;
    if (!upload_payload && !build_upload_part_segments(
            s3_client,
            shm,
            sb,
            bucket_name,
            state->key,
            meta,
            task.part_offset,
            task.part_size,
            remote_base_object_size,
            remote_base_reprobe_required,
            pinned_pages,
            segments,
            &payload_err,
            &payload_failure_info)) {
        FinalizeFailureInfo failure_info = payload_failure_info;
        if (!failure_info.has_failure()) {
            set_finalize_failure_info(
                &failure_info,
                FinalizeFailureClass::GENERAL,
                false,
                "failed to build MPU part scatter-gather segments: " + payload_err,
                task.part_number,
                task.part_offset,
                task.part_size);
        } else {
            failure_info.part_number = task.part_number;
            failure_info.part_offset = task.part_offset;
            failure_info.part_size = task.part_size;
            if (failure_info.detail.empty()) {
                failure_info.detail = "failed to build MPU part scatter-gather segments: " + payload_err;
            }
        }
        if (failure_info.failure_class == FinalizeFailureClass::REMOTE_BASE_PROBE &&
            failure_info.retryable) {
            std::lock_guard<std::mutex> guard(state->mutex);
            state->base_object_ready.store(false, std::memory_order_release);
            state->base_object_probe_attempted = false;
            state->base_object_size = 0;
            state->remote_base_reprobe_required = true;
            state->last_failure_info = failure_info;
        }
        finish_mpu_part_task(state, task.part_number, false, Aws::String(),
                             0,
                             failure_info.detail,
                             (failure_info.failure_class == FinalizeFailureClass::REMOTE_BASE_PROBE &&
                              failure_info.retryable)
                                 ? MPUPartFailureDisposition::RETRYABLE_ATTEMPT
                                 : MPUPartFailureDisposition::STICKY_FATAL,
                             &failure_info);
        return;
    }

    if (!upload_payload &&
        !materialize_upload_segments(segments, task.part_size, &upload_payload, &payload_err)) {
        FinalizeFailureInfo failure_info;
        set_finalize_failure_info(
            &failure_info,
            FinalizeFailureClass::GENERAL,
            false,
            "failed to materialize immutable MPU extent payload: " + payload_err,
            task.part_number,
            task.part_offset,
            task.part_size);
        finish_mpu_part_task(state,
                             task.part_number,
                             false,
                             Aws::String(),
                             0,
                             failure_info.detail,
                             MPUPartFailureDisposition::STICKY_FATAL,
                             &failure_info);
        return;
    }

    release_pinned_pages(shm, sb, pinned_pages);
    pinned_pages.clear();
    segments.clear();

    if (!upload_payload || upload_payload->size() != task.part_size) {
        FinalizeFailureInfo failure_info;
        set_finalize_failure_info(
            &failure_info,
            FinalizeFailureClass::GENERAL,
            false,
            "materialized MPU payload length mismatch",
            task.part_number,
            task.part_offset,
            task.part_size);
        finish_mpu_part_task(state,
                             task.part_number,
                             false,
                             Aws::String(),
                             0,
                             failure_info.detail,
                             MPUPartFailureDisposition::STICKY_FATAL,
                             &failure_info);
        return;
    }

    bool upload_success = false;
    Aws::String upload_etag;
    std::string upload_error_message;
    FinalizeFailureInfo upload_failure_info;
    {
        Aws::S3::Model::UploadPartRequest request;
        request.SetBucket(bucket_name.c_str());
        request.SetKey(state->key);
        request.SetUploadId(state->upload_id);
        request.SetPartNumber(static_cast<int>(task.part_number));
        request.SetContentLength(static_cast<long long>(upload_payload->size()));

        auto body = Aws::MakeShared<Aws::StringStream>("TachyonMpuPartBody");
        body->write(upload_payload->data(), static_cast<std::streamsize>(upload_payload->size()));
        body->seekg(0, std::ios::beg);
        request.SetBody(body);

        if (!verify_network_call_outside_allocator_lock("MPU_PART", "UploadPart")) {
            upload_error_message = "UploadPart blocked by allocator_lock guard";
            set_finalize_failure_info(
                &upload_failure_info,
                FinalizeFailureClass::GENERAL,
                false,
                upload_error_message,
                task.part_number,
                task.part_offset,
                task.part_size);
        } else {
            {
                std::lock_guard<std::mutex> guard(state->mutex);
                state->bench_q3.upload_part_requests++;
            }
            const auto outcome = s3_client.UploadPart(request);
            if (outcome.IsSuccess()) {
                upload_success = true;
                upload_etag = outcome.GetResult().GetETag();
            } else {
                upload_error_message = "UploadPart failed: " + outcome.GetError().GetMessage();
                set_finalize_failure_info(
                    &upload_failure_info,
                    FinalizeFailureClass::GENERAL,
                    s3_request_error_is_retryable(
                        static_cast<int>(outcome.GetError().GetResponseCode()),
                        outcome.GetError().GetExceptionName(),
                        outcome.GetError().GetMessage()),
                    upload_error_message,
                    task.part_number,
                    task.part_offset,
                    task.part_size,
                    static_cast<int>(outcome.GetError().GetResponseCode()));
            }
        }
    }

    if (!upload_success) {
        finish_mpu_part_task(
            state,
            task.part_number,
            false,
            Aws::String(),
            0,
            upload_error_message,
            MPUPartFailureDisposition::STICKY_FATAL,
            &upload_failure_info);
        return;
    }

    PerFileRWLockTable lock_table(shm.get_base());
    PerFileWriteGuard commit_guard;
    if (!acquire_per_file_write_guard(&lock_table, sb, task.meta_offset, "MPU_COMMIT", &commit_guard)) {
        FinalizeFailureInfo failure_info;
        set_finalize_failure_info(
            &failure_info,
            FinalizeFailureClass::GENERAL,
            finalize_errno_is_retryable(errno),
            std::string("failed to acquire per-file lock for commit: ") + std::strerror(errno),
            task.part_number,
            task.part_offset,
            task.part_size);
        finish_mpu_part_task(
            state,
            task.part_number,
            false,
            Aws::String(),
            0,
            failure_info.detail,
            MPUPartFailureDisposition::STICKY_FATAL,
            &failure_info);
        return;
    }

    mark_uploaded_pages_clean(shm, sb, task.dirty_pages_for_commit);

    finish_mpu_part_task(
        state,
        task.part_number,
        true,
        upload_etag,
        task.part_size,
        std::string(),
        MPUPartFailureDisposition::STICKY_FATAL);
    if (remote_base_reprobe_required && remote_base_object_size > 0) {
        std::lock_guard<std::mutex> guard(state->mutex);
        state->remote_base_reprobe_required = false;
    }
}
