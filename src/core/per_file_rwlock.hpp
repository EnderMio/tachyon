#pragma once

#include <atomic>
#include <chrono>
#include <cstdint>
#include <limits>
#include <thread>

#include "core/config.hpp"
#include "core/layout.hpp"

struct alignas(TACHYON_CACHE_LINE_SIZE) PerFileRWLock {
    std::atomic<uint32_t> reader_count;
    std::atomic<uint32_t> writer_active;
    std::atomic<uint64_t> owner_session_id;
    std::atomic<uint64_t> lease_deadline_ns;
    std::atomic<uint64_t> lock_epoch;
    uint8_t _padding[TACHYON_CACHE_LINE_SIZE - (2 * sizeof(std::atomic<uint32_t>) + 3 * sizeof(std::atomic<uint64_t>))];
};

static_assert(sizeof(std::atomic<uint32_t>) == sizeof(uint32_t), "Atomic uint32_t must be 4 bytes");
static_assert(sizeof(std::atomic<uint64_t>) == sizeof(uint64_t), "Atomic uint64_t must be 8 bytes");
static_assert(sizeof(PerFileRWLock) == TACHYON_CACHE_LINE_SIZE, "PerFileRWLock must be cache-line sized");

class PerFileRWLockTable;

class PerFileReadGuard {
public:
    PerFileReadGuard() = default;
    PerFileReadGuard(const PerFileReadGuard&) = delete;
    PerFileReadGuard& operator=(const PerFileReadGuard&) = delete;

    PerFileReadGuard(PerFileReadGuard&& other) noexcept { move_from(other); }
    PerFileReadGuard& operator=(PerFileReadGuard&& other) noexcept {
        if (this != &other) {
            release();
            move_from(other);
        }
        return *this;
    }

    ~PerFileReadGuard();

    bool acquired() const { return acquired_; }
    bool needs_release() const { return release_required_; }
    void release();

private:
    friend class PerFileRWLockTable;

    void move_from(PerFileReadGuard& other) {
        table_ = other.table_;
        meta_offset_ = other.meta_offset_;
        acquired_ = other.acquired_;
        release_required_ = other.release_required_;

        other.table_ = nullptr;
        other.meta_offset_ = TachyonConfig::NULL_OFFSET;
        other.acquired_ = false;
        other.release_required_ = false;
    }

    PerFileRWLockTable* table_ = nullptr;
    uint32_t meta_offset_ = TachyonConfig::NULL_OFFSET;
    bool acquired_ = false;
    bool release_required_ = false;
};

class PerFileWriteGuard {
public:
    PerFileWriteGuard() = default;
    PerFileWriteGuard(const PerFileWriteGuard&) = delete;
    PerFileWriteGuard& operator=(const PerFileWriteGuard&) = delete;

    PerFileWriteGuard(PerFileWriteGuard&& other) noexcept { move_from(other); }
    PerFileWriteGuard& operator=(PerFileWriteGuard&& other) noexcept {
        if (this != &other) {
            release();
            move_from(other);
        }
        return *this;
    }

    ~PerFileWriteGuard();

    bool acquired() const { return acquired_; }
    bool needs_release() const { return release_required_; }
    void release();

private:
    friend class PerFileRWLockTable;

    void move_from(PerFileWriteGuard& other) {
        table_ = other.table_;
        meta_offset_ = other.meta_offset_;
        owner_session_id_ = other.owner_session_id_;
        acquired_ = other.acquired_;
        release_required_ = other.release_required_;

        other.table_ = nullptr;
        other.meta_offset_ = TachyonConfig::NULL_OFFSET;
        other.owner_session_id_ = 0;
        other.acquired_ = false;
        other.release_required_ = false;
    }

    PerFileRWLockTable* table_ = nullptr;
    uint32_t meta_offset_ = TachyonConfig::NULL_OFFSET;
    uint64_t owner_session_id_ = 0;
    bool acquired_ = false;
    bool release_required_ = false;
};

class PerFileRWLockTable {
public:
    explicit PerFileRWLockTable(void* base_ptr)
        : base_ptr_(base_ptr), sb_(static_cast<SuperBlock*>(base_ptr)) {}

    bool is_enabled() const {
        return sb_->per_file_locking_enabled.load(std::memory_order_acquire) != 0 &&
               sb_->per_file_lock_area_offset != TachyonConfig::NULL_OFFSET &&
               sb_->per_file_lock_area_capacity > 0;
    }

    void set_enabled(bool enabled) {
        if (sb_->per_file_lock_area_offset == TachyonConfig::NULL_OFFSET ||
            sb_->per_file_lock_area_capacity == 0) {
            sb_->per_file_locking_enabled.store(0, std::memory_order_release);
            return;
        }
        sb_->per_file_locking_enabled.store(enabled ? 1u : 0u, std::memory_order_release);
    }

    bool try_acquire_read(uint32_t meta_offset,
                          uint64_t owner_session_id,
                          uint64_t timeout_ns,
                          PerFileReadGuard* out_guard) {
        if (out_guard == nullptr) {
            return false;
        }
        (void)owner_session_id;
        out_guard->release();

        if (!is_enabled()) {
            out_guard->table_ = nullptr;
            out_guard->meta_offset_ = meta_offset;
            out_guard->acquired_ = true;
            out_guard->release_required_ = false;
            return true;
        }

        uint32_t slot = 0;
        if (!resolve_slot(meta_offset, &slot)) {
            return false;
        }

        PerFileRWLock* lock = lock_at(slot);
        const uint64_t deadline_ns = deadline_after(timeout_ns);

        for (;;) {
            if (lock->writer_active.load(std::memory_order_acquire) == 0) {
                uint32_t readers = lock->reader_count.load(std::memory_order_relaxed);
                if (readers != std::numeric_limits<uint32_t>::max() &&
                    lock->reader_count.compare_exchange_weak(readers,
                                                             readers + 1,
                                                             std::memory_order_acq_rel,
                                                             std::memory_order_relaxed)) {
                    if (lock->writer_active.load(std::memory_order_acquire) == 0) {
                        out_guard->table_ = this;
                        out_guard->meta_offset_ = meta_offset;
                        out_guard->acquired_ = true;
                        out_guard->release_required_ = true;
                        return true;
                    }
                    lock->reader_count.fetch_sub(1, std::memory_order_release);
                }
            } else {
                (void)try_reclaim_expired_writer(lock, now_ns());
            }

            if (now_ns() >= deadline_ns) {
                out_guard->table_ = nullptr;
                out_guard->meta_offset_ = TachyonConfig::NULL_OFFSET;
                out_guard->acquired_ = false;
                out_guard->release_required_ = false;
                return false;
            }
            cpu_pause();
        }
    }

    bool try_acquire_write(uint32_t meta_offset,
                           uint64_t owner_session_id,
                           uint64_t timeout_ns,
                           uint64_t lease_duration_ns,
                           PerFileWriteGuard* out_guard) {
        if (out_guard == nullptr) {
            return false;
        }
        out_guard->release();

        if (!is_enabled()) {
            out_guard->table_ = nullptr;
            out_guard->meta_offset_ = meta_offset;
            out_guard->owner_session_id_ = owner_session_id;
            out_guard->acquired_ = true;
            out_guard->release_required_ = false;
            return true;
        }

        uint32_t slot = 0;
        if (!resolve_slot(meta_offset, &slot)) {
            return false;
        }

        PerFileRWLock* lock = lock_at(slot);
        const uint64_t deadline_ns = deadline_after(timeout_ns);
        const uint64_t effective_lease_ns = normalized_lease_ns(lease_duration_ns, timeout_ns);

        for (;;) {
            uint32_t expected = 0;
            if (lock->writer_active.compare_exchange_weak(expected,
                                                          1,
                                                          std::memory_order_acq_rel,
                                                          std::memory_order_relaxed)) {
                const uint64_t now = now_ns();
                lock->owner_session_id.store(owner_session_id, std::memory_order_release);
                lock->lease_deadline_ns.store(saturating_add(now, effective_lease_ns), std::memory_order_release);
                lock->lock_epoch.fetch_add(1, std::memory_order_acq_rel);

                while (lock->reader_count.load(std::memory_order_acquire) != 0) {
                    if (now_ns() >= deadline_ns) {
                        lock->lease_deadline_ns.store(0, std::memory_order_release);
                        lock->owner_session_id.store(0, std::memory_order_release);
                        lock->writer_active.store(0, std::memory_order_release);
                        out_guard->table_ = nullptr;
                        out_guard->meta_offset_ = TachyonConfig::NULL_OFFSET;
                        out_guard->owner_session_id_ = 0;
                        out_guard->acquired_ = false;
                        out_guard->release_required_ = false;
                        return false;
                    }
                    cpu_pause();
                }

                out_guard->table_ = this;
                out_guard->meta_offset_ = meta_offset;
                out_guard->owner_session_id_ = owner_session_id;
                out_guard->acquired_ = true;
                out_guard->release_required_ = true;
                return true;
            }

            if (try_reclaim_expired_writer(lock, now_ns())) {
                continue;
            }

            if (now_ns() >= deadline_ns) {
                out_guard->table_ = nullptr;
                out_guard->meta_offset_ = TachyonConfig::NULL_OFFSET;
                out_guard->owner_session_id_ = 0;
                out_guard->acquired_ = false;
                out_guard->release_required_ = false;
                return false;
            }
            cpu_pause();
        }
    }

    void unlock_read(uint32_t meta_offset) {
        if (!is_enabled()) {
            return;
        }
        uint32_t slot = 0;
        if (!resolve_slot(meta_offset, &slot)) {
            return;
        }

        PerFileRWLock* lock = lock_at(slot);
        uint32_t current = lock->reader_count.load(std::memory_order_relaxed);
        while (current != 0 &&
               !lock->reader_count.compare_exchange_weak(current,
                                                        current - 1,
                                                        std::memory_order_acq_rel,
                                                        std::memory_order_relaxed)) {
        }
    }

    void unlock_write(uint32_t meta_offset, uint64_t owner_session_id) {
        if (!is_enabled()) {
            return;
        }
        uint32_t slot = 0;
        if (!resolve_slot(meta_offset, &slot)) {
            return;
        }

        PerFileRWLock* lock = lock_at(slot);
        const uint64_t current_owner = lock->owner_session_id.load(std::memory_order_acquire);
        if (owner_session_id != 0 && current_owner != 0 && current_owner != owner_session_id) {
            return;
        }

        lock->lease_deadline_ns.store(0, std::memory_order_release);
        lock->owner_session_id.store(0, std::memory_order_release);
        lock->writer_active.store(0, std::memory_order_release);
    }

    uint64_t current_epoch(uint32_t meta_offset) const {
        uint32_t slot = 0;
        if (!resolve_slot(meta_offset, &slot)) {
            return 0;
        }
        return lock_at(slot)->lock_epoch.load(std::memory_order_acquire);
    }

    uint32_t force_reset_all() {
        if (!is_enabled()) {
            return 0;
        }

        uint32_t reset_count = 0;
        for (uint32_t slot = 0; slot < sb_->per_file_lock_area_capacity; ++slot) {
            PerFileRWLock* lock = lock_at(slot);
            const uint32_t readers = lock->reader_count.load(std::memory_order_acquire);
            const uint32_t writer = lock->writer_active.load(std::memory_order_acquire);
            const uint64_t owner = lock->owner_session_id.load(std::memory_order_acquire);
            const uint64_t lease = lock->lease_deadline_ns.load(std::memory_order_acquire);
            if (readers == 0 && writer == 0 && owner == 0 && lease == 0) {
                continue;
            }
            lock->reader_count.store(0, std::memory_order_release);
            lock->writer_active.store(0, std::memory_order_release);
            lock->owner_session_id.store(0, std::memory_order_release);
            lock->lease_deadline_ns.store(0, std::memory_order_release);
            lock->lock_epoch.fetch_add(1, std::memory_order_acq_rel);
            ++reset_count;
        }
        return reset_count;
    }

private:
    static uint64_t now_ns() {
        using Clock = std::chrono::steady_clock;
        return static_cast<uint64_t>(
            std::chrono::duration_cast<std::chrono::nanoseconds>(
                Clock::now().time_since_epoch()
            ).count()
        );
    }

    static uint64_t saturating_add(uint64_t lhs, uint64_t rhs) {
        if (rhs > std::numeric_limits<uint64_t>::max() - lhs) {
            return std::numeric_limits<uint64_t>::max();
        }
        return lhs + rhs;
    }

    static uint64_t deadline_after(uint64_t timeout_ns) {
        return saturating_add(now_ns(), timeout_ns);
    }

    static uint64_t normalized_lease_ns(uint64_t lease_duration_ns, uint64_t timeout_ns) {
        if (lease_duration_ns != 0) {
            return lease_duration_ns;
        }
        if (timeout_ns != 0) {
            return timeout_ns;
        }
        return 1;
    }

    static void cpu_pause() {
        std::this_thread::yield();
    }

    bool resolve_slot(uint32_t meta_offset, uint32_t* slot_idx) const {
        if (slot_idx == nullptr) {
            return false;
        }
        if (meta_offset == TachyonConfig::NULL_OFFSET ||
            sb_->per_file_lock_area_offset == TachyonConfig::NULL_OFFSET ||
            sb_->per_file_lock_area_capacity == 0) {
            return false;
        }
        if (meta_offset < sb_->meta_area_offset) {
            return false;
        }

        const uint32_t delta = meta_offset - sb_->meta_area_offset;
        if (delta % sizeof(FileMeta) != 0) {
            return false;
        }

        const uint32_t slot = delta / sizeof(FileMeta);
        if (slot >= sb_->per_file_lock_area_capacity || slot >= sb_->max_files) {
            return false;
        }

        *slot_idx = slot;
        return true;
    }

    PerFileRWLock* lock_at(uint32_t slot_idx) const {
        auto* base = static_cast<char*>(base_ptr_);
        auto* table = reinterpret_cast<PerFileRWLock*>(base + sb_->per_file_lock_area_offset);
        return table + slot_idx;
    }

    bool try_reclaim_expired_writer(PerFileRWLock* lock, uint64_t now) {
        if (lock->writer_active.load(std::memory_order_acquire) == 0) {
            return true;
        }

        const uint64_t lease_deadline = lock->lease_deadline_ns.load(std::memory_order_acquire);
        if (lease_deadline == 0 || now <= lease_deadline) {
            return false;
        }

        uint32_t expected = 1;
        if (!lock->writer_active.compare_exchange_strong(expected,
                                                         0,
                                                         std::memory_order_acq_rel,
                                                         std::memory_order_relaxed)) {
            return lock->writer_active.load(std::memory_order_acquire) == 0;
        }

        lock->owner_session_id.store(0, std::memory_order_release);
        lock->lease_deadline_ns.store(0, std::memory_order_release);
        lock->lock_epoch.fetch_add(1, std::memory_order_acq_rel);
        return true;
    }

    void* base_ptr_;
    SuperBlock* sb_;
};

inline PerFileReadGuard::~PerFileReadGuard() {
    release();
}

inline void PerFileReadGuard::release() {
    if (release_required_ && table_ != nullptr) {
        table_->unlock_read(meta_offset_);
    }
    table_ = nullptr;
    meta_offset_ = TachyonConfig::NULL_OFFSET;
    acquired_ = false;
    release_required_ = false;
}

inline PerFileWriteGuard::~PerFileWriteGuard() {
    release();
}

inline void PerFileWriteGuard::release() {
    if (release_required_ && table_ != nullptr) {
        table_->unlock_write(meta_offset_, owner_session_id_);
    }
    table_ = nullptr;
    meta_offset_ = TachyonConfig::NULL_OFFSET;
    owner_session_id_ = 0;
    acquired_ = false;
    release_required_ = false;
}
