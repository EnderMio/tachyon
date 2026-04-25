#include <atomic>
#include <cstdint>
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
#include "core/local_wal.hpp"
#include "core/layout.hpp"
#include "core/shm_manager.hpp"

extern "C" int tachyon_test_commit_meta_to_local_wal(SharedMemoryManager* shm,
                                                      const SuperBlock* sb,
                                                      FileMeta* meta,
                                                      uint32_t meta_offset,
                                                      uint64_t owner_session_id,
                                                      uint64_t* out_tx_id);
extern "C" void* tachyon_test_create_handle_for_meta(FileMeta* meta, uint64_t session_id);
extern "C" void tachyon_test_destroy_handle(void* handle);
extern "C" void tachyon_test_record_local_wal_write_for_meta(FileMeta* meta,
                                                              SharedMemoryManager* shm,
                                                              Page* page,
                                                              uint32_t page_offset,
                                                              uint32_t offset_in_page,
                                                              uint32_t length,
                                                              uint32_t write_epoch);
extern "C" int tachyon_test_commit_pending_local_wal_for_meta(SharedMemoryManager* shm,
                                                               const SuperBlock* sb,
                                                               FileMeta* meta,
                                                               uint32_t meta_offset,
                                                               uint64_t owner_session_id,
                                                               uint64_t* out_tx_id);

namespace {

std::filesystem::path make_unique_wal_path(const char* case_name) {
    const auto pid = static_cast<unsigned long long>(::getpid());
    const auto tick = static_cast<unsigned long long>(
        std::filesystem::file_time_type::clock::now().time_since_epoch().count());
    return std::filesystem::path("/var/tmp") /
           (std::string("tachyon_local_wal_fsync_") + case_name + "_" +
            std::to_string(pid) + "_" + std::to_string(tick) + ".bin");
}

void cleanup_file(const std::filesystem::path& path) {
    std::error_code ec;
    std::filesystem::remove(path, ec);
}

struct ShmFixture {
    std::string shm_name;
    std::unique_ptr<SharedMemoryManager> shm;
    SuperBlock* sb{nullptr};
    std::unique_ptr<PageAllocator> allocator;
    std::unique_ptr<FileRegistry> registry;
    FileMeta* meta{nullptr};
    Page* page{nullptr};
    uint32_t meta_offset{TachyonConfig::NULL_OFFSET};
    uint32_t page_offset{TachyonConfig::NULL_OFFSET};

    explicit ShmFixture(const char* case_name) {
        setenv("TACHYON_PAGE_SIZE", "4096", 1);
        setenv("TACHYON_POOL_SIZE", "262144", 1);
        setenv("TACHYON_MAX_FILES", "8", 1);
        setenv("TACHYON_PERSISTENCE_MODE", "full", 1);
        setenv("S3_ENDPOINT", "http://127.0.0.1:4566", 1);
        setenv("S3_ACCESS_KEY", "test", 1);
        setenv("S3_SECRET_KEY", "test", 1);
        TachyonConfig::Reload();

        shm_name = std::string("/tachyon_test_local_wal_fsync_") + case_name + "_" +
                   std::to_string(static_cast<unsigned long long>(::getpid()));
        shm_unlink(shm_name.c_str());
        shm = std::make_unique<SharedMemoryManager>(shm_name, TachyonConfig::Get().pool_size);
        format_shared_memory(shm->get_base());
        sb = static_cast<SuperBlock*>(shm->get_base());
        allocator = std::make_unique<PageAllocator>(shm->get_base());
        registry = std::make_unique<FileRegistry>(shm->get_base());

        meta = registry->create_or_get("/tachyon/test_local_wal_fsync.dat");
        meta->file_size = 5;
        meta_offset = static_cast<uint32_t>(shm->get_offset(meta));

        page_offset = allocator->allocate();
        page = reinterpret_cast<Page*>(shm->get_ptr(page_offset));
        page->state.store(PageState::READY, std::memory_order_release);
        page->file_offset = 0;
        page->data_len = 5;
        page->write_epoch.store(9, std::memory_order_release);
        page->local_durable_epoch.store(0, std::memory_order_release);
        page->local_durable_dirty_start.store(0, std::memory_order_release);
        page->local_durable_dirty_end.store(5, std::memory_order_release);
        std::memcpy(shm->get_ptr(page->data_offset), "ABCDE", 5);

        meta->first_page_offset = page_offset;
        meta->last_page_offset = page_offset;
    }

    ~ShmFixture() {
        shm.reset();
        if (!shm_name.empty()) {
            shm_unlink(shm_name.c_str());
        }
    }
};

bool case_commit_meta_to_local_wal_persists_dirty_page() {
    const auto wal_path = make_unique_wal_path("single_page");
    cleanup_file(wal_path);
    setenv("TACHYON_LOCAL_WAL_PATH", wal_path.c_str(), 1);
    TachyonConfig::Reload();

    ShmFixture fixture("single_page");
    uint64_t tx_id = 0;
    const int rc = tachyon_test_commit_meta_to_local_wal(
        fixture.shm.get(),
        fixture.sb,
        fixture.meta,
        fixture.meta_offset,
        0xBEEF0001ULL,
        &tx_id);
    if (rc != 0) {
        cleanup_file(wal_path);
        return false;
    }

    tachyon::core::local_wal::ReplayState state{};
    const auto load = tachyon::core::local_wal::load_replay_state(wal_path, &state);
    cleanup_file(wal_path);

    return tx_id != 0 &&
           load.status == tachyon::core::local_wal::LoadStatus::OK &&
           state.transactions.size() == 1 &&
           state.transactions[0].file_id == fixture.meta->id &&
           state.transactions[0].writes.size() == 1 &&
           state.transactions[0].writes[0].write_epoch == 9 &&
           std::string(state.transactions[0].writes[0].data.begin(),
                       state.transactions[0].writes[0].data.end()) == "ABCDE" &&
           fixture.page->local_durable_epoch.load(std::memory_order_acquire) == 9 &&
           fixture.page->local_durable_dirty_end.load(std::memory_order_acquire) == 0;
}

bool case_commit_meta_to_local_wal_preserves_sparse_dirty_segments() {
    const auto wal_path = make_unique_wal_path("sparse_segments");
    cleanup_file(wal_path);
    setenv("TACHYON_LOCAL_WAL_PATH", wal_path.c_str(), 1);
    TachyonConfig::Reload();

    ShmFixture fixture("sparse_segments");
    fixture.meta->file_size = 4096;
    fixture.page->data_len = 4096;
    fixture.page->write_epoch.store(11, std::memory_order_release);
    fixture.page->local_durable_epoch.store(0, std::memory_order_release);
    fixture.page->local_durable_dirty_start.store(0, std::memory_order_release);
    fixture.page->local_durable_dirty_end.store(0, std::memory_order_release);

    auto* page_data = static_cast<char*>(fixture.shm->get_ptr(fixture.page->data_offset));
    std::memset(page_data, 0, 4096);
    std::memcpy(page_data + 64, "ABCDEFGH", 8);
    tachyon_test_record_local_wal_write_for_meta(
        fixture.meta,
        fixture.shm.get(),
        fixture.page,
        fixture.page_offset,
        64,
        8,
        10);
    std::memcpy(page_data + 2048, "QRSTUVWX", 8);
    tachyon_test_record_local_wal_write_for_meta(
        fixture.meta,
        fixture.shm.get(),
        fixture.page,
        fixture.page_offset,
        2048,
        8,
        11);

    uint64_t tx_id = 0;
    const int rc = tachyon_test_commit_pending_local_wal_for_meta(
        fixture.shm.get(),
        fixture.sb,
        fixture.meta,
        fixture.meta_offset,
        0xBEEF0002ULL,
        &tx_id);
    if (rc != 0) {
        cleanup_file(wal_path);
        return false;
    }

    tachyon::core::local_wal::ReplayState state{};
    const auto load = tachyon::core::local_wal::load_replay_state(wal_path, &state);
    cleanup_file(wal_path);

    return tx_id != 0 &&
           load.status == tachyon::core::local_wal::LoadStatus::OK &&
           state.transactions.size() == 1 &&
           state.transactions[0].writes.size() == 2 &&
           state.transactions[0].writes[0].file_offset == 64 &&
           state.transactions[0].writes[0].data.size() == 8 &&
           std::string(state.transactions[0].writes[0].data.begin(),
                       state.transactions[0].writes[0].data.end()) == "ABCDEFGH" &&
           state.transactions[0].writes[1].file_offset == 2048 &&
           state.transactions[0].writes[1].data.size() == 8 &&
           std::string(state.transactions[0].writes[1].data.begin(),
                       state.transactions[0].writes[1].data.end()) == "QRSTUVWX" &&
           fixture.page->local_durable_epoch.load(std::memory_order_acquire) == 11 &&
           fixture.page->local_durable_dirty_end.load(std::memory_order_acquire) == 0;
}

bool case_commit_pending_local_wal_is_file_scoped() {
    const auto wal_path = make_unique_wal_path("file_scoped");
    cleanup_file(wal_path);
    setenv("TACHYON_LOCAL_WAL_PATH", wal_path.c_str(), 1);
    TachyonConfig::Reload();

    ShmFixture fixture("file_scoped");
    fixture.meta->file_size = 4096;
    fixture.page->data_len = 4096;
    fixture.page->write_epoch.store(21, std::memory_order_release);
    fixture.page->local_durable_epoch.store(0, std::memory_order_release);
    fixture.page->local_durable_dirty_start.store(0, std::memory_order_release);
    fixture.page->local_durable_dirty_end.store(0, std::memory_order_release);

    auto* page_data = static_cast<char*>(fixture.shm->get_ptr(fixture.page->data_offset));
    std::memset(page_data, 0, 4096);
    void* handle_a = tachyon_test_create_handle_for_meta(
        fixture.meta,
        fixture.sb->session_id.load(std::memory_order_acquire));
    void* handle_b = tachyon_test_create_handle_for_meta(
        fixture.meta,
        fixture.sb->session_id.load(std::memory_order_acquire));
    if (!handle_a || !handle_b) {
        tachyon_test_destroy_handle(handle_a);
        tachyon_test_destroy_handle(handle_b);
        cleanup_file(wal_path);
        return false;
    }

    std::memcpy(page_data + 128, "HANDLEA!", 8);
    tachyon_test_record_local_wal_write_for_meta(
        fixture.meta,
        fixture.shm.get(),
        fixture.page,
        fixture.page_offset,
        128,
        8,
        21);

    uint64_t tx_id = 0;
    const int rc = tachyon_test_commit_pending_local_wal_for_meta(
        fixture.shm.get(),
        fixture.sb,
        fixture.meta,
        fixture.meta_offset,
        0xBEEF0003ULL,
        &tx_id);
    tachyon_test_destroy_handle(handle_a);
    tachyon_test_destroy_handle(handle_b);
    if (rc != 0) {
        cleanup_file(wal_path);
        return false;
    }

    tachyon::core::local_wal::ReplayState state{};
    const auto load = tachyon::core::local_wal::load_replay_state(wal_path, &state);
    cleanup_file(wal_path);

    return tx_id != 0 &&
           load.status == tachyon::core::local_wal::LoadStatus::OK &&
           state.transactions.size() == 1 &&
           state.transactions[0].writes.size() == 1 &&
           state.transactions[0].writes[0].file_offset == 128 &&
           std::string(state.transactions[0].writes[0].data.begin(),
                       state.transactions[0].writes[0].data.end()) == "HANDLEA!" &&
           fixture.page->local_durable_epoch.load(std::memory_order_acquire) == 21 &&
           fixture.page->local_durable_dirty_end.load(std::memory_order_acquire) == 0;
}

bool case_pending_local_wal_coalesces_overlaps_to_final_bytes() {
    const auto wal_path = make_unique_wal_path("overlap_order");
    cleanup_file(wal_path);
    setenv("TACHYON_LOCAL_WAL_PATH", wal_path.c_str(), 1);
    TachyonConfig::Reload();

    ShmFixture fixture("overlap_order");
    fixture.meta->file_size = 4096;
    fixture.page->data_len = 4096;
    fixture.page->write_epoch.store(32, std::memory_order_release);
    fixture.page->local_durable_epoch.store(0, std::memory_order_release);
    fixture.page->local_durable_dirty_start.store(0, std::memory_order_release);
    fixture.page->local_durable_dirty_end.store(0, std::memory_order_release);

    auto* page_data = static_cast<char*>(fixture.shm->get_ptr(fixture.page->data_offset));
    std::memset(page_data, 0, 4096);
    std::memcpy(page_data + 512, "BBBB", 4);
    tachyon_test_record_local_wal_write_for_meta(
        fixture.meta,
        fixture.shm.get(),
        fixture.page,
        fixture.page_offset,
        512,
        4,
        31);
    std::memcpy(page_data + 510, "AAAAAA", 6);
    tachyon_test_record_local_wal_write_for_meta(
        fixture.meta,
        fixture.shm.get(),
        fixture.page,
        fixture.page_offset,
        510,
        6,
        32);

    uint64_t tx_id = 0;
    const int rc = tachyon_test_commit_pending_local_wal_for_meta(
        fixture.shm.get(),
        fixture.sb,
        fixture.meta,
        fixture.meta_offset,
        0xBEEF0004ULL,
        &tx_id);
    if (rc != 0) {
        cleanup_file(wal_path);
        return false;
    }

    tachyon::core::local_wal::ReplayState state{};
    const auto load = tachyon::core::local_wal::load_replay_state(wal_path, &state);
    cleanup_file(wal_path);

    return tx_id != 0 &&
           load.status == tachyon::core::local_wal::LoadStatus::OK &&
           state.transactions.size() == 1 &&
           state.transactions[0].writes.size() == 1 &&
           state.transactions[0].writes[0].file_offset == 510 &&
           std::string(state.transactions[0].writes[0].data.begin(),
                       state.transactions[0].writes[0].data.end()) == "AAAAAA" &&
           fixture.page->local_durable_epoch.load(std::memory_order_acquire) == 32 &&
           fixture.page->local_durable_dirty_end.load(std::memory_order_acquire) == 0;
}

}  // namespace

int main() {
    if (!case_commit_meta_to_local_wal_persists_dirty_page()) {
        std::cerr << "[FAIL] local WAL fsync helper did not persist and acknowledge the dirty page."
                  << std::endl;
        return 1;
    }
    if (!case_commit_meta_to_local_wal_preserves_sparse_dirty_segments()) {
        std::cerr << "[FAIL] local WAL fsync helper expanded sparse dirty segments."
                  << std::endl;
        return 1;
    }
    if (!case_commit_pending_local_wal_is_file_scoped()) {
        std::cerr << "[FAIL] local WAL pending state is not file scoped."
                  << std::endl;
        return 1;
    }
    if (!case_pending_local_wal_coalesces_overlaps_to_final_bytes()) {
        std::cerr << "[FAIL] local WAL pending records did not coalesce overlapping writes to final bytes."
                  << std::endl;
        return 1;
    }

    std::cout << "[PASS] local WAL fsync helper persists dirty pages and advances local durable state."
              << std::endl;
    return 0;
}
