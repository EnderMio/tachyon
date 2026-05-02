#include <atomic>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <iostream>
#include <memory>
#include <string>
#include <system_error>

#include <unistd.h>

#include "core/allocator.hpp"
#include "core/config.hpp"
#include "core/file_registry.hpp"
#include "core/layout.hpp"
#include "core/local_wal.hpp"
#include "core/shm_manager.hpp"
#include "worker/active_mpu_runtime.hpp"
#include "worker/background_task_pool.hpp"
#include "worker/immutable_extent_catalog.hpp"
#include "worker/manifest_journal.hpp"
#include "worker/manifest_publication_runtime.hpp"
#include "worker/page_cache_state.hpp"
#include "worker/remote_closeout.hpp"
#include "worker/startup_recovery.hpp"

namespace {

using tachyon::worker::ImmutableExtentCatalog;

std::atomic<int> g_enqueued_remote_closeouts{0};

std::filesystem::path make_unique_catalog_journal_path(const char* case_name) {
    const auto base = std::filesystem::temp_directory_path();
    const auto pid = static_cast<unsigned long long>(::getpid());
    const auto tick = static_cast<unsigned long long>(
        std::filesystem::file_time_type::clock::now().time_since_epoch().count());
    return base / (std::string("tachyon_startup_recovery_local_durable_") + case_name + "_" +
                   std::to_string(pid) + "_" + std::to_string(tick) + ".bin");
}

std::filesystem::path make_unique_local_wal_path(const char* case_name) {
    const auto pid = static_cast<unsigned long long>(::getpid());
    const auto tick = static_cast<unsigned long long>(
        std::filesystem::file_time_type::clock::now().time_since_epoch().count());
    return std::filesystem::path("/var/tmp") /
           (std::string("tachyon_startup_recovery_local_wal_") + case_name + "_" +
            std::to_string(pid) + "_" + std::to_string(tick) + ".bin");
}

void cleanup_catalog_files(const std::filesystem::path& journal_path) {
    std::error_code ec;
    std::filesystem::remove(journal_path, ec);
    std::filesystem::remove(std::filesystem::path(journal_path.string() + ".payload"), ec);
}

void cleanup_file(const std::filesystem::path& path) {
    std::error_code ec;
    std::filesystem::remove(path, ec);
}

std::string unique_shm_name(const char* suffix) {
    return std::string("/tachyon_test_startup_recovery_") + suffix + "_" +
           std::to_string(static_cast<unsigned long long>(::getpid()));
}

struct ScopedShm {
    explicit ScopedShm(std::string name) : name(std::move(name)) {
        shm_unlink(this->name.c_str());
    }

    ~ScopedShm() {
        shm_unlink(name.c_str());
    }

    std::string name;
};

struct Fixture {
    ScopedShm scoped_shm;
    SharedMemoryManager shm;
    SuperBlock* sb = nullptr;
    std::unique_ptr<PageAllocator> allocator;
    std::unique_ptr<FileRegistry> registry;
    std::filesystem::path journal_path;
    std::unique_ptr<ImmutableExtentCatalog> catalog;
    ManifestPublicationRegistry publication_registry;

    explicit Fixture(const char* suffix)
        : scoped_shm(unique_shm_name(suffix)),
          shm(scoped_shm.name, 1U << 20) {
        format_shared_memory(shm.get_base());
        sb = static_cast<SuperBlock*>(shm.get_base());
        allocator = std::make_unique<PageAllocator>(shm.get_base());
        registry = std::make_unique<FileRegistry>(shm.get_base());
        journal_path = make_unique_catalog_journal_path(suffix);
        cleanup_catalog_files(journal_path);
        catalog = std::make_unique<ImmutableExtentCatalog>(journal_path);
        publication_registry.journal_path = journal_path;
        publication_registry.catalog = catalog.get();
        g_immutable_extent_catalog.store(catalog.get(), std::memory_order_release);
        g_manifest_publication_registry.store(&publication_registry, std::memory_order_release);
    }

    ~Fixture() {
        g_manifest_publication_registry.store(nullptr, std::memory_order_release);
        g_immutable_extent_catalog.store(nullptr, std::memory_order_release);
        cleanup_catalog_files(journal_path);
    }
};

FileMeta* create_single_page_file(Fixture& fixture,
                                  const char* path,
                                  uint32_t write_epoch,
                                  uint32_t local_durable_epoch,
                                  uint32_t committed_epoch) {
    FileMeta* meta = fixture.registry->create_or_get(path);
    if (!meta) {
        return nullptr;
    }

    const uint32_t page_offset = fixture.allocator->allocate();
    Page* page = reinterpret_cast<Page*>(fixture.shm.get_ptr(page_offset));
    page->state.store(PageState::READY, std::memory_order_release);
    page->file_offset = 0;
    page->data_len = 4096;
    page->write_epoch.store(write_epoch, std::memory_order_release);
    page->local_durable_epoch.store(local_durable_epoch, std::memory_order_release);
    page->committed_epoch.store(committed_epoch, std::memory_order_release);
    page->pin_count.store(0, std::memory_order_release);
    page->next_offset = TachyonConfig::NULL_OFFSET;

    meta->file_size = 4096;
    meta->first_page_offset = page_offset;
    meta->last_page_offset = page_offset;
    return meta;
}

bool case_startup_recovery_stages_non_local_durable_orphan() {
    Fixture fixture("non_local_durable_orphan");
    FileMeta* meta = create_single_page_file(
        fixture,
        "/tachyon/recovery_non_local_durable_orphan.dat",
        17,
        0,
        0);
    if (!meta) {
        return false;
    }

    Page* page = reinterpret_cast<Page*>(fixture.shm.get_ptr(meta->first_page_offset));
    std::memcpy(fixture.shm.get_ptr(page->data_offset), "ORPH", 4);
    page->data_len = 4;
    meta->file_size = 4;

    if (!file_has_non_local_durable_pages(fixture.shm, fixture.sb, meta)) {
        return false;
    }

    const uint32_t meta_offset = static_cast<uint32_t>(fixture.shm.get_offset(meta));
    BackgroundTaskPool pool(1, [](const WorkerTask& task) {
        if (task.kind == WorkerTaskKind::REMOTE_CLOSEOUT) {
            g_enqueued_remote_closeouts.fetch_add(1, std::memory_order_acq_rel);
        }
    });
    g_enqueued_remote_closeouts.store(0, std::memory_order_release);
    const StartupDirtyOrphanRecoveryStats stats =
        recover_dirty_orphan_files_on_startup(
            fixture.shm,
            fixture.sb,
            *fixture.allocator,
            &pool);
    pool.wait_for_file(meta_offset);

    return stats.dirty_orphan_files == 1 &&
           stats.recovered_files == 1 &&
           stats.failed_files == 0 &&
           stats.residual_dirty_orphan_files == 0 &&
           meta->local_visible_generation.load(std::memory_order_acquire) > 0 &&
           meta->remote_closeout_reserved_generation.load(std::memory_order_acquire) > 0 &&
           g_enqueued_remote_closeouts.load(std::memory_order_acquire) == 1 &&
           !file_has_non_local_durable_pages(fixture.shm, fixture.sb, meta);
}

bool case_startup_recovery_ignores_remote_only_tail() {
    Fixture fixture("remote_tail_only");
    FileMeta* meta = create_single_page_file(
        fixture,
        "/tachyon/recovery_remote_tail_only.dat",
        11,
        11,
        0);
    if (!meta) {
        return false;
    }

    tachyon::worker::manifest_journal::ManifestRecoveredFileState recovered_state{};
    recovered_state.has_visible_generation = true;
    recovered_state.visible_generation = {1, 0};
    recovered_state.visible_file_size = meta->file_size;
    fixture.publication_registry.bootstrap_recovery_states_by_meta_offset.emplace(
        static_cast<uint32_t>(fixture.shm.get_offset(meta)),
        recovered_state);
    hydrate_file_remote_completion_state_from_recovered_manifest(meta, recovered_state);

    if (!file_has_remote_commit_tail_pages(fixture.shm, fixture.sb, meta) ||
        file_has_non_local_durable_pages(fixture.shm, fixture.sb, meta) ||
        capture_foreground_visible_generation_checkpoint(meta).generation != 1) {
        return false;
    }

    const uint32_t meta_offset = static_cast<uint32_t>(fixture.shm.get_offset(meta));
    BackgroundTaskPool pool(1, [](const WorkerTask& task) {
        if (task.kind == WorkerTaskKind::REMOTE_CLOSEOUT) {
            g_enqueued_remote_closeouts.fetch_add(1, std::memory_order_acq_rel);
        }
    });
    g_enqueued_remote_closeouts.store(0, std::memory_order_release);
    const StartupDirtyOrphanRecoveryStats stats =
        recover_dirty_orphan_files_on_startup(
            fixture.shm,
            fixture.sb,
            *fixture.allocator,
            &pool);
    pool.wait_for_file(meta_offset);

    return stats.dirty_orphan_files == 0 &&
           stats.recovered_files == 0 &&
           stats.failed_files == 0 &&
           stats.residual_dirty_orphan_files == 0 &&
           meta->remote_closeout_reserved_generation.load(std::memory_order_acquire) > 0 &&
           g_enqueued_remote_closeouts.load(std::memory_order_acquire) == 1 &&
           file_has_remote_commit_tail_pages(fixture.shm, fixture.sb, meta) &&
           !file_has_non_local_durable_pages(fixture.shm, fixture.sb, meta);
}

bool case_startup_recovery_replays_local_wal_before_trusting_shm_residue() {
    Fixture fixture("local_wal_replay");
    FileMeta* meta = create_single_page_file(
        fixture,
        "/tachyon/recovery_local_wal_replay.dat",
        9,
        0,
        0);
    if (!meta) {
        return false;
    }

    Page* page = reinterpret_cast<Page*>(fixture.shm.get_ptr(meta->first_page_offset));
    std::memcpy(fixture.shm.get_ptr(page->data_offset), "WORLD", 5);
    page->data_len = 5;
    meta->file_size = 5;

    const auto wal_path = make_unique_local_wal_path("local_wal_replay");
    cleanup_file(wal_path);
    tachyon::core::local_wal::AppendRequest request{};
    request.file_id = meta->id;
    request.tx_id = 1;
    request.visible_file_size = 5;
    request.writes.push_back(tachyon::core::local_wal::WriteRange{
        .file_offset = 0,
        .write_epoch = 7,
        .data = {'H', 'E', 'L', 'L', 'O'},
    });
    std::string wal_error;
    if (!tachyon::core::local_wal::append_transaction(wal_path, request, &wal_error)) {
        cleanup_file(wal_path);
        return false;
    }

    setenv("TACHYON_LOCAL_WAL_PATH", wal_path.c_str(), 1);
    TachyonConfig::Reload();
    BackgroundTaskPool pool(1, [](const WorkerTask& task) {
        if (task.kind == WorkerTaskKind::REMOTE_CLOSEOUT) {
            g_enqueued_remote_closeouts.fetch_add(1, std::memory_order_acq_rel);
        }
    });
    g_enqueued_remote_closeouts.store(0, std::memory_order_release);
    const StartupDirtyOrphanRecoveryStats stats =
        recover_dirty_orphan_files_on_startup(
            fixture.shm,
            fixture.sb,
            *fixture.allocator,
            &pool);
    unsetenv("TACHYON_LOCAL_WAL_PATH");
    TachyonConfig::Reload();
    cleanup_file(wal_path);

    const char* page_data = static_cast<const char*>(fixture.shm.get_ptr(page->data_offset));
    return stats.failed_files == 0 &&
           std::string(page_data, page_data + 5) == "HELLO" &&
           page->write_epoch.load(std::memory_order_acquire) == 7 &&
           page->local_durable_epoch.load(std::memory_order_acquire) == 7 &&
           g_enqueued_remote_closeouts.load(std::memory_order_acquire) == 0;
}

bool case_startup_clean_cache_preserves_local_durable_remote_tail() {
    Fixture fixture("remote_tail_clean_cache");
    FileMeta* meta = create_single_page_file(
        fixture,
        "/tachyon/recovery_remote_tail_clean_cache.dat",
        13,
        13,
        0);
    if (!meta) {
        return false;
    }

    const uint32_t original_page_offset = meta->first_page_offset;
    if (original_page_offset == TachyonConfig::NULL_OFFSET) {
        return false;
    }

    const StartupCleanCacheRecoveryStats stats =
        recover_clean_file_cache_on_startup(
            fixture.shm,
            fixture.sb,
            *fixture.allocator);

    return stats.reclaimable_clean_files == 0 &&
           stats.reclaimed_files == 0 &&
           stats.reclaimed_pages == 0 &&
           meta->first_page_offset == original_page_offset &&
           meta->last_page_offset == original_page_offset;
}

bool case_startup_clean_cache_preserves_stale_fetching_read_miss() {
    Fixture fixture("stale_fetching_clean_cache");
    FileMeta* meta = create_single_page_file(
        fixture,
        "/tachyon/recovery_stale_fetching_clean_cache.dat",
        13,
        13,
        13);
    if (!meta) {
        return false;
    }

    const uint32_t original_page_offset = meta->first_page_offset;
    Page* page = reinterpret_cast<Page*>(fixture.shm.get_ptr(original_page_offset));
    page->state.store(PageState::FETCHING, std::memory_order_release);
    page->data_len = 0;
    page->pin_count.store(0, std::memory_order_release);

    const bool reclaimed = try_reclaim_clean_file_cache(
        fixture.shm,
        fixture.sb,
        *fixture.allocator,
        meta);

    return !reclaimed &&
           meta->first_page_offset == original_page_offset &&
           page->state.load(std::memory_order_acquire) == PageState::FETCHING;
}

bool case_startup_recovery_completes_stale_fetching_read_miss() {
    Fixture fixture("stale_fetching_read_miss");
    FileMeta* meta = create_single_page_file(
        fixture,
        "/tachyon/recovery_stale_fetching_read_miss.dat",
        17,
        17,
        17);
    if (!meta) {
        return false;
    }

    const uint32_t meta_offset = static_cast<uint32_t>(fixture.shm.get_offset(meta));
    const uint32_t page_offset = meta->first_page_offset;
    Page* page = reinterpret_cast<Page*>(fixture.shm.get_ptr(page_offset));
    page->state.store(PageState::FETCHING, std::memory_order_release);
    page->data_len = 0;
    page->pin_count.store(1, std::memory_order_release);

    const StartupReadMissRecoveryStats stats = recover_stale_read_miss_pages_on_startup(
        fixture.shm,
        fixture.sb,
        [&](uint32_t observed_page_offset, uint32_t observed_meta_offset, Page* observed_page) {
            if (observed_page_offset != page_offset ||
                observed_meta_offset != meta_offset ||
                observed_page != page ||
                observed_page->state.load(std::memory_order_acquire) != PageState::FETCHING) {
                return false;
            }
            std::memcpy(fixture.shm.get_ptr(observed_page->data_offset), "OK", 2);
            observed_page->data_len = 2;
            observed_page->state.store(PageState::READY, std::memory_order_release);
            return true;
        });

    const char* page_data = static_cast<const char*>(fixture.shm.get_ptr(page->data_offset));
    return stats.scanned_files == 1 &&
           stats.fetching_pages == 1 &&
           stats.recovered_pages == 1 &&
           stats.failed_pages == 0 &&
           std::string(page_data, page_data + 2) == "OK" &&
           page->state.load(std::memory_order_acquire) == PageState::READY &&
           page->pin_count.load(std::memory_order_acquire) == 1;
}

}  // namespace

int main() {
    setenv("TACHYON_PAGE_SIZE", "4096", 1);
    setenv("TACHYON_POOL_SIZE", "1048576", 1);
    setenv("TACHYON_MAX_FILES", "16", 1);
    setenv("TACHYON_PERSISTENCE_MODE", "shm_only", 1);
    TachyonConfig::Reload();

    if (!case_startup_recovery_stages_non_local_durable_orphan()) {
        std::cerr << "[FAIL] startup recovery should stage non-local-durable orphan files directly"
                  << " into local durable state." << std::endl;
        return 1;
    }
    if (!case_startup_recovery_ignores_remote_only_tail()) {
        std::cerr << "[FAIL] startup recovery should requeue files that are already local durable"
                  << " but still have unfinished object-store writes." << std::endl;
        return 1;
    }
    if (!case_startup_recovery_replays_local_wal_before_trusting_shm_residue()) {
        std::cerr << "[FAIL] startup recovery must replay committed local WAL before trusting newer SHM residue."
                  << std::endl;
        return 1;
    }
    if (!case_startup_clean_cache_preserves_local_durable_remote_tail()) {
        std::cerr << "[FAIL] startup clean-cache recovery must not reclaim resident pages that are"
                  << " only local durable and still carry remote commit tail." << std::endl;
        return 1;
    }
    if (!case_startup_clean_cache_preserves_stale_fetching_read_miss()) {
        std::cerr << "[FAIL] startup clean-cache recovery must not reclaim stale FETCHING"
                  << " read-miss pages before a replacement worker can complete them." << std::endl;
        return 1;
    }
    if (!case_startup_recovery_completes_stale_fetching_read_miss()) {
        std::cerr << "[FAIL] startup recovery must complete stale FETCHING read-miss pages"
                  << " so surviving shim waiters can continue after worker takeover." << std::endl;
        return 1;
    }

    std::cout << "[PASS] startup recovery restores both local-durable staging and unfinished"
              << " object-store completion work."
              << std::endl;
    return 0;
}
