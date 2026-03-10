#pragma once

#include <algorithm>
#include <array>
#include <cstddef>
#include <cstdint>
#include <limits>
#include <string>
#include <vector>

#include "core/config.hpp"
#include "core/crc32.hpp"
#include "core/layout.hpp"
#include "core/shm_manager.hpp"

enum class FileCrc32State : uint32_t {
    UNKNOWN = 0,
    VALID = 1
};

inline constexpr uint32_t kTachyonEmptyFileCrc32 = 0U;

inline void reset_file_crc32_metadata(FileMeta* meta) {
    if (!meta) {
        return;
    }
    meta->file_crc32.store(kTachyonEmptyFileCrc32, std::memory_order_relaxed);
    meta->file_crc32_file_size.store(0, std::memory_order_relaxed);
    meta->file_crc32_state.store(static_cast<uint32_t>(FileCrc32State::VALID), std::memory_order_relaxed);
}

inline void invalidate_file_crc32_metadata(FileMeta* meta) {
    if (!meta) {
        return;
    }
    meta->file_crc32_state.store(static_cast<uint32_t>(FileCrc32State::UNKNOWN), std::memory_order_release);
}

inline void publish_file_crc32_metadata(FileMeta* meta, uint32_t crc32, uint64_t file_size) {
    if (!meta) {
        return;
    }
    meta->file_crc32.store(crc32, std::memory_order_release);
    meta->file_crc32_file_size.store(file_size, std::memory_order_release);
    meta->file_crc32_state.store(static_cast<uint32_t>(FileCrc32State::VALID), std::memory_order_release);
}

inline bool load_file_crc32_metadata(const FileMeta* meta, uint32_t* out_crc32, uint64_t* out_file_size) {
    if (!meta || !out_crc32 || !out_file_size) {
        return false;
    }

    const uint32_t state = meta->file_crc32_state.load(std::memory_order_acquire);
    if (state != static_cast<uint32_t>(FileCrc32State::VALID)) {
        return false;
    }

    *out_crc32 = meta->file_crc32.load(std::memory_order_acquire);
    *out_file_size = meta->file_crc32_file_size.load(std::memory_order_acquire);
    return true;
}

inline uint32_t file_crc32_page_desc_area_start(const SuperBlock* sb) {
    return sb->file_index_offset + sb->file_index_capacity * sizeof(uint32_t);
}

inline bool is_valid_page_offset_for_crc32(const SuperBlock* sb, uint32_t page_offset) {
    const uint64_t start = file_crc32_page_desc_area_start(sb);
    const uint64_t end = start + static_cast<uint64_t>(sb->total_pages) * sizeof(Page);
    const uint64_t candidate_end = static_cast<uint64_t>(page_offset) + sizeof(Page);

    if (page_offset < start || candidate_end > end) {
        return false;
    }

    return ((page_offset - static_cast<uint32_t>(start)) % sizeof(Page)) == 0;
}

inline uint32_t crc32_update_zeros(uint32_t crc, uint64_t zero_len) {
    static constexpr size_t kZeroChunkSize = 4096;
    static const std::array<uint8_t, kZeroChunkSize> kZeroChunk{};

    uint32_t current = crc;
    uint64_t remaining = zero_len;
    while (remaining > 0) {
        const size_t chunk = static_cast<size_t>(std::min<uint64_t>(remaining, kZeroChunkSize));
        current = tachyon_crc32_update(current, kZeroChunk.data(), chunk);
        remaining -= chunk;
    }
    return current;
}

struct FileCrc32PageSpan {
    uint64_t file_offset = 0;
    const uint8_t* data_ptr = nullptr;
    uint32_t data_len = 0;
};

inline bool compute_file_crc32_snapshot(SharedMemoryManager& shm,
                                        const SuperBlock* sb,
                                        const FileMeta* meta,
                                        uint32_t* out_crc32,
                                        std::string* out_err_msg,
                                        bool* out_snapshot_complete = nullptr) {
    if (!sb || !meta || !out_crc32) {
        if (out_err_msg) *out_err_msg = "invalid arguments for compute_file_crc32_snapshot";
        return false;
    }

    if (out_snapshot_complete) {
        *out_snapshot_complete = true;
    }

    const uint64_t file_size = meta->file_size;
    if (file_size == 0) {
        *out_crc32 = kTachyonEmptyFileCrc32;
        return true;
    }
    if (sb->page_size == 0) {
        if (out_err_msg) *out_err_msg = "invalid page_size=0 in superblock";
        return false;
    }

    const uint64_t page_size = static_cast<uint64_t>(sb->page_size);
    std::vector<FileCrc32PageSpan> spans;
    spans.reserve(16);

    uint32_t current = meta->first_page_offset;
    size_t hop_count = 0;
    while (current != TachyonConfig::NULL_OFFSET) {
        if (++hop_count > static_cast<size_t>(sb->total_pages) + 1) {
            if (out_err_msg) *out_err_msg = "page chain loop detected while computing CRC32";
            return false;
        }
        if (!is_valid_page_offset_for_crc32(sb, current)) {
            if (out_err_msg) {
                *out_err_msg = "invalid page offset while computing CRC32: " + std::to_string(current);
            }
            return false;
        }

        Page* page = reinterpret_cast<Page*>(shm.get_ptr(current));
        const uint32_t clamped_len =
            std::min<uint32_t>(page->data_len, static_cast<uint32_t>(page_size));

        if (clamped_len > 0) {
            spans.push_back(FileCrc32PageSpan{
                .file_offset = page->file_offset,
                .data_ptr = static_cast<const uint8_t*>(shm.get_ptr(page->data_offset)),
                .data_len = clamped_len
            });
        }

        current = page->next_offset;
    }

    std::sort(
        spans.begin(),
        spans.end(),
        [](const FileCrc32PageSpan& a, const FileCrc32PageSpan& b) {
            return a.file_offset < b.file_offset;
        });

    const auto mark_snapshot_incomplete = [&](uint64_t gap_start, uint64_t gap_end) {
        if (out_snapshot_complete) {
            *out_snapshot_complete = false;
            *out_crc32 = kTachyonEmptyFileCrc32;
            if (out_err_msg) {
                *out_err_msg = "resident snapshot incomplete while computing CRC32: gap_start=" +
                               std::to_string(gap_start) + ", gap_end=" + std::to_string(gap_end);
            }
            return true;
        }
        return false;
    };

    uint64_t cursor = 0;
    uint32_t crc = tachyon_crc32_init();

    for (const auto& span : spans) {
        if (cursor >= file_size || span.file_offset >= file_size) {
            break;
        }

        if (span.file_offset > cursor) {
            if (mark_snapshot_incomplete(cursor, span.file_offset)) {
                return true;
            }
            crc = crc32_update_zeros(crc, span.file_offset - cursor);
            cursor = span.file_offset;
        }

        const uint64_t span_start = std::max<uint64_t>(cursor, span.file_offset);
        const uint64_t span_end = std::min<uint64_t>(
            file_size,
            span.file_offset +
                std::min<uint64_t>(
                    static_cast<uint64_t>(span.data_len),
                    std::numeric_limits<uint64_t>::max() - span.file_offset));

        if (span_end <= span_start) {
            continue;
        }

        const size_t src_offset = static_cast<size_t>(span_start - span.file_offset);
        const size_t copy_len = static_cast<size_t>(span_end - span_start);
        crc = tachyon_crc32_update(crc, span.data_ptr + src_offset, copy_len);
        cursor = span_end;
    }

    if (cursor < file_size) {
        if (mark_snapshot_incomplete(cursor, file_size)) {
            return true;
        }
        crc = crc32_update_zeros(crc, file_size - cursor);
    }

    *out_crc32 = tachyon_crc32_finalize(crc);
    return true;
}
