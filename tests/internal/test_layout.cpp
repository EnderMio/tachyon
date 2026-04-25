#include <iostream>
#include <cassert>
#include <cstddef>
#include <string>
#include "core/shm_manager.hpp"
#include "core/layout.hpp"
#include "core/allocator.hpp"
#include "core/config.hpp"
#include "core/per_file_rwlock.hpp"

int main() {
    // --- 1. 环境配置 ---
    // 设置模拟参数：1MB 池，4KB 页，1024 个文件元数据槽位
    setenv("TACHYON_PAGE_SIZE", "4096", 1);
    setenv("TACHYON_POOL_SIZE", "1048576", 1);
    setenv("TACHYON_MAX_FILES", "1024", 1);
    setenv("TACHYON_PERSISTENCE_MODE", "shm_only", 1);
    
    // 强制重载配置并打印
    TachyonConfig::Reload();
    auto& config = TachyonConfig::Get();

    std::cout << "--- [Configuration] ---" << std::endl;
    std::cout << "Pool Size: " << config.pool_size << " bytes" << std::endl;
    std::cout << "Page Size: " << config.page_size << " bytes" << std::endl;
    std::cout << "Max Files: " << config.max_files << std::endl;

    try {
        // --- 2. 初始化共享内存 ---
        shm_unlink("/tachyon_layout_test"); // 确保环境干净
        SharedMemoryManager shm("/tachyon_layout_test", config.pool_size);

        // --- 3. 执行格式化 ---
        std::cout << "\n[Test] Formatting shared memory..." << std::endl;
        format_shared_memory(shm.get_base());

        // --- 4. 验证 SuperBlock 与 内存分布 ---
        auto* sb = static_cast<SuperBlock*>(shm.get_base());
        
        // 验证魔数
        std::cout << "[Check] Magic Number: 0x" << std::hex << sb->magic << std::dec << std::endl;
        assert(sb->magic == TACHYON_MAGIC);
        std::cout << "  -> PASS: Magic Number is correct." << std::endl;

        constexpr uint32_t kExpectedShmAbiVersion = 4;
        std::cout << "[Check] ABI Version: " << sb->version << std::endl;
        assert(sb->version == kExpectedShmAbiVersion);
        std::cout << "  -> PASS: Shared-memory ABI version matches current layout." << std::endl;

        // 计算预期页面数量
        size_t unit_size = sizeof(Page) + config.page_size;
        size_t meta_region_size = config.max_files * sizeof(FileMeta);
        size_t lock_region_size = config.max_files * sizeof(PerFileRWLock);
        
        // 补上漏掉的 Index 区域 (MaxFiles * 2 * 4 bytes)
        size_t index_region_size = (config.max_files * 2) * sizeof(uint32_t);

        // 更新总开销计算
        size_t static_overhead = sizeof(SuperBlock) + meta_region_size + lock_region_size + index_region_size;
        
        size_t usable_size = config.pool_size - static_overhead;
        size_t expected_pages = usable_size / unit_size;

        std::cout << "[Check] Total Pages: " << sb->total_pages << std::endl;
        std::cout << "  [Debug] Static Overhead: " << static_overhead 
                  << " (SB: " << sizeof(SuperBlock)
                  << " + Meta: " << meta_region_size
                  << " + Locks: " << lock_region_size
                  << " + Index: " << index_region_size << ")" << std::endl;
        
        if (sb->total_pages == expected_pages) {
            std::cout << "  -> PASS: Total pages match calculation (" << expected_pages << ")." << std::endl;
        } else {
            std::cerr << "  -> FAIL: Expected " << expected_pages << ", got " << sb->total_pages << std::endl;
            return 1;
        }

        // --- 5. 验证 Free List 完整性 ---
        std::cout << "[Check] Walking Free List..." << std::endl;
        uint32_t current_offset = sb->free_list_head;
        size_t count = 0;
        
        while (current_offset != TachyonConfig::NULL_OFFSET) {
            // 计算当前 Page 的指针
            char* ptr = (char*)shm.get_base() + current_offset;
            Page* page = (Page*)ptr;
            
            PageState state = page->state.load(std::memory_order_relaxed);
            
            // 在 Free List 中的页，状态必须是 FREE
            if (state != PageState::FREE) {
                std::cerr << "  -> FAIL: Found non-FREE page (State: " << (int)state 
                          << ") at index " << count << " offset " << current_offset << std::endl;
                return 1;
            }

            // 验证数据区偏移量是否越界或重叠
            // 数据区必须在元数据之后
            if (page->data_offset < current_offset + sizeof(Page)) {
                 std::cerr << "  -> FAIL: Data offset overlaps with metadata at page " << count << std::endl;
                 return 1;
            }

            // 移动到下一页
            current_offset = page->next_offset;
            count++;
            
            // 安全检查：防止链表成环导致的死循环
            if (count > sb->total_pages) {
                std::cerr << "  -> FAIL: Infinite loop or corrupted chain detected!" << std::endl;
                return 1;
            }
        }

        if (count == sb->total_pages) {
            std::cout << "  -> PASS: All " << count << " pages are correctly linked in free list." << std::endl;
        } else {
             std::cerr << "  -> FAIL: Chain broken. Expected " << sb->total_pages << " pages, but only found " << count << std::endl;
             return 1;
        }

        std::cout << "[Check] Manifest ABI layout..." << std::endl;
        assert(sizeof(ManifestGenerationId) == 16);
        assert(sizeof(PublishedExtentRecord) == 56);
        assert(sizeof(ManifestPublishIntent) == 48);
        assert(sizeof(ManifestPublishResult) == 48);
        assert(sizeof(ManifestBarrierBookkeeping) == 16);
        assert(sizeof(ManifestReaderPinAccounting) == 32);
        assert(sizeof(ManifestStageBudgetReservation) == 32);
        assert(sizeof(PressureAuthorityState) == 56);
        assert(offsetof(PublishedExtentRecord, generation) == 8);
        assert(offsetof(ManifestPublishIntent, staged_bytes_reserved) == 24);
        assert(offsetof(ManifestPublishResult, visible_bytes) == 24);
        assert(offsetof(ManifestBarrierBookkeeping, reader_pins_observed) == 12);
        assert(offsetof(ManifestReaderPinAccounting, pinned_bytes) == 24);
        assert(offsetof(ManifestStageBudgetReservation, retired_extent_count) == 24);
        assert(offsetof(PressureAuthorityState, episode_id) == 16);
        assert(offsetof(PressureAuthorityState, original_failure_signature) == 48);
        assert(offsetof(SuperBlock, pressure_authority) % alignof(uint64_t) == 0);
        assert(static_cast<uint32_t>(ManifestCutoverMode::ONE_SHOT) == 1);
        assert(static_cast<uint32_t>(PressureAuthorityOwner::WORKER) == 1);
        assert(static_cast<uint32_t>(PressureAuthorityPhase::TERMINAL) == 2);
        assert(static_cast<uint32_t>(PressureAuthorityTerminalOutcome::EXPLICIT_FAIL) == 2);
        std::cout << "  -> PASS: Manifest ABI layout is frozen." << std::endl;

    } catch (const std::exception& e) {
        std::cerr << "Exception occurred: " << e.what() << std::endl;
        return 1;
    }

    std::cout << "\n>>> ALL LAYOUT TESTS PASSED <<<" << std::endl;
    return 0;
}
