#include <gtest/gtest.h>
#include <thread>
#include <vector>
#include <atomic>
#include <chrono>
#include "core/ring_buffer.hpp"

// 使用较小的容量进行测试，方便触发 Full 和 Wrap-around
// 注意：必须是 2 的幂
const size_t TEST_CAPACITY = 16;
using TestRingBuffer = SharedRingBuffer<TEST_CAPACITY>;

class RingBufferTest : public ::testing::Test {
protected:
    TestRingBuffer rb;

    void SetUp() override {
        rb.init();
    }
};

// 1. 测试初始化状态
TEST_F(RingBufferTest, InitialState) {
    EXPECT_TRUE(rb.is_empty());
    EXPECT_FALSE(rb.is_full());
    EXPECT_EQ(rb.read_index.load(), 0);
    EXPECT_EQ(rb.write_index.load(), 0);
}

// 2. 测试基本的 Push 和 Pop
TEST_F(RingBufferTest, BasicPushPop) {
    // [修改] Push 一个事件 (arg1=100, arg2=200)
    EXPECT_TRUE(rb.push(EventType::WRITE_PAGE, 100, 200));
    EXPECT_FALSE(rb.is_empty());
    
    // Pop 出来并验证
    BufferEvent event;
    EXPECT_TRUE(rb.pop(event));
    
    // [修改] 验证 type (原子变量需要 load), arg1, arg2
    EXPECT_EQ(event.type.load(), EventType::WRITE_PAGE);
    EXPECT_EQ(event.arg1, 100);
    EXPECT_EQ(event.arg2, 200);
    
    // 再次变空
    EXPECT_TRUE(rb.is_empty());
}

// 3. 测试队列满状态 (Full State)
TEST_F(RingBufferTest, BufferFull) {
    // MPSC RingBuffer 使用 write_index 和 read_index
    // 当 write - read >= CAPACITY 时为满
    for (size_t i = 0; i < TEST_CAPACITY; ++i) {
        EXPECT_TRUE(rb.push(EventType::WRITE_PAGE, static_cast<uint32_t>(i), 0));
    }

    EXPECT_TRUE(rb.is_full());
    
    // 再推入应该失败
    EXPECT_FALSE(rb.push(EventType::FILE_CLOSE, 999));

    // 弹出一个
    BufferEvent evt;
    EXPECT_TRUE(rb.pop(evt));
    EXPECT_FALSE(rb.is_full());
    
    // [修改] 验证 arg1
    EXPECT_EQ(evt.arg1, 0);

    // 现在应该能再推入一个
    EXPECT_TRUE(rb.push(EventType::FILE_CLOSE, 999));
    EXPECT_TRUE(rb.is_full());
}

// 4. 测试 FIFO 顺序
TEST_F(RingBufferTest, FifoOrder) {
    // 推入 1, 2, 3
    rb.push(EventType::WRITE_PAGE, 1);
    rb.push(EventType::WRITE_PAGE, 2);
    rb.push(EventType::WRITE_PAGE, 3);

    BufferEvent evt;
    
    rb.pop(evt);
    EXPECT_EQ(evt.arg1, 1);
    
    rb.pop(evt);
    EXPECT_EQ(evt.arg1, 2);
    
    rb.pop(evt);
    EXPECT_EQ(evt.arg1, 3);
}

// 5. 测试环形回绕 (Wrap Around)
TEST_F(RingBufferTest, WrapAround) {
    // 运行次数超过 CAPACITY，强制指针溢出回绕
    int cycles = TEST_CAPACITY * 3; 
    
    for (int i = 0; i < cycles; ++i) {
        EXPECT_TRUE(rb.push(EventType::WRITE_PAGE, i));
        
        BufferEvent evt;
        EXPECT_TRUE(rb.pop(evt));
        EXPECT_EQ(evt.arg1, i);
    }
    
    EXPECT_TRUE(rb.is_empty());
}

// 6. MPSC 并发压力测试 (多生产者 - 单消费者)
// [修改] 从 SPSC 改为 MPSC 测试，更符合新的 RingBuffer 设计
TEST_F(RingBufferTest, ConcurrentMPSC) {
    const int ITEM_COUNT_PER_THREAD = 10000;
    const int PRODUCER_THREADS = 4;
    const int TOTAL_ITEMS = ITEM_COUNT_PER_THREAD * PRODUCER_THREADS;
    
    std::atomic<int> producers_done{0};
    std::vector<std::thread> producers;

    // 启动多个生产者
    for (int t = 0; t < PRODUCER_THREADS; ++t) {
        producers.emplace_back([&, t]() {
            for (int i = 0; i < ITEM_COUNT_PER_THREAD; ++i) {
                // 构造一个唯一标识：thread_id * 100000 + i
                uint32_t val = t * 100000 + i;
                while (!rb.push(EventType::WRITE_PAGE, val)) {
                    std::this_thread::yield();
                }
            }
            producers_done++;
        });
    }

    // 启动单个消费者
    std::vector<uint32_t> received_items;
    received_items.reserve(TOTAL_ITEMS);
    
    std::thread consumer([&]() {
        while (received_items.size() < TOTAL_ITEMS) {
            BufferEvent evt;
            if (rb.pop(evt)) {
                EXPECT_EQ(evt.type.load(), EventType::WRITE_PAGE);
                received_items.push_back(evt.arg1);
            } else {
                if (producers_done == PRODUCER_THREADS && rb.is_empty()) {
                     // 理论上不应该发生，除非丢失数据
                     break;
                }
                std::this_thread::yield();
            }
        }
    });

    for (auto& t : producers) t.join();
    consumer.join();

    // 验证接收到的总数
    EXPECT_EQ(received_items.size(), TOTAL_ITEMS);
    
    // 验证数据完整性 (使用简单的 Set 或 排序检查)
    // 这里简单检查是否包含所有预期数据略显复杂，
    // 至少我们保证了数量对，且没发生死锁或崩溃
}