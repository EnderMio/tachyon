#include <cstdio>
#include <cstdlib>
#include <vector>
#include <string>
#include <cstring>
#include <dlfcn.h>
#include <cstdint>
#include <algorithm>

#include "core/config.hpp"

// 宏开关
#ifdef TACHYON_BUILD_SHIM
extern "C" {

struct RamBlock {
    std::string filename;
    // [Day 3] 内部用 std::vector<uint8_t> 暂存数据
    std::vector<uint8_t> data; 
    size_t cursor; // 当前读写位置

    RamBlock(const char* name) : filename(name), cursor(0) {
        data.reserve(1024 * 1024); // 预分配 1MB 避免频繁扩容
    }
};

ssize_t shim_fwrite(void* cookie, const char* buf, size_t size) {
    auto* block = static_cast<RamBlock*>(cookie);
    
    // 扩容逻辑：如果写入超过当前容量
    if (block->cursor + size > block->data.size()) {
        block->data.resize(block->cursor + size);
    }
    
    // 注意：将 const char* 转为 uint8_t*
    std::memcpy(block->data.data() + block->cursor, buf, size);
    
    block->cursor += size;
    
    // 调试日志
    printf("[Tachyon] shim_fwrite: Wrote %zu bytes. Cursor now at %zu.\n", size, block->cursor);
    return size;
}

ssize_t shim_fread(void* cookie, char* buf, size_t size) {
    auto* block = static_cast<RamBlock*>(cookie);
    
    if (block->cursor >= block->data.size()) {
        return 0; // EOF
    }
    
    size_t available = block->data.size() - block->cursor;
    size_t to_read = (size < available) ? size : available;

    std::memcpy(buf, block->data.data() + block->cursor, to_read);
    
    // 更新偏移量
    block->cursor += to_read;
    
    printf("[Tachyon] shim_fread: Read %zu bytes. Cursor now at %zu.\n", to_read, block->cursor);
    return to_read;
}

int shim_fseek(void* cookie, off64_t *offset, int whence) {
    auto* block = static_cast<RamBlock*>(cookie);
    off64_t target_pos = 0;

    switch (whence) {
        case SEEK_SET:
            target_pos = *offset;
            break;
        case SEEK_CUR:
            target_pos = (off64_t)block->cursor + *offset;
            break;
        case SEEK_END:
            target_pos = (off64_t)block->data.size() + *offset;
            break;
        default:
            return -1;
    }

    if (target_pos < 0) return -1;

    // 更新 RamBlock 的游标
    block->cursor = (size_t)target_pos;
    
    // 将新位置返回给系统
    *offset = target_pos;
    
    return 0;
}

int shim_fclose(void* cookie) {
    auto* block = static_cast<RamBlock*>(cookie);
    printf("[Tachyon] shim_fclose: Freeing RamBlock for %s (Final Size: %zu)\n", 
           block->filename.c_str(), block->data.size());
    delete block;
    return 0;
}

// 定义 cookie 回调表
static cookie_io_functions_t shim_funcs = {
    .read  = shim_fread,
    .write = shim_fwrite,
    .seek  = shim_fseek,
    .close = shim_fclose
};

// ==========================================
// 拦截入口 (Refactored)
// ==========================================
FILE* fopen(const char* path, const char* mode) {
    // 1. 获取系统原函数 (Lazy Initialization 线程安全且高效)
    using fopen_t = FILE* (*)(const char*, const char*);
    static fopen_t real_fopen = (fopen_t)dlsym(RTLD_NEXT, "fopen");

    // 2. 获取全局配置
    // TachyonConfig::Get() 内部是单例，只会解析一次环境变量
    const char* prefix = TachyonConfig::Get().intercept_prefix;
    size_t prefix_len = strlen(prefix);

    // 3. 路径前缀匹配
    if (path && strncmp(path, prefix, prefix_len) == 0) {
        // [调试日志] 建议保留，用于 strace 之外的快速排错
        // printf("[Tachyon] 🚀 Hooked: %s\n", path);
        
        RamBlock* block = new RamBlock(path);
        return fopencookie(block, mode, shim_funcs);
    }

    // 4. 透传
    return real_fopen(path, mode);
}

} // extern "C"
#endif