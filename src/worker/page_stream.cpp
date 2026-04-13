#include "worker/page_stream.hpp"

#include <algorithm>

#include "core/config.hpp"

TachyonPageStreambuf::TachyonPageStreambuf(SharedMemoryManager& shm,
                                           uint32_t first_page_offset,
                                           size_t total_size)
    : shm_(shm),
      current_page_offset_(first_page_offset),
      bytes_remaining_(total_size) {
    load_current_page();
}

TachyonPageStreambuf::int_type TachyonPageStreambuf::underflow() {
    if (bytes_remaining_ == 0) {
        return traits_type::eof();
    }

    if (current_page_ptr_) {
        current_page_offset_ = current_page_ptr_->next_offset;
    }

    if (current_page_offset_ == TachyonConfig::NULL_OFFSET) {
        return traits_type::eof();
    }

    load_current_page();
    if (this->gptr() == this->egptr()) {
        return traits_type::eof();
    }

    return traits_type::to_int_type(*this->gptr());
}

void TachyonPageStreambuf::load_current_page() {
    if (current_page_offset_ == TachyonConfig::NULL_OFFSET || bytes_remaining_ == 0) {
        setg(nullptr, nullptr, nullptr);
        return;
    }

    current_page_ptr_ = reinterpret_cast<Page*>(shm_.get_ptr(current_page_offset_));
    char* data_start = static_cast<char*>(shm_.get_ptr(current_page_ptr_->data_offset));
    const size_t bytes_in_page = std::min(static_cast<size_t>(current_page_ptr_->data_len), bytes_remaining_);
    setg(data_start, data_start, data_start + bytes_in_page);
    bytes_remaining_ -= bytes_in_page;
}

TachyonStream::TachyonStream(SharedMemoryManager& shm,
                             uint32_t first_page_offset,
                             size_t total_size)
    : Aws::IOStream(&buffer_),
      buffer_(shm, first_page_offset, total_size) {}
