#include <iostream>
#include <cassert>
#include "core/shm_manager.hpp"
#include "core/layout.hpp"
#include "core/allocator.hpp"
#include "core/config.hpp"

int main() {
    // 1. 强制设置配置 (模拟 1MB 小内存池，方便调试)
    setenv("TACHYON_PAGE_SIZE", "4096", 1);       // 4KB Page
    setenv("TACHYON_POOL_SIZE", "1048576", 1);    // 1MB Pool
    
    // 重新加载配置
    auto& config = TachyonConfig::Get();
    std::cout << "[Test] Pool Size: " << config.pool_size << std::endl;
    std::cout << "[Test] Page Size: " << config.page_size << std::endl;

    try {
        // 2. 创建/重置共享内存
        // 注意：先 unlink 确保我们是一个干净的环境
        shm_unlink("/tachyon_layout_test");
        SharedMemoryManager shm("/tachyon_layout_test", config.pool_size);

        // 3. 执行格式化 (这是我们要测的核心逻辑)
        std::cout << "[Test] Formatting shared memory..." << std::endl;
        format_shared_memory(shm.get_base());

        // 4. 验证 SuperBlock
        auto* sb = static_cast<SuperBlock*>(shm.get_base());
        
        std::cout << "[Check] Magic Number: " << std::hex << sb->magic << std::dec << std::endl;
        assert(sb->magic == TACHYON_MAGIC);
        std::cout << "  -> PASS: Magic Number is correct." << std::endl;

        std::cout << "[Check] Total Pages: " << sb->total_pages << std::endl;
        // 计算预期值: (1MB - sizeof(SB)) / (sizeof(Page) + 4096)
        // sizeof(Page) = 64 bytes (根据之前定义的 padding)
        // Unit Size = 4160 bytes
        // Expected ≈ 251 pages
        size_t unit_size = sizeof(Page) + config.page_size;
        size_t expected_pages = (config.pool_size - sizeof(SuperBlock)) / unit_size;
        
        if (sb->total_pages == expected_pages) {
            std::cout << "  -> PASS: Total pages match calculation." << std::endl;
        } else {
            std::cerr << "  -> FAIL: Expected " << expected_pages << ", got " << sb->total_pages << std::endl;
            return 1;
        }

        // 5. 验证 Free List (链表是否连通)
        std::cout << "[Check] Walking Free List..." << std::endl;
        uint32_t current_offset = sb->free_list_head;
        size_t count = 0;
        
        while (current_offset != TachyonConfig::NULL_OFFSET) {
            // 将偏移量转为指针 (模拟 shm_manager 的功能)
            char* ptr = (char*)shm.get_base() + current_offset;
            Page* page = (Page*)ptr;
            
            // 简单检查
            if (page->is_dirty) {
                std::cerr << "  -> FAIL: Found dirty page in free list at index " << count << std::endl;
                return 1;
            }

            // 检查 Data Offset 是否真的指向了数据区
            // 简单的边界检查：Data Offset 必须在 Page 数组之后
            if (page->data_offset < current_offset) {
                 std::cerr << "  -> FAIL: Data offset overlaps with metadata!" << std::endl;
                 return 1;
            }

            current_offset = page->next_offset;
            count++;
            
            // 防止死循环 (如果有环)
            if (count > sb->total_pages) {
                std::cerr << "  -> FAIL: Infinite loop detected in free list!" << std::endl;
                return 1;
            }
        }

        if (count == sb->total_pages) {
            std::cout << "  -> PASS: All " << count << " pages are linked in free list." << std::endl;
        } else {
             std::cerr << "  -> FAIL: Chain broken. Counted " << count << " pages." << std::endl;
             return 1;
        }

    } catch (const std::exception& e) {
        std::cerr << "Exception: " << e.what() << std::endl;
        return 1;
    }

    std::cout << "\n>>> ALL LAYOUT TESTS PASSED <<<" << std::endl;
    return 0;
}