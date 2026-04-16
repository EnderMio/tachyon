#include "worker/shm_only_sync_event.hpp"

#include <cerrno>
#include <iostream>

#include "worker/shared_memory_owner.hpp"

bool handle_shm_only_sync_event(SharedMemoryManager& shm,
                                SuperBlock* sb,
                                ManifestEventType type,
                                uint32_t file_meta_offset,
                                uint32_t req_seq,
                                void (*acknowledge_sync_request_fn)(FileMeta*, uint32_t, int)) {
    if (type != ManifestEventType::BARRIER_BOOKKEEPING &&
        type != ManifestEventType::PUBLISH_RESULT) {
        return false;
    }

    FileMeta* meta = meta_from_offset(shm, sb, file_meta_offset);
    if (!meta || !meta->is_valid) {
        std::cerr << "[Worker][shm_only] Warning: sync closeout event received invalid meta offset: "
                  << file_meta_offset << std::endl;
        if (meta && acknowledge_sync_request_fn) {
            acknowledge_sync_request_fn(meta, req_seq, ENOENT);
        }
        return true;
    }

    if (acknowledge_sync_request_fn) {
        acknowledge_sync_request_fn(meta, req_seq, 0);
    }
    return true;
}
