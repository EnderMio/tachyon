#include <atomic>
#include <chrono>
#include <condition_variable>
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
#include "core/shm_manager.hpp"
#include "worker/background_task_pool.hpp"
#include "worker/page_cache_state.hpp"
#include "worker/upload_pipeline.hpp"

namespace {

std::string unique_shm_name(const char* suffix) {
    return std::string("/tachyon_test_upload_pipeline_local_durable_") + suffix + "_" +
           std::to_string(static_cast<unsigned long long>(::getpid()));
}

struct BlockingTaskState {
    std::mutex mutex;
    std::condition_variable cv;
    bool started = false;
    bool release = false;
    WorkerTask task;
};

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
    BackgroundTaskPool local_durable_pool;
    BlockingTaskState task_state;

    explicit Fixture(const char* suffix)
        : scoped_shm(unique_shm_name(suffix)),
          shm(scoped_shm.name, 1U << 20),
          local_durable_pool(1, [this](const WorkerTask& task) {
              std::unique_lock<std::mutex> lock(task_state.mutex);
              task_state.task = task;
              task_state.started = true;
              task_state.cv.notify_all();
              task_state.cv.wait(lock, [this]() { return task_state.release; });
          }) {
        setenv("TACHYON_MAX_FILES", "4", 1);
        setenv("TACHYON_PAGE_SIZE", "4096", 1);
        setenv("TACHYON_POOL_SIZE", "262144", 1);
        setenv("TACHYON_PERSISTENCE_MODE", "shm_only", 1);
        TachyonConfig::Reload();

        format_shared_memory(shm.get_base());
        sb = static_cast<SuperBlock*>(shm.get_base());
        allocator = std::make_unique<PageAllocator>(shm.get_base());
        registry = std::make_unique<FileRegistry>(shm.get_base());
    }

    ~Fixture() {
        {
            std::lock_guard<std::mutex> lock(task_state.mutex);
            task_state.release = true;
        }
        task_state.cv.notify_all();
        local_durable_pool.stop();
    }
};

FileMeta* create_small_dirty_file(Fixture& fixture,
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
    page->write_epoch.store(5, std::memory_order_release);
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

bool case_small_file_local_durable_is_async_pool_work() {
    Fixture fixture("small_file_async");
    uint32_t meta_offset = TachyonConfig::NULL_OFFSET;
    FileMeta* meta = create_small_dirty_file(
        fixture,
        "/tachyon/local_durable_small_async.dat",
        "abc",
        &meta_offset);
    if (!meta || meta_offset == TachyonConfig::NULL_OFFSET) {
        return false;
    }

    if (!file_has_non_local_durable_pages(fixture.shm, fixture.sb, meta)) {
        return false;
    }

    bool scheduled_dirty_work = false;
    const bool ok = schedule_file_local_durable_work(
        fixture.shm,
        fixture.sb,
        meta,
        &fixture.local_durable_pool,
        "TEST_LOCAL_DURABLE",
        &scheduled_dirty_work,
        false);
    if (!ok || !scheduled_dirty_work) {
        return false;
    }

    {
        std::unique_lock<std::mutex> lock(fixture.task_state.mutex);
        if (!fixture.task_state.cv.wait_for(
                lock,
                std::chrono::milliseconds(500),
                [&fixture]() { return fixture.task_state.started; })) {
            return false;
        }
    }

    const WorkerTask observed_task = fixture.task_state.task;
    return observed_task.kind == WorkerTaskKind::LOCAL_DURABLE_STAGE &&
           observed_task.meta_offset == meta_offset &&
           observed_task.page_offset == meta_offset &&
           !observed_task.coalesce_before_run &&
           file_has_non_local_durable_pages(fixture.shm, fixture.sb, meta);
}

bool case_publish_intent_local_durable_work_is_marked_for_coalescing() {
    Fixture fixture("publish_intent_coalesce");
    uint32_t meta_offset = TachyonConfig::NULL_OFFSET;
    FileMeta* meta = create_small_dirty_file(
        fixture,
        "/tachyon/local_durable_publish_intent.dat",
        "abc",
        &meta_offset);
    if (!meta || meta_offset == TachyonConfig::NULL_OFFSET) {
        return false;
    }

    bool scheduled_dirty_work = false;
    const bool ok = dispatch_publish_intent_to_local_durable_work(
        fixture.shm,
        fixture.sb,
        TachyonConfig::NULL_OFFSET,
        meta_offset,
        &fixture.local_durable_pool,
        &scheduled_dirty_work);
    if (!ok || !scheduled_dirty_work) {
        return false;
    }

    {
        std::unique_lock<std::mutex> lock(fixture.task_state.mutex);
        if (!fixture.task_state.cv.wait_for(
                lock,
                std::chrono::milliseconds(500),
                [&fixture]() { return fixture.task_state.started; })) {
            return false;
        }
    }

    const WorkerTask observed_task = fixture.task_state.task;
    return observed_task.kind == WorkerTaskKind::LOCAL_DURABLE_STAGE &&
           observed_task.meta_offset == meta_offset &&
           observed_task.page_offset == meta_offset &&
           observed_task.coalesce_before_run;
}

}  // namespace

int main() {
    if (!case_small_file_local_durable_is_async_pool_work()) {
        std::cerr << "[FAIL] small-file local durable scheduling should enqueue background local staging."
                  << std::endl;
        return 1;
    }
    if (!case_publish_intent_local_durable_work_is_marked_for_coalescing()) {
        std::cerr << "[FAIL] publish-intent local durable scheduling should mark background work for coalescing."
                  << std::endl;
        return 1;
    }

    std::cout << "[PASS] upload pipeline local durable scheduling uses background local staging."
              << std::endl;
    return 0;
}
