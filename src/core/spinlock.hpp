#pragma once
#include <atomic>
#include <thread>

// 1. 根据架构引入头文件
#if defined(__x86_64__) || defined(_M_X64)
    #include <immintrin.h> // Intel SSE2: _mm_pause
#elif defined(__aarch64__) || defined(_M_ARM64)
    // ARM64 不需要特殊头文件来使用 asm yield
#endif

// 基于 atomic_flag 的自旋锁
// 优点：它是 C++ 标准唯一保证 "lock-free" 的原子类型，非常适合共享内存
// 布局：通常只占 1 个字节
struct SpinLock {
    // 初始化为 false (0)
    std::atomic_flag flag = ATOMIC_FLAG_INIT;

    void lock() {
        while (flag.test_and_set(std::memory_order_acquire)) {
            // 1. 乐观自旋 (Spin Loop)
            for (int i = 0; i < 128; ++i) {
                if (!flag.test(std::memory_order_relaxed)) break;
            
                // 2. 架构特定的 CPU Pause 指令
                #if defined(__x86_64__) || defined(_M_X64)
                    _mm_pause(); // Intel: 提示 CPU 这是一个自旋循环，节省功耗
                #elif defined(__aarch64__) || defined(_M_ARM64)
                    // ARM64: ISB (Instruction Synchronization Barrier) 或 YIELD
                    // Linux 内核通常使用 yield 指令提示 CPU 让出流水线
                    asm volatile("yield" ::: "memory");
                #else
                    // 其他架构 (如 RISC-V) 或兜底：什么都不做，纯空转
                #endif
            }
            
            // 2. 如果还拿不到，再让出 CPU
            if (flag.test(std::memory_order_relaxed)) {
                std::this_thread::yield();
            }
        }
    }

    void unlock() {
        // 清除标记
        // memory_order_release: 保证释放锁之前的读写不会被重排到释放锁之后
        flag.clear(std::memory_order_release);
    }

    // 强制解锁 (仅用于 Crash Recovery)
    // 警告：仅限单线程初始化/恢复阶段使用，绝对禁止并发调用
    void force_unlock() {
        flag.clear(std::memory_order_release);
    }
};