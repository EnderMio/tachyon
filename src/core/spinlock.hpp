#pragma once
#include <atomic>
#include <thread>
#include <immintrin.h>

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
                _mm_pause(); // 告诉 CPU 这是一个自旋循环，降低功耗并优化流水线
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
};