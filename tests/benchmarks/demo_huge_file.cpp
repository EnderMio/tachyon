#include <algorithm>
#include <chrono>
#include <cstddef>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <iostream>
#include <vector>

namespace {

constexpr const char* kDefaultFilename = "/tachyon/demo_huge_file_1gb.dat";
constexpr size_t kOneGiB = 1024ULL * 1024ULL * 1024ULL;
constexpr size_t kDefaultChunkBytes = 1ULL * 1024ULL * 1024ULL;

size_t read_env_size(const char* key, size_t default_value) {
    const char* raw = std::getenv(key);
    if (!raw || raw[0] == '\0') {
        return default_value;
    }
    char* end = nullptr;
    errno = 0;
    const unsigned long long parsed = std::strtoull(raw, &end, 10);
    if (errno != 0 || end == raw || *end != '\0' || parsed == 0ULL) {
        return default_value;
    }
    return static_cast<size_t>(parsed);
}

void fill_pattern(std::vector<unsigned char>& buf, size_t absolute_offset) {
    for (size_t i = 0; i < buf.size(); ++i) {
        buf[i] = static_cast<unsigned char>((absolute_offset + i) & 0xFFULL);
    }
}

}  // namespace

int main(int argc, char** argv) {
    const char* filename = (argc >= 2) ? argv[1] : kDefaultFilename;
    const size_t total_bytes = read_env_size("HUGE_FILE_BYTES", kOneGiB);
    const size_t chunk_bytes = read_env_size("HUGE_FILE_CHUNK_BYTES", kDefaultChunkBytes);

    if (chunk_bytes == 0 || total_bytes == 0) {
        std::cerr << "[HugeFile] Invalid HUGE_FILE_BYTES or HUGE_FILE_CHUNK_BYTES." << std::endl;
        return 1;
    }

    FILE* fp = std::fopen(filename, "wb");
    if (!fp) {
        std::perror("[HugeFile] fopen(write) failed");
        return 1;
    }

    std::vector<unsigned char> chunk(chunk_bytes);
    size_t written_total = 0;

    const auto t_start = std::chrono::steady_clock::now();
    while (written_total < total_bytes) {
        const size_t remain = total_bytes - written_total;
        const size_t this_write = std::min(chunk_bytes, remain);

        if (this_write != chunk.size()) {
            chunk.resize(this_write);
        }
        fill_pattern(chunk, written_total);

        const size_t n = std::fwrite(chunk.data(), 1, this_write, fp);
        if (n != this_write) {
            std::cerr << "[HugeFile] fwrite incomplete at offset " << written_total
                      << " expected " << this_write << " got " << n << std::endl;
            std::fclose(fp);
            return 1;
        }
        written_total += n;
    }

    const auto t_before_close = std::chrono::steady_clock::now();
    if (std::fclose(fp) != 0) {
        std::perror("[HugeFile] fclose failed");
        return 1;
    }
    const auto t_end = std::chrono::steady_clock::now();

    const std::chrono::duration<double> write_phase = t_before_close - t_start;
    const std::chrono::duration<double> close_phase = t_end - t_before_close;
    const std::chrono::duration<double> total_phase = t_end - t_start;
    const double mib = static_cast<double>(total_bytes) / (1024.0 * 1024.0);
    const double write_tp = mib / write_phase.count();
    const double total_tp = mib / total_phase.count();

    std::cout << "[HugeFile] File: " << filename << std::endl;
    std::cout << "[HugeFile] Bytes: " << total_bytes
              << " (" << mib << " MiB), Chunk: " << chunk_bytes << " bytes" << std::endl;
    std::cout << "[HugeFile] Write phase: " << write_phase.count() << " s, throughput: "
              << write_tp << " MiB/s" << std::endl;
    std::cout << "[HugeFile] Close phase: " << close_phase.count() << " s" << std::endl;
    std::cout << "[HugeFile] Total phase: " << total_phase.count() << " s, throughput: "
              << total_tp << " MiB/s" << std::endl;

    return 0;
}
