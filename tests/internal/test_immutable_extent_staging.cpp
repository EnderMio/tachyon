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

}

int main() {
    if (!case_append_stages_multiple_non_overlapping_extents()) {
        std::cerr << "[FAIL] append staging should produce immutable non-overlapping extents." << std::endl;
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

    std::cout << "[PASS] immutable extent staging normalization and visibility invariants hold." << std::endl;
    return 0;
}
