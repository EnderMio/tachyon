#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <thread>
#include <chrono>
#include <iostream>
#include <cerrno>

int main(int argc, char** argv) {
    if (argc < 2) {
        printf("Usage: %s <filename>\n", argv[0]);
        return 1;
    }

    const char* filename = argv[1];
    printf("[Zombie] Opening file '%s'...\n", filename);

    FILE* fp = fopen(filename, "w");
    if (!fp) {
        perror("[Zombie] fopen failed");
        return 1;
    }
    
    // 【恢复默认】不要禁用缓冲！我们要测试真实的高性能场景
    // setvbuf(fp, nullptr, _IONBF, 0); 

    printf("[Zombie] File opened. Handle acquired (Default Buffering).\n");
    
    printf("\n>>> PLEASE RESTART THE WORKER NOW! <<<\n");
    printf(">>> Press ENTER when Worker is READY (new Epoch)... \n");
    std::cin.get();

    printf("[Zombie] Attempting to write to stale handle...\n");
    const char* data = "This data should be rejected.";
    
    // 1. 写入缓冲 (这步通常会"成功"，因为它只是内存拷贝)
    size_t written = fwrite(data, 1, strlen(data), fp);
    printf("[Zombie] fwrite returned: %zu (This is OK, just buffered)\n", written);

    // 2. 【关键】强制刷新缓冲区，触发真正的 IO
    printf("[Zombie] Flushing buffer to trigger Shim...\n");
    int flush_ret = fflush(fp);

    // 3. 验证拦截结果
    if (flush_ret != 0) {
        printf("[Zombie] PASS: Flush rejected! (errno: %d)\n", errno);
        if (errno == EIO) {
            printf("[Zombie] Verified error code is EIO (Epoch mismatch).\n");
        }
    } else {
        printf("[Zombie] FAIL: Flush succeeded! Protection failed.\n");
    }

    // fclose 也会返回错误
    if (fclose(fp) != 0) {
        printf("[Zombie] fclose also reported error (Expected).\n");
    }

    return 0;
}