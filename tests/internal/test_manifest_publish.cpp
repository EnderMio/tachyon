#include <cstdint>
#include <filesystem>
#include <iostream>
#include <string>
#include <system_error>
#include <unordered_map>
#include <vector>

#include <unistd.h>

#include "worker/manifest_journal.hpp"

namespace {

using tachyon::worker::ImmutableExtentCatalog;
using tachyon::worker::ImmutableExtentView;
using namespace tachyon::worker::manifest_journal;

std::filesystem::path make_unique_catalog_journal_path(const char* case_name) {
    const auto base = std::filesystem::temp_directory_path();
    const auto pid = static_cast<unsigned long long>(::getpid());
    const auto tick = static_cast<unsigned long long>(
        std::filesystem::file_time_type::clock::now().time_since_epoch().count());
    return base / (std::string("tachyon_manifest_publish_") + case_name + "_" +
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

std::string visible_bytes(const ManifestVisibleExtent& extent) {
    if (!extent.payload) {
        return {};
    }
    const size_t begin = static_cast<size_t>(extent.payload_offset);
    const size_t length = static_cast<size_t>(extent.extent.logical_length);
    if (begin > extent.payload->size() || begin + length > extent.payload->size()) {
        return {};
    }
    return std::string(extent.payload->data() + begin, extent.payload->data() + begin + length);
}

struct TestPublicationRegistry {
    std::filesystem::path journal_path;
    ImmutableExtentCatalog* catalog;
    std::unordered_map<uint32_t, ManifestPublicationState> states_by_meta_offset;
};

ManifestPublicationState& ensure_publication_state(TestPublicationRegistry& registry,
                                                   uint32_t meta_offset) {
    auto [it, inserted] = registry.states_by_meta_offset.try_emplace(
        meta_offset,
        registry.journal_path,
        registry.catalog);
    (void)inserted;
    return it->second;
}

bool publish_like_per_file_worker(TestPublicationRegistry& registry,
                                  ImmutableExtentCatalog& catalog,
                                  uint32_t meta_offset,
                                  uint64_t visible_file_size,
                                  std::string* error) {
    ManifestPublicationState& publication = ensure_publication_state(registry, meta_offset);
    const auto staged_extents = catalog.snapshot_staged_extents(meta_offset);
    const ManifestVisibleHead& visible_head = publication.visible_head();

    uint64_t staged_bytes = 0;
    for (const ImmutableExtentView& staged : staged_extents) {
        if (staged_bytes > UINT64_MAX - staged.record.logical_length) {
            if (error) {
                *error = "manifest publish staged byte count overflow";
            }
            return false;
        }
        staged_bytes += staged.record.logical_length;
    }

    ManifestGenerationId generation{};
    generation.parent_generation =
        visible_head.has_visible_generation ? visible_head.generation.generation : 0;
    generation.generation = generation.parent_generation + 1;

    return publication.publish(
        meta_offset,
        generation,
        visible_file_size,
        ManifestStageBudgetReservation{
            staged_bytes,
            staged_bytes,
            static_cast<uint32_t>(staged_extents.size()),
            static_cast<uint32_t>(staged_extents.size()),
            static_cast<uint32_t>(visible_head.visible_extents.size()),
            static_cast<uint32_t>(visible_head.visible_extents.size()),
        },
        error);
}

bool case_publish_keeps_staged_extents_invisible_until_commit() {
    const auto journal_path = make_unique_catalog_journal_path("ordering");
    cleanup_file(journal_path);

    ImmutableExtentCatalog catalog(journal_path);
    ManifestPublicationState publication(journal_path, &catalog);

    uint64_t extent_a = 0;
    if (!stage_literal(catalog, 41, 0, "AAAA", &extent_a)) {
        cleanup_file(journal_path);
        return false;
    }

    if (publication.visible_head().has_visible_generation) {
        cleanup_file(journal_path);
        return false;
    }
    if (catalog.snapshot_staged_extents(41).size() != 1) {
        cleanup_file(journal_path);
        return false;
    }

    std::string error;
    if (!publication.publish(
            41,
            ManifestGenerationId{1, 0},
            4,
            ManifestStageBudgetReservation{4, 4, 1, 1, 0, 0},
            &error)) {
        cleanup_file(journal_path);
        return false;
    }

    const ManifestVisibleHead& visible = publication.visible_head();
    const auto staged_after_publish = catalog.snapshot_staged_extents(41);
    cleanup_file(journal_path);

    return visible.has_visible_generation &&
           visible.generation.generation == 1 &&
           visible.generation.parent_generation == 0 &&
           visible.visible_file_size == 4 &&
           visible.retired_extent_ids.empty() &&
           visible.visible_extents.size() == 1 &&
           visible.visible_extents[0].extent.extent_id == extent_a &&
           visible.visible_extents[0].extent.generation.generation == 1 &&
           visible.visible_extents[0].extent.logical_offset == 0 &&
           visible.visible_extents[0].extent.logical_length == 4 &&
           visible_bytes(visible.visible_extents[0]) == "AAAA" &&
           staged_after_publish.empty();
}

bool case_overwrite_publish_retires_fully_superseded_extent() {
    const auto journal_path = make_unique_catalog_journal_path("overwrite");
    cleanup_file(journal_path);

    ImmutableExtentCatalog catalog(journal_path);
    ManifestPublicationState publication(journal_path, &catalog);

    uint64_t old_extent = 0;
    if (!stage_literal(catalog, 42, 0, "OLD!", &old_extent)) {
        cleanup_file(journal_path);
        return false;
    }

    std::string error;
    if (!publication.publish(
            42,
            ManifestGenerationId{11, 10},
            4,
            ManifestStageBudgetReservation{4, 4, 1, 1, 0, 0},
            &error)) {
        cleanup_file(journal_path);
        return false;
    }

    uint64_t new_extent = 0;
    if (!stage_literal(catalog, 42, 0, "NEW!", &new_extent)) {
        cleanup_file(journal_path);
        return false;
    }

    if (!publication.publish(
            42,
            ManifestGenerationId{12, 11},
            4,
            ManifestStageBudgetReservation{4, 4, 1, 1, 1, 1},
            &error)) {
        cleanup_file(journal_path);
        return false;
    }

    const ManifestVisibleHead& visible = publication.visible_head();
    cleanup_file(journal_path);

    return visible.has_visible_generation &&
           visible.generation.generation == 12 &&
           visible.visible_extents.size() == 1 &&
           visible.visible_extents[0].extent.extent_id == new_extent &&
           visible.visible_extents[0].extent.logical_offset == 0 &&
           visible.retired_extent_ids.size() == 1 &&
           visible.retired_extent_ids[0] == old_extent;
}

bool case_truncate_publish_updates_visible_file_size() {
    const auto journal_path = make_unique_catalog_journal_path("truncate");
    cleanup_file(journal_path);

    ImmutableExtentCatalog catalog(journal_path);
    ManifestPublicationState publication(journal_path, &catalog);

    uint64_t extent_a = 0;
    uint64_t extent_b = 0;
    if (!stage_literal(catalog, 43, 0, "AAAA", &extent_a) ||
        !stage_literal(catalog, 43, 4, "BBBB", &extent_b)) {
        cleanup_file(journal_path);
        return false;
    }

    std::string error;
    if (!publication.publish(
            43,
            ManifestGenerationId{21, 20},
            8,
            ManifestStageBudgetReservation{8, 8, 2, 2, 0, 0},
            &error)) {
        cleanup_file(journal_path);
        return false;
    }

    if (!publication.publish(
            43,
            ManifestGenerationId{22, 21},
            4,
            ManifestStageBudgetReservation{0, 0, 0, 0, 1, 1},
            &error)) {
        cleanup_file(journal_path);
        return false;
    }

    const ManifestVisibleHead& visible = publication.visible_head();
    cleanup_file(journal_path);

    return visible.has_visible_generation &&
           visible.generation.generation == 22 &&
           visible.visible_file_size == 4 &&
           visible.visible_extents.size() == 1 &&
           visible.visible_extents[0].extent.extent_id == extent_a &&
           visible.retired_extent_ids.size() == 1 &&
           visible.retired_extent_ids[0] == extent_b;
}

bool case_failed_publish_rolls_back_visible_head() {
    const auto journal_path = make_unique_catalog_journal_path("rollback");
    cleanup_file(journal_path);

    ImmutableExtentCatalog catalog(journal_path);
    ManifestPublicationState publication(journal_path, &catalog);

    uint64_t extent_a = 0;
    if (!stage_literal(catalog, 44, 0, "AAAA", &extent_a)) {
        cleanup_file(journal_path);
        return false;
    }

    std::string error;
    if (!publication.publish(
            44,
            ManifestGenerationId{31, 30},
            4,
            ManifestStageBudgetReservation{4, 4, 1, 1, 0, 0},
            &error)) {
        cleanup_file(journal_path);
        return false;
    }

    uint64_t extent_b = 0;
    if (!stage_literal(catalog, 44, 4, "BBBB", &extent_b)) {
        cleanup_file(journal_path);
        return false;
    }

    publication.set_journal_appender(
        [](const std::filesystem::path&, const ManifestPublishedGenerationRecord&, std::string* out_error) {
            if (out_error) {
                *out_error = "injected manifest journal append failure";
            }
            return false;
        });

    if (publication.publish(
            44,
            ManifestGenerationId{32, 31},
            8,
            ManifestStageBudgetReservation{4, 4, 1, 1, 0, 0},
            &error)) {
        cleanup_file(journal_path);
        return false;
    }

    const ManifestVisibleHead& visible = publication.visible_head();
    const auto staged_after_failure = catalog.snapshot_staged_extents(44);
    cleanup_file(journal_path);

    return error == "injected manifest journal append failure" &&
           visible.has_visible_generation &&
           visible.generation.generation == 31 &&
           visible.visible_file_size == 4 &&
           visible.visible_extents.size() == 1 &&
           visible.visible_extents[0].extent.extent_id == extent_a &&
           staged_after_failure.size() == 1 &&
           staged_after_failure[0].record.extent_id == extent_b;
}

bool case_publish_isolated_per_meta_offset() {
    const auto journal_path = make_unique_catalog_journal_path("per_file");
    cleanup_file(journal_path);

    ImmutableExtentCatalog catalog(journal_path);
    TestPublicationRegistry registry{journal_path, &catalog, {}};

    uint64_t extent_a = 0;
    uint64_t extent_b = 0;
    if (!stage_literal(catalog, 51, 0, "AAAA", &extent_a) ||
        !stage_literal(catalog, 52, 0, "BBBB", &extent_b)) {
        cleanup_file(journal_path);
        return false;
    }

    std::string error;
    if (!publish_like_per_file_worker(registry, catalog, 51, 4, &error)) {
        cleanup_file(journal_path);
        return false;
    }
    if (!publish_like_per_file_worker(registry, catalog, 52, 4, &error)) {
        cleanup_file(journal_path);
        return false;
    }

    const ManifestVisibleHead& visible_a = ensure_publication_state(registry, 51).visible_head();
    const ManifestVisibleHead& visible_b = ensure_publication_state(registry, 52).visible_head();
    cleanup_file(journal_path);

    return visible_a.has_visible_generation &&
           visible_a.generation.generation == 1 &&
           visible_a.generation.parent_generation == 0 &&
           visible_a.visible_file_size == 4 &&
           visible_a.visible_extents.size() == 1 &&
           visible_a.visible_extents[0].extent.extent_id == extent_a &&
           visible_b.has_visible_generation &&
           visible_b.generation.generation == 1 &&
           visible_b.generation.parent_generation == 0 &&
           visible_b.visible_file_size == 4 &&
           visible_b.visible_extents.size() == 1 &&
           visible_b.visible_extents[0].extent.extent_id == extent_b;
}

}

int main() {
    if (!case_publish_keeps_staged_extents_invisible_until_commit()) {
        std::cerr << "[FAIL] staged extents should stay invisible until durable publish succeeds." << std::endl;
        return 1;
    }
    if (!case_overwrite_publish_retires_fully_superseded_extent()) {
        std::cerr << "[FAIL] overwrite publish should retire fully superseded extents." << std::endl;
        return 1;
    }
    if (!case_truncate_publish_updates_visible_file_size()) {
        std::cerr << "[FAIL] truncate publish should advance manifest head and visible file size." << std::endl;
        return 1;
    }
    if (!case_failed_publish_rolls_back_visible_head()) {
        std::cerr << "[FAIL] failed publish should leave the prior visible generation authoritative." << std::endl;
        return 1;
    }
    if (!case_publish_isolated_per_meta_offset()) {
        std::cerr << "[FAIL] publish state should stay isolated per meta_offset." << std::endl;
        return 1;
    }

    std::cout << "[PASS] manifest publish ordering, retirement, truncate, and rollback invariants hold." << std::endl;
    return 0;
}
