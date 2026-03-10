#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <cerrno>
#include <iostream>
#include <random>
#include <string>
#include <vector>

#include <fcntl.h>
#include <unistd.h>

namespace {

using Clock = std::chrono::steady_clock;

constexpr size_t kDefaultBlockSize = 64 * 1024;
constexpr uint64_t kDefaultPrefillIOSizeBytes = 1024 * 1024;

enum class Workload {
    Sequential,
    Random64K,
    Mixed
};

struct BenchOptions {
    uint64_t fsync_interval_ops = 0;
    bool final_fsync_enabled = true;
    size_t io_size_bytes = kDefaultBlockSize;
    uint32_t mixed_read_pct = 25;
    uint32_t mixed_seq_read_pct = 0;
    uint32_t mixed_hot_write_pct = 50;
    uint64_t mixed_hot_region_bytes = 1024 * 1024;
    uint64_t prefill_fsync_interval_ops = 16384;
    bool prefill_final_fsync_enabled = true;
    uint64_t prefill_io_size_bytes = 0;
    uint64_t duration_seconds = 0;
};

struct LatencyPercentiles {
    double p50_us = 0.0;
    double p95_us = 0.0;
    double p99_us = 0.0;
};

struct BenchMetrics {
    double elapsed_seconds = 0.0;
    double write_stage_seconds = 0.0;
    double read_stage_seconds = 0.0;
    double barrier_seconds = 0.0;
    double close_seconds = 0.0;
    uint64_t transfer_bytes = 0;
    uint64_t logical_write_bytes = 0;
    uint64_t checksum = 0;
    uint64_t write_ops = 0;
    uint64_t read_ops = 0;
    uint64_t fsync_count = 0;
    uint64_t fsync_interval_ops = 0;
    uint32_t final_fsync_enabled = 1;
    uint64_t io_size_bytes = 0;
    uint64_t working_set_bytes = 0;
    uint64_t block_count = 0;
    uint64_t op_count = 0;
    uint32_t mixed_read_pct = 0;
    uint32_t mixed_seq_read_pct = 0;
    uint32_t mixed_hot_write_pct = 0;
    uint64_t mixed_hot_region_bytes = 0;
    uint64_t mixed_hot_block_count = 0;
    uint64_t prefill_fsync_interval_ops = 0;
    uint32_t prefill_final_fsync_enabled = 1;
    uint64_t prefill_io_size_bytes = 0;
    uint64_t duration_limit_seconds = 0;
    double prefill_seconds = 0.0;
    uint64_t seq_read_ops = 0;
    uint64_t rand_read_ops = 0;
    uint64_t hot_write_ops = 0;
    uint64_t cold_write_ops = 0;
    LatencyPercentiles write_latency{};
    LatencyPercentiles read_latency{};
    LatencyPercentiles fsync_latency{};
    std::vector<double> write_latencies_us;
    std::vector<double> read_latencies_us;
    std::vector<double> fsync_latencies_us;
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

bool parse_uint64_arg(const char* raw, uint64_t* out) {
    if (!raw || !out || raw[0] == '\0') {
        return false;
    }
    char* end = nullptr;
    errno = 0;
    const unsigned long long value = std::strtoull(raw, &end, 10);
    if (errno != 0 || !end || *end != '\0') {
        return false;
    }
    *out = static_cast<uint64_t>(value);
    return true;
}

bool parse_percent_arg(const char* raw, uint32_t* out) {
    uint64_t value = 0;
    if (!parse_uint64_arg(raw, &value) || value > 100) {
        return false;
    }
    *out = static_cast<uint32_t>(value);
    return true;
}

void fill_block_pattern_bytes(char* data, size_t bytes, uint64_t seed_tag) {
    uint64_t x = seed_tag * 0x9E3779B185EBCA87ULL + 0xD1B54A32D192ED03ULL;
    for (size_t i = 0; i < bytes; ++i) {
        x ^= (x >> 12);
        x ^= (x << 25);
        x ^= (x >> 27);
        data[i] = static_cast<char>(x & 0xFF);
    }
}

void fill_block_pattern(std::vector<char>& block, uint64_t seed_tag) {
    fill_block_pattern_bytes(block.data(), block.size(), seed_tag);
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

double seconds_between(Clock::time_point start, Clock::time_point end) {
    return std::chrono::duration<double>(end - start).count();
}

double micros_between(Clock::time_point start, Clock::time_point end) {
    return std::chrono::duration<double, std::micro>(end - start).count();
}

double percentile_from_sorted(const std::vector<double>& samples, double percentile) {
    if (samples.empty()) {
        return 0.0;
    }
    const double position = percentile * static_cast<double>(samples.size() - 1) / 100.0;
    const size_t idx = static_cast<size_t>(position);
    return samples[idx];
}

LatencyPercentiles summarize_latencies(const std::vector<double>& samples) {
    if (samples.empty()) {
        return {};
    }
    std::vector<double> sorted = samples;
    std::sort(sorted.begin(), sorted.end());
    LatencyPercentiles stats;
    stats.p50_us = percentile_from_sorted(sorted, 50.0);
    stats.p95_us = percentile_from_sorted(sorted, 95.0);
    stats.p99_us = percentile_from_sorted(sorted, 99.0);
    return stats;
}

void finalize_metrics(BenchMetrics* metrics) {
    if (!metrics) {
        return;
    }
    metrics->write_latency = summarize_latencies(metrics->write_latencies_us);
    metrics->read_latency = summarize_latencies(metrics->read_latencies_us);
    metrics->fsync_latency = summarize_latencies(metrics->fsync_latencies_us);
}

bool timed_write_full(int fd, const char* data, size_t bytes, BenchMetrics* metrics) {
    const auto start = Clock::now();
    const bool ok = write_full(fd, data, bytes);
    const auto end = Clock::now();
    if (!ok || !metrics) {
        return ok;
    }
    metrics->write_stage_seconds += seconds_between(start, end);
    metrics->write_latencies_us.push_back(micros_between(start, end));
    metrics->write_ops += 1;
    metrics->logical_write_bytes += static_cast<uint64_t>(bytes);
    return true;
}

bool timed_read_full(int fd, char* data, size_t bytes, BenchMetrics* metrics) {
    const auto start = Clock::now();
    const bool ok = read_full(fd, data, bytes);
    const auto end = Clock::now();
    if (!ok || !metrics) {
        return ok;
    }
    metrics->read_stage_seconds += seconds_between(start, end);
    metrics->read_latencies_us.push_back(micros_between(start, end));
    metrics->read_ops += 1;
    return true;
}

bool timed_fsync(int fd, BenchMetrics* metrics) {
    const auto start = Clock::now();
    const int rc = ::fsync(fd);
    const auto end = Clock::now();
    if (rc != 0) {
        return false;
    }
    if (metrics) {
        metrics->barrier_seconds += seconds_between(start, end);
        metrics->fsync_latencies_us.push_back(micros_between(start, end));
        metrics->fsync_count += 1;
    }
    return true;
}

bool maybe_run_periodic_fsync(int fd,
                              uint64_t* writes_since_fsync,
                              const BenchOptions& options,
                              BenchMetrics* metrics) {
    if (!writes_since_fsync) {
        return false;
    }
    if (options.fsync_interval_ops == 0 || *writes_since_fsync < options.fsync_interval_ops) {
        return true;
    }
    if (!timed_fsync(fd, metrics)) {
        return false;
    }
    *writes_since_fsync = 0;
    return true;
}

bool flush_remaining_writes(int fd,
                            uint64_t writes_since_fsync,
                            uint64_t total_writes,
                            const BenchOptions& options,
                            BenchMetrics* metrics) {
    if (total_writes == 0) {
        return true;
    }
    if (!options.final_fsync_enabled) {
        return true;
    }
    if (writes_since_fsync == 0 && metrics && metrics->fsync_count > 0) {
        return true;
    }
    return timed_fsync(fd, metrics);
}

uint64_t resolve_prefill_io_size_bytes(size_t logical_block_size,
                                      uint64_t requested_prefill_io_size_bytes,
                                      uint64_t block_count) {
    const uint64_t requested_bytes = requested_prefill_io_size_bytes == 0
        ? std::max<uint64_t>(static_cast<uint64_t>(logical_block_size), kDefaultPrefillIOSizeBytes)
        : requested_prefill_io_size_bytes;
    const uint64_t blocks_per_write = std::max<uint64_t>(1, requested_bytes / static_cast<uint64_t>(logical_block_size));
    const uint64_t clamped_blocks_per_write = std::min<uint64_t>(blocks_per_write, block_count);
    return std::max<uint64_t>(1, clamped_blocks_per_write) * static_cast<uint64_t>(logical_block_size);
}

bool prefill_blocks(int fd,
                   uint64_t block_count,
                   size_t logical_block_size,
                   uint64_t prefill_io_size_bytes,
                   uint64_t prefill_fsync_interval_ops,
                   bool prefill_final_fsync_enabled) {
    const uint64_t resolved_prefill_io_size_bytes =
        resolve_prefill_io_size_bytes(logical_block_size, prefill_io_size_bytes, block_count);
    const uint64_t blocks_per_write =
        std::max<uint64_t>(1, resolved_prefill_io_size_bytes / static_cast<uint64_t>(logical_block_size));
    std::vector<char> prefill_buf(static_cast<size_t>(resolved_prefill_io_size_bytes), 0);
    uint64_t blocks_since_fsync = 0;

    for (uint64_t block = 0; block < block_count;) {
        const uint64_t blocks_this_write = std::min<uint64_t>(blocks_per_write, block_count - block);
        const size_t bytes_this_write = static_cast<size_t>(blocks_this_write * static_cast<uint64_t>(logical_block_size));
        for (uint64_t i = 0; i < blocks_this_write; ++i) {
            fill_block_pattern_bytes(prefill_buf.data() + (i * logical_block_size), logical_block_size, block + i);
        }
        if (!write_full(fd, prefill_buf.data(), bytes_this_write)) {
            return false;
        }
        block += blocks_this_write;
        blocks_since_fsync += blocks_this_write;
        if (prefill_fsync_interval_ops > 0 && blocks_since_fsync >= prefill_fsync_interval_ops) {
            if (::fsync(fd) != 0) {
                return false;
            }
            blocks_since_fsync = 0;
        }
    }
    if (!prefill_final_fsync_enabled) {
        return true;
    }
    if (prefill_fsync_interval_ops > 0 && blocks_since_fsync == 0) {
        return true;
    }
    return ::fsync(fd) == 0;
}

bool run_sequential(int fd,
                    uint64_t total_bytes,
                    const BenchOptions& options,
                    std::vector<char>& block_buf,
                    BenchMetrics* out) {
    if (!out) {
        return false;
    }

    out->fsync_interval_ops = options.fsync_interval_ops;
    out->final_fsync_enabled = options.final_fsync_enabled ? 1U : 0U;
    out->io_size_bytes = static_cast<uint64_t>(block_buf.size());
    out->working_set_bytes = total_bytes;
    out->block_count = (total_bytes + block_buf.size() - 1) / block_buf.size();
    out->op_count = out->block_count;
    const auto t0 = Clock::now();

    uint64_t written = 0;
    uint64_t writes_since_fsync = 0;
    while (written < total_bytes) {
        const size_t chunk = static_cast<size_t>(
            std::min<uint64_t>(total_bytes - written, static_cast<uint64_t>(block_buf.size()))
        );
        fill_block_pattern(block_buf, written / block_buf.size());
        if (!timed_write_full(fd, block_buf.data(), chunk, out)) {
            return false;
        }
        written += static_cast<uint64_t>(chunk);
        writes_since_fsync += 1;
        if (!maybe_run_periodic_fsync(fd, &writes_since_fsync, options, out)) {
            return false;
        }
    }

    if (!flush_remaining_writes(fd, writes_since_fsync, out->write_ops, options, out)) {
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
        if (!timed_read_full(fd, block_buf.data(), chunk, out)) {
            return false;
        }
        checksum += checksum_bytes(block_buf);
        read_total += static_cast<uint64_t>(chunk);
    }

    std::cerr << "PHASE phase=flush_done barrier_seconds=" << out->barrier_seconds
              << " fsync_count=" << out->fsync_count
              << std::endl;
    const auto t1 = Clock::now();
    out->elapsed_seconds = seconds_between(t0, t1);
    out->transfer_bytes = written + read_total;
    out->checksum = checksum;
    return true;
}

bool run_random64k(int fd,
                   uint64_t total_bytes,
                   uint64_t seed,
                   const BenchOptions& options,
                   std::vector<char>& block_buf,
                   BenchMetrics* out) {
    if (!out) {
        return false;
    }

    out->fsync_interval_ops = options.fsync_interval_ops;
    out->final_fsync_enabled = options.final_fsync_enabled ? 1U : 0U;
    out->io_size_bytes = static_cast<uint64_t>(block_buf.size());
    const uint64_t block_count = std::max<uint64_t>(1, (total_bytes + block_buf.size() - 1) / block_buf.size());
    const uint64_t op_count = std::max<uint64_t>(1, total_bytes / block_buf.size());
    out->working_set_bytes = block_count * static_cast<uint64_t>(block_buf.size());
    out->block_count = block_count;
    out->op_count = op_count;

    out->prefill_fsync_interval_ops = options.prefill_fsync_interval_ops;
    out->prefill_final_fsync_enabled = options.prefill_final_fsync_enabled ? 1U : 0U;
    out->prefill_io_size_bytes = resolve_prefill_io_size_bytes(block_buf.size(), options.prefill_io_size_bytes, block_count);
    if (!prefill_blocks(fd, block_count, block_buf.size(), options.prefill_io_size_bytes, options.prefill_fsync_interval_ops, options.prefill_final_fsync_enabled)) {
        return false;
    }

    std::mt19937_64 rng(seed);
    std::uniform_int_distribution<uint64_t> dist(0, block_count - 1);

    uint64_t transfer = 0;
    uint64_t checksum = 0;
    uint64_t writes_since_fsync = 0;

    const auto t0 = Clock::now();
    for (uint64_t op = 0; op < op_count; ++op) {
        const uint64_t block_idx = dist(rng);
        const uint64_t offset = block_idx * static_cast<uint64_t>(block_buf.size());
        if (!seek_to(fd, offset)) {
            return false;
        }

        if ((op & 1ULL) == 0) {
            fill_block_pattern(block_buf, (seed << 32) ^ op ^ block_idx);
            if (!timed_write_full(fd, block_buf.data(), block_buf.size(), out)) {
                return false;
            }
            writes_since_fsync += 1;
            if (!maybe_run_periodic_fsync(fd, &writes_since_fsync, options, out)) {
                return false;
            }
        } else {
            if (!timed_read_full(fd, block_buf.data(), block_buf.size(), out)) {
                return false;
            }
            checksum += checksum_bytes(block_buf);
        }
        transfer += static_cast<uint64_t>(block_buf.size());
    }

    if (!flush_remaining_writes(fd, writes_since_fsync, out->write_ops, options, out)) {
        return false;
    }

    const auto t1 = Clock::now();
    out->elapsed_seconds = seconds_between(t0, t1);
    out->transfer_bytes = transfer;
    out->checksum = checksum;
    return true;
}

bool run_mixed(int fd,
               uint64_t total_bytes,
               uint64_t seed,
               const BenchOptions& options,
               std::vector<char>& block_buf,
               BenchMetrics* out) {
    if (!out) {
        return false;
    }

    out->fsync_interval_ops = options.fsync_interval_ops;
    out->final_fsync_enabled = options.final_fsync_enabled ? 1U : 0U;
    out->io_size_bytes = static_cast<uint64_t>(block_buf.size());
    const uint64_t block_count = std::max<uint64_t>(1, (total_bytes + block_buf.size() - 1) / block_buf.size());
    const uint64_t configured_op_count = std::max<uint64_t>(1, total_bytes / block_buf.size());
    const uint64_t configured_hot_region_bytes = options.mixed_hot_region_bytes == 0
        ? static_cast<uint64_t>(block_buf.size())
        : options.mixed_hot_region_bytes;
    const uint64_t hot_region_bytes = std::min<uint64_t>(block_count * static_cast<uint64_t>(block_buf.size()), configured_hot_region_bytes);
    const uint64_t hot_block_count = std::max<uint64_t>(1, (hot_region_bytes + block_buf.size() - 1) / block_buf.size());

    out->working_set_bytes = block_count * static_cast<uint64_t>(block_buf.size());
    out->block_count = block_count;
    out->op_count = 0;
    out->mixed_read_pct = options.mixed_read_pct;
    out->mixed_seq_read_pct = options.mixed_seq_read_pct;
    out->mixed_hot_write_pct = options.mixed_hot_write_pct;
    out->mixed_hot_region_bytes = hot_region_bytes;
    out->mixed_hot_block_count = hot_block_count;
    out->prefill_fsync_interval_ops = options.prefill_fsync_interval_ops;
    out->duration_limit_seconds = options.duration_seconds;

    const auto prefill_start = Clock::now();
    out->prefill_fsync_interval_ops = options.prefill_fsync_interval_ops;
    out->prefill_final_fsync_enabled = options.prefill_final_fsync_enabled ? 1U : 0U;
    out->prefill_io_size_bytes = resolve_prefill_io_size_bytes(block_buf.size(), options.prefill_io_size_bytes, block_count);
    if (!prefill_blocks(fd, block_count, block_buf.size(), options.prefill_io_size_bytes, options.prefill_fsync_interval_ops, options.prefill_final_fsync_enabled)) {
        return false;
    }
    out->prefill_seconds = seconds_between(prefill_start, Clock::now());
    std::cerr << "PHASE phase=prefill_done prefill_seconds=" << out->prefill_seconds
              << " working_set_bytes=" << out->working_set_bytes
              << " prefill_fsync_interval_ops=" << out->prefill_fsync_interval_ops
              << " prefill_final_fsync_enabled=" << out->prefill_final_fsync_enabled
              << " prefill_io_size_bytes=" << out->prefill_io_size_bytes
              << std::endl;

    std::mt19937_64 rng(seed);
    std::uniform_int_distribution<uint64_t> global_block_dist(0, block_count - 1);
    std::uniform_int_distribution<uint64_t> hot_block_dist(0, hot_block_count - 1);
    std::uniform_int_distribution<uint32_t> percent_dist(0, 99);

    auto draw_percent = [&](uint32_t pct) -> bool {
        return pct >= 100U || (pct > 0U && percent_dist(rng) < pct);
    };

    uint64_t transfer = 0;
    uint64_t checksum = 0;
    uint64_t seq_read_cursor = 0;
    uint64_t writes_since_fsync = 0;
    uint64_t completed_ops = 0;

    const auto t0 = Clock::now();
    while (true) {
        if (options.duration_seconds > 0) {
            if (completed_ops > 0 &&
                seconds_between(t0, Clock::now()) >= static_cast<double>(options.duration_seconds)) {
                break;
            }
        } else if (completed_ops >= configured_op_count) {
            break;
        }

        const bool is_read = draw_percent(options.mixed_read_pct);
        uint64_t block_idx = 0;

        bool used_seq_read = false;
        bool used_hot_write = false;
        if (is_read) {
            if (draw_percent(options.mixed_seq_read_pct)) {
                block_idx = seq_read_cursor;
                seq_read_cursor = (seq_read_cursor + 1) % block_count;
                used_seq_read = true;
            } else {
                block_idx = global_block_dist(rng);
            }
        } else if (draw_percent(options.mixed_hot_write_pct)) {
            block_idx = hot_block_dist(rng);
            used_hot_write = true;
        } else {
            block_idx = global_block_dist(rng);
        }

        const uint64_t offset = block_idx * static_cast<uint64_t>(block_buf.size());
        if (!seek_to(fd, offset)) {
            return false;
        }

        if (is_read) {
            if (!timed_read_full(fd, block_buf.data(), block_buf.size(), out)) {
                return false;
            }
            if (used_seq_read) {
                out->seq_read_ops += 1;
            } else {
                out->rand_read_ops += 1;
            }
            checksum += checksum_bytes(block_buf);
        } else {
            if (used_hot_write) {
                out->hot_write_ops += 1;
            } else {
                out->cold_write_ops += 1;
            }
            fill_block_pattern(block_buf, (seed << 24) ^ completed_ops ^ (block_idx * 1315423911ULL));
            if (!timed_write_full(fd, block_buf.data(), block_buf.size(), out)) {
                return false;
            }
            writes_since_fsync += 1;
            if (!maybe_run_periodic_fsync(fd, &writes_since_fsync, options, out)) {
                return false;
            }
        }

        transfer += static_cast<uint64_t>(block_buf.size());
        completed_ops += 1;
    }

    out->op_count = completed_ops;
    std::cerr << "PHASE phase=steady_state_done duration_limit_seconds=" << out->duration_limit_seconds
              << " completed_op_count=" << out->op_count
              << " write_ops=" << out->write_ops
              << " read_ops=" << out->read_ops
              << " barrier_seconds=" << out->barrier_seconds
              << std::endl;

    if (!flush_remaining_writes(fd, writes_since_fsync, out->write_ops, options, out)) {
        return false;
    }

    const auto t1 = Clock::now();
    out->elapsed_seconds = seconds_between(t0, t1);
    out->transfer_bytes = transfer;
    out->checksum = checksum;
    return true;
}

bool parse_options(int start_index, int argc, char** argv, BenchOptions* options) {
    if (!options) {
        return false;
    }
    for (int i = start_index; i < argc; ++i) {
        const std::string arg = argv[i];
        if (arg == "--fsync-interval-ops") {
            if (i + 1 >= argc || !parse_uint64_arg(argv[i + 1], &options->fsync_interval_ops)) {
                std::cerr << "Error: --fsync-interval-ops requires an unsigned integer value" << std::endl;
                return false;
            }
            ++i;
            continue;
        }
        if (arg == "--io-size-bytes") {
            uint64_t io_size_bytes = 0;
            if (i + 1 >= argc || !parse_uint64_arg(argv[i + 1], &io_size_bytes) || io_size_bytes == 0) {
                std::cerr << "Error: --io-size-bytes requires a positive integer value" << std::endl;
                return false;
            }
            options->io_size_bytes = static_cast<size_t>(io_size_bytes);
            ++i;
            continue;
        }
        if (arg == "--mixed-read-pct") {
            if (i + 1 >= argc || !parse_percent_arg(argv[i + 1], &options->mixed_read_pct)) {
                std::cerr << "Error: --mixed-read-pct requires a value in [0,100]" << std::endl;
                return false;
            }
            ++i;
            continue;
        }
        if (arg == "--mixed-seq-read-pct") {
            if (i + 1 >= argc || !parse_percent_arg(argv[i + 1], &options->mixed_seq_read_pct)) {
                std::cerr << "Error: --mixed-seq-read-pct requires a value in [0,100]" << std::endl;
                return false;
            }
            ++i;
            continue;
        }
        if (arg == "--mixed-hot-write-pct") {
            if (i + 1 >= argc || !parse_percent_arg(argv[i + 1], &options->mixed_hot_write_pct)) {
                std::cerr << "Error: --mixed-hot-write-pct requires a value in [0,100]" << std::endl;
                return false;
            }
            ++i;
            continue;
        }
        if (arg == "--mixed-hot-region-bytes") {
            if (i + 1 >= argc || !parse_uint64_arg(argv[i + 1], &options->mixed_hot_region_bytes)) {
                std::cerr << "Error: --mixed-hot-region-bytes requires an unsigned integer value" << std::endl;
                return false;
            }
            ++i;
            continue;
        }
        if (arg == "--prefill-fsync-interval-ops") {
            if (i + 1 >= argc || !parse_uint64_arg(argv[i + 1], &options->prefill_fsync_interval_ops)) {
                std::cerr << "Error: --prefill-fsync-interval-ops requires an unsigned integer value" << std::endl;
                return false;
            }
            ++i;
            continue;
        }
        if (arg == "--prefill-io-size-bytes") {
            if (i + 1 >= argc || !parse_uint64_arg(argv[i + 1], &options->prefill_io_size_bytes)) {
                std::cerr << "Error: --prefill-io-size-bytes requires an unsigned integer value" << std::endl;
                return false;
            }
            ++i;
            continue;
        }
        if (arg == "--skip-prefill-final-fsync") {
            options->prefill_final_fsync_enabled = false;
            continue;
        }
        if (arg == "--duration-seconds") {
            if (i + 1 >= argc || !parse_uint64_arg(argv[i + 1], &options->duration_seconds)) {
                std::cerr << "Error: --duration-seconds requires an unsigned integer value" << std::endl;
                return false;
            }
            ++i;
            continue;
        }
        if (arg == "--skip-final-fsync") {
            options->final_fsync_enabled = false;
            continue;
        }
        std::cerr << "Error: unknown option: " << arg << std::endl;
        return false;
    }
    return true;
}

void print_usage(const char* prog) {
    std::cerr << "Usage: " << prog
              << " <file_path> <sequential|random64k|mixed> <total_bytes> [seed]"
              << " [--fsync-interval-ops N] [--io-size-bytes N]"
              << " [--mixed-read-pct N] [--mixed-seq-read-pct N]"
              << " [--mixed-hot-write-pct N] [--mixed-hot-region-bytes N]"
              << " [--prefill-fsync-interval-ops N] [--prefill-io-size-bytes N]"
              << " [--skip-prefill-final-fsync] [--duration-seconds N] [--skip-final-fsync]"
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
    int option_start = 4;
    uint64_t seed = 0x12345678ULL;
    if (argc >= 5 && argv[4][0] != '-') {
        seed = static_cast<uint64_t>(std::strtoull(argv[4], nullptr, 10));
        option_start = 5;
    }

    if (total_bytes == 0) {
        std::cerr << "Error: total_bytes must be > 0" << std::endl;
        return 1;
    }

    BenchOptions options{};
    if (!parse_options(option_start, argc, argv, &options)) {
        print_usage(argv[0]);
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

    if (options.io_size_bytes == 0) {
        std::cerr << "Error: io_size_bytes must be > 0" << std::endl;
        return 1;
    }

    std::vector<char> block_buf(options.io_size_bytes, 0);
    BenchMetrics metrics{};
    bool ok = false;
    metrics.final_fsync_enabled = options.final_fsync_enabled ? 1U : 0U;

    switch (workload) {
        case Workload::Sequential:
            ok = run_sequential(fd, total_bytes, options, block_buf, &metrics);
            break;
        case Workload::Random64K:
            ok = run_random64k(fd, total_bytes, seed, options, block_buf, &metrics);
            break;
        case Workload::Mixed:
            ok = run_mixed(fd, total_bytes, seed, options, block_buf, &metrics);
            break;
    }

    const auto close_start = Clock::now();
    const int close_rc = ::close(fd);
    const auto close_end = Clock::now();
    metrics.close_seconds = seconds_between(close_start, close_end);
    metrics.elapsed_seconds += metrics.close_seconds;

    if (close_rc != 0) {
        ok = false;
    }

    if (!ok) {
        std::perror("benchmark");
        return 2;
    }

    finalize_metrics(&metrics);

    const double transfer_mib = static_cast<double>(metrics.transfer_bytes) / (1024.0 * 1024.0);
    const double logical_write_mib = static_cast<double>(metrics.logical_write_bytes) / (1024.0 * 1024.0);
    const double throughput = (metrics.elapsed_seconds > 0.0) ? (transfer_mib / metrics.elapsed_seconds) : 0.0;
    const double application_write_throughput =
        (metrics.elapsed_seconds > 0.0) ? (logical_write_mib / metrics.elapsed_seconds) : 0.0;
    const double write_stage_throughput =
        (metrics.write_stage_seconds > 0.0) ? (logical_write_mib / metrics.write_stage_seconds) : 0.0;
    const double close_us = metrics.close_seconds * 1000.0 * 1000.0;
    const double close_p50_us = close_us;
    const double close_p95_us = close_us;
    const double close_p99_us = close_us;

    std::cout << "RESULT"
              << " workload=" << workload_name
              << " elapsed_seconds=" << metrics.elapsed_seconds
              << " transfer_bytes=" << metrics.transfer_bytes
              << " logical_write_bytes=" << metrics.logical_write_bytes
              << " throughput_mib_per_s=" << throughput
              << " application_write_throughput_mib_per_s=" << application_write_throughput
              << " write_stage_throughput_mib_per_s=" << write_stage_throughput
              << " checksum=" << metrics.checksum
              << " write_seconds=" << metrics.write_stage_seconds
              << " write_stage_seconds=" << metrics.write_stage_seconds
              << " read_seconds=" << metrics.read_stage_seconds
              << " read_stage_seconds=" << metrics.read_stage_seconds
              << " barrier_seconds=" << metrics.barrier_seconds
              << " close_seconds=" << metrics.close_seconds
              << " close_us=" << close_us
              << " close_p50_us=" << close_p50_us
              << " close_p95_us=" << close_p95_us
              << " close_p99_us=" << close_p99_us
              << " write_ops=" << metrics.write_ops
              << " read_ops=" << metrics.read_ops
              << " fsync_count=" << metrics.fsync_count
              << " fsync_interval_ops=" << metrics.fsync_interval_ops
              << " final_fsync_enabled=" << metrics.final_fsync_enabled
              << " io_size_bytes=" << metrics.io_size_bytes
              << " working_set_bytes=" << metrics.working_set_bytes
              << " block_count=" << metrics.block_count
              << " op_count=" << metrics.op_count
              << " mixed_read_pct=" << metrics.mixed_read_pct
              << " mixed_seq_read_pct=" << metrics.mixed_seq_read_pct
              << " mixed_hot_write_pct=" << metrics.mixed_hot_write_pct
              << " mixed_hot_region_bytes=" << metrics.mixed_hot_region_bytes
              << " mixed_hot_block_count=" << metrics.mixed_hot_block_count
              << " prefill_fsync_interval_ops=" << metrics.prefill_fsync_interval_ops
              << " prefill_final_fsync_enabled=" << metrics.prefill_final_fsync_enabled
              << " prefill_io_size_bytes=" << metrics.prefill_io_size_bytes
              << " duration_limit_seconds=" << metrics.duration_limit_seconds
              << " steady_state_seconds=" << (metrics.elapsed_seconds - metrics.close_seconds)
              << " prefill_seconds=" << metrics.prefill_seconds
              << " completed_op_count=" << metrics.op_count
              << " seq_read_ops=" << metrics.seq_read_ops
              << " rand_read_ops=" << metrics.rand_read_ops
              << " hot_write_ops=" << metrics.hot_write_ops
              << " cold_write_ops=" << metrics.cold_write_ops
              << " termination_reason=" << (metrics.duration_limit_seconds > 0 ? "duration_limit" : "operation_budget")
              << " write_p50_us=" << metrics.write_latency.p50_us
              << " write_p95_us=" << metrics.write_latency.p95_us
              << " write_p99_us=" << metrics.write_latency.p99_us
              << " read_p50_us=" << metrics.read_latency.p50_us
              << " read_p95_us=" << metrics.read_latency.p95_us
              << " read_p99_us=" << metrics.read_latency.p99_us
              << " fsync_p50_us=" << metrics.fsync_latency.p50_us
              << " fsync_p95_us=" << metrics.fsync_latency.p95_us
              << " fsync_p99_us=" << metrics.fsync_latency.p99_us
              << std::endl;

    return 0;
}
