#include <new>

#include "core/allocator.hpp"
#include "core/layout.hpp"

void format_shared_memory(void* base_ptr) {
    auto& config = TachyonConfig::Get();
    size_t pool_size = config.pool_size;
    size_t page_size = config.page_size;

    // 1. 计算能放多少页
    // 每个单元消耗 = sizeof(Page) + page_size
    // 这里为了简化，假设 Page 结构体数组和数据区是紧凑排列的
    size_t unit_size = sizeof(Page) + page_size;
    size_t usable_size = pool_size - sizeof(SuperBlock);
    size_t total_pages = usable_size / unit_size;

    auto* sb = new (base_ptr) SuperBlock();
    sb->magic = TACHYON_MAGIC;
    sb->page_size = page_size; // 记录下来，供恢复工具使用
    sb->total_pages = total_pages;
    
    // 2. 计算区域边界
    // Page 数组起始地址 = SuperBlock 之后
    char* page_array_start = (char*)base_ptr + sizeof(SuperBlock);
    // Data 区域起始地址 = Page 数组之后
    char* data_region_start = page_array_start + (total_pages * sizeof(Page));

    // 3. 初始化链表 (Free List)
    sb->free_list_head = sizeof(SuperBlock); // 指向第0个Page
    
    Page* pages = (Page*)page_array_start;
    for (size_t i = 0; i < total_pages; ++i) {
        // 计算当前 Page 对象的偏移量
        uint32_t current_offset = sizeof(SuperBlock) + i * sizeof(Page);
        
        // 计算其对应的数据块偏移量 (绝对物理分离)
        pages[i].data_offset = (data_region_start - (char*)base_ptr) + (i * page_size);
        
        pages[i].data_len = 0;
        pages[i].is_dirty = false;
        
        // 链接 Free List
        if (i < total_pages - 1) {
            pages[i].next_offset = current_offset + sizeof(Page);
        } else {
            pages[i].next_offset = TachyonConfig::NULL_OFFSET; // 结尾
        }
    }
}