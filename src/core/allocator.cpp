#include <new>
#include <mutex>
#include <iostream>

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

    sb->used_pages = 0;
    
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

// ==========================================
// PageAllocator 实现
// ==========================================

PageAllocator::PageAllocator(void* base_ptr) : base_ptr_(base_ptr) {
    sb_ = static_cast<SuperBlock*>(base_ptr_);
    // 简单的完整性检查
    if (sb_->magic != TACHYON_MAGIC) {
        std::cerr << "[Tachyon] FATAL: SuperBlock magic mismatch!" << std::endl;
        // 在生产代码中这里应该抛异常
    }
}

Page* PageAllocator::get_page_ptr(uint32_t offset) const {
    return reinterpret_cast<Page*>(static_cast<char*>(base_ptr_) + offset);
}

uint32_t PageAllocator::allocate() {
    std::lock_guard<SpinLock> guard(sb_->allocator_lock);

    // 1. 检查是否还有空闲页
    if (sb_->free_list_head == TachyonConfig::NULL_OFFSET) {
        return TachyonConfig::NULL_OFFSET; // OOM (Out Of Memory)
    }

    // 2. 取出头节点 (Pop from Free List)
    uint32_t allocated_offset = sb_->free_list_head;
    Page* page = get_page_ptr(allocated_offset);

    // 3. 更新头节点指向下一个
    sb_->free_list_head = page->next_offset;

    // 4. 初始化分配出的页
    page->next_offset = TachyonConfig::NULL_OFFSET; // 断开连接
    page->data_len = 0;
    page->is_dirty = true; // 刚分配出来通常是为了写入，标记为 Dirty

    // 5. 更新计数
    sb_->used_pages++;
    
    return allocated_offset;
}

void PageAllocator::deallocate(uint32_t page_offset) {
    std::lock_guard<SpinLock> guard(sb_->allocator_lock);
    
    Page* page = get_page_ptr(page_offset);

    // 1. 简单的 Double-Free 检查 (可选)
    // 实际生产中可能需要更复杂的位图来防止 double free

    // 2. 插入回 Free List 头部 (Push to Head)
    // 这样刚释放的热缓存 (Hot Cache) 能被立即复用
    page->next_offset = sb_->free_list_head;
    sb_->free_list_head = page_offset;
    
    // 3. 重置状态
    page->is_dirty = false;
    page->data_len = 0;

    // 4. 更新计数
    if (sb_->used_pages > 0) {
        sb_->used_pages--;
    }
}

uint32_t PageAllocator::get_used_count() const {
    return sb_->used_pages;
}

uint32_t PageAllocator::get_total_count() const {
    return sb_->total_pages;
}