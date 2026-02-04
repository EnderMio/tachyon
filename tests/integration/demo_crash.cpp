#include <cstdio>
#include <vector>
#include <iostream>
#include <thread>
#include <chrono>
#include <cstdlib> // for abort

int main() {
    // 使用一个专门的文件名，方便分辨
    const char* filename = "/tachyon/test_crash_data.dat";
    
    // 写入 5MB 数据
    const size_t FILE_SIZE = 5 * 1024 * 1024; 

    std::cout << "[CrashTest] PID: " << getpid() << std::endl;
    std::cout << "[CrashTest] Opening " << filename << " for writing..." << std::endl;

    FILE* fp = fopen(filename, "w");
    if (!fp) {
        perror("[CrashTest] fopen failed");
        return 1;
    }

    std::cout << "[CrashTest] Writing " << FILE_SIZE << " bytes..." << std::endl;
    
    std::vector<char> buffer(FILE_SIZE, 'Z'); // 填充 'Z' (Zombie Data)
    size_t written = fwrite(buffer.data(), 1, FILE_SIZE, fp);
    
    if (written != FILE_SIZE) {
        std::cerr << "[CrashTest] Write failed!" << std::endl;
        return 1;
    }
    
    std::cout << "[CrashTest] Data written to Shared Memory." << std::endl;
    std::cout << "[CrashTest] \033[1;31m!!! SIMULATING PROCESS CRASH !!!\033[0m" << std::endl;
    std::cout << "[CrashTest] Calling abort() now. fclose() will NOT be executed." << std::endl;
    
    // ---------------------------------------------------------
    // 模拟崩溃：强制发送 SIGABRT 信号终止进程
    // 此时：
    // 1. shim_fclose 不会被调用
    // 2. FILE_CLOSE 事件不会发送给 Worker
    // 3. 共享内存中的数据是完整的，但处于"无人认领"状态
    // ---------------------------------------------------------
    abort(); 

    // 下面的代码永远不会执行
    fclose(fp);
    return 0;
}