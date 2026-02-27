#include <fitsio.h>

#include <chrono>
#include <cstdint>
#include <cstdio>
#include <iomanip>
#include <iostream>
#include <string>
#include <vector>

namespace {

constexpr long kImageWidth = 16384;
constexpr long kImageHeight = 8192;
constexpr LONGLONG kPixelCount = static_cast<LONGLONG>(kImageWidth) * static_cast<LONGLONG>(kImageHeight);
constexpr uint64_t kImageBytes = static_cast<uint64_t>(kPixelCount) * sizeof(int32_t);
constexpr uint64_t kPipelineBytes = kImageBytes * 3;  // write + read + transformed write

struct BenchResult {
    std::string label;
    double write_seconds = 0.0;
    double read_transform_seconds = 0.0;
    double total_seconds = 0.0;
    uint64_t transform_checksum = 0;
    bool ok = false;
};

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
    return std::string("!") + path;
}

bool run_case(const std::string& label,
              const std::string& source_path,
              const std::string& transformed_path,
              BenchResult* out_result) {
    if (!out_result) {
        return false;
    }

    std::remove(source_path.c_str());
    std::remove(transformed_path.c_str());

    fitsfile* src = nullptr;
    fitsfile* dst = nullptr;
    int status = 0;
    std::vector<int32_t> row(static_cast<size_t>(kImageWidth), 0);

    const auto total_start = std::chrono::steady_clock::now();
    const auto write_start = total_start;

    std::string source_create_spec = make_create_spec(source_path);
    fits_create_file(&src, source_create_spec.c_str(), &status);
    if (!report_fits_error("fits_create_file(source)", status)) {
        return false;
    }

    long naxes[2] = {kImageWidth, kImageHeight};
    fits_create_img(src, LONG_IMG, 2, naxes, &status);
    if (!report_fits_error("fits_create_img(source)", status)) {
        fits_close_file(src, &status);
        return false;
    }

    for (long y = 0; y < kImageHeight; ++y) {
        for (long x = 0; x < kImageWidth; ++x) {
            row[static_cast<size_t>(x)] = source_pixel(x, y);
        }
        long fpixel[2] = {1, y + 1};
        fits_write_pix(src, TINT, fpixel, kImageWidth, row.data(), &status);
        if (!report_fits_error("fits_write_pix(source)", status)) {
            fits_close_file(src, &status);
            return false;
        }
    }

    fits_close_file(src, &status);
    if (!report_fits_error("fits_close_file(source)", status)) {
        return false;
    }

    const auto write_end = std::chrono::steady_clock::now();
    const auto read_transform_start = write_end;

    status = 0;
    fits_open_file(&src, source_path.c_str(), READONLY, &status);
    if (!report_fits_error("fits_open_file(source)", status)) {
        return false;
    }

    std::string transformed_create_spec = make_create_spec(transformed_path);
    fits_create_file(&dst, transformed_create_spec.c_str(), &status);
    if (!report_fits_error("fits_create_file(transform)", status)) {
        fits_close_file(src, &status);
        return false;
    }

    fits_create_img(dst, LONG_IMG, 2, naxes, &status);
    if (!report_fits_error("fits_create_img(transform)", status)) {
        fits_close_file(src, &status);
        fits_close_file(dst, &status);
        return false;
    }

    uint64_t checksum = 0;
    int anynul = 0;
    for (long y = 0; y < kImageHeight; ++y) {
        long fpixel[2] = {1, y + 1};
        fits_read_pix(src, TINT, fpixel, kImageWidth, nullptr, row.data(), &anynul, &status);
        if (!report_fits_error("fits_read_pix(source)", status)) {
            fits_close_file(src, &status);
            fits_close_file(dst, &status);
            return false;
        }

        for (long x = 0; x < kImageWidth; ++x) {
            const int32_t transformed = transform_pixel(row[static_cast<size_t>(x)], x, y);
            row[static_cast<size_t>(x)] = transformed;
            checksum += static_cast<uint64_t>(static_cast<uint32_t>(transformed));
        }

        fits_write_pix(dst, TINT, fpixel, kImageWidth, row.data(), &status);
        if (!report_fits_error("fits_write_pix(transform)", status)) {
            fits_close_file(src, &status);
            fits_close_file(dst, &status);
            return false;
        }
    }

    fits_close_file(src, &status);
    if (!report_fits_error("fits_close_file(source-read)", status)) {
        fits_close_file(dst, &status);
        return false;
    }

    fits_close_file(dst, &status);
    if (!report_fits_error("fits_close_file(transform)", status)) {
        return false;
    }

    const auto total_end = std::chrono::steady_clock::now();

    out_result->label = label;
    out_result->write_seconds =
        std::chrono::duration<double>(write_end - write_start).count();
    out_result->read_transform_seconds =
        std::chrono::duration<double>(total_end - read_transform_start).count();
    out_result->total_seconds =
        std::chrono::duration<double>(total_end - total_start).count();
    out_result->transform_checksum = checksum;
    out_result->ok = true;
    return true;
}

void print_result(const BenchResult& result) {
    const double image_mib = static_cast<double>(kImageBytes) / (1024.0 * 1024.0);
    const double pipeline_mib = static_cast<double>(kPipelineBytes) / (1024.0 * 1024.0);
    const double throughput = (result.total_seconds > 0.0) ? (pipeline_mib / result.total_seconds) : 0.0;

    std::cout << std::fixed << std::setprecision(3)
              << "[FITS-Bench][" << result.label << "] "
              << "image=" << image_mib << " MiB, "
              << "write=" << result.write_seconds << " s, "
              << "read+transform=" << result.read_transform_seconds << " s, "
              << "total=" << result.total_seconds << " s, "
              << "pipeline-throughput=" << throughput << " MiB/s, "
              << "checksum=" << result.transform_checksum
              << std::endl;
}

std::string with_suffix(const std::string& path, const char* suffix) {
    return path + suffix;
}

}  // namespace

int main(int argc, char** argv) {
    const std::string native_source = (argc >= 2) ? argv[1] : "/tmp/fits_real_world_native_512mb.fits";
    const std::string tachyon_source = (argc >= 3) ? argv[2] : "/tachyon/fits_real_world_tachyon_512mb.fits";

    const std::string native_transformed = with_suffix(native_source, ".xform.fits");
    const std::string tachyon_transformed = with_suffix(tachyon_source, ".xform.fits");

    std::cout << "[FITS-Bench] Workload: 512 MiB FITS image ("
              << kImageWidth << "x" << kImageHeight << ", 32-bit int pixels)" << std::endl;

    BenchResult native_result;
    if (!run_case("NativeDisk", native_source, native_transformed, &native_result)) {
        return 1;
    }
    print_result(native_result);

    BenchResult tachyon_result;
    if (!run_case("Tachyon", tachyon_source, tachyon_transformed, &tachyon_result)) {
        return 1;
    }
    print_result(tachyon_result);

    if (native_result.transform_checksum != tachyon_result.transform_checksum) {
        std::cerr << "[FITS-Bench] Checksum mismatch between Native and Tachyon runs." << std::endl;
        return 1;
    }

    const double speedup =
        (tachyon_result.total_seconds > 0.0) ? (native_result.total_seconds / tachyon_result.total_seconds) : 0.0;
    std::cout << std::fixed << std::setprecision(3)
              << "[FITS-Bench] Relative speedup (Native/Tachyon): " << speedup << "x" << std::endl;
    return 0;
}
