#include <algorithm>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <iostream>
#include <random>
#include <string>
#include <vector>

#include <fcntl.h>
#include <unistd.h>

namespace {

constexpr size_t kBlockSize = 64 * 1024;

enum class Workload {
    Sequential,
    Random64K,
    Mixed
};

struct BenchMetrics {
    double elapsed_seconds = 0.0;
    uint64_t transfer_bytes = 0;
    uint64_t checksum = 0;
};

bool parse_workload(const std::string& name, Workload* out) {
    if (!out) {
        return false;
    }
    if (name == "sequential") {
        *out = Workload::Sequential;
        return true;
    }
    if (name == "random64k") {
        *out = Workload::Random64K;
        return true;
    }
    if (name == "mixed") {
        *out = Workload::Mixed;
        return true;
    }
    return false;
}

void fill_block_pattern(std::vector<char>& block, uint64_t seed_tag) {
    uint64_t x = seed_tag * 0x9E3779B185EBCA87ULL + 0xD1B54A32D192ED03ULL;
    for (size_t i = 0; i < block.size(); ++i) {
        x ^= (x >> 12);
        x ^= (x << 25);
        x ^= (x >> 27);
        block[i] = static_cast<char>(x & 0xFF);
    }
}

bool write_full(int fd, const char* data, size_t bytes) {
    size_t written = 0;
    while (written < bytes) {
        const ssize_t rc = ::write(fd, data + written, bytes - written);
        if (rc < 0) {
            if (errno == EINTR) {
                continue;
            }
            return false;
        }
        if (rc == 0) {
            return false;
        }
        written += static_cast<size_t>(rc);
    }
    return true;
}

bool read_full(int fd, char* data, size_t bytes) {
    size_t read_total = 0;
    while (read_total < bytes) {
        const ssize_t rc = ::read(fd, data + read_total, bytes - read_total);
        if (rc < 0) {
            if (errno == EINTR) {
                continue;
            }
            return false;
        }
        if (rc == 0) {
            return false;
        }
        read_total += static_cast<size_t>(rc);
    }
    return true;
}

bool seek_to(int fd, uint64_t offset) {
    return ::lseek(fd, static_cast<off_t>(offset), SEEK_SET) != static_cast<off_t>(-1);
}

uint64_t checksum_bytes(const std::vector<char>& buf) {
    uint64_t sum = 0;
    for (unsigned char c : buf) {
        sum += static_cast<uint64_t>(c);
    }
    return sum;
}

bool prefill_blocks(int fd, uint64_t block_count, std::vector<char>& block_buf) {
    for (uint64_t block = 0; block < block_count; ++block) {
        fill_block_pattern(block_buf, block);
        if (!write_full(fd, block_buf.data(), block_buf.size())) {
            return false;
        }
    }
    return ::fsync(fd) == 0;
}

bool run_sequential(int fd, uint64_t total_bytes, std::vector<char>& block_buf, BenchMetrics* out) {
    if (!out) {
        return false;
    }

    const auto t0 = std::chrono::steady_clock::now();

    uint64_t written = 0;
    while (written < total_bytes) {
        const size_t chunk = static_cast<size_t>(
            std::min<uint64_t>(total_bytes - written, static_cast<uint64_t>(block_buf.size()))
        );
        fill_block_pattern(block_buf, written / kBlockSize);
        if (!write_full(fd, block_buf.data(), chunk)) {
            return false;
        }
        written += static_cast<uint64_t>(chunk);
    }

    if (::fsync(fd) != 0) {
        return false;
    }

    if (!seek_to(fd, 0)) {
        return false;
    }

    uint64_t read_total = 0;
    uint64_t checksum = 0;
    while (read_total < total_bytes) {
        const size_t chunk = static_cast<size_t>(
            std::min<uint64_t>(total_bytes - read_total, static_cast<uint64_t>(block_buf.size()))
        );
        if (!read_full(fd, block_buf.data(), chunk)) {
            return false;
        }
        checksum += checksum_bytes(block_buf);
        read_total += static_cast<uint64_t>(chunk);
    }

    const auto t1 = std::chrono::steady_clock::now();
    out->elapsed_seconds = std::chrono::duration<double>(t1 - t0).count();
    out->transfer_bytes = written + read_total;
    out->checksum = checksum;
    return true;
}

bool run_random64k(int fd,
                   uint64_t total_bytes,
                   uint64_t seed,
                   std::vector<char>& block_buf,
                   BenchMetrics* out) {
    if (!out) {
        return false;
    }

    const uint64_t block_count = std::max<uint64_t>(1, (total_bytes + kBlockSize - 1) / kBlockSize);
    const uint64_t op_count = std::max<uint64_t>(1, total_bytes / kBlockSize);

    if (!prefill_blocks(fd, block_count, block_buf)) {
        return false;
    }

    std::mt19937_64 rng(seed);
    std::uniform_int_distribution<uint64_t> dist(0, block_count - 1);

    uint64_t transfer = 0;
    uint64_t checksum = 0;

    const auto t0 = std::chrono::steady_clock::now();
    for (uint64_t op = 0; op < op_count; ++op) {
        const uint64_t block_idx = dist(rng);
        const uint64_t offset = block_idx * kBlockSize;
        if (!seek_to(fd, offset)) {
            return false;
        }

        if ((op & 1ULL) == 0) {
            fill_block_pattern(block_buf, (seed << 32) ^ op ^ block_idx);
            if (!write_full(fd, block_buf.data(), block_buf.size())) {
                return false;
            }
        } else {
            if (!read_full(fd, block_buf.data(), block_buf.size())) {
                return false;
            }
            checksum += checksum_bytes(block_buf);
        }
        transfer += static_cast<uint64_t>(block_buf.size());
    }

    if (::fsync(fd) != 0) {
        return false;
    }

    const auto t1 = std::chrono::steady_clock::now();
    out->elapsed_seconds = std::chrono::duration<double>(t1 - t0).count();
    out->transfer_bytes = transfer;
    out->checksum = checksum;
    return true;
}

bool run_mixed(int fd,
               uint64_t total_bytes,
               uint64_t seed,
               std::vector<char>& block_buf,
               BenchMetrics* out) {
    if (!out) {
        return false;
    }

    const uint64_t block_count = std::max<uint64_t>(1, (total_bytes + kBlockSize - 1) / kBlockSize);
    const uint64_t op_count = std::max<uint64_t>(1, total_bytes / kBlockSize);

    if (!prefill_blocks(fd, block_count, block_buf)) {
        return false;
    }

    std::mt19937_64 rng(seed);
    std::uniform_int_distribution<uint64_t> dist(0, block_count - 1);

    uint64_t transfer = 0;
    uint64_t checksum = 0;
    uint64_t seq_cursor = 0;

    const auto t0 = std::chrono::steady_clock::now();
    for (uint64_t op = 0; op < op_count; ++op) {
        uint64_t block_idx = 0;
        const uint64_t mode = op & 3ULL;

        if (mode <= 1) {
            block_idx = seq_cursor;
            seq_cursor = (seq_cursor + 1) % block_count;
        } else {
            block_idx = dist(rng);
        }

        const uint64_t offset = block_idx * kBlockSize;
        if (!seek_to(fd, offset)) {
            return false;
        }

        if (mode == 2) {
            if (!read_full(fd, block_buf.data(), block_buf.size())) {
                return false;
            }
            checksum += checksum_bytes(block_buf);
        } else {
            fill_block_pattern(block_buf, (seed << 24) ^ op ^ (block_idx * 1315423911ULL));
            if (!write_full(fd, block_buf.data(), block_buf.size())) {
                return false;
            }
        }

        transfer += static_cast<uint64_t>(block_buf.size());
    }

    if (::fsync(fd) != 0) {
        return false;
    }

    const auto t1 = std::chrono::steady_clock::now();
    out->elapsed_seconds = std::chrono::duration<double>(t1 - t0).count();
    out->transfer_bytes = transfer;
    out->checksum = checksum;
    return true;
}

void print_usage(const char* prog) {
    std::cerr << "Usage: " << prog << " <file_path> <sequential|random64k|mixed> <total_bytes> [seed]"
              << std::endl;
}

}  // namespace

int main(int argc, char** argv) {
    if (argc < 4) {
        print_usage(argv[0]);
        return 1;
    }

    const std::string file_path = argv[1];
    const std::string workload_name = argv[2];
    const uint64_t total_bytes = static_cast<uint64_t>(std::strtoull(argv[3], nullptr, 10));
    const uint64_t seed = (argc >= 5) ? static_cast<uint64_t>(std::strtoull(argv[4], nullptr, 10)) : 0x12345678ULL;

    if (total_bytes == 0) {
        std::cerr << "Error: total_bytes must be > 0" << std::endl;
        return 1;
    }

    Workload workload;
    if (!parse_workload(workload_name, &workload)) {
        print_usage(argv[0]);
        return 1;
    }

    const int fd = ::open(file_path.c_str(), O_CREAT | O_TRUNC | O_RDWR, 0644);
    if (fd < 0) {
        std::perror("open");
        return 1;
    }

    std::vector<char> block_buf(kBlockSize, 0);
    BenchMetrics metrics{};
    bool ok = false;

    switch (workload) {
        case Workload::Sequential:
            ok = run_sequential(fd, total_bytes, block_buf, &metrics);
            break;
        case Workload::Random64K:
            ok = run_random64k(fd, total_bytes, seed, block_buf, &metrics);
            break;
        case Workload::Mixed:
            ok = run_mixed(fd, total_bytes, seed, block_buf, &metrics);
            break;
    }

    const int close_rc = ::close(fd);
    if (close_rc != 0) {
        ok = false;
    }

    if (!ok) {
        std::perror("benchmark");
        return 2;
    }

    const double mib = static_cast<double>(metrics.transfer_bytes) / (1024.0 * 1024.0);
    const double throughput = (metrics.elapsed_seconds > 0.0) ? (mib / metrics.elapsed_seconds) : 0.0;

    std::cout << "RESULT"
              << " workload=" << workload_name
              << " elapsed_seconds=" << metrics.elapsed_seconds
              << " transfer_bytes=" << metrics.transfer_bytes
              << " throughput_mib_per_s=" << throughput
              << " checksum=" << metrics.checksum
              << std::endl;

    return 0;
}
