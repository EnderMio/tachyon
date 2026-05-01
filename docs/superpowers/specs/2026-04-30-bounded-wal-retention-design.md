# Bounded WAL Retention Design

## Problem

The WAL-backed manifest migration removed the data-sized duplicate copy in
`tachyon_manifest_journal.bin.payload`, but the local WAL remains append-only.
For long-running high-pressure workloads this means durable disk usage still
grows with accepted write bytes.

The remaining growth is not the old manifest-payload double write. It is the
single authoritative local-durable copy. It can only be reclaimed when no
recovery-visible state can still require the corresponding WAL record.

## Non-Negotiable Safety Rule

Retention must never remove a WAL record that is referenced by:

- the current visible manifest generation,
- an older retained visible generation held by a reader pin,
- an older retained visible generation held by remote closeout,
- a WAL-durable write that has not yet been safely published into a manifest
  generation,
- recovery replay state needed to reconstruct the latest local-visible bytes.

If those conditions are not provable for a range, the range stays.

## Why Offset-Stable Segments

Published manifest records store `wal_record_offset` and `wal_payload_offset`.
Those offsets are used by read miss, remote closeout, and recovery validation.
Therefore a compactor cannot copy records to a shorter file unless it also
rewrites every durable manifest reference atomically. That is a larger manifest
checkpoint protocol and is not the first retention step.

The first bounded implementation keeps WAL offsets logical and stable by moving
from one physical append-only file to offset-named segment files:

- segment `0` remains the legacy WAL path;
- later segments are named from their logical base offset;
- `wal_record_offset` remains a logical offset, not a physical byte position in
  the current active file;
- readers resolve a logical WAL reference to the segment that owns that logical
  range.

This lets retention unlink whole segments without changing any surviving
manifest reference.

## Retention Semantics

Segment retention is conservative:

1. Enumerate existing WAL segments in logical order.
2. Build a protected WAL reference set from retained manifest generations and
   unpublished local-durable WAL refs.
3. A segment is deletable only if no protected reference overlaps the segment's
   logical range.
4. Never delete the active segment.
5. After deletion, replay and reference loading scan remaining segments in
   logical order. Missing deleted segments are treated as reclaimed history, not
   corruption.

This makes fixed-working-set and overwrite-heavy workloads converge to:

```text
current protected WAL bytes + at most one active segment + small metadata
```

It does not make ever-growing append workloads converge to a constant size. If
the current visible file content itself keeps growing and remains WAL-backed,
the durable lower bound grows with that visible content. To bound append-only
file growth below the visible file size, Tachyon needs a later manifest
checkpoint that converts remote-committed WAL extents into persisted-base
coverage.

## H6B2 Evidence Contract

The long-run runner must distinguish three quantities:

- `wal_logical_bytes`: logical high-water bytes accepted into WAL,
- `wal_allocated_bytes`: physical durable bytes currently allocated across WAL
  segment files,
- `manifest_payload_bytes`: legacy/fallback payload-store bytes.

For `H6B2_WAL_RETENTION_MODE=bounded`, evidence should show
`wal_allocated_bytes` stabilizing for fixed-working-set or overwrite-heavy
loads. For `append_only`, the existing capacity preflight remains required.

## Implementation Slices

1. Add offset-stable WAL segment enumeration, append, load, and read helpers
   while preserving the legacy single-file segment `0`.
2. Add a retention primitive that deletes only inactive segments not overlapped
   by protected refs.
3. Expose retained manifest WAL refs from `ManifestPublicationState`.
4. Integrate conservative worker-side retention after publish/unpin/remote
   closeout release, using retained manifest refs plus pending WAL refs.
5. Extend H6B2 evidence to report logical and allocated WAL bytes separately.

