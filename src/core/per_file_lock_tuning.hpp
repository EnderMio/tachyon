#pragma once

#include <cstdint>

struct PerFileLockTiming {
    uint64_t timeout_ns;
    uint64_t lease_ns;
};

namespace PerFileLockTuning {

constexpr uint64_t kNsPerMs = 1000ULL * 1000ULL;

// Backend paths were aligned in H4 to reduce ETIMEDOUT amplification risk.
constexpr PerFileLockTiming kWorker = {
    500ULL * kNsPerMs,
    500ULL * kNsPerMs,
};

constexpr PerFileLockTiming kRecover = {
    500ULL * kNsPerMs,
    500ULL * kNsPerMs,
};

// Shim keeps a shorter lock timeout to preserve frontend fail-fast behavior.
constexpr PerFileLockTiming kShim = {
    250ULL * kNsPerMs,
    500ULL * kNsPerMs,
};

static_assert(kWorker.lease_ns >= kWorker.timeout_ns,
              "Worker per-file lock lease must be >= timeout.");
static_assert(kRecover.lease_ns >= kRecover.timeout_ns,
              "Recover per-file lock lease must be >= timeout.");
static_assert(kShim.lease_ns >= kShim.timeout_ns,
              "Shim per-file lock lease must be >= timeout.");

} // namespace PerFileLockTuning
