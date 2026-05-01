#include <iostream>
#include <sstream>
#include <string>

#include "worker/runtime_mechanism_telemetry.hpp"

namespace {

bool contains(const std::string& haystack, const char* needle) {
    return haystack.find(needle) != std::string::npos;
}

bool case_runtime_mechanism_event_carries_local_durable_and_wal_metrics() {
    RuntimeMechanismSnapshot mechanism{};
    mechanism.pool_total_pages = 255;
    mechanism.pool_used_pages = 16;
    mechanism.pool_free_pages = 239;
    mechanism.backpressure_gate_state = "OPEN";
    mechanism.backpressure_high_pages = 216;
    mechanism.backpressure_low_pages = 178;
    mechanism.event_write_total = 7;
    mechanism.event_fsync_total = 3;
    mechanism.event_close_total = 5;
    mechanism.dispatcher_file_close_total_ms_max = 42;

    RuntimeMechanismDurableSnapshot durable{};
    durable.local_durable_bytes = 67'108'864;
    durable.local_durable_extent_count = 16;
    durable.manifest_visible_generation = 9;
    durable.manifest_retained_wal_ref_count = 16;
    durable.wal_retention_mode = "bounded";
    durable.wal_segment_count = 7;
    durable.wal_logical_bytes = 671'092'080;
    durable.wal_allocated_bytes = 469'764'456;
    durable.wal_segments_examined = 8;
    durable.wal_segments_removed = 3;
    durable.wal_bytes_removed = 201'327'624;
    durable.wal_active_segment_base_offset = 603'982'872;
    durable.wal_protected_ref_count = 16;
    durable.wal_pending_ref_count = 2;

    std::ostringstream out;
    emit_runtime_mechanism_v1(
        out,
        "LOCAL_DURABLE_STAGE",
        "published",
        "local_durable",
        68352,
        mechanism,
        durable);

    const std::string line = out.str();
    return contains(line, "runtime_mechanism_v1") &&
           contains(line, "reason_tag=LOCAL_DURABLE_STAGE") &&
           contains(line, "result=published") &&
           contains(line, "mode=local_durable") &&
           contains(line, "meta_offset=68352") &&
           contains(line, "pool_free_pages=239") &&
           contains(line, "backpressure_gate_state=OPEN") &&
           contains(line, "event_close_total=5") &&
           contains(line, "dispatcher_file_close_total_ms_max=42") &&
           contains(line, "local_durable_bytes=67108864") &&
           contains(line, "local_durable_extent_count=16") &&
           contains(line, "manifest_visible_generation=9") &&
           contains(line, "manifest_retained_wal_ref_count=16") &&
           contains(line, "wal_retention_mode=bounded") &&
           contains(line, "wal_segment_count=7") &&
           contains(line, "wal_logical_bytes=671092080") &&
           contains(line, "wal_allocated_bytes=469764456") &&
           contains(line, "wal_segments_examined=8") &&
           contains(line, "wal_segments_removed=3") &&
           contains(line, "wal_bytes_removed=201327624") &&
           contains(line, "wal_active_segment_base_offset=603982872") &&
           contains(line, "wal_protected_ref_count=16") &&
           contains(line, "wal_pending_ref_count=2");
}

}  // namespace

int main() {
    if (!case_runtime_mechanism_event_carries_local_durable_and_wal_metrics()) {
        std::cerr << "[FAIL] runtime_mechanism_v1 should carry local durable and WAL metrics."
                  << std::endl;
        return 1;
    }
    std::cout << "[PASS] runtime mechanism telemetry event contract holds." << std::endl;
    return 0;
}
