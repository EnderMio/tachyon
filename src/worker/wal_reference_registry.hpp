#pragma once

#include <cstdint>
#include <filesystem>
#include <mutex>
#include <string>
#include <unordered_map>
#include <unordered_set>
#include <vector>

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

    void mark_refs_published(
        const std::vector<tachyon::core::local_wal::DurableRangeRef>& refs);
    void snapshot_pending_refs(
        std::vector<tachyon::core::local_wal::DurableRangeRef>* out_refs) const;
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

    struct RefKey {
        uint32_t file_id{0};
        uint64_t tx_id{0};
        uint64_t wal_record_offset{0};
        uint64_t wal_payload_offset{0};
        uint64_t wal_payload_length{0};
        uint64_t logical_offset{0};
        uint64_t logical_length{0};
        uint32_t write_epoch{0};

        bool operator==(const RefKey& other) const {
            return file_id == other.file_id &&
                   tx_id == other.tx_id &&
                   wal_record_offset == other.wal_record_offset &&
                   wal_payload_offset == other.wal_payload_offset &&
                   wal_payload_length == other.wal_payload_length &&
                   logical_offset == other.logical_offset &&
                   logical_length == other.logical_length &&
                   write_epoch == other.write_epoch;
        }
    };

    struct RefKeyHash {
        size_t operator()(const RefKey& key) const;
    };

    static RefKey ref_key_from_ref(const tachyon::core::local_wal::DurableRangeRef& ref);

    mutable std::mutex mutex_;
    std::unordered_map<Key, tachyon::core::local_wal::DurableRangeRef, KeyHash> refs_;
    std::unordered_map<RefKey, tachyon::core::local_wal::DurableRangeRef, RefKeyHash> pending_refs_;
    std::unordered_set<RefKey, RefKeyHash> published_refs_;
};

WalReferenceRegistry& global_wal_reference_registry();

}  // namespace tachyon::worker
