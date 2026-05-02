#include <cstdlib>
#include <atomic>
#include <chrono>
#include <condition_variable>
#include <filesystem>
#include <istream>
#include <iostream>
#include <sstream>
#include <mutex>
#include <memory>
#include <string>
#include <system_error>
#include <thread>
#include <vector>

#include <unistd.h>

#include "core/allocator.hpp"
#include "core/config.hpp"
#include "core/local_wal.hpp"
#include "core/layout.hpp"
#include "core/per_file_rwlock.hpp"
#include "core/shm_manager.hpp"
#include "worker/immutable_extent_catalog.hpp"
#include "worker/local_durable_stage.hpp"
#include "worker/local_durable_small_file.hpp"
#include "worker/manifest_publication_runtime.hpp"
#include "worker/page_cache_state.hpp"
#include "worker/shared_memory_owner.hpp"

namespace {

extern "C" void tachyon_test_merge_page_local_durable_dirty_range(Page* page,
                                                                  uint32_t start,
                                                                  uint32_t end);

std::filesystem::path make_unique_catalog_journal_path(const char* case_name) {
    const auto base = std::filesystem::temp_directory_path();
    const auto pid = static_cast<unsigned long long>(::getpid());
    const auto tick = static_cast<unsigned long long>(
        std::filesystem::file_time_type::clock::now().time_since_epoch().count());
    return base / (std::string("tachyon_local_durable_state_") + case_name + "_" +
                   std::to_string(pid) + "_" + std::to_string(tick) + ".bin");
}

std::filesystem::path payload_store_path_for_journal(const std::filesystem::path& journal_path) {
    return std::filesystem::path(journal_path.string() + ".payload");
}

void cleanup_catalog_files(const std::filesystem::path& journal_path) {
    std::error_code ec;
    std::filesystem::remove(journal_path, ec);
    std::filesystem::remove(payload_store_path_for_journal(journal_path), ec);
}

std::filesystem::path make_unique_wal_path(const char* case_name) {
    const auto base = std::filesystem::temp_directory_path();
    const auto pid = static_cast<unsigned long long>(::getpid());
    const auto tick = static_cast<unsigned long long>(
        std::filesystem::file_time_type::clock::now().time_since_epoch().count());
    return base / (std::string("tachyon_local_durable_state_wal_") + case_name + "_" +
                   std::to_string(pid) + "_" + std::to_string(tick) + ".bin");
}

uint64_t file_size_or_zero(const std::filesystem::path& path) {
    std::error_code ec;
    const uint64_t size = std::filesystem::file_size(path, ec);
    return ec ? 0 : size;
}

struct ShmFixture {
    std::string shm_name;
    std::unique_ptr<SharedMemoryManager> shm;
    SuperBlock* sb = nullptr;
    PageAllocator* allocator = nullptr;

    explicit ShmFixture(const char* case_name,
                        size_t page_size = 4096,
                        size_t pool_size = 262144) {
        setenv("TACHYON_MAX_FILES", "4", 1);
        const std::string page_size_value = std::to_string(page_size);
        const std::string pool_size_value = std::to_string(pool_size);
        setenv("TACHYON_PAGE_SIZE", page_size_value.c_str(), 1);
        setenv("TACHYON_POOL_SIZE", pool_size_value.c_str(), 1);
        setenv("TACHYON_PERSISTENCE_MODE", "shm_only", 1);
        TachyonConfig::Reload();

        shm_name = std::string("/tachyon_local_durable_state_") + case_name + "_" +
                   std::to_string(static_cast<unsigned long long>(::getpid()));
        shm_unlink(shm_name.c_str());
        shm = std::make_unique<SharedMemoryManager>(shm_name, TachyonConfig::Get().pool_size);
        format_shared_memory(shm->get_base());
        sb = static_cast<SuperBlock*>(shm->get_base());
        allocator = new PageAllocator(shm->get_base());
    }

    ~ShmFixture() {
        delete allocator;
        shm.reset();
        if (!shm_name.empty()) {
            shm_unlink(shm_name.c_str());
        }
    }
};

FileMeta* first_meta(SharedMemoryManager& shm, const SuperBlock* sb) {
    return reinterpret_cast<FileMeta*>(static_cast<char*>(shm.get_base()) + sb->meta_area_offset);
}

Page* allocate_ready_page(ShmFixture& fixture,
                          FileMeta** out_meta,
                          uint32_t* out_page_offset) {
    FileMeta* meta = first_meta(*fixture.shm, fixture.sb);
    meta->is_valid = true;
    meta->id = 1;
    meta->first_page_offset = TachyonConfig::NULL_OFFSET;
    meta->last_page_offset = TachyonConfig::NULL_OFFSET;
    meta->file_size = 4096;

    const uint32_t page_offset = fixture.allocator->allocate();
    Page* page = reinterpret_cast<Page*>(fixture.shm->get_ptr(page_offset));
    page->state.store(PageState::READY, std::memory_order_release);
    page->file_offset = 0;
    page->data_len = 4096;
    page->write_epoch.store(7, std::memory_order_release);
    page->local_durable_epoch.store(0, std::memory_order_release);
    page->committed_epoch.store(0, std::memory_order_release);
    meta->first_page_offset = page_offset;
    meta->last_page_offset = page_offset;

    if (out_meta) {
        *out_meta = meta;
    }
    if (out_page_offset) {
        *out_page_offset = page_offset;
    }
    return page;
}

std::string view_bytes(const tachyon::worker::ImmutableExtentView& view) {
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

bool case_local_durable_predicate_is_distinct_from_remote_commit() {
    ShmFixture fixture("predicate");
    FileMeta* meta = nullptr;
    Page* page = allocate_ready_page(fixture, &meta, nullptr);

    if (!page_has_pending_remote_commit_writes(page)) {
        return false;
    }
    if (!page_has_non_local_durable_writes(page)) {
        return false;
    }
    if (!file_has_non_local_durable_pages(*fixture.shm, fixture.sb, meta)) {
        return false;
    }

    page->local_durable_epoch.store(
        page->write_epoch.load(std::memory_order_acquire), std::memory_order_release);

    return page_has_pending_remote_commit_writes(page) &&
           !page_has_non_local_durable_writes(page) &&
           !file_has_non_local_durable_pages(*fixture.shm, fixture.sb, meta) &&
           file_has_remote_commit_tail_pages(*fixture.shm, fixture.sb, meta);
}

bool case_stage_success_advances_local_durable_without_remote_commit() {
    ShmFixture fixture("stage");
    FileMeta* meta = nullptr;
    uint32_t page_offset = TachyonConfig::NULL_OFFSET;
    Page* page = allocate_ready_page(fixture, &meta, &page_offset);

    const auto journal_path = make_unique_catalog_journal_path("stage");
    cleanup_catalog_files(journal_path);
    tachyon::worker::ImmutableExtentCatalog catalog(journal_path);

    const std::vector<char> bytes(TachyonConfig::Get().page_size, 'L');
    uint64_t extent_id = 0;
    std::string error;
    const bool staged = catalog.stage_extent(
        static_cast<uint32_t>(fixture.shm->get_offset(meta)),
        0,
        0,
        bytes.data(),
        bytes.size(),
        &extent_id,
        &error);
    if (!staged || extent_id == 0) {
        cleanup_catalog_files(journal_path);
        return false;
    }

    mark_pages_locally_durable(*fixture.shm,
                               fixture.sb,
                               {DirtyPageCommitInfo{page_offset, page->write_epoch.load(std::memory_order_acquire)}});

    const bool ok = !page_has_non_local_durable_writes(page) &&
                    page_has_pending_remote_commit_writes(page) &&
                    !file_has_non_local_durable_pages(*fixture.shm, fixture.sb, meta) &&
                    file_has_remote_commit_tail_pages(*fixture.shm, fixture.sb, meta) &&
                    page->committed_epoch.load(std::memory_order_acquire) == 0 &&
                    page->local_durable_epoch.load(std::memory_order_acquire) ==
                        page->write_epoch.load(std::memory_order_acquire);
    cleanup_catalog_files(journal_path);
    return ok;
}

bool case_remote_commit_cannot_clean_beyond_local_durable_epoch() {
    ShmFixture fixture("remote_commit_local_boundary");
    FileMeta* meta = nullptr;
    uint32_t page_offset = TachyonConfig::NULL_OFFSET;
    Page* page = allocate_ready_page(fixture, &meta, &page_offset);
    page->write_epoch.store(9, std::memory_order_release);
    page->local_durable_epoch.store(7, std::memory_order_release);
    page->committed_epoch.store(0, std::memory_order_release);

    mark_pages_remote_committed_to_local_durable_epoch(
        *fixture.shm,
        fixture.sb,
        {DirtyPageCommitInfo{page_offset, 9}});

    const bool rejected_newer_than_local =
        page->committed_epoch.load(std::memory_order_acquire) == 0 &&
        page_has_pending_remote_commit_writes(page);

    mark_pages_remote_committed_to_local_durable_epoch(
        *fixture.shm,
        fixture.sb,
        {DirtyPageCommitInfo{page_offset, 7}});

    return rejected_newer_than_local &&
           page->committed_epoch.load(std::memory_order_acquire) == 7 &&
           page_has_pending_remote_commit_writes(page) &&
           page_has_non_local_durable_writes(page);
}

bool case_local_durable_remote_debt_pages_are_not_reclaimable_as_clean_cache() {
    ShmFixture fixture("preserve_local_durable_remote_debt");
    FileMeta* meta = nullptr;
    Page* page = allocate_ready_page(fixture, &meta, nullptr);
    page->write_epoch.store(9, std::memory_order_release);
    page->local_durable_epoch.store(9, std::memory_order_release);
    page->committed_epoch.store(0, std::memory_order_release);
    page->pin_count.store(0, std::memory_order_release);

    const uint32_t original_page_offset = meta->first_page_offset;
    if (original_page_offset == TachyonConfig::NULL_OFFSET) {
        return false;
    }

    const bool reclaimed =
        try_reclaim_clean_file_cache(*fixture.shm, fixture.sb, *fixture.allocator, meta);
    return !reclaimed &&
           meta->first_page_offset == original_page_offset &&
           meta->last_page_offset == original_page_offset &&
           file_has_remote_commit_tail_pages(*fixture.shm, fixture.sb, meta) &&
           !file_has_non_local_durable_pages(*fixture.shm, fixture.sb, meta);
}

bool case_remote_committed_pages_are_reclaimable_as_clean_cache() {
    ShmFixture fixture("reclaim_clean_after_remote_commit");
    FileMeta* meta = nullptr;
    Page* page = allocate_ready_page(fixture, &meta, nullptr);
    page->write_epoch.store(9, std::memory_order_release);
    page->local_durable_epoch.store(9, std::memory_order_release);
    page->committed_epoch.store(9, std::memory_order_release);
    page->pin_count.store(0, std::memory_order_release);

    const uint32_t original_page_offset = meta->first_page_offset;
    if (original_page_offset == TachyonConfig::NULL_OFFSET) {
        return false;
    }

    const bool reclaimed =
        try_reclaim_clean_file_cache(*fixture.shm, fixture.sb, *fixture.allocator, meta);
    return reclaimed &&
           meta->first_page_offset == TachyonConfig::NULL_OFFSET &&
           meta->last_page_offset == TachyonConfig::NULL_OFFSET &&
           !file_has_remote_commit_tail_pages(*fixture.shm, fixture.sb, meta) &&
           !file_has_non_local_durable_pages(*fixture.shm, fixture.sb, meta);
}

bool case_file_local_durable_stage_publishes_visible_overlay() {
    ShmFixture fixture("file_stage");
    FileMeta* meta = nullptr;
    Page* page = allocate_ready_page(fixture, &meta, nullptr);
    std::memcpy(fixture.shm->get_ptr(page->data_offset), "LOCAL", 5);
    page->data_len = 5;
    meta->file_size = 5;

    const auto journal_path = make_unique_catalog_journal_path("file_stage");
    cleanup_catalog_files(journal_path);
    tachyon::worker::ImmutableExtentCatalog catalog(journal_path);
    ManifestPublicationRegistry publication_registry;
    publication_registry.journal_path = journal_path;
    publication_registry.catalog = &catalog;

    g_immutable_extent_catalog.store(&catalog, std::memory_order_release);
    g_manifest_publication_registry.store(&publication_registry, std::memory_order_release);

    uint32_t meta_offset = TachyonConfig::NULL_OFFSET;
    if (!resolve_meta_offset(*fixture.shm, fixture.sb, meta, &meta_offset)) {
        g_immutable_extent_catalog.store(nullptr, std::memory_order_release);
        g_manifest_publication_registry.store(nullptr, std::memory_order_release);
        cleanup_catalog_files(journal_path);
        return false;
    }

    tachyon::worker::LocalDurableStageResult result{};
    std::string error;
    const bool staged = tachyon::worker::stage_file_pages_locally_durable(
        *fixture.shm,
        fixture.sb,
        meta,
        meta_offset,
        &result,
        &error);

    tachyon::worker::manifest_journal::ManifestVisibleHead visible_head;
    {
        std::lock_guard<std::mutex> guard(publication_registry.mutex);
        auto* publication_state =
            ensure_manifest_publication_state_locked(&publication_registry, meta_offset);
        if (publication_state) {
            visible_head = publication_state->visible_head();
        }
    }

    const bool ok =
        staged &&
        error.empty() &&
        result.staged_extent_count == 1 &&
        result.published_manifest &&
        !file_has_non_local_durable_pages(*fixture.shm, fixture.sb, meta) &&
        file_has_remote_commit_tail_pages(*fixture.shm, fixture.sb, meta) &&
        visible_head.has_visible_generation &&
        visible_head.visible_file_size == 5 &&
        visible_head.visible_extents.size() == 1 &&
        visible_head.visible_extents.front().payload &&
        visible_head.visible_extents.front().extent.logical_offset == 0 &&
        visible_head.visible_extents.front().extent.logical_length == 5 &&
        meta->local_visible_generation.load(std::memory_order_acquire) ==
            visible_head.generation.generation &&
        meta->remote_committed_generation.load(std::memory_order_acquire) == 0 &&
        meta->remote_closeout_reserved_generation.load(std::memory_order_acquire) == 0 &&
        std::string(
            visible_head.visible_extents.front().payload->data() +
                visible_head.visible_extents.front().payload_offset,
            visible_head.visible_extents.front().payload->data() +
                visible_head.visible_extents.front().payload_offset + 5) == "LOCAL";

    g_immutable_extent_catalog.store(nullptr, std::memory_order_release);
    g_manifest_publication_registry.store(nullptr, std::memory_order_release);
    cleanup_catalog_files(journal_path);
    return ok;
}

bool case_file_local_durable_stage_emits_runtime_mechanism_snapshot() {
    ShmFixture fixture("file_stage_runtime_mechanism");
    FileMeta* meta = nullptr;
    Page* page = allocate_ready_page(fixture, &meta, nullptr);
    std::memcpy(fixture.shm->get_ptr(page->data_offset), "OBSERVE", 7);
    page->data_len = 7;
    meta->file_size = 7;

    const auto journal_path = make_unique_catalog_journal_path("file_stage_runtime_mechanism");
    cleanup_catalog_files(journal_path);
    tachyon::worker::ImmutableExtentCatalog catalog(journal_path);
    ManifestPublicationRegistry publication_registry;
    publication_registry.journal_path = journal_path;
    publication_registry.catalog = &catalog;

    g_immutable_extent_catalog.store(&catalog, std::memory_order_release);
    g_manifest_publication_registry.store(&publication_registry, std::memory_order_release);

    uint32_t meta_offset = TachyonConfig::NULL_OFFSET;
    if (!resolve_meta_offset(*fixture.shm, fixture.sb, meta, &meta_offset)) {
        g_immutable_extent_catalog.store(nullptr, std::memory_order_release);
        g_manifest_publication_registry.store(nullptr, std::memory_order_release);
        cleanup_catalog_files(journal_path);
        return false;
    }

    tachyon::worker::LocalDurableStageResult result{};
    std::string error;
    std::ostringstream captured;
    auto* old_cout = std::cout.rdbuf(captured.rdbuf());
    const bool staged = tachyon::worker::stage_file_pages_locally_durable(
        *fixture.shm,
        fixture.sb,
        meta,
        meta_offset,
        &result,
        &error);
    std::cout.rdbuf(old_cout);

    const uint64_t visible_generation =
        meta->local_visible_generation.load(std::memory_order_acquire);
    const std::string log = captured.str();
    const bool ok =
        staged &&
        error.empty() &&
        result.staged_extent_count == 1 &&
        result.staged_bytes == 7 &&
        visible_generation == 1 &&
        log.find("runtime_mechanism_v1") != std::string::npos &&
        log.find("reason_tag=LOCAL_DURABLE_STAGE") != std::string::npos &&
        log.find("result=published") != std::string::npos &&
        log.find("mode=local_durable") != std::string::npos &&
        log.find("local_durable_bytes=7") != std::string::npos &&
        log.find("local_durable_extent_count=1") != std::string::npos &&
        log.find("manifest_visible_generation=1") != std::string::npos &&
        log.find("pool_total_pages=") != std::string::npos &&
        log.find("pool_used_pages=") != std::string::npos &&
        log.find("file_pending_remote_commit_pages=1") != std::string::npos &&
        log.find("wal_allocated_bytes=0") != std::string::npos;

    g_immutable_extent_catalog.store(nullptr, std::memory_order_release);
    g_manifest_publication_registry.store(nullptr, std::memory_order_release);
    cleanup_catalog_files(journal_path);
    return ok;
}

bool case_local_durable_resident_publish_publishes_wal_durable_bytes() {
    ShmFixture fixture("resident_publish_wal_durable");
    FileMeta* meta = nullptr;
    Page* page = allocate_ready_page(fixture, &meta, nullptr);
    std::memcpy(fixture.shm->get_ptr(page->data_offset), "WAL!", 4);
    page->data_len = 4;
    page->write_epoch.store(23, std::memory_order_release);
    page->local_durable_epoch.store(23, std::memory_order_release);
    page->committed_epoch.store(0, std::memory_order_release);
    meta->file_size = 4;

    const auto journal_path = make_unique_catalog_journal_path("resident_publish_wal_durable");
    const auto wal_path = make_unique_wal_path("resident_publish_wal_durable");
    cleanup_catalog_files(journal_path);
    cleanup_catalog_files(wal_path);
    std::string wal_error;
    tachyon::core::local_wal::AppendResult wal_append_result{};
    if (!tachyon::core::local_wal::append_transaction(
            wal_path,
            tachyon::core::local_wal::AppendRequest{
                .file_id = meta->id,
                .tx_id = 91,
                .visible_file_size = 4,
                .writes = {
                    tachyon::core::local_wal::WriteRange{
                        .file_offset = 0,
                        .write_epoch = 23,
                        .data = {'W', 'A', 'L', '!'},
                    },
                },
            },
            &wal_append_result,
            &wal_error)) {
        cleanup_catalog_files(journal_path);
        cleanup_catalog_files(wal_path);
        return false;
    }
    setenv("TACHYON_LOCAL_WAL_PATH", wal_path.c_str(), 1);
    TachyonConfig::Reload();

    tachyon::worker::ImmutableExtentCatalog catalog(journal_path);
    ManifestPublicationRegistry publication_registry;
    publication_registry.journal_path = journal_path;
    publication_registry.catalog = &catalog;

    g_immutable_extent_catalog.store(&catalog, std::memory_order_release);
    g_manifest_publication_registry.store(&publication_registry, std::memory_order_release);

    uint32_t meta_offset = TachyonConfig::NULL_OFFSET;
    if (!resolve_meta_offset(*fixture.shm, fixture.sb, meta, &meta_offset)) {
        g_immutable_extent_catalog.store(nullptr, std::memory_order_release);
        g_manifest_publication_registry.store(nullptr, std::memory_order_release);
        cleanup_catalog_files(journal_path);
        return false;
    }

    tachyon::worker::LocalDurableStageResult result{};
    std::string error;
    const bool published = tachyon::worker::publish_file_local_durable_resident_pages(
        *fixture.shm,
        fixture.sb,
        meta,
        meta_offset,
        &result,
        &error);

    tachyon::worker::manifest_journal::ManifestVisibleHead visible_head;
    {
        std::lock_guard<std::mutex> guard(publication_registry.mutex);
        auto* publication_state =
            ensure_manifest_publication_state_locked(&publication_registry, meta_offset);
        if (publication_state) {
            visible_head = publication_state->visible_head();
        }
    }

    const bool ok =
        published &&
        error.empty() &&
        result.staged_extent_count == 1 &&
        result.staged_bytes == 4 &&
        result.published_manifest &&
        visible_head.has_visible_generation &&
        visible_head.visible_file_size == 4 &&
        visible_head.visible_extents.size() == 1 &&
        visible_head.visible_extents.front().source ==
            tachyon::worker::ManifestExtentSource::WAL &&
        !visible_head.visible_extents.front().payload &&
        visible_head.visible_extents.front().wal_tx_id == 91 &&
        visible_head.visible_extents.front().wal_payload_length == 4 &&
        file_size_or_zero(payload_store_path_for_journal(journal_path)) == 0 &&
        meta->local_visible_generation.load(std::memory_order_acquire) ==
            visible_head.generation.generation &&
        meta->remote_committed_generation.load(std::memory_order_acquire) == 0 &&
        file_has_remote_commit_tail_pages(*fixture.shm, fixture.sb, meta) &&
        !file_has_non_local_durable_pages(*fixture.shm, fixture.sb, meta);

    g_immutable_extent_catalog.store(nullptr, std::memory_order_release);
    g_manifest_publication_registry.store(nullptr, std::memory_order_release);
    cleanup_catalog_files(journal_path);
    cleanup_catalog_files(wal_path);
    return ok;
}

bool case_file_local_durable_stage_persists_only_dirty_tail_after_append() {
    ShmFixture fixture("file_stage_dirty_tail_append");
    FileMeta* meta = nullptr;
    Page* page = allocate_ready_page(fixture, &meta, nullptr);
    char* data = static_cast<char*>(fixture.shm->get_ptr(page->data_offset));
    std::memcpy(data, "AAAA", 4);
    page->data_len = 4;
    page->write_epoch.store(1, std::memory_order_release);
    page->local_durable_epoch.store(0, std::memory_order_release);
    meta->file_size = 4;

    const auto journal_path = make_unique_catalog_journal_path("file_stage_dirty_tail_append");
    cleanup_catalog_files(journal_path);
    tachyon::worker::ImmutableExtentCatalog catalog(journal_path);
    ManifestPublicationRegistry publication_registry;
    publication_registry.journal_path = journal_path;
    publication_registry.catalog = &catalog;

    g_immutable_extent_catalog.store(&catalog, std::memory_order_release);
    g_manifest_publication_registry.store(&publication_registry, std::memory_order_release);

    uint32_t meta_offset = TachyonConfig::NULL_OFFSET;
    if (!resolve_meta_offset(*fixture.shm, fixture.sb, meta, &meta_offset)) {
        g_immutable_extent_catalog.store(nullptr, std::memory_order_release);
        g_manifest_publication_registry.store(nullptr, std::memory_order_release);
        cleanup_catalog_files(journal_path);
        return false;
    }

    tachyon::worker::LocalDurableStageResult first_result{};
    std::string error;
    const bool first_staged = tachyon::worker::stage_file_pages_locally_durable(
        *fixture.shm,
        fixture.sb,
        meta,
        meta_offset,
        &first_result,
        &error);

    std::memcpy(data + 4, "BBBB", 4);
    page->data_len = 8;
    page->write_epoch.store(2, std::memory_order_release);
    page->local_durable_dirty_start.store(4, std::memory_order_release);
    page->local_durable_dirty_end.store(8, std::memory_order_release);
    meta->file_size = 8;

    tachyon::worker::LocalDurableStageResult second_result{};
    const bool second_staged = tachyon::worker::stage_file_pages_locally_durable(
        *fixture.shm,
        fixture.sb,
        meta,
        meta_offset,
        &second_result,
        &error);

    tachyon::worker::manifest_journal::ManifestVisibleHead visible_head;
    {
        std::lock_guard<std::mutex> guard(publication_registry.mutex);
        auto* publication_state =
            ensure_manifest_publication_state_locked(&publication_registry, meta_offset);
        if (publication_state) {
            visible_head = publication_state->visible_head();
        }
    }

    std::vector<tachyon::worker::manifest_journal::ManifestReadSegment> segments;
    const bool segments_resolved =
        tachyon::worker::manifest_journal::resolve_read_segments_for_visible_manifest(
            visible_head,
            0,
            8,
            &segments,
            &error);

    const bool ok =
        first_staged &&
        second_staged &&
        error.empty() &&
        first_result.staged_bytes == 4 &&
        second_result.staged_bytes == 4 &&
        visible_head.has_visible_generation &&
        visible_head.visible_file_size == 8 &&
        visible_head.visible_extents.size() == 2 &&
        segments_resolved &&
        segments.size() == 2 &&
        segments[0].logical_offset == 0 &&
        segments[0].logical_length == 4 &&
        segments[1].logical_offset == 4 &&
        segments[1].logical_length == 4 &&
        !file_has_non_local_durable_pages(*fixture.shm, fixture.sb, meta) &&
        page->local_durable_epoch.load(std::memory_order_acquire) == 2 &&
        page->local_durable_dirty_start.load(std::memory_order_acquire) == 0 &&
        page->local_durable_dirty_end.load(std::memory_order_acquire) == 0;

    g_immutable_extent_catalog.store(nullptr, std::memory_order_release);
    g_manifest_publication_registry.store(nullptr, std::memory_order_release);
    cleanup_catalog_files(journal_path);
    return ok;
}

bool case_file_local_durable_stage_uses_chunk_bitmap_for_sparse_dirty_writes() {
    constexpr size_t kPageSize = 256 * 1024;
    constexpr uint32_t kExpectedDirtyChunkBytes = 16 * 1024;
    ShmFixture fixture("file_stage_sparse_dirty_chunks", kPageSize, 2 * 1024 * 1024);
    FileMeta* meta = nullptr;
    Page* page = allocate_ready_page(fixture, &meta, nullptr);
    char* data = static_cast<char*>(fixture.shm->get_ptr(page->data_offset));
    std::memset(data, 'A', kPageSize);
    page->data_len = static_cast<uint32_t>(kPageSize);
    page->write_epoch.store(1, std::memory_order_release);
    page->local_durable_epoch.store(0, std::memory_order_release);
    meta->file_size = kPageSize;

    const auto journal_path = make_unique_catalog_journal_path("file_stage_sparse_dirty_chunks");
    cleanup_catalog_files(journal_path);
    tachyon::worker::ImmutableExtentCatalog catalog(journal_path);
    ManifestPublicationRegistry publication_registry;
    publication_registry.journal_path = journal_path;
    publication_registry.catalog = &catalog;

    g_immutable_extent_catalog.store(&catalog, std::memory_order_release);
    g_manifest_publication_registry.store(&publication_registry, std::memory_order_release);

    uint32_t meta_offset = TachyonConfig::NULL_OFFSET;
    if (!resolve_meta_offset(*fixture.shm, fixture.sb, meta, &meta_offset)) {
        g_immutable_extent_catalog.store(nullptr, std::memory_order_release);
        g_manifest_publication_registry.store(nullptr, std::memory_order_release);
        cleanup_catalog_files(journal_path);
        return false;
    }

    tachyon::worker::LocalDurableStageResult first_result{};
    std::string error;
    const bool first_staged = tachyon::worker::stage_file_pages_locally_durable(
        *fixture.shm,
        fixture.sb,
        meta,
        meta_offset,
        &first_result,
        &error);
    const auto metrics_after_first_stage = catalog.metrics();

    constexpr uint32_t kSecondChunkOffset = 3 * 64 * 1024;
    std::memset(data, 'B', 64);
    std::memset(data + kSecondChunkOffset, 'C', 64);
    page->write_epoch.store(2, std::memory_order_release);
    tachyon_test_merge_page_local_durable_dirty_range(page, 0, 64);
    tachyon_test_merge_page_local_durable_dirty_range(
        page,
        kSecondChunkOffset,
        kSecondChunkOffset + 64);

    tachyon::worker::LocalDurableStageResult second_result{};
    const bool second_staged = tachyon::worker::stage_file_pages_locally_durable(
        *fixture.shm,
        fixture.sb,
        meta,
        meta_offset,
        &second_result,
        &error);
    const auto metrics_after_second_stage = catalog.metrics();

    const bool ok =
        first_staged &&
        second_staged &&
        error.empty() &&
        first_result.staged_bytes == kPageSize &&
        second_result.staged_extent_count == 2 &&
        TACHYON_LOCAL_DURABLE_DIRTY_CHUNK_BYTES == kExpectedDirtyChunkBytes &&
        second_result.staged_bytes == 2 * kExpectedDirtyChunkBytes &&
        metrics_after_first_stage.payload_store_fsync_count == 1 &&
        metrics_after_first_stage.staged_record_journal_fsync_count == 0 &&
        metrics_after_second_stage.payload_store_fsync_count == 2 &&
        metrics_after_second_stage.staged_record_journal_fsync_count == 0 &&
        !file_has_non_local_durable_pages(*fixture.shm, fixture.sb, meta) &&
        page->local_durable_epoch.load(std::memory_order_acquire) == 2 &&
        page->local_durable_dirty_start.load(std::memory_order_acquire) == 0 &&
        page->local_durable_dirty_end.load(std::memory_order_acquire) == 0;

    g_immutable_extent_catalog.store(nullptr, std::memory_order_release);
    g_manifest_publication_registry.store(nullptr, std::memory_order_release);
    cleanup_catalog_files(journal_path);
    return ok;
}

bool case_file_local_durable_prepared_stage_uses_frozen_snapshot_bytes() {
    ShmFixture fixture("file_prepared_stage_frozen_snapshot");
    FileMeta* meta = nullptr;
    uint32_t page_offset = TachyonConfig::NULL_OFFSET;
    Page* page = allocate_ready_page(fixture, &meta, &page_offset);
    std::memcpy(fixture.shm->get_ptr(page->data_offset), "LIVE", 4);
    page->data_len = 4;
    page->write_epoch.store(17, std::memory_order_release);
    page->local_durable_epoch.store(0, std::memory_order_release);
    meta->file_size = 4;

    uint32_t meta_offset = TachyonConfig::NULL_OFFSET;
    if (!resolve_meta_offset(*fixture.shm, fixture.sb, meta, &meta_offset)) {
        return false;
    }

    tachyon::worker::PreparedFileLocalDurableSnapshot snapshot{};
    std::string error;
    if (!tachyon::worker::prepare_file_local_durable_stage_snapshot(
            *fixture.shm,
            fixture.sb,
            meta,
            meta_offset,
            &snapshot,
            &error)) {
        return false;
    }

    std::memcpy(fixture.shm->get_ptr(page->data_offset), "MUT!", 4);
    page->write_epoch.store(18, std::memory_order_release);
    meta->file_size = 99;

    const auto journal_path = make_unique_catalog_journal_path("file_prepared_stage_frozen_snapshot");
    cleanup_catalog_files(journal_path);
    tachyon::worker::ImmutableExtentCatalog catalog(journal_path);

    tachyon::worker::LocalDurableStageResult result{};
    const bool staged = tachyon::worker::stage_prepared_file_local_durable_extents(
        catalog,
        snapshot,
        &result,
        &error);
    if (!staged || result.staged_extent_count != 1 || result.staged_bytes != 4) {
        cleanup_catalog_files(journal_path);
        return false;
    }

    const auto staged_extents = catalog.snapshot_staged_extents(meta_offset);
    const bool ok =
        snapshot.visible_file_size == 4 &&
        snapshot.dirty_pages.size() == 1 &&
        snapshot.dirty_pages.front().page_offset == page_offset &&
        snapshot.dirty_pages.front().write_epoch == 17 &&
        staged_extents.size() == 1 &&
        staged_extents.front().record.logical_offset == 0 &&
        staged_extents.front().record.logical_length == 4 &&
        staged_extents.front().payload &&
        std::string(
            staged_extents.front().payload->data() + staged_extents.front().payload_offset,
            staged_extents.front().payload->data() + staged_extents.front().payload_offset + 4) == "LIVE" &&
        page->local_durable_epoch.load(std::memory_order_acquire) == 0;

    cleanup_catalog_files(journal_path);
    return ok;
}

bool case_file_local_durable_stage_waits_for_per_file_write_lock() {
    ShmFixture fixture("file_stage_lock");
    fixture.sb->session_id.store(41, std::memory_order_release);
    PerFileRWLockTable lock_table(fixture.shm->get_base());
    lock_table.set_enabled(true);

    FileMeta* meta = nullptr;
    Page* page = allocate_ready_page(fixture, &meta, nullptr);
    std::memcpy(fixture.shm->get_ptr(page->data_offset), "LOCK", 4);
    page->data_len = 4;
    page->write_epoch.store(19, std::memory_order_release);
    page->local_durable_epoch.store(0, std::memory_order_release);
    meta->file_size = 4;

    const auto journal_path = make_unique_catalog_journal_path("file_stage_lock");
    cleanup_catalog_files(journal_path);
    tachyon::worker::ImmutableExtentCatalog catalog(journal_path);
    ManifestPublicationRegistry publication_registry;
    publication_registry.journal_path = journal_path;
    publication_registry.catalog = &catalog;

    g_immutable_extent_catalog.store(&catalog, std::memory_order_release);
    g_manifest_publication_registry.store(&publication_registry, std::memory_order_release);

    uint32_t meta_offset = TachyonConfig::NULL_OFFSET;
    if (!resolve_meta_offset(*fixture.shm, fixture.sb, meta, &meta_offset)) {
        g_immutable_extent_catalog.store(nullptr, std::memory_order_release);
        g_manifest_publication_registry.store(nullptr, std::memory_order_release);
        cleanup_catalog_files(journal_path);
        return false;
    }

    PerFileWriteGuard held_frontend_write_guard;
    if (!lock_table.try_acquire_write(meta_offset,
                                      fixture.sb->session_id.load(std::memory_order_acquire),
                                      50ULL * 1000ULL * 1000ULL,
                                      2000ULL * 1000ULL * 1000ULL,
                                      &held_frontend_write_guard)) {
        g_immutable_extent_catalog.store(nullptr, std::memory_order_release);
        g_manifest_publication_registry.store(nullptr, std::memory_order_release);
        cleanup_catalog_files(journal_path);
        return false;
    }

    std::mutex mutex;
    std::condition_variable cv;
    bool started = false;
    bool finished = false;
    bool staged = false;
    std::string error;

    std::thread stage_thread([&]() {
        {
            std::lock_guard<std::mutex> guard(mutex);
            started = true;
        }
        cv.notify_all();

        tachyon::worker::LocalDurableStageResult result{};
        staged = tachyon::worker::stage_file_pages_locally_durable(
            *fixture.shm,
            fixture.sb,
            meta,
            meta_offset,
            &result,
            &error);

        {
            std::lock_guard<std::mutex> guard(mutex);
            finished = true;
        }
        cv.notify_all();
    });

    {
        std::unique_lock<std::mutex> lock(mutex);
        if (!cv.wait_for(lock, std::chrono::milliseconds(200), [&]() { return started; })) {
            held_frontend_write_guard.release();
            stage_thread.join();
            g_immutable_extent_catalog.store(nullptr, std::memory_order_release);
            g_manifest_publication_registry.store(nullptr, std::memory_order_release);
            cleanup_catalog_files(journal_path);
            return false;
        }
        if (cv.wait_for(lock, std::chrono::milliseconds(50), [&]() { return finished; })) {
            held_frontend_write_guard.release();
            stage_thread.join();
            g_immutable_extent_catalog.store(nullptr, std::memory_order_release);
            g_manifest_publication_registry.store(nullptr, std::memory_order_release);
            cleanup_catalog_files(journal_path);
            return false;
        }
    }

    held_frontend_write_guard.release();

    {
        std::unique_lock<std::mutex> lock(mutex);
        const bool completed =
            cv.wait_for(lock, std::chrono::milliseconds(1000), [&]() { return finished; });
        if (!completed) {
            stage_thread.join();
            g_immutable_extent_catalog.store(nullptr, std::memory_order_release);
            g_manifest_publication_registry.store(nullptr, std::memory_order_release);
            cleanup_catalog_files(journal_path);
            return false;
        }
    }

    stage_thread.join();
    const bool ok =
        staged &&
        error.empty() &&
        page->local_durable_epoch.load(std::memory_order_acquire) == 19 &&
        !file_has_non_local_durable_pages(*fixture.shm, fixture.sb, meta);

    g_immutable_extent_catalog.store(nullptr, std::memory_order_release);
    g_manifest_publication_registry.store(nullptr, std::memory_order_release);
    cleanup_catalog_files(journal_path);
    return ok;
}

bool case_file_local_durable_stage_does_not_mark_pages_when_publish_fails() {
    ShmFixture fixture("file_stage_publish_fail");
    FileMeta* meta = nullptr;
    Page* page = allocate_ready_page(fixture, &meta, nullptr);
    std::memcpy(fixture.shm->get_ptr(page->data_offset), "FAIL", 4);
    page->data_len = 4;
    meta->file_size = 4;

    const auto journal_path = make_unique_catalog_journal_path("file_stage_publish_fail");
    cleanup_catalog_files(journal_path);
    tachyon::worker::ImmutableExtentCatalog catalog(journal_path);

    g_immutable_extent_catalog.store(&catalog, std::memory_order_release);
    g_manifest_publication_registry.store(nullptr, std::memory_order_release);

    uint32_t meta_offset = TachyonConfig::NULL_OFFSET;
    if (!resolve_meta_offset(*fixture.shm, fixture.sb, meta, &meta_offset)) {
        g_immutable_extent_catalog.store(nullptr, std::memory_order_release);
        cleanup_catalog_files(journal_path);
        return false;
    }

    tachyon::worker::LocalDurableStageResult result{};
    std::string error;
    const bool staged = tachyon::worker::stage_file_pages_locally_durable(
        *fixture.shm,
        fixture.sb,
        meta,
        meta_offset,
        &result,
        &error);

    const bool ok =
        !staged &&
        result.staged_extent_count == 0 &&
        !result.published_manifest &&
        file_has_non_local_durable_pages(*fixture.shm, fixture.sb, meta) &&
        page->local_durable_epoch.load(std::memory_order_acquire) == 0 &&
        error.find("manifest publication registry") != std::string::npos;

    g_immutable_extent_catalog.store(nullptr, std::memory_order_release);
    cleanup_catalog_files(journal_path);
    return ok;
}

bool case_small_file_local_durable_helper_snapshots_and_marks_pages() {
    ShmFixture fixture("small_file_helper");
    FileMeta* meta = first_meta(*fixture.shm, fixture.sb);
    meta->is_valid = true;
    meta->id = 1;
    meta->file_size = 6;
    meta->first_page_offset = TachyonConfig::NULL_OFFSET;
    meta->last_page_offset = TachyonConfig::NULL_OFFSET;

    const uint32_t first_offset = fixture.allocator->allocate();
    Page* first = reinterpret_cast<Page*>(fixture.shm->get_ptr(first_offset));
    first->state.store(PageState::READY, std::memory_order_release);
    first->file_offset = 4;
    first->data_len = 2;
    first->write_epoch.store(11, std::memory_order_release);
    first->local_durable_epoch.store(0, std::memory_order_release);
    first->committed_epoch.store(0, std::memory_order_release);
    std::memcpy(fixture.shm->get_ptr(first->data_offset), "EF", 2);

    const uint32_t second_offset = fixture.allocator->allocate();
    Page* second = reinterpret_cast<Page*>(fixture.shm->get_ptr(second_offset));
    second->state.store(PageState::READY, std::memory_order_release);
    second->file_offset = 0;
    second->data_len = 4;
    second->write_epoch.store(13, std::memory_order_release);
    second->local_durable_epoch.store(0, std::memory_order_release);
    second->committed_epoch.store(0, std::memory_order_release);
    std::memcpy(fixture.shm->get_ptr(second->data_offset), "ABCD", 4);

    first->next_offset = second_offset;
    second->next_offset = TachyonConfig::NULL_OFFSET;
    meta->first_page_offset = first_offset;
    meta->last_page_offset = second_offset;

    const auto journal_path = make_unique_catalog_journal_path("small_file_helper");
    cleanup_catalog_files(journal_path);
    tachyon::worker::ImmutableExtentCatalog catalog(journal_path);

    uint32_t meta_offset = TachyonConfig::NULL_OFFSET;
    if (!resolve_meta_offset(*fixture.shm, fixture.sb, meta, &meta_offset)) {
        cleanup_catalog_files(journal_path);
        return false;
    }

    tachyon::worker::PreparedSmallFileLocalDurableSnapshot snapshot{};
    std::string error;
    const bool prepared = prepare_small_file_local_durable_snapshot(
        *fixture.shm,
        fixture.sb,
        meta,
        meta_offset,
        {
            DirtyPageCommitInfo{first_offset, first->write_epoch.load(std::memory_order_acquire)},
            DirtyPageCommitInfo{second_offset, second->write_epoch.load(std::memory_order_acquire)},
        },
        &snapshot,
        &error);
    if (!prepared) {
        cleanup_catalog_files(journal_path);
        return false;
    }

    uint64_t extent_id = 0;
    const bool staged = stage_prepared_small_file_extent(
        catalog,
        snapshot,
        &extent_id,
        &error);
    if (!staged || extent_id == 0) {
        cleanup_catalog_files(journal_path);
        return false;
    }

    mark_prepared_small_file_locally_durable(*fixture.shm, fixture.sb, snapshot);

    tachyon::worker::ImmutableExtentView view{};
    const bool found = catalog.try_get_extent(extent_id, &view);
    const bool ok = found &&
                    view.record.meta_offset == meta_offset &&
                    view.record.logical_offset == 0 &&
                    view.record.logical_length == 6 &&
                    view_bytes(view) == "ABCDEF" &&
                    !file_has_non_local_durable_pages(*fixture.shm, fixture.sb, meta) &&
                    file_has_remote_commit_tail_pages(*fixture.shm, fixture.sb, meta) &&
                    first->committed_epoch.load(std::memory_order_acquire) == 0 &&
                    second->committed_epoch.load(std::memory_order_acquire) == 0 &&
                    first->local_durable_epoch.load(std::memory_order_acquire) ==
                        first->write_epoch.load(std::memory_order_acquire) &&
                    second->local_durable_epoch.load(std::memory_order_acquire) ==
                        second->write_epoch.load(std::memory_order_acquire);
    cleanup_catalog_files(journal_path);
    return ok;
}

bool case_small_file_local_durable_stage_uses_frozen_snapshot_bytes() {
    ShmFixture fixture("small_file_frozen_snapshot");
    FileMeta* meta = first_meta(*fixture.shm, fixture.sb);
    meta->is_valid = true;
    meta->id = 1;
    meta->file_size = 4;

    const uint32_t page_offset = fixture.allocator->allocate();
    Page* page = reinterpret_cast<Page*>(fixture.shm->get_ptr(page_offset));
    page->state.store(PageState::READY, std::memory_order_release);
    page->file_offset = 0;
    page->data_len = 4;
    page->write_epoch.store(17, std::memory_order_release);
    page->local_durable_epoch.store(0, std::memory_order_release);
    page->committed_epoch.store(0, std::memory_order_release);
    page->next_offset = TachyonConfig::NULL_OFFSET;
    std::memcpy(fixture.shm->get_ptr(page->data_offset), "LIVE", 4);
    meta->first_page_offset = page_offset;
    meta->last_page_offset = page_offset;

    uint32_t meta_offset = TachyonConfig::NULL_OFFSET;
    if (!resolve_meta_offset(*fixture.shm, fixture.sb, meta, &meta_offset)) {
        return false;
    }

    tachyon::worker::PreparedSmallFileLocalDurableSnapshot snapshot{};
    std::string error;
    if (!prepare_small_file_local_durable_snapshot(
            *fixture.shm,
            fixture.sb,
            meta,
            meta_offset,
            {DirtyPageCommitInfo{page_offset, page->write_epoch.load(std::memory_order_acquire)}},
            &snapshot,
            &error)) {
        return false;
    }

    std::memcpy(fixture.shm->get_ptr(page->data_offset), "MUT!", 4);

    const auto journal_path = make_unique_catalog_journal_path("small_file_frozen_snapshot");
    cleanup_catalog_files(journal_path);
    tachyon::worker::ImmutableExtentCatalog catalog(journal_path);

    uint64_t extent_id = 0;
    const bool staged = stage_prepared_small_file_extent(
        catalog,
        snapshot,
        &extent_id,
        &error);
    if (!staged || extent_id == 0) {
        cleanup_catalog_files(journal_path);
        return false;
    }

    mark_prepared_small_file_locally_durable(*fixture.shm, fixture.sb, snapshot);

    tachyon::worker::ImmutableExtentView view{};
    const bool found = catalog.try_get_extent(extent_id, &view);
    const bool ok = found &&
                    view.record.logical_length == 4 &&
                    view_bytes(view) == "LIVE" &&
                    page->local_durable_epoch.load(std::memory_order_acquire) ==
                        page->write_epoch.load(std::memory_order_acquire) &&
                    page->committed_epoch.load(std::memory_order_acquire) == 0;
    cleanup_catalog_files(journal_path);
    return ok;
}

bool case_small_file_extent_stage_does_not_mark_pages_before_publish() {
    ShmFixture fixture("small_file_stage_before_publish");
    FileMeta* meta = first_meta(*fixture.shm, fixture.sb);
    meta->is_valid = true;
    meta->id = 1;
    meta->file_size = 4;

    const uint32_t page_offset = fixture.allocator->allocate();
    Page* page = reinterpret_cast<Page*>(fixture.shm->get_ptr(page_offset));
    page->state.store(PageState::READY, std::memory_order_release);
    page->file_offset = 0;
    page->data_len = 4;
    page->write_epoch.store(31, std::memory_order_release);
    page->local_durable_epoch.store(0, std::memory_order_release);
    page->committed_epoch.store(0, std::memory_order_release);
    page->next_offset = TachyonConfig::NULL_OFFSET;
    std::memcpy(fixture.shm->get_ptr(page->data_offset), "WAIT", 4);
    meta->first_page_offset = page_offset;
    meta->last_page_offset = page_offset;

    uint32_t meta_offset = TachyonConfig::NULL_OFFSET;
    if (!resolve_meta_offset(*fixture.shm, fixture.sb, meta, &meta_offset)) {
        return false;
    }

    tachyon::worker::PreparedSmallFileLocalDurableSnapshot snapshot{};
    std::string error;
    if (!prepare_small_file_local_durable_snapshot(
            *fixture.shm,
            fixture.sb,
            meta,
            meta_offset,
            {DirtyPageCommitInfo{page_offset, page->write_epoch.load(std::memory_order_acquire)}},
            &snapshot,
            &error)) {
        return false;
    }

    const auto journal_path = make_unique_catalog_journal_path("small_file_stage_before_publish");
    cleanup_catalog_files(journal_path);
    tachyon::worker::ImmutableExtentCatalog catalog(journal_path);

    uint64_t extent_id = 0;
    const bool staged = stage_prepared_small_file_extent(
        catalog,
        snapshot,
        &extent_id,
        &error);
    const bool still_not_local_durable =
        staged &&
        extent_id != 0 &&
        file_has_non_local_durable_pages(*fixture.shm, fixture.sb, meta) &&
        page->local_durable_epoch.load(std::memory_order_acquire) == 0;

    mark_prepared_small_file_locally_durable(*fixture.shm, fixture.sb, snapshot);
    const bool marked_after_explicit_commit =
        !file_has_non_local_durable_pages(*fixture.shm, fixture.sb, meta) &&
        page->local_durable_epoch.load(std::memory_order_acquire) ==
            page->write_epoch.load(std::memory_order_acquire);

    cleanup_catalog_files(journal_path);
    return still_not_local_durable && marked_after_explicit_commit;
}

bool case_small_file_upload_body_stream_uses_frozen_snapshot_bytes() {
    ShmFixture fixture("small_file_upload_body");
    FileMeta* meta = first_meta(*fixture.shm, fixture.sb);
    meta->is_valid = true;
    meta->id = 1;
    meta->file_size = 4;

    const uint32_t page_offset = fixture.allocator->allocate();
    Page* page = reinterpret_cast<Page*>(fixture.shm->get_ptr(page_offset));
    page->state.store(PageState::READY, std::memory_order_release);
    page->file_offset = 0;
    page->data_len = 4;
    page->write_epoch.store(23, std::memory_order_release);
    page->local_durable_epoch.store(0, std::memory_order_release);
    page->committed_epoch.store(0, std::memory_order_release);
    page->next_offset = TachyonConfig::NULL_OFFSET;
    std::memcpy(fixture.shm->get_ptr(page->data_offset), "BODY", 4);
    meta->first_page_offset = page_offset;
    meta->last_page_offset = page_offset;

    uint32_t meta_offset = TachyonConfig::NULL_OFFSET;
    if (!resolve_meta_offset(*fixture.shm, fixture.sb, meta, &meta_offset)) {
        return false;
    }

    tachyon::worker::PreparedSmallFileLocalDurableSnapshot snapshot{};
    std::string error;
    if (!prepare_small_file_local_durable_snapshot(
            *fixture.shm,
            fixture.sb,
            meta,
            meta_offset,
            {DirtyPageCommitInfo{page_offset, page->write_epoch.load(std::memory_order_acquire)}},
            &snapshot,
            &error)) {
        return false;
    }

    auto body = make_small_file_snapshot_body_stream(snapshot);
    if (!body) {
        return false;
    }

    std::memcpy(fixture.shm->get_ptr(page->data_offset), "LIVE", 4);

    std::string uploaded;
    char chunk[8]{};
    body->read(chunk, sizeof(chunk));
    uploaded.assign(chunk, static_cast<size_t>(body->gcount()));
    return uploaded == "BODY";
}

bool case_small_file_snapshot_preserves_frozen_length() {
    ShmFixture fixture("small_file_snapshot_size");
    FileMeta* meta = first_meta(*fixture.shm, fixture.sb);
    meta->is_valid = true;
    meta->id = 1;
    meta->file_size = 4;

    const uint32_t page_offset = fixture.allocator->allocate();
    Page* page = reinterpret_cast<Page*>(fixture.shm->get_ptr(page_offset));
    page->state.store(PageState::READY, std::memory_order_release);
    page->file_offset = 0;
    page->data_len = 4;
    page->write_epoch.store(29, std::memory_order_release);
    page->local_durable_epoch.store(0, std::memory_order_release);
    page->committed_epoch.store(0, std::memory_order_release);
    page->next_offset = TachyonConfig::NULL_OFFSET;
    std::memcpy(fixture.shm->get_ptr(page->data_offset), "SIZE", 4);
    meta->first_page_offset = page_offset;
    meta->last_page_offset = page_offset;

    uint32_t meta_offset = TachyonConfig::NULL_OFFSET;
    if (!resolve_meta_offset(*fixture.shm, fixture.sb, meta, &meta_offset)) {
        return false;
    }

    tachyon::worker::PreparedSmallFileLocalDurableSnapshot snapshot{};
    std::string error;
    if (!prepare_small_file_local_durable_snapshot(
            *fixture.shm,
            fixture.sb,
            meta,
            meta_offset,
            {DirtyPageCommitInfo{page_offset, page->write_epoch.load(std::memory_order_acquire)}},
            &snapshot,
            &error)) {
        return false;
    }

    meta->file_size = 99;
    std::memcpy(fixture.shm->get_ptr(page->data_offset), "MUT!", 4);

    auto body = make_small_file_snapshot_body_stream(snapshot);
    if (!body) {
        return false;
    }

    std::string uploaded;
    char chunk[16]{};
    body->read(chunk, sizeof(chunk));
    uploaded.assign(chunk, static_cast<size_t>(body->gcount()));
    return tachyon::worker::small_file_snapshot_content_length(snapshot) == 4 &&
           snapshot.resident_bytes.size() == 4 &&
           uploaded.size() == 4 &&
           uploaded == "SIZE";
}

}  // namespace

int main() {
    if (!case_local_durable_predicate_is_distinct_from_remote_commit()) {
        std::cerr << "[FAIL] local durable completion must diverge from remote committed state."
                  << std::endl;
        return 1;
    }
    if (!case_stage_success_advances_local_durable_without_remote_commit()) {
        std::cerr << "[FAIL] immutable extent staging must advance local durable completion before remote commit."
                  << std::endl;
        return 1;
    }
    if (!case_remote_commit_cannot_clean_beyond_local_durable_epoch()) {
        std::cerr << "[FAIL] remote commit must not clean bytes newer than the local durable boundary."
                  << std::endl;
        return 1;
    }
    if (!case_local_durable_remote_debt_pages_are_not_reclaimable_as_clean_cache()) {
        std::cerr << "[FAIL] local durable pages with remote debt must not be reclaimed as clean cache."
                  << std::endl;
        return 1;
    }
    if (!case_remote_committed_pages_are_reclaimable_as_clean_cache()) {
        std::cerr << "[FAIL] remote committed pages should be reclaimable as clean cache."
                  << std::endl;
        return 1;
    }
    if (!case_file_local_durable_stage_publishes_visible_overlay()) {
        std::cerr << "[FAIL] file local durable stage must publish a visible local overlay."
                  << std::endl;
        return 1;
    }
    if (!case_file_local_durable_stage_emits_runtime_mechanism_snapshot()) {
        std::cerr << "[FAIL] file local durable stage must emit runtime mechanism telemetry."
                  << std::endl;
        return 1;
    }
    if (!case_local_durable_resident_publish_publishes_wal_durable_bytes()) {
        std::cerr << "[FAIL] resident local-durable publish must make WAL-durable bytes visible."
                  << std::endl;
        return 1;
    }
    if (!case_file_local_durable_stage_persists_only_dirty_tail_after_append()) {
        std::cerr << "[FAIL] file local durable stage must persist only the dirty tail after append."
                  << std::endl;
        return 1;
    }
    if (!case_file_local_durable_stage_uses_chunk_bitmap_for_sparse_dirty_writes()) {
        std::cerr << "[FAIL] file local durable stage must persist sparse dirty chunks without staging the full min/max range."
                  << std::endl;
        return 1;
    }
    if (!case_file_local_durable_prepared_stage_uses_frozen_snapshot_bytes()) {
        std::cerr << "[FAIL] file local durable prepared staging must use frozen bytes and length."
                  << std::endl;
        return 1;
    }
    if (!case_file_local_durable_stage_waits_for_per_file_write_lock()) {
        std::cerr << "[FAIL] file local durable stage must wait for the per-file write lock."
                  << std::endl;
        return 1;
    }
    if (!case_file_local_durable_stage_does_not_mark_pages_when_publish_fails()) {
        std::cerr << "[FAIL] file local durable stage must not mark pages before manifest publish succeeds."
                  << std::endl;
        return 1;
    }
    if (!case_small_file_local_durable_helper_snapshots_and_marks_pages()) {
        std::cerr << "[FAIL] small-file local durable helper must stage resident bytes and advance local durable state."
                  << std::endl;
        return 1;
    }
    if (!case_small_file_local_durable_stage_uses_frozen_snapshot_bytes()) {
        std::cerr << "[FAIL] small-file local durable staging must use frozen bytes captured at snapshot time."
                  << std::endl;
        return 1;
    }
    if (!case_small_file_extent_stage_does_not_mark_pages_before_publish()) {
        std::cerr << "[FAIL] small-file local durable extent staging must not mark pages before publish succeeds."
                  << std::endl;
        return 1;
    }
    if (!case_small_file_upload_body_stream_uses_frozen_snapshot_bytes()) {
        std::cerr << "[FAIL] small-file upload body stream must use frozen bytes captured at snapshot time."
                  << std::endl;
        return 1;
    }
    if (!case_small_file_snapshot_preserves_frozen_length()) {
        std::cerr << "[FAIL] small-file upload path must keep frozen snapshot length after live file-size drift."
                  << std::endl;
        return 1;
    }
    std::cout << "[PASS] local durable state is tracked independently from remote commit." << std::endl;
    return 0;
}
