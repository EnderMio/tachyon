#include <iostream>
#include <string>

#include "worker/remote_base_fetch_guard.hpp"

bool treats_no_such_key_as_retryable_remote_base_miss() {
    return tachyon::worker::remote_base_fetch_missing_object_should_retry(
        404,
        "NoSuchKey",
        "The specified key does not exist.");
}

bool treats_generic_500_as_not_missing_object() {
    return !tachyon::worker::remote_base_fetch_missing_object_should_retry(
        500,
        "InternalError",
        "internal server error");
}

bool treats_unrelated_404_text_as_retryable_remote_base_miss() {
    return tachyon::worker::remote_base_fetch_missing_object_should_retry(
        404,
        "",
        "Not Found");
}

bool treats_transient_503_as_retryable_remote_base_probe_failure() {
    return tachyon::worker::remote_base_fetch_should_retry(
        503,
        "SlowDown",
        "Service Unavailable");
}

bool treats_access_denied_as_non_retryable_remote_base_probe_failure() {
    return !tachyon::worker::remote_base_fetch_should_retry(
        403,
        "AccessDenied",
        "Access Denied");
}

bool treats_head_404_probe_miss_as_reprobe_required() {
    return tachyon::worker::remote_base_probe_miss_requires_reprobe(
        404,
        "NotFound",
        "Not Found");
}

bool forbids_short_circuit_when_reprobe_is_required() {
    return !tachyon::worker::remote_base_probe_cache_can_short_circuit(
        false,
        true,
        true);
}

bool allows_short_circuit_when_remote_base_is_known_ready() {
    return tachyon::worker::remote_base_probe_cache_can_short_circuit(
        true,
        false,
        true);
}

bool allows_short_circuit_for_stable_negative_probe() {
    return tachyon::worker::remote_base_probe_cache_can_short_circuit(
        false,
        true,
        false);
}

int main() {
    if (!treats_no_such_key_as_retryable_remote_base_miss()) {
        std::cerr << "[FAIL] NoSuchKey must be treated as retryable remote base miss." << std::endl;
        return 1;
    }
    if (!treats_generic_500_as_not_missing_object()) {
        std::cerr << "[FAIL] Generic 500 must not be classified as missing remote base object." << std::endl;
        return 1;
    }
    if (!treats_unrelated_404_text_as_retryable_remote_base_miss()) {
        std::cerr << "[FAIL] HTTP 404 should be treated as retryable remote base miss." << std::endl;
        return 1;
    }
    if (!treats_transient_503_as_retryable_remote_base_probe_failure()) {
        std::cerr << "[FAIL] Transient 503 must be retryable for remote base reprobe." << std::endl;
        return 1;
    }
    if (!treats_access_denied_as_non_retryable_remote_base_probe_failure()) {
        std::cerr << "[FAIL] AccessDenied must not be retryable for remote base reprobe." << std::endl;
        return 1;
    }
    if (!treats_head_404_probe_miss_as_reprobe_required()) {
        std::cerr << "[FAIL] HeadObject 404 probe miss must arm remote base reprobe." << std::endl;
        return 1;
    }
    if (!forbids_short_circuit_when_reprobe_is_required()) {
        std::cerr << "[FAIL] Reprobe-required state must bypass cached probe short-circuit." << std::endl;
        return 1;
    }
    if (!allows_short_circuit_when_remote_base_is_known_ready()) {
        std::cerr << "[FAIL] Known-ready remote base should allow probe short-circuit." << std::endl;
        return 1;
    }
    if (!allows_short_circuit_for_stable_negative_probe()) {
        std::cerr << "[FAIL] Stable negative probe should allow cached short-circuit." << std::endl;
        return 1;
    }
    return 0;
}
