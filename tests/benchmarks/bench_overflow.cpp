// tests/benchmarks/bench_overflow.cpp

#include <cstdio>
#include <vector>
#include <string>
#include <iostream>
#include <chrono>
#include <thread>
#include <unistd.h>

// 目标：写入 2GB 数据 (假设默认 Pool 是 1GB)
const size_t TOTAL_TARGET_SIZE = 2UL * 1024 * 1024 * 1024;
// 每次写 20MB 文件，模拟比较频繁的文件切换
const size_t FILE_CHUNK_SIZE = 20 * 1024 * 1024; 

int main() {
    std::cout << "[OverflowTest] Attempting to write 2GB into Shared Memory Pool..." << std::endl;
    std::cout << "[OverflowTest] Make sure 'tachyon_worker' is running!" << std::endl;
    
    // 准备数据
    std::vector<char> buffer(FILE_CHUNK_SIZE, 'D'); 
    size_t total_written = 0;
    int file_index = 0;

    auto start = std::chrono::high_resolution_clock::now();

    while (total_written < TOTAL_TARGET_SIZE) {
        std::string filename = "/tachyon/overflow_" + std::to_string(file_index) + ".dat";
        
        // 尝试打开文件
        FILE* fp = fopen(filename.c_str(), "w");
        
        // 简单的背压处理 (Backpressure)
        // 如果池满了，Shim 里的 allocate 会失败（目前返回 NULL_OFFSET 会导致 fwrite 失败或 shim 内部处理）
        // 但目前的 shim 实现如果 allocate 失败，fwrite 返回 < size。
        // 为了简化，如果 fopen 失败或者写入量不对，我们都视为“忙”，等待 Worker 回收。
        
        if (!fp) {
            std::cout << "[Backpressure] Pool might be full (fopen failed), waiting..." << std::endl;
            std::this_thread::sleep_for(std::chrono::milliseconds(500));
            continue;
        }

        size_t n = fwrite(buffer.data(), 1, FILE_CHUNK_SIZE, fp);
        if (n != FILE_CHUNK_SIZE) {
            std::cerr << "[Backpressure] Write incomplete (" << n << "/" << FILE_CHUNK_SIZE << "), Pool full? Waiting..." << std::endl;
            fclose(fp);
            // 写入失败，稍作等待重试（这里简单处理，实际应回滚 offset）
            std::this_thread::sleep_for(std::chrono::milliseconds(500));
            continue;
        }
        
        // 关闭文件 -> 触发 Worker 上传 -> 触发回收
        fclose(fp);
        
        total_written += n;
        file_index++;

        std::cout << "Written: " << (total_written / 1024 / 1024) << " MB / " 
                  << (TOTAL_TARGET_SIZE / 1024 / 1024) << " MB" << std::endl;
        
        // 模拟真实应用的一点点计算间隔，给 Worker 喘息之机
        std::this_thread::sleep_for(std::chrono::milliseconds(100));
    }
    
    auto end = std::chrono::high_resolution_clock::now();
    std::chrono::duration<double> diff = end - start;
    
    std::cout << "[OverflowTest] DONE. System survived writing " 
              << (total_written / 1024 / 1024) << " MB in " << diff.count() << "s." << std::endl;
    return 0;
}