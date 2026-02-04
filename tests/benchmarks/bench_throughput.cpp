#include <cstdio>
#include <cstdlib>
#include <vector>
#include <chrono>
#include <iostream>
#include <numeric>
#include <unistd.h>

// 配置
const size_t CHUNK_SIZE = 4 * 1024;      // 每次 fwrite 4KB (模拟典型应用)
const size_t TOTAL_SIZE = 512 * 1024 * 1024; // 总共写 512MB

void run_benchmark(const char* filename, const char* label) {
    std::vector<char> buffer(CHUNK_SIZE, 'X');
    
    // 1. 开始计时
    auto start = std::chrono::high_resolution_clock::now();

    FILE* fp = fopen(filename, "w");
    if (!fp) {
        perror("fopen failed");
        return;
    }

    size_t written_total = 0;
    while (written_total < TOTAL_SIZE) {
        size_t n = fwrite(buffer.data(), 1, CHUNK_SIZE, fp);
        written_total += n;
    }

    // 关键：包含 fclose 的时间（对于 Tachyon 来说是入队时间，对于磁盘是 flush 时间）
    fclose(fp);

    // 2. 结束计时
    auto end = std::chrono::high_resolution_clock::now();
    
    // 3. 计算结果
    std::chrono::duration<double> diff = end - start;
    double seconds = diff.count();
    double throughput = (TOTAL_SIZE / (1024.0 * 1024.0)) / seconds; // MB/s

    std::cout << "[" << label << "] " 
              << "Chunk Size: " << (CHUNK_SIZE / 1024 / 1024) << " MB | "
              << "Total Size: " << (TOTAL_SIZE / 1024 / 1024) << " MB | "
              << "Time: " << seconds << " s | "
              << "Speed: \033[1;32m" << throughput << " MB/s\033[0m" << std::endl;
}

int main(int argc, char** argv) {
    if (argc < 2) {
        std::cerr << "Usage: " << argv[0] << " <filename>" << std::endl;
        return 1;
    }

    // 预热 (可选)
    // run_benchmark(argv[1], "Warmup");
    
    run_benchmark(argv[1], "Benchmark");
    return 0;
}