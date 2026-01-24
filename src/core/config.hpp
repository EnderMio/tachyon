#pragma once
#include <cstddef>
#include <cstdint>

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
    const char* intercept_prefix;
    
    // 获取单例的静态方法
    static const TachyonConfig& Get();

    // 【新增】提供一个重置方法，专用于单元测试
    // 允许测试用例在同一个进程内反复修改环境并重载配置
    static void Reload();

private:
    // 私有构造函数：解析环境变量的逻辑放在这里
    TachyonConfig();
};