#include <atomic>
#include <algorithm>
#include <cstdint>
#include <cstring>
#include <filesystem>
#include <iostream>
#include <sstream>
#include <string>
#include <system_error>
#include <unordered_map>
#include <vector>

#include <unistd.h>

#include "core/config.hpp"
#include "core/local_wal.hpp"
#include "core/layout.hpp"
#include "worker/manifest_publication_runtime.hpp"
#include "worker/manifest_journal.hpp"
#include "worker/wal_reference_registry.hpp"

namespace {

using tachyon::worker::ImmutableExtentCatalog;
using tachyon::worker::ImmutableExtentStageRequest;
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
    std::filesystem::remove(std::filesystem::path(path.string() + ".payload"), ec);
}

void cleanup_wal_segments(const std::filesystem::path& wal_path) {
    std::error_code ec;
    std::filesystem::remove(wal_path, ec);
    const auto parent = wal_path.parent_path().empty()
                            ? std::filesystem::path(".")
                            : wal_path.parent_path();
    if (!std::filesystem::exists(parent, ec)) {
        return;
    }
    const std::string prefix = wal_path.filename().string() + ".seg.";
    for (const auto& entry : std::filesystem::directory_iterator(parent, ec)) {
        if (ec) {
            return;
        }
        if (entry.path().filename().string().rfind(prefix, 0) == 0) {
            std::filesystem::remove(entry.path(), ec);
        }
    }
}

bool append_wal_ref(const std::filesystem::path& wal_path,
                    uint32_t file_id,
                    uint64_t tx_id,
                    uint64_t logical_offset,
                    uint32_t write_epoch,
                    const std::vector<char>& data,
                    tachyon::core::local_wal::DurableRangeRef* out_ref) {
    tachyon::core::local_wal::AppendResult append_result{};
    std::string error;
    const bool ok = tachyon::core::local_wal::append_transaction(
        wal_path,
        tachyon::core::local_wal::AppendRequest{
            .file_id = file_id,
            .tx_id = tx_id,
            .visible_file_size = logical_offset + static_cast<uint64_t>(data.size()),
            .writes = {
                tachyon::core::local_wal::WriteRange{
                    .file_offset = logical_offset,
                    .write_epoch = write_epoch,
                    .data = data,
                },
            },
        },
        &append_result,
        &error);
    if (!ok || append_result.refs.size() != 1) {
        return false;
    }
    if (out_ref) {
        *out_ref = append_result.refs.front();
    }
    return true;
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

bool create_wal_alias(ImmutableExtentCatalog& catalog,
                      uint32_t meta_offset,
                      uint64_t logical_offset,
                      uint64_t length,
                      uint64_t tx_id,
                      uint64_t wal_record_offset,
                      uint64_t wal_payload_offset,
                      uint32_t write_epoch,
                      uint64_t* out_extent_id) {
    std::vector<ImmutableExtentView> aliases;
    std::string error;
    if (!catalog.create_extent_aliases(
            meta_offset,
            {tachyon::worker::ImmutableExtentAliasRequest{
                .logical_offset = logical_offset,
                .logical_length = length,
                .storage_offset = logical_offset,
                .storage_length = length,
                .durable_payload_offset = wal_record_offset + wal_payload_offset,
                .durable_payload_length = length,
                .source = ManifestExtentSource::WAL,
                .source_offset = wal_record_offset + wal_payload_offset,
                .source_length = length,
                .wal_tx_id = tx_id,
                .wal_record_offset = wal_record_offset,
                .wal_payload_offset = wal_payload_offset,
                .wal_payload_length = length,
                .write_epoch = write_epoch,
                .payload_offset = 0,
                .payload = nullptr,
            }},
            &aliases,
            &error)) {
        return false;
    }
    if (aliases.size() != 1) {
        return false;
    }
    if (out_extent_id) {
        *out_extent_id = aliases.front().record.extent_id;
    }
    return true;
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

bool visible_extents_have_no_overlap(const ManifestVisibleHead& head) {
    std::vector<std::pair<uint64_t, uint64_t>> ranges;
    ranges.reserve(head.visible_extents.size());
    for (const ManifestVisibleExtent& extent : head.visible_extents) {
        if (extent.extent.logical_length == 0) {
            continue;
        }
        const uint64_t start = extent.extent.logical_offset;
        if (start > UINT64_MAX - extent.extent.logical_length) {
            return false;
        }
        ranges.emplace_back(start, start + extent.extent.logical_length);
    }
    std::sort(ranges.begin(), ranges.end());
    uint64_t previous_end = 0;
    bool has_previous = false;
    for (const auto& range : ranges) {
        if (has_previous && range.first < previous_end) {
            return false;
        }
        previous_end = range.second;
        has_previous = true;
    }
    return true;
}

std::string materialize_visible_bytes(const ManifestVisibleHead& head,
                                      uint64_t logical_offset,
                                      uint64_t logical_length) {
    std::vector<ManifestReadSegment> segments;
    std::string error;
    if (!resolve_read_segments_for_visible_manifest(
            head,
            logical_offset,
            logical_length,
            &segments,
            &error)) {
        return {};
    }

    std::string out(static_cast<size_t>(logical_length), '\0');
    for (const ManifestReadSegment& segment : segments) {
        if (segment.source != ManifestReadSource::EXTENT || !segment.payload) {
            return {};
        }
        const size_t dst = static_cast<size_t>(segment.logical_offset - logical_offset);
        const size_t src = static_cast<size_t>(segment.payload_offset);
        const size_t len = static_cast<size_t>(segment.logical_length);
        if (src > segment.payload->size() || len > segment.payload->size() - src ||
            dst > out.size() || len > out.size() - dst) {
            return {};
        }
        std::memcpy(out.data() + dst, segment.payload->data() + src, len);
    }
    return out;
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
           visible.visible_extents[0].source == ManifestExtentSource::PAYLOAD_STORE &&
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

bool case_partial_overwrite_publish_uses_delta_overlay_and_recovers() {
    const auto journal_path = make_unique_catalog_journal_path("partial_overwrite_delta");
    cleanup_file(journal_path);

    ImmutableExtentCatalog catalog(journal_path);
    ManifestPublicationState publication(journal_path, &catalog);

    uint64_t base_extent = 0;
    if (!stage_literal(catalog, 45, 0, "ABCDEFGHIJ", &base_extent)) {
        cleanup_file(journal_path);
        return false;
    }

    std::string error;
    if (!publication.publish(
            45,
            ManifestGenerationId{1, 0},
            10,
            ManifestStageBudgetReservation{10, 10, 1, 1, 0, 0},
            &error)) {
        cleanup_file(journal_path);
        return false;
    }

    uint64_t patch_extent = 0;
    if (!stage_literal(catalog, 45, 4, "xy", &patch_extent)) {
        cleanup_file(journal_path);
        return false;
    }

    if (!publication.publish(
            45,
            ManifestGenerationId{2, 1},
            10,
            ManifestStageBudgetReservation{2, 2, 1, 1, 1, 1},
            &error)) {
        cleanup_file(journal_path);
        return false;
    }

    const ManifestVisibleHead live_head = publication.visible_head();
    const bool live_ok =
        live_head.has_visible_generation &&
        live_head.generation.generation == 2 &&
        live_head.visible_file_size == 10 &&
        live_head.visible_extents.size() == 2 &&
        live_head.retired_extent_ids.empty() &&
        !visible_extents_have_no_overlap(live_head) &&
        materialize_visible_bytes(live_head, 0, 10) == "ABCDxyGHIJ";

    ManifestJournalRecoveryState recovered{};
    const ManifestJournalLoadResult load_result =
        load_manifest_recovery_state(journal_path, &recovered);
    const auto recovered_it = recovered.visible_heads_by_meta_offset.find(45);
    if (load_result.status != ManifestJournalLoadStatus::OK ||
        recovered_it == recovered.visible_heads_by_meta_offset.end()) {
        cleanup_file(journal_path);
        return false;
    }

    ImmutableExtentCatalog recovered_catalog(journal_path);
    ManifestPublicationState recovered_publication(journal_path, &recovered_catalog);
    if (!recovered_publication.seed_visible_head(recovered_it->second, &error)) {
        cleanup_file(journal_path);
        return false;
    }

    const ManifestVisibleHead recovered_head = recovered_publication.visible_head();
    const bool recovered_ok =
        recovered_head.has_visible_generation &&
        recovered_head.generation.generation == 2 &&
        recovered_head.visible_extents.size() == 2 &&
        !visible_extents_have_no_overlap(recovered_head) &&
        materialize_visible_bytes(recovered_head, 0, 10) == "ABCDxyGHIJ";

    cleanup_file(journal_path);
    return live_ok && recovered_ok && base_extent != 0 && patch_extent != 0;
}

bool case_deferred_staged_records_publish_replays_after_recovery() {
    const auto journal_path = make_unique_catalog_journal_path("deferred_stage_delta");
    cleanup_file(journal_path);

    ImmutableExtentCatalog catalog(journal_path);
    ManifestPublicationState publication(journal_path, &catalog);
    const std::string left = "AAAA";
    const std::string right = "BBBB";
    std::vector<ImmutableExtentStageRequest> requests{
        {0, 0, left.data(), left.size()},
        {4, 4, right.data(), right.size()},
    };
    std::vector<uint64_t> extent_ids;
    std::string error;
    if (!catalog.stage_extents_deferred_journal(46, requests, &extent_ids, &error)) {
        cleanup_file(journal_path);
        return false;
    }

    const auto metrics_after_stage = catalog.metrics();
    if (!publication.publish(
            46,
            ManifestGenerationId{1, 0},
            8,
            ManifestStageBudgetReservation{8, 8, 2, 2, 0, 0},
            &error)) {
        cleanup_file(journal_path);
        return false;
    }

    ManifestJournalRecoveryState recovered{};
    const ManifestJournalLoadResult load_result =
        load_manifest_recovery_state(journal_path, &recovered);
    const auto recovered_it = recovered.visible_heads_by_meta_offset.find(46);
    if (load_result.status != ManifestJournalLoadStatus::OK ||
        recovered_it == recovered.visible_heads_by_meta_offset.end()) {
        cleanup_file(journal_path);
        return false;
    }

    ImmutableExtentCatalog recovered_catalog(journal_path);
    ManifestPublicationState recovered_publication(journal_path, &recovered_catalog);
    if (!recovered_publication.seed_visible_head(recovered_it->second, &error)) {
        cleanup_file(journal_path);
        return false;
    }

    const ManifestVisibleHead recovered_head = recovered_publication.visible_head();
    cleanup_file(journal_path);
    return metrics_after_stage.payload_store_fsync_count == 1 &&
           metrics_after_stage.staged_record_journal_fsync_count == 0 &&
           extent_ids.size() == 2 &&
           recovered_head.has_visible_generation &&
           recovered_head.visible_extents.size() == 2 &&
           materialize_visible_bytes(recovered_head, 0, 8) == "AAAABBBB";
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

bool case_local_durable_publish_advances_visible_generation() {
    const auto journal_path = make_unique_catalog_journal_path("local_durable_success");
    cleanup_file(journal_path);

    ImmutableExtentCatalog catalog(journal_path);
    ManifestPublicationRegistry registry{};
    registry.journal_path = journal_path;
    registry.catalog = &catalog;

    auto* old_catalog = g_immutable_extent_catalog.exchange(&catalog, std::memory_order_acq_rel);
    auto* old_registry =
        g_manifest_publication_registry.exchange(&registry, std::memory_order_acq_rel);

    FileMeta meta{};
    std::strncpy(meta.filename, "/tachyon/local_durable_success.dat", sizeof(meta.filename) - 1);
    meta.file_size = 4;
    meta.local_visible_generation.store(0, std::memory_order_release);
    meta.remote_committed_generation.store(0, std::memory_order_release);
    meta.remote_closeout_reserved_generation.store(0, std::memory_order_release);
    meta.file_crc32_file_size.store(0, std::memory_order_release);

    uint64_t extent_id = 0;
    std::string error;
    const bool staged = stage_literal(catalog, 61, 0, "DATA", &extent_id);
    const bool published =
        staged && maybe_publish_manifest_generation(61, &meta, "LOCAL_DURABLE_STAGE", &error);

    const auto* state =
        ensure_manifest_publication_state_locked(&registry, 61);
    const bool ok =
        published &&
        error.empty() &&
        state != nullptr &&
        state->visible_head().has_visible_generation &&
        state->visible_head().generation.generation == 1 &&
        state->visible_head().visible_file_size == 4 &&
        state->visible_head().visible_extents.size() == 1 &&
        state->visible_head().visible_extents[0].extent.extent_id == extent_id &&
        meta.local_visible_generation.load(std::memory_order_acquire) == 1 &&
        meta.remote_committed_generation.load(std::memory_order_acquire) == 0 &&
        meta.remote_closeout_reserved_generation.load(std::memory_order_acquire) == 0 &&
        meta.file_crc32_file_size.load(std::memory_order_acquire) == 0 &&
        catalog.snapshot_staged_extents(61).empty();

    g_manifest_publication_registry.store(old_registry, std::memory_order_release);
    g_immutable_extent_catalog.store(old_catalog, std::memory_order_release);
    cleanup_file(journal_path);
    return ok;
}

bool case_local_durable_publish_reports_publish_failure() {
    const auto journal_path = make_unique_catalog_journal_path("local_durable_failure");
    cleanup_file(journal_path);

    ImmutableExtentCatalog catalog(journal_path);
    ManifestPublicationRegistry registry{};
    registry.journal_path = journal_path;
    registry.catalog = &catalog;

    auto* old_catalog = g_immutable_extent_catalog.exchange(&catalog, std::memory_order_acq_rel);
    auto* old_registry =
        g_manifest_publication_registry.exchange(&registry, std::memory_order_acq_rel);

    FileMeta meta{};
    std::strncpy(meta.filename, "/tachyon/local_durable_failure.dat", sizeof(meta.filename) - 1);
    meta.file_size = 4;
    meta.local_visible_generation.store(0, std::memory_order_release);
    meta.remote_committed_generation.store(0, std::memory_order_release);
    meta.remote_closeout_reserved_generation.store(0, std::memory_order_release);
    meta.file_crc32_file_size.store(0, std::memory_order_release);

    std::string setup_error;
    if (!stage_literal(catalog, 62, 0, "FAIL", nullptr)) {
        g_manifest_publication_registry.store(old_registry, std::memory_order_release);
        g_immutable_extent_catalog.store(old_catalog, std::memory_order_release);
        cleanup_file(journal_path);
        return false;
    }

    {
        std::lock_guard<std::mutex> guard(registry.mutex);
        auto* publication_state = ensure_manifest_publication_state_locked(&registry, 62);
        if (!publication_state) {
            g_manifest_publication_registry.store(old_registry, std::memory_order_release);
            g_immutable_extent_catalog.store(old_catalog, std::memory_order_release);
            cleanup_file(journal_path);
            return false;
        }
        publication_state->set_journal_appender(
            [](const std::filesystem::path&, const ManifestPublishedGenerationRecord&, std::string* out_error) {
                if (out_error) {
                    *out_error = "injected manifest journal append failure";
                }
                return false;
            });
    }

    std::string error;
    const bool published =
        maybe_publish_manifest_generation(62, &meta, "LOCAL_DURABLE_STAGE", &error);

    const auto* state =
        ensure_manifest_publication_state_locked(&registry, 62);
    const bool ok =
        !published &&
        error == "injected manifest journal append failure" &&
        state != nullptr &&
        !state->visible_head().has_visible_generation &&
        meta.local_visible_generation.load(std::memory_order_acquire) == 0 &&
        meta.remote_committed_generation.load(std::memory_order_acquire) == 0 &&
        meta.remote_closeout_reserved_generation.load(std::memory_order_acquire) == 0 &&
        meta.file_crc32_file_size.load(std::memory_order_acquire) == 0 &&
        catalog.snapshot_staged_extents(62).size() == 1;

    g_manifest_publication_registry.store(old_registry, std::memory_order_release);
    g_immutable_extent_catalog.store(old_catalog, std::memory_order_release);
    cleanup_file(journal_path);
    return ok;
}

bool case_bootstrap_recovery_hydrates_file_meta_visible_generation_on_publish_fast_path() {
    const auto journal_path = make_unique_catalog_journal_path("bootstrap_hydrate_fast_path");
    cleanup_file(journal_path);

    ImmutableExtentCatalog catalog(journal_path);
    ManifestPublicationRegistry registry{};
    registry.journal_path = journal_path;
    registry.catalog = &catalog;

    tachyon::worker::manifest_journal::ManifestRecoveredFileState recovered{};
    recovered.has_visible_generation = true;
    recovered.visible_generation = ManifestGenerationId{7, 6};
    recovered.visible_file_size = 4;
    registry.bootstrap_recovery_states_by_meta_offset.emplace(63, recovered);

    auto* old_catalog = g_immutable_extent_catalog.exchange(&catalog, std::memory_order_acq_rel);
    auto* old_registry =
        g_manifest_publication_registry.exchange(&registry, std::memory_order_acq_rel);

    FileMeta meta{};
    std::strncpy(meta.filename, "/tachyon/bootstrap_hydrate_fast_path.dat", sizeof(meta.filename) - 1);
    meta.file_size = 4;
    meta.local_visible_generation.store(0, std::memory_order_release);
    meta.remote_committed_generation.store(0, std::memory_order_release);
    meta.remote_closeout_reserved_generation.store(0, std::memory_order_release);

    std::string error;
    const bool published =
        maybe_publish_manifest_generation(63, &meta, "BOOTSTRAP_FAST_PATH", &error);

    const auto* state =
        ensure_manifest_publication_state_locked(&registry, 63);
    const bool ok =
        published &&
        error.empty() &&
        state != nullptr &&
        state->visible_head().has_visible_generation &&
        state->visible_head().generation.generation == 7 &&
        state->visible_head().generation.parent_generation == 6 &&
        state->visible_head().visible_file_size == 4 &&
        meta.local_visible_generation.load(std::memory_order_acquire) == 7 &&
        meta.remote_committed_generation.load(std::memory_order_acquire) == 0 &&
        meta.remote_closeout_reserved_generation.load(std::memory_order_acquire) == 0;

    g_manifest_publication_registry.store(old_registry, std::memory_order_release);
    g_immutable_extent_catalog.store(old_catalog, std::memory_order_release);
    cleanup_file(journal_path);
    return ok;
}

bool case_snapshot_for_generation_stays_frozen_after_later_publish() {
    const auto journal_path = make_unique_catalog_journal_path("frozen_snapshot");
    cleanup_file(journal_path);

    ImmutableExtentCatalog catalog(journal_path);
    ManifestPublicationState publication(journal_path, &catalog);

    uint64_t extent_v1 = 0;
    if (!stage_literal(catalog, 64, 0, "OLD!", &extent_v1)) {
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

    ManifestVisibleHead frozen_generation_one{};
    if (!publication.copy_visible_generation(1, &frozen_generation_one, &error)) {
        cleanup_file(journal_path);
        return false;
    }

    uint64_t extent_v2 = 0;
    if (!stage_literal(catalog, 64, 0, "NEW!", &extent_v2)) {
        cleanup_file(journal_path);
        return false;
    }
    if (!publication.publish(
            64,
            ManifestGenerationId{2, 1},
            4,
            ManifestStageBudgetReservation{4, 4, 1, 1, 1, 1},
            &error)) {
        cleanup_file(journal_path);
        return false;
    }

    const ManifestVisibleHead live_head = publication.visible_head();
    cleanup_file(journal_path);

    return frozen_generation_one.has_visible_generation &&
           frozen_generation_one.generation.generation == 1 &&
           frozen_generation_one.visible_file_size == 4 &&
           frozen_generation_one.visible_extents.size() == 1 &&
           frozen_generation_one.visible_extents[0].extent.extent_id == extent_v1 &&
           visible_bytes(frozen_generation_one.visible_extents[0]) == "OLD!" &&
           live_head.has_visible_generation &&
           live_head.generation.generation == 2 &&
           live_head.visible_extents.size() == 1 &&
           live_head.visible_extents[0].extent.extent_id == extent_v2 &&
           visible_bytes(live_head.visible_extents[0]) == "NEW!";
}

bool case_unpinned_visible_generations_are_pruned_after_publish() {
    const auto journal_path = make_unique_catalog_journal_path("prune_unpinned_generations");
    cleanup_file(journal_path);

    ImmutableExtentCatalog catalog(journal_path);
    ManifestPublicationState publication(journal_path, &catalog);
    std::string error;

    for (uint64_t generation = 1; generation <= 4; ++generation) {
        uint64_t extent_id = 0;
        const std::string payload = "G" + std::to_string(generation) + "!!";
        if (!stage_literal(catalog, 64, 0, payload, &extent_id)) {
            cleanup_file(journal_path);
            return false;
        }
        (void)extent_id;
        if (!publication.publish(
                64,
                ManifestGenerationId{generation, generation - 1},
                payload.size(),
                ManifestStageBudgetReservation{payload.size(), payload.size(), 1, 1, 1, 1},
                &error)) {
            cleanup_file(journal_path);
            return false;
        }
    }

    ManifestVisibleHead old_generation{};
    const bool old_generation_found =
        publication.copy_visible_generation(1, &old_generation, &error);
    ManifestVisibleHead current_generation{};
    const bool current_generation_found =
        publication.copy_visible_generation(4, &current_generation, &error);
    const bool ok =
        publication.retained_visible_generation_count() == 1 &&
        !old_generation_found &&
        current_generation_found &&
        current_generation.generation.generation == 4;

    cleanup_file(journal_path);
    return ok;
}

bool case_pinned_visible_generation_is_pruned_after_unpin() {
    const auto journal_path = make_unique_catalog_journal_path("prune_after_unpin");
    cleanup_file(journal_path);

    ImmutableExtentCatalog catalog(journal_path);
    ManifestPublicationState publication(journal_path, &catalog);
    std::string error;

    uint64_t extent_v1 = 0;
    if (!stage_literal(catalog, 65, 0, "GEN1", &extent_v1)) {
        cleanup_file(journal_path);
        return false;
    }
    (void)extent_v1;
    if (!publication.publish(
            65,
            ManifestGenerationId{1, 0},
            4,
            ManifestStageBudgetReservation{4, 4, 1, 1, 0, 0},
            &error)) {
        cleanup_file(journal_path);
        return false;
    }

    uint64_t pin_v1 = 0;
    if (!publication.pin_visible_generation(&pin_v1, nullptr)) {
        cleanup_file(journal_path);
        return false;
    }

    uint64_t extent_v2 = 0;
    if (!stage_literal(catalog, 65, 0, "GEN2", &extent_v2)) {
        cleanup_file(journal_path);
        return false;
    }
    (void)extent_v2;
    if (!publication.publish(
            65,
            ManifestGenerationId{2, 1},
            4,
            ManifestStageBudgetReservation{4, 4, 1, 1, 1, 1},
            &error)) {
        cleanup_file(journal_path);
        return false;
    }

    ManifestVisibleHead pinned_generation{};
    const bool pinned_generation_found =
        publication.copy_visible_generation(1, &pinned_generation, &error);
    const bool retained_while_pinned =
        pinned_generation_found &&
        pinned_generation.generation.generation == 1 &&
        publication.retained_visible_generation_count() == 2;

    publication.unpin_visible_generation(pin_v1, nullptr);

    ManifestVisibleHead old_generation{};
    const bool old_generation_found =
        publication.copy_visible_generation(1, &old_generation, &error);
    ManifestVisibleHead current_generation{};
    const bool current_generation_found =
        publication.copy_visible_generation(2, &current_generation, &error);
    const bool ok =
        retained_while_pinned &&
        publication.retained_visible_generation_count() == 1 &&
        !old_generation_found &&
        current_generation_found &&
        current_generation.generation.generation == 2;

    cleanup_file(journal_path);
    return ok;
}

bool case_collect_retained_wal_refs_includes_current_and_pinned_generations() {
    const auto journal_path = make_unique_catalog_journal_path("retained_wal_refs");
    cleanup_file(journal_path);

    ImmutableExtentCatalog catalog(journal_path);
    ManifestPublicationState publication(journal_path, &catalog);
    std::string error;

    uint64_t extent_v1 = 0;
    if (!create_wal_alias(
            catalog,
            66,
            0,
            4,
            401,
            16,
            72,
            1,
            &extent_v1)) {
        cleanup_file(journal_path);
        return false;
    }
    (void)extent_v1;
    if (!publication.publish(
            66,
            ManifestGenerationId{1, 0},
            4,
            ManifestStageBudgetReservation{4, 4, 1, 1, 0, 0},
            &error)) {
        cleanup_file(journal_path);
        return false;
    }

    uint64_t pin_v1 = 0;
    if (!publication.pin_visible_generation(&pin_v1, nullptr)) {
        cleanup_file(journal_path);
        return false;
    }

    uint64_t extent_v2 = 0;
    if (!create_wal_alias(
            catalog,
            66,
            0,
            4,
            402,
            160,
            72,
            2,
            &extent_v2)) {
        cleanup_file(journal_path);
        return false;
    }
    (void)extent_v2;
    if (!publication.publish(
            66,
            ManifestGenerationId{2, 1},
            4,
            ManifestStageBudgetReservation{4, 4, 1, 1, 1, 1},
            &error)) {
        cleanup_file(journal_path);
        return false;
    }

    std::vector<tachyon::core::local_wal::DurableRangeRef> retained_refs;
    publication.collect_retained_wal_refs(&retained_refs);
    const bool found_v1 = std::any_of(
        retained_refs.begin(),
        retained_refs.end(),
        [](const auto& ref) {
            return ref.tx_id == 401 &&
                   ref.wal_record_offset == 16 &&
                   ref.wal_payload_offset == 72 &&
                   ref.wal_payload_length == 4 &&
                   ref.logical_offset == 0 &&
                   ref.logical_length == 4 &&
                   ref.write_epoch == 1;
        });
    const bool found_v2 = std::any_of(
        retained_refs.begin(),
        retained_refs.end(),
        [](const auto& ref) {
            return ref.tx_id == 402 &&
                   ref.wal_record_offset == 160 &&
                   ref.wal_payload_offset == 72 &&
                   ref.wal_payload_length == 4 &&
                   ref.logical_offset == 0 &&
                   ref.logical_length == 4 &&
                   ref.write_epoch == 2;
        });

    publication.unpin_visible_generation(pin_v1, nullptr);
    retained_refs.clear();
    publication.collect_retained_wal_refs(&retained_refs);
    const bool v1_pruned = std::none_of(
        retained_refs.begin(),
        retained_refs.end(),
        [](const auto& ref) {
            return ref.tx_id == 401;
        });
    const bool v2_retained_after_unpin = std::any_of(
        retained_refs.begin(),
        retained_refs.end(),
        [](const auto& ref) {
            return ref.tx_id == 402;
        });

    cleanup_file(journal_path);
    return found_v1 &&
           found_v2 &&
           v1_pruned &&
           v2_retained_after_unpin;
}

bool case_bounded_retention_after_publish_prunes_obsolete_segment_and_keeps_pending() {
    const auto journal_path = make_unique_catalog_journal_path("runtime_wal_retention");
    const auto wal_path = make_unique_catalog_journal_path("runtime_wal_retention_wal");
    cleanup_file(journal_path);
    cleanup_wal_segments(wal_path);

    setenv("TACHYON_PERSISTENCE_MODE", "shm_only", 1);
    setenv("TACHYON_LOCAL_WAL_RETENTION_MODE", "bounded", 1);
    setenv("TACHYON_LOCAL_WAL_SEGMENT_BYTES", "128", 1);
    setenv("TACHYON_LOCAL_WAL_PATH", wal_path.c_str(), 1);
    TachyonConfig::Reload();

    tachyon::core::local_wal::DurableRangeRef obsolete_ref{};
    tachyon::core::local_wal::DurableRangeRef pending_ref{};
    tachyon::core::local_wal::DurableRangeRef current_ref{};
    if (!append_wal_ref(wal_path, 11, 501, 0, 1, {'O', 'L', 'D', '!'}, &obsolete_ref) ||
        !append_wal_ref(wal_path, 12, 502, 0, 1, {'P', 'E', 'N', 'D'}, &pending_ref) ||
        !append_wal_ref(wal_path, 13, 503, 0, 1, {'N', 'E', 'W', '!'}, &current_ref)) {
        cleanup_file(journal_path);
        cleanup_wal_segments(wal_path);
        return false;
    }
    if (obsolete_ref.wal_record_offset == pending_ref.wal_record_offset ||
        pending_ref.wal_record_offset == current_ref.wal_record_offset) {
        cleanup_file(journal_path);
        cleanup_wal_segments(wal_path);
        return false;
    }

    std::string error;
    if (!tachyon::worker::global_wal_reference_registry().reload_from_wal(wal_path, &error)) {
        cleanup_file(journal_path);
        cleanup_wal_segments(wal_path);
        return false;
    }
    tachyon::worker::global_wal_reference_registry().mark_refs_published({obsolete_ref});

    ImmutableExtentCatalog catalog(journal_path);
    ManifestPublicationRegistry registry{};
    registry.journal_path = journal_path;
    registry.catalog = &catalog;

    auto* old_catalog = g_immutable_extent_catalog.exchange(&catalog, std::memory_order_acq_rel);
    auto* old_registry =
        g_manifest_publication_registry.exchange(&registry, std::memory_order_acq_rel);

    FileMeta meta{};
    meta.id = current_ref.file_id;
    std::strncpy(meta.filename, "/tachyon/runtime_wal_retention.dat", sizeof(meta.filename) - 1);
    meta.file_size = current_ref.logical_length;
    meta.local_visible_generation.store(0, std::memory_order_release);
    meta.remote_committed_generation.store(0, std::memory_order_release);
    meta.remote_closeout_reserved_generation.store(0, std::memory_order_release);

    uint64_t extent_id = 0;
    const bool aliased =
        create_wal_alias(catalog,
                         81,
                         current_ref.logical_offset,
                         current_ref.logical_length,
                         current_ref.tx_id,
                         current_ref.wal_record_offset,
                         current_ref.wal_payload_offset,
                         current_ref.write_epoch,
                         &extent_id);
    const bool published =
        aliased && maybe_publish_manifest_generation(81, &meta, "RETENTION_TEST", &error);

    std::vector<char> obsolete_bytes;
    std::vector<char> pending_bytes;
    std::vector<char> current_bytes;
    std::string obsolete_read_error;
    std::string pending_read_error;
    std::string current_read_error;
    const bool obsolete_still_readable =
        tachyon::core::local_wal::read_durable_range_ref(
            wal_path,
            obsolete_ref,
            &obsolete_bytes,
            &obsolete_read_error);
    const bool pending_still_readable =
        tachyon::core::local_wal::read_durable_range_ref(
            wal_path,
            pending_ref,
            &pending_bytes,
            &pending_read_error);
    const bool current_still_readable =
        tachyon::core::local_wal::read_durable_range_ref(
            wal_path,
            current_ref,
            &current_bytes,
            &current_read_error);

    const bool ok =
        published &&
        error.empty() &&
        extent_id != 0 &&
        !obsolete_still_readable &&
        pending_still_readable &&
        current_still_readable &&
        std::string(pending_bytes.begin(), pending_bytes.end()) == "PEND" &&
        std::string(current_bytes.begin(), current_bytes.end()) == "NEW!";

    g_manifest_publication_registry.store(old_registry, std::memory_order_release);
    g_immutable_extent_catalog.store(old_catalog, std::memory_order_release);
    cleanup_file(journal_path);
    cleanup_wal_segments(wal_path);
    return ok;
}

bool case_bounded_retention_emits_runtime_mechanism_snapshot() {
    const auto journal_path = make_unique_catalog_journal_path("runtime_wal_telemetry");
    const auto wal_path = make_unique_catalog_journal_path("runtime_wal_telemetry_wal");
    cleanup_file(journal_path);
    cleanup_wal_segments(wal_path);

    setenv("TACHYON_PERSISTENCE_MODE", "shm_only", 1);
    setenv("TACHYON_LOCAL_WAL_RETENTION_MODE", "bounded", 1);
    setenv("TACHYON_LOCAL_WAL_SEGMENT_BYTES", "128", 1);
    setenv("TACHYON_LOCAL_WAL_PATH", wal_path.c_str(), 1);
    TachyonConfig::Reload();

    tachyon::core::local_wal::DurableRangeRef obsolete_ref{};
    tachyon::core::local_wal::DurableRangeRef pending_ref{};
    tachyon::core::local_wal::DurableRangeRef current_ref{};
    if (!append_wal_ref(wal_path, 21, 601, 0, 1, {'O', 'B', 'S', 'O'}, &obsolete_ref) ||
        !append_wal_ref(wal_path, 22, 602, 0, 1, {'P', 'E', 'N', 'D'}, &pending_ref) ||
        !append_wal_ref(wal_path, 23, 603, 0, 1, {'C', 'U', 'R', 'R'}, &current_ref)) {
        cleanup_file(journal_path);
        cleanup_wal_segments(wal_path);
        return false;
    }

    std::string error;
    if (!tachyon::worker::global_wal_reference_registry().reload_from_wal(wal_path, &error)) {
        cleanup_file(journal_path);
        cleanup_wal_segments(wal_path);
        return false;
    }
    tachyon::worker::global_wal_reference_registry().mark_refs_published({obsolete_ref});

    ImmutableExtentCatalog catalog(journal_path);
    ManifestPublicationRegistry registry{};
    registry.journal_path = journal_path;
    registry.catalog = &catalog;

    auto* old_catalog = g_immutable_extent_catalog.exchange(&catalog, std::memory_order_acq_rel);
    auto* old_registry =
        g_manifest_publication_registry.exchange(&registry, std::memory_order_acq_rel);

    FileMeta meta{};
    meta.id = current_ref.file_id;
    std::strncpy(meta.filename, "/tachyon/runtime_wal_telemetry.dat", sizeof(meta.filename) - 1);
    meta.file_size = current_ref.logical_length;
    meta.local_visible_generation.store(0, std::memory_order_release);
    meta.remote_committed_generation.store(0, std::memory_order_release);
    meta.remote_closeout_reserved_generation.store(0, std::memory_order_release);

    uint64_t extent_id = 0;
    const bool aliased =
        create_wal_alias(catalog,
                         82,
                         current_ref.logical_offset,
                         current_ref.logical_length,
                         current_ref.tx_id,
                         current_ref.wal_record_offset,
                         current_ref.wal_payload_offset,
                         current_ref.write_epoch,
                         &extent_id);

    std::ostringstream captured;
    auto* old_cout = std::cout.rdbuf(captured.rdbuf());
    const bool published =
        aliased && maybe_publish_manifest_generation(82, &meta, "RETENTION_TELEMETRY_TEST", &error);
    std::cout.rdbuf(old_cout);

    const std::string log = captured.str();
    const bool ok =
        published &&
        error.empty() &&
        extent_id != 0 &&
        log.find("runtime_mechanism_v1") != std::string::npos &&
        log.find("reason_tag=RETENTION_TELEMETRY_TEST") != std::string::npos &&
        log.find("mode=wal_retention") != std::string::npos &&
        log.find("wal_retention_mode=bounded") != std::string::npos &&
        log.find("wal_segments_examined=3") != std::string::npos &&
        log.find("wal_segments_removed=1") != std::string::npos &&
        log.find("wal_segment_count=2") != std::string::npos &&
        log.find("wal_allocated_bytes=216") != std::string::npos &&
        log.find("wal_logical_bytes=324") != std::string::npos &&
        log.find("wal_protected_ref_count=2") != std::string::npos &&
        log.find("wal_pending_ref_count=1") != std::string::npos;

    g_manifest_publication_registry.store(old_registry, std::memory_order_release);
    g_immutable_extent_catalog.store(old_catalog, std::memory_order_release);
    cleanup_file(journal_path);
    cleanup_wal_segments(wal_path);
    return ok;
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
    if (!case_partial_overwrite_publish_uses_delta_overlay_and_recovers()) {
        std::cerr << "[FAIL] partial overwrite publish should persist delta overlay records and recover."
                  << std::endl;
        return 1;
    }
    if (!case_deferred_staged_records_publish_replays_after_recovery()) {
        std::cerr << "[FAIL] deferred staged records should be journaled atomically with visible publish."
                  << std::endl;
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
    if (!case_local_durable_publish_advances_visible_generation()) {
        std::cerr << "[FAIL] local durable publish path should advance visible manifest generation on success."
                  << std::endl;
        return 1;
    }
    if (!case_local_durable_publish_reports_publish_failure()) {
        std::cerr << "[FAIL] local durable publish path should fail if manifest publish cannot commit."
                  << std::endl;
        return 1;
    }
    if (!case_bootstrap_recovery_hydrates_file_meta_visible_generation_on_publish_fast_path()) {
        std::cerr << "[FAIL] bootstrap-recovered visible head should hydrate FileMeta visible generation"
                  << " even when manifest publish fast-path skips a new publish." << std::endl;
        return 1;
    }
    if (!case_snapshot_for_generation_stays_frozen_after_later_publish()) {
        std::cerr << "[FAIL] manifest should expose frozen snapshots for claimed visible generations."
                  << std::endl;
        return 1;
    }
    if (!case_unpinned_visible_generations_are_pruned_after_publish()) {
        std::cerr << "[FAIL] unpinned manifest generations should not accumulate after publish."
                  << std::endl;
        return 1;
    }
    if (!case_pinned_visible_generation_is_pruned_after_unpin()) {
        std::cerr << "[FAIL] pinned manifest generations should be pruned after the reader unpins."
                  << std::endl;
        return 1;
    }
    if (!case_collect_retained_wal_refs_includes_current_and_pinned_generations()) {
        std::cerr << "[FAIL] retained manifest WAL refs should include current and pinned generations."
                  << std::endl;
        return 1;
    }
    if (!case_bounded_retention_after_publish_prunes_obsolete_segment_and_keeps_pending()) {
        std::cerr << "[FAIL] bounded WAL retention should prune obsolete segments without deleting pending refs."
                  << std::endl;
        return 1;
    }
    if (!case_bounded_retention_emits_runtime_mechanism_snapshot()) {
        std::cerr << "[FAIL] bounded WAL retention should emit runtime mechanism telemetry."
                  << std::endl;
        return 1;
    }

    std::cout << "[PASS] manifest publish ordering, retirement, truncate, and rollback invariants hold." << std::endl;
    return 0;
}
