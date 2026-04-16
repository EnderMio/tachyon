#include "core/config.hpp"
#include <algorithm>
#include <cctype>
#include <cstdlib>
#include <cstring>
#include <iostream>
#include <new>

// 辅助解析函数
static size_t parse_size_env(const char* env_name, size_t default_val) {
    const char* val = getenv(env_name);
    if (val) {
        size_t s = std::strtoull(val, nullptr, 10);
        if (s > 0) return s;
    }
    return default_val;
}

// 辅助解析函数: 解析字符串
static std::string get_env_string(const char* env_name, const char* default_val) {
    const char* val = std::getenv(env_name);
    return val ? std::string(val) : std::string(default_val);
}

static std::string get_required_env_string(const char* env_name) {
    const char* val = std::getenv(env_name);
    if (!val || val[0] == '\0') {
        std::cerr
            << "[Config] FATAL: Missing S3 environment variables! Did you forget to source tachyon.env?"
            << std::endl;
        std::abort();
    }
    return std::string(val);
}

static std::string normalize_persistence_mode(const std::string& raw_mode) {
    if (raw_mode.empty() || raw_mode == "full" || raw_mode == "s3") {
        return "full";
    }
    if (raw_mode == "shm_only") {
        return raw_mode;
    }
    std::cerr << "[Config] FATAL: Unsupported TACHYON_PERSISTENCE_MODE='" << raw_mode
              << "'. Expected 'full', 's3', or 'shm_only'." << std::endl;
    std::abort();
}

static ExperimentalFrontendManagedMode normalize_experimental_frontend_managed_mode(
    const std::string& raw_mode) {
    if (raw_mode.empty() || raw_mode == "on") {
        return ExperimentalFrontendManagedMode::ON;
    }
    if (raw_mode == "off") {
        return ExperimentalFrontendManagedMode::OFF;
    }
    std::cerr << "[Config] FATAL: Unsupported TACHYON_EXPERIMENT_FRONTEND_MANAGED='"
              << raw_mode << "'. Expected 'on' or 'off'." << std::endl;
    std::abort();
}

static ExperimentalWritebackMode normalize_experimental_writeback_mode(
    const std::string& raw_mode) {
    if (raw_mode.empty() || raw_mode == "async") {
        return ExperimentalWritebackMode::ASYNC;
    }
    if (raw_mode == "sync_persist") {
        return ExperimentalWritebackMode::SYNC_PERSIST;
    }
    std::cerr << "[Config] FATAL: Unsupported TACHYON_EXPERIMENT_WRITEBACK_MODE='"
              << raw_mode << "'. Expected 'async' or 'sync_persist'." << std::endl;
    std::abort();
}

static ExperimentalConfirmationMode normalize_experimental_confirmation_mode(
    const std::string& raw_mode) {
    if (raw_mode.empty() || raw_mode == "strict_publish_ack") {
        return ExperimentalConfirmationMode::STRICT_PUBLISH_ACK;
    }
    if (raw_mode == "upload_done_ack") {
        return ExperimentalConfirmationMode::UPLOAD_DONE_ACK;
    }
    std::cerr << "[Config] FATAL: Unsupported TACHYON_EXPERIMENT_CONFIRMATION_MODE='"
              << raw_mode << "'. Expected 'strict_publish_ack' or 'upload_done_ack'."
              << std::endl;
    std::abort();
}

// 辅助解析函数: 解析布尔值
static bool get_env_bool(const char* env_name, bool default_val) {
    const char* val = std::getenv(env_name);
    if (!val) return default_val;
    std::string s(val);
    // 简单的真值判断
    return s == "true" || s == "True" || s == "1" || s == "yes";
}

static void normalize_s3_endpoint(std::string* endpoint, bool* force_http_scheme) {
    if (!endpoint || !force_http_scheme) {
        return;
    }

    const bool has_http_prefix = endpoint->rfind("http://", 0) == 0;
    *force_http_scheme = endpoint->find("http://") != std::string::npos;

    if (has_http_prefix) {
        endpoint->erase(0, std::strlen("http://"));
    }
}

static std::string normalize_s3_endpoint_alias_for_compare(std::string endpoint) {
    while (!endpoint.empty() && std::isspace(static_cast<unsigned char>(endpoint.front()))) {
        endpoint.erase(endpoint.begin());
    }
    while (!endpoint.empty() && std::isspace(static_cast<unsigned char>(endpoint.back()))) {
        endpoint.pop_back();
    }
    std::transform(endpoint.begin(), endpoint.end(), endpoint.begin(), [](unsigned char c) {
        return static_cast<char>(std::tolower(c));
    });
    if (endpoint.rfind("http://", 0) == 0) {
        endpoint.erase(0, std::strlen("http://"));
    } else if (endpoint.rfind("https://", 0) == 0) {
        endpoint.erase(0, std::strlen("https://"));
    }
    const size_t slash_pos = endpoint.find('/');
    if (slash_pos != std::string::npos) {
        endpoint.erase(slash_pos);
    }
    while (!endpoint.empty() && endpoint.back() == '/') {
        endpoint.pop_back();
    }
    return endpoint;
}

static bool is_deprecated_s3_endpoint_alias(const std::string& endpoint) {
    return normalize_s3_endpoint_alias_for_compare(endpoint) == "host.orb.internal:9000";
}

// 构造函数：真正的初始化逻辑
TachyonConfig::TachyonConfig() {
    // 1. 基础配置
    page_size = parse_size_env("TACHYON_PAGE_SIZE", DEFAULT_PAGE_SIZE);
    pool_size = parse_size_env("TACHYON_POOL_SIZE", DEFAULT_POOL_SIZE);
    max_files = static_cast<uint32_t>(
        parse_size_env("TACHYON_MAX_FILES", DEFAULT_MAX_FILES)
    );

    intercept_prefix = get_env_string("TACHYON_PREFIX", "/tachyon/");
    shm_name = get_env_string("TACHYON_SHM_NAME", "tachyon_shm_pool");
    persistence_mode = normalize_persistence_mode(
        get_env_string("TACHYON_PERSISTENCE_MODE", "full")
    );

    // 2. S3 配置
    s3_bucket = get_env_string("S3_BUCKET", "tachyon-data");
    s3_region = get_env_string("S3_REGION", "us-east-1");

    if (persistence_mode == "shm_only") {
        s3_endpoint.clear();
        s3_access_key.clear();
        s3_secret_key.clear();
    } else {
        s3_endpoint = get_required_env_string("S3_ENDPOINT");
        s3_access_key = get_required_env_string("S3_ACCESS_KEY");
        s3_secret_key = get_required_env_string("S3_SECRET_KEY");
        if (is_deprecated_s3_endpoint_alias(s3_endpoint)) {
            std::cerr << "[Config] FATAL: Deprecated S3_ENDPOINT alias '" << s3_endpoint
                      << "' is blocked. Use 'http://127.0.0.1:4566'." << std::endl;
            std::abort();
        }
    }

    s3_force_http_scheme = false;
    if (!s3_endpoint.empty()) {
        normalize_s3_endpoint(&s3_endpoint, &s3_force_http_scheme);
    }
    s3_use_virtual_addressing = get_env_bool("S3_VIRTUAL_HOST", false);

    experiment.frontend_managed = normalize_experimental_frontend_managed_mode(
        get_env_string("TACHYON_EXPERIMENT_FRONTEND_MANAGED", "on")
    );
    experiment.writeback_mode = normalize_experimental_writeback_mode(
        get_env_string("TACHYON_EXPERIMENT_WRITEBACK_MODE", "async")
    );
    experiment.confirmation_mode = normalize_experimental_confirmation_mode(
        get_env_string("TACHYON_EXPERIMENT_CONFIRMATION_MODE", "strict_publish_ack")
    );
    experiment.frontend_stage_root =
        get_env_string("TACHYON_EXPERIMENT_FRONTEND_STAGE_ROOT", "");

    // 打印配置以便调试 (仅在非 Release 模式下或通过环境变量控制)
    if (std::getenv("TACHYON_DEBUG")) {
        std::cout << "[Config] Pool: " << pool_size << ", Page: " << page_size
                  << ", Persistence: " << persistence_mode
                  << ", S3 Endpoint: " << s3_endpoint
                  << ", Experiment frontend_managed="
                  << (experiment.frontend_managed == ExperimentalFrontendManagedMode::OFF ? "off" : "on")
                  << ", writeback_mode="
                  << (experiment.writeback_mode == ExperimentalWritebackMode::SYNC_PERSIST
                          ? "sync_persist"
                          : "async")
                  << ", confirmation_mode="
                  << (experiment.confirmation_mode == ExperimentalConfirmationMode::UPLOAD_DONE_ACK
                          ? "upload_done_ack"
                          : "strict_publish_ack")
                  << std::endl;
    }
}

// Meyers Singleton 实现
const TachyonConfig& TachyonConfig::Get() {
    // C++11 保证这里的初始化是线程安全的，且只会执行一次
    // 只有当第一次有人调用 Get() 时，构造函数才会运行
    // 这意味着 main() 函数里的 setenv 有机会生效了！
    static TachyonConfig instance;
    return instance;
}

// 重置功能 (仅用于测试)
// 这是一个“脏”操作，但对于单测非常必要
void TachyonConfig::Reload() {
    //通过显式调用析构和placement new来重建单例
    //注意：这在多线程环境下不安全，仅限单线程测试 setup 阶段使用
    const TachyonConfig& ref = Get();
    const_cast<TachyonConfig&>(ref).~TachyonConfig();
    new (const_cast<TachyonConfig*>(&ref)) TachyonConfig();
}
