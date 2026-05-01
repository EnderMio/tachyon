#include "worker/wal_reference_registry.hpp"

#include <utility>
#include <vector>

namespace tachyon::worker {

size_t WalReferenceRegistry::KeyHash::operator()(const Key& key) const {
    size_t value = static_cast<size_t>(key.file_id);
    value ^= static_cast<size_t>(key.logical_offset + 0x9e3779b97f4a7c15ULL + (value << 6) + (value >> 2));
    value ^= static_cast<size_t>(key.logical_length + 0x9e3779b97f4a7c15ULL + (value << 6) + (value >> 2));
    value ^= static_cast<size_t>(key.write_epoch + 0x9e3779b97f4a7c15ULL + (value << 6) + (value >> 2));
    return value;
}

size_t WalReferenceRegistry::RefKeyHash::operator()(const RefKey& key) const {
    size_t value = static_cast<size_t>(key.file_id);
    auto mix = [&value](uint64_t part) {
        value ^= static_cast<size_t>(
            part + 0x9e3779b97f4a7c15ULL +
            (static_cast<uint64_t>(value) << 6U) +
            (static_cast<uint64_t>(value) >> 2U));
    };
    mix(key.tx_id);
    mix(key.wal_record_offset);
    mix(key.wal_payload_offset);
    mix(key.wal_payload_length);
    mix(key.logical_offset);
    mix(key.logical_length);
    mix(key.write_epoch);
    return value;
}

WalReferenceRegistry::RefKey WalReferenceRegistry::ref_key_from_ref(
    const tachyon::core::local_wal::DurableRangeRef& ref) {
    return WalReferenceRegistry::RefKey{
        .file_id = ref.file_id,
        .tx_id = ref.tx_id,
        .wal_record_offset = ref.wal_record_offset,
        .wal_payload_offset = ref.wal_payload_offset,
        .wal_payload_length = ref.wal_payload_length,
        .logical_offset = ref.logical_offset,
        .logical_length = ref.logical_length,
        .write_epoch = ref.write_epoch,
    };
}

bool WalReferenceRegistry::reload_from_wal(const std::filesystem::path& wal_path,
                                           std::string* error) {
    std::vector<tachyon::core::local_wal::DurableRangeRef> refs;
    const auto load_result = tachyon::core::local_wal::load_durable_range_refs(wal_path, &refs);
    if (load_result.status != tachyon::core::local_wal::LoadStatus::OK) {
        if (error) {
            *error = "local wal ref load failed path=" + wal_path.string() +
                     " status=" + std::to_string(static_cast<uint32_t>(load_result.status)) +
                     " detail=" + load_result.message;
        }
        return false;
    }

    std::unordered_map<Key, tachyon::core::local_wal::DurableRangeRef, KeyHash> next_refs;
    std::unordered_map<RefKey, tachyon::core::local_wal::DurableRangeRef, RefKeyHash> all_refs;
    next_refs.reserve(refs.size());
    all_refs.reserve(refs.size());
    for (const auto& ref : refs) {
        const Key key{
            .file_id = ref.file_id,
            .logical_offset = ref.logical_offset,
            .logical_length = ref.logical_length,
            .write_epoch = ref.write_epoch,
        };
        next_refs[key] = ref;
        all_refs[ref_key_from_ref(ref)] = ref;
    }

    std::lock_guard<std::mutex> guard(mutex_);
    std::unordered_map<RefKey, tachyon::core::local_wal::DurableRangeRef, RefKeyHash> next_pending_refs;
    next_pending_refs.reserve(all_refs.size());
    for (const auto& entry : all_refs) {
        if (published_refs_.find(entry.first) == published_refs_.end()) {
            next_pending_refs[entry.first] = entry.second;
        }
    }
    refs_ = std::move(next_refs);
    pending_refs_ = std::move(next_pending_refs);
    if (error) {
        error->clear();
    }
    return true;
}

bool WalReferenceRegistry::lookup(uint32_t file_id,
                                  uint64_t logical_offset,
                                  uint64_t logical_length,
                                  uint32_t write_epoch,
                                  tachyon::core::local_wal::DurableRangeRef* out_ref) const {
    if (out_ref) {
        *out_ref = {};
    }

    std::lock_guard<std::mutex> guard(mutex_);
    const auto it = refs_.find(Key{
        .file_id = file_id,
        .logical_offset = logical_offset,
        .logical_length = logical_length,
        .write_epoch = write_epoch,
    });
    if (it == refs_.end()) {
        return false;
    }
    if (out_ref) {
        *out_ref = it->second;
    }
    return true;
}

void WalReferenceRegistry::mark_refs_published(
    const std::vector<tachyon::core::local_wal::DurableRangeRef>& refs) {
    std::lock_guard<std::mutex> guard(mutex_);
    for (const auto& ref : refs) {
        const RefKey key = ref_key_from_ref(ref);
        published_refs_.insert(key);
        pending_refs_.erase(key);
    }
}

void WalReferenceRegistry::snapshot_pending_refs(
    std::vector<tachyon::core::local_wal::DurableRangeRef>* out_refs) const {
    if (!out_refs) {
        return;
    }
    std::lock_guard<std::mutex> guard(mutex_);
    out_refs->clear();
    out_refs->reserve(pending_refs_.size());
    for (const auto& entry : pending_refs_) {
        out_refs->push_back(entry.second);
    }
}

void WalReferenceRegistry::clear_file(uint32_t file_id) {
    std::lock_guard<std::mutex> guard(mutex_);
    for (auto it = refs_.begin(); it != refs_.end();) {
        if (it->first.file_id == file_id) {
            it = refs_.erase(it);
        } else {
            ++it;
        }
    }
    for (auto it = pending_refs_.begin(); it != pending_refs_.end();) {
        if (it->first.file_id == file_id) {
            it = pending_refs_.erase(it);
        } else {
            ++it;
        }
    }
    for (auto it = published_refs_.begin(); it != published_refs_.end();) {
        if (it->file_id == file_id) {
            it = published_refs_.erase(it);
        } else {
            ++it;
        }
    }
}

WalReferenceRegistry& global_wal_reference_registry() {
    static WalReferenceRegistry registry;
    return registry;
}

}  // namespace tachyon::worker
