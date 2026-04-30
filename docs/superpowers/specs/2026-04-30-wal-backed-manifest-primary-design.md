# Design: WAL-Backed Manifest As Primary Durable Source

## Objective

Eliminate the local durable double-copy introduced by the WAL-first transition. In full persistence mode, data accepted by `fsync` or `close` must be durably recoverable exactly once on the local path. The manifest should describe visibility and recovery indexing, not duplicate already durable WAL payload bytes into `tachyon_manifest_journal.bin.payload`.

The current behavior keeps both:

- `tachyon_local_wal.bin`: committed WAL records for accepted dirty spans.
- `tachyon_manifest_journal.bin.payload`: a second full payload copy for visible manifest extents.

The 5-minute H6B2 smoke run showed this exactly:

- `78 * 64 MiB = 5,234,491,392` user payload bytes.
- WAL data bytes: `5,234,491,392`.
- manifest payload store bytes: `5,234,491,392`.

That is not a remote MPU write-amplification regression. It is a local durable architecture overlap. The design goal is to remove this overlap rather than preserve old tests that require manifest-owned payload bytes.

## New Contract

The fundamental contract is:

> After `fsync` or `close` returns success, accepted data is recoverable, readable through the visible manifest, and eligible for remote closeout.

The contract does not require manifest payload ownership. For the WAL-first full-mode main path:

- WAL is the primary local durable source for accepted data.
- Manifest publishes visibility metadata that references WAL-backed ranges.
- Read materialization can resolve visible bytes from WAL-backed ranges.
- Remote closeout can upload visible bytes from WAL-backed ranges.
- Recovery replays WAL and rebuilds manifest-visible state without requiring a duplicate manifest payload copy.

Old tests that assert manifest visible extents own payload bytes are obsolete for the full-mode main path and must be rewritten around source-aware visible extents.

## Architecture

### Extent Source Model

Extend manifest extent records with an explicit durable source:

- `WAL`: bytes live in `tachyon_local_wal.bin`.
- `PAYLOAD_STORE`: bytes live in legacy `tachyon_manifest_journal.bin.payload`.
- `PERSISTED_BASE`: bytes are already in the committed remote/base object.
- `ZERO_FILL`: no payload source.

`PAYLOAD_STORE` remains for legacy recovery compatibility and any non-WAL checkpoint path that still needs it. It is no longer the default for WAL-durable pages.

### WAL References

WAL-backed manifest extents must carry enough stable information to materialize bytes without scanning unrelated records:

- `file_id`
- `tx_id`
- `wal_record_offset`
- `wal_payload_offset`
- `wal_payload_length`
- `logical_offset`
- `logical_length`
- `write_epoch`

The WAL append path must return per-range durable references after `fdatasync` succeeds. These references become part of the page/local-durable metadata or an associated side table so worker manifest publication can build WAL-backed extents without copying bytes.

### Manifest Journal Format

The existing manifest journal staged extent payload currently records only payload-store offsets and lengths. It must gain a format version with:

- `source`
- `source_offset`
- `source_length`
- optional `wal_tx_id`
- optional `wal_record_offset`
- optional `wal_payload_offset`
- optional `wal_payload_length`

For `PAYLOAD_STORE`, the source fields map to the existing `.payload` store.

For `WAL`, source fields map to the WAL file and record payload.

The loader must still understand the previous format for existing artifacts, but new full-mode records should be written only in the source-aware format.

### Local Durable Stage

The full-mode local durable stage changes from "copy resident bytes into immutable payload store" to "publish visible extents that reference WAL durable ranges."

For pages already marked locally durable by WAL:

1. Do not call `ImmutableExtentCatalog::append_payload_batch`.
2. Collect the WAL reference associated with each dirty range.
3. Publish a visible manifest generation with `source=WAL`.
4. Preserve remote closeout generation retention semantics.

For pages that are not WAL durable, the worker may still stage them through a fallback path, but that path is not the main full-mode close/fsync path.

### Read Materialization

`ManifestReadSource` should gain `WAL`. Materialization must dispatch by source:

- `WAL`: read the referenced bytes from `tachyon_local_wal.bin`.
- `PAYLOAD_STORE`: read legacy bytes from `.payload`.
- `PERSISTED_BASE`: read remote/base.
- `ZERO_FILL`: synthesize zeroes.

The read path must not assume `ManifestVisibleExtent::payload` is present for WAL-backed extents.

### Remote Closeout

Remote closeout materializes the claimed visible generation through the same source-aware materialization layer. It should not care whether bytes come from WAL or legacy payload store.

After remote closeout completes for a generation, WAL records covered only by remote-committed or otherwise checkpointed visible generations can become eligible for compaction.

### Recovery

Recovery order becomes:

1. Load manifest journal.
2. Load and replay local WAL.
3. Rebuild source-aware visible manifest state.
4. For WAL-backed visible extents, validate referenced WAL records exist and checksums match.
5. Requeue remote closeout for local-visible generations not remote-committed.

If manifest references WAL records that are missing or corrupted, recovery must fail fast rather than silently falling back to stale SHM residue.

## WAL Retention And Compaction

The first migration milestone may leave WAL append-only, because it removes the duplicate manifest payload copy. A later milestone must add bounded retention:

- Track the oldest WAL reference retained by any visible generation, reader pin, recovery-needed range, or remote closeout claim.
- Compact WAL by copying retained records to a temp file and atomically renaming after `fsync`.
- Never compact a record still referenced by a manifest generation or inflight closeout.

Long-run formal evidence should require either bounded WAL retention or a configured disk-capacity preflight that proves the append-only WAL can hold the full run.

## Testing Contract Changes

Replace tests that require payload-store ownership with source-aware tests.

Obsolete assertions:

- visible extents must have in-memory `payload`.
- local durable stage must increment payload store fsync count for WAL-durable pages.
- file close of WAL-durable pages must create `.payload` bytes.

New assertions:

- file close publishes a visible manifest for WAL-durable pages with `source=WAL`.
- manifest publish does not append duplicate payload-store bytes for WAL-backed extents.
- read materialization returns correct bytes from WAL-backed visible extents.
- remote closeout uploads correct bytes from WAL-backed visible extents.
- recovery succeeds when WAL-backed manifest references valid WAL records.
- recovery fails fast when WAL-backed manifest references missing/corrupt WAL records.
- legacy `PAYLOAD_STORE` manifests still load and materialize for old artifacts.

## Migration Strategy

This is a breaking internal refactor. Intermediate commits are allowed to be non-compiling while the branch is under active migration, but commits must remain atomic by responsibility.

Recommended migration slices:

1. Source-aware manifest ABI and tests.
2. WAL append API returns durable range references.
3. Shim stores WAL references with locally durable page/range metadata.
4. Local durable stage publishes `source=WAL` extents for WAL-durable pages.
5. Materialization reads WAL-backed extents.
6. Remote closeout uses source-aware materialization.
7. Recovery validates and rebuilds WAL-backed visible state.
8. Update old tests to the new contract and keep legacy payload-store tests scoped to compatibility.
9. Add WAL retention or formal-run disk preflight before 12-hour evidence.

## Acceptance Criteria

- Repeated 64 MiB overwrite rounds no longer create one full manifest payload-store copy per round on the full-mode WAL path.
- `tachyon_manifest_journal.bin.payload` remains near zero or legacy-only for WAL-durable main-path runs.
- `tachyon_local_wal.bin` contains the accepted payload bytes until compaction eligibility.
- `fsync`, `close`, read-after-close, recovery, and remote closeout all pass through source-aware visible manifest semantics.
- H6B2 longrun recovery smoke passes with `H6B2_SINGLE_RUN_RECOVERY_EVIDENCE_OK=1`.
- A disk-capacity gate prevents formal 12-hour runs unless retention/preflight proves the durable store cannot exhaust the target filesystem.

## Non-Goals

- Preserve payload-owning manifest semantics for the full-mode main path.
- Keep old tests unchanged when they assert the old architecture instead of the essential contract.
- Hide durable capacity growth by deleting artifacts after the run.
- Treat remote `write_amplification` metrics as proof of local durable storage efficiency.
