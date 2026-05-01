#include "worker/manifest_journal.hpp"

#include <algorithm>
#include <cerrno>
#include <cstddef>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <limits>
#include <string>
#include <system_error>
#include <unordered_map>
#include <unordered_set>
#include <utility>
#include <vector>

#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>

#include "core/local_wal.hpp"
#include "worker/manifest_journal_format.hpp"

namespace tachyon::worker::manifest_journal {
namespace {

constexpr uint32_t kPublishedGenerationFlagPersistedBaseVisible = 1u << 0;
constexpr uint32_t kPublishedGenerationFlagVisibleExtentIdsAreDelta = 1u << 1;

void assign_error(std::string* error, const std::string& message) {
    if (error) {
        *error = message;
    }
}

std::string errno_message(const std::string& prefix) {
    return prefix + ": errno=" + std::to_string(errno);
}

bool checked_add_u64(uint64_t lhs, uint64_t rhs, uint64_t* out) {
    if (!out) {
        return false;
    }
    if (lhs > UINT64_MAX - rhs) {
        return false;
    }
    *out = lhs + rhs;
    return true;
}

uint32_t checksum_payload(const uint8_t* data, size_t size) {
    uint32_t value = 2166136261u;
    for (size_t i = 0; i < size; ++i) {
        value ^= static_cast<uint32_t>(data[i]);
        value *= 16777619u;
    }
    return value;
}

bool write_all(int fd, const void* data, size_t size, std::string* error) {
    const auto* bytes = static_cast<const uint8_t*>(data);
    size_t written = 0;
    while (written < size) {
        const ssize_t rc = ::write(fd, bytes + written, size - written);
        if (rc < 0) {
            if (errno == EINTR) {
                continue;
            }
            assign_error(error, errno_message("write failed"));
            return false;
        }
        if (rc == 0) {
            assign_error(error, "write failed: zero bytes written");
            return false;
        }
        written += static_cast<size_t>(rc);
    }
    return true;
}

bool read_all_at(int fd, uint64_t offset, void* out, size_t size, std::string* error) {
    auto* bytes = static_cast<uint8_t*>(out);
    size_t read_bytes = 0;
    while (read_bytes < size) {
        const ssize_t rc = ::pread(fd,
                                   bytes + read_bytes,
                                   size - read_bytes,
                                   static_cast<off_t>(offset + read_bytes));
        if (rc < 0) {
            if (errno == EINTR) {
                continue;
            }
            assign_error(error, errno_message("pread failed"));
            return false;
        }
        if (rc == 0) {
            assign_error(error, "pread failed: unexpected EOF");
            return false;
        }
        read_bytes += static_cast<size_t>(rc);
    }
    return true;
}

bool is_supported_file_format_version(uint16_t version) {
    return version == kManifestJournalFormatVersion ||
           version == kManifestJournalLegacyPayloadStoreFormatVersion;
}

bool validate_file_header(const ManifestJournalFileHeader& header, std::string* error) {
    if (header.magic != kManifestJournalFileMagic) {
        assign_error(error, "manifest journal file header magic mismatch");
        return false;
    }
    if (!is_supported_file_format_version(header.version)) {
        assign_error(error, "manifest journal file header version mismatch");
        return false;
    }
    if (header.header_bytes != sizeof(ManifestJournalFileHeader)) {
        assign_error(error, "manifest journal file header size mismatch");
        return false;
    }
    return true;
}

bool ensure_parent_directory(const std::filesystem::path& path, std::string* error) {
    if (!path.has_parent_path()) {
        return true;
    }

    std::error_code ec;
    std::filesystem::create_directories(path.parent_path(), ec);
    if (ec) {
        assign_error(error, "failed to create manifest journal directory: " + ec.message());
        return false;
    }
    return true;
}

bool load_or_init_file_header_for_append(int fd, std::string* error) {
    struct stat st {};
    if (::fstat(fd, &st) != 0) {
        assign_error(error, errno_message("fstat failed"));
        return false;
    }

    if (st.st_size == 0) {
        ManifestJournalFileHeader initial{};
        initial.magic = kManifestJournalFileMagic;
        initial.version = kManifestJournalFormatVersion;
        initial.header_bytes = sizeof(ManifestJournalFileHeader);
        if (!write_all(fd, &initial, sizeof(initial), error)) {
            return false;
        }
        return true;
    }

    if (st.st_size < static_cast<off_t>(sizeof(ManifestJournalFileHeader))) {
        assign_error(error, "manifest journal file is truncated before header");
        return false;
    }

    ManifestJournalFileHeader header{};
    if (!read_all_at(fd, 0, &header, sizeof(header), error)) {
        return false;
    }
    if (!validate_file_header(header, error)) {
        return false;
    }
    if (header.version != kManifestJournalFormatVersion) {
        assign_error(error, "manifest journal append requires current file format version");
        return false;
    }
    return true;
}

struct EncodedJournalRecord {
    ManifestJournalRecordType type{ManifestJournalRecordType::UNKNOWN};
    std::vector<uint8_t> payload;
};

bool append_records(const std::filesystem::path& journal_path,
                    const std::vector<EncodedJournalRecord>& records,
                    std::string* error) {
    if (records.empty()) {
        if (error) {
            error->clear();
        }
        return true;
    }
    for (const EncodedJournalRecord& record : records) {
        if (record.payload.size() > kManifestJournalMaxPayloadBytes) {
            assign_error(error, "manifest journal payload exceeds max size");
            return false;
        }
    }

    if (!ensure_parent_directory(journal_path, error)) {
        return false;
    }

    const int fd = ::open(journal_path.c_str(), O_CREAT | O_RDWR | O_CLOEXEC, 0644);
    if (fd < 0) {
        assign_error(error, errno_message("open manifest journal failed"));
        return false;
    }

    bool ok = false;
    do {
        if (!load_or_init_file_header_for_append(fd, error)) {
            break;
        }

        const off_t end_offset = ::lseek(fd, 0, SEEK_END);
        if (end_offset < 0) {
            assign_error(error, errno_message("lseek failed"));
            break;
        }

        uint64_t next_sequence = static_cast<uint64_t>(end_offset);
        bool wrote_all_records = true;
        for (const EncodedJournalRecord& record : records) {
            uint64_t total_record_bytes = sizeof(ManifestJournalRecordHeader);
            if (!checked_add_u64(total_record_bytes, record.payload.size(), &total_record_bytes) ||
                !checked_add_u64(total_record_bytes,
                                 sizeof(ManifestJournalRecordFooter),
                                 &total_record_bytes) ||
                total_record_bytes > UINT32_MAX) {
                assign_error(error, "manifest journal record size overflow");
                wrote_all_records = false;
                break;
            }

            ManifestJournalRecordHeader header{};
            header.magic = kManifestJournalRecordMagic;
            header.version = kManifestJournalFormatVersion;
            header.type = record.type;
            header.payload_bytes = static_cast<uint32_t>(record.payload.size());
            header.payload_checksum = checksum_payload(record.payload.data(), record.payload.size());
            header.sequence = next_sequence;

            ManifestJournalRecordFooter footer{};
            footer.magic = kManifestJournalRecordFooterMagic;
            footer.record_bytes = static_cast<uint32_t>(total_record_bytes);

            if (!write_all(fd, &header, sizeof(header), error)) {
                wrote_all_records = false;
                break;
            }
            if (!record.payload.empty() &&
                !write_all(fd, record.payload.data(), record.payload.size(), error)) {
                wrote_all_records = false;
                break;
            }
            if (!write_all(fd, &footer, sizeof(footer), error)) {
                wrote_all_records = false;
                break;
            }
            next_sequence += total_record_bytes;
        }
        if (!wrote_all_records) {
            break;
        }

        if (::fsync(fd) != 0) {
            assign_error(error, errno_message("fsync manifest journal failed"));
            break;
        }
        ok = true;
    } while (false);

    if (::close(fd) != 0 && ok) {
        assign_error(error, errno_message("close manifest journal failed"));
        return false;
    }

    return ok;
}

bool encode_published_generation_payload(const ManifestPublishedGenerationRecord& record,
                                         std::vector<uint8_t>* payload,
                                         std::string* error) {
    if (!payload) {
        assign_error(error, "payload output is null");
        return false;
    }

    if (record.visible_extent_ids.size() > UINT32_MAX ||
        record.retired_extent_ids.size() > UINT32_MAX) {
        assign_error(error, "manifest journal generation extent count overflow");
        return false;
    }

    ManifestJournalPublishedGenerationPrefix prefix{};
    prefix.meta_offset = record.meta_offset;
    prefix.reserved0 = 0;
    if (record.persisted_base_visible) {
        prefix.reserved0 |= kPublishedGenerationFlagPersistedBaseVisible;
    }
    if (record.visible_extent_ids_are_delta) {
        prefix.reserved0 |= kPublishedGenerationFlagVisibleExtentIdsAreDelta;
    }
    prefix.generation = record.generation;
    prefix.visible_file_size = record.visible_file_size;
    prefix.visible_extent_count = static_cast<uint32_t>(record.visible_extent_ids.size());
    prefix.retired_extent_count = static_cast<uint32_t>(record.retired_extent_ids.size());

    uint64_t total_bytes = sizeof(prefix);
    if (!checked_add_u64(total_bytes,
                         static_cast<uint64_t>(prefix.visible_extent_count) * sizeof(uint64_t),
                         &total_bytes) ||
        !checked_add_u64(total_bytes,
                         static_cast<uint64_t>(prefix.retired_extent_count) * sizeof(uint64_t),
                         &total_bytes) ||
        total_bytes > kManifestJournalMaxPayloadBytes) {
        assign_error(error, "manifest journal generation payload size overflow");
        return false;
    }

    payload->assign(static_cast<size_t>(total_bytes), 0);
    std::memcpy(payload->data(), &prefix, sizeof(prefix));

    size_t cursor = sizeof(prefix);
    if (!record.visible_extent_ids.empty()) {
        const size_t bytes = record.visible_extent_ids.size() * sizeof(uint64_t);
        std::memcpy(payload->data() + cursor, record.visible_extent_ids.data(), bytes);
        cursor += bytes;
    }
    if (!record.retired_extent_ids.empty()) {
        const size_t bytes = record.retired_extent_ids.size() * sizeof(uint64_t);
        std::memcpy(payload->data() + cursor, record.retired_extent_ids.data(), bytes);
    }

    return true;
}

bool decode_published_generation_payload(const std::vector<uint8_t>& payload,
                                         ManifestJournalPublishedGenerationPrefix* prefix,
                                         bool* persisted_base_visible,
                                         bool* visible_extent_ids_are_delta,
                                         std::vector<uint64_t>* visible_extent_ids,
                                         std::vector<uint64_t>* retired_extent_ids,
                                         std::string* error) {
    if (!prefix || !persisted_base_visible || !visible_extent_ids_are_delta ||
        !visible_extent_ids || !retired_extent_ids) {
        assign_error(error, "published generation decode output is null");
        return false;
    }

    if (payload.size() < sizeof(ManifestJournalPublishedGenerationPrefix)) {
        assign_error(error, "manifest journal generation payload truncated");
        return false;
    }

    std::memcpy(prefix, payload.data(), sizeof(ManifestJournalPublishedGenerationPrefix));

    uint64_t expected_bytes = sizeof(ManifestJournalPublishedGenerationPrefix);
    if (!checked_add_u64(expected_bytes,
                         static_cast<uint64_t>(prefix->visible_extent_count) * sizeof(uint64_t),
                         &expected_bytes) ||
        !checked_add_u64(expected_bytes,
                         static_cast<uint64_t>(prefix->retired_extent_count) * sizeof(uint64_t),
                         &expected_bytes)) {
        assign_error(error, "manifest journal generation payload overflow");
        return false;
    }

    if (expected_bytes != payload.size()) {
        assign_error(error, "manifest journal generation payload size mismatch");
        return false;
    }

    visible_extent_ids->assign(prefix->visible_extent_count, 0);
    retired_extent_ids->assign(prefix->retired_extent_count, 0);

    size_t cursor = sizeof(ManifestJournalPublishedGenerationPrefix);
    if (!visible_extent_ids->empty()) {
        const size_t bytes = visible_extent_ids->size() * sizeof(uint64_t);
        std::memcpy(visible_extent_ids->data(), payload.data() + cursor, bytes);
        cursor += bytes;
    }
    if (!retired_extent_ids->empty()) {
        const size_t bytes = retired_extent_ids->size() * sizeof(uint64_t);
        std::memcpy(retired_extent_ids->data(), payload.data() + cursor, bytes);
    }

    *persisted_base_visible =
        (prefix->reserved0 & kPublishedGenerationFlagPersistedBaseVisible) != 0;
    *visible_extent_ids_are_delta =
        (prefix->reserved0 & kPublishedGenerationFlagVisibleExtentIdsAreDelta) != 0;

    return true;
}

bool extent_range_bounds(const PublishedExtentRecord& extent,
                         uint64_t* out_start,
                         uint64_t* out_end,
                         std::string* error) {
    if (!out_start || !out_end) {
        assign_error(error, "manifest extent range output is null");
        return false;
    }

    *out_start = extent.logical_offset;
    if (!checked_add_u64(extent.logical_offset, extent.logical_length, out_end)) {
        assign_error(error, "manifest extent range overflow");
        return false;
    }
    return true;
}

bool can_merge_read_segments(const ManifestReadSegment& previous,
                             const ManifestReadSegment& current) {
    if (previous.source != current.source) {
        return false;
    }

    uint64_t previous_end = 0;
    if (!checked_add_u64(previous.logical_offset, previous.logical_length, &previous_end)) {
        return false;
    }
    if (previous_end != current.logical_offset) {
        return false;
    }

    if (previous.source == ManifestReadSource::PERSISTED_BASE ||
        previous.source == ManifestReadSource::ZERO_FILL) {
        return true;
    }

    if (previous.extent.extent_id != current.extent.extent_id) {
        return false;
    }
    if (previous.payload != current.payload) {
        return false;
    }

    uint64_t previous_payload_end = 0;
    if (!checked_add_u64(previous.payload_offset, previous.logical_length, &previous_payload_end)) {
        return false;
    }
    return previous_payload_end == current.payload_offset;
}

bool append_or_merge_segment(const ManifestReadSegment& segment,
                             std::vector<ManifestReadSegment>* out_segments,
                             std::string* error) {
    if (!out_segments) {
        assign_error(error, "manifest read segment output is null");
        return false;
    }
    if (segment.logical_length == 0) {
        return true;
    }

    if (!out_segments->empty() && can_merge_read_segments(out_segments->back(), segment)) {
        uint64_t merged_length = 0;
        if (!checked_add_u64(out_segments->back().logical_length, segment.logical_length, &merged_length)) {
            assign_error(error, "manifest read segment merge length overflow");
            return false;
        }
        out_segments->back().logical_length = merged_length;
        return true;
    }

    out_segments->push_back(segment);
    return true;
}

uint64_t sum_visible_extent_bytes(const std::vector<ManifestVisibleExtent>& extents) {
    uint64_t total = 0;
    for (const ManifestVisibleExtent& extent : extents) {
        if (!checked_add_u64(total, extent.extent.logical_length, &total)) {
            return std::numeric_limits<uint64_t>::max();
        }
    }
    return total;
}

ManifestJournalLoadResult corrupted_result(const std::string& message) {
    ManifestJournalLoadResult result{};
    result.status = ManifestJournalLoadStatus::CORRUPTED;
    result.message = message;
    return result;
}

ManifestJournalLoadResult io_error_result(const std::string& message) {
    ManifestJournalLoadResult result{};
    result.status = ManifestJournalLoadStatus::IO_ERROR;
    result.message = message;
    return result;
}

bool default_budget_validator(const ManifestStageBudgetReservation& reservation, std::string* error) {
    if (reservation.validated_bytes > reservation.reserved_bytes) {
        assign_error(error, "manifest publish validated bytes exceed reserved bytes");
        return false;
    }
    if (reservation.staged_extent_count > reservation.reserved_extent_count) {
        assign_error(error, "manifest publish staged extent count exceeds reservation");
        return false;
    }
    return true;
}

bool checked_add_extent_bytes(uint64_t current,
                              const ImmutableExtentView& extent,
                              uint64_t* out_total,
                              std::string* error) {
    if (!checked_add_u64(current, extent.record.logical_length, out_total)) {
        assign_error(error, "manifest publish staged byte count overflow");
        return false;
    }
    return true;
}

ManifestVisibleExtent build_visible_extent(const ImmutableExtentView& staged,
                                           const ManifestGenerationId& generation) {
    ManifestVisibleExtent visible{};
    visible.extent.extent_id = staged.record.extent_id;
    visible.extent.generation = generation;
    visible.extent.logical_offset = staged.record.logical_offset;
    visible.extent.logical_length = staged.record.logical_length;
    visible.extent.storage_offset = staged.record.storage_offset;
    visible.extent.storage_length = staged.record.storage_length;
    visible.durable_payload_offset = staged.record.durable_payload_offset;
    visible.durable_payload_length = staged.record.durable_payload_length;
    visible.source = normalize_manifest_extent_source(staged.record.source);
    visible.source_offset = staged.record.source_offset;
    visible.source_length = staged.record.source_length;
    visible.wal_tx_id = staged.record.wal_tx_id;
    visible.wal_record_offset = staged.record.wal_record_offset;
    visible.wal_payload_offset = staged.record.wal_payload_offset;
    visible.wal_payload_length = staged.record.wal_payload_length;
    visible.write_epoch = staged.record.write_epoch;
    visible.payload_offset = staged.payload_offset;
    visible.payload = staged.payload;
    return visible;
}

bool build_sorted_staged_ranges(const std::vector<ImmutableExtentView>& staged_extents,
                                std::vector<std::pair<uint64_t, uint64_t>>* out_ranges,
                                std::string* error) {
    if (!out_ranges) {
        assign_error(error, "manifest publish staged range output is null");
        return false;
    }
    out_ranges->clear();
    out_ranges->reserve(staged_extents.size());
    for (const ImmutableExtentView& staged : staged_extents) {
        if (staged.record.logical_length == 0) {
            continue;
        }
        uint64_t staged_end = 0;
        if (!checked_add_u64(staged.record.logical_offset,
                             staged.record.logical_length,
                             &staged_end)) {
            assign_error(error, "manifest publish staged range overflow");
            return false;
        }
        out_ranges->emplace_back(staged.record.logical_offset, staged_end);
    }
    std::sort(out_ranges->begin(), out_ranges->end());
    return true;
}

bool extent_fully_covered_by_ranges(
    const PublishedExtentRecord& extent,
    const std::vector<std::pair<uint64_t, uint64_t>>& staged_ranges,
    bool* out_covered,
    std::string* error) {
    if (!out_covered) {
        assign_error(error, "manifest publish covered output is null");
        return false;
    }
    *out_covered = false;
    if (extent.logical_length == 0) {
        *out_covered = true;
        return true;
    }

    uint64_t extent_start = 0;
    uint64_t extent_end = 0;
    if (!extent_range_bounds(extent, &extent_start, &extent_end, error)) {
        return false;
    }

    uint64_t covered_until = extent_start;
    auto it = std::upper_bound(
        staged_ranges.begin(),
        staged_ranges.end(),
        std::make_pair(extent_start, std::numeric_limits<uint64_t>::max()));
    if (it != staged_ranges.begin()) {
        --it;
    }
    while (it != staged_ranges.end() && it->second <= covered_until) {
        ++it;
    }

    for (; it != staged_ranges.end() && it->first <= covered_until; ++it) {
        covered_until = std::max<uint64_t>(covered_until, std::min<uint64_t>(extent_end, it->second));
        if (covered_until >= extent_end) {
            *out_covered = true;
            return true;
        }
    }
    return true;
}

}

bool resolve_read_segments_for_visible_manifest(const ManifestVisibleHead& visible_head,
                                                uint64_t logical_offset,
                                                uint64_t logical_length,
                                                std::vector<ManifestReadSegment>* out_segments,
                                                std::string* error) {
    if (!out_segments) {
        assign_error(error, "manifest read segment output is null");
        return false;
    }
    out_segments->clear();

    if (logical_length == 0) {
        return true;
    }
    if (!visible_head.has_visible_generation) {
        assign_error(error, "manifest read requires a visible generation");
        return false;
    }

    uint64_t requested_end = 0;
    if (!checked_add_u64(logical_offset, logical_length, &requested_end)) {
        assign_error(error, "manifest read logical range overflow");
        return false;
    }
    if (logical_offset >= visible_head.visible_file_size) {
        return true;
    }

    const uint64_t clamped_end = std::min<uint64_t>(requested_end, visible_head.visible_file_size);
    if (clamped_end <= logical_offset) {
        return true;
    }

    std::vector<uint64_t> boundaries;
    boundaries.reserve(2 + visible_head.visible_extents.size() * 2);
    boundaries.push_back(logical_offset);
    boundaries.push_back(clamped_end);

    for (const ManifestVisibleExtent& extent : visible_head.visible_extents) {
        if (extent.extent.logical_length == 0) {
            continue;
        }

        uint64_t extent_start = 0;
        uint64_t extent_end = 0;
        if (!extent_range_bounds(extent.extent, &extent_start, &extent_end, error)) {
            return false;
        }

        const uint64_t overlap_start = std::max<uint64_t>(logical_offset, extent_start);
        const uint64_t overlap_end = std::min<uint64_t>(clamped_end, extent_end);
        if (overlap_start < overlap_end) {
            boundaries.push_back(overlap_start);
            boundaries.push_back(overlap_end);
        }
    }

    std::sort(boundaries.begin(), boundaries.end());
    boundaries.erase(std::unique(boundaries.begin(), boundaries.end()), boundaries.end());
    if (boundaries.size() < 2) {
        return true;
    }

    for (size_t idx = 0; idx + 1 < boundaries.size(); ++idx) {
        const uint64_t segment_start = boundaries[idx];
        const uint64_t segment_end = boundaries[idx + 1];
        if (segment_end <= segment_start) {
            continue;
        }

        const ManifestVisibleExtent* selected_extent = nullptr;
        for (const ManifestVisibleExtent& candidate : visible_head.visible_extents) {
            if (candidate.extent.logical_length == 0) {
                continue;
            }

            uint64_t candidate_start = 0;
            uint64_t candidate_end = 0;
            if (!extent_range_bounds(candidate.extent, &candidate_start, &candidate_end, error)) {
                return false;
            }

            if (segment_start < candidate_start || segment_start >= candidate_end) {
                continue;
            }

            if (!selected_extent ||
                candidate.extent.generation.generation >
                    selected_extent->extent.generation.generation ||
                (candidate.extent.generation.generation ==
                     selected_extent->extent.generation.generation &&
                 candidate.extent.extent_id > selected_extent->extent.extent_id)) {
                selected_extent = &candidate;
            }
        }

        ManifestReadSegment segment{};
        segment.logical_offset = segment_start;
        segment.logical_length = segment_end - segment_start;

        if (selected_extent) {
            const ManifestExtentSource selected_source =
                normalize_manifest_extent_source(selected_extent->source);
            if (selected_source == ManifestExtentSource::PAYLOAD_STORE &&
                !selected_extent->payload) {
                assign_error(
                    error,
                    "manifest read selected extent has no immutable payload");
                return false;
            }

            segment.source = selected_source == ManifestExtentSource::WAL
                ? ManifestReadSource::WAL
                : ManifestReadSource::PAYLOAD_STORE;
            segment.extent = selected_extent->extent;
            segment.extent_source = selected_source;
            segment.source_offset = selected_extent->source_offset;
            segment.source_length = selected_extent->source_length;
            segment.wal_tx_id = selected_extent->wal_tx_id;
            segment.wal_record_offset = selected_extent->wal_record_offset;
            segment.write_epoch = selected_extent->write_epoch;
            segment.payload = selected_extent->payload;

            const uint64_t logical_delta = segment_start - selected_extent->extent.logical_offset;
            if (!checked_add_u64(selected_extent->wal_payload_offset,
                                 logical_delta,
                                 &segment.wal_payload_offset)) {
                assign_error(error, "manifest read WAL payload offset overflow");
                return false;
            }
            segment.wal_payload_length = segment.logical_length;
            if (!checked_add_u64(selected_extent->payload_offset,
                                 logical_delta,
                                 &segment.payload_offset)) {
                assign_error(error, "manifest read payload offset overflow");
                return false;
            }

            if (selected_source == ManifestExtentSource::PAYLOAD_STORE) {
                const uint64_t payload_size = static_cast<uint64_t>(segment.payload->size());
                uint64_t payload_end = 0;
                if (!checked_add_u64(segment.payload_offset,
                                     segment.logical_length,
                                     &payload_end) ||
                    payload_end > payload_size) {
                    assign_error(error, "manifest read payload bounds exceeded");
                    return false;
                }
            }
        } else {
            segment.source = visible_head.persisted_base_visible
                ? ManifestReadSource::PERSISTED_BASE
                : ManifestReadSource::ZERO_FILL;
        }

        if (!append_or_merge_segment(segment, out_segments, error)) {
            return false;
        }
    }

    return true;
}

bool validate_manifest_recovery_wal_references(
    const ManifestJournalRecoveryState& recovery_state,
    const std::filesystem::path& wal_path,
    const ManifestRecoveryFileIdResolver& file_id_resolver,
    std::string* error) {
    if (error) {
        error->clear();
    }
    if (!file_id_resolver) {
        assign_error(error, "manifest WAL recovery validation needs a file id resolver");
        return false;
    }

    std::vector<tachyon::core::local_wal::DurableRangeRef> refs;
    const auto load_result =
        tachyon::core::local_wal::load_durable_range_refs(wal_path, &refs);
    if (load_result.status != tachyon::core::local_wal::LoadStatus::OK) {
        assign_error(
            error,
            "manifest WAL recovery validation failed to load WAL refs path=" +
                wal_path.string() +
                " status=" + std::to_string(static_cast<uint32_t>(load_result.status)) +
                " detail=" + load_result.message);
        return false;
    }

    struct WalRefKey {
        uint32_t file_id{0};
        uint64_t tx_id{0};
        uint64_t wal_record_offset{0};
        uint64_t wal_payload_offset{0};
        uint64_t wal_payload_length{0};
        uint64_t logical_offset{0};
        uint64_t logical_length{0};
        uint32_t write_epoch{0};

        bool operator==(const WalRefKey& other) const {
            return file_id == other.file_id &&
                   tx_id == other.tx_id &&
                   wal_record_offset == other.wal_record_offset &&
                   wal_payload_offset == other.wal_payload_offset &&
                   wal_payload_length == other.wal_payload_length &&
                   logical_offset == other.logical_offset &&
                   logical_length == other.logical_length &&
                   write_epoch == other.write_epoch;
        }
    };
    struct WalRefKeyHash {
        size_t operator()(const WalRefKey& key) const {
            size_t value = static_cast<size_t>(key.file_id);
            auto mix = [&value](uint64_t part) {
                value ^= static_cast<size_t>(
                    part + 0x9e3779b97f4a7c15ULL +
                    (static_cast<uint64_t>(value) << 6U) +
                    (static_cast<uint64_t>(value) >> 2U));
            };
            mix(key.tx_id);
            mix(key.wal_record_offset);
            mix(key.wal_payload_offset);
            mix(key.wal_payload_length);
            mix(key.logical_offset);
            mix(key.logical_length);
            mix(key.write_epoch);
            return value;
        }
    };

    std::unordered_set<WalRefKey, WalRefKeyHash> ref_keys;
    ref_keys.reserve(refs.size());
    for (const auto& ref : refs) {
        ref_keys.insert(WalRefKey{
            .file_id = ref.file_id,
            .tx_id = ref.tx_id,
            .wal_record_offset = ref.wal_record_offset,
            .wal_payload_offset = ref.wal_payload_offset,
            .wal_payload_length = ref.wal_payload_length,
            .logical_offset = ref.logical_offset,
            .logical_length = ref.logical_length,
            .write_epoch = ref.write_epoch,
        });
    }

    for (const auto& entry : recovery_state.visible_heads_by_meta_offset) {
        const uint32_t meta_offset = entry.first;
        const ManifestRecoveredFileState& recovered_head = entry.second;
        for (const ManifestStagedExtentRecord& extent : recovered_head.visible_extents) {
            if (normalize_manifest_extent_source(extent.source) != ManifestExtentSource::WAL) {
                continue;
            }
            if (extent.logical_length == 0 ||
                extent.wal_payload_length != extent.logical_length) {
                assign_error(
                    error,
                    "manifest WAL recovery validation found invalid WAL extent length"
                    " meta_offset=" + std::to_string(meta_offset) +
                        " extent_id=" + std::to_string(extent.extent_id));
                return false;
            }

            uint32_t file_id = 0;
            std::string resolver_error;
            if (!file_id_resolver(meta_offset, &file_id, &resolver_error)) {
                assign_error(
                    error,
                    "manifest WAL recovery validation could not resolve file id"
                    " meta_offset=" + std::to_string(meta_offset) +
                        " extent_id=" + std::to_string(extent.extent_id) +
                        " detail=" + resolver_error);
                return false;
            }

            const WalRefKey expected{
                .file_id = file_id,
                .tx_id = extent.wal_tx_id,
                .wal_record_offset = extent.wal_record_offset,
                .wal_payload_offset = extent.wal_payload_offset,
                .wal_payload_length = extent.wal_payload_length,
                .logical_offset = extent.logical_offset,
                .logical_length = extent.logical_length,
                .write_epoch = extent.write_epoch,
            };
            if (ref_keys.find(expected) == ref_keys.end()) {
                assign_error(
                    error,
                    "manifest WAL recovery validation missing WAL ref"
                    " meta_offset=" + std::to_string(meta_offset) +
                        " file_id=" + std::to_string(file_id) +
                        " extent_id=" + std::to_string(extent.extent_id) +
                        " tx_id=" + std::to_string(extent.wal_tx_id) +
                        " logical_offset=" + std::to_string(extent.logical_offset) +
                        " logical_length=" + std::to_string(extent.logical_length) +
                        " write_epoch=" + std::to_string(extent.write_epoch) +
                        " wal_record_offset=" + std::to_string(extent.wal_record_offset) +
                        " wal_payload_offset=" + std::to_string(extent.wal_payload_offset) +
                        " wal_payload_length=" + std::to_string(extent.wal_payload_length));
                return false;
            }
        }
    }
    return true;
}

std::filesystem::path default_manifest_journal_path(const std::string& shm_name) {
    const char* override_path = std::getenv("TACHYON_MANIFEST_JOURNAL_PATH");
    if (override_path && override_path[0] != '\0') {
        return std::filesystem::path(override_path);
    }

    std::string sanitized = shm_name;
    if (sanitized.empty()) {
        sanitized = "tachyon_shm_pool";
    }
    for (char& ch : sanitized) {
        const bool is_digit = ch >= '0' && ch <= '9';
        const bool is_lower = ch >= 'a' && ch <= 'z';
        const bool is_upper = ch >= 'A' && ch <= 'Z';
        if (!is_digit && !is_lower && !is_upper && ch != '_' && ch != '-') {
            ch = '_';
        }
    }
    return std::filesystem::path("/var/tmp") / ("tachyon_manifest_journal_" + sanitized + ".bin");
}

bool encode_staged_extent_payload(const ManifestStagedExtentRecord& record,
                                  std::vector<uint8_t>* encoded,
                                  std::string* error) {
    if (!encoded) {
        assign_error(error, "manifest staged extent payload output is null");
        return false;
    }
    ManifestJournalStagedExtentPayload payload{};
    payload.extent_id = record.extent_id;
    payload.logical_offset = record.logical_offset;
    payload.logical_length = record.logical_length;
    payload.storage_offset = record.storage_offset;
    payload.storage_length = record.storage_length;
    payload.durable_payload_offset = record.durable_payload_offset;
    payload.durable_payload_length = record.durable_payload_length;
    payload.source = static_cast<uint16_t>(normalize_manifest_extent_source(record.source));
    payload.reserved0 = 0;
    payload.write_epoch = record.write_epoch;
    payload.source_offset = record.source_offset;
    payload.source_length = record.source_length;
    payload.wal_tx_id = record.wal_tx_id;
    payload.wal_record_offset = record.wal_record_offset;
    payload.wal_payload_offset = record.wal_payload_offset;
    payload.wal_payload_length = record.wal_payload_length;

    encoded->assign(sizeof(payload), 0);
    std::memcpy(encoded->data(), &payload, sizeof(payload));
    return true;
}

bool decode_staged_extent_payload(const std::vector<uint8_t>& payload,
                                  ManifestStagedExtentRecord* out_record,
                                  std::string* error) {
    if (!out_record) {
        assign_error(error, "manifest staged extent decode output is null");
        return false;
    }
    if (payload.size() == sizeof(ManifestJournalLegacyStagedExtentPayload)) {
        ManifestJournalLegacyStagedExtentPayload legacy{};
        std::memcpy(&legacy, payload.data(), sizeof(legacy));
        ManifestStagedExtentRecord staged{};
        staged.extent_id = legacy.extent_id;
        staged.logical_offset = legacy.logical_offset;
        staged.logical_length = legacy.logical_length;
        staged.storage_offset = legacy.storage_offset;
        staged.storage_length = legacy.storage_length;
        staged.durable_payload_offset = legacy.durable_payload_offset;
        staged.durable_payload_length = legacy.durable_payload_length;
        staged.source = ManifestExtentSource::PAYLOAD_STORE;
        staged.source_offset = legacy.durable_payload_offset;
        staged.source_length = legacy.durable_payload_length;
        *out_record = staged;
        return true;
    }
    if (payload.size() != sizeof(ManifestJournalStagedExtentPayload)) {
        assign_error(error, "staged extent payload size mismatch");
        return false;
    }

    ManifestJournalStagedExtentPayload staged_payload{};
    std::memcpy(&staged_payload, payload.data(), sizeof(staged_payload));
    if (staged_payload.reserved0 != 0) {
        assign_error(error, "staged extent reserved field is non-zero");
        return false;
    }

    const auto source = static_cast<ManifestExtentSource>(staged_payload.source);
    if (source != ManifestExtentSource::PAYLOAD_STORE &&
        source != ManifestExtentSource::WAL &&
        source != ManifestExtentSource::PERSISTED_BASE &&
        source != ManifestExtentSource::ZERO_FILL) {
        assign_error(error, "staged extent source is invalid");
        return false;
    }

    ManifestStagedExtentRecord staged{};
    staged.extent_id = staged_payload.extent_id;
    staged.logical_offset = staged_payload.logical_offset;
    staged.logical_length = staged_payload.logical_length;
    staged.storage_offset = staged_payload.storage_offset;
    staged.storage_length = staged_payload.storage_length;
    staged.durable_payload_offset = staged_payload.durable_payload_offset;
    staged.durable_payload_length = staged_payload.durable_payload_length;
    staged.source = source;
    staged.source_offset = staged_payload.source_offset;
    staged.source_length = staged_payload.source_length;
    staged.wal_tx_id = staged_payload.wal_tx_id;
    staged.wal_record_offset = staged_payload.wal_record_offset;
    staged.wal_payload_offset = staged_payload.wal_payload_offset;
    staged.wal_payload_length = staged_payload.wal_payload_length;
    staged.write_epoch = staged_payload.write_epoch;
    *out_record = staged;
    return true;
}

bool append_manifest_staged_extent(const std::filesystem::path& journal_path,
                                   const ManifestStagedExtentRecord& record,
                                   std::string* error) {
    return append_manifest_staged_extents(journal_path, {record}, error);
}

bool append_manifest_staged_extents(const std::filesystem::path& journal_path,
                                    const std::vector<ManifestStagedExtentRecord>& records,
                                    std::string* error) {
    std::vector<EncodedJournalRecord> encoded_records;
    encoded_records.reserve(records.size());
    for (const ManifestStagedExtentRecord& record : records) {
        std::vector<uint8_t> encoded;
        if (!encode_staged_extent_payload(record, &encoded, error)) {
            return false;
        }
        encoded_records.push_back(
            EncodedJournalRecord{ManifestJournalRecordType::STAGED_EXTENT, std::move(encoded)});
    }
    return append_records(journal_path, encoded_records, error);
}

bool append_manifest_published_generation(const std::filesystem::path& journal_path,
                                          const ManifestPublishedGenerationRecord& record,
                                          std::string* error) {
    std::vector<uint8_t> payload;
    if (!encode_published_generation_payload(record, &payload, error)) {
        return false;
    }
    std::vector<EncodedJournalRecord> records;
    records.reserve(record.staged_extent_records.size() + 1);
    for (const ManifestStagedExtentRecord& staged_record : record.staged_extent_records) {
        std::vector<uint8_t> staged_payload;
        if (!encode_staged_extent_payload(staged_record, &staged_payload, error)) {
            return false;
        }
        records.push_back(EncodedJournalRecord{
            ManifestJournalRecordType::STAGED_EXTENT,
            std::move(staged_payload),
        });
    }
    records.push_back(EncodedJournalRecord{
        ManifestJournalRecordType::PUBLISHED_GENERATION,
        std::move(payload),
    });
    return append_records(journal_path, records, error);
}

ManifestJournalLoadResult load_manifest_recovery_state(const std::filesystem::path& journal_path,
                                                       ManifestJournalRecoveryState* out_state) {
    if (!out_state) {
        return io_error_result("manifest journal recovery output is null");
    }
    *out_state = ManifestJournalRecoveryState{};

    const int fd = ::open(journal_path.c_str(), O_RDONLY | O_CLOEXEC);
    if (fd < 0) {
        if (errno == ENOENT) {
            return ManifestJournalLoadResult{};
        }
        return io_error_result(errno_message("open manifest journal for recovery failed"));
    }

    ManifestJournalLoadResult result{};

    do {
        struct stat st {};
        if (::fstat(fd, &st) != 0) {
            result = io_error_result(errno_message("fstat manifest journal for recovery failed"));
            break;
        }

        const uint64_t file_size = static_cast<uint64_t>(st.st_size);
        if (file_size == 0) {
            break;
        }
        if (file_size < sizeof(ManifestJournalFileHeader)) {
            result = corrupted_result("manifest journal truncated before header");
            break;
        }

        std::string read_error;
        ManifestJournalFileHeader file_header{};
        if (!read_all_at(fd, 0, &file_header, sizeof(file_header), &read_error)) {
            result = io_error_result(read_error);
            break;
        }
        if (!validate_file_header(file_header, &read_error)) {
            result = corrupted_result(read_error);
            break;
        }
        if (file_size < file_header.header_bytes) {
            result = corrupted_result("manifest journal file shorter than declared header size");
            break;
        }

        uint64_t offset = file_header.header_bytes;
        std::unordered_map<uint64_t, ManifestStagedExtentRecord> staged_extents;

        while (offset < file_size) {
            const uint64_t remaining = file_size - offset;
            if (remaining < sizeof(ManifestJournalRecordHeader)) {
                result.ignored_torn_tail = true;
                break;
            }

            ManifestJournalRecordHeader record_header{};
            if (!read_all_at(fd, offset, &record_header, sizeof(record_header), &read_error)) {
                result = io_error_result(read_error);
                break;
            }

            if (record_header.magic != kManifestJournalRecordMagic) {
                result = corrupted_result("manifest journal record magic mismatch");
                break;
            }
            if (!is_supported_file_format_version(record_header.version)) {
                result = corrupted_result("manifest journal record version mismatch");
                break;
            }
            if (record_header.type == ManifestJournalRecordType::UNKNOWN) {
                result = corrupted_result("manifest journal record type is UNKNOWN");
                break;
            }
            if (record_header.payload_bytes > kManifestJournalMaxPayloadBytes) {
                result = corrupted_result("manifest journal record payload exceeds max size");
                break;
            }

            uint64_t total_record_bytes = sizeof(ManifestJournalRecordHeader);
            if (!checked_add_u64(total_record_bytes,
                                 static_cast<uint64_t>(record_header.payload_bytes),
                                 &total_record_bytes) ||
                !checked_add_u64(total_record_bytes,
                                 sizeof(ManifestJournalRecordFooter),
                                 &total_record_bytes)) {
                result = corrupted_result("manifest journal record size overflow");
                break;
            }

            if (remaining < total_record_bytes) {
                result.ignored_torn_tail = true;
                break;
            }

            std::vector<uint8_t> payload(record_header.payload_bytes);
            if (!payload.empty() &&
                !read_all_at(fd,
                             offset + sizeof(ManifestJournalRecordHeader),
                             payload.data(),
                             payload.size(),
                             &read_error)) {
                result = io_error_result(read_error);
                break;
            }

            ManifestJournalRecordFooter footer{};
            if (!read_all_at(fd,
                             offset + sizeof(ManifestJournalRecordHeader) + record_header.payload_bytes,
                             &footer,
                             sizeof(footer),
                             &read_error)) {
                result = io_error_result(read_error);
                break;
            }

            if (footer.magic != kManifestJournalRecordFooterMagic) {
                result = corrupted_result("manifest journal record footer magic mismatch");
                break;
            }
            if (footer.record_bytes != total_record_bytes) {
                result = corrupted_result("manifest journal record footer size mismatch");
                break;
            }

            const uint32_t computed_checksum = checksum_payload(payload.data(), payload.size());
            if (computed_checksum != record_header.payload_checksum) {
                result = corrupted_result("manifest journal record payload checksum mismatch");
                break;
            }

            if (record_header.type == ManifestJournalRecordType::STAGED_EXTENT) {
                ManifestStagedExtentRecord staged{};
                if (!decode_staged_extent_payload(payload, &staged, &read_error)) {
                    result = corrupted_result(read_error);
                    break;
                }
                staged_extents[staged.extent_id] = staged;
                out_state->staged_extents_by_id[staged.extent_id] = staged;
            } else if (record_header.type == ManifestJournalRecordType::PUBLISHED_GENERATION) {
                ManifestJournalPublishedGenerationPrefix prefix{};
                bool persisted_base_visible = false;
                bool visible_extent_ids_are_delta = false;
                std::vector<uint64_t> visible_extent_ids;
                std::vector<uint64_t> retired_extent_ids;
                if (!decode_published_generation_payload(payload,
                                                         &prefix,
                                                         &persisted_base_visible,
                                                         &visible_extent_ids_are_delta,
                                                         &visible_extent_ids,
                                                         &retired_extent_ids,
                                                         &read_error)) {
                    result = corrupted_result(read_error);
                    break;
                }

                ManifestRecoveredFileState recovered_head{};
                if (visible_extent_ids_are_delta) {
                    const auto previous_it =
                        out_state->visible_heads_by_meta_offset.find(prefix.meta_offset);
                    if (previous_it != out_state->visible_heads_by_meta_offset.end()) {
                        recovered_head = previous_it->second;
                    }

                    if (!retired_extent_ids.empty()) {
                        std::unordered_set<uint64_t> retired_set(
                            retired_extent_ids.begin(),
                            retired_extent_ids.end());
                        auto& visible_extents = recovered_head.visible_extents;
                        visible_extents.erase(
                            std::remove_if(
                                visible_extents.begin(),
                                visible_extents.end(),
                                [&retired_set](const ManifestStagedExtentRecord& extent) {
                                    return retired_set.find(extent.extent_id) != retired_set.end();
                                }),
                            visible_extents.end());
                    }

                    for (uint64_t extent_id : visible_extent_ids) {
                        const auto it = staged_extents.find(extent_id);
                        if (it == staged_extents.end()) {
                            result = corrupted_result(
                                "published generation references unknown staged extent id=" +
                                std::to_string(extent_id));
                            break;
                        }
                        recovered_head.visible_extents.push_back(it->second);
                    }
                    if (result.status != ManifestJournalLoadStatus::OK) {
                        break;
                    }

                    recovered_head.visible_extent_ids.clear();
                    recovered_head.visible_extent_ids.reserve(recovered_head.visible_extents.size());
                    for (const ManifestStagedExtentRecord& extent : recovered_head.visible_extents) {
                        recovered_head.visible_extent_ids.push_back(extent.extent_id);
                    }
                } else {
                    recovered_head.visible_extent_ids = visible_extent_ids;
                    recovered_head.visible_extents.reserve(visible_extent_ids.size());

                    for (uint64_t extent_id : visible_extent_ids) {
                        const auto it = staged_extents.find(extent_id);
                        if (it == staged_extents.end()) {
                            result = corrupted_result(
                                "published generation references unknown staged extent id=" +
                                std::to_string(extent_id));
                            break;
                        }
                        recovered_head.visible_extents.push_back(it->second);
                    }
                }
                if (result.status != ManifestJournalLoadStatus::OK) {
                    break;
                }

                recovered_head.has_visible_generation = true;
                recovered_head.visible_generation = prefix.generation;
                recovered_head.visible_file_size = prefix.visible_file_size;
                recovered_head.persisted_base_visible = persisted_base_visible;
                recovered_head.retired_extent_ids = retired_extent_ids;

                out_state->visible_heads_by_meta_offset[prefix.meta_offset] = recovered_head;
                out_state->has_visible_generation = true;
                out_state->visible_generation = prefix.generation;
                out_state->visible_file_size = prefix.visible_file_size;
                out_state->persisted_base_visible = persisted_base_visible;
                out_state->visible_extent_ids = recovered_head.visible_extent_ids;
                out_state->retired_extent_ids = retired_extent_ids;
                out_state->visible_extents = recovered_head.visible_extents;

                out_state->published_generation_records_replayed++;
            } else {
                result = corrupted_result("unsupported manifest journal record type");
                break;
            }

            out_state->durable_records_replayed++;
            offset += total_record_bytes;
        }
    } while (false);

    if (::close(fd) != 0 && result.status == ManifestJournalLoadStatus::OK) {
        result = io_error_result(errno_message("close manifest journal after recovery failed"));
    }

    return result;
}

ManifestPublicationState::ManifestPublicationState(std::filesystem::path journal_path,
                                                   ImmutableExtentCatalog* catalog)
    : journal_path_(std::move(journal_path)),
      catalog_(catalog),
      budget_validator_(default_budget_validator),
      journal_appender_(append_manifest_published_generation) {}

bool ManifestPublicationState::seed_visible_head(const ManifestJournalRecoveryState& recovery_state,
                                                 std::string* error) {
    ManifestRecoveredFileState recovered_file{};
    recovered_file.has_visible_generation = recovery_state.has_visible_generation;
    recovered_file.visible_generation = recovery_state.visible_generation;
    recovered_file.visible_file_size = recovery_state.visible_file_size;
    recovered_file.persisted_base_visible = recovery_state.persisted_base_visible;
    recovered_file.visible_extent_ids = recovery_state.visible_extent_ids;
    recovered_file.retired_extent_ids = recovery_state.retired_extent_ids;
    recovered_file.visible_extents = recovery_state.visible_extents;
    return seed_visible_head(recovered_file, error);
}

bool ManifestPublicationState::seed_visible_head(const ManifestRecoveredFileState& recovery_state,
                                                 std::string* error) {
    visible_head_ = ManifestVisibleHead{};
    visible_generations_.clear();
    visible_head_.has_visible_generation = recovery_state.has_visible_generation;
    visible_head_.generation = recovery_state.visible_generation;
    visible_head_.visible_file_size = recovery_state.visible_file_size;
    visible_head_.persisted_base_visible = recovery_state.persisted_base_visible;
    visible_head_.retired_extent_ids = recovery_state.retired_extent_ids;
    visible_head_.visible_extents.reserve(recovery_state.visible_extents.size());
    for (const ManifestStagedExtentRecord& extent : recovery_state.visible_extents) {
        if (catalog_) {
            catalog_->observe_extent_id(extent.extent_id);
        }
        ManifestVisibleExtent visible{};
        visible.extent.extent_id = extent.extent_id;
        visible.extent.generation = recovery_state.visible_generation;
        visible.extent.logical_offset = extent.logical_offset;
        visible.extent.logical_length = extent.logical_length;
        visible.extent.storage_offset = extent.storage_offset;
        visible.extent.storage_length = extent.storage_length;
        visible.durable_payload_offset = extent.durable_payload_offset;
        visible.durable_payload_length = extent.durable_payload_length;
        visible.source = normalize_manifest_extent_source(extent.source);
        visible.source_offset = extent.source_offset;
        visible.source_length = extent.source_length;
        visible.wal_tx_id = extent.wal_tx_id;
        visible.wal_record_offset = extent.wal_record_offset;
        visible.wal_payload_offset = extent.wal_payload_offset;
        visible.wal_payload_length = extent.wal_payload_length;
        visible.write_epoch = extent.write_epoch;
        if (catalog_) {
            tachyon::worker::ImmutableExtentView hydrated{};
            std::string hydrate_error;
            if (catalog_->hydrate_extent_view(
                    ImmutableExtentRecord{
                        .extent_id = extent.extent_id,
                        .meta_offset = 0,
                        .logical_offset = extent.logical_offset,
                        .logical_length = extent.logical_length,
                        .storage_offset = extent.storage_offset,
                        .storage_length = extent.storage_length,
                        .durable_payload_offset = extent.durable_payload_offset,
                        .durable_payload_length = extent.durable_payload_length,
                        .source = normalize_manifest_extent_source(extent.source),
                        .source_offset = extent.source_offset,
                        .source_length = extent.source_length,
                        .wal_tx_id = extent.wal_tx_id,
                        .wal_record_offset = extent.wal_record_offset,
                        .wal_payload_offset = extent.wal_payload_offset,
                        .wal_payload_length = extent.wal_payload_length,
                        .write_epoch = extent.write_epoch,
                    },
                    &hydrated,
                    &hydrate_error)) {
                visible.payload_offset = hydrated.payload_offset;
                visible.payload = hydrated.payload;
            } else if (visible.source == ManifestExtentSource::PAYLOAD_STORE) {
                assign_error(
                    error,
                    "manifest bootstrap hydrate failed for extent_id=" +
                        std::to_string(extent.extent_id) + ": " + hydrate_error);
                visible_head_ = ManifestVisibleHead{};
                return false;
            }
        }
        visible_head_.visible_extents.push_back(std::move(visible));
    }

    if (visible_head_.has_visible_generation) {
        visible_generations_[visible_head_.generation.generation] = visible_head_;
    }

    std::lock_guard<std::mutex> guard(reader_pin_mutex_);
    next_reader_pin_token_ = 1;
    reader_pin_token_to_generation_.clear();
    reader_pins_by_generation_.clear();
    generation_stats_.clear();
    if (visible_head_.has_visible_generation) {
        generation_stats_[visible_head_.generation.generation] = ManifestPinnedGenerationStats{
            static_cast<uint32_t>(
                std::min<size_t>(visible_head_.visible_extents.size(),
                                 std::numeric_limits<uint32_t>::max())),
            sum_visible_extent_bytes(visible_head_.visible_extents),
        };
    }
    return true;
}

void ManifestPublicationState::set_budget_validator(ManifestBudgetValidator validator) {
    budget_validator_ = std::move(validator);
}

void ManifestPublicationState::set_journal_appender(ManifestJournalAppender appender) {
    journal_appender_ = std::move(appender);
}

const ManifestVisibleHead& ManifestPublicationState::visible_head() const {
    return visible_head_;
}

bool ManifestPublicationState::copy_visible_generation(uint64_t generation,
                                                       ManifestVisibleHead* out_visible_head,
                                                       std::string* error) const {
    if (!out_visible_head) {
        assign_error(error, "manifest visible generation copy output is null");
        return false;
    }

    const auto it = visible_generations_.find(generation);
    if (it == visible_generations_.end()) {
        assign_error(error, "manifest visible generation snapshot not found");
        return false;
    }

    *out_visible_head = it->second;
    if (error) {
        error->clear();
    }
    return true;
}

size_t ManifestPublicationState::retained_visible_generation_count() const {
    return visible_generations_.size();
}

uint64_t ManifestPublicationState::visible_head_extent_bytes() const {
    return sum_visible_extent_bytes(visible_head_.visible_extents);
}

ManifestReaderPinAccounting ManifestPublicationState::build_reader_pin_accounting_unlocked() const {
    ManifestReaderPinAccounting accounting{};
    accounting.visible_generation =
        visible_head_.has_visible_generation ? visible_head_.generation.generation : 0;
    accounting.oldest_reader_generation = std::numeric_limits<uint64_t>::max();

    uint64_t pinned_reader_total = 0;
    uint64_t pinned_extent_total = 0;
    uint64_t pinned_bytes_total = 0;
    bool has_pins = false;

    for (const auto& entry : reader_pins_by_generation_) {
        const uint64_t generation = entry.first;
        const uint32_t reader_count = entry.second;
        if (reader_count == 0) {
            continue;
        }

        has_pins = true;
        pinned_reader_total += reader_count;
        accounting.oldest_reader_generation = std::min<uint64_t>(
            accounting.oldest_reader_generation,
            generation);

        const auto stats_it = generation_stats_.find(generation);
        if (stats_it != generation_stats_.end()) {
            pinned_extent_total += stats_it->second.visible_extent_count;
            uint64_t next_bytes_total = 0;
            if (!checked_add_u64(
                    pinned_bytes_total,
                    stats_it->second.visible_bytes,
                    &next_bytes_total)) {
                pinned_bytes_total = std::numeric_limits<uint64_t>::max();
            } else {
                pinned_bytes_total = next_bytes_total;
            }
        }
    }

    if (!has_pins || accounting.oldest_reader_generation == std::numeric_limits<uint64_t>::max()) {
        accounting.oldest_reader_generation = accounting.visible_generation;
    }

    accounting.pinned_reader_count = static_cast<uint32_t>(
        std::min<uint64_t>(pinned_reader_total, std::numeric_limits<uint32_t>::max()));
    accounting.pinned_extent_count = static_cast<uint32_t>(
        std::min<uint64_t>(pinned_extent_total, std::numeric_limits<uint32_t>::max()));
    accounting.pinned_bytes = pinned_bytes_total;
    return accounting;
}

void ManifestPublicationState::prune_unpinned_visible_generations_locked(uint64_t current_generation) {
    for (auto it = visible_generations_.begin(); it != visible_generations_.end();) {
        const bool is_current_visible = it->first == current_generation;
        const bool has_reader_pin =
            reader_pins_by_generation_.find(it->first) != reader_pins_by_generation_.end();
        const bool has_remote_closeout_retain =
            remote_closeout_retains_by_generation_.find(it->first) !=
            remote_closeout_retains_by_generation_.end();
        if (!is_current_visible && !has_reader_pin && !has_remote_closeout_retain) {
            it = visible_generations_.erase(it);
        } else {
            ++it;
        }
    }
}

bool ManifestPublicationState::pin_visible_generation(uint64_t* out_pin_token,
                                                      ManifestReaderPinAccounting* out_accounting) {
    if (out_pin_token) {
        *out_pin_token = 0;
    }

    std::lock_guard<std::mutex> guard(reader_pin_mutex_);
    if (!visible_head_.has_visible_generation) {
        return false;
    }

    const uint64_t generation = visible_head_.generation.generation;
    if (next_reader_pin_token_ == 0) {
        next_reader_pin_token_ = 1;
    }
    const uint64_t pin_token = next_reader_pin_token_++;

    reader_pin_token_to_generation_[pin_token] = generation;
    uint32_t& reader_count = reader_pins_by_generation_[generation];
    if (reader_count < std::numeric_limits<uint32_t>::max()) {
        reader_count += 1;
    }

    generation_stats_[generation] = ManifestPinnedGenerationStats{
        static_cast<uint32_t>(
            std::min<size_t>(visible_head_.visible_extents.size(),
                             std::numeric_limits<uint32_t>::max())),
        visible_head_extent_bytes(),
    };

    if (out_pin_token) {
        *out_pin_token = pin_token;
    }
    if (out_accounting) {
        *out_accounting = build_reader_pin_accounting_unlocked();
    }
    return true;
}

void ManifestPublicationState::unpin_visible_generation(uint64_t pin_token,
                                                        ManifestReaderPinAccounting* out_accounting) {
    std::lock_guard<std::mutex> guard(reader_pin_mutex_);

    const auto token_it = reader_pin_token_to_generation_.find(pin_token);
    if (token_it != reader_pin_token_to_generation_.end()) {
        const uint64_t generation = token_it->second;
        reader_pin_token_to_generation_.erase(token_it);

        const auto generation_it = reader_pins_by_generation_.find(generation);
        if (generation_it != reader_pins_by_generation_.end()) {
            if (generation_it->second <= 1) {
                reader_pins_by_generation_.erase(generation_it);
            } else {
                generation_it->second -= 1;
            }
        }

        const bool has_visible_head_generation =
            visible_head_.has_visible_generation && visible_head_.generation.generation == generation;
        const bool has_remote_closeout_retain =
            remote_closeout_retains_by_generation_.find(generation) !=
            remote_closeout_retains_by_generation_.end();
        if (!has_visible_head_generation &&
            reader_pins_by_generation_.find(generation) == reader_pins_by_generation_.end() &&
            !has_remote_closeout_retain) {
            generation_stats_.erase(generation);
        }
        if (visible_head_.has_visible_generation) {
            prune_unpinned_visible_generations_locked(visible_head_.generation.generation);
        }
    }

    if (out_accounting) {
        *out_accounting = build_reader_pin_accounting_unlocked();
    }
}

bool ManifestPublicationState::retain_remote_closeout_generation(uint64_t generation,
                                                                 std::string* error) {
    std::lock_guard<std::mutex> guard(reader_pin_mutex_);

    const auto visible_it = visible_generations_.find(generation);
    if (visible_it == visible_generations_.end()) {
        assign_error(error, "manifest visible generation snapshot not found for remote closeout retain");
        return false;
    }

    uint32_t& retain_count = remote_closeout_retains_by_generation_[generation];
    if (retain_count < std::numeric_limits<uint32_t>::max()) {
        retain_count += 1;
    }
    generation_stats_[generation] = ManifestPinnedGenerationStats{
        static_cast<uint32_t>(
            std::min<size_t>(visible_it->second.visible_extents.size(),
                             std::numeric_limits<uint32_t>::max())),
        sum_visible_extent_bytes(visible_it->second.visible_extents),
    };
    if (error) {
        error->clear();
    }
    return true;
}

void ManifestPublicationState::release_remote_closeout_generation(uint64_t generation) {
    std::lock_guard<std::mutex> guard(reader_pin_mutex_);

    const auto retain_it = remote_closeout_retains_by_generation_.find(generation);
    if (retain_it != remote_closeout_retains_by_generation_.end()) {
        if (retain_it->second <= 1) {
            remote_closeout_retains_by_generation_.erase(retain_it);
        } else {
            retain_it->second -= 1;
        }
    }

    const bool has_visible_head_generation =
        visible_head_.has_visible_generation && visible_head_.generation.generation == generation;
    const bool has_reader_pin =
        reader_pins_by_generation_.find(generation) != reader_pins_by_generation_.end();
    const bool has_remote_closeout_retain =
        remote_closeout_retains_by_generation_.find(generation) !=
        remote_closeout_retains_by_generation_.end();
    if (!has_visible_head_generation && !has_reader_pin && !has_remote_closeout_retain) {
        generation_stats_.erase(generation);
    }
    if (visible_head_.has_visible_generation) {
        prune_unpinned_visible_generations_locked(visible_head_.generation.generation);
    }
}

ManifestReaderPinAccounting ManifestPublicationState::reader_pin_accounting() const {
    std::lock_guard<std::mutex> guard(reader_pin_mutex_);
    return build_reader_pin_accounting_unlocked();
}

void ManifestPublicationState::collect_retained_wal_refs(
    std::vector<tachyon::core::local_wal::DurableRangeRef>* out_refs) const {
    if (!out_refs) {
        return;
    }
    out_refs->clear();

    std::lock_guard<std::mutex> guard(reader_pin_mutex_);
    struct RefKey {
        uint64_t tx_id{0};
        uint64_t wal_record_offset{0};
        uint64_t wal_payload_offset{0};
        uint64_t wal_payload_length{0};
        uint64_t logical_offset{0};
        uint64_t logical_length{0};
        uint32_t write_epoch{0};

        bool operator==(const RefKey& other) const {
            return tx_id == other.tx_id &&
                   wal_record_offset == other.wal_record_offset &&
                   wal_payload_offset == other.wal_payload_offset &&
                   wal_payload_length == other.wal_payload_length &&
                   logical_offset == other.logical_offset &&
                   logical_length == other.logical_length &&
                   write_epoch == other.write_epoch;
        }
    };
    struct RefKeyHash {
        size_t operator()(const RefKey& key) const {
            size_t value = static_cast<size_t>(key.tx_id);
            auto mix = [&value](uint64_t part) {
                value ^= static_cast<size_t>(
                    part + 0x9e3779b97f4a7c15ULL +
                    (static_cast<uint64_t>(value) << 6U) +
                    (static_cast<uint64_t>(value) >> 2U));
            };
            mix(key.wal_record_offset);
            mix(key.wal_payload_offset);
            mix(key.wal_payload_length);
            mix(key.logical_offset);
            mix(key.logical_length);
            mix(key.write_epoch);
            return value;
        }
    };

    std::unordered_set<RefKey, RefKeyHash> seen;
    auto collect_head = [&](const ManifestVisibleHead& head) {
        for (const ManifestVisibleExtent& extent : head.visible_extents) {
            if (normalize_manifest_extent_source(extent.source) != ManifestExtentSource::WAL ||
                extent.wal_payload_length == 0) {
                continue;
            }
            const RefKey key{
                .tx_id = extent.wal_tx_id,
                .wal_record_offset = extent.wal_record_offset,
                .wal_payload_offset = extent.wal_payload_offset,
                .wal_payload_length = extent.wal_payload_length,
                .logical_offset = extent.extent.logical_offset,
                .logical_length = extent.extent.logical_length,
                .write_epoch = extent.write_epoch,
            };
            if (!seen.insert(key).second) {
                continue;
            }
            out_refs->push_back(tachyon::core::local_wal::DurableRangeRef{
                .file_id = 0,
                .tx_id = extent.wal_tx_id,
                .wal_record_offset = extent.wal_record_offset,
                .wal_payload_offset = extent.wal_payload_offset,
                .wal_payload_length = extent.wal_payload_length,
                .logical_offset = extent.extent.logical_offset,
                .logical_length = extent.extent.logical_length,
                .write_epoch = extent.write_epoch,
            });
        }
    };

    if (visible_head_.has_visible_generation) {
        collect_head(visible_head_);
    }
    for (const auto& entry : reader_pins_by_generation_) {
        if (entry.second == 0 ||
            (visible_head_.has_visible_generation &&
             entry.first == visible_head_.generation.generation)) {
            continue;
        }
        const auto generation_it = visible_generations_.find(entry.first);
        if (generation_it != visible_generations_.end()) {
            collect_head(generation_it->second);
        }
    }
    for (const auto& entry : remote_closeout_retains_by_generation_) {
        if (entry.second == 0 ||
            (visible_head_.has_visible_generation &&
             entry.first == visible_head_.generation.generation)) {
            continue;
        }
        const auto generation_it = visible_generations_.find(entry.first);
        if (generation_it != visible_generations_.end()) {
            collect_head(generation_it->second);
        }
    }
}

bool ManifestPublicationState::publish(uint32_t meta_offset,
                                       const ManifestGenerationId& generation,
                                       uint64_t visible_file_size,
                                       const ManifestStageBudgetReservation& reservation,
                                       std::string* error) {
    if (!catalog_) {
        assign_error(error, "manifest publish catalog is null");
        return false;
    }
    if (budget_validator_ && !budget_validator_(reservation, error)) {
        return false;
    }

    const auto staged_extents = catalog_->snapshot_staged_extents(meta_offset);
    uint64_t staged_bytes = 0;
    for (const ImmutableExtentView& staged : staged_extents) {
        if (!checked_add_extent_bytes(staged_bytes, staged, &staged_bytes, error)) {
            return false;
        }
    }

    if (reservation.staged_extent_count != staged_extents.size()) {
        assign_error(error, "manifest publish staged extent snapshot count mismatch");
        return false;
    }
    if (reservation.validated_bytes != staged_bytes) {
        assign_error(error, "manifest publish validated bytes mismatch staged snapshot");
        return false;
    }

    std::vector<uint64_t> retired_extent_ids;
    retired_extent_ids.reserve(visible_head_.visible_extents.size());

    std::vector<ManifestVisibleExtent> next_visible_extents;
    next_visible_extents.reserve(visible_head_.visible_extents.size() + staged_extents.size());
    std::vector<std::pair<uint64_t, uint64_t>> staged_ranges;
    if (!build_sorted_staged_ranges(staged_extents, &staged_ranges, error)) {
        return false;
    }

    for (const ManifestVisibleExtent& existing : visible_head_.visible_extents) {
        const bool retired_by_truncate = existing.extent.logical_offset >= visible_file_size;
        bool retired_by_overwrite = false;
        if (!extent_fully_covered_by_ranges(
                existing.extent,
                staged_ranges,
                &retired_by_overwrite,
                error)) {
            return false;
        }
        if (retired_by_truncate || retired_by_overwrite) {
            retired_extent_ids.push_back(existing.extent.extent_id);
            continue;
        }
        next_visible_extents.push_back(existing);
    }

    std::sort(retired_extent_ids.begin(), retired_extent_ids.end());
    retired_extent_ids.erase(std::unique(retired_extent_ids.begin(), retired_extent_ids.end()),
                             retired_extent_ids.end());

    if (retired_extent_ids.size() > reservation.retired_extent_count) {
        assign_error(error, "manifest publish retired extent count exceeds reservation");
        return false;
    }

    for (const ImmutableExtentView& staged : staged_extents) {
        if (staged.record.logical_offset >= visible_file_size) {
            continue;
        }
        next_visible_extents.push_back(build_visible_extent(staged, generation));
    }

    bool persisted_base_visible = visible_head_.persisted_base_visible;
    if (!visible_head_.has_visible_generation &&
        staged_extents.empty() &&
        visible_file_size > 0) {
        persisted_base_visible = true;
    }
    if (visible_file_size == 0) {
        persisted_base_visible = false;
    }

    ManifestPublishedGenerationRecord record{};
    record.meta_offset = meta_offset;
    record.generation = generation;
    record.visible_file_size = visible_file_size;
    record.persisted_base_visible = persisted_base_visible;
    record.visible_extent_ids_are_delta = true;
    record.retired_extent_ids = retired_extent_ids;
    const auto deferred_staged_records =
        catalog_->snapshot_deferred_staged_records(meta_offset);
    record.staged_extent_records.reserve(deferred_staged_records.size());
    for (const ImmutableExtentRecord& staged_record : deferred_staged_records) {
        record.staged_extent_records.push_back(ManifestStagedExtentRecord{
            .extent_id = staged_record.extent_id,
            .logical_offset = staged_record.logical_offset,
            .logical_length = staged_record.logical_length,
            .storage_offset = staged_record.storage_offset,
            .storage_length = staged_record.storage_length,
            .durable_payload_offset = staged_record.durable_payload_offset,
            .durable_payload_length = staged_record.durable_payload_length,
            .source = normalize_manifest_extent_source(staged_record.source),
            .source_offset = staged_record.source_offset,
            .source_length = staged_record.source_length,
            .wal_tx_id = staged_record.wal_tx_id,
            .wal_record_offset = staged_record.wal_record_offset,
            .wal_payload_offset = staged_record.wal_payload_offset,
            .wal_payload_length = staged_record.wal_payload_length,
            .write_epoch = staged_record.write_epoch,
        });
    }
    record.visible_extent_ids.reserve(staged_extents.size());
    for (const ImmutableExtentView& staged : staged_extents) {
        if (staged.record.logical_offset >= visible_file_size) {
            continue;
        }
        record.visible_extent_ids.push_back(staged.record.extent_id);
    }

    if (!journal_appender_) {
        assign_error(error, "manifest publish journal appender is null");
        return false;
    }
    if (!journal_appender_(journal_path_, record, error)) {
        return false;
    }

    visible_head_.has_visible_generation = true;
    visible_head_.generation = generation;
    visible_head_.visible_file_size = visible_file_size;
    visible_head_.persisted_base_visible = persisted_base_visible;
    visible_head_.visible_extents = std::move(next_visible_extents);
    visible_head_.retired_extent_ids = std::move(retired_extent_ids);
    visible_generations_[generation.generation] = visible_head_;

    {
        std::lock_guard<std::mutex> guard(reader_pin_mutex_);
        generation_stats_[generation.generation] = ManifestPinnedGenerationStats{
            static_cast<uint32_t>(
                std::min<size_t>(visible_head_.visible_extents.size(),
                                 std::numeric_limits<uint32_t>::max())),
            visible_head_extent_bytes(),
        };

        for (auto it = generation_stats_.begin(); it != generation_stats_.end();) {
            const bool is_current_visible = it->first == generation.generation;
            const bool has_reader_pin =
                reader_pins_by_generation_.find(it->first) != reader_pins_by_generation_.end();
            const bool has_remote_closeout_retain =
                remote_closeout_retains_by_generation_.find(it->first) !=
                remote_closeout_retains_by_generation_.end();
            if (!is_current_visible && !has_reader_pin && !has_remote_closeout_retain) {
                it = generation_stats_.erase(it);
            } else {
                ++it;
            }
        }
        prune_unpinned_visible_generations_locked(generation.generation);
    }

    catalog_->discard_staged_extents(meta_offset);
    return true;
}

}
