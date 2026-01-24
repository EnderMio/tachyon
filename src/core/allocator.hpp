#pragma once
#include <cstdint>
#include "core/layout.hpp"

// 格式化共享内存 (保留之前的函数)
void format_shared_memory(void* base_ptr);

// 【新增】页级分配器
class PageAllocator {
public:
    // 必须传入共享内存基地址才能工作
    explicit PageAllocator(void* base_ptr);

    // 申请一个页，返回其偏移量 (Offset)
    // 如果失败 (OOM)，返回 TachyonConfig::NULL_OFFSET
    uint32_t allocate();

    // 释放一个页 (传入偏移量)
    void deallocate(uint32_t page_offset);

    // 获取当前已用页数 (用于监控)
    uint32_t get_used_count() const;
    
    // 获取总页数
    uint32_t get_total_count() const;

private:
    void* base_ptr_;
    SuperBlock* sb_; // 快捷访问 SuperBlock

    // 辅助函数：将偏移量转为 Page* 指针
    Page* get_page_ptr(uint32_t offset) const;
};