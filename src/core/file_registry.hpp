#pragma once
#include "core/layout.hpp"
#include "core/spinlock.hpp"
#include "core/file_crc32.hpp"
#include <cstring>
#include <stdexcept>

class FileRegistry {
public:
    FileRegistry(void* base_ptr) : base_ptr_(base_ptr) {
        sb_ = static_cast<SuperBlock*>(base_ptr_);
        metas_ = reinterpret_cast<FileMeta*>(
            static_cast<char*>(base_ptr_) + sb_->meta_area_offset
        );
    }

    // 只查找，不创建。用于严格只读路径探测语义（例如 fopen("r") / stat / access）。
    FileMeta* find(const char* filename) {
        std::lock_guard<SpinLock> guard(sb_->allocator_lock);

        for (uint32_t i = 0; i < sb_->max_files; ++i) {
            if (metas_[i].is_valid && std::strcmp(metas_[i].filename, filename) == 0) {
                return &metas_[i];
            }
        }

        return nullptr;
    }

    // 在共享内存中注册一个新文件 (或者查找已存在的)
    FileMeta* create_or_get(const char* filename) {
        std::lock_guard<SpinLock> guard(sb_->allocator_lock); // 复用大锁，简化同步
        
        // 1. 查找已存在
        for (uint32_t i = 0; i < sb_->max_files; ++i) {
            if (metas_[i].is_valid && std::strcmp(metas_[i].filename, filename) == 0) {
                return &metas_[i];
            }
        }

        // 2. 创建新文件 (Allocate O(1))
        // 检查 Free List 是否为空
        if (sb_->file_free_head == TachyonConfig::NULL_OFFSET) {
            return nullptr; // 文件槽满了 (Max Files Limit Reached)
        }

        // Pop from Head
        uint32_t free_idx = sb_->file_free_head;
        FileMeta* slot = &metas_[free_idx];
        
        // 更新头指针指向下一个空闲节点 (slot->id 此时存的是 next_free)
        sb_->file_free_head = slot->id;

        // 初始化新槽位
        slot->is_valid = true;
        slot->id = free_idx; // 【恢复】现在 id 变回了真正的 ID (Index)
        
        slot->first_page_offset = TachyonConfig::NULL_OFFSET;
        slot->last_page_offset = TachyonConfig::NULL_OFFSET;
        slot->file_size = 0;
        slot->last_page_idx = TachyonConfig::NULL_OFFSET;
        slot->last_stride = 0;
        slot->stride_confidence = 0;
        slot->sync_request_seq.store(0, std::memory_order_relaxed);
        slot->sync_ack_seq.store(0, std::memory_order_relaxed);
        slot->sync_ack_errno.store(0, std::memory_order_relaxed);
        slot->sync_requested_generation.store(0, std::memory_order_relaxed);
        slot->sync_acked_generation.store(0, std::memory_order_relaxed);
        reset_file_remote_debt_state(slot);
        reset_file_crc32_metadata(slot);
        
        // 安全拷贝文件名
        std::strncpy(slot->filename, filename, sizeof(slot->filename) - 1);
        slot->filename[sizeof(slot->filename) - 1] = '\0'; // 强制结束符

        return slot;
    }

    // 归还文件槽位
    void release_file(FileMeta* meta) {
        std::lock_guard<SpinLock> guard(sb_->allocator_lock);

        // 1. 防御性检查
        if (!meta || !meta->is_valid) {
            return; 
        }

        // 2. 计算当前 meta 在数组中的物理索引 (Index)
        // 利用指针相减：(当前地址 - 起始地址) = 偏移的元素个数
        uint32_t current_idx = static_cast<uint32_t>(meta - metas_);

        // 3. 标记为无效
        meta->is_valid = false;
        
        // 4. 清理敏感数据 (防止数据泄露)
        meta->file_size = 0;
        meta->first_page_offset = TachyonConfig::NULL_OFFSET;
        meta->last_page_offset = TachyonConfig::NULL_OFFSET;
        meta->last_page_idx = TachyonConfig::NULL_OFFSET;
        meta->last_stride = 0;
        meta->stride_confidence = 0;
        meta->sync_request_seq.store(0, std::memory_order_relaxed);
        meta->sync_ack_seq.store(0, std::memory_order_relaxed);
        meta->sync_ack_errno.store(0, std::memory_order_relaxed);
        meta->sync_requested_generation.store(0, std::memory_order_relaxed);
        meta->sync_acked_generation.store(0, std::memory_order_relaxed);
        reset_file_remote_debt_state(meta);
        reset_file_crc32_metadata(meta);
        std::memset(meta->filename, 0, sizeof(meta->filename));

        // 5. 【核心逻辑】头插法归还到 Free List
        // 当前节点的 id (Next指针) 指向旧的 Head
        meta->id = sb_->file_free_head; 
        // 全局 Head 更新为指向当前节点
        sb_->file_free_head = current_idx;
    }

private:
    void* base_ptr_;
    SuperBlock* sb_;
    FileMeta* metas_;
};
