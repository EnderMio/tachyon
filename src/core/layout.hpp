#pragma once
#include <cstdint>
#include "core/config.hpp"
#include "core/spinlock.hpp"
#include "core/constants.hpp"
#include "core/ring_buffer.hpp"

constexpr uint32_t TACHYON_MAGIC = 0x54414348;

// 共享内存生命周期状态机
enum class SharedMemoryState : uint32_t {
    UNKNOWN = 0,      // 非法状态
    FORMATTING = 1,   // 正在格式化内存结构 (此时 Magic 可能有效但结构不完整)
    SYNCING = 2,      // 正在从 S3 同步元数据 (Shim 的 fopen 必须阻塞)
    READY = 3,        // 系统正常运行 (Shim 可全速运行)
    DRAINING = 4,     // 正在停机 (拒绝新写入，允许读取/上传)
    CORRUPTED = 0xFF  // 损坏状态 (需人工干预)
};

// 这是一个简单的定长结构，用于在共享内存中记录“在这个池子里打开过哪些文件”
struct alignas(TACHYON_CACHE_LINE_SIZE) FileMeta {
    uint32_t id;             // 文件唯一ID (可以用 slot index)
    uint32_t first_page_offset; // 文件内容的第一页
    uint32_t last_page_offset;  // 文件的最后一页 (方便追加写入)
    uint64_t file_size;      // 逻辑文件大小
    char filename[256];      // 文件名 (定长，简化设计)
    bool is_valid;           // 该槽位是否有效
};

// 1. 内存页描述符 (Page Descriptor)
// 注意：现在这是一个定长的小结构体，大约几十字节
struct alignas(TACHYON_CACHE_LINE_SIZE) Page {
    uint32_t next_offset;    // 链表下一页
    uint32_t data_offset;    // 【新增】指向实际数据区的偏移量
    
    uint32_t data_len;       // 有效数据长度
    bool is_dirty;           // 脏标记
    
    // // 填充对齐 (保持 32 或 64 字节对齐)
    // uint8_t _padding[48]; 
};

// 编译期断言，防止意外修改导致布局破坏
static_assert(sizeof(Page) == TACHYON_CACHE_LINE_SIZE, "Page descriptor size must be 64 bytes");

// 2. 超级块 (SuperBlock)
struct alignas(TACHYON_CACHE_LINE_SIZE) SuperBlock {
    uint32_t magic;
    uint32_t version;
    
    uint32_t page_size;
    uint32_t pool_size;
    
    uint32_t free_list_head;
    uint32_t dirty_list_head;
    
    uint32_t total_pages;
    uint32_t used_pages;

    SpinLock allocator_lock;

    uint32_t meta_area_offset; 
    uint32_t max_files;        // 支持的最大并发文件数 (例如 1024)

    uint32_t file_free_head;

    // 元数据状态 (用于协调格式化、同步等阶段)
    std::atomic<uint32_t> state;

    // 哈希索引区偏移量 (为 O(1) 查找预留)
    uint32_t file_index_offset; 
    uint32_t file_index_capacity;

    SharedRingBuffer<4096> ring_buffer;
    
    // uint8_t _padding[84];
};

static_assert(sizeof(SuperBlock) % TACHYON_CACHE_LINE_SIZE == 0, "SuperBlock descriptor size must be 128 bytes");