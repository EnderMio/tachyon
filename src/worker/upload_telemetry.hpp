#pragma once

#include <cstdint>
#include <iosfwd>
#include <string>

#include <aws/core/utils/memory/stl/AWSString.h>

#include "worker/active_mpu_runtime.hpp"
#include "worker/runtime_mechanism_snapshot.hpp"

std::string format_bench_q3_ratio(uint64_t numerator, uint64_t denominator);

void emit_bench_q3_v1(std::ostream& os,
                      const char* reason_tag,
                      const char* result,
                      const char* mode,
                      const Aws::String& key_name,
                      uint32_t meta_offset,
                      bool finalize_upload,
                      const BenchQ3UploadCounters& counters,
                      const RuntimeMechanismSnapshot& mechanism,
                      uint64_t logical_file_bytes,
                      uint64_t upload_bytes);
