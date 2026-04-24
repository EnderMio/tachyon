#include <fitsio.h>

#include <chrono>
#include <cerrno>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <limits>
#include <numeric>
#include <string>
#include <vector>

namespace {

using Clock = std::chrono::steady_clock;

constexpr long kDefaultImageWidth = 16384;
constexpr long kDefaultImageHeight = 8192;
constexpr const char* kDefaultNativeSource = "/var/tmp/fits_real_world_native_512mb.fits";
constexpr const char* kDefaultTachyonSource = "/tachyon/fits_real_world_tachyon_512mb.fits";

struct SingleCaseOptions {
    std::string label = "SingleCase";
    std::string source_path = kDefaultNativeSource;
    std::string transformed_path = std::string(kDefaultNativeSource) + ".xform.fits";
    std::string event_log_path;
    long width = kDefaultImageWidth;
    long height = kDefaultImageHeight;
    long flush_interval_rows = 0;
    bool skip_transform_write = false;
};

struct BenchResult {
    std::string label;
    std::string source_path;
    std::string transformed_path;
    long width = 0;
    long height = 0;
    uint64_t image_bytes = 0;
    uint64_t pipeline_bytes = 0;
    uint64_t transfer_bytes = 0;
    uint64_t logical_write_bytes = 0;
    double write_seconds = 0.0;
    double read_transform_seconds = 0.0;
    double source_read_seconds = 0.0;
    double transform_compute_seconds = 0.0;
    double transform_write_seconds = 0.0;
    double verify_seconds = 0.0;
    double flush_seconds = 0.0;
    double close_seconds = 0.0;
    double source_create_close_seconds = 0.0;
    double source_read_close_seconds = 0.0;
    double transform_close_seconds = 0.0;
    double verify_close_seconds = 0.0;
    double total_seconds = 0.0;
    uint64_t source_write_ops = 0;
    uint64_t source_read_ops = 0;
    uint64_t transform_write_ops = 0;
    uint64_t verify_read_ops = 0;
    double source_write_avg_us = 0.0;
    double source_write_p50_us = 0.0;
    double source_write_p95_us = 0.0;
    double source_write_p99_us = 0.0;
    double source_read_avg_us = 0.0;
    double source_read_p50_us = 0.0;
    double source_read_p95_us = 0.0;
    double source_read_p99_us = 0.0;
    double transform_write_avg_us = 0.0;
    double transform_write_p50_us = 0.0;
    double transform_write_p95_us = 0.0;
    double transform_write_p99_us = 0.0;
    double verify_read_avg_us = 0.0;
    double verify_read_p50_us = 0.0;
    double verify_read_p95_us = 0.0;
    double verify_read_p99_us = 0.0;
    uint64_t checksum = 0;
    uint64_t verify_checksum = 0;
    uint64_t flush_count = 0;
    bool source_reopen_ok = false;
    bool transformed_reopen_ok = false;
    bool data_ok = false;
    bool ok = false;
};

uint64_t monotonic_timestamp_ns() {
    return static_cast<uint64_t>(
        std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now().time_since_epoch()).count());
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

class EventLogger {
public:
    bool open(const std::string& path) {
        stream_.open(path, std::ios::out | std::ios::trunc);
        return stream_.is_open();
    }

    bool enabled() const {
        return stream_.is_open();
    }

    bool log(const std::string& event,
             const std::string& label,
             const std::string& path,
             const char* target,
             long row = -1,
             long count = -1,
             const char* stage = nullptr,
             int ok = -1,
             double duration_us = -1.0) {
        if (!enabled()) {
            return true;
        }

        stream_ << "{\"ts_monotonic_ns\":" << monotonic_timestamp_ns()
                << ",\"event\":\"" << json_escape(event) << "\""
                << ",\"label\":\"" << json_escape(label) << "\"";
        if (target != nullptr && target[0] != '\0') {
            stream_ << ",\"target\":\"" << json_escape(target) << "\"";
        }
        if (!path.empty()) {
            stream_ << ",\"path\":\"" << json_escape(path) << "\"";
        }
        if (row >= 0) {
            stream_ << ",\"row\":" << row;
        }
        if (count >= 0) {
            stream_ << ",\"count\":" << count;
        }
        if (stage != nullptr && stage[0] != '\0') {
            stream_ << ",\"stage\":\"" << json_escape(stage) << "\"";
        }
        if (ok >= 0) {
            stream_ << ",\"ok\":" << ok;
        }
        if (duration_us >= 0.0) {
            stream_ << ",\"duration_us\":" << std::fixed << std::setprecision(3) << duration_us;
        }
        stream_ << "}\n";
        return stream_.good();
    }

private:
    std::ofstream stream_;
};

bool has_flag_args(int argc, char** argv) {
    for (int index = 1; index < argc; ++index) {
        if (argv[index] != nullptr && argv[index][0] == '-') {
            return true;
        }
    }
    return false;
}

bool parse_u64(const std::string& raw, uint64_t* out_value) {
    if (out_value == nullptr) {
        return false;
    }
    char* end = nullptr;
    errno = 0;
    const unsigned long long value = std::strtoull(raw.c_str(), &end, 10);
    if (errno != 0 || end == raw.c_str() || *end != '\0') {
        return false;
    }
    *out_value = static_cast<uint64_t>(value);
    return true;
}

bool parse_long(const std::string& raw, long* out_value) {
    uint64_t parsed = 0;
    if (!parse_u64(raw, &parsed) || parsed > static_cast<uint64_t>(std::numeric_limits<long>::max())) {
        return false;
    }
    *out_value = static_cast<long>(parsed);
    return true;
}

double duration_us_since(const Clock::time_point& start) {
    return std::chrono::duration<double, std::micro>(Clock::now() - start).count();
}

double percentile_us(std::vector<double> values, double percentile) {
    if (values.empty()) {
        return 0.0;
    }
    if (values.size() == 1) {
        return values.front();
    }
    std::sort(values.begin(), values.end());
    const double bounded_percentile = std::min(100.0, std::max(0.0, percentile));
    const double rank = (bounded_percentile / 100.0) * static_cast<double>(values.size() - 1);
    const size_t lower_index = static_cast<size_t>(std::floor(rank));
    const size_t upper_index = static_cast<size_t>(std::ceil(rank));
    const double lower_value = values[lower_index];
    const double upper_value = values[upper_index];
    if (lower_index == upper_index) {
        return lower_value;
    }
    const double blend = rank - static_cast<double>(lower_index);
    return lower_value + ((upper_value - lower_value) * blend);
}

void assign_latency_stats(const std::vector<double>& samples,
                          uint64_t* out_count,
                          double* out_avg_us,
                          double* out_p50_us,
                          double* out_p95_us,
                          double* out_p99_us) {
    if (out_count != nullptr) {
        *out_count = static_cast<uint64_t>(samples.size());
    }
    const double avg_us =
        samples.empty() ? 0.0 : (std::accumulate(samples.begin(), samples.end(), 0.0) / samples.size());
    if (out_avg_us != nullptr) {
        *out_avg_us = avg_us;
    }
    if (out_p50_us != nullptr) {
        *out_p50_us = percentile_us(samples, 50.0);
    }
    if (out_p95_us != nullptr) {
        *out_p95_us = percentile_us(samples, 95.0);
    }
    if (out_p99_us != nullptr) {
        *out_p99_us = percentile_us(samples, 99.0);
    }
}

int32_t source_pixel(long x, long y) {
    const int32_t base = static_cast<int32_t>((x * 1315423911UL) ^ (y * 2654435761UL));
    return static_cast<int32_t>(base ^ static_cast<int32_t>((x + 1) * (y + 7)));
}

int32_t transform_pixel(int32_t value, long x, long y) {
    return static_cast<int32_t>((value << 1) ^ (value >> 3) ^ static_cast<int32_t>((x + 17) * (y + 11)));
}

bool report_fits_error(const char* stage, int status) {
    if (status == 0) {
        return true;
    }
    std::cerr << "[FITS-Bench] " << stage << " failed (status=" << status << ")" << std::endl;
    fits_report_error(stderr, status);
    return false;
}

std::string make_create_spec(const std::string& path) {
    if (!path.empty() && path[0] == '!') {
        return path;
    }
    return std::string("!") + path;
}

std::string with_suffix(const std::string& path, const char* suffix) {
    return path + suffix;
}

void print_usage(const char* argv0) {
    std::cerr
        << "Usage (single-case): " << argv0 << " --single-case [options]\n"
        << "Options:\n"
        << "  --single-case\n"
        << "  --label <text>\n"
        << "  --source-path <path>\n"
        << "  --transformed-path <path>\n"
        << "  --event-log <path>\n"
        << "  --width <pixels>\n"
        << "  --height <pixels>\n"
        << "  --flush-interval-rows <count>\n"
        << "  --skip-transform-write\n";
}

bool parse_single_case_options(int argc, char** argv, SingleCaseOptions* options) {
    if (options == nullptr) {
        return false;
    }
    for (int index = 1; index < argc; ++index) {
        const std::string arg = argv[index];
        if (arg == "--single-case") {
            continue;
        }
        if (arg == "--label") {
            if (index + 1 >= argc) {
                return false;
            }
            options->label = argv[++index];
            continue;
        }
        if (arg == "--source-path") {
            if (index + 1 >= argc) {
                return false;
            }
            options->source_path = argv[++index];
            continue;
        }
        if (arg == "--transformed-path") {
            if (index + 1 >= argc) {
                return false;
            }
            options->transformed_path = argv[++index];
            continue;
        }
        if (arg == "--event-log") {
            if (index + 1 >= argc) {
                return false;
            }
            options->event_log_path = argv[++index];
            continue;
        }
        if (arg == "--width") {
            if (index + 1 >= argc || !parse_long(argv[++index], &options->width)) {
                return false;
            }
            continue;
        }
        if (arg == "--height") {
            if (index + 1 >= argc || !parse_long(argv[++index], &options->height)) {
                return false;
            }
            continue;
        }
        if (arg == "--flush-interval-rows") {
            if (index + 1 >= argc || !parse_long(argv[++index], &options->flush_interval_rows)) {
                return false;
            }
            continue;
        }
        if (arg == "--skip-transform-write") {
            options->skip_transform_write = true;
            continue;
        }
        std::cerr << "Unknown argument: " << arg << std::endl;
        return false;
    }

    if (options->width <= 0 || options->height <= 0 || options->flush_interval_rows < 0) {
        return false;
    }
    if (options->transformed_path.empty()) {
        options->transformed_path = with_suffix(options->source_path, ".xform.fits");
    }
    return true;
}

bool maybe_flush(fitsfile* file_ptr,
                 long flush_interval_rows,
                 long completed_rows,
                 BenchResult* out_result,
                 EventLogger* event_logger,
                 const std::string& label,
                 const std::string& path,
                 const char* target) {
    if (file_ptr == nullptr || out_result == nullptr || flush_interval_rows <= 0 || completed_rows <= 0) {
        return true;
    }
    if ((completed_rows % flush_interval_rows) != 0) {
        return true;
    }
    int status = 0;
    const auto flush_start = Clock::now();
    fits_flush_file(file_ptr, &status);
    const double flush_duration_us = duration_us_since(flush_start);
    out_result->flush_seconds += flush_duration_us / 1000000.0;
    out_result->flush_count += 1;
    if (!report_fits_error("fits_flush_file", status)) {
        return false;
    }
    return event_logger == nullptr ||
           event_logger->log(
               "flush", label, path, target, completed_rows, flush_interval_rows, nullptr, -1, flush_duration_us);
}

void accumulate_close_bucket(BenchResult* out_result, const char* stage, double close_seconds_delta) {
    if (out_result == nullptr || stage == nullptr) {
        return;
    }
    const std::string stage_text(stage);
    if (stage_text == "fits_close_file(source)" || stage_text == "fits_close_file(source-abort)") {
        out_result->source_create_close_seconds += close_seconds_delta;
        return;
    }
    if (stage_text == "fits_close_file(source-read)" || stage_text == "fits_close_file(source-read-abort)") {
        out_result->source_read_close_seconds += close_seconds_delta;
        return;
    }
    if (stage_text == "fits_close_file(transform)" || stage_text == "fits_close_file(transform-abort)") {
        out_result->transform_close_seconds += close_seconds_delta;
        return;
    }
    if (stage_text == "fits_close_file(transform-verify)") {
        out_result->verify_close_seconds += close_seconds_delta;
    }
}

bool close_with_timing(fitsfile* file_ptr,
                       const char* stage,
                       BenchResult* out_result,
                       EventLogger* event_logger = nullptr,
                       const std::string& label = std::string(),
                       const std::string& path = std::string(),
                       const char* target = nullptr) {
    if (file_ptr == nullptr || out_result == nullptr) {
        return true;
    }
    int status = 0;
    const auto close_start = Clock::now();
    fits_close_file(file_ptr, &status);
    const double close_duration_us = duration_us_since(close_start);
    const double close_seconds_delta = close_duration_us / 1000000.0;
    out_result->close_seconds += close_seconds_delta;
    accumulate_close_bucket(out_result, stage, close_seconds_delta);
    if (!report_fits_error(stage, status)) {
        return false;
    }
    return event_logger == nullptr ||
           event_logger->log("close", label, path, target, -1, -1, stage, -1, close_duration_us);
}

bool verify_transformed_output(const SingleCaseOptions& options, BenchResult* out_result, EventLogger* event_logger = nullptr) {
    if (out_result == nullptr || options.skip_transform_write) {
        return true;
    }

    if (event_logger != nullptr &&
        !event_logger->log("verify_start", options.label, options.transformed_path, "transform", -1, options.height)) {
        return false;
    }

    fitsfile* transformed = nullptr;
    int status = 0;
    fits_open_file(&transformed, options.transformed_path.c_str(), READONLY, &status);
    if (!report_fits_error("fits_open_file(transform-verify)", status)) {
        return false;
    }
    if (event_logger != nullptr &&
        !event_logger->log("open", options.label, options.transformed_path, "transform", -1, -1,
                           "fits_open_file(transform-verify)")) {
        close_with_timing(transformed, "fits_close_file(transform-verify)", out_result, event_logger,
                          options.label, options.transformed_path, "transform");
        return false;
    }
    out_result->transformed_reopen_ok = true;

    std::vector<int32_t> row(static_cast<size_t>(options.width), 0);
    int anynul = 0;
    uint64_t checksum = 0;
    bool data_ok = true;
    std::vector<double> verify_read_latencies_us;
    verify_read_latencies_us.reserve(static_cast<size_t>(options.height));
    const auto verify_start = Clock::now();
    for (long y = 0; y < options.height; ++y) {
        long fpixel[2] = {1, y + 1};
        const auto row_read_start = Clock::now();
        fits_read_pix(transformed, TINT, fpixel, options.width, nullptr, row.data(), &anynul, &status);
        verify_read_latencies_us.push_back(duration_us_since(row_read_start));
        if (!report_fits_error("fits_read_pix(transform-verify)", status)) {
            close_with_timing(transformed, "fits_close_file(transform-verify)", out_result, event_logger,
                              options.label, options.transformed_path, "transform");
            return false;
        }
        for (long x = 0; x < options.width; ++x) {
            const int32_t actual = row[static_cast<size_t>(x)];
            const int32_t expected = transform_pixel(source_pixel(x, y), x, y);
            checksum += static_cast<uint64_t>(static_cast<uint32_t>(actual));
            if (actual != expected) {
                data_ok = false;
            }
        }
    }
    out_result->verify_seconds = std::chrono::duration<double>(Clock::now() - verify_start).count();
    assign_latency_stats(
        verify_read_latencies_us,
        &out_result->verify_read_ops,
        &out_result->verify_read_avg_us,
        &out_result->verify_read_p50_us,
        &out_result->verify_read_p95_us,
        &out_result->verify_read_p99_us);
    out_result->verify_checksum = checksum;
    out_result->data_ok = data_ok && (checksum == out_result->checksum);
    if (!close_with_timing(transformed, "fits_close_file(transform-verify)", out_result, event_logger,
                           options.label, options.transformed_path, "transform")) {
        return false;
    }
    return event_logger == nullptr ||
           event_logger->log("verify_end", options.label, options.transformed_path, "transform", -1,
                             options.height, nullptr, out_result->data_ok ? 1 : 0);
}

bool run_single_case(const SingleCaseOptions& options, BenchResult* out_result, EventLogger* event_logger = nullptr) {
    if (out_result == nullptr) {
        return false;
    }

    out_result->label = options.label;
    out_result->source_path = options.source_path;
    out_result->transformed_path = options.transformed_path;
    out_result->width = options.width;
    out_result->height = options.height;

    const uint64_t image_bytes = static_cast<uint64_t>(options.width) * static_cast<uint64_t>(options.height) * sizeof(int32_t);
    out_result->image_bytes = image_bytes;
    out_result->logical_write_bytes = options.skip_transform_write ? image_bytes : (image_bytes * 2ULL);
    out_result->pipeline_bytes = image_bytes * (options.skip_transform_write ? 2ULL : 3ULL);
    out_result->transfer_bytes = out_result->pipeline_bytes;

    std::remove(options.source_path.c_str());
    if (!options.skip_transform_write) {
        std::remove(options.transformed_path.c_str());
    }

    fitsfile* source_writer = nullptr;
    fitsfile* source_reader = nullptr;
    fitsfile* transformed_writer = nullptr;
    int status = 0;
    std::vector<int32_t> row(static_cast<size_t>(options.width), 0);
    std::vector<double> source_write_latencies_us;
    std::vector<double> source_read_latencies_us;
    std::vector<double> transform_write_latencies_us;
    source_write_latencies_us.reserve(static_cast<size_t>(options.height));
    source_read_latencies_us.reserve(static_cast<size_t>(options.height));
    transform_write_latencies_us.reserve(static_cast<size_t>(options.height));

    const auto total_start = Clock::now();
    const auto write_start = total_start;

    std::string source_create_spec = make_create_spec(options.source_path);
    fits_create_file(&source_writer, source_create_spec.c_str(), &status);
    if (!report_fits_error("fits_create_file(source)", status)) {
        return false;
    }
    if (event_logger != nullptr &&
        !event_logger->log("create", options.label, options.source_path, "source", -1, -1,
                           "fits_create_file(source)")) {
        close_with_timing(source_writer, "fits_close_file(source-abort)", out_result, event_logger,
                          options.label, options.source_path, "source");
        return false;
    }

    long naxes[2] = {options.width, options.height};
    fits_create_img(source_writer, LONG_IMG, 2, naxes, &status);
    if (!report_fits_error("fits_create_img(source)", status)) {
        close_with_timing(source_writer, "fits_close_file(source-abort)", out_result, event_logger,
                          options.label, options.source_path, "source");
        return false;
    }

    for (long y = 0; y < options.height; ++y) {
        for (long x = 0; x < options.width; ++x) {
            row[static_cast<size_t>(x)] = source_pixel(x, y);
        }
        long fpixel[2] = {1, y + 1};
        const auto row_write_start = Clock::now();
        fits_write_pix(source_writer, TINT, fpixel, options.width, row.data(), &status);
        const double row_write_us = duration_us_since(row_write_start);
        source_write_latencies_us.push_back(row_write_us);
        if (!report_fits_error("fits_write_pix(source)", status)) {
            close_with_timing(source_writer, "fits_close_file(source-abort)", out_result, event_logger,
                              options.label, options.source_path, "source");
            return false;
        }
        if (event_logger != nullptr &&
            !event_logger->log(
                "write_row", options.label, options.source_path, "source", y + 1, options.width, nullptr, -1,
                row_write_us)) {
            close_with_timing(source_writer, "fits_close_file(source-abort)", out_result, event_logger,
                              options.label, options.source_path, "source");
            return false;
        }
        if (!maybe_flush(source_writer, options.flush_interval_rows, y + 1, out_result, event_logger,
                         options.label, options.source_path, "source")) {
            close_with_timing(source_writer, "fits_close_file(source-abort)", out_result, event_logger,
                              options.label, options.source_path, "source");
            return false;
        }
    }
    assign_latency_stats(
        source_write_latencies_us,
        &out_result->source_write_ops,
        &out_result->source_write_avg_us,
        &out_result->source_write_p50_us,
        &out_result->source_write_p95_us,
        &out_result->source_write_p99_us);

    if (!close_with_timing(source_writer, "fits_close_file(source)", out_result, event_logger,
                           options.label, options.source_path, "source")) {
        return false;
    }
    source_writer = nullptr;
    out_result->write_seconds = std::chrono::duration<double>(Clock::now() - write_start).count();

    fits_open_file(&source_reader, options.source_path.c_str(), READONLY, &status);
    if (!report_fits_error("fits_open_file(source)", status)) {
        return false;
    }
    if (event_logger != nullptr &&
        !event_logger->log("open", options.label, options.source_path, "source", -1, -1,
                           "fits_open_file(source)")) {
        close_with_timing(source_reader, "fits_close_file(source-read-abort)", out_result, event_logger,
                          options.label, options.source_path, "source");
        return false;
    }
    out_result->source_reopen_ok = true;

    if (!options.skip_transform_write) {
        std::string transformed_create_spec = make_create_spec(options.transformed_path);
        fits_create_file(&transformed_writer, transformed_create_spec.c_str(), &status);
        if (!report_fits_error("fits_create_file(transform)", status)) {
            close_with_timing(source_reader, "fits_close_file(source-read-abort)", out_result, event_logger,
                              options.label, options.source_path, "source");
            return false;
        }
        if (event_logger != nullptr &&
            !event_logger->log("create", options.label, options.transformed_path, "transform", -1, -1,
                               "fits_create_file(transform)")) {
            close_with_timing(source_reader, "fits_close_file(source-read-abort)", out_result, event_logger,
                              options.label, options.source_path, "source");
            close_with_timing(transformed_writer, "fits_close_file(transform-abort)", out_result, event_logger,
                              options.label, options.transformed_path, "transform");
            return false;
        }
        fits_create_img(transformed_writer, LONG_IMG, 2, naxes, &status);
        if (!report_fits_error("fits_create_img(transform)", status)) {
            close_with_timing(source_reader, "fits_close_file(source-read-abort)", out_result, event_logger,
                              options.label, options.source_path, "source");
            close_with_timing(transformed_writer, "fits_close_file(transform-abort)", out_result, event_logger,
                              options.label, options.transformed_path, "transform");
            return false;
        }
    }

    const auto read_transform_start = Clock::now();
    int anynul = 0;
    uint64_t checksum = 0;
    for (long y = 0; y < options.height; ++y) {
        long fpixel[2] = {1, y + 1};
        const auto row_read_start = Clock::now();
        fits_read_pix(source_reader, TINT, fpixel, options.width, nullptr, row.data(), &anynul, &status);
        const double row_read_us = duration_us_since(row_read_start);
        out_result->source_read_seconds += row_read_us / 1000000.0;
        source_read_latencies_us.push_back(row_read_us);
        if (!report_fits_error("fits_read_pix(source)", status)) {
            close_with_timing(source_reader, "fits_close_file(source-read-abort)", out_result, event_logger,
                              options.label, options.source_path, "source");
            if (transformed_writer != nullptr) {
                close_with_timing(transformed_writer, "fits_close_file(transform-abort)", out_result, event_logger,
                                  options.label, options.transformed_path, "transform");
            }
            return false;
        }
        const auto transform_compute_start = Clock::now();
        for (long x = 0; x < options.width; ++x) {
            const int32_t transformed = transform_pixel(row[static_cast<size_t>(x)], x, y);
            row[static_cast<size_t>(x)] = transformed;
            checksum += static_cast<uint64_t>(static_cast<uint32_t>(transformed));
        }
        out_result->transform_compute_seconds += duration_us_since(transform_compute_start) / 1000000.0;
        if (!options.skip_transform_write) {
            const auto transform_write_start = Clock::now();
            fits_write_pix(transformed_writer, TINT, fpixel, options.width, row.data(), &status);
            const double transform_write_us = duration_us_since(transform_write_start);
            out_result->transform_write_seconds += transform_write_us / 1000000.0;
            transform_write_latencies_us.push_back(transform_write_us);
            if (!report_fits_error("fits_write_pix(transform)", status)) {
                close_with_timing(source_reader, "fits_close_file(source-read-abort)", out_result, event_logger,
                                  options.label, options.source_path, "source");
                close_with_timing(transformed_writer, "fits_close_file(transform-abort)", out_result, event_logger,
                                  options.label, options.transformed_path, "transform");
                return false;
            }
            if (event_logger != nullptr &&
                !event_logger->log("write_row", options.label, options.transformed_path, "transform", y + 1,
                                   options.width, nullptr, -1, transform_write_us)) {
                close_with_timing(source_reader, "fits_close_file(source-read-abort)", out_result, event_logger,
                                  options.label, options.source_path, "source");
                close_with_timing(transformed_writer, "fits_close_file(transform-abort)", out_result, event_logger,
                                  options.label, options.transformed_path, "transform");
                return false;
            }
            if (!maybe_flush(transformed_writer, options.flush_interval_rows, y + 1, out_result, event_logger,
                             options.label, options.transformed_path, "transform")) {
                close_with_timing(source_reader, "fits_close_file(source-read-abort)", out_result, event_logger,
                                  options.label, options.source_path, "source");
                close_with_timing(transformed_writer, "fits_close_file(transform-abort)", out_result, event_logger,
                                  options.label, options.transformed_path, "transform");
                return false;
            }
        }
    }
    out_result->checksum = checksum;
    out_result->read_transform_seconds = std::chrono::duration<double>(Clock::now() - read_transform_start).count();
    assign_latency_stats(
        source_read_latencies_us,
        &out_result->source_read_ops,
        &out_result->source_read_avg_us,
        &out_result->source_read_p50_us,
        &out_result->source_read_p95_us,
        &out_result->source_read_p99_us);
    assign_latency_stats(
        transform_write_latencies_us,
        &out_result->transform_write_ops,
        &out_result->transform_write_avg_us,
        &out_result->transform_write_p50_us,
        &out_result->transform_write_p95_us,
        &out_result->transform_write_p99_us);

    if (!close_with_timing(source_reader, "fits_close_file(source-read)", out_result, event_logger,
                           options.label, options.source_path, "source")) {
        if (transformed_writer != nullptr) {
            close_with_timing(transformed_writer, "fits_close_file(transform-abort)", out_result, event_logger,
                              options.label, options.transformed_path, "transform");
        }
        return false;
    }
    source_reader = nullptr;

    if (!options.skip_transform_write) {
        if (!close_with_timing(transformed_writer, "fits_close_file(transform)", out_result, event_logger,
                               options.label, options.transformed_path, "transform")) {
            return false;
        }
        transformed_writer = nullptr;
        if (!verify_transformed_output(options, out_result, event_logger)) {
            return false;
        }
    } else {
        out_result->data_ok = true;
    }

    out_result->total_seconds = std::chrono::duration<double>(Clock::now() - total_start).count();
    out_result->ok = out_result->data_ok;
    return out_result->ok;
}

void print_result_line(const SingleCaseOptions& options, const BenchResult& result) {
    std::cout << std::fixed << std::setprecision(6)
        << "RESULT"
        << " workload=pipeline_transform"
        << " mode=single_case"
        << " label=" << options.label
        << " source_path=" << result.source_path
        << " transformed_path=" << result.transformed_path
        << " width=" << result.width
        << " height=" << result.height
        << " image_bytes=" << result.image_bytes
        << " transfer_bytes=" << result.transfer_bytes
        << " logical_write_bytes=" << result.logical_write_bytes
        << " flush_interval_rows=" << options.flush_interval_rows
        << " skip_transform_write=" << (options.skip_transform_write ? 1 : 0)
        << " write_seconds=" << result.write_seconds
        << " read_transform_seconds=" << result.read_transform_seconds
        << " source_read_seconds=" << result.source_read_seconds
        << " transform_compute_seconds=" << result.transform_compute_seconds
        << " transform_write_seconds=" << result.transform_write_seconds
        << " verify_seconds=" << result.verify_seconds
        << " flush_seconds=" << result.flush_seconds
        << " close_seconds=" << result.close_seconds
        << " source_create_close_seconds=" << result.source_create_close_seconds
        << " source_read_close_seconds=" << result.source_read_close_seconds
        << " transform_close_seconds=" << result.transform_close_seconds
        << " verify_close_seconds=" << result.verify_close_seconds
        << " source_write_ops=" << result.source_write_ops
        << " source_read_ops=" << result.source_read_ops
        << " transform_write_ops=" << result.transform_write_ops
        << " verify_read_ops=" << result.verify_read_ops
        << " source_write_avg_us=" << result.source_write_avg_us
        << " source_write_p50_us=" << result.source_write_p50_us
        << " source_write_p95_us=" << result.source_write_p95_us
        << " source_write_p99_us=" << result.source_write_p99_us
        << " source_read_avg_us=" << result.source_read_avg_us
        << " source_read_p50_us=" << result.source_read_p50_us
        << " source_read_p95_us=" << result.source_read_p95_us
        << " source_read_p99_us=" << result.source_read_p99_us
        << " transform_write_avg_us=" << result.transform_write_avg_us
        << " transform_write_p50_us=" << result.transform_write_p50_us
        << " transform_write_p95_us=" << result.transform_write_p95_us
        << " transform_write_p99_us=" << result.transform_write_p99_us
        << " verify_read_avg_us=" << result.verify_read_avg_us
        << " verify_read_p50_us=" << result.verify_read_p50_us
        << " verify_read_p95_us=" << result.verify_read_p95_us
        << " verify_read_p99_us=" << result.verify_read_p99_us
        << " total_seconds=" << result.total_seconds
        << " elapsed_seconds=" << result.total_seconds
        << " checksum=" << result.checksum
        << " verify_checksum=" << result.verify_checksum
        << " flush_count=" << result.flush_count
        << " source_reopen_ok=" << (result.source_reopen_ok ? 1 : 0)
        << " transformed_reopen_ok=" << (result.transformed_reopen_ok ? 1 : 0)
        << " data_ok=" << (result.data_ok ? 1 : 0)
        << std::endl;
}

}  // namespace

int main(int argc, char** argv) {
    if (!has_flag_args(argc, argv)) {
        print_usage(argv[0]);
        return 1;
    }

    SingleCaseOptions options;
    if (!parse_single_case_options(argc, argv, &options)) {
        print_usage(argv[0]);
        return 2;
    }

    EventLogger event_logger;
    EventLogger* event_logger_ptr = nullptr;
    if (!options.event_log_path.empty()) {
        if (!event_logger.open(options.event_log_path)) {
            std::cerr << "[FITS-Bench] failed to open event log: " << options.event_log_path << std::endl;
            return 1;
        }
        event_logger_ptr = &event_logger;
    }

    BenchResult result;
    if (!run_single_case(options, &result, event_logger_ptr)) {
        return 1;
    }
    print_result_line(options, result);
    return 0;
}
