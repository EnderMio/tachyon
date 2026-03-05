#pragma once

#include <algorithm>
#include <chrono>
#include <climits>
#include <cstdint>
#include <thread>

#ifdef __linux__
#include <linux/futex.h>
#include <sys/syscall.h>
#include <unistd.h>
#endif

#include "core/layout.hpp"

struct BackpressureSnapshot {
    uint32_t high_watermark_pages;
    uint32_t low_watermark_pages;
    BackpressureGateState gate_state;
};

inline BackpressureSnapshot read_backpressure_snapshot(const SuperBlock* sb) {
    if (!sb) {
        return {
            0,
            0,
            BackpressureGateState::DISABLED,
        };
    }

    return {
        sb->backpressure_high_watermark_pages.load(std::memory_order_acquire),
        sb->backpressure_low_watermark_pages.load(std::memory_order_acquire),
        sb->backpressure_gate_state.load(std::memory_order_acquire),
    };
}

inline const char* backpressure_gate_state_to_cstr(BackpressureGateState state) {
    switch (state) {
        case BackpressureGateState::DISABLED:
            return "DISABLED";
        case BackpressureGateState::OPEN:
            return "OPEN";
        case BackpressureGateState::THROTTLED:
            return "THROTTLED";
        default:
            return "INVALID";
    }
}

inline uint32_t read_backpressure_wakeup_seq(const SuperBlock* sb) {
    if (!sb) {
        return 0;
    }
    return sb->backpressure_wakeup_seq.load(std::memory_order_acquire);
}

inline uint32_t notify_backpressure_waiters(SuperBlock* sb) {
    if (!sb) {
        return 0;
    }

    const uint32_t next_seq =
        sb->backpressure_wakeup_seq.fetch_add(1, std::memory_order_acq_rel) + 1;
#ifdef __linux__
    auto* futex_addr = reinterpret_cast<uint32_t*>(&sb->backpressure_wakeup_seq);
    (void)::syscall(SYS_futex, futex_addr, FUTEX_WAKE, INT_MAX, nullptr, nullptr, 0);
#endif
    sb->backpressure_wakeup_seq.notify_all();
    return next_seq;
}

inline bool wait_for_backpressure_wakeup(SuperBlock* sb,
                                         uint32_t observed_seq,
                                         std::chrono::milliseconds wait_timeout) {
    if (!sb || wait_timeout <= std::chrono::milliseconds(0)) {
        return false;
    }

    if (sb->backpressure_wakeup_seq.load(std::memory_order_acquire) != observed_seq) {
        return true;
    }

#ifdef __linux__
    const auto timeout_ns = std::chrono::duration_cast<std::chrono::nanoseconds>(wait_timeout);
    timespec ts{};
    ts.tv_sec = static_cast<time_t>(timeout_ns.count() / 1000000000LL);
    ts.tv_nsec = static_cast<long>(timeout_ns.count() % 1000000000LL);

    auto* futex_addr = reinterpret_cast<uint32_t*>(&sb->backpressure_wakeup_seq);
    (void)::syscall(SYS_futex, futex_addr, FUTEX_WAIT, observed_seq, &ts, nullptr, 0);
#else
    std::this_thread::sleep_for(std::min(wait_timeout, std::chrono::milliseconds(1)));
#endif

    return sb->backpressure_wakeup_seq.load(std::memory_order_acquire) != observed_seq;
}
