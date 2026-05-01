#include "worker/pressure_rescue.hpp"

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cstdlib>
#include <cstring>
#include <iostream>
#include <limits>
#include <memory>
#include <mutex>
#include <string>
#include <unordered_map>
#include <vector>

#include <aws/s3/S3Client.h>

#include "core/allocator.hpp"
#include "core/backpressure.hpp"
#include "core/config.hpp"
#include "core/layout.hpp"
#include "core/shm_manager.hpp"
#include "worker/active_mpu_runtime.hpp"
#include "worker/background_task_pool.hpp"
#include "worker/cache_pressure_policy.hpp"
#include "worker/page_cache_state.hpp"
#include "worker/pressure_authority.hpp"
#include "worker/shared_memory_owner.hpp"
#include "worker/timing_utils.hpp"
#include "worker/upload_pipeline.hpp"
#include "worker/worker_runtime_tuning.hpp"

extern std::atomic<bool> g_running;
extern std::atomic<int> g_worker_forced_exit_code;

namespace {

constexpr int kEmergencyContendedMaintenanceMinIntervalMs = 250;
constexpr int kEmergencyFinalizeForegroundQuietMs = 1000;
constexpr uint32_t kEmergencyFinalizeNoProgressCooldownStreak = 2;
constexpr int kEmergencyFinalizeNoProgressCooldownMs = 1500;

struct ActiveMPUReclaimSnapshot {
    bool has_state = false;
    uint64_t part_size = 0;
    std::vector<bool> committed_parts;
};

struct ActiveMPUPressureSnapshot {
    bool has_state = false;
    bool has_inflight_parts = false;
    uint32_t pending_parts = 0;
};

struct AdaptiveEvictionEmergencyState {
    bool initialized = false;
    uint32_t no_progress_streak = 0;
    uint32_t finalize_storm_streak = 0;
    uint32_t last_free_pages = 0;
    uint64_t last_pending = 0;
    uint64_t last_inflight = 0;
    std::chrono::steady_clock::time_point last_finalize_attempt =
        std::chrono::steady_clock::time_point::min();
    std::chrono::steady_clock::time_point last_contended_maintenance =
        std::chrono::steady_clock::time_point::min();
    std::chrono::steady_clock::time_point last_foreground_busy =
        std::chrono::steady_clock::time_point::min();

    struct FinalizeMetaState {
        uint64_t last_logical_dirty_bytes = std::numeric_limits<uint64_t>::max();
        uint32_t no_progress_streak = 0;
        std::chrono::steady_clock::time_point cooldown_until =
            std::chrono::steady_clock::time_point::min();
    };

    std::unordered_map<uint32_t, FinalizeMetaState> finalize_meta_state;
};

struct EmergencyNoopLocalDurableStageCandidateSnapshot {
    bool detected = false;
    bool has_active_mpu_state = false;
    bool has_inflight_parts = false;
    bool has_materializable_missing_parts_work = false;
    uint32_t pending_parts = 0;
    uint32_t pinned_pages = 0;
    uint32_t non_local_durable_pages = 0;
};

uint32_t count_file_non_local_durable_pages(SharedMemoryManager& shm,
                                            const SuperBlock* sb,
                                            FileMeta* meta) {
    if (!meta || meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
        return 0;
    }

    uint32_t current = meta->first_page_offset;
    size_t hop_count = 0;
    uint32_t count = 0;
    while (current != TachyonConfig::NULL_OFFSET) {
        if (++hop_count > sb->total_pages + 1) {
            std::cerr << "[Worker] CRITICAL: Page chain loop detected during non-local-durable page count."
                      << std::endl;
#ifndef NDEBUG
            std::abort();
#endif
            return count;
        }
        if (!is_valid_page_offset(sb, current)) {
            std::cerr << "[Worker] CRITICAL: Invalid page offset during non-local-durable page count: "
                      << current << std::endl;
#ifndef NDEBUG
            std::abort();
#endif
            return count;
        }

        Page* page = reinterpret_cast<Page*>(shm.get_ptr(current));
        if (page_has_non_local_durable_writes(page)) {
            count++;
        }
        current = page->next_offset;
    }

    return count;
}

bool page_range_overlaps_uploaded_part(uint64_t file_offset,
                                       uint64_t data_len,
                                       uint64_t part_size,
                                       const std::vector<bool>& committed_parts) {
    if (part_size == 0 || data_len == 0 || committed_parts.empty()) {
        return false;
    }
    if (file_offset > (std::numeric_limits<uint64_t>::max() - data_len)) {
        return true;
    }

    const uint64_t range_end = file_offset + data_len - 1;
    const uint64_t first_part_idx = file_offset / part_size;
    const uint64_t last_part_idx = range_end / part_size;
    if (first_part_idx >= committed_parts.size()) {
        return false;
    }

    const uint64_t last_in_bounds =
        std::min<uint64_t>(last_part_idx, static_cast<uint64_t>(committed_parts.size() - 1));
    for (uint64_t idx = first_part_idx; idx <= last_in_bounds; ++idx) {
        if (committed_parts[static_cast<size_t>(idx)]) {
            return true;
        }
    }
    return false;
}

ActiveMPUReclaimSnapshot snapshot_active_mpu_reclaim_state(const std::shared_ptr<MPUState>& state) {
    ActiveMPUReclaimSnapshot snapshot;
    if (!state) {
        return snapshot;
    }

    snapshot.has_state = true;
    std::lock_guard<std::mutex> guard(state->mutex);
    snapshot.part_size = state->part_size;
    snapshot.committed_parts = state->committed_parts;
    return snapshot;
}

bool page_is_runtime_evictable_with_active_mpu(const Page* page,
                                               const ActiveMPUReclaimSnapshot& snapshot) {
    if (!page) {
        return false;
    }
    const bool overlaps_uploaded_part = page_range_overlaps_uploaded_part(
        page->file_offset,
        std::max<uint64_t>(1, page->data_len),
        snapshot.part_size,
        snapshot.committed_parts);
    return tachyon::worker::active_mpu_page_runtime_evictable({
        .active_mpu_present = snapshot.has_state,
        .overlaps_uploaded_part = overlaps_uploaded_part,
    });
}

ActiveMPUPressureSnapshot snapshot_active_mpu_pressure_state(const std::shared_ptr<MPUState>& state) {
    ActiveMPUPressureSnapshot snapshot;
    if (!state) {
        return snapshot;
    }

    snapshot.has_state = true;
    std::lock_guard<std::mutex> guard(state->mutex);
    snapshot.pending_parts = state->pending_parts;
    snapshot.has_inflight_parts = std::any_of(
        state->inflight_parts.begin(),
        state->inflight_parts.end(),
        [](bool inflight) { return inflight; });
    return snapshot;
}

bool active_mpu_needs_pressure_finalize(const ActiveMPUPressureSnapshot& snapshot) {
    return snapshot.has_state &&
           tachyon::worker::active_mpu_can_force_finalize_under_pressure({
               .gate_throttled = true,
               .allow_pending_mpu_work = true,
               .has_pending_mpu_part_work = snapshot.pending_parts > 0 || snapshot.has_inflight_parts,
               .has_inflight_parts = snapshot.has_inflight_parts,
               .pending_parts = snapshot.pending_parts,
               .pinned_pages = 0,
           });
}

void snapshot_adaptive_eviction_state(AdaptiveEvictionEmergencyState& emergency_state,
                                      uint32_t free_pages,
                                      const BackgroundTaskPoolStats& pool_stats) {
    emergency_state.last_free_pages = free_pages;
    emergency_state.last_pending = pool_stats.pending;
    emergency_state.last_inflight = pool_stats.inflight;
}

void reset_adaptive_eviction_episode(AdaptiveEvictionEmergencyState& emergency_state,
                                     uint32_t free_pages,
                                     const BackgroundTaskPoolStats& pool_stats) {
    emergency_state.no_progress_streak = 0;
    emergency_state.finalize_storm_streak = 0;
    emergency_state.last_finalize_attempt = std::chrono::steady_clock::time_point::min();
    emergency_state.last_contended_maintenance = std::chrono::steady_clock::time_point::min();
    emergency_state.last_foreground_busy = std::chrono::steady_clock::time_point::min();
    emergency_state.finalize_meta_state.clear();
    snapshot_adaptive_eviction_state(emergency_state, free_pages, pool_stats);
}

void request_worker_forced_abort(SuperBlock* sb,
                                 int exit_code,
                                 const char* reason,
                                 uint32_t no_progress_streak,
                                 uint32_t finalize_storm_streak,
                                 uint32_t free_pages,
                                 uint32_t target_free_pages,
                                 uint64_t pending_queue,
                                 uint64_t inflight_queue) {
    int expected = 0;
    if (!g_worker_forced_exit_code.compare_exchange_strong(
            expected,
            exit_code,
            std::memory_order_acq_rel,
            std::memory_order_acquire)) {
        return;
    }

    g_bench_q3_emergency_abort_total.fetch_add(1, std::memory_order_acq_rel);
    if (sb) {
        sb->last_error.store(static_cast<uint32_t>(TachyonError::WORKER_CRASHED),
                             std::memory_order_release);
        sb->state.store(SharedMemoryState::CORRUPTED, std::memory_order_release);
    }
    std::cerr << "[SPEAR][Evict] Forced abort to stop sustained emergency reclaim loop"
              << " reason=" << (reason ? reason : "unknown")
              << " exit_code=" << exit_code
              << " no_progress_streak=" << no_progress_streak
              << " finalize_storm_streak=" << finalize_storm_streak
              << " free_pages=" << free_pages
              << " target_free_pages=" << target_free_pages
              << " pending_queue=" << pending_queue
              << " inflight_queue=" << inflight_queue
              << std::endl;
    g_running.store(false, std::memory_order_release);
}

uint32_t evict_low_value_clean_pages(SharedMemoryManager& shm,
                                     SuperBlock* sb,
                                     PageAllocator& allocator,
                                     BackgroundTaskPool* prefetch_pool,
                                     BackgroundTaskPool* remote_mpu_upload_pool,
                                     MPURuntimeContext& mpu_ctx,
                                     uint32_t target_reclaim_pages,
                                     size_t page_size,
                                     bool allow_hot_pages = false) {
    (void)prefetch_pool;
    (void)remote_mpu_upload_pool;
    if (target_reclaim_pages == 0) {
        return 0;
    }

    auto* metas = reinterpret_cast<FileMeta*>(static_cast<char*>(shm.get_base()) + sb->meta_area_offset);
    uint32_t reclaimed = 0;

    WorkerAllocatorLockGuard guard(sb->allocator_lock);
    for (uint32_t i = 0; i < sb->max_files && reclaimed < target_reclaim_pages; ++i) {
        FileMeta* meta = &metas[i];
        if (!meta->is_valid || meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
            continue;
        }

        const uint32_t meta_offset = static_cast<uint32_t>(shm.get_offset(meta));
        const auto active_state = find_active_mpu_state(mpu_ctx, meta_offset);
        const ActiveMPUReclaimSnapshot reclaim_snapshot =
            snapshot_active_mpu_reclaim_state(active_state);

        uint32_t prev = TachyonConfig::NULL_OFFSET;
        uint32_t current = meta->first_page_offset;
        size_t hop_count = 0;
        while (current != TachyonConfig::NULL_OFFSET && reclaimed < target_reclaim_pages) {
            if (++hop_count > sb->total_pages + 1) {
                std::cerr << "[Worker] CRITICAL: Page chain loop detected during adaptive eviction."
                          << std::endl;
#ifndef NDEBUG
                std::abort();
#endif
                break;
            }
            if (!is_valid_page_offset(sb, current)) {
                std::cerr << "[Worker] CRITICAL: Invalid page offset during adaptive eviction: "
                          << current << std::endl;
#ifndef NDEBUG
                std::abort();
#endif
                break;
            }

            Page* page = reinterpret_cast<Page*>(shm.get_ptr(current));
            const uint32_t next = page->next_offset;

            const PageState state = page->state.load(std::memory_order_acquire);
            const uint32_t pin_count = page->pin_count.load(std::memory_order_acquire);
            const uint32_t page_idx = static_cast<uint32_t>(page->file_offset / page_size);

            const bool is_allocated_placeholder =
                (state == PageState::ALLOCATED) &&
                page_is_reclaimable_allocated_placeholder(page);
            const bool can_evict_ready_page =
                (state == PageState::READY) &&
                !page_has_non_local_durable_writes(page) &&
                (pin_count == 0) &&
                (allow_hot_pages || is_low_value_page_for_eviction(meta, page_idx)) &&
                page_is_runtime_evictable_with_active_mpu(page, reclaim_snapshot);
            const bool can_evict = is_allocated_placeholder || can_evict_ready_page;

            if (can_evict) {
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
                current = next;
                continue;
            }

            prev = current;
            current = next;
        }

        if (meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
            meta->last_page_offset = TachyonConfig::NULL_OFFSET;
        }
    }

    return reclaimed;
}

uint32_t evict_pressure_clean_pages_any_value(SharedMemoryManager& shm,
                                              SuperBlock* sb,
                                              PageAllocator& allocator,
                                              BackgroundTaskPool* prefetch_pool,
                                              BackgroundTaskPool* remote_mpu_upload_pool,
                                              MPURuntimeContext& mpu_ctx,
                                              uint32_t target_reclaim_pages,
                                              size_t page_size) {
    return evict_low_value_clean_pages(
        shm,
        sb,
        allocator,
        prefetch_pool,
        remote_mpu_upload_pool,
        mpu_ctx,
        target_reclaim_pages,
        page_size,
        true);
}

std::vector<uint32_t> collect_non_local_durable_pages_for_emergency_local_durable_stage(
    SharedMemoryManager& shm,
    const SuperBlock* sb,
    FileMeta* meta) {
    std::vector<uint32_t> non_local_durable_pages;
    if (!meta || meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
        return non_local_durable_pages;
    }

    SuperBlock* sb_mut = static_cast<SuperBlock*>(shm.get_base());
    WorkerAllocatorLockGuard guard(sb_mut->allocator_lock);

    uint32_t current = meta->first_page_offset;
    size_t hop_count = 0;
    while (current != TachyonConfig::NULL_OFFSET) {
        if (++hop_count > sb->total_pages + 1) {
            std::cerr << "[Worker] CRITICAL: Page chain loop detected while preparing emergency local-durable stage."
                      << std::endl;
#ifndef NDEBUG
            std::abort();
#endif
            non_local_durable_pages.clear();
            return non_local_durable_pages;
        }
        if (!is_valid_page_offset(sb, current)) {
            std::cerr << "[Worker] CRITICAL: Invalid page offset while preparing emergency local-durable stage: "
                      << current << std::endl;
#ifndef NDEBUG
            std::abort();
#endif
            non_local_durable_pages.clear();
            return non_local_durable_pages;
        }

        Page* page = reinterpret_cast<Page*>(shm.get_ptr(current));
        if (page_has_non_local_durable_writes(page)) {
            non_local_durable_pages.push_back(current);
        }
        current = page->next_offset;
    }

    return non_local_durable_pages;
}

void restore_non_local_durable_pages_after_failed_local_durable_stage(
    SharedMemoryManager& shm,
    const SuperBlock* sb,
    FileMeta* meta,
    const std::vector<uint32_t>& non_local_durable_pages) {
    (void)shm;
    (void)sb;
    (void)meta;
    (void)non_local_durable_pages;
}

uint32_t emergency_stage_local_durable_files(Aws::S3::S3Client& s3_client,
                                             SharedMemoryManager& shm,
                                             const SuperBlock* sb,
                                             const std::string& bucket_name,
                                             BackgroundTaskPool* read_miss_pool,
                                             BackgroundTaskPool* prefetch_pool,
                                             BackgroundTaskPool* local_durable_pool,
                                             MPURuntimeContext& mpu_ctx,
                                             bool* out_noop_stage_detected = nullptr,
                                             EmergencyNoopLocalDurableStageCandidateSnapshot* out_noop_stage_candidate = nullptr) {
    (void)s3_client;
    (void)bucket_name;
    if (out_noop_stage_detected) {
        *out_noop_stage_detected = false;
    }
    if (out_noop_stage_candidate) {
        *out_noop_stage_candidate = EmergencyNoopLocalDurableStageCandidateSnapshot{};
    }
    auto* metas = reinterpret_cast<FileMeta*>(static_cast<char*>(shm.get_base()) + sb->meta_area_offset);
    uint32_t staged_files = 0;
    const uint32_t max_files_per_pass = worker_emergency_local_durable_stage_max_files_per_pass();

    for (uint32_t i = 0; i < sb->max_files && staged_files < max_files_per_pass; ++i) {
        FileMeta* meta = &metas[i];
        if (!meta->is_valid || meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
            continue;
        }

        if (!file_has_non_local_durable_pages(shm, sb, meta)) {
            continue;
        }

        const uint32_t meta_offset = static_cast<uint32_t>(shm.get_offset(meta));
        if ((read_miss_pool && read_miss_pool->has_pending_or_inflight(meta_offset)) ||
            (prefetch_pool && prefetch_pool->has_pending_or_inflight(meta_offset)) ||
            (local_durable_pool && local_durable_pool->has_pending_or_inflight(meta_offset))) {
            continue;
        }

        std::vector<uint32_t> staged_non_local_durable_pages =
            collect_non_local_durable_pages_for_emergency_local_durable_stage(shm, sb, meta);
        if (staged_non_local_durable_pages.empty()) {
            continue;
        }

        std::cout << "[SPEAR][Evict] Emergency local-durable stage for dirty file: "
                  << meta->filename << std::endl;
        bool scheduled_local_durable_work = false;
        const bool success = schedule_file_local_durable_work(
            shm,
            sb,
            meta,
            local_durable_pool,
            "EMERGENCY_LOCAL_DURABLE_STAGE",
            &scheduled_local_durable_work,
            false);
        if (!success) {
            std::cerr << "[SPEAR][Evict] Emergency local-durable stage failed for " << meta->filename << std::endl;
            restore_non_local_durable_pages_after_failed_local_durable_stage(
                shm,
                sb,
                meta,
                staged_non_local_durable_pages);
            continue;
        }
        if (!scheduled_local_durable_work) {
            if (out_noop_stage_detected) {
                *out_noop_stage_detected = true;
            }
            if (out_noop_stage_candidate && !out_noop_stage_candidate->detected) {
                const std::shared_ptr<MPUState> active_state = find_active_mpu_state(mpu_ctx, meta_offset);
                const ActiveMPUPressureSnapshot pressure_snapshot =
                    snapshot_active_mpu_pressure_state(active_state);
                out_noop_stage_candidate->detected = true;
                out_noop_stage_candidate->has_active_mpu_state = pressure_snapshot.has_state;
                out_noop_stage_candidate->has_inflight_parts = pressure_snapshot.has_inflight_parts;
                out_noop_stage_candidate->has_materializable_missing_parts_work =
                    active_mpu_has_materializable_missing_finalize_parts_work(meta, active_state);
                out_noop_stage_candidate->pending_parts = pressure_snapshot.pending_parts;
                out_noop_stage_candidate->pinned_pages = count_file_pinned_pages(shm, sb, meta);
                out_noop_stage_candidate->non_local_durable_pages =
                    count_file_non_local_durable_pages(shm, sb, meta);
            }
            std::cout << "[SPEAR][Evict] Emergency local-durable stage skipped: no local-durable work was schedulable"
                      << " file=" << meta->filename
                      << std::endl;
            restore_non_local_durable_pages_after_failed_local_durable_stage(
                shm,
                sb,
                meta,
                staged_non_local_durable_pages);
            continue;
        }

        const uint64_t emergency_local_durable_stage_total =
            g_bench_q3_emergency_local_durable_stage_total.fetch_add(1, std::memory_order_acq_rel) + 1;
        staged_files++;
        std::cout << "[SPEAR][Evict] Emergency local-durable stage completed"
                  << " file=" << meta->filename
                  << " emergency_local_durable_stage_total=" << emergency_local_durable_stage_total
                  << std::endl;
    }

    return staged_files;
}

uint32_t emergency_finalize_active_mpu_files(Aws::S3::S3Client& s3_client,
                                             SharedMemoryManager& shm,
                                             SuperBlock* sb,
                                             PageAllocator& allocator,
                                             const std::string& bucket_name,
                                             BackgroundTaskPool* read_miss_pool,
                                             BackgroundTaskPool* prefetch_pool,
                                             BackgroundTaskPool* remote_mpu_upload_pool,
                                             MPURuntimeContext& mpu_ctx,
                                             uint32_t target_free_pages,
                                             AdaptiveEvictionEmergencyState* emergency_state,
                                             bool allow_dispatch_contended_finalize,
                                             bool allow_pending_mpu_work,
                                             WorkerFinalizeUploadFn finalize_upload_fn) {
    if (!sb || !remote_mpu_upload_pool || !finalize_upload_fn || target_free_pages == 0) {
        return 0;
    }

    const auto min_interval = worker_emergency_finalize_min_interval();
    const auto now = std::chrono::steady_clock::now();
    if (emergency_state &&
        emergency_state->last_finalize_attempt != std::chrono::steady_clock::time_point::min() &&
        min_interval.count() > 0 &&
        (now - emergency_state->last_finalize_attempt) < min_interval) {
        return 0;
    }

    auto* metas = reinterpret_cast<FileMeta*>(static_cast<char*>(shm.get_base()) + sb->meta_area_offset);
    const size_t page_size = TachyonConfig::Get().page_size;
    const auto no_progress_cooldown = std::chrono::milliseconds(kEmergencyFinalizeNoProgressCooldownMs);
    uint32_t finalized_files = 0;
    bool finalize_attempted = false;

    for (uint32_t i = 0; i < sb->max_files && allocator.get_free_count() < target_free_pages; ++i) {
        if (!allow_dispatch_contended_finalize && !sb->ring_buffer.is_empty()) {
            break;
        }

        FileMeta* meta = &metas[i];
        if (!meta->is_valid || meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
            continue;
        }

        const uint32_t meta_offset = static_cast<uint32_t>(shm.get_offset(meta));
        const auto active_state = find_active_mpu_state(mpu_ctx, meta_offset);
        const ActiveMPUPressureSnapshot pressure_snapshot =
            snapshot_active_mpu_pressure_state(active_state);
        const bool meta_has_dirty_pages = file_has_remote_commit_tail_pages(shm, sb, meta);
        const bool meta_has_missing_finalize_parts_work =
            active_mpu_has_materializable_missing_finalize_parts_work(meta, active_state);
        const bool needs_pressure_finalize = active_mpu_needs_pressure_finalize(pressure_snapshot);
        const bool needs_finalize_rescue_work =
            allow_pending_mpu_work && (meta_has_dirty_pages || meta_has_missing_finalize_parts_work);
        if (!needs_pressure_finalize && !needs_finalize_rescue_work) {
            continue;
        }

        if ((read_miss_pool && read_miss_pool->has_pending_or_inflight(meta_offset)) ||
            (prefetch_pool && prefetch_pool->has_pending_or_inflight(meta_offset)) ||
            ((!allow_pending_mpu_work) &&
             remote_mpu_upload_pool &&
             remote_mpu_upload_pool->has_pending_or_inflight(meta_offset))) {
            continue;
        }

        const bool meta_has_pending_mpu_work =
            remote_mpu_upload_pool &&
            remote_mpu_upload_pool->has_pending_or_inflight(meta_offset);
        const uint32_t pinned_pages = count_file_pinned_pages(shm, sb, meta);
        const bool allow_pinned_pressure_finalize = tachyon::worker::active_mpu_can_force_finalize_under_pressure({
            .gate_throttled = true,
            .allow_pending_mpu_work = allow_pending_mpu_work,
            .has_pending_mpu_part_work = meta_has_pending_mpu_work,
            .has_dirty_tail_or_missing_parts_work =
                meta_has_dirty_pages || meta_has_missing_finalize_parts_work,
            .has_inflight_parts = pressure_snapshot.has_inflight_parts,
            .pending_parts = pressure_snapshot.pending_parts,
            .pinned_pages = pinned_pages,
        });
        std::cout << "[SPEAR][Evict] pressure-finalize decision for file="
                  << (meta ? meta->filename : std::string("<unknown>"))
                  << " meta_offset=" << meta_offset
                  << " bucket=" << bucket_name
                  << " gate_throttled=1"
                  << " has_inflight_parts=" << (pressure_snapshot.has_inflight_parts ? 1 : 0)
                  << " pending_parts=" << pressure_snapshot.pending_parts
                  << " pinned_pages=" << pinned_pages
                  << " result=" << (allow_pinned_pressure_finalize ? 1 : 0)
                  << std::endl;
        if (pinned_pages != 0 && !allow_pinned_pressure_finalize) {
            continue;
        }

        AdaptiveEvictionEmergencyState::FinalizeMetaState* per_meta_state = nullptr;
        const auto candidate_now = std::chrono::steady_clock::now();
        const uint64_t logical_dirty_before =
            compute_file_remote_debt_bytes(shm, sb, meta, page_size);
        if (emergency_state) {
            per_meta_state = &emergency_state->finalize_meta_state[meta_offset];
            const bool dirty_not_advanced_since_last =
                (per_meta_state->last_logical_dirty_bytes != std::numeric_limits<uint64_t>::max()) &&
                (logical_dirty_before <= per_meta_state->last_logical_dirty_bytes);
            if (per_meta_state->cooldown_until != std::chrono::steady_clock::time_point::min() &&
                candidate_now < per_meta_state->cooldown_until &&
                dirty_not_advanced_since_last) {
                const auto remaining_ms = std::chrono::duration_cast<std::chrono::milliseconds>(
                    per_meta_state->cooldown_until - candidate_now);
                std::cout << "[SPEAR][Evict] Emergency finalize cooldown skip"
                          << " file=" << meta->filename
                          << " logical_dirty_before=" << logical_dirty_before
                          << " logical_dirty_last=" << per_meta_state->last_logical_dirty_bytes
                          << " no_progress_streak=" << per_meta_state->no_progress_streak
                          << " cooldown_remaining_ms=" << remaining_ms.count()
                          << std::endl;
                continue;
            }
        }

        std::cout << "[SPEAR][Evict] Emergency finalize for active MPU file: "
                  << meta->filename
                  << " pending_parts=" << pressure_snapshot.pending_parts
                  << " inflight_parts=" << (pressure_snapshot.has_inflight_parts ? 1 : 0)
                  << " pinned_pages=" << pinned_pages
                  << " meta_has_pending_mpu=" << (meta_has_pending_mpu_work ? 1 : 0)
                  << " allow_dispatch_contended=" << (allow_dispatch_contended_finalize ? 1 : 0)
                  << " allow_pending_mpu=" << (allow_pending_mpu_work ? 1 : 0)
                  << std::endl;
        if (emergency_state && !finalize_attempted) {
            emergency_state->last_finalize_attempt = candidate_now;
        }
        finalize_attempted = true;
        const uint64_t emergency_finalize_total =
            g_bench_q3_emergency_finalize_total.fetch_add(1, std::memory_order_acq_rel) + 1;

        FinalizeFailureInfo finalize_failure_info;
        const bool success = finalize_upload_fn(
            s3_client,
            shm,
            sb,
            bucket_name,
            meta,
            remote_mpu_upload_pool,
            mpu_ctx,
            "EMERGENCY_FINALIZE",
            &finalize_failure_info,
            nullptr);
        if (!success) {
            std::cerr << "[SPEAR][Evict] Emergency finalize failed for "
                      << meta->filename
                      << " failure_class="
                      << finalize_failure_class_to_cstr(finalize_failure_info.failure_class)
                      << " retryable=" << (finalize_failure_info.retryable ? 1 : 0)
                      << " part_number=" << finalize_failure_info.part_number
                      << " part_offset=" << finalize_failure_info.part_offset
                      << " part_size=" << finalize_failure_info.part_size
                      << std::endl;
            if (per_meta_state) {
                if (finalize_failure_info.retryable) {
                    per_meta_state->no_progress_streak = 0;
                    per_meta_state->cooldown_until = std::chrono::steady_clock::time_point::min();
                    per_meta_state->last_logical_dirty_bytes = logical_dirty_before;
                    std::cout << "[SPEAR][Evict] Emergency finalize retryable failure"
                              << " file=" << meta->filename
                              << " failure_class="
                              << finalize_failure_class_to_cstr(finalize_failure_info.failure_class)
                              << " logical_dirty_before=" << logical_dirty_before
                              << " no_progress_streak=" << per_meta_state->no_progress_streak
                              << " cooldown_until_set=0"
                              << std::endl;
                    continue;
                }
                const bool dirty_advanced_since_last =
                    (per_meta_state->last_logical_dirty_bytes == std::numeric_limits<uint64_t>::max()) ||
                    (logical_dirty_before > per_meta_state->last_logical_dirty_bytes);
                per_meta_state->no_progress_streak = dirty_advanced_since_last
                                                         ? 0
                                                         : (per_meta_state->no_progress_streak + 1);
                per_meta_state->last_logical_dirty_bytes = logical_dirty_before;
                if (per_meta_state->no_progress_streak >=
                    kEmergencyFinalizeNoProgressCooldownStreak) {
                    per_meta_state->cooldown_until = candidate_now + no_progress_cooldown;
                }
                std::cout << "[SPEAR][Evict] Emergency finalize no-progress tracking"
                          << " file=" << meta->filename
                          << " failure_class="
                          << finalize_failure_class_to_cstr(finalize_failure_info.failure_class)
                          << " logical_dirty_before=" << logical_dirty_before
                          << " logical_dirty_after=NA"
                          << " no_progress_streak=" << per_meta_state->no_progress_streak
                          << " cooldown_until_set="
                          << ((per_meta_state->cooldown_until !=
                               std::chrono::steady_clock::time_point::min())
                                  ? 1
                                  : 0)
                          << std::endl;
            }
            continue;
        }

        const uint64_t logical_dirty_after =
            compute_file_remote_debt_bytes(shm, sb, meta, page_size);
        if (per_meta_state) {
            const bool dirty_advanced_since_last =
                (per_meta_state->last_logical_dirty_bytes == std::numeric_limits<uint64_t>::max()) ||
                (logical_dirty_before > per_meta_state->last_logical_dirty_bytes);
            const bool attempt_reduced_dirty = logical_dirty_after < logical_dirty_before;
            if (dirty_advanced_since_last || attempt_reduced_dirty) {
                per_meta_state->no_progress_streak = 0;
                per_meta_state->cooldown_until = std::chrono::steady_clock::time_point::min();
            } else {
                per_meta_state->no_progress_streak++;
                if (per_meta_state->no_progress_streak >=
                    kEmergencyFinalizeNoProgressCooldownStreak) {
                    per_meta_state->cooldown_until = candidate_now + no_progress_cooldown;
                }
            }
            per_meta_state->last_logical_dirty_bytes = logical_dirty_after;
            std::cout << "[SPEAR][Evict] Emergency finalize dirty progress"
                      << " file=" << meta->filename
                      << " logical_dirty_before=" << logical_dirty_before
                      << " logical_dirty_after=" << logical_dirty_after
                      << " no_progress_streak=" << per_meta_state->no_progress_streak
                      << " cooldown_until_set="
                      << ((per_meta_state->cooldown_until !=
                           std::chrono::steady_clock::time_point::min())
                              ? 1
                              : 0)
                      << std::endl;
        }

        finalized_files++;
        std::cout << "[SPEAR][Evict] Emergency finalize completed"
                  << " file=" << meta->filename
                  << " emergency_finalize_total=" << emergency_finalize_total
                  << std::endl;

        const uint32_t free_after_finalize = allocator.get_free_count();
        uint32_t reclaim_after_finalize =
            (free_after_finalize < target_free_pages) ? (target_free_pages - free_after_finalize) : 0;
        if (reclaim_after_finalize > 0) {
            reclaim_after_finalize =
                std::min<uint32_t>(reclaim_after_finalize, worker_eviction_batch_pages());
            const uint32_t reclaimed_after_finalize = evict_low_value_clean_pages(
                shm,
                sb,
                allocator,
                prefetch_pool,
                remote_mpu_upload_pool,
                mpu_ctx,
                reclaim_after_finalize,
                TachyonConfig::Get().page_size,
                true);
            if (reclaimed_after_finalize > 0) {
                std::cout << "[SPEAR][Evict] Reclaimed " << reclaimed_after_finalize
                          << " pages after emergency finalize. Free pool: "
                          << allocator.get_free_count()
                          << "/" << allocator.get_total_count() << std::endl;
            }
        }

        maybe_notify_backpressure_gate_open(sb, &mpu_ctx, "adaptive_emergency_finalize");
        break;
    }

    return finalized_files;
}

uint32_t reclaim_low_value_uploaded_clean_pages_under_pressure(
    SharedMemoryManager& shm,
    const SuperBlock* sb,
    MPURuntimeContext& mpu_ctx,
    uint32_t target_reclaim_pages) {
    if (!sb || target_reclaim_pages == 0) {
        return 0;
    }

    auto* metas = reinterpret_cast<FileMeta*>(static_cast<char*>(shm.get_base()) + sb->meta_area_offset);
    PageAllocator allocator(shm.get_base());
    uint32_t reclaimed_pages = 0;
    const uint64_t page_size = static_cast<uint64_t>(TachyonConfig::Get().page_size);
    SuperBlock* sb_mut = static_cast<SuperBlock*>(shm.get_base());
    WorkerAllocatorLockGuard guard(sb_mut->allocator_lock);

    for (uint32_t i = 0; i < sb->max_files && reclaimed_pages < target_reclaim_pages; ++i) {
        FileMeta* meta = &metas[i];
        if (!meta->is_valid || meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
            continue;
        }

        const uint32_t meta_offset = static_cast<uint32_t>(shm.get_offset(meta));
        const auto active_state = find_active_mpu_state(mpu_ctx, meta_offset);
        const ActiveMPUReclaimSnapshot reclaim_snapshot =
            snapshot_active_mpu_reclaim_state(active_state);

        uint32_t prev = TachyonConfig::NULL_OFFSET;
        uint32_t current = meta->first_page_offset;
        size_t hop_count = 0;
        uint32_t reclaimed_for_meta = 0;
        while (current != TachyonConfig::NULL_OFFSET && reclaimed_pages < target_reclaim_pages) {
            if (++hop_count > sb->total_pages + 1) {
                std::cerr << "[Worker] CRITICAL: Page chain loop detected during pressure uploaded-clean reclaim."
                          << std::endl;
#ifndef NDEBUG
                std::abort();
#endif
                break;
            }
            if (!is_valid_page_offset(sb, current)) {
                std::cerr << "[Worker] CRITICAL: Invalid page offset during pressure uploaded-clean reclaim: "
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
            const bool is_allocated_placeholder =
                (page_state == PageState::ALLOCATED) &&
                page_is_reclaimable_allocated_placeholder(page);
            const bool can_reclaim_ready_page =
                (page_state == PageState::READY) &&
                !page_has_non_local_durable_writes(page) &&
                (pin_count == 0) &&
                is_low_value_page_for_eviction(meta, page_idx) &&
                page_is_runtime_evictable_with_active_mpu(page, reclaim_snapshot);
            const bool can_reclaim = is_allocated_placeholder || can_reclaim_ready_page;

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
            reclaimed_pages++;
            reclaimed_for_meta++;
            current = next;
        }

        if (meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
            meta->last_page_offset = TachyonConfig::NULL_OFFSET;
        }

        if (reclaimed_for_meta > 0) {
            std::cout << "[SPEAR][Evict] Pressure reclaimed uploaded-clean pages"
                      << " file=" << meta->filename
                      << " meta_offset=" << meta_offset
                      << " active_mpu_present=" << (reclaim_snapshot.has_state ? 1 : 0)
                      << " reclaimed_pages=" << reclaimed_for_meta
                      << " remaining_budget=" << (target_reclaim_pages - reclaimed_pages)
                      << std::endl;
        }
    }

    return reclaimed_pages;
}

}  // namespace

void maybe_run_adaptive_eviction(Aws::S3::S3Client& s3_client,
                                 SharedMemoryManager& shm,
                                 SuperBlock* sb,
                                 PageAllocator& allocator,
                                 const std::string& bucket_name,
                                 BackgroundTaskPool* read_miss_pool,
                                 BackgroundTaskPool* prefetch_pool,
                                 BackgroundTaskPool* local_durable_pool,
                                 BackgroundTaskPool* remote_mpu_upload_pool,
                                 MPURuntimeContext& mpu_ctx,
                                 WorkerFinalizeUploadFn finalize_upload_fn) {
    static AdaptiveEvictionEmergencyState emergency_state;
    const uint32_t total_pages = allocator.get_total_count();
    if (total_pages == 0 || !finalize_upload_fn) {
        return;
    }

    const uint32_t free_pages = allocator.get_free_count();
    const BackgroundTaskPoolStats pool_stats =
        remote_mpu_upload_pool ? remote_mpu_upload_pool->stats() : BackgroundTaskPoolStats{};
    const BackpressureSnapshot backpressure_snapshot = read_backpressure_snapshot(sb);
    const bool gate_throttled =
        backpressure_snapshot.gate_state == BackpressureGateState::THROTTLED;
    if (gate_throttled) {
        maybe_begin_pressure_authority_throttled_episode(sb, "adaptive_tick");
    }
    const uint32_t target_free_pages = target_free_pages_for_adaptive_eviction(sb, total_pages);
    const bool within_pressure_window = free_pages < target_free_pages;
    ScopedTimingMaxRecorder eviction_pressure_timer(
        &g_bench_q3_dispatcher_eviction_pressure_ms_max,
        within_pressure_window || gate_throttled);
    const bool demand_read_miss_active =
        (read_miss_pool && read_miss_pool->has_pending_or_inflight());
    const bool pending_dispatch_events = sb && !sb->ring_buffer.is_empty();
    const bool dispatch_contended = demand_read_miss_active || pending_dispatch_events;
    const auto eviction_now = std::chrono::steady_clock::now();
    const bool foreground_quiet =
        emergency_state.last_foreground_busy == std::chrono::steady_clock::time_point::min() ||
        (eviction_now - emergency_state.last_foreground_busy) >=
            std::chrono::milliseconds(kEmergencyFinalizeForegroundQuietMs);
    if (dispatch_contended) {
        emergency_state.last_foreground_busy = eviction_now;
    }
    const bool prethrottle_finalize_only = false;
    if (!emergency_state.initialized) {
        emergency_state.initialized = true;
        snapshot_adaptive_eviction_state(emergency_state, free_pages, pool_stats);
    }

    if (gate_throttled &&
        maybe_reopen_backpressure_gate_if_pressure_resolved(
            sb,
            &mpu_ctx,
            "adaptive_pressure_resolved")) {
        reset_adaptive_eviction_episode(emergency_state, free_pages, pool_stats);
        return;
    }

    const double free_ratio = static_cast<double>(free_pages) / static_cast<double>(total_pages);
    if (!within_pressure_window &&
        free_ratio > worker_eviction_trigger_free_ratio() &&
        !gate_throttled) {
        reset_adaptive_eviction_episode(emergency_state, free_pages, pool_stats);
        return;
    }

    uint32_t need_reclaim = (free_pages < target_free_pages) ? (target_free_pages - free_pages) : 0;
    if (need_reclaim == 0) {
        reset_adaptive_eviction_episode(emergency_state, free_pages, pool_stats);
        return;
    }
    need_reclaim = std::min<uint32_t>(need_reclaim, worker_eviction_batch_pages());

    uint32_t reclaimed_clean = 0;
    const bool allow_runtime_clean_reclaim =
        !gate_throttled &&
        (free_ratio <= worker_eviction_trigger_free_ratio());
    if (allow_runtime_clean_reclaim) {
            reclaimed_clean = evict_low_value_clean_pages(
                shm,
                sb,
                allocator,
                prefetch_pool,
                remote_mpu_upload_pool,
                mpu_ctx,
                need_reclaim,
                TachyonConfig::Get().page_size);

        if (reclaimed_clean > 0) {
            std::cout << "[SPEAR][Evict] Reclaimed " << reclaimed_clean
                      << " clean pages. Free pool: " << allocator.get_free_count()
                      << "/" << total_pages << std::endl;
            maybe_notify_backpressure_gate_open(sb, &mpu_ctx, "adaptive_clean");
        }
    } else if (gate_throttled) {
        std::cout << "[SPEAR][Evict] Throttled gate; deferring clean reclaim in favor of finalize"
                  << " free_pages=" << free_pages
                  << " target_free_pages=" << target_free_pages
                  << std::endl;
    } else if (within_pressure_window && !foreground_quiet) {
        std::cout << "[SPEAR][Evict] Pre-throttle pressure window; foreground recently busy so prefer local-durable stage over finalize"
                  << " free_pages=" << free_pages
                  << " target_free_pages=" << target_free_pages
                  << std::endl;
    } else if (within_pressure_window) {
        std::cout << "[SPEAR][Evict] Pre-throttle pressure window; favoring local-durable stage/finalize over clean reclaim"
                  << " free_pages=" << free_pages
                  << " target_free_pages=" << target_free_pages
                  << std::endl;
    }

    uint32_t reclaimed_uploaded_clean = 0;
    if (allocator.get_free_count() < target_free_pages && within_pressure_window) {
        const uint32_t free_now = allocator.get_free_count();
        const uint32_t uploaded_clean_need_reclaim =
            std::min<uint32_t>(target_free_pages - free_now, worker_eviction_batch_pages());
        reclaimed_uploaded_clean = reclaim_low_value_uploaded_clean_pages_under_pressure(
            shm,
            sb,
            mpu_ctx,
            uploaded_clean_need_reclaim);
        if (reclaimed_uploaded_clean > 0) {
            std::cout << "[SPEAR][Evict] Pressure reclaimed " << reclaimed_uploaded_clean
                      << " uploaded clean pages. Free pool: " << allocator.get_free_count()
                      << "/" << total_pages << std::endl;
            maybe_notify_backpressure_gate_open(sb, &mpu_ctx, "adaptive_uploaded_clean");
        }
    }

    if (allocator.get_free_count() < target_free_pages && gate_throttled) {
        const uint32_t free_now = allocator.get_free_count();
        const uint32_t pressure_clean_need_reclaim =
            std::min<uint32_t>(target_free_pages - free_now, worker_eviction_batch_pages());
        const uint32_t reclaimed_pressure_clean = evict_pressure_clean_pages_any_value(
            shm,
            sb,
            allocator,
            prefetch_pool,
            remote_mpu_upload_pool,
            mpu_ctx,
            pressure_clean_need_reclaim,
            TachyonConfig::Get().page_size);
        if (reclaimed_pressure_clean > 0) {
            reclaimed_clean += reclaimed_pressure_clean;
            std::cout << "[SPEAR][Evict] Throttled pressure reclaimed "
                      << reclaimed_pressure_clean
                      << " clean pages (hot-page reclaim enabled). Free pool: "
                      << allocator.get_free_count() << "/" << total_pages << std::endl;
            maybe_notify_backpressure_gate_open(sb, &mpu_ctx, "adaptive_pressure_clean_any");
        }
    }

    if (allocator.get_free_count() >= target_free_pages) {
        reset_adaptive_eviction_episode(
            emergency_state,
            allocator.get_free_count(),
            pool_stats);
        return;
    }

    const bool foreground_dispatch_quiet = !dispatch_contended;
    const bool allow_pressure_finalize_scan =
        gate_throttled && (foreground_quiet || foreground_dispatch_quiet);
    if (dispatch_contended) {
        if (allow_pressure_finalize_scan) {
            std::cout << "[SPEAR][Evict] Pressure window allowing bounded finalize scan under contention"
                      << " free_pages=" << allocator.get_free_count()
                      << " target_free_pages=" << target_free_pages
                      << " demand_read_miss_active=" << (demand_read_miss_active ? 1 : 0)
                      << " pending_dispatch_events=" << (pending_dispatch_events ? 1 : 0)
                      << std::endl;
        } else {
            const uint32_t free_now = allocator.get_free_count();
            const uint32_t critical_free_floor = target_free_pages;
            const bool critical_pressure = free_now <= critical_free_floor;
            if (!critical_pressure) {
                reset_adaptive_eviction_episode(emergency_state, free_now, pool_stats);
                return;
            }

            const auto now_contended = std::chrono::steady_clock::now();
            const auto contended_interval =
                std::chrono::milliseconds(kEmergencyContendedMaintenanceMinIntervalMs);
            if (emergency_state.last_contended_maintenance != std::chrono::steady_clock::time_point::min() &&
                contended_interval.count() > 0 &&
                (now_contended - emergency_state.last_contended_maintenance) < contended_interval) {
                snapshot_adaptive_eviction_state(emergency_state, free_now, pool_stats);
                return;
            }
            emergency_state.last_contended_maintenance = now_contended;

            std::cout << "[SPEAR][Evict] Critical pressure under contention, allowing bounded emergency maintenance"
                      << " free_pages=" << free_now
                      << " critical_floor=" << critical_free_floor
                      << " target_free_pages=" << target_free_pages
                      << " demand_read_miss_active=" << (demand_read_miss_active ? 1 : 0)
                      << " pending_dispatch_events=" << (pending_dispatch_events ? 1 : 0)
                      << std::endl;
        }
    }

    bool noop_stage_detected = false;
    EmergencyNoopLocalDurableStageCandidateSnapshot noop_stage_candidate;
    uint32_t staged_files = 0;
    if (!prethrottle_finalize_only) {
        staged_files = emergency_stage_local_durable_files(
            s3_client,
            shm,
            sb,
            bucket_name,
            read_miss_pool,
            prefetch_pool,
            local_durable_pool,
            mpu_ctx,
            &noop_stage_detected,
            &noop_stage_candidate);
    } else {
        std::cout << "[SPEAR][Evict] Pre-throttle pressure window; skipping emergency local-durable stage and waiting for a cheaper finalize candidate"
                  << " free_pages=" << allocator.get_free_count()
                  << " target_free_pages=" << target_free_pages
                  << " foreground_quiet=" << (foreground_quiet ? 1 : 0)
                  << std::endl;
    }

    uint32_t finalized_files = 0;
    if (allocator.get_free_count() < target_free_pages) {
        finalized_files = emergency_finalize_active_mpu_files(
            s3_client,
            shm,
            sb,
            allocator,
            bucket_name,
            read_miss_pool,
            prefetch_pool,
            remote_mpu_upload_pool,
            mpu_ctx,
            target_free_pages,
            &emergency_state,
            allow_pressure_finalize_scan,
            allow_pressure_finalize_scan,
            finalize_upload_fn);
        if (allocator.get_free_count() >= target_free_pages) {
            reset_adaptive_eviction_episode(
                emergency_state,
                allocator.get_free_count(),
                pool_stats);
            return;
        }
    }

    if (staged_files == 0 && finalized_files == 0) {
        if (noop_stage_detected) {
            PressureAuthoritySnapshot authority_snapshot = read_pressure_authority_snapshot(sb);
            const bool terminal_explicit_fail_already_published =
                authority_snapshot.phase == PressureAuthorityPhase::TERMINAL &&
                authority_snapshot.terminal_outcome == PressureAuthorityTerminalOutcome::EXPLICIT_FAIL;
            if (!terminal_explicit_fail_already_published) {
                if (authority_snapshot.phase != PressureAuthorityPhase::THROTTLED) {
                    maybe_begin_pressure_authority_throttled_episode(sb, "adaptive_noop_local_durable_stage");
                    authority_snapshot = read_pressure_authority_snapshot(sb);
                }

                if (authority_snapshot.phase == PressureAuthorityPhase::THROTTLED) {
                    const uint32_t candidate_pending_parts = noop_stage_candidate.pending_parts;
                    const bool candidate_has_tail_or_missing_work =
                        noop_stage_candidate.non_local_durable_pages > 0 ||
                        noop_stage_candidate.has_materializable_missing_parts_work;
                    const bool candidate_has_pending_work =
                        (candidate_pending_parts > 0) || noop_stage_candidate.has_inflight_parts;
                    const uint64_t rescue_now_ns = pressure_authority_now_ns();
                    const tachyon::worker::PressureRescuePolicyDecision rescue_decision =
                        tachyon::worker::active_mpu_choose_pressure_rescue_outcome({
                            .gate_throttled = true,
                            .free_pages = allocator.get_free_count(),
                            .target_free_pages = target_free_pages,
                            .reclaimed_clean_pages = reclaimed_clean,
                            .reclaimed_uploaded_clean_pages = reclaimed_uploaded_clean,
                            .finalized_files = 0,
                            .now_ns = rescue_now_ns,
                            .lease_deadline_ns = authority_snapshot.lease_deadline_ns,
                            .finalize_inputs = tachyon::worker::ActiveMpuPressureInputs{
                                .gate_throttled = true,
                                .allow_pending_mpu_work = true,
                                .has_pending_mpu_part_work = candidate_has_pending_work,
                                .has_dirty_tail_or_missing_parts_work = candidate_has_tail_or_missing_work,
                                .has_inflight_parts = noop_stage_candidate.has_inflight_parts,
                                .pending_parts = candidate_pending_parts,
                                .pinned_pages = noop_stage_candidate.pinned_pages,
                                .reclaimability = tachyon::worker::ActiveMpuPressureReclaimability{
                                    .has_reclaimability_metadata = true,
                                    .reader_visible_extents = 0,
                                    .active_mpu_non_visible_extents = candidate_pending_parts,
                                    .reclaimable_uploaded_clean_pages = 0,
                                    .reclaim_blocked_pages =
                                        clamp_u64_to_u32(pool_stats.pending + pool_stats.inflight),
                                },
                            },
                        });

                    std::cout << "[SPEAR][Evict] No-op local-durable-stage rescue decision"
                              << " free_pages=" << allocator.get_free_count()
                              << " target_free_pages=" << target_free_pages
                              << " candidate_non_local_durable_pages="
                              << noop_stage_candidate.non_local_durable_pages
                              << " candidate_pinned_pages=" << noop_stage_candidate.pinned_pages
                              << " candidate_pending_parts=" << candidate_pending_parts
                              << " candidate_inflight_parts="
                              << (noop_stage_candidate.has_inflight_parts ? 1 : 0)
                              << " candidate_missing_parts_work="
                              << (noop_stage_candidate.has_materializable_missing_parts_work ? 1 : 0)
                              << " rescue_outcome="
                              << tachyon::worker::pressure_rescue_outcome_to_cstr(
                                     rescue_decision.outcome)
                              << std::endl;

                    if (rescue_decision.outcome ==
                        tachyon::worker::PressureRescueOutcome::RECLAIM) {
                        const uint32_t free_now = allocator.get_free_count();
                        if (free_now < target_free_pages) {
                            const uint32_t rescue_reclaim_need = std::min<uint32_t>(
                                target_free_pages - free_now,
                                worker_eviction_batch_pages());
                            const uint32_t rescue_reclaimed_uploaded_clean =
                                reclaim_low_value_uploaded_clean_pages_under_pressure(
                                    shm,
                                    sb,
                                    mpu_ctx,
                                    rescue_reclaim_need);
                            if (rescue_reclaimed_uploaded_clean > 0) {
                                reclaimed_uploaded_clean += rescue_reclaimed_uploaded_clean;
                                std::cout << "[SPEAR][Evict] No-op rescue reclaimed "
                                          << rescue_reclaimed_uploaded_clean
                                          << " uploaded-clean pages."
                                          << " free_pages=" << allocator.get_free_count()
                                          << std::endl;
                                maybe_notify_backpressure_gate_open(
                                    sb,
                                    &mpu_ctx,
                                    "adaptive_noop_reclaim");
                                snapshot_adaptive_eviction_state(
                                    emergency_state,
                                    allocator.get_free_count(),
                                    remote_mpu_upload_pool
                                        ? remote_mpu_upload_pool->stats()
                                        : BackgroundTaskPoolStats{});
                                return;
                            }
                        }
                    } else if (rescue_decision.outcome ==
                               tachyon::worker::PressureRescueOutcome::FINALIZE) {
                        const uint32_t rescue_finalized_files = emergency_finalize_active_mpu_files(
                            s3_client,
                            shm,
                            sb,
                            allocator,
                            bucket_name,
                            read_miss_pool,
                            prefetch_pool,
                            remote_mpu_upload_pool,
                            mpu_ctx,
                            target_free_pages,
                            &emergency_state,
                            true,
                            true,
                            finalize_upload_fn);
                        if (rescue_finalized_files > 0) {
                            std::cout << "[SPEAR][Evict] No-op rescue finalized active MPU files="
                                      << rescue_finalized_files
                                      << " free_pages=" << allocator.get_free_count()
                                      << std::endl;
                            maybe_notify_backpressure_gate_open(
                                sb,
                                &mpu_ctx,
                                "adaptive_noop_finalize");
                            snapshot_adaptive_eviction_state(
                                emergency_state,
                                allocator.get_free_count(),
                                remote_mpu_upload_pool
                                    ? remote_mpu_upload_pool->stats()
                                    : BackgroundTaskPoolStats{});
                            return;
                        }
                    } else if (rescue_decision.outcome ==
                               tachyon::worker::PressureRescueOutcome::EXPLICIT_FAIL) {
                        maybe_publish_pressure_authority_explicit_fail(
                            sb,
                            rescue_decision,
                            allocator.get_free_count(),
                            target_free_pages,
                            "adaptive_noop_local_durable_stage");
                    }
                }
            }

            snapshot_adaptive_eviction_state(
                emergency_state,
                allocator.get_free_count(),
                remote_mpu_upload_pool
                    ? remote_mpu_upload_pool->stats()
                    : BackgroundTaskPoolStats{});
            return;
        }

        if (gate_throttled) {
            const bool dirty_tail_work_present = any_file_has_remote_commit_debt_pages(shm, sb);
            const bool missing_parts_work_present =
                any_file_has_materializable_missing_finalize_parts_work(shm, sb, mpu_ctx);
            const PressureAuthoritySnapshot authority_snapshot =
                read_pressure_authority_snapshot(sb);
            const uint64_t rescue_now_ns = pressure_authority_now_ns();
            const uint64_t lease_deadline_ns =
                authority_snapshot.phase == PressureAuthorityPhase::THROTTLED
                    ? authority_snapshot.lease_deadline_ns
                    : (rescue_now_ns + kPressureAuthorityDefaultLeaseNs);

            const tachyon::worker::PressureRescuePolicyDecision rescue_decision =
                tachyon::worker::active_mpu_choose_pressure_rescue_outcome({
                    .gate_throttled = true,
                    .free_pages = allocator.get_free_count(),
                    .target_free_pages = target_free_pages,
                    .reclaimed_clean_pages = reclaimed_clean,
                    .reclaimed_uploaded_clean_pages = reclaimed_uploaded_clean,
                    .finalized_files = finalized_files,
                    .now_ns = rescue_now_ns,
                    .lease_deadline_ns = lease_deadline_ns,
                    .finalize_inputs = tachyon::worker::ActiveMpuPressureInputs{
                        .gate_throttled = true,
                        .allow_pending_mpu_work = allow_pressure_finalize_scan,
                        .has_pending_mpu_part_work =
                            (pool_stats.pending > 0) || (pool_stats.inflight > 0),
                        .has_dirty_tail_or_missing_parts_work =
                            dirty_tail_work_present || missing_parts_work_present,
                        .has_inflight_parts = pool_stats.inflight > 0,
                        .pending_parts = clamp_u64_to_u32(pool_stats.pending),
                        .pinned_pages = 0,
                        .reclaimability = tachyon::worker::ActiveMpuPressureReclaimability{
                            .has_reclaimability_metadata = true,
                            .reader_visible_extents = 0,
                            .active_mpu_non_visible_extents =
                                clamp_u64_to_u32(pool_stats.pending + pool_stats.inflight),
                            .reclaimable_uploaded_clean_pages = 0,
                            .reclaim_blocked_pages =
                                clamp_u64_to_u32(pool_stats.pending + pool_stats.inflight),
                        },
                    },
                });

            std::cout << "[SPEAR][Evict] Throttled gate persisted; no safe finalize candidate yet."
                      << " free_pages=" << allocator.get_free_count()
                      << " target_free_pages=" << target_free_pages
                      << " demand_read_miss_active=" << (demand_read_miss_active ? 1 : 0)
                      << " pending_dispatch_events=" << (pending_dispatch_events ? 1 : 0)
                      << " foreground_quiet=" << (foreground_quiet ? 1 : 0)
                      << " rescue_outcome="
                      << tachyon::worker::pressure_rescue_outcome_to_cstr(rescue_decision.outcome)
                      << std::endl;
            if (rescue_decision.outcome ==
                tachyon::worker::PressureRescueOutcome::RECLAIM) {
                const uint32_t free_now = allocator.get_free_count();
                if (free_now < target_free_pages) {
                    const uint32_t rescue_reclaim_need = std::min<uint32_t>(
                        target_free_pages - free_now,
                        worker_eviction_batch_pages());
                    const uint32_t rescue_reclaimed_uploaded_clean =
                        reclaim_low_value_uploaded_clean_pages_under_pressure(
                            shm,
                            sb,
                            mpu_ctx,
                            rescue_reclaim_need);
                    if (rescue_reclaimed_uploaded_clean > 0) {
                        std::cout << "[SPEAR][Evict] Throttled rescue reclaimed "
                                  << rescue_reclaimed_uploaded_clean
                                  << " uploaded-clean pages."
                                  << " free_pages=" << allocator.get_free_count()
                                  << std::endl;
                        maybe_notify_backpressure_gate_open(
                            sb,
                            &mpu_ctx,
                            "adaptive_rescue_reclaim");
                        snapshot_adaptive_eviction_state(
                            emergency_state,
                            allocator.get_free_count(),
                            remote_mpu_upload_pool
                                ? remote_mpu_upload_pool->stats()
                                : BackgroundTaskPoolStats{});
                        return;
                    }
                }
            } else if (rescue_decision.outcome ==
                       tachyon::worker::PressureRescueOutcome::FINALIZE) {
                const uint32_t rescue_finalized_files = emergency_finalize_active_mpu_files(
                    s3_client,
                    shm,
                    sb,
                    allocator,
                    bucket_name,
                    read_miss_pool,
                    prefetch_pool,
                    remote_mpu_upload_pool,
                    mpu_ctx,
                    target_free_pages,
                    &emergency_state,
                    true,
                    true,
                    finalize_upload_fn);
                if (rescue_finalized_files > 0) {
                    std::cout << "[SPEAR][Evict] Throttled rescue finalized active MPU files="
                              << rescue_finalized_files
                              << " free_pages=" << allocator.get_free_count()
                              << std::endl;
                    maybe_notify_backpressure_gate_open(
                        sb,
                        &mpu_ctx,
                        "adaptive_rescue_finalize");
                    snapshot_adaptive_eviction_state(
                        emergency_state,
                        allocator.get_free_count(),
                        remote_mpu_upload_pool
                            ? remote_mpu_upload_pool->stats()
                            : BackgroundTaskPoolStats{});
                    return;
                }
            } else if (rescue_decision.outcome ==
                       tachyon::worker::PressureRescueOutcome::EXPLICIT_FAIL) {
                maybe_publish_pressure_authority_explicit_fail(
                    sb,
                    rescue_decision,
                    allocator.get_free_count(),
                    target_free_pages,
                    "adaptive_rescue");
            }
            snapshot_adaptive_eviction_state(emergency_state, allocator.get_free_count(), pool_stats);
            return;
        }
        if (prethrottle_finalize_only) {
            std::cout << "[SPEAR][Evict] Pre-throttle pressure window persisted; no safe finalize candidate yet."
                      << " free_pages=" << allocator.get_free_count()
                      << " target_free_pages=" << target_free_pages
                      << " demand_read_miss_active=" << (demand_read_miss_active ? 1 : 0)
                      << " pending_dispatch_events=" << (pending_dispatch_events ? 1 : 0)
                      << " foreground_quiet=" << (foreground_quiet ? 1 : 0)
                      << std::endl;
            snapshot_adaptive_eviction_state(emergency_state, allocator.get_free_count(), pool_stats);
            return;
        }
        const uint32_t emergency_reclaimed_clean = evict_low_value_clean_pages(
            shm,
            sb,
            allocator,
            prefetch_pool,
            remote_mpu_upload_pool,
            mpu_ctx,
            need_reclaim,
            TachyonConfig::Get().page_size,
            true);
        if (emergency_reclaimed_clean > 0) {
            std::cout << "[SPEAR][Evict] Emergency reclaimed " << emergency_reclaimed_clean
                      << " clean pages. Free pool: " << allocator.get_free_count()
                      << "/" << total_pages << std::endl;
            maybe_notify_backpressure_gate_open(sb, &mpu_ctx, "adaptive_emergency_clean");
            return;
        }
        std::cout << "[SPEAR][Evict] Low-memory pressure persists; no file could be advanced to local durable now."
                  << std::endl;
        snapshot_adaptive_eviction_state(emergency_state, allocator.get_free_count(), pool_stats);
        return;
    }

    const uint32_t free_after_local_durable_stage = allocator.get_free_count();
    uint32_t reclaim_after_local_durable_stage =
        (free_after_local_durable_stage < target_free_pages)
            ? (target_free_pages - free_after_local_durable_stage)
            : 0;
    if (reclaim_after_local_durable_stage == 0) {
        reset_adaptive_eviction_episode(
            emergency_state,
            allocator.get_free_count(),
            pool_stats);
        return;
    }
    reclaim_after_local_durable_stage =
        std::min<uint32_t>(reclaim_after_local_durable_stage, worker_eviction_batch_pages());

    const uint32_t reclaimed_after_local_durable_stage = evict_low_value_clean_pages(
        shm,
        sb,
        allocator,
        prefetch_pool,
        remote_mpu_upload_pool,
        mpu_ctx,
        reclaim_after_local_durable_stage,
        TachyonConfig::Get().page_size);

    if (reclaimed_after_local_durable_stage > 0) {
        std::cout << "[SPEAR][Evict] Reclaimed " << reclaimed_after_local_durable_stage
                  << " pages after emergency local-durable stage. Free pool: " << allocator.get_free_count()
                  << "/" << total_pages << std::endl;
        maybe_notify_backpressure_gate_open(
            sb,
            &mpu_ctx,
            "adaptive_after_local_durable_stage");
    }

    const BackgroundTaskPoolStats pool_stats_after =
        remote_mpu_upload_pool ? remote_mpu_upload_pool->stats() : BackgroundTaskPoolStats{};
    const uint32_t free_after = allocator.get_free_count();
    const bool still_critical = free_after < target_free_pages;
    const bool maintenance_attempted =
        (reclaimed_clean > 0) || (reclaimed_uploaded_clean > 0) ||
        (staged_files > 0) || (finalized_files > 0);
    const bool made_progress =
        (free_after > free_pages) ||
        (pool_stats_after.pending < pool_stats.pending) ||
        (pool_stats_after.inflight < pool_stats.inflight);

    if (still_critical && maintenance_attempted && !made_progress) {
        emergency_state.no_progress_streak++;
        g_bench_q3_emergency_no_progress_total.fetch_add(1, std::memory_order_acq_rel);
    } else {
        emergency_state.no_progress_streak = 0;
    }

    if (still_critical && finalized_files > 0) {
        emergency_state.finalize_storm_streak++;
    } else if (made_progress || !still_critical || finalized_files == 0) {
        emergency_state.finalize_storm_streak = 0;
    }

    emergency_state.last_free_pages = free_after;
    emergency_state.last_pending = pool_stats_after.pending;
    emergency_state.last_inflight = pool_stats_after.inflight;

    if (still_critical &&
        emergency_state.no_progress_streak >=
            g_worker_cache_policy_reserved_tuning.emergency_no_progress_abort_streak.value) {
        request_worker_forced_abort(
            sb,
            70,
            "emergency_no_progress",
            emergency_state.no_progress_streak,
            emergency_state.finalize_storm_streak,
            free_after,
            target_free_pages,
            pool_stats_after.pending,
            pool_stats_after.inflight);
        return;
    }

    if (still_critical &&
        emergency_state.finalize_storm_streak >=
            g_worker_cache_policy_reserved_tuning.emergency_finalize_storm_abort_streak.value) {
        request_worker_forced_abort(
            sb,
            71,
            "emergency_finalize_storm",
            emergency_state.no_progress_streak,
            emergency_state.finalize_storm_streak,
            free_after,
            target_free_pages,
            pool_stats_after.pending,
            pool_stats_after.inflight);
    }
}
