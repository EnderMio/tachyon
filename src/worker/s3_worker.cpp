#include <iostream>
#include <thread>
#include <chrono>
#include <atomic>
#include <csignal>
#include <sstream>
#include <streambuf>
#include <random>
#include <algorithm>
#include <cassert>
#include <climits>
#include <condition_variable>
#include <cstddef>
#include <cstdint>
#include <cstdlib>
#include <functional>
#include <mutex>
#include <queue>
#include <unordered_map>
#include <unordered_set>
#include <vector>

// AWS SDK Headers
#include <aws/core/Aws.h>
#include <aws/s3/S3Client.h>
#include <aws/s3/model/PutObjectRequest.h>
#include <aws/s3/model/ListObjectsV2Request.h>
#include <aws/s3/model/ListObjectsV2Result.h>
#include <aws/s3/model/HeadBucketRequest.h>
#include <aws/s3/model/CreateBucketRequest.h>
#include <aws/core/auth/AWSCredentialsProvider.h>
#include <aws/s3/model/GetObjectRequest.h>

// Core Headers
#include "core/shm_manager.hpp"
#include "core/layout.hpp"
#include "core/ring_buffer.hpp"
#include "core/config.hpp"
#include "core/allocator.hpp" 
#include "core/file_registry.hpp"

std::atomic<bool> g_running{true};

void signal_handler(int) {
    g_running.store(false, std::memory_order_relaxed);
}

constexpr int kUploadRetryCount = 3;
constexpr int kUploadRetryBaseDelayMs = 200;
constexpr size_t kBackgroundFlushMinThreads = 2;
constexpr size_t kBackgroundFlushMaxThreads = 4;
constexpr int kBackgroundFlushDebounceMs = 200;
constexpr uint32_t kSpearMinConfidence = 2;
constexpr uint32_t kSpearPrefetchPages = 4;
constexpr double kSpearMinFreeHeadroomRatio = 0.30;
constexpr double kEvictionTriggerFreeRatio = 0.15;
constexpr double kEvictionTargetFreeRatio = 0.35;
constexpr uint32_t kEvictionBatchPages = 128;
constexpr uint32_t kSpearKeepWindowPages = 8;
constexpr uint32_t kFallbackKeepWindowPages = 2;
constexpr int kEvictionTickMs = 100;
constexpr uint32_t kEmergencyFlushMaxFilesPerPass = 2;

struct PageFlushTask {
    uint32_t page_offset = TachyonConfig::NULL_OFFSET;
    uint32_t meta_offset = TachyonConfig::NULL_OFFSET;
    bool is_speculative = false;
};

class BackgroundFlushPool {
public:
    using FlushTaskHandler = std::function<void(const PageFlushTask&)>;

    BackgroundFlushPool(size_t thread_count, FlushTaskHandler handler)
        : handler_(std::move(handler)) {
        const size_t actual_threads = std::max<size_t>(1, thread_count);
        workers_.reserve(actual_threads);
        for (size_t i = 0; i < actual_threads; ++i) {
            workers_.emplace_back([this]() { worker_loop(); });
        }
    }

    ~BackgroundFlushPool() {
        stop();
    }

    void submit(const PageFlushTask& task) {
        if (task.page_offset == TachyonConfig::NULL_OFFSET || task.meta_offset == TachyonConfig::NULL_OFFSET) {
            return;
        }

        std::lock_guard<std::mutex> guard(mutex_);
        if (stopping_) {
            return;
        }

        const uint64_t dedupe_key =
            (static_cast<uint64_t>(task.meta_offset) << 32) | static_cast<uint64_t>(task.page_offset);
        if (dedupe_keys_.find(dedupe_key) != dedupe_keys_.end()) {
            return;
        }

        queue_.push(task);
        dedupe_keys_.insert(dedupe_key);
        pending_by_meta_[task.meta_offset]++;
        cv_.notify_one();
    }

    void wait_for_file(uint32_t meta_offset) {
        if (meta_offset == TachyonConfig::NULL_OFFSET) {
            return;
        }

        std::unique_lock<std::mutex> lock(mutex_);
        idle_cv_.wait(lock, [this, meta_offset]() {
            return get_count_unlocked(pending_by_meta_, meta_offset) == 0 &&
                   get_count_unlocked(inflight_by_meta_, meta_offset) == 0;
        });
    }

    bool has_pending_or_inflight(uint32_t meta_offset) {
        std::lock_guard<std::mutex> guard(mutex_);
        return get_count_unlocked(pending_by_meta_, meta_offset) > 0 ||
               get_count_unlocked(inflight_by_meta_, meta_offset) > 0;
    }

    void stop() {
        {
            std::lock_guard<std::mutex> guard(mutex_);
            if (stopping_) {
                return;
            }
            stopping_ = true;
        }
        cv_.notify_all();
        for (auto& worker : workers_) {
            if (worker.joinable()) {
                worker.join();
            }
        }
        workers_.clear();
    }

private:
    static size_t get_count_unlocked(const std::unordered_map<uint32_t, size_t>& m, uint32_t key) {
        auto it = m.find(key);
        return (it == m.end()) ? 0 : it->second;
    }

    static void dec_and_cleanup_unlocked(std::unordered_map<uint32_t, size_t>& m, uint32_t key) {
        auto it = m.find(key);
        if (it == m.end()) {
            return;
        }
        if (it->second <= 1) {
            m.erase(it);
        } else {
            it->second--;
        }
    }

    void worker_loop() {
        while (true) {
            PageFlushTask task{};
            {
                std::unique_lock<std::mutex> lock(mutex_);
                cv_.wait(lock, [this]() { return stopping_ || !queue_.empty(); });
                if (queue_.empty()) {
                    if (stopping_) {
                        return;
                    }
                    continue;
                }

                task = queue_.front();
                queue_.pop();

                const uint64_t dedupe_key =
                    (static_cast<uint64_t>(task.meta_offset) << 32) | static_cast<uint64_t>(task.page_offset);
                dedupe_keys_.erase(dedupe_key);
                dec_and_cleanup_unlocked(pending_by_meta_, task.meta_offset);
                inflight_by_meta_[task.meta_offset]++;
            }

            handler_(task);

            {
                std::lock_guard<std::mutex> guard(mutex_);
                dec_and_cleanup_unlocked(inflight_by_meta_, task.meta_offset);
                if (get_count_unlocked(pending_by_meta_, task.meta_offset) == 0 &&
                    get_count_unlocked(inflight_by_meta_, task.meta_offset) == 0) {
                    idle_cv_.notify_all();
                }
            }
        }
    }

    FlushTaskHandler handler_;
    std::vector<std::thread> workers_;
    std::queue<PageFlushTask> queue_;
    std::unordered_set<uint64_t> dedupe_keys_;
    std::unordered_map<uint32_t, size_t> pending_by_meta_;
    std::unordered_map<uint32_t, size_t> inflight_by_meta_;
    std::mutex mutex_;
    std::condition_variable cv_;
    std::condition_variable idle_cv_;
    bool stopping_ = false;
};

// ---------------------------------------------------------
// 自定义 Streambuf：实现零拷贝链表读取
// ---------------------------------------------------------
class TachyonPageStreambuf : public std::streambuf {
public:
    TachyonPageStreambuf(SharedMemoryManager& shm, uint32_t first_page_offset, size_t total_size)
        : shm_(shm), current_page_offset_(first_page_offset), bytes_remaining_(total_size) {
        load_current_page();
    }

private:
    int_type underflow() override {
        if (bytes_remaining_ == 0) return traits_type::eof();

        // 移动到下一页
        if (current_page_ptr_) {
            current_page_offset_ = current_page_ptr_->next_offset;
        }

        if (current_page_offset_ == TachyonConfig::NULL_OFFSET) return traits_type::eof();

        load_current_page();

        if (this->gptr() == this->egptr()) return traits_type::eof();

        return traits_type::to_int_type(*this->gptr());
    }

    void load_current_page() {
        if (current_page_offset_ == TachyonConfig::NULL_OFFSET || bytes_remaining_ == 0) {
            setg(nullptr, nullptr, nullptr);
            return;
        }

        current_page_ptr_ = reinterpret_cast<Page*>(shm_.get_ptr(current_page_offset_));
        char* data_start = static_cast<char*>(shm_.get_ptr(current_page_ptr_->data_offset));
        
        // 计算当前页有效读取长度
        size_t bytes_in_page = std::min((size_t)current_page_ptr_->data_len, bytes_remaining_);
        
        setg(data_start, data_start, data_start + bytes_in_page);
        bytes_remaining_ -= bytes_in_page;
    }

    SharedMemoryManager& shm_;
    uint32_t current_page_offset_;
    Page* current_page_ptr_ = nullptr;
    size_t bytes_remaining_;
};

// ---------------------------------------------------------
// 辅助类：绑定 Streambuf 和 IOStream 的生命周期
// ---------------------------------------------------------
class TachyonStream : public Aws::IOStream {
public:
    TachyonStream(SharedMemoryManager& shm, uint32_t first_page_offset, size_t total_size)
        : Aws::IOStream(&buffer_), 
          buffer_(shm, first_page_offset, total_size) {}

private:
    TachyonPageStreambuf buffer_;
};

namespace {

uint32_t page_desc_area_start(const SuperBlock* sb) {
    return sb->file_index_offset + sb->file_index_capacity * sizeof(uint32_t);
}

bool is_valid_meta_offset(const SuperBlock* sb, uint32_t meta_offset) {
    const uint64_t start = sb->meta_area_offset;
    const uint64_t end = start + static_cast<uint64_t>(sb->max_files) * sizeof(FileMeta);
    const uint64_t candidate_end = static_cast<uint64_t>(meta_offset) + sizeof(FileMeta);

    if (meta_offset < start || candidate_end > end) {
        return false;
    }

    return ((meta_offset - static_cast<uint32_t>(start)) % sizeof(FileMeta)) == 0;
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

FileMeta* meta_from_offset(SharedMemoryManager& shm, const SuperBlock* sb, uint32_t meta_offset) {
    if (!is_valid_meta_offset(sb, meta_offset)) {
        return nullptr;
    }
    return reinterpret_cast<FileMeta*>(shm.get_ptr(meta_offset));
}

bool file_contains_page(SharedMemoryManager& shm, const SuperBlock* sb, const FileMeta* meta, uint32_t page_offset) {
    uint32_t current = meta->first_page_offset;
    size_t hop_count = 0;

    while (current != TachyonConfig::NULL_OFFSET) {
        if (++hop_count > sb->total_pages + 1) {
            std::cerr << "[Worker] CRITICAL: Page chain loop detected while resolving WRITE_PAGE." << std::endl;
#ifndef NDEBUG
            std::abort();
#endif
            return false;
        }

        if (!is_valid_page_offset(sb, current)) {
            std::cerr << "[Worker] CRITICAL: Invalid page offset in file chain: " << current << std::endl;
#ifndef NDEBUG
            std::abort();
#endif
            return false;
        }

        if (current == page_offset) {
            return true;
        }

        Page* page = reinterpret_cast<Page*>(shm.get_ptr(current));
        current = page->next_offset;
    }

    return false;
}

uint32_t find_meta_offset_for_page(SharedMemoryManager& shm, const SuperBlock* sb, uint32_t page_offset) {
    if (!is_valid_page_offset(sb, page_offset)) {
        return TachyonConfig::NULL_OFFSET;
    }

    auto* metas = reinterpret_cast<FileMeta*>(static_cast<char*>(shm.get_base()) + sb->meta_area_offset);
    for (uint32_t i = 0; i < sb->max_files; ++i) {
        FileMeta* meta = &metas[i];
        if (!meta->is_valid || meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
            continue;
        }
        if (file_contains_page(shm, sb, meta, page_offset)) {
            return static_cast<uint32_t>(shm.get_offset(meta));
        }
    }

    return TachyonConfig::NULL_OFFSET;
}

bool file_has_dirty_pages(SharedMemoryManager& shm, const SuperBlock* sb, FileMeta* meta) {
    uint32_t current = meta->first_page_offset;
    size_t hop_count = 0;

    while (current != TachyonConfig::NULL_OFFSET) {
        if (++hop_count > sb->total_pages + 1) {
            std::cerr << "[Worker] CRITICAL: Page chain loop detected during dirty scan." << std::endl;
#ifndef NDEBUG
            std::abort();
#endif
            return false;
        }

        if (!is_valid_page_offset(sb, current)) {
            std::cerr << "[Worker] CRITICAL: Invalid page offset in dirty scan: " << current << std::endl;
#ifndef NDEBUG
            std::abort();
#endif
            return false;
        }

        Page* page = reinterpret_cast<Page*>(shm.get_ptr(current));
        if (page->is_dirty) {
            return true;
        }
        current = page->next_offset;
    }

    return false;
}

bool upload_file_to_s3(Aws::S3::S3Client& s3_client,
                       SharedMemoryManager& shm,
                       const std::string& bucket_name,
                       FileMeta* meta,
                       const char* reason_tag) {
    if (!meta || meta->file_size == 0 || meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
        return true;
    }

    const char* key_name = (meta->filename[0] == '/') ? meta->filename + 1 : meta->filename;

    for (int attempt = 0; attempt < kUploadRetryCount; ++attempt) {
        if (attempt > 0) {
            const int backoff_ms = kUploadRetryBaseDelayMs * (1 << attempt);
            std::this_thread::sleep_for(std::chrono::milliseconds(backoff_ms));
        }

        Aws::S3::Model::PutObjectRequest request;
        request.SetBucket(bucket_name.c_str());
        request.SetKey(key_name);

        auto stream_ptr = Aws::MakeShared<TachyonStream>(
            "PutObjectInputStream",
            shm,
            meta->first_page_offset,
            meta->file_size
        );

        request.SetBody(stream_ptr);
        request.SetContentLength(static_cast<long long>(meta->file_size));

        auto outcome = s3_client.PutObject(request);
        if (outcome.IsSuccess()) {
            std::cout << "[Upload][" << reason_tag << "] Success: " << key_name << std::endl;
            return true;
        }

        std::cerr << "[Upload][" << reason_tag << "] Attempt " << (attempt + 1)
                  << " failed: " << outcome.GetError().GetMessage() << std::endl;
    }

    return false;
}

uint32_t ensure_page_for_index(SharedMemoryManager& shm,
                               PageAllocator& allocator,
                               FileMeta* meta,
                               uint32_t target_idx,
                               size_t page_size) {
    SuperBlock* sb = static_cast<SuperBlock*>(shm.get_base());
    std::lock_guard<SpinLock> guard(sb->allocator_lock);

    uint32_t current = meta->first_page_offset;
    uint32_t prev = TachyonConfig::NULL_OFFSET;
    uint32_t idx = 0;

    while (current != TachyonConfig::NULL_OFFSET && idx < target_idx) {
        Page* page = reinterpret_cast<Page*>(shm.get_ptr(current));
        prev = current;
        current = page->next_offset;
        idx++;
    }

    if (current != TachyonConfig::NULL_OFFSET && idx == target_idx) {
        Page* page = reinterpret_cast<Page*>(shm.get_ptr(current));
        page->file_offset = static_cast<uint64_t>(target_idx) * page_size;
        return current;
    }

    while (idx <= target_idx) {
        const uint32_t new_page_offset = allocator.allocate_under_lock();
        if (new_page_offset == TachyonConfig::NULL_OFFSET) {
            return TachyonConfig::NULL_OFFSET;
        }

        Page* new_page = reinterpret_cast<Page*>(shm.get_ptr(new_page_offset));
        new_page->next_offset = TachyonConfig::NULL_OFFSET;
        new_page->data_len = 0;
        new_page->is_dirty = false;
        new_page->pin_count.store(0, std::memory_order_relaxed);
        new_page->file_offset = static_cast<uint64_t>(idx) * page_size;

        if (meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
            meta->first_page_offset = new_page_offset;
        } else if (prev != TachyonConfig::NULL_OFFSET) {
            Page* prev_page = reinterpret_cast<Page*>(shm.get_ptr(prev));
            prev_page->next_offset = new_page_offset;
        }

        meta->last_page_offset = new_page_offset;
        prev = new_page_offset;
        current = new_page_offset;

        if (idx == target_idx) {
            break;
        }
        idx++;
    }

    return current;
}

void maybe_issue_spear_prefetch(SharedMemoryManager& shm,
                                PageAllocator& allocator,
                                BackgroundFlushPool* prefetch_pool,
                                FileMeta* meta,
                                uint32_t meta_offset,
                                uint32_t current_page_idx,
                                size_t page_size) {
    if (!prefetch_pool || !meta) {
        return;
    }

    if (meta->last_page_idx == TachyonConfig::NULL_OFFSET) {
        meta->last_page_idx = current_page_idx;
        meta->last_stride = 0;
        meta->stride_confidence = 0;
        return;
    }

    int64_t stride64 = static_cast<int64_t>(current_page_idx) - static_cast<int64_t>(meta->last_page_idx);
    if (stride64 > static_cast<int64_t>(INT32_MAX)) stride64 = INT32_MAX;
    if (stride64 < static_cast<int64_t>(INT32_MIN)) stride64 = INT32_MIN;
    const int32_t current_stride = static_cast<int32_t>(stride64);

    if (current_stride == meta->last_stride) {
        if (meta->stride_confidence < UINT32_MAX) {
            meta->stride_confidence++;
        }
    } else {
        meta->last_stride = current_stride;
        meta->stride_confidence = 0;
    }
    meta->last_page_idx = current_page_idx;

    if (meta->stride_confidence < kSpearMinConfidence || current_stride == 0) {
        return;
    }

    const uint32_t total_pages = allocator.get_total_count();
    const uint32_t free_pages = allocator.get_free_count();
    if (total_pages == 0) {
        return;
    }

    const double free_ratio = static_cast<double>(free_pages) / static_cast<double>(total_pages);
    if (free_ratio <= kSpearMinFreeHeadroomRatio) {
        return;
    }

    uint32_t issued = 0;
    for (uint32_t i = 1; i <= kSpearPrefetchPages; ++i) {
        const int64_t predicted_idx64 =
            static_cast<int64_t>(current_page_idx) + static_cast<int64_t>(current_stride) * static_cast<int64_t>(i);
        if (predicted_idx64 < 0 || predicted_idx64 > static_cast<int64_t>(UINT32_MAX)) {
            continue;
        }

        const uint32_t predicted_idx = static_cast<uint32_t>(predicted_idx64);
        const uint64_t predicted_offset = static_cast<uint64_t>(predicted_idx) * page_size;
        if (predicted_offset >= meta->file_size) {
            if (current_stride > 0) {
                break;
            }
            continue;
        }

        const uint32_t predicted_page_offset = ensure_page_for_index(shm, allocator, meta, predicted_idx, page_size);
        if (predicted_page_offset == TachyonConfig::NULL_OFFSET) {
            break;
        }

        Page* predicted_page = reinterpret_cast<Page*>(shm.get_ptr(predicted_page_offset));
        predicted_page->file_offset = predicted_offset;

        const PageState state = predicted_page->state.load(std::memory_order_acquire);
        if (state == PageState::READY || state == PageState::FETCHING) {
            continue;
        }

        PageState expected = PageState::ALLOCATED;
        if (!predicted_page->state.compare_exchange_strong(
                expected,
                PageState::FETCHING,
                std::memory_order_acq_rel,
                std::memory_order_acquire)) {
            continue;
        }

        prefetch_pool->submit(PageFlushTask{
            .page_offset = predicted_page_offset,
            .meta_offset = meta_offset,
            .is_speculative = true
        });
        issued++;
    }

    if (issued > 0) {
        std::cout << "[SPEAR] Pattern detected for " << meta->filename
                  << ": stride=" << current_stride
                  << ", confidence=" << meta->stride_confidence
                  << ", prefetching " << issued << " pages" << std::endl;
    }
}

bool is_low_value_page_for_eviction(const FileMeta* meta, uint32_t page_idx) {
    if (!meta) {
        return false;
    }

    if (meta->last_page_idx == TachyonConfig::NULL_OFFSET) {
        return true;
    }

    const int64_t delta =
        static_cast<int64_t>(page_idx) - static_cast<int64_t>(meta->last_page_idx);
    const uint64_t abs_delta = (delta >= 0)
        ? static_cast<uint64_t>(delta)
        : static_cast<uint64_t>(-delta);

    if (meta->stride_confidence >= kSpearMinConfidence) {
        if (meta->last_stride > 0) {
            return static_cast<int64_t>(page_idx) + static_cast<int64_t>(kSpearKeepWindowPages) <
                   static_cast<int64_t>(meta->last_page_idx);
        }
        if (meta->last_stride < 0) {
            return static_cast<int64_t>(page_idx) >
                   static_cast<int64_t>(meta->last_page_idx) + static_cast<int64_t>(kSpearKeepWindowPages);
        }
        return abs_delta > kSpearKeepWindowPages;
    }

    return abs_delta > kFallbackKeepWindowPages;
}

uint32_t evict_low_value_clean_pages(SharedMemoryManager& shm,
                                     SuperBlock* sb,
                                     PageAllocator& allocator,
                                     BackgroundFlushPool* flush_pool,
                                     BackgroundFlushPool* prefetch_pool,
                                     uint32_t target_reclaim_pages,
                                     size_t page_size) {
    if (target_reclaim_pages == 0) {
        return 0;
    }

    auto* metas = reinterpret_cast<FileMeta*>(static_cast<char*>(shm.get_base()) + sb->meta_area_offset);
    uint32_t reclaimed = 0;

    std::lock_guard<SpinLock> guard(sb->allocator_lock);
    for (uint32_t i = 0; i < sb->max_files && reclaimed < target_reclaim_pages; ++i) {
        FileMeta* meta = &metas[i];
        if (!meta->is_valid || meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
            continue;
        }

        const uint32_t meta_offset = static_cast<uint32_t>(shm.get_offset(meta));
        if ((flush_pool && flush_pool->has_pending_or_inflight(meta_offset)) ||
            (prefetch_pool && prefetch_pool->has_pending_or_inflight(meta_offset))) {
            continue;
        }

        uint32_t prev = TachyonConfig::NULL_OFFSET;
        uint32_t current = meta->first_page_offset;
        size_t hop_count = 0;
        while (current != TachyonConfig::NULL_OFFSET && reclaimed < target_reclaim_pages) {
            if (++hop_count > sb->total_pages + 1) {
                std::cerr << "[Worker] CRITICAL: Page chain loop detected during adaptive eviction." << std::endl;
#ifndef NDEBUG
                std::abort();
#endif
                break;
            }
            if (!is_valid_page_offset(sb, current)) {
                std::cerr << "[Worker] CRITICAL: Invalid page offset during adaptive eviction: " << current << std::endl;
#ifndef NDEBUG
                std::abort();
#endif
                break;
            }

            Page* page = reinterpret_cast<Page*>(shm.get_ptr(current));
            const uint32_t next = page->next_offset;

            const PageState state = page->state.load(std::memory_order_acquire);
            const uint32_t pin_count = page->pin_count.load(std::memory_order_acquire);
            const uint32_t page_idx = static_cast<uint32_t>(page->file_offset / page_size);

            const bool can_evict = (state == PageState::READY) &&
                                   !page->is_dirty &&
                                   (pin_count == 0) &&
                                   is_low_value_page_for_eviction(meta, page_idx);

            if (can_evict) {
                if (prev == TachyonConfig::NULL_OFFSET) {
                    meta->first_page_offset = next;
                } else {
                    Page* prev_page = reinterpret_cast<Page*>(shm.get_ptr(prev));
                    prev_page->next_offset = next;
                }
                if (meta->last_page_offset == current) {
                    meta->last_page_offset = prev;
                }
                allocator.deallocate_under_lock(current);
                reclaimed++;
                current = next;
                continue;
            }

            prev = current;
            current = next;
        }

        if (meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
            meta->last_page_offset = TachyonConfig::NULL_OFFSET;
        }
    }

    return reclaimed;
}

std::vector<uint32_t> clear_dirty_bits_for_emergency_flush(SharedMemoryManager& shm,
                                                           const SuperBlock* sb,
                                                           FileMeta* meta) {
    std::vector<uint32_t> dirty_pages;
    if (!meta || meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
        return dirty_pages;
    }

    SuperBlock* sb_mut = static_cast<SuperBlock*>(shm.get_base());
    std::lock_guard<SpinLock> guard(sb_mut->allocator_lock);

    uint32_t current = meta->first_page_offset;
    size_t hop_count = 0;
    while (current != TachyonConfig::NULL_OFFSET) {
        if (++hop_count > sb->total_pages + 1) {
            std::cerr << "[Worker] CRITICAL: Page chain loop detected while preparing emergency flush." << std::endl;
#ifndef NDEBUG
            std::abort();
#endif
            dirty_pages.clear();
            return dirty_pages;
        }
        if (!is_valid_page_offset(sb, current)) {
            std::cerr << "[Worker] CRITICAL: Invalid page offset while preparing emergency flush: "
                      << current << std::endl;
#ifndef NDEBUG
            std::abort();
#endif
            dirty_pages.clear();
            return dirty_pages;
        }

        Page* page = reinterpret_cast<Page*>(shm.get_ptr(current));
        if (page->is_dirty) {
            page->is_dirty = false;
            dirty_pages.push_back(current);
        }
        current = page->next_offset;
    }

    return dirty_pages;
}

void restore_dirty_bits_after_failed_flush(SharedMemoryManager& shm,
                                           const SuperBlock* sb,
                                           FileMeta* meta,
                                           const std::vector<uint32_t>& dirty_pages) {
    if (dirty_pages.empty()) {
        return;
    }
    SuperBlock* sb_mut = static_cast<SuperBlock*>(shm.get_base());
    std::lock_guard<SpinLock> guard(sb_mut->allocator_lock);
    for (const uint32_t page_offset : dirty_pages) {
        Page* page = reinterpret_cast<Page*>(shm.get_ptr(page_offset));
        if (!page || !file_contains_page(shm, sb, meta, page_offset)) {
            continue;
        }
        page->is_dirty = true;
    }
}

uint32_t emergency_flush_dirty_files(Aws::S3::S3Client& s3_client,
                                     SharedMemoryManager& shm,
                                     const SuperBlock* sb,
                                     const std::string& bucket_name,
                                     BackgroundFlushPool* flush_pool,
                                     BackgroundFlushPool* prefetch_pool) {
    auto* metas = reinterpret_cast<FileMeta*>(static_cast<char*>(shm.get_base()) + sb->meta_area_offset);
    uint32_t flushed_files = 0;

    for (uint32_t i = 0; i < sb->max_files && flushed_files < kEmergencyFlushMaxFilesPerPass; ++i) {
        FileMeta* meta = &metas[i];
        if (!meta->is_valid || meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
            continue;
        }

        if (!file_has_dirty_pages(shm, sb, meta)) {
            continue;
        }

        const uint32_t meta_offset = static_cast<uint32_t>(shm.get_offset(meta));
        if (flush_pool) {
            flush_pool->wait_for_file(meta_offset);
        }
        if (prefetch_pool) {
            prefetch_pool->wait_for_file(meta_offset);
        }

        std::vector<uint32_t> flushed_dirty_pages =
            clear_dirty_bits_for_emergency_flush(shm, sb, meta);
        if (flushed_dirty_pages.empty()) {
            continue;
        }

        std::cout << "[SPEAR][Evict] Emergency flush for dirty file: "
                  << meta->filename << std::endl;

        const bool success = upload_file_to_s3(
            s3_client,
            shm,
            bucket_name,
            meta,
            "EMERGENCY_FLUSH"
        );
        if (!success) {
            std::cerr << "[SPEAR][Evict] Emergency flush failed for " << meta->filename << std::endl;
            restore_dirty_bits_after_failed_flush(shm, sb, meta, flushed_dirty_pages);
            continue;
        }

        flushed_files++;
    }

    return flushed_files;
}

void maybe_run_adaptive_eviction(Aws::S3::S3Client& s3_client,
                                 SharedMemoryManager& shm,
                                 SuperBlock* sb,
                                 PageAllocator& allocator,
                                 const std::string& bucket_name,
                                 BackgroundFlushPool* flush_pool,
                                 BackgroundFlushPool* prefetch_pool) {
    const uint32_t total_pages = allocator.get_total_count();
    if (total_pages == 0) {
        return;
    }

    const uint32_t free_pages = allocator.get_free_count();
    const double free_ratio = static_cast<double>(free_pages) / static_cast<double>(total_pages);
    if (free_ratio > kEvictionTriggerFreeRatio) {
        return;
    }

    const uint32_t target_free_pages = std::max<uint32_t>(
        1,
        static_cast<uint32_t>(static_cast<double>(total_pages) * kEvictionTargetFreeRatio)
    );
    uint32_t need_reclaim = (free_pages < target_free_pages) ? (target_free_pages - free_pages) : 0;
    if (need_reclaim == 0) {
        return;
    }
    need_reclaim = std::min<uint32_t>(need_reclaim, kEvictionBatchPages);

    const uint32_t reclaimed_clean = evict_low_value_clean_pages(
        shm,
        sb,
        allocator,
        flush_pool,
        prefetch_pool,
        need_reclaim,
        TachyonConfig::Get().page_size
    );

    if (reclaimed_clean > 0) {
        std::cout << "[SPEAR][Evict] Reclaimed " << reclaimed_clean
                  << " clean pages. Free pool: " << allocator.get_free_count()
                  << "/" << total_pages << std::endl;
    }

    if (allocator.get_free_count() >= target_free_pages) {
        return;
    }

    const uint32_t flushed_files = emergency_flush_dirty_files(
        s3_client,
        shm,
        sb,
        bucket_name,
        flush_pool,
        prefetch_pool
    );
    if (flushed_files == 0) {
        std::cout << "[SPEAR][Evict] Low-memory pressure persists; no dirty file could be flushed now." << std::endl;
        return;
    }

    const uint32_t free_after_flush = allocator.get_free_count();
    uint32_t reclaim_after_flush =
        (free_after_flush < target_free_pages) ? (target_free_pages - free_after_flush) : 0;
    if (reclaim_after_flush == 0) {
        return;
    }
    reclaim_after_flush = std::min<uint32_t>(reclaim_after_flush, kEvictionBatchPages);

    const uint32_t reclaimed_after_flush = evict_low_value_clean_pages(
        shm,
        sb,
        allocator,
        flush_pool,
        prefetch_pool,
        reclaim_after_flush,
        TachyonConfig::Get().page_size
    );

    if (reclaimed_after_flush > 0) {
        std::cout << "[SPEAR][Evict] Reclaimed " << reclaimed_after_flush
                  << " pages after emergency flush. Free pool: " << allocator.get_free_count()
                  << "/" << total_pages << std::endl;
    }
}

}  // namespace

// =========================================================
// S3 辅助函数
// =========================================================

// 检查并确保 Bucket 存在
bool ensure_bucket_exists(Aws::S3::S3Client& client, const std::string& bucket) {
    Aws::S3::Model::HeadBucketRequest head_req;
    head_req.SetBucket(bucket.c_str());

    auto head_outcome = client.HeadBucket(head_req);
    
    if (head_outcome.IsSuccess()) {
        std::cout << "[Worker] Bucket '" << bucket << "' exists." << std::endl;
        return true;
    }

    // 如果不存在 (404 Not Found)，尝试创建
    std::cout << "[Worker] Bucket '" << bucket << "' not found. Attempting to create..." << std::endl;
    
    Aws::S3::Model::CreateBucketRequest create_req;
    create_req.SetBucket(bucket.c_str());
    
    auto create_outcome = client.CreateBucket(create_req);
    if (create_outcome.IsSuccess()) {
        std::cout << "[Worker] Successfully created bucket '" << bucket << "'." << std::endl;
        return true;
    } else {
        std::cerr << "[Worker] FATAL: Failed to create bucket: " 
                  << create_outcome.GetError().GetMessage() << std::endl;
        return false;
    }
}

// 同步 S3 元数据到共享内存
void sync_s3_to_registry(Aws::S3::S3Client& client, const std::string& bucket, FileRegistry& registry) {
    std::cout << "[Worker] Syncing metadata from S3 bucket: " << bucket << "..." << std::endl;
    
    Aws::S3::Model::ListObjectsV2Request request;
    request.WithBucket(bucket.c_str());

    bool is_truncated = true;
    size_t count = 0;

    while (is_truncated) {
        auto outcome = client.ListObjectsV2(request);
        if (!outcome.IsSuccess()) {
            std::cerr << "[Worker] Failed to list objects: " 
                      << outcome.GetError().GetMessage() << std::endl;
            return;
        }

        const auto& result = outcome.GetResult();
        const auto& objects = result.GetContents();

        for (const auto& obj : objects) {
            // S3 Key 通常包含路径，我们这里直接作为文件名
            // 注意：如果 Key 很长超过 FileMeta::filename 限制，会被截断 (strncp)

            // const char* filename = obj.GetKey().c_str();
            // 路径归一化：确保以 / 开头
            std::string key = obj.GetKey();
            std::string filename;
            
            // 如果 S3 Key 不以 / 开头（S3 标准行为），我们需要补上
            // 这样才能匹配 Shim 中的绝对路径 /tachyon/...
            if (!key.empty() && key[0] != '/') {
                filename = "/" + key;
            } else {
                filename = key;
            }

            int64_t size = obj.GetSize();

            // 在注册表中创建或获取该文件
            // 注意：create_or_get 内部有锁，是线程安全的
            FileMeta* meta = registry.create_or_get(filename.c_str());
            
            if (meta) {
                // 【核心】只同步元数据，不分配数据页
                // 只有当 meta 是新创建的（valid 但 size=0 且无 page）才更新
                // 防止覆盖正在写入的文件（虽然 worker 启动时通常没有 active writer）
                if (meta->file_size == 0 && meta->first_page_offset == TachyonConfig::NULL_OFFSET) {
                    meta->file_size = static_cast<uint64_t>(size);
                    // 显式确保 offset 为空，表示"数据在云端"
                    meta->first_page_offset = TachyonConfig::NULL_OFFSET; 
                    meta->last_page_offset = TachyonConfig::NULL_OFFSET;
                    count++;
                }
            } else {
                std::cerr << "[Worker] Warning: FileRegistry full, skipping " << filename << std::endl;
            }
        }

        is_truncated = result.GetIsTruncated();
        if (is_truncated) {
            request.SetContinuationToken(result.GetNextContinuationToken());
        }
    }
    
    std::cout << "[Worker] Synced " << count << " files from S3." << std::endl;
}

// =========================================================
// S3 下载处理逻辑 (Read Miss Handler)
// =========================================================
void handle_read_miss(Aws::S3::S3Client& s3_client, 
                      SharedMemoryManager& shm, 
                      const std::string& bucket_name, 
                      uint32_t page_offset, 
                      uint32_t meta_offset,
                      PageAllocator& allocator,
                      BackgroundFlushPool* prefetch_pool,
                      bool enable_spear_prefetch) {
    
    auto& config = TachyonConfig::Get();
    Page* page = reinterpret_cast<Page*>(shm.get_ptr(page_offset));
    FileMeta* meta = reinterpret_cast<FileMeta*>(shm.get_ptr(meta_offset));
    if (!page || !meta) {
        return;
    }

    // SPEAR: 线性步长预测 + 投机预取
    if (enable_spear_prefetch) {
        const uint32_t current_page_idx = static_cast<uint32_t>(page->file_offset / config.page_size);
        maybe_issue_spear_prefetch(
            shm,
            allocator,
            prefetch_pool,
            meta,
            meta_offset,
            current_page_idx,
            config.page_size
        );
    }
    
    // 1. 计算 S3 Range
    uint64_t start_byte = page->file_offset;
    uint64_t end_byte = start_byte + config.page_size - 1;
    if (end_byte >= meta->file_size) end_byte = meta->file_size - 1;
    
    // 2. 构造 S3 请求
    Aws::S3::Model::GetObjectRequest request;
    request.SetBucket(bucket_name.c_str());
    const char* key_name = (meta->filename[0] == '/') ? meta->filename + 1 : meta->filename;
    request.SetKey(key_name);
    
    std::stringstream range_ss;
    range_ss << "bytes=" << start_byte << "-" << end_byte;
    request.SetRange(range_ss.str().c_str());

    // 3. 执行下载
    auto outcome = s3_client.GetObject(request);
    
    if (outcome.IsSuccess()) {
        auto& stream = outcome.GetResult().GetBody();
        char* data_ptr = static_cast<char*>(shm.get_ptr(page->data_offset));
        
        stream.read(data_ptr, config.page_size);
        size_t bytes_read = stream.gcount();
        page->data_len = bytes_read;

        // 标记为 Clean (因为是从 S3 拉取的最原始数据)
        page->is_dirty = false;
        
        // 标记为 READY，唤醒 Shim
        page->state.store(PageState::READY, std::memory_order_release);
        // std::cout << "[Worker] Read miss resolved for " << key_name << " (" << bytes_read << " bytes)." << std::endl;
    } else {
        std::cerr << "[Worker] S3 GetObject Failed: " << outcome.GetError().GetMessage() << std::endl;
        // 失败回滚
        page->state.store(PageState::FREE, std::memory_order_release);
    }
}

// ---------------------------------------------------------
// Main Worker Loop
// ---------------------------------------------------------
int main() {
    Aws::SDKOptions options;
    Aws::InitAPI(options);
    std::signal(SIGINT, signal_handler);

    try {
        auto& config = TachyonConfig::Get(); 
        
        std::cout << "[Worker] Connecting to Shared Memory..." << std::endl;
        SharedMemoryManager shm("tachyon_shm_pool", TachyonConfig::Get().pool_size);

        auto* sb = static_cast<SuperBlock*>(shm.get_base());

        // =========================================================
        // 1. 生成新的 Session ID (Epoch)
        // =========================================================
        std::random_device rd;
        std::mt19937_64 gen(rd());
        std::uniform_int_distribution<uint64_t> dis;
        uint64_t new_session_id = dis(gen);

        // =========================================================
        // 2. 状态与锁的强制重置 (Crash Recovery Logic)
        // =========================================================
        if (shm.is_creator()) {
            std::cout << "[Worker] Initializing Shared Memory Layout..." << std::endl;
            format_shared_memory(shm.get_base());

            // // 格式化完成，进入同步阶段
            // sb->state.store(SharedMemoryState::SYNCING, std::memory_order_release);
        } 
        else {
            // 重启恢复逻辑
            std::cout << "[Worker] Restart detected. Performing Crash Recovery..." << std::endl;

            // 强制解锁 allocator_lock
            // 防止上一个 Worker 崩溃时死锁
            sb->allocator_lock.force_unlock();
            std::cout << "[Worker] Allocator lock forced reset." << std::endl;

            // 重置 RingBuffer
            // 丢弃旧时代的未处理事件，避免数据污染
            sb->ring_buffer.init();
            std::cout << "[Worker] RingBuffer reset." << std::endl;

            // // 检查当前状态
            // auto current_state = sb->state.load(std::memory_order_acquire);

            // // 如果之前是 READY，说明我们要重新 Sync S3，必须把状态拉回 SYNCING
            // // 这是一个 "Stop-the-World" 操作，会暂时阻塞 Shim
            // if (current_state == SharedMemoryState::READY) {
            //     std::cout << "[Worker] Restart detected. Resetting state to SYNCING..." << std::endl;
            //     sb->state.store(SharedMemoryState::SYNCING, std::memory_order_release);
            // }
            // // 如果之前是 FORMATTING 或 SYNCING，说明之前的 Worker 挂在了半路，我们接着干
            // else if (current_state != SharedMemoryState::SYNCING) {
            //     // 防御性编程：强制设为 SYNCING
            //     sb->state.store(SharedMemoryState::SYNCING, std::memory_order_release);
            // }
        }

        // 更新 Epoch (使所有旧 Shim Handle 失效)
        sb->session_id.store(new_session_id, std::memory_order_release);
        std::cout << "[Worker] New Session ID: " << new_session_id << std::endl;

        // 重置状态机
        sb->last_error.store(static_cast<uint32_t>(TachyonError::NONE), std::memory_order_release);
        sb->state.store(SharedMemoryState::SYNCING, std::memory_order_release);

        if (sb->magic != TACHYON_MAGIC) {
            std::cerr << "[Worker] Error: Invalid Magic Number!" << std::endl;
            Aws::ShutdownAPI(options);
            return 1;
        }

        // 实例化 Allocator 用于回收内存
        PageAllocator allocator(shm.get_base());
        FileRegistry registry(shm.get_base());

        Aws::S3::S3ClientConfiguration clientConfig;
        clientConfig.endpointOverride = config.s3_endpoint.c_str(); 
        clientConfig.scheme = Aws::Http::Scheme::HTTP; 
        clientConfig.useVirtualAddressing = config.s3_use_virtual_addressing;

        std::cout << "[Worker] Configuring S3 Client..." << std::endl;

        Aws::S3::S3Client s3_client(
            Aws::Auth::AWSCredentials("minioadmin", "minioadmin"), 
            nullptr, 
            clientConfig
        );

        // 1. 启动前检查 Bucket, 在检查 Bucket 失败时，写入错误码
        if (!ensure_bucket_exists(s3_client, config.s3_bucket)) {
             sb->last_error.store(static_cast<uint32_t>(TachyonError::S3_BUCKET_NOT_FOUND), std::memory_order_release);
             sb->state.store(SharedMemoryState::CORRUPTED, std::memory_order_release);
             std::cerr << "[Worker] FATAL: S3 Error. State set to CORRUPTED." << std::endl;
             Aws::ShutdownAPI(options);
             return 1;
        }

        // 2. 同步元数据
        sync_s3_to_registry(s3_client, config.s3_bucket, registry);

        // 3. 发布同步屏障
        sb->state.store(SharedMemoryState::READY, std::memory_order_release);
        std::cout << "[Worker] State transitioned to READY. System fully operational." << std::endl;
        std::cout << "[Worker] S3 Client Ready. Watching RingBuffer..." << std::endl;

        const size_t hw_threads = std::thread::hardware_concurrency();
        const size_t background_threads = std::clamp<size_t>(
            (hw_threads == 0 ? kBackgroundFlushMinThreads : hw_threads / 2),
            kBackgroundFlushMinThreads,
            kBackgroundFlushMaxThreads
        );

        std::mutex flush_debounce_mutex;
        std::unordered_map<uint32_t, std::chrono::steady_clock::time_point> last_flush_time_by_meta;

        BackgroundFlushPool flush_pool(
            background_threads,
            [&](const PageFlushTask& task) {
                if (!is_valid_page_offset(sb, task.page_offset)) {
                    return;
                }

                FileMeta* meta = meta_from_offset(shm, sb, task.meta_offset);
                if (!meta || !meta->is_valid) {
                    return;
                }

                if (!file_contains_page(shm, sb, meta, task.page_offset)) {
                    return;
                }

                Page* page = reinterpret_cast<Page*>(shm.get_ptr(task.page_offset));
                const PageState page_state = page->state.load(std::memory_order_acquire);
                if (page_state != PageState::READY || !page->is_dirty) {
                    return;
                }

                const auto now = std::chrono::steady_clock::now();
                {
                    std::lock_guard<std::mutex> guard(flush_debounce_mutex);
                    auto it = last_flush_time_by_meta.find(task.meta_offset);
                    if (it != last_flush_time_by_meta.end() &&
                        (now - it->second) < std::chrono::milliseconds(kBackgroundFlushDebounceMs)) {
                        return;
                    }
                    last_flush_time_by_meta[task.meta_offset] = now;
                }

                const bool success = upload_file_to_s3(
                    s3_client,
                    shm,
                    config.s3_bucket,
                    meta,
                    "BACKGROUND"
                );
                if (!success) {
                    std::cerr << "[Upload][BACKGROUND] Deferred flush failed for " << meta->filename
                              << ". Dirty data remains in memory." << std::endl;
                }
            }
        );

        BackgroundFlushPool* prefetch_pool_ptr = nullptr;
        BackgroundFlushPool prefetch_pool(
            background_threads,
            [&](const PageFlushTask& task) {
                handle_read_miss(
                    s3_client,
                    shm,
                    config.s3_bucket,
                    task.page_offset,
                    task.meta_offset,
                    allocator,
                    prefetch_pool_ptr,
                    !task.is_speculative
                );
            }
        );
        prefetch_pool_ptr = &prefetch_pool;
        auto last_eviction_tick = std::chrono::steady_clock::now();
        
        while (g_running.load(std::memory_order_relaxed)) {
            BufferEvent evt;
            if (sb->ring_buffer.pop(evt)) {
                const EventType type = evt.type.load(std::memory_order_relaxed);

                if (type == EventType::FILE_CLOSE) {
                    const uint32_t meta_offset = evt.arg1;
                    FileMeta* meta = meta_from_offset(shm, sb, meta_offset);
                    if (!meta) {
                        std::cerr << "[Worker] Warning: FILE_CLOSE received invalid meta offset: "
                                  << meta_offset << std::endl;
                        continue;
                    }

                    // 确保不会在后台线程仍在读取页面时回收链表，避免 UAF。
                    flush_pool.wait_for_file(meta_offset);
                    prefetch_pool.wait_for_file(meta_offset);

                    if (meta->file_size > 0 && meta->first_page_offset != TachyonConfig::NULL_OFFSET) {
                        const bool is_file_dirty = file_has_dirty_pages(shm, sb, meta);

                        if (is_file_dirty) {
                            std::cout << "[Upload][FILE_CLOSE] Syncing " << meta->filename
                                      << " (" << meta->file_size << " bytes)..." << std::endl;

                            const bool success = upload_file_to_s3(
                                s3_client,
                                shm,
                                config.s3_bucket,
                                meta,
                                "FILE_CLOSE"
                            );
                            if (!success) {
                                std::cerr << "[Upload][FILE_CLOSE] CRITICAL FAILED: data remains in RAM (dirty)."
                                          << std::endl;
                                // 上传失败时保持链表不回收，防止数据丢失。
                                continue;
                            }
                        } else {
                            std::cout << "[Evict] Cache evicted for clean file: " << meta->filename << std::endl;
                        }

                        allocator.deallocate_chain(meta->first_page_offset);
                        meta->first_page_offset = TachyonConfig::NULL_OFFSET;
                        meta->last_page_offset = TachyonConfig::NULL_OFFSET;

                        std::cout << "[Resource] Memory Pool: " << allocator.get_free_count()
                                  << "/" << allocator.get_total_count()
                                  << " pages free." << std::endl;
                    }
                }
                else if (type == EventType::READ_MISS) {
                    prefetch_pool.submit(PageFlushTask{
                        .page_offset = evt.arg1,
                        .meta_offset = evt.arg2,
                        .is_speculative = false
                    });
                }
                else if (type == EventType::WRITE_PAGE) {
                    uint32_t resolved_meta_offset = evt.arg2;
                    if (!is_valid_meta_offset(sb, resolved_meta_offset)) {
                        resolved_meta_offset = find_meta_offset_for_page(shm, sb, evt.arg1);
                    }

                    if (resolved_meta_offset == TachyonConfig::NULL_OFFSET) {
                        continue;
                    }

                    flush_pool.submit(PageFlushTask{
                        .page_offset = evt.arg1,
                        .meta_offset = resolved_meta_offset
                    });
                }
            } else {
                std::this_thread::sleep_for(std::chrono::milliseconds(1));
            }

            const auto now = std::chrono::steady_clock::now();
            if ((now - last_eviction_tick) >= std::chrono::milliseconds(kEvictionTickMs)) {
                maybe_run_adaptive_eviction(
                    s3_client,
                    shm,
                    sb,
                    allocator,
                    config.s3_bucket,
                    &flush_pool,
                    &prefetch_pool
                );
                last_eviction_tick = now;
            }
        }

        prefetch_pool.stop();
        flush_pool.stop();

    } catch (const std::exception& e) {
        std::cerr << "[Worker] Exception: " << e.what() << std::endl;
        Aws::ShutdownAPI(options);
        return 1;
    }

    Aws::ShutdownAPI(options);
    return 0;
}
