#include <algorithm>
#include <array>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <iostream>
#include <random>
#include <vector>

namespace {

constexpr const char* kDefaultFilename = "/tachyon/demo_large_file_pattern_10mb.dat";
constexpr size_t kFileSize = 10 * 1024 * 1024;
constexpr size_t kWriteChunkSize = 64 * 1024;
constexpr size_t kMaxReadChunkSize = 20 * 1024;

unsigned char expected_byte(size_t global_offset) {
    return static_cast<unsigned char>(global_offset % 256);
}

size_t pick_read_chunk_size(std::mt19937& rng, size_t remaining) {
    static constexpr std::array<size_t, 8> kBaseSizes = {
        7 * 1024, 13 * 1024, 4093, 4096, 4099, 8191, 12289, 16387
    };

    std::uniform_int_distribution<size_t> index_dist(0, kBaseSizes.size() - 1);
    std::uniform_int_distribution<size_t> jitter_dist(0, 127);

    size_t chunk_size = kBaseSizes[index_dist(rng)] + jitter_dist(rng);
    if (chunk_size == 0) {
        chunk_size = 1;
    }
    return std::min(chunk_size, remaining);
}

bool write_patterned_file(const char* filename) {
    FILE* fp = std::fopen(filename, "wb");
    if (!fp) {
        std::perror("[LargeFile] fopen(write) failed");
        return false;
    }

    std::vector<unsigned char> write_buffer(kWriteChunkSize);
    size_t total_written = 0;

    while (total_written < kFileSize) {
        const size_t remaining = kFileSize - total_written;
        const size_t to_write = std::min(write_buffer.size(), remaining);

        for (size_t i = 0; i < to_write; ++i) {
            write_buffer[i] = expected_byte(total_written + i);
        }

        const size_t written = std::fwrite(write_buffer.data(), 1, to_write, fp);
        if (written != to_write) {
            std::cerr << "[LargeFile] fwrite incomplete at offset " << total_written
                      << ", expected " << to_write << ", got " << written << std::endl;
            std::fclose(fp);
            return false;
        }
        total_written += written;
    }

    if (std::fflush(fp) != 0) {
        std::perror("[LargeFile] fflush failed");
        std::fclose(fp);
        return false;
    }

    if (std::fclose(fp) != 0) {
        std::perror("[LargeFile] fclose(write) failed");
        return false;
    }

    std::cout << "[LargeFile] Wrote and flushed " << kFileSize << " bytes to " << filename << std::endl;
    return true;
}

bool read_and_verify_file(const char* filename) {
    FILE* fp = std::fopen(filename, "rb");
    if (!fp) {
        std::perror("[LargeFile] fopen(read) failed");
        return false;
    }

    std::mt19937 rng(0x5A17C3D1u);
    std::vector<unsigned char> read_buffer(kMaxReadChunkSize);
    size_t total_read = 0;

    while (total_read < kFileSize) {
        const size_t remaining = kFileSize - total_read;
        const size_t chunk_size = pick_read_chunk_size(rng, remaining);

        const size_t got = std::fread(read_buffer.data(), 1, chunk_size, fp);
        if (got != chunk_size) {
            if (std::feof(fp)) {
                std::cerr << "[LargeFile] Unexpected EOF at offset " << total_read << std::endl;
            } else {
                std::perror("[LargeFile] fread failed");
            }
            std::fclose(fp);
            return false;
        }

        for (size_t i = 0; i < got; ++i) {
            const unsigned char expected = expected_byte(total_read + i);
            if (read_buffer[i] != expected) {
                std::cerr << "[LargeFile] Data mismatch at offset " << (total_read + i)
                          << ": expected " << static_cast<unsigned int>(expected)
                          << ", got " << static_cast<unsigned int>(read_buffer[i]) << std::endl;
                std::fclose(fp);
                return false;
            }
        }

        total_read += got;
    }

    unsigned char probe = 0;
    const size_t extra = std::fread(&probe, 1, 1, fp);
    if (extra != 0) {
        std::cerr << "[LargeFile] File is larger than expected." << std::endl;
        std::fclose(fp);
        return false;
    }

    if (std::fclose(fp) != 0) {
        std::perror("[LargeFile] fclose(read) failed");
        return false;
    }

    std::cout << "[LargeFile] Verified " << total_read << " bytes with randomized chunked reads." << std::endl;
    return true;
}

}  // namespace

int main(int argc, char** argv) {
    const char* filename = (argc >= 2) ? argv[1] : kDefaultFilename;
    std::cout << "[LargeFile] Starting large-file stability test on " << filename << std::endl;

    if (!write_patterned_file(filename)) {
        return 1;
    }

    if (!read_and_verify_file(filename)) {
        return 1;
    }

    std::cout << "[LargeFile] SUCCESS: large-file pattern integrity verified." << std::endl;
    return 0;
}
