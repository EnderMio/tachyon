#include <cassert>
#include <cstdlib>
#include <cstring>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <string>
#include <system_error>
#include <vector>

#include <fcntl.h>
#include <unistd.h>

#include "core/local_wal.hpp"
#include "worker/manifest_journal.hpp"
#include "worker/manifest_journal_format.hpp"

namespace {

using namespace tachyon::worker::manifest_journal;

struct LegacyV2PublishedGenerationPrefix {
    ManifestGenerationId generation;
    uint64_t visible_file_size;
    uint32_t visible_extent_count;
    uint32_t retired_extent_count;
};

static_assert(sizeof(LegacyV2PublishedGenerationPrefix) == 32);

std::filesystem::path make_unique_journal_path(const char* case_name) {
    const auto base = std::filesystem::temp_directory_path();
    const auto pid = static_cast<unsigned long long>(::getpid());
    const auto tick = static_cast<unsigned long long>(
        std::filesystem::file_time_type::clock::now().time_since_epoch().count());
    return base / (std::string("tachyon_manifest_journal_") + case_name + "_" +
                   std::to_string(pid) + "_" + std::to_string(tick) + ".bin");
}

std::filesystem::path make_unique_wal_path(const char* case_name) {
    const auto base = std::filesystem::temp_directory_path();
    const auto pid = static_cast<unsigned long long>(::getpid());
    const auto tick = static_cast<unsigned long long>(
        std::filesystem::file_time_type::clock::now().time_since_epoch().count());
    return base / (std::string("tachyon_manifest_journal_wal_") + case_name + "_" +
                   std::to_string(pid) + "_" + std::to_string(tick) + ".bin");
}

void cleanup_file(const std::filesystem::path& path) {
    std::error_code ec;
    std::filesystem::remove(path, ec);
}

uint32_t checksum_payload_for_test(const std::vector<uint8_t>& payload) {
    uint32_t value = 2166136261u;
    for (uint8_t byte : payload) {
        value ^= static_cast<uint32_t>(byte);
        value *= 16777619u;
    }
    return value;
}

bool write_legacy_v2_generation_record(const std::filesystem::path& journal_path) {
    cleanup_file(journal_path);

    const int fd = ::open(journal_path.c_str(), O_CREAT | O_TRUNC | O_WRONLY | O_CLOEXEC, 0644);
    if (fd < 0) {
        return false;
    }

    bool ok = false;
    do {
        ManifestJournalFileHeader file_header{};
        file_header.magic = kManifestJournalFileMagic;
        file_header.version = 2;
        file_header.header_bytes = sizeof(ManifestJournalFileHeader);
        if (::write(fd, &file_header, sizeof(file_header)) != static_cast<ssize_t>(sizeof(file_header))) {
            break;
        }

        LegacyV2PublishedGenerationPrefix prefix{};
        prefix.generation.generation = 9;
        prefix.generation.parent_generation = 8;
        prefix.visible_file_size = 4096;
        prefix.visible_extent_count = 1;

        std::vector<uint8_t> payload(sizeof(prefix) + sizeof(uint64_t));
        std::memcpy(payload.data(), &prefix, sizeof(prefix));
        const uint64_t visible_extent_id = 1234;
        std::memcpy(payload.data() + sizeof(prefix), &visible_extent_id, sizeof(visible_extent_id));

        ManifestJournalRecordHeader record_header{};
        record_header.magic = kManifestJournalRecordMagic;
        record_header.version = 2;
        record_header.type = ManifestJournalRecordType::PUBLISHED_GENERATION;
        record_header.payload_bytes = static_cast<uint32_t>(payload.size());
        record_header.payload_checksum = checksum_payload_for_test(payload);
        record_header.sequence = sizeof(file_header);

        const uint32_t record_bytes =
            static_cast<uint32_t>(sizeof(record_header) + payload.size() + sizeof(ManifestJournalRecordFooter));
        ManifestJournalRecordFooter footer{};
        footer.magic = kManifestJournalRecordFooterMagic;
        footer.record_bytes = record_bytes;

        if (::write(fd, &record_header, sizeof(record_header)) != static_cast<ssize_t>(sizeof(record_header))) {
            break;
        }
        if (::write(fd, payload.data(), payload.size()) != static_cast<ssize_t>(payload.size())) {
            break;
        }
        if (::write(fd, &footer, sizeof(footer)) != static_cast<ssize_t>(sizeof(footer))) {
            break;
        }

        ok = true;
    } while (false);

    const bool close_ok = (::close(fd) == 0);
    return ok && close_ok;
}

bool verify_clean_restart_chooses_last_durable_generation() {
    const auto journal_path = make_unique_journal_path("clean_restart");
    cleanup_file(journal_path);

    std::string error;

    ManifestStagedExtentRecord staged_a{};
    staged_a.extent_id = 1001;
    staged_a.logical_offset = 0;
    staged_a.logical_length = 4096;
    staged_a.storage_offset = 0;
    staged_a.storage_length = 4096;
    staged_a.durable_payload_offset = 0;
    staged_a.durable_payload_length = 4096;
    if (!append_manifest_staged_extent(journal_path, staged_a, &error)) {
        cleanup_file(journal_path);
        return false;
    }

    ManifestPublishedGenerationRecord gen_one{};
    gen_one.generation.generation = 41;
    gen_one.generation.parent_generation = 40;
    gen_one.visible_extent_ids = {1001};
    if (!append_manifest_published_generation(journal_path, gen_one, &error)) {
        cleanup_file(journal_path);
        return false;
    }

    ManifestStagedExtentRecord staged_b{};
    staged_b.extent_id = 1002;
    staged_b.logical_offset = 4096;
    staged_b.logical_length = 4096;
    staged_b.storage_offset = 4096;
    staged_b.storage_length = 4096;
    staged_b.durable_payload_offset = 4096;
    staged_b.durable_payload_length = 4096;
    if (!append_manifest_staged_extent(journal_path, staged_b, &error)) {
        cleanup_file(journal_path);
        return false;
    }

    ManifestPublishedGenerationRecord gen_two{};
    gen_two.generation.generation = 42;
    gen_two.generation.parent_generation = 41;
    gen_two.visible_extent_ids = {1001, 1002};
    gen_two.retired_extent_ids = {999};
    if (!append_manifest_published_generation(journal_path, gen_two, &error)) {
        cleanup_file(journal_path);
        return false;
    }

    ManifestJournalRecoveryState recovered{};
    const ManifestJournalLoadResult load_result =
        load_manifest_recovery_state(journal_path, &recovered);
    cleanup_file(journal_path);

    return load_result.status == ManifestJournalLoadStatus::OK &&
           !load_result.ignored_torn_tail &&
           recovered.has_visible_generation &&
           recovered.visible_generation.generation == 42 &&
           recovered.visible_generation.parent_generation == 41 &&
           recovered.visible_extent_ids.size() == 2 &&
           recovered.visible_extent_ids[0] == 1001 &&
           recovered.visible_extent_ids[1] == 1002 &&
           recovered.retired_extent_ids.size() == 1 &&
           recovered.retired_extent_ids[0] == 999;
}

bool verify_wal_staged_extent_round_trips_source_metadata() {
    const auto journal_path = make_unique_journal_path("wal_source_round_trip");
    cleanup_file(journal_path);

    ManifestStagedExtentRecord staged{};
    staged.extent_id = 7001;
    staged.logical_offset = 8192;
    staged.logical_length = 1024;
    staged.storage_offset = 8192;
    staged.storage_length = 1024;
    staged.source = ManifestExtentSource::WAL;
    staged.source_offset = 200;
    staged.source_length = 1024;
    staged.wal_tx_id = 55;
    staged.wal_record_offset = 128;
    staged.wal_payload_offset = 72;
    staged.wal_payload_length = 1024;
    staged.write_epoch = 9;

    std::string error;
    if (!append_manifest_staged_extent(journal_path, staged, &error)) {
        cleanup_file(journal_path);
        return false;
    }

    ManifestPublishedGenerationRecord gen{};
    gen.meta_offset = 31;
    gen.generation.generation = 56;
    gen.generation.parent_generation = 55;
    gen.visible_file_size = 9216;
    gen.visible_extent_ids = {7001};
    if (!append_manifest_published_generation(journal_path, gen, &error)) {
        cleanup_file(journal_path);
        return false;
    }

    ManifestJournalRecoveryState recovered{};
    const ManifestJournalLoadResult load_result =
        load_manifest_recovery_state(journal_path, &recovered);
    cleanup_file(journal_path);

    const auto recovered_it = recovered.visible_heads_by_meta_offset.find(31);
    if (load_result.status != ManifestJournalLoadStatus::OK ||
        recovered_it == recovered.visible_heads_by_meta_offset.end() ||
        recovered_it->second.visible_extents.size() != 1) {
        return false;
    }

    const ManifestStagedExtentRecord& visible = recovered_it->second.visible_extents[0];
    return visible.extent_id == 7001 &&
           visible.source == ManifestExtentSource::WAL &&
           visible.source_offset == 200 &&
           visible.source_length == 1024 &&
           visible.wal_tx_id == 55 &&
           visible.wal_record_offset == 128 &&
           visible.wal_payload_offset == 72 &&
           visible.wal_payload_length == 1024 &&
           visible.write_epoch == 9;
}

bool write_wal_backed_visible_manifest_for_test(
    const std::filesystem::path& journal_path,
    uint32_t meta_offset,
    const tachyon::core::local_wal::DurableRangeRef& ref) {
    cleanup_file(journal_path);

    ManifestStagedExtentRecord staged{};
    staged.extent_id = 7101;
    staged.logical_offset = ref.logical_offset;
    staged.logical_length = ref.logical_length;
    staged.storage_offset = ref.logical_offset;
    staged.storage_length = ref.logical_length;
    staged.durable_payload_offset = ref.wal_record_offset + ref.wal_payload_offset;
    staged.durable_payload_length = ref.wal_payload_length;
    staged.source = ManifestExtentSource::WAL;
    staged.source_offset = ref.wal_record_offset + ref.wal_payload_offset;
    staged.source_length = ref.wal_payload_length;
    staged.wal_tx_id = ref.tx_id;
    staged.wal_record_offset = ref.wal_record_offset;
    staged.wal_payload_offset = ref.wal_payload_offset;
    staged.wal_payload_length = ref.wal_payload_length;
    staged.write_epoch = ref.write_epoch;

    ManifestPublishedGenerationRecord gen{};
    gen.meta_offset = meta_offset;
    gen.generation.generation = 1;
    gen.visible_file_size = ref.logical_offset + ref.logical_length;
    gen.visible_extent_ids = {staged.extent_id};
    gen.staged_extent_records = {staged};

    std::string error;
    return append_manifest_published_generation(journal_path, gen, &error);
}

bool append_wal_ref_for_test(const std::filesystem::path& wal_path,
                             uint32_t file_id,
                             tachyon::core::local_wal::DurableRangeRef* out_ref) {
    cleanup_file(wal_path);

    tachyon::core::local_wal::AppendRequest request{};
    request.file_id = file_id;
    request.tx_id = 91;
    request.visible_file_size = 132;
    request.writes.push_back(tachyon::core::local_wal::WriteRange{
        .file_offset = 128,
        .write_epoch = 7,
        .data = {'W', 'A', 'L', '!'},
    });

    tachyon::core::local_wal::AppendResult append_result{};
    std::string error;
    if (!tachyon::core::local_wal::append_transaction(
            wal_path,
            request,
            &append_result,
            &error) ||
        append_result.refs.size() != 1) {
        cleanup_file(wal_path);
        return false;
    }

    if (out_ref) {
        *out_ref = append_result.refs.front();
    }
    return true;
}

bool validate_recovered_wal_refs_for_test(
    const ManifestJournalRecoveryState& recovered,
    const std::filesystem::path& wal_path,
    uint32_t expected_meta_offset,
    uint32_t expected_file_id) {
    std::string error;
    return validate_manifest_recovery_wal_references(
        recovered,
        wal_path,
        [expected_meta_offset, expected_file_id](uint32_t meta_offset,
                                                 uint32_t* out_file_id,
                                                 std::string* resolver_error) {
            if (!out_file_id) {
                if (resolver_error) {
                    *resolver_error = "file id output is null";
                }
                return false;
            }
            if (meta_offset != expected_meta_offset) {
                if (resolver_error) {
                    *resolver_error = "unexpected meta offset";
                }
                return false;
            }
            *out_file_id = expected_file_id;
            return true;
        },
        &error);
}

bool verify_wal_backed_recovery_validates_existing_wal_refs() {
    const auto journal_path = make_unique_journal_path("wal_ref_validation_valid");
    const auto wal_path = make_unique_wal_path("wal_ref_validation_valid");
    const uint32_t meta_offset = 112;
    const uint32_t file_id = 3;

    tachyon::core::local_wal::DurableRangeRef ref{};
    if (!append_wal_ref_for_test(wal_path, file_id, &ref) ||
        !write_wal_backed_visible_manifest_for_test(journal_path, meta_offset, ref)) {
        cleanup_file(journal_path);
        cleanup_file(wal_path);
        return false;
    }

    ManifestJournalRecoveryState recovered{};
    const ManifestJournalLoadResult load_result =
        load_manifest_recovery_state(journal_path, &recovered);
    const bool validated =
        load_result.status == ManifestJournalLoadStatus::OK &&
        validate_recovered_wal_refs_for_test(recovered, wal_path, meta_offset, file_id);
    cleanup_file(journal_path);
    cleanup_file(wal_path);
    return validated;
}

bool corrupt_wal_payload_byte_for_test(
    const std::filesystem::path& wal_path,
    const tachyon::core::local_wal::DurableRangeRef& ref) {
    const int fd = ::open(wal_path.c_str(), O_RDWR | O_CLOEXEC);
    if (fd < 0) {
        return false;
    }

    char byte = 0;
    const uint64_t corrupt_at = ref.wal_record_offset + ref.wal_payload_offset;
    bool ok =
        ::pread(fd, &byte, sizeof(byte), static_cast<off_t>(corrupt_at)) ==
            static_cast<ssize_t>(sizeof(byte));
    if (ok) {
        byte = static_cast<char>(byte ^ 0x1);
        ok = ::pwrite(fd, &byte, sizeof(byte), static_cast<off_t>(corrupt_at)) ==
             static_cast<ssize_t>(sizeof(byte));
    }
    const bool close_ok = (::close(fd) == 0);
    return ok && close_ok;
}

bool verify_wal_backed_recovery_rejects_missing_truncated_or_corrupt_wal_refs() {
    const uint32_t meta_offset = 128;
    const uint32_t file_id = 5;
    for (const char* mode : {"missing", "truncated", "corrupt"}) {
        const auto journal_path = make_unique_journal_path(mode);
        const auto wal_path = make_unique_wal_path(mode);

        tachyon::core::local_wal::DurableRangeRef ref{};
        if (!append_wal_ref_for_test(wal_path, file_id, &ref) ||
            !write_wal_backed_visible_manifest_for_test(journal_path, meta_offset, ref)) {
            cleanup_file(journal_path);
            cleanup_file(wal_path);
            return false;
        }

        const std::string mode_name(mode);
        if (mode_name == "missing") {
            cleanup_file(wal_path);
        } else if (mode_name == "truncated") {
            std::error_code ec;
            std::filesystem::resize_file(
                wal_path,
                ref.wal_record_offset + ref.wal_payload_offset + 2,
                ec);
            if (ec) {
                cleanup_file(journal_path);
                cleanup_file(wal_path);
                return false;
            }
        } else if (!corrupt_wal_payload_byte_for_test(wal_path, ref)) {
            cleanup_file(journal_path);
            cleanup_file(wal_path);
            return false;
        }

        ManifestJournalRecoveryState recovered{};
        const ManifestJournalLoadResult load_result =
            load_manifest_recovery_state(journal_path, &recovered);
        const bool rejected =
            load_result.status == ManifestJournalLoadStatus::OK &&
            !validate_recovered_wal_refs_for_test(recovered, wal_path, meta_offset, file_id);
        cleanup_file(journal_path);
        cleanup_file(wal_path);
        if (!rejected) {
            return false;
        }
    }
    return true;
}

bool verify_torn_tail_keeps_previous_head_visible() {
    const auto journal_path = make_unique_journal_path("torn_tail");
    cleanup_file(journal_path);

    std::string error;

    ManifestStagedExtentRecord staged{};
    staged.extent_id = 2001;
    staged.logical_offset = 0;
    staged.logical_length = 4096;
    staged.storage_offset = 0;
    staged.storage_length = 4096;
    staged.durable_payload_offset = 0;
    staged.durable_payload_length = 4096;
    if (!append_manifest_staged_extent(journal_path, staged, &error)) {
        cleanup_file(journal_path);
        return false;
    }

    ManifestPublishedGenerationRecord gen{};
    gen.generation.generation = 7;
    gen.generation.parent_generation = 6;
    gen.visible_extent_ids = {2001};
    if (!append_manifest_published_generation(journal_path, gen, &error)) {
        cleanup_file(journal_path);
        return false;
    }

    {
        std::ofstream tail(journal_path, std::ios::binary | std::ios::app);
        if (!tail) {
            cleanup_file(journal_path);
            return false;
        }
        const char torn_bytes[7] = {'T', 'A', 'I', 'L', 'X', 'X', 'X'};
        tail.write(torn_bytes, sizeof(torn_bytes));
        if (!tail.good()) {
            cleanup_file(journal_path);
            return false;
        }
    }

    ManifestJournalRecoveryState recovered{};
    const ManifestJournalLoadResult load_result =
        load_manifest_recovery_state(journal_path, &recovered);
    cleanup_file(journal_path);

    return load_result.status == ManifestJournalLoadStatus::OK &&
           load_result.ignored_torn_tail &&
           recovered.has_visible_generation &&
           recovered.visible_generation.generation == 7 &&
           recovered.visible_extent_ids.size() == 1 &&
           recovered.visible_extent_ids[0] == 2001;
}

bool verify_abandoned_staged_extent_is_not_visible() {
    const auto journal_path = make_unique_journal_path("abandoned_stage");
    cleanup_file(journal_path);

    std::string error;

    ManifestStagedExtentRecord abandoned{};
    abandoned.extent_id = 3001;
    abandoned.logical_offset = 8192;
    abandoned.logical_length = 4096;
    abandoned.storage_offset = 16384;
    abandoned.storage_length = 4096;
    abandoned.durable_payload_offset = 16384;
    abandoned.durable_payload_length = 4096;
    if (!append_manifest_staged_extent(journal_path, abandoned, &error)) {
        cleanup_file(journal_path);
        return false;
    }

    ManifestStagedExtentRecord published{};
    published.extent_id = 3002;
    published.logical_offset = 0;
    published.logical_length = 4096;
    published.storage_offset = 0;
    published.storage_length = 4096;
    published.durable_payload_offset = 0;
    published.durable_payload_length = 4096;
    if (!append_manifest_staged_extent(journal_path, published, &error)) {
        cleanup_file(journal_path);
        return false;
    }

    ManifestPublishedGenerationRecord gen{};
    gen.generation.generation = 100;
    gen.generation.parent_generation = 99;
    gen.visible_extent_ids = {3002};
    if (!append_manifest_published_generation(journal_path, gen, &error)) {
        cleanup_file(journal_path);
        return false;
    }

    ManifestJournalRecoveryState recovered{};
    const ManifestJournalLoadResult load_result =
        load_manifest_recovery_state(journal_path, &recovered);
    cleanup_file(journal_path);

    if (load_result.status != ManifestJournalLoadStatus::OK ||
        !recovered.has_visible_generation ||
        recovered.visible_generation.generation != 100 ||
        recovered.visible_extent_ids.size() != 1 ||
        recovered.visible_extent_ids[0] != 3002) {
        return false;
    }

    for (uint64_t id : recovered.visible_extent_ids) {
        if (id == 3001) {
            return false;
        }
    }
    return true;
}

bool verify_multifile_restart_recovers_independent_heads() {
    const auto journal_path = make_unique_journal_path("multifile_heads");
    cleanup_file(journal_path);

    std::string error;

    ManifestStagedExtentRecord file_a_stage{};
    file_a_stage.extent_id = 4001;
    file_a_stage.logical_offset = 0;
    file_a_stage.logical_length = 4096;
    file_a_stage.storage_offset = 0;
    file_a_stage.storage_length = 4096;
    file_a_stage.durable_payload_offset = 0;
    file_a_stage.durable_payload_length = 4096;
    if (!append_manifest_staged_extent(journal_path, file_a_stage, &error)) {
        cleanup_file(journal_path);
        return false;
    }

    ManifestPublishedGenerationRecord file_a_gen{};
    file_a_gen.meta_offset = 41;
    file_a_gen.generation.generation = 1;
    file_a_gen.generation.parent_generation = 0;
    file_a_gen.visible_file_size = 4096;
    file_a_gen.visible_extent_ids = {4001};
    if (!append_manifest_published_generation(journal_path, file_a_gen, &error)) {
        cleanup_file(journal_path);
        return false;
    }

    ManifestStagedExtentRecord file_b_stage{};
    file_b_stage.extent_id = 5001;
    file_b_stage.logical_offset = 0;
    file_b_stage.logical_length = 2048;
    file_b_stage.storage_offset = 8192;
    file_b_stage.storage_length = 2048;
    file_b_stage.durable_payload_offset = 8192;
    file_b_stage.durable_payload_length = 2048;
    if (!append_manifest_staged_extent(journal_path, file_b_stage, &error)) {
        cleanup_file(journal_path);
        return false;
    }

    ManifestPublishedGenerationRecord file_b_gen{};
    file_b_gen.meta_offset = 77;
    file_b_gen.generation.generation = 1;
    file_b_gen.generation.parent_generation = 0;
    file_b_gen.visible_file_size = 2048;
    file_b_gen.visible_extent_ids = {5001};
    if (!append_manifest_published_generation(journal_path, file_b_gen, &error)) {
        cleanup_file(journal_path);
        return false;
    }

    ManifestJournalRecoveryState recovered{};
    const ManifestJournalLoadResult load_result =
        load_manifest_recovery_state(journal_path, &recovered);
    cleanup_file(journal_path);

    const auto recovered_a = recovered.visible_heads_by_meta_offset.find(41);
    const auto recovered_b = recovered.visible_heads_by_meta_offset.find(77);
    return load_result.status == ManifestJournalLoadStatus::OK &&
           recovered.visible_heads_by_meta_offset.size() == 2 &&
           recovered_a != recovered.visible_heads_by_meta_offset.end() &&
           recovered_b != recovered.visible_heads_by_meta_offset.end() &&
           recovered_a->second.has_visible_generation &&
           recovered_a->second.visible_generation.generation == 1 &&
           recovered_a->second.visible_generation.parent_generation == 0 &&
           recovered_a->second.visible_file_size == 4096 &&
           recovered_a->second.visible_extent_ids.size() == 1 &&
           recovered_a->second.visible_extent_ids[0] == 4001 &&
           recovered_b->second.has_visible_generation &&
           recovered_b->second.visible_generation.generation == 1 &&
           recovered_b->second.visible_generation.parent_generation == 0 &&
           recovered_b->second.visible_file_size == 2048 &&
           recovered_b->second.visible_extent_ids.size() == 1 &&
           recovered_b->second.visible_extent_ids[0] == 5001;
}

bool verify_missing_persisted_base_flag_does_not_infer_visibility() {
    const auto journal_path = make_unique_journal_path("missing_persisted_base_flag");
    cleanup_file(journal_path);

    const int fd = ::open(journal_path.c_str(), O_CREAT | O_TRUNC | O_WRONLY | O_CLOEXEC, 0644);
    if (fd < 0) {
        cleanup_file(journal_path);
        return false;
    }

    bool ok = false;
    do {
        ManifestJournalFileHeader file_header{};
        file_header.magic = kManifestJournalFileMagic;
        file_header.version = kManifestJournalFormatVersion;
        file_header.header_bytes = sizeof(ManifestJournalFileHeader);
        if (::write(fd, &file_header, sizeof(file_header)) != static_cast<ssize_t>(sizeof(file_header))) {
            break;
        }

        ManifestJournalPublishedGenerationPrefix prefix{};
        prefix.meta_offset = 17;
        prefix.reserved0 = 0;
        prefix.generation.generation = 12;
        prefix.generation.parent_generation = 11;
        prefix.visible_file_size = 4096;
        prefix.visible_extent_count = 0;
        prefix.retired_extent_count = 0;

        std::vector<uint8_t> payload(sizeof(prefix));
        std::memcpy(payload.data(), &prefix, sizeof(prefix));

        ManifestJournalRecordHeader record_header{};
        record_header.magic = kManifestJournalRecordMagic;
        record_header.version = kManifestJournalFormatVersion;
        record_header.type = ManifestJournalRecordType::PUBLISHED_GENERATION;
        record_header.payload_bytes = static_cast<uint32_t>(payload.size());
        record_header.payload_checksum = checksum_payload_for_test(payload);
        record_header.sequence = sizeof(file_header);

        const uint32_t record_bytes =
            static_cast<uint32_t>(sizeof(record_header) + payload.size() + sizeof(ManifestJournalRecordFooter));
        ManifestJournalRecordFooter footer{};
        footer.magic = kManifestJournalRecordFooterMagic;
        footer.record_bytes = record_bytes;

        if (::write(fd, &record_header, sizeof(record_header)) != static_cast<ssize_t>(sizeof(record_header))) {
            break;
        }
        if (::write(fd, payload.data(), payload.size()) != static_cast<ssize_t>(payload.size())) {
            break;
        }
        if (::write(fd, &footer, sizeof(footer)) != static_cast<ssize_t>(sizeof(footer))) {
            break;
        }

        ok = true;
    } while (false);

    const bool close_ok = (::close(fd) == 0);
    if (!(ok && close_ok)) {
        cleanup_file(journal_path);
        return false;
    }

    ManifestJournalRecoveryState recovered{};
    const ManifestJournalLoadResult load_result =
        load_manifest_recovery_state(journal_path, &recovered);
    cleanup_file(journal_path);

    const auto recovered_head = recovered.visible_heads_by_meta_offset.find(17);
    return load_result.status == ManifestJournalLoadStatus::OK &&
           recovered_head != recovered.visible_heads_by_meta_offset.end() &&
           recovered_head->second.has_visible_generation &&
           recovered_head->second.visible_generation.generation == 12 &&
           recovered_head->second.visible_file_size == 4096 &&
           recovered_head->second.visible_extent_ids.empty() &&
           !recovered_head->second.persisted_base_visible &&
           !recovered.persisted_base_visible;
}

bool verify_legacy_v2_journal_is_rejected_explicitly() {
    const auto journal_path = make_unique_journal_path("legacy_v2_boundary");
    if (!write_legacy_v2_generation_record(journal_path)) {
        cleanup_file(journal_path);
        return false;
    }

    ManifestJournalRecoveryState recovered{};
    const ManifestJournalLoadResult load_result =
        load_manifest_recovery_state(journal_path, &recovered);
    cleanup_file(journal_path);

    return load_result.status == ManifestJournalLoadStatus::CORRUPTED &&
           load_result.message == "manifest journal file header version mismatch";
}

bool verify_default_manifest_journal_path_uses_var_tmp_without_override() {
    const char* previous = std::getenv("TACHYON_MANIFEST_JOURNAL_PATH");
    const std::string previous_value = previous ? previous : "";
    ::unsetenv("TACHYON_MANIFEST_JOURNAL_PATH");

    const auto path = default_manifest_journal_path("tachyon/test shm");

    if (previous) {
        ::setenv("TACHYON_MANIFEST_JOURNAL_PATH", previous_value.c_str(), 1);
    }

    return path == std::filesystem::path("/var/tmp/tachyon_manifest_journal_tachyon_test_shm.bin");
}

}

int main() {
    if (!verify_default_manifest_journal_path_uses_var_tmp_without_override()) {
        std::cerr << "[FAIL] Expected default manifest journal path to use /var/tmp, not tmpfs-backed /tmp." << std::endl;
        return 1;
    }

    if (!verify_clean_restart_chooses_last_durable_generation()) {
        std::cerr << "[FAIL] Expected restart recovery to select last durable generation." << std::endl;
        return 1;
    }

    if (!verify_wal_staged_extent_round_trips_source_metadata()) {
        std::cerr << "[FAIL] Expected WAL-backed staged extent metadata to round-trip." << std::endl;
        return 1;
    }

    if (!verify_wal_backed_recovery_validates_existing_wal_refs()) {
        std::cerr << "[FAIL] Expected WAL-backed manifest recovery to validate existing WAL refs." << std::endl;
        return 1;
    }

    if (!verify_wal_backed_recovery_rejects_missing_truncated_or_corrupt_wal_refs()) {
        std::cerr << "[FAIL] Expected WAL-backed manifest recovery to reject missing, truncated,"
                  << " or corrupt WAL refs." << std::endl;
        return 1;
    }

    if (!verify_torn_tail_keeps_previous_head_visible()) {
        std::cerr << "[FAIL] Expected torn journal tail to remain invisible to recovery." << std::endl;
        return 1;
    }

    if (!verify_abandoned_staged_extent_is_not_visible()) {
        std::cerr << "[FAIL] Expected abandoned staged extent to stay invisible after recovery." << std::endl;
        return 1;
    }

    if (!verify_multifile_restart_recovers_independent_heads()) {
        std::cerr << "[FAIL] Expected restart recovery to rebuild per-file visible heads." << std::endl;
        return 1;
    }

    if (!verify_missing_persisted_base_flag_does_not_infer_visibility()) {
        std::cerr << "[FAIL] Expected persisted base visibility to require the explicit durable flag." << std::endl;
        return 1;
    }

    if (!verify_legacy_v2_journal_is_rejected_explicitly()) {
        std::cerr << "[FAIL] Expected legacy v2 journal payloads to fail fast at the version boundary." << std::endl;
        return 1;
    }

    std::cout << "[PASS] manifest journal recovery model: durable head survives torn tail and abandoned stage." << std::endl;
    return 0;
}
