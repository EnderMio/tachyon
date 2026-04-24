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
    uint64_t iterations = 1000;
    size_t bytes_per_op = 4096;
    size_t alignment = 4096;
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
        << " --bytes-per-op <n> --alignment <n> --json-out <path>\n";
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
        } else if (arg == "--json-out") {
            options.json_out = require_value(arg);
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

double run_measured_case(const Options& options, AlignedBuffer& buffer, Counts* counts) {
    if (options.case_name == "noop") {
        const auto start = Clock::now();
        for (uint64_t index = 0; index < options.iterations; ++index) {
            compiler_barrier();
        }
        const auto end = Clock::now();
        compiler_barrier();
        return elapsed_us(start, end);
    } else if (options.case_name == "write") {
        ::unlink(options.path.c_str());
        const int fd = ::open(options.path.c_str(), O_CREAT | O_TRUNC | O_RDWR | O_CLOEXEC, 0644);
        if (fd < 0) {
            throw std::runtime_error(errno_message("open failed"));
        }
        const auto start = Clock::now();
        for (uint64_t index = 0; index < options.iterations; ++index) {
            counted_write_full(fd, buffer.data(), options.bytes_per_op, counts);
        }
        const auto end = Clock::now();
        if (::close(fd) != 0) {
            throw std::runtime_error(errno_message("close failed"));
        }
        compiler_barrier();
        return elapsed_us(start, end);
    } else if (options.case_name == "read") {
        prepare_file(options.path, options.iterations, options.bytes_per_op, buffer.data());
        const int fd = ::open(options.path.c_str(), O_RDONLY | O_CLOEXEC);
        if (fd < 0) {
            throw std::runtime_error(errno_message("open failed"));
        }
        const auto start = Clock::now();
        for (uint64_t index = 0; index < options.iterations; ++index) {
            counted_read_full(fd, buffer.data(), options.bytes_per_op, counts);
        }
        const auto end = Clock::now();
        if (::close(fd) != 0) {
            throw std::runtime_error(errno_message("close failed"));
        }
        compiler_barrier();
        return elapsed_us(start, end);
    } else if (options.case_name == "lseek") {
        prepare_file(options.path, 1, options.bytes_per_op, buffer.data());
        const int fd = ::open(options.path.c_str(), O_RDONLY | O_CLOEXEC);
        if (fd < 0) {
            throw std::runtime_error(errno_message("open failed"));
        }
        const auto start = Clock::now();
        for (uint64_t index = 0; index < options.iterations; ++index) {
            counted_lseek(fd, 0, counts);
        }
        const auto end = Clock::now();
        if (::close(fd) != 0) {
            throw std::runtime_error(errno_message("close failed"));
        }
        compiler_barrier();
        return elapsed_us(start, end);
    } else if (options.case_name == "lseek64") {
        prepare_file(options.path, 1, options.bytes_per_op, buffer.data());
        const int fd = ::open(options.path.c_str(), O_RDONLY | O_CLOEXEC);
        if (fd < 0) {
            throw std::runtime_error(errno_message("open failed"));
        }
        const auto start = Clock::now();
        for (uint64_t index = 0; index < options.iterations; ++index) {
            counted_lseek64(fd, 0, counts);
        }
        const auto end = Clock::now();
        if (::close(fd) != 0) {
            throw std::runtime_error(errno_message("close failed"));
        }
        compiler_barrier();
        return elapsed_us(start, end);
    } else if (options.case_name == "fstat") {
        prepare_file(options.path, 1, options.bytes_per_op, buffer.data());
        const int fd = ::open(options.path.c_str(), O_RDONLY | O_CLOEXEC);
        if (fd < 0) {
            throw std::runtime_error(errno_message("open failed"));
        }
        const auto start = Clock::now();
        for (uint64_t index = 0; index < options.iterations; ++index) {
            counted_fstat(fd, counts);
        }
        const auto end = Clock::now();
        if (::close(fd) != 0) {
            throw std::runtime_error(errno_message("close failed"));
        }
        compiler_barrier();
        return elapsed_us(start, end);
    } else if (options.case_name == "fstat64") {
        prepare_file(options.path, 1, options.bytes_per_op, buffer.data());
        const int fd = ::open(options.path.c_str(), O_RDONLY | O_CLOEXEC);
        if (fd < 0) {
            throw std::runtime_error(errno_message("open failed"));
        }
        const auto start = Clock::now();
        for (uint64_t index = 0; index < options.iterations; ++index) {
            counted_fstat64(fd, counts);
        }
        const auto end = Clock::now();
        if (::close(fd) != 0) {
            throw std::runtime_error(errno_message("close failed"));
        }
        compiler_barrier();
        return elapsed_us(start, end);
    } else if (options.case_name == "fsync" || options.case_name == "fdatasync") {
        ::unlink(options.path.c_str());
        const int fd = ::open(options.path.c_str(), O_CREAT | O_TRUNC | O_RDWR | O_CLOEXEC, 0644);
        if (fd < 0) {
            throw std::runtime_error(errno_message("open failed"));
        }
        const auto start = Clock::now();
        for (uint64_t index = 0; index < options.iterations; ++index) {
            counted_write_full(fd, buffer.data(), options.bytes_per_op, counts);
            if (options.case_name == "fsync") {
                counted_fsync(fd, counts);
            } else {
                counted_fdatasync(fd, counts);
            }
        }
        const auto end = Clock::now();
        if (::close(fd) != 0) {
            throw std::runtime_error(errno_message("close failed"));
        }
        compiler_barrier();
        return elapsed_us(start, end);
    } else if (options.case_name == "open_only") {
        const auto start = Clock::now();
        for (uint64_t index = 0; index < options.iterations; ++index) {
            const int fd = counted_open(options.path, O_CREAT | O_RDWR | O_CLOEXEC, 0644, counts);
            counted_close(fd, counts);
        }
        const auto end = Clock::now();
        compiler_barrier();
        return elapsed_us(start, end);
    } else if (options.case_name == "open64_only") {
        const auto start = Clock::now();
        for (uint64_t index = 0; index < options.iterations; ++index) {
            const int fd = counted_open64(options.path, O_CREAT | O_RDWR | O_CLOEXEC, 0644, counts);
            counted_close(fd, counts);
        }
        const auto end = Clock::now();
        compiler_barrier();
        return elapsed_us(start, end);
    } else if (options.case_name == "close_only") {
        std::vector<int> fds = prepare_open_fds(options.path, options.iterations);
        const auto start = Clock::now();
        for (int fd : fds) {
            counted_close(fd, counts);
        }
        const auto end = Clock::now();
        compiler_barrier();
        return elapsed_us(start, end);
    } else if (options.case_name == "stat") {
        prepare_file(options.path, 1, options.bytes_per_op, buffer.data());
        const auto start = Clock::now();
        for (uint64_t index = 0; index < options.iterations; ++index) {
            counted_stat(options.path, counts);
        }
        const auto end = Clock::now();
        compiler_barrier();
        return elapsed_us(start, end);
    } else if (options.case_name == "access") {
        prepare_file(options.path, 1, options.bytes_per_op, buffer.data());
        const auto start = Clock::now();
        for (uint64_t index = 0; index < options.iterations; ++index) {
            counted_access(options.path, counts);
        }
        const auto end = Clock::now();
        compiler_barrier();
        return elapsed_us(start, end);
    } else if (options.case_name == "unlink") {
        const std::vector<std::string> paths = prepare_existing_paths(options.path, "unlink", options.iterations);
        const auto start = Clock::now();
        for (const std::string& unlink_path : paths) {
            counted_unlink(unlink_path, counts);
        }
        const auto end = Clock::now();
        compiler_barrier();
        return elapsed_us(start, end);
    } else if (options.case_name == "unlinkat") {
        const std::vector<std::string> paths = prepare_existing_paths(options.path, "unlinkat", options.iterations);
        const auto start = Clock::now();
        for (const std::string& unlinkat_path : paths) {
            counted_unlinkat(unlinkat_path, counts);
        }
        const auto end = Clock::now();
        compiler_barrier();
        return elapsed_us(start, end);
    } else if (options.case_name == "remove") {
        const std::vector<std::string> paths = prepare_existing_paths(options.path, "remove", options.iterations);
        const auto start = Clock::now();
        for (const std::string& remove_path : paths) {
            counted_remove(remove_path, counts);
        }
        const auto end = Clock::now();
        compiler_barrier();
        return elapsed_us(start, end);
    } else if (options.case_name == "mixed_w2_like") {
        ::unlink(options.path.c_str());
        const int fd = ::open(options.path.c_str(), O_CREAT | O_TRUNC | O_RDWR | O_CLOEXEC, 0644);
        if (fd < 0) {
            throw std::runtime_error(errno_message("open failed"));
        }
        const auto start = Clock::now();
        for (uint64_t index = 0; index < options.iterations; ++index) {
            counted_lseek(fd, 0, counts);
            counted_write_full(fd, buffer.data(), options.bytes_per_op, counts);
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

void write_json(const Options& options, double baseline_us, double measured_us, const Counts& counts) {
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

}  // namespace

int main(int argc, char** argv) {
    try {
        const Options options = parse_args(argc, argv);
        AlignedBuffer buffer(options.bytes_per_op, options.alignment);
        Counts counts;
        const double baseline_us = run_baseline(options.iterations);
        const double measured_us = run_measured_case(options, buffer, &counts);
        write_json(options, baseline_us, measured_us, counts);
        return 0;
    } catch (const std::exception& ex) {
        std::cerr << "api_k_vector_microbench: " << ex.what() << "\n";
        return 1;
    }
}
