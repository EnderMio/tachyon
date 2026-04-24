#include <atomic>
#include <cstdint>
#include <cstdlib>
#include <iostream>
#include <memory>
#include <string>

#include <unistd.h>

#include "core/allocator.hpp"
#include "core/config.hpp"
#include "core/file_registry.hpp"
#include "core/layout.hpp"
#include "core/shm_manager.hpp"
#include "worker/closeout_policy.hpp"
#include "worker/page_cache_state.hpp"

namespace {

std::string unique_shm_name(const char* suffix) {
    return std::string("/tachyon_test_closeout_policy_") + suffix + "_" +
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

    explicit Fixture(const char* suffix)
        : scoped_shm(unique_shm_name(suffix)),
          shm(scoped_shm.name, 1U << 20) {
        format_shared_memory(shm.get_base());
        sb = static_cast<SuperBlock*>(shm.get_base());
        allocator = std::make_unique<PageAllocator>(shm.get_base());
        registry = std::make_unique<FileRegistry>(shm.get_base());
    }
};

FileMeta* create_single_page_file(Fixture& fixture,
                                  const char* path,
                                  uint32_t write_epoch,
                                  uint32_t local_durable_epoch,
                                  uint32_t committed_epoch) {
    if (!fixture.registry || !fixture.allocator) {
        return nullptr;
    }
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

bool case_closeout_dirty_predicate_uses_local_durable_boundary() {
    Fixture fixture("predicate");
    FileMeta* meta = create_single_page_file(
        fixture,
        "/tachyon/closeout_local_durable_boundary.dat",
        9,
        9,
        0);
    if (!meta) {
        return false;
    }

    const bool dirty_for_remote_commit =
        file_has_remote_commit_tail_pages(fixture.shm, fixture.sb, meta);
    const bool dirty_for_ack =
        closeout_requires_local_durable_work(fixture.shm, fixture.sb, meta);
    return dirty_for_remote_commit && !dirty_for_ack;
}

bool case_remote_commit_tail_ignores_non_local_durable_writes() {
    Fixture fixture("remote_tail");
    FileMeta* meta = create_single_page_file(
        fixture,
        "/tachyon/remote_tail_boundary.dat",
        9,
        7,
        7);
    if (!meta) {
        return false;
    }

    return !file_has_remote_commit_tail_pages(fixture.shm, fixture.sb, meta) &&
           closeout_requires_local_durable_work(fixture.shm, fixture.sb, meta);
}

}  // namespace

int main() {
    setenv("TACHYON_PAGE_SIZE", "4096", 1);
    setenv("TACHYON_POOL_SIZE", "1048576", 1);
    setenv("TACHYON_MAX_FILES", "16", 1);
    setenv("TACHYON_PERSISTENCE_MODE", "shm_only", 1);
    TachyonConfig::Reload();

    if (!case_closeout_dirty_predicate_uses_local_durable_boundary()) {
        std::cerr << "[FAIL] closeout local-durable predicate still tracks remote commit tail."
                  << std::endl;
        return 1;
    }
    if (!case_remote_commit_tail_ignores_non_local_durable_writes()) {
        std::cerr << "[FAIL] remote commit tail should ignore writes that have not reached local durable storage."
                  << std::endl;
        return 1;
    }

    std::cout << "[PASS] closeout policy uses local durable readiness instead of remote commit tail."
              << std::endl;
    return 0;
}
