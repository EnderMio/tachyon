#pragma once

#include <cerrno>
#include <cstdio>
#include <cstdlib>
#include <cstdint>
#include <limits>

struct PerFileLockTiming {
    uint64_t timeout_ns;
    uint64_t lease_ns;
};

namespace PerFileLockTuning {

constexpr uint64_t kNsPerMs = 1000ULL * 1000ULL;
constexpr uint64_t kMaxMs = std::numeric_limits<uint64_t>::max() / kNsPerMs;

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

enum class TimingSource : uint8_t {
    kDefault = 0,
    kEnv = 1,
};

struct ResolvedPerFileLockTiming {
    uint64_t timeout_ns;
    uint64_t lease_ns;
    TimingSource source;
};

inline const char* timing_source_to_cstr(TimingSource source) {
    return source == TimingSource::kEnv ? "env" : "default";
}

inline uint64_t ns_to_ms(uint64_t ns) {
    return ns / kNsPerMs;
}

inline bool parse_ms_env_value(const char* env_name, uint64_t* out_ms) {
    if (!env_name || !out_ms) {
        return false;
    }

    const char* raw = std::getenv(env_name);
    if (!raw) {
        return false;
    }

    if (raw[0] == '\0' || raw[0] == '-') {
        std::fprintf(stderr,
                     "[PerFileLockTuning] event=invalid_env key=%s raw=%s reason=empty_or_negative\n",
                     env_name,
                     raw[0] == '\0' ? "<EMPTY>" : raw);
        return false;
    }

    errno = 0;
    char* end = nullptr;
    const unsigned long long parsed = std::strtoull(raw, &end, 10);
    if (errno != 0 || !end || *end != '\0' || parsed == 0ULL ||
        parsed > static_cast<unsigned long long>(kMaxMs)) {
        std::fprintf(stderr,
                     "[PerFileLockTuning] event=invalid_env key=%s raw=%s reason=parse_or_range\n",
                     env_name,
                     raw);
        return false;
    }

    *out_ms = static_cast<uint64_t>(parsed);
    return true;
}

inline ResolvedPerFileLockTiming resolve_from_env(const char* component,
                                                  const char* timeout_env,
                                                  const char* lease_env,
                                                  const PerFileLockTiming& defaults) {
    const uint64_t default_timeout_ms = ns_to_ms(defaults.timeout_ns);
    const uint64_t default_lease_ms = ns_to_ms(defaults.lease_ns);

    const bool timeout_env_present = (timeout_env && std::getenv(timeout_env));
    const bool lease_env_present = (lease_env && std::getenv(lease_env));

    uint64_t timeout_ms = default_timeout_ms;
    uint64_t lease_ms = default_lease_ms;

    bool timeout_from_env = false;
    bool lease_from_env = false;

    bool invalid_env = false;
    if (timeout_env_present) {
        if (parse_ms_env_value(timeout_env, &timeout_ms)) {
            timeout_from_env = true;
        } else {
            invalid_env = true;
        }
    }
    if (lease_env_present) {
        if (parse_ms_env_value(lease_env, &lease_ms)) {
            lease_from_env = true;
        } else {
            invalid_env = true;
        }
    }

    if (!invalid_env && (timeout_ms == 0 || lease_ms < timeout_ms)) {
        std::fprintf(stderr,
                     "[PerFileLockTuning] event=invalid_pair component=%s timeout_ms=%llu lease_ms=%llu "
                     "fallback_timeout_ms=%llu fallback_lease_ms=%llu\n",
                     component ? component : "unknown",
                     static_cast<unsigned long long>(timeout_ms),
                     static_cast<unsigned long long>(lease_ms),
                     static_cast<unsigned long long>(default_timeout_ms),
                     static_cast<unsigned long long>(default_lease_ms));
        invalid_env = true;
    }

    if (invalid_env) {
        return {defaults.timeout_ns, defaults.lease_ns, TimingSource::kDefault};
    }

    const bool any_env_applied = timeout_from_env || lease_from_env;
    return {
        timeout_ms * kNsPerMs,
        lease_ms * kNsPerMs,
        any_env_applied ? TimingSource::kEnv : TimingSource::kDefault,
    };
}

inline const ResolvedPerFileLockTiming& WorkerRuntime() {
    static const ResolvedPerFileLockTiming timing =
        resolve_from_env("worker",
                         "TACHYON_LOCK_TIMEOUT_MS_WORKER",
                         "TACHYON_LOCK_LEASE_MS_WORKER",
                         kWorker);
    return timing;
}

inline const ResolvedPerFileLockTiming& RecoverRuntime() {
    static const ResolvedPerFileLockTiming timing =
        resolve_from_env("recover",
                         "TACHYON_LOCK_TIMEOUT_MS_RECOVER",
                         "TACHYON_LOCK_LEASE_MS_RECOVER",
                         kRecover);
    return timing;
}

inline const ResolvedPerFileLockTiming& ShimRuntime() {
    static const ResolvedPerFileLockTiming timing =
        resolve_from_env("shim",
                         "TACHYON_LOCK_TIMEOUT_MS_SHIM",
                         "TACHYON_LOCK_LEASE_MS_SHIM",
                         kShim);
    return timing;
}

} // namespace PerFileLockTuning
