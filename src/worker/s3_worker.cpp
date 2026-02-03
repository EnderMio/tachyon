// 建议新建文件: src/worker/mock_worker.cpp
#include <iostream>
#include <thread>
#include <chrono>
#include <atomic>
#include <csignal>

#include "core/shm_manager.hpp"
#include "core/layout.hpp"
#include "core/ring_buffer.hpp"
#include "core/config.hpp"
#include "core/allocator.hpp"

// 全局运行标记，用于优雅退出
std::atomic<bool> g_running{true};

void signal_handler(int) {
    g_running = false;
}

int main() {
    // 捕获 Ctrl+C
    std::signal(SIGINT, signal_handler);

    try {
        // 1. 加载配置并连接共享内存
        // 注意：Worker 通常不负责创建 SHM，它等待 Shim 创建
        // 但为了测试方便，如果不存在我们可以报错或等待
        TachyonConfig::Get(); // Load env
        
        std::cout << "[Worker] Connecting to Shared Memory..." << std::endl;
        SharedMemoryManager shm("tachyon_shm_pool", TachyonConfig::Get().pool_size);

        // 如果是 Worker 创建了共享内存，必须先格式化
        if (shm.is_creator()) {
            std::cout << "[Worker] Initializing Shared Memory Layout..." << std::endl;
            format_shared_memory(shm.get_base());
        }
        
        auto* sb = static_cast<SuperBlock*>(shm.get_base());
        
        // 简单校验
        if (sb->magic != TACHYON_MAGIC) {
            std::cerr << "[Worker] Error: Invalid Magic Number!" << std::endl;
            return 1;
        }

        std::cout << "[Worker] Connected! Watching RingBuffer..." << std::endl;

        // 2. 消费循环
        while (g_running) {
            BufferEvent evt;
            
            // 尝试弹出事件
            if (sb->ring_buffer.pop(evt)) {
                switch (evt.type) {
                    case EventType::WRITE_PAGE:
                        // 在真实场景中，这里会将脏页加入 "待上传列表"
                        // std::cout << "[Event] Dirty Page: " << evt.page_offset << std::endl;
                        break;
                        
                    case EventType::FILE_CLOSE: {
                        // 解析文件元数据
                        FileMeta* meta = reinterpret_cast<FileMeta*>(
                            static_cast<char*>(shm.get_base()) + evt.page_offset
                        );
                        std::cout << "[Event] FILE_CLOSE barrier received!" << std::endl;
                        std::cout << "        Target File: " << meta->filename << std::endl;
                        std::cout << "        Final Size : " << meta->file_size << " bytes" << std::endl;
                        
                        // TODO: 触发 S3 Upload Flush
                        break;
                    }
                }
            } else {
                // 队列为空，自适应休眠避免烧 CPU
                std::this_thread::sleep_for(std::chrono::milliseconds(1));
            }
        }

    } catch (const std::exception& e) {
        std::cerr << "[Worker] Exception: " << e.what() << std::endl;
        return 1;
    }

    std::cout << "[Worker] Exiting." << std::endl;
    return 0;
}