#pragma once

#include <condition_variable>
#include <cstdint>
#include <functional>
#include <memory>
#include <mutex>
#include <queue>
#include <string>
#include <thread>
#include <unordered_map>
#include <unordered_set>
#include <vector>

#include "core/config.hpp"

struct MPUState;

struct BackgroundTaskPoolStats {
    uint64_t pending = 0;
    uint64_t inflight = 0;
    uint64_t pending_peak = 0;
    uint64_t inflight_peak = 0;
    uint64_t depth_samples = 0;
    uint64_t depth_sum = 0;
    uint64_t depth_nonzero_samples = 0;
    uint64_t depth_ge_2_samples = 0;
    uint64_t depth_ge_4_samples = 0;
    uint64_t depth_peak = 0;
};

struct DirtyPageCommitInfo {
    uint32_t page_offset = TachyonConfig::NULL_OFFSET;
    uint32_t write_epoch = 0;
};

enum class WorkerTaskKind : uint8_t {
    DEFAULT = 0,
    MPU_UPLOAD_PART = 1,
    LOCAL_DURABLE_STAGE = 2,
    REMOTE_CLOSEOUT = 3,
};

enum class WorkerTaskSubmitResult : uint8_t {
    ACCEPTED = 0,
    DUPLICATE = 1,
    STOPPING = 2,
    INVALID = 3,
};

const char* worker_task_submit_result_to_cstr(WorkerTaskSubmitResult result);

struct WorkerTask {
    WorkerTaskKind kind = WorkerTaskKind::DEFAULT;
    uint32_t page_offset = TachyonConfig::NULL_OFFSET;
    uint32_t meta_offset = TachyonConfig::NULL_OFFSET;
    uint64_t generation = 0;
    bool is_speculative = false;
    bool coalesce_before_run = false;
    std::shared_ptr<MPUState> mpu_state;
    uint32_t part_number = 0;
    uint64_t part_offset = 0;
    uint64_t part_size = 0;
    std::vector<DirtyPageCommitInfo> dirty_pages_for_commit;
};

class BackgroundTaskPool {
public:
    using TaskHandler = std::function<void(const WorkerTask&)>;

    BackgroundTaskPool(size_t thread_count, TaskHandler handler);
    ~BackgroundTaskPool();

    BackgroundTaskPool(const BackgroundTaskPool&) = delete;
    BackgroundTaskPool& operator=(const BackgroundTaskPool&) = delete;

    WorkerTaskSubmitResult submit(const WorkerTask& task);
    BackgroundTaskPoolStats stats();
    void wait_for_file(uint32_t meta_offset);
    bool has_pending_or_inflight(uint32_t meta_offset);
    bool has_pending_or_inflight();
    void stop();

private:
    static size_t get_count_unlocked(const std::unordered_map<uint32_t, size_t>& m, uint32_t key);
    static void dec_and_cleanup_unlocked(std::unordered_map<uint32_t, size_t>& m, uint32_t key);
    void record_queue_depth_sample_unlocked();
    void worker_loop();

    TaskHandler handler_;
    std::mutex mutex_;
    std::condition_variable cv_;
    std::condition_variable idle_cv_;
    std::queue<WorkerTask> queue_;
    std::unordered_set<std::string> dedupe_keys_;
    std::unordered_map<uint32_t, size_t> pending_by_meta_;
    std::unordered_map<uint32_t, size_t> inflight_by_meta_;
    std::vector<std::thread> workers_;
    bool stopping_ = false;
    uint64_t pending_total_ = 0;
    uint64_t inflight_total_ = 0;
    uint64_t pending_peak_ = 0;
    uint64_t inflight_peak_ = 0;
    uint64_t queue_depth_samples_ = 0;
    uint64_t queue_depth_sum_ = 0;
    uint64_t queue_depth_nonzero_samples_ = 0;
    uint64_t queue_depth_ge_2_samples_ = 0;
    uint64_t queue_depth_ge_4_samples_ = 0;
    uint64_t queue_depth_peak_ = 0;
};
