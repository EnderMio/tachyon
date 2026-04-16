#pragma once
#include <cstddef>
#include <cstdint>
#include <string>

enum class ExperimentalFrontendManagedMode : uint8_t {
    ON = 0,
    OFF = 1,
};

enum class ExperimentalWritebackMode : uint8_t {
    ASYNC = 0,
    SYNC_PERSIST = 1,
};

enum class ExperimentalConfirmationMode : uint8_t {
    STRICT_PUBLISH_ACK = 0,
    UPLOAD_DONE_ACK = 1,
};

struct TachyonExperimentalConfig {
    ExperimentalFrontendManagedMode frontend_managed = ExperimentalFrontendManagedMode::ON;
    ExperimentalWritebackMode writeback_mode = ExperimentalWritebackMode::ASYNC;
    ExperimentalConfirmationMode confirmation_mode =
        ExperimentalConfirmationMode::STRICT_PUBLISH_ACK;
    std::string frontend_stage_root;
};

struct TachyonConfig {
    // 默认常量
    static constexpr size_t DEFAULT_PAGE_SIZE = 4 * 1024 * 1024;
    static constexpr size_t DEFAULT_POOL_SIZE = 1024 * 1024 * 1024;
    static constexpr uint32_t DEFAULT_MAX_FILES = 1024;
    static constexpr uint32_t NULL_OFFSET = 0xFFFFFFFF;
    
    // 成员变量
    size_t page_size;
    size_t pool_size;
    uint32_t max_files;
    std::string intercept_prefix;
    std::string shm_name;
    std::string persistence_mode;

    // S3 配置成员变量
    std::string s3_endpoint;
    std::string s3_bucket;
    std::string s3_region;
    std::string s3_access_key;
    std::string s3_secret_key;
    bool s3_force_http_scheme;
    bool s3_use_virtual_addressing;
    TachyonExperimentalConfig experiment;
    
    // 获取单例的静态方法
    static const TachyonConfig& Get();

    // 【新增】提供一个重置方法，专用于单元测试
    // 允许测试用例在同一个进程内反复修改环境并重载配置
    static void Reload();

private:
    // 私有构造函数：解析环境变量的逻辑放在这里
    TachyonConfig();
};

inline bool experimental_frontend_managed_off(const TachyonConfig& config) {
    return config.experiment.frontend_managed == ExperimentalFrontendManagedMode::OFF;
}

inline bool experimental_sync_persist_enabled(const TachyonConfig& config) {
    return config.experiment.writeback_mode == ExperimentalWritebackMode::SYNC_PERSIST;
}

inline bool experimental_upload_done_ack_enabled(const TachyonConfig& config) {
    return config.experiment.confirmation_mode == ExperimentalConfirmationMode::UPLOAD_DONE_ACK;
}
