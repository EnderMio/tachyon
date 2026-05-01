#include "worker/remote_closeout.hpp"

#include <cerrno>
#include <cstdint>
#include <cstring>
#include <iostream>
#include <memory>
#include <string>
#include <vector>

#include <aws/core/utils/memory/stl/AWSString.h>
#include <aws/s3/S3Client.h>
#include <aws/s3/model/PutObjectRequest.h>

#include "core/config.hpp"
#include "core/local_wal.hpp"
#include "core/layout.hpp"
#include "core/shm_manager.hpp"
#include "worker/active_mpu_runtime.hpp"
#include "worker/background_task_pool.hpp"
#include "worker/manifest_publication_runtime.hpp"
#include "worker/manifest_range_materialization.hpp"
#include "worker/mpu_part_upload.hpp"
#include "worker/runtime_mechanism_snapshot.hpp"
#include "worker/shared_memory_owner.hpp"
#include "worker/upload_telemetry.hpp"

namespace {

Aws::String key_from_filename(const char* filename) {
    return Aws::String(filename ? filename : "");
}

std::shared_ptr<Aws::IOStream> make_body_stream(const std::vector<char>& bytes) {
    auto body = Aws::MakeShared<Aws::StringStream>("TachyonRemoteCloseoutBody");
    if (!bytes.empty()) {
        body->write(bytes.data(), static_cast<std::streamsize>(bytes.size()));
    }
    body->seekg(0, std::ios::beg);
    return body;
}

RuntimeMechanismSnapshot capture_remote_closeout_mechanism_snapshot(SharedMemoryManager& shm,
                                                                    const SuperBlock* sb,
                                                                    FileMeta* meta,
                                                                    BackgroundTaskPool& remote_closeout_pool) {
    return capture_runtime_mechanism_snapshot(shm, sb, meta, nullptr, &remote_closeout_pool);
}

void emit_remote_closeout_bench_q3(std::ostream& os,
                                   SharedMemoryManager& shm,
                                   const SuperBlock* sb,
                                   FileMeta* meta,
                                   uint32_t meta_offset,
                                   const char* result,
                                   uint64_t logical_file_bytes,
                                   uint64_t upload_bytes,
                                   BackgroundTaskPool& remote_closeout_pool) {
    const char* filename = (meta && meta->filename[0] != '\0') ? meta->filename : "";
    const char* key_name = (filename[0] == '/') ? filename + 1 : filename;
    BenchQ3UploadCounters counters;
    counters.put_object_requests = 1;
    counters.logical_dirty_bytes = logical_file_bytes;
    emit_bench_q3_v1(
        os,
        "REMOTE_CLOSEOUT",
        result,
        "put_object",
        Aws::String(key_name),
        meta_offset,
        true,
        counters,
        capture_remote_closeout_mechanism_snapshot(shm, sb, meta, remote_closeout_pool),
        logical_file_bytes,
        upload_bytes);
}

void emit_remote_closeout_drain_sample(std::ostream& os,
                                       SharedMemoryManager& shm,
                                       const SuperBlock* sb,
                                       FileMeta* meta,
                                       uint32_t meta_offset,
                                       BackgroundTaskPool& remote_closeout_pool) {
    const char* filename = (meta && meta->filename[0] != '\0') ? meta->filename : "";
    const char* key_name = (filename[0] == '/') ? filename + 1 : filename;
    BenchQ3UploadCounters counters;
    RuntimeMechanismSnapshot mechanism =
        capture_remote_closeout_mechanism_snapshot(shm, sb, meta, remote_closeout_pool);
    if (mechanism.remote_closeout_queue_inflight > 0) {
        mechanism.remote_closeout_queue_inflight -= 1;
    }
    emit_bench_q3_v1(
        os,
        "REMOTE_CLOSEOUT_DRAIN",
        "drain_sample",
        "remote_closeout",
        Aws::String(key_name),
        meta_offset,
        false,
        counters,
        mechanism,
        meta ? meta->file_size : 0,
        0);
}

bool requeue_latest_remote_closeout_claim(BackgroundTaskPool& remote_closeout_pool,
                                          uint32_t meta_offset,
                                          FileMeta* meta,
                                          const char* reason_tag) {
    if (!meta || meta_offset == TachyonConfig::NULL_OFFSET) {
        return false;
    }

    RemoteCloseoutClaim claim{};
    std::string claim_error;
    if (!claim_remote_closeout_generation(meta_offset, meta, &claim, &claim_error)) {
        if (!claim_error.empty()) {
            std::cerr << "[Upload][" << (reason_tag ? reason_tag : "REMOTE_CLOSEOUT_TAIL")
                      << "] Failed to claim follow-up remote closeout generation"
                      << " file=" << meta->filename
                      << " meta_offset=" << meta_offset
                      << " detail=" << claim_error
                      << std::endl;
        }
        return false;
    }

    return enqueue_claimed_remote_closeout(
        remote_closeout_pool,
        meta_offset,
        claim.generation,
        reason_tag,
        meta->filename);
}

bool materialize_claimed_manifest(Aws::S3::S3Client& s3_client,
                                  const std::string& bucket_name,
                                  const char* filename,
                                  const tachyon::worker::manifest_journal::ManifestVisibleHead& visible_head,
                                  std::vector<char>* out_bytes,
                                  std::string* error) {
    if (!out_bytes) {
        if (error) {
            *error = "remote closeout materialization output is null";
        }
        return false;
    }

    std::vector<tachyon::worker::manifest_journal::ManifestReadSegment> segments;
    if (visible_head.visible_file_size > 0 &&
        !tachyon::worker::manifest_journal::resolve_read_segments_for_visible_manifest(
            visible_head,
            0,
            visible_head.visible_file_size,
            &segments,
            error)) {
        return false;
    }

    const Aws::String key_name = key_from_filename(filename);
    const auto persisted_base_reader =
        [&](uint64_t logical_offset, size_t length, char* dst, std::string* read_error) -> bool {
        return fetch_object_range_into_buffer(
            s3_client,
            bucket_name,
            key_name,
            logical_offset,
            length,
            dst,
            read_error,
            nullptr);
    };
    const auto wal_reader =
        [](const tachyon::worker::manifest_journal::ManifestReadSegment& segment,
           size_t length,
        char* dst,
        std::string* read_error) -> bool {
        tachyon::core::local_wal::DurableRangeRef ref{};
        ref.tx_id = segment.wal_tx_id;
        ref.wal_record_offset = segment.wal_record_offset;
        ref.wal_payload_offset = segment.wal_payload_offset;
        ref.wal_payload_length = static_cast<uint64_t>(length);
        ref.logical_offset = segment.logical_offset;
        ref.logical_length = static_cast<uint64_t>(length);
        ref.write_epoch = segment.write_epoch;
        std::vector<char> bytes;
        if (!tachyon::core::local_wal::read_durable_range_ref(
                TachyonConfig::Get().local_wal_path,
                ref,
                &bytes,
                read_error)) {
            return false;
        }
        if (bytes.size() != length) {
            if (read_error) {
                *read_error = "remote closeout WAL read length mismatch";
            }
            return false;
        }
        std::memcpy(dst, bytes.data(), length);
        return true;
    };

    return tachyon::worker::materialize_visible_manifest_segments(
        segments,
        0,
        visible_head.visible_file_size,
        persisted_base_reader,
        wal_reader,
        out_bytes,
        error);
}

}  // namespace

void handle_remote_closeout_task(Aws::S3::S3Client& s3_client,
                                 SharedMemoryManager& shm,
                                 const SuperBlock* sb,
                                 const std::string& bucket_name,
                                 BackgroundTaskPool& remote_closeout_pool,
                                 FileMeta* meta,
                                 uint32_t meta_offset,
                                 uint64_t claimed_generation) {
    (void)shm;
    (void)sb;
    if (!meta || !meta->is_valid || claimed_generation == 0) {
        return;
    }

    const uint64_t reserved_generation =
        meta->remote_closeout_reserved_generation.load(std::memory_order_acquire);
    if (reserved_generation != claimed_generation) {
        if (reserved_generation == 0) {
            return;
        }
        (void)complete_remote_closeout_generation(meta_offset, meta, claimed_generation, false);
        return;
    }

    const RemoteCloseoutCoalesceResult coalesce_result =
        coalesce_stale_remote_closeout_claim(
            remote_closeout_pool,
            meta_offset,
            meta,
            claimed_generation,
            "REMOTE_CLOSEOUT_COALESCE");
    if (coalesce_result == RemoteCloseoutCoalesceResult::COALESCED) {
        std::cout << "[Upload][REMOTE_CLOSEOUT] Coalesced stale generation before upload"
                  << " file=" << meta->filename
                  << " generation=" << claimed_generation
                  << " local_visible_generation="
                  << meta->local_visible_generation.load(std::memory_order_acquire)
                  << std::endl;
        emit_remote_closeout_drain_sample(
            std::cout,
            shm,
            sb,
            meta,
            meta_offset,
            remote_closeout_pool);
        return;
    }
    if (coalesce_result == RemoteCloseoutCoalesceResult::FAILED) {
        std::cerr << "[Upload][REMOTE_CLOSEOUT] Failed to coalesce stale generation"
                  << " file=" << meta->filename
                  << " generation=" << claimed_generation
                  << " local_visible_generation="
                  << meta->local_visible_generation.load(std::memory_order_acquire)
                  << std::endl;
        emit_remote_closeout_drain_sample(
            std::cerr,
            shm,
            sb,
            meta,
            meta_offset,
            remote_closeout_pool);
        return;
    }

    RemoteCloseoutClaim claim{};
    claim.meta_offset = meta_offset;
    claim.generation = claimed_generation;
    bool missing_snapshot = false;
    {
        auto* publication_registry = g_manifest_publication_registry.load(std::memory_order_acquire);
        if (!publication_registry) {
            std::cerr << "[Upload][REMOTE_CLOSEOUT] Missing manifest publication registry"
                      << " meta_offset=" << meta_offset
                      << " generation=" << claimed_generation << std::endl;
            (void)complete_failed_remote_closeout_and_requeue_latest(
                remote_closeout_pool,
                meta_offset,
                meta,
                claimed_generation,
                "REMOTE_CLOSEOUT_MISSING_REGISTRY");
            return;
        }

        std::lock_guard<std::mutex> guard(publication_registry->mutex);
        auto* publication_state = ensure_manifest_publication_state_locked(publication_registry, meta_offset);
        if (!publication_state ||
            !publication_state->copy_visible_generation(claimed_generation,
                                                       &claim.visible_head,
                                                       nullptr)) {
            missing_snapshot = true;
        }
    }
    if (missing_snapshot) {
        std::cerr << "[Upload][REMOTE_CLOSEOUT] Missing manifest snapshot"
                  << " file=" << meta->filename
                  << " meta_offset=" << meta_offset
                  << " generation=" << claimed_generation << std::endl;
        (void)complete_failed_remote_closeout_and_requeue_latest(
            remote_closeout_pool,
            meta_offset,
            meta,
            claimed_generation,
            "REMOTE_CLOSEOUT_MISSING_SNAPSHOT");
        return;
    }

    std::vector<char> object_bytes;
    std::string materialize_error;
    const bool materialized = materialize_claimed_manifest(
        s3_client,
        bucket_name,
        meta->filename,
        claim.visible_head,
        &object_bytes,
        &materialize_error);

    bool success = false;
    if (materialized) {
        Aws::S3::Model::PutObjectRequest request;
        request.SetBucket(bucket_name.c_str());
        request.SetKey(key_from_filename(meta->filename));
        request.SetContentLength(static_cast<long long>(object_bytes.size()));
        request.SetBody(make_body_stream(object_bytes));

        if (!verify_network_call_outside_allocator_lock("REMOTE_CLOSEOUT", "PutObject")) {
            errno = EIO;
        } else {
            const auto outcome = s3_client.PutObject(request);
            if (outcome.IsSuccess()) {
                success = true;
                emit_remote_closeout_bench_q3(
                    std::cout,
                    shm,
                    sb,
                    meta,
                    meta_offset,
                    "success",
                    claim.visible_head.visible_file_size,
                    static_cast<uint64_t>(object_bytes.size()),
                    remote_closeout_pool);
                std::cout << "[Upload][REMOTE_CLOSEOUT] Success: "
                          << meta->filename
                          << " generation=" << claimed_generation
                          << " bytes=" << object_bytes.size()
                          << std::endl;
            } else {
                errno = EIO;
                emit_remote_closeout_bench_q3(
                    std::cerr,
                    shm,
                    sb,
                    meta,
                    meta_offset,
                    "failure",
                    claim.visible_head.visible_file_size,
                    0,
                    remote_closeout_pool);
        std::cerr << "[Upload][REMOTE_CLOSEOUT] PutObject failed for "
                  << meta->filename
                  << " generation=" << claimed_generation
                  << " local_visible_generation="
                  << meta->local_visible_generation.load(std::memory_order_acquire)
                  << " detail=" << outcome.GetError().GetMessage()
                  << std::endl;
            }
        }
    } else {
        errno = EIO;
        emit_remote_closeout_bench_q3(
            std::cerr,
            shm,
            sb,
            meta,
            meta_offset,
            "failure",
            claim.visible_head.visible_file_size,
            0,
            remote_closeout_pool);
        std::cerr << "[Upload][REMOTE_CLOSEOUT] Failed to materialize frozen manifest for "
                  << meta->filename
                  << " generation=" << claimed_generation
                  << " local_visible_generation="
                  << meta->local_visible_generation.load(std::memory_order_acquire)
                  << " detail=" << materialize_error
                  << std::endl;
    }

    const bool completed = success
        ? complete_remote_closeout_generation(meta_offset, meta, claimed_generation, true)
        : complete_failed_remote_closeout_and_requeue_latest(
              remote_closeout_pool,
              meta_offset,
              meta,
              claimed_generation,
              "REMOTE_CLOSEOUT_RETRY");
    if (!completed && success) {
        std::cerr << "[Upload][REMOTE_CLOSEOUT] State completion rejected claimed generation"
                  << " file=" << meta->filename
                  << " generation=" << claimed_generation << std::endl;
    }

    const uint64_t local_visible_generation =
        meta->local_visible_generation.load(std::memory_order_acquire);
    const uint64_t reserved_after =
        meta->remote_closeout_reserved_generation.load(std::memory_order_acquire);
    if (reserved_after == 0 &&
        !has_remote_object_store_completion_reached_generation(meta, local_visible_generation) &&
        local_visible_generation != claimed_generation) {
        (void)requeue_latest_remote_closeout_claim(
            remote_closeout_pool,
            meta_offset,
            meta,
            "REMOTE_CLOSEOUT_TAIL");
    }
    emit_remote_closeout_drain_sample(
        std::cout,
        shm,
        sb,
        meta,
        meta_offset,
        remote_closeout_pool);
}
