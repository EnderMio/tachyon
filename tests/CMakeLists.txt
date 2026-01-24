# 开启测试功能
enable_testing()

# =========================================================
# 1. 标准单元测试 (Unit Tests with GTest)
#    针对公开 API 的测试，通常只 include include/ 下的头文件
# =========================================================
add_executable(unit_tests 
    unit/test_memory_pool.cpp 
    unit/test_ring_buffer.cpp
)

# 链接核心库和 GTest
target_link_libraries(unit_tests PRIVATE 
    tachyon_core 
    GTest::gtest_main
)

# 自动发现 GTest 测试用例
include(GoogleTest)
gtest_discover_tests(unit_tests)

# =========================================================
# 2. 内部白盒测试 (Internal Integration Tests)
#    针对 src/core/ 下私有实现的测试 (Day 5 & 6 的产物)
# =========================================================

# --- Test 1: 内存布局验证 (test_layout) ---
add_executable(test_layout internal/test_layout.cpp)

# 链接核心库和系统动态库 (dl/rt)
target_link_libraries(test_layout PRIVATE tachyon_core ${CMAKE_DL_LIBS})

# 【关键魔法】
# 显式添加 src 目录到包含路径。
# 这样 test_layout.cpp 里的 #include "core/layout.hpp" 才能生效。
target_include_directories(test_layout PRIVATE ${CMAKE_SOURCE_DIR}/src)


# --- Test 2: 分配器逻辑验证 (test_alloc) ---
add_executable(test_alloc internal/test_alloc.cpp)

target_link_libraries(test_alloc PRIVATE tachyon_core ${CMAKE_DL_LIBS})

# 同样给予访问 src 私有头文件的权限
target_include_directories(test_alloc PRIVATE ${CMAKE_SOURCE_DIR}/src)

# =========================================================
# 3. 注册测试命令 (CTest Integration)
#    让你能在 build 目录下直接运行 `ctest` 或 `make test`
# =========================================================

# 为这些独立的可执行文件注册测试名称
add_test(NAME Internal.LayoutCheck COMMAND test_layout)
add_test(NAME Internal.AllocatorCheck COMMAND test_alloc)

# --- Test 3: 并发压力测试 (test_concurrency) ---
add_executable(test_concurrency internal/test_concurrency.cpp)
target_link_libraries(test_concurrency PRIVATE tachyon_core ${CMAKE_DL_LIBS})
target_include_directories(test_concurrency PRIVATE ${CMAKE_SOURCE_DIR}/src)

add_test(NAME Internal.ConcurrencyCheck COMMAND test_concurrency)