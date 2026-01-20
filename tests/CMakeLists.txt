enable_testing()

add_executable(unit_tests unit/test_memory_pool.cpp unit/test_ring_buffer.cpp)

# 关键：测试只链接核心逻辑，不链接 shim.so
target_link_libraries(unit_tests PRIVATE 
    tachyon_core 
    GTest::gtest_main
)

include(GoogleTest)
gtest_discover_tests(unit_tests)