#include "worker/s3_read_miss.hpp"

#include <algorithm>
#include <chrono>
#include <cctype>
#include <cstring>
#include <iostream>
#include <limits>
#include <sstream>
#include <thread>

#include <aws/s3/model/CreateBucketRequest.h>
#include <aws/s3/model/GetObjectRequest.h>
#include <aws/s3/model/HeadBucketRequest.h>
#include <aws/s3/model/ListObjectsV2Request.h>

#include "core/config.hpp"
#include "core/file_crc32.hpp"
#include "core/local_wal.hpp"
#include "worker/manifest_publication_runtime.hpp"
#include "worker/pressure_authority.hpp"
#include "worker/shared_memory_owner.hpp"
#include "worker/shm_only_sync_event.hpp"

bool plan_read_miss_from_visible_manifest(uint32_t meta_offset,
                                          uint64_t logical_offset,
                                          uint64_t max_length,
                                          ReadMissManifestPlan* out_plan,
                                          std::string* error) {
    if (!out_plan) {
        if (error) {
            *error = "manifest read plan output is null";
        }
        return false;
    }
    *out_plan = ReadMissManifestPlan{};

    auto* publication_registry = g_manifest_publication_registry.load(std::memory_order_acquire);
    if (!publication_registry) {
        if (error) {
            *error = "manifest publication registry unavailable";
        }
        return false;
    }

    std::lock_guard<std::mutex> guard(publication_registry->mutex);
    auto* publication_state = ensure_manifest_publication_state_locked(publication_registry, meta_offset);
    if (!publication_state) {
        if (error) {
            *error = "manifest publication state unavailable";
        }
        return false;
    }

    std::vector<tachyon::worker::manifest_journal::ManifestReadSegment> segments;
    if (!tachyon::worker::manifest_journal::resolve_read_segments_for_visible_manifest(
            publication_state->visible_head(),
            logical_offset,
            max_length,
            &segments,
            error)) {
        return false;
    }

    uint64_t planned_bytes = 0;
    for (const auto& segment : segments) {
        if (segment.logical_length > (std::numeric_limits<uint64_t>::max() - planned_bytes)) {
            if (error) {
                *error = "manifest read planned byte count overflow";
            }
            return false;
        }
        planned_bytes += segment.logical_length;
    }

    uint64_t reader_pin_token = 0;
    if (!segments.empty() &&
        !publication_state->pin_visible_generation(&reader_pin_token, nullptr)) {
        if (error) {
            *error = "manifest read failed to pin visible generation";
        }
        return false;
    }

    out_plan->segments = std::move(segments);
    out_plan->planned_bytes = planned_bytes;
    out_plan->reader_pin_token = reader_pin_token;
    return true;
}

void release_read_miss_manifest_pin(uint32_t meta_offset, uint64_t pin_token) {
    if (pin_token == 0) {
        return;
    }

    auto* publication_registry = g_manifest_publication_registry.load(std::memory_order_acquire);
    if (!publication_registry) {
        return;
    }

    {
        std::lock_guard<std::mutex> guard(publication_registry->mutex);
        const auto it = publication_registry->states_by_meta_offset.find(meta_offset);
        if (it == publication_registry->states_by_meta_offset.end() || !it->second) {
            return;
        }

        it->second->unpin_visible_generation(pin_token, nullptr);
    }
    run_bounded_wal_retention_maintenance("READ_MISS_UNPIN");
}

namespace {

const char* worker_page_state_to_cstr(PageState state) {
    switch (state) {
        case PageState::FREE:
            return "FREE";
        case PageState::ALLOCATED:
            return "ALLOCATED";
        case PageState::FETCHING:
            return "FETCHING";
        case PageState::READY:
            return "READY";
    }
    return "UNKNOWN";
}

bool is_lt2_single_bench_path(const char* path) {
    static constexpr char kPrefix[] = "/tachyon/h6b2_single_bench_";
    if (!path) {
        return false;
    }
    return std::strncmp(path, kPrefix, sizeof(kPrefix) - 1) == 0;
}

}  // namespace

std::string sanitize_obs_value(const std::string& raw) {
    if (raw.empty()) {
        return "NA";
    }

    std::string sanitized;
    sanitized.reserve(raw.size());
    for (unsigned char ch : raw) {
        if (std::isalnum(ch) || ch == '/' || ch == '.' || ch == '_' || ch == '-' || ch == ':') {
            sanitized.push_back(static_cast<char>(ch));
        } else {
            sanitized.push_back('_');
        }
    }
    return sanitized.empty() ? "NA" : sanitized;
}

bool should_trace_lt2_read_miss(const FileMeta* meta) {
    return meta && meta->is_valid && is_lt2_single_bench_path(meta->filename);
}

void emit_lt2_read_miss_trace(std::ostream& os,
                              const char* stage,
                              const char* pool_name,
                              const FileMeta* meta,
                              uint32_t meta_offset,
                              const Page* page,
                              uint32_t page_offset,
                              bool is_speculative,
                              const std::string& extra) {
    if (!should_trace_lt2_read_miss(meta)) {
        return;
    }

    const PageState page_state =
        page ? page->state.load(std::memory_order_acquire) : PageState::FREE;
    const uint64_t file_offset = page ? page->file_offset : 0;
    const uint64_t data_len = page ? page->data_len : 0;
    const uint32_t pin_count =
        page ? page->pin_count.load(std::memory_order_acquire) : 0;

    os << "lt2_read_miss_v1"
       << " stage=" << (stage ? stage : "unknown")
       << " pool=" << (pool_name ? pool_name : "unknown")
       << " path=" << sanitize_obs_value(meta->filename)
       << " meta_offset=" << meta_offset
       << " page_offset=" << page_offset
       << " file_offset=" << file_offset
       << " data_len=" << data_len
       << " pin_count=" << pin_count
       << " page_state=" << worker_page_state_to_cstr(page_state)
       << " meta_file_size=" << meta->file_size
       << " speculative=" << (is_speculative ? 1 : 0);
    if (!extra.empty()) {
        os << extra;
    }
    os << std::endl;
}

TachyonError map_http_code_to_tachyon_error(Aws::Http::HttpResponseCode code) {
    switch (code) {
        case Aws::Http::HttpResponseCode::FORBIDDEN:
        case Aws::Http::HttpResponseCode::UNAUTHORIZED:
            return TachyonError::S3_AUTH_FAILED;
        case Aws::Http::HttpResponseCode::NOT_FOUND:
            return TachyonError::S3_BUCKET_NOT_FOUND;
        default:
            return TachyonError::S3_NETWORK_ERROR;
    }
}

bool ensure_bucket_exists(Aws::S3::S3Client& client,
                          const std::string& bucket,
                          TachyonError* out_error) {
    if (out_error) {
        *out_error = TachyonError::S3_NETWORK_ERROR;
    }

    Aws::S3::Model::HeadBucketRequest head_req;
    head_req.SetBucket(bucket.c_str());

    auto head_outcome = client.HeadBucket(head_req);

    if (head_outcome.IsSuccess()) {
        std::cout << "[Worker] Bucket '" << bucket << "' exists." << std::endl;
        if (out_error) {
            *out_error = TachyonError::NONE;
        }
        return true;
    }

    const auto& head_error = head_outcome.GetError();
    std::cerr << "[Worker] HeadBucket failed for '" << bucket << "': "
              << head_error.GetExceptionName() << " - " << head_error.GetMessage() << std::endl;
    if (out_error) {
        *out_error = map_http_code_to_tachyon_error(head_error.GetResponseCode());
    }

    if (head_error.GetResponseCode() != Aws::Http::HttpResponseCode::NOT_FOUND) {
        return false;
    }

    std::cout << "[Worker] Bucket '" << bucket << "' not found. Attempting to create..." << std::endl;

    Aws::S3::Model::CreateBucketRequest create_req;
    create_req.SetBucket(bucket.c_str());

    auto create_outcome = client.CreateBucket(create_req);
    if (create_outcome.IsSuccess()) {
        std::cout << "[Worker] Successfully created bucket '" << bucket << "'." << std::endl;
        if (out_error) {
            *out_error = TachyonError::NONE;
        }
        return true;
    }

    const auto& create_error = create_outcome.GetError();
    std::cerr << "[Worker] CreateBucket failed for '" << bucket << "': "
              << create_error.GetExceptionName() << " - " << create_error.GetMessage() << std::endl;
    if (out_error) {
        *out_error = map_http_code_to_tachyon_error(create_error.GetResponseCode());
    }
    return false;
}

void sync_s3_to_registry(Aws::S3::S3Client& client,
                         const std::string& bucket,
                         FileRegistry& registry) {
    std::cout << "[Worker] Syncing metadata from S3 bucket: " << bucket << "..." << std::endl;

    const uint32_t max_files = TachyonConfig::Get().max_files;
    const uint32_t reserve_slots = (max_files == 0)
        ? 0
        : std::min<uint32_t>(std::max<uint32_t>(64u, max_files / 4), max_files - 1);
    const uint32_t preload_budget = max_files - reserve_slots;

    Aws::S3::Model::ListObjectsV2Request request;
    request.WithBucket(bucket.c_str());

    bool is_truncated = true;
    size_t count = 0;
    size_t created_slots = 0;
    bool preload_budget_hit = false;

    while (is_truncated) {
        auto outcome = client.ListObjectsV2(request);
        if (!outcome.IsSuccess()) {
            std::cerr << "[Worker] Failed to list objects: "
                      << outcome.GetError().GetMessage() << std::endl;
            return;
        }

        const auto& result = outcome.GetResult();
        const auto& objects = result.GetContents();

        for (const auto& obj : objects) {
            std::string key = obj.GetKey();
            std::string filename;
            if (!key.empty() && key[0] != '/') {
                filename = "/" + key;
            } else {
                filename = key;
            }

            int64_t size = obj.GetSize();
            FileMeta* meta = registry.find(filename.c_str());
            if (!meta) {
                if (created_slots >= preload_budget) {
                    preload_budget_hit = true;
                    break;
                }
                meta = registry.create_or_get(filename.c_str());
                if (meta) {
                    created_slots++;
                }
            }

            if (meta) {
                if (meta->file_size == 0 && meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
                    meta->file_size = static_cast<uint64_t>(size);
                    meta->first_page_offset = TachyonConfig::NULL_OFFSET;
                    meta->last_page_offset = TachyonConfig::NULL_OFFSET;
                    invalidate_file_crc32_metadata(meta);
                    count++;
                }
            } else {
                std::cerr << "[Worker] Warning: FileRegistry full, skipping " << filename << std::endl;
            }
        }

        if (preload_budget_hit) {
            break;
        }

        is_truncated = result.GetIsTruncated();
        if (is_truncated) {
            request.SetContinuationToken(result.GetNextContinuationToken());
        }
    }

    if (preload_budget_hit) {
        std::cout << "[Worker] Metadata preload budget reached; preserving runtime slots. "
                  << "created_slots=" << created_slots
                  << " preload_budget=" << preload_budget
                  << " reserve_slots=" << reserve_slots
                  << " max_files=" << max_files
                  << std::endl;
    }

    std::cout << "[Worker] Synced " << count << " files from S3." << std::endl;
}

bool is_shm_only_persistence_mode(const TachyonConfig& config) {
    return config.persistence_mode == "shm_only";
}

void rollback_shm_only_read_miss_page(SharedMemoryManager& shm,
                                      const SuperBlock* sb,
                                      uint32_t page_offset) {
    if (!is_valid_page_offset(sb, page_offset)) {
        return;
    }

    auto* page = reinterpret_cast<Page*>(shm.get_ptr(page_offset));
    PageState expected = PageState::FETCHING;
    if (page->state.compare_exchange_strong(
            expected,
            PageState::ALLOCATED,
            std::memory_order_acq_rel,
            std::memory_order_acquire)) {
        page->data_len = 0;
    }
}

void rollback_fetching_read_miss_page(SharedMemoryManager& shm,
                                      const SuperBlock* sb,
                                      uint32_t page_offset) {
    rollback_shm_only_read_miss_page(shm, sb, page_offset);
}

void handle_read_miss(Aws::S3::S3Client& s3_client,
                      SharedMemoryManager& shm,
                      const std::string& bucket_name,
                      uint32_t page_offset,
                      uint32_t meta_offset,
                      PageAllocator& allocator,
                      BackgroundTaskPool* prefetch_pool,
                      bool enable_spear_prefetch,
                      ReadMissSpearPrefetchFn maybe_issue_spear_prefetch_fn) {
    auto& config = TachyonConfig::Get();
    Page* page = reinterpret_cast<Page*>(shm.get_ptr(page_offset));
    FileMeta* meta = reinterpret_cast<FileMeta*>(shm.get_ptr(meta_offset));
    if (!page || !meta) {
        return;
    }

    const char* key_name = (meta->filename[0] == '/') ? meta->filename + 1 : meta->filename;

    emit_lt2_read_miss_trace(
        std::cout,
        "handler_start",
        enable_spear_prefetch ? "read_miss_pool" : "prefetch_pool",
        meta,
        meta_offset,
        page,
        page_offset,
        !enable_spear_prefetch,
        std::string(" key=") + sanitize_obs_value(key_name));

    auto rollback_fetching_page = [&](const char* reason) {
        PageState expected = PageState::FETCHING;
        bool rolled_back = false;
        if (page->state.compare_exchange_strong(
                expected,
                PageState::ALLOCATED,
                std::memory_order_acq_rel,
                std::memory_order_acquire)) {
            page->data_len = 0;
            rolled_back = true;
        }

        std::ostringstream trace_extra;
        trace_extra << " reason=" << sanitize_obs_value(reason ? reason : "unknown")
                    << " rollback_applied=" << (rolled_back ? 1 : 0);
        emit_lt2_read_miss_trace(
            std::cerr,
            "rollback",
            enable_spear_prefetch ? "read_miss_pool" : "prefetch_pool",
            meta,
            meta_offset,
            page,
            page_offset,
            !enable_spear_prefetch,
            trace_extra.str());
    };

    const uint64_t start_byte = page->file_offset;
    ReadMissManifestPlan manifest_plan;
    std::string manifest_plan_error;
    if (!plan_read_miss_from_visible_manifest(
            meta_offset,
            start_byte,
            static_cast<uint64_t>(config.page_size),
            &manifest_plan,
            &manifest_plan_error)) {
        std::cerr << "[Worker] Manifest read plan failed for " << meta->filename
                  << ": " << manifest_plan_error << std::endl;
        emit_lt2_read_miss_trace(
            std::cerr,
            "manifest_plan_error",
            enable_spear_prefetch ? "read_miss_pool" : "prefetch_pool",
            meta,
            meta_offset,
            page,
            page_offset,
            !enable_spear_prefetch,
            std::string(" detail=") + sanitize_obs_value(manifest_plan_error));
        rollback_fetching_page("manifest_plan_error");
        return;
    }

    uint64_t reader_pin_token = manifest_plan.reader_pin_token;
    auto release_reader_pin = [&]() {
        if (reader_pin_token != 0) {
            release_read_miss_manifest_pin(meta_offset, reader_pin_token);
            reader_pin_token = 0;
        }
    };

    {
        std::ostringstream trace_extra;
        trace_extra << " planned_bytes=" << manifest_plan.planned_bytes
                    << " segment_count=" << manifest_plan.segments.size()
                    << " reader_pin_token=" << manifest_plan.reader_pin_token;
        emit_lt2_read_miss_trace(
            std::cout,
            "manifest_plan_done",
            enable_spear_prefetch ? "read_miss_pool" : "prefetch_pool",
            meta,
            meta_offset,
            page,
            page_offset,
            !enable_spear_prefetch,
            trace_extra.str());
    }

    if (manifest_plan.planned_bytes == 0) {
        page->data_len = 0;
        const uint32_t current_epoch = page->write_epoch.load(std::memory_order_acquire);
        page->local_durable_epoch.store(current_epoch, std::memory_order_release);
        page->local_durable_dirty_start.store(0, std::memory_order_release);
        page->local_durable_dirty_end.store(0, std::memory_order_release);
        tachyon_clear_local_durable_dirty_chunks(page, std::memory_order_release);
        page->committed_epoch.store(current_epoch, std::memory_order_release);
        page->state.store(PageState::READY, std::memory_order_release);
        emit_lt2_read_miss_trace(
            std::cout,
            "ready",
            enable_spear_prefetch ? "read_miss_pool" : "prefetch_pool",
            meta,
            meta_offset,
            page,
            page_offset,
            !enable_spear_prefetch,
            " zero_length=1");
        release_reader_pin();
        return;
    }

    char* data_ptr = static_cast<char*>(shm.get_ptr(page->data_offset));
    if (!data_ptr) {
        rollback_fetching_page("manifest_data_ptr_null");
        release_reader_pin();
        return;
    }

    uint64_t bytes_copied = 0;
    for (const auto& segment : manifest_plan.segments) {
        if (segment.logical_length > (std::numeric_limits<uint64_t>::max() - bytes_copied)) {
            rollback_fetching_page("manifest_copy_overflow");
            release_reader_pin();
            return;
        }

        if (segment.source ==
            tachyon::worker::manifest_journal::ManifestReadSource::EXTENT) {
            if (!segment.payload) {
                rollback_fetching_page("manifest_extent_payload_missing");
                release_reader_pin();
                return;
            }

            const uint64_t payload_size = static_cast<uint64_t>(segment.payload->size());
            if (segment.payload_offset >
                (std::numeric_limits<uint64_t>::max() - segment.logical_length)) {
                rollback_fetching_page("manifest_extent_payload_bounds");
                release_reader_pin();
                return;
            }
            const uint64_t payload_end = segment.payload_offset + segment.logical_length;
            if (payload_end > payload_size) {
                rollback_fetching_page("manifest_extent_payload_bounds");
                release_reader_pin();
                return;
            }

            std::memcpy(
                data_ptr + bytes_copied,
                segment.payload->data() + segment.payload_offset,
                static_cast<size_t>(segment.logical_length));
            bytes_copied += segment.logical_length;
            continue;
        }

        if (segment.source ==
            tachyon::worker::manifest_journal::ManifestReadSource::ZERO_FILL) {
            std::memset(data_ptr + bytes_copied, 0, static_cast<size_t>(segment.logical_length));
            bytes_copied += segment.logical_length;
            continue;
        }

        if (segment.source ==
            tachyon::worker::manifest_journal::ManifestReadSource::WAL) {
            tachyon::core::local_wal::DurableRangeRef ref{};
            ref.tx_id = segment.wal_tx_id;
            ref.wal_record_offset = segment.wal_record_offset;
            ref.wal_payload_offset = segment.wal_payload_offset;
            ref.wal_payload_length = segment.logical_length;
            ref.logical_offset = segment.logical_offset;
            ref.logical_length = segment.logical_length;
            ref.write_epoch = segment.write_epoch;
            std::vector<char> wal_bytes;
            std::string wal_error;
            if (!tachyon::core::local_wal::read_durable_range_ref(
                    TachyonConfig::Get().local_wal_path,
                    ref,
                    &wal_bytes,
                    &wal_error) ||
                wal_bytes.size() != static_cast<size_t>(segment.logical_length)) {
                rollback_fetching_page("manifest_wal_read_failed");
                release_reader_pin();
                return;
            }
            std::memcpy(
                data_ptr + bytes_copied,
                wal_bytes.data(),
                static_cast<size_t>(segment.logical_length));
            bytes_copied += segment.logical_length;
            continue;
        }

        if (segment.logical_offset >
                (std::numeric_limits<uint64_t>::max() - segment.logical_length) ||
            segment.logical_length == 0) {
            rollback_fetching_page("manifest_base_range_overflow");
            release_reader_pin();
            return;
        }
        const uint64_t segment_end = segment.logical_offset + segment.logical_length - 1;

        Aws::S3::Model::GetObjectRequest request;
        request.SetBucket(bucket_name.c_str());
        request.SetKey(key_name);

        std::stringstream range_ss;
        range_ss << "bytes=" << segment.logical_offset << "-" << segment_end;
        request.SetRange(range_ss.str().c_str());

        {
            std::ostringstream trace_extra;
            trace_extra << " range_start=" << segment.logical_offset
                        << " range_end=" << segment_end
                        << " source=manifest_base";
            emit_lt2_read_miss_trace(
                std::cout,
                "get_start",
                enable_spear_prefetch ? "read_miss_pool" : "prefetch_pool",
                meta,
                meta_offset,
                page,
                page_offset,
                !enable_spear_prefetch,
                trace_extra.str());
        }

        auto outcome = s3_client.GetObject(request);
        if (!outcome.IsSuccess()) {
            std::cerr << "[Worker] S3 GetObject Failed: " << outcome.GetError().GetMessage() << std::endl;
            std::ostringstream trace_extra;
            trace_extra << " result=error"
                        << " http_code=" << static_cast<int>(outcome.GetError().GetResponseCode())
                        << " error=" << sanitize_obs_value(outcome.GetError().GetMessage());
            emit_lt2_read_miss_trace(
                std::cerr,
                "get_done",
                enable_spear_prefetch ? "read_miss_pool" : "prefetch_pool",
                meta,
                meta_offset,
                page,
                page_offset,
                !enable_spear_prefetch,
                trace_extra.str());
            rollback_fetching_page("manifest_base_get_error");
            release_reader_pin();
            return;
        }

        auto& stream = outcome.GetResult().GetBody();
        stream.read(
            data_ptr + bytes_copied,
            static_cast<std::streamsize>(segment.logical_length));
        const uint64_t bytes_read = static_cast<uint64_t>(stream.gcount());
        if (bytes_read != segment.logical_length) {
            rollback_fetching_page("manifest_base_short_read");
            release_reader_pin();
            return;
        }

        g_bench_q3_range_get_bytes.fetch_add(bytes_read, std::memory_order_acq_rel);
        g_bench_q3_range_get_requests.fetch_add(1, std::memory_order_acq_rel);
        bytes_copied += bytes_read;

        {
            std::ostringstream trace_extra;
            trace_extra << " result=success"
                        << " expected_bytes=" << segment.logical_length
                        << " bytes_read=" << bytes_read
                        << " source=manifest_base";
            emit_lt2_read_miss_trace(
                std::cout,
                "get_done",
                enable_spear_prefetch ? "read_miss_pool" : "prefetch_pool",
                meta,
                meta_offset,
                page,
                page_offset,
                !enable_spear_prefetch,
                trace_extra.str());
        }
    }

    if (bytes_copied != manifest_plan.planned_bytes) {
        rollback_fetching_page("manifest_planned_length_mismatch");
        release_reader_pin();
        return;
    }

    page->data_len = static_cast<uint32_t>(bytes_copied);
    const uint32_t current_epoch = page->write_epoch.load(std::memory_order_acquire);
    page->local_durable_epoch.store(current_epoch, std::memory_order_release);
    page->local_durable_dirty_start.store(0, std::memory_order_release);
    page->local_durable_dirty_end.store(0, std::memory_order_release);
    tachyon_clear_local_durable_dirty_chunks(page, std::memory_order_release);
    page->committed_epoch.store(current_epoch, std::memory_order_release);
    page->state.store(PageState::READY, std::memory_order_release);
    emit_lt2_read_miss_trace(
        std::cout,
        "ready",
        enable_spear_prefetch ? "read_miss_pool" : "prefetch_pool",
        meta,
        meta_offset,
        page,
        page_offset,
        !enable_spear_prefetch);
    if (enable_spear_prefetch && maybe_issue_spear_prefetch_fn) {
        const uint32_t current_page_idx = static_cast<uint32_t>(page->file_offset / config.page_size);
        maybe_issue_spear_prefetch_fn(
            shm,
            allocator,
            prefetch_pool,
            meta,
            meta_offset,
            current_page_idx,
            config.page_size);
    }
    release_reader_pin();
}

void run_shm_only_event_loop(SharedMemoryManager& shm,
                             SuperBlock* sb,
                             std::atomic<bool>& running,
                             void (*acknowledge_sync_request_fn)(FileMeta*, uint32_t, int)) {
    while (running.load(std::memory_order_relaxed)) {
        ManifestBufferEvent evt;
        if (!sb->ring_buffer.pop(evt)) {
            std::this_thread::sleep_for(std::chrono::milliseconds(1));
            continue;
        }

        const ManifestEventType type = evt.type.load(std::memory_order_relaxed);
        record_bench_q3_event(type);
        if (handle_shm_only_sync_event(
                shm,
                sb,
                type,
                evt.payload_offset,
                evt.meta_offset,
                acknowledge_sync_request_fn)) {
            continue;
        } else if (type == ManifestEventType::PUBLISH_RESULT) {
            continue;
        } else if (type == ManifestEventType::PUBLISH_INTENT) {
            continue;
        } else if (type == ManifestEventType::READER_PIN_ACCOUNTING) {
            rollback_shm_only_read_miss_page(shm, sb, evt.payload_offset);
            std::cerr << "[Worker][shm_only] READ_MISS unsupported without persistence; rolling page back."
                      << std::endl;
        }
    }
}
