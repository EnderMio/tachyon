cmake_minimum_required(VERSION 3.15)
project(Tachyon VERSION 1.0.0 LANGUAGES CXX C)

# ==========================================
# 1. 全局配置
# ==========================================
set(CMAKE_CXX_STANDARD 20) # 或 20，取决于你是否想用 Concepts
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_EXPORT_COMPILE_COMMANDS ON) # 生成 compile_commands.json 供 IDE 使用

# Quant 风格：开启高等级警告，视警告为错误
if(MSVC)
    add_compile_options(/W4 /WX)
else()
    add_compile_options(-Wall -Wextra -Wpedantic -Werror)
endif()

# ==========================================
# 2. 依赖管理
# ==========================================
# 寻找 AWS SDK
find_package(ZLIB REQUIRED)
find_package(AWSSDK REQUIRED COMPONENTS s3 transfer)

# 引入 GTest (建议使用 FetchContent 自动下载，保持环境一致性)
include(FetchContent)
FetchContent_Declare(
  googletest
  URL https://github.com/google/googletest/archive/refs/heads/main.zip
  DOWNLOAD_EXTRACT_TIMESTAMP TRUE
)
# For ease of use
set(gtest_force_shared_crt ON CACHE BOOL "" FORCE)
FetchContent_MakeAvailable(googletest)

enable_testing()
option(TACHYON_ENABLE_S3_TESTS "Enable S3 integration script tests" OFF)

# ==========================================
# 3. 子目录包含
# ==========================================
add_subdirectory(src)
add_subdirectory(tests)
# add_subdirectory(benchmarks) # 后续开启

find_program(CLOC_PROGRAM cloc)

if(CLOC_PROGRAM)
    add_custom_target(stats
        COMMAND ${CLOC_PROGRAM} ${CMAKE_CURRENT_SOURCE_DIR} 
                --exclude-dir=build,cmake-build-debug,docs,.worktrees,.centaur,.centaur_prompts,.git,tmp,"tests/benchmarks/runs"
                --not-match-f="CMakeLists.txt"
        WORKING_DIRECTORY ${CMAKE_CURRENT_SOURCE_DIR}
        COMMENT "Counting lines of code..."
    )
endif()

set(CMAKE_CXX_FLAGS_DEBUG "${CMAKE_CXX_FLAGS_DEBUG} -fsanitize=address -g")
set(CMAKE_C_FLAGS_DEBUG "${CMAKE_C_FLAGS_DEBUG} -fsanitize=address -g")
set(CMAKE_EXE_LINKER_FLAGS_DEBUG "${CMAKE_EXE_LINKER_FLAGS_DEBUG} -fsanitize=address")
set(CMAKE_SHARED_LINKER_FLAGS_DEBUG "${CMAKE_SHARED_LINKER_FLAGS_DEBUG} -fsanitize=address")
