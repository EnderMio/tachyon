#include <fitsio.h>

#include <algorithm>
#include <cerrno>
#include <chrono>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <iostream>
#include <limits>
#include <random>
#include <string>
#include <thread>
#include <unistd.h>
#include <vector>

namespace {

using Clock = std::chrono::steady_clock;

constexpr const char* kDefaultPath = "/tachyon/test_image.fits";
constexpr uint64_t kDefaultImageBytes = 64ULL * 1024ULL * 1024ULL;
constexpr uint64_t kDefaultBlockBytes = 64ULL * 1024ULL;
constexpr uint64_t kDefaultHeaderUpdateIntervalBytes = 16ULL * 1024ULL * 1024ULL;
constexpr uint64_t kDefaultUpdateBytes = 4ULL * 1024ULL;
constexpr uint64_t kDefaultUpdateCount = 1024ULL;
constexpr uint64_t kDefaultSeed = 123ULL;
constexpr uint64_t kDefaultPostCloseSleepMs = 2000ULL;
constexpr size_t kVerifySampleCount = 64;

struct Options {
    std::string path = kDefaultPath;
    std::string mode = "create";
    std::string event_log_path;
    uint64_t image_bytes = kDefaultImageBytes;
    uint64_t block_bytes = kDefaultBlockBytes;
    uint64_t header_update_interval_bytes = kDefaultHeaderUpdateIntervalBytes;
    uint64_t flush_interval_ops = 0;
    uint64_t update_bytes = kDefaultUpdateBytes;
    uint64_t update_count = kDefaultUpdateCount;
    uint64_t seed = kDefaultSeed;
    uint64_t post_close_sleep_ms = kDefaultPostCloseSleepMs;
};

struct Metrics {
    uint64_t logical_write_bytes = 0;
    uint64_t transfer_bytes = 0;
    uint64_t data_write_ops = 0;
    uint64_t header_update_count = 0;
    uint64_t hdu_switch_count = 0;
    uint64_t flush_count = 0;
    uint64_t verify_sample_count = 0;
    double prepare_seconds = 0.0;
    double write_stage_seconds = 0.0;
    double verify_read_seconds = 0.0;
    double flush_seconds = 0.0;
    double close_seconds = 0.0;
    double elapsed_seconds = 0.0;
    bool reopen_ok = false;
    bool keyword_ok = false;
    bool data_ok = false;
};

struct UpdateRecord {
    uint64_t offset_pixels = 0;
    uint64_t length_pixels = 0;
    uint64_t operation_index = 0;
};

struct EventField {
    std::string key;
    std::string value;
    bool quoted = false;
};

EventField string_field(const char* key, const std::string& value) {
    return EventField{key == nullptr ? "" : key, value, true};
}

EventField string_field(const char* key, const char* value) {
    return EventField{key == nullptr ? "" : key, value == nullptr ? "" : value, true};
}

EventField u64_field(const char* key, uint64_t value) {
    return EventField{key == nullptr ? "" : key, std::to_string(value), false};
}

EventField int_field(const char* key, int value) {
    return EventField{key == nullptr ? "" : key, std::to_string(value), false};
}

EventField bool_field(const char* key, bool value) {
    return EventField{key == nullptr ? "" : key, value ? "true" : "false", false};
}

void write_json_string(std::ostream& out, const std::string& value) {
    out << '"';
    for (char ch : value) {
        switch (ch) {
            case '"':
                out << "\\\"";
                break;
            case '\\':
                out << "\\\\";
                break;
            case '\b':
                out << "\\b";
                break;
            case '\f':
                out << "\\f";
                break;
            case '\n':
                out << "\\n";
                break;
            case '\r':
                out << "\\r";
                break;
            case '\t':
                out << "\\t";
                break;
            default:
                if (static_cast<unsigned char>(ch) < 0x20U) {
                    char escaped[8];
                    std::snprintf(escaped, sizeof(escaped), "\\u%04x", static_cast<unsigned int>(static_cast<unsigned char>(ch)));
                    out << escaped;
                } else {
                    out << ch;
                }
                break;
        }
    }
    out << '"';
}

class EventLogger {
public:
    bool initialize(const Options& options) {
        if (options.event_log_path.empty()) {
            return true;
        }

        stream_.open(options.event_log_path, std::ios::out | std::ios::trunc);
        if (!stream_) {
            std::cerr << "[CFITSIO] Failed to open event log path=" << options.event_log_path << std::endl;
            return false;
        }

        enabled_ = true;
        started_ = Clock::now();
        return true;
    }

    void log(const char* event_name,
             const std::string& mode,
             const char* phase,
             std::initializer_list<EventField> fields = {}) {
        if (!enabled_) {
            return;
        }

        stream_ << "{\"ts_us\":" << timestamp_us() << ",\"event\":";
        write_json_string(stream_, event_name == nullptr ? "" : event_name);
        stream_ << ",\"mode\":";
        write_json_string(stream_, mode);
        if (phase != nullptr && phase[0] != '\0') {
            stream_ << ",\"phase\":";
            write_json_string(stream_, phase);
        }

        for (const EventField& field : fields) {
            stream_ << ",\"" << field.key << "\":";
            if (field.quoted) {
                write_json_string(stream_, field.value);
            } else {
                stream_ << field.value;
            }
        }

        stream_ << "}\n";
        stream_.flush();
    }

private:
    uint64_t timestamp_us() const {
        return static_cast<uint64_t>(
            std::chrono::duration_cast<std::chrono::microseconds>(Clock::now() - started_).count()
        );
    }

    std::ofstream stream_;
    Clock::time_point started_ = Clock::now();
    bool enabled_ = false;
};

constexpr int kPrimaryHduNumber = 1;
constexpr int kAuxHduNumber = 2;

bool starts_with(const std::string& value, const std::string& prefix) {
    return value.rfind(prefix, 0) == 0;
}

bool report_fits_error(const char* stage, int status) {
    if (status == 0) {
        return true;
    }
    std::cerr << "[CFITSIO] " << stage << " failed with status " << status << std::endl;
    fits_report_error(stderr, status);
    return false;
}

void log_event(EventLogger* logger,
               const Options& options,
               const char* phase,
               const char* event_name,
               std::initializer_list<EventField> fields = {}) {
    if (logger == nullptr) {
        return;
    }
    logger->log(event_name, options.mode, phase, fields);
}

void log_verify_end(EventLogger* logger,
                    const Options& options,
                    const Metrics& metrics,
                    bool success,
                    const char* reason) {
    log_event(
        logger,
        options,
        "verify",
        "verify_end",
        {
            bool_field("success", success),
            bool_field("reopen_ok", metrics.reopen_ok),
            bool_field("keyword_ok", metrics.keyword_ok),
            bool_field("data_ok", metrics.data_ok),
            u64_field("verify_sample_count", metrics.verify_sample_count),
            string_field("reason", reason)
        }
    );
}

std::string make_create_spec(const std::string& path) {
    if (starts_with(path, "!")) {
        return path;
    }
    return std::string("!") + path;
}

uint64_t clamp_pixels_from_bytes(uint64_t raw_bytes) {
    uint64_t bytes = std::max<uint64_t>(raw_bytes, sizeof(int32_t));
    bytes -= (bytes % sizeof(int32_t));
    if (bytes == 0) {
        bytes = sizeof(int32_t);
    }
    return bytes / sizeof(int32_t);
}

uint64_t elapsed_us_since(Clock::time_point started) {
    return static_cast<uint64_t>(
        std::chrono::duration_cast<std::chrono::microseconds>(Clock::now() - started).count()
    );
}

int32_t base_value(uint64_t pixel_index) {
    const uint64_t mixed = (pixel_index * 1315423911ULL) ^ ((pixel_index + 7ULL) * 2654435761ULL);
    return static_cast<int32_t>((mixed ^ (mixed >> 17U)) & 0x7fffffffU);
}

int32_t updated_value(uint64_t pixel_index, uint64_t operation_index) {
    const uint64_t mixed = (pixel_index * 40503ULL) ^ (operation_index * 2654435761ULL) ^ ((pixel_index + 11ULL) << 7U);
    return static_cast<int32_t>((mixed ^ (mixed >> 13U)) & 0x7fffffffU);
}

uint64_t pick_update_offset(uint64_t operation_index, uint64_t total_pixels, uint64_t update_pixels, uint64_t seed) {
    if (total_pixels <= update_pixels) {
        return 0;
    }
    const uint64_t span = total_pixels - update_pixels;
    const uint64_t mixed = (seed * 11400714819323198485ULL) ^ (operation_index * 14029467366897019727ULL);
    return mixed % (span + 1);
}

std::vector<uint64_t> build_verify_samples(uint64_t total_pixels, uint64_t seed) {
    std::vector<uint64_t> samples;
    if (total_pixels == 0) {
        return samples;
    }

    samples.push_back(0);
    samples.push_back(total_pixels / 2);
    if (total_pixels > 1) {
        samples.push_back(total_pixels - 1);
    }

    std::mt19937_64 generator(seed ^ 0x9e3779b97f4a7c15ULL);
    const size_t desired = static_cast<size_t>(std::min<uint64_t>(kVerifySampleCount, total_pixels));
    while (samples.size() < desired) {
        samples.push_back(generator() % total_pixels);
    }

    std::sort(samples.begin(), samples.end());
    samples.erase(std::unique(samples.begin(), samples.end()), samples.end());
    return samples;
}

bool parse_u64(const std::string& raw, uint64_t* out_value) {
    if (out_value == nullptr) {
        return false;
    }
    char* end = nullptr;
    errno = 0;
    const unsigned long long parsed = std::strtoull(raw.c_str(), &end, 10);
    if (errno != 0 || end == raw.c_str() || *end != '\0') {
        return false;
    }
    *out_value = static_cast<uint64_t>(parsed);
    return true;
}

void print_usage(const char* argv0) {
    std::cerr
        << "Usage: " << argv0 << " [path] [options]\n"
        << "Options:\n"
        << "  --path <path>\n"
        << "  --mode <create|update>\n"
        << "  --event-log <path>\n"
        << "  --image-bytes <bytes>\n"
        << "  --block-bytes <bytes>\n"
        << "  --header-update-interval-bytes <bytes>\n"
        << "  --flush-interval-ops <count>\n"
        << "  --update-bytes <bytes>\n"
        << "  --update-count <count>\n"
        << "  --seed <value>\n"
        << "  --post-close-sleep-ms <ms>\n"
        << "  --reopen-wait-ms <ms>\n"
        << "  --overwrite\n";
}

bool parse_options(int argc, char** argv, Options* options) {
    if (options == nullptr) {
        return false;
    }

    bool path_explicit = false;
    for (int index = 1; index < argc; ++index) {
        const std::string arg = argv[index];
        if (!arg.empty() && arg[0] != '-') {
            options->path = arg;
            path_explicit = true;
            continue;
        }
        if (arg == "--path") {
            if (index + 1 >= argc) {
                print_usage(argv[0]);
                return false;
            }
            options->path = argv[++index];
            path_explicit = true;
            continue;
        }
        if (arg == "--mode") {
            if (index + 1 >= argc) {
                print_usage(argv[0]);
                return false;
            }
            options->mode = argv[++index];
            continue;
        }
        if (arg == "--event-log") {
            if (index + 1 >= argc) {
                print_usage(argv[0]);
                return false;
            }
            options->event_log_path = argv[++index];
            continue;
        }
        if (arg == "--image-bytes") {
            if (index + 1 >= argc || !parse_u64(argv[++index], &options->image_bytes)) {
                print_usage(argv[0]);
                return false;
            }
            continue;
        }
        if (arg == "--block-bytes") {
            if (index + 1 >= argc || !parse_u64(argv[++index], &options->block_bytes)) {
                print_usage(argv[0]);
                return false;
            }
            continue;
        }
        if (arg == "--header-update-interval-bytes") {
            if (index + 1 >= argc || !parse_u64(argv[++index], &options->header_update_interval_bytes)) {
                print_usage(argv[0]);
                return false;
            }
            continue;
        }
        if (arg == "--flush-interval-ops") {
            if (index + 1 >= argc || !parse_u64(argv[++index], &options->flush_interval_ops)) {
                print_usage(argv[0]);
                return false;
            }
            continue;
        }
        if (arg == "--update-bytes") {
            if (index + 1 >= argc || !parse_u64(argv[++index], &options->update_bytes)) {
                print_usage(argv[0]);
                return false;
            }
            continue;
        }
        if (arg == "--update-count") {
            if (index + 1 >= argc || !parse_u64(argv[++index], &options->update_count)) {
                print_usage(argv[0]);
                return false;
            }
            continue;
        }
        if (arg == "--seed") {
            if (index + 1 >= argc || !parse_u64(argv[++index], &options->seed)) {
                print_usage(argv[0]);
                return false;
            }
            continue;
        }
        if (arg == "--post-close-sleep-ms" || arg == "--reopen-wait-ms") {
            if (index + 1 >= argc || !parse_u64(argv[++index], &options->post_close_sleep_ms)) {
                print_usage(argv[0]);
                return false;
            }
            continue;
        }
        if (arg == "--overwrite") {
            continue;
        }

        std::cerr << "Unknown argument: " << arg << std::endl;
        print_usage(argv[0]);
        return false;
    }

    if (!path_explicit && options->path == kDefaultPath) {
        options->path = "/tachyon/test_image_" + std::to_string(static_cast<long long>(getpid())) + ".fits";
    }
    if (options->mode != "create" && options->mode != "update") {
        std::cerr << "Unsupported mode: " << options->mode << std::endl;
        return false;
    }
    return true;
}
bool update_keywords(fitsfile* fptr,
                     const Options& options,
                     const Metrics& metrics,
                     uint64_t last_offset_bytes,
                     EventLogger* logger,
                     const char* phase) {
    int status = 0;
    long header_updates = static_cast<long>(std::min<uint64_t>(metrics.header_update_count, static_cast<uint64_t>(std::numeric_limits<long>::max())));
    long data_ops = static_cast<long>(std::min<uint64_t>(metrics.data_write_ops, static_cast<uint64_t>(std::numeric_limits<long>::max())));
    long flush_count = static_cast<long>(std::min<uint64_t>(metrics.flush_count, static_cast<uint64_t>(std::numeric_limits<long>::max())));
    long block_bytes = static_cast<long>(std::min<uint64_t>(options.block_bytes, static_cast<uint64_t>(std::numeric_limits<long>::max())));
    long update_bytes = static_cast<long>(std::min<uint64_t>(options.update_bytes, static_cast<uint64_t>(std::numeric_limits<long>::max())));
    long last_offset = static_cast<long>(std::min<uint64_t>(last_offset_bytes, static_cast<uint64_t>(std::numeric_limits<long>::max())));
    long seed = static_cast<long>(std::min<uint64_t>(options.seed, static_cast<uint64_t>(std::numeric_limits<long>::max())));
    char mode_buf[16];
    std::snprintf(mode_buf, sizeof(mode_buf), "%s", options.mode.c_str());

    fits_update_key(fptr, TSTRING, const_cast<char*>("WORKMODE"), mode_buf, nullptr, &status);
    if (!report_fits_error("fits_update_key(WORKMODE)", status)) {
        return false;
    }
    fits_update_key(fptr, TLONG, const_cast<char*>("HDRUPD"), &header_updates, nullptr, &status);
    if (!report_fits_error("fits_update_key(HDRUPD)", status)) {
        return false;
    }
    fits_update_key(fptr, TLONG, const_cast<char*>("DATAOPS"), &data_ops, nullptr, &status);
    if (!report_fits_error("fits_update_key(DATAOPS)", status)) {
        return false;
    }
    fits_update_key(fptr, TLONG, const_cast<char*>("FLSHCNT"), &flush_count, nullptr, &status);
    if (!report_fits_error("fits_update_key(FLSHCNT)", status)) {
        return false;
    }
    fits_update_key(fptr, TLONG, const_cast<char*>("BLKBYTES"), &block_bytes, nullptr, &status);
    if (!report_fits_error("fits_update_key(BLKBYTES)", status)) {
        return false;
    }
    fits_update_key(fptr, TLONG, const_cast<char*>("UPDBYTES"), &update_bytes, nullptr, &status);
    if (!report_fits_error("fits_update_key(UPDBYTES)", status)) {
        return false;
    }
    fits_update_key(fptr, TLONG, const_cast<char*>("LASTOFF"), &last_offset, nullptr, &status);
    if (!report_fits_error("fits_update_key(LASTOFF)", status)) {
        return false;
    }
    fits_update_key(fptr, TLONG, const_cast<char*>("SEED"), &seed, nullptr, &status);
    if (!report_fits_error("fits_update_key(SEED)", status)) {
        return false;
    }

    log_event(
        logger,
        options,
        phase,
        "header_update",
        {
            string_field("kind", "workload_keywords"),
            u64_field("header_update_count", metrics.header_update_count),
            u64_field("data_write_ops", metrics.data_write_ops),
            u64_field("flush_count", metrics.flush_count),
            u64_field("last_offset_bytes", last_offset_bytes),
            u64_field("block_bytes", options.block_bytes),
            u64_field("update_bytes", options.update_bytes)
        }
    );
    return true;
}

bool flush_if_needed(fitsfile* fptr,
                     const Options& options,
                     Metrics* metrics,
                     EventLogger* logger,
                     const char* phase) {
    if (metrics == nullptr) {
        return false;
    }
    if (options.flush_interval_ops == 0 || metrics->data_write_ops % options.flush_interval_ops != 0) {
        return true;
    }

    int status = 0;
    const auto started = Clock::now();
    fits_flush_file(fptr, &status);
    const uint64_t duration_us = elapsed_us_since(started);
    metrics->flush_seconds += std::chrono::duration<double>(Clock::now() - started).count();
    metrics->flush_count += 1;
    log_event(
        logger,
        options,
        phase,
        "fits_flush_file",
        {
            int_field("status", status),
            u64_field("flush_count", metrics->flush_count),
            u64_field("data_write_ops", metrics->data_write_ops),
            u64_field("duration_us", duration_us)
        }
    );
    return report_fits_error("fits_flush_file", status);
}

bool move_to_hdu(fitsfile* fptr,
                 const Options& options,
                 int target_hdu,
                 Metrics* metrics,
                 EventLogger* logger,
                 const char* phase,
                 const char* stage) {
    if (fptr == nullptr || metrics == nullptr) {
        return false;
    }

    int current_hdu = 0;
    fits_get_hdu_num(fptr, &current_hdu);
    if (current_hdu == target_hdu) {
        return true;
    }

    int status = 0;
    int hdu_type = 0;
    const auto started = Clock::now();
    fits_movabs_hdu(fptr, target_hdu, &hdu_type, &status);
    const uint64_t duration_us = elapsed_us_since(started);
    if (!report_fits_error(stage, status)) {
        return false;
    }

    metrics->hdu_switch_count += 1;
    log_event(
        logger,
        options,
        phase,
        "hdu_switch",
        {
            string_field("stage", stage),
            int_field("from_hdu", current_hdu),
            int_field("to_hdu", target_hdu),
            int_field("hdu_type", hdu_type),
            u64_field("hdu_switch_count", metrics->hdu_switch_count),
            u64_field("duration_us", duration_us)
        }
    );
    return true;
}

bool ensure_update_aux_hdu(fitsfile* fptr,
                           const Options& options,
                           Metrics* metrics,
                           EventLogger* logger) {
    if (fptr == nullptr || metrics == nullptr) {
        return false;
    }

    int status = 0;
    int num_hdus = 0;
    fits_get_num_hdus(fptr, &num_hdus, &status);
    if (!report_fits_error("fits_get_num_hdus(update)", status)) {
        return false;
    }

    if (num_hdus < kAuxHduNumber) {
        long aux_naxes[1] = {1};
        const auto create_aux_started = Clock::now();
        fits_create_img(fptr, BYTE_IMG, 1, aux_naxes, &status);
        const uint64_t create_aux_duration_us = elapsed_us_since(create_aux_started);
        if (!report_fits_error("fits_create_img(update_aux)", status)) {
            return false;
        }
        log_event(
            logger,
            options,
            "update",
            "fits_create_img",
            {
                string_field("purpose", "update_aux"),
                int_field("bitpix", BYTE_IMG),
                int_field("naxis", 1),
                u64_field("axis0_pixels", 1),
                u64_field("duration_us", create_aux_duration_us)
            }
        );

        char extname[] = "UPDAUX";
        fits_update_key(fptr, TSTRING, const_cast<char*>("EXTNAME"), extname, nullptr, &status);
        if (!report_fits_error("fits_update_key(EXTNAME)", status)) {
            return false;
        }
        log_event(
            logger,
            options,
            "update",
            "header_update",
            {
                string_field("kind", "aux_metadata"),
                string_field("key", "EXTNAME"),
                string_field("value", extname)
            }
        );
    }

    return move_to_hdu(
        fptr,
        options,
        kPrimaryHduNumber,
        metrics,
        logger,
        "update",
        "fits_movabs_hdu(update->primary)"
    );
}

bool touch_aux_hdu(fitsfile* fptr,
                   const Options& options,
                   uint64_t operation_index,
                   EventLogger* logger) {
    if (fptr == nullptr) {
        return false;
    }

    int status = 0;
    long aux_operation = static_cast<long>(
        std::min<uint64_t>(operation_index, static_cast<uint64_t>(std::numeric_limits<long>::max()))
    );
    fits_update_key(fptr, TLONG, const_cast<char*>("AUXOP"), &aux_operation, nullptr, &status);
    if (!report_fits_error("fits_update_key(AUXOP)", status)) {
        return false;
    }

    log_event(
        logger,
        options,
        "update",
        "header_update",
        {
            string_field("kind", "aux_metadata"),
            string_field("key", "AUXOP"),
            u64_field("operation_index", operation_index)
        }
    );
    return true;
}

bool verify_keywords(fitsfile* fptr, const Options& options, const Metrics& metrics) {
    int status = 0;
    char mode_buf[16] = {0};
    long header_updates = -1;
    long data_ops = -1;
    long flush_count = -1;

    fits_read_key(fptr, TSTRING, const_cast<char*>("WORKMODE"), mode_buf, nullptr, &status);
    if (!report_fits_error("fits_read_key(WORKMODE)", status)) {
        return false;
    }
    fits_read_key(fptr, TLONG, const_cast<char*>("HDRUPD"), &header_updates, nullptr, &status);
    if (!report_fits_error("fits_read_key(HDRUPD)", status)) {
        return false;
    }
    fits_read_key(fptr, TLONG, const_cast<char*>("DATAOPS"), &data_ops, nullptr, &status);
    if (!report_fits_error("fits_read_key(DATAOPS)", status)) {
        return false;
    }
    fits_read_key(fptr, TLONG, const_cast<char*>("FLSHCNT"), &flush_count, nullptr, &status);
    if (!report_fits_error("fits_read_key(FLSHCNT)", status)) {
        return false;
    }

    return std::string(mode_buf) == options.mode &&
           static_cast<uint64_t>(header_updates) == metrics.header_update_count &&
           static_cast<uint64_t>(data_ops) == metrics.data_write_ops &&
           static_cast<uint64_t>(flush_count) == metrics.flush_count;
}

bool verify_data(fitsfile* fptr,
                 const Options& options,
                 const std::vector<UpdateRecord>& updates,
                 uint64_t total_pixels,
                 Metrics* metrics,
                 EventLogger* logger) {
    if (metrics == nullptr) {
        return false;
    }

    const auto verify_started = Clock::now();
    const std::vector<uint64_t> samples = build_verify_samples(total_pixels, options.seed);
    metrics->verify_sample_count = samples.size();

    int status = 0;
    int anynul = 0;
    for (uint64_t sample : samples) {
        int32_t actual = 0;
        const auto read_started = Clock::now();
        fits_read_img(fptr, TINT, static_cast<LONGLONG>(sample + 1), 1, nullptr, &actual, &anynul, &status);
        const uint64_t read_duration_us = elapsed_us_since(read_started);
        if (!report_fits_error("fits_read_img(sample)", status)) {
            return false;
        }
        log_event(
            logger,
            options,
            "verify",
            "data_read",
            {
                u64_field("offset_pixels", sample),
                u64_field("offset_bytes", sample * sizeof(int32_t)),
                u64_field("length_pixels", 1),
                u64_field("length_bytes", sizeof(int32_t)),
                u64_field("duration_us", read_duration_us)
            }
        );

        int32_t expected = base_value(sample);
        if (options.mode == "update") {
            for (const UpdateRecord& record : updates) {
                if (sample >= record.offset_pixels && sample < record.offset_pixels + record.length_pixels) {
                    expected = updated_value(sample, record.operation_index);
                }
            }
        }

        if (actual != expected) {
            std::cerr << "[CFITSIO] Data mismatch at pixel=" << sample
                      << " expected=" << expected
                      << " actual=" << actual << std::endl;
            return false;
        }
    }

    metrics->verify_read_seconds = std::chrono::duration<double>(Clock::now() - verify_started).count();
    return true;
}

bool create_image_file(const Options& options,
                       Metrics* metrics,
                       std::vector<UpdateRecord>* update_records,
                       double* prepare_seconds_out,
                       EventLogger* logger,
                       const char* phase) {
    if (metrics == nullptr || update_records == nullptr || prepare_seconds_out == nullptr) {
        return false;
    }

    const uint64_t total_pixels = clamp_pixels_from_bytes(options.image_bytes);
    const uint64_t block_pixels = std::max<uint64_t>(1, clamp_pixels_from_bytes(options.block_bytes));
    std::vector<int32_t> buffer(static_cast<size_t>(std::min<uint64_t>(block_pixels, total_pixels)), 0);

    fitsfile* fptr = nullptr;
    int status = 0;
    const auto started = Clock::now();

    const std::string create_spec = make_create_spec(options.path);
    const auto create_started = Clock::now();
    fits_create_file(&fptr, create_spec.c_str(), &status);
    const uint64_t create_duration_us = elapsed_us_since(create_started);
    log_event(
        logger,
        options,
        phase,
        "fits_create_file",
        {
            string_field("path", options.path),
            string_field("create_spec", create_spec),
            int_field("status", status),
            u64_field("duration_us", create_duration_us)
        }
    );
    if (!report_fits_error("fits_create_file", status)) {
        return false;
    }

    long naxes[1] = {static_cast<long>(total_pixels)};
    const auto create_img_started = Clock::now();
    fits_create_img(fptr, LONG_IMG, 1, naxes, &status);
    const uint64_t create_img_duration_us = elapsed_us_since(create_img_started);
    log_event(
        logger,
        options,
        phase,
        "fits_create_img",
        {
            int_field("bitpix", LONG_IMG),
            int_field("naxis", 1),
            u64_field("axis0_pixels", total_pixels),
            u64_field("image_bytes", total_pixels * sizeof(int32_t)),
            u64_field("duration_us", create_img_duration_us)
        }
    );
    if (!report_fits_error("fits_create_img", status)) {
        fits_close_file(fptr, &status);
        return false;
    }

    uint64_t written_pixels = 0;
    uint64_t next_header_threshold = options.header_update_interval_bytes == 0
        ? std::numeric_limits<uint64_t>::max()
        : options.header_update_interval_bytes;

    while (written_pixels < total_pixels) {
        const uint64_t chunk_pixels = std::min<uint64_t>(buffer.size(), total_pixels - written_pixels);
        const uint64_t chunk_offset_pixels = written_pixels;
        for (uint64_t offset = 0; offset < chunk_pixels; ++offset) {
            buffer[static_cast<size_t>(offset)] = base_value(written_pixels + offset);
        }

        const auto data_write_started = Clock::now();
        fits_write_img(
            fptr,
            TINT,
            static_cast<LONGLONG>(written_pixels + 1),
            static_cast<LONGLONG>(chunk_pixels),
            buffer.data(),
            &status
        );
        const uint64_t data_write_duration_us = elapsed_us_since(data_write_started);
        if (!report_fits_error("fits_write_img(create)", status)) {
            fits_close_file(fptr, &status);
            return false;
        }

        written_pixels += chunk_pixels;
        metrics->data_write_ops += 1;
        metrics->logical_write_bytes += chunk_pixels * sizeof(int32_t);
        metrics->transfer_bytes = metrics->logical_write_bytes;
        log_event(
            logger,
            options,
            phase,
            "data_write",
            {
                u64_field("offset_pixels", chunk_offset_pixels),
                u64_field("length_pixels", chunk_pixels),
                u64_field("offset_bytes", chunk_offset_pixels * sizeof(int32_t)),
                u64_field("length_bytes", chunk_pixels * sizeof(int32_t)),
                u64_field("data_write_ops", metrics->data_write_ops),
                u64_field("duration_us", data_write_duration_us)
            }
        );

        while (metrics->logical_write_bytes >= next_header_threshold) {
            metrics->header_update_count += 1;
            if (!update_keywords(fptr, options, *metrics, written_pixels * sizeof(int32_t), logger, phase)) {
                fits_close_file(fptr, &status);
                return false;
            }
            if (next_header_threshold > std::numeric_limits<uint64_t>::max() - options.header_update_interval_bytes) {
                next_header_threshold = std::numeric_limits<uint64_t>::max();
            } else {
                next_header_threshold += options.header_update_interval_bytes;
            }
        }

        if (!flush_if_needed(fptr, options, metrics, logger, phase)) {
            fits_close_file(fptr, &status);
            return false;
        }
    }

    metrics->header_update_count += 1;
    if (!update_keywords(fptr, options, *metrics, metrics->logical_write_bytes, logger, phase)) {
        fits_close_file(fptr, &status);
        return false;
    }

    const auto close_started = Clock::now();
    fits_close_file(fptr, &status);
    const uint64_t close_duration_us = elapsed_us_since(close_started);
    metrics->close_seconds += std::chrono::duration<double>(Clock::now() - close_started).count();
    log_event(
        logger,
        options,
        phase,
        "fits_close_file",
        {
            int_field("status", status),
            u64_field("data_write_ops", metrics->data_write_ops),
            u64_field("header_update_count", metrics->header_update_count),
            u64_field("flush_count", metrics->flush_count),
            u64_field("duration_us", close_duration_us)
        }
    );
    if (!report_fits_error("fits_close_file(create)", status)) {
        return false;
    }

    *prepare_seconds_out = std::chrono::duration<double>(Clock::now() - started).count();
    return true;
}

bool run_update_stage(const Options& options,
                      Metrics* metrics,
                      std::vector<UpdateRecord>* update_records,
                      double* write_seconds_out,
                      EventLogger* logger) {
    if (metrics == nullptr || update_records == nullptr || write_seconds_out == nullptr) {
        return false;
    }

    const uint64_t total_pixels = clamp_pixels_from_bytes(options.image_bytes);
    const uint64_t update_pixels = std::max<uint64_t>(1, clamp_pixels_from_bytes(options.update_bytes));
    std::vector<int32_t> buffer(static_cast<size_t>(std::min<uint64_t>(update_pixels, total_pixels)), 0);

    fitsfile* fptr = nullptr;
    int status = 0;
    const auto open_started = Clock::now();
    fits_open_file(&fptr, options.path.c_str(), READWRITE, &status);
    log_event(
        logger,
        options,
        "update",
        "fits_open_file",
        {
            string_field("purpose", "update"),
            int_field("status", status),
            u64_field("duration_us", elapsed_us_since(open_started))
        }
    );
    if (!report_fits_error("fits_open_file(update)", status)) {
        return false;
    }
    if (!ensure_update_aux_hdu(fptr, options, metrics, logger)) {
        fits_close_file(fptr, &status);
        return false;
    }

    const auto started = Clock::now();
    uint64_t logical_update_bytes = 0;
    uint64_t next_header_threshold = options.header_update_interval_bytes == 0
        ? std::numeric_limits<uint64_t>::max()
        : options.header_update_interval_bytes;

    for (uint64_t operation_index = 1; operation_index <= options.update_count; ++operation_index) {
        const uint64_t chunk_pixels = std::min<uint64_t>(buffer.size(), total_pixels);
        const uint64_t offset_pixels = pick_update_offset(operation_index, total_pixels, chunk_pixels, options.seed);
        for (uint64_t offset = 0; offset < chunk_pixels; ++offset) {
            const uint64_t pixel_index = offset_pixels + offset;
            buffer[static_cast<size_t>(offset)] = updated_value(pixel_index, operation_index);
        }

        if (!move_to_hdu(fptr, options, kAuxHduNumber, metrics, logger, "update", "fits_movabs_hdu(update->aux)")) {
            fits_close_file(fptr, &status);
            return false;
        }
        if (!touch_aux_hdu(fptr, options, operation_index, logger)) {
            fits_close_file(fptr, &status);
            return false;
        }
        if (!move_to_hdu(fptr, options, kPrimaryHduNumber, metrics, logger, "update", "fits_movabs_hdu(aux->primary)")) {
            fits_close_file(fptr, &status);
            return false;
        }

        const auto data_write_started = Clock::now();
        fits_write_img(
            fptr,
            TINT,
            static_cast<LONGLONG>(offset_pixels + 1),
            static_cast<LONGLONG>(chunk_pixels),
            buffer.data(),
            &status
        );
        const uint64_t data_write_duration_us = elapsed_us_since(data_write_started);
        if (!report_fits_error("fits_write_img(update)", status)) {
            fits_close_file(fptr, &status);
            return false;
        }

        update_records->push_back(UpdateRecord{offset_pixels, chunk_pixels, operation_index});
        metrics->data_write_ops += 1;
        metrics->logical_write_bytes += chunk_pixels * sizeof(int32_t);
        metrics->transfer_bytes = metrics->logical_write_bytes;
        logical_update_bytes += chunk_pixels * sizeof(int32_t);
        log_event(
            logger,
            options,
            "update",
            "data_write",
            {
                u64_field("operation_index", operation_index),
                u64_field("offset_pixels", offset_pixels),
                u64_field("length_pixels", chunk_pixels),
                u64_field("offset_bytes", offset_pixels * sizeof(int32_t)),
                u64_field("length_bytes", chunk_pixels * sizeof(int32_t)),
                u64_field("data_write_ops", metrics->data_write_ops),
                u64_field("duration_us", data_write_duration_us)
            }
        );

        while (logical_update_bytes >= next_header_threshold) {
            metrics->header_update_count += 1;
            if (!update_keywords(fptr, options, *metrics, offset_pixels * sizeof(int32_t), logger, "update")) {
                fits_close_file(fptr, &status);
                return false;
            }
            if (next_header_threshold > std::numeric_limits<uint64_t>::max() - options.header_update_interval_bytes) {
                next_header_threshold = std::numeric_limits<uint64_t>::max();
            } else {
                next_header_threshold += options.header_update_interval_bytes;
            }
        }

        if (!flush_if_needed(fptr, options, metrics, logger, "update")) {
            fits_close_file(fptr, &status);
            return false;
        }
    }

    metrics->header_update_count += 1;
    if (!update_keywords(fptr, options, *metrics, metrics->logical_write_bytes, logger, "update")) {
        fits_close_file(fptr, &status);
        return false;
    }

    const auto close_started = Clock::now();
    fits_close_file(fptr, &status);
    const uint64_t close_duration_us = elapsed_us_since(close_started);
    metrics->close_seconds += std::chrono::duration<double>(Clock::now() - close_started).count();
    log_event(
        logger,
        options,
        "update",
        "fits_close_file",
        {
            int_field("status", status),
            u64_field("data_write_ops", metrics->data_write_ops),
            u64_field("header_update_count", metrics->header_update_count),
            u64_field("flush_count", metrics->flush_count),
            u64_field("duration_us", close_duration_us)
        }
    );
    if (!report_fits_error("fits_close_file(update)", status)) {
        return false;
    }

    *write_seconds_out = std::chrono::duration<double>(Clock::now() - started).count();
    return true;
}

bool verify_image(const Options& options,
                  const Metrics& expected_metrics,
                  const std::vector<UpdateRecord>& updates,
                  Metrics* metrics,
                  EventLogger* logger) {
    if (metrics == nullptr) {
        return false;
    }

    if (options.post_close_sleep_ms > 0) {
        std::this_thread::sleep_for(std::chrono::milliseconds(options.post_close_sleep_ms));
    }

    log_event(
        logger,
        options,
        "verify",
        "verify_start",
        {
            string_field("path", options.path),
            u64_field("image_bytes", options.image_bytes),
            u64_field("post_close_sleep_ms", options.post_close_sleep_ms)
        }
    );

    fitsfile* fptr = nullptr;
    int status = 0;
    const auto open_started = Clock::now();
    fits_open_file(&fptr, options.path.c_str(), READONLY, &status);
    log_event(
        logger,
        options,
        "verify",
        "fits_open_file",
        {
            string_field("purpose", "verify"),
            int_field("status", status),
            u64_field("duration_us", elapsed_us_since(open_started))
        }
    );
    if (!report_fits_error("fits_open_file(verify)", status)) {
        log_verify_end(logger, options, *metrics, false, "fits_open_file");
        return false;
    }
    metrics->reopen_ok = true;

    int naxis = 0;
    long naxes[1] = {0};
    fits_get_img_dim(fptr, &naxis, &status);
    if (!report_fits_error("fits_get_img_dim", status)) {
        fits_close_file(fptr, &status);
        log_verify_end(logger, options, *metrics, false, "fits_get_img_dim");
        return false;
    }
    fits_get_img_size(fptr, 1, naxes, &status);
    if (!report_fits_error("fits_get_img_size", status)) {
        fits_close_file(fptr, &status);
        log_verify_end(logger, options, *metrics, false, "fits_get_img_size");
        return false;
    }

    const uint64_t total_pixels = clamp_pixels_from_bytes(options.image_bytes);
    if (naxis != 1 || static_cast<uint64_t>(naxes[0]) != total_pixels) {
        std::cerr << "[CFITSIO] Unexpected image shape: naxis=" << naxis
                  << " size=" << naxes[0]
                  << " expected=" << total_pixels << std::endl;
        fits_close_file(fptr, &status);
        log_verify_end(logger, options, *metrics, false, "unexpected_image_shape");
        return false;
    }

    metrics->keyword_ok = verify_keywords(fptr, options, expected_metrics);
    if (!metrics->keyword_ok) {
        std::cerr << "[CFITSIO] Keyword verification failed." << std::endl;
        fits_close_file(fptr, &status);
        log_verify_end(logger, options, *metrics, false, "keyword_verification_failed");
        return false;
    }

    metrics->data_ok = verify_data(fptr, options, updates, total_pixels, metrics, logger);
    if (!metrics->data_ok) {
        fits_close_file(fptr, &status);
        log_verify_end(logger, options, *metrics, false, "data_verification_failed");
        return false;
    }

    const auto close_started = Clock::now();
    fits_close_file(fptr, &status);
    const uint64_t close_duration_us = elapsed_us_since(close_started);
    log_event(
        logger,
        options,
        "verify",
        "fits_close_file",
        {
            int_field("status", status),
            bool_field("reopen_ok", metrics->reopen_ok),
            bool_field("keyword_ok", metrics->keyword_ok),
            bool_field("data_ok", metrics->data_ok),
            u64_field("duration_us", close_duration_us)
        }
    );
    if (!report_fits_error("fits_close_file(verify)", status)) {
        log_verify_end(logger, options, *metrics, false, "fits_close_file");
        return false;
    }
    log_verify_end(logger, options, *metrics, true, "ok");
    return true;
}

bool run_workload(const Options& options, Metrics* metrics) {
    if (metrics == nullptr) {
        return false;
    }

    EventLogger logger;
    if (!logger.initialize(options)) {
        return false;
    }

    const auto total_started = Clock::now();
    std::vector<UpdateRecord> updates;

    if (options.mode == "create") {
        if (!create_image_file(options, metrics, &updates, &metrics->write_stage_seconds, &logger, "create")) {
            return false;
        }
    } else {
        Metrics prepare_metrics;
        Options prepare_options = options;
        prepare_options.flush_interval_ops = 0;
        if (!create_image_file(
                prepare_options,
                &prepare_metrics,
                &updates,
                &metrics->prepare_seconds,
                &logger,
                "prepare")) {
            return false;
        }
        metrics->close_seconds = 0.0;
        metrics->flush_seconds = 0.0;
        metrics->logical_write_bytes = 0;
        metrics->transfer_bytes = 0;
        metrics->data_write_ops = 0;
        metrics->header_update_count = 0;
        metrics->flush_count = 0;
        updates.clear();
        if (!run_update_stage(options, metrics, &updates, &metrics->write_stage_seconds, &logger)) {
            return false;
        }
    }

    const Metrics expected = *metrics;
    if (!verify_image(options, expected, updates, metrics, &logger)) {
        return false;
    }

    metrics->elapsed_seconds = std::chrono::duration<double>(Clock::now() - total_started).count();
    return true;
}

void print_result(const Options& options, const Metrics& metrics) {
    const double mib = 1024.0 * 1024.0;
    const double application_write_throughput = metrics.elapsed_seconds > 0.0
        ? static_cast<double>(metrics.logical_write_bytes) / mib / metrics.elapsed_seconds
        : 0.0;
    const double write_stage_throughput = metrics.write_stage_seconds > 0.0
        ? static_cast<double>(metrics.logical_write_bytes) / mib / metrics.write_stage_seconds
        : 0.0;

    std::cout
        << "RESULT"
        << " workload=" << options.mode
        << " mode=" << options.mode
        << " path=" << options.path
        << " image_bytes=" << options.image_bytes
        << " block_bytes=" << options.block_bytes
        << " update_bytes=" << options.update_bytes
        << " update_count=" << options.update_count
        << " seed=" << options.seed
        << " flush_interval_ops=" << options.flush_interval_ops
        << " header_update_interval_bytes=" << options.header_update_interval_bytes
        << " post_close_sleep_ms=" << options.post_close_sleep_ms
        << " reopen_wait_ms=" << options.post_close_sleep_ms
        << " elapsed_seconds=" << metrics.elapsed_seconds
        << " prepare_seconds=" << metrics.prepare_seconds
        << " write_stage_seconds=" << metrics.write_stage_seconds
        << " verify_read_seconds=" << metrics.verify_read_seconds
        << " flush_seconds=" << metrics.flush_seconds
        << " close_seconds=" << metrics.close_seconds
        << " transfer_bytes=" << metrics.transfer_bytes
        << " logical_write_bytes=" << metrics.logical_write_bytes
        << " application_write_throughput_mib_per_s=" << application_write_throughput
        << " write_stage_throughput_mib_per_s=" << write_stage_throughput
        << " data_write_ops=" << metrics.data_write_ops
        << " header_update_count=" << metrics.header_update_count
        << " hdu_switch_count=" << metrics.hdu_switch_count
        << " flush_count=" << metrics.flush_count
        << " verify_sample_count=" << metrics.verify_sample_count
        << " reopen_ok=" << (metrics.reopen_ok ? 1 : 0)
        << " keyword_ok=" << (metrics.keyword_ok ? 1 : 0)
        << " data_ok=" << (metrics.data_ok ? 1 : 0)
        << std::endl;
}

}  // namespace

int main(int argc, char** argv) {
    Options options;
    if (!parse_options(argc, argv, &options)) {
        return 2;
    }

    Metrics metrics;
    if (!run_workload(options, &metrics)) {
        return 1;
    }

    std::cout << "[CFITSIO] SUCCESS mode=" << options.mode
              << " path=" << options.path << std::endl;
    print_result(options, metrics);
    return 0;
}
