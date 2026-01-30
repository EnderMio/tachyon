#pragma once
#include <atomic>
#include <cstdint>
#include <type_traits>
#include "core/constants.hpp"

// 事件类型
enum class EventType : uint32_t {
    WRITE_PAGE = 0, // 脏页产生
    FILE_CLOSE = 1  // 文件关闭 (作为同步屏障)
};

// 队列中的元素 (16 Bytes aligned)
struct BufferEvent {
    EventType type;
    uint32_t page_offset; // 涉及的页偏移量
    uint64_t timestamp;   // 预留：时间戳
};

// 共享内存中的无锁环形队列
// Capacity 必须是 2 的幂以优化取模运算
template <size_t CAPACITY = 4096>
struct SharedRingBuffer {
    BufferEvent buffer[CAPACITY];
    
    // 缓存行对齐，防止伪共享 (False Sharing)
    alignas(TACHYON_CACHE_LINE_SIZE) std::atomic<uint32_t> head; // 生产者写的位置
    alignas(TACHYON_CACHE_LINE_SIZE) std::atomic<uint32_t> tail; // 消费者读的位置

    // 初始化
    void init() {
        head.store(0, std::memory_order_release);
        tail.store(0, std::memory_order_release);
    }

    // 生产者：推入事件
    bool push(EventType type, uint32_t offset) {
        uint32_t current_head = head.load(std::memory_order_relaxed);
        uint32_t next_head = (current_head + 1) & (CAPACITY - 1); // 快速取模

        // 检查是否已满 (Acquire: 确保看到消费者的最新 tail)
        if (next_head == tail.load(std::memory_order_acquire)) {
            return false; // 队列满
        }

        // 写入数据
        buffer[current_head].type = type;
        buffer[current_head].page_offset = offset;
        
        // 提交 head (Release: 保证数据写入在 head 更新前完成)
        head.store(next_head, std::memory_order_release);
        return true;
    }

    // 消费者：弹出事件
    bool pop(BufferEvent& out_event) {
        uint32_t current_tail = tail.load(std::memory_order_relaxed);

        // 检查是否为空 (Acquire: 确保看到生产者的最新 head)
        if (current_tail == head.load(std::memory_order_acquire)) {
            return false; // 队列空
        }

        // 读取数据
        out_event = buffer[current_tail];

        // 提交 tail (Release: 告诉生产者此槽位已空闲)
        uint32_t next_tail = (current_tail + 1) & (CAPACITY - 1);
        tail.store(next_tail, std::memory_order_release);
        return true;
    }

    bool is_full() const {
        uint32_t next_head = (head.load(std::memory_order_relaxed) + 1) & (CAPACITY - 1);
        return next_head == tail.load(std::memory_order_relaxed);
    }

    bool is_empty() const {
        return head.load(std::memory_order_relaxed) == tail.load(std::memory_order_relaxed);
    }
};