#include "worker/background_flush_pool.hpp"

#include <algorithm>
#include <mutex>
#include <utility>

const char* flush_task_submit_result_to_cstr(FlushTaskSubmitResult result) {
    switch (result) {
        case FlushTaskSubmitResult::ACCEPTED:
            return "ACCEPTED";
        case FlushTaskSubmitResult::DUPLICATE:
            return "DUPLICATE";
        case FlushTaskSubmitResult::STOPPING:
            return "STOPPING";
        case FlushTaskSubmitResult::INVALID:
            return "INVALID";
    }
    return "UNKNOWN";
}

BackgroundFlushPool::BackgroundFlushPool(size_t thread_count, FlushTaskHandler handler)
    : handler_(std::move(handler)) {
    record_queue_depth_sample_unlocked();
    const size_t actual_threads = std::max<size_t>(1, thread_count);
    workers_.reserve(actual_threads);
    for (size_t i = 0; i < actual_threads; ++i) {
        workers_.emplace_back([this]() { worker_loop(); });
    }
}

BackgroundFlushPool::~BackgroundFlushPool() {
    stop();
}

FlushTaskSubmitResult BackgroundFlushPool::submit(const PageFlushTask& task) {
    if (task.page_offset == TachyonConfig::NULL_OFFSET ||
        task.meta_offset == TachyonConfig::NULL_OFFSET) {
        return FlushTaskSubmitResult::INVALID;
    }

    std::lock_guard<std::mutex> guard(mutex_);
    if (stopping_) {
        return FlushTaskSubmitResult::STOPPING;
    }

    const uint64_t dedupe_key =
        (static_cast<uint64_t>(task.meta_offset) << 32) | static_cast<uint64_t>(task.page_offset);
    if (dedupe_keys_.find(dedupe_key) != dedupe_keys_.end()) {
        return FlushTaskSubmitResult::DUPLICATE;
    }

    queue_.push(task);
    dedupe_keys_.insert(dedupe_key);
    pending_by_meta_[task.meta_offset]++;
    pending_total_++;
    pending_peak_ = std::max<uint64_t>(pending_peak_, pending_total_);
    record_queue_depth_sample_unlocked();
    cv_.notify_one();
    return FlushTaskSubmitResult::ACCEPTED;
}

BackgroundFlushPoolStats BackgroundFlushPool::stats() {
    std::lock_guard<std::mutex> guard(mutex_);
    return BackgroundFlushPoolStats{
        pending_total_,
        inflight_total_,
        pending_peak_,
        inflight_peak_,
        queue_depth_samples_,
        queue_depth_sum_,
        queue_depth_nonzero_samples_,
        queue_depth_ge_2_samples_,
        queue_depth_ge_4_samples_,
        queue_depth_peak_,
    };
}

void BackgroundFlushPool::wait_for_file(uint32_t meta_offset) {
    if (meta_offset == TachyonConfig::NULL_OFFSET) {
        return;
    }

    std::unique_lock<std::mutex> lock(mutex_);
    idle_cv_.wait(lock, [this, meta_offset]() {
        return get_count_unlocked(pending_by_meta_, meta_offset) == 0 &&
               get_count_unlocked(inflight_by_meta_, meta_offset) == 0;
    });
}

bool BackgroundFlushPool::has_pending_or_inflight(uint32_t meta_offset) {
    std::lock_guard<std::mutex> guard(mutex_);
    return get_count_unlocked(pending_by_meta_, meta_offset) > 0 ||
           get_count_unlocked(inflight_by_meta_, meta_offset) > 0;
}

bool BackgroundFlushPool::has_pending_or_inflight() {
    std::lock_guard<std::mutex> guard(mutex_);
    return pending_total_ > 0 || inflight_total_ > 0;
}

void BackgroundFlushPool::stop() {
    {
        std::lock_guard<std::mutex> guard(mutex_);
        if (stopping_) {
            return;
        }
        stopping_ = true;
    }
    cv_.notify_all();
    for (auto& worker : workers_) {
        if (worker.joinable()) {
            worker.join();
        }
    }
    workers_.clear();
}

size_t BackgroundFlushPool::get_count_unlocked(
    const std::unordered_map<uint32_t, size_t>& m,
    uint32_t key) {
    auto it = m.find(key);
    return (it == m.end()) ? 0 : it->second;
}

void BackgroundFlushPool::dec_and_cleanup_unlocked(
    std::unordered_map<uint32_t, size_t>& m,
    uint32_t key) {
    auto it = m.find(key);
    if (it == m.end()) {
        return;
    }
    if (it->second <= 1) {
        m.erase(it);
    } else {
        it->second--;
    }
}

void BackgroundFlushPool::record_queue_depth_sample_unlocked() {
    const uint64_t depth = pending_total_ + inflight_total_;
    queue_depth_samples_++;
    queue_depth_sum_ += depth;
    if (depth != 0) {
        queue_depth_nonzero_samples_++;
    }
    if (depth >= 2) {
        queue_depth_ge_2_samples_++;
    }
    if (depth >= 4) {
        queue_depth_ge_4_samples_++;
    }
    queue_depth_peak_ = std::max<uint64_t>(queue_depth_peak_, depth);
}

void BackgroundFlushPool::worker_loop() {
    while (true) {
        PageFlushTask task{};
        {
            std::unique_lock<std::mutex> lock(mutex_);
            cv_.wait(lock, [this]() { return stopping_ || !queue_.empty(); });
            if (queue_.empty()) {
                if (stopping_) {
                    return;
                }
                continue;
            }

            task = queue_.front();
            queue_.pop();
            if (pending_total_ > 0) {
                pending_total_--;
            }

            const uint64_t dedupe_key =
                (static_cast<uint64_t>(task.meta_offset) << 32) | static_cast<uint64_t>(task.page_offset);
            dedupe_keys_.erase(dedupe_key);
            dec_and_cleanup_unlocked(pending_by_meta_, task.meta_offset);
            inflight_by_meta_[task.meta_offset]++;
            inflight_total_++;
            inflight_peak_ = std::max<uint64_t>(inflight_peak_, inflight_total_);
        }

        handler_(task);

        {
            std::lock_guard<std::mutex> guard(mutex_);
            dec_and_cleanup_unlocked(inflight_by_meta_, task.meta_offset);
            if (inflight_total_ > 0) {
                inflight_total_--;
            }
            record_queue_depth_sample_unlocked();
            if (get_count_unlocked(pending_by_meta_, task.meta_offset) == 0 &&
                get_count_unlocked(inflight_by_meta_, task.meta_offset) == 0) {
                idle_cv_.notify_all();
            }
            if (pending_total_ == 0 && inflight_total_ == 0) {
                idle_cv_.notify_all();
            }
        }
    }
}
