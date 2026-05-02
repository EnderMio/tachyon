#include "worker/page_cache_state.hpp"

#include <algorithm>
#include <iostream>

#include "core/config.hpp"
#include "worker/shared_memory_owner.hpp"

bool page_is_reclaimable_allocated_placeholder(const Page* page) {
    if (!page) {
        return false;
    }
    const PageState page_state = page->state.load(std::memory_order_acquire);
    if (page_state != PageState::ALLOCATED) {
        return false;
    }
    if (page->data_len != 0) {
        return false;
    }
    if (page->pin_count.load(std::memory_order_acquire) != 0) {
        return false;
    }
    return !page_has_pending_remote_commit_writes(page);
}

bool page_is_locally_clean(const Page* page) {
    return page != nullptr && !page_has_non_local_durable_writes(page);
}

bool page_is_local_visible_clean(const Page* page) {
    return page_is_locally_clean(page) && !page_has_remote_commit_debt(page);
}

uint64_t logical_bytes_for_page(const FileMeta* meta, const Page* page, size_t page_size) {
    if (!meta || !page || page_size == 0 || page->file_offset >= meta->file_size) {
        return 0;
    }

    const uint64_t remaining = meta->file_size - page->file_offset;
    return std::min<uint64_t>(static_cast<uint64_t>(page_size), remaining);
}

uint64_t compute_file_non_local_durable_bytes(SharedMemoryManager& shm,
                                              const SuperBlock* sb,
                                              FileMeta* meta,
                                              size_t page_size) {
    if (!meta || meta->first_page_offset == TachyonConfig::NULL_OFFSET || meta->file_size == 0) {
        return 0;
    }

    uint64_t non_local_durable_bytes = 0;
    uint32_t current = meta->first_page_offset;
    size_t hop_count = 0;

    while (current != TachyonConfig::NULL_OFFSET) {
        if (++hop_count > sb->total_pages + 1) {
            std::cerr << "[Worker] CRITICAL: Page chain loop detected during non-local-durable byte scan."
                      << std::endl;
#ifndef NDEBUG
            std::abort();
#endif
            return non_local_durable_bytes;
        }

        if (!is_valid_page_offset(sb, current)) {
            std::cerr << "[Worker] CRITICAL: Invalid page offset in non-local-durable byte scan: "
                      << current << std::endl;
#ifndef NDEBUG
            std::abort();
#endif
            return non_local_durable_bytes;
        }

        Page* page = reinterpret_cast<Page*>(shm.get_ptr(current));
        if (page_has_non_local_durable_writes(page)) {
            non_local_durable_bytes += logical_bytes_for_page(meta, page, page_size);
        }
        current = page->next_offset;
    }

    return non_local_durable_bytes;
}

uint64_t compute_file_remote_debt_bytes(SharedMemoryManager& shm,
                                        const SuperBlock* sb,
                                        FileMeta* meta,
                                        size_t page_size) {
    if (!meta || meta->first_page_offset == TachyonConfig::NULL_OFFSET || meta->file_size == 0) {
        return 0;
    }

    uint64_t remote_debt_bytes = 0;
    uint32_t current = meta->first_page_offset;
    size_t hop_count = 0;

    while (current != TachyonConfig::NULL_OFFSET) {
        if (++hop_count > sb->total_pages + 1) {
            std::cerr << "[Worker] CRITICAL: Page chain loop detected during remote-debt byte scan."
                      << std::endl;
#ifndef NDEBUG
            std::abort();
#endif
            return remote_debt_bytes;
        }

        if (!is_valid_page_offset(sb, current)) {
            std::cerr << "[Worker] CRITICAL: Invalid page offset in remote-debt byte scan: "
                      << current << std::endl;
#ifndef NDEBUG
            std::abort();
#endif
            return remote_debt_bytes;
        }

        Page* page = reinterpret_cast<Page*>(shm.get_ptr(current));
        if (page_has_remote_commit_debt(page)) {
            remote_debt_bytes += logical_bytes_for_page(meta, page, page_size);
        }
        current = page->next_offset;
    }

    return remote_debt_bytes;
}

bool file_has_remote_commit_debt_pages(SharedMemoryManager& shm,
                                       const SuperBlock* sb,
                                       FileMeta* meta) {
    uint32_t current = meta->first_page_offset;
    size_t hop_count = 0;

    while (current != TachyonConfig::NULL_OFFSET) {
        if (++hop_count > sb->total_pages + 1) {
            std::cerr << "[Worker] CRITICAL: Page chain loop detected during remote-debt scan." << std::endl;
#ifndef NDEBUG
            std::abort();
#endif
            return false;
        }

        if (!is_valid_page_offset(sb, current)) {
            std::cerr << "[Worker] CRITICAL: Invalid page offset in remote-debt scan: " << current
                      << std::endl;
#ifndef NDEBUG
            std::abort();
#endif
            return false;
        }

        Page* page = reinterpret_cast<Page*>(shm.get_ptr(current));
        if (page_has_remote_commit_debt(page)) {
            return true;
        }
        current = page->next_offset;
    }

    return false;
}

bool file_has_remote_commit_tail_pages(SharedMemoryManager& shm,
                                       const SuperBlock* sb,
                                       FileMeta* meta) {
    return file_has_remote_commit_debt_pages(shm, sb, meta);
}

bool file_has_non_local_durable_pages(SharedMemoryManager& shm,
                                      const SuperBlock* sb,
                                      FileMeta* meta) {
    if (!meta || meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
        return false;
    }

    uint32_t current = meta->first_page_offset;
    size_t hop_count = 0;

    while (current != TachyonConfig::NULL_OFFSET) {
        if (++hop_count > sb->total_pages + 1) {
            std::cerr << "[Worker] CRITICAL: Page chain loop detected during local durable scan."
                      << std::endl;
#ifndef NDEBUG
            std::abort();
#endif
            return false;
        }

        if (!is_valid_page_offset(sb, current)) {
            std::cerr << "[Worker] CRITICAL: Invalid page offset in local durable scan: "
                      << current << std::endl;
#ifndef NDEBUG
            std::abort();
#endif
            return false;
        }

        Page* page = reinterpret_cast<Page*>(shm.get_ptr(current));
        if (page_has_non_local_durable_writes(page)) {
            return true;
        }
        current = page->next_offset;
    }

    return false;
}

bool any_file_has_remote_commit_debt_pages(SharedMemoryManager& shm, const SuperBlock* sb) {
    if (!sb) {
        return false;
    }

    auto* metas = reinterpret_cast<FileMeta*>(static_cast<char*>(shm.get_base()) + sb->meta_area_offset);
    for (uint32_t i = 0; i < sb->max_files; ++i) {
        FileMeta* meta = &metas[i];
        if (!meta->is_valid || meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
            continue;
        }
        if (file_has_remote_commit_debt_pages(shm, sb, meta)) {
            return true;
        }
    }

    return false;
}

bool file_has_pinned_pages(SharedMemoryManager& shm, const SuperBlock* sb, FileMeta* meta) {
    uint32_t current = meta->first_page_offset;
    size_t hop_count = 0;

    while (current != TachyonConfig::NULL_OFFSET) {
        if (++hop_count > sb->total_pages + 1) {
            std::cerr << "[Worker] CRITICAL: Page chain loop detected during pin scan." << std::endl;
#ifndef NDEBUG
            std::abort();
#endif
            return false;
        }

        if (!is_valid_page_offset(sb, current)) {
            std::cerr << "[Worker] CRITICAL: Invalid page offset in pin scan: " << current
                      << std::endl;
#ifndef NDEBUG
            std::abort();
#endif
            return false;
        }

        Page* page = reinterpret_cast<Page*>(shm.get_ptr(current));
        if (page->pin_count.load(std::memory_order_acquire) != 0) {
            return true;
        }
        current = page->next_offset;
    }

    return false;
}

bool try_reclaim_clean_file_cache(SharedMemoryManager& shm,
                                  const SuperBlock* sb,
                                  PageAllocator& allocator,
                                  FileMeta* meta) {
    if (!meta || meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
        return false;
    }

    uint32_t current = meta->first_page_offset;
    size_t hop_count = 0;
    while (current != TachyonConfig::NULL_OFFSET) {
        if (++hop_count > sb->total_pages + 1) {
            std::cerr << "[Worker] CRITICAL: Page chain loop detected during clean-cache reclaim scan."
                      << std::endl;
#ifndef NDEBUG
            std::abort();
#endif
            return false;
        }
        if (!is_valid_page_offset(sb, current)) {
            std::cerr << "[Worker] CRITICAL: Invalid page offset during clean-cache reclaim scan: "
                      << current << std::endl;
#ifndef NDEBUG
            std::abort();
#endif
            return false;
        }

        Page* page = reinterpret_cast<Page*>(shm.get_ptr(current));
        if (page->state.load(std::memory_order_acquire) != PageState::READY ||
            !page_is_local_visible_clean(page) ||
            page->pin_count.load(std::memory_order_acquire) != 0) {
            return false;
        }
        current = page->next_offset;
    }

    allocator.deallocate_chain(meta->first_page_offset);
    meta->first_page_offset = TachyonConfig::NULL_OFFSET;
    meta->last_page_offset = TachyonConfig::NULL_OFFSET;
    return true;
}
