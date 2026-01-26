# =========================================================
# Tachyon 测试子项目配置
# =========================================================

# 引入 GoogleTest 发现功能
include(GoogleTest)

# =========================================================
# 1. 标准单元测试 (Unit Tests)
#    针对外部接口，整合多个测试文件到一个二进制程序中
# =========================================================
add_executable(unit_tests 
    unit/test_memory_pool.cpp 
    unit/test_ring_buffer.cpp
)

target_link_libraries(unit_tests PRIVATE 
    tachyon_core 
    GTest::gtest_main
)

# 单元测试也应该能看到 src，以便某些内联工具类的使用
target_include_directories(unit_tests PRIVATE ${CMAKE_SOURCE_DIR}/src)

# 自动扫描并注册测试用例
gtest_discover_tests(unit_tests)


# =========================================================
# 2. 内部白盒测试 (Internal Tests) 助手宏
#    用于快速创建针对 src/core/ 私有实现的测试
# =========================================================
function(tachyon_add_internal_test target_name source_file)
    add_executable(${target_name} ${source_file})
    
    # 链接逻辑：核心库 + GTest + 系统动态链接库
    target_link_libraries(${target_name} PRIVATE 
        tachyon_core 
        GTest::gtest_main 
        ${CMAKE_DL_LIBS}
    )
    
    # 赋予访问 src/ 私有头文件的权限
    target_include_directories(${target_name} PRIVATE ${CMAKE_SOURCE_DIR}/src)
    
    # 自动注册到 CTest
    gtest_discover_tests(${target_name})
endfunction()


# =========================================================
# 3. 注册各个内部测试用例
# =========================================================

# 内存布局验证
tachyon_add_internal_test(test_layout internal/test_layout.cpp)

# 分配器逻辑验证
tachyon_add_internal_test(test_alloc internal/test_alloc.cpp)

# 并发压力测试
tachyon_add_internal_test(test_concurrency internal/test_concurrency.cpp)

# 共享内存基础验证 (补齐你 tests/internal 目录下的文件)
if(EXISTS "${CMAKE_CURRENT_SOURCE_DIR}/internal/test_shm.cpp")
    tachyon_add_internal_test(test_shm internal/test_shm.cpp)
endif()

# =========================================================
# 4. 集成测试 (Integration Tests) - 预留
# =========================================================
# 如果以后有跨进程的集成测试，可以在这里添加