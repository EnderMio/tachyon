#include <cstdio>
#include <dlfcn.h>

// 这是一个宏开关，确保编译器知道我们在构建 Shim
#ifdef TACHYON_BUILD_SHIM
extern "C" {

FILE* fopen(const char* path, const char* mode) {
    printf("[Tachyon] fopen hooked: %s\n", path);
    
    using fopen_t = FILE* (*)(const char*, const char*);
    
    static fopen_t real_fopen = nullptr;
    if (!real_fopen) {
        // RTLD_NEXT 在 dlfcn.h 中定义，用于寻找下一个符号
        real_fopen = (fopen_t)dlsym(RTLD_NEXT, "fopen");
    }
    
    // 透传给系统
    if (real_fopen) {
        return real_fopen(path, mode);
    }
    
    return nullptr;
}

} // extern "C"
#endif