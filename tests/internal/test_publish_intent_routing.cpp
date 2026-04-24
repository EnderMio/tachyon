#include <chrono>
#include <condition_variable>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <iostream>
#include <memory>
#include <mutex>
#include <string>

#include <unistd.h>

#include "core/allocator.hpp"
#include "core/config.hpp"
#include "core/file_registry.hpp"
#include "core/layout.hpp"
#include "core/per_file_rwlock.hpp"
#include "core/ring_buffer.hpp"
#include "core/shm_manager.hpp"
#include "worker/background_task_pool.hpp"
#include "worker/upload_pipeline.hpp"

namespace {

std::string unique_shm_name(const char* suffix) {
    return std::string("/tachyon_test_publish_intent_routing_") + suffix + "_" +
           std::to_string(static_cast<unsigned long long>(::getpid()));
}

struct TaskCapture {
    std::mutex mutex;
    std::condition_variable cv;
    bool started = false;
    bool release = false;
    WorkerTask task{};
};

struct ScopedShm {
    explicit ScopedShm(std::string value) : name(std::move(value)) {
        shm_unlink(name.c_str());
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
    BackgroundTaskPool local_durable_pool;
    TaskCapture local_capture;

    explicit Fixture(const char* suffix)
        : scoped_shm(unique_shm_name(suffix)),
          shm(scoped_shm.name, 1U << 20),
          local_durable_pool(1, [this](const WorkerTask& task) {
              std::unique_lock<std::mutex> lock(local_capture.mutex);
              local_capture.task = task;
              local_capture.started = true;
              local_capture.cv.notify_all();
              local_capture.cv.wait(lock, [this]() { return local_capture.release; });
          }) {
        setenv("TACHYON_MAX_FILES", "4", 1);
        setenv("TACHYON_PAGE_SIZE", "4096", 1);
        setenv("TACHYON_POOL_SIZE", "262144", 1);
        setenv("TACHYON_PERSISTENCE_MODE", "shm_only", 1);
        setenv("TACHYON_LOCK_TIMEOUT_MS_WORKER", "1", 1);
        setenv("TACHYON_LOCK_LEASE_MS_WORKER", "10", 1);
        TachyonConfig::Reload();

        format_shared_memory(shm.get_base());
        sb = static_cast<SuperBlock*>(shm.get_base());
        allocator = std::make_unique<PageAllocator>(shm.get_base());
        registry = std::make_unique<FileRegistry>(shm.get_base());
    }

    ~Fixture() {
        {
            std::lock_guard<std::mutex> local_lock(local_capture.mutex);
            local_capture.release = true;
        }
        local_capture.cv.notify_all();
        local_durable_pool.stop();
    }
};

FileMeta* create_dirty_file(Fixture& fixture,
                            const char* path,
                            const char* payload,
                            uint32_t* out_page_offset,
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
    page->write_epoch.store(9, std::memory_order_release);
    page->local_durable_epoch.store(0, std::memory_order_release);
    page->committed_epoch.store(0, std::memory_order_release);
    page->pin_count.store(0, std::memory_order_release);
    page->next_offset = TachyonConfig::NULL_OFFSET;
    std::memcpy(fixture.shm.get_ptr(page->data_offset), payload, payload_len);

    meta->file_size = payload_len;
    meta->first_page_offset = page_offset;
    meta->last_page_offset = page_offset;

    if (out_page_offset) {
        *out_page_offset = page_offset;
    }
    if (out_meta_offset) {
        *out_meta_offset = static_cast<uint32_t>(fixture.shm.get_offset(meta));
    }
    return meta;
}

bool wait_for_started(TaskCapture& capture) {
    std::unique_lock<std::mutex> lock(capture.mutex);
    return capture.cv.wait_for(
        lock,
        std::chrono::milliseconds(500),
        [&capture]() { return capture.started; });
}

bool case_publish_intent_routes_directly_to_local_durable_pool() {
    Fixture fixture("direct_local_durable");
    uint32_t page_offset = TachyonConfig::NULL_OFFSET;
    uint32_t meta_offset = TachyonConfig::NULL_OFFSET;
    FileMeta* meta = create_dirty_file(
        fixture,
        "/tachyon/publish_intent_route.dat",
        "abc",
        &page_offset,
        &meta_offset);
    if (!meta) {
        return false;
    }

    ManifestBufferEvent evt{};
    evt.type.store(ManifestEventType::PUBLISH_INTENT, std::memory_order_relaxed);
    evt.payload_offset = page_offset;
    evt.meta_offset = meta_offset;

    bool scheduled_dirty_work = false;
    if (!dispatch_publish_intent_to_local_durable_work(
            fixture.shm,
            fixture.sb,
            evt.payload_offset,
            evt.meta_offset,
            &fixture.local_durable_pool,
            &scheduled_dirty_work) ||
        !scheduled_dirty_work) {
        return false;
    }

    if (!wait_for_started(fixture.local_capture)) {
        return false;
    }

    return fixture.local_capture.task.kind == WorkerTaskKind::LOCAL_DURABLE_STAGE &&
           fixture.local_capture.task.meta_offset == meta_offset &&
           fixture.local_capture.task.page_offset == meta_offset;
}

bool case_publish_intent_enqueue_does_not_wait_for_per_file_write_lock() {
    Fixture fixture("direct_local_durable_lock_held");
    fixture.sb->session_id.store(123, std::memory_order_release);
    PerFileRWLockTable lock_table(fixture.shm.get_base());
    lock_table.set_enabled(true);

    uint32_t page_offset = TachyonConfig::NULL_OFFSET;
    uint32_t meta_offset = TachyonConfig::NULL_OFFSET;
    FileMeta* meta = create_dirty_file(
        fixture,
        "/tachyon/publish_intent_route_lock_held.dat",
        "abc",
        &page_offset,
        &meta_offset);
    if (!meta) {
        return false;
    }

    PerFileWriteGuard held_write_guard;
    if (!lock_table.try_acquire_write(
            meta_offset,
            999,
            10ULL * 1000ULL * 1000ULL,
            100ULL * 1000ULL * 1000ULL,
            &held_write_guard)) {
        return false;
    }

    bool scheduled_dirty_work = false;
    const bool dispatched = dispatch_publish_intent_to_local_durable_work(
        fixture.shm,
        fixture.sb,
        page_offset,
        meta_offset,
        &fixture.local_durable_pool,
        &scheduled_dirty_work);
    held_write_guard.release();

    if (!dispatched || !scheduled_dirty_work || !wait_for_started(fixture.local_capture)) {
        return false;
    }

    return fixture.local_capture.task.kind == WorkerTaskKind::LOCAL_DURABLE_STAGE &&
           fixture.local_capture.task.meta_offset == meta_offset &&
           fixture.local_capture.task.page_offset == meta_offset;
}

}  // namespace

int main() {
    if (!case_publish_intent_routes_directly_to_local_durable_pool()) {
        std::cerr << "[FAIL] publish intent must route directly to local durable staging."
                  << std::endl;
        return 1;
    }
    if (!case_publish_intent_enqueue_does_not_wait_for_per_file_write_lock()) {
        std::cerr << "[FAIL] publish intent enqueue must not wait for the foreground per-file write lock."
                  << std::endl;
        return 1;
    }

    std::cout << "[PASS] publish intent routes directly to local durable staging." << std::endl;
    return 0;
}
