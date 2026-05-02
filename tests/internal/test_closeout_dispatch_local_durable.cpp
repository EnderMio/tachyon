#include <atomic>
#include <cerrno>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <iostream>
#include <memory>
#include <mutex>
#include <string>
#include <system_error>
#include <thread>

#include <unistd.h>

#include <aws/core/Aws.h>
#include <aws/s3/S3Client.h>

#include "core/s3_factory.hpp"
#include "core/allocator.hpp"
#include "core/config.hpp"
#include "core/file_registry.hpp"
#include "core/layout.hpp"
#include "core/local_wal.hpp"
#include "core/per_file_rwlock.hpp"
#include "core/shm_manager.hpp"
#include "worker/active_mpu_runtime.hpp"
#include "worker/background_task_pool.hpp"
#include "worker/closeout_dispatch.hpp"
#include "worker/immutable_extent_catalog.hpp"
#include "worker/local_durable_stage.hpp"
#include "worker/local_durable_closeout_wait.hpp"
#include "worker/manifest_publication_runtime.hpp"
#include "worker/manifest_journal.hpp"
#include "worker/page_cache_state.hpp"
#include "worker/remote_closeout.hpp"
#include "worker/shared_memory_owner.hpp"
#include "worker/worker_file_locking.hpp"

namespace {

using tachyon::worker::ImmutableExtentCatalog;

std::atomic<int> g_upload_file_to_s3_calls{0};
std::atomic<int> g_remote_closeout_enqueues{0};

Aws::SDKOptions& process_aws_options() {
    static Aws::SDKOptions options;
    return options;
}

void ensure_process_aws_initialized() {
    static const bool initialized = []() {
        Aws::InitAPI(process_aws_options());
        return true;
    }();
    (void)initialized;
}

std::filesystem::path make_unique_catalog_journal_path(const char* case_name) {
    const auto base = std::filesystem::temp_directory_path();
    const auto pid = static_cast<unsigned long long>(::getpid());
    const auto tick = static_cast<unsigned long long>(
        std::filesystem::file_time_type::clock::now().time_since_epoch().count());
    return base / (std::string("tachyon_closeout_dispatch_local_durable_") + case_name + "_" +
                   std::to_string(pid) + "_" + std::to_string(tick) + ".bin");
}

void cleanup_catalog_files(const std::filesystem::path& journal_path) {
    std::error_code ec;
    std::filesystem::remove(journal_path, ec);
    std::filesystem::remove(std::filesystem::path(journal_path.string() + ".payload"), ec);
}

std::filesystem::path make_unique_wal_path(const char* case_name) {
    const auto base = std::filesystem::temp_directory_path();
    const auto pid = static_cast<unsigned long long>(::getpid());
    const auto tick = static_cast<unsigned long long>(
        std::filesystem::file_time_type::clock::now().time_since_epoch().count());
    return base / (std::string("tachyon_closeout_dispatch_local_wal_") + case_name + "_" +
                   std::to_string(pid) + "_" + std::to_string(tick) + ".bin");
}

void cleanup_file(const std::filesystem::path& path) {
    std::error_code ec;
    std::filesystem::remove(path, ec);
}

std::string unique_shm_name(const char* suffix) {
    return std::string("/tachyon_test_closeout_dispatch_") + suffix + "_" +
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
    std::unique_ptr<PerFileRWLockTable> lock_table;
    BackgroundTaskPool read_miss_pool;
    BackgroundTaskPool prefetch_pool;
    BackgroundTaskPool local_durable_pool;
    BackgroundTaskPool remote_closeout_pool;
    MPURuntimeContext mpu_ctx;
    std::filesystem::path journal_path;
    std::unique_ptr<ImmutableExtentCatalog> catalog;
    ManifestPublicationRegistry publication_registry;
    std::unique_ptr<Aws::S3::S3Client> s3_client;

    explicit Fixture(const char* suffix)
        : scoped_shm(unique_shm_name(suffix)),
          shm(scoped_shm.name, 1U << 20),
          read_miss_pool(1, [](const WorkerTask&) {}),
          prefetch_pool(1, [](const WorkerTask&) {}),
          local_durable_pool(1, [](const WorkerTask&) {}),
          remote_closeout_pool(1, [](const WorkerTask& task) {
              if (task.kind == WorkerTaskKind::REMOTE_CLOSEOUT) {
                  g_remote_closeout_enqueues.fetch_add(1, std::memory_order_acq_rel);
              }
          }) {
        setenv("TACHYON_MAX_FILES", "4", 1);
        setenv("TACHYON_PAGE_SIZE", "4096", 1);
        setenv("TACHYON_POOL_SIZE", "262144", 1);
        setenv("TACHYON_PERSISTENCE_MODE", "shm_only", 1);
        setenv("AWS_EC2_METADATA_DISABLED", "true", 1);
        TachyonConfig::Reload();

        format_shared_memory(shm.get_base());
        sb = static_cast<SuperBlock*>(shm.get_base());
        sb->session_id.store(1, std::memory_order_release);
        allocator = std::make_unique<PageAllocator>(shm.get_base());
        registry = std::make_unique<FileRegistry>(shm.get_base());
        lock_table = std::make_unique<PerFileRWLockTable>(shm.get_base());
        lock_table->set_enabled(false);

        journal_path = make_unique_catalog_journal_path(suffix);
        cleanup_catalog_files(journal_path);
        catalog = std::make_unique<ImmutableExtentCatalog>(journal_path);
        publication_registry.journal_path = journal_path;
        publication_registry.catalog = catalog.get();
        g_immutable_extent_catalog.store(catalog.get(), std::memory_order_release);
        g_manifest_publication_registry.store(&publication_registry, std::memory_order_release);

        ensure_process_aws_initialized();
        s3_client = std::make_unique<Aws::S3::S3Client>(S3Factory::CreateClient());
    }

    ~Fixture() {
        g_manifest_publication_registry.store(nullptr, std::memory_order_release);
        g_immutable_extent_catalog.store(nullptr, std::memory_order_release);
        s3_client.reset();
        cleanup_catalog_files(journal_path);
    }
};

FileMeta* create_single_page_file(Fixture& fixture,
                                  const char* path,
                                  const char* payload,
                                  uint32_t* out_meta_offset) {
    FileMeta* meta = fixture.registry->create_or_get(path);
    if (!meta) {
        return nullptr;
    }

    const size_t payload_len = std::strlen(payload);
    const uint32_t page_offset = fixture.allocator->allocate();
    if (page_offset == TachyonConfig::NULL_OFFSET) {
        return nullptr;
    }
    Page* page = reinterpret_cast<Page*>(fixture.shm.get_ptr(page_offset));
    page->state.store(PageState::READY, std::memory_order_release);
    page->file_offset = 0;
    page->data_len = static_cast<uint32_t>(payload_len);
    page->write_epoch.store(3, std::memory_order_release);
    page->local_durable_epoch.store(0, std::memory_order_release);
    page->committed_epoch.store(0, std::memory_order_release);
    page->pin_count.store(0, std::memory_order_release);
    page->next_offset = TachyonConfig::NULL_OFFSET;
    std::memcpy(fixture.shm.get_ptr(page->data_offset), payload, payload_len);

    meta->file_size = payload_len;
    meta->first_page_offset = page_offset;
    meta->last_page_offset = page_offset;

    if (out_meta_offset) {
        *out_meta_offset = static_cast<uint32_t>(fixture.shm.get_offset(meta));
    }
    return meta;
}

WorkerCloseoutContext make_closeout_context(Fixture& fixture) {
    return WorkerCloseoutContext{
        *fixture.s3_client,
        fixture.shm,
        fixture.sb,
        std::string("unused-bucket"),
        *fixture.allocator,
        fixture.read_miss_pool,
        fixture.prefetch_pool,
        fixture.local_durable_pool,
        fixture.remote_closeout_pool,
        *fixture.lock_table,
        fixture.mpu_ctx,
    };
}

bool case_fsync_does_not_route_through_upload_pipeline() {
    Fixture fixture("fsync");
    uint32_t meta_offset = TachyonConfig::NULL_OFFSET;
    FileMeta* meta = create_single_page_file(fixture, "/tachyon/fsync_local_durable.dat", "LOCAL", &meta_offset);
    if (!meta || meta_offset == TachyonConfig::NULL_OFFSET) {
        return false;
    }

    WorkerCloseoutContext ctx = make_closeout_context(fixture);
    g_upload_file_to_s3_calls.store(0, std::memory_order_release);
    g_remote_closeout_enqueues.store(0, std::memory_order_release);
    handle_fsync_event(ctx, meta_offset, 7);
    fixture.remote_closeout_pool.wait_for_file(meta_offset);

    return g_upload_file_to_s3_calls.load(std::memory_order_acquire) == 0 &&
           g_remote_closeout_enqueues.load(std::memory_order_acquire) == 0 &&
           meta->sync_ack_seq.load(std::memory_order_acquire) == 7 &&
           meta->sync_ack_errno.load(std::memory_order_acquire) == 0 &&
           meta->local_visible_generation.load(std::memory_order_acquire) > 0 &&
           !file_has_non_local_durable_pages(fixture.shm, fixture.sb, meta);
}

bool case_file_close_does_not_route_through_upload_pipeline() {
    Fixture fixture("file_close");
    uint32_t meta_offset = TachyonConfig::NULL_OFFSET;
    FileMeta* meta =
        create_single_page_file(fixture, "/tachyon/file_close_local_durable.dat", "CLOSE", &meta_offset);
    if (!meta || meta_offset == TachyonConfig::NULL_OFFSET) {
        return false;
    }

    WorkerCloseoutContext ctx = make_closeout_context(fixture);
    g_upload_file_to_s3_calls.store(0, std::memory_order_release);
    g_remote_closeout_enqueues.store(0, std::memory_order_release);
    handle_file_close_event(ctx, meta_offset, 9);
    fixture.remote_closeout_pool.wait_for_file(meta_offset);

    return g_upload_file_to_s3_calls.load(std::memory_order_acquire) == 0 &&
           g_remote_closeout_enqueues.load(std::memory_order_acquire) == 0 &&
           meta->sync_ack_seq.load(std::memory_order_acquire) == 9 &&
           meta->sync_ack_errno.load(std::memory_order_acquire) == 0 &&
           meta->local_visible_generation.load(std::memory_order_acquire) > 0 &&
           !file_has_non_local_durable_pages(fixture.shm, fixture.sb, meta);
}

bool case_file_close_publishes_manifest_for_wal_durable_pages() {
    Fixture fixture("file_close_wal_durable");
    uint32_t meta_offset = TachyonConfig::NULL_OFFSET;
    FileMeta* meta =
        create_single_page_file(fixture, "/tachyon/file_close_wal_durable.dat", "WAL", &meta_offset);
    if (!meta || meta_offset == TachyonConfig::NULL_OFFSET) {
        return false;
    }
    Page* page = reinterpret_cast<Page*>(fixture.shm.get_ptr(meta->first_page_offset));
    if (!page) {
        return false;
    }
    const uint32_t write_epoch = page->write_epoch.load(std::memory_order_acquire);
    page->local_durable_epoch.store(write_epoch, std::memory_order_release);
    page->committed_epoch.store(0, std::memory_order_release);

    WorkerCloseoutContext ctx = make_closeout_context(fixture);
    g_upload_file_to_s3_calls.store(0, std::memory_order_release);
    g_remote_closeout_enqueues.store(0, std::memory_order_release);
    handle_file_close_event(ctx, meta_offset, 11);
    fixture.remote_closeout_pool.wait_for_file(meta_offset);

    tachyon::worker::manifest_journal::ManifestVisibleHead visible_head;
    {
        std::lock_guard<std::mutex> guard(fixture.publication_registry.mutex);
        auto* publication_state =
            ensure_manifest_publication_state_locked(&fixture.publication_registry, meta_offset);
        if (publication_state) {
            visible_head = publication_state->visible_head();
        }
    }

    return g_upload_file_to_s3_calls.load(std::memory_order_acquire) == 0 &&
           g_remote_closeout_enqueues.load(std::memory_order_acquire) == 0 &&
           meta->sync_ack_seq.load(std::memory_order_acquire) == 11 &&
           meta->sync_ack_errno.load(std::memory_order_acquire) == 0 &&
           visible_head.has_visible_generation &&
           visible_head.visible_file_size == meta->file_size &&
           visible_head.visible_extents.size() == 1 &&
           visible_head.visible_extents.front().payload &&
           visible_head.visible_extents.front().extent.logical_length == meta->file_size &&
           meta->local_visible_generation.load(std::memory_order_acquire) ==
               visible_head.generation.generation &&
           meta->remote_committed_generation.load(std::memory_order_acquire) == 0 &&
           meta->remote_closeout_reserved_generation.load(std::memory_order_acquire) == 0 &&
           file_has_remote_commit_tail_pages(fixture.shm, fixture.sb, meta) &&
           !file_has_non_local_durable_pages(fixture.shm, fixture.sb, meta);
}

bool case_explicit_remote_commit_request_enqueues_remote_closeout() {
    Fixture fixture("explicit_remote_commit");
    uint32_t meta_offset = TachyonConfig::NULL_OFFSET;
    FileMeta* meta =
        create_single_page_file(fixture, "/tachyon/explicit_remote_commit.dat", "CTRL", &meta_offset);
    if (!meta || meta_offset == TachyonConfig::NULL_OFFSET) {
        return false;
    }

    WorkerCloseoutContext ctx = make_closeout_context(fixture);
    g_remote_closeout_enqueues.store(0, std::memory_order_release);
    handle_remote_commit_request_event(ctx, meta_offset);
    fixture.remote_closeout_pool.wait_for_file(meta_offset);

    return g_remote_closeout_enqueues.load(std::memory_order_acquire) == 1 &&
           meta->local_visible_generation.load(std::memory_order_acquire) > 0 &&
           meta->remote_closeout_reserved_generation.load(std::memory_order_acquire) ==
               meta->local_visible_generation.load(std::memory_order_acquire) &&
           !file_has_non_local_durable_pages(fixture.shm, fixture.sb, meta);
}

bool case_explicit_remote_commit_publishes_wal_durable_tip_after_prior_generation_committed() {
    Fixture fixture("explicit_remote_commit_wal_tip");
    uint32_t meta_offset = TachyonConfig::NULL_OFFSET;
    FileMeta* meta =
        create_single_page_file(fixture, "/tachyon/explicit_remote_commit_wal_tip.dat", "OLD!", &meta_offset);
    if (!meta || meta_offset == TachyonConfig::NULL_OFFSET) {
        return false;
    }

    WorkerCloseoutContext ctx = make_closeout_context(fixture);
    handle_file_close_event(ctx, meta_offset, 21);
    const uint64_t old_generation =
        meta->local_visible_generation.load(std::memory_order_acquire);
    if (old_generation == 0) {
        return false;
    }

    Page* page = reinterpret_cast<Page*>(fixture.shm.get_ptr(meta->first_page_offset));
    const uint32_t old_epoch = page->local_durable_epoch.load(std::memory_order_acquire);
    meta->remote_committed_generation.store(old_generation, std::memory_order_release);
    meta->remote_closeout_reserved_generation.store(0, std::memory_order_release);
    page->committed_epoch.store(old_epoch, std::memory_order_release);

    const auto wal_path = make_unique_wal_path("explicit_remote_commit_wal_tip");
    cleanup_file(wal_path);
    setenv("TACHYON_LOCAL_WAL_PATH", wal_path.c_str(), 1);
    TachyonConfig::Reload();

    const uint32_t new_epoch = old_epoch + 1;
    std::memcpy(fixture.shm.get_ptr(page->data_offset), "NEW!", 4);
    page->write_epoch.store(new_epoch, std::memory_order_release);
    page->local_durable_epoch.store(new_epoch, std::memory_order_release);

    std::string wal_error;
    tachyon::core::local_wal::AppendResult append_result{};
    const bool wal_ok = tachyon::core::local_wal::append_transaction(
        wal_path,
        tachyon::core::local_wal::AppendRequest{
            .file_id = meta->id,
            .tx_id = 42,
            .visible_file_size = 4,
            .writes = {
                tachyon::core::local_wal::WriteRange{
                    .file_offset = 0,
                    .write_epoch = new_epoch,
                    .data = {'N', 'E', 'W', '!'},
                },
            },
        },
        &append_result,
        &wal_error);
    if (!wal_ok || append_result.refs.size() != 1) {
        unsetenv("TACHYON_LOCAL_WAL_PATH");
        cleanup_file(wal_path);
        TachyonConfig::Reload();
        return false;
    }

    g_remote_closeout_enqueues.store(0, std::memory_order_release);
    const bool committed = handle_remote_commit_request_event(ctx, meta_offset);
    fixture.remote_closeout_pool.wait_for_file(meta_offset);

    tachyon::worker::manifest_journal::ManifestVisibleHead visible_head;
    {
        std::lock_guard<std::mutex> guard(fixture.publication_registry.mutex);
        auto* publication_state =
            ensure_manifest_publication_state_locked(&fixture.publication_registry, meta_offset);
        if (publication_state) {
            visible_head = publication_state->visible_head();
        }
    }

    unsetenv("TACHYON_LOCAL_WAL_PATH");
    cleanup_file(wal_path);
    TachyonConfig::Reload();

    return committed &&
           g_remote_closeout_enqueues.load(std::memory_order_acquire) == 1 &&
           visible_head.has_visible_generation &&
           visible_head.generation.generation > old_generation &&
           visible_head.visible_extents.size() == 1 &&
           visible_head.visible_extents.front().source ==
               tachyon::worker::ManifestExtentSource::WAL &&
           visible_head.visible_extents.front().write_epoch == new_epoch &&
           visible_head.visible_extents.front().wal_tx_id == 42 &&
           meta->local_visible_generation.load(std::memory_order_acquire) ==
               visible_head.generation.generation &&
           meta->remote_closeout_reserved_generation.load(std::memory_order_acquire) ==
               visible_head.generation.generation;
}

bool case_background_local_durable_stage_does_not_auto_enqueue_remote_closeout() {
    Fixture fixture("background_local_durable_auto_remote");
    uint32_t meta_offset = TachyonConfig::NULL_OFFSET;
    FileMeta* meta =
        create_single_page_file(fixture, "/tachyon/background_local_durable_auto_remote.dat", "AUTO", &meta_offset);
    if (!meta || meta_offset == TachyonConfig::NULL_OFFSET) {
        return false;
    }

    g_remote_closeout_enqueues.store(0, std::memory_order_release);
    BackgroundTaskPool local_durable_pool(1, [&](const WorkerTask& task) {
        if (task.kind != WorkerTaskKind::LOCAL_DURABLE_STAGE) {
            return;
        }
        FileMeta* task_meta = meta_from_offset(fixture.shm, fixture.sb, task.meta_offset);
        if (!task_meta || !task_meta->is_valid) {
            return;
        }

        tachyon::worker::LocalDurableStageResult stage_result{};
        std::string stage_error;
        if (!tachyon::worker::stage_file_pages_locally_durable(
                fixture.shm,
                fixture.sb,
                task_meta,
                task.meta_offset,
                &stage_result,
                &stage_error)) {
            return;
        }
    });

    WorkerTask local_durable_task;
    local_durable_task.kind = WorkerTaskKind::LOCAL_DURABLE_STAGE;
    local_durable_task.page_offset = meta_offset;
    local_durable_task.meta_offset = meta_offset;
    const WorkerTaskSubmitResult submit_result = local_durable_pool.submit(local_durable_task);
    local_durable_pool.wait_for_file(meta_offset);
    fixture.remote_closeout_pool.wait_for_file(meta_offset);

    return submit_result == WorkerTaskSubmitResult::ACCEPTED &&
           g_remote_closeout_enqueues.load(std::memory_order_acquire) == 0 &&
           meta->local_visible_generation.load(std::memory_order_acquire) > 0 &&
           meta->remote_closeout_reserved_generation.load(std::memory_order_acquire) == 0;
}

bool case_background_local_durable_stage_preserves_reserved_remote_closeout() {
    Fixture fixture("background_local_durable_reserved_remote");
    uint32_t meta_offset = TachyonConfig::NULL_OFFSET;
    FileMeta* meta =
        create_single_page_file(fixture, "/tachyon/background_local_durable_reserved_remote.dat", "RESV", &meta_offset);
    if (!meta || meta_offset == TachyonConfig::NULL_OFFSET) {
        return false;
    }

    tachyon::worker::LocalDurableStageResult first_result{};
    std::string error;
    if (!tachyon::worker::stage_file_pages_locally_durable_and_enqueue_remote_closeout(
            fixture.shm,
            fixture.sb,
            &fixture.remote_closeout_pool,
            meta,
            meta_offset,
            "BACKGROUND_FIRST",
            &first_result,
            &error)) {
        return false;
    }
    const uint64_t reserved_generation =
        meta->remote_closeout_reserved_generation.load(std::memory_order_acquire);
    if (reserved_generation == 0) {
        return false;
    }

    Page* page = reinterpret_cast<Page*>(fixture.shm.get_ptr(meta->first_page_offset));
    if (!page) {
        return false;
    }
    char* data = static_cast<char*>(fixture.shm.get_ptr(page->data_offset));
    data[0] = 'N';
    page->write_epoch.fetch_add(1, std::memory_order_acq_rel);
    page->local_durable_dirty_start.store(0, std::memory_order_release);
    page->local_durable_dirty_end.store(1, std::memory_order_release);

    tachyon::worker::LocalDurableStageResult second_result{};
    error.clear();
    const bool ok = tachyon::worker::stage_file_pages_locally_durable(
        fixture.shm,
        fixture.sb,
        meta,
        meta_offset,
        &second_result,
        &error);

    return ok &&
           error.empty() &&
           second_result.published_manifest &&
           meta->local_visible_generation.load(std::memory_order_acquire) > reserved_generation &&
           meta->remote_closeout_reserved_generation.load(std::memory_order_acquire) ==
               reserved_generation &&
           !file_has_non_local_durable_pages(fixture.shm, fixture.sb, meta);
}

}  // namespace

bool upload_file_to_s3(Aws::S3::S3Client&,
                       SharedMemoryManager&,
                       const SuperBlock*,
                       const std::string&,
                       FileMeta*,
                       BackgroundTaskPool*,
                       MPURuntimeContext&,
                       const char*,
                       bool,
                       FinalizeFailureInfo*,
                       bool*,
                       bool) {
    g_upload_file_to_s3_calls.fetch_add(1, std::memory_order_acq_rel);
    errno = EIO;
    return false;
}

bool cleanup_terminal_failed_active_mpu_state(MPURuntimeContext&, uint32_t, const char*) {
    return false;
}

std::shared_ptr<MPUState> find_active_mpu_state(MPURuntimeContext&, uint32_t) {
    return nullptr;
}

bool acquire_per_file_write_guard_with_obs_retry(PerFileRWLockTable* lock_table,
                                                 const SuperBlock* sb,
                                                 uint32_t meta_offset,
                                                 const char* reason_tag,
                                                 const char*,
                                                 const char*,
                                                 const std::string&,
                                                 int,
                                                 int,
                                                 PerFileWriteGuard* out_guard) {
    if (!lock_table || !sb || !out_guard) {
        errno = EIO;
        return false;
    }
    (void)reason_tag;
    if (!is_valid_meta_offset(sb, meta_offset)) {
        errno = EINVAL;
        return false;
    }
    const bool acquired =
        lock_table->try_acquire_write(
            meta_offset,
            worker_lock_owner_session_id(sb),
            1,
            1,
            out_guard);
    if (!acquired) {
        errno = ETIMEDOUT;
    }
    return acquired;
}

int main() {
    if (!case_fsync_does_not_route_through_upload_pipeline()) {
        std::cerr << "[FAIL] fsync closeout still routes through upload pipeline." << std::endl;
        return 1;
    }
    if (!case_file_close_does_not_route_through_upload_pipeline()) {
        std::cerr << "[FAIL] file-close closeout still routes through upload pipeline." << std::endl;
        return 1;
    }
    if (!case_file_close_publishes_manifest_for_wal_durable_pages()) {
        std::cerr << "[FAIL] file-close should publish a visible manifest for WAL-durable pages."
                  << std::endl;
        return 1;
    }
    if (!case_explicit_remote_commit_request_enqueues_remote_closeout()) {
        std::cerr << "[FAIL] explicit remote commit request should enqueue remote closeout."
                  << std::endl;
        return 1;
    }
    if (!case_explicit_remote_commit_publishes_wal_durable_tip_after_prior_generation_committed()) {
        std::cerr << "[FAIL] explicit remote commit must publish WAL-durable bytes accepted after"
                  << " the prior visible generation was already committed." << std::endl;
        return 1;
    }
    if (!case_background_local_durable_stage_does_not_auto_enqueue_remote_closeout()) {
        std::cerr << "[FAIL] background local-durable stage should not automatically enqueue remote closeout."
                  << std::endl;
        return 1;
    }
    if (!case_background_local_durable_stage_preserves_reserved_remote_closeout()) {
        std::cerr << "[FAIL] background local-durable stage should preserve an already-reserved remote closeout."
                  << std::endl;
        return 1;
    }

    std::cout << "[PASS] closeout dispatch uses direct local durable stage." << std::endl;
    return 0;
}
