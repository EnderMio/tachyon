#pragma once

#include <string>
#include <iostream>
#include <fcntl.h>    // For O_* constants
#include <sys/mman.h> // For shm_open, mmap
#include <sys/stat.h> // For mode constants
#include <unistd.h>   // For ftruncate, close
#include <stdexcept>
#include <cstring>
#include <cerrno>

class SharedMemoryManager {
public:
    struct OpenOptions {
        bool create_if_missing = true;
        bool writable = true;
        bool resize_if_needed = true;
        bool quiet_logs = false;
    };

private:
    std::string name_;
    size_t size_;
    int fd_;
    void* base_ptr_;
    bool is_creator_; // 标记是否是当前实例创建的 shm

public:
    // 构造函数：打开或创建共享内存
    SharedMemoryManager(const std::string& name, size_t size)
        : SharedMemoryManager(name, size, OpenOptions{}) {}

    SharedMemoryManager(const std::string& name, size_t size, OpenOptions options)
        : name_(name), size_(size), fd_(-1), base_ptr_(MAP_FAILED), is_creator_(false) {
        if (options.resize_if_needed && !options.writable) {
            throw std::runtime_error("read-only shared memory mapping cannot resize backing object");
        }

        const int open_flags = (options.create_if_missing ? O_CREAT : 0)
            | (options.writable ? O_RDWR : O_RDONLY);

        // 1. 打开共享内存对象
        fd_ = shm_open(name_.c_str(), open_flags, 0666);
        if (fd_ == -1 && errno == EACCES && options.create_if_missing) {
            // Linux fs.protected_regular can reject O_CREAT on an existing
            // /dev/shm object when the opener UID differs from the owner
            // (for example sudo perf profiling an unprivileged worker).
            // Retry as attach-only; genuinely missing objects still fail.
            const int attach_flags = open_flags & ~O_CREAT;
            fd_ = shm_open(name_.c_str(), attach_flags, 0666);
        }
        if (fd_ == -1) {
            throw std::runtime_error("shm_open failed: " + std::string(strerror(errno)));
        }

        // 2. 检查文件大小
        struct stat s;
        if (fstat(fd_, &s) == -1) {
            close(fd_);
            fd_ = -1;
            throw std::runtime_error("fstat failed");
        }

        // 3. 如果是新创建的文件(大小为0)，或者我们需要强制调整大小
        if (s.st_size < static_cast<off_t>(size_)) {
            if (!options.resize_if_needed) {
                close(fd_);
                fd_ = -1;
                throw std::runtime_error(
                    "shared memory size mismatch: existing=" + std::to_string(s.st_size) +
                    " expected_at_least=" + std::to_string(size_));
            }
            if (ftruncate(fd_, size_) == -1) {
                close(fd_);
                fd_ = -1;
                throw std::runtime_error("ftruncate failed");
            }
            is_creator_ = true;
            if (!options.quiet_logs) {
                std::cout << "[Tachyon] Created new shared memory segment: " << name << " (" << size
                          << " bytes)" << std::endl;
            }
        } else {
            if (!options.quiet_logs) {
                std::cout << "[Tachyon] Attached to existing shared memory: " << name << std::endl;
            }
        }

        // 4. 内存映射 (MAP_SHARED 是关键，确保多进程可见)
        const int prot_flags = options.writable ? (PROT_READ | PROT_WRITE) : PROT_READ;
        base_ptr_ = mmap(nullptr, size_, prot_flags, MAP_SHARED, fd_, 0);
        if (base_ptr_ == MAP_FAILED) {
            close(fd_);
            fd_ = -1;
            throw std::runtime_error("mmap failed");
        }
    }

    ~SharedMemoryManager() {
        if (base_ptr_ != MAP_FAILED) {
            munmap(base_ptr_, size_);
        }
        if (fd_ != -1) {
            close(fd_);
        }
        // 注意：我们析构时不调用 shm_unlink。
        // 因为我们希望进程退出后数据还在。shm_unlink 需要显式调用工具来清除。
    }

    void* get_base() const { return base_ptr_; }
    size_t get_size() const { return size_; }

    // 获取相对于基地址的偏移量 (用于位置无关指针)
    size_t get_offset(void* ptr) const {
        return static_cast<char*>(ptr) - static_cast<char*>(base_ptr_);
    }

    // 根据偏移量获取指针
    void* get_ptr(size_t offset) const {
        return static_cast<char*>(base_ptr_) + offset;
    }

    bool is_creator() const { return is_creator_; }
};
