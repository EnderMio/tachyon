#include <algorithm>
#include <filesystem>
#include <iostream>
#include <string>
#include <system_error>
#include <vector>

#include <unistd.h>

#include "core/local_wal.hpp"
#include "worker/wal_reference_registry.hpp"

namespace {

std::filesystem::path make_unique_wal_path(const char* case_name) {
    const auto base = std::filesystem::temp_directory_path();
    const auto pid = static_cast<unsigned long long>(::getpid());
    const auto tick = static_cast<unsigned long long>(
        std::filesystem::file_time_type::clock::now().time_since_epoch().count());
    return base / (std::string("tachyon_wal_ref_registry_") + case_name + "_" +
                   std::to_string(pid) + "_" + std::to_string(tick) + ".bin");
}

void cleanup_wal_segments(const std::filesystem::path& wal_path) {
    std::error_code ec;
    std::filesystem::remove(wal_path, ec);
    const auto parent = wal_path.parent_path().empty()
                            ? std::filesystem::path(".")
                            : wal_path.parent_path();
    if (!std::filesystem::exists(parent, ec)) {
        return;
    }
    const std::string prefix = wal_path.filename().string() + ".seg.";
    for (const auto& entry : std::filesystem::directory_iterator(parent, ec)) {
        if (ec) {
            return;
        }
        if (entry.path().filename().string().rfind(prefix, 0) == 0) {
            std::filesystem::remove(entry.path(), ec);
        }
    }
}

bool append_ref(const std::filesystem::path& wal_path,
                uint32_t file_id,
                uint64_t tx_id,
                uint64_t logical_offset,
                uint32_t write_epoch,
                const std::vector<char>& data,
                tachyon::core::local_wal::DurableRangeRef* out_ref) {
    tachyon::core::local_wal::AppendResult append_result{};
    std::string error;
    const bool ok = tachyon::core::local_wal::append_transaction(
        wal_path,
        tachyon::core::local_wal::AppendRequest{
            .file_id = file_id,
            .tx_id = tx_id,
            .visible_file_size = logical_offset + static_cast<uint64_t>(data.size()),
            .writes = {
                tachyon::core::local_wal::WriteRange{
                    .file_offset = logical_offset,
                    .write_epoch = write_epoch,
                    .data = data,
                },
            },
        },
        &append_result,
        &error);
    if (!ok || append_result.refs.size() != 1) {
        return false;
    }
    if (out_ref) {
        *out_ref = append_result.refs.front();
    }
    return true;
}

bool same_wal_ref(const tachyon::core::local_wal::DurableRangeRef& lhs,
                  const tachyon::core::local_wal::DurableRangeRef& rhs) {
    return lhs.file_id == rhs.file_id &&
           lhs.tx_id == rhs.tx_id &&
           lhs.wal_record_offset == rhs.wal_record_offset &&
           lhs.wal_payload_offset == rhs.wal_payload_offset &&
           lhs.wal_payload_length == rhs.wal_payload_length &&
           lhs.logical_offset == rhs.logical_offset &&
           lhs.logical_length == rhs.logical_length &&
           lhs.write_epoch == rhs.write_epoch;
}

bool contains_ref(const std::vector<tachyon::core::local_wal::DurableRangeRef>& refs,
                  const tachyon::core::local_wal::DurableRangeRef& expected) {
    return std::any_of(refs.begin(), refs.end(), [&](const auto& ref) {
        return same_wal_ref(ref, expected);
    });
}

bool case_reload_keeps_unpublished_refs_pending() {
    const auto wal_path = make_unique_wal_path("pending_reload");
    cleanup_wal_segments(wal_path);

    tachyon::core::local_wal::DurableRangeRef ref{};
    if (!append_ref(wal_path, 3, 101, 0, 7, {'P', 'E', 'N', 'D'}, &ref)) {
        cleanup_wal_segments(wal_path);
        return false;
    }

    tachyon::worker::WalReferenceRegistry registry;
    std::string error;
    if (!registry.reload_from_wal(wal_path, &error)) {
        cleanup_wal_segments(wal_path);
        return false;
    }

    tachyon::core::local_wal::DurableRangeRef looked_up{};
    std::vector<tachyon::core::local_wal::DurableRangeRef> pending;
    registry.snapshot_pending_refs(&pending);
    const bool ok =
        pending.size() == 1 &&
        contains_ref(pending, ref) &&
        registry.lookup(ref.file_id,
                        ref.logical_offset,
                        ref.logical_length,
                        ref.write_epoch,
                        &looked_up) &&
        same_wal_ref(looked_up, ref);

    cleanup_wal_segments(wal_path);
    return ok;
}

bool case_published_refs_stay_lookupable_but_leave_pending_set() {
    const auto wal_path = make_unique_wal_path("published_filter");
    cleanup_wal_segments(wal_path);

    tachyon::core::local_wal::DurableRangeRef ref{};
    if (!append_ref(wal_path, 4, 202, 16, 8, {'D', 'O', 'N', 'E'}, &ref)) {
        cleanup_wal_segments(wal_path);
        return false;
    }

    tachyon::worker::WalReferenceRegistry registry;
    std::string error;
    if (!registry.reload_from_wal(wal_path, &error)) {
        cleanup_wal_segments(wal_path);
        return false;
    }
    registry.mark_refs_published({ref});

    std::vector<tachyon::core::local_wal::DurableRangeRef> pending;
    registry.snapshot_pending_refs(&pending);
    tachyon::core::local_wal::DurableRangeRef looked_up{};
    const bool after_mark_ok =
        pending.empty() &&
        registry.lookup(ref.file_id,
                        ref.logical_offset,
                        ref.logical_length,
                        ref.write_epoch,
                        &looked_up) &&
        same_wal_ref(looked_up, ref);

    if (!registry.reload_from_wal(wal_path, &error)) {
        cleanup_wal_segments(wal_path);
        return false;
    }
    pending.clear();
    registry.snapshot_pending_refs(&pending);
    const bool after_reload_ok = pending.empty();

    cleanup_wal_segments(wal_path);
    return after_mark_ok && after_reload_ok;
}

bool case_publishing_one_ref_preserves_other_pending_ref() {
    const auto wal_path = make_unique_wal_path("partial_publish");
    cleanup_wal_segments(wal_path);

    tachyon::core::local_wal::DurableRangeRef old_ref{};
    tachyon::core::local_wal::DurableRangeRef new_ref{};
    if (!append_ref(wal_path, 5, 301, 0, 1, {'O', 'L', 'D'}, &old_ref) ||
        !append_ref(wal_path, 6, 302, 0, 1, {'N', 'E', 'W'}, &new_ref)) {
        cleanup_wal_segments(wal_path);
        return false;
    }

    tachyon::worker::WalReferenceRegistry registry;
    std::string error;
    if (!registry.reload_from_wal(wal_path, &error)) {
        cleanup_wal_segments(wal_path);
        return false;
    }
    registry.mark_refs_published({new_ref});

    std::vector<tachyon::core::local_wal::DurableRangeRef> pending;
    registry.snapshot_pending_refs(&pending);
    const bool ok =
        pending.size() == 1 &&
        contains_ref(pending, old_ref) &&
        !contains_ref(pending, new_ref);

    cleanup_wal_segments(wal_path);
    return ok;
}

bool case_published_filter_uses_wal_identity_not_lookup_key() {
    const auto wal_path = make_unique_wal_path("full_wal_identity");
    cleanup_wal_segments(wal_path);

    tachyon::core::local_wal::DurableRangeRef first_ref{};
    tachyon::core::local_wal::DurableRangeRef second_ref{};
    if (!append_ref(wal_path, 7, 401, 0, 2, {'O', 'N', 'E'}, &first_ref) ||
        !append_ref(wal_path, 7, 402, 0, 2, {'T', 'W', 'O'}, &second_ref)) {
        cleanup_wal_segments(wal_path);
        return false;
    }

    tachyon::worker::WalReferenceRegistry registry;
    std::string error;
    if (!registry.reload_from_wal(wal_path, &error)) {
        cleanup_wal_segments(wal_path);
        return false;
    }
    registry.mark_refs_published({first_ref});

    std::vector<tachyon::core::local_wal::DurableRangeRef> pending;
    registry.snapshot_pending_refs(&pending);
    const bool ok =
        pending.size() == 1 &&
        contains_ref(pending, second_ref) &&
        !contains_ref(pending, first_ref);

    cleanup_wal_segments(wal_path);
    return ok;
}

}  // namespace

int main() {
    if (!case_reload_keeps_unpublished_refs_pending()) {
        std::cerr << "[FAIL] WAL registry should keep unpublished refs pending after reload."
                  << std::endl;
        return 1;
    }
    if (!case_published_refs_stay_lookupable_but_leave_pending_set()) {
        std::cerr << "[FAIL] WAL registry should retain lookup refs while filtering published pending refs."
                  << std::endl;
        return 1;
    }
    if (!case_publishing_one_ref_preserves_other_pending_ref()) {
        std::cerr << "[FAIL] WAL registry should only remove the published WAL ref from pending."
                  << std::endl;
        return 1;
    }
    if (!case_published_filter_uses_wal_identity_not_lookup_key()) {
        std::cerr << "[FAIL] WAL registry pending filter should use full WAL identity."
                  << std::endl;
        return 1;
    }
    return 0;
}
