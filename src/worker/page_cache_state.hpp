#pragma once

#include <cstddef>
#include <cstdint>

#include "core/allocator.hpp"
#include "core/layout.hpp"
#include "core/shm_manager.hpp"

bool page_is_reclaimable_allocated_placeholder(const Page* page);
uint64_t logical_bytes_for_page(const FileMeta* meta, const Page* page, size_t page_size);
uint64_t compute_file_logical_dirty_bytes(SharedMemoryManager& shm,
                                          const SuperBlock* sb,
                                          FileMeta* meta,
                                          size_t page_size);
bool file_has_dirty_pages(SharedMemoryManager& shm, const SuperBlock* sb, FileMeta* meta);
bool any_file_has_dirty_pages(SharedMemoryManager& shm, const SuperBlock* sb);
bool file_has_pinned_pages(SharedMemoryManager& shm, const SuperBlock* sb, FileMeta* meta);
bool try_reclaim_clean_file_cache(SharedMemoryManager& shm,
                                  const SuperBlock* sb,
                                  PageAllocator& allocator,
                                  FileMeta* meta);
