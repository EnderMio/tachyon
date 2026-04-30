#pragma once

#include <cstdint>

#include "core/layout.hpp"

namespace tachyon::worker::manifest_journal {

constexpr uint32_t kManifestJournalFileMagic = 0x4D4A4E4C;
constexpr uint16_t kManifestJournalFormatVersion = 5;
constexpr uint16_t kManifestJournalLegacyPayloadStoreFormatVersion = 4;
constexpr uint32_t kManifestJournalRecordMagic = 0x4D4A5243;
constexpr uint32_t kManifestJournalRecordFooterMagic = 0x4D4A464F;
constexpr uint32_t kManifestJournalMaxPayloadBytes = 4U * 1024U * 1024U;

enum class ManifestJournalRecordType : uint16_t {
    UNKNOWN = 0,
    STAGED_EXTENT = 1,
    PUBLISHED_GENERATION = 2
};

struct ManifestJournalFileHeader {
    uint32_t magic;
    uint16_t version;
    uint16_t reserved0;
    uint32_t header_bytes;
    uint32_t reserved1;
};

struct ManifestJournalRecordHeader {
    uint32_t magic;
    uint16_t version;
    ManifestJournalRecordType type;
    uint32_t payload_bytes;
    uint32_t payload_checksum;
    uint64_t sequence;
};

struct ManifestJournalRecordFooter {
    uint32_t magic;
    uint32_t record_bytes;
};

struct ManifestJournalStagedExtentPayload {
    uint64_t extent_id;
    uint64_t logical_offset;
    uint64_t logical_length;
    uint64_t storage_offset;
    uint64_t storage_length;
    uint64_t durable_payload_offset;
    uint64_t durable_payload_length;
    uint16_t source;
    uint16_t reserved0;
    uint32_t write_epoch;
    uint64_t source_offset;
    uint64_t source_length;
    uint64_t wal_tx_id;
    uint64_t wal_record_offset;
    uint64_t wal_payload_offset;
    uint64_t wal_payload_length;
};

struct ManifestJournalLegacyStagedExtentPayload {
    uint64_t extent_id;
    uint64_t logical_offset;
    uint64_t logical_length;
    uint64_t storage_offset;
    uint64_t storage_length;
    uint64_t durable_payload_offset;
    uint64_t durable_payload_length;
};

struct ManifestJournalPublishedGenerationPrefix {
    uint32_t meta_offset;
    uint32_t reserved0;
    ManifestGenerationId generation;
    uint64_t visible_file_size;
    uint32_t visible_extent_count;
    uint32_t retired_extent_count;
};

static_assert(sizeof(ManifestJournalFileHeader) == 16);
static_assert(sizeof(ManifestJournalRecordHeader) == 24);
static_assert(sizeof(ManifestJournalRecordFooter) == 8);
static_assert(sizeof(ManifestJournalLegacyStagedExtentPayload) == 56);
static_assert(sizeof(ManifestJournalStagedExtentPayload) == 112);
static_assert(sizeof(ManifestJournalPublishedGenerationPrefix) == 40);

}
