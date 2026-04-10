#pragma once

#include <cstddef>
#include <cstdint>
#include <filesystem>
#include <memory>
#include <mutex>
#include <string>
#include <unordered_map>
#include <vector>

namespace tachyon::worker {

struct ImmutableExtentRecord {
    uint64_t extent_id{0};
    uint32_t meta_offset{0};
    uint64_t logical_offset{0};
    uint64_t logical_length{0};
    uint64_t storage_offset{0};
    uint64_t storage_length{0};
};

struct ImmutableExtentView {
    ImmutableExtentRecord record{};
    uint64_t payload_offset{0};
    std::shared_ptr<const std::vector<char>> payload;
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

    std::vector<ImmutableExtentView> snapshot_staged_extents(uint32_t meta_offset) const;

    bool try_get_extent(uint64_t extent_id, ImmutableExtentView* out_extent) const;

    void discard_staged_extents(uint32_t meta_offset);

private:
    struct ExtentEntry {
        ImmutableExtentRecord record{};
        uint64_t payload_offset{0};
        std::shared_ptr<const std::vector<char>> payload;
    };

    static bool checked_add_u64(uint64_t lhs, uint64_t rhs, uint64_t* out_value);
    uint64_t allocate_extent_id_unlocked();
    bool append_staged_record_to_journal(const ImmutableExtentRecord& record, std::string* error) const;

    mutable std::mutex mutex_;
    std::filesystem::path journal_path_;
    uint64_t next_extent_id_{1};
    std::unordered_map<uint64_t, ExtentEntry> entries_by_id_;
    std::unordered_map<uint32_t, std::vector<uint64_t>> file_extent_ids_;
};

}
