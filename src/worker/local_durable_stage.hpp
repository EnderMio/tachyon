#pragma once

#include <cstdint>
#include <string>
#include <vector>

#include "core/local_wal.hpp"
#include "worker/background_task_pool.hpp"

class BackgroundTaskPool;
class SharedMemoryManager;
struct FileMeta;
struct SuperBlock;

namespace tachyon::worker {

class ImmutableExtentCatalog;

struct LocalDurableStageResult {
    uint32_t staged_extent_count{0};
    uint64_t staged_bytes{0};
    bool published_manifest{false};
};

struct PreparedFileLocalDurableSpan {
    uint32_t page_offset{0};
    uint64_t file_offset{0};
    uint32_t write_epoch{0};
    std::vector<char> data;
    bool has_wal_ref{false};
    tachyon::core::local_wal::DurableRangeRef wal_ref{};
};

struct PreparedFileLocalDurableSnapshot {
    uint32_t meta_offset{0};
    uint64_t visible_file_size{0};
    std::vector<PreparedFileLocalDurableSpan> spans;
    std::vector<DirtyPageCommitInfo> dirty_pages;
};

bool prepare_file_local_durable_stage_snapshot(SharedMemoryManager& shm,
                                               const SuperBlock* sb,
                                               FileMeta* meta,
                                               uint32_t meta_offset,
                                               PreparedFileLocalDurableSnapshot* out_snapshot,
                                               std::string* error);

bool stage_prepared_file_local_durable_extents(ImmutableExtentCatalog& catalog,
                                               const PreparedFileLocalDurableSnapshot& snapshot,
                                               LocalDurableStageResult* out_result,
                                               std::string* error);

bool stage_file_pages_locally_durable(SharedMemoryManager& shm,
                                      const SuperBlock* sb,
                                      FileMeta* meta,
                                      uint32_t meta_offset,
                                      LocalDurableStageResult* out_result,
                                      std::string* error);

bool publish_file_local_durable_resident_pages(SharedMemoryManager& shm,
                                               const SuperBlock* sb,
                                               FileMeta* meta,
                                               uint32_t meta_offset,
                                               LocalDurableStageResult* out_result,
                                               std::string* error);

bool stage_file_pages_locally_durable_and_enqueue_remote_closeout(
    SharedMemoryManager& shm,
    const SuperBlock* sb,
    BackgroundTaskPool* remote_closeout_pool,
    FileMeta* meta,
    uint32_t meta_offset,
    const char* reason_tag,
    LocalDurableStageResult* out_result,
    std::string* error);

}  // namespace tachyon::worker
