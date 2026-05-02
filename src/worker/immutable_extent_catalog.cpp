#include "worker/immutable_extent_catalog.hpp"

#include <algorithm>
#include <cerrno>
#include <cstring>
#include <system_error>

#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>

#include "worker/manifest_journal.hpp"

namespace tachyon::worker {

namespace {

std::mutex& immutable_extent_payload_store_mutex() {
    static std::mutex mutex;
    return mutex;
}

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

bool write_all(int fd, const void* data, size_t size, std::string* error) {
    const auto* bytes = static_cast<const uint8_t*>(data);
    size_t written = 0;
    while (written < size) {
        const ssize_t rc = ::write(fd, bytes + written, size - written);
        if (rc < 0) {
            if (errno == EINTR) {
                continue;
            }
            if (error) {
                *error = "immutable extent payload write failed: errno=" + std::to_string(errno);
            }
            return false;
        }
        if (rc == 0) {
            if (error) {
                *error = "immutable extent payload write failed: zero bytes written";
            }
            return false;
        }
        written += static_cast<size_t>(rc);
    }
    return true;
}

bool read_all_at(int fd, uint64_t offset, void* out, size_t size, std::string* error) {
    auto* bytes = static_cast<uint8_t*>(out);
    size_t read_bytes = 0;
    while (read_bytes < size) {
        const ssize_t rc = ::pread(
            fd,
            bytes + read_bytes,
            size - read_bytes,
            static_cast<off_t>(offset + read_bytes));
        if (rc < 0) {
            if (errno == EINTR) {
                continue;
            }
            if (error) {
                *error = "immutable extent payload pread failed: errno=" + std::to_string(errno);
            }
            return false;
        }
        if (rc == 0) {
            if (error) {
                *error = "immutable extent payload pread failed: unexpected EOF";
            }
            return false;
        }
        read_bytes += static_cast<size_t>(rc);
    }
    return true;
}

}

ImmutableExtentCatalog::ImmutableExtentCatalog(std::filesystem::path journal_path)
    : journal_path_(std::move(journal_path)),
      payload_store_path_(default_payload_store_path(journal_path_)) {}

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

std::filesystem::path ImmutableExtentCatalog::default_payload_store_path(
    const std::filesystem::path& journal_path) {
    if (journal_path.empty()) {
        return {};
    }
    return journal_path.string() + ".payload";
}

uint64_t ImmutableExtentCatalog::allocate_extent_id_unlocked() {
    return next_extent_id_++;
}

bool ImmutableExtentCatalog::append_staged_records_to_journal(
    const std::vector<ImmutableExtentRecord>& records,
    std::string* error) const {
    if (journal_path_.empty()) {
        return true;
    }
    std::vector<manifest_journal::ManifestStagedExtentRecord> durable_records;
    durable_records.reserve(records.size());
    for (const ImmutableExtentRecord& record : records) {
        manifest_journal::ManifestStagedExtentRecord durable{};
        durable.extent_id = record.extent_id;
        durable.logical_offset = record.logical_offset;
        durable.logical_length = record.logical_length;
        durable.storage_offset = record.storage_offset;
        durable.storage_length = record.storage_length;
        durable.durable_payload_offset = record.durable_payload_offset;
        durable.durable_payload_length = record.durable_payload_length;
        durable.source = normalize_manifest_extent_source(record.source);
        durable.source_offset = record.source_offset;
        durable.source_length = record.source_length;
        durable.wal_tx_id = record.wal_tx_id;
        durable.wal_record_offset = record.wal_record_offset;
        durable.wal_payload_offset = record.wal_payload_offset;
        durable.wal_payload_length = record.wal_payload_length;
        durable.write_epoch = record.write_epoch;
        durable_records.push_back(durable);
    }
    if (!manifest_journal::append_manifest_staged_extents(journal_path_, durable_records, error)) {
        return false;
    }
    if (!durable_records.empty()) {
        staged_record_journal_fsync_count_.fetch_add(1, std::memory_order_relaxed);
    }
    return true;
}

bool ImmutableExtentCatalog::append_payload_bytes(const char* bytes,
                                                  size_t length,
                                                  uint64_t* out_storage_offset,
                                                  std::string* error) const {
    std::vector<uint64_t> offsets;
    const bool ok = append_payload_batch({PayloadAppendRequest{bytes, length}}, &offsets, error);
    if (out_storage_offset) {
        *out_storage_offset = offsets.empty() ? 0 : offsets.front();
    }
    return ok;
}

bool ImmutableExtentCatalog::append_payload_batch(const std::vector<PayloadAppendRequest>& payloads,
                                                  std::vector<uint64_t>* out_storage_offsets,
                                                  std::string* error) const {
    if (out_storage_offsets) {
        out_storage_offsets->clear();
    }
    if (payloads.empty()) {
        return true;
    }
    if (payload_store_path_.empty()) {
        if (error) {
            *error = "immutable extent payload store path is empty";
        }
        return false;
    }
    for (const PayloadAppendRequest& payload : payloads) {
        if (!payload.bytes) {
            if (error) {
                *error = "immutable extent payload bytes cannot be null";
            }
            return false;
        }
        if (payload.length == 0) {
            if (error) {
                *error = "immutable extent payload length cannot be zero";
            }
            return false;
        }
    }

    if (payload_store_path_.has_parent_path()) {
        std::error_code ec;
        std::filesystem::create_directories(payload_store_path_.parent_path(), ec);
        if (ec) {
            if (error) {
                *error = "failed to create immutable extent payload store directory: " + ec.message();
            }
            return false;
        }
    }

    std::lock_guard<std::mutex> payload_guard(immutable_extent_payload_store_mutex());

    const int fd = ::open(payload_store_path_.c_str(), O_CREAT | O_RDWR | O_CLOEXEC, 0644);
    if (fd < 0) {
        if (error) {
            *error = "open immutable extent payload store failed: errno=" + std::to_string(errno);
        }
        return false;
    }

    bool ok = false;
    do {
        const off_t end_offset = ::lseek(fd, 0, SEEK_END);
        if (end_offset < 0) {
            if (error) {
                *error = "seek immutable extent payload store failed: errno=" + std::to_string(errno);
            }
            break;
        }

        uint64_t next_offset = static_cast<uint64_t>(end_offset);
        std::vector<uint64_t> offsets;
        offsets.reserve(payloads.size());
        bool wrote_all_payloads = true;
        for (const PayloadAppendRequest& payload : payloads) {
            offsets.push_back(next_offset);
            if (!write_all(fd, payload.bytes, payload.length, error)) {
                wrote_all_payloads = false;
                break;
            }
            if (!checked_add_u64(next_offset, static_cast<uint64_t>(payload.length), &next_offset)) {
                if (error) {
                    *error = "immutable extent payload offset overflow";
                }
                wrote_all_payloads = false;
                break;
            }
        }
        if (!wrote_all_payloads) {
            break;
        }

        if (::fsync(fd) != 0) {
            if (error) {
                *error = "fsync immutable extent payload store failed: errno=" + std::to_string(errno);
            }
            break;
        }

        payload_store_fsync_count_.fetch_add(1, std::memory_order_relaxed);
        if (out_storage_offsets) {
            *out_storage_offsets = std::move(offsets);
        }
        ok = true;
    } while (false);

    const int close_rc = ::close(fd);
    if (ok && close_rc != 0) {
        if (error) {
            *error = "close immutable extent payload store failed: errno=" + std::to_string(errno);
        }
        return false;
    }
    return ok;
}

bool ImmutableExtentCatalog::load_payload_bytes(
    uint64_t storage_offset,
    uint64_t storage_length,
    std::shared_ptr<const std::vector<char>>* out_payload,
    std::string* error) const {
    if (!out_payload) {
        if (error) {
            *error = "immutable extent payload output is null";
        }
        return false;
    }
    out_payload->reset();

    if (payload_store_path_.empty()) {
        if (error) {
            *error = "immutable extent payload store path is empty";
        }
        return false;
    }
    if (storage_length == 0) {
        if (error) {
            *error = "immutable extent payload storage length cannot be zero";
        }
        return false;
    }
    if (storage_length > static_cast<uint64_t>(SIZE_MAX)) {
        if (error) {
            *error = "immutable extent payload storage length exceeds addressable memory";
        }
        return false;
    }

    const int fd = ::open(payload_store_path_.c_str(), O_RDONLY | O_CLOEXEC);
    if (fd < 0) {
        if (error) {
            *error = "open immutable extent payload store for read failed: errno=" +
                     std::to_string(errno);
        }
        return false;
    }

    auto payload = std::make_shared<std::vector<char>>(static_cast<size_t>(storage_length));
    const bool ok = read_all_at(fd, storage_offset, payload->data(), payload->size(), error);
    const int close_rc = ::close(fd);
    if (ok && close_rc != 0) {
        if (error) {
            *error = "close immutable extent payload store after read failed: errno=" +
                     std::to_string(errno);
        }
        return false;
    }
    if (!ok) {
        return false;
    }

    *out_payload = payload;
    return true;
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
    std::vector<uint64_t> extent_ids;
    const bool ok = stage_extents(
        meta_offset,
        {ImmutableExtentStageRequest{logical_offset, storage_offset, bytes, length}},
        &extent_ids,
        error);
    if (ok && out_extent_id && !extent_ids.empty()) {
        *out_extent_id = extent_ids.front();
    }
    return ok;
}

bool ImmutableExtentCatalog::stage_extents(
    uint32_t meta_offset,
    const std::vector<ImmutableExtentStageRequest>& requests,
    std::vector<uint64_t>* out_extent_ids,
    std::string* error) {
    return stage_extents_impl(meta_offset, requests, false, out_extent_ids, error);
}

bool ImmutableExtentCatalog::stage_extents_deferred_journal(
    uint32_t meta_offset,
    const std::vector<ImmutableExtentStageRequest>& requests,
    std::vector<uint64_t>* out_extent_ids,
    std::string* error) {
    return stage_extents_impl(meta_offset, requests, true, out_extent_ids, error);
}

bool ImmutableExtentCatalog::stage_extents_impl(
    uint32_t meta_offset,
    const std::vector<ImmutableExtentStageRequest>& requests,
    bool defer_journal_records,
    std::vector<uint64_t>* out_extent_ids,
    std::string* error) {
    if (out_extent_ids) {
        out_extent_ids->clear();
    }
    if (requests.empty()) {
        if (error) {
            error->clear();
        }
        return true;
    }

    struct PendingExtent {
        uint64_t logical_offset{0};
        uint64_t storage_offset{0};
        uint64_t logical_end{0};
        uint32_t write_epoch{0};
        std::shared_ptr<std::vector<char>> payload;
        uint64_t durable_storage_offset{0};
        uint64_t staged_extent_id{0};
    };

    std::vector<PendingExtent> pending;
    pending.reserve(requests.size());
    for (const ImmutableExtentStageRequest& request : requests) {
        if (request.bytes == nullptr) {
            if (error) {
                *error = "immutable extent staging bytes cannot be null";
            }
            return false;
        }
        if (request.length == 0) {
            if (error) {
                *error = "immutable extent staging length cannot be zero";
            }
            return false;
        }

        uint64_t logical_end = 0;
        if (!checked_add_u64(request.logical_offset, static_cast<uint64_t>(request.length), &logical_end)) {
            if (error) {
                *error = "immutable extent logical range overflow";
            }
            return false;
        }

        auto staged_payload = std::make_shared<std::vector<char>>(request.length);
        std::memcpy(staged_payload->data(), request.bytes, request.length);
        pending.push_back(PendingExtent{
            .logical_offset = request.logical_offset,
            .storage_offset = request.storage_offset,
            .logical_end = logical_end,
            .write_epoch = request.write_epoch,
            .payload = std::move(staged_payload),
        });
    }

    std::vector<PayloadAppendRequest> payload_requests;
    payload_requests.reserve(pending.size());
    for (const PendingExtent& extent : pending) {
        payload_requests.push_back(PayloadAppendRequest{extent.payload->data(), extent.payload->size()});
    }
    std::vector<uint64_t> durable_offsets;
    if (!append_payload_batch(payload_requests, &durable_offsets, error)) {
        return false;
    }
    if (durable_offsets.size() != pending.size()) {
        if (error) {
            *error = "immutable extent payload batch offset count mismatch";
        }
        return false;
    }
    for (size_t i = 0; i < pending.size(); ++i) {
        pending[i].durable_storage_offset = durable_offsets[i];
    }

    std::lock_guard<std::mutex> guard(mutex_);

    const auto existing_ids_it = file_extent_ids_.find(meta_offset);
    const bool has_existing_ids =
        existing_ids_it != file_extent_ids_.end() && !existing_ids_it->second.empty();
    bool pending_sorted_and_non_overlapping = true;
    uint64_t previous_pending_end = 0;
    bool has_previous_pending = false;
    for (const PendingExtent& pending_extent : pending) {
        if (has_previous_pending && pending_extent.logical_offset < previous_pending_end) {
            pending_sorted_and_non_overlapping = false;
            break;
        }
        previous_pending_end = pending_extent.logical_end;
        has_previous_pending = true;
    }

    if (!has_existing_ids && pending_sorted_and_non_overlapping) {
        std::vector<ImmutableExtentRecord> records_to_append;
        records_to_append.reserve(pending.size());
        std::vector<uint64_t> staged_extent_ids;
        staged_extent_ids.reserve(pending.size());
        std::vector<ExtentEntry> entries;
        entries.reserve(pending.size());

        for (PendingExtent& pending_extent : pending) {
            const uint64_t staged_extent_id = allocate_extent_id_unlocked();
            pending_extent.staged_extent_id = staged_extent_id;

            ExtentEntry staged{};
            staged.record.extent_id = staged_extent_id;
            staged.record.meta_offset = meta_offset;
            staged.record.logical_offset = pending_extent.logical_offset;
            staged.record.logical_length =
                static_cast<uint64_t>(pending_extent.payload->size());
            staged.record.storage_offset = pending_extent.storage_offset;
            staged.record.storage_length =
                static_cast<uint64_t>(pending_extent.payload->size());
            staged.record.durable_payload_offset = pending_extent.durable_storage_offset;
            staged.record.durable_payload_length =
                static_cast<uint64_t>(pending_extent.payload->size());
            staged.record.source = ManifestExtentSource::PAYLOAD_STORE;
            staged.record.source_offset = staged.record.durable_payload_offset;
            staged.record.source_length = staged.record.durable_payload_length;
            staged.record.write_epoch = pending_extent.write_epoch;
            staged.payload_offset = 0;
            staged.payload = pending_extent.payload;

            records_to_append.push_back(staged.record);
            staged_extent_ids.push_back(staged_extent_id);
            entries.push_back(std::move(staged));
        }

        if (defer_journal_records) {
            auto& pending_records = deferred_journal_records_by_meta_offset_[meta_offset];
            pending_records.insert(
                pending_records.end(),
                records_to_append.begin(),
                records_to_append.end());
        } else if (!append_staged_records_to_journal(records_to_append, error)) {
            return false;
        }

        auto& file_ids = file_extent_ids_[meta_offset];
        file_ids.clear();
        file_ids.reserve(entries.size());
        for (const ExtentEntry& entry : entries) {
            entries_by_id_[entry.record.extent_id] = entry;
            file_ids.push_back(entry.record.extent_id);
        }

        if (out_extent_ids) {
            *out_extent_ids = std::move(staged_extent_ids);
        }
        if (error) {
            error->clear();
        }
        return true;
    }

    std::vector<ExtentEntry> normalized;
    {
        auto file_it = file_extent_ids_.find(meta_offset);
        if (file_it != file_extent_ids_.end()) {
            normalized.reserve(file_it->second.size() + pending.size());
            for (uint64_t extent_id : file_it->second) {
                auto entry_it = entries_by_id_.find(extent_id);
                if (entry_it != entries_by_id_.end()) {
                    normalized.push_back(entry_it->second);
                }
            }
        } else {
            normalized.reserve(pending.size());
        }
    }

    std::vector<ImmutableExtentRecord> records_to_append;
    records_to_append.reserve(pending.size() * 3);
    std::vector<uint64_t> staged_extent_ids;
    staged_extent_ids.reserve(pending.size());

    for (PendingExtent& pending_extent : pending) {
        std::vector<ExtentEntry> next_normalized;
        next_normalized.reserve(normalized.size() + 1);
        const uint64_t logical_offset = pending_extent.logical_offset;
        const uint64_t logical_end = pending_extent.logical_end;
        const size_t length = pending_extent.payload->size();

        for (const ExtentEntry& entry : normalized) {
            const uint64_t entry_start = entry.record.logical_offset;
            const uint64_t entry_len = entry.record.logical_length;
            if (!range_overlap(entry_start,
                               entry_len,
                               logical_offset,
                               static_cast<uint64_t>(length))) {
                next_normalized.push_back(entry);
                continue;
            }

            const uint64_t entry_end = entry_start + entry_len;
            const bool keep_left = entry_start < logical_offset;
            const bool keep_right = entry_end > logical_end;

            if (keep_left) {
                ExtentEntry left = entry;
                left.record.logical_length = logical_offset - entry_start;
                left.record.storage_length = left.record.logical_length;
                left.record.durable_payload_length = left.record.logical_length;
                left.record.source_length = left.record.logical_length;
                next_normalized.push_back(left);
                records_to_append.push_back(left.record);
            }

            if (keep_right) {
                const uint64_t right_start = logical_end;
                const uint64_t right_shift = right_start - entry_start;
                ExtentEntry right = entry;
                right.record.logical_offset = right_start;
                right.record.logical_length = entry_end - right_start;
                right.record.storage_offset = entry.record.storage_offset + right_shift;
                right.record.storage_length = right.record.logical_length;
                right.record.durable_payload_offset = entry.record.durable_payload_offset + right_shift;
                right.record.durable_payload_length = right.record.logical_length;
                right.record.source_offset = entry.record.source_offset + right_shift;
                right.record.source_length = right.record.logical_length;
                if (right.record.source == ManifestExtentSource::WAL) {
                    right.record.wal_payload_offset = entry.record.wal_payload_offset + right_shift;
                    right.record.wal_payload_length = right.record.logical_length;
                }
                right.payload_offset = entry.payload_offset + right_shift;
                if (keep_left) {
                    right.record.extent_id = allocate_extent_id_unlocked();
                }
                next_normalized.push_back(right);
                records_to_append.push_back(right.record);
            }
        }

        const uint64_t staged_extent_id = allocate_extent_id_unlocked();
        pending_extent.staged_extent_id = staged_extent_id;
        ExtentEntry staged{};
        staged.record.extent_id = staged_extent_id;
        staged.record.meta_offset = meta_offset;
        staged.record.logical_offset = logical_offset;
        staged.record.logical_length = static_cast<uint64_t>(length);
        staged.record.storage_offset = pending_extent.storage_offset;
        staged.record.storage_length = static_cast<uint64_t>(length);
        staged.record.durable_payload_offset = pending_extent.durable_storage_offset;
        staged.record.durable_payload_length = static_cast<uint64_t>(length);
        staged.record.source = ManifestExtentSource::PAYLOAD_STORE;
        staged.record.source_offset = staged.record.durable_payload_offset;
        staged.record.source_length = staged.record.durable_payload_length;
        staged.record.write_epoch = pending_extent.write_epoch;
        staged.payload_offset = 0;
        staged.payload = pending_extent.payload;
        next_normalized.push_back(staged);
        records_to_append.push_back(staged.record);
        staged_extent_ids.push_back(staged_extent_id);

        std::sort(
            next_normalized.begin(),
            next_normalized.end(),
            [](const ExtentEntry& lhs, const ExtentEntry& rhs) {
                if (lhs.record.logical_offset != rhs.record.logical_offset) {
                    return lhs.record.logical_offset < rhs.record.logical_offset;
                }
                return lhs.record.extent_id < rhs.record.extent_id;
            });
        normalized = std::move(next_normalized);
    }

    if (defer_journal_records) {
        auto& pending_records = deferred_journal_records_by_meta_offset_[meta_offset];
        pending_records.insert(
            pending_records.end(),
            records_to_append.begin(),
            records_to_append.end());
    } else if (!append_staged_records_to_journal(records_to_append, error)) {
        return false;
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

    if (out_extent_ids) {
        *out_extent_ids = std::move(staged_extent_ids);
    }
    if (error) {
        error->clear();
    }
    return true;
}

bool ImmutableExtentCatalog::create_extent_aliases(
    uint32_t meta_offset,
    const std::vector<ImmutableExtentAliasRequest>& requests,
    std::vector<ImmutableExtentView>* out_aliases,
    std::string* error) {
    if (out_aliases) {
        out_aliases->clear();
    }
    if (requests.empty()) {
        if (error) {
            error->clear();
        }
        return true;
    }

    std::vector<ExtentEntry> aliases;
    aliases.reserve(requests.size());

    {
        std::lock_guard<std::mutex> guard(mutex_);
        for (const ImmutableExtentAliasRequest& request : requests) {
            if (request.logical_length == 0 ||
                request.storage_length != request.logical_length ||
                request.durable_payload_length != request.logical_length) {
                if (error) {
                    *error = "immutable extent alias length is invalid";
                }
                return false;
            }
            const ManifestExtentSource source = normalize_manifest_extent_source(request.source);
            if (source == ManifestExtentSource::PAYLOAD_STORE && !request.payload) {
                if (error) {
                    *error = "immutable extent alias payload is null";
                }
                return false;
            }
            if (source == ManifestExtentSource::PAYLOAD_STORE &&
                (request.payload_offset > request.payload->size() ||
                 request.logical_length >
                     static_cast<uint64_t>(request.payload->size() - request.payload_offset))) {
                if (error) {
                    *error = "immutable extent alias payload bounds invalid";
                }
                return false;
            }

            ExtentEntry alias{};
            alias.record.extent_id = allocate_extent_id_unlocked();
            alias.record.meta_offset = meta_offset;
            alias.record.logical_offset = request.logical_offset;
            alias.record.logical_length = request.logical_length;
            alias.record.storage_offset = request.storage_offset;
            alias.record.storage_length = request.storage_length;
            alias.record.durable_payload_offset = request.durable_payload_offset;
            alias.record.durable_payload_length = request.durable_payload_length;
            alias.record.source = source;
            alias.record.source_offset = request.source_offset;
            alias.record.source_length = request.source_length;
            alias.record.wal_tx_id = request.wal_tx_id;
            alias.record.wal_record_offset = request.wal_record_offset;
            alias.record.wal_payload_offset = request.wal_payload_offset;
            alias.record.wal_payload_length = request.wal_payload_length;
            alias.record.write_epoch = request.write_epoch;
            alias.payload_offset = request.payload_offset;
            alias.payload = request.payload;
            aliases.push_back(std::move(alias));
        }

        auto& file_ids = file_extent_ids_[meta_offset];
        file_ids.reserve(file_ids.size() + aliases.size());
        auto& pending_records = deferred_journal_records_by_meta_offset_[meta_offset];
        pending_records.reserve(pending_records.size() + aliases.size());
        for (const ExtentEntry& alias : aliases) {
            entries_by_id_[alias.record.extent_id] = alias;
            file_ids.push_back(alias.record.extent_id);
            pending_records.push_back(alias.record);
        }
    }

    if (out_aliases) {
        out_aliases->reserve(aliases.size());
        for (const ExtentEntry& alias : aliases) {
            out_aliases->push_back(ImmutableExtentView{
                .record = alias.record,
                .payload_offset = alias.payload_offset,
                .payload = alias.payload,
            });
        }
    }
    if (error) {
        error->clear();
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

std::vector<ImmutableExtentRecord> ImmutableExtentCatalog::snapshot_deferred_staged_records(
    uint32_t meta_offset) const {
    std::lock_guard<std::mutex> guard(mutex_);
    const auto it = deferred_journal_records_by_meta_offset_.find(meta_offset);
    if (it == deferred_journal_records_by_meta_offset_.end()) {
        return {};
    }
    return it->second;
}

bool ImmutableExtentCatalog::materialize_staged_range(uint32_t meta_offset,
                                                      uint64_t logical_offset,
                                                      uint64_t logical_length,
                                                      std::vector<char>* out_bytes,
                                                      std::string* error) const {
    if (!out_bytes) {
        if (error) {
            *error = "materialize staged range output is null";
        }
        return false;
    }
    out_bytes->clear();
    if (logical_length == 0) {
        return true;
    }
    if (logical_length > static_cast<uint64_t>(SIZE_MAX)) {
        if (error) {
            *error = "materialize staged range length exceeds addressable memory";
        }
        return false;
    }
    uint64_t logical_end = 0;
    if (!checked_add_u64(logical_offset, logical_length, &logical_end)) {
        if (error) {
            *error = "materialize staged range overflow";
        }
        return false;
    }

    const auto extents = snapshot_staged_extents(meta_offset);
    out_bytes->assign(static_cast<size_t>(logical_length), 0);
    uint64_t cursor = logical_offset;
    for (const ImmutableExtentView& extent : extents) {
        const uint64_t extent_start = extent.record.logical_offset;
        uint64_t extent_end = 0;
        if (!checked_add_u64(extent_start, extent.record.logical_length, &extent_end)) {
            if (error) {
                *error = "materialize staged extent range overflow";
            }
            out_bytes->clear();
            return false;
        }
        if (extent_end <= cursor) {
            continue;
        }
        if (extent_start > cursor) {
            if (error) {
                *error = "materialize staged range has a gap";
            }
            out_bytes->clear();
            return false;
        }
        if (!extent.payload) {
            if (error) {
                *error = "materialize staged range found extent without payload";
            }
            out_bytes->clear();
            return false;
        }

        const uint64_t copy_start = std::max<uint64_t>(cursor, extent_start);
        const uint64_t copy_end = std::min<uint64_t>(logical_end, extent_end);
        if (copy_end <= copy_start) {
            continue;
        }
        const size_t src_offset =
            static_cast<size_t>(extent.payload_offset + (copy_start - extent_start));
        const size_t dst_offset = static_cast<size_t>(copy_start - logical_offset);
        const size_t copy_len = static_cast<size_t>(copy_end - copy_start);
        if (src_offset > extent.payload->size() ||
            copy_len > extent.payload->size() - src_offset) {
            if (error) {
                *error = "materialize staged range payload bounds invalid";
            }
            out_bytes->clear();
            return false;
        }
        std::memcpy(out_bytes->data() + dst_offset, extent.payload->data() + src_offset, copy_len);
        cursor = copy_end;
        if (cursor >= logical_end) {
            return true;
        }
    }

    if (error) {
        *error = "materialize staged range incomplete";
    }
    out_bytes->clear();
    return false;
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

bool ImmutableExtentCatalog::hydrate_extent_view(const ImmutableExtentRecord& record,
                                                 ImmutableExtentView* out_extent,
                                                 std::string* error) const {
    if (!out_extent) {
        if (error) {
            *error = "immutable extent hydrate output is null";
        }
        return false;
    }

    std::shared_ptr<const std::vector<char>> payload;
    const ManifestExtentSource source = normalize_manifest_extent_source(record.source);
    if (source == ManifestExtentSource::PAYLOAD_STORE) {
        if (!load_payload_bytes(record.durable_payload_offset,
                                record.durable_payload_length,
                                &payload,
                                error)) {
            return false;
        }
    }

    out_extent->record = record;
    out_extent->payload_offset = 0;
    out_extent->payload = std::move(payload);
    return true;
}

void ImmutableExtentCatalog::discard_staged_extents(uint32_t meta_offset) {
    std::lock_guard<std::mutex> guard(mutex_);
    deferred_journal_records_by_meta_offset_.erase(meta_offset);
    auto it = file_extent_ids_.find(meta_offset);
    if (it == file_extent_ids_.end()) {
        return;
    }
    for (uint64_t extent_id : it->second) {
        entries_by_id_.erase(extent_id);
    }
    file_extent_ids_.erase(it);
}

ImmutableExtentCatalogMetrics ImmutableExtentCatalog::metrics() const {
    return ImmutableExtentCatalogMetrics{
        .payload_store_fsync_count =
            payload_store_fsync_count_.load(std::memory_order_relaxed),
        .staged_record_journal_fsync_count =
            staged_record_journal_fsync_count_.load(std::memory_order_relaxed),
    };
}

void ImmutableExtentCatalog::observe_extent_id(uint64_t extent_id) {
    if (extent_id == 0) {
        return;
    }
    std::lock_guard<std::mutex> guard(mutex_);
    if (next_extent_id_ <= extent_id) {
        next_extent_id_ = extent_id + 1;
    }
}

}
