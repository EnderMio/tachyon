#include <cstring>
#include <iostream>
#include <limits>
#include <string>

#include "core/config.hpp"
#include "core/file_crc32.hpp"
#include "core/layout.hpp"
#include "core/shm_manager.hpp"

namespace {

bool filename_matches(const char* meta_name, const std::string& target) {
    if (!meta_name || target.empty()) {
        return false;
    }
    if (target == meta_name) {
        return true;
    }
    if (target[0] == '/') {
        return false;
    }
    const std::string prefixed = "/" + target;
    return prefixed == meta_name;
}

} // namespace

int main(int argc, char** argv) {
    if (argc != 3) {
        std::cerr << "Usage: " << argv[0] << " <flip-meta-crc> <filename>" << std::endl;
        return 1;
    }

    const std::string action = argv[1];
    const std::string filename = argv[2];
    if (action != "flip-meta-crc") {
        std::cerr << "Unsupported action: " << action << std::endl;
        return 1;
    }

    try {
        const auto& config = TachyonConfig::Get();
        SharedMemoryManager shm(config.shm_name, config.pool_size);
        auto* sb = static_cast<SuperBlock*>(shm.get_base());

        if (!sb || sb->magic != TACHYON_MAGIC) {
            std::cerr << "[CRC Tamper] Invalid shared memory magic." << std::endl;
            return 1;
        }
        if (sb->version != TACHYON_SHM_ABI_VERSION) {
            std::cerr << "[CRC Tamper] Shared-memory ABI version mismatch: expected="
                      << TACHYON_SHM_ABI_VERSION
                      << " actual=" << sb->version << std::endl;
            return 1;
        }

        FileMeta* metas = reinterpret_cast<FileMeta*>(
            static_cast<char*>(shm.get_base()) + sb->meta_area_offset
        );

        FileMeta* target_meta = nullptr;
        uint32_t target_idx = 0;
        for (uint32_t i = 0; i < sb->max_files; ++i) {
            FileMeta* meta = &metas[i];
            if (!meta->is_valid) {
                continue;
            }
            if (filename_matches(meta->filename, filename)) {
                target_meta = meta;
                target_idx = i;
                break;
            }
        }

        if (!target_meta) {
            std::cerr << "[CRC Tamper] File not found in metadata: " << filename << std::endl;
            return 2;
        }

        const uint32_t old_crc = target_meta->file_crc32.load(std::memory_order_acquire);
        const uint32_t new_crc = old_crc ^ 0xA5A5A5A5U;
        target_meta->file_crc32.store(new_crc, std::memory_order_release);
        target_meta->file_crc32_file_size.store(target_meta->file_size, std::memory_order_release);
        target_meta->file_crc32_state.store(
            static_cast<uint32_t>(FileCrc32State::VALID),
            std::memory_order_release);

        std::cout << "[CRC Tamper] Flipped CRC metadata for slot " << target_idx
                  << " (" << target_meta->filename << ")"
                  << ": old_crc32=" << old_crc
                  << ", new_crc32=" << new_crc
                  << ", file_size=" << target_meta->file_size
                  << std::endl;
        return 0;
    } catch (const std::exception& e) {
        std::cerr << "[CRC Tamper] Error: " << e.what() << std::endl;
        return 1;
    }
}
