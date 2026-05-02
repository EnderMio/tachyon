#include <cstdlib>
#include <filesystem>
#include <functional>
#include <iostream>
#include <memory>
#include <sstream>
#include <string>
#include <system_error>
#include <vector>

#include <unistd.h>

#include "core/allocator.hpp"
#include "core/config.hpp"
#include "core/layout.hpp"
#include "core/local_wal.hpp"
#include "core/shm_manager.hpp"

#define main tachyon_recover_main_for_test
#include "tools/tachyon_recover.cpp"
#undef main

namespace {

bool page_has_non_local_durable_writes_for_test(const Page* page) {
    const uint32_t write_epoch = page->write_epoch.load(std::memory_order_acquire);
    const uint32_t local_durable_epoch =
        page->local_durable_epoch.load(std::memory_order_acquire);
    return write_epoch != local_durable_epoch;
}

bool page_has_background_object_store_gap_for_test(const Page* page) {
    const uint32_t write_epoch = page->write_epoch.load(std::memory_order_acquire);
    const uint32_t committed_epoch = page->committed_epoch.load(std::memory_order_acquire);
    return write_epoch != committed_epoch;
}

std::filesystem::path make_unique_manifest_journal_path(const char* case_name) {
    const auto base = std::filesystem::temp_directory_path();
    const auto pid = static_cast<unsigned long long>(::getpid());
    const auto tick = static_cast<unsigned long long>(
        std::filesystem::file_time_type::clock::now().time_since_epoch().count());
    return base / (std::string("tachyon_recover_orphans_manifest_") + case_name + "_" +
                   std::to_string(pid) + "_" + std::to_string(tick) + ".bin");
}

std::filesystem::path make_unique_local_wal_path(const char* case_name) {
    const auto pid = static_cast<unsigned long long>(::getpid());
    const auto tick = static_cast<unsigned long long>(
        std::filesystem::file_time_type::clock::now().time_since_epoch().count());
    return std::filesystem::path("/var/tmp") /
           (std::string("tachyon_recover_orphans_local_wal_") + case_name + "_" +
            std::to_string(pid) + "_" + std::to_string(tick) + ".bin");
}

void cleanup_manifest_files(const std::filesystem::path& journal_path) {
    std::error_code ec;
    std::filesystem::remove(journal_path, ec);
    std::filesystem::remove(std::filesystem::path(journal_path.string() + ".payload"), ec);
}

void cleanup_file(const std::filesystem::path& path) {
    std::error_code ec;
    std::filesystem::remove(path, ec);
}

struct ShmFixture {
    std::string shm_name;
    std::unique_ptr<SharedMemoryManager> shm;
    SuperBlock* sb = nullptr;
    PageAllocator* allocator = nullptr;

    explicit ShmFixture(const char* case_name) {
        setenv("TACHYON_MAX_FILES", "4", 1);
        setenv("TACHYON_PAGE_SIZE", "4096", 1);
        setenv("TACHYON_POOL_SIZE", "262144", 1);
        setenv("TACHYON_PERSISTENCE_MODE", "shm_only", 1);
        TachyonConfig::Reload();

        shm_name = std::string("/tachyon_recover_orphans_state_") + case_name + "_" +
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

std::string capture_stdout(const std::function<void()>& fn) {
    std::ostringstream oss;
    auto* old = std::cout.rdbuf(oss.rdbuf());
    fn();
    std::cout.rdbuf(old);
    return oss.str();
}

struct CommandResult {
    int exit_code = -1;
    std::string stdout_text;
};

CommandResult invoke_recover_command(ShmFixture& fixture,
                                     const std::vector<std::string>& args) {
    setenv("TACHYON_SHM_NAME", fixture.shm_name.c_str(), 1);
    TachyonConfig::Reload();

    std::vector<std::unique_ptr<char[]>> storage;
    std::vector<char*> argv;
    storage.reserve(args.size());
    argv.reserve(args.size());
    for (const std::string& arg : args) {
        auto owned = std::make_unique<char[]>(arg.size() + 1);
        std::memcpy(owned.get(), arg.c_str(), arg.size() + 1);
        argv.push_back(owned.get());
        storage.push_back(std::move(owned));
    }

    CommandResult result;
    result.stdout_text = capture_stdout([&]() {
        result.exit_code =
            tachyon_recover_main_for_test(static_cast<int>(argv.size()), argv.data());
    });
    return result;
}

bool case_mark_file_pages_locally_durable_preserves_background_object_store_state() {
    ShmFixture fixture("file_debt");
    FileMeta* meta = first_meta(*fixture.shm, fixture.sb);
    meta->is_valid = true;
    meta->id = 1;
    meta->file_size = 4096;
    std::snprintf(meta->filename, sizeof(meta->filename), "/recover-orphans-state");

    const uint32_t page_offset = fixture.allocator->allocate();
    Page* page = reinterpret_cast<Page*>(fixture.shm->get_ptr(page_offset));
    page->state.store(PageState::READY, std::memory_order_release);
    page->file_offset = 0;
    page->data_len = 4096;
    page->write_epoch.store(9, std::memory_order_release);
    page->local_durable_epoch.store(4, std::memory_order_release);
    page->committed_epoch.store(2, std::memory_order_release);
    page->next_offset = TachyonConfig::NULL_OFFSET;
    meta->first_page_offset = page_offset;
    meta->last_page_offset = page_offset;

    meta->local_visible_generation.store(7, std::memory_order_release);
    meta->remote_committed_generation.store(3, std::memory_order_release);
    meta->remote_closeout_reserved_generation.store(7, std::memory_order_release);

    mark_file_pages_locally_durable(*fixture.shm, fixture.sb, meta);

    return page->local_durable_epoch.load(std::memory_order_acquire) == 9 &&
           page->committed_epoch.load(std::memory_order_acquire) == 2 &&
           page_has_background_object_store_gap_for_test(page) &&
           !page_has_non_local_durable_writes_for_test(page) &&
           meta->local_visible_generation.load(std::memory_order_acquire) == 7 &&
           meta->remote_committed_generation.load(std::memory_order_acquire) == 3 &&
           meta->remote_closeout_reserved_generation.load(std::memory_order_acquire) == 7;
}

bool case_recover_orphans_stages_local_durable_without_closing_background_object_store_gap() {
    ShmFixture fixture("recover_orphans_local_durable_only");
    FileMeta* metas = first_meta(*fixture.shm, fixture.sb);
    FileMeta* meta = metas;
    meta->is_valid = true;
    meta->id = 9;
    meta->file_size = 4096;
    std::snprintf(meta->filename, sizeof(meta->filename), "/recover-orphans-local-durable-only");

    const uint32_t page_offset = fixture.allocator->allocate();
    if (page_offset == TachyonConfig::NULL_OFFSET) {
        return false;
    }
    Page* page = reinterpret_cast<Page*>(fixture.shm->get_ptr(page_offset));
    page->state.store(PageState::READY, std::memory_order_release);
    page->file_offset = 0;
    page->data_len = 4096;
    page->write_epoch.store(9, std::memory_order_release);
    page->local_durable_epoch.store(0, std::memory_order_release);
    page->committed_epoch.store(0, std::memory_order_release);
    page->pin_count.store(1, std::memory_order_release);
    page->next_offset = TachyonConfig::NULL_OFFSET;
    meta->first_page_offset = page_offset;
    meta->last_page_offset = page_offset;
    std::memset(fixture.shm->get_ptr(page->data_offset), 'R', 4096);
    invalidate_file_crc32_metadata(meta);

    const auto journal_path = make_unique_manifest_journal_path("recover_orphans_local_durable_only");
    cleanup_manifest_files(journal_path);
    setenv("TACHYON_MANIFEST_JOURNAL_PATH", journal_path.c_str(), 1);

    const CommandResult result =
        invoke_recover_command(fixture, {"tachyon_recover", "recover-orphans"});

    unsetenv("TACHYON_MANIFEST_JOURNAL_PATH");
    cleanup_manifest_files(journal_path);

    return result.exit_code == 0 &&
           result.stdout_text.find("recover-orphans summary: recovered=1, failed=0") !=
               std::string::npos &&
           page->local_durable_epoch.load(std::memory_order_acquire) == 9 &&
           page->committed_epoch.load(std::memory_order_acquire) == 0 &&
           !page_has_non_local_durable_writes_for_test(page) &&
           meta->local_visible_generation.load(std::memory_order_acquire) > 0 &&
           meta->remote_committed_generation.load(std::memory_order_acquire) == 0 &&
           meta->remote_closeout_reserved_generation.load(std::memory_order_acquire) == 0;
}

bool case_recover_orphans_replays_local_wal_before_staging_shm_residue() {
    ShmFixture fixture("recover_orphans_local_wal_replay");
    FileMeta* metas = first_meta(*fixture.shm, fixture.sb);
    FileMeta* meta = metas;
    meta->is_valid = true;
    meta->id = 0;
    meta->file_size = 5;
    std::snprintf(meta->filename, sizeof(meta->filename), "/recover-orphans-local-wal-replay");

    const uint32_t page_offset = fixture.allocator->allocate();
    if (page_offset == TachyonConfig::NULL_OFFSET) {
        return false;
    }
    Page* page = reinterpret_cast<Page*>(fixture.shm->get_ptr(page_offset));
    page->state.store(PageState::READY, std::memory_order_release);
    page->file_offset = 0;
    page->data_len = 5;
    page->write_epoch.store(9, std::memory_order_release);
    page->local_durable_epoch.store(0, std::memory_order_release);
    page->committed_epoch.store(0, std::memory_order_release);
    page->pin_count.store(0, std::memory_order_release);
    page->next_offset = TachyonConfig::NULL_OFFSET;
    meta->first_page_offset = page_offset;
    meta->last_page_offset = page_offset;
    std::memcpy(fixture.shm->get_ptr(page->data_offset), "WORLD", 5);

    const auto journal_path =
        make_unique_manifest_journal_path("recover_orphans_local_wal_replay");
    const auto wal_path =
        make_unique_local_wal_path("recover_orphans_local_wal_replay");
    cleanup_manifest_files(journal_path);
    cleanup_file(wal_path);

    tachyon::core::local_wal::AppendRequest request{};
    request.file_id = 0;
    request.tx_id = 1;
    request.visible_file_size = 5;
    request.writes.push_back(tachyon::core::local_wal::WriteRange{
        .file_offset = 0,
        .write_epoch = 7,
        .data = {'H', 'E', 'L', 'L', 'O'},
    });
    std::string wal_error;
    if (!tachyon::core::local_wal::append_transaction(wal_path, request, &wal_error)) {
        cleanup_manifest_files(journal_path);
        cleanup_file(wal_path);
        return false;
    }

    setenv("TACHYON_MANIFEST_JOURNAL_PATH", journal_path.c_str(), 1);
    setenv("TACHYON_LOCAL_WAL_PATH", wal_path.c_str(), 1);
    const CommandResult result =
        invoke_recover_command(fixture, {"tachyon_recover", "recover-orphans"});
    unsetenv("TACHYON_LOCAL_WAL_PATH");
    unsetenv("TACHYON_MANIFEST_JOURNAL_PATH");
    cleanup_manifest_files(journal_path);
    cleanup_file(wal_path);

    const char* page_data = static_cast<const char*>(fixture.shm->get_ptr(page->data_offset));
    return result.exit_code == 0 &&
           std::string(page_data, page_data + 5) == "HELLO" &&
           page->write_epoch.load(std::memory_order_acquire) == 7 &&
           page->local_durable_epoch.load(std::memory_order_acquire) == 7 &&
           meta->local_visible_generation.load(std::memory_order_acquire) > 0 &&
           meta->remote_committed_generation.load(std::memory_order_acquire) == 0;
}

bool write_wal_backed_visible_manifest_for_recover_test(
    const std::filesystem::path& journal_path,
    uint32_t meta_offset,
    const tachyon::core::local_wal::DurableRangeRef& ref) {
    cleanup_manifest_files(journal_path);

    tachyon::worker::manifest_journal::ManifestStagedExtentRecord staged{};
    staged.extent_id = 8001;
    staged.logical_offset = ref.logical_offset;
    staged.logical_length = ref.logical_length;
    staged.storage_offset = ref.logical_offset;
    staged.storage_length = ref.logical_length;
    staged.durable_payload_offset = ref.wal_record_offset + ref.wal_payload_offset;
    staged.durable_payload_length = ref.wal_payload_length;
    staged.source = tachyon::worker::ManifestExtentSource::WAL;
    staged.source_offset = ref.wal_record_offset + ref.wal_payload_offset;
    staged.source_length = ref.wal_payload_length;
    staged.wal_tx_id = ref.tx_id;
    staged.wal_record_offset = ref.wal_record_offset;
    staged.wal_payload_offset = ref.wal_payload_offset;
    staged.wal_payload_length = ref.wal_payload_length;
    staged.write_epoch = ref.write_epoch;

    tachyon::worker::manifest_journal::ManifestPublishedGenerationRecord generation{};
    generation.meta_offset = meta_offset;
    generation.generation.generation = 1;
    generation.visible_file_size = ref.logical_offset + ref.logical_length;
    generation.visible_extent_ids = {staged.extent_id};
    generation.staged_extent_records = {staged};

    std::string error;
    return tachyon::worker::manifest_journal::append_manifest_published_generation(
        journal_path,
        generation,
        &error);
}

bool case_recover_orphans_rejects_wal_backed_manifest_when_wal_missing() {
    ShmFixture fixture("recover_orphans_missing_wal_ref");
    FileMeta* metas = first_meta(*fixture.shm, fixture.sb);
    FileMeta* meta = metas;
    meta->is_valid = true;
    meta->id = 0;
    meta->file_size = 4;
    std::snprintf(meta->filename, sizeof(meta->filename), "/recover-orphans-missing-wal-ref");

    const auto journal_path =
        make_unique_manifest_journal_path("recover_orphans_missing_wal_ref");
    const auto wal_path =
        make_unique_local_wal_path("recover_orphans_missing_wal_ref");
    cleanup_manifest_files(journal_path);
    cleanup_file(wal_path);

    tachyon::core::local_wal::AppendRequest request{};
    request.file_id = meta->id;
    request.tx_id = 31;
    request.visible_file_size = 4;
    request.writes.push_back(tachyon::core::local_wal::WriteRange{
        .file_offset = 0,
        .write_epoch = 3,
        .data = {'D', 'A', 'T', 'A'},
    });
    tachyon::core::local_wal::AppendResult append_result{};
    std::string wal_error;
    if (!tachyon::core::local_wal::append_transaction(
            wal_path,
            request,
            &append_result,
            &wal_error) ||
        append_result.refs.size() != 1 ||
        !write_wal_backed_visible_manifest_for_recover_test(
            journal_path,
            static_cast<uint32_t>(fixture.shm->get_offset(meta)),
            append_result.refs.front())) {
        cleanup_manifest_files(journal_path);
        cleanup_file(wal_path);
        return false;
    }

    cleanup_file(wal_path);
    setenv("TACHYON_MANIFEST_JOURNAL_PATH", journal_path.c_str(), 1);
    setenv("TACHYON_LOCAL_WAL_PATH", wal_path.c_str(), 1);
    const CommandResult result =
        invoke_recover_command(fixture, {"tachyon_recover", "recover-orphans"});
    unsetenv("TACHYON_LOCAL_WAL_PATH");
    unsetenv("TACHYON_MANIFEST_JOURNAL_PATH");
    cleanup_manifest_files(journal_path);

    return result.exit_code != 0 &&
           result.stdout_text.find("recover-orphans summary") == std::string::npos;
}

bool case_show_stats_json_exposes_foreground_and_background_completion_fields() {
    ShmFixture fixture("stats_json");
    FileMeta* meta = first_meta(*fixture.shm, fixture.sb);
    meta->is_valid = true;
    meta->id = 2;
    meta->file_size = 4096;
    std::snprintf(meta->filename, sizeof(meta->filename), "/recover-stats-json");
    meta->local_visible_generation.store(11, std::memory_order_release);
    meta->remote_committed_generation.store(7, std::memory_order_release);
    meta->remote_closeout_reserved_generation.store(11, std::memory_order_release);

    const std::string json_text = capture_stdout([&]() {
        show_stats_json(*fixture.shm, fixture.sb, meta);
    });

    return json_text.find("\"sync_requested_generation\":") == std::string::npos &&
           json_text.find("\"sync_acked_generation\":") == std::string::npos &&
           json_text.find("\"local_visible_generation\": 11") != std::string::npos &&
           json_text.find("\"remote_committed_generation\": 7") != std::string::npos &&
           json_text.find("\"remote_closeout_reserved_generation\": 11") != std::string::npos;
}

bool case_show_stats_json_treats_local_durable_pages_as_clean() {
    ShmFixture fixture("stats_local_durable_clean");
    FileMeta* meta = first_meta(*fixture.shm, fixture.sb);
    meta->is_valid = true;
    meta->id = 12;
    meta->file_size = 4096;
    std::snprintf(meta->filename, sizeof(meta->filename), "/recover-stats-local-durable-clean");

    const uint32_t page_offset = fixture.allocator->allocate();
    if (page_offset == TachyonConfig::NULL_OFFSET) {
        return false;
    }
    Page* page = reinterpret_cast<Page*>(fixture.shm->get_ptr(page_offset));
    page->state.store(PageState::READY, std::memory_order_release);
    page->file_offset = 0;
    page->data_len = 4096;
    page->write_epoch.store(9, std::memory_order_release);
    page->local_durable_epoch.store(9, std::memory_order_release);
    page->committed_epoch.store(3, std::memory_order_release);
    page->next_offset = TachyonConfig::NULL_OFFSET;
    meta->first_page_offset = page_offset;
    meta->last_page_offset = page_offset;

    meta->local_visible_generation.store(9, std::memory_order_release);
    meta->remote_committed_generation.store(3, std::memory_order_release);
    meta->remote_closeout_reserved_generation.store(9, std::memory_order_release);

    const std::string json_text = capture_stdout([&]() {
        show_stats_json(*fixture.shm, fixture.sb, meta);
    });

    return json_text.find("\"dirty_pages\": 1") == std::string::npos &&
           json_text.find("\"dirty_pages\": 0") != std::string::npos &&
           json_text.find("\"dirty_orphan_files\": 0") != std::string::npos &&
           json_text.find("\"dirty_orphan\": false") != std::string::npos;
}

bool case_trigger_recovery_queues_file_close_event_for_live_worker() {
    ShmFixture fixture("trigger_recovery");
    FileMeta* meta = first_meta(*fixture.shm, fixture.sb);
    meta->is_valid = true;
    meta->id = 3;
    meta->file_size = 4096;
    std::snprintf(meta->filename, sizeof(meta->filename), "/recover-trigger");

    const uint32_t page_offset = fixture.allocator->allocate();
    if (page_offset == TachyonConfig::NULL_OFFSET) {
        return false;
    }
    Page* page = reinterpret_cast<Page*>(fixture.shm->get_ptr(page_offset));
    page->state.store(PageState::READY, std::memory_order_release);
    page->file_offset = 0;
    page->data_len = 4096;
    page->write_epoch.store(11, std::memory_order_release);
    page->local_durable_epoch.store(11, std::memory_order_release);
    page->committed_epoch.store(7, std::memory_order_release);
    page->next_offset = TachyonConfig::NULL_OFFSET;
    meta->first_page_offset = page_offset;
    meta->last_page_offset = page_offset;

    meta->local_visible_generation.store(11, std::memory_order_release);
    meta->remote_committed_generation.store(7, std::memory_order_release);
    meta->remote_closeout_reserved_generation.store(0, std::memory_order_release);

    if (!trigger_recovery(fixture.sb, meta, 0)) {
        return false;
    }

    ManifestBufferEvent evt{};
    if (!fixture.sb->ring_buffer.pop(evt)) {
        return false;
    }

    return evt.type.load(std::memory_order_relaxed) == ManifestEventType::PUBLISH_RESULT &&
           evt.payload_offset == fixture.sb->meta_area_offset &&
           evt.meta_offset == 0;
}

bool case_recover_help_mentions_drain_command() {
    const std::string help_text = capture_stdout([&]() {
        print_help("tachyon_recover");
    });
    return help_text.find("drain <file_id>") != std::string::npos;
}

bool case_recover_help_mentions_fence_and_commit_complete_commands() {
    const std::string help_text = capture_stdout([&]() {
        print_help("tachyon_recover");
    });
    return help_text.find("fence <file_id>") != std::string::npos &&
           help_text.find("commit_complete <file_id> [generation]") != std::string::npos;
}

bool case_trigger_recovery_queues_even_without_resident_pages_when_background_gap_exists() {
    ShmFixture fixture("trigger_recovery_gap");
    FileMeta* meta = first_meta(*fixture.shm, fixture.sb);
    meta->is_valid = true;
    meta->id = 4;
    meta->file_size = 4096;
    std::snprintf(meta->filename, sizeof(meta->filename), "/recover-trigger-gap");
    meta->first_page_offset = TachyonConfig::NULL_OFFSET;
    meta->last_page_offset = TachyonConfig::NULL_OFFSET;
    meta->local_visible_generation.store(9, std::memory_order_release);
    meta->remote_committed_generation.store(5, std::memory_order_release);

    if (!trigger_recovery(fixture.sb, meta, 0)) {
        return false;
    }

    ManifestBufferEvent evt{};
    if (!fixture.sb->ring_buffer.pop(evt)) {
        return false;
    }

    return evt.type.load(std::memory_order_relaxed) == ManifestEventType::PUBLISH_RESULT &&
           evt.payload_offset == fixture.sb->meta_area_offset &&
           evt.meta_offset == 0;
}

bool case_drain_waits_until_background_object_store_completion_reaches_target() {
    ShmFixture fixture("drain_wait");
    FileMeta* metas = first_meta(*fixture.shm, fixture.sb);
    FileMeta* meta = metas;
    meta->is_valid = true;
    meta->id = 5;
    meta->file_size = 4096;
    std::snprintf(meta->filename, sizeof(meta->filename), "/recover-drain-wait");
    meta->local_visible_generation.store(12, std::memory_order_release);
    meta->remote_committed_generation.store(8, std::memory_order_release);

    std::thread completer([&]() {
        std::this_thread::sleep_for(std::chrono::milliseconds(50));
        meta->remote_committed_generation.store(12, std::memory_order_release);
    });

    const bool ok =
        drain_background_object_store_completion(fixture.sb, metas, 0, 500);
    completer.join();

    return ok &&
           meta->remote_committed_generation.load(std::memory_order_acquire) == 12;
}

bool case_fence_command_reports_current_foreground_generation() {
    ShmFixture fixture("fence_command");
    FileMeta* metas = first_meta(*fixture.shm, fixture.sb);
    FileMeta* meta = metas;
    meta->is_valid = true;
    meta->id = 6;
    meta->file_size = 4096;
    std::snprintf(meta->filename, sizeof(meta->filename), "/recover-fence");
    meta->local_visible_generation.store(14, std::memory_order_release);
    meta->remote_committed_generation.store(8, std::memory_order_release);

    const CommandResult result =
        invoke_recover_command(fixture, {"tachyon_recover", "fence", "0"});
    return result.exit_code == 0 &&
           result.stdout_text.find("target_generation=14") != std::string::npos &&
           result.stdout_text.find("sync_acked_generation=") == std::string::npos &&
           result.stdout_text.find("remote_committed_generation=8") != std::string::npos;
}

bool case_commit_complete_command_waits_until_target_generation() {
    ShmFixture fixture("commit_complete");
    FileMeta* metas = first_meta(*fixture.shm, fixture.sb);
    FileMeta* meta = metas;
    meta->is_valid = true;
    meta->id = 7;
    meta->file_size = 4096;
    std::snprintf(meta->filename, sizeof(meta->filename), "/recover-commit-complete");
    meta->local_visible_generation.store(12, std::memory_order_release);
    meta->remote_committed_generation.store(8, std::memory_order_release);

    std::thread completer([&]() {
        std::this_thread::sleep_for(std::chrono::milliseconds(50));
        meta->remote_committed_generation.store(10, std::memory_order_release);
    });

    const CommandResult result =
        invoke_recover_command(fixture, {"tachyon_recover", "commit_complete", "0", "10"});
    completer.join();

    return result.exit_code == 0 &&
           result.stdout_text.find("target_generation=10") != std::string::npos &&
           meta->remote_committed_generation.load(std::memory_order_acquire) == 10;
}

bool case_commit_complete_command_rejects_generation_beyond_foreground_tip() {
    ShmFixture fixture("commit_complete_reject");
    FileMeta* metas = first_meta(*fixture.shm, fixture.sb);
    FileMeta* meta = metas;
    meta->is_valid = true;
    meta->id = 8;
    meta->file_size = 4096;
    std::snprintf(meta->filename, sizeof(meta->filename), "/recover-commit-complete-reject");
    meta->local_visible_generation.store(12, std::memory_order_release);
    meta->remote_committed_generation.store(8, std::memory_order_release);

    const CommandResult result =
        invoke_recover_command(fixture, {"tachyon_recover", "commit_complete", "0", "13"});
    return result.exit_code != 0;
}

}  // namespace

int main() {
    if (!case_mark_file_pages_locally_durable_preserves_background_object_store_state()) {
        std::cerr << "[FAIL] local durable page staging must not pretend that background object-store completion already happened."
                  << std::endl;
        return 1;
    }
    if (!case_recover_orphans_stages_local_durable_without_closing_background_object_store_gap()) {
        std::cerr << "[FAIL] recover-orphans must advance only local durable state and leave background object-store completion outstanding."
                  << std::endl;
        return 1;
    }
    if (!case_recover_orphans_replays_local_wal_before_staging_shm_residue()) {
        std::cerr << "[FAIL] recover-orphans must replay committed local WAL before trusting newer SHM residue."
                  << std::endl;
        return 1;
    }
    if (!case_recover_orphans_rejects_wal_backed_manifest_when_wal_missing()) {
        std::cerr << "[FAIL] recover-orphans must reject WAL-backed manifest heads when"
                  << " the referenced WAL is missing." << std::endl;
        return 1;
    }
    if (!case_show_stats_json_exposes_foreground_and_background_completion_fields()) {
        std::cerr << "[FAIL] recover stats json must expose foreground and background completion fields."
                  << std::endl;
        return 1;
    }
    if (!case_show_stats_json_treats_local_durable_pages_as_clean()) {
        std::cerr << "[FAIL] recover stats json must treat local durable pages as clean even when background object-store completion is still pending."
                  << std::endl;
        return 1;
    }
    if (!case_trigger_recovery_queues_file_close_event_for_live_worker()) {
        std::cerr << "[FAIL] recover trigger must queue file-close work for the live worker."
                  << std::endl;
        return 1;
    }
    if (!case_recover_help_mentions_drain_command()) {
        std::cerr << "[FAIL] recover help must advertise the drain command." << std::endl;
        return 1;
    }
    if (!case_recover_help_mentions_fence_and_commit_complete_commands()) {
        std::cerr << "[FAIL] recover help must advertise fence and commit_complete commands."
                  << std::endl;
        return 1;
    }
    if (!case_trigger_recovery_queues_even_without_resident_pages_when_background_gap_exists()) {
        std::cerr << "[FAIL] recover trigger must still queue closeout when only background object-store work remains."
                  << std::endl;
        return 1;
    }
    if (!case_drain_waits_until_background_object_store_completion_reaches_target()) {
        std::cerr << "[FAIL] drain must wait until background object-store completion reaches the target generation."
                  << std::endl;
        return 1;
    }
    if (!case_fence_command_reports_current_foreground_generation()) {
        std::cerr << "[FAIL] fence must report the current foreground completion generation."
                  << std::endl;
        return 1;
    }
    if (!case_commit_complete_command_waits_until_target_generation()) {
        std::cerr << "[FAIL] commit_complete must wait only until the requested generation."
                  << std::endl;
        return 1;
    }
    if (!case_commit_complete_command_rejects_generation_beyond_foreground_tip()) {
        std::cerr << "[FAIL] commit_complete must reject generations beyond the foreground tip."
                  << std::endl;
        return 1;
    }

    std::cout << "[PASS] recover state cleanup and stats expose split completion state." << std::endl;
    return 0;
}
