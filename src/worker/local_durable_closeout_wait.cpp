#include "worker/local_durable_closeout_wait.hpp"

#include <chrono>

#include "worker/background_task_pool.hpp"
#include "worker/timing_utils.hpp"

namespace {

uint64_t wait_for_file_local_durable_ready(BackgroundTaskPool& local_durable_pool,
                                           uint32_t meta_offset) {
    const auto begin = std::chrono::steady_clock::now();
    local_durable_pool.wait_for_file(meta_offset);
    return elapsed_wait_ms(begin);
}

}  // namespace

uint64_t wait_for_file_closeout_ready(BackgroundTaskPool& read_miss_pool,
                                      BackgroundTaskPool& prefetch_pool,
                                      BackgroundTaskPool& local_durable_pool,
                                      uint32_t meta_offset) {
    (void)read_miss_pool;
    (void)prefetch_pool;
    return wait_for_file_local_durable_ready(
        local_durable_pool,
        meta_offset);
}
