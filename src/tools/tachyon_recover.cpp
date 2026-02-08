#include <iostream>
#include <vector>
#include <iomanip>
#include <cstring>
#include <string>
#include <thread>
#include <chrono>

#include "core/shm_manager.hpp"
#include "core/layout.hpp"
#include "core/config.hpp"
#include "core/ring_buffer.hpp"
#include "core/allocator.hpp" // 需要引用分配器来统计信息

// 辅助函数：将状态枚举转换为字符串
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


void print_help(const char* prog) {
    std::cout << "Usage: " << prog << " [list|recover <file_id>|stats]" << std::endl;
}

// 1. 列出当前共享内存中所有“活跃”的文件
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
                status = "Synced (S3)"; // 数据在云端，本地只有元数据
            } else {
                status = "Dirty (RAM)";  // 数据在内存，尚未回收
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

// 2. 强制恢复：手动发送 FILE_CLOSE 事件
bool trigger_recovery(SuperBlock* sb, FileMeta* metas, uint32_t target_id) {
    if (target_id >= sb->max_files || !metas[target_id].is_valid) {
        std::cerr << "Error: Invalid or empty File ID " << target_id << std::endl;
        return false;
    }

    FileMeta& target = metas[target_id];

    // 检查是否值得恢复
    if (target.first_page_offset == TachyonConfig::NULL_OFFSET) {
        std::cout << "[Recover] Skip: File " << target.filename << " is already synced to S3 (No data in RAM)." << std::endl;
        return true; // 已经在 S3 上了，不需要恢复
    }

    std::cout << "[Recover] Scheduling upload for: " << target.filename << " (ID: " << target_id << ")..." << std::endl;

    // 计算 FileMeta 的偏移量
    size_t meta_offset = sb->meta_area_offset + (target_id * sizeof(FileMeta));

    // 强行推入 RingBuffer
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

// 3. 打印详细统计信息
void show_stats(SharedMemoryManager& shm) {
    PageAllocator allocator(shm.get_base());
    SuperBlock* sb = static_cast<SuperBlock*>(shm.get_base());
    
    uint32_t total = allocator.get_total_count();
    uint32_t used = allocator.get_used_count();
    uint32_t free = total - used;

    // 获取当前状态机状态
    auto current_state = sb->state.load(std::memory_order_acquire);
    std::string state_str = get_state_string(current_state);

    // 根据状态设置颜色 (简单的 ANSI Color)
    std::string color_code = "\033[0m"; // Reset
    if (current_state == SharedMemoryState::READY) color_code = "\033[1;32m"; // Green
    else if (current_state == SharedMemoryState::SYNCING) color_code = "\033[1;33m"; // Yellow
    else if (current_state == SharedMemoryState::CORRUPTED) color_code = "\033[1;31m"; // Red

    
    std::cout << "[Stats] System State: " << color_code << state_str << "\033[0m" << std::endl;
    std::cout << "[Stats] Pool Usage: " << used << "/" << total 
              << " Pages (Free: " << free << ")" << std::endl; // 打印 Free 数量
    std::cout << "[Stats] Ring Buffer: " 
              << (sb->ring_buffer.is_empty() ? "Empty" : "Has Data") << std::endl;
}

int main(int argc, char** argv) {
    if (argc < 2) {
        print_help(argv[0]);
        return 1;
    }

    std::string cmd = argv[1];

    try {
        TachyonConfig::Get();
        // 仅 Attach，不 Create
        SharedMemoryManager shm("tachyon_shm_pool", TachyonConfig::Get().pool_size);
        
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
        } 
        else if (cmd == "recover") {
            if (argc < 3) {
                std::cerr << "Usage: recover <file_id>" << std::endl;
                return 1;
            }
            uint32_t id = std::stoi(argv[2]);
            trigger_recovery(sb, metas, id);
        }
        else if (cmd == "stats") {
            show_stats(shm);
        }
        else {
            print_help(argv[0]);
            return 1;
        }

    } catch (const std::exception& e) {
        std::cerr << "Error: " << e.what() << std::endl;
        return 1;
    }

    return 0;
}