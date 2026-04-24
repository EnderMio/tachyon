#include <chrono>
#include <condition_variable>
#include <cstdint>
#include <iostream>
#include <mutex>

#include "core/config.hpp"
#include "worker/background_task_pool.hpp"

namespace {

struct BlockingTaskState {
    std::mutex mutex;
    std::condition_variable cv;
    bool started = false;
    bool release = false;
};

bool wait_until_started(BlockingTaskState& state) {
    std::unique_lock<std::mutex> lock(state.mutex);
    return state.cv.wait_for(
        lock,
        std::chrono::milliseconds(500),
        [&state]() { return state.started; });
}

void release_task(BlockingTaskState& state) {
    {
        std::lock_guard<std::mutex> lock(state.mutex);
        state.release = true;
    }
    state.cv.notify_all();
}

bool case_duplicate_local_durable_task_is_rejected_while_inflight() {
    BlockingTaskState state;
    BackgroundTaskPool pool(1, [&](const WorkerTask&) {
        std::unique_lock<std::mutex> lock(state.mutex);
        state.started = true;
        state.cv.notify_all();
        state.cv.wait(lock, [&state]() { return state.release; });
    });

    WorkerTask task{};
    task.kind = WorkerTaskKind::LOCAL_DURABLE_STAGE;
    task.page_offset = 4096;
    task.meta_offset = 4096;

    const WorkerTaskSubmitResult first_submit = pool.submit(task);
    const bool started = wait_until_started(state);
    const WorkerTaskSubmitResult duplicate_submit = pool.submit(task);

    release_task(state);
    pool.wait_for_file(task.meta_offset);

    return first_submit == WorkerTaskSubmitResult::ACCEPTED &&
           started &&
           duplicate_submit == WorkerTaskSubmitResult::DUPLICATE;
}

bool case_newer_remote_closeout_generation_is_accepted_while_prior_generation_inflight() {
    BlockingTaskState state;
    BackgroundTaskPool pool(1, [&](const WorkerTask&) {
        std::unique_lock<std::mutex> lock(state.mutex);
        state.started = true;
        state.cv.notify_all();
        state.cv.wait(lock, [&state]() { return state.release; });
    });

    WorkerTask first{};
    first.kind = WorkerTaskKind::REMOTE_CLOSEOUT;
    first.page_offset = 8192;
    first.meta_offset = 8192;
    first.generation = 7;

    WorkerTask newer = first;
    newer.generation = 8;

    const WorkerTaskSubmitResult first_submit = pool.submit(first);
    const bool started = wait_until_started(state);
    const WorkerTaskSubmitResult newer_submit = pool.submit(newer);

    release_task(state);
    pool.wait_for_file(first.meta_offset);

    return first_submit == WorkerTaskSubmitResult::ACCEPTED &&
           started &&
           newer_submit == WorkerTaskSubmitResult::ACCEPTED;
}

}  // namespace

int main() {
    if (!case_duplicate_local_durable_task_is_rejected_while_inflight()) {
        std::cerr << "[FAIL] duplicate local durable stage tasks should remain deduped while inflight."
                  << std::endl;
        return 1;
    }
    if (!case_newer_remote_closeout_generation_is_accepted_while_prior_generation_inflight()) {
        std::cerr << "[FAIL] newer remote closeout generations should not be deduped by an older inflight generation."
                  << std::endl;
        return 1;
    }

    std::cout << "[PASS] background task pool dedupes pending and inflight work."
              << std::endl;
    return 0;
}
