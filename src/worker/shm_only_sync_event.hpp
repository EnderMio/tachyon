#pragma once

#include <cstdint>

#include "core/layout.hpp"
#include "core/shm_manager.hpp"

struct FileMeta;
struct SuperBlock;

bool handle_shm_only_sync_event(SharedMemoryManager& shm,
                                SuperBlock* sb,
                                ManifestEventType type,
                                uint32_t file_meta_offset,
                                uint32_t req_seq,
                                void (*acknowledge_sync_request_fn)(FileMeta*, uint32_t, int));
