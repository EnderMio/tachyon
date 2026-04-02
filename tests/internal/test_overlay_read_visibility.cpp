#include <filesystem>
#include <iostream>
#include <string>
#include <system_error>
#include <vector>

#include <unistd.h>

#include "worker/manifest_journal.hpp"

namespace {

using namespace tachyon::worker::manifest_journal;
using tachyon::worker::ImmutableExtentCatalog;

std::filesystem::path make_unique_catalog_journal_path(const char* case_name) {
    const auto base = std::filesystem::temp_directory_path();
    const auto pid = static_cast<unsigned long long>(::getpid());
    const auto tick = static_cast<unsigned long long>(
        std::filesystem::file_time_type::clock::now().time_since_epoch().count());
    return base / (std::string("tachyon_overlay_read_visibility_") + case_name + "_" +
                   std::to_string(pid) + "_" + std::to_string(tick) + ".bin");
}

void cleanup_file(const std::filesystem::path& path) {
    std::error_code ec;
    std::filesystem::remove(path, ec);
}

bool stage_literal(ImmutableExtentCatalog& catalog,
                   uint32_t meta_offset,
                   uint64_t logical_offset,
                   const std::string& payload,
                   uint64_t* out_extent_id) {
    std::string error;
    return catalog.stage_extent(
        meta_offset,
        logical_offset,
        logical_offset,
        payload.data(),
        payload.size(),
        out_extent_id,
        &error);
}

bool append_materialized_segment(const ManifestReadSegment& segment,
                                 const std::string& base_blob,
                                 std::string* out) {
    if (!out) {
        return false;
    }

    if (segment.source == ManifestReadSource::PERSISTED_BASE) {
        const size_t offset = static_cast<size_t>(segment.logical_offset);
        const size_t length = static_cast<size_t>(segment.logical_length);
        if (offset > base_blob.size() || offset + length > base_blob.size()) {
            return false;
        }
        out->append(base_blob.data() + offset, length);
        return true;
    }

    if (!segment.payload) {
        return false;
    }

    const size_t payload_offset = static_cast<size_t>(segment.payload_offset);
    const size_t length = static_cast<size_t>(segment.logical_length);
    if (payload_offset > segment.payload->size() ||
        payload_offset + length > segment.payload->size()) {
        return false;
    }
    out->append(segment.payload->data() + payload_offset, length);
    return true;
}

bool materialize_read_result(const std::vector<ManifestReadSegment>& segments,
                             const std::string& base_blob,
                             uint64_t request_offset,
                             uint64_t request_length,
                             std::string* out) {
    if (!out) {
        return false;
    }
    out->clear();

    uint64_t cursor = request_offset;
    uint64_t total = 0;
    for (const ManifestReadSegment& segment : segments) {
        if (segment.logical_offset != cursor) {
            return false;
        }
        if (!append_materialized_segment(segment, base_blob, out)) {
            return false;
        }
        cursor += segment.logical_length;
        total += segment.logical_length;
    }
    return total == request_length;
}

bool case_read_miss_plan_requires_visible_publish() {
    const auto journal_path = make_unique_catalog_journal_path("requires_publish");
    cleanup_file(journal_path);

    ImmutableExtentCatalog catalog(journal_path);
    ManifestPublicationState publication(journal_path, &catalog);

    std::vector<ManifestReadSegment> read_segments;
    std::string error;
    const bool ok = resolve_read_segments_for_visible_manifest(
        publication.visible_head(),
        0,
        4,
        &read_segments,
        &error);

    cleanup_file(journal_path);
    return !ok && error.find("visible generation") != std::string::npos;
}

bool case_mixed_base_and_extent_reads_follow_manifest_head() {
    const auto journal_path = make_unique_catalog_journal_path("mixed_base_extent");
    cleanup_file(journal_path);

    ImmutableExtentCatalog catalog(journal_path);
    ManifestPublicationState publication(journal_path, &catalog);

    std::string error;
    if (!publication.publish(
            61,
            ManifestGenerationId{1, 0},
            8,
            ManifestStageBudgetReservation{0, 0, 0, 0, 0, 0},
            &error)) {
        cleanup_file(journal_path);
        return false;
    }

    uint64_t overlay_extent = 0;
    if (!stage_literal(catalog, 61, 2, "XY", &overlay_extent)) {
        cleanup_file(journal_path);
        return false;
    }

    if (!publication.publish(
            61,
            ManifestGenerationId{2, 1},
            8,
            ManifestStageBudgetReservation{2, 2, 1, 1, 0, 0},
            &error)) {
        cleanup_file(journal_path);
        return false;
    }

    std::vector<ManifestReadSegment> read_segments;
    if (!resolve_read_segments_for_visible_manifest(
            publication.visible_head(),
            0,
            8,
            &read_segments,
            &error)) {
        cleanup_file(journal_path);
        return false;
    }

    std::string materialized;
    if (!materialize_read_result(read_segments, "abcdefgh", 0, 8, &materialized)) {
        cleanup_file(journal_path);
        return false;
    }

    cleanup_file(journal_path);
    return read_segments.size() == 3 &&
           read_segments[0].source == ManifestReadSource::PERSISTED_BASE &&
           read_segments[0].logical_offset == 0 &&
           read_segments[0].logical_length == 2 &&
           read_segments[1].source == ManifestReadSource::EXTENT &&
           read_segments[1].extent.extent_id == overlay_extent &&
           read_segments[1].logical_offset == 2 &&
           read_segments[1].logical_length == 2 &&
           read_segments[2].source == ManifestReadSource::PERSISTED_BASE &&
           read_segments[2].logical_offset == 4 &&
           read_segments[2].logical_length == 4 &&
           materialized == "abXYefgh";
}

bool case_overwrite_shadowing_prefers_latest_generation_extent() {
    const auto journal_path = make_unique_catalog_journal_path("overwrite_shadow");
    cleanup_file(journal_path);

    ImmutableExtentCatalog catalog(journal_path);
    ManifestPublicationState publication(journal_path, &catalog);

    uint64_t old_extent = 0;
    if (!stage_literal(catalog, 62, 0, "abcd", &old_extent)) {
        cleanup_file(journal_path);
        return false;
    }

    std::string error;
    if (!publication.publish(
            62,
            ManifestGenerationId{11, 10},
            4,
            ManifestStageBudgetReservation{4, 4, 1, 1, 0, 0},
            &error)) {
        cleanup_file(journal_path);
        return false;
    }

    uint64_t new_extent = 0;
    if (!stage_literal(catalog, 62, 1, "XY", &new_extent)) {
        cleanup_file(journal_path);
        return false;
    }

    if (!publication.publish(
            62,
            ManifestGenerationId{12, 11},
            4,
            ManifestStageBudgetReservation{2, 2, 1, 1, 1, 1},
            &error)) {
        cleanup_file(journal_path);
        return false;
    }

    std::vector<ManifestReadSegment> read_segments;
    if (!resolve_read_segments_for_visible_manifest(
            publication.visible_head(),
            0,
            4,
            &read_segments,
            &error)) {
        cleanup_file(journal_path);
        return false;
    }

    std::string materialized;
    if (!materialize_read_result(read_segments, "", 0, 4, &materialized)) {
        cleanup_file(journal_path);
        return false;
    }

    cleanup_file(journal_path);
    return materialized == "aXYd" &&
           !read_segments.empty() &&
           read_segments[0].source == ManifestReadSource::EXTENT &&
           read_segments[0].extent.extent_id == old_extent &&
           read_segments[1].source == ManifestReadSource::EXTENT &&
           read_segments[1].extent.extent_id == new_extent;
}

bool case_reader_pin_accounting_tracks_manifest_generation_lifecycle() {
    const auto journal_path = make_unique_catalog_journal_path("reader_pin");
    cleanup_file(journal_path);

    ImmutableExtentCatalog catalog(journal_path);
    ManifestPublicationState publication(journal_path, &catalog);

    uint64_t extent_v1 = 0;
    if (!stage_literal(catalog, 63, 0, "AAAA", &extent_v1)) {
        cleanup_file(journal_path);
        return false;
    }
    (void)extent_v1;

    std::string error;
    if (!publication.publish(
            63,
            ManifestGenerationId{1, 0},
            4,
            ManifestStageBudgetReservation{4, 4, 1, 1, 0, 0},
            &error)) {
        cleanup_file(journal_path);
        return false;
    }

    uint64_t pin_v1 = 0;
    ManifestReaderPinAccounting accounting{};
    if (!publication.pin_visible_generation(&pin_v1, &accounting)) {
        cleanup_file(journal_path);
        return false;
    }
    if (accounting.pinned_reader_count != 1 || accounting.oldest_reader_generation != 1) {
        cleanup_file(journal_path);
        return false;
    }

    uint64_t extent_v2 = 0;
    if (!stage_literal(catalog, 63, 0, "BBBB", &extent_v2)) {
        cleanup_file(journal_path);
        return false;
    }
    (void)extent_v2;
    if (!publication.publish(
            63,
            ManifestGenerationId{2, 1},
            4,
            ManifestStageBudgetReservation{4, 4, 1, 1, 1, 1},
            &error)) {
        cleanup_file(journal_path);
        return false;
    }

    uint64_t pin_v2 = 0;
    if (!publication.pin_visible_generation(&pin_v2, &accounting)) {
        cleanup_file(journal_path);
        return false;
    }

    accounting = publication.reader_pin_accounting();
    if (accounting.visible_generation != 2 ||
        accounting.oldest_reader_generation != 1 ||
        accounting.pinned_reader_count != 2 ||
        accounting.pinned_extent_count == 0 ||
        accounting.pinned_bytes == 0) {
        cleanup_file(journal_path);
        return false;
    }

    publication.unpin_visible_generation(pin_v1, &accounting);
    if (accounting.oldest_reader_generation != 2 || accounting.pinned_reader_count != 1) {
        cleanup_file(journal_path);
        return false;
    }

    publication.unpin_visible_generation(pin_v2, &accounting);
    cleanup_file(journal_path);
    return accounting.pinned_reader_count == 0 && accounting.oldest_reader_generation == 2;
}

}

int main() {
    if (!case_read_miss_plan_requires_visible_publish()) {
        std::cerr << "[FAIL] READ_MISS planning should fail before a visible manifest generation is published."
                  << std::endl;
        return 1;
    }
    if (!case_mixed_base_and_extent_reads_follow_manifest_head()) {
        std::cerr << "[FAIL] Mixed base/extent reads should follow visible manifest authority." << std::endl;
        return 1;
    }
    if (!case_overwrite_shadowing_prefers_latest_generation_extent()) {
        std::cerr << "[FAIL] Overlapping extents should resolve by manifest generation precedence." << std::endl;
        return 1;
    }
    if (!case_reader_pin_accounting_tracks_manifest_generation_lifecycle()) {
        std::cerr << "[FAIL] Reader pin accounting should track pinned generations for future GC safety."
                  << std::endl;
        return 1;
    }

    std::cout << "[PASS] overlay read visibility resolves strictly from manifest authority." << std::endl;
    return 0;
}
