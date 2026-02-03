#include <iostream>
#include <thread>
#include <chrono>
#include <atomic>
#include <csignal>
#include <sstream>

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
#include "core/allocator.hpp" // 如果需要 Page 定义

// 全局运行标记
std::atomic<bool> g_running{true};

void signal_handler(int) {
    g_running = false;
}

// 简单的 S3 上传封装
bool upload_to_s3(const Aws::S3::S3Client& s3_client, 
                  const std::string& bucket, 
                  const std::string& key, 
                  const char* data, 
                  size_t size) {
    Aws::S3::Model::PutObjectRequest request;
    request.SetBucket(bucket.c_str());
    request.SetKey(key.c_str());

    // 零拷贝流封装 (使用 AWS StringStream)
    auto input_data = Aws::MakeShared<Aws::StringStream>("PutObjectInputStream");
    input_data->write(data, size);
    request.SetBody(input_data);

    auto outcome = s3_client.PutObject(request);
    if (!outcome.IsSuccess()) {
        std::cerr << "[S3] Error: " << outcome.GetError().GetMessage() << std::endl;
        return false;
    }
    return true;
}

int main() {
    // 1. 初始化 AWS SDK
    Aws::SDKOptions options;
    Aws::InitAPI(options);

    // 捕获 Ctrl+C
    std::signal(SIGINT, signal_handler);

    try {
        // 2. 加载配置并连接共享内存
        TachyonConfig::Get(); // Load env
        
        std::cout << "[Worker] Connecting to Shared Memory..." << std::endl;
        SharedMemoryManager shm("tachyon_shm_pool", TachyonConfig::Get().pool_size);

        // 如果是 Worker 意外创建了共享内存（通常应由 Shim 创建），则格式化它
        if (shm.is_creator()) {
            std::cout << "[Worker] Initializing Shared Memory Layout..." << std::endl;
            format_shared_memory(shm.get_base());
        }
        
        auto* sb = static_cast<SuperBlock*>(shm.get_base());
        
        // 校验 Magic Number
        if (sb->magic != TACHYON_MAGIC) {
            std::cerr << "[Worker] Error: Invalid Magic Number! Is Shim running?" << std::endl;
            Aws::ShutdownAPI(options);
            return 1;
        }

        // 2. 配置 S3 Client
        // [修正 1] 使用 S3 专用配置类 (S3ClientConfiguration)
        Aws::S3::S3ClientConfiguration clientConfig;
        clientConfig.endpointOverride = "http://host.orb.internal:9000"; 
        clientConfig.scheme = Aws::Http::Scheme::HTTP; 
        
        // [修正 2] 关键：MinIO 本地调试必须关闭虚拟主机寻址 (Virtual Addressing)
        // 开启 (True): http://bucket-name.127.0.0.1:9000/key (本地无法解析子域名)
        // 关闭 (False): http://127.0.0.1:9000/bucket-name/key (Path Style)
        clientConfig.useVirtualAddressing = false;

        std::cout << "[Worker] Configuring S3 Client..." << std::endl;

        // [修正 3] 适配 SDK 1.11+ 构造函数签名
        // 签名: S3Client(Credentials, EndpointProvider, S3ClientConfiguration)
        Aws::S3::S3Client s3_client(
            Aws::Auth::AWSCredentials("minioadmin", "minioadmin"), 
            nullptr, // 传入 nullptr 以使用默认 Endpoint Provider
            clientConfig
        );

        const std::string bucket_name = "tachyon-data";

        std::cout << "[Worker] S3 Client Ready. Endpoint: " << clientConfig.endpointOverride << std::endl;
        std::cout << "[Worker] Watching RingBuffer..." << std::endl;

        // 4. 消费循环
        while (g_running) {
            BufferEvent evt;
            
            if (sb->ring_buffer.pop(evt)) {
                if (evt.type == EventType::FILE_CLOSE) {
                    // 计算 FileMeta 的地址
                    FileMeta* meta = reinterpret_cast<FileMeta*>(
                        static_cast<char*>(shm.get_base()) + evt.page_offset
                    );
                    
                    if (meta->file_size > 0) {
                        std::cout << "[Upload] Syncing " << meta->filename << " (" << meta->file_size << " bytes)..." << std::endl;
                        
                        // TODO: 完整实现需要遍历 meta->first_page_offset 的链表并拼接数据
                        // 当前原型仅处理单个 Page 的情况 (小文件)
                        
                        if (meta->first_page_offset != TachyonConfig::NULL_OFFSET) {
                            // 计算 Page 结构体的地址
                            // 注意：这里假设 shm.get_base() + offset 是准确的
                            // 如果 SharedMemoryManager 提供了 get_ptr(offset) 方法更好，这里使用基础指针运算以确保兼容性
                            Page* page = reinterpret_cast<Page*>(
                                static_cast<char*>(shm.get_base()) + meta->first_page_offset
                            );

                            // 计算实际数据区的地址
                            char* data_ptr = static_cast<char*>(shm.get_base()) + page->data_offset;
                            
                            // 上传
                            // filename + 1 是为了去掉路径开头的 '/' (例如 /abc.txt -> abc.txt)
                            // 否则 S3 可能会创建一个空的根目录文件夹
                            const char* s3_key = (meta->filename[0] == '/') ? meta->filename + 1 : meta->filename;

                            if (upload_to_s3(s3_client, bucket_name, s3_key, data_ptr, meta->file_size)) { 
                                std::cout << "[Upload] Success: " << s3_key << std::endl;
                            }
                        }
                    } else {
                        std::cout << "[Upload] Skipped empty file: " << meta->filename << std::endl;
                    }
                }
                // 这里可以扩展处理其他事件，如 WRITE_PAGE
            } else {
                // 队列为空，自适应休眠
                std::this_thread::sleep_for(std::chrono::milliseconds(1));
            }
        }

    } catch (const std::exception& e) {
        std::cerr << "[Worker] Exception: " << e.what() << std::endl;
        Aws::ShutdownAPI(options);
        return 1;
    }

    std::cout << "[Worker] Exiting." << std::endl;
    // 5. 清理 AWS SDK
    Aws::ShutdownAPI(options);
    return 0;
}