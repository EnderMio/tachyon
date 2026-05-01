# WAL-Backed Manifest Primary Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Remove the full-mode local durable double-copy by making visible manifest extents reference WAL ranges instead of duplicating WAL-durable bytes into `tachyon_manifest_journal.bin.payload`.

**Architecture:** Introduce source-aware extent metadata, make WAL append return durable byte-range references, carry those references from shim fsync/close into worker publication, and materialize/closeout/recover visible bytes through source dispatch. `PAYLOAD_STORE` remains a compatibility source; the full-mode WAL path publishes `WAL` extents.

**Tech Stack:** C++20, CMake, standalone internal tests, POSIX file I/O, Tachyon shared-memory ABI.

---

### Task 1: Source-Aware Manifest ABI

**Files:**
- Modify: `src/worker/manifest_journal_format.hpp`
- Modify: `src/worker/manifest_journal.hpp`
- Modify: `src/worker/manifest_journal.cpp`
- Modify: `src/worker/immutable_extent_catalog.hpp`
- Modify: `src/worker/immutable_extent_catalog.cpp`
- Test: `tests/internal/test_manifest_journal_recovery.cpp`
- Test: `tests/internal/test_manifest_publish.cpp`

- [ ] **Step 1: Add failing source-aware tests**

Add assertions that staged/published extents expose `ManifestExtentSource::PAYLOAD_STORE` for legacy payload-store extents and can round-trip `ManifestExtentSource::WAL` fields through the manifest journal.

Run: `cmake --build build --target test_manifest_journal_recovery test_manifest_publish -j`
Expected: FAIL until source fields exist.

- [ ] **Step 2: Extend extent structs**

Add `ManifestExtentSource { UNKNOWN, PAYLOAD_STORE, WAL, PERSISTED_BASE, ZERO_FILL }` and embed source metadata in `ImmutableExtentRecord`, `ManifestStagedExtentRecord`, `ManifestVisibleExtent`, and `ManifestReadSegment`.

- [ ] **Step 3: Bump manifest journal staged extent payload**

Increase `kManifestJournalFormatVersion`, replace the staged extent payload layout with source fields, and keep loader acceptance for the prior 56-byte legacy payload by mapping it to `PAYLOAD_STORE`.

- [ ] **Step 4: Preserve legacy payload-store hydration**

Update `ImmutableExtentCatalog::hydrate_extent_view()` to require payload-store hydration only for `PAYLOAD_STORE`; WAL extents must not try to read `.payload`.

- [ ] **Step 5: Verify and commit**

Run: `cmake --build build --target test_manifest_journal_recovery test_manifest_publish -j`
Expected: PASS or, during the breaking migration window, fail only where later WAL materialization tasks are still unimplemented.

Commit:
```bash
git add src/worker/manifest_journal_format.hpp src/worker/manifest_journal.hpp src/worker/manifest_journal.cpp src/worker/immutable_extent_catalog.hpp src/worker/immutable_extent_catalog.cpp tests/internal/test_manifest_journal_recovery.cpp tests/internal/test_manifest_publish.cpp
git commit -m "refactor: add source-aware manifest extents"
```

### Task 2: WAL Durable Range References

**Files:**
- Modify: `src/core/local_wal.hpp`
- Modify: `src/core/local_wal.cpp`
- Modify: `src/shim/shim.cpp`
- Test: `tests/internal/test_local_wal.cpp`
- Test: `tests/internal/test_local_wal_fsync.cpp`

- [ ] **Step 1: Add failing WAL reference tests**

Assert that `append_transaction()` can fill an `AppendResult` with one reference per write, including `file_id`, `tx_id`, `wal_record_offset`, `wal_payload_offset`, `wal_payload_length`, `logical_offset`, `logical_length`, and `write_epoch`.

Run: `cmake --build build --target test_local_wal test_local_wal_fsync -j`
Expected: FAIL until the API returns references.

- [ ] **Step 2: Return references after `fdatasync`**

Add `DurableRangeRef` and `AppendResult` to `local_wal.hpp`. Compute write payload offsets during encode and publish them only after the record write and `fdatasync()` succeed.

- [ ] **Step 3: Keep append refs reconstructable**

Keep the returned refs as an append-call result for foreground tests and future direct callers, but do not make worker publication depend on process-local shim memory. Worker publication must reconstruct refs from the WAL file in Task 3.

- [ ] **Step 4: Verify and commit**

Run: `cmake --build build --target test_local_wal test_local_wal_fsync -j`
Expected: PASS for WAL reference tests.

Commit:
```bash
git add src/core/local_wal.hpp src/core/local_wal.cpp src/shim/shim.cpp tests/internal/test_local_wal.cpp tests/internal/test_local_wal_fsync.cpp
git commit -m "feat: return durable refs from local WAL append"
```

### Task 3: WAL Reference Registry For Worker Publication

**Files:**
- Create: `src/worker/wal_reference_registry.hpp`
- Create: `src/worker/wal_reference_registry.cpp`
- Modify: `src/worker/local_durable_stage.hpp`
- Modify: `src/worker/local_durable_stage.cpp`
- Modify: `tests/CMakeLists.txt`
- Test: `tests/internal/test_local_durable_state.cpp`

- [ ] **Step 1: Add failing local durable publication test**

Rewrite the WAL-durable resident publish case to assert `payload_store_fsync_count == 0`, visible extents have `source=WAL`, and the WAL offsets match the registered refs.

Run: `cmake --build build --target test_local_durable_state -j`
Expected: FAIL until publication consumes WAL refs.

- [ ] **Step 2: Add registry interface**

Implement a thread-safe registry backed by incremental WAL file scanning, not a shim-process-only map:
```cpp
bool ingest_wal_refs_until_eof(const std::filesystem::path& wal_path, std::string* error);
bool lookup_wal_ref(uint32_t meta_offset, uint64_t logical_offset, uint64_t logical_length, uint32_t write_epoch, DurableRangeRef* out);
void clear_wal_refs_for_meta(uint32_t meta_offset);
```

- [ ] **Step 3: Populate registry from WAL**

Before worker publication snapshots resident WAL-durable pages, scan only WAL records appended since the last registry offset and record all returned refs by file id and logical range. This keeps the worker path cross-process and reconstructable from files after restart.

- [ ] **Step 4: Publish WAL-backed extents**

Change `snapshot_local_durable_resident_spans()` to collect WAL refs for locally durable pages and change staging to create WAL-backed extent aliases without calling `append_payload_batch()`.

- [ ] **Step 5: Verify and commit**

Run: `cmake --build build --target test_local_durable_state -j`
Expected: PASS for the rewritten WAL-durable resident publication tests.

Commit:
```bash
git add src/worker/wal_reference_registry.hpp src/worker/wal_reference_registry.cpp src/worker/local_durable_stage.hpp src/worker/local_durable_stage.cpp tests/CMakeLists.txt tests/internal/test_local_durable_state.cpp
git commit -m "feat: publish WAL-backed local durable extents"
```

### Task 4: WAL-Backed Materialization

**Files:**
- Modify: `src/core/local_wal.hpp`
- Modify: `src/core/local_wal.cpp`
- Modify: `src/worker/manifest_range_materialization.hpp`
- Modify: `src/worker/manifest_range_materialization.cpp`
- Modify: `src/worker/s3_read_miss.cpp`
- Test: `tests/internal/test_overlay_read_visibility.cpp`

- [ ] **Step 1: Add failing materialization test**

Add a visible manifest with a WAL segment and assert materialization reads the referenced bytes from the WAL file.

Run: `cmake --build build --target test_overlay_read_visibility -j`
Expected: FAIL until WAL source dispatch exists.

- [ ] **Step 2: Add WAL byte reader**

Add a bounded `read_payload_range()` helper that reads exactly `wal_payload_length` bytes from `wal_record_offset + wal_payload_offset` and returns fail-fast errors on EOF.

- [ ] **Step 3: Dispatch materialization by source**

Add `ManifestReadSource::WAL` and a `WalRangeReader` callback to materialization. Keep `PAYLOAD_STORE`/legacy extent behavior intact.

- [ ] **Step 4: Verify and commit**

Run: `cmake --build build --target test_overlay_read_visibility -j`
Expected: PASS for WAL and legacy materialization tests.

Commit:
```bash
git add src/core/local_wal.hpp src/core/local_wal.cpp src/worker/manifest_range_materialization.hpp src/worker/manifest_range_materialization.cpp src/worker/s3_read_miss.cpp tests/internal/test_overlay_read_visibility.cpp
git commit -m "feat: materialize visible WAL-backed extents"
```

### Task 5: Remote Closeout Uses Source Dispatch

**Files:**
- Modify: `src/worker/remote_closeout.cpp`
- Test: `tests/internal/test_closeout_dispatch_local_durable.cpp`
- Test: `tests/internal/test_overlay_read_visibility.cpp`

- [ ] **Step 1: Add failing remote closeout materialization test**

Assert a claimed visible generation containing WAL extents is materialized through the same WAL reader and does not require `payload`.

Run: `cmake --build build --target test_closeout_dispatch_local_durable test_overlay_read_visibility -j`
Expected: FAIL until remote closeout passes the WAL reader.

- [ ] **Step 2: Wire WAL reader into remote closeout**

Use `TachyonConfig::Get().local_wal_path` for the WAL reader and call source-aware materialization. Do not special-case remote closeout by source.

- [ ] **Step 3: Verify and commit**

Run: `cmake --build build --target test_closeout_dispatch_local_durable test_overlay_read_visibility -j`
Expected: PASS.

Commit:
```bash
git add src/worker/remote_closeout.cpp tests/internal/test_closeout_dispatch_local_durable.cpp tests/internal/test_overlay_read_visibility.cpp
git commit -m "feat: close out WAL-backed visible generations"
```

### Task 6: Recovery Validation And Bootstrap

**Files:**
- Modify: `src/worker/startup_recovery.cpp`
- Modify: `src/tools/tachyon_recover.cpp`
- Modify: `src/worker/manifest_journal.hpp`
- Modify: `src/worker/manifest_journal.cpp`
- Test: `tests/internal/test_manifest_journal_recovery.cpp`
- Test: `tests/internal/test_local_wal_recover.cpp`

- [ ] **Step 1: Add failing recovery validation tests**

Assert recovery succeeds when WAL-backed manifest refs point to valid WAL records and fails when the WAL file is missing/truncated/corrupt.

Run: `cmake --build build --target test_manifest_journal_recovery test_local_wal_recover -j`
Expected: FAIL until validation exists.

- [ ] **Step 2: Validate WAL refs during bootstrap**

Load/replay WAL, validate manifest `WAL` references against existing WAL records/checksums, and fail fast before publishing recovered heads if a reference is invalid.

- [ ] **Step 3: Preserve legacy payload-store recovery**

Keep old `.payload` hydration for `PAYLOAD_STORE` records so existing artifacts remain readable.

- [ ] **Step 4: Verify and commit**

Run: `cmake --build build --target test_manifest_journal_recovery test_local_wal_recover -j`
Expected: PASS.

Commit:
```bash
git add src/worker/startup_recovery.cpp src/tools/tachyon_recover.cpp src/worker/manifest_journal.hpp src/worker/manifest_journal.cpp tests/internal/test_manifest_journal_recovery.cpp tests/internal/test_local_wal_recover.cpp
git commit -m "feat: validate WAL-backed manifest recovery"
```

### Task 7: Long-Run Storage Guard

**Files:**
- Modify: `tests/benchmarks/h6b2_single_run_longrun_recovery.py`
- Modify: `tests/benchmarks/AGENTS.md` if local output contract changes
- Test: `tests/benchmarks/h6b2_single_run_longrun_recovery.py`

- [ ] **Step 1: Add preflight assertion**

Require the formal long-run path to prove either bounded WAL retention is enabled or the target filesystem has enough space for append-only WAL bytes plus margin.

- [ ] **Step 2: Emit durable-store evidence**

Emit WAL bytes, manifest journal bytes, manifest payload-store bytes, and the ratio `manifest_payload_bytes / accepted_payload_bytes`.

- [ ] **Step 3: Verify and commit**

Run: a smoke-length H6B2 recovery with the new evidence fields.
Expected: `H6B2_SINGLE_RUN_RECOVERY_EVIDENCE_OK=1` and manifest payload bytes near zero for the WAL-backed path.

Commit:
```bash
git add tests/benchmarks/h6b2_single_run_longrun_recovery.py tests/benchmarks/AGENTS.md
git commit -m "test: gate longrun recovery on durable-store capacity"
```

### Final Verification

- [ ] Run `cmake -S . -B build`
- [ ] Run `cmake --build build -j`
- [ ] Run `ctest --test-dir build --output-on-failure`
- [ ] Run the H6B2 smoke-length same-run recovery evidence check.
- [ ] Confirm `tachyon_manifest_journal.bin.payload` does not grow by one full user payload copy per WAL-durable overwrite round.
