#pragma once

#include <cstdint>
#include <filesystem>
#include <mutex>
#include <string>
#include <unordered_map>

#include "core/local_wal.hpp"

namespace tachyon::worker {

class WalReferenceRegistry {
public:
    bool reload_from_wal(const std::filesystem::path& wal_path, std::string* error);

    bool lookup(uint32_t file_id,
                uint64_t logical_offset,
                uint64_t logical_length,
                uint32_t write_epoch,
                tachyon::core::local_wal::DurableRangeRef* out_ref) const;

    void clear_file(uint32_t file_id);

private:
    struct Key {
        uint32_t file_id{0};
        uint64_t logical_offset{0};
        uint64_t logical_length{0};
        uint32_t write_epoch{0};

        bool operator==(const Key& other) const {
            return file_id == other.file_id &&
                   logical_offset == other.logical_offset &&
                   logical_length == other.logical_length &&
                   write_epoch == other.write_epoch;
        }
    };

    struct KeyHash {
        size_t operator()(const Key& key) const;
    };

    mutable std::mutex mutex_;
    std::unordered_map<Key, tachyon::core::local_wal::DurableRangeRef, KeyHash> refs_;
};

WalReferenceRegistry& global_wal_reference_registry();

}  // namespace tachyon::worker
