#include <cstring>
#include <mutex>
#include <new>
#include <iostream>
#include <string>
#include <stdexcept>

#include "core/allocator.hpp"
#include "core/layout.hpp"
#include "core/config.hpp"

void format_shared_memory(void* base_ptr) {
    auto& config = TachyonConfig::Get();
    
    // 1. 获取基础配置
    size_t pool_size = config.pool_size;
    size_t page_size = config.page_size;
    uint32_t max_files = config.max_files;

    // 2. 计算静态元数据区域大小
    size_t sb_size = sizeof(SuperBlock);
    size_t meta_region_size = max_files * sizeof(FileMeta);

    // 计算哈希索引区域大小
    // 容量设为 max_files 的 2 倍，以降低开放寻址法的冲突率
    uint32_t index_capacity = max_files * 2;
    size_t index_region_size = index_capacity * sizeof(uint32_t); // 存储 id
    
    // 检查：如果元数据都放不下，抛出异常
    size_t static_overhead = sb_size + meta_region_size + index_region_size;
    
    if (static_overhead >= pool_size) {
        throw std::runtime_error(
            "[Tachyon] FATAL: Pool size too small for metadata! (Required: " + 
            std::to_string(static_overhead) + ", Given: " + std::to_string(pool_size) + ")"
        );
    }

    // 3. 计算动态区域 (Page 和 Data)
    size_t usable_size = pool_size - static_overhead;
    size_t unit_size = sizeof(Page) + page_size;
    size_t total_pages = usable_size / unit_size;

    if (total_pages == 0) {
        throw std::runtime_error(
            "[Tachyon] FATAL: Pool size too small to hold even one page! (Unit Size: " + 
            std::to_string(unit_size) + ", Usable: " + std::to_string(usable_size) + ")"
        );
    }

    // 4. 计算各区域的物理起始偏移量
    uint32_t offset_meta_start = sb_size;
    uint32_t offset_index_start = offset_meta_start + meta_region_size;
    uint32_t offset_page_desc_start = offset_index_start + index_region_size;
    uint32_t offset_data_start = offset_page_desc_start + (total_pages * sizeof(Page));

    // 5. 初始化 SuperBlock
    auto* sb = new (base_ptr) SuperBlock();
    // 初始化状态为 FORMATTING
    // 注意：不要在这里设为 SYNCING，因为 Allocator 不负责 S3 同步，那是 Worker 的事
    sb->state.store(static_cast<uint32_t>(SharedMemoryState::FORMATTING), std::memory_order_relaxed);

    sb->magic = TACHYON_MAGIC;
    sb->version = 1;
    sb->page_size = page_size;
    sb->pool_size = pool_size;
    sb->max_files = max_files;
    sb->total_pages = total_pages;
    sb->used_pages = 0;
    sb->meta_area_offset = offset_meta_start;
    sb->file_index_offset = offset_index_start;
    sb->file_index_capacity = index_capacity;
    sb->free_list_head = offset_page_desc_start;
    sb->dirty_list_head = TachyonConfig::NULL_OFFSET;
    sb->file_free_head = 0;
    sb->ring_buffer.init();

    // 6. 初始化 FileMeta 区域 (清零)
    char* base_char = static_cast<char*>(base_ptr);
    // std::memset(base_char + offset_meta_start, 0, meta_region_size);
    FileMeta* metas = reinterpret_cast<FileMeta*>(base_char + offset_meta_start);

    for (uint32_t i = 0; i < max_files; ++i) {
        metas[i].is_valid = false;
        
        // 构建空闲链表: [0]->[1]->[2]...->[NULL]
        if (i < max_files - 1) {
            metas[i].id = i + 1; // 指向下一个
        } else {
            metas[i].id = TachyonConfig::NULL_OFFSET; // 链表末尾
        }
        
        // 清空其他字段
        metas[i].first_page_offset = TachyonConfig::NULL_OFFSET;
        metas[i].last_page_offset = TachyonConfig::NULL_OFFSET;
        metas[i].file_size = 0;
        std::memset(metas[i].filename, 0, sizeof(metas[i].filename));
    }

    // 7. 初始化 Hash Index 区域 (全部置为 NULL_OFFSET 0xFFFFFFFF)
    // 0xFF 表示该哈希槽位为空
    std::memset(base_char + offset_index_start, 0xFF, index_region_size);
    
    // 8. 初始化 Page 描述符链表
    Page* pages = reinterpret_cast<Page*>(base_char + offset_page_desc_start);
    
    for (size_t i = 0; i < total_pages; ++i) {
        uint32_t current_obj_offset = offset_page_desc_start + i * sizeof(Page);
        
        pages[i].data_offset = offset_data_start + (i * page_size);
        pages[i].data_len = 0;
        pages[i].is_dirty = false;
        
        if (i < total_pages - 1) {
            pages[i].next_offset = current_obj_offset + sizeof(Page);
        } else {
            pages[i].next_offset = TachyonConfig::NULL_OFFSET;
        }
    }

    std::cout << "[Tachyon] Layout Formatted (v2):" << std::endl;
    std::cout << "  - Max Files : " << max_files << std::endl;
    std::cout << "  - Index Cap : " << index_capacity << " slots" << std::endl;
    std::cout << "  - Total Pages: " << total_pages << std::endl;
    std::cout << "  - Meta Offset: " << sb->meta_area_offset << std::endl;
    std::cout << "  - Index Offset: " << sb->file_index_offset << std::endl;
    std::cout << "  - Data Offset: " << offset_data_start << std::endl;
}

// ==========================================
// PageAllocator 实现
// ==========================================

PageAllocator::PageAllocator(void* base_ptr) : base_ptr_(base_ptr) {
    sb_ = static_cast<SuperBlock*>(base_ptr_);
    if (sb_->magic != TACHYON_MAGIC) {
        // 必须抛出异常，阻止对象创建成功
        throw std::runtime_error(
            "[Tachyon] FATAL: SuperBlock magic mismatch! Expected " + 
            std::to_string(TACHYON_MAGIC) + ", Got " + std::to_string(sb_->magic)
        );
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

// 批量回收实现
void PageAllocator::deallocate_chain(uint32_t head_offset) {
    if (head_offset == TachyonConfig::NULL_OFFSET) return;

    // 1. 加全局锁 (这是唯一的锁开销)
    std::lock_guard<SpinLock> guard(sb_->allocator_lock);

    uint32_t current = head_offset;
    uint32_t tail = head_offset; // 记录链表末尾
    uint32_t count = 0;

    // 2. 遍历链表：重置状态并寻找尾节点
    // 虽然这里有循环，但这是纯内存访问，没有锁竞争，速度极快
    while (current != TachyonConfig::NULL_OFFSET) {
        Page* page = get_page_ptr(current);
        
        // [关键] 清除脏标记和长度，防止复用时被误认为是新数据
        page->is_dirty = false;
        page->data_len = 0; 
        
        tail = current;
        current = page->next_offset;
        count++;
    }

    // 3. 链表拼接 (O(1) 操作)
    // 将整条回收链表挂载到 Free List 的头部
    if (count > 0) {
        Page* tail_page = get_page_ptr(tail);
        
        // 旧的 Free List 头变成了这串回收链表的下一个节点
        tail_page->next_offset = sb_->free_list_head;
        
        // Free List 头指向这串回收链表的头
        sb_->free_list_head = head_offset;

        // 4. 更新全局计数
        if (sb_->used_pages >= count) {
            sb_->used_pages -= count;
        }
    }
}

uint32_t PageAllocator::get_used_count() const {
    return sb_->used_pages;
}

uint32_t PageAllocator::get_total_count() const {
    return sb_->total_pages;
}