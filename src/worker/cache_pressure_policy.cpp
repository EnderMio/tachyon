#include "worker/cache_pressure_policy.hpp"

#include <algorithm>
#include <climits>
#include <iostream>
#include <sstream>

#include "core/backpressure.hpp"
#include "core/config.hpp"
#include "worker/s3_read_miss.hpp"
#include "worker/shared_memory_owner.hpp"
#include "worker/worker_runtime_tuning.hpp"

namespace {

constexpr uint32_t kSpearKeepWindowPages = 8;
constexpr uint32_t kFallbackKeepWindowPages = 2;

}  // namespace

double worker_eviction_trigger_free_ratio() {
    return std::clamp(
        g_worker_cache_policy_reserved_tuning.eviction_trigger_free_ratio_pct.value / 100.0,
        0.0,
        1.0);
}

double worker_eviction_target_free_ratio() {
    return std::clamp(
        g_worker_cache_policy_reserved_tuning.eviction_target_free_ratio_pct.value / 100.0,
        0.0,
        1.0);
}

uint32_t worker_eviction_batch_pages() {
    return std::max<uint32_t>(1, g_worker_cache_policy_reserved_tuning.eviction_batch_pages.value);
}

uint32_t worker_emergency_local_durable_stage_max_files_per_pass() {
    return std::max<uint32_t>(
        1,
        g_worker_cache_policy_reserved_tuning.emergency_local_durable_stage_max_files_per_pass.value);
}

std::chrono::milliseconds worker_eviction_tick_interval() {
    return std::chrono::milliseconds(
        std::max(1, g_worker_cache_policy_reserved_tuning.eviction_tick_ms.value));
}

std::chrono::milliseconds worker_emergency_finalize_min_interval() {
    return std::chrono::milliseconds(
        std::max(0, g_worker_cache_policy_reserved_tuning.emergency_finalize_min_interval_ms.value));
}

bool is_low_value_page_for_eviction(const FileMeta* meta, uint32_t page_idx) {
    if (!meta) {
        return false;
    }

    if (meta->last_page_idx == TachyonConfig::NULL_OFFSET) {
        return true;
    }

    const int64_t delta =
        static_cast<int64_t>(page_idx) - static_cast<int64_t>(meta->last_page_idx);
    const uint64_t abs_delta = (delta >= 0)
        ? static_cast<uint64_t>(delta)
        : static_cast<uint64_t>(-delta);

    if (meta->stride_confidence >= kSpearMinConfidence) {
        if (meta->last_stride > 0) {
            return static_cast<int64_t>(page_idx) + static_cast<int64_t>(kSpearKeepWindowPages) <
                   static_cast<int64_t>(meta->last_page_idx);
        }
        if (meta->last_stride < 0) {
            return static_cast<int64_t>(page_idx) >
                   static_cast<int64_t>(meta->last_page_idx) + static_cast<int64_t>(kSpearKeepWindowPages);
        }
        return abs_delta > kSpearKeepWindowPages;
    }

    return abs_delta > kFallbackKeepWindowPages;
}

uint32_t target_free_pages_for_adaptive_eviction(const SuperBlock* sb, uint32_t total_pages) {
    uint32_t target_free_pages = std::max<uint32_t>(
        1,
        static_cast<uint32_t>(static_cast<double>(total_pages) * worker_eviction_target_free_ratio()));

    const BackpressureSnapshot snapshot = read_backpressure_snapshot(sb);
    if (snapshot.gate_state != BackpressureGateState::DISABLED) {
        const uint32_t min_free_pages_for_open =
            (snapshot.low_watermark_pages == 0)
                ? total_pages
                : ((snapshot.low_watermark_pages >= total_pages)
                       ? 1
                       : (total_pages - snapshot.low_watermark_pages + 1));
        target_free_pages = std::max(target_free_pages, min_free_pages_for_open);
    }

    return std::min(target_free_pages, total_pages);
}

uint32_t ensure_page_for_index(SharedMemoryManager& shm,
                               PageAllocator& allocator,
                               FileMeta* meta,
                               uint32_t target_idx,
                               size_t page_size) {
    SuperBlock* sb = static_cast<SuperBlock*>(shm.get_base());
    WorkerAllocatorLockGuard guard(sb->allocator_lock);

    const uint64_t target_offset = static_cast<uint64_t>(target_idx) * page_size;
    uint32_t prev = TachyonConfig::NULL_OFFSET;
    uint32_t current = meta->first_page_offset;

    while (current != TachyonConfig::NULL_OFFSET) {
        Page* page = reinterpret_cast<Page*>(shm.get_ptr(current));
        if (page->file_offset >= target_offset) {
            break;
        }
        prev = current;
        current = page->next_offset;
    }

    if (current != TachyonConfig::NULL_OFFSET) {
        Page* page = reinterpret_cast<Page*>(shm.get_ptr(current));
        if (page->file_offset == target_offset) {
            return current;
        }
    }

    const uint32_t new_page_offset = allocator.allocate_under_lock();
    if (new_page_offset == TachyonConfig::NULL_OFFSET) {
        return TachyonConfig::NULL_OFFSET;
    }

    Page* new_page = reinterpret_cast<Page*>(shm.get_ptr(new_page_offset));
    new_page->next_offset = current;
    new_page->data_len = 0;
    new_page->write_epoch.store(0, std::memory_order_relaxed);
    new_page->local_durable_epoch.store(0, std::memory_order_relaxed);
    new_page->local_durable_dirty_start.store(0, std::memory_order_relaxed);
    new_page->local_durable_dirty_end.store(0, std::memory_order_relaxed);
    tachyon_clear_local_durable_dirty_chunks(new_page, std::memory_order_relaxed);
    new_page->committed_epoch.store(0, std::memory_order_relaxed);
    new_page->pin_count.store(0, std::memory_order_relaxed);
    new_page->file_offset = target_offset;

    if (prev == TachyonConfig::NULL_OFFSET) {
        meta->first_page_offset = new_page_offset;
    } else {
        Page* prev_page = reinterpret_cast<Page*>(shm.get_ptr(prev));
        prev_page->next_offset = new_page_offset;
    }

    if (current == TachyonConfig::NULL_OFFSET ||
        meta->last_page_offset == TachyonConfig::NULL_OFFSET) {
        meta->last_page_offset = new_page_offset;
    }

    return new_page_offset;
}

void maybe_issue_spear_prefetch(SharedMemoryManager& shm,
                                PageAllocator& allocator,
                                BackgroundTaskPool* prefetch_pool,
                                FileMeta* meta,
                                uint32_t meta_offset,
                                uint32_t current_page_idx,
                                size_t page_size) {
    if (!prefetch_pool || !meta) {
        return;
    }

    if (meta->last_page_idx == TachyonConfig::NULL_OFFSET) {
        meta->last_page_idx = current_page_idx;
        meta->last_stride = 0;
        meta->stride_confidence = 0;
        return;
    }

    int64_t stride64 =
        static_cast<int64_t>(current_page_idx) - static_cast<int64_t>(meta->last_page_idx);
    if (stride64 > static_cast<int64_t>(INT32_MAX)) {
        stride64 = INT32_MAX;
    }
    if (stride64 < static_cast<int64_t>(INT32_MIN)) {
        stride64 = INT32_MIN;
    }
    const int32_t current_stride = static_cast<int32_t>(stride64);

    if (current_stride == meta->last_stride) {
        if (meta->stride_confidence < UINT32_MAX) {
            meta->stride_confidence++;
        }
    } else {
        meta->last_stride = current_stride;
        meta->stride_confidence = 0;
    }
    meta->last_page_idx = current_page_idx;

    if (meta->stride_confidence < kSpearMinConfidence || current_stride == 0) {
        return;
    }

    const uint32_t total_pages = allocator.get_total_count();
    const uint32_t free_pages = allocator.get_free_count();
    if (total_pages == 0) {
        return;
    }

    const auto* sb = static_cast<const SuperBlock*>(shm.get_base());
    const uint32_t target_free_pages = target_free_pages_for_adaptive_eviction(sb, total_pages);
    if (free_pages < target_free_pages) {
        return;
    }

    const double free_ratio = static_cast<double>(free_pages) / static_cast<double>(total_pages);
    if (free_ratio <= kSpearMinFreeHeadroomRatio) {
        return;
    }

    uint32_t issued = 0;
    for (uint32_t i = 1; i <= kSpearPrefetchPages; ++i) {
        const int64_t predicted_idx64 =
            static_cast<int64_t>(current_page_idx) +
            static_cast<int64_t>(current_stride) * static_cast<int64_t>(i);
        if (predicted_idx64 < 0 || predicted_idx64 > static_cast<int64_t>(UINT32_MAX)) {
            continue;
        }

        const uint32_t predicted_idx = static_cast<uint32_t>(predicted_idx64);
        const uint64_t predicted_offset = static_cast<uint64_t>(predicted_idx) * page_size;
        if (predicted_offset >= meta->file_size) {
            if (current_stride > 0) {
                break;
            }
            continue;
        }

        const uint32_t predicted_page_offset =
            ensure_page_for_index(shm, allocator, meta, predicted_idx, page_size);
        if (predicted_page_offset == TachyonConfig::NULL_OFFSET) {
            break;
        }

        Page* predicted_page = reinterpret_cast<Page*>(shm.get_ptr(predicted_page_offset));
        predicted_page->file_offset = predicted_offset;

        const PageState state = predicted_page->state.load(std::memory_order_acquire);
        if (state == PageState::READY || state == PageState::FETCHING) {
            continue;
        }

        PageState expected = PageState::ALLOCATED;
        if (!predicted_page->state.compare_exchange_strong(
                expected,
                PageState::FETCHING,
                std::memory_order_acq_rel,
                std::memory_order_acquire)) {
            continue;
        }

        WorkerTask prefetch_task;
        prefetch_task.page_offset = predicted_page_offset;
        prefetch_task.meta_offset = meta_offset;
        prefetch_task.is_speculative = true;
        const WorkerTaskSubmitResult submit_result = prefetch_pool->submit(prefetch_task);
        if (should_trace_lt2_read_miss(meta)) {
            const BackgroundTaskPoolStats prefetch_stats = prefetch_pool->stats();
            std::ostringstream trace_extra;
            trace_extra << " submit_result=" << worker_task_submit_result_to_cstr(submit_result)
                        << " queue_pending=" << prefetch_stats.pending
                        << " queue_inflight=" << prefetch_stats.inflight
                        << " queue_pending_peak=" << prefetch_stats.pending_peak
                        << " queue_inflight_peak=" << prefetch_stats.inflight_peak;
            emit_lt2_read_miss_trace(
                std::cout,
                "prefetch_submit",
                "prefetch_pool",
                meta,
                meta_offset,
                predicted_page,
                predicted_page_offset,
                true,
                trace_extra.str());
        }
        if (submit_result != WorkerTaskSubmitResult::ACCEPTED) {
            PageState rollback_expected = PageState::FETCHING;
            if (predicted_page->state.compare_exchange_strong(
                    rollback_expected,
                    PageState::ALLOCATED,
                    std::memory_order_acq_rel,
                    std::memory_order_acquire)) {
                predicted_page->data_len = 0;
            }
            emit_lt2_read_miss_trace(
                std::cout,
                "prefetch_rollback",
                "prefetch_pool",
                meta,
                meta_offset,
                predicted_page,
                predicted_page_offset,
                true,
                std::string(" reason=submit_") +
                    sanitize_obs_value(worker_task_submit_result_to_cstr(submit_result)));
            continue;
        }
        issued++;
    }

    if (issued > 0) {
        std::cout << "[SPEAR] Pattern detected for " << meta->filename
                  << ": stride=" << current_stride
                  << ", confidence=" << meta->stride_confidence
                  << ", prefetching " << issued << " pages" << std::endl;
    }
}
