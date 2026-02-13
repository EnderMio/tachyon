#include <iostream>
#include <thread>
#include <chrono>
#include <atomic>
#include <csignal>
#include <sstream>
#include <streambuf>
#include <random>

// AWS SDK Headers
#include <aws/core/Aws.h>
#include <aws/s3/S3Client.h>
#include <aws/s3/model/PutObjectRequest.h>
#include <aws/s3/model/ListObjectsV2Request.h>
#include <aws/s3/model/ListObjectsV2Result.h>
#include <aws/s3/model/HeadBucketRequest.h>
#include <aws/s3/model/CreateBucketRequest.h>
#include <aws/core/auth/AWSCredentialsProvider.h>

// Core Headers
#include "core/shm_manager.hpp"
#include "core/layout.hpp"
#include "core/ring_buffer.hpp"
#include "core/config.hpp"
#include "core/allocator.hpp" 
#include "core/file_registry.hpp"

std::atomic<bool> g_running{true};

void signal_handler(int) {
    g_running = false;
}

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
            const char* filename = obj.GetKey().c_str();
            int64_t size = obj.GetSize();

            // 在注册表中创建或获取该文件
            // 注意：create_or_get 内部有锁，是线程安全的
            FileMeta* meta = registry.create_or_get(filename);
            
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
        
        while (g_running) {
            BufferEvent evt;
            if (sb->ring_buffer.pop(evt)) {
                if (evt.type == EventType::FILE_CLOSE) {
                    FileMeta* meta = reinterpret_cast<FileMeta*>(
                        static_cast<char*>(shm.get_base()) + evt.page_offset
                    );

                    if (meta->file_size > 0 && meta->first_page_offset != TachyonConfig::NULL_OFFSET) {
                        std::cout << "[Upload] Syncing " << meta->filename << " (" << meta->file_size << " bytes)..." << std::endl;

                        Aws::S3::Model::PutObjectRequest request;
                        request.SetBucket(config.s3_bucket.c_str());
                        const char* key_name = (meta->filename[0] == '/') ? meta->filename + 1 : meta->filename;
                        request.SetKey(key_name);

                        // 使用 TachyonStream
                        auto stream_ptr = Aws::MakeShared<TachyonStream>(
                            "PutObjectInputStream", 
                            shm, 
                            meta->first_page_offset, 
                            meta->file_size
                        );

                        request.SetBody(stream_ptr);
                        request.SetContentLength(static_cast<long long>(meta->file_size));

                        // 增加重试逻辑 (Fail-Safe)
                        bool success = false;
                        for(int i=0; i<3; ++i) {
                             if (i > 0) {
                                 std::cout << "[Upload] Retry " << i << "/3..." << std::endl;
                                 std::this_thread::sleep_for(std::chrono::milliseconds(200 * (1 << i)));
                             }
                             auto outcome = s3_client.PutObject(request);
                             if(outcome.IsSuccess()) { 
                                 success = true; 
                                 break; 
                             } else {
                                 std::cerr << "[Upload] Attempt " << i+1 << " failed: " << outcome.GetError().GetMessage() << std::endl;
                             }
                        }
                        
                        if (success) {
                            std::cout << "[Upload] Success: " << key_name << std::endl;

                            // 触发内存回收
                            // S3 已经存好了，内存里的这一串 Page 可以归还给系统了
                            allocator.deallocate_chain(meta->first_page_offset);
                            // registry.release_file(meta);

                            meta->first_page_offset = TachyonConfig::NULL_OFFSET;
                            meta->last_page_offset = TachyonConfig::NULL_OFFSET;

                            // [监控] 打印资源水位
                            std::cout << "[Resource] Memory Pool: " << allocator.get_free_count() 
                                      << "/" << allocator.get_total_count() 
                                      << " pages free." << std::endl;

                        } else {
                            std::cerr << "[Upload] CRITICAL FAILED: Data remains in RAM (Dirty)." << std::endl;
                        }
                    }
                }
            } else {
                std::this_thread::sleep_for(std::chrono::milliseconds(1));
            }
        }

    } catch (const std::exception& e) {
        std::cerr << "[Worker] Exception: " << e.what() << std::endl;
        Aws::ShutdownAPI(options);
        return 1;
    }

    Aws::ShutdownAPI(options);
    return 0;
}