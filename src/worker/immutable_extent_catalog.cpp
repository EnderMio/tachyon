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
    durable.durable_payload_offset = record.durable_payload_offset;
    durable.durable_payload_length = record.durable_payload_length;
    return manifest_journal::append_manifest_staged_extent(journal_path_, durable, error);
}

bool ImmutableExtentCatalog::append_payload_bytes(const char* bytes,
                                                  size_t length,
                                                  uint64_t* out_storage_offset,
                                                  std::string* error) const {
    if (out_storage_offset) {
        *out_storage_offset = 0;
    }
    if (payload_store_path_.empty()) {
        if (error) {
            *error = "immutable extent payload store path is empty";
        }
        return false;
    }
    if (!bytes) {
        if (error) {
            *error = "immutable extent payload bytes cannot be null";
        }
        return false;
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

        if (!write_all(fd, bytes, length, error)) {
            break;
        }

        if (::fsync(fd) != 0) {
            if (error) {
                *error = "fsync immutable extent payload store failed: errno=" + std::to_string(errno);
            }
            break;
        }

        if (out_storage_offset) {
            *out_storage_offset = static_cast<uint64_t>(end_offset);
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
    (void)storage_offset;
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

    uint64_t durable_storage_offset = 0;
    if (!append_payload_bytes(bytes, length, &durable_storage_offset, error)) {
        return false;
    }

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
    std::vector<ImmutableExtentRecord> records_to_append;
    records_to_append.reserve(3);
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
            left.record.durable_payload_length = left.record.logical_length;
            normalized.push_back(left);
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
            right.payload_offset = entry.payload_offset + right_shift;
            if (keep_left) {
                right.record.extent_id = allocate_extent_id_unlocked();
            }
            normalized.push_back(right);
            records_to_append.push_back(right.record);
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
    staged.record.durable_payload_offset = durable_storage_offset;
    staged.record.durable_payload_length = static_cast<uint64_t>(length);
    staged.payload_offset = 0;
    staged.payload = staged_payload;
    normalized.push_back(staged);
    records_to_append.push_back(staged.record);

    std::sort(
        normalized.begin(),
        normalized.end(),
        [](const ExtentEntry& lhs, const ExtentEntry& rhs) {
            if (lhs.record.logical_offset != rhs.record.logical_offset) {
                return lhs.record.logical_offset < rhs.record.logical_offset;
            }
            return lhs.record.extent_id < rhs.record.extent_id;
        });

    for (const ImmutableExtentRecord& record : records_to_append) {
        if (!append_staged_record_to_journal(record, error)) {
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
    if (!load_payload_bytes(record.durable_payload_offset,
                            record.durable_payload_length,
                            &payload,
                            error)) {
        return false;
    }

    out_extent->record = record;
    out_extent->payload_offset = 0;
    out_extent->payload = std::move(payload);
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
