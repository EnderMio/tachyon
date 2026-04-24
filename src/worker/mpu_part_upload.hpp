#pragma once

#include <cstddef>
#include <cstdint>
#include <string>

#include <aws/core/utils/memory/stl/AWSString.h>

namespace Aws::S3 {
class S3Client;
}

class SharedMemoryManager;
struct FinalizeFailureInfo;
struct WorkerTask;
struct SuperBlock;

void handle_mpu_upload_part(Aws::S3::S3Client& s3_client,
                            SharedMemoryManager& shm,
                            const SuperBlock* sb,
                            const std::string& bucket_name,
                            const WorkerTask& task);

bool fetch_object_range_into_buffer(Aws::S3::S3Client& s3_client,
                                    const std::string& bucket_name,
                                    const Aws::String& key_name,
                                    uint64_t range_start,
                                    size_t range_len,
                                    char* dst,
                                    std::string* err_msg,
                                    FinalizeFailureInfo* out_failure = nullptr);
