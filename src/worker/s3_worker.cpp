#include <iostream>
#include <thread>
#include <chrono>
#include <atomic>
#include <csignal>
#include <fstream>
#include <signal.h>
#include <sstream>
#include <streambuf>
#include <random>
#include <array>
#include <algorithm>
#include <cassert>
#include <cctype>
#include <cmath>
#include <climits>
#include <condition_variable>
#include <cstddef>
#include <cstdint>
#include <cerrno>
#include <cstdlib>
#include <functional>
#include <cstring>
#include <iomanip>
#include <mutex>
#include <queue>
#include <unordered_map>
#include <unordered_set>
#include <vector>
#include <memory>
#include <limits>
#include <unistd.h>
// AWS SDK Headers
#include <aws/core/Aws.h>
#include <aws/s3/S3Client.h>
#include <aws/s3/model/PutObjectRequest.h>
#include <aws/s3/model/ListObjectsV2Request.h>
#include <aws/s3/model/ListObjectsV2Result.h>
#include <aws/s3/model/HeadBucketRequest.h>
#include <aws/s3/model/CreateBucketRequest.h>
#include <aws/core/auth/AWSCredentialsProvider.h>
#include <aws/core/http/HttpTypes.h>
#include <aws/s3/model/GetObjectRequest.h>
#include <aws/s3/model/UploadPartRequest.h>
#include <aws/s3/model/CompleteMultipartUploadRequest.h>
#include <aws/s3/model/CompletedMultipartUpload.h>
#include <aws/s3/model/CompletedPart.h>

// Core Headers
#include "core/shm_manager.hpp"
#include "core/layout.hpp"
#include "core/ring_buffer.hpp"
#include "core/config.hpp"
#include "core/allocator.hpp" 
#include "core/file_registry.hpp"
#include "core/file_crc32.hpp"
#include "core/per_file_rwlock.hpp"
#include "core/sync_barrier_recovery.hpp"
#include "core/per_file_lock_tuning.hpp"
#include "core/backpressure.hpp"
#include "core/s3_multipart_limits.hpp"
#include "worker/active_mpu_policy.hpp"
#include "worker/active_mpu_runtime.hpp"
#include "worker/background_task_pool.hpp"
#include "worker/cache_pressure_policy.hpp"
#include "worker/closeout_dispatch.hpp"
#include "worker/immutable_extent_catalog.hpp"
#include "worker/local_durable_stage.hpp"
#include "worker/manifest_publication_runtime.hpp"
#include "worker/manifest_journal.hpp"
#include "worker/page_cache_state.hpp"
#include "worker/page_stream.hpp"
#include "worker/pressure_authority.hpp"
#include "worker/pressure_rescue.hpp"
#include "worker/mpu_part_upload.hpp"
#include "worker/remote_closeout.hpp"
#include "worker/remote_base_fetch_guard.hpp"
#include "worker/s3_read_miss.hpp"
#include "worker/shared_memory_owner.hpp"
#include "worker/startup_recovery.hpp"
#include "worker/timing_utils.hpp"
#include "worker/upload_pipeline.hpp"
#include "worker/worker_file_locking.hpp"
#include "worker/worker_main.hpp"
#include "worker/worker_runtime_tuning.hpp"

std::atomic<bool> g_running{true};
std::atomic<int> g_worker_forced_exit_code{0};
std::atomic<uint64_t> g_bench_q3_backpressure_notify_open_total{0};
std::atomic<uint64_t> g_bench_q3_backpressure_enter_throttled_total{0};
std::atomic<uint64_t> g_bench_q3_backpressure_exit_throttled_total{0};
std::atomic<uint64_t> g_bench_q3_backpressure_wait_wakeup_total{0};
std::atomic<uint64_t> g_bench_q3_backpressure_wait_timeout_total{0};
std::atomic<uint64_t> g_bench_q3_event_write_total{0};
std::atomic<uint64_t> g_bench_q3_event_read_miss_total{0};
std::atomic<uint64_t> g_bench_q3_range_get_requests{0};
std::atomic<uint64_t> g_bench_q3_range_get_bytes{0};
std::atomic<uint64_t> g_bench_q3_event_fsync_total{0};
std::atomic<uint64_t> g_bench_q3_event_close_total{0};
std::atomic<uint64_t> g_bench_q3_emergency_local_durable_stage_total{0};
std::atomic<uint64_t> g_bench_q3_emergency_finalize_total{0};
std::atomic<uint64_t> g_bench_q3_emergency_no_progress_total{0};
std::atomic<uint64_t> g_bench_q3_emergency_abort_total{0};
std::atomic<uint64_t> g_bench_q3_dispatcher_fsync_wait_pending_ms_max{0};
std::atomic<uint64_t> g_bench_q3_dispatcher_fsync_total_ms_max{0};
std::atomic<uint64_t> g_bench_q3_dispatcher_file_close_wait_pending_ms_max{0};
std::atomic<uint64_t> g_bench_q3_dispatcher_file_close_total_ms_max{0};
std::atomic<uint64_t> g_bench_q3_dispatcher_eviction_pressure_ms_max{0};
std::atomic<BackgroundTaskPool*> g_bench_q3_read_miss_pool_observer{nullptr};

BenchQ3BackpressureObserverState g_bench_q3_backpressure_observer_state;
BenchQ3BackpressureEvictState g_bench_q3_backpressure_evict_state;

void signal_handler(int) {
    g_running.store(false, std::memory_order_relaxed);
}

// ---------------------------------------------------------
// Main Worker Loop
// ---------------------------------------------------------
int tachyon_worker_main() {
    Aws::SDKOptions options;
    Aws::InitAPI(options);
    std::signal(SIGINT, signal_handler);

    try {
        auto& config = TachyonConfig::Get(); 
        const size_t hardware_threads = static_cast<size_t>(std::thread::hardware_concurrency());
        print_worker_lock_timing();
        g_worker_runtime_tuning = resolve_worker_runtime_tuning(config.page_size, hardware_threads);
        print_worker_runtime_tuning(g_worker_runtime_tuning, config.page_size, hardware_threads);
        g_worker_cache_policy_reserved_tuning = resolve_worker_cache_policy_reserved_tuning();
        print_worker_cache_policy_reserved_tuning(g_worker_cache_policy_reserved_tuning);
        
        std::cout << "[Worker] Connecting to Shared Memory..." << std::endl;
        SharedMemoryManager shm(config.shm_name, config.pool_size);

        auto* sb = static_cast<SuperBlock*>(shm.get_base());
        const uint32_t self_pid = static_cast<uint32_t>(::getpid());
        const uint64_t self_heartbeat_ns = worker_realtime_now_ns();
        uint64_t self_start_time_ticks = 0;
        if (!read_proc_start_time_ticks(self_pid, &self_start_time_ticks)) {
            std::cerr << "[Worker][Owner] FATAL: failed to read self start token from /proc."
                      << " owner_pid=" << self_pid << std::endl;
            Aws::ShutdownAPI(options);
            return 1;
        }

        if (shm.is_creator()) {
            std::cout << "[Worker] Initializing Shared Memory Layout..." << std::endl;
            format_shared_memory(shm.get_base());
            sb = static_cast<SuperBlock*>(shm.get_base());
        }

        if (sb->magic != TACHYON_MAGIC) {
            std::cerr << "[Worker] Error: Invalid Magic Number!" << std::endl;
            Aws::ShutdownAPI(options);
            return 1;
        }
        if (sb->version != TACHYON_SHM_ABI_VERSION) {
            std::cerr << "[Worker] Error: Shared-memory ABI version mismatch."
                      << " expected=" << TACHYON_SHM_ABI_VERSION
                      << " actual=" << sb->version << std::endl;
            sb->last_error.store(static_cast<uint32_t>(TachyonError::VERSION_MISMATCH),
                                 std::memory_order_release);
            Aws::ShutdownAPI(options);
            return 1;
        }

        if (!claim_shared_memory_owner(
                sb,
                shm.is_creator(),
                self_pid,
                self_start_time_ticks,
                self_heartbeat_ns)) {
            Aws::ShutdownAPI(options);
            return 1;
        }
        mark_worker_startup_syncing_after_owner_claim(sb);
        SharedMemoryOwnerHeartbeatLoop owner_heartbeat_loop(sb, self_pid, self_start_time_ticks);

        // =========================================================
        // 1. 生成新的 Session ID (Epoch)
        // =========================================================
        std::random_device rd;
        std::mt19937_64 gen(rd());
        std::uniform_int_distribution<uint64_t> dis;
        uint64_t generated_session_id = dis(gen);
        while (generated_session_id == 0) {
            generated_session_id = dis(gen);
        }

        // =========================================================
        // 2. 状态与锁的强制重置 (Crash Recovery Logic)
        // =========================================================
        if (!shm.is_creator()) {
            std::cout << "[Worker] Restart detected. Performing Crash Recovery..." << std::endl;

            // 强制解锁 allocator_lock
            // 防止上一个 Worker 崩溃时死锁
            sb->allocator_lock.force_unlock();
            std::cout << "[Worker] Allocator lock forced reset." << std::endl;

            // 重置 RingBuffer
            // 丢弃旧时代的未处理事件，避免数据污染
            sb->ring_buffer.init();
            std::cout << "[Worker] RingBuffer reset." << std::endl;

            // // 检查当前状态
            // auto current_state = sb->state.load(std::memory_order_acquire);

            // // 如果之前是 READY，说明我们要重新 Sync S3，必须把状态拉回 SYNCING
            // // 这是一个 "Stop-the-World" 操作，会暂时阻塞 Shim
            // if (current_state == SharedMemoryState::READY) {
            //     std::cout << "[Worker] Restart detected. Resetting state to SYNCING..." << std::endl;
            //     sb->state.store(SharedMemoryState::SYNCING, std::memory_order_release);
            // }
            // // 如果之前是 FORMATTING 或 SYNCING，说明之前的 Worker 挂在了半路，我们接着干
            // else if (current_state != SharedMemoryState::SYNCING) {
            //     // 防御性编程：强制设为 SYNCING
            //     sb->state.store(SharedMemoryState::SYNCING, std::memory_order_release);
            // }
        }

        const uint64_t previous_session_id = sb->session_id.load(std::memory_order_acquire);
        const uint64_t startup_session_id = resolve_worker_startup_session_id(
            shm.is_creator(),
            previous_session_id,
            generated_session_id);

        sb->session_id.store(startup_session_id, std::memory_order_release);
        std::cout << "[Worker] Startup Session ID: " << startup_session_id
                  << " source="
                  << ((shm.is_creator() || previous_session_id == 0) ? "generated" : "preserved")
                  << " previous_session_id=" << previous_session_id << std::endl;

        // 实例化 Allocator 用于回收内存
        PageAllocator allocator(shm.get_base());
        FileRegistry registry(shm.get_base());
        const auto manifest_journal_path =
            tachyon::worker::manifest_journal::default_manifest_journal_path(config.shm_name);
        tachyon::worker::ImmutableExtentCatalog immutable_extent_catalog(manifest_journal_path);
        tachyon::worker::manifest_journal::ManifestJournalRecoveryState manifest_recovery_state;
        ManifestPublicationRegistry manifest_publication_registry;
        manifest_publication_registry.journal_path = manifest_journal_path;
        manifest_publication_registry.catalog = &immutable_extent_catalog;
        g_immutable_extent_catalog.store(&immutable_extent_catalog, std::memory_order_release);
        g_manifest_publication_registry.store(&manifest_publication_registry, std::memory_order_release);
        if (!shm.is_creator()) {
            const auto manifest_recovery = tachyon::worker::manifest_journal::load_manifest_recovery_state(
                manifest_journal_path,
                &manifest_recovery_state);
            if (manifest_recovery.status !=
                tachyon::worker::manifest_journal::ManifestJournalLoadStatus::OK) {
                std::cerr << "[Worker] Crash recovery manifest journal load failed; refusing READY transition."
                          << " path=" << manifest_journal_path
                          << " status=" << static_cast<uint32_t>(manifest_recovery.status)
                          << " detail=" << manifest_recovery.message << std::endl;
                sb->last_error.store(static_cast<uint32_t>(TachyonError::WORKER_CRASHED),
                                     std::memory_order_release);
                sb->state.store(SharedMemoryState::CORRUPTED, std::memory_order_release);
                Aws::ShutdownAPI(options);
                return 1;
            }

            std::string manifest_wal_validation_error;
            if (!validate_recovered_manifest_wal_refs_against_shared_memory(
                    shm,
                    sb,
                    manifest_recovery_state,
                    config.local_wal_path,
                    &manifest_wal_validation_error)) {
                std::cerr << "[Worker] Crash recovery manifest WAL validation failed; refusing READY transition."
                          << " manifest_path=" << manifest_journal_path
                          << " wal_path=" << config.local_wal_path
                          << " detail=" << manifest_wal_validation_error << std::endl;
                sb->last_error.store(static_cast<uint32_t>(TachyonError::WORKER_CRASHED),
                                     std::memory_order_release);
                sb->state.store(SharedMemoryState::CORRUPTED, std::memory_order_release);
                Aws::ShutdownAPI(options);
                return 1;
            }

            std::cout << "[Worker] Crash recovery manifest journal: path=" << manifest_journal_path
                      << " has_visible_generation="
                      << (manifest_recovery_state.has_visible_generation ? 1 : 0)
                      << " visible_generation=" << manifest_recovery_state.visible_generation.generation
                      << " visible_parent_generation="
                      << manifest_recovery_state.visible_generation.parent_generation
                      << " visible_file_size=" << manifest_recovery_state.visible_file_size
                      << " visible_extent_count=" << manifest_recovery_state.visible_extent_ids.size()
                      << " retired_extent_count=" << manifest_recovery_state.retired_extent_ids.size()
                      << " durable_records_replayed="
                      << manifest_recovery_state.durable_records_replayed
                      << " published_generation_records_replayed="
                      << manifest_recovery_state.published_generation_records_replayed
                      << " ignored_torn_tail=" << (manifest_recovery.ignored_torn_tail ? 1 : 0)
                      << std::endl;

            manifest_publication_registry.bootstrap_recovery_states_by_meta_offset =
                manifest_recovery_state.visible_heads_by_meta_offset;

            auto* metas =
                reinterpret_cast<FileMeta*>(static_cast<char*>(shm.get_base()) + sb->meta_area_offset);
            for (const auto& entry : manifest_publication_registry.bootstrap_recovery_states_by_meta_offset) {
                const uint32_t meta_offset = entry.first;
                if (meta_offset < sb->meta_area_offset) {
                    continue;
                }
                const uint32_t delta = meta_offset - sb->meta_area_offset;
                if (delta % sizeof(FileMeta) != 0) {
                    continue;
                }
                const uint32_t slot = delta / sizeof(FileMeta);
                if (slot >= sb->max_files) {
                    continue;
                }
                FileMeta* meta = &metas[slot];
                if (!meta->is_valid) {
                    continue;
                }
                hydrate_file_remote_completion_state_from_recovered_manifest(meta, entry.second);
            }

            const SyncBarrierRecoveryStats barrier_recovery =
                abort_stale_sync_barriers(shm.get_base(), ECONNRESET);
            std::cout << "[Worker] Crash recovery sync barrier sweep: scanned_valid_files="
                      << barrier_recovery.scanned_valid_files
                      << " stale_barriers_aborted="
                      << barrier_recovery.stale_barriers_aborted << std::endl;
        }

        std::cout << "[Worker] Manifest publish state: has_visible_generation="
                  << (!manifest_publication_registry.bootstrap_recovery_states_by_meta_offset.empty() ? 1 : 0)
                  << " visible_generation="
                  << manifest_recovery_state.visible_generation.generation
                  << " visible_parent_generation="
                  << manifest_recovery_state.visible_generation.parent_generation
                  << " visible_file_size="
                  << manifest_recovery_state.visible_file_size
                  << " visible_extent_count="
                  << manifest_recovery_state.visible_extent_ids.size()
                  << " recovered_file_heads="
                  << manifest_publication_registry.bootstrap_recovery_states_by_meta_offset.size()
                  << std::endl;

        std::cout << "[Worker] Persistence mode: " << config.persistence_mode << std::endl;
        if (is_shm_only_persistence_mode(config)) {
            sb->state.store(SharedMemoryState::READY, std::memory_order_release);
            std::cout << "[Worker] State transitioned to READY. System fully operational." << std::endl;
            std::cout << "[Worker] SHM-only mode ready; S3 disabled." << std::endl;
            initialize_bench_q3_backpressure_observer(sb);
            run_shm_only_event_loop(shm, sb, g_running, acknowledge_sync_request);
            Aws::ShutdownAPI(options);
            return 0;
        }

        Aws::S3::S3ClientConfiguration clientConfig;
        clientConfig.endpointOverride = config.s3_endpoint.c_str();
        clientConfig.region = config.s3_region.c_str();
        if (config.s3_force_http_scheme) {
            clientConfig.scheme = Aws::Http::Scheme::HTTP;
        }
        clientConfig.useVirtualAddressing = config.s3_use_virtual_addressing;
        clientConfig.maxConnections = g_worker_runtime_tuning.s3_max_connections.value;

        std::cout << "[Worker] Configuring S3 Client..." << std::endl;

        Aws::S3::S3Client s3_client(
            Aws::Auth::AWSCredentials(
                config.s3_access_key.c_str(),
                config.s3_secret_key.c_str()
            ),
            nullptr, 
            clientConfig
        );

        // 1. 启动前检查 Bucket, 在检查 Bucket 失败时，写入错误码
        TachyonError startup_s3_error = TachyonError::NONE;
        if (!ensure_bucket_exists(s3_client, config.s3_bucket, &startup_s3_error)) {
             sb->last_error.store(static_cast<uint32_t>(startup_s3_error), std::memory_order_release);
             sb->state.store(SharedMemoryState::CORRUPTED, std::memory_order_release);
             std::cerr << "[Worker] FATAL: S3 Error. State set to CORRUPTED." << std::endl;
             Aws::ShutdownAPI(options);
             return 1;
        }

        const size_t upload_parallelism = g_worker_runtime_tuning.upload_parallelism.value;
        const size_t background_threads = derive_default_upload_parallelism(
            hardware_threads,
            g_worker_runtime_tuning.background_task_min_threads.value,
            g_worker_runtime_tuning.background_task_max_threads.value
        );
        std::cout << "[Worker] Upload runtime knobs:"
                  << " upload_parallelism=" << upload_parallelism
                  << " background_task_threads_default=" << background_threads
                  << " multipart_part_size_bytes="
                  << g_worker_runtime_tuning.s3_multipart_part_size_bytes.value
                  << " s3_max_connections=" << g_worker_runtime_tuning.s3_max_connections.value
                  << std::endl;

        MPURuntimeContext mpu_ctx;
        PerFileRWLockTable per_file_lock_table(shm.get_base());
        per_file_lock_table.set_enabled(true);
        std::cout << "__PER_FILE_RWLOCK_ENABLED="
                  << (per_file_lock_table.is_enabled() ? 1 : 0) << std::endl;
        if (!per_file_lock_table.is_enabled()) {
            std::cerr << "[Worker][PerFileRWLock] WARNING: lock table cannot be enabled"
                      << " (offset=" << sb->per_file_lock_area_offset
                      << ", capacity=" << sb->per_file_lock_area_capacity
                      << ")." << std::endl;
        } else if (!shm.is_creator()) {
            const uint32_t reset_slots = per_file_lock_table.force_reset_all();
            std::cout << "[Worker] Crash recovery per-file lock sweep: reset_slots="
                      << reset_slots << std::endl;
        }

        BackgroundTaskPool remote_mpu_upload_pool(
            upload_parallelism,
            [&](const WorkerTask& task) {
                handle_mpu_upload_part(
                    s3_client,
                    shm,
                    sb,
                    config.s3_bucket,
                    task
                );
            }
        );

        BackgroundTaskPool* local_durable_pool_ptr = nullptr;
        BackgroundTaskPool remote_closeout_pool(
            std::max<size_t>(1, std::min<size_t>(2, upload_parallelism)),
            [&](const WorkerTask& task) {
                if (task.kind != WorkerTaskKind::REMOTE_CLOSEOUT) {
                    return;
                }
                FileMeta* meta = meta_from_offset(shm, sb, task.meta_offset);
                if (!meta || !meta->is_valid) {
                    return;
                }
                if (local_durable_pool_ptr) {
                    local_durable_pool_ptr->wait_for_file(task.meta_offset);
                }
                remote_mpu_upload_pool.wait_for_file(task.meta_offset);
                handle_remote_closeout_task(
                    s3_client,
                    shm,
                    sb,
                    config.s3_bucket,
                    remote_closeout_pool,
                    meta,
                    task.meta_offset,
                    task.generation);
            }
        );

        BackgroundTaskPool local_durable_pool(
            upload_parallelism,
            [&](const WorkerTask& task) {
                if (task.kind != WorkerTaskKind::LOCAL_DURABLE_STAGE) {
                    return;
                }
                FileMeta* meta = meta_from_offset(shm, sb, task.meta_offset);
                if (!meta || !meta->is_valid) {
                    return;
                }
                if (task.coalesce_before_run &&
                    g_worker_runtime_tuning.local_durable_publish_intent_coalesce_ms.value > 0) {
                    std::this_thread::sleep_for(std::chrono::milliseconds(
                        g_worker_runtime_tuning.local_durable_publish_intent_coalesce_ms.value));
                }

                tachyon::worker::LocalDurableStageResult stage_result{};
                std::string stage_error;
                if (!tachyon::worker::stage_file_pages_locally_durable(
                        shm,
                        sb,
                        meta,
                        task.meta_offset,
                        &stage_result,
                        &stage_error)) {
                    std::cerr << "[Upload][LOCAL_DURABLE_STAGE] Failed for "
                              << meta->filename
                              << " meta_offset=" << task.meta_offset
                              << " detail=" << stage_error << std::endl;
                    return;
                }
            }
        );
        local_durable_pool_ptr = &local_durable_pool;

        if (!shm.is_creator()) {
            const StartupDirtyOrphanRecoveryStats orphan_recovery =
                recover_dirty_orphan_files_on_startup(
                    shm,
                    sb,
                    allocator,
                    &remote_closeout_pool);
            std::cout << "[Worker] Crash recovery orphan sweep: dirty_orphan_files="
                      << orphan_recovery.dirty_orphan_files
                      << " recovered_files=" << orphan_recovery.recovered_files
                      << " failed_files=" << orphan_recovery.failed_files
                      << " reclaimed_files=" << orphan_recovery.reclaimed_files
                      << " residual_dirty_orphan_files="
                      << orphan_recovery.residual_dirty_orphan_files << std::endl;
            if (orphan_recovery.failed_files > 0 ||
                orphan_recovery.residual_dirty_orphan_files > 0) {
                std::cerr << "[Worker] Crash recovery orphan sweep incomplete; refusing READY transition."
                          << " failed_files=" << orphan_recovery.failed_files
                          << " residual_dirty_orphan_files="
                          << orphan_recovery.residual_dirty_orphan_files << std::endl;
                sb->last_error.store(static_cast<uint32_t>(TachyonError::WORKER_CRASHED),
                                     std::memory_order_release);
                sb->state.store(SharedMemoryState::CORRUPTED, std::memory_order_release);
                Aws::ShutdownAPI(options);
                return 1;
            }

            const StartupReadMissRecoveryStats read_miss_recovery =
                recover_stale_read_miss_pages_on_startup(
                    shm,
                    sb,
                    [&](uint32_t page_offset, uint32_t meta_offset, Page* page) {
                        (void)page;
                        handle_read_miss(
                            s3_client,
                            shm,
                            config.s3_bucket,
                            page_offset,
                            meta_offset,
                            allocator,
                            nullptr,
                            false);
                        Page* recovered_page = reinterpret_cast<Page*>(shm.get_ptr(page_offset));
                        return recovered_page &&
                               recovered_page->state.load(std::memory_order_acquire) == PageState::READY;
                    });
            std::cout << "[Worker] Crash recovery stale read-miss sweep: scanned_files="
                      << read_miss_recovery.scanned_files
                      << " fetching_pages=" << read_miss_recovery.fetching_pages
                      << " recovered_pages=" << read_miss_recovery.recovered_pages
                      << " failed_pages=" << read_miss_recovery.failed_pages
                      << std::endl;

            const StartupCleanCacheRecoveryStats clean_cache_recovery =
                recover_clean_file_cache_on_startup(shm, sb, allocator);
            std::cout << "[Worker] Crash recovery clean cache sweep: reclaimable_clean_files="
                      << clean_cache_recovery.reclaimable_clean_files
                      << " reclaimed_files=" << clean_cache_recovery.reclaimed_files
                      << " reclaimed_pages=" << clean_cache_recovery.reclaimed_pages
                      << " blocked_clean_pinned_files="
                      << clean_cache_recovery.blocked_clean_pinned_files
                      << " blocked_clean_pinned_pages="
                      << clean_cache_recovery.blocked_clean_pinned_pages
                      << " blocked_clean_pinned_resident_pages="
                      << clean_cache_recovery.blocked_clean_pinned_resident_pages
                      << std::endl;
            if (clean_cache_recovery.blocked_clean_pinned_files > 0) {
                std::cerr << "[Worker] Crash recovery clean cache sweep left pinned pages resident."
                          << " blocked_clean_pinned_files="
                          << clean_cache_recovery.blocked_clean_pinned_files
                          << " blocked_clean_pinned_pages="
                          << clean_cache_recovery.blocked_clean_pinned_pages
                          << " blocked_clean_pinned_resident_pages="
                          << clean_cache_recovery.blocked_clean_pinned_resident_pages << std::endl;
            }
        }

        // 2. 同步元数据
        sync_s3_to_registry(s3_client, config.s3_bucket, registry);

        // 3. 发布同步屏障
        sb->state.store(SharedMemoryState::READY, std::memory_order_release);
        std::cout << "[Worker] State transitioned to READY. System fully operational." << std::endl;
        std::cout << "[Worker] S3 Client Ready. Watching RingBuffer..." << std::endl;

        initialize_bench_q3_backpressure_observer(sb);

        BackgroundTaskPool* read_miss_pool_ptr = nullptr;
        BackgroundTaskPool* prefetch_pool_ptr = nullptr;
        BackgroundTaskPool prefetch_pool(
            background_threads,
            [&](const WorkerTask& task) {
                FileMeta* trace_meta = meta_from_offset(shm, sb, task.meta_offset);
                Page* trace_page = is_valid_page_offset(sb, task.page_offset)
                    ? reinterpret_cast<Page*>(shm.get_ptr(task.page_offset))
                    : nullptr;
                if (trace_meta) {
                    const BackgroundTaskPoolStats prefetch_stats =
                        prefetch_pool_ptr ? prefetch_pool_ptr->stats() : BackgroundTaskPoolStats{};
                    std::ostringstream trace_extra;
                    trace_extra << " queue_pending=" << prefetch_stats.pending
                                << " queue_inflight=" << prefetch_stats.inflight
                                << " queue_pending_peak=" << prefetch_stats.pending_peak
                                << " queue_inflight_peak=" << prefetch_stats.inflight_peak;
                    emit_lt2_read_miss_trace(
                        std::cout,
                        "pool_dequeue",
                        "prefetch_pool",
                        trace_meta,
                        task.meta_offset,
                        trace_page,
                        task.page_offset,
                        task.is_speculative,
                        trace_extra.str());
                }
                handle_read_miss(
                    s3_client,
                    shm,
                    config.s3_bucket,
                    task.page_offset,
                    task.meta_offset,
                    allocator,
                    nullptr,
                    false
                );
            }
        );
        prefetch_pool_ptr = &prefetch_pool;
        BackgroundTaskPool read_miss_pool(
            background_threads,
            [&](const WorkerTask& task) {
                FileMeta* trace_meta = meta_from_offset(shm, sb, task.meta_offset);
                Page* trace_page = is_valid_page_offset(sb, task.page_offset)
                    ? reinterpret_cast<Page*>(shm.get_ptr(task.page_offset))
                    : nullptr;
                if (trace_meta) {
                    const BackgroundTaskPoolStats read_miss_stats =
                        read_miss_pool_ptr ? read_miss_pool_ptr->stats() : BackgroundTaskPoolStats{};
                    std::ostringstream trace_extra;
                    trace_extra << " queue_pending=" << read_miss_stats.pending
                                << " queue_inflight=" << read_miss_stats.inflight
                                << " queue_pending_peak=" << read_miss_stats.pending_peak
                                << " queue_inflight_peak=" << read_miss_stats.inflight_peak;
                    emit_lt2_read_miss_trace(
                        std::cout,
                        "pool_dequeue",
                        "read_miss_pool",
                        trace_meta,
                        task.meta_offset,
                        trace_page,
                        task.page_offset,
                        task.is_speculative,
                        trace_extra.str());
                }
                handle_read_miss(
                    s3_client,
                    shm,
                    config.s3_bucket,
                    task.page_offset,
                    task.meta_offset,
                    allocator,
                    prefetch_pool_ptr,
                    true,
                    maybe_issue_spear_prefetch
                );
            }
        );
        read_miss_pool_ptr = &read_miss_pool;
        g_bench_q3_read_miss_pool_observer.store(&read_miss_pool, std::memory_order_release);
        WorkerCloseoutContext closeout_ctx{
            s3_client,
            shm,
            sb,
            config.s3_bucket,
            allocator,
            read_miss_pool,
            prefetch_pool,
            local_durable_pool,
            remote_closeout_pool,
            per_file_lock_table,
            mpu_ctx,
        };
        auto last_eviction_tick = std::chrono::steady_clock::now();
        
        while (g_running.load(std::memory_order_relaxed)) {
            ManifestBufferEvent evt;
            if (sb->ring_buffer.pop(evt)) {
                const ManifestEventType type = evt.type.load(std::memory_order_relaxed);
                record_bench_q3_event(type);

                if (type == ManifestEventType::BARRIER_BOOKKEEPING) {
                    handle_fsync_event(closeout_ctx, evt.payload_offset, evt.meta_offset);
                }
                else if (type == ManifestEventType::PUBLISH_RESULT) {
                    if (evt.meta_offset == 0) {
                        (void)handle_remote_commit_request_event(closeout_ctx, evt.payload_offset);
                    } else {
                        handle_file_close_event(closeout_ctx, evt.payload_offset, evt.meta_offset);
                    }
                }
                else if (type == ManifestEventType::READER_PIN_ACCOUNTING) {
                    WorkerTask read_miss_task;
                    read_miss_task.page_offset = evt.payload_offset;
                    read_miss_task.meta_offset = evt.meta_offset;
                    read_miss_task.is_speculative = false;
                    FileMeta* trace_meta = meta_from_offset(shm, sb, evt.meta_offset);
                    Page* trace_page = is_valid_page_offset(sb, evt.payload_offset)
                        ? reinterpret_cast<Page*>(shm.get_ptr(evt.payload_offset))
                        : nullptr;
                    emit_lt2_read_miss_trace(
                        std::cout,
                        "dispatcher_pop",
                        "dispatcher",
                        trace_meta,
                        evt.meta_offset,
                        trace_page,
                        evt.payload_offset,
                        false);
                    const WorkerTaskSubmitResult submit_result = read_miss_pool.submit(read_miss_task);
                    if (trace_meta) {
                        const BackgroundTaskPoolStats read_miss_stats = read_miss_pool.stats();
                        std::ostringstream trace_extra;
                        trace_extra << " submit_result="
                                    << worker_task_submit_result_to_cstr(submit_result)
                                    << " queue_pending=" << read_miss_stats.pending
                                    << " queue_inflight=" << read_miss_stats.inflight
                                    << " queue_pending_peak=" << read_miss_stats.pending_peak
                                    << " queue_inflight_peak=" << read_miss_stats.inflight_peak;
                        emit_lt2_read_miss_trace(
                            std::cout,
                            "submit_result",
                            "read_miss_pool",
                            trace_meta,
                            evt.meta_offset,
                            trace_page,
                            evt.payload_offset,
                            false,
                            trace_extra.str());
                    }
                    if (submit_result == WorkerTaskSubmitResult::INVALID ||
                        submit_result == WorkerTaskSubmitResult::STOPPING) {
                        rollback_fetching_read_miss_page(shm, sb, evt.payload_offset);
                    }
                }
                else if (type == ManifestEventType::PUBLISH_INTENT) {
                    bool scheduled_dirty_work = false;
                    const bool ok = dispatch_publish_intent_to_local_durable_work(
                        shm,
                        sb,
                        evt.payload_offset,
                        evt.meta_offset,
                        &local_durable_pool,
                        &scheduled_dirty_work);
                    if (!ok) {
                        std::cerr << "[Upload][PUBLISH_INTENT] Failed to route local durable work"
                                  << " payload_offset=" << evt.payload_offset
                                  << " meta_offset=" << evt.meta_offset
                                  << " errno=" << ((errno != 0) ? errno : EIO)
                                  << std::endl;
                    } else if (!scheduled_dirty_work) {
                        std::cout << "[Upload][PUBLISH_INTENT] No local durable work was schedulable"
                                  << " payload_offset=" << evt.payload_offset
                                  << " meta_offset=" << evt.meta_offset
                                  << std::endl;
                    }
                }
            } else {
                std::this_thread::sleep_for(std::chrono::milliseconds(1));
            }

            observe_bench_q3_backpressure(sb);
            const auto now = std::chrono::steady_clock::now();
            if ((now - last_eviction_tick) >= worker_eviction_tick_interval()) {
                maybe_run_adaptive_eviction(
                    s3_client,
                    shm,
                    sb,
                    allocator,
                    config.s3_bucket,
                    &read_miss_pool,
                    &prefetch_pool,
                    &local_durable_pool,
                    &remote_mpu_upload_pool,
                    mpu_ctx,
                    [](Aws::S3::S3Client& finalize_s3_client,
                       SharedMemoryManager& finalize_shm,
                       const SuperBlock* finalize_sb,
                       const std::string& finalize_bucket_name,
                       FileMeta* finalize_meta,
                       BackgroundTaskPool* finalize_remote_mpu_upload_pool,
                       MPURuntimeContext& finalize_mpu_ctx,
                       const char* finalize_reason_tag,
                       FinalizeFailureInfo* out_finalize_failure,
                       bool* out_scheduled_dirty_work) -> bool {
                        return upload_file_to_s3(
                            finalize_s3_client,
                            finalize_shm,
                            finalize_sb,
                            finalize_bucket_name,
                            finalize_meta,
                            finalize_remote_mpu_upload_pool,
                            finalize_mpu_ctx,
                            finalize_reason_tag,
                            out_finalize_failure,
                            out_scheduled_dirty_work);
                    }
                );
                last_eviction_tick = now;
            }
        }

        g_bench_q3_read_miss_pool_observer.store(nullptr, std::memory_order_release);
        g_manifest_publication_registry.store(nullptr, std::memory_order_release);
        g_immutable_extent_catalog.store(nullptr, std::memory_order_release);
        read_miss_pool.stop();
        prefetch_pool.stop();
        local_durable_pool.stop();
        remote_closeout_pool.stop();
        remote_mpu_upload_pool.stop();

    } catch (const std::exception& e) {
        std::cerr << "[Worker] Exception: " << e.what() << std::endl;
        Aws::ShutdownAPI(options);
        return 1;
    }

    Aws::ShutdownAPI(options);
    const int forced_exit_code = g_worker_forced_exit_code.load(std::memory_order_acquire);
    return (forced_exit_code != 0) ? forced_exit_code : 0;
}
