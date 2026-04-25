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

namespace {

std::filesystem::path make_unique_wal_path(const char* case_name) {
    const auto pid = static_cast<unsigned long long>(::getpid());
    const auto tick = static_cast<unsigned long long>(
        std::filesystem::file_time_type::clock::now().time_since_epoch().count());
    return std::filesystem::path("/var/tmp") /
           (std::string("tachyon_local_wal_recover_") + case_name + "_" +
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

    explicit ShmFixture(const char* case_name) {
        setenv("TACHYON_PAGE_SIZE", "4096", 1);
        setenv("TACHYON_POOL_SIZE", "262144", 1);
        setenv("TACHYON_MAX_FILES", "8", 1);
        setenv("TACHYON_PERSISTENCE_MODE", "shm_only", 1);
        TachyonConfig::Reload();

        shm_name = std::string("/tachyon_test_local_wal_recover_") + case_name + "_" +
                   std::to_string(static_cast<unsigned long long>(::getpid()));
        shm_unlink(shm_name.c_str());
        shm = std::make_unique<SharedMemoryManager>(shm_name, TachyonConfig::Get().pool_size);
        format_shared_memory(shm->get_base());
        sb = static_cast<SuperBlock*>(shm->get_base());
        allocator = std::make_unique<PageAllocator>(shm->get_base());
        registry = std::make_unique<FileRegistry>(shm->get_base());
        meta = registry->create_or_get("/tachyon/test_local_wal_recover.dat");
    }

    ~ShmFixture() {
        shm.reset();
        if (!shm_name.empty()) {
            shm_unlink(shm_name.c_str());
        }
    }
};

FileMeta* first_meta(SharedMemoryManager& shm, const SuperBlock* sb) {
    return reinterpret_cast<FileMeta*>(static_cast<char*>(shm.get_base()) + sb->meta_area_offset);
}

bool case_replay_rehydrates_local_durable_page() {
    const auto wal_path = make_unique_wal_path("replay_page");
    cleanup_file(wal_path);

    ShmFixture fixture("replay_page");

    tachyon::core::local_wal::AppendRequest request{};
    request.file_id = fixture.meta->id;
    request.tx_id = 17;
    request.visible_file_size = 5;
    request.writes.push_back(tachyon::core::local_wal::WriteRange{
        .file_offset = 0,
        .write_epoch = 7,
        .data = {'H', 'E', 'L', 'L', 'O'},
    });

    std::string error;
    if (!tachyon::core::local_wal::append_transaction(wal_path, request, &error)) {
        cleanup_file(wal_path);
        return false;
    }

    tachyon::core::local_wal::ReplayState state{};
    const auto load = tachyon::core::local_wal::load_replay_state(wal_path, &state);
    if (load.status != tachyon::core::local_wal::LoadStatus::OK) {
        cleanup_file(wal_path);
        return false;
    }

    auto* metas = first_meta(*fixture.shm, fixture.sb);
    const bool replay_ok = tachyon::core::local_wal::replay_transactions_to_shared_memory(
        *fixture.shm,
        fixture.sb,
        metas,
        *fixture.allocator,
        state,
        &error);
    cleanup_file(wal_path);
    if (!replay_ok) {
        return false;
    }

    if (fixture.meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
        return false;
    }
    Page* page = reinterpret_cast<Page*>(fixture.shm->get_ptr(fixture.meta->first_page_offset));
    const char* page_data = static_cast<const char*>(fixture.shm->get_ptr(page->data_offset));
    return fixture.meta->file_size == 5 &&
           page->state.load(std::memory_order_acquire) == PageState::READY &&
           page->write_epoch.load(std::memory_order_acquire) == 7 &&
           page->local_durable_epoch.load(std::memory_order_acquire) == 7 &&
           std::string(page_data, page_data + 5) == "HELLO";
}

}  // namespace

int main() {
    if (!case_replay_rehydrates_local_durable_page()) {
        std::cerr << "[FAIL] local WAL replay did not reconstruct the durable page state." << std::endl;
        return 1;
    }

    std::cout << "[PASS] local WAL replay rebuilds shared-memory durable pages." << std::endl;
    return 0;
}
