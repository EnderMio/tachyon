#pragma once

#include <algorithm>
#include <cctype>
#include <string>

namespace tachyon::worker {

inline std::string remote_base_fetch_guard_lowercase_copy(std::string value) {
    std::transform(
        value.begin(),
        value.end(),
        value.begin(),
        [](unsigned char ch) { return static_cast<char>(std::tolower(ch)); });
    return value;
}

inline bool remote_base_fetch_missing_object_should_retry(int http_code,
                                                          const std::string& exception_name,
                                                          const std::string& error_message) {
    if (http_code == 404) {
        return true;
    }

    const std::string combined = remote_base_fetch_guard_lowercase_copy(
        exception_name + " " + error_message);
    return combined.find("nosuchkey") != std::string::npos ||
           combined.find("no such key") != std::string::npos ||
           combined.find("specified key does not exist") != std::string::npos ||
           combined.find("not found") != std::string::npos;
}

inline bool remote_base_fetch_transient_error_should_retry(int http_code,
                                                           const std::string& exception_name,
                                                           const std::string& error_message) {
    if (http_code == 408 || http_code == 429 ||
        http_code == 500 || http_code == 502 ||
        http_code == 503 || http_code == 504) {
        return true;
    }

    const std::string combined = remote_base_fetch_guard_lowercase_copy(
        exception_name + " " + error_message);
    return combined.find("timeout") != std::string::npos ||
           combined.find("throttl") != std::string::npos ||
           combined.find("slowdown") != std::string::npos ||
           combined.find("internal error") != std::string::npos ||
           combined.find("temporar") != std::string::npos ||
           combined.find("service unavailable") != std::string::npos;
}

inline bool remote_base_fetch_should_retry(int http_code,
                                           const std::string& exception_name,
                                           const std::string& error_message) {
    return remote_base_fetch_missing_object_should_retry(http_code, exception_name, error_message) ||
           remote_base_fetch_transient_error_should_retry(http_code, exception_name, error_message);
}

inline bool remote_base_probe_miss_requires_reprobe(int http_code,
                                                    const std::string& exception_name,
                                                    const std::string& error_message) {
    return remote_base_fetch_missing_object_should_retry(http_code, exception_name, error_message);
}

inline bool remote_base_probe_cache_can_short_circuit(bool base_object_ready,
                                                      bool probe_attempted,
                                                      bool reprobe_required) {
    if (base_object_ready) {
        return true;
    }
    return probe_attempted && !reprobe_required;
}

}  // namespace tachyon::worker
