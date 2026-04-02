#pragma once

#include <cstdint>
#include <filesystem>
#include <functional>
#include <memory>
#include <string>
#include <vector>

#include "core/layout.hpp"
#include "worker/immutable_extent_catalog.hpp"

namespace tachyon::worker::manifest_journal {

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
};

struct ManifestPublishedGenerationRecord {
    ManifestGenerationId generation{};
    uint64_t visible_file_size{0};
    std::vector<uint64_t> visible_extent_ids;
    std::vector<uint64_t> retired_extent_ids;
};

struct ManifestJournalRecoveryState {
    bool has_visible_generation{false};
    ManifestGenerationId visible_generation{};
    uint64_t visible_file_size{0};
    std::vector<uint64_t> visible_extent_ids;
    std::vector<uint64_t> retired_extent_ids;
    std::vector<ManifestStagedExtentRecord> visible_extents;
    uint64_t durable_records_replayed{0};
    uint64_t published_generation_records_replayed{0};
};

struct ManifestVisibleExtent {
    PublishedExtentRecord extent{};
    uint64_t payload_offset{0};
    std::shared_ptr<const std::vector<char>> payload;
};

struct ManifestVisibleHead {
    bool has_visible_generation{false};
    ManifestGenerationId generation{};
    uint64_t visible_file_size{0};
    std::vector<ManifestVisibleExtent> visible_extents;
    std::vector<uint64_t> retired_extent_ids;
};

using ManifestBudgetValidator = std::function<bool(const ManifestStageBudgetReservation&, std::string*)>;
using ManifestJournalAppender = std::function<bool(const std::filesystem::path&,
                                                   const ManifestPublishedGenerationRecord&,
                                                   std::string*)>;

class ManifestPublicationState {
public:
    ManifestPublicationState(std::filesystem::path journal_path, ImmutableExtentCatalog* catalog);

    void seed_visible_head(const ManifestJournalRecoveryState& recovery_state);
    void set_budget_validator(ManifestBudgetValidator validator);
    void set_journal_appender(ManifestJournalAppender appender);

    const ManifestVisibleHead& visible_head() const;

    bool publish(uint32_t meta_offset,
                 const ManifestGenerationId& generation,
                 uint64_t visible_file_size,
                 const ManifestStageBudgetReservation& reservation,
                 std::string* error);

private:
    std::filesystem::path journal_path_;
    ImmutableExtentCatalog* catalog_{nullptr};
    ManifestVisibleHead visible_head_{};
    ManifestBudgetValidator budget_validator_{};
    ManifestJournalAppender journal_appender_{};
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

bool append_manifest_published_generation(const std::filesystem::path& journal_path,
                                          const ManifestPublishedGenerationRecord& record,
                                          std::string* error);

ManifestJournalLoadResult load_manifest_recovery_state(const std::filesystem::path& journal_path,
                                                       ManifestJournalRecoveryState* out_state);

}
