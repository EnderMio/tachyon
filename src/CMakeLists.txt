# ------------------------------------------
# 1. 核心逻辑库 (Static Library)
#    包含：内存池、S3客户端、环形队列
# ------------------------------------------
file(GLOB_RECURSE CORE_SOURCES "core/*.cpp")

add_library(tachyon_core STATIC ${CORE_SOURCES})

# 包含路径配置
target_include_directories(tachyon_core PUBLIC 
    $<BUILD_INTERFACE:${CMAKE_SOURCE_DIR}/include>
    $<BUILD_INTERFACE:${CMAKE_SOURCE_DIR}/src>
    $<INSTALL_INTERFACE:include>
)

# 链接 AWS SDK
#target_link_libraries(tachyon_core PUBLIC AWS::aws-cpp-sdk-s3 AWS::aws-cpp-sdk-transfer)

# ------------------------------------------
# 2. 拦截层库 (Shared Library / LD_PRELOAD)
#    包含：dlsym 钩子, fopencookie
# ------------------------------------------
add_library(tachyon_shim SHARED shim/shim.cpp core/config.cpp)

target_include_directories(tachyon_shim PRIVATE 
    ${CMAKE_SOURCE_DIR}/src
)

# 链接核心库与动态链接库 (dl)
target_link_libraries(tachyon_shim PRIVATE tachyon_core ${CMAKE_DL_LIBS})

# 这里的定义是为了确保 shim 知道它正在被编译
target_compile_definitions(tachyon_shim PRIVATE TACHYON_BUILD_SHIM)

# ------------------------------------------
# 3. 布局测试工具
# ------------------------------------------
add_executable(test_layout tests/test_layout.cpp)

# 包含路径
target_include_directories(test_layout PRIVATE ${CMAKE_SOURCE_DIR}/src)

# 链接核心库 (静态链接) 和 实时库 (librt)
target_link_libraries(test_layout PRIVATE tachyon_core ${CMAKE_DL_LIBS})