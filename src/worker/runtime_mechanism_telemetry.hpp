#pragma once

#include <cstdint>
#include <iosfwd>

#include "worker/runtime_mechanism_snapshot.hpp"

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
                               const RuntimeMechanismSnapshot& mechanism,
                               const RuntimeMechanismDurableSnapshot& durable);
