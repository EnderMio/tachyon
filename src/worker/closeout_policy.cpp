#include "worker/closeout_policy.hpp"

#include "core/config.hpp"
#include "worker/page_cache_state.hpp"

bool closeout_requires_local_durable_work(SharedMemoryManager& shm,
                                          const SuperBlock* sb,
                                          FileMeta* meta) {
    return meta != nullptr &&
           meta->file_size > 0 &&
           meta->first_page_offset != TachyonConfig::NULL_OFFSET &&
           file_has_non_local_durable_pages(shm, sb, meta);
}
