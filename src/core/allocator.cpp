#include <cstring>
#include <mutex>
#include <new>
#include <iostream>
#include <string>
#include <stdexcept>

#include "core/allocator.hpp"
#include "core/backpressure.hpp"
#include "core/layout.hpp"
#include "core/config.hpp"
#include "core/per_file_rwlock.hpp"
#include "core/file_crc32.hpp"

void format_shared_memory(void* base_ptr) {
    auto& config = TachyonConfig::Get();
    
    // 1. 获取基础配置
    size_t pool_size = config.pool_size;
    size_t page_size = config.page_size;
    uint32_t max_files = config.max_files;

    // 2. 计算静态元数据区域大小
    size_t sb_size = sizeof(SuperBlock);
    size_t meta_region_size = max_files * sizeof(FileMeta);
    uint32_t lock_capacity = max_files;
    size_t lock_region_size = lock_capacity * sizeof(PerFileRWLock);

    // 计算哈希索引区域大小
    // 容量设为 max_files 的 2 倍，以降低开放寻址法的冲突率
    uint32_t index_capacity = max_files * 2;
    size_t index_region_size = index_capacity * sizeof(uint32_t); // 存储 id
    
    // 检查：如果元数据都放不下，抛出异常
    size_t static_overhead = sb_size + meta_region_size + lock_region_size + index_region_size;
    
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
    uint32_t offset_lock_start = offset_meta_start + meta_region_size;
    uint32_t offset_index_start = offset_lock_start + lock_region_size;
    uint32_t offset_page_desc_start = offset_index_start + index_region_size;
    uint32_t offset_data_start = offset_page_desc_start + (total_pages * sizeof(Page));

    // 5. 初始化 SuperBlock
    auto* sb = new (base_ptr) SuperBlock();
    // 初始化状态为 FORMATTING
    // 注意：不要在这里设为 SYNCING，因为 Allocator 不负责 S3 同步，那是 Worker 的事
    sb->state.store(SharedMemoryState::FORMATTING, std::memory_order_relaxed);
    sb->session_id.store(0, std::memory_order_relaxed); // 初始 Epoch 为 0

    sb->magic = TACHYON_MAGIC;
    sb->version = TACHYON_SHM_ABI_VERSION;
    sb->page_size = page_size;
    sb->pool_size = pool_size;
    sb->max_files = max_files;
    sb->total_pages = total_pages;
    sb->used_pages = 0;

    sb->meta_area_offset = offset_meta_start;
    sb->per_file_lock_area_offset = offset_lock_start;
    sb->per_file_lock_area_capacity = lock_capacity;
    sb->per_file_locking_enabled.store(0, std::memory_order_relaxed);
    sb->backpressure_high_watermark_pages.store(sb->total_pages, std::memory_order_relaxed);
    sb->backpressure_low_watermark_pages.store(sb->total_pages, std::memory_order_relaxed);
    sb->backpressure_gate_state.store(BackpressureGateState::DISABLED, std::memory_order_relaxed);
    sb->backpressure_wakeup_seq.store(0, std::memory_order_relaxed);
    initialize_pressure_authority_state(&sb->pressure_authority);
    sb->owner_pid.store(0, std::memory_order_relaxed);
    sb->owner_metadata_reserved = 0;
    sb->owner_start_time_ticks.store(0, std::memory_order_relaxed);
    sb->owner_heartbeat_ns.store(0, std::memory_order_relaxed);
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
        metas[i].last_page_idx = TachyonConfig::NULL_OFFSET;
        metas[i].last_stride = 0;
        metas[i].stride_confidence = 0;
        metas[i].sync_request_seq.store(0, std::memory_order_relaxed);
        metas[i].sync_ack_seq.store(0, std::memory_order_relaxed);
        metas[i].sync_ack_errno.store(0, std::memory_order_relaxed);
        metas[i].sync_requested_generation.store(0, std::memory_order_relaxed);
        metas[i].sync_acked_generation.store(0, std::memory_order_relaxed);
        reset_file_remote_debt_state(&metas[i]);
        reset_file_crc32_metadata(&metas[i]);
        std::memset(metas[i].filename, 0, sizeof(metas[i].filename));
    }

    // 7. 初始化 Per-File RW Lock 区域（默认关闭，保持兼容行为）
    PerFileRWLock* file_locks = reinterpret_cast<PerFileRWLock*>(base_char + offset_lock_start);
    for (uint32_t i = 0; i < lock_capacity; ++i) {
        file_locks[i].reader_count.store(0, std::memory_order_relaxed);
        file_locks[i].writer_active.store(0, std::memory_order_relaxed);
        file_locks[i].owner_session_id.store(0, std::memory_order_relaxed);
        file_locks[i].lease_deadline_ns.store(0, std::memory_order_relaxed);
        file_locks[i].lock_epoch.store(0, std::memory_order_relaxed);
    }

    // 8. 初始化 Hash Index 区域 (全部置为 NULL_OFFSET 0xFFFFFFFF)
    // 0xFF 表示该哈希槽位为空
    std::memset(base_char + offset_index_start, 0xFF, index_region_size);
    
    // 9. 初始化 Page 描述符链表
    Page* pages = reinterpret_cast<Page*>(base_char + offset_page_desc_start);
    
    for (size_t i = 0; i < total_pages; ++i) {
        uint32_t current_obj_offset = offset_page_desc_start + i * sizeof(Page);
        
        pages[i].data_offset = offset_data_start + (i * page_size);
        pages[i].data_len = 0;
        pages[i].write_epoch.store(0, std::memory_order_relaxed);
        pages[i].local_durable_epoch.store(0, std::memory_order_relaxed);
        pages[i].local_durable_dirty_start.store(0, std::memory_order_relaxed);
        pages[i].local_durable_dirty_end.store(0, std::memory_order_relaxed);
        tachyon_clear_local_durable_dirty_chunks(&pages[i], std::memory_order_relaxed);
        pages[i].committed_epoch.store(0, std::memory_order_relaxed);

        // 初始化状态为 FREE
        pages[i].state.store(PageState::FREE, std::memory_order_relaxed);
        pages[i].pin_count.store(0, std::memory_order_relaxed);
        pages[i].file_offset = 0;
        
        if (i < total_pages - 1) {
            pages[i].next_offset = current_obj_offset + sizeof(Page);
        } else {
            pages[i].next_offset = TachyonConfig::NULL_OFFSET;
        }
    }

    std::cout << "[Tachyon] Layout Formatted (v" << TACHYON_SHM_ABI_VERSION << "):" << std::endl;
    std::cout << "  - Max Files : " << max_files << std::endl;
    std::cout << "  - Lock Cap  : " << lock_capacity << " entries" << std::endl;
    std::cout << "  - Index Cap : " << index_capacity << " slots" << std::endl;
    std::cout << "  - Total Pages: " << total_pages << std::endl;
    std::cout << "  - Meta Offset: " << sb->meta_area_offset << std::endl;
    std::cout << "  - Lock Offset: " << sb->per_file_lock_area_offset
              << " (enabled=" << sb->per_file_locking_enabled.load(std::memory_order_relaxed) << ")" << std::endl;
    std::cout << "  - Backpressure: high=" << sb->backpressure_high_watermark_pages.load(std::memory_order_relaxed)
              << " low=" << sb->backpressure_low_watermark_pages.load(std::memory_order_relaxed)
              << " gate_state=" << static_cast<uint32_t>(sb->backpressure_gate_state.load(std::memory_order_relaxed))
              << std::endl;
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
    if (sb_->version != TACHYON_SHM_ABI_VERSION) {
        throw std::runtime_error(
            "[Tachyon] FATAL: SuperBlock version mismatch! Expected " +
            std::to_string(TACHYON_SHM_ABI_VERSION) + ", Got " + std::to_string(sb_->version));
    }
}

Page* PageAllocator::get_page_ptr(uint32_t offset) const {
    return reinterpret_cast<Page*>(static_cast<char*>(base_ptr_) + offset);
}

uint32_t PageAllocator::allocate() {
    std::lock_guard<SpinLock> guard(sb_->allocator_lock);
    return allocate_under_lock();
}

uint32_t PageAllocator::allocate_under_lock() {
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
    page->write_epoch.store(0, std::memory_order_relaxed);
    page->local_durable_epoch.store(0, std::memory_order_relaxed);
    page->local_durable_dirty_start.store(0, std::memory_order_relaxed);
    page->local_durable_dirty_end.store(0, std::memory_order_relaxed);
    tachyon_clear_local_durable_dirty_chunks(page, std::memory_order_relaxed);
    page->committed_epoch.store(0, std::memory_order_relaxed);
    page->pin_count.store(0, std::memory_order_relaxed);
    page->file_offset = 0;

    // 标记为 ALLOCATED (此时数据尚未就绪，所以不是 READY)
    // Shim 写入数据后，应该将其改为 READY
    // 或者我们在此处默认为 ALLOCATED，表示占坑
    page->state.store(PageState::ALLOCATED, std::memory_order_relaxed);

    // 5. 更新计数
    sb_->used_pages++;
    
    return allocated_offset;
}

void PageAllocator::deallocate(uint32_t page_offset) {
    std::lock_guard<SpinLock> guard(sb_->allocator_lock);
    deallocate_under_lock(page_offset);
}

void PageAllocator::deallocate_under_lock(uint32_t page_offset) {
    // 0. 边界检查 (防御性编程)
    if (page_offset >= sb_->meta_area_offset + sb_->pool_size) { // 简单校验范围
        std::cerr << "[Allocator] Error: Invalid page offset " << page_offset << std::endl;
        return;
    }

    Page* page = get_page_ptr(page_offset);

    // 1. Double-Free 检查
    // 获取当前状态 (由于持有锁，使用 relaxed 序即可，因为分配状态的变更都在锁内)
    PageState current_state = page->state.load(std::memory_order_relaxed);

    if (current_state == PageState::FREE) {
        std::cerr << "[Allocator] CRITICAL: Double-free detected on page " 
                  << page_offset << "! Ignoring." << std::endl;
        // 直接返回，绝对不能继续执行，否则会破坏 Free List 链表结构导致死循环
        return;
    }

    const uint32_t pin_count = page->pin_count.load(std::memory_order_acquire);
    if (pin_count != 0) {
        std::cerr << "[Allocator] CRITICAL: deallocate on pinned page " << page_offset
                  << " (pin_count=" << pin_count << "). Ignoring." << std::endl;
#ifndef NDEBUG
        std::abort();
#endif
        return;
    }

    // 2. 插入回 Free List 头部 (Push to Head)
    // 这样刚释放的热缓存 (Hot Cache) 能被立即复用
    page->next_offset = sb_->free_list_head;
    sb_->free_list_head = page_offset;
    
    // 3. 重置状态为 FREE
    page->state.store(PageState::FREE, std::memory_order_relaxed);
    page->data_len = 0;
    page->write_epoch.store(0, std::memory_order_relaxed);
    page->local_durable_epoch.store(0, std::memory_order_relaxed);
    page->local_durable_dirty_start.store(0, std::memory_order_relaxed);
    page->local_durable_dirty_end.store(0, std::memory_order_relaxed);
    tachyon_clear_local_durable_dirty_chunks(page, std::memory_order_relaxed);
    page->committed_epoch.store(0, std::memory_order_relaxed);
    page->pin_count.store(0, std::memory_order_relaxed);
    page->file_offset = 0;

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
    while (current != TachyonConfig::NULL_OFFSET) {
        if (current >= sb_->meta_area_offset + sb_->pool_size) {
            std::cerr << "[Allocator] Error: Invalid page offset in chain: " << current << std::endl;
            return;
        }

        Page* page = get_page_ptr(current);
        const uint32_t next = page->next_offset;
        deallocate_under_lock(current);
        current = next;
    }
}

uint32_t PageAllocator::get_used_count() const {
    return sb_->used_pages;
}

uint32_t PageAllocator::get_total_count() const {
    return sb_->total_pages;
}
