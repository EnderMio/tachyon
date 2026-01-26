#include <iostream>
#include <cassert>
#include <vector>
#include <string>
#include "core/shm_manager.hpp"
#include "core/layout.hpp"
#include "core/allocator.hpp"
#include "core/config.hpp"

int main() {
    // --- 1. 环境配置 ---
    // 设置极小内存池以触发边界条件
    setenv("TACHYON_MAX_FILES", "10", 1);       // 减少文件元数据占用的空间
    setenv("TACHYON_PAGE_SIZE", "4096", 1);     // 4KB 每页
    setenv("TACHYON_POOL_SIZE", "32768", 1);    // 32KB 总池
    
    // 强制重载配置并读取
    TachyonConfig::Reload();
    auto& config = TachyonConfig::Get();

    std::cout << "[Test] Pool Size: " << config.pool_size << std::endl;
    std::cout << "[Test] Page Size: " << config.page_size << std::endl;

    try {
        // --- 2. 初始化共享内存与格式化 ---
        shm_unlink("/tachyon_alloc_test");
        SharedMemoryManager shm("/tachyon_alloc_test", config.pool_size);
        
        std::cout << "[Test] Formatting shared memory..." << std::endl;
        format_shared_memory(shm.get_base());

        PageAllocator allocator(shm.get_base());
        uint32_t total = allocator.get_total_count();
        std::cout << "[Test] Total Available Pages: " << total << std::endl;
        
        if (total < 1) {
            std::cerr << "FAIL: Pool size is too small to contain even one page." << std::endl;
            return 1;
        }

        // --- 3. 满载分配测试 (Alloc) ---
        std::cout << "[Test] Allocating all " << total << " pages..." << std::endl;
        std::vector<uint32_t> allocated_offsets;
        
        for (uint32_t i = 0; i < total; ++i) {
            uint32_t offset = allocator.allocate();
            if (offset == TachyonConfig::NULL_OFFSET) {
                std::cerr << "FAIL: Unexpected OOM at index " << i << std::endl;
                return 1;
            }
            allocated_offsets.push_back(offset);
        }
        
        assert(allocator.get_used_count() == total);
        std::cout << "  -> PASS: Successfully allocated all pages." << std::endl;

        // --- 4. 边界测试：内存溢出 (OOM) ---
        if (allocator.allocate() != TachyonConfig::NULL_OFFSET) {
            std::cerr << "FAIL: Should have returned NULL_OFFSET (OOM)." << std::endl;
            return 1;
        }
        std::cout << "  -> PASS: OOM handled correctly." << std::endl;

        // --- 5. 释放测试 (Free) ---
        std::cout << "[Test] Deallocating last allocated page..." << std::endl;
        uint32_t last_offset = allocated_offsets.back();
        allocator.deallocate(last_offset);
        
        if (allocator.get_used_count() != total - 1) {
            std::cerr << "FAIL: Used count did not decrease after deallocation." << std::endl;
            return 1;
        }
        std::cout << "  -> PASS: Deallocation updated used_count." << std::endl;

        // --- 6. 复用测试 (Reuse & LIFO) ---
        std::cout << "[Test] Verifying LIFO reuse..." << std::endl;
        uint32_t new_offset = allocator.allocate();
        
        if (new_offset != last_offset) {
            // 如果你的链表是插入头部、从头部弹出，那么它应该是 LIFO
            std::cerr << "FAIL: Expected to reuse offset " << last_offset 
                      << ", but got " << new_offset << std::endl;
            return 1;
        }
        std::cout << "  -> PASS: Memory reuse verified (LIFO behavior)." << std::endl;

    } catch (const std::exception& e) {
        std::cerr << "FATAL: Exception caught: " << e.what() << std::endl;
        return 1;
    }

    std::cout << "\n>>> ALL ALLOCATION TESTS PASSED <<<" << std::endl;
    return 0;
}