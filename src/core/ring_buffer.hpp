#pragma once
#include <cstdio>
#include <atomic>
#include <cstdint>
#include <type_traits>
#include "core/constants.hpp"

// 事件类型
enum class EventType : uint32_t {
    UNKNOWN = 0,    // 用于标记槽位为空/未提交
    FILE_CLOSE = 1,
    WRITE_PAGE = 2,
    READ_MISS = 3,
    FSYNC = 4
};

enum class ManifestEventType : uint32_t {
    UNKNOWN = 0,
    PUBLISH_INTENT = 1,
    PUBLISH_RESULT = 2,
    BARRIER_BOOKKEEPING = 3,
    READER_PIN_ACCOUNTING = 4,
    STAGE_BUDGET_RESERVATION = 5
};

struct ManifestEventPayloadRef {
    uint32_t payload_offset;
    uint32_t meta_offset;
};

struct alignas(16) ManifestBufferEvent {
    std::atomic<ManifestEventType> type;
    uint32_t payload_offset;
    uint32_t meta_offset;
    uint32_t _padding;
};

static_assert(sizeof(ManifestBufferEvent) == 16, "ManifestBufferEvent must stay 16 bytes");
static_assert(sizeof(std::atomic<ManifestEventType>) == 4, "Atomic ManifestEventType must be 4 bytes");

// 队列中的元素 (16 Bytes aligned)
struct alignas(16) BufferEvent {
    // 将 type 设为原子变量，作为 Commit Flag
    std::atomic<EventType> type; 
    
    uint32_t arg1;
    uint32_t arg2;
    uint32_t _padding;     
};

inline uint32_t& ring_event_arg1(BufferEvent& event) {
    return event.arg1;
}

inline uint32_t& ring_event_arg2(BufferEvent& event) {
    return event.arg2;
}

inline const uint32_t& ring_event_arg1(const BufferEvent& event) {
    return event.arg1;
}

inline const uint32_t& ring_event_arg2(const BufferEvent& event) {
    return event.arg2;
}

inline uint32_t& ring_event_arg1(ManifestBufferEvent& event) {
    return event.payload_offset;
}

inline uint32_t& ring_event_arg2(ManifestBufferEvent& event) {
    return event.meta_offset;
}

inline const uint32_t& ring_event_arg1(const ManifestBufferEvent& event) {
    return event.payload_offset;
}

inline const uint32_t& ring_event_arg2(const ManifestBufferEvent& event) {
    return event.meta_offset;
}

// 共享内存中的无锁环形队列
// Capacity 必须是 2 的幂以优化取模运算
template <size_t CAPACITY = 4096, typename EventRecord = BufferEvent, typename EventEnum = EventType>
struct SharedRingBuffer {
    EventRecord buffer[CAPACITY];
    
    // // 缓存行对齐，防止伪共享 (False Sharing)
    // alignas(TACHYON_CACHE_LINE_SIZE) std::atomic<uint32_t> head; // 生产者写的位置
    // alignas(TACHYON_CACHE_LINE_SIZE) std::atomic<uint32_t> tail; // 消费者读的位置

    // 读写指针
    // read_index: 消费者当前处理到的位置
    alignas(TACHYON_CACHE_LINE_SIZE) std::atomic<uint64_t> read_index{0};
    // write_index: 生产者已抢占到的位置
    alignas(TACHYON_CACHE_LINE_SIZE) std::atomic<uint64_t> write_index{0};

    // 初始化
    void init() {
        read_index.store(0, std::memory_order_release);
        write_index.store(0, std::memory_order_release);
        
        // 初始化所有槽位为 UNKNOWN
        for (size_t i = 0; i < CAPACITY; ++i) {
            buffer[i].type.store(EventEnum::UNKNOWN, std::memory_order_relaxed);
            ring_event_arg1(buffer[i]) = 0;
            ring_event_arg2(buffer[i]) = 0;
        }
    }

    // [MPSC] 多生产者 - 单消费者 PUSH
    bool push(EventEnum type, uint32_t arg1, uint32_t arg2 = 0) {
        uint64_t w_idx, r_idx;
        // uint32_t current_head = head.load(std::memory_order_relaxed);
        // uint32_t next_head = (current_head + 1) & (CAPACITY - 1); // 快速取模

        // 1. CAS Loop 抢占槽位 (Reservation)
        do {
            w_idx = write_index.load(std::memory_order_relaxed);
            r_idx = read_index.load(std::memory_order_acquire);
            
            // 检查队列满
            if (w_idx - r_idx >= CAPACITY) {
                return false; 
            }
            
        // 尝试抢占 w_idx
        } while (!write_index.compare_exchange_weak(w_idx, w_idx + 1, std::memory_order_relaxed));

        // 2. 写入数据 (此时该槽位归当前线程所有)
        uint32_t slot = w_idx % CAPACITY;

        #ifndef NDEBUG
        if (buffer[slot].type.load(std::memory_order_relaxed) != EventEnum::UNKNOWN) {
            // 逻辑漏洞：说明前面的 Full Check 没挡住，或者消费者没及时重置状态
            fprintf(stderr, "[Critical] RingBuffer Logic Error: Overwriting unread slot!\n");
            abort(); 
        }
        #endif

        // 写入数据
        ring_event_arg1(buffer[slot]) = arg1;
        ring_event_arg2(buffer[slot]) = arg2;
        
        // 3. 提交数据 (Commit)
        // 将 type 设置为有效值，消费者看到非 UNKNOWN 即知数据已就绪
        buffer[slot].type.store(type, std::memory_order_release);
        return true;
    }

    // 消费者：弹出事件
    bool pop(EventRecord& out_event) {
        uint64_t r_idx = read_index.load(std::memory_order_relaxed);
        uint32_t slot = r_idx % CAPACITY;

        // 1. 检查是否有数据提交
        EventEnum t = buffer[slot].type.load(std::memory_order_acquire);

        if (t == EventEnum::UNKNOWN) {
            return false; // 数据未就绪 (可能是队列空，也可能是生产者抢了坑但在填数据)
        }

        // 2. 读取数据
        out_event.type.store(t, std::memory_order_relaxed); // 拷贝到输出
        ring_event_arg1(out_event) = ring_event_arg1(buffer[slot]);
        ring_event_arg2(out_event) = ring_event_arg2(buffer[slot]);

        // 3. 清理槽位 (Reset)
        buffer[slot].type.store(EventEnum::UNKNOWN, std::memory_order_release);

        // 4. 更新读指针
        read_index.store(r_idx + 1, std::memory_order_release);
        return true;
    }

    bool is_full() const {
        return write_index.load(std::memory_order_relaxed) - read_index.load(std::memory_order_acquire) >= CAPACITY;
    }

    bool is_empty() const {
        return read_index.load(std::memory_order_acquire) == write_index.load(std::memory_order_acquire);
    }
};

template <size_t CAPACITY = 4096>
using ManifestRingBuffer = SharedRingBuffer<CAPACITY, ManifestBufferEvent, ManifestEventType>;
