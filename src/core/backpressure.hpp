#pragma once

#include <cstdint>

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
