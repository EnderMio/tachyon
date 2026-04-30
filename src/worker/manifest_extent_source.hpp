#pragma once

#include <cstdint>

namespace tachyon::worker {

enum class ManifestExtentSource : uint16_t {
    UNKNOWN = 0,
    PAYLOAD_STORE = 1,
    WAL = 2,
    PERSISTED_BASE = 3,
    ZERO_FILL = 4,
};

inline ManifestExtentSource normalize_manifest_extent_source(ManifestExtentSource source) {
    return source == ManifestExtentSource::UNKNOWN ? ManifestExtentSource::PAYLOAD_STORE : source;
}

}  // namespace tachyon::worker
