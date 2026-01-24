#pragma once
#include "core/layout.hpp"
#include "core/spinlock.hpp"
#include <cstring>

class FileRegistry {
public:
    FileRegistry(void* base_ptr) : base_ptr_(base_ptr) {
        sb_ = static_cast<SuperBlock*>(base_ptr_);
        metas_ = reinterpret_cast<FileMeta*>(
            static_cast<char*>(base_ptr_) + sb_->meta_area_offset
        );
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

        // 2. 创建新文件 (找空槽)
        for (uint32_t i = 0; i < sb_->max_files; ++i) {
            if (!metas_[i].is_valid) {
                metas_[i].is_valid = true;
                metas_[i].id = i;
                metas_[i].first_page_offset = TachyonConfig::NULL_OFFSET;
                metas_[i].last_page_offset = TachyonConfig::NULL_OFFSET;
                metas_[i].file_size = 0;
                std::strncpy(metas_[i].filename, filename, 127);
                return &metas_[i];
            }
        }
        
        return nullptr; // 文件槽满了
    }

private:
    void* base_ptr_;
    SuperBlock* sb_;
    FileMeta* metas_;
};