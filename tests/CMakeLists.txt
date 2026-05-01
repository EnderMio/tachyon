# =========================================================
# Tachyon 测试子项目配置
# =========================================================

# 开启测试功能
enable_testing()
include(GoogleTest)
find_package(PkgConfig REQUIRED)

set(TACHYON_LOCAL_CFITSIO_PREFIX "${CMAKE_SOURCE_DIR}/.deps/cfitsio-install")
set(TACHYON_LOCAL_CFITSIO_PKGCONFIG_DIR "")
set(TACHYON_LOCAL_CFITSIO_INCLUDE_DIR "")
set(TACHYON_CFITSIO_TARGET "")

if(EXISTS "${TACHYON_LOCAL_CFITSIO_PREFIX}/include/fitsio.h")
    set(TACHYON_LOCAL_CFITSIO_INCLUDE_DIR "${TACHYON_LOCAL_CFITSIO_PREFIX}/include")
endif()

find_library(
    TACHYON_LOCAL_CFITSIO_LIBRARY
    NAMES cfitsio
    PATHS
        "${TACHYON_LOCAL_CFITSIO_PREFIX}/lib"
        "${TACHYON_LOCAL_CFITSIO_PREFIX}/lib64"
    NO_DEFAULT_PATH
)

if(EXISTS "${TACHYON_LOCAL_CFITSIO_PREFIX}/lib/pkgconfig/cfitsio.pc")
    set(TACHYON_LOCAL_CFITSIO_PKGCONFIG_DIR "${TACHYON_LOCAL_CFITSIO_PREFIX}/lib/pkgconfig")
elseif(EXISTS "${TACHYON_LOCAL_CFITSIO_PREFIX}/lib64/pkgconfig/cfitsio.pc")
    set(TACHYON_LOCAL_CFITSIO_PKGCONFIG_DIR "${TACHYON_LOCAL_CFITSIO_PREFIX}/lib64/pkgconfig")
endif()

if(TACHYON_LOCAL_CFITSIO_INCLUDE_DIR AND TACHYON_LOCAL_CFITSIO_LIBRARY)
    add_library(tachyon_repo_local_cfitsio INTERFACE)
    target_include_directories(tachyon_repo_local_cfitsio INTERFACE
        "${TACHYON_LOCAL_CFITSIO_INCLUDE_DIR}"
    )
    target_link_libraries(tachyon_repo_local_cfitsio INTERFACE
        "${TACHYON_LOCAL_CFITSIO_LIBRARY}"
    )
    set(TACHYON_HAVE_CFITSIO ON)
    set(TACHYON_CFITSIO_TARGET tachyon_repo_local_cfitsio)
    message(STATUS "CFITSIO found via repo-local prefix; enabling CFITSIO integration targets")
else()
    if(TACHYON_LOCAL_CFITSIO_PKGCONFIG_DIR)
        if(DEFINED ENV{PKG_CONFIG_PATH} AND NOT "$ENV{PKG_CONFIG_PATH}" STREQUAL "")
            set(ENV{PKG_CONFIG_PATH}
                "${TACHYON_LOCAL_CFITSIO_PKGCONFIG_DIR}:$ENV{PKG_CONFIG_PATH}")
        else()
            set(ENV{PKG_CONFIG_PATH} "${TACHYON_LOCAL_CFITSIO_PKGCONFIG_DIR}")
        endif()
    endif()

    pkg_check_modules(CFITSIO QUIET IMPORTED_TARGET cfitsio)
    set(TACHYON_HAVE_CFITSIO ${CFITSIO_FOUND})
    if(TACHYON_HAVE_CFITSIO)
        set(TACHYON_CFITSIO_TARGET PkgConfig::CFITSIO)
        message(STATUS "CFITSIO found via pkg-config; enabling CFITSIO integration targets")
    else()
        message(WARNING "CFITSIO not found; skipping CFITSIO integration targets (demo_cfitsio, fits_real_world_bench)")
    endif()
endif()

# =========================================================
# 1. 标准单元测试 (Unit Tests - 使用 GoogleTest)
#    这些测试文件里包含 TEST() 宏，没有 main 函数
# =========================================================
add_executable(unit_tests 
    unit/test_memory_pool.cpp 
    unit/test_ring_buffer.cpp
)

target_link_libraries(unit_tests PRIVATE 
    tachyon_core 
    GTest::gtest_main
)

target_include_directories(unit_tests PRIVATE ${CMAKE_SOURCE_DIR}/src)

# GTest 专属命令：自动发现测试用例
gtest_discover_tests(unit_tests)


# =========================================================
# 2. 内部白盒测试 (Internal Tests - 独立可执行程序)
#    这些是你手写的带 main() 的程序，使用 assert 验证
# =========================================================

# 定义一个宏来简化 standalone 测试的添加
# 参数：target_name (可执行文件名), source_file (源文件)
function(tachyon_add_standalone_test target_name source_file)
    add_executable(${target_name} ${source_file})
    
    # 链接核心库 + 系统库 (dl/rt)
    # 注意：这里不需要链接 GTest::gtest_main，因为它们有自己的 main()
    target_link_libraries(${target_name} PRIVATE 
        tachyon_core 
        ${CMAKE_DL_LIBS}
    )
    
    # 赋予访问 src/ 私有头文件的权限
    target_include_directories(${target_name} PRIVATE ${CMAKE_SOURCE_DIR}/src)
    
    # 【关键修改】使用 add_test 而不是 gtest_discover_tests
    # 这只是告诉 CTest："运行这个命令，如果返回 0 就算 Pass"
    add_test(NAME ${target_name} COMMAND ${target_name})
endfunction()

function(tachyon_add_standalone_binary target_name source_file)
    add_executable(${target_name} ${source_file})
    target_link_libraries(${target_name} PRIVATE
        tachyon_core
        ${CMAKE_DL_LIBS}
    )
    target_include_directories(${target_name} PRIVATE ${CMAKE_SOURCE_DIR}/src)
endfunction()

# ---------------------------------------------------------
# 注册独立测试用例
# ---------------------------------------------------------

# 内存布局验证
tachyon_add_standalone_test(test_layout internal/test_layout.cpp)

# Manifest-generation ABI / event contract validation
tachyon_add_standalone_test(test_manifest_layout internal/test_manifest_layout.cpp)

# 分配器逻辑验证
tachyon_add_standalone_test(test_alloc internal/test_alloc.cpp)

tachyon_add_standalone_test(test_config_s3_endpoint_guard internal/test_config_s3_endpoint_guard.cpp)
tachyon_add_standalone_test(test_config_experimental_lanes internal/test_config_experimental_lanes.cpp)

add_executable(test_background_task_pool
    internal/test_background_task_pool.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/background_task_pool.cpp
)
target_link_libraries(test_background_task_pool PRIVATE
    tachyon_core
    ${CMAKE_DL_LIBS}
)
target_include_directories(test_background_task_pool PRIVATE ${CMAKE_SOURCE_DIR}/src)
add_test(NAME test_background_task_pool COMMAND test_background_task_pool)

# 并发压力测试
tachyon_add_standalone_test(test_concurrency internal/test_concurrency.cpp)

# FSYNC ACK 串行化模型验证
tachyon_add_standalone_test(test_fsync_ack_serialization internal/test_fsync_ack_serialization.cpp)

# Crash-recovery stale FSYNC barrier 回归
tachyon_add_standalone_test(test_sync_barrier_recovery internal/test_sync_barrier_recovery.cpp)

add_executable(test_shm_only_publish_result_ack
    internal/test_shm_only_publish_result_ack.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/shm_only_sync_event.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/shared_memory_owner.cpp
)
target_link_libraries(test_shm_only_publish_result_ack PRIVATE
    tachyon_core
    ${CMAKE_DL_LIBS}
)
target_include_directories(test_shm_only_publish_result_ack PRIVATE ${CMAKE_SOURCE_DIR}/src)
add_test(NAME test_shm_only_publish_result_ack COMMAND test_shm_only_publish_result_ack)

add_executable(test_worker_session_lifecycle
    internal/test_worker_session_lifecycle.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/shared_memory_owner.cpp
)
target_link_libraries(test_worker_session_lifecycle PRIVATE
    tachyon_core
    ${CMAKE_DL_LIBS}
)
target_include_directories(test_worker_session_lifecycle PRIVATE ${CMAKE_SOURCE_DIR}/src)
add_test(NAME test_worker_session_lifecycle COMMAND test_worker_session_lifecycle)

add_executable(test_manifest_barrier_ack
    internal/test_manifest_barrier_ack.cpp
)
target_link_libraries(test_manifest_barrier_ack PRIVATE
    tachyon_core
    ${CMAKE_DL_LIBS}
    tachyon_shim
)
target_include_directories(test_manifest_barrier_ack PRIVATE ${CMAKE_SOURCE_DIR}/src)
add_test(NAME test_manifest_barrier_ack COMMAND test_manifest_barrier_ack)

add_executable(test_local_wal_fsync
    internal/test_local_wal_fsync.cpp
)
target_link_libraries(test_local_wal_fsync PRIVATE
    tachyon_core
    ${CMAKE_DL_LIBS}
    tachyon_shim
)
target_include_directories(test_local_wal_fsync PRIVATE ${CMAKE_SOURCE_DIR}/src)
add_test(NAME test_local_wal_fsync COMMAND test_local_wal_fsync)
set_tests_properties(test_local_wal_fsync PROPERTIES
    ENVIRONMENT "TACHYON_PERSISTENCE_MODE=full;S3_ENDPOINT=http://127.0.0.1:4566;S3_ACCESS_KEY=test;S3_SECRET_KEY=test"
)

add_executable(test_manifest_journal_recovery
    internal/test_manifest_journal_recovery.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/immutable_extent_catalog.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/manifest_journal.cpp
)
target_link_libraries(test_manifest_journal_recovery PRIVATE
    tachyon_core
    ${CMAKE_DL_LIBS}
)
target_include_directories(test_manifest_journal_recovery PRIVATE ${CMAKE_SOURCE_DIR}/src)
add_test(NAME test_manifest_journal_recovery COMMAND test_manifest_journal_recovery)

add_executable(test_local_wal
    internal/test_local_wal.cpp
)
target_link_libraries(test_local_wal PRIVATE
    tachyon_core
    ${CMAKE_DL_LIBS}
)
target_include_directories(test_local_wal PRIVATE ${CMAKE_SOURCE_DIR}/src)
add_test(NAME test_local_wal COMMAND test_local_wal)

add_executable(test_local_wal_recover
    internal/test_local_wal_recover.cpp
)
target_link_libraries(test_local_wal_recover PRIVATE
    tachyon_core
    ${CMAKE_DL_LIBS}
)
target_include_directories(test_local_wal_recover PRIVATE ${CMAKE_SOURCE_DIR}/src)
add_test(NAME test_local_wal_recover COMMAND test_local_wal_recover)

add_executable(test_wal_reference_registry
    internal/test_wal_reference_registry.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/wal_reference_registry.cpp
)
target_link_libraries(test_wal_reference_registry PRIVATE
    tachyon_core
    ${CMAKE_DL_LIBS}
)
target_include_directories(test_wal_reference_registry PRIVATE ${CMAKE_SOURCE_DIR}/src)
add_test(NAME test_wal_reference_registry COMMAND test_wal_reference_registry)

add_executable(test_active_mpu_policy
    internal/test_active_mpu_policy.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/active_mpu_policy.cpp
)
target_link_libraries(test_active_mpu_policy PRIVATE
    tachyon_core
    ${CMAKE_DL_LIBS}
)
target_include_directories(test_active_mpu_policy PRIVATE ${CMAKE_SOURCE_DIR}/src)
add_test(NAME test_active_mpu_policy COMMAND test_active_mpu_policy)

tachyon_add_standalone_test(test_pressure_authority_state_machine internal/test_pressure_authority_state_machine.cpp)

add_executable(test_pressure_reclaim_ledger
    internal/test_pressure_reclaim_ledger.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/active_mpu_policy.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/immutable_extent_catalog.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/manifest_journal.cpp
)
target_link_libraries(test_pressure_reclaim_ledger PRIVATE
    tachyon_core
    ${CMAKE_DL_LIBS}
)
target_include_directories(test_pressure_reclaim_ledger PRIVATE ${CMAKE_SOURCE_DIR}/src)
add_test(NAME test_pressure_reclaim_ledger COMMAND test_pressure_reclaim_ledger)

add_executable(test_pressure_authority_integration
    internal/test_pressure_authority_integration.cpp
)
target_link_libraries(test_pressure_authority_integration PRIVATE
    tachyon_core
    ${CMAKE_DL_LIBS}
    tachyon_shim
)
target_include_directories(test_pressure_authority_integration PRIVATE ${CMAKE_SOURCE_DIR}/src)
add_test(NAME test_pressure_authority_integration COMMAND test_pressure_authority_integration)

add_executable(test_pressure_evict_telemetry
    internal/test_pressure_evict_telemetry.cpp
    internal/worker_test_support_globals.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/active_mpu_runtime.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/background_task_pool.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/immutable_extent_catalog.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/manifest_publication_runtime.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/manifest_journal.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/page_cache_state.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/pressure_authority.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/runtime_mechanism_snapshot.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/runtime_mechanism_telemetry.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/shared_memory_owner.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/wal_reference_registry.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/worker_runtime_tuning.cpp
)
target_link_libraries(test_pressure_evict_telemetry PRIVATE
    tachyon_core
    aws-cpp-sdk-core
    ${CMAKE_DL_LIBS}
)
target_include_directories(test_pressure_evict_telemetry PRIVATE ${CMAKE_SOURCE_DIR}/src)
add_test(NAME test_pressure_evict_telemetry COMMAND test_pressure_evict_telemetry)

add_executable(test_runtime_mechanism_telemetry
    internal/test_runtime_mechanism_telemetry.cpp
    internal/worker_test_support_globals.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/runtime_mechanism_telemetry.cpp
)
target_link_libraries(test_runtime_mechanism_telemetry PRIVATE
    tachyon_core
    aws-cpp-sdk-core
    ${CMAKE_DL_LIBS}
)
target_include_directories(test_runtime_mechanism_telemetry PRIVATE ${CMAKE_SOURCE_DIR}/src)
add_test(NAME test_runtime_mechanism_telemetry COMMAND test_runtime_mechanism_telemetry)

add_executable(test_shim_pressure_outcome
    internal/test_shim_pressure_outcome.cpp
)
target_link_libraries(test_shim_pressure_outcome PRIVATE
    tachyon_core
    ${CMAKE_DL_LIBS}
    tachyon_shim
)
target_include_directories(test_shim_pressure_outcome PRIVATE ${CMAKE_SOURCE_DIR}/src)
add_test(NAME test_shim_pressure_outcome COMMAND test_shim_pressure_outcome)

add_executable(test_shim_posix_probe
    internal/test_shim_posix_probe.cpp
)
target_link_libraries(test_shim_posix_probe PRIVATE
    tachyon_core
    ${CMAKE_DL_LIBS}
    tachyon_shim
)
target_include_directories(test_shim_posix_probe PRIVATE ${CMAKE_SOURCE_DIR}/src)
add_test(NAME test_shim_posix_probe COMMAND test_shim_posix_probe)

add_executable(test_immutable_extent_staging
    internal/test_immutable_extent_staging.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/immutable_extent_catalog.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/manifest_journal.cpp
)
target_link_libraries(test_immutable_extent_staging PRIVATE
    tachyon_core
    ${CMAKE_DL_LIBS}
)
target_include_directories(test_immutable_extent_staging PRIVATE ${CMAKE_SOURCE_DIR}/src)
add_test(NAME test_immutable_extent_staging COMMAND test_immutable_extent_staging)

add_executable(test_manifest_publish
    internal/test_manifest_publish.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/immutable_extent_catalog.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/manifest_publication_runtime.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/manifest_journal.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/runtime_mechanism_telemetry.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/wal_reference_registry.cpp
)
target_link_libraries(test_manifest_publish PRIVATE
    tachyon_core
    ${CMAKE_DL_LIBS}
)
target_include_directories(test_manifest_publish PRIVATE ${CMAKE_SOURCE_DIR}/src)
add_test(NAME test_manifest_publish COMMAND test_manifest_publish)

add_executable(test_remote_closeout_state
    internal/test_remote_closeout_state.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/background_task_pool.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/immutable_extent_catalog.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/manifest_publication_runtime.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/manifest_journal.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/runtime_mechanism_telemetry.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/wal_reference_registry.cpp
)
target_link_libraries(test_remote_closeout_state PRIVATE
    tachyon_core
    ${CMAKE_DL_LIBS}
)
target_include_directories(test_remote_closeout_state PRIVATE ${CMAKE_SOURCE_DIR}/src)
add_test(NAME test_remote_closeout_state COMMAND test_remote_closeout_state)

add_executable(test_overlay_read_visibility
    internal/test_overlay_read_visibility.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/immutable_extent_catalog.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/manifest_journal.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/manifest_range_materialization.cpp
)
target_link_libraries(test_overlay_read_visibility PRIVATE
    tachyon_core
    ${CMAKE_DL_LIBS}
)
target_include_directories(test_overlay_read_visibility PRIVATE ${CMAKE_SOURCE_DIR}/src)
add_test(NAME test_overlay_read_visibility COMMAND test_overlay_read_visibility)

add_executable(test_local_durable_state
    internal/test_local_durable_state.cpp
    internal/worker_test_support_globals.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/background_task_pool.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/immutable_extent_catalog.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/local_durable_stage.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/local_durable_small_file.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/manifest_publication_runtime.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/manifest_journal.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/page_cache_state.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/runtime_mechanism_snapshot.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/runtime_mechanism_telemetry.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/shared_memory_owner.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/wal_reference_registry.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/worker_runtime_tuning.cpp
)
target_link_libraries(test_local_durable_state PRIVATE
    tachyon_core
    tachyon_shim
    ${CMAKE_DL_LIBS}
)
target_include_directories(test_local_durable_state PRIVATE ${CMAKE_SOURCE_DIR}/src)
add_test(NAME test_local_durable_state COMMAND test_local_durable_state)

add_executable(test_closeout_local_durable_wait
    internal/test_closeout_local_durable_wait.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/background_task_pool.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/local_durable_closeout_wait.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/page_cache_state.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/shared_memory_owner.cpp
)
target_link_libraries(test_closeout_local_durable_wait PRIVATE
    tachyon_core
    ${CMAKE_DL_LIBS}
)
target_include_directories(test_closeout_local_durable_wait PRIVATE ${CMAKE_SOURCE_DIR}/src)
add_test(NAME test_closeout_local_durable_wait COMMAND test_closeout_local_durable_wait)

add_executable(test_closeout_policy
    internal/test_closeout_policy.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/closeout_policy.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/page_cache_state.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/shared_memory_owner.cpp
)
target_link_libraries(test_closeout_policy PRIVATE
    tachyon_core
    ${CMAKE_DL_LIBS}
)
target_include_directories(test_closeout_policy PRIVATE ${CMAKE_SOURCE_DIR}/src)
add_test(NAME test_closeout_policy COMMAND test_closeout_policy)

add_executable(test_closeout_dispatch_local_durable
    internal/test_closeout_dispatch_local_durable.cpp
    internal/worker_test_support_globals.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/background_task_pool.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/closeout_dispatch.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/closeout_policy.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/immutable_extent_catalog.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/local_durable_closeout_wait.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/local_durable_stage.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/manifest_publication_runtime.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/manifest_journal.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/page_cache_state.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/runtime_mechanism_snapshot.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/runtime_mechanism_telemetry.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/shared_memory_owner.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/wal_reference_registry.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/worker_runtime_tuning.cpp
)
target_link_libraries(test_closeout_dispatch_local_durable PRIVATE
    tachyon_core
    aws-cpp-sdk-core
    ${CMAKE_DL_LIBS}
)
target_include_directories(test_closeout_dispatch_local_durable PRIVATE ${CMAKE_SOURCE_DIR}/src)
add_test(NAME test_closeout_dispatch_local_durable COMMAND test_closeout_dispatch_local_durable)

add_executable(test_upload_pipeline_local_durable_schedule
    internal/test_upload_pipeline_local_durable_schedule.cpp
    internal/worker_test_support_globals.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/active_mpu_policy.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/active_mpu_runtime.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/background_task_pool.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/cache_pressure_policy.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/immutable_extent_catalog.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/local_durable_small_file.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/manifest_publication_runtime.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/manifest_journal.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/mpu_finalize.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/mpu_part_upload.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/page_cache_state.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/page_stream.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/pressure_authority.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/runtime_mechanism_snapshot.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/runtime_mechanism_telemetry.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/shared_memory_owner.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/upload_pipeline.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/upload_telemetry.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/wal_reference_registry.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/worker_file_locking.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/worker_runtime_tuning.cpp
)
target_link_libraries(test_upload_pipeline_local_durable_schedule PRIVATE
    tachyon_core
    aws-cpp-sdk-core
    ${CMAKE_DL_LIBS}
)
target_include_directories(test_upload_pipeline_local_durable_schedule PRIVATE ${CMAKE_SOURCE_DIR}/src)
add_test(NAME test_upload_pipeline_local_durable_schedule COMMAND test_upload_pipeline_local_durable_schedule)

add_executable(test_publish_intent_routing
    internal/test_publish_intent_routing.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/upload_pipeline.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/active_mpu_policy.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/active_mpu_runtime.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/background_task_pool.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/cache_pressure_policy.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/immutable_extent_catalog.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/local_durable_small_file.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/manifest_publication_runtime.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/manifest_journal.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/mpu_finalize.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/mpu_part_upload.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/page_cache_state.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/page_stream.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/pressure_authority.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/runtime_mechanism_snapshot.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/runtime_mechanism_telemetry.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/shared_memory_owner.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/upload_telemetry.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/wal_reference_registry.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/worker_file_locking.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/worker_runtime_tuning.cpp
    internal/worker_test_support_globals.cpp
)
target_link_libraries(test_publish_intent_routing PRIVATE
    tachyon_core
    aws-cpp-sdk-core
    ${CMAKE_DL_LIBS}
)
target_include_directories(test_publish_intent_routing PRIVATE ${CMAKE_SOURCE_DIR}/src)
add_test(NAME test_publish_intent_routing COMMAND test_publish_intent_routing)

add_executable(test_startup_recovery_local_durable
    internal/test_startup_recovery_local_durable.cpp
    internal/worker_test_support_globals.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/background_task_pool.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/immutable_extent_catalog.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/local_durable_stage.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/manifest_publication_runtime.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/manifest_journal.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/page_cache_state.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/runtime_mechanism_snapshot.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/runtime_mechanism_telemetry.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/startup_recovery.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/shared_memory_owner.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/wal_reference_registry.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/worker_runtime_tuning.cpp
)
target_link_libraries(test_startup_recovery_local_durable PRIVATE
    tachyon_core
    aws-cpp-sdk-core
    ${CMAKE_DL_LIBS}
)
target_include_directories(test_startup_recovery_local_durable PRIVATE ${CMAKE_SOURCE_DIR}/src)
add_test(NAME test_startup_recovery_local_durable COMMAND test_startup_recovery_local_durable)

add_executable(test_recover_orphans_state
    internal/test_recover_orphans_state.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/immutable_extent_catalog.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/manifest_publication_runtime.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/manifest_journal.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/runtime_mechanism_telemetry.cpp
    ${CMAKE_SOURCE_DIR}/src/worker/wal_reference_registry.cpp
)
target_link_libraries(test_recover_orphans_state PRIVATE
    tachyon_core
    aws-cpp-sdk-s3
    aws-cpp-sdk-core
    ${CMAKE_DL_LIBS}
)
target_include_directories(test_recover_orphans_state PRIVATE ${CMAKE_SOURCE_DIR}/src)
add_test(NAME test_recover_orphans_state COMMAND test_recover_orphans_state)

# Remote-base fetch failure classification regression
tachyon_add_standalone_test(test_remote_base_fetch_guard internal/test_remote_base_fetch_guard.cpp)

# 共享内存基础验证 (如果有的话)
if(EXISTS "${CMAKE_CURRENT_SOURCE_DIR}/internal/test_shm.cpp")
    tachyon_add_standalone_test(test_shm internal/test_shm.cpp)
endif()

# 注册可手动运行的 demo / benchmark 可执行文件
tachyon_add_standalone_binary(demo_main integration/demo_main.cpp)
tachyon_add_standalone_binary(demo_main_large integration/demo_main_large.cpp)
tachyon_add_standalone_binary(demo_large_file integration/demo_large_file.cpp)
if(TACHYON_HAVE_CFITSIO)
    add_executable(demo_cfitsio integration/demo_cfitsio.cpp)
    target_link_libraries(demo_cfitsio PRIVATE
        tachyon_core
        ${CMAKE_DL_LIBS}
        ${TACHYON_CFITSIO_TARGET}
    )
    target_include_directories(demo_cfitsio PRIVATE ${CMAKE_SOURCE_DIR}/src)
    add_test(
        NAME demo_cfitsio
        COMMAND demo_cfitsio
            --path "${CMAKE_CURRENT_BINARY_DIR}/demo_cfitsio_ctest.fits"
            --post-close-sleep-ms 0
    )

    add_executable(fits_real_world_bench benchmarks/fits_real_world_bench.cpp)
    target_link_libraries(fits_real_world_bench PRIVATE
        tachyon_core
        ${CMAKE_DL_LIBS}
        ${TACHYON_CFITSIO_TARGET}
    )
    target_include_directories(fits_real_world_bench PRIVATE ${CMAKE_SOURCE_DIR}/src)
endif()
tachyon_add_standalone_binary(demo_read_simple integration/demo_read_simple.cpp)
tachyon_add_standalone_binary(demo_write_simple integration/demo_write_simple.cpp)
tachyon_add_standalone_binary(demo_crash integration/demo_crash.cpp)
tachyon_add_standalone_binary(demo_zombie integration/test_zombie.cpp)
tachyon_add_standalone_binary(demo_huge_file benchmarks/demo_huge_file.cpp)
tachyon_add_standalone_binary(api_k_vector_microbench benchmarks/api_k_vector_microbench.cpp)
add_executable(thesis_io_workload benchmarks/thesis_io_workload.cpp)
target_link_libraries(thesis_io_workload PRIVATE
    tachyon_core
    ${CMAKE_DL_LIBS}
)
target_include_directories(thesis_io_workload PRIVATE ${CMAKE_SOURCE_DIR}/src)
tachyon_add_standalone_binary(bench_throughput benchmarks/bench_throughput.cpp)
tachyon_add_standalone_binary(bench_overflow benchmarks/bench_overflow.cpp)

add_executable(raw_s3_bench benchmarks/raw_s3_bench.cpp)
target_link_libraries(raw_s3_bench PRIVATE aws-cpp-sdk-s3 aws-cpp-sdk-core ${CMAKE_DL_LIBS} zstd)
target_include_directories(raw_s3_bench PRIVATE ${CMAKE_SOURCE_DIR}/src)
if(UNIX AND NOT APPLE)
    target_link_options(raw_s3_bench PRIVATE -Wl,--no-as-needed)
endif()

if(TACHYON_ENABLE_S3_TESTS)
    add_test(
        NAME read_miss_rollback
        COMMAND bash "${CMAKE_SOURCE_DIR}/tests/scripts/test_read_miss_rollback.sh"
    )
    set_tests_properties(read_miss_rollback PROPERTIES
        LABELS "requires_s3;integration;read_miss"
        SKIP_RETURN_CODE 77
        TIMEOUT 240
    )

    add_test(
        NAME read_miss_rollback_stress
        COMMAND bash "${CMAKE_SOURCE_DIR}/tests/scripts/test_read_miss_rollback_stress.sh"
    )
    set_tests_properties(read_miss_rollback_stress PROPERTIES
        LABELS "requires_s3;integration;read_miss"
        SKIP_RETURN_CODE 77
        TIMEOUT 1800
    )
endif()
