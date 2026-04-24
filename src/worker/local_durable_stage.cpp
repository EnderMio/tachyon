#include "worker/local_durable_stage.hpp"

#include <algorithm>
#include <cerrno>
#include <cstring>
#include <limits>
#include <utility>
#include <vector>

#include "core/config.hpp"
#include "core/layout.hpp"
#include "core/per_file_lock_tuning.hpp"
#include "core/per_file_rwlock.hpp"
#include "core/shm_manager.hpp"
#include "worker/immutable_extent_catalog.hpp"
#include "worker/manifest_publication_runtime.hpp"
#include "worker/remote_closeout.hpp"
#include "worker/shared_memory_owner.hpp"

namespace tachyon::worker {
namespace {

bool checked_range_end(uint64_t start, uint64_t length, uint64_t* out_end) {
    if (!out_end || start > UINT64_MAX - length) {
        return false;
    }
    *out_end = start + length;
    return true;
}

bool snapshot_non_local_durable_spans(SharedMemoryManager& shm,
                                      const SuperBlock* sb,
                                      FileMeta* meta,
                                      PreparedFileLocalDurableSnapshot* out_snapshot,
                                      std::string* error) {
    if (!sb || !meta || !out_snapshot) {
        if (error) {
            *error = "invalid arguments for local durable page snapshot";
        }
        return false;
    }

    out_snapshot->spans.clear();
    out_snapshot->dirty_pages.clear();
    out_snapshot->visible_file_size = meta->file_size;
    const uint64_t visible_file_size = out_snapshot->visible_file_size;
    if (meta->first_page_offset == TachyonConfig::NULL_OFFSET || visible_file_size == 0) {
        return true;
    }

    const uint64_t page_size = static_cast<uint64_t>(TachyonConfig::Get().page_size);
    uint32_t current = meta->first_page_offset;
    size_t hop_count = 0;
    while (current != TachyonConfig::NULL_OFFSET) {
        if (++hop_count > static_cast<size_t>(sb->total_pages) + 1) {
            if (error) {
                *error = "page chain loop detected while snapshotting local durable spans";
            }
            return false;
        }
        if (!is_valid_page_offset(sb, current)) {
            if (error) {
                *error = "invalid page offset while snapshotting local durable spans";
            }
            return false;
        }

        Page* page = reinterpret_cast<Page*>(shm.get_ptr(current));
        current = page->next_offset;

        if (page->state.load(std::memory_order_acquire) != PageState::READY) {
            continue;
        }
        if (!page_has_non_local_durable_writes(page)) {
            continue;
        }
        if (page->file_offset >= visible_file_size) {
            continue;
        }

        const uint32_t data_len = page->data_len;
        uint32_t dirty_start = page->local_durable_dirty_start.load(std::memory_order_acquire);
        uint32_t dirty_end = page->local_durable_dirty_end.load(std::memory_order_acquire);
        if (dirty_start >= dirty_end) {
            dirty_start = 0;
            dirty_end = data_len;
        }
        dirty_end = std::min<uint32_t>(dirty_end, data_len);
        if (dirty_start >= dirty_end) {
            continue;
        }

        const uint64_t dirty_file_offset = page->file_offset + dirty_start;
        const uint64_t page_visible_end =
            std::min<uint64_t>(visible_file_size, page->file_offset + page_size);
        if (dirty_file_offset >= page_visible_end) {
            continue;
        }
        if (page_visible_end <= page->file_offset) {
            continue;
        }
        const uint64_t visible_len64 =
            std::min<uint64_t>(dirty_end - dirty_start, page_visible_end - dirty_file_offset);
        if (visible_len64 > std::numeric_limits<uint32_t>::max()) {
            if (error) {
                *error = "local durable page span length overflow";
            }
            return false;
        }

        const char* page_data = static_cast<const char*>(shm.get_ptr(page->data_offset));
        PreparedFileLocalDurableSpan span{};
        span.page_offset = static_cast<uint32_t>(shm.get_offset(page));
        span.file_offset = dirty_file_offset;
        span.write_epoch = page->write_epoch.load(std::memory_order_acquire);
        span.data.assign(page_data + dirty_start,
                         page_data + dirty_start + static_cast<size_t>(visible_len64));
        out_snapshot->spans.push_back(std::move(span));
        out_snapshot->dirty_pages.push_back(DirtyPageCommitInfo{
            .page_offset = static_cast<uint32_t>(shm.get_offset(page)),
            .write_epoch = out_snapshot->spans.back().write_epoch,
        });
    }

    std::sort(
        out_snapshot->spans.begin(),
        out_snapshot->spans.end(),
        [](const PreparedFileLocalDurableSpan& lhs, const PreparedFileLocalDurableSpan& rhs) {
            return lhs.file_offset < rhs.file_offset;
        });
    return true;
}

bool stage_span(ImmutableExtentCatalog& catalog,
                uint32_t meta_offset,
                const PreparedFileLocalDurableSpan& span,
                uint64_t* out_extent_id,
                std::string* error) {
    if (span.data.empty()) {
        if (error) {
            *error = "local durable span length is zero";
        }
        return false;
    }
    uint64_t range_end = 0;
    if (!checked_range_end(span.file_offset, span.data.size(), &range_end)) {
        if (error) {
            *error = "local durable span range overflow";
        }
        return false;
    }
    (void)range_end;
    return catalog.stage_extent(meta_offset,
                                span.file_offset,
                                span.file_offset,
                                span.data.data(),
                                span.data.size(),
                                out_extent_id,
                                error);
}

}  // namespace

bool prepare_file_local_durable_stage_snapshot(SharedMemoryManager& shm,
                                               const SuperBlock* sb,
                                               FileMeta* meta,
                                               uint32_t meta_offset,
                                               PreparedFileLocalDurableSnapshot* out_snapshot,
                                               std::string* error) {
    if (out_snapshot) {
        *out_snapshot = PreparedFileLocalDurableSnapshot{};
    }
    if (!sb || !meta || !out_snapshot) {
        if (error) {
            *error = "invalid arguments for file local durable stage";
        }
        return false;
    }
    if (!is_valid_meta_offset(sb, meta_offset)) {
        errno = EINVAL;
        if (error) {
            *error = "invalid meta offset for file local durable stage";
        }
        return false;
    }

    if (!verify_per_file_lock_order("LOCAL_DURABLE_STAGE", meta_offset)) {
        if (error) {
            *error = "local durable stage lock order violation";
        }
        return false;
    }
    PerFileRWLockTable lock_table(shm.get_base());
    PerFileWriteGuard write_guard;
    const auto& lock_timing = PerFileLockTuning::WorkerRuntime();
    if (!lock_table.try_acquire_write(meta_offset,
                                      worker_lock_owner_session_id(sb),
                                      lock_timing.timeout_ns,
                                      lock_timing.lease_ns,
                                      &write_guard)) {
        errno = ETIMEDOUT;
        if (error) {
            *error = "timed out acquiring per-file write lock for local durable stage";
        }
        return false;
    }

    PreparedFileLocalDurableSnapshot snapshot{};
    snapshot.meta_offset = meta_offset;
    if (!snapshot_non_local_durable_spans(shm, sb, meta, &snapshot, error)) {
        return false;
    }
    *out_snapshot = std::move(snapshot);
    if (error) {
        error->clear();
    }
    return true;
}

bool stage_prepared_file_local_durable_extents(ImmutableExtentCatalog& catalog,
                                               const PreparedFileLocalDurableSnapshot& snapshot,
                                               LocalDurableStageResult* out_result,
                                               std::string* error) {
    if (out_result) {
        *out_result = LocalDurableStageResult{};
    }
    LocalDurableStageResult result{};
    for (const PreparedFileLocalDurableSpan& span : snapshot.spans) {
        uint64_t extent_id = 0;
        if (!stage_span(catalog, snapshot.meta_offset, span, &extent_id, error)) {
            return false;
        }
        result.staged_extent_count++;
        result.staged_bytes += span.data.size();
    }
    if (out_result) {
        *out_result = result;
    }
    if (error) {
        error->clear();
    }
    return true;
}

bool stage_file_pages_locally_durable(SharedMemoryManager& shm,
                                      const SuperBlock* sb,
                                      FileMeta* meta,
                                      uint32_t meta_offset,
                                      LocalDurableStageResult* out_result,
                                      std::string* error) {
    if (out_result) {
        *out_result = LocalDurableStageResult{};
    }
    if (!sb || !meta) {
        if (error) {
            *error = "invalid arguments for file local durable stage";
        }
        return false;
    }
    if (!is_valid_meta_offset(sb, meta_offset)) {
        errno = EINVAL;
        if (error) {
            *error = "invalid meta offset for file local durable stage";
        }
        return false;
    }

    auto* extent_catalog = g_immutable_extent_catalog.load(std::memory_order_acquire);
    if (!extent_catalog) {
        if (error) {
            *error = "immutable extent catalog unavailable";
        }
        return false;
    }

    PreparedFileLocalDurableSnapshot snapshot{};
    if (!prepare_file_local_durable_stage_snapshot(
            shm,
            sb,
            meta,
            meta_offset,
            &snapshot,
            error)) {
        return false;
    }

    LocalDurableStageResult result{};
    if (!stage_prepared_file_local_durable_extents(*extent_catalog, snapshot, &result, error)) {
        return false;
    }

    std::string publish_error;
    if (!maybe_publish_manifest_generation_for_file_size(
            meta_offset,
            meta,
            snapshot.visible_file_size,
            "LOCAL_DURABLE_STAGE",
            &publish_error)) {
        if (error) {
            *error = publish_error;
        }
        return false;
    }
    mark_pages_locally_durable(shm, sb, snapshot.dirty_pages);
    result.published_manifest = true;
    if (out_result) {
        *out_result = result;
    }
    if (error) {
        error->clear();
    }
    return true;
}

bool stage_file_pages_locally_durable_and_enqueue_remote_closeout(
    SharedMemoryManager& shm,
    const SuperBlock* sb,
    BackgroundTaskPool* remote_closeout_pool,
    FileMeta* meta,
    uint32_t meta_offset,
    const char* reason_tag,
    LocalDurableStageResult* out_result,
    std::string* error) {
    if (!stage_file_pages_locally_durable(
            shm,
            sb,
            meta,
            meta_offset,
            out_result,
            error)) {
        return false;
    }

    if (!remote_closeout_pool || !meta || !meta->is_valid) {
        return true;
    }

    const auto checkpoint = capture_foreground_visible_generation_checkpoint(meta);
    if (checkpoint.generation == 0 ||
        has_remote_object_store_completion_reached_checkpoint(meta, checkpoint)) {
        return true;
    }

    if (!enqueue_remote_closeout_best_effort(
            *remote_closeout_pool,
            meta_offset,
            meta,
            reason_tag)) {
        if (meta->remote_closeout_reserved_generation.load(std::memory_order_acquire) != 0) {
            if (error) {
                error->clear();
            }
            return true;
        }
        if (error) {
            if (!error->empty()) {
                error->append("; ");
            }
            error->append("failed to enqueue remote closeout after local durable stage");
        }
        return false;
    }

    return true;
}

}  // namespace tachyon::worker
