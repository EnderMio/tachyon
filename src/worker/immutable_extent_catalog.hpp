#pragma once

#include <atomic>
#include <cstddef>
#include <cstdint>
#include <filesystem>
#include <memory>
#include <mutex>
#include <string>
#include <unordered_map>
#include <vector>

#include "worker/manifest_extent_source.hpp"

namespace tachyon::worker {

struct ImmutableExtentRecord {
    uint64_t extent_id{0};
    uint32_t meta_offset{0};
    uint64_t logical_offset{0};
    uint64_t logical_length{0};
    uint64_t storage_offset{0};
    uint64_t storage_length{0};
    uint64_t durable_payload_offset{0};
    uint64_t durable_payload_length{0};
    ManifestExtentSource source{ManifestExtentSource::PAYLOAD_STORE};
    uint64_t source_offset{0};
    uint64_t source_length{0};
    uint64_t wal_tx_id{0};
    uint64_t wal_record_offset{0};
    uint64_t wal_payload_offset{0};
    uint64_t wal_payload_length{0};
    uint32_t write_epoch{0};
};

struct ImmutableExtentView {
    ImmutableExtentRecord record{};
    uint64_t payload_offset{0};
    std::shared_ptr<const std::vector<char>> payload;
};

struct ImmutableExtentStageRequest {
    uint64_t logical_offset{0};
    uint64_t storage_offset{0};
    const char* bytes{nullptr};
    size_t length{0};
    uint32_t write_epoch{0};
};

struct ImmutableExtentAliasRequest {
    uint64_t logical_offset{0};
    uint64_t logical_length{0};
    uint64_t storage_offset{0};
    uint64_t storage_length{0};
    uint64_t durable_payload_offset{0};
    uint64_t durable_payload_length{0};
    ManifestExtentSource source{ManifestExtentSource::PAYLOAD_STORE};
    uint64_t source_offset{0};
    uint64_t source_length{0};
    uint64_t wal_tx_id{0};
    uint64_t wal_record_offset{0};
    uint64_t wal_payload_offset{0};
    uint64_t wal_payload_length{0};
    uint32_t write_epoch{0};
    uint64_t payload_offset{0};
    std::shared_ptr<const std::vector<char>> payload;
};

struct ImmutableExtentCatalogMetrics {
    uint64_t payload_store_fsync_count{0};
    uint64_t staged_record_journal_fsync_count{0};
};

class ImmutableExtentCatalog {
public:
    explicit ImmutableExtentCatalog(std::filesystem::path journal_path);

    bool stage_extent(uint32_t meta_offset,
                      uint64_t logical_offset,
                      uint64_t storage_offset,
                      const char* bytes,
                      size_t length,
                      uint64_t* out_extent_id,
                      std::string* error);
    bool stage_extents(uint32_t meta_offset,
                       const std::vector<ImmutableExtentStageRequest>& requests,
                       std::vector<uint64_t>* out_extent_ids,
                       std::string* error);
    bool stage_extents_deferred_journal(uint32_t meta_offset,
                                        const std::vector<ImmutableExtentStageRequest>& requests,
                                        std::vector<uint64_t>* out_extent_ids,
                                        std::string* error);
    bool create_extent_aliases(uint32_t meta_offset,
                               const std::vector<ImmutableExtentAliasRequest>& requests,
                               std::vector<ImmutableExtentView>* out_aliases,
                               std::string* error);

    std::vector<ImmutableExtentView> snapshot_staged_extents(uint32_t meta_offset) const;
    std::vector<ImmutableExtentRecord> snapshot_deferred_staged_records(uint32_t meta_offset) const;
    bool materialize_staged_range(uint32_t meta_offset,
                                  uint64_t logical_offset,
                                  uint64_t logical_length,
                                  std::vector<char>* out_bytes,
                                  std::string* error) const;

    bool try_get_extent(uint64_t extent_id, ImmutableExtentView* out_extent) const;
    bool hydrate_extent_view(const ImmutableExtentRecord& record,
                             ImmutableExtentView* out_extent,
                             std::string* error) const;

    void discard_staged_extents(uint32_t meta_offset);
    ImmutableExtentCatalogMetrics metrics() const;
    void observe_extent_id(uint64_t extent_id);

private:
    struct ExtentEntry {
        ImmutableExtentRecord record{};
        uint64_t payload_offset{0};
        std::shared_ptr<const std::vector<char>> payload;
    };
    struct PayloadAppendRequest {
        const char* bytes{nullptr};
        size_t length{0};
    };

    static bool checked_add_u64(uint64_t lhs, uint64_t rhs, uint64_t* out_value);
    static std::filesystem::path default_payload_store_path(
        const std::filesystem::path& journal_path);
    uint64_t allocate_extent_id_unlocked();
    bool append_staged_records_to_journal(const std::vector<ImmutableExtentRecord>& records,
                                          std::string* error) const;
    bool append_payload_bytes(const char* bytes,
                              size_t length,
                              uint64_t* out_storage_offset,
                              std::string* error) const;
    bool append_payload_batch(const std::vector<PayloadAppendRequest>& payloads,
                              std::vector<uint64_t>* out_storage_offsets,
                              std::string* error) const;
    bool stage_extents_impl(uint32_t meta_offset,
                            const std::vector<ImmutableExtentStageRequest>& requests,
                            bool defer_journal_records,
                            std::vector<uint64_t>* out_extent_ids,
                            std::string* error);
    bool load_payload_bytes(uint64_t storage_offset,
                            uint64_t storage_length,
                            std::shared_ptr<const std::vector<char>>* out_payload,
                            std::string* error) const;

    mutable std::mutex mutex_;
    std::filesystem::path journal_path_;
    std::filesystem::path payload_store_path_;
    uint64_t next_extent_id_{1};
    std::unordered_map<uint64_t, ExtentEntry> entries_by_id_;
    std::unordered_map<uint32_t, std::vector<uint64_t>> file_extent_ids_;
    std::unordered_map<uint32_t, std::vector<ImmutableExtentRecord>>
        deferred_journal_records_by_meta_offset_;
    mutable std::atomic<uint64_t> payload_store_fsync_count_{0};
    mutable std::atomic<uint64_t> staged_record_journal_fsync_count_{0};
};

}
