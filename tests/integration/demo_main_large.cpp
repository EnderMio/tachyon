#include <cstdio>
#include <cstring>
#include <iostream>
#include <vector>
#include <numeric>

int main() {
    // 前缀必须匹配 shim 的拦截规则
    const char* filename = "/tachyon/test_large_10m.dat";
    
    // 设置为 10MB，确保触发多页逻辑 (4MB x 2 + 2MB)
    const size_t FILE_SIZE = 10 * 1024 * 1024; 
    
    std::cout << "[App-Large] Starting Large IO Demo (" << FILE_SIZE << " bytes)..." << std::endl;

    // --- 1. 准备确定性数据 ---
    // 使用 vector 自动管理内存，防止栈溢出
    std::vector<char> send_buffer(FILE_SIZE);
    
    // 填充模式：i % 256。这样每个字节的值都是确定的，方便校验
    for (size_t i = 0; i < FILE_SIZE; ++i) {
        send_buffer[i] = static_cast<char>(i % 256);
    }
    
    // 在末尾打个特殊标记，确保文件尾部完整
    const char* tail_marker = "TACHYON_END";
    size_t tail_len = strlen(tail_marker);
    if (FILE_SIZE > tail_len) {
        std::memcpy(send_buffer.data() + FILE_SIZE - tail_len, tail_marker, tail_len);
    }

    // --- 2. 写文件 ---
    FILE* fp = fopen(filename, "w");
    if (!fp) {
        perror("[App-Large] fopen(w) failed");
        return 1;
    }

    // 一次性写入 10MB，Shim 层需要自动将其拆分为多个 Page
    size_t written = fwrite(send_buffer.data(), 1, FILE_SIZE, fp);
    std::cout << "[App-Large] Wrote " << written << " bytes." << std::endl;
    
    if (written != FILE_SIZE) {
        std::cerr << "[App-Large] Error: Write incomplete! Expected " << FILE_SIZE << ", got " << written << std::endl;
        fclose(fp);
        return 1;
    }

    // 关闭文件，这将触发 FILE_CLOSE 事件，通知 Worker 上传
    fclose(fp);
    std::cout << "[App-Large] File closed. (S3 Upload should start now)" << std::endl;

    // --- 3. 本地读回校验 (验证 Shim 层的 shim_fread 多页逻辑) ---
    std::cout << "[App-Large] Verifying local readback..." << std::endl;
    fp = fopen(filename, "r");
    if (!fp) {
        perror("[App-Large] fopen(r) failed");
        return 1;
    }

    std::vector<char> read_buffer(FILE_SIZE);
    size_t read_total = 0;
    
    // 循环读取，模拟常见的 IO 行为
    while (read_total < FILE_SIZE) {
        size_t n = fread(read_buffer.data() + read_total, 1, FILE_SIZE - read_total, fp);
        if (n == 0) break;
        read_total += n;
    }
    
    std::cout << "[App-Large] Read back " << read_total << " bytes." << std::endl;
    fclose(fp);

    // --- 4. 逐字节比对 ---
    if (read_total != FILE_SIZE) {
        std::cerr << "[App-Large] FAIL: Size mismatch!" << std::endl;
        return 1;
    }

    if (std::memcmp(send_buffer.data(), read_buffer.data(), FILE_SIZE) == 0) {
        std::cout << "[App-Large] >>> SUCCESS: Large File Integrity Verified (Local RAM)!" << std::endl;
        return 0;
    } else {
        std::cerr << "[App-Large] >>> FAIL: Content Mismatch!" << std::endl;
        // 简单的错误定位
        for(size_t i = 0; i < FILE_SIZE; ++i) {
            if (send_buffer[i] != read_buffer[i]) {
                std::cerr << "First mismatch at offset " << i 
                          << ": expected 0x" << std::hex << (int)(unsigned char)send_buffer[i]
                          << ", got 0x" << (int)(unsigned char)read_buffer[i] << std::dec << std::endl;
                break;
            }
        }
        return 1;
    }
}