#define _LARGEFILE64_SOURCE

#include <fcntl.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <unistd.h>

#include <cerrno>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <iostream>
#include <limits>
#include <map>
#include <stdexcept>
#include <string>
#include <string_view>
#include <thread>
#include <vector>

namespace {

using Clock = std::chrono::steady_clock;

const std::vector<std::string> kApiNames = {
    "open",
    "open64",
    "read",
    "write",
    "lseek",
    "lseek64",
    "close",
    "fsync",
    "fdatasync",
    "unlink",
    "unlinkat",
    "remove",
    "access",
    "fstat",
    "fstat64",
    "stat",
};

struct Options {
    std::string case_name = "write";
    std::string path;
    std::string json_out;
    std::string samples_out;
    uint64_t iterations = 1000;
    size_t bytes_per_op = 4096;
    size_t alignment = 4096;
    std::string warmup_mode = "cold";
    std::string file_mode = "create";
    std::string ready_file;
    std::string resume_file;
    uint64_t pause_timeout_ms = 300000;
    bool prewarm_only = false;
};

struct Counts {
    std::map<std::string, uint64_t> values;

    Counts() {
        for (const auto& name : kApiNames) {
            values[name] = 0;
        }
    }

    void add(const std::string& name) {
        values[name] += 1;
    }
};

struct WarmupResult {
    std::string mode = "cold";
    uint64_t bytes = 0;
    size_t step_bytes = 0;
    double us = 0.0;
};

struct LatencySample {
    std::string api;
    uint64_t sample_index = 0;
    double latency_us = 0.0;
};

struct SampleRecorder {
    std::vector<LatencySample>* samples = nullptr;

    void add(const std::string& api, uint64_t sample_index, double latency_us) {
        if (samples == nullptr) {
            return;
        }
        samples->push_back(LatencySample{api, sample_index, latency_us});
    }

    template <typename Fn>
    void measure(const std::string& api, uint64_t sample_index, Fn&& fn) {
        if (samples == nullptr) {
            fn();
            return;
        }
        const auto op_start = Clock::now();
        fn();
        const auto op_end = Clock::now();
        const double latency_us = std::chrono::duration<double, std::micro>(op_end - op_start).count();
        add(api, sample_index, latency_us);
    }
};

struct AlignedBuffer {
    void* ptr = nullptr;
    size_t size = 0;

    AlignedBuffer(size_t requested_size, size_t alignment) : size(requested_size) {
        const size_t safe_alignment = std::max<size_t>(alignment, sizeof(void*));
        if (posix_memalign(&ptr, safe_alignment, size) != 0 || ptr == nullptr) {
            throw std::runtime_error("posix_memalign failed");
        }
        std::memset(ptr, 0x5a, size);
    }

    ~AlignedBuffer() {
        std::free(ptr);
    }

    char* data() {
        return static_cast<char*>(ptr);
    }
};

[[noreturn]] void die_usage(const char* argv0) {
    std::cerr
        << "Usage: " << argv0
        << " --case <name> --path <path> --iterations <n>"
        << " --bytes-per-op <n> --alignment <n>"
        << " --warmup-mode <cold|logical_4k>"
        << " --file-mode <create|reuse> --prewarm-only"
        << " --ready-file <path> --resume-file <path> --pause-timeout-ms <n>"
        << " --json-out <path> --samples-out <path>\n";
    std::exit(2);
}

uint64_t parse_u64(const std::string& raw, const std::string& name) {
    char* end = nullptr;
    errno = 0;
    const unsigned long long value = std::strtoull(raw.c_str(), &end, 10);
    if (errno != 0 || end == raw.c_str() || *end != '\0') {
        throw std::runtime_error("invalid integer for " + name + ": " + raw);
    }
    return static_cast<uint64_t>(value);
}

Options parse_args(int argc, char** argv) {
    Options options;
    for (int index = 1; index < argc; ++index) {
        const std::string arg = argv[index];
        const auto require_value = [&](const std::string& flag) -> std::string {
            if (index + 1 >= argc) {
                throw std::runtime_error("missing value for " + flag);
            }
            index += 1;
            return argv[index];
        };
        if (arg == "--case") {
            options.case_name = require_value(arg);
        } else if (arg == "--path") {
            options.path = require_value(arg);
        } else if (arg == "--iterations") {
            options.iterations = parse_u64(require_value(arg), arg);
        } else if (arg == "--bytes-per-op") {
            options.bytes_per_op = static_cast<size_t>(parse_u64(require_value(arg), arg));
        } else if (arg == "--alignment") {
            options.alignment = static_cast<size_t>(parse_u64(require_value(arg), arg));
        } else if (arg == "--warmup-mode") {
            options.warmup_mode = require_value(arg);
        } else if (arg == "--file-mode") {
            options.file_mode = require_value(arg);
        } else if (arg == "--ready-file") {
            options.ready_file = require_value(arg);
        } else if (arg == "--resume-file") {
            options.resume_file = require_value(arg);
        } else if (arg == "--pause-timeout-ms") {
            options.pause_timeout_ms = parse_u64(require_value(arg), arg);
        } else if (arg == "--prewarm-only") {
            options.prewarm_only = true;
        } else if (arg == "--json-out") {
            options.json_out = require_value(arg);
        } else if (arg == "--samples-out") {
            options.samples_out = require_value(arg);
        } else if (arg == "--help" || arg == "-h") {
            die_usage(argv[0]);
        } else {
            throw std::runtime_error("unknown argument: " + arg);
        }
    }
    if (options.path.empty() || options.json_out.empty()) {
        die_usage(argv[0]);
    }
    if (options.iterations == 0 || options.bytes_per_op == 0 || options.alignment == 0) {
        throw std::runtime_error("iterations, bytes-per-op, and alignment must be positive");
    }
    if (options.warmup_mode != "cold" && options.warmup_mode != "logical_4k") {
        throw std::runtime_error("unsupported warmup mode: " + options.warmup_mode);
    }
    if (options.file_mode != "create" && options.file_mode != "reuse") {
        throw std::runtime_error("unsupported file mode: " + options.file_mode);
    }
    if (options.prewarm_only && options.warmup_mode == "cold") {
        throw std::runtime_error("prewarm-only requires a non-cold warmup mode");
    }
    if (options.ready_file.empty() != options.resume_file.empty()) {
        throw std::runtime_error("ready-file and resume-file must be provided together");
    }
    if (!options.ready_file.empty() && options.pause_timeout_ms == 0) {
        throw std::runtime_error("pause-timeout-ms must be positive when pause files are used");
    }
    return options;
}

double elapsed_us(const Clock::time_point& start, const Clock::time_point& end) {
    return std::chrono::duration<double, std::micro>(end - start).count();
}

void compiler_barrier() {
    asm volatile("" ::: "memory");
}

double run_baseline(uint64_t iterations) {
    volatile uint64_t sink = 0;
    const auto start = Clock::now();
    for (uint64_t index = 0; index < iterations; ++index) {
        sink += index;
        compiler_barrier();
    }
    const auto end = Clock::now();
    compiler_barrier();
    return elapsed_us(start, end);
}

std::string errno_message(const std::string& prefix) {
    return prefix + ": " + std::strerror(errno);
}

int counted_open(const std::string& path, int flags, mode_t mode, Counts* counts) {
    counts->add("open");
    const int fd = ::open(path.c_str(), flags, mode);
    if (fd < 0) {
        throw std::runtime_error(errno_message("open failed"));
    }
    return fd;
}

int counted_open64(const std::string& path, int flags, mode_t mode, Counts* counts) {
    counts->add("open64");
    const int fd = ::open64(path.c_str(), flags, mode);
    if (fd < 0) {
        throw std::runtime_error(errno_message("open64 failed"));
    }
    return fd;
}

void counted_close(int fd, Counts* counts) {
    counts->add("close");
    if (::close(fd) != 0) {
        throw std::runtime_error(errno_message("close failed"));
    }
}

void counted_write_full(int fd, const char* data, size_t size, Counts* counts) {
    size_t written = 0;
    while (written < size) {
        counts->add("write");
        const ssize_t rc = ::write(fd, data + written, size - written);
        if (rc < 0) {
            if (errno == EINTR) {
                continue;
            }
            throw std::runtime_error(errno_message("write failed"));
        }
        if (rc == 0) {
            throw std::runtime_error("write returned zero");
        }
        written += static_cast<size_t>(rc);
    }
}

void counted_read_full(int fd, char* data, size_t size, Counts* counts) {
    size_t read_total = 0;
    while (read_total < size) {
        counts->add("read");
        const ssize_t rc = ::read(fd, data + read_total, size - read_total);
        if (rc < 0) {
            if (errno == EINTR) {
                continue;
            }
            throw std::runtime_error(errno_message("read failed"));
        }
        if (rc == 0) {
            throw std::runtime_error("unexpected EOF during read");
        }
        read_total += static_cast<size_t>(rc);
    }
}

void counted_lseek(int fd, off_t offset, Counts* counts) {
    counts->add("lseek");
    if (::lseek(fd, offset, SEEK_SET) < 0) {
        throw std::runtime_error(errno_message("lseek failed"));
    }
}

void counted_lseek64(int fd, off64_t offset, Counts* counts) {
    counts->add("lseek64");
    if (::lseek64(fd, offset, SEEK_SET) < 0) {
        throw std::runtime_error(errno_message("lseek64 failed"));
    }
}

void counted_fstat(int fd, Counts* counts) {
    struct stat st {};
    counts->add("fstat");
    if (::fstat(fd, &st) != 0) {
        throw std::runtime_error(errno_message("fstat failed"));
    }
}

void counted_fstat64(int fd, Counts* counts) {
    struct stat64 st {};
    counts->add("fstat64");
    if (::fstat64(fd, &st) != 0) {
        throw std::runtime_error(errno_message("fstat64 failed"));
    }
}

void counted_fsync(int fd, Counts* counts) {
    counts->add("fsync");
    if (::fsync(fd) != 0) {
        throw std::runtime_error(errno_message("fsync failed"));
    }
}

void counted_fdatasync(int fd, Counts* counts) {
    counts->add("fdatasync");
    if (::fdatasync(fd) != 0) {
        throw std::runtime_error(errno_message("fdatasync failed"));
    }
}

void counted_stat(const std::string& path, Counts* counts) {
    struct stat st {};
    counts->add("stat");
    if (::stat(path.c_str(), &st) != 0) {
        throw std::runtime_error(errno_message("stat failed"));
    }
}

void counted_access(const std::string& path, Counts* counts) {
    counts->add("access");
    if (::access(path.c_str(), F_OK) != 0) {
        throw std::runtime_error(errno_message("access failed"));
    }
}

void counted_unlink(const std::string& path, Counts* counts) {
    counts->add("unlink");
    if (::unlink(path.c_str()) != 0) {
        throw std::runtime_error(errno_message("unlink failed"));
    }
}

void counted_unlinkat(const std::string& path, Counts* counts) {
    counts->add("unlinkat");
    if (::unlinkat(AT_FDCWD, path.c_str(), 0) != 0) {
        throw std::runtime_error(errno_message("unlinkat failed"));
    }
}

void counted_remove(const std::string& path, Counts* counts) {
    counts->add("remove");
    if (::remove(path.c_str()) != 0) {
        throw std::runtime_error(errno_message("remove failed"));
    }
}

void raw_write_full(int fd, const char* data, size_t size) {
    size_t written = 0;
    while (written < size) {
        const ssize_t rc = ::write(fd, data + written, size - written);
        if (rc < 0) {
            if (errno == EINTR) {
                continue;
            }
            throw std::runtime_error(errno_message("setup write failed"));
        }
        if (rc == 0) {
            throw std::runtime_error("setup write returned zero");
        }
        written += static_cast<size_t>(rc);
    }
}

uint64_t checked_logical_bytes(uint64_t iterations, size_t bytes_per_op) {
    const uint64_t bytes = static_cast<uint64_t>(bytes_per_op);
    if (bytes != 0 && iterations > std::numeric_limits<uint64_t>::max() / bytes) {
        throw std::runtime_error("logical byte count overflow");
    }
    return iterations * bytes;
}

uint64_t warmup_logical_bytes_for_case(const Options& options) {
    if (options.case_name == "mixed_w2_like" ||
        options.case_name == "write_lseek_alternating") {
        return static_cast<uint64_t>(options.bytes_per_op);
    }
    if (options.case_name == "write" ||
        options.case_name == "fsync" ||
        options.case_name == "fdatasync") {
        return checked_logical_bytes(options.iterations, options.bytes_per_op);
    }
    return 0;
}

void raw_lseek64_to(int fd, uint64_t offset, const std::string& context) {
    if (offset > static_cast<uint64_t>(std::numeric_limits<off64_t>::max())) {
        throw std::runtime_error(context + " offset overflow");
    }
    if (::lseek64(fd, static_cast<off64_t>(offset), SEEK_SET) < 0) {
        throw std::runtime_error(errno_message(context + " lseek failed"));
    }
}

int open_write_target(const Options& options) {
    if (options.file_mode == "create") {
        ::unlink(options.path.c_str());
        const int fd = ::open(options.path.c_str(), O_CREAT | O_TRUNC | O_RDWR | O_CLOEXEC, 0644);
        if (fd < 0) {
            throw std::runtime_error(errno_message("open failed"));
        }
        return fd;
    }
    const int fd = ::open(options.path.c_str(), O_RDWR | O_CLOEXEC);
    if (fd < 0) {
        throw std::runtime_error(errno_message("open reuse failed"));
    }
    raw_lseek64_to(fd, 0, "reuse open reset");
    return fd;
}

void raw_sync_after_warmup_if_needed(const Options& options, int fd) {
    if (options.case_name == "fsync") {
        if (::fsync(fd) != 0) {
            throw std::runtime_error(errno_message("warmup fsync failed"));
        }
    } else if (options.case_name == "fdatasync") {
        if (::fdatasync(fd) != 0) {
            throw std::runtime_error(errno_message("warmup fdatasync failed"));
        }
    }
}

void pause_before_measure_if_requested(const Options& options) {
    if (options.ready_file.empty()) {
        return;
    }

    {
        std::ofstream ready(options.ready_file, std::ios::out | std::ios::trunc);
        if (!ready.is_open()) {
            throw std::runtime_error("failed to write ready file: " + options.ready_file);
        }
        ready << "pid=" << static_cast<unsigned long long>(::getpid()) << "\n";
    }

    const auto start = Clock::now();
    const auto timeout = std::chrono::milliseconds(options.pause_timeout_ms);
    while (::access(options.resume_file.c_str(), F_OK) != 0) {
        if (errno != ENOENT) {
            throw std::runtime_error(errno_message("resume-file access failed"));
        }
        if (Clock::now() - start > timeout) {
            throw std::runtime_error("timed out waiting for resume file: " + options.resume_file);
        }
        std::this_thread::sleep_for(std::chrono::milliseconds(1));
    }
}

WarmupResult run_warmup_for_open_fd(const Options& options, int fd, const char* data) {
    constexpr size_t kLogicalWarmupStepBytes = 4096;
    WarmupResult result;
    result.mode = options.warmup_mode;
    if (options.warmup_mode != "logical_4k") {
        return result;
    }

    result.step_bytes = kLogicalWarmupStepBytes;
    result.bytes = warmup_logical_bytes_for_case(options);
    if (result.bytes == 0) {
        return result;
    }

    const char warmup_byte = data == nullptr ? '\0' : data[0];
    const auto start = Clock::now();
    for (uint64_t offset = 0; offset < result.bytes; offset += kLogicalWarmupStepBytes) {
        raw_lseek64_to(fd, offset, "warmup");
        raw_write_full(fd, &warmup_byte, 1);
    }
    if (result.bytes > 0) {
        raw_lseek64_to(fd, result.bytes - 1, "warmup final byte");
        raw_write_full(fd, &warmup_byte, 1);
    }
    raw_sync_after_warmup_if_needed(options, fd);
    raw_lseek64_to(fd, 0, "warmup reset");
    const auto end = Clock::now();
    compiler_barrier();
    result.us = elapsed_us(start, end);
    return result;
}

void prepare_file(const std::string& path, uint64_t blocks, size_t bytes_per_op, char* data) {
    ::unlink(path.c_str());
    const int fd = ::open(path.c_str(), O_CREAT | O_TRUNC | O_RDWR | O_CLOEXEC, 0644);
    if (fd < 0) {
        throw std::runtime_error(errno_message("setup open failed"));
    }
    for (uint64_t index = 0; index < blocks; ++index) {
        raw_write_full(fd, data, bytes_per_op);
    }
    if (::lseek(fd, 0, SEEK_SET) < 0) {
        const int saved_errno = errno;
        ::close(fd);
        errno = saved_errno;
        throw std::runtime_error(errno_message("setup lseek failed"));
    }
    if (::close(fd) != 0) {
        throw std::runtime_error(errno_message("setup close failed"));
    }
}

std::vector<int> prepare_open_fds(const std::string& path, uint64_t count) {
    std::vector<int> fds;
    fds.reserve(static_cast<size_t>(count));
    for (uint64_t index = 0; index < count; ++index) {
        const std::string fd_path = path + ".close." + std::to_string(index);
        ::unlink(fd_path.c_str());
        const int fd = ::open(fd_path.c_str(), O_CREAT | O_TRUNC | O_RDWR | O_CLOEXEC, 0644);
        if (fd < 0) {
            for (int opened_fd : fds) {
                ::close(opened_fd);
            }
            throw std::runtime_error(errno_message("setup close_only open failed"));
        }
        fds.push_back(fd);
    }
    return fds;
}

double measure_close_only_batched(const std::string& path,
                                  uint64_t iterations,
                                  Counts* counts,
                                  SampleRecorder* recorder) {
    constexpr uint64_t kCloseOnlyBatchSize = 512;
    uint64_t remaining = iterations;
    uint64_t batch_index = 0;
    double measured_us = 0.0;

    while (remaining > 0) {
        const uint64_t batch_count = std::min<uint64_t>(remaining, kCloseOnlyBatchSize);
        const std::string batch_path = path + ".batch." + std::to_string(batch_index);
        std::vector<int> fds = prepare_open_fds(batch_path, batch_count);

        const auto start = Clock::now();
        for (uint64_t index = 0; index < batch_count; ++index) {
            const int fd = fds[static_cast<size_t>(index)];
            if (recorder == nullptr) {
                counted_close(fd, counts);
            } else {
                recorder->measure("close", iterations - remaining + index + 1, [&]() {
                    counted_close(fd, counts);
                });
            }
        }
        const auto end = Clock::now();
        measured_us += elapsed_us(start, end);
        compiler_barrier();

        for (uint64_t index = 0; index < batch_count; ++index) {
            const std::string fd_path = batch_path + ".close." + std::to_string(index);
            ::unlink(fd_path.c_str());
        }

        remaining -= batch_count;
        ++batch_index;
    }

    return measured_us;
}

std::vector<std::string> prepare_existing_paths(
    const std::string& path,
    std::string_view suffix,
    uint64_t count) {
    std::vector<std::string> paths;
    paths.reserve(static_cast<size_t>(count));
    for (uint64_t index = 0; index < count; ++index) {
        const std::string item_path = path + "." + std::string(suffix) + "." + std::to_string(index);
        ::unlink(item_path.c_str());
        const int fd = ::open(item_path.c_str(), O_CREAT | O_TRUNC | O_RDWR | O_CLOEXEC, 0644);
        if (fd < 0) {
            throw std::runtime_error(errno_message("setup path open failed"));
        }
        if (::close(fd) != 0) {
            throw std::runtime_error(errno_message("setup path close failed"));
        }
        paths.push_back(item_path);
    }
    return paths;
}

double run_measured_case(const Options& options,
                         AlignedBuffer& buffer,
                         Counts* counts,
                         WarmupResult* warmup,
                         std::vector<LatencySample>* samples) {
    SampleRecorder recorder{samples};
    if (warmup) {
        warmup->mode = options.warmup_mode;
        warmup->bytes = 0;
        warmup->step_bytes = options.warmup_mode == "logical_4k" ? 4096 : 0;
        warmup->us = 0.0;
    }

    if (options.case_name == "noop") {
        if (options.prewarm_only) {
            throw std::runtime_error("prewarm-only is not supported for noop");
        }
        const auto start = Clock::now();
        for (uint64_t index = 0; index < options.iterations; ++index) {
            compiler_barrier();
        }
        const auto end = Clock::now();
        compiler_barrier();
        return elapsed_us(start, end);
    } else if (options.case_name == "write") {
        const int fd = open_write_target(options);
        if (warmup) {
            *warmup = run_warmup_for_open_fd(options, fd, buffer.data());
        }
        if (options.prewarm_only) {
            if (::close(fd) != 0) {
                throw std::runtime_error(errno_message("close failed"));
            }
            compiler_barrier();
            return 0.0;
        }
        pause_before_measure_if_requested(options);
        const auto start = Clock::now();
        for (uint64_t index = 0; index < options.iterations; ++index) {
            recorder.measure("write", index + 1, [&]() {
                counted_write_full(fd, buffer.data(), options.bytes_per_op, counts);
            });
        }
        const auto end = Clock::now();
        if (::close(fd) != 0) {
            throw std::runtime_error(errno_message("close failed"));
        }
        compiler_barrier();
        return elapsed_us(start, end);
    } else if (options.case_name == "read") {
        if (options.prewarm_only) {
            throw std::runtime_error("prewarm-only is not supported for read");
        }
        prepare_file(options.path, options.iterations, options.bytes_per_op, buffer.data());
        const int fd = ::open(options.path.c_str(), O_RDONLY | O_CLOEXEC);
        if (fd < 0) {
            throw std::runtime_error(errno_message("open failed"));
        }
        const auto start = Clock::now();
        for (uint64_t index = 0; index < options.iterations; ++index) {
            recorder.measure("read", index + 1, [&]() {
                counted_read_full(fd, buffer.data(), options.bytes_per_op, counts);
            });
        }
        const auto end = Clock::now();
        if (::close(fd) != 0) {
            throw std::runtime_error(errno_message("close failed"));
        }
        compiler_barrier();
        return elapsed_us(start, end);
    } else if (options.case_name == "lseek") {
        if (options.prewarm_only) {
            throw std::runtime_error("prewarm-only is not supported for lseek");
        }
        prepare_file(options.path, 1, options.bytes_per_op, buffer.data());
        const int fd = ::open(options.path.c_str(), O_RDONLY | O_CLOEXEC);
        if (fd < 0) {
            throw std::runtime_error(errno_message("open failed"));
        }
        const auto start = Clock::now();
        for (uint64_t index = 0; index < options.iterations; ++index) {
            recorder.measure("lseek", index + 1, [&]() {
                counted_lseek(fd, 0, counts);
            });
        }
        const auto end = Clock::now();
        if (::close(fd) != 0) {
            throw std::runtime_error(errno_message("close failed"));
        }
        compiler_barrier();
        return elapsed_us(start, end);
    } else if (options.case_name == "lseek64") {
        if (options.prewarm_only) {
            throw std::runtime_error("prewarm-only is not supported for lseek64");
        }
        prepare_file(options.path, 1, options.bytes_per_op, buffer.data());
        const int fd = ::open(options.path.c_str(), O_RDONLY | O_CLOEXEC);
        if (fd < 0) {
            throw std::runtime_error(errno_message("open failed"));
        }
        const auto start = Clock::now();
        for (uint64_t index = 0; index < options.iterations; ++index) {
            recorder.measure("lseek64", index + 1, [&]() {
                counted_lseek64(fd, 0, counts);
            });
        }
        const auto end = Clock::now();
        if (::close(fd) != 0) {
            throw std::runtime_error(errno_message("close failed"));
        }
        compiler_barrier();
        return elapsed_us(start, end);
    } else if (options.case_name == "fstat") {
        if (options.prewarm_only) {
            throw std::runtime_error("prewarm-only is not supported for fstat");
        }
        prepare_file(options.path, 1, options.bytes_per_op, buffer.data());
        const int fd = ::open(options.path.c_str(), O_RDONLY | O_CLOEXEC);
        if (fd < 0) {
            throw std::runtime_error(errno_message("open failed"));
        }
        const auto start = Clock::now();
        for (uint64_t index = 0; index < options.iterations; ++index) {
            recorder.measure("fstat", index + 1, [&]() {
                counted_fstat(fd, counts);
            });
        }
        const auto end = Clock::now();
        if (::close(fd) != 0) {
            throw std::runtime_error(errno_message("close failed"));
        }
        compiler_barrier();
        return elapsed_us(start, end);
    } else if (options.case_name == "fstat64") {
        if (options.prewarm_only) {
            throw std::runtime_error("prewarm-only is not supported for fstat64");
        }
        prepare_file(options.path, 1, options.bytes_per_op, buffer.data());
        const int fd = ::open(options.path.c_str(), O_RDONLY | O_CLOEXEC);
        if (fd < 0) {
            throw std::runtime_error(errno_message("open failed"));
        }
        const auto start = Clock::now();
        for (uint64_t index = 0; index < options.iterations; ++index) {
            recorder.measure("fstat64", index + 1, [&]() {
                counted_fstat64(fd, counts);
            });
        }
        const auto end = Clock::now();
        if (::close(fd) != 0) {
            throw std::runtime_error(errno_message("close failed"));
        }
        compiler_barrier();
        return elapsed_us(start, end);
    } else if (options.case_name == "fsync" || options.case_name == "fdatasync") {
        const int fd = open_write_target(options);
        if (warmup) {
            *warmup = run_warmup_for_open_fd(options, fd, buffer.data());
        }
        if (options.prewarm_only) {
            if (::close(fd) != 0) {
                throw std::runtime_error(errno_message("close failed"));
            }
            compiler_barrier();
            return 0.0;
        }
        pause_before_measure_if_requested(options);
        const auto start = Clock::now();
        for (uint64_t index = 0; index < options.iterations; ++index) {
            counted_write_full(fd, buffer.data(), options.bytes_per_op, counts);
            if (options.case_name == "fsync") {
                recorder.measure("fsync", index + 1, [&]() {
                    counted_fsync(fd, counts);
                });
            } else {
                recorder.measure("fdatasync", index + 1, [&]() {
                    counted_fdatasync(fd, counts);
                });
            }
        }
        const auto end = Clock::now();
        if (::close(fd) != 0) {
            throw std::runtime_error(errno_message("close failed"));
        }
        compiler_barrier();
        return elapsed_us(start, end);
    } else if (options.case_name == "open_only") {
        if (options.prewarm_only) {
            throw std::runtime_error("prewarm-only is not supported for open_only");
        }
        const auto start = Clock::now();
        for (uint64_t index = 0; index < options.iterations; ++index) {
            int fd = -1;
            recorder.measure("open", index + 1, [&]() {
                fd = counted_open(options.path, O_CREAT | O_RDWR | O_CLOEXEC, 0644, counts);
            });
            counted_close(fd, counts);
        }
        const auto end = Clock::now();
        compiler_barrier();
        return elapsed_us(start, end);
    } else if (options.case_name == "open64_only") {
        if (options.prewarm_only) {
            throw std::runtime_error("prewarm-only is not supported for open64_only");
        }
        const auto start = Clock::now();
        for (uint64_t index = 0; index < options.iterations; ++index) {
            int fd = -1;
            recorder.measure("open64", index + 1, [&]() {
                fd = counted_open64(options.path, O_CREAT | O_RDWR | O_CLOEXEC, 0644, counts);
            });
            counted_close(fd, counts);
        }
        const auto end = Clock::now();
        compiler_barrier();
        return elapsed_us(start, end);
    } else if (options.case_name == "close_only") {
        if (options.prewarm_only) {
            throw std::runtime_error("prewarm-only is not supported for close_only");
        }
        return measure_close_only_batched(options.path, options.iterations, counts, &recorder);
    } else if (options.case_name == "stat") {
        if (options.prewarm_only) {
            throw std::runtime_error("prewarm-only is not supported for stat");
        }
        prepare_file(options.path, 1, options.bytes_per_op, buffer.data());
        const auto start = Clock::now();
        for (uint64_t index = 0; index < options.iterations; ++index) {
            recorder.measure("stat", index + 1, [&]() {
                counted_stat(options.path, counts);
            });
        }
        const auto end = Clock::now();
        compiler_barrier();
        return elapsed_us(start, end);
    } else if (options.case_name == "access") {
        if (options.prewarm_only) {
            throw std::runtime_error("prewarm-only is not supported for access");
        }
        prepare_file(options.path, 1, options.bytes_per_op, buffer.data());
        const auto start = Clock::now();
        for (uint64_t index = 0; index < options.iterations; ++index) {
            recorder.measure("access", index + 1, [&]() {
                counted_access(options.path, counts);
            });
        }
        const auto end = Clock::now();
        compiler_barrier();
        return elapsed_us(start, end);
    } else if (options.case_name == "unlink") {
        if (options.prewarm_only) {
            throw std::runtime_error("prewarm-only is not supported for unlink");
        }
        const std::vector<std::string> paths = prepare_existing_paths(options.path, "unlink", options.iterations);
        const auto start = Clock::now();
        for (uint64_t index = 0; index < paths.size(); ++index) {
            const std::string& unlink_path = paths[index];
            recorder.measure("unlink", index + 1, [&]() {
                counted_unlink(unlink_path, counts);
            });
        }
        const auto end = Clock::now();
        compiler_barrier();
        return elapsed_us(start, end);
    } else if (options.case_name == "unlinkat") {
        if (options.prewarm_only) {
            throw std::runtime_error("prewarm-only is not supported for unlinkat");
        }
        const std::vector<std::string> paths = prepare_existing_paths(options.path, "unlinkat", options.iterations);
        const auto start = Clock::now();
        for (uint64_t index = 0; index < paths.size(); ++index) {
            const std::string& unlinkat_path = paths[index];
            recorder.measure("unlinkat", index + 1, [&]() {
                counted_unlinkat(unlinkat_path, counts);
            });
        }
        const auto end = Clock::now();
        compiler_barrier();
        return elapsed_us(start, end);
    } else if (options.case_name == "remove") {
        if (options.prewarm_only) {
            throw std::runtime_error("prewarm-only is not supported for remove");
        }
        const std::vector<std::string> paths = prepare_existing_paths(options.path, "remove", options.iterations);
        const auto start = Clock::now();
        for (uint64_t index = 0; index < paths.size(); ++index) {
            const std::string& remove_path = paths[index];
            recorder.measure("remove", index + 1, [&]() {
                counted_remove(remove_path, counts);
            });
        }
        const auto end = Clock::now();
        compiler_barrier();
        return elapsed_us(start, end);
    } else if (options.case_name == "mixed_w2_like" ||
               options.case_name == "write_lseek_alternating") {
        const int fd = open_write_target(options);
        if (warmup) {
            *warmup = run_warmup_for_open_fd(options, fd, buffer.data());
        }
        if (options.prewarm_only) {
            if (::close(fd) != 0) {
                throw std::runtime_error(errno_message("close failed"));
            }
            compiler_barrier();
            return 0.0;
        }
        pause_before_measure_if_requested(options);
        const auto start = Clock::now();
        for (uint64_t index = 0; index < options.iterations; ++index) {
            counted_lseek(fd, 0, counts);
            recorder.measure("write", index + 1, [&]() {
                counted_write_full(fd, buffer.data(), options.bytes_per_op, counts);
            });
        }
        const auto end = Clock::now();
        if (::close(fd) != 0) {
            throw std::runtime_error(errno_message("close failed"));
        }
        compiler_barrier();
        return elapsed_us(start, end);
    } else {
        throw std::runtime_error("unsupported case: " + options.case_name);
    }
}

std::string json_escape(const std::string& value) {
    std::string escaped;
    escaped.reserve(value.size() + 8);
    for (const unsigned char ch : value) {
        switch (ch) {
            case '"':
                escaped += "\\\"";
                break;
            case '\\':
                escaped += "\\\\";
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
                    escaped += "?";
                } else {
                    escaped += static_cast<char>(ch);
                }
        }
    }
    return escaped;
}

void write_json(const Options& options,
                const WarmupResult& warmup,
                double baseline_us,
                double measured_us,
                const Counts& counts) {
    std::ofstream out(options.json_out, std::ios::out | std::ios::trunc);
    if (!out.is_open()) {
        throw std::runtime_error("failed to open json output: " + options.json_out);
    }
    out << "{\n";
    out << "  \"case\": \"" << json_escape(options.case_name) << "\",\n";
    out << "  \"path\": \"" << json_escape(options.path) << "\",\n";
    out << "  \"iterations\": " << options.iterations << ",\n";
    out << "  \"bytes_per_op\": " << options.bytes_per_op << ",\n";
    out << "  \"alignment_bytes\": " << options.alignment << ",\n";
    out << "  \"warmup_mode\": \"" << json_escape(warmup.mode) << "\",\n";
    out << "  \"file_mode\": \"" << json_escape(options.file_mode) << "\",\n";
    out << "  \"prewarm_only\": " << (options.prewarm_only ? "true" : "false") << ",\n";
    out << "  \"paused_before_measure\": " << (!options.ready_file.empty() ? "true" : "false") << ",\n";
    out << "  \"warmup_bytes\": " << warmup.bytes << ",\n";
    out << "  \"warmup_step_bytes\": " << warmup.step_bytes << ",\n";
    out << "  \"warmup_us\": " << warmup.us << ",\n";
    out << "  \"baseline_us\": " << baseline_us << ",\n";
    out << "  \"measured_us\": " << measured_us << ",\n";
    out << "  \"api_counts\": {\n";
    for (size_t index = 0; index < kApiNames.size(); ++index) {
        const auto& name = kApiNames[index];
        out << "    \"" << name << "\": " << counts.values.at(name);
        out << (index + 1 == kApiNames.size() ? "\n" : ",\n");
    }
    out << "  }\n";
    out << "}\n";
}

void write_samples_csv(const Options& options, const std::vector<LatencySample>& samples) {
    if (options.samples_out.empty()) {
        return;
    }
    std::ofstream out(options.samples_out, std::ios::out | std::ios::trunc);
    if (!out.is_open()) {
        throw std::runtime_error("failed to open samples output: " + options.samples_out);
    }
    out << "api,sample_index,latency_us\n";
    for (const LatencySample& sample : samples) {
        out << sample.api << "," << sample.sample_index << "," << sample.latency_us << "\n";
    }
}

}  // namespace

int main(int argc, char** argv) {
    try {
        const Options options = parse_args(argc, argv);
        AlignedBuffer buffer(options.bytes_per_op, options.alignment);
        Counts counts;
        WarmupResult warmup;
        std::vector<LatencySample> samples;
        std::vector<LatencySample>* sample_sink = nullptr;
        if (!options.samples_out.empty()) {
            samples.reserve(static_cast<size_t>(std::min<uint64_t>(options.iterations, 1000000ULL)));
            sample_sink = &samples;
        }
        const double baseline_us = run_baseline(options.iterations);
        const double measured_us = run_measured_case(options, buffer, &counts, &warmup, sample_sink);
        write_json(options, warmup, baseline_us, measured_us, counts);
        write_samples_csv(options, samples);
        return 0;
    } catch (const std::exception& ex) {
        std::cerr << "api_k_vector_microbench: " << ex.what() << "\n";
        return 1;
    }
}
