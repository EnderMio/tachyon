#include <gtest/gtest.h>

// 这是一个占位测试，永远通过
// 用于验证 GTest 框架是否正确链接
TEST(MemoryPoolTest, BasicAssertion) {
    EXPECT_EQ(1 + 1, 2);
    EXPECT_TRUE(true);
}