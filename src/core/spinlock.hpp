#pragma once
#include <atomic>
#include <thread>

// 基于 atomic_flag 的自旋锁
// 优点：它是 C++ 标准唯一保证 "lock-free" 的原子类型，非常适合共享内存
// 布局：通常只占 1 个字节
struct SpinLock {
    // 初始化为 false (0)
    std::atomic_flag flag = ATOMIC_FLAG_INIT;

    void lock() {
        // test_and_set: 将 flag 设为 true，并返回旧值
        // 如果旧值是 true (有人占着锁)，就一直循环
        // memory_order_acquire: 保证获得锁之后的读写不会被重排到获得锁之前
        while (flag.test_and_set(std::memory_order_acquire)) {
            // 优化：在自旋时让出 CPU 时间片
            // 防止在单核或高负载机器上死锁或空转导致 CPU 100%
            std::this_thread::yield();
        }
    }

    void unlock() {
        // 清除标记
        // memory_order_release: 保证释放锁之前的读写不会被重排到释放锁之后
        flag.clear(std::memory_order_release);
    }
};