#include <aws/core/Aws.h>
#include <aws/core/auth/AWSCredentials.h>
#include <aws/core/http/Scheme.h>
#include <aws/core/utils/stream/PreallocatedStreamBuf.h>
#include <aws/s3/S3Client.h>
#include <aws/s3/model/AbortMultipartUploadRequest.h>
#include <aws/s3/model/CompleteMultipartUploadRequest.h>
#include <aws/s3/model/CompletedMultipartUpload.h>
#include <aws/s3/model/CompletedPart.h>
#include <aws/s3/model/CreateBucketRequest.h>
#include <aws/s3/model/CreateMultipartUploadRequest.h>
#include <aws/s3/model/DeleteObjectRequest.h>
#include <aws/s3/model/HeadBucketRequest.h>
#include <aws/s3/model/UploadPartRequest.h>

#include <algorithm>
#include <atomic>
#include <cerrno>
#include <chrono>
#include <cstdlib>
#include <iomanip>
#include <iostream>
#include <limits>
#include <memory>
#include <mutex>
#include <string>
#include <thread>
#include <vector>

#include "core/s3_multipart_limits.hpp"

namespace {

constexpr std::size_t kMiB = 1024ULL * 1024ULL;
constexpr std::size_t kGiB = 1024ULL * 1024ULL * 1024ULL;
constexpr std::size_t kMultipartMinPartBytes = 5ULL * kMiB;

std::string get_env_string(const char* key, const std::string& default_value) {
    const char* value = std::getenv(key);
    return (value != nullptr && value[0] != '\0') ? std::string(value) : default_value;
}

std::size_t get_env_u64(const char* key, std::size_t default_value) {
    const char* value = std::getenv(key);
    if (value == nullptr || value[0] == '\0') {
        return default_value;
    }

    errno = 0;
    char* end = nullptr;
    const unsigned long long parsed = std::strtoull(value, &end, 10);
    if (errno != 0 || end == value || *end != '\0' || parsed == 0ULL) {
        return default_value;
    }
    if (parsed > static_cast<unsigned long long>(std::numeric_limits<std::size_t>::max())) {
        return default_value;
    }
    return static_cast<std::size_t>(parsed);
}

bool get_env_bool(const char* key, bool default_value) {
    const char* value = std::getenv(key);
    if (value == nullptr || value[0] == '\0') {
        return default_value;
    }
    const std::string s(value);
    return s == "1" || s == "true" || s == "True" || s == "yes" || s == "on";
}

Aws::Http::Scheme endpoint_scheme(const std::string& endpoint) {
    if (endpoint.rfind("https://", 0) == 0) {
        return Aws::Http::Scheme::HTTPS;
    }
    return Aws::Http::Scheme::HTTP;
}

class MemoryViewStream final : public Aws::IOStream {
public:
    MemoryViewStream(unsigned char* bytes, std::size_t len)
        : Aws::IOStream(nullptr),
          buffer_(std::make_unique<Aws::Utils::Stream::PreallocatedStreamBuf>(
              bytes, static_cast<uint64_t>(len))) {
        rdbuf(buffer_.get());
        clear();
        seekg(0, std::ios::beg);
    }

private:
    std::unique_ptr<Aws::Utils::Stream::PreallocatedStreamBuf> buffer_;
};

bool ensure_bucket_exists(Aws::S3::S3Client& s3_client, const std::string& bucket) {
    Aws::S3::Model::HeadBucketRequest head_req;
    head_req.SetBucket(bucket.c_str());
    const auto head_outcome = s3_client.HeadBucket(head_req);
    if (head_outcome.IsSuccess()) {
        return true;
    }

    Aws::S3::Model::CreateBucketRequest create_req;
    create_req.SetBucket(bucket.c_str());
    const auto create_outcome = s3_client.CreateBucket(create_req);
    if (create_outcome.IsSuccess()) {
        std::cout << "[RawS3Bench] Created bucket: " << bucket << std::endl;
        return true;
    }

    std::cerr << "[RawS3Bench] HeadBucket failed: " << head_outcome.GetError().GetMessage()
              << " | CreateBucket failed: " << create_outcome.GetError().GetMessage() << std::endl;
    return false;
}

void try_abort_upload(Aws::S3::S3Client& s3_client,
                      const std::string& bucket,
                      const std::string& key,
                      const Aws::String& upload_id) {
    if (upload_id.empty()) {
        return;
    }
    Aws::S3::Model::AbortMultipartUploadRequest abort_req;
    abort_req.SetBucket(bucket.c_str());
    abort_req.SetKey(key.c_str());
    abort_req.SetUploadId(upload_id);
    const auto abort_outcome = s3_client.AbortMultipartUpload(abort_req);
    if (!abort_outcome.IsSuccess()) {
        std::cerr << "[RawS3Bench] AbortMultipartUpload failed: "
                  << abort_outcome.GetError().GetMessage() << std::endl;
    }
}

int run_benchmark() {
    const std::string endpoint = get_env_string("S3_ENDPOINT", "http://127.0.0.1:4566");
    const std::string bucket = get_env_string("S3_BUCKET", "tachyon-data");
    const std::string region = get_env_string("S3_REGION", "us-east-1");
    const std::string access_key = get_env_string("S3_ACCESS_KEY", "test");
    const std::string secret_key = get_env_string("S3_SECRET_KEY", "test");
    const bool use_virtual_addressing = get_env_bool("S3_VIRTUAL_HOST", false);

    const std::size_t total_bytes = get_env_u64("RAW_S3_TOTAL_BYTES", kGiB);
    const std::size_t configured_part_mib = get_env_u64("RAW_S3_PART_MIB", 8ULL);
    std::size_t part_size_bytes = configured_part_mib * kMiB;
    if (part_size_bytes < kMultipartMinPartBytes) {
        part_size_bytes = kMultipartMinPartBytes;
    }

    const std::size_t default_concurrency = std::max<std::size_t>(4ULL, std::thread::hardware_concurrency());
    std::size_t concurrency = get_env_u64("RAW_S3_CONCURRENCY", default_concurrency);
    if (concurrency == 0) {
        concurrency = 1;
    }

    const auto now_ns = std::chrono::duration_cast<std::chrono::nanoseconds>(
                            std::chrono::system_clock::now().time_since_epoch())
                            .count();
    const std::string generated_default_key = "raw_s3_bench_" + std::to_string(now_ns) + ".bin";
    const std::string object_key = get_env_string("RAW_S3_OBJECT_KEY", generated_default_key);

    const bool keep_object = get_env_bool("RAW_S3_KEEP_OBJECT", false);
    const std::size_t max_connections =
        get_env_u64("RAW_S3_MAX_CONNECTIONS", std::max<std::size_t>(64ULL, concurrency * 2ULL));

    if (part_size_bytes == 0 || total_bytes == 0) {
        std::cerr << "[RawS3Bench] Invalid RAW_S3_TOTAL_BYTES or RAW_S3_PART_MIB." << std::endl;
        return 1;
    }

    const std::size_t part_count = (total_bytes + part_size_bytes - 1ULL) / part_size_bytes;
    if (part_count == 0 ||
        part_count > static_cast<std::size_t>(tachyon::s3::kMultipartMaxParts)) {
        std::cerr << "[RawS3Bench] MPU part count must be in [1, "
                  << tachyon::s3::kMultipartMaxParts << "], got " << part_count
                  << "." << std::endl;
        return 1;
    }
    concurrency = std::min(concurrency, part_count);

    std::vector<unsigned char> payload;
    try {
        payload.resize(total_bytes);
    } catch (const std::bad_alloc&) {
        std::cerr << "[RawS3Bench] Failed to allocate " << total_bytes << " bytes in memory."
                  << std::endl;
        return 1;
    }
    std::fill(payload.begin(), payload.end(), static_cast<unsigned char>(0x5A));

    Aws::S3::S3ClientConfiguration client_config;
    client_config.region = region.c_str();
    client_config.endpointOverride = endpoint.c_str();
    client_config.scheme = endpoint_scheme(endpoint);
    client_config.useVirtualAddressing = use_virtual_addressing;
    client_config.maxConnections = static_cast<unsigned>(max_connections);

    Aws::S3::S3Client s3_client(
        Aws::Auth::AWSCredentials(access_key.c_str(), secret_key.c_str()), nullptr, client_config);

    if (!ensure_bucket_exists(s3_client, bucket)) {
        return 1;
    }

    std::cout << "[RawS3Bench] Endpoint: " << endpoint << std::endl;
    std::cout << "[RawS3Bench] Bucket: " << bucket << std::endl;
    std::cout << "[RawS3Bench] Object Key: " << object_key << std::endl;
    std::cout << "[RawS3Bench] Payload: " << (total_bytes / kMiB) << " MiB"
              << " | Part: " << (part_size_bytes / kMiB) << " MiB"
              << " | Parts: " << part_count << " | Concurrency: " << concurrency
              << " | MaxConnections: " << max_connections << std::endl;

    Aws::S3::Model::CreateMultipartUploadRequest create_req;
    create_req.SetBucket(bucket.c_str());
    create_req.SetKey(object_key.c_str());
    const auto create_outcome = s3_client.CreateMultipartUpload(create_req);
    if (!create_outcome.IsSuccess()) {
        std::cerr << "[RawS3Bench] CreateMultipartUpload failed: "
                  << create_outcome.GetError().GetMessage() << std::endl;
        return 1;
    }
    const Aws::String upload_id = create_outcome.GetResult().GetUploadId();

    std::vector<Aws::String> etags(part_count);
    std::atomic<std::size_t> next_part_idx{0};
    std::atomic<bool> upload_failed{false};
    std::mutex error_mu;
    std::string error_message;

    const auto start = std::chrono::steady_clock::now();

    std::vector<std::thread> workers;
    workers.reserve(concurrency);
    for (std::size_t worker_idx = 0; worker_idx < concurrency; ++worker_idx) {
        workers.emplace_back([&]() {
            for (;;) {
                if (upload_failed.load(std::memory_order_acquire)) {
                    return;
                }

                const std::size_t part_idx = next_part_idx.fetch_add(1ULL, std::memory_order_acq_rel);
                if (part_idx >= part_count) {
                    return;
                }

                const std::size_t offset = part_idx * part_size_bytes;
                const std::size_t bytes_this_part = std::min(part_size_bytes, total_bytes - offset);
                const int part_number = static_cast<int>(part_idx + 1ULL);

                Aws::S3::Model::UploadPartRequest upload_req;
                upload_req.SetBucket(bucket.c_str());
                upload_req.SetKey(object_key.c_str());
                upload_req.SetUploadId(upload_id);
                upload_req.SetPartNumber(part_number);
                upload_req.SetContentLength(static_cast<long long>(bytes_this_part));
                auto body = Aws::MakeShared<MemoryViewStream>(
                    "RawS3BenchBody", payload.data() + offset, bytes_this_part);
                upload_req.SetBody(body);

                const auto upload_outcome = s3_client.UploadPart(upload_req);
                if (!upload_outcome.IsSuccess()) {
                    if (!upload_failed.exchange(true, std::memory_order_acq_rel)) {
                        std::lock_guard<std::mutex> guard(error_mu);
                        error_message = "UploadPart #" + std::to_string(part_number) + " failed: " +
                                        upload_outcome.GetError().GetMessage();
                    }
                    return;
                }
                etags[part_idx] = upload_outcome.GetResult().GetETag();
            }
        });
    }

    for (auto& worker : workers) {
        worker.join();
    }

    if (upload_failed.load(std::memory_order_acquire)) {
        try_abort_upload(s3_client, bucket, object_key, upload_id);
        std::cerr << "[RawS3Bench] " << error_message << std::endl;
        return 1;
    }

    Aws::Vector<Aws::S3::Model::CompletedPart> completed_parts;
    completed_parts.reserve(part_count);
    for (std::size_t i = 0; i < part_count; ++i) {
        if (etags[i].empty()) {
            try_abort_upload(s3_client, bucket, object_key, upload_id);
            std::cerr << "[RawS3Bench] Missing ETag for part #" << (i + 1ULL) << std::endl;
            return 1;
        }
        Aws::S3::Model::CompletedPart completed_part;
        completed_part.SetPartNumber(static_cast<int>(i + 1ULL));
        completed_part.SetETag(etags[i]);
        completed_parts.push_back(completed_part);
    }

    Aws::S3::Model::CompletedMultipartUpload completed_upload;
    completed_upload.SetParts(completed_parts);

    Aws::S3::Model::CompleteMultipartUploadRequest complete_req;
    complete_req.SetBucket(bucket.c_str());
    complete_req.SetKey(object_key.c_str());
    complete_req.SetUploadId(upload_id);
    complete_req.SetMultipartUpload(completed_upload);

    const auto complete_outcome = s3_client.CompleteMultipartUpload(complete_req);
    const auto end = std::chrono::steady_clock::now();
    if (!complete_outcome.IsSuccess()) {
        try_abort_upload(s3_client, bucket, object_key, upload_id);
        std::cerr << "[RawS3Bench] CompleteMultipartUpload failed: "
                  << complete_outcome.GetError().GetMessage() << std::endl;
        return 1;
    }

    const std::chrono::duration<double> elapsed = end - start;
    const double elapsed_seconds = elapsed.count();
    const double throughput_mib_s =
        (static_cast<double>(total_bytes) / static_cast<double>(kMiB)) / elapsed_seconds;

    std::cout << std::fixed << std::setprecision(2);
    std::cout << "[RawS3Bench] Wall-clock (first UploadPart dispatch -> CompleteMultipartUpload): "
              << elapsed_seconds << " s" << std::endl;
    std::cout << "[RawS3Bench] Throughput: " << throughput_mib_s << " MiB/s" << std::endl;

    if (!keep_object) {
        Aws::S3::Model::DeleteObjectRequest delete_req;
        delete_req.SetBucket(bucket.c_str());
        delete_req.SetKey(object_key.c_str());
        const auto delete_outcome = s3_client.DeleteObject(delete_req);
        if (!delete_outcome.IsSuccess()) {
            std::cerr << "[RawS3Bench] DeleteObject cleanup failed: "
                      << delete_outcome.GetError().GetMessage() << std::endl;
        }
    }

    return 0;
}

}  // namespace

int main() {
    Aws::SDKOptions options;
    Aws::InitAPI(options);
    const int rc = run_benchmark();
    Aws::ShutdownAPI(options);
    return rc;
}
