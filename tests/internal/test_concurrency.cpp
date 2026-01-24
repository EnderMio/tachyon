#include <iostream>
#include <vector>
#include <thread>
#include <atomic>
#include <cassert>
#include <unistd.h> // for fork, sleep
#include <sys/wait.h>
#include "core/shm_manager.hpp"
#include "core/allocator.hpp"
#include "core/config.hpp"

// 子进程逻辑：作为 Worker 抢占内存
void worker_process(int id) {
    // 重新连接共享内存
    SharedMemoryManager shm("/tachyon_concurrency_test", TachyonConfig::Get().pool_size);
    PageAllocator allocator(shm.get_base());

    int count = 0;
    // 每个进程尝试分配 100 次
    for (int i = 0; i < 100; ++i) {
        if (allocator.allocate() != TachyonConfig::NULL_OFFSET) {
            count++;
        }
        // 关键：微小的忙等待，增加指令重叠的概率，让竞争更激烈
        for (int k = 0; k < 500; ++k) {
            // 告诉编译器不要优化这个循环
            // asm volatile("") 是 GCC/Clang 特有的“内存屏障”，最轻量级
            asm volatile(""); 
        }
    }
    std::cout << "[Worker " << id << "] Allocated " << count << " pages." << std::endl;
    exit(0);
}

int main() {
    // 1. 设置一个足够大的池子 (10MB)
    setenv("TACHYON_PAGE_SIZE", "4096", 1);
    setenv("TACHYON_POOL_SIZE", "10485760", 1); 
    TachyonConfig::Reload();

    shm_unlink("/tachyon_concurrency_test");
    
    // 2. 初始化环境
    SharedMemoryManager shm("/tachyon_concurrency_test", TachyonConfig::Get().pool_size);
    format_shared_memory(shm.get_base());

    // 3. 启动并发
    const int NUM_WORKERS = 8; // 8个进程并发
    std::cout << "[Test] Spawning " << NUM_WORKERS << " workers..." << std::endl;

    for (int i = 0; i < NUM_WORKERS; ++i) {
        if (fork() == 0) {
            worker_process(i); // 子进程一去不复返
        }
    }

    // 4. 等待收尸
    for (int i = 0; i < NUM_WORKERS; ++i) {
        wait(NULL);
    }

    // 5. 验收结果
    PageAllocator allocator(shm.get_base());
    uint32_t used = allocator.get_used_count();
    uint32_t expected = NUM_WORKERS * 100;

    std::cout << "[Test] Total Used Pages: " << used << " (Expected: " << expected << ")" << std::endl;

    if (used == expected) {
        std::cout << ">>> CONCURRENCY TEST PASSED <<<" << std::endl;
        return 0;
    } else {
        std::cerr << ">>> FAIL: Race condition detected! Data corruption." << std::endl;
        return 1;
    }
}