#include <algorithm>
#include <atomic>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <cerrno>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <random>
#include <sstream>
#include <string>
#include <thread>
#include <vector>

#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>

namespace {

using Clock = std::chrono::steady_clock;

constexpr size_t kDefaultBlockSize = 64 * 1024;
constexpr uint64_t kDefaultPrefillIOSizeBytes = 1024 * 1024;
constexpr uint64_t kMixedReadVerifySampleStride = 64;
constexpr uint64_t kW2HotRegionBytes = 1024 * 1024;
constexpr uint64_t kW2DefaultFsyncIntervalOps = 1000;
constexpr uint64_t kW2OffsetAlignmentBytes = 64;

enum class Workload {
    Sequential,
    Random64K,
    W2SmallRandomSeek,
    Mixed,
    W3CfitsioTrace
};

class BenchRuntimeTelemetry;
class BenchThroughputSampler;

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
    std::string trace_path;
    std::string golden_path;
    std::string telemetry_events_path;
    uint64_t telemetry_window_ops = 256;
    std::string throughput_csv_path;
    uint64_t throughput_sample_interval_ms = 1000;
    uint64_t throughput_start_epoch_sec = 0;
    std::string throughput_run_id;
    std::string throughput_source_round = "single_run";
    std::string throughput_source_log;
    uint64_t op_sleep_us = 0;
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
    std::string mixed_read_verify_status = "disabled";
    uint32_t mixed_read_verify_ok = 0;
    uint64_t mixed_read_verify_sample_stride = 0;
    uint64_t mixed_read_verify_samples = 0;
    uint64_t mixed_read_verify_mismatches = 0;
    uint64_t mixed_read_verify_expected_tag_bytes = 0;
    uint64_t mixed_read_verify_failed_block = 0;
    uint64_t mixed_read_verify_failed_expected_tag = 0;
    uint64_t prefill_fsync_interval_ops = 0;
    uint32_t prefill_final_fsync_enabled = 1;
    uint64_t prefill_io_size_bytes = 0;
    uint64_t duration_limit_seconds = 0;
    double prefill_seconds = 0.0;
    uint64_t seq_read_ops = 0;
    uint64_t rand_read_ops = 0;
    uint64_t hot_write_ops = 0;
    uint64_t cold_write_ops = 0;
    std::string trace_replay_status = "disabled";
    std::string trace_path;
    std::string golden_path;
    uint64_t trace_ops_total = 0;
    uint64_t trace_ops_replayed = 0;
    uint64_t trace_bytes_replayed = 0;
    uint64_t golden_bytes = 0;
    uint32_t trace_consistency_ok = 0;
    uint32_t golden_verify_ok = 0;
    LatencyPercentiles write_latency{};
    LatencyPercentiles read_latency{};
    LatencyPercentiles fsync_latency{};
    std::vector<double> write_latencies_us;
    std::vector<double> read_latencies_us;
    std::vector<double> fsync_latencies_us;
    BenchRuntimeTelemetry* runtime_telemetry = nullptr;
    BenchThroughputSampler* throughput_sampler = nullptr;
};

struct TraceOp {
    enum class Type {
        Write,
        Read,
        Fsync,
    };

    Type type = Type::Fsync;
    uint64_t offset = 0;
    uint64_t size_bytes = 0;
    uint64_t seed = 0;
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
    if (name == "w2_small_random_seek") {
        *out = Workload::W2SmallRandomSeek;
        return true;
    }
    if (name == "mixed") {
        *out = Workload::Mixed;
        return true;
    }
    if (name == "w3_cfitsio_trace") {
        *out = Workload::W3CfitsioTrace;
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

std::string trim_copy(const std::string& input) {
    const size_t start = input.find_first_not_of(" \t\r\n");
    if (start == std::string::npos) {
        return std::string();
    }
    const size_t end = input.find_last_not_of(" \t\r\n");
    return input.substr(start, end - start + 1);
}

uint64_t monotonic_timestamp_ns() {
    return static_cast<uint64_t>(
        std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now().time_since_epoch()).count());
}

double system_epoch_seconds() {
    return std::chrono::duration<double>(
        std::chrono::system_clock::now().time_since_epoch()).count();
}

std::string json_escape(const std::string& value) {
    std::string escaped;
    escaped.reserve(value.size() + 8);
    for (unsigned char ch : value) {
        switch (ch) {
            case '"':
                escaped += "\\\"";
                break;
            case '\\':
                escaped += "\\\\";
                break;
            case '\b':
                escaped += "\\b";
                break;
            case '\f':
                escaped += "\\f";
                break;
            case '\n':
                escaped += "\\n";
                break;
            case '\r':
                escaped += "\\r";
                break;
            case '\t':
                escaped += "\\t";
                break;
            default:
                if (ch < 0x20) {
                    constexpr char kHexDigits[] = "0123456789abcdef";
                    escaped += "\\u00";
                    escaped += kHexDigits[(ch >> 4) & 0x0f];
                    escaped += kHexDigits[ch & 0x0f];
                } else {
                    escaped += static_cast<char>(ch);
                }
                break;
        }
    }
    return escaped;
}

std::string strip_comment(const std::string& input) {
    const size_t pos = input.find('#');
    if (pos == std::string::npos) {
        return input;
    }
    return input.substr(0, pos);
}

bool parse_trace_op(const std::string& line, TraceOp* out) {
    if (!out) {
        return false;
    }

    std::istringstream iss(line);
    std::string opcode;
    if (!(iss >> opcode)) {
        return false;
    }

    if (opcode == "FSYNC") {
        std::string extra;
        if (iss >> extra) {
            return false;
        }
        out->type = TraceOp::Type::Fsync;
        out->offset = 0;
        out->size_bytes = 0;
        out->seed = 0;
        return true;
    }

    uint64_t offset = 0;
    uint64_t size_bytes = 0;
    uint64_t seed = 0;
    std::string extra;
    if (!(iss >> offset >> size_bytes >> seed) || (iss >> extra)) {
        return false;
    }
    if (size_bytes == 0) {
        return false;
    }

    out->type = (opcode == "WRITE") ? TraceOp::Type::Write : TraceOp::Type::Read;
    if (opcode != "WRITE" && opcode != "READ") {
        return false;
    }
    out->offset = offset;
    out->size_bytes = size_bytes;
    out->seed = seed;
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

uint64_t checksum_bytes(const char* data, size_t bytes) {
    uint64_t sum = 0;
    for (size_t idx = 0; idx < bytes; ++idx) {
        sum += static_cast<uint64_t>(static_cast<unsigned char>(data[idx]));
    }
    return sum;
}

uint64_t w2_small_random_seek_write_size(std::mt19937_64& rng, size_t max_size_bytes) {
    struct Candidate {
        uint64_t size_bytes;
        uint32_t cumulative_pct;
    };
    static constexpr Candidate candidates[] = {
        {64, 40},
        {512, 70},
        {4 * 1024, 90},
        {16 * 1024, 100},
    };
    const uint64_t bounded_max = std::max<uint64_t>(1, static_cast<uint64_t>(max_size_bytes));
    std::uniform_int_distribution<uint32_t> percent_dist(0, 99);
    const uint32_t roll = percent_dist(rng);
    for (const auto& candidate : candidates) {
        if (roll < candidate.cumulative_pct) {
            return std::max<uint64_t>(1, std::min<uint64_t>(candidate.size_bytes, bounded_max));
        }
    }
    return std::max<uint64_t>(1, std::min<uint64_t>(candidates[3].size_bytes, bounded_max));
}

uint64_t random_aligned_offset(std::mt19937_64& rng,
                               uint64_t region_bytes,
                               uint64_t io_bytes,
                               uint64_t alignment_bytes) {
    const uint64_t bounded_alignment = std::max<uint64_t>(1, alignment_bytes);
    if (region_bytes <= io_bytes) {
        return 0;
    }
    const uint64_t max_offset = region_bytes - io_bytes;
    const uint64_t slot_count = (max_offset / bounded_alignment) + 1;
    std::uniform_int_distribution<uint64_t> slot_dist(0, slot_count - 1);
    return slot_dist(rng) * bounded_alignment;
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

class BenchRuntimeTelemetry {
public:
    bool open(const std::string& path, const std::string& workload, uint64_t window_ops) {
        if (path.empty()) {
            return true;
        }
        stream_.open(path, std::ios::out | std::ios::trunc);
        if (!stream_.is_open()) {
            return false;
        }
        workload_name_ = workload;
        window_ops_ = std::max<uint64_t>(1, window_ops);
        return true;
    }

    bool enabled() const {
        return stream_.is_open();
    }

    void phase_start(const std::string& phase, const BenchMetrics& metrics) {
        if (!enabled()) {
            return;
        }
        current_phase_ = phase;
        emit_basic_event("phase_start", phase, metrics);
    }

    void phase_end(const std::string& phase, const BenchMetrics& metrics) {
        if (!enabled()) {
            return;
        }
        flush_window(metrics, "phase_end");
        emit_basic_event("phase_end", phase, metrics);
    }

    void barrier_start(const std::string& reason, const BenchMetrics& metrics) {
        if (!enabled()) {
            return;
        }
        emit_basic_event("barrier_start", current_phase_, metrics, reason.c_str());
    }

    void barrier_end(const std::string& reason, const BenchMetrics& metrics, double duration_us) {
        if (!enabled()) {
            return;
        }
        flush_window(metrics, "barrier_end");
        stream_ << "{\"ts_monotonic_ns\":" << monotonic_timestamp_ns()
                << ",\"event\":\"barrier_end\""
                << ",\"workload\":\"" << json_escape(workload_name_) << "\""
                << ",\"phase\":\"" << json_escape(current_phase_) << "\""
                << ",\"reason\":\"" << json_escape(reason) << "\""
                << ",\"completed_ops\":" << completed_ops(metrics)
                << ",\"write_ops\":" << metrics.write_ops
                << ",\"read_ops\":" << metrics.read_ops
                << ",\"fsync_count\":" << metrics.fsync_count
                << ",\"transfer_bytes\":" << observed_transfer_bytes_
                << ",\"logical_write_bytes\":" << observed_logical_write_bytes_
                << ",\"duration_us\":" << duration_us
                << "}\n";
        stream_.flush();
    }

    void record_write(uint64_t bytes, double duration_us, const BenchMetrics& metrics) {
        if (!enabled()) {
            return;
        }
        observed_transfer_bytes_ += bytes;
        observed_logical_write_bytes_ += bytes;
        window_write_latencies_us_.push_back(duration_us);
        maybe_emit_window(metrics);
    }

    void record_read(uint64_t bytes, double duration_us, const BenchMetrics& metrics) {
        if (!enabled()) {
            return;
        }
        observed_transfer_bytes_ += bytes;
        window_read_latencies_us_.push_back(duration_us);
        maybe_emit_window(metrics);
    }

    void record_fsync(double duration_us, const BenchMetrics& metrics) {
        if (!enabled()) {
            return;
        }
        window_fsync_latencies_us_.push_back(duration_us);
        maybe_emit_window(metrics);
    }

    void emit_result(const BenchMetrics& metrics, const std::string& status) {
        if (!enabled()) {
            return;
        }
        flush_window(metrics, "result");
        stream_ << "{\"ts_monotonic_ns\":" << monotonic_timestamp_ns()
                << ",\"event\":\"result\""
                << ",\"workload\":\"" << json_escape(workload_name_) << "\""
                << ",\"phase\":\"" << json_escape(current_phase_) << "\""
                << ",\"status\":\"" << json_escape(status) << "\""
                << ",\"completed_ops\":" << completed_ops(metrics)
                << ",\"write_ops\":" << metrics.write_ops
                << ",\"read_ops\":" << metrics.read_ops
                << ",\"fsync_count\":" << metrics.fsync_count
                << ",\"transfer_bytes\":" << observed_transfer_bytes_
                << ",\"logical_write_bytes\":" << observed_logical_write_bytes_
                << "}\n";
        stream_.flush();
    }

private:
    uint64_t completed_ops(const BenchMetrics& metrics) const {
        return metrics.write_ops + metrics.read_ops;
    }

    void maybe_emit_window(const BenchMetrics& metrics) {
        const uint64_t current_completed_ops = completed_ops(metrics);
        if (current_completed_ops == 0) {
            return;
        }
        if (current_completed_ops - last_window_completed_ops_ < window_ops_) {
            return;
        }
        flush_window(metrics, "window_ops");
    }

    void flush_window(const BenchMetrics& metrics, const char* trigger) {
        if (!enabled()) {
            return;
        }
        if (window_write_latencies_us_.empty() &&
            window_read_latencies_us_.empty() &&
            window_fsync_latencies_us_.empty()) {
            return;
        }
        const LatencyPercentiles write_stats = summarize_latencies(window_write_latencies_us_);
        const LatencyPercentiles read_stats = summarize_latencies(window_read_latencies_us_);
        const LatencyPercentiles fsync_stats = summarize_latencies(window_fsync_latencies_us_);
        stream_ << "{\"ts_monotonic_ns\":" << monotonic_timestamp_ns()
                << ",\"event\":\"window\""
                << ",\"workload\":\"" << json_escape(workload_name_) << "\""
                << ",\"phase\":\"" << json_escape(current_phase_) << "\""
                << ",\"window_trigger\":\"" << json_escape(trigger) << "\""
                << ",\"completed_ops\":" << completed_ops(metrics)
                << ",\"write_ops\":" << metrics.write_ops
                << ",\"read_ops\":" << metrics.read_ops
                << ",\"fsync_count\":" << metrics.fsync_count
                << ",\"transfer_bytes\":" << observed_transfer_bytes_
                << ",\"logical_write_bytes\":" << observed_logical_write_bytes_
                << ",\"window_sample_ops\":"
                << (window_write_latencies_us_.size() + window_read_latencies_us_.size())
                << ",\"write_p95_us\":" << write_stats.p95_us
                << ",\"write_p99_us\":" << write_stats.p99_us
                << ",\"read_p95_us\":" << read_stats.p95_us
                << ",\"read_p99_us\":" << read_stats.p99_us
                << ",\"fsync_p95_us\":" << fsync_stats.p95_us
                << ",\"fsync_p99_us\":" << fsync_stats.p99_us
                << "}\n";
        stream_.flush();
        last_window_completed_ops_ = completed_ops(metrics);
        window_write_latencies_us_.clear();
        window_read_latencies_us_.clear();
        window_fsync_latencies_us_.clear();
    }

    void emit_basic_event(const char* event,
                          const std::string& phase,
                          const BenchMetrics& metrics,
                          const char* reason = nullptr) {
        stream_ << "{\"ts_monotonic_ns\":" << monotonic_timestamp_ns()
                << ",\"event\":\"" << event << "\""
                << ",\"workload\":\"" << json_escape(workload_name_) << "\""
                << ",\"phase\":\"" << json_escape(phase) << "\""
                << ",\"completed_ops\":" << completed_ops(metrics)
                << ",\"write_ops\":" << metrics.write_ops
                << ",\"read_ops\":" << metrics.read_ops
                << ",\"fsync_count\":" << metrics.fsync_count
                << ",\"transfer_bytes\":" << observed_transfer_bytes_
                << ",\"logical_write_bytes\":" << observed_logical_write_bytes_;
        if (reason != nullptr && reason[0] != '\0') {
            stream_ << ",\"reason\":\"" << json_escape(reason) << "\"";
        }
        stream_ << "}\n";
        stream_.flush();
    }

    std::ofstream stream_;
    std::string workload_name_;
    std::string current_phase_ = "startup";
    uint64_t window_ops_ = 256;
    uint64_t last_window_completed_ops_ = 0;
    uint64_t observed_transfer_bytes_ = 0;
    uint64_t observed_logical_write_bytes_ = 0;
    std::vector<double> window_write_latencies_us_;
    std::vector<double> window_read_latencies_us_;
    std::vector<double> window_fsync_latencies_us_;
};

class BenchThroughputSampler {
public:
    bool open(const BenchOptions& options, const std::string& workload) {
        if (options.throughput_csv_path.empty()) {
            return true;
        }
        stream_.open(options.throughput_csv_path, std::ios::out | std::ios::trunc);
        if (!stream_.is_open()) {
            return false;
        }
        enabled_ = true;
        workload_ = workload;
        run_id_ = options.throughput_run_id;
        source_round_ = options.throughput_source_round.empty() ? "single_run" : options.throughput_source_round;
        source_log_ = options.throughput_source_log;
        interval_ms_ = std::max<uint64_t>(1, options.throughput_sample_interval_ms);
        configured_start_epoch_sec_ = options.throughput_start_epoch_sec;
        stream_ << "run_id,bucket_start_sec,bucket_end_sec,bucket_mid_sec,elapsed_hours,workload,"
                << "completed_mib,throughput_mib_per_s,source_round,source_log\n";
        stream_.flush();
        return true;
    }

    bool enabled() const {
        return enabled_;
    }

    void start() {
        if (!enabled() || running_.load(std::memory_order_acquire)) {
            return;
        }
        const double now = system_epoch_seconds();
        zero_epoch_sec_ = configured_start_epoch_sec_ > 0
            ? static_cast<double>(configured_start_epoch_sec_)
            : now;
        last_sample_epoch_sec_ = now;
        last_completed_bytes_ = completed_bytes_.load(std::memory_order_relaxed);
        running_.store(true, std::memory_order_release);
        worker_ = std::thread([this]() { this->run_loop(); });
    }

    void stop() {
        if (!enabled()) {
            return;
        }
        if (running_.exchange(false, std::memory_order_acq_rel)) {
            if (worker_.joinable()) {
                worker_.join();
            }
            emit_sample(system_epoch_seconds());
        }
        stream_.flush();
    }

    void add_completed_bytes(uint64_t bytes) {
        if (!enabled()) {
            return;
        }
        completed_bytes_.fetch_add(bytes, std::memory_order_relaxed);
    }

private:
    void run_loop() {
        const auto interval = std::chrono::milliseconds(interval_ms_);
        while (running_.load(std::memory_order_acquire)) {
            std::this_thread::sleep_for(interval);
            emit_sample(system_epoch_seconds());
        }
    }

    void emit_sample(double now_epoch_sec) {
        if (!enabled() || now_epoch_sec <= last_sample_epoch_sec_) {
            return;
        }
        const uint64_t completed = completed_bytes_.load(std::memory_order_relaxed);
        const uint64_t delta = completed >= last_completed_bytes_
            ? completed - last_completed_bytes_
            : 0;
        const double bucket_start_sec = last_sample_epoch_sec_ - zero_epoch_sec_;
        const double bucket_end_sec = now_epoch_sec - zero_epoch_sec_;
        const double bucket_mid_sec = (bucket_start_sec + bucket_end_sec) / 2.0;
        const double duration_sec = bucket_end_sec - bucket_start_sec;
        const double completed_mib = static_cast<double>(delta) / (1024.0 * 1024.0);
        const double throughput_mib_per_s = duration_sec > 0.0 ? completed_mib / duration_sec : 0.0;
        const double elapsed_hours = bucket_mid_sec / 3600.0;

        stream_ << run_id_ << ","
                << std::fixed << std::setprecision(6)
                << bucket_start_sec << ","
                << bucket_end_sec << ","
                << bucket_mid_sec << ","
                << elapsed_hours << ","
                << workload_ << ","
                << completed_mib << ","
                << throughput_mib_per_s << ","
                << source_round_ << ","
                << source_log_
                << "\n";
        stream_.flush();
        last_sample_epoch_sec_ = now_epoch_sec;
        last_completed_bytes_ = completed;
    }

    bool enabled_ = false;
    std::ofstream stream_;
    std::string workload_;
    std::string run_id_;
    std::string source_round_;
    std::string source_log_;
    uint64_t interval_ms_ = 1000;
    uint64_t configured_start_epoch_sec_ = 0;
    double zero_epoch_sec_ = 0.0;
    double last_sample_epoch_sec_ = 0.0;
    uint64_t last_completed_bytes_ = 0;
    std::atomic<uint64_t> completed_bytes_{0};
    std::atomic<bool> running_{false};
    std::thread worker_;
};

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
    if (metrics->runtime_telemetry != nullptr) {
        metrics->runtime_telemetry->record_write(static_cast<uint64_t>(bytes), micros_between(start, end), *metrics);
    }
    if (metrics->throughput_sampler != nullptr) {
        metrics->throughput_sampler->add_completed_bytes(static_cast<uint64_t>(bytes));
    }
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
    if (metrics->runtime_telemetry != nullptr) {
        metrics->runtime_telemetry->record_read(static_cast<uint64_t>(bytes), micros_between(start, end), *metrics);
    }
    if (metrics->throughput_sampler != nullptr) {
        metrics->throughput_sampler->add_completed_bytes(static_cast<uint64_t>(bytes));
    }
    return true;
}

bool timed_fsync(int fd, BenchMetrics* metrics, const char* reason = "fsync") {
    if (metrics && metrics->runtime_telemetry != nullptr) {
        metrics->runtime_telemetry->barrier_start(reason ? reason : "fsync", *metrics);
    }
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
        if (metrics->runtime_telemetry != nullptr) {
            metrics->runtime_telemetry->record_fsync(micros_between(start, end), *metrics);
            metrics->runtime_telemetry->barrier_end(reason ? reason : "fsync", *metrics, micros_between(start, end));
        }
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
    if (!timed_fsync(fd, metrics, "periodic_fsync")) {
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
    return timed_fsync(fd, metrics, "final_fsync");
}

void telemetry_phase_start(BenchMetrics* metrics, const char* phase) {
    if (!metrics || !metrics->runtime_telemetry || !phase) {
        return;
    }
    metrics->runtime_telemetry->phase_start(phase, *metrics);
}

void telemetry_phase_end(BenchMetrics* metrics, const char* phase) {
    if (!metrics || !metrics->runtime_telemetry || !phase) {
        return;
    }
    metrics->runtime_telemetry->phase_end(phase, *metrics);
}

void set_trace_replay_failure(BenchMetrics* metrics, const std::string& status) {
    if (!metrics) {
        return;
    }
    metrics->trace_replay_status = status;
}

void set_mixed_read_verify_failure(BenchMetrics* metrics,
                                   const std::string& status,
                                   uint64_t failed_block,
                                   uint64_t expected_tag) {
    if (!metrics) {
        return;
    }
    metrics->mixed_read_verify_ok = 0U;
    metrics->mixed_read_verify_status = status;
    metrics->mixed_read_verify_mismatches += 1;
    metrics->mixed_read_verify_failed_block = failed_block;
    metrics->mixed_read_verify_failed_expected_tag = expected_tag;
}

void log_mixed_failure(const BenchMetrics& metrics,
                       const char* stage,
                       uint64_t completed_ops,
                       uint64_t transfer_bytes,
                       uint64_t block_idx,
                       uint64_t offset,
                       uint64_t writes_since_fsync,
                       int errno_value) {
    std::cerr << "PHASE phase=steady_state_failed"
              << " stage=" << stage
              << " errno=" << errno_value
              << " errno_text=\"" << std::strerror(errno_value) << "\""
              << " completed_op_count=" << completed_ops
              << " transfer_bytes=" << transfer_bytes
              << " block_idx=" << block_idx
              << " offset=" << offset
              << " writes_since_fsync=" << writes_since_fsync
              << " write_ops=" << metrics.write_ops
              << " read_ops=" << metrics.read_ops
              << " fsync_count=" << metrics.fsync_count
              << " barrier_seconds=" << metrics.barrier_seconds
              << " mixed_read_verify_status=" << metrics.mixed_read_verify_status
              << " mixed_read_verify_ok=" << metrics.mixed_read_verify_ok
              << " mixed_read_verify_samples=" << metrics.mixed_read_verify_samples
              << " mixed_read_verify_mismatches=" << metrics.mixed_read_verify_mismatches
              << " mixed_read_verify_failed_block=" << metrics.mixed_read_verify_failed_block
              << " mixed_read_verify_failed_expected_tag=" << metrics.mixed_read_verify_failed_expected_tag
              << std::endl;
}

uint64_t mixed_expected_tag(uint64_t seed, uint64_t completed_ops, uint64_t block_idx) {
    return (seed << 24) ^ completed_ops ^ (block_idx * 1315423911ULL);
}

bool verify_expected_block(const std::vector<char>& actual,
                           std::vector<char>* expected,
                           uint64_t expected_tag) {
    if (!expected || expected->size() != actual.size()) {
        return false;
    }
    fill_block_pattern(*expected, expected_tag);
    return std::memcmp(actual.data(), expected->data(), actual.size()) == 0;
}

void mark_trace_consistency_failure(BenchMetrics* metrics, const std::string& status) {
    if (!metrics) {
        return;
    }
    metrics->trace_consistency_ok = 0U;
    set_trace_replay_failure(metrics, status);
}

bool verify_golden_output(int fd, const BenchOptions& options, BenchMetrics* metrics) {
    if (!metrics) {
        return false;
    }
    metrics->golden_path = options.golden_path;
    metrics->golden_verify_ok = 0U;

    if (options.golden_path.empty()) {
        set_trace_replay_failure(metrics, "golden_path_missing");
        return true;
    }

    std::ifstream golden(options.golden_path, std::ios::binary);
    if (!golden) {
        set_trace_replay_failure(metrics, "golden_open_error");
        return true;
    }

    golden.seekg(0, std::ios::end);
    const std::streamoff golden_size_off = golden.tellg();
    if (golden_size_off < 0) {
        set_trace_replay_failure(metrics, "golden_size_error");
        return true;
    }
    const uint64_t golden_size = static_cast<uint64_t>(golden_size_off);
    metrics->golden_bytes = golden_size;
    golden.seekg(0, std::ios::beg);

    struct stat st {};
    if (::fstat(fd, &st) != 0) {
        set_trace_replay_failure(metrics, "golden_stat_error");
        return true;
    }
    const uint64_t actual_size = static_cast<uint64_t>(st.st_size);
    if (actual_size != golden_size) {
        set_trace_replay_failure(metrics, "golden_size_mismatch");
        return true;
    }
    if (!seek_to(fd, 0)) {
        set_trace_replay_failure(metrics, "golden_seek_error");
        return true;
    }

    std::vector<char> actual_buf(64 * 1024, 0);
    std::vector<char> expected_buf(64 * 1024, 0);
    uint64_t remaining = golden_size;
    while (remaining > 0) {
        const size_t chunk = static_cast<size_t>(std::min<uint64_t>(remaining, actual_buf.size()));
        golden.read(expected_buf.data(), static_cast<std::streamsize>(chunk));
        if (static_cast<size_t>(golden.gcount()) != chunk) {
            set_trace_replay_failure(metrics, "golden_read_error");
            return true;
        }
        if (!read_full(fd, actual_buf.data(), chunk)) {
            set_trace_replay_failure(metrics, "golden_read_error");
            return true;
        }
        if (std::memcmp(actual_buf.data(), expected_buf.data(), chunk) != 0) {
            set_trace_replay_failure(metrics, "golden_mismatch");
            return true;
        }
        remaining -= static_cast<uint64_t>(chunk);
    }

    metrics->golden_verify_ok = 1U;
    return true;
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
    uint64_t writes_since_fsync = 0;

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
        writes_since_fsync += 1;
        if (prefill_fsync_interval_ops > 0 && writes_since_fsync >= prefill_fsync_interval_ops) {
            if (::fsync(fd) != 0) {
                return false;
            }
            writes_since_fsync = 0;
        }
    }
    if (!prefill_final_fsync_enabled) {
        return true;
    }
    if (prefill_fsync_interval_ops > 0 && writes_since_fsync == 0) {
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
    telemetry_phase_start(out, "write");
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
    telemetry_phase_end(out, "write");

    if (!flush_remaining_writes(fd, writes_since_fsync, out->write_ops, options, out)) {
        return false;
    }

    if (!seek_to(fd, 0)) {
        return false;
    }

    uint64_t read_total = 0;
    uint64_t checksum = 0;
    telemetry_phase_start(out, "read");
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
    telemetry_phase_end(out, "read");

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
    telemetry_phase_start(out, "prefill");
    if (!prefill_blocks(fd, block_count, block_buf.size(), options.prefill_io_size_bytes, options.prefill_fsync_interval_ops, options.prefill_final_fsync_enabled)) {
        return false;
    }
    telemetry_phase_end(out, "prefill");

    std::mt19937_64 rng(seed);
    std::uniform_int_distribution<uint64_t> dist(0, block_count - 1);

    uint64_t transfer = 0;
    uint64_t checksum = 0;
    uint64_t writes_since_fsync = 0;

    const auto t0 = Clock::now();
    telemetry_phase_start(out, "steady_state");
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
    telemetry_phase_end(out, "steady_state");

    if (!flush_remaining_writes(fd, writes_since_fsync, out->write_ops, options, out)) {
        return false;
    }

    if (out->read_ops == 0) {
        out->mixed_read_verify_status = "no_reads";
        out->mixed_read_verify_ok = 0U;
    }

    const auto t1 = Clock::now();
    out->elapsed_seconds = seconds_between(t0, t1);
    out->transfer_bytes = transfer;
    out->checksum = checksum;
    return true;
}

bool run_w2_small_random_seek(int fd,
                              uint64_t total_bytes,
                              uint64_t seed,
                              const BenchOptions& options,
                              std::vector<char>& block_buf,
                              BenchMetrics* out) {
    if (!out) {
        return false;
    }

    BenchOptions effective_options = options;
    if (effective_options.fsync_interval_ops == 0) {
        effective_options.fsync_interval_ops = kW2DefaultFsyncIntervalOps;
    }

    out->fsync_interval_ops = effective_options.fsync_interval_ops;
    out->final_fsync_enabled = effective_options.final_fsync_enabled ? 1U : 0U;
    out->io_size_bytes = static_cast<uint64_t>(block_buf.size());

    const uint64_t working_set_bytes = std::max<uint64_t>(static_cast<uint64_t>(block_buf.size()), total_bytes);
    const uint64_t block_count = std::max<uint64_t>(1, (working_set_bytes + block_buf.size() - 1) / block_buf.size());
    const uint64_t hot_region_bytes = std::min<uint64_t>(working_set_bytes, kW2HotRegionBytes);

    out->working_set_bytes = block_count * static_cast<uint64_t>(block_buf.size());
    out->block_count = block_count;
    out->mixed_hot_region_bytes = hot_region_bytes;

    out->prefill_fsync_interval_ops = effective_options.prefill_fsync_interval_ops;
    out->prefill_final_fsync_enabled = effective_options.prefill_final_fsync_enabled ? 1U : 0U;
    out->prefill_io_size_bytes = resolve_prefill_io_size_bytes(
        block_buf.size(),
        effective_options.prefill_io_size_bytes,
        block_count
    );
    telemetry_phase_start(out, "prefill");
    if (!prefill_blocks(
            fd,
            block_count,
            block_buf.size(),
            effective_options.prefill_io_size_bytes,
            effective_options.prefill_fsync_interval_ops,
            effective_options.prefill_final_fsync_enabled)) {
        return false;
    }
    telemetry_phase_end(out, "prefill");

    std::mt19937_64 rng(seed);
    std::uniform_int_distribution<uint32_t> hot_region_roll(0, 99);
    uint64_t writes_since_fsync = 0;
    uint64_t logical_target_bytes = total_bytes;
    uint64_t logical_written_bytes = 0;
    uint64_t checksum = 0;

    const auto t0 = Clock::now();
    telemetry_phase_start(out, "steady_state");
    while (logical_written_bytes < logical_target_bytes) {
        const uint64_t requested_io_bytes = w2_small_random_seek_write_size(rng, block_buf.size());
        const uint64_t remaining_bytes = logical_target_bytes - logical_written_bytes;
        const uint64_t io_bytes = std::max<uint64_t>(1, std::min<uint64_t>(requested_io_bytes, remaining_bytes));
        const bool use_hot_region = hot_region_roll(rng) < 70U;
        const uint64_t region_bytes = use_hot_region ? hot_region_bytes : out->working_set_bytes;
        const uint64_t offset = random_aligned_offset(rng, region_bytes, io_bytes, kW2OffsetAlignmentBytes);

        if (!seek_to(fd, offset)) {
            return false;
        }

        fill_block_pattern_bytes(
            block_buf.data(),
            static_cast<size_t>(io_bytes),
            (seed << 32) ^ logical_written_bytes ^ offset ^ io_bytes
        );
        checksum += checksum_bytes(block_buf.data(), static_cast<size_t>(io_bytes));
        if (!timed_write_full(fd, block_buf.data(), static_cast<size_t>(io_bytes), out)) {
            return false;
        }
        logical_written_bytes += io_bytes;
        writes_since_fsync += 1;
        if (!maybe_run_periodic_fsync(fd, &writes_since_fsync, effective_options, out)) {
            return false;
        }
    }
    telemetry_phase_end(out, "steady_state");

    out->op_count = out->write_ops;
    if (!flush_remaining_writes(fd, writes_since_fsync, out->write_ops, effective_options, out)) {
        return false;
    }

    const auto t1 = Clock::now();
    out->elapsed_seconds = seconds_between(t0, t1);
    out->transfer_bytes = out->logical_write_bytes;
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
    out->mixed_read_verify_status = "ok";
    out->mixed_read_verify_ok = 1U;
    out->mixed_read_verify_sample_stride = kMixedReadVerifySampleStride;
    out->mixed_read_verify_samples = 0;
    out->mixed_read_verify_mismatches = 0;
    out->mixed_read_verify_expected_tag_bytes = block_count * sizeof(uint64_t);
    out->mixed_read_verify_failed_block = 0;
    out->mixed_read_verify_failed_expected_tag = 0;
    out->prefill_fsync_interval_ops = options.prefill_fsync_interval_ops;
    out->duration_limit_seconds = options.duration_seconds;

    const auto prefill_start = Clock::now();
    out->prefill_fsync_interval_ops = options.prefill_fsync_interval_ops;
    out->prefill_final_fsync_enabled = options.prefill_final_fsync_enabled ? 1U : 0U;
    out->prefill_io_size_bytes = resolve_prefill_io_size_bytes(block_buf.size(), options.prefill_io_size_bytes, block_count);
    telemetry_phase_start(out, "prefill");
    if (!prefill_blocks(fd, block_count, block_buf.size(), options.prefill_io_size_bytes, options.prefill_fsync_interval_ops, options.prefill_final_fsync_enabled)) {
        log_mixed_failure(*out, "prefill", 0, 0, 0, 0, 0, errno);
        return false;
    }
    telemetry_phase_end(out, "prefill");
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
    std::vector<uint64_t> expected_tags(static_cast<size_t>(block_count), 0);
    for (uint64_t block_idx = 0; block_idx < block_count; ++block_idx) {
        expected_tags[static_cast<size_t>(block_idx)] = block_idx;
    }
    std::vector<char> expected_block(block_buf.size(), 0);

    auto draw_percent = [&](uint32_t pct) -> bool {
        return pct >= 100U || (pct > 0U && percent_dist(rng) < pct);
    };

    uint64_t transfer = 0;
    uint64_t checksum = 0;
    uint64_t seq_read_cursor = 0;
    uint64_t writes_since_fsync = 0;
    uint64_t completed_ops = 0;
    BenchThroughputSampler throughput_sampler;
    if (!options.throughput_csv_path.empty()) {
        if (!throughput_sampler.open(options, "mixed")) {
            std::cerr << "Error: failed to open throughput csv path: "
                      << options.throughput_csv_path << std::endl;
            return false;
        }
        out->throughput_sampler = &throughput_sampler;
    }
    auto stop_throughput_sampler = [&]() {
        if (out->throughput_sampler != nullptr) {
            throughput_sampler.stop();
            out->throughput_sampler = nullptr;
        }
    };

    const auto t0 = Clock::now();
    telemetry_phase_start(out, "steady_state");
    throughput_sampler.start();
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
            log_mixed_failure(*out, "seek", completed_ops, transfer, block_idx, offset, writes_since_fsync, errno);
            stop_throughput_sampler();
            return false;
        }

        if (is_read) {
            if (!timed_read_full(fd, block_buf.data(), block_buf.size(), out)) {
                log_mixed_failure(*out, "read", completed_ops, transfer, block_idx, offset, writes_since_fsync, errno);
                stop_throughput_sampler();
                return false;
            }
            if (used_seq_read) {
                out->seq_read_ops += 1;
            } else {
                out->rand_read_ops += 1;
            }
            const uint64_t read_index = out->read_ops;
            if (read_index == 1 || ((read_index - 1) % kMixedReadVerifySampleStride) == 0) {
                const uint64_t expected_tag = expected_tags[static_cast<size_t>(block_idx)];
                out->mixed_read_verify_samples += 1;
                if (!verify_expected_block(block_buf, &expected_block, expected_tag)) {
                    set_mixed_read_verify_failure(out, "mixed_read_data_mismatch", block_idx, expected_tag);
                    log_mixed_failure(*out, "verify", completed_ops, transfer, block_idx, offset, writes_since_fsync, 0);
                    stop_throughput_sampler();
                    return false;
                }
            }
            checksum += checksum_bytes(block_buf);
        } else {
            if (used_hot_write) {
                out->hot_write_ops += 1;
            } else {
                out->cold_write_ops += 1;
            }
            const uint64_t expected_tag = mixed_expected_tag(seed, completed_ops, block_idx);
            fill_block_pattern(block_buf, expected_tag);
            if (!timed_write_full(fd, block_buf.data(), block_buf.size(), out)) {
                log_mixed_failure(*out, "write", completed_ops, transfer, block_idx, offset, writes_since_fsync, errno);
                stop_throughput_sampler();
                return false;
            }
            expected_tags[static_cast<size_t>(block_idx)] = expected_tag;
            writes_since_fsync += 1;
            if (!maybe_run_periodic_fsync(fd, &writes_since_fsync, options, out)) {
                log_mixed_failure(*out, "periodic_fsync", completed_ops, transfer, block_idx, offset, writes_since_fsync, errno);
                stop_throughput_sampler();
                return false;
            }
        }

        transfer += static_cast<uint64_t>(block_buf.size());
        completed_ops += 1;
        if (options.op_sleep_us > 0) {
            std::this_thread::sleep_for(std::chrono::microseconds(options.op_sleep_us));
        }
    }
    stop_throughput_sampler();
    telemetry_phase_end(out, "steady_state");

    out->op_count = completed_ops;
    std::cerr << "PHASE phase=steady_state_done duration_limit_seconds=" << out->duration_limit_seconds
              << " completed_op_count=" << out->op_count
              << " write_ops=" << out->write_ops
              << " read_ops=" << out->read_ops
              << " barrier_seconds=" << out->barrier_seconds
              << std::endl;

    if (!flush_remaining_writes(fd, writes_since_fsync, out->write_ops, options, out)) {
        log_mixed_failure(*out, "flush_remaining_writes", completed_ops, transfer, 0, 0, writes_since_fsync, errno);
        stop_throughput_sampler();
        return false;
    }

    const auto t1 = Clock::now();
    out->elapsed_seconds = seconds_between(t0, t1);
    out->transfer_bytes = transfer;
    out->checksum = checksum;
    return true;
}

bool run_w3_cfitsio_trace(int fd,
                          uint64_t total_bytes,
                          const BenchOptions& options,
                          BenchMetrics* out) {
    if (!out) {
        return false;
    }

    (void)total_bytes;

    out->fsync_interval_ops = options.fsync_interval_ops;
    out->final_fsync_enabled = options.final_fsync_enabled ? 1U : 0U;
    out->io_size_bytes = static_cast<uint64_t>(options.io_size_bytes);
    out->working_set_bytes = 0;
    out->trace_replay_status = "ok";
    out->trace_path = options.trace_path;
    out->golden_path = options.golden_path;
    out->trace_consistency_ok = 1U;
    out->golden_verify_ok = 0U;

    if (options.trace_path.empty()) {
        mark_trace_consistency_failure(out, "trace_path_missing");
        return true;
    }

    std::ifstream trace_file(options.trace_path);
    if (!trace_file) {
        mark_trace_consistency_failure(out, "trace_open_error");
        return true;
    }

    uint64_t transfer = 0;
    uint64_t checksum = 0;
    uint64_t writes_since_fsync = 0;
    uint64_t max_offset = 0;

    const auto t0 = Clock::now();
    telemetry_phase_start(out, "trace_replay");
    std::string raw_line;
    while (std::getline(trace_file, raw_line)) {
        const std::string line = trim_copy(strip_comment(raw_line));
        if (line.empty()) {
            continue;
        }

        out->trace_ops_total += 1;
        TraceOp op;
        if (!parse_trace_op(line, &op)) {
            mark_trace_consistency_failure(out, "trace_parse_error");
            break;
        }

        if (op.type == TraceOp::Type::Fsync) {
            if (!timed_fsync(fd, out, "trace_fsync")) {
                mark_trace_consistency_failure(out, "trace_fsync_error");
                break;
            }
            writes_since_fsync = 0;
            out->trace_ops_replayed += 1;
            continue;
        }

        std::vector<char> io_buf(static_cast<size_t>(op.size_bytes), 0);
        fill_block_pattern_bytes(io_buf.data(), io_buf.size(), op.seed);
        if (!seek_to(fd, op.offset)) {
            mark_trace_consistency_failure(out, "trace_seek_error");
            break;
        }

        if (op.type == TraceOp::Type::Write) {
            if (!timed_write_full(fd, io_buf.data(), io_buf.size(), out)) {
                mark_trace_consistency_failure(out, "trace_write_error");
                break;
            }
            writes_since_fsync += 1;
            if (!maybe_run_periodic_fsync(fd, &writes_since_fsync, options, out)) {
                mark_trace_consistency_failure(out, "trace_fsync_error");
                break;
            }
        } else {
            std::vector<char> read_buf(static_cast<size_t>(op.size_bytes), 0);
            if (!timed_read_full(fd, read_buf.data(), read_buf.size(), out)) {
                mark_trace_consistency_failure(out, "trace_read_error");
                break;
            }
            if (read_buf != io_buf) {
                mark_trace_consistency_failure(out, "trace_data_mismatch");
                break;
            }
            checksum += checksum_bytes(read_buf);
        }

        transfer += op.size_bytes;
        out->trace_bytes_replayed += op.size_bytes;
        max_offset = std::max<uint64_t>(max_offset, op.offset + op.size_bytes);
        out->trace_ops_replayed += 1;
    }
    telemetry_phase_end(out, "trace_replay");

    if (out->trace_replay_status == "ok" &&
        !flush_remaining_writes(fd, writes_since_fsync, out->write_ops, options, out)) {
        mark_trace_consistency_failure(out, "trace_flush_error");
    }
    if (out->trace_replay_status == "ok") {
        telemetry_phase_start(out, "golden_verify");
        verify_golden_output(fd, options, out);
        telemetry_phase_end(out, "golden_verify");
    }

    out->working_set_bytes = std::max<uint64_t>(max_offset, out->golden_bytes);
    out->block_count = out->io_size_bytes == 0
        ? 0
        : ((out->working_set_bytes + out->io_size_bytes - 1) / out->io_size_bytes);
    out->op_count = out->trace_ops_replayed;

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
        if (arg == "--trace-path") {
            if (i + 1 >= argc) {
                std::cerr << "Error: --trace-path requires a file path" << std::endl;
                return false;
            }
            options->trace_path = argv[i + 1];
            ++i;
            continue;
        }
        if (arg == "--golden-path") {
            if (i + 1 >= argc) {
                std::cerr << "Error: --golden-path requires a file path" << std::endl;
                return false;
            }
            options->golden_path = argv[i + 1];
            ++i;
            continue;
        }
        if (arg == "--telemetry-events-path") {
            if (i + 1 >= argc) {
                std::cerr << "Error: --telemetry-events-path requires a file path" << std::endl;
                return false;
            }
            options->telemetry_events_path = argv[i + 1];
            ++i;
            continue;
        }
        if (arg == "--telemetry-window-ops") {
            if (i + 1 >= argc || !parse_uint64_arg(argv[i + 1], &options->telemetry_window_ops) ||
                options->telemetry_window_ops == 0) {
                std::cerr << "Error: --telemetry-window-ops requires a positive integer value" << std::endl;
                return false;
            }
            ++i;
            continue;
        }
        if (arg == "--throughput-csv-path") {
            if (i + 1 >= argc) {
                std::cerr << "Error: --throughput-csv-path requires a file path" << std::endl;
                return false;
            }
            options->throughput_csv_path = argv[i + 1];
            ++i;
            continue;
        }
        if (arg == "--throughput-sample-interval-ms") {
            if (i + 1 >= argc || !parse_uint64_arg(argv[i + 1], &options->throughput_sample_interval_ms) ||
                options->throughput_sample_interval_ms == 0) {
                std::cerr << "Error: --throughput-sample-interval-ms requires a positive integer value" << std::endl;
                return false;
            }
            ++i;
            continue;
        }
        if (arg == "--throughput-start-epoch-sec") {
            if (i + 1 >= argc || !parse_uint64_arg(argv[i + 1], &options->throughput_start_epoch_sec)) {
                std::cerr << "Error: --throughput-start-epoch-sec requires an unsigned integer value" << std::endl;
                return false;
            }
            ++i;
            continue;
        }
        if (arg == "--throughput-run-id") {
            if (i + 1 >= argc) {
                std::cerr << "Error: --throughput-run-id requires a value" << std::endl;
                return false;
            }
            options->throughput_run_id = argv[i + 1];
            ++i;
            continue;
        }
        if (arg == "--throughput-source-round") {
            if (i + 1 >= argc) {
                std::cerr << "Error: --throughput-source-round requires a value" << std::endl;
                return false;
            }
            options->throughput_source_round = argv[i + 1];
            ++i;
            continue;
        }
        if (arg == "--throughput-source-log") {
            if (i + 1 >= argc) {
                std::cerr << "Error: --throughput-source-log requires a file path" << std::endl;
                return false;
            }
            options->throughput_source_log = argv[i + 1];
            ++i;
            continue;
        }
        if (arg == "--op-sleep-us") {
            if (i + 1 >= argc || !parse_uint64_arg(argv[i + 1], &options->op_sleep_us)) {
                std::cerr << "Error: --op-sleep-us requires an unsigned integer value" << std::endl;
                return false;
            }
            ++i;
            continue;
        }
        std::cerr << "Error: unknown option: " << arg << std::endl;
        return false;
    }
    return true;
}

void print_usage(const char* prog) {
    std::cerr << "Usage: " << prog
              << " <file_path> <sequential|random64k|w2_small_random_seek|mixed|w3_cfitsio_trace> <total_bytes> [seed]"
              << " [--fsync-interval-ops N] [--io-size-bytes N]"
              << " [--mixed-read-pct N] [--mixed-seq-read-pct N]"
              << " [--mixed-hot-write-pct N] [--mixed-hot-region-bytes N]"
              << " [--prefill-fsync-interval-ops N] [--prefill-io-size-bytes N]"
              << " [--skip-prefill-final-fsync] [--duration-seconds N] [--skip-final-fsync]"
              << " [--trace-path PATH] [--golden-path PATH]"
              << " [--telemetry-events-path PATH] [--telemetry-window-ops N]"
              << " [--throughput-csv-path PATH] [--throughput-sample-interval-ms N]"
              << " [--throughput-start-epoch-sec N] [--throughput-run-id ID]"
              << " [--throughput-source-round LABEL] [--throughput-source-log PATH]"
              << " [--op-sleep-us N]"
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
    BenchRuntimeTelemetry runtime_telemetry;
    if (!options.telemetry_events_path.empty()) {
        if (!runtime_telemetry.open(options.telemetry_events_path, workload_name, options.telemetry_window_ops)) {
            std::cerr << "Error: failed to open telemetry events path: " << options.telemetry_events_path << std::endl;
            return 1;
        }
        metrics.runtime_telemetry = &runtime_telemetry;
    }

    switch (workload) {
        case Workload::Sequential:
            ok = run_sequential(fd, total_bytes, options, block_buf, &metrics);
            break;
        case Workload::Random64K:
            ok = run_random64k(fd, total_bytes, seed, options, block_buf, &metrics);
            break;
        case Workload::W2SmallRandomSeek:
            ok = run_w2_small_random_seek(fd, total_bytes, seed, options, block_buf, &metrics);
            break;
        case Workload::Mixed:
            ok = run_mixed(fd, total_bytes, seed, options, block_buf, &metrics);
            break;
        case Workload::W3CfitsioTrace:
            ok = run_w3_cfitsio_trace(fd, total_bytes, options, &metrics);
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
        if (metrics.runtime_telemetry != nullptr) {
            metrics.runtime_telemetry->emit_result(metrics, "failed");
        }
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
              << " mixed_read_verify_status=" << metrics.mixed_read_verify_status
              << " mixed_read_verify_ok=" << metrics.mixed_read_verify_ok
              << " mixed_read_verify_sample_stride=" << metrics.mixed_read_verify_sample_stride
              << " mixed_read_verify_samples=" << metrics.mixed_read_verify_samples
              << " mixed_read_verify_mismatches=" << metrics.mixed_read_verify_mismatches
              << " mixed_read_verify_expected_tag_bytes=" << metrics.mixed_read_verify_expected_tag_bytes
              << " mixed_read_verify_failed_block=" << metrics.mixed_read_verify_failed_block
              << " mixed_read_verify_failed_expected_tag=" << metrics.mixed_read_verify_failed_expected_tag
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
              ;

    if (workload == Workload::W3CfitsioTrace) {
        std::cout << " trace_replay_status=" << metrics.trace_replay_status
                  << " trace_path=" << metrics.trace_path
                  << " golden_path=" << metrics.golden_path
                  << " trace_ops_total=" << metrics.trace_ops_total
                  << " trace_ops_replayed=" << metrics.trace_ops_replayed
                  << " trace_bytes_replayed=" << metrics.trace_bytes_replayed
                  << " golden_bytes=" << metrics.golden_bytes
                  << " trace_consistency_ok=" << metrics.trace_consistency_ok
                  << " golden_verify_ok=" << metrics.golden_verify_ok;
    }

    std::cout << std::endl;
    if (metrics.runtime_telemetry != nullptr) {
        metrics.runtime_telemetry->emit_result(metrics, "ok");
    }

    return 0;
}
