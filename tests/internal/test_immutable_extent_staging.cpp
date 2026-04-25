#include <algorithm>
#include <cassert>
#include <cstdint>
#include <filesystem>
#include <iostream>
#include <string>
#include <system_error>
#include <vector>

#include <unistd.h>

#include "worker/immutable_extent_catalog.hpp"
#include "worker/manifest_journal.hpp"

namespace {

using tachyon::worker::ImmutableExtentCatalog;
using tachyon::worker::ImmutableExtentView;

std::filesystem::path make_unique_catalog_journal_path(const char* case_name) {
    const auto base = std::filesystem::temp_directory_path();
    const auto pid = static_cast<unsigned long long>(::getpid());
    const auto tick = static_cast<unsigned long long>(
        std::filesystem::file_time_type::clock::now().time_since_epoch().count());
    return base / (std::string("tachyon_immutable_extent_staging_") + case_name + "_" +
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

std::string view_bytes(const ImmutableExtentView& view) {
    if (!view.payload) {
        return {};
    }
    const size_t begin = static_cast<size_t>(view.payload_offset);
    const size_t length = static_cast<size_t>(view.record.logical_length);
    if (begin > view.payload->size() || begin + length > view.payload->size()) {
        return {};
    }
    return std::string(view.payload->data() + begin, view.payload->data() + begin + length);
}

bool has_no_overlap(const std::vector<ImmutableExtentView>& extents) {
    for (size_t i = 1; i < extents.size(); ++i) {
        const uint64_t prev_end = extents[i - 1].record.logical_offset + extents[i - 1].record.logical_length;
        if (prev_end > extents[i].record.logical_offset) {
            return false;
        }
    }
    return true;
}

bool case_append_stages_multiple_non_overlapping_extents() {
    const auto journal_path = make_unique_catalog_journal_path("append");
    cleanup_file(journal_path);
    ImmutableExtentCatalog catalog(journal_path);

    uint64_t extent_a = 0;
    uint64_t extent_b = 0;
    if (!stage_literal(catalog, 17, 0, "AAAA", &extent_a)) {
        cleanup_file(journal_path);
        return false;
    }
    if (!stage_literal(catalog, 17, 4, "BBBB", &extent_b)) {
        cleanup_file(journal_path);
        return false;
    }

    auto extents = catalog.snapshot_staged_extents(17);
    cleanup_file(journal_path);
    if (extents.size() != 2 || !has_no_overlap(extents)) {
        return false;
    }
    return extents[0].record.extent_id == extent_a &&
           extents[0].record.logical_offset == 0 &&
           extents[0].record.logical_length == 4 &&
           view_bytes(extents[0]) == "AAAA" &&
           extents[1].record.extent_id == extent_b &&
           extents[1].record.logical_offset == 4 &&
           extents[1].record.logical_length == 4 &&
           view_bytes(extents[1]) == "BBBB";
}

bool case_append_only_staging_appends_one_journal_record_per_new_extent() {
    const auto journal_path = make_unique_catalog_journal_path("append_journal_growth");
    cleanup_file(journal_path);
    ImmutableExtentCatalog catalog(journal_path);
    std::error_code ec;

    uint64_t extent_a = 0;
    uint64_t extent_b = 0;
    uint64_t extent_c = 0;
    if (!stage_literal(catalog, 117, 0, "AAAA", &extent_a)) {
        cleanup_file(journal_path);
        return false;
    }
    const uintmax_t size_after_first = std::filesystem::file_size(journal_path, ec);
    if (ec) {
        cleanup_file(journal_path);
        return false;
    }
    if (!stage_literal(catalog, 117, 4, "BBBB", &extent_b)) {
        cleanup_file(journal_path);
        return false;
    }
    const uintmax_t size_after_second = std::filesystem::file_size(journal_path, ec);
    if (ec) {
        cleanup_file(journal_path);
        return false;
    }
    if (!stage_literal(catalog, 117, 8, "CCCC", &extent_c)) {
        cleanup_file(journal_path);
        return false;
    }
    const uintmax_t size_after_third = std::filesystem::file_size(journal_path, ec);
    if (ec) {
        cleanup_file(journal_path);
        return false;
    }

    const auto extents = catalog.snapshot_staged_extents(117);
    cleanup_file(journal_path);

    return extent_a != 0 &&
           extent_b != 0 &&
           extent_c != 0 &&
           extents.size() == 3 &&
           (size_after_second - size_after_first) == (size_after_third - size_after_second);
}

bool case_overwrite_replaces_prior_extent_for_same_range() {
    const auto journal_path = make_unique_catalog_journal_path("overwrite");
    cleanup_file(journal_path);
    ImmutableExtentCatalog catalog(journal_path);

    uint64_t old_extent = 0;
    uint64_t new_extent = 0;
    if (!stage_literal(catalog, 18, 0, "OLD!", &old_extent)) {
        cleanup_file(journal_path);
        return false;
    }
    if (!stage_literal(catalog, 18, 0, "NEW!", &new_extent)) {
        cleanup_file(journal_path);
        return false;
    }

    auto extents = catalog.snapshot_staged_extents(18);
    cleanup_file(journal_path);
    if (extents.size() != 1) {
        return false;
    }
    return extents[0].record.extent_id == new_extent &&
           extents[0].record.extent_id != old_extent &&
           extents[0].record.logical_offset == 0 &&
           extents[0].record.logical_length == 4 &&
           view_bytes(extents[0]) == "NEW!";
}

bool case_overlap_normalization_splits_residual_ranges() {
    const auto journal_path = make_unique_catalog_journal_path("overlap");
    cleanup_file(journal_path);
    ImmutableExtentCatalog catalog(journal_path);

    uint64_t left_extent = 0;
    uint64_t right_extent = 0;
    uint64_t overlap_extent = 0;
    if (!stage_literal(catalog, 19, 0, "AAAA", &left_extent)) {
        cleanup_file(journal_path);
        return false;
    }
    if (!stage_literal(catalog, 19, 4, "BBBB", &right_extent)) {
        cleanup_file(journal_path);
        return false;
    }
    if (!stage_literal(catalog, 19, 2, "CCCC", &overlap_extent)) {
        cleanup_file(journal_path);
        return false;
    }

    auto extents = catalog.snapshot_staged_extents(19);
    cleanup_file(journal_path);
    if (extents.size() != 3 || !has_no_overlap(extents)) {
        return false;
    }

    const bool left_ok = extents[0].record.extent_id == left_extent &&
                         extents[0].record.logical_offset == 0 &&
                         extents[0].record.logical_length == 2 &&
                         view_bytes(extents[0]) == "AA";
    const bool middle_ok = extents[1].record.extent_id == overlap_extent &&
                           extents[1].record.logical_offset == 2 &&
                           extents[1].record.logical_length == 4 &&
                           view_bytes(extents[1]) == "CCCC";
    const bool right_ok = extents[2].record.extent_id == right_extent &&
                          extents[2].record.logical_offset == 6 &&
                          extents[2].record.logical_length == 2 &&
                          view_bytes(extents[2]) == "BB";
    return left_ok && middle_ok && right_ok;
}

bool case_aborted_stage_keeps_extents_invisible() {
    const auto journal_path = make_unique_catalog_journal_path("abort");
    cleanup_file(journal_path);
    ImmutableExtentCatalog catalog(journal_path);

    uint64_t extent_a = 0;
    uint64_t extent_b = 0;
    if (!stage_literal(catalog, 20, 0, "AAAA", &extent_a)) {
        cleanup_file(journal_path);
        return false;
    }
    if (!stage_literal(catalog, 20, 4, "BBBB", &extent_b)) {
        cleanup_file(journal_path);
        return false;
    }

    catalog.discard_staged_extents(20);

    auto extents = catalog.snapshot_staged_extents(20);
    tachyon::worker::ImmutableExtentView view{};
    const bool found_a = catalog.try_get_extent(extent_a, &view);
    const bool found_b = catalog.try_get_extent(extent_b, &view);
    cleanup_file(journal_path);

    return extents.empty() && !found_a && !found_b;
}

bool case_stage_writes_payload_to_local_durable_store() {
    const auto journal_path = make_unique_catalog_journal_path("durable_payload");
    cleanup_file(journal_path);

    ImmutableExtentCatalog catalog(journal_path);

    uint64_t extent_id = 0;
    if (!stage_literal(catalog, 21, 0, "DATA", &extent_id)) {
        cleanup_file(journal_path);
        return false;
    }

    const std::filesystem::path payload_path = payload_store_path_for_journal(journal_path);
    std::error_code ec;
    const bool exists = std::filesystem::exists(payload_path, ec);
    if (ec) {
        cleanup_file(journal_path);
        return false;
    }
    const uintmax_t payload_size = std::filesystem::file_size(payload_path, ec);
    if (ec) {
        cleanup_file(journal_path);
        return false;
    }

    tachyon::worker::ImmutableExtentView view{};
    const bool found = catalog.try_get_extent(extent_id, &view);

    cleanup_file(journal_path);
    return found && exists && payload_size >= 4;
}

bool case_materialize_staged_range_uses_latest_frozen_overlay() {
    const auto journal_path = make_unique_catalog_journal_path("materialize_range");
    cleanup_file(journal_path);

    ImmutableExtentCatalog catalog(journal_path);

    uint64_t old_extent = 0;
    uint64_t new_extent = 0;
    if (!stage_literal(catalog, 22, 0, "ABCDEF", &old_extent)) {
        cleanup_file(journal_path);
        return false;
    }
    if (!stage_literal(catalog, 22, 2, "XY", &new_extent)) {
        cleanup_file(journal_path);
        return false;
    }

    std::vector<char> materialized;
    std::string error;
    const bool ok = catalog.materialize_staged_range(22, 0, 6, &materialized, &error);
    cleanup_file(journal_path);
    return ok &&
           error.empty() &&
           std::string(materialized.begin(), materialized.end()) == "ABXYEF";
}

bool case_batch_stage_extents_syncs_payload_and_journal_once() {
    const auto journal_path = make_unique_catalog_journal_path("batch_stage_sync");
    cleanup_file(journal_path);

    ImmutableExtentCatalog catalog(journal_path);
    const std::string first = "AAAA";
    const std::string second = "BBBB";
    const std::string third = "CCCC";
    std::vector<tachyon::worker::ImmutableExtentStageRequest> requests{
        {0, 0, first.data(), first.size()},
        {4, 4, second.data(), second.size()},
        {8, 8, third.data(), third.size()},
    };

    std::vector<uint64_t> extent_ids;
    std::string error;
    const bool staged = catalog.stage_extents(133, requests, &extent_ids, &error);
    if (!staged || !error.empty() || extent_ids.size() != 3) {
        cleanup_file(journal_path);
        return false;
    }

    const auto metrics = catalog.metrics();
    auto extents = catalog.snapshot_staged_extents(133);
    tachyon::worker::manifest_journal::ManifestJournalRecoveryState recovered{};
    const auto load_result =
        tachyon::worker::manifest_journal::load_manifest_recovery_state(journal_path, &recovered);

    const bool recovered_all =
        load_result.status == tachyon::worker::manifest_journal::ManifestJournalLoadStatus::OK &&
        recovered.staged_extents_by_id.find(extent_ids[0]) != recovered.staged_extents_by_id.end() &&
        recovered.staged_extents_by_id.find(extent_ids[1]) != recovered.staged_extents_by_id.end() &&
        recovered.staged_extents_by_id.find(extent_ids[2]) != recovered.staged_extents_by_id.end();

    cleanup_file(journal_path);
    return metrics.payload_store_fsync_count == 1 &&
           metrics.staged_record_journal_fsync_count == 1 &&
           extents.size() == 3 &&
           view_bytes(extents[0]) == "AAAA" &&
           view_bytes(extents[1]) == "BBBB" &&
           view_bytes(extents[2]) == "CCCC" &&
           recovered_all;
}

}

int main() {
    if (!case_append_stages_multiple_non_overlapping_extents()) {
        std::cerr << "[FAIL] append staging should produce immutable non-overlapping extents." << std::endl;
        return 1;
    }
    if (!case_append_only_staging_appends_one_journal_record_per_new_extent()) {
        std::cerr << "[FAIL] append-only staging should not re-append unchanged prior extents."
                  << std::endl;
        return 1;
    }
    if (!case_overwrite_replaces_prior_extent_for_same_range()) {
        std::cerr << "[FAIL] overwrite staging should replace prior extent authority." << std::endl;
        return 1;
    }
    if (!case_overlap_normalization_splits_residual_ranges()) {
        std::cerr << "[FAIL] overlap staging should normalize and preserve residual ranges." << std::endl;
        return 1;
    }
    if (!case_aborted_stage_keeps_extents_invisible()) {
        std::cerr << "[FAIL] aborted staging should keep extents invisible." << std::endl;
        return 1;
    }
    if (!case_stage_writes_payload_to_local_durable_store()) {
        std::cerr << "[FAIL] staging should persist immutable payload bytes into local durable storage."
                  << std::endl;
        return 1;
    }
    if (!case_materialize_staged_range_uses_latest_frozen_overlay()) {
        std::cerr << "[FAIL] materialized staged range should use latest frozen overlay bytes."
                  << std::endl;
        return 1;
    }
    if (!case_batch_stage_extents_syncs_payload_and_journal_once()) {
        std::cerr << "[FAIL] batch staging should sync payload and staged-record journal once while preserving recovery records."
                  << std::endl;
        return 1;
    }

    std::cout << "[PASS] immutable extent staging normalization and visibility invariants hold." << std::endl;
    return 0;
}
