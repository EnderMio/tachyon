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
    next_refs.reserve(refs.size());
    for (const auto& ref : refs) {
        next_refs[Key{
            .file_id = ref.file_id,
            .logical_offset = ref.logical_offset,
            .logical_length = ref.logical_length,
            .write_epoch = ref.write_epoch,
        }] = ref;
    }

    std::lock_guard<std::mutex> guard(mutex_);
    refs_ = std::move(next_refs);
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

void WalReferenceRegistry::clear_file(uint32_t file_id) {
    std::lock_guard<std::mutex> guard(mutex_);
    for (auto it = refs_.begin(); it != refs_.end();) {
        if (it->first.file_id == file_id) {
            it = refs_.erase(it);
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
