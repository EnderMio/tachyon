#include "worker/local_durable_small_file.hpp"

#include <algorithm>
#include <cstring>
#include <limits>
#include <memory>
#include <vector>

#include "core/config.hpp"
#include "core/layout.hpp"
#include "core/shm_manager.hpp"
#include "worker/immutable_extent_catalog.hpp"
#include "worker/shared_memory_owner.hpp"

namespace tachyon::worker {
namespace {

struct ResidentPageSpan {
    uint64_t file_offset = 0;
    const char* data = nullptr;
    uint32_t data_len = 0;
};

bool snapshot_small_file_resident_bytes(SharedMemoryManager& shm,
                                        const SuperBlock* sb,
                                        FileMeta* meta,
                                        std::vector<char>* out_bytes,
                                        std::string* error) {
    if (!sb || !meta || !out_bytes) {
        if (error) {
            *error = "invalid arguments for small-file resident snapshot";
        }
        return false;
    }

    out_bytes->clear();
    if (meta->file_size == 0) {
        return true;
    }
    if (meta->file_size > static_cast<uint64_t>(std::numeric_limits<size_t>::max())) {
        if (error) {
            *error = "small-file resident snapshot size overflow";
        }
        return false;
    }
    if (meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
        if (error) {
            *error = "small-file resident snapshot missing first page";
        }
        return false;
    }

    std::vector<ResidentPageSpan> spans;
    spans.reserve(16);

    uint32_t current = meta->first_page_offset;
    size_t hop_count = 0;
    while (current != TachyonConfig::NULL_OFFSET) {
        if (++hop_count > static_cast<size_t>(sb->total_pages) + 1) {
            if (error) {
                *error = "page chain loop detected while snapshotting small-file resident bytes";
            }
            return false;
        }
        if (!is_valid_page_offset(sb, current)) {
            if (error) {
                *error = "invalid page offset while snapshotting small-file resident bytes";
            }
            return false;
        }

        Page* page = reinterpret_cast<Page*>(shm.get_ptr(current));
        current = page->next_offset;

        if (page->state.load(std::memory_order_acquire) != PageState::READY) {
            continue;
        }
        if (page->file_offset >= meta->file_size) {
            continue;
        }

        const uint32_t clamped_len =
            std::min<uint32_t>(page->data_len, static_cast<uint32_t>(sb->page_size));
        if (clamped_len == 0) {
            continue;
        }

        spans.push_back(ResidentPageSpan{
            .file_offset = page->file_offset,
            .data = static_cast<const char*>(shm.get_ptr(page->data_offset)),
            .data_len = clamped_len,
        });
    }

    std::sort(spans.begin(),
              spans.end(),
              [](const ResidentPageSpan& lhs, const ResidentPageSpan& rhs) {
                  return lhs.file_offset < rhs.file_offset;
              });

    out_bytes->resize(static_cast<size_t>(meta->file_size));
    uint64_t cursor = 0;
    for (const ResidentPageSpan& span : spans) {
        if (cursor >= meta->file_size || span.file_offset >= meta->file_size) {
            break;
        }
        if (span.file_offset > cursor) {
            if (error) {
                *error = "resident small-file snapshot incomplete: gap_start=" +
                         std::to_string(cursor) + ", gap_end=" + std::to_string(span.file_offset);
            }
            out_bytes->clear();
            return false;
        }

        const uint64_t span_start = std::max<uint64_t>(cursor, span.file_offset);
        const uint64_t span_end = std::min<uint64_t>(
            meta->file_size,
            span.file_offset +
                std::min<uint64_t>(
                    static_cast<uint64_t>(span.data_len),
                    std::numeric_limits<uint64_t>::max() - span.file_offset));
        if (span_end <= span_start) {
            continue;
        }

        const size_t src_offset = static_cast<size_t>(span_start - span.file_offset);
        const size_t copy_len = static_cast<size_t>(span_end - span_start);
        std::memcpy(out_bytes->data() + static_cast<size_t>(span_start), span.data + src_offset, copy_len);
        cursor = span_end;
    }

    if (cursor < meta->file_size) {
        if (error) {
            *error = "resident small-file snapshot incomplete: gap_start=" +
                     std::to_string(cursor) + ", gap_end=" + std::to_string(meta->file_size);
        }
        out_bytes->clear();
        return false;
    }

    return true;
}

}  // namespace

bool prepare_small_file_local_durable_snapshot(
    SharedMemoryManager& shm,
    const SuperBlock* sb,
    FileMeta* meta,
    uint32_t meta_offset,
    const std::vector<DirtyPageCommitInfo>& dirty_pages,
    PreparedSmallFileLocalDurableSnapshot* out_snapshot,
    std::string* error) {
    if (!sb || !meta || !out_snapshot) {
        if (error) {
            *error = "invalid arguments for small-file local durable snapshot";
        }
        return false;
    }

    PreparedSmallFileLocalDurableSnapshot prepared;
    prepared.meta_offset = meta_offset;
    prepared.dirty_pages = dirty_pages;
    if (!snapshot_small_file_resident_bytes(shm, sb, meta, &prepared.resident_bytes, error)) {
        return false;
    }
    *out_snapshot = std::move(prepared);
    return true;
}

bool stage_prepared_small_file_extent(
    ImmutableExtentCatalog& catalog,
    const PreparedSmallFileLocalDurableSnapshot& snapshot,
    uint64_t* out_extent_id,
    std::string* error) {
    if (!out_extent_id) {
        if (error) {
            *error = "invalid arguments for small-file local durable staging";
        }
        return false;
    }

    uint64_t extent_id = 0;
    if (!catalog.stage_extent(snapshot.meta_offset,
                              0,
                              0,
                              snapshot.resident_bytes.data(),
                              snapshot.resident_bytes.size(),
                              &extent_id,
                              error)) {
        return false;
    }

    *out_extent_id = extent_id;
    return true;
}

void mark_prepared_small_file_locally_durable(
    SharedMemoryManager& shm,
    const SuperBlock* sb,
    const PreparedSmallFileLocalDurableSnapshot& snapshot) {
    mark_pages_locally_durable(shm, sb, snapshot.dirty_pages);
}

std::shared_ptr<Aws::IOStream> make_small_file_snapshot_body_stream(
    const PreparedSmallFileLocalDurableSnapshot& snapshot) {
    auto body = Aws::MakeShared<Aws::StringStream>("TachyonSmallFileSnapshotBody");
    body->write(snapshot.resident_bytes.data(),
                static_cast<std::streamsize>(snapshot.resident_bytes.size()));
    body->seekg(0, std::ios::beg);
    return body;
}

uint64_t small_file_snapshot_content_length(
    const PreparedSmallFileLocalDurableSnapshot& snapshot) {
    return static_cast<uint64_t>(snapshot.resident_bytes.size());
}

}  // namespace tachyon::worker
