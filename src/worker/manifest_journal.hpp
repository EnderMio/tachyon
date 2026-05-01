#pragma once

#include <cstdint>
#include <filesystem>
#include <functional>
#include <memory>
#include <mutex>
#include <string>
#include <unordered_map>
#include <vector>

#include "core/local_wal.hpp"
#include "core/layout.hpp"
#include "worker/immutable_extent_catalog.hpp"
#include "worker/manifest_extent_source.hpp"

namespace tachyon::worker::manifest_journal {

using tachyon::worker::ManifestExtentSource;

enum class ManifestJournalLoadStatus : uint8_t {
    OK = 0,
    IO_ERROR = 1,
    CORRUPTED = 2
};

struct ManifestStagedExtentRecord {
    uint64_t extent_id{0};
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

struct ManifestPublishedGenerationRecord {
    uint32_t meta_offset{0};
    ManifestGenerationId generation{};
    uint64_t visible_file_size{0};
    bool persisted_base_visible{false};
    bool visible_extent_ids_are_delta{false};
    std::vector<ManifestStagedExtentRecord> staged_extent_records;
    std::vector<uint64_t> visible_extent_ids;
    std::vector<uint64_t> retired_extent_ids;
};

struct ManifestRecoveredFileState {
    bool has_visible_generation{false};
    ManifestGenerationId visible_generation{};
    uint64_t visible_file_size{0};
    bool persisted_base_visible{false};
    std::vector<uint64_t> visible_extent_ids;
    std::vector<uint64_t> retired_extent_ids;
    std::vector<ManifestStagedExtentRecord> visible_extents;
};

struct ManifestJournalRecoveryState {
    bool has_visible_generation{false};
    ManifestGenerationId visible_generation{};
    uint64_t visible_file_size{0};
    bool persisted_base_visible{false};
    std::vector<uint64_t> visible_extent_ids;
    std::vector<uint64_t> retired_extent_ids;
    std::vector<ManifestStagedExtentRecord> visible_extents;
    std::unordered_map<uint32_t, ManifestRecoveredFileState> visible_heads_by_meta_offset;
    std::unordered_map<uint64_t, ManifestStagedExtentRecord> staged_extents_by_id;
    uint64_t durable_records_replayed{0};
    uint64_t published_generation_records_replayed{0};
};

struct ManifestVisibleExtent {
    PublishedExtentRecord extent{};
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

struct ManifestVisibleHead {
    bool has_visible_generation{false};
    ManifestGenerationId generation{};
    uint64_t visible_file_size{0};
    bool persisted_base_visible{false};
    std::vector<ManifestVisibleExtent> visible_extents;
    std::vector<uint64_t> retired_extent_ids;
};

enum class ManifestReadSource : uint8_t {
    EXTENT = 0,
    PERSISTED_BASE = 1,
    ZERO_FILL = 2,
    PAYLOAD_STORE = EXTENT,
    WAL = 3,
};

struct ManifestReadSegment {
    ManifestReadSource source{ManifestReadSource::EXTENT};
    uint64_t logical_offset{0};
    uint64_t logical_length{0};
    PublishedExtentRecord extent{};
    ManifestExtentSource extent_source{ManifestExtentSource::PAYLOAD_STORE};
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

bool resolve_read_segments_for_visible_manifest(const ManifestVisibleHead& visible_head,
                                                uint64_t logical_offset,
                                                uint64_t logical_length,
                                                std::vector<ManifestReadSegment>* out_segments,
                                                std::string* error);

using ManifestBudgetValidator = std::function<bool(const ManifestStageBudgetReservation&, std::string*)>;
using ManifestJournalAppender = std::function<bool(const std::filesystem::path&,
                                                   const ManifestPublishedGenerationRecord&,
                                                   std::string*)>;
using ManifestRecoveryFileIdResolver = std::function<bool(uint32_t meta_offset,
                                                          uint32_t* out_file_id,
                                                          std::string* error)>;

class ManifestPublicationState {
public:
    ManifestPublicationState(std::filesystem::path journal_path, ImmutableExtentCatalog* catalog);

    bool seed_visible_head(const ManifestJournalRecoveryState& recovery_state,
                           std::string* error = nullptr);
    bool seed_visible_head(const ManifestRecoveredFileState& recovery_state,
                           std::string* error = nullptr);
    void set_budget_validator(ManifestBudgetValidator validator);
    void set_journal_appender(ManifestJournalAppender appender);

    const ManifestVisibleHead& visible_head() const;
    bool copy_visible_generation(uint64_t generation,
                                 ManifestVisibleHead* out_visible_head,
                                 std::string* error) const;
    size_t retained_visible_generation_count() const;

    bool pin_visible_generation(uint64_t* out_pin_token,
                                ManifestReaderPinAccounting* out_accounting);
    void unpin_visible_generation(uint64_t pin_token,
                                  ManifestReaderPinAccounting* out_accounting);
    bool retain_remote_closeout_generation(uint64_t generation,
                                           std::string* error = nullptr);
    void release_remote_closeout_generation(uint64_t generation);
    ManifestReaderPinAccounting reader_pin_accounting() const;
    void collect_retained_wal_refs(
        std::vector<tachyon::core::local_wal::DurableRangeRef>* out_refs) const;

    bool publish(uint32_t meta_offset,
                 const ManifestGenerationId& generation,
                 uint64_t visible_file_size,
                 const ManifestStageBudgetReservation& reservation,
                 std::string* error);

private:
    struct ManifestPinnedGenerationStats {
        uint32_t visible_extent_count{0};
        uint64_t visible_bytes{0};
    };

    uint64_t visible_head_extent_bytes() const;
    ManifestReaderPinAccounting build_reader_pin_accounting_unlocked() const;
    void prune_unpinned_visible_generations_locked(uint64_t current_generation);

    std::filesystem::path journal_path_;
    ImmutableExtentCatalog* catalog_{nullptr};
    ManifestVisibleHead visible_head_{};
    std::unordered_map<uint64_t, ManifestVisibleHead> visible_generations_;
    ManifestBudgetValidator budget_validator_{};
    ManifestJournalAppender journal_appender_{};

    mutable std::mutex reader_pin_mutex_;
    uint64_t next_reader_pin_token_{1};
    std::unordered_map<uint64_t, uint64_t> reader_pin_token_to_generation_;
    std::unordered_map<uint64_t, uint32_t> reader_pins_by_generation_;
    std::unordered_map<uint64_t, uint32_t> remote_closeout_retains_by_generation_;
    std::unordered_map<uint64_t, ManifestPinnedGenerationStats> generation_stats_;
};

struct ManifestJournalLoadResult {
    ManifestJournalLoadStatus status{ManifestJournalLoadStatus::OK};
    bool ignored_torn_tail{false};
    std::string message;
};

std::filesystem::path default_manifest_journal_path(const std::string& shm_name);

bool append_manifest_staged_extent(const std::filesystem::path& journal_path,
                                   const ManifestStagedExtentRecord& record,
                                   std::string* error);

bool append_manifest_staged_extents(const std::filesystem::path& journal_path,
                                    const std::vector<ManifestStagedExtentRecord>& records,
                                    std::string* error);

bool append_manifest_published_generation(const std::filesystem::path& journal_path,
                                          const ManifestPublishedGenerationRecord& record,
                                          std::string* error);

ManifestJournalLoadResult load_manifest_recovery_state(const std::filesystem::path& journal_path,
                                                       ManifestJournalRecoveryState* out_state);

bool validate_manifest_recovery_wal_references(const ManifestJournalRecoveryState& recovery_state,
                                               const std::filesystem::path& wal_path,
                                               const ManifestRecoveryFileIdResolver& file_id_resolver,
                                               std::string* error);

}
