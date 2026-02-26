# Tachyon Project Context & Rules

## 1. Project Overview

Tachyon is a high-performance, zero-copy, S3-based shared memory smart tiered caching system designed for scientific computing.
It consists of three core components:

* **Shim**: Intercepts POSIX I/O calls (`fopen`, `fread`, `fwrite`, etc.) via `LD_PRELOAD`, utilizing a singleton `TachyonShimContext`.
* **Worker**: A standalone daemon (`s3_worker.cpp`) responsible for syncing metadata with AWS S3, handling read misses (Page Faults), and evicting dirty pages.
* **Shared Memory**: Based on `/dev/shm/tachyon_shm_pool`, enabling cross-process communication between the Shim and the Worker via a lock-free MPSC RingBuffer.

## 2. Core Architecture (Layout v3)

* **Epoch Anti-Zombie Write Protection**: Validated using `session_id`. Upon Worker restart, any Shim requests holding a stale `session_id` must be strictly rejected (returning `EIO`).
* **State Machine (PageState)**: `FREE` -> `ALLOCATED` -> `FETCHING` -> `READY`. All state transitions must be atomically executed using `std::atomic::compare_exchange_strong`.
* **Smart Tiered Caching**: The `Page` struct contains an `is_dirty` flag. The Worker uploads pages to S3 only when `is_dirty == true`. Clean pages are silently deallocated upon `fclose`.
* **RingBuffer (MPSC)**: Implemented as a Multi-Producer Single-Consumer model. Events must push the correct `EventType`, `arg1` (typically `page_offset`), and `arg2` (typically `meta_offset`).

## 3. Strict Coding Conventions (NON-NEGOTIABLE)

1. **Fail-Fast Mechanism**: When encountering logical errors (e.g., RingBuffer bounds violation, state machine anomalies), strictly avoid masking issues with spin-wait loops. The program must explicitly `abort()` or trigger an `assert` in DEBUG mode.
2. **Memory Order**: All reads and writes involving `std::atomic` must explicitly specify the exact memory order (`std::memory_order_acquire`, `std::memory_order_release`, `std::memory_order_relaxed`).
3. **Exception Firewall**: All intercepted functions in `shim.cpp` must be wrapped with the `SHIM_EXCEPTION_GUARD_BEGIN` and `SHIM_EXCEPTION_GUARD_END_RETURN` macros.
4. **No Dynamic Allocation in Hot Path**: Using `new` or `malloc` is strictly prohibited in the `fread`/`fwrite` hot paths of the Shim. Shared memory pages allocated by the Allocator must be used instead.

## 4. Testing & Execution

* **Environment Cleanup (Crucial)**: Before running any tests, strictly execute `rm -f /dev/shm/tachyon_shm_pool && pkill -9 tachyon_worker`.
* **Build**: `cd build && cmake .. && make -j`
* **Run Unit Tests**: `./build/tests/unit_tests`