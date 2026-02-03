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
    EXPECT_EQ(rb.head.load(), 0);
    EXPECT_EQ(rb.tail.load(), 0);
}

// 2. 测试基本的 Push 和 Pop
TEST_F(RingBufferTest, BasicPushPop) {
    // Push 一个事件
    EXPECT_TRUE(rb.push(EventType::WRITE_PAGE, 100));
    EXPECT_FALSE(rb.is_empty());
    
    // Pop 出来并验证
    BufferEvent event;
    EXPECT_TRUE(rb.pop(event));
    EXPECT_EQ(event.type, EventType::WRITE_PAGE);
    EXPECT_EQ(event.page_offset, 100);
    
    // 再次变空
    EXPECT_TRUE(rb.is_empty());
}

// 3. 测试队列满状态 (Full State)
TEST_F(RingBufferTest, BufferFull) {
    // RingBuffer 实际上只能存储 CAPACITY - 1 个元素
    // 因为 Head == Tail 代表空，(Head + 1) % Cap == Tail 代表满
    for (size_t i = 0; i < TEST_CAPACITY - 1; ++i) {
        EXPECT_TRUE(rb.push(EventType::WRITE_PAGE, static_cast<uint32_t>(i)));
    }

    EXPECT_TRUE(rb.is_full());
    
    // 再推入应该失败
    EXPECT_FALSE(rb.push(EventType::FILE_CLOSE, 999));

    // 弹出一个
    BufferEvent evt;
    EXPECT_TRUE(rb.pop(evt));
    EXPECT_FALSE(rb.is_full());
    EXPECT_EQ(evt.page_offset, 0);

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
    EXPECT_EQ(evt.page_offset, 1);
    
    rb.pop(evt);
    EXPECT_EQ(evt.page_offset, 2);
    
    rb.pop(evt);
    EXPECT_EQ(evt.page_offset, 3);
}

// 5. 测试环形回绕 (Wrap Around)
TEST_F(RingBufferTest, WrapAround) {
    // 填满再清空多次，确保 head/tail 指针正确回绕
    // 运行次数超过 CAPACITY，强制指针溢出回绕
    int cycles = TEST_CAPACITY * 3; 
    
    for (int i = 0; i < cycles; ++i) {
        EXPECT_TRUE(rb.push(EventType::WRITE_PAGE, i));
        
        BufferEvent evt;
        EXPECT_TRUE(rb.pop(evt));
        EXPECT_EQ(evt.page_offset, i);
    }
    
    EXPECT_TRUE(rb.is_empty());
}

// 6. SPSC 并发压力测试
// 模拟一个生产者线程和一个消费者线程同时操作
TEST_F(RingBufferTest, ConcurrentSPSC) {
    const int ITEM_COUNT = 100000;
    std::atomic<bool> producer_done{false};

    // 生产者线程
    std::thread producer([&]() {
        for (int i = 0; i < ITEM_COUNT; ++i) {
            // 忙等待直到推入成功
            while (!rb.push(EventType::WRITE_PAGE, i)) {
                std::this_thread::yield();
            }
        }
        producer_done = true;
    });

    // 消费者线程
    std::thread consumer([&]() {
        int received_count = 0;
        int last_val = -1;
        
        while (received_count < ITEM_COUNT) {
            BufferEvent evt;
            if (rb.pop(evt)) {
                EXPECT_EQ(evt.type, EventType::WRITE_PAGE);
                // 验证顺序严格递增
                EXPECT_EQ(evt.page_offset, last_val + 1);
                last_val = evt.page_offset;
                received_count++;
            } else {
                // 如果队列空，且生产者还没结束，则让出时间片等待
                if (!producer_done) {
                    std::this_thread::yield();
                }
            }
        }
    });

    if (producer.joinable()) producer.join();
    if (consumer.joinable()) consumer.join();
}