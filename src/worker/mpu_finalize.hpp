#pragma once

#include <cstddef>
#include <functional>
#include <iosfwd>
#include <memory>
#include <string>

#include <aws/core/utils/memory/stl/AWSString.h>

namespace Aws::S3 {
class S3Client;
}

class SharedMemoryManager;
struct FileMeta;
struct FinalizeFailureInfo;
struct MPURuntimeContext;
struct MPUState;
struct SuperBlock;

struct MPUFinalizeContext {
    Aws::S3::S3Client& s3_client;
    SharedMemoryManager& shm;
    const SuperBlock* sb;
    const std::string& bucket_name;
    FileMeta* meta;
    uint32_t meta_offset;
    MPURuntimeContext& mpu_ctx;
    std::shared_ptr<MPUState> state;
    const Aws::String& key_name;
    const std::string& key_name_str;
    const char* reason_tag;
    std::function<bool(FinalizeFailureInfo*, std::string*, size_t*)> schedule_dirty_once;
    std::function<void(std::ostream&, const char*)> emit_bench_q3;
};

bool finalize_active_mpu_upload(MPUFinalizeContext& ctx,
                                FinalizeFailureInfo* out_finalize_failure);
