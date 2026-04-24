#pragma once

#include <chrono>
#include <cstddef>
#include <cstdint>

#include "core/allocator.hpp"
#include "core/layout.hpp"
#include "core/shm_manager.hpp"
#include "worker/background_task_pool.hpp"

double worker_eviction_trigger_free_ratio();
double worker_eviction_target_free_ratio();
uint32_t worker_eviction_batch_pages();
uint32_t worker_emergency_local_durable_stage_max_files_per_pass();
std::chrono::milliseconds worker_eviction_tick_interval();
std::chrono::milliseconds worker_emergency_finalize_min_interval();
bool is_low_value_page_for_eviction(const FileMeta* meta, uint32_t page_idx);
uint32_t target_free_pages_for_adaptive_eviction(const SuperBlock* sb, uint32_t total_pages);
uint32_t ensure_page_for_index(SharedMemoryManager& shm,
                               PageAllocator& allocator,
                               FileMeta* meta,
                               uint32_t target_idx,
                               size_t page_size);
void maybe_issue_spear_prefetch(SharedMemoryManager& shm,
                                PageAllocator& allocator,
                                BackgroundTaskPool* prefetch_pool,
                                FileMeta* meta,
                                uint32_t meta_offset,
                                uint32_t current_page_idx,
                                size_t page_size);
