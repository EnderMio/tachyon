# Bounded WAL Retention Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Bound local durable WAL disk usage for fixed-working-set and overwrite-heavy workloads without invalidating WAL-backed manifest references.

**Architecture:** Keep `wal_record_offset` as a stable logical address and store the WAL in offset-named physical segments. Add conservative segment retention that only unlinks inactive segments with no protected manifest or pending WAL references.

**Tech Stack:** C++20, POSIX file I/O, CMake internal tests, shell H6B2 runner.

---

### Task 1: Offset-Stable WAL Segments

**Files:**
- Modify: `src/core/local_wal.hpp`
- Modify: `src/core/local_wal.cpp`
- Test: `tests/internal/test_local_wal.cpp`

- [ ] Add a failing test that appends enough transactions to roll to a second WAL segment and verifies `load_replay_state()`, `load_durable_range_refs()`, and `read_durable_range_ref()` still work through logical offsets.
- [ ] Implement segment path discovery where the legacy path is segment `0` and later paths are `<wal_path>.seg.<logical_base>`.
- [ ] Make append choose the active segment by logical end and return logical record offsets.
- [ ] Make load/read scan all existing segments in logical order.
- [ ] Commit as `feat: store local WAL in offset-stable segments`.

### Task 2: WAL Segment Retention Primitive

**Files:**
- Modify: `src/core/local_wal.hpp`
- Modify: `src/core/local_wal.cpp`
- Test: `tests/internal/test_local_wal.cpp`

- [ ] Add a failing test that protects a ref in the newest segment and proves older unprotected inactive segments are removed while protected bytes remain readable.
- [ ] Add a failing test that protects an old ref and proves the owning segment is not removed.
- [ ] Implement `prune_reclaimable_segments()` with protected refs and deletion stats.
- [ ] Commit as `feat: prune unreferenced WAL segments`.

### Task 3: Manifest Reference Protection

**Files:**
- Modify: `src/worker/manifest_journal.hpp`
- Modify: `src/worker/manifest_journal.cpp`
- Test: `tests/internal/test_manifest_publish.cpp`

- [ ] Add a failing test that publishes WAL-backed extents, pins an older generation, and verifies collected retained WAL refs include current and pinned generations.
- [ ] Add `collect_retained_wal_refs()` to `ManifestPublicationState`.
- [ ] Ensure remote-closeout retained generations remain included until release.
- [ ] Commit as `feat: expose retained manifest WAL refs`.

### Task 4: Worker Retention Hook

**Files:**
- Modify: `src/worker/wal_reference_registry.hpp`
- Modify: `src/worker/wal_reference_registry.cpp`
- Modify: `src/worker/manifest_publication_runtime.cpp`
- Test: targeted internal worker/manifest tests where practical.

- [ ] Track pending WAL refs that are known to the worker but not yet published.
- [ ] After successful publication, remove the published refs from the pending set.
- [ ] Run retention after publish and after retained generation release using retained manifest refs plus pending refs.
- [ ] Commit as `feat: run bounded WAL retention from worker`.

### Task 5: H6B2 Evidence

**Files:**
- Modify: `tests/scripts/run_h6b2_10h_window.sh`
- Modify: `tests/scripts/test_h6b2_longrun_recovery_contract.py`

- [ ] Report logical WAL bytes separately from allocated WAL segment bytes.
- [ ] For bounded mode, use allocated bytes for convergence evidence and skip append-only capacity gating.
- [ ] Keep append-only preflight unchanged.
- [ ] Commit as `test: report bounded WAL retention evidence`.

