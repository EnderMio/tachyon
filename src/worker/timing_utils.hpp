#pragma once

#include <atomic>
#include <chrono>
#include <cstdint>

inline uint64_t elapsed_wait_ms(const std::chrono::steady_clock::time_point& begin) {
    const auto delta = std::chrono::steady_clock::now() - begin;
    return static_cast<uint64_t>(std::chrono::duration_cast<std::chrono::milliseconds>(delta).count());
}

inline void update_atomic_max(std::atomic<uint64_t>& target, uint64_t candidate) {
    uint64_t observed = target.load(std::memory_order_acquire);
    while (candidate > observed &&
           !target.compare_exchange_weak(
               observed,
               candidate,
               std::memory_order_acq_rel,
               std::memory_order_acquire)) {
    }
}

class ScopedTimingMaxRecorder {
public:
    explicit ScopedTimingMaxRecorder(std::atomic<uint64_t>* target, bool enabled = true)
        : target_(target),
          enabled_(enabled && target != nullptr),
          begin_(std::chrono::steady_clock::now()) {}

    ~ScopedTimingMaxRecorder() {
        if (!enabled_) {
            return;
        }
        update_atomic_max(*target_, elapsed_wait_ms(begin_));
    }

    uint64_t elapsed_ms() const {
        return elapsed_wait_ms(begin_);
    }

private:
    std::atomic<uint64_t>* target_ = nullptr;
    bool enabled_ = false;
    std::chrono::steady_clock::time_point begin_;
};
