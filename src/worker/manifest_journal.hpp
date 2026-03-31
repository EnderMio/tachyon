#pragma once

#include <cstdint>
#include <filesystem>
#include <string>
#include <vector>

#include "core/layout.hpp"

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
    std::vector<uint64_t> visible_extent_ids;
    std::vector<uint64_t> retired_extent_ids;
};

struct ManifestJournalRecoveryState {
    bool has_visible_generation{false};
    ManifestGenerationId visible_generation{};
    std::vector<uint64_t> visible_extent_ids;
    std::vector<uint64_t> retired_extent_ids;
    std::vector<ManifestStagedExtentRecord> visible_extents;
    uint64_t durable_records_replayed{0};
    uint64_t published_generation_records_replayed{0};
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
