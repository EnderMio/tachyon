#include "worker/manifest_range_materialization.hpp"

#include <cstring>
#include <limits>

namespace tachyon::worker {

namespace {

void assign_error(std::string* error, const std::string& message) {
    if (error) {
        *error = message;
    }
}

bool checked_add_u64(uint64_t lhs, uint64_t rhs, uint64_t* out) {
    if (!out || lhs > std::numeric_limits<uint64_t>::max() - rhs) {
        return false;
    }
    *out = lhs + rhs;
    return true;
}

}  // namespace

bool materialize_local_visible_overlay(
    const std::vector<manifest_journal::ManifestReadSegment>& segments,
    uint64_t requested_offset,
    uint64_t requested_length,
    const PersistedBaseRangeReader& persisted_base_reader,
    const WalRangeReader& wal_reader,
    std::vector<char>* out_bytes,
    std::string* error) {
    if (!out_bytes) {
        assign_error(error, "manifest materialization output is null");
        return false;
    }
    out_bytes->clear();

    if (requested_length > static_cast<uint64_t>(std::numeric_limits<size_t>::max())) {
        assign_error(error, "manifest materialization range exceeds addressable memory");
        return false;
    }

    uint64_t requested_end = 0;
    if (!checked_add_u64(requested_offset, requested_length, &requested_end)) {
        assign_error(error, "manifest materialization requested range overflow");
        return false;
    }

    out_bytes->assign(static_cast<size_t>(requested_length), 0);
    uint64_t cursor = requested_offset;

    for (const auto& segment : segments) {
        if (segment.logical_length == 0) {
            continue;
        }
        if (segment.logical_offset != cursor) {
            assign_error(error, "manifest materialization segment coverage is not contiguous");
            out_bytes->clear();
            return false;
        }

        uint64_t segment_end = 0;
        if (!checked_add_u64(segment.logical_offset, segment.logical_length, &segment_end) ||
            segment.logical_offset < requested_offset ||
            segment_end > requested_end) {
            assign_error(error, "manifest materialization segment outside requested range");
            out_bytes->clear();
            return false;
        }

        const size_t dst_offset = static_cast<size_t>(segment.logical_offset - requested_offset);
        const size_t copy_len = static_cast<size_t>(segment.logical_length);

        if (segment.source == manifest_journal::ManifestReadSource::EXTENT) {
            if (!segment.payload) {
                assign_error(error, "manifest materialization extent segment has no payload");
                out_bytes->clear();
                return false;
            }
            if (segment.payload_offset > static_cast<uint64_t>(segment.payload->size()) ||
                segment.logical_length >
                    static_cast<uint64_t>(segment.payload->size()) - segment.payload_offset) {
                assign_error(error, "manifest materialization extent payload bounds invalid");
                out_bytes->clear();
                return false;
            }

            std::memcpy(out_bytes->data() + dst_offset,
                        segment.payload->data() + static_cast<size_t>(segment.payload_offset),
                        copy_len);
        } else if (segment.source == manifest_journal::ManifestReadSource::WAL) {
            if (!wal_reader) {
                assign_error(error, "manifest materialization needs WAL reader");
                out_bytes->clear();
                return false;
            }
            if (segment.wal_payload_length < segment.logical_length) {
                assign_error(error, "manifest materialization WAL payload length too small");
                out_bytes->clear();
                return false;
            }
            if (!wal_reader(segment, copy_len, out_bytes->data() + dst_offset, error)) {
                out_bytes->clear();
                return false;
            }
        } else if (segment.source == manifest_journal::ManifestReadSource::PERSISTED_BASE) {
            if (!persisted_base_reader) {
                assign_error(error, "manifest materialization needs persisted base reader");
                out_bytes->clear();
                return false;
            }
            if (!persisted_base_reader(segment.logical_offset,
                                       copy_len,
                                       out_bytes->data() + dst_offset,
                                       error)) {
                out_bytes->clear();
                return false;
            }
        } else if (segment.source == manifest_journal::ManifestReadSource::ZERO_FILL) {
            std::memset(out_bytes->data() + dst_offset, 0, copy_len);
        } else {
            assign_error(error, "manifest materialization observed unknown segment source");
            out_bytes->clear();
            return false;
        }

        cursor = segment_end;
    }

    if (cursor != requested_end) {
        assign_error(error, "manifest materialization did not cover requested range");
        out_bytes->clear();
        return false;
    }

    if (error) {
        error->clear();
    }
    return true;
}

bool materialize_local_visible_overlay(
    const std::vector<manifest_journal::ManifestReadSegment>& segments,
    uint64_t requested_offset,
    uint64_t requested_length,
    const PersistedBaseRangeReader& persisted_base_reader,
    std::vector<char>* out_bytes,
    std::string* error) {
    return materialize_local_visible_overlay(
        segments,
        requested_offset,
        requested_length,
        persisted_base_reader,
        nullptr,
        out_bytes,
        error);
}

bool materialize_visible_manifest_segments(
    const std::vector<manifest_journal::ManifestReadSegment>& segments,
    uint64_t requested_offset,
    uint64_t requested_length,
    const PersistedBaseRangeReader& persisted_base_reader,
    const WalRangeReader& wal_reader,
    std::vector<char>* out_bytes,
    std::string* error) {
    return materialize_local_visible_overlay(
        segments,
        requested_offset,
        requested_length,
        persisted_base_reader,
        wal_reader,
        out_bytes,
        error);
}

bool materialize_visible_manifest_segments(
    const std::vector<manifest_journal::ManifestReadSegment>& segments,
    uint64_t requested_offset,
    uint64_t requested_length,
    const PersistedBaseRangeReader& persisted_base_reader,
    std::vector<char>* out_bytes,
    std::string* error) {
    return materialize_visible_manifest_segments(
        segments,
        requested_offset,
        requested_length,
        persisted_base_reader,
        nullptr,
        out_bytes,
        error);
}

}  // namespace tachyon::worker
