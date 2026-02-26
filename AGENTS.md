# Tachyon Project Context & Rules (Version 2.0 - Production Ready)

## 1. Project Overview
Tachyon is a high-performance, zero-copy, S3-based shared memory smart tiered caching system designed to transparently accelerate scientific computing (e.g., CFITSIO).
It consists of three core components:
* Shim (Interception Layer): Intercepts POSIX I/O calls (`fopen/fopen64`, `open/open64`, `read`, `write`, `lseek`, `close`, `access`, `stat`) via `LD_PRELOAD`. Maps OS-level operations to SHM using a thread-safe `VirtualFDPool` (mapping virtual FDs >= 10000 to `TachyonHandle*`).
* Worker (S3 Daemon): A standalone background process (`s3_worker.cpp`) handling async S3 synchronization, Page Faults (READ_MISS), Multipart Uploads (MPU), and dynamic memory reclamation.
* Shared Memory (SHM Base): Based on `/dev/shm/tachyon_shm_pool`. Connects Shim and Worker via a lock-free MPSC RingBuffer.

## 2. Core Architecture (Layout v3 + SPEAR)
* Page State Machine: `FREE` -> `ALLOCATED` -> `FETCHING` -> `READY`. Atomic transitions via `std::atomic::compare_exchange_strong`.
* SPEAR Algorithm (Shared-memory Predictive Extent-Aware Reclamation):
  * Predictive Prefetching: Worker tracks `last_page_idx`, `last_stride`, and `stride_confidence` in `FileMeta`. Triggers async speculative fetches for sequential/strided access.
  * Adaptive Eviction & Emergency Flush: Reclaims low-value clean pages when memory is under pressure. If the pool is flooded with dirty pages, triggers an emergency MPU flush.
* Race Safety (Pinning): Pages feature an `std::atomic<uint32_t> pin_count`. Shim strictly pins a page before reading/writing and unpins afterward to prevent eviction races.
* S3 Multipart Upload (MPU): Worker batches contiguous dirty pages into >= 5MB chunks and uploads them via concurrent `UploadPart` tasks to saturate network bandwidth.

## 3. Strict Coding Conventions (NON-NEGOTIABLE)
1. Concurrency Safety First: All reads/writes involving `std::atomic` must explicitly specify memory order (`acquire`, `release`, `relaxed`). Any page access in Shim MUST use the `pin_page_for_io()` and `unpin_page_for_io()` semantics under the allocator lock.
2. Fail-Fast Mechanism: Do not mask logical errors (e.g., RingBuffer bounds, pin count leaks) with infinite spin-waits. Use explicit `abort()` or `assert` to crash cleanly.
3. Exception Firewall: All intercepted standard C library functions in `shim.cpp` must be enclosed within `SHIM_EXCEPTION_GUARD_BEGIN` and `SHIM_EXCEPTION_GUARD_END_RETURN`.
4. No Dynamic Allocation in Hot Path: Using `new` or `malloc` is strictly prohibited inside `shim_fread`/`shim_fwrite`.

## 4. Testing & Execution
* Environment Cleanup: Always execute `rm -f /dev/shm/tachyon_shm_pool && pkill -9 tachyon_worker` before benchmarks.
* Benchmarking Suite: Use `python3 tests/benchmarks/run_suite.py --mode baseline --total-bytes <size>` to collect p50/p95/p99 latency and throughput (MiB/s).
* CFITSIO Integration: Run `./run_cfitsio_test.sh` to ensure compatibility with complex scientific libraries.