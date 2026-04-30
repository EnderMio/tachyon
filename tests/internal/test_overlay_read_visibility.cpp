#include <filesystem>
#include <cstring>
#include <iostream>
#include <string>
#include <system_error>
#include <vector>

#include <unistd.h>

#include "worker/manifest_range_materialization.hpp"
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

std::filesystem::path payload_store_path_for_journal(const std::filesystem::path& journal_path) {
    return std::filesystem::path(journal_path.string() + ".payload");
}

void cleanup_file(const std::filesystem::path& path) {
    std::error_code ec;
    std::filesystem::remove(path, ec);
    std::filesystem::remove(payload_store_path_for_journal(path), ec);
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

    if (segment.source == ManifestReadSource::ZERO_FILL) {
        out->append(static_cast<size_t>(segment.logical_length), '\0');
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

bool case_materialize_wal_segment_uses_wal_reader() {
    ManifestReadSegment segment{};
    segment.source = ManifestReadSource::WAL;
    segment.extent_source = ManifestExtentSource::WAL;
    segment.logical_offset = 4;
    segment.logical_length = 3;
    segment.wal_record_offset = 16;
    segment.wal_payload_offset = 72;
    segment.wal_payload_length = 3;
    segment.write_epoch = 8;

    std::vector<char> bytes;
    std::string error;
    bool saw_wal_ref = false;
    const bool ok = tachyon::worker::materialize_visible_manifest_segments(
        {segment},
        4,
        3,
        nullptr,
        [&](const ManifestReadSegment& wal_segment,
            size_t length,
            char* dst,
            std::string* wal_error) -> bool {
            saw_wal_ref =
                wal_segment.source == ManifestReadSource::WAL &&
                wal_segment.wal_record_offset == 16 &&
                wal_segment.wal_payload_offset == 72 &&
                wal_segment.wal_payload_length == 3 &&
                length == 3;
            std::memcpy(dst, "WAL", 3);
            if (wal_error) {
                wal_error->clear();
            }
            return true;
        },
        &bytes,
        &error);

    return ok &&
           error.empty() &&
           saw_wal_ref &&
           std::string(bytes.begin(), bytes.end()) == "WAL";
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

    const ManifestVisibleHead visible_head = publication.visible_head();
    cleanup_file(journal_path);
    return materialized == "aXYd" &&
           visible_head.has_visible_generation &&
           visible_head.visible_extents.size() == 2 &&
           visible_head.retired_extent_ids.empty() &&
           read_segments.size() == 3 &&
           read_segments[0].source == ManifestReadSource::EXTENT &&
           read_segments[0].extent.extent_id == old_extent &&
           read_segments[1].source == ManifestReadSource::EXTENT &&
           read_segments[1].extent.extent_id == new_extent &&
           read_segments[1].logical_offset == 1 &&
           read_segments[1].logical_length == 2 &&
           read_segments[2].source == ManifestReadSource::EXTENT &&
           read_segments[2].extent.extent_id == old_extent;
}

bool case_append_visibility_reads_existing_then_appended_extent() {
    const auto journal_path = make_unique_catalog_journal_path("append_visibility");
    cleanup_file(journal_path);

    ImmutableExtentCatalog catalog(journal_path);
    ManifestPublicationState publication(journal_path, &catalog);

    uint64_t first_extent = 0;
    if (!stage_literal(catalog, 64, 0, "abcd", &first_extent)) {
        cleanup_file(journal_path);
        return false;
    }

    std::string error;
    if (!publication.publish(
            64,
            ManifestGenerationId{1, 0},
            4,
            ManifestStageBudgetReservation{4, 4, 1, 1, 0, 0},
            &error)) {
        cleanup_file(journal_path);
        return false;
    }

    uint64_t appended_extent = 0;
    if (!stage_literal(catalog, 64, 4, "EF", &appended_extent)) {
        cleanup_file(journal_path);
        return false;
    }

    if (!publication.publish(
            64,
            ManifestGenerationId{2, 1},
            6,
            ManifestStageBudgetReservation{2, 2, 1, 1, 0, 0},
            &error)) {
        cleanup_file(journal_path);
        return false;
    }

    std::vector<ManifestReadSegment> read_segments;
    if (!resolve_read_segments_for_visible_manifest(
            publication.visible_head(),
            0,
            6,
            &read_segments,
            &error)) {
        cleanup_file(journal_path);
        return false;
    }

    std::string materialized;
    if (!materialize_read_result(read_segments, "", 0, 6, &materialized)) {
        cleanup_file(journal_path);
        return false;
    }

    cleanup_file(journal_path);
    return materialized == "abcdEF" &&
           read_segments.size() == 2 &&
           read_segments[0].source == ManifestReadSource::EXTENT &&
           read_segments[0].extent.extent_id == first_extent &&
           read_segments[0].logical_offset == 0 &&
           read_segments[0].logical_length == 4 &&
           read_segments[1].source == ManifestReadSource::EXTENT &&
           read_segments[1].extent.extent_id == appended_extent &&
           read_segments[1].logical_offset == 4 &&
           read_segments[1].logical_length == 2;
}

bool case_upload_materialization_uses_visible_generation_not_unpublished_stage() {
    const auto journal_path = make_unique_catalog_journal_path("upload_visible_freeze");
    cleanup_file(journal_path);

    ImmutableExtentCatalog catalog(journal_path);
    ManifestPublicationState publication(journal_path, &catalog);

    uint64_t visible_extent = 0;
    if (!stage_literal(catalog, 68, 0, "AAAA", &visible_extent)) {
        cleanup_file(journal_path);
        return false;
    }

    std::string error;
    if (!publication.publish(
            68,
            ManifestGenerationId{1, 0},
            4,
            ManifestStageBudgetReservation{4, 4, 1, 1, 0, 0},
            &error)) {
        cleanup_file(journal_path);
        return false;
    }

    uint64_t unpublished_extent = 0;
    if (!stage_literal(catalog, 68, 0, "BBBB", &unpublished_extent)) {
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

    std::vector<char> materialized;
    const bool ok = tachyon::worker::materialize_visible_manifest_segments(
        read_segments,
        0,
        4,
        nullptr,
        &materialized,
        &error);

    cleanup_file(journal_path);
    return ok &&
           error.empty() &&
           visible_extent != 0 &&
           unpublished_extent != 0 &&
           visible_extent != unpublished_extent &&
           std::string(materialized.begin(), materialized.end()) == "AAAA";
}

bool case_sparse_gap_with_persisted_base_uses_base_visibility() {
    const auto journal_path = make_unique_catalog_journal_path("sparse_gap_base");
    cleanup_file(journal_path);

    ImmutableExtentCatalog catalog(journal_path);
    ManifestPublicationState publication(journal_path, &catalog);

    std::string error;
    if (!publication.publish(
            65,
            ManifestGenerationId{1, 0},
            6,
            ManifestStageBudgetReservation{0, 0, 0, 0, 0, 0},
            &error)) {
        cleanup_file(journal_path);
        return false;
    }

    uint64_t left_extent = 0;
    if (!stage_literal(catalog, 65, 0, "ab", &left_extent)) {
        cleanup_file(journal_path);
        return false;
    }

    uint64_t right_extent = 0;
    if (!stage_literal(catalog, 65, 4, "XY", &right_extent)) {
        cleanup_file(journal_path);
        return false;
    }

    if (!publication.publish(
            65,
            ManifestGenerationId{2, 1},
            6,
            ManifestStageBudgetReservation{4, 4, 2, 2, 0, 0},
            &error)) {
        cleanup_file(journal_path);
        return false;
    }

    std::vector<ManifestReadSegment> read_segments;
    if (!resolve_read_segments_for_visible_manifest(
            publication.visible_head(),
            0,
            6,
            &read_segments,
            &error)) {
        cleanup_file(journal_path);
        return false;
    }

    std::string materialized;
    if (!materialize_read_result(read_segments, "ABCDEF", 0, 6, &materialized)) {
        cleanup_file(journal_path);
        return false;
    }

    cleanup_file(journal_path);
    return publication.visible_head().persisted_base_visible &&
           read_segments.size() == 3 &&
           read_segments[0].source == ManifestReadSource::EXTENT &&
           read_segments[0].extent.extent_id == left_extent &&
           read_segments[1].source == ManifestReadSource::PERSISTED_BASE &&
           read_segments[1].logical_offset == 2 &&
           read_segments[1].logical_length == 2 &&
           read_segments[2].source == ManifestReadSource::EXTENT &&
           read_segments[2].extent.extent_id == right_extent &&
           materialized == "abCDXY";
}

bool case_sparse_new_file_gaps_materialize_as_zero_fill() {
    const auto journal_path = make_unique_catalog_journal_path("sparse_zero_fill");
    cleanup_file(journal_path);

    ImmutableExtentCatalog catalog(journal_path);
    ManifestPublicationState publication(journal_path, &catalog);

    uint64_t left_extent = 0;
    uint64_t right_extent = 0;
    if (!stage_literal(catalog, 69, 0, "ab", &left_extent) ||
        !stage_literal(catalog, 69, 4, "XY", &right_extent)) {
        cleanup_file(journal_path);
        return false;
    }

    std::string error;
    if (!publication.publish(
            69,
            ManifestGenerationId{1, 0},
            6,
            ManifestStageBudgetReservation{4, 4, 2, 2, 0, 0},
            &error)) {
        cleanup_file(journal_path);
        return false;
    }

    std::vector<ManifestReadSegment> read_segments;
    if (!resolve_read_segments_for_visible_manifest(
            publication.visible_head(),
            0,
            6,
            &read_segments,
            &error)) {
        cleanup_file(journal_path);
        return false;
    }

    std::vector<char> materialized;
    if (!tachyon::worker::materialize_visible_manifest_segments(
            read_segments,
            0,
            6,
            nullptr,
            &materialized,
            &error)) {
        cleanup_file(journal_path);
        return false;
    }

    const std::string expected("ab\0\0XY", 6);
    cleanup_file(journal_path);
    return read_segments.size() == 3 &&
           read_segments[0].source == ManifestReadSource::EXTENT &&
           read_segments[0].extent.extent_id == left_extent &&
           read_segments[0].logical_offset == 0 &&
           read_segments[0].logical_length == 2 &&
           read_segments[1].source == ManifestReadSource::ZERO_FILL &&
           read_segments[1].logical_offset == 2 &&
           read_segments[1].logical_length == 2 &&
           read_segments[2].source == ManifestReadSource::EXTENT &&
           read_segments[2].extent.extent_id == right_extent &&
           read_segments[2].logical_offset == 4 &&
           read_segments[2].logical_length == 2 &&
           std::string(materialized.begin(), materialized.end()) == expected;
}

bool case_restart_bootstrap_rehydrates_visible_overlay_payloads() {
    const auto journal_path = make_unique_catalog_journal_path("restart_bootstrap");
    cleanup_file(journal_path);

    ImmutableExtentCatalog catalog(journal_path);
    ManifestPublicationState publication(journal_path, &catalog);

    uint64_t extent_id = 0;
    if (!stage_literal(catalog, 66, 0, "WXYZ", &extent_id)) {
        cleanup_file(journal_path);
        return false;
    }

    std::string error;
    if (!publication.publish(
            66,
            ManifestGenerationId{1, 0},
            4,
            ManifestStageBudgetReservation{4, 4, 1, 1, 0, 0},
            &error)) {
        cleanup_file(journal_path);
        return false;
    }

    ManifestJournalRecoveryState recovered{};
    const ManifestJournalLoadResult load_result = load_manifest_recovery_state(journal_path, &recovered);
    if (load_result.status != ManifestJournalLoadStatus::OK) {
        cleanup_file(journal_path);
        return false;
    }

    const auto recovered_head_it = recovered.visible_heads_by_meta_offset.find(66);
    if (recovered_head_it == recovered.visible_heads_by_meta_offset.end()) {
        cleanup_file(journal_path);
        return false;
    }

    ImmutableExtentCatalog recovered_catalog(journal_path);
    ManifestPublicationState recovered_publication(journal_path, &recovered_catalog);
    if (!recovered_publication.seed_visible_head(recovered_head_it->second, &error)) {
        cleanup_file(journal_path);
        return false;
    }

    std::vector<ManifestReadSegment> read_segments;
    if (!resolve_read_segments_for_visible_manifest(
            recovered_publication.visible_head(),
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
    return read_segments.size() == 1 &&
           read_segments[0].source == ManifestReadSource::EXTENT &&
           read_segments[0].extent.extent_id == extent_id &&
           read_segments[0].logical_offset == 0 &&
           read_segments[0].logical_length == 4 &&
           materialized == "WXYZ";
}

bool case_restart_bootstrap_fails_when_visible_overlay_payload_is_missing() {
    const auto journal_path = make_unique_catalog_journal_path("restart_missing_payload");
    cleanup_file(journal_path);

    ImmutableExtentCatalog catalog(journal_path);
    ManifestPublicationState publication(journal_path, &catalog);

    uint64_t extent_id = 0;
    if (!stage_literal(catalog, 67, 0, "MISS", &extent_id)) {
        cleanup_file(journal_path);
        return false;
    }

    std::string error;
    if (!publication.publish(
            67,
            ManifestGenerationId{1, 0},
            4,
            ManifestStageBudgetReservation{4, 4, 1, 1, 0, 0},
            &error)) {
        cleanup_file(journal_path);
        return false;
    }

    ManifestJournalRecoveryState recovered{};
    const ManifestJournalLoadResult load_result = load_manifest_recovery_state(journal_path, &recovered);
    if (load_result.status != ManifestJournalLoadStatus::OK) {
        cleanup_file(journal_path);
        return false;
    }

    const auto recovered_head_it = recovered.visible_heads_by_meta_offset.find(67);
    if (recovered_head_it == recovered.visible_heads_by_meta_offset.end()) {
        cleanup_file(journal_path);
        return false;
    }

    std::error_code ec;
    std::filesystem::remove(payload_store_path_for_journal(journal_path), ec);
    if (ec) {
        cleanup_file(journal_path);
        return false;
    }

    ImmutableExtentCatalog recovered_catalog(journal_path);
    ManifestPublicationState recovered_publication(journal_path, &recovered_catalog);
    const bool seed_ok =
        recovered_publication.seed_visible_head(recovered_head_it->second, &error);

    cleanup_file(journal_path);
    return !seed_ok &&
           error.find("hydrate") != std::string::npos &&
           !recovered_publication.visible_head().has_visible_generation &&
           recovered_publication.visible_head().visible_extents.empty() &&
           extent_id != 0;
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
    if (!case_materialize_wal_segment_uses_wal_reader()) {
        std::cerr << "[FAIL] WAL manifest segment should materialize through WAL reader." << std::endl;
        return 1;
    }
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
    if (!case_append_visibility_reads_existing_then_appended_extent()) {
        std::cerr << "[FAIL] Append visibility should preserve older bytes and expose the appended extent." << std::endl;
        return 1;
    }
    if (!case_upload_materialization_uses_visible_generation_not_unpublished_stage()) {
        std::cerr << "[FAIL] Upload materialization should use the published visible generation, not later unpublished bytes."
                  << std::endl;
        return 1;
    }
    if (!case_sparse_gap_with_persisted_base_uses_base_visibility()) {
        std::cerr << "[FAIL] Sparse gaps should read persisted base when base visibility is explicit." << std::endl;
        return 1;
    }
    if (!case_sparse_new_file_gaps_materialize_as_zero_fill()) {
        std::cerr << "[FAIL] Sparse new-file gaps should materialize as zero-fill segments." << std::endl;
        return 1;
    }
    if (!case_restart_bootstrap_rehydrates_visible_overlay_payloads()) {
        std::cerr << "[FAIL] Restart bootstrap should rehydrate visible overlay payloads from durable local storage."
                  << std::endl;
        return 1;
    }
    if (!case_restart_bootstrap_fails_when_visible_overlay_payload_is_missing()) {
        std::cerr << "[FAIL] Restart bootstrap should fail when visible overlay payload is missing."
                  << std::endl;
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
