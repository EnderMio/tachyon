# [src/CMakeLists.txt]

# ==========================================
# 0. 全局依赖查找 (提到最前面)
# ==========================================
# 查找 Zstd 库 (OpenSSL 静态库的底层依赖)
find_library(ZSTD_LIB zstd)
if(NOT ZSTD_LIB)
    message(STATUS "Zstd library not found via find_library, using manual flag")
    set(ZSTD_LIB -lzstd)
else()
    message(STATUS "Found Zstd: ${ZSTD_LIB}")
endif()

# ------------------------------------------
# 1. 核心逻辑库 (Static Library)
# ------------------------------------------
file(GLOB_RECURSE CORE_SOURCES CONFIGURE_DEPENDS "core/*.cpp")

add_library(tachyon_core STATIC ${CORE_SOURCES})

set_target_properties(tachyon_core PROPERTIES
    POSITION_INDEPENDENT_CODE ON
)

target_include_directories(tachyon_core PUBLIC 
    $<BUILD_INTERFACE:${CMAKE_SOURCE_DIR}/include>
    $<BUILD_INTERFACE:${CMAKE_SOURCE_DIR}/src>
    $<INSTALL_INTERFACE:include>
)

# 【关键修改】将 Zstd 作为 PUBLIC 依赖加入这里
# 这样任何链接 tachyon_core 的目标 (Worker, Shim, Test) 都会自动获得 Zstd
target_link_libraries(tachyon_core PUBLIC 
    aws-cpp-sdk-s3 
    aws-cpp-sdk-transfer
    ${ZSTD_LIB} 
)

# ------------------------------------------
# 2. 拦截层库 (Shared Library / LD_PRELOAD)
# ------------------------------------------
add_library(tachyon_shim SHARED shim/shim.cpp core/config.cpp)

target_include_directories(tachyon_shim PRIVATE 
    ${CMAKE_SOURCE_DIR}/src
)

target_link_libraries(tachyon_shim PRIVATE tachyon_core ${CMAKE_DL_LIBS})

target_compile_definitions(tachyon_shim PRIVATE TACHYON_BUILD_SHIM)

# ==========================================
# 3. S3 异步上传 Worker
# ==========================================
add_executable(
    tachyon_worker
    worker/active_mpu_runtime.cpp
    worker/background_task_pool.cpp
    worker/cache_pressure_policy.cpp
    worker/closeout_dispatch.cpp
    worker/closeout_policy.cpp
    worker/page_cache_state.cpp
    worker/page_stream.cpp
    worker/pressure_rescue.cpp
    worker/shm_only_sync_event.cpp
    worker/s3_worker.cpp
    worker/active_mpu_policy.cpp
    worker/immutable_extent_catalog.cpp
    worker/local_durable_closeout_wait.cpp
    worker/local_durable_stage.cpp
    worker/local_durable_small_file.cpp
    worker/manifest_publication_runtime.cpp
    worker/manifest_journal.cpp
    worker/manifest_range_materialization.cpp
    worker/mpu_finalize.cpp
    worker/mpu_part_upload.cpp
    worker/pressure_authority.cpp
    worker/remote_closeout.cpp
    worker/runtime_mechanism_snapshot.cpp
    worker/runtime_mechanism_telemetry.cpp
    worker/s3_read_miss.cpp
    worker/shared_memory_owner.cpp
    worker/startup_recovery.cpp
    worker/upload_pipeline.cpp
    worker/upload_telemetry.cpp
    worker/wal_reference_registry.cpp
    worker/worker_file_locking.cpp
    worker/worker_main.cpp
    worker/worker_runtime_tuning.cpp
    core/config.cpp
)

target_link_libraries(tachyon_worker PRIVATE 
    tachyon_core 
    aws-cpp-sdk-core
    ${CMAKE_DL_LIBS}
)

target_include_directories(tachyon_worker PRIVATE ${CMAKE_SOURCE_DIR}/src)

# ==========================================
# 4. 运维工具
# ==========================================
add_executable(
    tachyon_recover
    tools/tachyon_recover.cpp
    worker/immutable_extent_catalog.cpp
    worker/manifest_publication_runtime.cpp
    worker/manifest_journal.cpp
    worker/runtime_mechanism_telemetry.cpp
    worker/wal_reference_registry.cpp
    core/config.cpp
)

target_link_libraries(tachyon_recover PRIVATE 
    tachyon_core 
    aws-cpp-sdk-core
    ${CMAKE_DL_LIBS}
)

target_include_directories(tachyon_recover PRIVATE ${CMAKE_SOURCE_DIR}/src)

add_executable(tachyon_crc_tamper tools/tachyon_crc_tamper.cpp core/config.cpp)

target_link_libraries(tachyon_crc_tamper PRIVATE
    tachyon_core
    ${CMAKE_DL_LIBS}
)

target_include_directories(tachyon_crc_tamper PRIVATE ${CMAKE_SOURCE_DIR}/src)
