#include "core/config.hpp"
#include <cstdlib>
#include <cstring>
#include <new>
#include <algorithm>
#include <mutex> // 用于 Reload 的安全性

// 辅助解析函数 (保持不变)
static size_t parse_size_env(const char* env_name, size_t default_val) {
    const char* val = getenv(env_name);
    if (val) {
        size_t s = std::strtoull(val, nullptr, 10);
        if (s > 0) return s;
    }
    return default_val;
}

// 构造函数：真正的初始化逻辑
TachyonConfig::TachyonConfig() {
    page_size = parse_size_env("TACHYON_PAGE_SIZE", DEFAULT_PAGE_SIZE);
    pool_size = parse_size_env("TACHYON_POOL_SIZE", DEFAULT_POOL_SIZE);

    const char* prefix = getenv("TACHYON_PREFIX");
    intercept_prefix = prefix ? prefix : "/tachyon/";

    // 解析 TACHYON_MAX_FILES，如果没设置则使用默认 1024
    size_t files = parse_size_env("TACHYON_MAX_FILES", DEFAULT_MAX_FILES);
    max_files = static_cast<uint32_t>(files);
}

// Meyers Singleton 实现
const TachyonConfig& TachyonConfig::Get() {
    // C++11 保证这里的初始化是线程安全的，且只会执行一次
    // 只有当第一次有人调用 Get() 时，构造函数才会运行
    // 这意味着 main() 函数里的 setenv 有机会生效了！
    static TachyonConfig instance;
    return instance;
}

// 【新增】重置功能 (仅用于测试)
// 这是一个“脏”操作，但对于单测非常必要
void TachyonConfig::Reload() {
    //通过显式调用析构和placement new来重建单例
    //注意：这在多线程环境下不安全，仅限单线程测试 setup 阶段使用
    const TachyonConfig& ref = Get();
    const_cast<TachyonConfig&>(ref).~TachyonConfig();
    new (const_cast<TachyonConfig*>(&ref)) TachyonConfig();
}