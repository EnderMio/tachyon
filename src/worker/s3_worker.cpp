#include <iostream>
#include <thread>
#include <chrono>
#include <atomic>
#include <csignal>
#include <sstream>
#include <streambuf> // 必须包含

// AWS SDK Headers
#include <aws/core/Aws.h>
#include <aws/s3/S3Client.h>
#include <aws/s3/model/PutObjectRequest.h>
#include <aws/core/auth/AWSCredentialsProvider.h>

// Core Headers
#include "core/shm_manager.hpp"
#include "core/layout.hpp"
#include "core/ring_buffer.hpp"
#include "core/config.hpp"
#include "core/allocator.hpp" 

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

// ---------------------------------------------------------
// Main Worker Loop
// ---------------------------------------------------------
int main() {
    Aws::SDKOptions options;
    Aws::InitAPI(options);
    std::signal(SIGINT, signal_handler);

    try {
        TachyonConfig::Get(); 
        
        std::cout << "[Worker] Connecting to Shared Memory..." << std::endl;
        SharedMemoryManager shm("tachyon_shm_pool", TachyonConfig::Get().pool_size);

        if (shm.is_creator()) {
            std::cout << "[Worker] Initializing Shared Memory Layout..." << std::endl;
            format_shared_memory(shm.get_base());
        }
        
        auto* sb = static_cast<SuperBlock*>(shm.get_base());
        if (sb->magic != TACHYON_MAGIC) {
            std::cerr << "[Worker] Error: Invalid Magic Number!" << std::endl;
            Aws::ShutdownAPI(options);
            return 1;
        }

        // 实例化 Allocator 用于回收内存
        PageAllocator allocator(shm.get_base());

        Aws::S3::S3ClientConfiguration clientConfig;
        clientConfig.endpointOverride = "http://host.orb.internal:9000"; 
        clientConfig.scheme = Aws::Http::Scheme::HTTP; 
        clientConfig.useVirtualAddressing = false;

        std::cout << "[Worker] Configuring S3 Client..." << std::endl;

        Aws::S3::S3Client s3_client(
            Aws::Auth::AWSCredentials("minioadmin", "minioadmin"), 
            nullptr, 
            clientConfig
        );

        const std::string bucket_name = "tachyon-data";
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
                        request.SetBucket(bucket_name.c_str());
                        const char* key_name = (meta->filename[0] == '/') ? meta->filename + 1 : meta->filename;
                        request.SetKey(key_name);

                        // 【关键修改】使用 TachyonStream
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
                            std::cout << "[Upload] Success: " << key_name << std::endl;

                            // [核心修改] 触发内存回收
                            // S3 已经存好了，内存里的这一串 Page 可以归还给系统了
                            allocator.deallocate_chain(meta->first_page_offset);
                            
                            // [清理元数据] 
                            meta->first_page_offset = TachyonConfig::NULL_OFFSET;
                            meta->last_page_offset = TachyonConfig::NULL_OFFSET;
                            meta->file_size = 0;

                            // [监控] 打印资源水位
                            std::cout << "[Resource] Memory Pool: " << allocator.get_free_count() 
                                      << "/" << allocator.get_total_count() 
                                      << " pages free." << std::endl;

                        } else {
                            std::cerr << "[Upload] Failed: " << outcome.GetError().GetMessage() << std::endl;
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