#pragma once

#include <cstdint>
#include <iosfwd>
#include <string>

#include <aws/core/utils/memory/stl/AWSString.h>

#include "worker/active_mpu_runtime.hpp"
#include "worker/pressure_authority.hpp"

std::string format_bench_q3_ratio(uint64_t numerator, uint64_t denominator);

struct RuntimeMechanismDurableSnapshot {
    uint64_t local_durable_bytes = 0;
    uint64_t local_durable_extent_count = 0;
    uint64_t manifest_visible_generation = 0;
    uint64_t manifest_retained_wal_ref_count = 0;
    const char* wal_retention_mode = "";
    uint64_t wal_segment_count = 0;
    uint64_t wal_logical_bytes = 0;
    uint64_t wal_allocated_bytes = 0;
    uint64_t wal_segments_examined = 0;
    uint64_t wal_segments_removed = 0;
    uint64_t wal_bytes_removed = 0;
    uint64_t wal_active_segment_base_offset = 0;
    uint64_t wal_protected_ref_count = 0;
    uint64_t wal_pending_ref_count = 0;
};

void emit_runtime_mechanism_v1(std::ostream& os,
                               const char* reason_tag,
                               const char* result,
                               const char* mode,
                               uint32_t meta_offset,
                               const BenchQ3MechanismSnapshot& mechanism,
                               const RuntimeMechanismDurableSnapshot& durable);

void emit_bench_q3_v1(std::ostream& os,
                      const char* reason_tag,
                      const char* result,
                      const char* mode,
                      const Aws::String& key_name,
                      uint32_t meta_offset,
                      bool finalize_upload,
                      const BenchQ3UploadCounters& counters,
                      const BenchQ3MechanismSnapshot& mechanism,
                      uint64_t logical_file_bytes,
                      uint64_t upload_bytes);
