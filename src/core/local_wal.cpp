#include "core/local_wal.hpp"

#include "core/allocator.hpp"
#include "core/layout.hpp"
#include "core/shm_manager.hpp"

#include <algorithm>
#include <cerrno>
#include <cstdlib>
#include <cstdint>
#include <cstring>
#include <filesystem>
#include <limits>
#include <string>
#include <system_error>
#include <vector>

#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>

namespace tachyon::core::local_wal {
namespace {

constexpr uint64_t kFileMagic = 0x5441434857414C31ULL;    // "TACHWAL1"
constexpr uint32_t kFileVersion = 1;
constexpr uint64_t kRecordMagic = 0x5441434852454331ULL;  // "TACHREC1"
constexpr uint64_t kFooterMagic = 0x54414348464F4F31ULL;  // "TACHFOO1"
constexpr uint32_t kCommittedTxRecordType = 1;
constexpr uint64_t kDefaultBoundedSegmentBytes = 64ULL * 1024ULL * 1024ULL;

struct FileHeader {
    uint64_t magic;
    uint32_t version;
    uint32_t header_bytes;
};

struct RecordHeader {
    uint64_t magic;
    uint32_t version;
    uint32_t type;
    uint32_t payload_bytes;
    uint32_t payload_checksum;
    uint64_t sequence;
};

struct RecordFooter {
    uint64_t magic;
    uint32_t record_bytes;
    uint32_t reserved;
};

struct TxPrefix {
    uint32_t file_id;
    uint32_t write_count;
    uint64_t tx_id;
    uint64_t visible_file_size;
};

struct WritePrefix {
    uint64_t file_offset;
    uint32_t write_epoch;
    uint32_t data_bytes;
};

static_assert(sizeof(FileHeader) == 16);
static_assert(sizeof(RecordHeader) == 32);
static_assert(sizeof(RecordFooter) == 16);
static_assert(sizeof(TxPrefix) == 24);
static_assert(sizeof(WritePrefix) == 16);

uint32_t payload_checksum(const std::vector<uint8_t>& payload) {
    uint32_t value = 2166136261u;
    for (const uint8_t byte : payload) {
        value ^= static_cast<uint32_t>(byte);
        value *= 16777619u;
    }
    return value;
}

template <typename T>
void append_bytes(std::vector<uint8_t>* out, const T& value) {
    const auto* ptr = reinterpret_cast<const uint8_t*>(&value);
    out->insert(out->end(), ptr, ptr + sizeof(T));
}

void append_raw_bytes(std::vector<uint8_t>* out, const char* data, size_t size) {
    const auto* ptr = reinterpret_cast<const uint8_t*>(data);
    out->insert(out->end(), ptr, ptr + size);
}

bool checked_total_size(size_t current, size_t add, size_t* out) {
    if (!out || current > std::numeric_limits<size_t>::max() - add) {
        return false;
    }
    *out = current + add;
    return true;
}

struct WalSegment {
    uint64_t base_offset{0};
    std::filesystem::path path;
    uint64_t size_bytes{0};
};

LoadResult corrupted_result(const std::string& message);
LoadResult io_error_result(const std::string& message);
bool decode_transaction_payload(const std::vector<uint8_t>& payload,
                                CommittedTransaction* out_tx,
                                std::string* error);
bool decode_durable_refs_from_payload(uint64_t record_offset,
                                      const std::vector<uint8_t>& payload,
                                      std::vector<DurableRangeRef>* out_refs,
                                      std::string* error);

uint32_t page_desc_area_start(const SuperBlock* sb) {
    return sb->file_index_offset + sb->file_index_capacity * sizeof(uint32_t);
}

bool is_valid_page_offset(const SuperBlock* sb, uint32_t page_offset) {
    const uint64_t start = page_desc_area_start(sb);
    const uint64_t end = start + static_cast<uint64_t>(sb->total_pages) * sizeof(Page);
    const uint64_t candidate_end = static_cast<uint64_t>(page_offset) + sizeof(Page);
    if (page_offset < start || candidate_end > end) {
        return false;
    }
    return ((page_offset - static_cast<uint32_t>(start)) % sizeof(Page)) == 0;
}

bool find_or_allocate_page_for_offset(SharedMemoryManager& shm,
                                      FileMeta* meta,
                                      PageAllocator& allocator,
                                      uint64_t target_page_offset,
                                      uint32_t* out_page_offset,
                                      Page** out_page) {
    if (!meta || !out_page_offset || !out_page) {
        return false;
    }

    uint32_t prev_page_offset = TachyonConfig::NULL_OFFSET;
    uint32_t current_page_offset = meta->first_page_offset;
    while (current_page_offset != TachyonConfig::NULL_OFFSET) {
        Page* current_page = reinterpret_cast<Page*>(shm.get_ptr(current_page_offset));
        if (current_page->file_offset >= target_page_offset) {
            break;
        }
        prev_page_offset = current_page_offset;
        current_page_offset = current_page->next_offset;
    }

    if (current_page_offset != TachyonConfig::NULL_OFFSET) {
        Page* current_page = reinterpret_cast<Page*>(shm.get_ptr(current_page_offset));
        if (current_page->file_offset == target_page_offset) {
            *out_page_offset = current_page_offset;
            *out_page = current_page;
            return true;
        }
    }

    const uint32_t new_page_offset = allocator.allocate();
    if (new_page_offset == TachyonConfig::NULL_OFFSET) {
        errno = ENOMEM;
        return false;
    }

    Page* new_page = reinterpret_cast<Page*>(shm.get_ptr(new_page_offset));
    std::memset(shm.get_ptr(new_page->data_offset), 0, TachyonConfig::Get().page_size);
    new_page->file_offset = target_page_offset;
    new_page->next_offset = current_page_offset;
    new_page->state.store(PageState::READY, std::memory_order_release);
    new_page->data_len = 0;
    new_page->write_epoch.store(0, std::memory_order_release);
    new_page->local_durable_epoch.store(0, std::memory_order_release);
    new_page->local_durable_dirty_start.store(0, std::memory_order_release);
    new_page->local_durable_dirty_end.store(0, std::memory_order_release);
    new_page->committed_epoch.store(0, std::memory_order_release);

    if (prev_page_offset == TachyonConfig::NULL_OFFSET) {
        meta->first_page_offset = new_page_offset;
    } else {
        Page* prev_page = reinterpret_cast<Page*>(shm.get_ptr(prev_page_offset));
        prev_page->next_offset = new_page_offset;
    }
    if (current_page_offset == TachyonConfig::NULL_OFFSET ||
        meta->last_page_offset == TachyonConfig::NULL_OFFSET) {
        meta->last_page_offset = new_page_offset;
    }

    *out_page_offset = new_page_offset;
    *out_page = new_page;
    return true;
}

bool write_all(int fd, const void* data, size_t bytes) {
    const auto* cursor = static_cast<const uint8_t*>(data);
    size_t written = 0;
    while (written < bytes) {
        const ssize_t rc = ::write(fd, cursor + written, bytes - written);
        if (rc < 0) {
            if (errno == EINTR) {
                continue;
            }
            return false;
        }
        written += static_cast<size_t>(rc);
    }
    return true;
}

bool read_exact(int fd, void* data, size_t bytes) {
    auto* cursor = static_cast<uint8_t*>(data);
    size_t read_bytes = 0;
    while (read_bytes < bytes) {
        const ssize_t rc = ::read(fd, cursor + read_bytes, bytes - read_bytes);
        if (rc < 0) {
            if (errno == EINTR) {
                continue;
            }
            return false;
        }
        if (rc == 0) {
            return false;
        }
        read_bytes += static_cast<size_t>(rc);
    }
    return true;
}

bool read_exact_at(int fd, uint64_t offset, void* data, size_t bytes) {
    auto* cursor = static_cast<uint8_t*>(data);
    size_t read_bytes = 0;
    while (read_bytes < bytes) {
        const ssize_t rc = ::pread(fd,
                                   cursor + read_bytes,
                                   bytes - read_bytes,
                                   static_cast<off_t>(offset + read_bytes));
        if (rc < 0) {
            if (errno == EINTR) {
                continue;
            }
            return false;
        }
        if (rc == 0) {
            return false;
        }
        read_bytes += static_cast<size_t>(rc);
    }
    return true;
}

std::string errno_message(const char* action) {
    return std::string(action) + ": " + std::strerror(errno);
}

std::string sanitize_shm_name(std::string value) {
    std::replace(value.begin(), value.end(), '/', '_');
    if (!value.empty() && value.front() == '_') {
        value.erase(value.begin());
    }
    if (value.empty()) {
        value = "tachyon_shm_pool";
    }
    return value;
}

std::filesystem::path wal_segment_path(const std::filesystem::path& wal_path,
                                       uint64_t base_offset) {
    if (base_offset == 0) {
        return wal_path;
    }
    return std::filesystem::path(wal_path.string() + ".seg." + std::to_string(base_offset));
}

bool parse_wal_segment_base(const std::string& filename,
                            const std::string& prefix,
                            uint64_t* out_base) {
    if (!out_base || filename.rfind(prefix, 0) != 0) {
        return false;
    }
    const std::string raw_base = filename.substr(prefix.size());
    if (raw_base.empty()) {
        return false;
    }
    for (const char ch : raw_base) {
        if (ch < '0' || ch > '9') {
            return false;
        }
    }

    char* end = nullptr;
    errno = 0;
    const unsigned long long value = std::strtoull(raw_base.c_str(), &end, 10);
    if (errno != 0 || !end || *end != '\0' || value == 0) {
        return false;
    }
    *out_base = static_cast<uint64_t>(value);
    return true;
}

bool enumerate_wal_segments(const std::filesystem::path& wal_path,
                            std::vector<WalSegment>* out_segments,
                            std::string* error) {
    if (!out_segments) {
        if (error) {
            *error = "local wal segment output is null";
        }
        return false;
    }
    out_segments->clear();

    std::error_code ec;
    if (std::filesystem::exists(wal_path, ec)) {
        const uint64_t size = std::filesystem::file_size(wal_path, ec);
        if (ec) {
            if (error) {
                *error = "failed to stat local wal segment: " + ec.message();
            }
            return false;
        }
        out_segments->push_back(WalSegment{
            .base_offset = 0,
            .path = wal_path,
            .size_bytes = size,
        });
    } else if (ec) {
        if (error) {
            *error = "failed to check local wal segment existence: " + ec.message();
        }
        return false;
    }

    const auto parent = wal_path.parent_path().empty()
                            ? std::filesystem::path(".")
                            : wal_path.parent_path();
    if (std::filesystem::exists(parent, ec)) {
        const std::string prefix = wal_path.filename().string() + ".seg.";
        for (const auto& entry : std::filesystem::directory_iterator(parent, ec)) {
            if (ec) {
                if (error) {
                    *error = "failed to enumerate local wal segments: " + ec.message();
                }
                return false;
            }
            uint64_t base_offset = 0;
            if (!parse_wal_segment_base(entry.path().filename().string(), prefix, &base_offset)) {
                continue;
            }
            const uint64_t size = std::filesystem::file_size(entry.path(), ec);
            if (ec) {
                if (error) {
                    *error = "failed to stat local wal segment: " + ec.message();
                }
                return false;
            }
            out_segments->push_back(WalSegment{
                .base_offset = base_offset,
                .path = entry.path(),
                .size_bytes = size,
            });
        }
    } else if (ec) {
        if (error) {
            *error = "failed to check local wal segment directory: " + ec.message();
        }
        return false;
    }

    std::sort(out_segments->begin(),
              out_segments->end(),
              [](const WalSegment& lhs, const WalSegment& rhs) {
                  return lhs.base_offset < rhs.base_offset;
              });
    if (error) {
        error->clear();
    }
    return true;
}

uint64_t configured_wal_segment_bytes() {
    const char* raw = std::getenv("TACHYON_LOCAL_WAL_SEGMENT_BYTES");
    if (!raw || raw[0] == '\0') {
        const char* retention_mode = std::getenv("TACHYON_LOCAL_WAL_RETENTION_MODE");
        return retention_mode && std::string(retention_mode) == "bounded"
                   ? kDefaultBoundedSegmentBytes
                   : 0;
    }
    char* end = nullptr;
    errno = 0;
    const unsigned long long value = std::strtoull(raw, &end, 10);
    if (errno != 0 || !end || *end != '\0' ||
        value <= static_cast<unsigned long long>(sizeof(FileHeader))) {
        return 0;
    }
    return static_cast<uint64_t>(value);
}

bool select_append_segment(const std::filesystem::path& wal_path,
                           uint64_t record_bytes,
                           WalSegment* out_segment,
                           std::string* error) {
    if (!out_segment) {
        if (error) {
            *error = "local wal append segment output is null";
        }
        return false;
    }

    std::vector<WalSegment> segments;
    if (!enumerate_wal_segments(wal_path, &segments, error)) {
        return false;
    }

    WalSegment active{};
    if (segments.empty()) {
        active.base_offset = 0;
        active.path = wal_path;
        active.size_bytes = 0;
    } else {
        active = segments.back();
    }

    const uint64_t effective_size =
        active.size_bytes == 0 ? static_cast<uint64_t>(sizeof(FileHeader)) : active.size_bytes;
    const uint64_t segment_limit = configured_wal_segment_bytes();
    if (segment_limit > 0 &&
        active.size_bytes > sizeof(FileHeader) &&
        effective_size <= std::numeric_limits<uint64_t>::max() - record_bytes &&
        effective_size + record_bytes > segment_limit) {
        const uint64_t next_base = active.base_offset + effective_size;
        *out_segment = WalSegment{
            .base_offset = next_base,
            .path = wal_segment_path(wal_path, next_base),
            .size_bytes = 0,
        };
        if (error) {
            error->clear();
        }
        return true;
    }

    *out_segment = active;
    if (error) {
        error->clear();
    }
    return true;
}

bool checked_add_u64(uint64_t lhs, uint64_t rhs, uint64_t* out) {
    if (!out || lhs > std::numeric_limits<uint64_t>::max() - rhs) {
        return false;
    }
    *out = lhs + rhs;
    return true;
}

bool ranges_overlap(uint64_t lhs_start,
                    uint64_t lhs_length,
                    uint64_t rhs_start,
                    uint64_t rhs_length) {
    if (lhs_length == 0 || rhs_length == 0) {
        return false;
    }
    uint64_t lhs_end = 0;
    uint64_t rhs_end = 0;
    if (!checked_add_u64(lhs_start, lhs_length, &lhs_end) ||
        !checked_add_u64(rhs_start, rhs_length, &rhs_end)) {
        return true;
    }
    return lhs_start < rhs_end && rhs_start < lhs_end;
}

bool ref_overlaps_segment(const DurableRangeRef& ref, const WalSegment& segment) {
    uint64_t ref_start = 0;
    if (!checked_add_u64(ref.wal_record_offset, ref.wal_payload_offset, &ref_start)) {
        return true;
    }
    return ranges_overlap(ref_start,
                          ref.wal_payload_length,
                          segment.base_offset,
                          segment.size_bytes);
}

bool encode_transaction_payload(const AppendRequest& request,
                                std::vector<uint8_t>* out_payload,
                                std::vector<uint64_t>* out_write_payload_offsets,
                                std::string* error) {
    if (!out_payload) {
        if (error) {
            *error = "local wal payload output is null";
        }
        return false;
    }
    if (request.writes.empty()) {
        if (error) {
            *error = "local wal transaction has no writes";
        }
        return false;
    }
    if (request.writes.size() > std::numeric_limits<uint32_t>::max()) {
        if (error) {
            *error = "local wal write count exceeds uint32 range";
        }
        return false;
    }

    size_t payload_bytes = sizeof(TxPrefix);
    for (const WriteRange& write : request.writes) {
        size_t next_size = 0;
        if (!checked_total_size(payload_bytes, sizeof(WritePrefix), &next_size) ||
            !checked_total_size(next_size, write.data.size(), &payload_bytes)) {
            if (error) {
                *error = "local wal payload size overflow";
            }
            return false;
        }
        if (write.data.size() > std::numeric_limits<uint32_t>::max()) {
            if (error) {
                *error = "local wal write size exceeds uint32 range";
            }
            return false;
        }
    }
    if (payload_bytes > std::numeric_limits<uint32_t>::max()) {
        if (error) {
            *error = "local wal payload bytes exceed uint32 range";
        }
        return false;
    }

    out_payload->clear();
    out_payload->reserve(payload_bytes);
    if (out_write_payload_offsets) {
        out_write_payload_offsets->clear();
        out_write_payload_offsets->reserve(request.writes.size());
    }

    const TxPrefix tx_prefix{
        .file_id = request.file_id,
        .write_count = static_cast<uint32_t>(request.writes.size()),
        .tx_id = request.tx_id,
        .visible_file_size = request.visible_file_size,
    };
    append_bytes(out_payload, tx_prefix);
    for (const WriteRange& write : request.writes) {
        const WritePrefix prefix{
            .file_offset = write.file_offset,
            .write_epoch = write.write_epoch,
            .data_bytes = static_cast<uint32_t>(write.data.size()),
        };
        append_bytes(out_payload, prefix);
        if (out_write_payload_offsets) {
            out_write_payload_offsets->push_back(out_payload->size());
        }
        append_raw_bytes(out_payload, write.data.data(), write.data.size());
    }
    return true;
}

LoadResult scan_wal_segment(const WalSegment& segment,
                            ReplayState* out_state,
                            std::vector<DurableRangeRef>* out_refs) {
    const int fd = ::open(segment.path.c_str(), O_RDONLY | O_CLOEXEC);
    if (fd < 0) {
        return io_error_result(errno_message("failed to open local wal segment for read"));
    }

    LoadResult result{};
    bool ok = true;
    do {
        struct stat st {};
        if (::fstat(fd, &st) != 0) {
            result = io_error_result(errno_message("failed to stat local wal segment for read"));
            ok = false;
            break;
        }
        if (st.st_size == 0) {
            break;
        }

        FileHeader file_header{};
        if (!read_exact(fd, &file_header, sizeof(file_header))) {
            result = corrupted_result("local wal file header truncated");
            ok = false;
            break;
        }
        if (file_header.magic != kFileMagic || file_header.version != kFileVersion ||
            file_header.header_bytes != sizeof(FileHeader)) {
            result = corrupted_result("local wal file header invalid");
            ok = false;
            break;
        }

        while (true) {
            const off_t physical_record_offset = ::lseek(fd, 0, SEEK_CUR);
            if (physical_record_offset < 0) {
                result = io_error_result(errno_message("failed to query local wal segment offset"));
                ok = false;
                break;
            }

            RecordHeader record_header{};
            const ssize_t header_rc = ::read(fd, &record_header, sizeof(record_header));
            if (header_rc == 0) {
                break;
            }
            if (header_rc < 0) {
                if (errno == EINTR) {
                    continue;
                }
                result = io_error_result(errno_message("failed to read local wal record header"));
                ok = false;
                break;
            }
            if (static_cast<size_t>(header_rc) != sizeof(record_header)) {
                result.ignored_torn_tail = true;
                break;
            }
            if (record_header.magic != kRecordMagic ||
                record_header.version != kFileVersion ||
                record_header.type != kCommittedTxRecordType) {
                result = corrupted_result("local wal record header invalid");
                ok = false;
                break;
            }

            std::vector<uint8_t> payload(record_header.payload_bytes);
            if (!read_exact(fd, payload.data(), payload.size())) {
                result.ignored_torn_tail = true;
                break;
            }

            RecordFooter footer{};
            if (!read_exact(fd, &footer, sizeof(footer))) {
                result.ignored_torn_tail = true;
                break;
            }
            const uint32_t expected_record_bytes =
                static_cast<uint32_t>(sizeof(record_header) + payload.size() + sizeof(footer));
            if (footer.magic != kFooterMagic || footer.record_bytes != expected_record_bytes) {
                result = corrupted_result("local wal footer invalid");
                ok = false;
                break;
            }
            if (record_header.payload_checksum != payload_checksum(payload)) {
                result = corrupted_result("local wal payload checksum mismatch");
                ok = false;
                break;
            }

            const uint64_t logical_record_offset =
                segment.base_offset + static_cast<uint64_t>(physical_record_offset);
            if (out_state) {
                CommittedTransaction tx{};
                std::string decode_error;
                if (!decode_transaction_payload(payload, &tx, &decode_error)) {
                    result = corrupted_result(decode_error);
                    ok = false;
                    break;
                }
                out_state->transactions.push_back(std::move(tx));
            }
            if (out_refs) {
                std::string decode_error;
                if (!decode_durable_refs_from_payload(
                        logical_record_offset,
                        payload,
                        out_refs,
                        &decode_error)) {
                    result = corrupted_result(decode_error);
                    ok = false;
                    break;
                }
            }
        }
    } while (false);

    const int close_rc = ::close(fd);
    if (ok && close_rc != 0) {
        return io_error_result(errno_message("failed to close local wal segment after read"));
    }
    return result;
}

LoadResult scan_wal_segments(const std::filesystem::path& wal_path,
                             ReplayState* out_state,
                             std::vector<DurableRangeRef>* out_refs) {
    std::vector<WalSegment> segments;
    std::string enumerate_error;
    if (!enumerate_wal_segments(wal_path, &segments, &enumerate_error)) {
        return io_error_result(enumerate_error);
    }

    LoadResult aggregate{};
    for (const WalSegment& segment : segments) {
        const LoadResult result = scan_wal_segment(segment, out_state, out_refs);
        if (result.status != LoadStatus::OK) {
            return result;
        }
        aggregate.ignored_torn_tail = aggregate.ignored_torn_tail || result.ignored_torn_tail;
    }
    return aggregate;
}

LoadResult corrupted_result(const std::string& message) {
    LoadResult result{};
    result.status = LoadStatus::CORRUPTED;
    result.message = message;
    return result;
}

LoadResult io_error_result(const std::string& message) {
    LoadResult result{};
    result.status = LoadStatus::IO_ERROR;
    result.message = message;
    return result;
}

bool decode_transaction_payload(const std::vector<uint8_t>& payload,
                                CommittedTransaction* out_tx,
                                std::string* error) {
    if (!out_tx) {
        if (error) {
            *error = "local wal decode output is null";
        }
        return false;
    }
    if (payload.size() < sizeof(TxPrefix)) {
        if (error) {
            *error = "local wal payload too short for tx prefix";
        }
        return false;
    }

    size_t cursor = 0;
    TxPrefix tx_prefix{};
    std::memcpy(&tx_prefix, payload.data(), sizeof(tx_prefix));
    cursor += sizeof(tx_prefix);

    CommittedTransaction tx{};
    tx.file_id = tx_prefix.file_id;
    tx.tx_id = tx_prefix.tx_id;
    tx.visible_file_size = tx_prefix.visible_file_size;
    tx.writes.reserve(tx_prefix.write_count);

    for (uint32_t index = 0; index < tx_prefix.write_count; ++index) {
        if (cursor + sizeof(WritePrefix) > payload.size()) {
            if (error) {
                *error = "local wal payload truncated before write prefix";
            }
            return false;
        }
        WritePrefix write_prefix{};
        std::memcpy(&write_prefix, payload.data() + cursor, sizeof(write_prefix));
        cursor += sizeof(write_prefix);
        if (cursor + write_prefix.data_bytes > payload.size()) {
            if (error) {
                *error = "local wal payload truncated before write bytes";
            }
            return false;
        }

        WriteRange write{};
        write.file_offset = write_prefix.file_offset;
        write.write_epoch = write_prefix.write_epoch;
        write.data.assign(
            reinterpret_cast<const char*>(payload.data() + cursor),
            reinterpret_cast<const char*>(payload.data() + cursor + write_prefix.data_bytes));
        cursor += write_prefix.data_bytes;
        tx.writes.push_back(std::move(write));
    }

    if (cursor != payload.size()) {
        if (error) {
            *error = "local wal payload trailing bytes after decode";
        }
        return false;
    }

    *out_tx = std::move(tx);
    return true;
}

bool decode_durable_refs_from_payload(uint64_t record_offset,
                                      const std::vector<uint8_t>& payload,
                                      std::vector<DurableRangeRef>* out_refs,
                                      std::string* error) {
    if (!out_refs) {
        if (error) {
            *error = "local wal ref decode output is null";
        }
        return false;
    }
    if (payload.size() < sizeof(TxPrefix)) {
        if (error) {
            *error = "local wal payload too short for ref tx prefix";
        }
        return false;
    }

    size_t cursor = 0;
    TxPrefix tx_prefix{};
    std::memcpy(&tx_prefix, payload.data(), sizeof(tx_prefix));
    cursor += sizeof(tx_prefix);

    for (uint32_t index = 0; index < tx_prefix.write_count; ++index) {
        if (cursor + sizeof(WritePrefix) > payload.size()) {
            if (error) {
                *error = "local wal ref payload truncated before write prefix";
            }
            return false;
        }
        WritePrefix write_prefix{};
        std::memcpy(&write_prefix, payload.data() + cursor, sizeof(write_prefix));
        cursor += sizeof(write_prefix);

        if (cursor + write_prefix.data_bytes > payload.size()) {
            if (error) {
                *error = "local wal ref payload truncated before write bytes";
            }
            return false;
        }

        out_refs->push_back(DurableRangeRef{
            .file_id = tx_prefix.file_id,
            .tx_id = tx_prefix.tx_id,
            .wal_record_offset = record_offset,
            .wal_payload_offset = static_cast<uint64_t>(sizeof(RecordHeader) + cursor),
            .wal_payload_length = write_prefix.data_bytes,
            .logical_offset = write_prefix.file_offset,
            .logical_length = write_prefix.data_bytes,
            .write_epoch = write_prefix.write_epoch,
        });
        cursor += write_prefix.data_bytes;
    }

    if (cursor != payload.size()) {
        if (error) {
            *error = "local wal ref payload trailing bytes after decode";
        }
        return false;
    }
    return true;
}

}  // namespace

std::filesystem::path default_local_wal_path(const std::string& shm_name) {
    const std::string sanitized = sanitize_shm_name(shm_name);
    return std::filesystem::path("/var/tmp") / ("tachyon_local_wal_" + sanitized + ".bin");
}

bool append_transaction(const std::filesystem::path& wal_path,
                        const AppendRequest& request,
                        AppendResult* out_result,
                        std::string* error) {
    if (error) {
        error->clear();
    }
    if (out_result) {
        *out_result = AppendResult{};
    }
    std::error_code ec;
    const auto parent = wal_path.parent_path();
    if (!parent.empty()) {
        std::filesystem::create_directories(parent, ec);
        if (ec) {
            if (error) {
                *error = "failed to create local wal directory: " + ec.message();
            }
            return false;
        }
    }

    std::vector<uint8_t> payload;
    std::vector<uint64_t> write_payload_offsets;
    if (!encode_transaction_payload(request, &payload, &write_payload_offsets, error)) {
        return false;
    }
    if (write_payload_offsets.size() != request.writes.size()) {
        if (error) {
            *error = "local wal write payload offset count mismatch";
        }
        return false;
    }

    const size_t record_bytes =
        sizeof(RecordHeader) + payload.size() + sizeof(RecordFooter);
    if (record_bytes > std::numeric_limits<uint32_t>::max()) {
        if (error) {
            *error = "local wal record bytes exceed uint32 range";
        }
        return false;
    }

    WalSegment append_segment{};
    if (!select_append_segment(
            wal_path,
            static_cast<uint64_t>(record_bytes),
            &append_segment,
            error)) {
        return false;
    }

    const int fd = ::open(append_segment.path.c_str(), O_CREAT | O_RDWR | O_CLOEXEC, 0644);
    if (fd < 0) {
        if (error) {
            *error = errno_message("failed to open local wal");
        }
        return false;
    }

    bool ok = false;
    do {
        struct stat st {};
        if (::fstat(fd, &st) != 0) {
            if (error) {
                *error = errno_message("failed to stat local wal");
            }
            break;
        }
        if (st.st_size == 0) {
            const FileHeader file_header{
                .magic = kFileMagic,
                .version = kFileVersion,
                .header_bytes = sizeof(FileHeader),
            };
            if (!write_all(fd, &file_header, sizeof(file_header))) {
                if (error) {
                    *error = errno_message("failed to write local wal header");
                }
                break;
            }
        } else if (::lseek(fd, 0, SEEK_END) < 0) {
            if (error) {
                *error = errno_message("failed to seek local wal");
            }
            break;
        }

        const off_t physical_record_offset = ::lseek(fd, 0, SEEK_END);
        if (physical_record_offset < 0) {
            if (error) {
                *error = errno_message("failed to query local wal end offset");
            }
            break;
        }
        const uint64_t logical_record_offset =
            append_segment.base_offset + static_cast<uint64_t>(physical_record_offset);

        const RecordHeader record_header{
            .magic = kRecordMagic,
            .version = kFileVersion,
            .type = kCommittedTxRecordType,
            .payload_bytes = static_cast<uint32_t>(payload.size()),
            .payload_checksum = payload_checksum(payload),
            .sequence = logical_record_offset,
        };

        const RecordFooter record_footer{
            .magic = kFooterMagic,
            .record_bytes = static_cast<uint32_t>(record_bytes),
            .reserved = 0,
        };

        if (!write_all(fd, &record_header, sizeof(record_header)) ||
            !write_all(fd, payload.data(), payload.size()) ||
            !write_all(fd, &record_footer, sizeof(record_footer))) {
            if (error) {
                *error = errno_message("failed to append local wal record");
            }
            break;
        }
        if (::fdatasync(fd) != 0) {
            if (error) {
                *error = errno_message("failed to fdatasync local wal");
            }
            break;
        }
        if (out_result) {
            out_result->wal_record_offset = logical_record_offset;
            out_result->refs.clear();
            out_result->refs.reserve(request.writes.size());
            for (size_t i = 0; i < request.writes.size(); ++i) {
                const WriteRange& write = request.writes[i];
                out_result->refs.push_back(DurableRangeRef{
                    .file_id = request.file_id,
                    .tx_id = request.tx_id,
                    .wal_record_offset = logical_record_offset,
                    .wal_payload_offset =
                        static_cast<uint64_t>(sizeof(RecordHeader)) + write_payload_offsets[i],
                    .wal_payload_length = static_cast<uint64_t>(write.data.size()),
                    .logical_offset = write.file_offset,
                    .logical_length = static_cast<uint64_t>(write.data.size()),
                    .write_epoch = write.write_epoch,
                });
            }
        }
        ok = true;
    } while (false);

    const int close_rc = ::close(fd);
    if (!ok && close_rc != 0 && error && error->empty()) {
        *error = errno_message("failed to close local wal after append");
    }
    return ok;
}

bool append_transaction(const std::filesystem::path& wal_path,
                        const AppendRequest& request,
                        std::string* error) {
    return append_transaction(wal_path, request, nullptr, error);
}

LoadResult load_replay_state(const std::filesystem::path& wal_path,
                             ReplayState* out_state) {
    if (out_state) {
        *out_state = ReplayState{};
    }

    return scan_wal_segments(wal_path, out_state, nullptr);
}

LoadResult load_durable_range_refs(const std::filesystem::path& wal_path,
                                   std::vector<DurableRangeRef>* out_refs) {
    if (out_refs) {
        out_refs->clear();
    }

    return scan_wal_segments(wal_path, nullptr, out_refs);
}

bool read_durable_range_ref(const std::filesystem::path& wal_path,
                            const DurableRangeRef& ref,
                            std::vector<char>* out_bytes,
                            std::string* error) {
    if (error) {
        error->clear();
    }
    if (!out_bytes) {
        if (error) {
            *error = "local wal durable range output is null";
        }
        return false;
    }
    out_bytes->clear();
    if (ref.wal_payload_length == 0) {
        return true;
    }
    if (ref.wal_payload_length > static_cast<uint64_t>(std::numeric_limits<size_t>::max())) {
        if (error) {
            *error = "local wal durable range length exceeds addressable memory";
        }
        return false;
    }

    uint64_t absolute_offset = 0;
    if (ref.wal_record_offset > std::numeric_limits<uint64_t>::max() - ref.wal_payload_offset) {
        if (error) {
            *error = "local wal durable range offset overflow";
        }
        return false;
    }
    absolute_offset = ref.wal_record_offset + ref.wal_payload_offset;

    std::vector<WalSegment> segments;
    if (!enumerate_wal_segments(wal_path, &segments, error)) {
        return false;
    }
    const WalSegment* selected_segment = nullptr;
    for (const WalSegment& segment : segments) {
        if (absolute_offset >= segment.base_offset &&
            absolute_offset < segment.base_offset + segment.size_bytes) {
            selected_segment = &segment;
            break;
        }
    }
    if (!selected_segment ||
        absolute_offset - selected_segment->base_offset >
            std::numeric_limits<uint64_t>::max() - ref.wal_payload_length ||
        absolute_offset - selected_segment->base_offset + ref.wal_payload_length >
            selected_segment->size_bytes) {
        if (error) {
            *error = "local wal durable range segment not found";
        }
        return false;
    }
    const uint64_t physical_offset = absolute_offset - selected_segment->base_offset;

    const int fd = ::open(selected_segment->path.c_str(), O_RDONLY | O_CLOEXEC);
    if (fd < 0) {
        if (error) {
            *error = errno_message("failed to open local wal for durable range read");
        }
        return false;
    }

    out_bytes->assign(static_cast<size_t>(ref.wal_payload_length), 0);
    const bool ok = read_exact_at(fd,
                                  physical_offset,
                                  out_bytes->data(),
                                  out_bytes->size());
    const int close_rc = ::close(fd);
    if (!ok) {
        out_bytes->clear();
        if (error) {
            *error = errno_message("failed to read local wal durable range");
        }
        return false;
    }
    if (close_rc != 0) {
        out_bytes->clear();
        if (error) {
            *error = errno_message("failed to close local wal after durable range read");
        }
        return false;
    }
    return true;
}

bool prune_reclaimable_segments(const std::filesystem::path& wal_path,
                                const std::vector<DurableRangeRef>& protected_refs,
                                RetentionResult* out_result,
                                std::string* error) {
    if (error) {
        error->clear();
    }
    if (out_result) {
        *out_result = RetentionResult{};
    }

    std::vector<WalSegment> segments;
    if (!enumerate_wal_segments(wal_path, &segments, error)) {
        return false;
    }
    RetentionResult result{};
    result.segments_examined = static_cast<uint64_t>(segments.size());
    if (segments.empty()) {
        if (out_result) {
            *out_result = result;
        }
        return true;
    }

    const uint64_t active_base = segments.back().base_offset;
    result.active_segment_base_offset = active_base;
    std::error_code ec;
    for (const WalSegment& segment : segments) {
        if (segment.base_offset == active_base) {
            continue;
        }

        bool protected_segment = false;
        for (const DurableRangeRef& ref : protected_refs) {
            if (ref_overlaps_segment(ref, segment)) {
                protected_segment = true;
                break;
            }
        }
        if (protected_segment) {
            continue;
        }

        std::filesystem::remove(segment.path, ec);
        if (ec) {
            if (error) {
                *error = "failed to remove reclaimable local wal segment: " + ec.message();
            }
            return false;
        }
        result.segments_removed += 1;
        if (result.bytes_removed <= std::numeric_limits<uint64_t>::max() - segment.size_bytes) {
            result.bytes_removed += segment.size_bytes;
        } else {
            result.bytes_removed = std::numeric_limits<uint64_t>::max();
        }
    }

    if (out_result) {
        *out_result = result;
    }
    if (error) {
        error->clear();
    }
    return true;
}

bool read_segment_stats(const std::filesystem::path& wal_path,
                        SegmentStats* out_stats,
                        std::string* error) {
    if (error) {
        error->clear();
    }
    if (out_stats) {
        *out_stats = SegmentStats{};
    }
    if (!out_stats) {
        if (error) {
            *error = "local wal segment stats output is null";
        }
        return false;
    }

    std::vector<WalSegment> segments;
    if (!enumerate_wal_segments(wal_path, &segments, error)) {
        return false;
    }

    SegmentStats stats{};
    stats.segment_count = static_cast<uint64_t>(segments.size());
    for (const WalSegment& segment : segments) {
        if (stats.allocated_bytes <= std::numeric_limits<uint64_t>::max() - segment.size_bytes) {
            stats.allocated_bytes += segment.size_bytes;
        } else {
            stats.allocated_bytes = std::numeric_limits<uint64_t>::max();
        }

        uint64_t segment_end = 0;
        if (!checked_add_u64(segment.base_offset, segment.size_bytes, &segment_end)) {
            segment_end = std::numeric_limits<uint64_t>::max();
        }
        stats.logical_bytes = std::max(stats.logical_bytes, segment_end);
    }
    if (!segments.empty()) {
        stats.active_segment_base_offset = segments.back().base_offset;
    }

    *out_stats = stats;
    return true;
}

uint64_t effective_segment_bytes() {
    return configured_wal_segment_bytes();
}

bool replay_transactions_to_shared_memory(SharedMemoryManager& shm,
                                          const SuperBlock* sb,
                                          FileMeta* metas,
                                          PageAllocator& allocator,
                                          const ReplayState& state,
                                          std::string* error) {
    if (error) {
        error->clear();
    }
    if (!sb || !metas) {
        if (error) {
            *error = "invalid replay arguments";
        }
        return false;
    }

    const uint64_t page_size = static_cast<uint64_t>(TachyonConfig::Get().page_size);
    for (const CommittedTransaction& tx : state.transactions) {
        if (tx.file_id >= sb->max_files) {
            if (error) {
                *error = "local wal replay file id out of range";
            }
            return false;
        }
        FileMeta* meta = &metas[tx.file_id];
        if (!meta->is_valid) {
            if (error) {
                *error = "local wal replay target file slot is invalid";
            }
            return false;
        }

        for (const WriteRange& write : tx.writes) {
            const uint64_t target_page_offset = (write.file_offset / page_size) * page_size;
            const uint32_t offset_in_page = static_cast<uint32_t>(write.file_offset % page_size);
            if (offset_in_page + write.data.size() > page_size) {
                if (error) {
                    *error = "local wal replay write crosses page boundary";
                }
                return false;
            }

            uint32_t page_offset = TachyonConfig::NULL_OFFSET;
            Page* page = nullptr;
            if (!find_or_allocate_page_for_offset(
                    shm, meta, allocator, target_page_offset, &page_offset, &page)) {
                if (error) {
                    *error = errno_message("failed to allocate replay page");
                }
                return false;
            }
            if (!is_valid_page_offset(sb, page_offset)) {
                if (error) {
                    *error = "local wal replay allocated invalid page offset";
                }
                return false;
            }

            const uint32_t resident_write_epoch =
                page->write_epoch.load(std::memory_order_acquire);
            if (resident_write_epoch > write.write_epoch) {
                continue;
            }

            char* data_ptr = static_cast<char*>(shm.get_ptr(page->data_offset));
            std::memcpy(data_ptr + offset_in_page, write.data.data(), write.data.size());
            page->state.store(PageState::READY, std::memory_order_release);
            page->data_len = std::max<uint32_t>(
                page->data_len,
                static_cast<uint32_t>(offset_in_page + write.data.size()));
            page->write_epoch.store(write.write_epoch, std::memory_order_release);
            page->local_durable_epoch.store(write.write_epoch, std::memory_order_release);
            page->local_durable_dirty_start.store(0, std::memory_order_release);
            page->local_durable_dirty_end.store(0, std::memory_order_release);
        }

        meta->file_size = tx.visible_file_size;
    }
    return true;
}

bool load_and_replay_to_shared_memory(const std::filesystem::path& wal_path,
                                      SharedMemoryManager& shm,
                                      const SuperBlock* sb,
                                      FileMeta* metas,
                                      PageAllocator& allocator,
                                      ApplyResult* out_result,
                                      std::string* error) {
    if (error) {
        error->clear();
    }
    if (out_result) {
        *out_result = ApplyResult{};
    }

    ReplayState state;
    const LoadResult load_result = load_replay_state(wal_path, &state);
    if (load_result.status != LoadStatus::OK) {
        if (error) {
            *error = "local wal replay load failed path=" + wal_path.string() +
                     " status=" + std::to_string(static_cast<uint32_t>(load_result.status)) +
                     " detail=" + load_result.message;
        }
        return false;
    }

    if (!replay_transactions_to_shared_memory(shm, sb, metas, allocator, state, error)) {
        return false;
    }

    if (out_result) {
        out_result->transaction_count = state.transactions.size();
        out_result->ignored_torn_tail = load_result.ignored_torn_tail;
    }
    return true;
}

}  // namespace tachyon::core::local_wal
