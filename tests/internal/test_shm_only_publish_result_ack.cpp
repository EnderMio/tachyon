#include <atomic>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <iostream>
#include <string>

#include "core/allocator.hpp"
#include "core/file_registry.hpp"
#include "core/layout.hpp"
#include "core/shm_manager.hpp"

bool handle_shm_only_sync_event(SharedMemoryManager& shm,
                                SuperBlock* sb,
                                ManifestEventType type,
                                uint32_t file_meta_offset,
                                uint32_t req_seq,
                                void (*acknowledge_sync_request_fn)(FileMeta*, uint32_t, int));

namespace {

struct AckCapture {
    FileMeta* meta = nullptr;
    uint32_t req_seq = 0;
    int ack_errno = 0;
    int call_count = 0;
};

AckCapture g_ack_capture{};

void reset_ack_capture() {
    g_ack_capture = AckCapture{};
}

void capture_ack(FileMeta* meta, uint32_t req_seq, int ack_errno) {
    g_ack_capture.meta = meta;
    g_ack_capture.req_seq = req_seq;
    g_ack_capture.ack_errno = ack_errno;
    g_ack_capture.call_count += 1;
}

std::string unique_shm_name(const char* suffix) {
    return std::string("/tachyon_test_shm_only_publish_result_ack_") + suffix;
}

struct ScopedShm {
    explicit ScopedShm(std::string name) : name(std::move(name)) {
        shm_unlink(this->name.c_str());
    }

    ~ScopedShm() {
        shm_unlink(name.c_str());
    }

    std::string name;
};

bool case_publish_result_acknowledges_closeout_request() {
    ScopedShm scoped_shm(unique_shm_name("publish"));
    SharedMemoryManager shm(scoped_shm.name, 1U << 20);
    format_shared_memory(shm.get_base());

    auto* sb = static_cast<SuperBlock*>(shm.get_base());
    FileRegistry registry(shm.get_base());
    FileMeta* meta = registry.create_or_get("/tachyon/shm_only_publish_result_ack.dat");
    if (!meta) {
        std::cerr << "[FAIL] Failed to allocate FileMeta for publish-result case." << std::endl;
        return false;
    }

    const uint32_t meta_offset = static_cast<uint32_t>(shm.get_offset(meta));
    const uint32_t req_seq = 7;
    reset_ack_capture();

    const bool handled = handle_shm_only_sync_event(
        shm,
        sb,
        ManifestEventType::PUBLISH_RESULT,
        meta_offset,
        req_seq,
        capture_ack);

    return handled &&
           g_ack_capture.call_count == 1 &&
           g_ack_capture.meta == meta &&
           g_ack_capture.req_seq == req_seq &&
           g_ack_capture.ack_errno == 0;
}

bool case_barrier_bookkeeping_still_acknowledges_sync_request() {
    ScopedShm scoped_shm(unique_shm_name("barrier"));
    SharedMemoryManager shm(scoped_shm.name, 1U << 20);
    format_shared_memory(shm.get_base());

    auto* sb = static_cast<SuperBlock*>(shm.get_base());
    FileRegistry registry(shm.get_base());
    FileMeta* meta = registry.create_or_get("/tachyon/shm_only_barrier_ack.dat");
    if (!meta) {
        std::cerr << "[FAIL] Failed to allocate FileMeta for barrier case." << std::endl;
        return false;
    }

    const uint32_t meta_offset = static_cast<uint32_t>(shm.get_offset(meta));
    const uint32_t req_seq = 11;
    reset_ack_capture();

    const bool handled = handle_shm_only_sync_event(
        shm,
        sb,
        ManifestEventType::BARRIER_BOOKKEEPING,
        meta_offset,
        req_seq,
        capture_ack);

    return handled &&
           g_ack_capture.call_count == 1 &&
           g_ack_capture.meta == meta &&
           g_ack_capture.req_seq == req_seq &&
           g_ack_capture.ack_errno == 0;
}

bool case_non_sync_event_is_not_consumed() {
    ScopedShm scoped_shm(unique_shm_name("nonsync"));
    SharedMemoryManager shm(scoped_shm.name, 1U << 20);
    format_shared_memory(shm.get_base());

    auto* sb = static_cast<SuperBlock*>(shm.get_base());
    FileRegistry registry(shm.get_base());
    FileMeta* meta = registry.create_or_get("/tachyon/shm_only_non_sync.dat");
    if (!meta) {
        std::cerr << "[FAIL] Failed to allocate FileMeta for non-sync case." << std::endl;
        return false;
    }

    const uint32_t meta_offset = static_cast<uint32_t>(shm.get_offset(meta));
    reset_ack_capture();

    const bool handled = handle_shm_only_sync_event(
        shm,
        sb,
        ManifestEventType::PUBLISH_INTENT,
        meta_offset,
        13,
        capture_ack);

    return !handled && g_ack_capture.call_count == 0;
}

}  // namespace

int main() {
    setenv("TACHYON_PAGE_SIZE", "4096", 1);
    setenv("TACHYON_POOL_SIZE", "1048576", 1);
    setenv("TACHYON_MAX_FILES", "16", 1);
    setenv("TACHYON_PERSISTENCE_MODE", "shm_only", 1);
    TachyonConfig::Reload();

    if (!case_publish_result_acknowledges_closeout_request()) {
        std::cerr << "[FAIL] shm_only PUBLISH_RESULT did not acknowledge closeout request." << std::endl;
        return 1;
    }

    if (!case_barrier_bookkeeping_still_acknowledges_sync_request()) {
        std::cerr << "[FAIL] shm_only BARRIER_BOOKKEEPING did not acknowledge sync request." << std::endl;
        return 1;
    }

    if (!case_non_sync_event_is_not_consumed()) {
        std::cerr << "[FAIL] shm_only helper consumed a non-sync manifest event." << std::endl;
        return 1;
    }

    std::cout << "[PASS] shm_only sync events acknowledge closeout/fsync requests." << std::endl;
    return 0;
}
