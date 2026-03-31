#include <cassert>
#include <cstddef>
#include <iostream>
#include <type_traits>

#include "core/layout.hpp"
#include "core/ring_buffer.hpp"

int main() {
    using SuperBlockQueue = std::remove_reference_t<decltype(((SuperBlock*)nullptr)->ring_buffer)>;
    using LegacyQueue = SharedRingBuffer<4096, BufferEvent, EventType>;

    static_assert(std::is_standard_layout_v<ManifestGenerationId>);
    static_assert(std::is_standard_layout_v<PublishedExtentRecord>);
    static_assert(std::is_standard_layout_v<ManifestPublishIntent>);
    static_assert(std::is_standard_layout_v<ManifestPublishResult>);
    static_assert(std::is_standard_layout_v<ManifestBarrierBookkeeping>);
    static_assert(std::is_standard_layout_v<ManifestReaderPinAccounting>);
    static_assert(std::is_standard_layout_v<ManifestStageBudgetReservation>);

    static_assert(sizeof(ManifestGenerationId) == 16);
    static_assert(sizeof(PublishedExtentRecord) == 56);
    static_assert(sizeof(ManifestPublishIntent) == 48);
    static_assert(sizeof(ManifestPublishResult) == 48);
    static_assert(sizeof(ManifestBarrierBookkeeping) == 32);
    static_assert(sizeof(ManifestReaderPinAccounting) == 32);
    static_assert(sizeof(ManifestStageBudgetReservation) == 32);

    static_assert(offsetof(PublishedExtentRecord, generation) == 8);
    static_assert(offsetof(PublishedExtentRecord, storage_length) == 48);
    static_assert(offsetof(ManifestPublishIntent, staged_bytes_reserved) == 24);
    static_assert(offsetof(ManifestPublishIntent, cutover_mode) == 32);
    static_assert(offsetof(ManifestPublishResult, visible_bytes) == 24);
    static_assert(offsetof(ManifestPublishResult, outcome) == 32);
    static_assert(offsetof(ManifestBarrierBookkeeping, requested_generation) == 16);
    static_assert(offsetof(ManifestReaderPinAccounting, pinned_bytes) == 24);
    static_assert(offsetof(ManifestStageBudgetReservation, retired_extent_count) == 24);

    static_assert(static_cast<uint32_t>(ManifestCutoverMode::ONE_SHOT) == 1);
    static_assert(static_cast<uint32_t>(ManifestPublishOutcome::PENDING) == 1);
    static_assert(static_cast<uint32_t>(ManifestPublishOutcome::PUBLISHED) == 2);
    static_assert(static_cast<uint32_t>(ManifestEventType::PUBLISH_INTENT) == 1);
    static_assert(static_cast<uint32_t>(ManifestEventType::PUBLISH_RESULT) == 2);
    static_assert(static_cast<uint32_t>(ManifestEventType::BARRIER_BOOKKEEPING) == 3);
    static_assert(static_cast<uint32_t>(ManifestEventType::READER_PIN_ACCOUNTING) == 4);
    static_assert(static_cast<uint32_t>(ManifestEventType::STAGE_BUDGET_RESERVATION) == 5);
    static_assert(sizeof(ManifestBufferEvent) == 16);
    static_assert(offsetof(ManifestBufferEvent, payload_offset) == 4);
    static_assert(offsetof(ManifestBufferEvent, meta_offset) == 8);
    static_assert(std::is_same_v<SuperBlockQueue, ManifestRingBuffer<4096>>);
    static_assert(!std::is_same_v<SuperBlockQueue, LegacyQueue>);

    SuperBlock sb{};
    sb.ring_buffer.init();
    assert(sb.ring_buffer.push(ManifestEventType::PUBLISH_INTENT, 17, 42));

    ManifestBufferEvent event;
    assert(sb.ring_buffer.pop(event));
    assert(event.type.load(std::memory_order_relaxed) == ManifestEventType::PUBLISH_INTENT);
    assert(event.payload_offset == 17);
    assert(event.meta_offset == 42);
    assert(sb.ring_buffer.is_empty());

    std::cout << ">>> MANIFEST LAYOUT TESTS PASSED <<<" << std::endl;
    return 0;
}
