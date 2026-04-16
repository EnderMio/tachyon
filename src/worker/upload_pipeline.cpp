#include "worker/upload_pipeline.hpp"

#include <algorithm>
#include <cerrno>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <limits>
#include <memory>
#include <mutex>
#include <thread>
#include <unordered_map>
#include <vector>

#include <aws/s3/S3Client.h>
#include <aws/s3/model/PutObjectRequest.h>

#include "core/allocator.hpp"
#include "core/config.hpp"
#include "core/frontend_stage_path.hpp"
#include "core/file_crc32.hpp"
#include "core/layout.hpp"
#include "core/shm_manager.hpp"
#include "core/s3_multipart_limits.hpp"
#include "worker/active_mpu_policy.hpp"
#include "worker/active_mpu_runtime.hpp"
#include "worker/cache_pressure_policy.hpp"
#include "worker/manifest_publication_runtime.hpp"
#include "worker/mpu_finalize.hpp"
#include "worker/mpu_part_upload.hpp"
#include "worker/page_cache_state.hpp"
#include "worker/page_stream.hpp"
#include "worker/pressure_authority.hpp"
#include "worker/shared_memory_owner.hpp"
#include "worker/upload_telemetry.hpp"
#include "worker/worker_file_locking.hpp"
#include "worker/worker_runtime_tuning.hpp"

namespace {
bool page_range_fully_within_uploaded_part(uint64_t file_offset,
                                           uint64_t data_len,
                                           uint64_t part_size,
                                           uint64_t file_size,
                                           const std::vector<bool>& committed_parts,
                                           bool preserve_partial_tail_part) {
    if (part_size == 0 || data_len == 0 || committed_parts.empty()) {
        return false;
    }

    const uint64_t range_end = file_offset + data_len - 1;
    const uint64_t first_part_idx = file_offset / part_size;
    const uint64_t last_part_idx = range_end / part_size;
    if (first_part_idx != last_part_idx) {
        return false;
    }
    if (first_part_idx >= committed_parts.size()) {
        return false;
    }
    if (!committed_parts[static_cast<size_t>(first_part_idx)]) {
        return false;
    }
    if (preserve_partial_tail_part && file_size > 0) {
        const uint64_t tail_part_size = file_size % part_size;
        if (tail_part_size != 0) {
            const uint64_t tail_part_idx = (file_size - 1) / part_size;
            if (first_part_idx == tail_part_idx) {
                return false;
            }
        }
    }
    return true;
}

bool verify_file_crc32_before_upload(SharedMemoryManager& shm,
                                     const SuperBlock* sb,
                                     FileMeta* meta,
                                     const char* reason_tag,
                                     const Aws::String& key_name) {
    if (!sb || !meta) {
        errno = EIO;
        return false;
    }

    uint32_t computed_crc32 = 0;
    bool resident_snapshot_complete = true;
    std::string crc_err;
    if (!compute_file_crc32_snapshot(shm, sb, meta, &computed_crc32, &crc_err, &resident_snapshot_complete)) {
        errno = EIO;
        std::cerr << "[Upload][" << reason_tag << "][CRC32] Failed to compute CRC32 for "
                  << key_name << ": " << crc_err << std::endl;
        return false;
    }

    if (!resident_snapshot_complete) {
        std::cout << "[Upload][" << reason_tag << "][CRC32] Resident snapshot incomplete for "
                  << key_name << "; skipping strict CRC verification. detail=" << crc_err << std::endl;
        return true;
    }

    uint32_t expected_crc32 = 0;
    uint64_t expected_size = 0;
    if (!load_file_crc32_metadata(meta, &expected_crc32, &expected_size)) {
        publish_file_crc32_metadata(meta, computed_crc32, meta->file_size);
        std::cout << "[Upload][" << reason_tag << "][CRC32] Seeded CRC32 metadata for "
                  << key_name << " (crc32=" << computed_crc32
                  << ", expected_size=" << meta->file_size
                  << ", actual_size=" << meta->file_size
                  << ", size_match=1)" << std::endl;
        return true;
    }

    const bool size_match = (expected_size == meta->file_size);
    if (!size_match || expected_crc32 != computed_crc32) {
        errno = EILSEQ;
        std::cerr << "[Upload][" << reason_tag << "][CRC32] MISMATCH for "
                  << key_name
                  << " (expected_crc32=" << expected_crc32
                  << ", expected_size=" << expected_size
                  << ", actual_crc32=" << computed_crc32
                  << ", actual_size=" << meta->file_size
                  << ", size_match=" << (size_match ? 1 : 0)
                  << ")" << std::endl;
        return false;
    }

    std::cout << "[Upload][" << reason_tag << "][CRC32] verified for "
              << key_name
              << " (crc32=" << computed_crc32
              << ", expected_size=" << expected_size
              << ", actual_size=" << meta->file_size
              << ", size_match=1)" << std::endl;
    return true;
}

uint64_t compute_mpu_part_size_bytes() {
    return g_worker_runtime_tuning.s3_multipart_part_size_bytes.value;
}

std::shared_ptr<std::mutex> get_or_create_upload_lock(MPURuntimeContext& mpu_ctx,
                                                      uint32_t meta_offset) {
    std::lock_guard<std::mutex> guard(mpu_ctx.file_upload_locks_mutex);
    auto it = mpu_ctx.file_upload_locks.find(meta_offset);
    if (it != mpu_ctx.file_upload_locks.end()) {
        return it->second;
    }

    auto lock_ptr = std::make_shared<std::mutex>();
    mpu_ctx.file_upload_locks.emplace(meta_offset, lock_ptr);
    return lock_ptr;
}

bool upload_frontend_stage_file_to_s3(Aws::S3::S3Client& s3_client,
                                      SharedMemoryManager& shm,
                                      const SuperBlock* sb,
                                      const std::string& bucket_name,
                                      FileMeta* meta,
                                      const char* reason_tag,
                                      bool finalize_upload) {
    if (!meta) {
        errno = EINVAL;
        return false;
    }

    uint32_t meta_offset = TachyonConfig::NULL_OFFSET;
    if (!resolve_meta_offset(shm, sb, meta, &meta_offset)) {
        return false;
    }

    const TachyonConfig& config = TachyonConfig::Get();
    std::filesystem::path stage_path;
    std::string stage_err;
    if (!resolve_frontend_stage_path(config, meta->filename, &stage_path, &stage_err)) {
        errno = EINVAL;
        std::cerr << "[Upload][" << reason_tag << "] Failed to resolve frontend stage path for "
                  << meta->filename << ": " << stage_err << std::endl;
        return false;
    }

    std::error_code stat_ec;
    const uint64_t stage_size =
        std::filesystem::exists(stage_path, stat_ec) && !stat_ec
            ? static_cast<uint64_t>(std::filesystem::file_size(stage_path, stat_ec))
            : 0;
    if (stat_ec) {
        errno = EIO;
        std::cerr << "[Upload][" << reason_tag << "] Failed to stat frontend stage file "
                  << stage_path << ": " << stat_ec.message() << std::endl;
        return false;
    }

    meta->file_size = stage_size;
    const Aws::String key_name = key_from_meta(meta);
    BenchQ3UploadCounters local_bench_q3;
    local_bench_q3.retry_max = bench_q3_retry_max();

    Aws::S3::Model::PutObjectRequest request;
    request.SetBucket(bucket_name.c_str());
    request.SetKey(key_name);
    auto stream_ptr = Aws::MakeShared<Aws::FStream>(
        "FrontendStageInputStream",
        stage_path.c_str(),
        std::ios_base::in | std::ios_base::binary);
    if (!stream_ptr->good()) {
        errno = ENOENT;
        std::cerr << "[Upload][" << reason_tag << "] Failed to open frontend stage file "
                  << stage_path << std::endl;
        return false;
    }
    request.SetBody(stream_ptr);
    request.SetContentLength(static_cast<long long>(stage_size));

    local_bench_q3.put_object_requests++;
    auto outcome = s3_client.PutObject(request);
    if (!outcome.IsSuccess()) {
        errno = EIO;
        emit_bench_q3_v1(
            std::cerr,
            reason_tag,
            "failure",
            "put_object",
            key_name,
            meta_offset,
            finalize_upload,
            local_bench_q3,
            capture_bench_q3_mechanism_snapshot(shm, sb, meta, nullptr),
            stage_size,
            0);
        std::cerr << "[Upload][" << reason_tag << "] Frontend stage PutObject failed for "
                  << key_name << ": " << outcome.GetError().GetMessage() << std::endl;
        return false;
    }

    if (finalize_upload) {
        std::string publish_error;
        if (!maybe_publish_manifest_generation(meta_offset, meta, reason_tag, &publish_error)) {
            errno = EIO;
            std::cerr << "[Upload][" << reason_tag << "] Frontend stage manifest publish failed for "
                      << key_name << ": " << publish_error << std::endl;
            return false;
        }
    }

    emit_bench_q3_v1(
        std::cout,
        reason_tag,
        "success",
        "put_object",
        key_name,
        meta_offset,
        finalize_upload,
        local_bench_q3,
        capture_bench_q3_mechanism_snapshot(shm, sb, meta, nullptr),
        stage_size,
        stage_size);
    std::cout << "[Upload][" << reason_tag << "] Frontend stage success: " << key_name
              << " (PutObject)" << std::endl;
    return true;
}

}  // namespace

bool collect_dirty_part_plans(SharedMemoryManager& shm,
                              const SuperBlock* sb,
                              FileMeta* meta,
                              uint64_t part_size,
                              bool allow_sub_min_tail_part,
                              bool include_clean_parts,
                              std::vector<DirtyPartPlan>& out_plans,
                              std::string* err_msg) {
    out_plans.clear();
    if (!meta || meta->file_size == 0) {
        return true;
    }
    if (part_size == 0) {
        if (err_msg) {
            *err_msg = "part size is zero while scanning dirty plans";
        }
        return false;
    }

    std::unordered_map<uint32_t, size_t> plan_index_by_part;
    if (include_clean_parts) {
        const uint32_t required_parts = compute_part_count_for_file(meta->file_size, part_size, err_msg);
        if (required_parts == 0 && meta->file_size > 0) {
            return false;
        }
        for (uint32_t part_number = 1; part_number <= required_parts; ++part_number) {
            const uint64_t part_offset = static_cast<uint64_t>(part_number - 1) * part_size;
            const uint64_t remain = meta->file_size - part_offset;
            const uint64_t this_part_size = std::min<uint64_t>(part_size, remain);
            if (this_part_size < kS3MultipartMinPartSize && !allow_sub_min_tail_part) {
                continue;
            }
            plan_index_by_part.emplace(part_number, out_plans.size());
            out_plans.push_back(DirtyPartPlan{
                .part_number = part_number,
                .part_offset = part_offset,
                .part_size = this_part_size,
                .logical_dirty_bytes = 0,
                .dirty_pages = {},
            });
        }
    }
    if (meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
        return true;
    }

    const size_t page_size = TachyonConfig::Get().page_size;

    SuperBlock* sb_mut = static_cast<SuperBlock*>(shm.get_base());
    WorkerAllocatorLockGuard guard(sb_mut->allocator_lock);

    uint32_t current = meta->first_page_offset;
    size_t hop_count = 0;
    while (current != TachyonConfig::NULL_OFFSET) {
        if (++hop_count > sb->total_pages + 1) {
            if (err_msg) {
                *err_msg = "page chain loop detected while scanning dirty MPU plans";
            }
            return false;
        }
        if (!is_valid_page_offset(sb, current)) {
            if (err_msg) {
                *err_msg = "invalid page offset while scanning dirty MPU plans";
            }
            return false;
        }

        Page* page = reinterpret_cast<Page*>(shm.get_ptr(current));
        current = page->next_offset;

        if (!page_has_unflushed_writes(page)) {
            continue;
        }
        if (page->state.load(std::memory_order_acquire) != PageState::READY) {
            continue;
        }
        if (page->file_offset >= meta->file_size) {
            continue;
        }

        const uint64_t part_idx64 = page->file_offset / part_size;
        if (part_idx64 > UINT32_MAX) {
            if (err_msg) {
                *err_msg = "part index overflow while scanning dirty MPU plans";
            }
            return false;
        }
        const uint32_t part_number = static_cast<uint32_t>(part_idx64 + 1);
        if (part_number > tachyon::s3::kMultipartMaxParts) {
            if (err_msg) {
                *err_msg = "part number exceeds S3 MPU limits";
            }
            return false;
        }

        size_t plan_idx = 0;
        auto it = plan_index_by_part.find(part_number);
        if (it == plan_index_by_part.end()) {
            const uint64_t part_offset = static_cast<uint64_t>(part_number - 1) * part_size;
            const uint64_t remain = meta->file_size - part_offset;
            const uint64_t this_part_size = std::min<uint64_t>(part_size, remain);
            if (this_part_size < kS3MultipartMinPartSize && !allow_sub_min_tail_part) {
                continue;
            }
            out_plans.push_back(DirtyPartPlan{
                .part_number = part_number,
                .part_offset = part_offset,
                .part_size = this_part_size,
                .logical_dirty_bytes = 0,
                .dirty_pages = {},
            });
            plan_idx = out_plans.size() - 1;
            plan_index_by_part.emplace(part_number, plan_idx);
        } else {
            plan_idx = it->second;
        }
        out_plans[plan_idx].logical_dirty_bytes += logical_bytes_for_page(meta, page, page_size);
        out_plans[plan_idx].dirty_pages.push_back(DirtyPageCommitInfo{
            .page_offset = static_cast<uint32_t>(shm.get_offset(page)),
            .write_epoch = page->write_epoch.load(std::memory_order_acquire),
        });
    }

    std::sort(
        out_plans.begin(),
        out_plans.end(),
        [](const DirtyPartPlan& a, const DirtyPartPlan& b) {
            return a.part_number < b.part_number;
        });

    return true;
}

void mark_uploaded_pages_clean(SharedMemoryManager& shm,
                               const SuperBlock* sb,
                               const std::vector<DirtyPageCommitInfo>& dirty_pages) {
    if (dirty_pages.empty()) {
        return;
    }

    SuperBlock* sb_mut = static_cast<SuperBlock*>(shm.get_base());
    WorkerAllocatorLockGuard guard(sb_mut->allocator_lock);
    for (const DirtyPageCommitInfo& info : dirty_pages) {
        const uint32_t page_offset = info.page_offset;
        if (!is_valid_page_offset(sb, page_offset)) {
            std::cerr << "[Worker] CRITICAL: Invalid page offset while marking uploaded pages clean: "
                      << page_offset << std::endl;
#ifndef NDEBUG
            std::abort();
#endif
            continue;
        }
        Page* page = reinterpret_cast<Page*>(shm.get_ptr(page_offset));
        uint32_t expected = info.write_epoch;
        if (!page->write_epoch.compare_exchange_strong(
                expected,
                expected,
                std::memory_order_acq_rel,
                std::memory_order_acquire)) {
            continue;
        }

        uint32_t committed = page->committed_epoch.load(std::memory_order_acquire);
        while (committed < info.write_epoch) {
            if (page->committed_epoch.compare_exchange_weak(
                    committed,
                    info.write_epoch,
                    std::memory_order_acq_rel,
                    std::memory_order_acquire)) {
                break;
            }
        }
    }
}

size_t enqueue_dirty_part_tasks(BackgroundFlushPool* mpu_part_pool,
                                uint32_t meta_offset,
                                const std::shared_ptr<MPUState>& state,
                                const std::vector<DirtyPartPlan>& plans) {
    if (!mpu_part_pool || !state) {
        return 0;
    }

    size_t scheduled = 0;
    for (const auto& plan : plans) {
        bool should_submit = false;
        {
            std::lock_guard<std::mutex> guard(state->mutex);
            if (state->failed) {
                break;
            }
            std::string part_count_err;
            if (plan.part_number == 0 ||
                !ensure_part_trackers_unlocked(*state, plan.part_number, &part_count_err)) {
                state->failed = true;
                state->error_message = part_count_err.empty()
                    ? "invalid part number while scheduling dirty MPU plans"
                    : part_count_err;
                break;
            }

            const size_t idx = static_cast<size_t>(plan.part_number - 1);
            if (state->inflight_parts[idx]) {
                continue;
            }

            state->inflight_parts[idx] = true;
            state->pending_parts++;
            state->bench_q3.logical_dirty_bytes += plan.logical_dirty_bytes;
            should_submit = true;
        }

        if (!should_submit) {
            continue;
        }

        PageFlushTask task;
        task.kind = FlushTaskKind::MPU_UPLOAD_PART;
        task.page_offset = plan.part_number;
        task.meta_offset = meta_offset;
        task.mpu_state = state;
        task.part_number = plan.part_number;
        task.part_offset = plan.part_offset;
        task.part_size = plan.part_size;
        task.dirty_pages_for_commit = plan.dirty_pages;

        if (mpu_part_pool->submit(task) != FlushTaskSubmitResult::ACCEPTED) {
            std::lock_guard<std::mutex> guard(state->mutex);
            const size_t idx = static_cast<size_t>(plan.part_number - 1);
            state->inflight_parts[idx] = false;
            if (state->pending_parts == 0) {
                std::cerr << "[Worker] CRITICAL: pending_parts underflow while reverting unscheduled MPU task."
                          << std::endl;
#ifndef NDEBUG
                std::abort();
#endif
            } else {
                state->pending_parts--;
            }
            if (state->bench_q3.logical_dirty_bytes >= plan.logical_dirty_bytes) {
                state->bench_q3.logical_dirty_bytes -= plan.logical_dirty_bytes;
            } else {
                state->bench_q3.logical_dirty_bytes = 0;
            }
            continue;
        }

        scheduled++;
    }

    return scheduled;
}

uint32_t reclaim_uploaded_clean_pages_for_uploaded_state(SharedMemoryManager& shm,
                                                         const SuperBlock* sb,
                                                         FileMeta* meta,
                                                         const std::shared_ptr<MPUState>& state,
                                                         bool preserve_partial_tail_part,
                                                         uint32_t max_reclaim_pages,
                                                         bool low_value_only) {
    if (!meta || !state || !sb || meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
        return 0;
    }
    if (max_reclaim_pages == 0) {
        return 0;
    }

    uint64_t part_size = 0;
    std::vector<bool> committed_parts;
    {
        std::lock_guard<std::mutex> guard(state->mutex);
        part_size = state->part_size;
        committed_parts = state->committed_parts;
    }
    if (part_size == 0 || committed_parts.empty()) {
        return 0;
    }

    PageAllocator allocator(shm.get_base());
    SuperBlock* sb_mut = static_cast<SuperBlock*>(shm.get_base());
    uint32_t reclaimed = 0;
    const uint64_t page_size = static_cast<uint64_t>(TachyonConfig::Get().page_size);
    WorkerAllocatorLockGuard guard(sb_mut->allocator_lock);

    uint32_t prev = TachyonConfig::NULL_OFFSET;
    uint32_t current = meta->first_page_offset;
    size_t hop_count = 0;
    while (current != TachyonConfig::NULL_OFFSET) {
        if (++hop_count > sb->total_pages + 1) {
            std::cerr << "[Upload][FILE_CLOSE] CRITICAL: Page chain loop detected while reclaiming uploaded clean pages."
                      << std::endl;
#ifndef NDEBUG
            std::abort();
#endif
            break;
        }
        if (!is_valid_page_offset(sb, current)) {
            std::cerr << "[Upload][FILE_CLOSE] CRITICAL: Invalid page offset while reclaiming uploaded clean pages: "
                      << current << std::endl;
#ifndef NDEBUG
            std::abort();
#endif
            break;
        }

        Page* page = reinterpret_cast<Page*>(shm.get_ptr(current));
        const uint32_t next = page->next_offset;
        const PageState page_state = page->state.load(std::memory_order_acquire);
        const uint32_t pin_count = page->pin_count.load(std::memory_order_acquire);
        const uint32_t page_idx = static_cast<uint32_t>(page->file_offset / page_size);
        const bool can_reclaim = (page_state == PageState::READY) &&
                                 !page_has_unflushed_writes(page) &&
                                 (pin_count == 0) &&
                                 (!low_value_only || is_low_value_page_for_eviction(meta, page_idx)) &&
                                 page_range_fully_within_uploaded_part(
                                     page->file_offset,
                                     std::max<uint64_t>(1, page->data_len),
                                     part_size,
                                     meta->file_size,
                                     committed_parts,
                                     preserve_partial_tail_part);
        if (!can_reclaim) {
            prev = current;
            current = next;
            continue;
        }

        if (prev == TachyonConfig::NULL_OFFSET) {
            meta->first_page_offset = next;
        } else {
            Page* prev_page = reinterpret_cast<Page*>(shm.get_ptr(prev));
            prev_page->next_offset = next;
        }
        if (meta->last_page_offset == current) {
            meta->last_page_offset = prev;
        }
        allocator.deallocate_under_lock(current);
        reclaimed++;
        if (reclaimed >= max_reclaim_pages) {
            current = next;
            break;
        }
        current = next;
    }

    if (meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
        meta->last_page_offset = TachyonConfig::NULL_OFFSET;
    }
    return reclaimed;
}

bool remote_base_object_covers_range(uint64_t remote_base_object_size,
                                     uint64_t range_start,
                                     uint64_t range_size) {
    if (range_size == 0) {
        return true;
    }
    if (range_start >= remote_base_object_size) {
        return false;
    }
    return range_size <= (remote_base_object_size - range_start);
}

bool upload_file_to_s3(Aws::S3::S3Client& s3_client,
                       SharedMemoryManager& shm,
                       const SuperBlock* sb,
                       const std::string& bucket_name,
                       FileMeta* meta,
                       BackgroundFlushPool* mpu_part_pool,
                       MPURuntimeContext& mpu_ctx,
                       const char* reason_tag,
                       bool finalize_upload,
                       FinalizeFailureInfo* out_finalize_failure,
                       bool* out_scheduled_dirty_work) {
    errno = 0;
    if (out_finalize_failure) {
        *out_finalize_failure = FinalizeFailureInfo{};
    }
    if (out_scheduled_dirty_work) {
        *out_scheduled_dirty_work = false;
    }

    if (experimental_frontend_managed_off(TachyonConfig::Get())) {
        return upload_frontend_stage_file_to_s3(
            s3_client,
            shm,
            sb,
            bucket_name,
            meta,
            reason_tag,
            finalize_upload);
    }

    if (!meta || meta->file_size == 0 || meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
        return true;
    }
    BenchQ3UploadCounters local_bench_q3;
    local_bench_q3.retry_max = bench_q3_retry_max();
    if (!mpu_part_pool) {
        errno = EIO;
        std::cerr << "[Upload][" << reason_tag << "] MPU part pool is not available." << std::endl;
        return false;
    }

    uint32_t meta_offset = TachyonConfig::NULL_OFFSET;
    if (!resolve_meta_offset(shm, sb, meta, &meta_offset)) {
        const int resolve_errno = errno;
        std::cerr << "[Upload][" << reason_tag << "] Invalid meta offset for file "
                  << meta->filename << ": " << std::strerror(resolve_errno) << std::endl;
        errno = resolve_errno;
        return false;
    }

    std::shared_ptr<std::mutex> upload_lock = get_or_create_upload_lock(mpu_ctx, meta_offset);
    std::lock_guard<std::mutex> upload_guard(*upload_lock);
    auto capture_mechanism_snapshot = [&]() {
        return capture_bench_q3_mechanism_snapshot(shm, sb, meta, mpu_part_pool);
    };

    PerFileRWLockTable lock_table(shm.get_base());
    const std::string obs_path = meta->filename;
    PerFileWriteGuard precheck_guard;
    if (!acquire_per_file_write_guard_with_obs(
            &lock_table,
            sb,
            meta_offset,
            reason_tag,
            reason_tag,
            "upload_precheck",
            obs_path,
            0,
            0,
            &precheck_guard)) {
        const int precheck_errno = errno;
        std::cerr << "[Upload][" << reason_tag << "] Failed to acquire per-file lock for precheck: "
                  << std::strerror(precheck_errno) << " (meta_offset=" << meta_offset << ")" << std::endl;
        errno = precheck_errno;
        return false;
    }

    const Aws::String key_name = key_from_meta(meta);
    const std::string key_name_str = key_name.c_str();
    const uint64_t file_size = meta->file_size;
    const bool has_active_mpu = static_cast<bool>(find_active_mpu_state(mpu_ctx, meta_offset));
    const bool has_dirty_pages = file_has_dirty_pages(shm, sb, meta);
    const uint64_t logical_dirty_bytes =
        has_dirty_pages ? compute_file_logical_dirty_bytes(shm, sb, meta, TachyonConfig::Get().page_size) : 0;
    local_bench_q3.logical_dirty_bytes = logical_dirty_bytes;
    if (!has_dirty_pages && !has_active_mpu) {
        precheck_guard.release();
        return true;
    }

    if (finalize_upload && !verify_file_crc32_before_upload(shm, sb, meta, reason_tag, key_name)) {
        return false;
    }

    std::vector<DirtyPageCommitInfo> small_file_dirty_pages;
    if (file_size < kS3MultipartMinPartSize) {
        const bool force_small_file_sync =
            finalize_upload || (reason_tag && std::strcmp(reason_tag, "EMERGENCY_FLUSH") == 0);
        if (!force_small_file_sync) {
            precheck_guard.release();
            return true;
        }

        std::vector<DirtyPartPlan> small_file_plans;
        std::string small_file_scan_err;
        if (!collect_dirty_part_plans(
                shm,
                sb,
                meta,
                file_size,
                true,
                true,
                small_file_plans,
                &small_file_scan_err)) {
            errno = EIO;
            std::cerr << "[Upload][" << reason_tag << "] Failed to snapshot small-file dirty pages for "
                      << key_name << ": " << small_file_scan_err << std::endl;
            return false;
        }

        if (!small_file_plans.empty()) {
            small_file_dirty_pages = std::move(small_file_plans.front().dirty_pages);
        }
    }

    precheck_guard.release();

    if (file_size < kS3MultipartMinPartSize) {
        const int retry_limit = g_worker_runtime_tuning.upload_retry_count.value;
        const int retry_base_delay_ms = g_worker_runtime_tuning.upload_retry_base_delay_ms.value;
        for (int attempt = 0; attempt < retry_limit; ++attempt) {
            local_bench_q3.retries_triggered = attempt;
            if (attempt > 0) {
                const int backoff_shift = std::min(attempt, 20);
                const uint64_t scaled_delay_ms =
                    static_cast<uint64_t>(retry_base_delay_ms) * (1ULL << backoff_shift);
                const int backoff_ms = static_cast<int>(std::min<uint64_t>(
                    scaled_delay_ms,
                    static_cast<uint64_t>(std::numeric_limits<int>::max())));
                std::this_thread::sleep_for(std::chrono::milliseconds(backoff_ms));
            }

            Aws::S3::Model::PutObjectRequest request;
            request.SetBucket(bucket_name.c_str());
            request.SetKey(key_name);

            auto stream_ptr = Aws::MakeShared<TachyonStream>(
                "PutObjectInputStream",
                shm,
                meta->first_page_offset,
                meta->file_size);
            request.SetBody(stream_ptr);
            request.SetContentLength(static_cast<long long>(meta->file_size));

            if (!verify_network_call_outside_allocator_lock(reason_tag, "PutObject")) {
                std::cerr << "[Upload][" << reason_tag << "] PutObject blocked by lock-order check for "
                          << key_name << std::endl;
                return false;
            }

            local_bench_q3.put_object_requests++;
            auto outcome = s3_client.PutObject(request);
            if (outcome.IsSuccess()) {
                mark_uploaded_pages_clean(shm, sb, small_file_dirty_pages);
                emit_bench_q3_v1(
                    std::cout,
                    reason_tag,
                    "success",
                    "put_object",
                    key_name,
                    meta_offset,
                    finalize_upload,
                    local_bench_q3,
                    capture_mechanism_snapshot(),
                    meta->file_size,
                    meta->file_size);
                std::cout << "[Upload][" << reason_tag << "] Success: " << key_name << " (PutObject)"
                          << std::endl;
                return true;
            }
            errno = EIO;
            const auto& error = outcome.GetError();
            std::cerr << "[Upload][" << reason_tag << "] Attempt " << (attempt + 1)
                      << " failed: " << error.GetMessage() << std::endl;
        }
        errno = EIO;
        emit_bench_q3_v1(
            std::cerr,
            reason_tag,
            "failure",
            "put_object",
            key_name,
            meta_offset,
            finalize_upload,
            local_bench_q3,
            capture_mechanism_snapshot(),
            meta->file_size,
            0);
        return false;
    }

    const uint64_t part_size = compute_mpu_part_size_bytes();
    std::shared_ptr<MPUState> state;
    std::string ensure_state_err;
    FinalizeFailureInfo ensure_state_failure_info;
    if (!ensure_active_mpu_state(
            s3_client,
            bucket_name,
            meta_offset,
            meta,
            part_size,
            mpu_ctx,
            reason_tag,
            &local_bench_q3,
            &state,
            &ensure_state_err,
            &ensure_state_failure_info)) {
        if (finalize_upload && out_finalize_failure) {
            if (!ensure_state_failure_info.has_failure()) {
                const FinalizeFailureClass failure_class =
                    ensure_state_err.find("HeadObject failed:") != std::string::npos
                        ? FinalizeFailureClass::REMOTE_BASE_PROBE
                        : FinalizeFailureClass::GENERAL;
                set_finalize_failure_info(
                    &ensure_state_failure_info,
                    failure_class,
                    false,
                    ensure_state_err);
            }
            *out_finalize_failure = ensure_state_failure_info;
        }
        emit_bench_q3_v1(
            std::cerr,
            reason_tag,
            "failure",
            "mpu",
            key_name,
            meta_offset,
            finalize_upload,
            local_bench_q3,
            capture_mechanism_snapshot(),
            meta->file_size,
            0);
        std::cerr << "[Upload][" << reason_tag << "] " << ensure_state_err
                  << " for " << key_name << std::endl;
        return false;
    }

    std::string ensure_state_failure;
    {
        std::lock_guard<std::mutex> guard(state->mutex);
        state->file_size = std::max<uint64_t>(state->file_size, file_size);
        std::string part_count_err;
        const uint32_t part_count =
            compute_part_count_for_file(state->file_size, state->part_size, &part_count_err);
        if (!ensure_part_trackers_unlocked(*state, part_count, &part_count_err)) {
            state->failed = true;
            state->error_message = part_count_err;
        }
        if (state->failed) {
            ensure_state_failure = state->error_message;
        }
    }
    if (!ensure_state_failure.empty() && !finalize_upload) {
        std::cerr << "[Upload][" << reason_tag << "] " << ensure_state_failure
                  << " for " << key_name << std::endl;
        return false;
    }

    auto schedule_dirty_once = [&](FinalizeFailureInfo* out_failure = nullptr,
                                   std::string* out_err = nullptr,
                                   size_t* out_scheduled_parts = nullptr) -> bool {
        if (out_scheduled_parts) {
            *out_scheduled_parts = 0;
        }
        PerFileWriteGuard dirty_scan_guard;
        if (!acquire_per_file_write_guard(&lock_table, sb, meta_offset, reason_tag, &dirty_scan_guard)) {
            if (out_err) {
                *out_err = std::string("Failed to acquire per-file lock for dirty scan: ") +
                           std::strerror(errno) + " (meta_offset=" + std::to_string(meta_offset) + ")";
            }
            set_finalize_failure_info(
                out_failure,
                FinalizeFailureClass::GENERAL,
                finalize_errno_is_retryable(errno),
                out_err ? *out_err : "Failed to acquire per-file lock for dirty scan");
            std::cerr << "[Upload][" << reason_tag << "] Failed to acquire per-file lock for dirty scan: "
                      << std::strerror(errno) << " (meta_offset=" << meta_offset << ")" << std::endl;
            return false;
        }

        std::vector<DirtyPartPlan> plans;
        std::string scan_err;
        if (!collect_dirty_part_plans(
                shm,
                sb,
                meta,
                state->part_size,
                finalize_upload,
                false,
                plans,
                &scan_err)) {
            if (out_err) {
                *out_err = "Failed to scan dirty MPU parts for " + key_name_str + ": " + scan_err;
            }
            std::cerr << "[Upload][" << reason_tag << "] Failed to scan dirty MPU parts for "
                      << key_name << ": " << scan_err << std::endl;
            return false;
        }

        dirty_scan_guard.release();
        if (plans.empty()) {
            return true;
        }
        if (finalize_upload) {
            std::cerr << "[Upload][" << reason_tag << "] Finalize dirty plan count=" << plans.size()
                      << std::endl;
            size_t scheduled_parts = 0;
            for (const auto& plan : plans) {
                {
                    std::lock_guard<std::mutex> guard(state->mutex);
                    if (state->failed) {
                        const FinalizeFailureInfo state_failure_info = state->last_failure_info;
                        if (out_failure && state_failure_info.has_failure()) {
                            *out_failure = state_failure_info;
                        }
                        if (out_err) {
                            *out_err = state->error_message.empty()
                                           ? "finalize dirty scheduling observed sticky MPU failure"
                                           : state->error_message;
                        }
                        return false;
                    }
                    std::string part_count_err;
                    if (plan.part_number == 0 ||
                        !ensure_part_trackers_unlocked(*state, plan.part_number, &part_count_err)) {
                        state->failed = true;
                        state->error_message = part_count_err.empty()
                            ? "invalid part number while scheduling finalize MPU plans"
                            : part_count_err;
                        if (out_failure) {
                            set_finalize_failure_info(
                                out_failure,
                                FinalizeFailureClass::GENERAL,
                                false,
                                state->error_message,
                                plan.part_number,
                                plan.part_offset,
                                plan.part_size);
                        }
                        if (out_err) {
                            *out_err = state->error_message;
                        }
                        return false;
                    }
                    const size_t idx = static_cast<size_t>(plan.part_number - 1);
                    state->inflight_parts[idx] = true;
                    state->pending_parts++;
                    state->bench_q3.logical_dirty_bytes += plan.logical_dirty_bytes;
                }

                PageFlushTask task;
                task.kind = FlushTaskKind::MPU_UPLOAD_PART;
                task.page_offset = plan.part_number;
                task.meta_offset = meta_offset;
                task.mpu_state = state;
                task.part_number = plan.part_number;
                task.part_offset = plan.part_offset;
                task.part_size = plan.part_size;
                task.dirty_pages_for_commit = plan.dirty_pages;
                handle_mpu_upload_part(s3_client, shm, sb, bucket_name, task);

                std::lock_guard<std::mutex> guard(state->mutex);
                if (state->failed) {
                    if (out_failure && state->last_failure_info.has_failure()) {
                        *out_failure = state->last_failure_info;
                    }
                    if (out_err) {
                        *out_err = state->error_message.empty()
                                       ? "finalize dirty scheduling left MPU state failed"
                                       : state->error_message;
                    }
                    return false;
                }
                scheduled_parts++;
            }
            if (out_scheduled_parts) {
                *out_scheduled_parts = scheduled_parts;
            }
            return true;
        }
        const size_t scheduled_parts = enqueue_dirty_part_tasks(mpu_part_pool, meta_offset, state, plans);
        if (out_scheduled_parts) {
            *out_scheduled_parts = scheduled_parts;
        }
        return true;
    };

    if (!finalize_upload) {
        size_t scheduled_dirty_parts = 0;
        if (!schedule_dirty_once(nullptr, nullptr, &scheduled_dirty_parts)) {
            return false;
        }
        if (out_scheduled_dirty_work) {
            *out_scheduled_dirty_work = scheduled_dirty_parts > 0;
        }
        const BenchQ3UploadSnapshot snapshot = snapshot_bench_q3_upload(state);
        emit_bench_q3_v1(
            std::cout,
            reason_tag,
            "scheduled",
            "mpu",
            key_name,
            meta_offset,
            finalize_upload,
            snapshot.counters,
            capture_mechanism_snapshot(),
            snapshot.file_size,
            snapshot.upload_bytes);
        std::lock_guard<std::mutex> guard(state->mutex);
        return !state->failed;
    }

    auto emit_finalize_bench_q3 = [&](std::ostream& os, const char* result) {
        const BenchQ3UploadSnapshot snapshot = snapshot_bench_q3_upload(state);
        emit_bench_q3_v1(
            os,
            reason_tag,
            result,
            "mpu",
            key_name,
            meta_offset,
            finalize_upload,
            snapshot.counters,
            capture_mechanism_snapshot(),
            snapshot.file_size,
            snapshot.upload_bytes);
    };

    MPUFinalizeContext finalize_ctx{
        s3_client,
        shm,
        sb,
        bucket_name,
        meta,
        meta_offset,
        mpu_ctx,
        state,
        key_name,
        key_name_str,
        reason_tag,
        schedule_dirty_once,
        emit_finalize_bench_q3,
    };
    return finalize_active_mpu_upload(finalize_ctx, out_finalize_failure);
}
