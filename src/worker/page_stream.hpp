#pragma once

#include <cstddef>
#include <cstdint>
#include <streambuf>

#include <aws/core/utils/memory/stl/AWSStreamFwd.h>

#include "core/layout.hpp"
#include "core/shm_manager.hpp"

class TachyonPageStreambuf : public std::streambuf {
public:
    TachyonPageStreambuf(SharedMemoryManager& shm, uint32_t first_page_offset, size_t total_size);

private:
    int_type underflow() override;
    void load_current_page();

    SharedMemoryManager& shm_;
    uint32_t current_page_offset_;
    Page* current_page_ptr_ = nullptr;
    size_t bytes_remaining_;
};

class TachyonStream : public Aws::IOStream {
public:
    TachyonStream(SharedMemoryManager& shm, uint32_t first_page_offset, size_t total_size);

private:
    TachyonPageStreambuf buffer_;
};
