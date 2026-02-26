#include <fitsio.h>

#include <cstdint>
#include <cstdlib>
#include <iostream>
#include <string>
#include <thread>
#include <chrono>
#include <unistd.h>
#include <vector>

namespace {

constexpr const char* kDefaultFilename = "/tachyon/test_image.fits";
constexpr long kWidth = 4096;
constexpr long kHeight = 4096;

int32_t expected_value(long x, long y) {
    const int32_t base = static_cast<int32_t>(x * 37 + y * 101);
    return static_cast<int32_t>(base ^ static_cast<int32_t>((x * y) & 0x7FFF));
}

bool report_fits_error(const char* stage, int status) {
    if (status == 0) {
        return true;
    }
    std::cerr << "[CFITSIO] " << stage << " failed with status " << status << std::endl;
    fits_report_error(stderr, status);
    return false;
}

}  // namespace

int main(int argc, char** argv) {
    const LONGLONG pixel_count = static_cast<LONGLONG>(kWidth) * static_cast<LONGLONG>(kHeight);
    std::string filename = (argc >= 2) ? argv[1] : kDefaultFilename;

    std::vector<int32_t> write_data(static_cast<size_t>(pixel_count));
    for (long y = 0; y < kHeight; ++y) {
        for (long x = 0; x < kWidth; ++x) {
            const LONGLONG idx = static_cast<LONGLONG>(y) * static_cast<LONGLONG>(kWidth) + x;
            write_data[static_cast<size_t>(idx)] = expected_value(x, y);
        }
    }

    fitsfile* fptr = nullptr;
    int status = 0;

    fits_create_file(&fptr, filename.c_str(), &status);
    if (status == 105 && argc < 2) {
        status = 0;
        filename = "/tachyon/test_image_" + std::to_string(static_cast<long long>(getpid())) + ".fits";
        fits_create_file(&fptr, filename.c_str(), &status);
    }
    if (!report_fits_error("fits_create_file", status)) {
        return 1;
    }

    long naxes[2] = {kWidth, kHeight};
    fits_create_img(fptr, LONG_IMG, 2, naxes, &status);
    if (!report_fits_error("fits_create_img", status)) {
        fits_close_file(fptr, &status);
        return 1;
    }

    fits_write_img(fptr, TINT, 1, pixel_count, write_data.data(), &status);
    if (!report_fits_error("fits_write_img", status)) {
        fits_close_file(fptr, &status);
        return 1;
    }

    fits_close_file(fptr, &status);
    if (!report_fits_error("fits_close_file(write)", status)) {
        return 1;
    }

    // 给 Worker 一点时间处理 FILE_CLOSE 上传与回收，确保后续读取走 READ_MISS 路径。
    std::this_thread::sleep_for(std::chrono::seconds(2));

    status = 0;
    fits_open_file(&fptr, filename.c_str(), READONLY, &status);
    if (!report_fits_error("fits_open_file", status)) {
        return 1;
    }

    int naxis = 0;
    long read_naxes[2] = {0, 0};
    fits_get_img_dim(fptr, &naxis, &status);
    if (!report_fits_error("fits_get_img_dim", status)) {
        fits_close_file(fptr, &status);
        return 1;
    }

    fits_get_img_size(fptr, 2, read_naxes, &status);
    if (!report_fits_error("fits_get_img_size", status)) {
        fits_close_file(fptr, &status);
        return 1;
    }

    if (naxis != 2 || read_naxes[0] != kWidth || read_naxes[1] != kHeight) {
        std::cerr << "[CFITSIO] Unexpected image shape: naxis=" << naxis
                  << " dims=(" << read_naxes[0] << ", " << read_naxes[1] << ")" << std::endl;
        fits_close_file(fptr, &status);
        return 1;
    }

    std::vector<int32_t> read_data(static_cast<size_t>(pixel_count), 0);
    int anynul = 0;
    fits_read_img(fptr, TINT, 1, pixel_count, nullptr, read_data.data(), &anynul, &status);
    if (!report_fits_error("fits_read_img", status)) {
        fits_close_file(fptr, &status);
        return 1;
    }

    fits_close_file(fptr, &status);
    if (!report_fits_error("fits_close_file(read)", status)) {
        return 1;
    }

    for (LONGLONG i = 0; i < pixel_count; ++i) {
        const size_t idx = static_cast<size_t>(i);
        if (read_data[idx] != write_data[idx]) {
            const long y = static_cast<long>(i / kWidth);
            const long x = static_cast<long>(i % kWidth);
            std::cerr << "[CFITSIO] Data mismatch at (x=" << x << ", y=" << y
                      << "): expected=" << write_data[idx]
                      << ", got=" << read_data[idx] << std::endl;
            return 1;
        }
    }

    std::cout << "[CFITSIO] SUCCESS: FITS image round-trip verified via Tachyon shim for "
              << filename << std::endl;
    return 0;
}
