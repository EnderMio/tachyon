#include <filesystem>
#include <fstream>
#include <iostream>
#include <cstdlib>
#include <string>
#include <system_error>
#include <vector>

#include <unistd.h>

#include "core/local_wal.hpp"

namespace {

std::filesystem::path make_unique_wal_path(const char* case_name) {
    const auto pid = static_cast<unsigned long long>(::getpid());
    const auto tick = static_cast<unsigned long long>(
        std::filesystem::file_time_type::clock::now().time_since_epoch().count());
    return std::filesystem::path("/var/tmp") /
           (std::string("tachyon_local_wal_") + case_name + "_" + std::to_string(pid) + "_" +
            std::to_string(tick) + ".bin");
}

void cleanup_file(const std::filesystem::path& path) {
    std::error_code ec;
    std::filesystem::remove(path, ec);
}

void cleanup_wal_files(const std::filesystem::path& path) {
    cleanup_file(path);
    const auto parent = path.parent_path();
    if (parent.empty()) {
        return;
    }
    const std::string prefix = path.filename().string() + ".seg.";
    std::error_code ec;
    for (const auto& entry : std::filesystem::directory_iterator(parent, ec)) {
        if (ec) {
            return;
        }
        const std::string name = entry.path().filename().string();
        if (name.rfind(prefix, 0) == 0) {
            std::filesystem::remove(entry.path(), ec);
            ec.clear();
        }
    }
}

struct ScopedEnvVar {
    explicit ScopedEnvVar(const char* key, const char* value) : key_(key) {
        const char* existing = std::getenv(key_);
        if (existing) {
            had_existing_ = true;
            old_value_ = existing;
        }
        ::setenv(key_, value, 1);
    }

    ~ScopedEnvVar() {
        if (had_existing_) {
            ::setenv(key_, old_value_.c_str(), 1);
        } else {
            ::unsetenv(key_);
        }
    }

    const char* key_;
    bool had_existing_{false};
    std::string old_value_;
};

struct ScopedUnsetEnvVar {
    explicit ScopedUnsetEnvVar(const char* key) : key_(key) {
        const char* existing = std::getenv(key_);
        if (existing) {
            had_existing_ = true;
            old_value_ = existing;
            ::unsetenv(key_);
        }
    }

    ~ScopedUnsetEnvVar() {
        if (had_existing_) {
            ::setenv(key_, old_value_.c_str(), 1);
        }
    }

    const char* key_;
    bool had_existing_{false};
    std::string old_value_;
};

bool case_bounded_retention_mode_uses_default_segment_size() {
    ScopedEnvVar retention_mode("TACHYON_LOCAL_WAL_RETENTION_MODE", "bounded");
    ScopedUnsetEnvVar segment_limit("TACHYON_LOCAL_WAL_SEGMENT_BYTES");
    return tachyon::core::local_wal::effective_segment_bytes() == 64ULL * 1024ULL * 1024ULL;
}

bool case_append_only_without_segment_override_stays_unsegmented() {
    ScopedEnvVar retention_mode("TACHYON_LOCAL_WAL_RETENTION_MODE", "append_only");
    ScopedUnsetEnvVar segment_limit("TACHYON_LOCAL_WAL_SEGMENT_BYTES");
    return tachyon::core::local_wal::effective_segment_bytes() == 0;
}

bool case_committed_transaction_survives_reload() {
    const auto wal_path = make_unique_wal_path("committed_reload");
    cleanup_file(wal_path);

    std::string error;
    tachyon::core::local_wal::AppendRequest request{};
    request.file_id = 7;
    request.tx_id = 11;
    request.visible_file_size = 5;
    request.writes.push_back(tachyon::core::local_wal::WriteRange{
        .file_offset = 0,
        .write_epoch = 3,
        .data = {'H', 'E', 'L', 'L', 'O'},
    });

    tachyon::core::local_wal::AppendResult append_result{};
    const bool append_ok =
        tachyon::core::local_wal::append_transaction(wal_path, request, &append_result, &error);
    if (!append_ok) {
        cleanup_file(wal_path);
        return false;
    }

    tachyon::core::local_wal::ReplayState state{};
    const auto load = tachyon::core::local_wal::load_replay_state(wal_path, &state);
    cleanup_file(wal_path);

    return load.status == tachyon::core::local_wal::LoadStatus::OK &&
           state.transactions.size() == 1 &&
           state.transactions[0].file_id == 7 &&
           state.transactions[0].tx_id == 11 &&
           state.transactions[0].writes.size() == 1 &&
           append_result.refs.size() == 1 &&
           append_result.refs[0].file_id == 7 &&
           append_result.refs[0].tx_id == 11 &&
           append_result.refs[0].wal_record_offset == 16 &&
           append_result.refs[0].wal_payload_length == 5 &&
           append_result.refs[0].logical_offset == 0 &&
           append_result.refs[0].logical_length == 5 &&
           append_result.refs[0].write_epoch == 3 &&
           std::string(state.transactions[0].writes[0].data.begin(),
                       state.transactions[0].writes[0].data.end()) == "HELLO";
}

bool case_append_result_reports_each_write_payload_ref() {
    const auto wal_path = make_unique_wal_path("multi_ref");
    cleanup_file(wal_path);

    std::string error;
    tachyon::core::local_wal::AppendRequest request{};
    request.file_id = 9;
    request.tx_id = 22;
    request.visible_file_size = 12;
    request.writes.push_back(tachyon::core::local_wal::WriteRange{
        .file_offset = 2,
        .write_epoch = 4,
        .data = {'A', 'B', 'C'},
    });
    request.writes.push_back(tachyon::core::local_wal::WriteRange{
        .file_offset = 8,
        .write_epoch = 5,
        .data = {'X', 'Y', 'Z', '!'},
    });

    tachyon::core::local_wal::AppendResult append_result{};
    const bool append_ok =
        tachyon::core::local_wal::append_transaction(wal_path, request, &append_result, &error);
    cleanup_file(wal_path);
    if (!append_ok || append_result.refs.size() != 2) {
        return false;
    }

    const auto& first = append_result.refs[0];
    const auto& second = append_result.refs[1];
    return first.file_id == 9 &&
           first.tx_id == 22 &&
           first.wal_record_offset == 16 &&
           first.wal_payload_offset == 32 + 24 + 16 &&
           first.wal_payload_length == 3 &&
           first.logical_offset == 2 &&
           first.logical_length == 3 &&
           first.write_epoch == 4 &&
           second.file_id == 9 &&
           second.tx_id == 22 &&
           second.wal_record_offset == first.wal_record_offset &&
           second.wal_payload_offset == first.wal_payload_offset + 3 + 16 &&
           second.wal_payload_length == 4 &&
           second.logical_offset == 8 &&
           second.logical_length == 4 &&
           second.write_epoch == 5;
}

bool case_load_durable_range_refs_reconstructs_append_refs() {
    const auto wal_path = make_unique_wal_path("load_refs");
    cleanup_file(wal_path);

    std::string error;
    tachyon::core::local_wal::AppendRequest request{};
    request.file_id = 4;
    request.tx_id = 33;
    request.visible_file_size = 16;
    request.writes.push_back(tachyon::core::local_wal::WriteRange{
        .file_offset = 1,
        .write_epoch = 6,
        .data = {'R', 'E', 'F'},
    });
    request.writes.push_back(tachyon::core::local_wal::WriteRange{
        .file_offset = 10,
        .write_epoch = 7,
        .data = {'D', 'A', 'T', 'A'},
    });

    tachyon::core::local_wal::AppendResult append_result{};
    if (!tachyon::core::local_wal::append_transaction(
            wal_path,
            request,
            &append_result,
            &error)) {
        cleanup_file(wal_path);
        return false;
    }

    std::vector<tachyon::core::local_wal::DurableRangeRef> loaded_refs;
    const auto load_result =
        tachyon::core::local_wal::load_durable_range_refs(wal_path, &loaded_refs);
    cleanup_file(wal_path);

    return load_result.status == tachyon::core::local_wal::LoadStatus::OK &&
           loaded_refs.size() == append_result.refs.size() &&
           loaded_refs[0].file_id == append_result.refs[0].file_id &&
           loaded_refs[0].tx_id == append_result.refs[0].tx_id &&
           loaded_refs[0].wal_record_offset == append_result.refs[0].wal_record_offset &&
           loaded_refs[0].wal_payload_offset == append_result.refs[0].wal_payload_offset &&
           loaded_refs[0].wal_payload_length == append_result.refs[0].wal_payload_length &&
           loaded_refs[0].logical_offset == append_result.refs[0].logical_offset &&
           loaded_refs[0].logical_length == append_result.refs[0].logical_length &&
           loaded_refs[0].write_epoch == append_result.refs[0].write_epoch &&
           loaded_refs[1].file_id == append_result.refs[1].file_id &&
           loaded_refs[1].tx_id == append_result.refs[1].tx_id &&
           loaded_refs[1].wal_record_offset == append_result.refs[1].wal_record_offset &&
           loaded_refs[1].wal_payload_offset == append_result.refs[1].wal_payload_offset &&
           loaded_refs[1].wal_payload_length == append_result.refs[1].wal_payload_length &&
           loaded_refs[1].logical_offset == append_result.refs[1].logical_offset &&
           loaded_refs[1].logical_length == append_result.refs[1].logical_length &&
           loaded_refs[1].write_epoch == append_result.refs[1].write_epoch;
}

bool case_read_durable_range_ref_reads_payload_bytes() {
    const auto wal_path = make_unique_wal_path("read_ref_payload");
    cleanup_file(wal_path);

    std::string error;
    tachyon::core::local_wal::AppendRequest request{};
    request.file_id = 6;
    request.tx_id = 44;
    request.visible_file_size = 4;
    request.writes.push_back(tachyon::core::local_wal::WriteRange{
        .file_offset = 0,
        .write_epoch = 12,
        .data = {'R', 'E', 'A', 'D'},
    });

    tachyon::core::local_wal::AppendResult append_result{};
    if (!tachyon::core::local_wal::append_transaction(
            wal_path,
            request,
            &append_result,
            &error) ||
        append_result.refs.size() != 1) {
        cleanup_file(wal_path);
        return false;
    }

    std::vector<char> bytes;
    const bool read_ok = tachyon::core::local_wal::read_durable_range_ref(
        wal_path,
        append_result.refs[0],
        &bytes,
        &error);
    cleanup_file(wal_path);

    return read_ok &&
           error.empty() &&
           std::string(bytes.begin(), bytes.end()) == "READ";
}

bool case_segmented_wal_preserves_logical_refs() {
    ScopedEnvVar segment_limit("TACHYON_LOCAL_WAL_SEGMENT_BYTES", "160");
    const auto wal_path = make_unique_wal_path("segmented_refs");
    cleanup_wal_files(wal_path);

    std::string error;
    tachyon::core::local_wal::AppendRequest first{};
    first.file_id = 10;
    first.tx_id = 101;
    first.visible_file_size = 32;
    first.writes.push_back(tachyon::core::local_wal::WriteRange{
        .file_offset = 0,
        .write_epoch = 1,
        .data = std::vector<char>(32, 'A'),
    });

    tachyon::core::local_wal::AppendRequest second{};
    second.file_id = 10;
    second.tx_id = 102;
    second.visible_file_size = 64;
    second.writes.push_back(tachyon::core::local_wal::WriteRange{
        .file_offset = 32,
        .write_epoch = 2,
        .data = std::vector<char>(32, 'B'),
    });

    tachyon::core::local_wal::AppendResult first_append{};
    tachyon::core::local_wal::AppendResult second_append{};
    if (!tachyon::core::local_wal::append_transaction(wal_path, first, &first_append, &error) ||
        !tachyon::core::local_wal::append_transaction(wal_path, second, &second_append, &error) ||
        first_append.refs.size() != 1 ||
        second_append.refs.size() != 1 ||
        second_append.refs[0].wal_record_offset <= first_append.refs[0].wal_record_offset) {
        cleanup_wal_files(wal_path);
        return false;
    }

    const std::filesystem::path second_segment_path =
        wal_path.string() + ".seg." + std::to_string(second_append.refs[0].wal_record_offset - 16);
    if (!std::filesystem::exists(second_segment_path)) {
        cleanup_wal_files(wal_path);
        return false;
    }

    tachyon::core::local_wal::ReplayState state{};
    const auto replay_load = tachyon::core::local_wal::load_replay_state(wal_path, &state);
    std::vector<tachyon::core::local_wal::DurableRangeRef> loaded_refs;
    const auto ref_load = tachyon::core::local_wal::load_durable_range_refs(wal_path, &loaded_refs);
    std::vector<char> first_bytes;
    std::vector<char> second_bytes;
    const bool read_first = tachyon::core::local_wal::read_durable_range_ref(
        wal_path,
        first_append.refs[0],
        &first_bytes,
        &error);
    const bool read_second = tachyon::core::local_wal::read_durable_range_ref(
        wal_path,
        second_append.refs[0],
        &second_bytes,
        &error);
    cleanup_wal_files(wal_path);

    return replay_load.status == tachyon::core::local_wal::LoadStatus::OK &&
           ref_load.status == tachyon::core::local_wal::LoadStatus::OK &&
           state.transactions.size() == 2 &&
           state.transactions[0].tx_id == 101 &&
           state.transactions[1].tx_id == 102 &&
           loaded_refs.size() == 2 &&
           loaded_refs[0].wal_record_offset == first_append.refs[0].wal_record_offset &&
           loaded_refs[1].wal_record_offset == second_append.refs[0].wal_record_offset &&
           read_first &&
           read_second &&
           std::string(first_bytes.begin(), first_bytes.end()) == std::string(32, 'A') &&
           std::string(second_bytes.begin(), second_bytes.end()) == std::string(32, 'B');
}

bool case_prune_removes_unprotected_inactive_segments() {
    ScopedEnvVar segment_limit("TACHYON_LOCAL_WAL_SEGMENT_BYTES", "160");
    const auto wal_path = make_unique_wal_path("prune_unprotected");
    cleanup_wal_files(wal_path);

    std::string error;
    tachyon::core::local_wal::AppendRequest first{};
    first.file_id = 11;
    first.tx_id = 201;
    first.visible_file_size = 32;
    first.writes.push_back(tachyon::core::local_wal::WriteRange{
        .file_offset = 0,
        .write_epoch = 1,
        .data = std::vector<char>(32, 'C'),
    });

    tachyon::core::local_wal::AppendRequest second{};
    second.file_id = 11;
    second.tx_id = 202;
    second.visible_file_size = 64;
    second.writes.push_back(tachyon::core::local_wal::WriteRange{
        .file_offset = 32,
        .write_epoch = 2,
        .data = std::vector<char>(32, 'D'),
    });

    tachyon::core::local_wal::AppendResult first_append{};
    tachyon::core::local_wal::AppendResult second_append{};
    if (!tachyon::core::local_wal::append_transaction(wal_path, first, &first_append, &error) ||
        !tachyon::core::local_wal::append_transaction(wal_path, second, &second_append, &error) ||
        first_append.refs.empty() ||
        second_append.refs.empty()) {
        cleanup_wal_files(wal_path);
        return false;
    }

    tachyon::core::local_wal::RetentionResult prune{};
    if (!tachyon::core::local_wal::prune_reclaimable_segments(
            wal_path,
            {second_append.refs[0]},
            &prune,
            &error)) {
        cleanup_wal_files(wal_path);
        return false;
    }

    std::vector<char> second_bytes;
    const bool read_second = tachyon::core::local_wal::read_durable_range_ref(
        wal_path,
        second_append.refs[0],
        &second_bytes,
        &error);
    std::vector<char> first_bytes;
    const bool read_first = tachyon::core::local_wal::read_durable_range_ref(
        wal_path,
        first_append.refs[0],
        &first_bytes,
        &error);
    cleanup_wal_files(wal_path);

    return prune.segments_removed == 1 &&
           prune.bytes_removed > 0 &&
           read_second &&
           std::string(second_bytes.begin(), second_bytes.end()) == std::string(32, 'D') &&
           !read_first;
}

bool case_prune_keeps_protected_old_segment() {
    ScopedEnvVar segment_limit("TACHYON_LOCAL_WAL_SEGMENT_BYTES", "160");
    const auto wal_path = make_unique_wal_path("prune_protected_old");
    cleanup_wal_files(wal_path);

    std::string error;
    tachyon::core::local_wal::AppendRequest first{};
    first.file_id = 12;
    first.tx_id = 301;
    first.visible_file_size = 32;
    first.writes.push_back(tachyon::core::local_wal::WriteRange{
        .file_offset = 0,
        .write_epoch = 1,
        .data = std::vector<char>(32, 'E'),
    });

    tachyon::core::local_wal::AppendRequest second{};
    second.file_id = 12;
    second.tx_id = 302;
    second.visible_file_size = 64;
    second.writes.push_back(tachyon::core::local_wal::WriteRange{
        .file_offset = 32,
        .write_epoch = 2,
        .data = std::vector<char>(32, 'F'),
    });

    tachyon::core::local_wal::AppendResult first_append{};
    tachyon::core::local_wal::AppendResult second_append{};
    if (!tachyon::core::local_wal::append_transaction(wal_path, first, &first_append, &error) ||
        !tachyon::core::local_wal::append_transaction(wal_path, second, &second_append, &error) ||
        first_append.refs.empty() ||
        second_append.refs.empty()) {
        cleanup_wal_files(wal_path);
        return false;
    }

    tachyon::core::local_wal::RetentionResult prune{};
    if (!tachyon::core::local_wal::prune_reclaimable_segments(
            wal_path,
            {first_append.refs[0]},
            &prune,
            &error)) {
        cleanup_wal_files(wal_path);
        return false;
    }

    std::vector<char> first_bytes;
    const bool read_first = tachyon::core::local_wal::read_durable_range_ref(
        wal_path,
        first_append.refs[0],
        &first_bytes,
        &error);
    cleanup_wal_files(wal_path);

    return prune.segments_removed == 0 &&
           prune.bytes_removed == 0 &&
           read_first &&
           std::string(first_bytes.begin(), first_bytes.end()) == std::string(32, 'E');
}

bool case_segment_stats_report_allocated_bytes_and_logical_high_watermark() {
    ScopedEnvVar segment_limit("TACHYON_LOCAL_WAL_SEGMENT_BYTES", "160");
    const auto wal_path = make_unique_wal_path("segment_stats");
    cleanup_wal_files(wal_path);

    std::string error;
    tachyon::core::local_wal::AppendRequest first{};
    first.file_id = 13;
    first.tx_id = 401;
    first.visible_file_size = 32;
    first.writes.push_back(tachyon::core::local_wal::WriteRange{
        .file_offset = 0,
        .write_epoch = 1,
        .data = std::vector<char>(32, 'G'),
    });

    tachyon::core::local_wal::AppendRequest second{};
    second.file_id = 13;
    second.tx_id = 402;
    second.visible_file_size = 64;
    second.writes.push_back(tachyon::core::local_wal::WriteRange{
        .file_offset = 32,
        .write_epoch = 2,
        .data = std::vector<char>(32, 'H'),
    });

    tachyon::core::local_wal::AppendResult first_append{};
    tachyon::core::local_wal::AppendResult second_append{};
    if (!tachyon::core::local_wal::append_transaction(wal_path, first, &first_append, &error) ||
        !tachyon::core::local_wal::append_transaction(wal_path, second, &second_append, &error) ||
        first_append.refs.empty() ||
        second_append.refs.empty()) {
        cleanup_wal_files(wal_path);
        return false;
    }

    tachyon::core::local_wal::SegmentStats before_prune{};
    if (!tachyon::core::local_wal::read_segment_stats(wal_path, &before_prune, &error)) {
        cleanup_wal_files(wal_path);
        return false;
    }

    tachyon::core::local_wal::RetentionResult prune{};
    if (!tachyon::core::local_wal::prune_reclaimable_segments(
            wal_path,
            {second_append.refs[0]},
            &prune,
            &error)) {
        cleanup_wal_files(wal_path);
        return false;
    }

    tachyon::core::local_wal::SegmentStats after_prune{};
    const bool stats_ok =
        tachyon::core::local_wal::read_segment_stats(wal_path, &after_prune, &error);
    cleanup_wal_files(wal_path);

    return stats_ok &&
           before_prune.segment_count == 2 &&
           before_prune.allocated_bytes == 272 &&
           before_prune.logical_bytes == 272 &&
           before_prune.active_segment_base_offset == 136 &&
           prune.segments_removed == 1 &&
           after_prune.segment_count == 1 &&
           after_prune.allocated_bytes == 136 &&
           after_prune.logical_bytes == before_prune.logical_bytes &&
           after_prune.active_segment_base_offset == before_prune.active_segment_base_offset;
}

bool case_torn_tail_is_ignored() {
    const auto wal_path = make_unique_wal_path("torn_tail");
    cleanup_file(wal_path);

    std::string error;
    tachyon::core::local_wal::AppendRequest request{};
    request.file_id = 3;
    request.tx_id = 9;
    request.visible_file_size = 4;
    request.writes.push_back(tachyon::core::local_wal::WriteRange{
        .file_offset = 0,
        .write_epoch = 1,
        .data = {'D', 'A', 'T', 'A'},
    });

    if (!tachyon::core::local_wal::append_transaction(wal_path, request, &error)) {
        cleanup_file(wal_path);
        return false;
    }

    {
        std::ofstream tail(wal_path, std::ios::binary | std::ios::app);
        const char bytes[5] = {'T', 'A', 'I', 'L', '!'};
        tail.write(bytes, sizeof(bytes));
    }

    tachyon::core::local_wal::ReplayState state{};
    const auto load = tachyon::core::local_wal::load_replay_state(wal_path, &state);
    cleanup_file(wal_path);

    return load.status == tachyon::core::local_wal::LoadStatus::OK &&
           load.ignored_torn_tail &&
           state.transactions.size() == 1;
}

}  // namespace

int main() {
    if (!case_bounded_retention_mode_uses_default_segment_size()) {
        std::cerr << "[FAIL] bounded WAL retention mode did not use a core default segment size."
                  << std::endl;
        return 1;
    }
    if (!case_append_only_without_segment_override_stays_unsegmented()) {
        std::cerr << "[FAIL] append-only WAL unexpectedly used a default segment size." << std::endl;
        return 1;
    }
    if (!case_committed_transaction_survives_reload()) {
        std::cerr << "[FAIL] committed local WAL transaction was not replayed." << std::endl;
        return 1;
    }
    if (!case_append_result_reports_each_write_payload_ref()) {
        std::cerr << "[FAIL] local WAL append did not return durable write refs." << std::endl;
        return 1;
    }
    if (!case_load_durable_range_refs_reconstructs_append_refs()) {
        std::cerr << "[FAIL] local WAL durable refs could not be reconstructed from file." << std::endl;
        return 1;
    }
    if (!case_read_durable_range_ref_reads_payload_bytes()) {
        std::cerr << "[FAIL] local WAL durable ref did not read payload bytes." << std::endl;
        return 1;
    }
    if (!case_segmented_wal_preserves_logical_refs()) {
        std::cerr << "[FAIL] segmented local WAL did not preserve logical refs." << std::endl;
        return 1;
    }
    if (!case_prune_removes_unprotected_inactive_segments()) {
        std::cerr << "[FAIL] local WAL retention did not remove unprotected inactive segments." << std::endl;
        return 1;
    }
    if (!case_prune_keeps_protected_old_segment()) {
        std::cerr << "[FAIL] local WAL retention removed a protected old segment." << std::endl;
        return 1;
    }
    if (!case_segment_stats_report_allocated_bytes_and_logical_high_watermark()) {
        std::cerr << "[FAIL] local WAL segment stats did not report allocated bytes and high watermark."
                  << std::endl;
        return 1;
    }
    if (!case_torn_tail_is_ignored()) {
        std::cerr << "[FAIL] local WAL torn tail handling regressed." << std::endl;
        return 1;
    }

    std::cout << "[PASS] local WAL persists committed transactions and ignores torn tails." << std::endl;
    return 0;
}
