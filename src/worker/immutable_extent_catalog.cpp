#include "worker/immutable_extent_catalog.hpp"

#include <algorithm>
#include <cstring>

#include "worker/manifest_journal.hpp"

namespace tachyon::worker {

namespace {

bool range_overlap(uint64_t lhs_start,
                   uint64_t lhs_len,
                   uint64_t rhs_start,
                   uint64_t rhs_len) {
    if (lhs_len == 0 || rhs_len == 0) {
        return false;
    }
    const uint64_t lhs_end = lhs_start + lhs_len;
    const uint64_t rhs_end = rhs_start + rhs_len;
    return lhs_start < rhs_end && rhs_start < lhs_end;
}

}

ImmutableExtentCatalog::ImmutableExtentCatalog(std::filesystem::path journal_path)
    : journal_path_(std::move(journal_path)) {}

bool ImmutableExtentCatalog::checked_add_u64(uint64_t lhs, uint64_t rhs, uint64_t* out_value) {
    if (!out_value) {
        return false;
    }
    if (lhs > UINT64_MAX - rhs) {
        return false;
    }
    *out_value = lhs + rhs;
    return true;
}

uint64_t ImmutableExtentCatalog::allocate_extent_id_unlocked() {
    return next_extent_id_++;
}

bool ImmutableExtentCatalog::append_staged_record_to_journal(const ImmutableExtentRecord& record,
                                                             std::string* error) const {
    if (journal_path_.empty()) {
        return true;
    }
    manifest_journal::ManifestStagedExtentRecord durable{};
    durable.extent_id = record.extent_id;
    durable.logical_offset = record.logical_offset;
    durable.logical_length = record.logical_length;
    durable.storage_offset = record.storage_offset;
    durable.storage_length = record.storage_length;
    return manifest_journal::append_manifest_staged_extent(journal_path_, durable, error);
}

bool ImmutableExtentCatalog::stage_extent(uint32_t meta_offset,
                                          uint64_t logical_offset,
                                          uint64_t storage_offset,
                                          const char* bytes,
                                          size_t length,
                                          uint64_t* out_extent_id,
                                          std::string* error) {
    if (out_extent_id) {
        *out_extent_id = 0;
    }
    if (bytes == nullptr) {
        if (error) {
            *error = "immutable extent staging bytes cannot be null";
        }
        return false;
    }
    if (length == 0) {
        if (error) {
            *error = "immutable extent staging length cannot be zero";
        }
        return false;
    }

    uint64_t logical_end = 0;
    if (!checked_add_u64(logical_offset, static_cast<uint64_t>(length), &logical_end)) {
        if (error) {
            *error = "immutable extent logical range overflow";
        }
        return false;
    }

    auto staged_payload = std::make_shared<std::vector<char>>(length);
    std::memcpy(staged_payload->data(), bytes, length);

    std::lock_guard<std::mutex> guard(mutex_);

    std::vector<ExtentEntry> existing;
    {
        auto file_it = file_extent_ids_.find(meta_offset);
        if (file_it != file_extent_ids_.end()) {
            existing.reserve(file_it->second.size());
            for (uint64_t extent_id : file_it->second) {
                auto entry_it = entries_by_id_.find(extent_id);
                if (entry_it != entries_by_id_.end()) {
                    existing.push_back(entry_it->second);
                }
            }
        }
    }

    std::vector<ExtentEntry> normalized;
    normalized.reserve(existing.size() + 1);
    for (const ExtentEntry& entry : existing) {
        const uint64_t entry_start = entry.record.logical_offset;
        const uint64_t entry_len = entry.record.logical_length;
        if (!range_overlap(entry_start,
                           entry_len,
                           logical_offset,
                           static_cast<uint64_t>(length))) {
            normalized.push_back(entry);
            continue;
        }

        const uint64_t entry_end = entry_start + entry_len;
        const bool keep_left = entry_start < logical_offset;
        const bool keep_right = entry_end > logical_end;

        if (keep_left) {
            ExtentEntry left = entry;
            left.record.logical_length = logical_offset - entry_start;
            left.record.storage_length = left.record.logical_length;
            normalized.push_back(left);
        }

        if (keep_right) {
            const uint64_t right_start = logical_end;
            const uint64_t right_shift = right_start - entry_start;
            ExtentEntry right = entry;
            right.record.logical_offset = right_start;
            right.record.logical_length = entry_end - right_start;
            right.record.storage_offset = entry.record.storage_offset + right_shift;
            right.record.storage_length = right.record.logical_length;
            right.payload_offset = entry.payload_offset + right_shift;
            if (keep_left) {
                right.record.extent_id = allocate_extent_id_unlocked();
            }
            normalized.push_back(right);
        }
    }

    const uint64_t staged_extent_id = allocate_extent_id_unlocked();
    ExtentEntry staged{};
    staged.record.extent_id = staged_extent_id;
    staged.record.meta_offset = meta_offset;
    staged.record.logical_offset = logical_offset;
    staged.record.logical_length = static_cast<uint64_t>(length);
    staged.record.storage_offset = storage_offset;
    staged.record.storage_length = static_cast<uint64_t>(length);
    staged.payload_offset = 0;
    staged.payload = staged_payload;
    normalized.push_back(staged);

    std::sort(
        normalized.begin(),
        normalized.end(),
        [](const ExtentEntry& lhs, const ExtentEntry& rhs) {
            if (lhs.record.logical_offset != rhs.record.logical_offset) {
                return lhs.record.logical_offset < rhs.record.logical_offset;
            }
            return lhs.record.extent_id < rhs.record.extent_id;
        });

    for (const ExtentEntry& entry : normalized) {
        if (!append_staged_record_to_journal(entry.record, error)) {
            return false;
        }
    }

    auto old_ids_it = file_extent_ids_.find(meta_offset);
    if (old_ids_it != file_extent_ids_.end()) {
        for (uint64_t old_id : old_ids_it->second) {
            entries_by_id_.erase(old_id);
        }
    }

    auto& file_ids = file_extent_ids_[meta_offset];
    file_ids.clear();
    file_ids.reserve(normalized.size());
    for (const ExtentEntry& entry : normalized) {
        entries_by_id_[entry.record.extent_id] = entry;
        file_ids.push_back(entry.record.extent_id);
    }

    if (out_extent_id) {
        *out_extent_id = staged_extent_id;
    }
    return true;
}

std::vector<ImmutableExtentView> ImmutableExtentCatalog::snapshot_staged_extents(uint32_t meta_offset) const {
    std::lock_guard<std::mutex> guard(mutex_);
    std::vector<ImmutableExtentView> snapshot;

    auto file_it = file_extent_ids_.find(meta_offset);
    if (file_it == file_extent_ids_.end()) {
        return snapshot;
    }

    snapshot.reserve(file_it->second.size());
    for (uint64_t extent_id : file_it->second) {
        auto entry_it = entries_by_id_.find(extent_id);
        if (entry_it == entries_by_id_.end()) {
            continue;
        }
        snapshot.push_back(ImmutableExtentView{
            .record = entry_it->second.record,
            .payload_offset = entry_it->second.payload_offset,
            .payload = entry_it->second.payload,
        });
    }
    return snapshot;
}

bool ImmutableExtentCatalog::try_get_extent(uint64_t extent_id, ImmutableExtentView* out_extent) const {
    if (!out_extent) {
        return false;
    }
    std::lock_guard<std::mutex> guard(mutex_);
    auto it = entries_by_id_.find(extent_id);
    if (it == entries_by_id_.end()) {
        return false;
    }
    out_extent->record = it->second.record;
    out_extent->payload_offset = it->second.payload_offset;
    out_extent->payload = it->second.payload;
    return true;
}

void ImmutableExtentCatalog::discard_staged_extents(uint32_t meta_offset) {
    std::lock_guard<std::mutex> guard(mutex_);
    auto it = file_extent_ids_.find(meta_offset);
    if (it == file_extent_ids_.end()) {
        return;
    }
    for (uint64_t extent_id : it->second) {
        entries_by_id_.erase(extent_id);
    }
    file_extent_ids_.erase(it);
}

}
