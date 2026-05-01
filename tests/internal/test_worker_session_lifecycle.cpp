#include <cassert>
#include <cstdint>

#include "worker/shared_memory_owner.hpp"

int main() {
    constexpr uint64_t kExistingSession = 0x1111222233334444ULL;
    constexpr uint64_t kGeneratedSession = 0x5555666677778888ULL;

    assert(resolve_worker_startup_session_id(true, 0, kGeneratedSession) == kGeneratedSession);
    assert(resolve_worker_startup_session_id(false, kExistingSession, kGeneratedSession) == kExistingSession);
    assert(resolve_worker_startup_session_id(false, 0, kGeneratedSession) == kGeneratedSession);

    SuperBlock sb{};
    sb.state.store(SharedMemoryState::READY, std::memory_order_release);
    sb.last_error.store(static_cast<uint32_t>(TachyonError::WORKER_CRASHED),
                        std::memory_order_release);

    mark_worker_startup_syncing_after_owner_claim(&sb);

    assert(sb.state.load(std::memory_order_acquire) == SharedMemoryState::SYNCING);
    assert(sb.last_error.load(std::memory_order_acquire) ==
           static_cast<uint32_t>(TachyonError::NONE));
    return 0;
}
