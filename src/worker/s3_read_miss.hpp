#pragma once

#include <atomic>
#include <cstddef>
#include <filesystem>
#include <memory>
#include <mutex>
#include <ostream>
#include <string>
#include <unordered_map>
#include <vector>

#include <aws/core/http/HttpTypes.h>
#include <aws/s3/S3Client.h>

#include "core/allocator.hpp"
#include "core/config.hpp"
#include "core/file_registry.hpp"
#include "core/layout.hpp"
#include "core/shm_manager.hpp"
#include "worker/manifest_journal.hpp"

class BackgroundFlushPool;

struct ReadMissManifestPlan {
    std::vector<tachyon::worker::manifest_journal::ManifestReadSegment> segments;
    uint64_t planned_bytes{0};
    uint64_t reader_pin_token{0};
};

using ReadMissSpearPrefetchFn = void (*)(
    SharedMemoryManager&,
    PageAllocator&,
    BackgroundFlushPool*,
    FileMeta*,
    uint32_t,
    uint32_t,
    size_t);

bool plan_read_miss_from_visible_manifest(uint32_t meta_offset,
                                          uint64_t logical_offset,
                                          uint64_t max_length,
                                          ReadMissManifestPlan* out_plan,
                                          std::string* error);
void release_read_miss_manifest_pin(uint32_t meta_offset, uint64_t pin_token);

TachyonError map_http_code_to_tachyon_error(Aws::Http::HttpResponseCode code);
bool ensure_bucket_exists(Aws::S3::S3Client& client,
                          const std::string& bucket,
                          TachyonError* out_error);
void sync_s3_to_registry(Aws::S3::S3Client& client,
                         const std::string& bucket,
                         FileRegistry& registry);
bool is_shm_only_persistence_mode(const TachyonConfig& config);
void rollback_shm_only_read_miss_page(SharedMemoryManager& shm,
                                      const SuperBlock* sb,
                                      uint32_t page_offset);
void rollback_fetching_read_miss_page(SharedMemoryManager& shm,
                                      const SuperBlock* sb,
                                      uint32_t page_offset);
std::string sanitize_obs_value(const std::string& raw);
bool should_trace_lt2_read_miss(const FileMeta* meta);
void emit_lt2_read_miss_trace(std::ostream& os,
                              const char* stage,
                              const char* pool_name,
                              const FileMeta* meta,
                              uint32_t meta_offset,
                              const Page* page,
                              uint32_t page_offset,
                              bool is_speculative,
                              const std::string& extra = std::string());
void handle_read_miss(Aws::S3::S3Client& s3_client,
                      SharedMemoryManager& shm,
                      const std::string& bucket_name,
                      uint32_t page_offset,
                      uint32_t meta_offset,
                      PageAllocator& allocator,
                      BackgroundFlushPool* prefetch_pool,
                      bool enable_spear_prefetch,
                      ReadMissSpearPrefetchFn maybe_issue_spear_prefetch_fn = nullptr);
void run_shm_only_event_loop(SharedMemoryManager& shm,
                             SuperBlock* sb,
                             std::atomic<bool>& running,
                             void (*acknowledge_sync_request_fn)(FileMeta*, uint32_t, int));
