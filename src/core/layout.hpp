#pragma once
#include <cstdint>
#include "core/config.hpp"
#include "core/spinlock.hpp"

constexpr uint32_t TACHYON_MAGIC = 0x54414348;

// 1. 内存页描述符 (Page Descriptor)
// 注意：现在这是一个定长的小结构体，大约几十字节
struct Page {
    uint32_t next_offset;    // 链表下一页
    uint32_t data_offset;    // 【新增】指向实际数据区的偏移量
    
    uint32_t data_len;       // 有效数据长度
    bool is_dirty;           // 脏标记
    
    // 填充对齐 (保持 32 或 64 字节对齐)
    uint8_t _padding[48]; 
};

// 2. 超级块 (SuperBlock)
struct SuperBlock {
    uint32_t magic;
    uint32_t version;
    
    uint32_t page_size;
    uint32_t pool_size;
    
    uint32_t free_list_head;
    uint32_t dirty_list_head;
    
    uint32_t total_pages;
    uint32_t used_pages;     // <--- 【新增】已用页数计数器

    SpinLock allocator_lock;
    
    // 调整 padding (100 - 4 - 4 = 92)
    uint8_t _padding[92];
};