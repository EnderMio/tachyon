#include <cassert>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <string>
#include <system_error>
#include <vector>

#include <unistd.h>

#include "worker/manifest_journal.hpp"

namespace {

using namespace tachyon::worker::manifest_journal;

std::filesystem::path make_unique_journal_path(const char* case_name) {
    const auto base = std::filesystem::temp_directory_path();
    const auto pid = static_cast<unsigned long long>(::getpid());
    const auto tick = static_cast<unsigned long long>(
        std::filesystem::file_time_type::clock::now().time_since_epoch().count());
    return base / (std::string("tachyon_manifest_journal_") + case_name + "_" +
                   std::to_string(pid) + "_" + std::to_string(tick) + ".bin");
}

void cleanup_file(const std::filesystem::path& path) {
    std::error_code ec;
    std::filesystem::remove(path, ec);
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

}

int main() {
    if (!verify_clean_restart_chooses_last_durable_generation()) {
        std::cerr << "[FAIL] Expected restart recovery to select last durable generation." << std::endl;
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

    std::cout << "[PASS] manifest journal recovery model: durable head survives torn tail and abandoned stage." << std::endl;
    return 0;
}
