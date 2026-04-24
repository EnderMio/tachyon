#pragma once

#include <cstdint>
#include <memory>
#include <string>
#include <vector>

#include <aws/core/utils/memory/stl/AWSStreamFwd.h>
#include <aws/core/utils/memory/stl/AWSStringStream.h>

#include "worker/background_task_pool.hpp"

class SharedMemoryManager;
struct FileMeta;
struct SuperBlock;

namespace tachyon::worker {

class ImmutableExtentCatalog;

struct PreparedSmallFileLocalDurableSnapshot {
    uint32_t meta_offset{0};
    std::vector<char> resident_bytes;
    std::vector<DirtyPageCommitInfo> dirty_pages;
};

bool prepare_small_file_local_durable_snapshot(
    SharedMemoryManager& shm,
    const SuperBlock* sb,
    FileMeta* meta,
    uint32_t meta_offset,
    const std::vector<DirtyPageCommitInfo>& dirty_pages,
    PreparedSmallFileLocalDurableSnapshot* out_snapshot,
    std::string* error);

bool stage_prepared_small_file_extent(
    ImmutableExtentCatalog& catalog,
    const PreparedSmallFileLocalDurableSnapshot& snapshot,
    uint64_t* out_extent_id,
    std::string* error);

void mark_prepared_small_file_locally_durable(
    SharedMemoryManager& shm,
    const SuperBlock* sb,
    const PreparedSmallFileLocalDurableSnapshot& snapshot);

std::shared_ptr<Aws::IOStream> make_small_file_snapshot_body_stream(
    const PreparedSmallFileLocalDurableSnapshot& snapshot);

uint64_t small_file_snapshot_content_length(
    const PreparedSmallFileLocalDurableSnapshot& snapshot);

}
