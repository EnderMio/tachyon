#include "worker/startup_recovery.hpp"

#include <cerrno>
#include <iostream>

#include <aws/s3/S3Client.h>

#include "core/allocator.hpp"
#include "core/config.hpp"
#include "core/layout.hpp"
#include "core/shm_manager.hpp"
#include "worker/page_cache_state.hpp"
#include "worker/shared_memory_owner.hpp"

StartupDirtyOrphanRecoveryStats recover_dirty_orphan_files_on_startup(
    Aws::S3::S3Client& s3_client,
    SharedMemoryManager& shm,
    const SuperBlock* sb,
    PageAllocator& allocator,
    const std::string& bucket_name,
    BackgroundFlushPool* mpu_part_pool,
    MPURuntimeContext& mpu_ctx,
    WorkerStartupUploadFileFn upload_file_fn) {
    StartupDirtyOrphanRecoveryStats stats;
    if (!sb || !mpu_part_pool || !upload_file_fn) {
        return stats;
    }

    auto* metas = reinterpret_cast<FileMeta*>(static_cast<char*>(shm.get_base()) + sb->meta_area_offset);
    for (uint32_t i = 0; i < sb->max_files; ++i) {
        FileMeta* meta = &metas[i];
        if (!meta->is_valid || meta->file_size == 0 ||
            meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
            continue;
        }
        if (!file_has_dirty_pages(shm, sb, meta)) {
            continue;
        }

        stats.dirty_orphan_files++;
        std::cout << "[Worker] Crash recovery syncing dirty orphan file: "
                  << meta->filename << std::endl;
        if (!upload_file_fn(
                s3_client,
                shm,
                sb,
                bucket_name,
                meta,
                mpu_part_pool,
                mpu_ctx,
                "CRASH_RECOVERY_ORPHAN",
                true,
                nullptr,
                nullptr)) {
            stats.failed_files++;
            std::cerr << "[Worker] Crash recovery failed for dirty orphan file: "
                      << meta->filename << " errno=" << ((errno != 0) ? errno : EIO)
                      << std::endl;
            continue;
        }

        if (file_has_dirty_pages(shm, sb, meta)) {
            stats.failed_files++;
            std::cerr << "[Worker] Crash recovery upload completed but file is still dirty: "
                      << meta->filename << std::endl;
            continue;
        }

        stats.recovered_files++;
        if (try_reclaim_clean_file_cache(shm, sb, allocator, meta)) {
            stats.reclaimed_files++;
        }
    }

    for (uint32_t i = 0; i < sb->max_files; ++i) {
        FileMeta* meta = &metas[i];
        if (!meta->is_valid || meta->file_size == 0 ||
            meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
            continue;
        }
        if (file_has_dirty_pages(shm, sb, meta)) {
            stats.residual_dirty_orphan_files++;
        }
    }

    return stats;
}

StartupCleanCacheRecoveryStats recover_clean_file_cache_on_startup(
    SharedMemoryManager& shm,
    const SuperBlock* sb,
    PageAllocator& allocator) {
    StartupCleanCacheRecoveryStats stats;
    if (!sb) {
        return stats;
    }

    auto* metas = reinterpret_cast<FileMeta*>(static_cast<char*>(shm.get_base()) + sb->meta_area_offset);
    for (uint32_t i = 0; i < sb->max_files; ++i) {
        FileMeta* meta = &metas[i];
        if (!meta->is_valid || meta->file_size == 0 ||
            meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
            continue;
        }
        if (file_has_dirty_pages(shm, sb, meta)) {
            continue;
        }

        const uint32_t resident_pages = count_file_resident_pages(shm, sb, meta);
        if (resident_pages == 0) {
            continue;
        }

        const uint32_t pinned_pages = count_file_pinned_pages(shm, sb, meta);
        if (pinned_pages != 0) {
            stats.blocked_clean_pinned_files++;
            stats.blocked_clean_pinned_pages += pinned_pages;
            stats.blocked_clean_pinned_resident_pages += resident_pages;
            std::cerr << "[Worker] Crash recovery detected clean-but-pinned cache residue"
                      << " file=" << meta->filename
                      << " resident_pages=" << resident_pages
                      << " pinned_pages=" << pinned_pages
                      << std::endl;
            continue;
        }

        stats.reclaimable_clean_files++;
        if (try_reclaim_clean_file_cache(shm, sb, allocator, meta)) {
            stats.reclaimed_files++;
            stats.reclaimed_pages += resident_pages;
        }
    }

    return stats;
}
