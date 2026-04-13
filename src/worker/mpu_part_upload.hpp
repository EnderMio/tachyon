#pragma once

#include <string>

namespace Aws::S3 {
class S3Client;
}

class SharedMemoryManager;
struct PageFlushTask;
struct SuperBlock;

void handle_mpu_upload_part(Aws::S3::S3Client& s3_client,
                            SharedMemoryManager& shm,
                            const SuperBlock* sb,
                            const std::string& bucket_name,
                            const PageFlushTask& task);
