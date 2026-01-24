#include "core/config.hpp"
#include <cstdlib>
#include <cstring>
#include <algorithm>
#include <iostream>

// 单例访问点
TachyonConfig& TachyonConfig::Get() {
    static TachyonConfig config;
    return config;
}

// 解析环境变量的辅助函数
static size_t parse_size_env(const char* env_name, size_t default_val) {
    const char* val = getenv(env_name);
    if (val) {
        // 简单处理，生产环境可以支持 "1G", "500M" 等后缀解析
        size_t s = std::strtoull(val, nullptr, 10);
        if (s > 0) return s;
    }
    return default_val;
}

// 【关键】构造函数：在 main() 之前执行
__attribute__((constructor))
static void initialize_tachyon_config() {
    auto& config = TachyonConfig::Get();

    // 1. 读取 PAGE_SIZE
    config.page_size = parse_size_env("TACHYON_PAGE_SIZE", TachyonConfig::DEFAULT_PAGE_SIZE);
    
    // 2. 读取 POOL_SIZE
    config.pool_size = parse_size_env("TACHYON_POOL_SIZE", TachyonConfig::DEFAULT_POOL_SIZE);

    // 3. 读取拦截前缀
    const char* prefix = getenv("TACHYON_PREFIX");
    config.intercept_prefix = prefix ? prefix : "/tachyon/";

    // 调试日志 (可选，确认配置生效)
    // std::cerr << "[Tachyon] Config Loaded: Page=" << config.page_size 
    //           << ", Pool=" << config.pool_size 
    //           << ", Prefix=" << config.intercept_prefix << std::endl;
}