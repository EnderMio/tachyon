#include <iostream>
#include <cassert>
#include <vector>
#include "core/shm_manager.hpp"
#include "core/allocator.hpp"
#include "core/config.hpp"

int main() {
    // 1. 强制配置：极小内存池 (只够存 5 个页)
    // 计算：SuperBlock(256B) + 5 * (PageDesc(64B) + Data(4096B))
    // 单元大小 = 4160B。总需求 ≈ 256 + 20800 = 21056B
    setenv("TACHYON_PAGE_SIZE", "4096", 1);
    setenv("TACHYON_POOL_SIZE", "22000", 1); // 稍微给大一点
    
    TachyonConfig::Get(); // Load config

    shm_unlink("/tachyon_alloc_test");
    SharedMemoryManager shm("/tachyon_alloc_test", TachyonConfig::Get().pool_size);
    
    std::cout << "[Test] Formatting..." << std::endl;
    format_shared_memory(shm.get_base());

    PageAllocator allocator(shm.get_base());
    uint32_t total = allocator.get_total_count();
    std::cout << "[Test] Total Pages: " << total << std::endl;

    // 2. 测试分配 (Alloc)
    std::cout << "[Test] Allocating all pages..." << std::endl;
    std::vector<uint32_t> allocated_offsets;
    
    for (uint32_t i = 0; i < total; ++i) {
        uint32_t offset = allocator.allocate();
        if (offset == TachyonConfig::NULL_OFFSET) {
            std::cerr << "FAIL: Premature OOM at index " << i << std::endl;
            return 1;
        }
        allocated_offsets.push_back(offset);
    }
    
    if (allocator.get_used_count() != total) {
        std::cerr << "FAIL: Used count mismatch." << std::endl;
        return 1;
    }

    // 3. 测试 OOM (应该失败)
    if (allocator.allocate() != TachyonConfig::NULL_OFFSET) {
        std::cerr << "FAIL: Should be OOM but allocated successfully." << std::endl;
        return 1;
    }
    std::cout << "  -> PASS: OOM handled correctly." << std::endl;

    // 4. 测试回收 (Free)
    std::cout << "[Test] Deallocating..." << std::endl;
    // 释放最后一个分配的页
    uint32_t last_offset = allocated_offsets.back();
    allocator.deallocate(last_offset);
    
    if (allocator.get_used_count() != total - 1) {
        std::cerr << "FAIL: Used count did not decrease." << std::endl;
        return 1;
    }

    // 5. 测试复用 (Reuse)
    // 再次分配，应该拿到刚刚释放的那个页 (LIFO)
    uint32_t new_offset = allocator.allocate();
    if (new_offset != last_offset) {
        std::cout << "WARN: Allocator is not strictly LIFO (Expected " << last_offset << ", got " << new_offset << ")" << std::endl;
        // 注意：如果你实现了 LIFO，这里应该是相等的。如果是 FIFO，则不同。
        // 我们现在的实现是 LIFO (Push Head / Pop Head)。
    } else {
        std::cout << "  -> PASS: Memory reuse verified (LIFO)." << std::endl;
    }

    std::cout << "\n>>> ALL ALLOCATION TESTS PASSED <<<" << std::endl;
    return 0;
}