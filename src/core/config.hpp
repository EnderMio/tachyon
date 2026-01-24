#pragma once
#include <cstddef>
#include <cstdint>

struct TachyonConfig {
    // 默认值
    static constexpr size_t DEFAULT_PAGE_SIZE = 4 * 1024 * 1024; // 4MB
    static constexpr size_t DEFAULT_POOL_SIZE = 1024 * 1024 * 1024; // 1GB
    
    // 运行时配置项
    size_t page_size;
    size_t pool_size;
    const char* intercept_prefix;
    
    // 哨兵值通常不需要配置，保持常量即可，除非你有特殊用途
    static constexpr uint32_t NULL_OFFSET = 0xFFFFFFFF;

    static TachyonConfig& Get();
};