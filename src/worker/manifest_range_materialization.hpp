#pragma once

#include <cstddef>
#include <cstdint>
#include <functional>
#include <string>
#include <vector>

#include "worker/manifest_journal.hpp"

namespace tachyon::worker {

using PersistedBaseRangeReader =
    std::function<bool(uint64_t logical_offset, size_t length, char* dst, std::string* error)>;
using WalRangeReader =
    std::function<bool(const manifest_journal::ManifestReadSegment& segment,
                       size_t length,
                       char* dst,
                       std::string* error)>;

bool materialize_local_visible_overlay(
    const std::vector<manifest_journal::ManifestReadSegment>& segments,
    uint64_t requested_offset,
    uint64_t requested_length,
    const PersistedBaseRangeReader& persisted_base_reader,
    const WalRangeReader& wal_reader,
    std::vector<char>* out_bytes,
    std::string* error);

bool materialize_local_visible_overlay(
    const std::vector<manifest_journal::ManifestReadSegment>& segments,
    uint64_t requested_offset,
    uint64_t requested_length,
    const PersistedBaseRangeReader& persisted_base_reader,
    std::vector<char>* out_bytes,
    std::string* error);

bool materialize_visible_manifest_segments(
    const std::vector<manifest_journal::ManifestReadSegment>& segments,
    uint64_t requested_offset,
    uint64_t requested_length,
    const PersistedBaseRangeReader& persisted_base_reader,
    const WalRangeReader& wal_reader,
    std::vector<char>* out_bytes,
    std::string* error);

bool materialize_visible_manifest_segments(
    const std::vector<manifest_journal::ManifestReadSegment>& segments,
    uint64_t requested_offset,
    uint64_t requested_length,
    const PersistedBaseRangeReader& persisted_base_reader,
    std::vector<char>* out_bytes,
    std::string* error);

}  // namespace tachyon::worker
