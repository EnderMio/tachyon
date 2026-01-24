#include "core/shm_manager.hpp"
#include <iostream>
#include <cstring>
#include <thread>
#include <chrono>

struct SuperBlock {
    uint32_t magic;
    uint32_t version;
    char message[128];
};

void run_writer() {
    std::cout << ">>> WRITER: Starting..." << std::endl;
    // 申请 1MB 共享内存
    SharedMemoryManager shm("/tachyon_test_shm", 1024 * 1024);
    
    auto* sb = static_cast<SuperBlock*>(shm.get_base());
    
    // 写入数据
    sb->magic = 0xCAFEBABE;
    sb->version = 1;
    strcpy(sb->message, "Hello from the dead process!");
    
    std::cout << ">>> WRITER: Data written. I am going to die now..." << std::endl;
    // 模拟进程直接退出，不清理共享内存
}

void run_reader() {
    std::cout << ">>> READER: Starting..." << std::endl;
    // 重新连接同一块共享内存
    SharedMemoryManager shm("/tachyon_test_shm", 1024 * 1024);
    
    auto* sb = static_cast<SuperBlock*>(shm.get_base());
    
    std::cout << ">>> READER: Checking Magic Number: " << std::hex << sb->magic << std::endl;
    std::cout << ">>> READER: Message content: " << sb->message << std::endl;
    
    if (sb->magic == 0xCAFEBABE) {
        std::cout << ">>> TEST PASSED: Data survived!" << std::endl;
    } else {
        std::cout << ">>> TEST FAILED: Data corruption." << std::endl;
    }
}

int main(int argc, char* argv[]) {
    if (argc < 2) {
        std::cerr << "Usage: ./test_shm [write|read|clean]" << std::endl;
        return 1;
    }

    std::string mode = argv[1];
    if (mode == "write") {
        run_writer();
    } else if (mode == "read") {
        run_reader();
    } else if (mode == "clean") {
        shm_unlink("/tachyon_test_shm");
        std::cout << "Shared memory unlink." << std::endl;
    }

    return 0;
}