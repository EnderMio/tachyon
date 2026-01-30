#include "core/shm_manager.hpp"
#include <iostream>
#include <cstring>
#include <thread>
#include <chrono>
#include <unistd.h>
#include <sys/wait.h>
#include <cassert>

// 定义测试用的临时数据结构
struct TestSuperBlock {
    uint32_t magic;
    uint32_t version;
    char message[128];
};

const char* SHM_NAME = "/tachyon_test_shm";
const size_t SHM_SIZE = 1024 * 1024;

void run_writer() {
    std::cout << "[Writer] Starting..." << std::endl;
    // 1. 创建共享内存
    SharedMemoryManager shm(SHM_NAME, SHM_SIZE);
    
    auto* sb = static_cast<TestSuperBlock*>(shm.get_base());
    
    // 2. 写入数据
    sb->magic = 0xCAFEBABE;
    sb->version = 1;
    std::strcpy(sb->message, "Hello from the dead process!");
    
    std::cout << "[Writer] Data written. Exiting to simulate process death..." << std::endl;
}

// 返回 true 表示验证通过
bool run_reader() {
    std::cout << "[Reader] Starting..." << std::endl;
    // 3. 重新连接同一块共享内存
    SharedMemoryManager shm(SHM_NAME, SHM_SIZE);
    
    auto* sb = static_cast<TestSuperBlock*>(shm.get_base());
    
    std::cout << "[Reader] Magic: 0x" << std::hex << sb->magic << std::dec << std::endl;
    std::cout << "[Reader] Message: " << sb->message << std::endl;
    
    if (sb->magic == 0xCAFEBABE && std::strcmp(sb->message, "Hello from the dead process!") == 0) {
        return true;
    } 
    return false;
}

int main() {
    // 0. 清理环境，确保没有残留
    shm_unlink(SHM_NAME);

    // 1. Fork 子进程作为 Writer
    pid_t pid = fork();

    if (pid < 0) {
        std::cerr << "Fork failed!" << std::endl;
        return 1;
    }

    if (pid == 0) {
        // --- 子进程 (Writer) ---
        try {
            run_writer();
            // 写入完成后直接退出，模拟进程终止，验证数据是否在内存中持久化
            return 0; 
        } catch (const std::exception& e) {
            std::cerr << "[Writer] Exception: " << e.what() << std::endl;
            return 1;
        }
    } else {
        // --- 父进程 (Reader) ---
        
        // 等待 Writer 进程完全退出
        int status;
        waitpid(pid, &status, 0);

        if (!WIFEXITED(status) || WEXITSTATUS(status) != 0) {
            std::cerr << "Writer process failed unexpectedly." << std::endl;
            shm_unlink(SHM_NAME);
            return 1;
        }

        bool passed = false;
        try {
            // Writer 已死，数据应仍存在于 SHM 中
            passed = run_reader();
        } catch (const std::exception& e) {
            std::cerr << "[Reader] Exception: " << e.what() << std::endl;
        }

        // 清理共享内存
        shm_unlink(SHM_NAME);

        if (passed) {
            std::cout << ">>> TEST PASSED: Data survived process death!" << std::endl;
            return 0;
        } else {
            std::cerr << ">>> TEST FAILED: Data corruption or mismatch." << std::endl;
            return 1;
        }
    }
}