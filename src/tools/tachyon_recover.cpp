#include <algorithm>
#include <chrono>
#include <cstdlib>
#include <cstdint>
#include <cstring>
#include <iomanip>
#include <iostream>
#include <limits>
#include <memory>
#include <streambuf>
#include <string>
#include <thread>
#include <vector>

// AWS SDK Headers
#include <aws/core/Aws.h>
#include <aws/core/auth/AWSCredentialsProvider.h>
#include <aws/core/http/HttpTypes.h>
#include <aws/s3/S3Client.h>
#include <aws/s3/model/PutObjectRequest.h>

#include "core/allocator.hpp"
#include "core/config.hpp"
#include "core/layout.hpp"
#include "core/ring_buffer.hpp"
#include "core/shm_manager.hpp"

class AwsSdkGuard {
public:
    AwsSdkGuard() {
        Aws::InitAPI(options_);
    }

    ~AwsSdkGuard() {
        Aws::ShutdownAPI(options_);
    }

private:
    Aws::SDKOptions options_;
};

class TachyonPageStreambuf : public std::streambuf {
public:
    TachyonPageStreambuf(SharedMemoryManager& shm, uint32_t first_page_offset, size_t total_size)
        : shm_(shm), current_page_offset_(first_page_offset), bytes_remaining_(total_size) {
        load_current_page();
    }

private:
    int_type underflow() override {
        if (bytes_remaining_ == 0) {
            return traits_type::eof();
        }

        if (current_page_ptr_) {
            current_page_offset_ = current_page_ptr_->next_offset;
        }

        if (current_page_offset_ == TachyonConfig::NULL_OFFSET) {
            return traits_type::eof();
        }

        load_current_page();

        if (this->gptr() == this->egptr()) {
            return traits_type::eof();
        }

        return traits_type::to_int_type(*this->gptr());
    }

    void load_current_page() {
        if (current_page_offset_ == TachyonConfig::NULL_OFFSET || bytes_remaining_ == 0) {
            setg(nullptr, nullptr, nullptr);
            return;
        }

        current_page_ptr_ = reinterpret_cast<Page*>(shm_.get_ptr(current_page_offset_));
        char* data_start = static_cast<char*>(shm_.get_ptr(current_page_ptr_->data_offset));

        const size_t bytes_in_page = std::min(static_cast<size_t>(current_page_ptr_->data_len), bytes_remaining_);
        setg(data_start, data_start, data_start + bytes_in_page);
        bytes_remaining_ -= bytes_in_page;
    }

    SharedMemoryManager& shm_;
    uint32_t current_page_offset_;
    Page* current_page_ptr_ = nullptr;
    size_t bytes_remaining_;
};

class TachyonStream : public Aws::IOStream {
public:
    TachyonStream(SharedMemoryManager& shm, uint32_t first_page_offset, size_t total_size)
        : Aws::IOStream(&buffer_), buffer_(shm, first_page_offset, total_size) {}

private:
    TachyonPageStreambuf buffer_;
};

std::string get_state_string(SharedMemoryState state_val) {
    switch (state_val) {
        case SharedMemoryState::UNKNOWN: return "UNKNOWN";
        case SharedMemoryState::FORMATTING: return "FORMATTING";
        case SharedMemoryState::SYNCING: return "SYNCING";
        case SharedMemoryState::READY: return "READY";
        case SharedMemoryState::DRAINING: return "DRAINING";
        case SharedMemoryState::CORRUPTED: return "CORRUPTED";
        default: return "INVALID(" + std::to_string(static_cast<int>(state_val)) + ")";
    }
}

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

inline bool page_has_unflushed_writes(const Page* page) {
    const uint32_t write_epoch = page->write_epoch.load(std::memory_order_acquire);
    const uint32_t committed_epoch = page->committed_epoch.load(std::memory_order_acquire);
    return write_epoch != committed_epoch;
}

bool file_has_unflushed_writes(SharedMemoryManager& shm, const SuperBlock* sb, const FileMeta* meta) {
    uint32_t current = meta->first_page_offset;
    size_t hop_count = 0;

    while (current != TachyonConfig::NULL_OFFSET) {
        if (++hop_count > sb->total_pages + 1) {
            std::cerr << "[Recover] CRITICAL: Page chain loop detected while scanning dirty pages." << std::endl;
            std::abort();
        }

        if (!is_valid_page_offset(sb, current)) {
            std::cerr << "[Recover] CRITICAL: Invalid page offset while scanning dirty pages: "
                      << current << std::endl;
            std::abort();
        }

        Page* page = reinterpret_cast<Page*>(shm.get_ptr(current));
        if (page_has_unflushed_writes(page)) {
            return true;
        }

        current = page->next_offset;
    }

    return false;
}

void mark_file_pages_clean(SharedMemoryManager& shm, const SuperBlock* sb, const FileMeta* meta) {
    uint32_t current = meta->first_page_offset;
    size_t hop_count = 0;

    while (current != TachyonConfig::NULL_OFFSET) {
        if (++hop_count > sb->total_pages + 1) {
            std::cerr << "[Recover] CRITICAL: Page chain loop detected while committing dirty pages." << std::endl;
            std::abort();
        }

        if (!is_valid_page_offset(sb, current)) {
            std::cerr << "[Recover] CRITICAL: Invalid page offset while committing dirty pages: "
                      << current << std::endl;
            std::abort();
        }

        Page* page = reinterpret_cast<Page*>(shm.get_ptr(current));
        const uint32_t write_epoch = page->write_epoch.load(std::memory_order_acquire);
        page->committed_epoch.store(write_epoch, std::memory_order_release);
        current = page->next_offset;
    }
}

uint32_t count_dirty_orphan_files(SharedMemoryManager& shm, SuperBlock* sb, FileMeta* metas) {
    uint32_t count = 0;
    for (uint32_t i = 0; i < sb->max_files; ++i) {
        FileMeta* meta = &metas[i];
        if (!meta->is_valid || meta->file_size == 0 ||
            meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
            continue;
        }

        if (file_has_unflushed_writes(shm, sb, meta)) {
            ++count;
        }
    }
    return count;
}

void print_help(const char* prog) {
    std::cout << "Usage: " << prog
              << " [list|recover <file_id>|recover-orphans|stats]" << std::endl;
}

void list_files(SuperBlock* sb, FileMeta* metas) {
    std::cout << "\n[Tachyon Recovery] Active Files in SHM:\n";
    std::cout << std::string(80, '-') << std::endl;
    std::cout << std::left << std::setw(8) << "ID"
              << std::setw(40) << "Filename"
              << std::setw(15) << "Size (Bytes)"
              << "Status" << std::endl;
    std::cout << std::string(80, '-') << std::endl;

    int count = 0;
    for (uint32_t i = 0; i < sb->max_files; ++i) {
        if (metas[i].file_size > 0 || metas[i].first_page_offset != TachyonConfig::NULL_OFFSET) {
            std::string status;
            if (metas[i].first_page_offset == TachyonConfig::NULL_OFFSET) {
                status = "Synced (S3)";
            } else {
                status = "Dirty (RAM)";
            }

            std::cout << std::left << std::setw(8) << i
                      << std::setw(50) << metas[i].filename
                      << std::setw(15) << metas[i].file_size
                      << status << std::endl;
            count++;
        }
    }

    if (count == 0) {
        std::cout << "(No active files found)" << std::endl;
    }
    std::cout << std::string(80, '-') << std::endl;
}

bool trigger_recovery(SuperBlock* sb, FileMeta* metas, uint32_t target_id) {
    if (target_id >= sb->max_files || !metas[target_id].is_valid) {
        std::cerr << "Error: Invalid or empty File ID " << target_id << std::endl;
        return false;
    }

    FileMeta& target = metas[target_id];
    if (target.first_page_offset == TachyonConfig::NULL_OFFSET) {
        std::cout << "[Recover] Skip: File " << target.filename
                  << " is already synced to S3 (No data in RAM)." << std::endl;
        return true;
    }

    std::cout << "[Recover] Scheduling upload for: " << target.filename
              << " (ID: " << target_id << ")..." << std::endl;

    const size_t meta_offset = sb->meta_area_offset + (target_id * sizeof(FileMeta));
    int retries = 0;
    while (!sb->ring_buffer.push(EventType::FILE_CLOSE, static_cast<uint32_t>(meta_offset))) {
        if (++retries > 100) {
            std::cerr << "Error: Ring Buffer Full! Is the Worker running?" << std::endl;
            return false;
        }
        std::this_thread::sleep_for(std::chrono::milliseconds(10));
    }

    std::cout << "[Recover] Signal sent. Check Worker logs." << std::endl;
    return true;
}

void show_stats(SharedMemoryManager& shm, SuperBlock* sb, FileMeta* metas) {
    PageAllocator allocator(shm.get_base());

    const uint32_t total = allocator.get_total_count();
    const uint32_t used = allocator.get_used_count();
    const uint32_t free = total - used;
    const uint32_t dirty_orphans = count_dirty_orphan_files(shm, sb, metas);

    const auto current_state = sb->state.load(std::memory_order_acquire);
    const std::string state_str = get_state_string(current_state);

    std::string color_code = "\033[0m";
    if (current_state == SharedMemoryState::READY) color_code = "\033[1;32m";
    else if (current_state == SharedMemoryState::SYNCING) color_code = "\033[1;33m";
    else if (current_state == SharedMemoryState::CORRUPTED) color_code = "\033[1;31m";

    std::cout << "[Stats] System State: " << color_code << state_str << "\033[0m" << std::endl;
    std::cout << "[Stats] Pool Usage: " << used << "/" << total
              << " Pages (Free: " << free << ")" << std::endl;
    std::cout << "[Stats] Ring Buffer: "
              << (sb->ring_buffer.is_empty() ? "Empty" : "Has Data") << std::endl;
    std::cout << "[Stats] Dirty Orphan Files: " << dirty_orphans << std::endl;
}

Aws::S3::S3Client make_s3_client_from_config(const TachyonConfig& config) {
    Aws::S3::S3ClientConfiguration client_config;
    client_config.endpointOverride = config.s3_endpoint.c_str();
    client_config.region = config.s3_region.c_str();
    if (config.s3_force_http_scheme) {
        client_config.scheme = Aws::Http::Scheme::HTTP;
    }
    client_config.useVirtualAddressing = config.s3_use_virtual_addressing;

    return Aws::S3::S3Client(
        Aws::Auth::AWSCredentials(
            config.s3_access_key.c_str(),
            config.s3_secret_key.c_str()
        ),
        nullptr,
        client_config
    );
}

bool upload_orphan_file(Aws::S3::S3Client& s3_client,
                        SharedMemoryManager& shm,
                        const SuperBlock* sb,
                        const std::string& bucket,
                        FileMeta* meta) {
    if (!meta || !meta->is_valid || meta->file_size == 0 ||
        meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
        return true;
    }

    const bool file_dirty = file_has_unflushed_writes(shm, sb, meta);
    if (!file_dirty) {
        return true;
    }

    if (meta->file_size > static_cast<uint64_t>(std::numeric_limits<long long>::max())) {
        std::cerr << "[Recover] File too large for PutObject content-length: " << meta->filename << std::endl;
        return false;
    }

    const char* key_name = (meta->filename[0] == '/') ? meta->filename + 1 : meta->filename;
    Aws::S3::Model::PutObjectRequest request;
    request.SetBucket(bucket.c_str());
    request.SetKey(key_name);
    request.SetContentLength(static_cast<long long>(meta->file_size));

    auto stream_ptr = Aws::MakeShared<TachyonStream>(
        "RecoverOrphanInputStream",
        shm,
        meta->first_page_offset,
        static_cast<size_t>(meta->file_size)
    );
    request.SetBody(stream_ptr);

    const auto outcome = s3_client.PutObject(request);
    if (!outcome.IsSuccess()) {
        const auto& error = outcome.GetError();
        std::cerr << "[Recover] PutObject failed for " << meta->filename << ": "
                  << error.GetExceptionName() << " - " << error.GetMessage() << std::endl;
        return false;
    }

    mark_file_pages_clean(shm, sb, meta);
    std::cout << "[Recover] Recovered orphan file: " << meta->filename
              << " (" << meta->file_size << " bytes)" << std::endl;
    return true;
}

bool recover_orphans(Aws::S3::S3Client& s3_client,
                     SharedMemoryManager& shm,
                     SuperBlock* sb,
                     FileMeta* metas,
                     const std::string& bucket) {
    bool all_ok = true;
    uint32_t recovered = 0;
    uint32_t failed = 0;

    for (uint32_t i = 0; i < sb->max_files; ++i) {
        FileMeta* meta = &metas[i];
        if (!meta->is_valid || meta->file_size == 0 ||
            meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
            continue;
        }

        if (!file_has_unflushed_writes(shm, sb, meta)) {
            continue;
        }

        if (upload_orphan_file(s3_client, shm, sb, bucket, meta)) {
            ++recovered;
        } else {
            ++failed;
            all_ok = false;
        }
    }

    std::cout << "[Recover] recover-orphans summary: recovered=" << recovered
              << ", failed=" << failed << std::endl;
    return all_ok;
}

int main(int argc, char** argv) {
    if (argc < 2) {
        print_help(argv[0]);
        return 1;
    }

    const std::string cmd = argv[1];
    if (cmd != "list" && cmd != "recover" && cmd != "recover-orphans" && cmd != "stats") {
        print_help(argv[0]);
        return 1;
    }

    try {
        const auto& config = TachyonConfig::Get();

        SharedMemoryManager shm("tachyon_shm_pool", config.pool_size);
        auto* sb = static_cast<SuperBlock*>(shm.get_base());
        if (sb->magic != TACHYON_MAGIC) {
            std::cerr << "Error: Invalid Shared Memory Magic! (Is it formatted?)" << std::endl;
            return 1;
        }

        FileMeta* metas = reinterpret_cast<FileMeta*>(
            static_cast<char*>(shm.get_base()) + sb->meta_area_offset
        );

        if (cmd == "list") {
            list_files(sb, metas);
            return 0;
        }

        if (cmd == "recover") {
            if (argc < 3) {
                std::cerr << "Usage: recover <file_id>" << std::endl;
                return 1;
            }
            const uint32_t id = static_cast<uint32_t>(std::stoul(argv[2]));
            return trigger_recovery(sb, metas, id) ? 0 : 1;
        }

        if (cmd == "stats") {
            show_stats(shm, sb, metas);
            return 0;
        }

        if (cmd == "recover-orphans") {
            AwsSdkGuard aws_sdk_guard;
            Aws::S3::S3Client s3_client = make_s3_client_from_config(config);
            return recover_orphans(s3_client, shm, sb, metas, config.s3_bucket) ? 0 : 1;
        }

        print_help(argv[0]);
        return 1;
    } catch (const std::exception& e) {
        std::cerr << "Error: " << e.what() << std::endl;
        return 1;
    }
}
