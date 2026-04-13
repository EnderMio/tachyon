#pragma once

#include <atomic>
#include <filesystem>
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

extern std::atomic<tachyon::worker::ImmutableExtentCatalog*> g_immutable_extent_catalog;
extern std::atomic<ManifestPublicationRegistry*> g_manifest_publication_registry;

tachyon::worker::manifest_journal::ManifestPublicationState* ensure_manifest_publication_state_locked(
    ManifestPublicationRegistry* publication_registry,
    uint32_t meta_offset);

bool maybe_publish_manifest_generation(uint32_t meta_offset,
                                       const FileMeta* meta,
                                       const char* reason_tag,
                                       std::string* error);
