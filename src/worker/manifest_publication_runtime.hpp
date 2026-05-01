#pragma once

#include <atomic>
#include <filesystem>
#include <iosfwd>
#include <memory>
#include <mutex>
#include <string>
#include <unordered_map>

#include "worker/immutable_extent_catalog.hpp"
#include "worker/manifest_journal.hpp"

struct FileMeta;

struct ManifestPublicationRegistry {
    std::mutex mutex;
    std::filesystem::path journal_path;
    tachyon::worker::ImmutableExtentCatalog* catalog{nullptr};
    std::unordered_map<uint32_t, std::unique_ptr<tachyon::worker::manifest_journal::ManifestPublicationState>>
        states_by_meta_offset;
    std::unordered_map<uint32_t, tachyon::worker::manifest_journal::ManifestRecoveredFileState>
        bootstrap_recovery_states_by_meta_offset;
};

struct RemoteCloseoutClaim {
    uint32_t meta_offset{0};
    uint64_t generation{0};
    tachyon::worker::manifest_journal::ManifestVisibleHead visible_head{};
};

struct ForegroundVisibleGenerationCheckpoint {
    uint64_t generation{0};
};

extern std::atomic<tachyon::worker::ImmutableExtentCatalog*> g_immutable_extent_catalog;
extern std::atomic<ManifestPublicationRegistry*> g_manifest_publication_registry;

tachyon::worker::manifest_journal::ManifestPublicationState* ensure_manifest_publication_state_locked(
    ManifestPublicationRegistry* publication_registry,
    uint32_t meta_offset);

void hydrate_file_local_visible_state_from_recovered_manifest(
    FileMeta* meta,
    const tachyon::worker::manifest_journal::ManifestRecoveredFileState& recovered_state);

void hydrate_file_local_visible_state_from_visible_head(
    FileMeta* meta,
    const tachyon::worker::manifest_journal::ManifestVisibleHead& visible_head);

void hydrate_file_remote_completion_state_from_recovered_manifest(
    FileMeta* meta,
    const tachyon::worker::manifest_journal::ManifestRecoveredFileState& recovered_state);

ForegroundVisibleGenerationCheckpoint capture_foreground_visible_generation_checkpoint(FileMeta* meta);
bool has_remote_object_store_completion_reached_generation(FileMeta* meta, uint64_t generation);
bool has_remote_object_store_completion_reached_checkpoint(
    FileMeta* meta,
    ForegroundVisibleGenerationCheckpoint checkpoint);

bool maybe_publish_manifest_generation(uint32_t meta_offset,
                                       FileMeta* meta,
                                       const char* reason_tag,
                                       std::string* error);
bool maybe_publish_manifest_generation_for_file_size(uint32_t meta_offset,
                                                     FileMeta* meta,
                                                     uint64_t visible_file_size,
                                                     const char* reason_tag,
                                                     std::string* error);
void run_bounded_wal_retention_maintenance(const char* trigger_tag);

bool claim_remote_closeout_generation(uint32_t meta_offset,
                                      FileMeta* meta,
                                      RemoteCloseoutClaim* out_claim,
                                      std::string* error);
bool cancel_remote_closeout_generation_claim(uint32_t meta_offset,
                                             FileMeta* meta,
                                             uint64_t claimed_generation);
bool cancel_remote_closeout_generation_claim(FileMeta* meta,
                                             uint64_t claimed_generation);
bool complete_remote_closeout_generation(uint32_t meta_offset,
                                         FileMeta* meta,
                                         uint64_t claimed_generation,
                                         bool success);
bool complete_remote_closeout_generation(FileMeta* meta,
                                         uint64_t claimed_generation,
                                         bool success);
