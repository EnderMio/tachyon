#include <atomic>
#include <chrono>
#include <condition_variable>
#include <cstdint>
#include <cstdlib>
#include <filesystem>
#include <iostream>
#include <memory>
#include <mutex>
#include <string>
#include <thread>

#include <unistd.h>

#include "core/allocator.hpp"
#include "core/config.hpp"
#include "core/file_registry.hpp"
#include "core/layout.hpp"
#include "core/shm_manager.hpp"
#include "worker/page_cache_state.hpp"
#include "worker/background_task_pool.hpp"
#include "worker/local_durable_closeout_wait.hpp"

namespace {

std::string unique_shm_name(const char* suffix) {
    return std::string("/tachyon_test_closeout_local_durable_wait_") + suffix + "_" +
           std::to_string(static_cast<unsigned long long>(::getpid()));
}

struct BlockingTaskState {
    std::mutex mutex;
    std::condition_variable cv;
    bool started = false;
    bool release = false;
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

struct TestFixture {
    ScopedShm scoped_shm;
    SharedMemoryManager shm;
    SuperBlock* sb;
    BackgroundTaskPool read_miss_pool;
    BackgroundTaskPool prefetch_pool;
    BackgroundTaskPool local_durable_pool;
    BackgroundTaskPool remote_upload_pool;
    BlockingTaskState read_miss_task_state;
    BlockingTaskState prefetch_task_state;
    BlockingTaskState local_durable_task_state;
    BlockingTaskState remote_upload_task_state;

    explicit TestFixture(const char* suffix)
        : scoped_shm(unique_shm_name(suffix)),
          shm(scoped_shm.name, 1U << 20),
          sb(nullptr),
          read_miss_pool(1, [this](const WorkerTask&) {
              std::unique_lock<std::mutex> lock(read_miss_task_state.mutex);
              read_miss_task_state.started = true;
              read_miss_task_state.cv.notify_all();
              read_miss_task_state.cv.wait(lock, [this]() {
                  return read_miss_task_state.release;
              });
          }),
          prefetch_pool(1, [this](const WorkerTask&) {
              std::unique_lock<std::mutex> lock(prefetch_task_state.mutex);
              prefetch_task_state.started = true;
              prefetch_task_state.cv.notify_all();
              prefetch_task_state.cv.wait(lock, [this]() {
                  return prefetch_task_state.release;
              });
          }),
          local_durable_pool(1, [this](const WorkerTask&) {
              std::unique_lock<std::mutex> lock(local_durable_task_state.mutex);
              local_durable_task_state.started = true;
              local_durable_task_state.cv.notify_all();
              local_durable_task_state.cv.wait(lock, [this]() {
                  return local_durable_task_state.release;
              });
          }),
          remote_upload_pool(1, [this](const WorkerTask&) {
              std::unique_lock<std::mutex> lock(remote_upload_task_state.mutex);
              remote_upload_task_state.started = true;
              remote_upload_task_state.cv.notify_all();
              remote_upload_task_state.cv.wait(lock, [this]() {
                  return remote_upload_task_state.release;
              });
          }) {
        format_shared_memory(shm.get_base());
        sb = static_cast<SuperBlock*>(shm.get_base());
    }
};

bool start_blocking_task(BackgroundTaskPool& pool,
                         BlockingTaskState& state,
                         uint32_t meta_offset,
                         WorkerTaskKind kind) {
    WorkerTask task;
    task.kind = kind;
    task.meta_offset = meta_offset;
    task.page_offset = 1;
    if (pool.submit(task) != WorkerTaskSubmitResult::ACCEPTED) {
        return false;
    }

    std::unique_lock<std::mutex> lock(state.mutex);
    return state.cv.wait_for(
        lock,
        std::chrono::milliseconds(500),
        [&state]() { return state.started; });
}

void release_blocking_task(BlockingTaskState& state) {
    {
        std::lock_guard<std::mutex> lock(state.mutex);
        state.release = true;
    }
    state.cv.notify_all();
}

bool wait_returns_while_specific_pool_remains_blocked(TestFixture& fixture,
                                                      BlockingTaskState& blocked_state,
                                                      uint32_t meta_offset) {
    std::atomic<bool> finished{false};
    std::thread waiter([&]() {
        (void)wait_for_file_closeout_ready(
            fixture.read_miss_pool,
            fixture.prefetch_pool,
            fixture.local_durable_pool,
            meta_offset);
        finished.store(true, std::memory_order_release);
    });

    std::this_thread::sleep_for(std::chrono::milliseconds(100));
    const bool returned_while_task_still_blocked =
        finished.load(std::memory_order_acquire);
    release_blocking_task(blocked_state);
    waiter.join();
    return returned_while_task_still_blocked;
}

bool case_local_durable_wait_must_not_block_on_remote_upload_pool() {
    TestFixture fixture("local_durable");

    const uint32_t meta_offset = 1234;
    if (!start_blocking_task(
            fixture.remote_upload_pool,
            fixture.remote_upload_task_state,
            meta_offset,
            WorkerTaskKind::MPU_UPLOAD_PART)) {
        return false;
    }

    return wait_returns_while_specific_pool_remains_blocked(
        fixture,
        fixture.remote_upload_task_state,
        meta_offset);
}

bool case_local_durable_wait_must_not_block_on_read_miss_pool() {
    TestFixture fixture("read_miss");
    const uint32_t meta_offset = 2345;
    if (!start_blocking_task(
            fixture.read_miss_pool,
            fixture.read_miss_task_state,
            meta_offset,
            WorkerTaskKind::DEFAULT)) {
        return false;
    }
    return wait_returns_while_specific_pool_remains_blocked(
        fixture,
        fixture.read_miss_task_state,
        meta_offset);
}

bool case_local_durable_wait_must_not_block_on_prefetch_pool() {
    TestFixture fixture("prefetch");
    const uint32_t meta_offset = 3456;
    if (!start_blocking_task(
            fixture.prefetch_pool,
            fixture.prefetch_task_state,
            meta_offset,
            WorkerTaskKind::DEFAULT)) {
        return false;
    }
    return wait_returns_while_specific_pool_remains_blocked(
        fixture,
        fixture.prefetch_task_state,
        meta_offset);
}

bool case_local_durable_wait_must_block_on_local_stage_pool() {
    TestFixture fixture("local_stage");

    const uint32_t meta_offset = 4567;
    if (!start_blocking_task(
            fixture.local_durable_pool,
            fixture.local_durable_task_state,
            meta_offset,
            WorkerTaskKind::LOCAL_DURABLE_STAGE)) {
        return false;
    }

    std::atomic<bool> finished{false};
    std::thread waiter([&]() {
        (void)wait_for_file_closeout_ready(
            fixture.read_miss_pool,
            fixture.prefetch_pool,
            fixture.local_durable_pool,
            meta_offset);
        finished.store(true, std::memory_order_release);
    });

    std::this_thread::sleep_for(std::chrono::milliseconds(100));
    const bool still_waiting_for_local_stage =
        !finished.load(std::memory_order_acquire);

    release_blocking_task(fixture.local_durable_task_state);
    waiter.join();

    return still_waiting_for_local_stage;
}

bool case_local_durable_predicate_ignores_remote_commit_tail() {
    TestFixture fixture("predicate");

    FileRegistry registry(fixture.shm.get_base());
    FileMeta* meta = registry.create_or_get("/tachyon/local_durable_predicate.dat");
    if (!meta) {
        return false;
    }

    const uint32_t page_offset = fixture.shm.get_offset(meta) + sizeof(FileMeta);
    (void)page_offset;
    PageAllocator allocator(fixture.shm.get_base());
    const uint32_t allocated_page_offset = allocator.allocate();
    Page* page = reinterpret_cast<Page*>(fixture.shm.get_ptr(allocated_page_offset));
    page->state.store(PageState::READY, std::memory_order_release);
    page->file_offset = 0;
    page->data_len = 4096;
    page->write_epoch.store(7, std::memory_order_release);
    page->local_durable_epoch.store(7, std::memory_order_release);
    page->committed_epoch.store(0, std::memory_order_release);
    page->next_offset = TachyonConfig::NULL_OFFSET;

    meta->file_size = 4096;
    meta->first_page_offset = allocated_page_offset;
    meta->last_page_offset = allocated_page_offset;

    const bool remote_commit_tail_pages =
        file_has_remote_commit_tail_pages(fixture.shm, fixture.sb, meta);
    const bool non_local_durable_pages =
        file_has_non_local_durable_pages(fixture.shm, fixture.sb, meta);
    return remote_commit_tail_pages && !non_local_durable_pages;
}

}  // namespace

int main() {
    setenv("TACHYON_PAGE_SIZE", "4096", 1);
    setenv("TACHYON_POOL_SIZE", "1048576", 1);
    setenv("TACHYON_MAX_FILES", "16", 1);
    setenv("TACHYON_PERSISTENCE_MODE", "shm_only", 1);
    TachyonConfig::Reload();

    if (!case_local_durable_wait_must_not_block_on_remote_upload_pool()) {
        std::cerr << "[FAIL] local-durable closeout wait still blocks on remote upload work." << std::endl;
        return 1;
    }
    if (!case_local_durable_wait_must_not_block_on_read_miss_pool()) {
        std::cerr << "[FAIL] local-durable closeout wait still blocks on read-miss work." << std::endl;
        return 1;
    }
    if (!case_local_durable_wait_must_not_block_on_prefetch_pool()) {
        std::cerr << "[FAIL] local-durable closeout wait still blocks on prefetch work." << std::endl;
        return 1;
    }
    if (!case_local_durable_wait_must_block_on_local_stage_pool()) {
        std::cerr << "[FAIL] local-durable closeout wait does not wait for local staging." << std::endl;
        return 1;
    }
    if (!case_local_durable_predicate_ignores_remote_commit_tail()) {
        std::cerr << "[FAIL] local-durable readiness should ignore remote commit tail." << std::endl;
        return 1;
    }

    std::cout << "[PASS] local-durable closeout wait ignores remote MPU tail work." << std::endl;
    return 0;
}
