#include "core/shm_manager.hpp"
#include "core/layout.hpp"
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
    ManifestCutoverMode cutover_mode;
    uint32_t reserved0;
    ManifestGenerationId generation;
    PublishedExtentRecord extent;
    ManifestPublishIntent intent;
    ManifestPublishResult result;
    ManifestBarrierBookkeeping barrier;
    ManifestReaderPinAccounting reader_pins;
    ManifestStageBudgetReservation budget;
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
    sb->version = 2;
    sb->cutover_mode = ManifestCutoverMode::ONE_SHOT;
    sb->generation = ManifestGenerationId{11, 10};
    sb->extent = PublishedExtentRecord{101, ManifestGenerationId{11, 10}, 4096, 2048, 8192, 2048};
    sb->intent = ManifestPublishIntent{ManifestGenerationId{11, 10}, 3, 12288, ManifestCutoverMode::ONE_SHOT, 77, 9, 0};
    sb->result = ManifestPublishResult{ManifestGenerationId{11, 10}, 3, 6144, ManifestPublishOutcome::PUBLISHED, 0, 9, 0};
    sb->barrier = ManifestBarrierBookkeeping{9, 9, 0, 2, 11, 11};
    sb->reader_pins = ManifestReaderPinAccounting{11, 10, 2, 3, 6144};
    sb->budget = ManifestStageBudgetReservation{12288, 6144, 3, 3, 1, 1};
    std::strcpy(sb->message, "Hello from the manifest generation contract!");
    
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
    
    if (sb->magic == 0xCAFEBABE &&
        sb->version == 2 &&
        sb->cutover_mode == ManifestCutoverMode::ONE_SHOT &&
        sb->generation.generation == 11 &&
        sb->generation.parent_generation == 10 &&
        sb->extent.extent_id == 101 &&
        sb->extent.generation.generation == 11 &&
        sb->extent.logical_offset == 4096 &&
        sb->intent.staged_extent_count == 3 &&
        sb->intent.file_meta_offset == 77 &&
        sb->result.outcome == ManifestPublishOutcome::PUBLISHED &&
        sb->result.barrier_ack_seq == 9 &&
        sb->barrier.requested_generation == 11 &&
        sb->barrier.reader_pins_observed == 2 &&
        sb->reader_pins.pinned_bytes == 6144 &&
        sb->budget.retired_extent_count == 1 &&
        sb->budget.reclaimable_extent_count == 1 &&
        std::strcmp(sb->message, "Hello from the manifest generation contract!") == 0) {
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
