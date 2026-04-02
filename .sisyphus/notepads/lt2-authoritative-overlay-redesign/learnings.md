# Learnings

- Pending initial execution.
- Task 1 freezes a one-shot cutover lane with fixed branch `lt2/authoritative-overlay-cutover` and annotated pre-cutover tag `lt2-cutover-base`.
- The charter must preserve five invariant phrases verbatim to prevent vocabulary drift across publish, recovery, budget, and GC tasks.
- After cutover, `base_object_ready`, `committed_parts[]`, and resident-page heuristics are explicitly non-authoritative runtime signals.
- `tests/internal/test_layout.cpp` must force `TACHYON_PERSISTENCE_MODE=shm_only` before `TachyonConfig::Reload()`; otherwise the standalone layout test aborts on missing `S3_ENDPOINT` / `S3_ACCESS_KEY` / `S3_SECRET_KEY` preflight instead of exercising ABI logic.
- The manifest-generation contract can be frozen in `src/core/` as explicit ABI structs plus a typed manifest ring-event envelope without rewiring the legacy `SharedRingBuffer<4096>` users in the same task.
- The real ABI gap was that `SuperBlock::ring_buffer` still embedded `SharedRingBuffer<4096>` with legacy `BufferEvent` / `EventType`; freezing helper structs alone was insufficient until the field itself and its producer/consumer call sites switched to the manifest-typed queue contract.
- Durable manifest recovery remains deterministic when the journal parser treats EOF-partial records as torn tail (`ignored_torn_tail=1`) but treats checksum/size/type violations in fully framed records as hard corruption that blocks READY.
- Worker MPU part staging can detach upload-body authority from mutable SHM pages by materializing part bytes into an immutable extent catalog payload before `UploadPart`; once staged, request bodies no longer depend on live page residency/pinning.
- `upload_file_to_s3()` after `CompleteMultipartUpload` is the only shared finalize-success choke point that covers `FSYNC`, `FILE_CLOSE`, and `EMERGENCY_FINALIZE`; metadata-only truncates still need a dispatcher-side no-upload publish path.
- `ManifestPublicationState` currently depends on `ImmutableExtentCatalog`, so any standalone target that links `manifest_journal.cpp` must also link `immutable_extent_catalog.cpp` unless publication code is moved out of that translation unit.
- A single worker-global `ManifestPublicationState` is only safe for one file; real runtime integration must keep a `meta_offset -> ManifestPublicationState` registry or later publishes will inherit the wrong parent generation and retirement set.
- The minimal per-file regression is two publishes at different `meta_offset` values with identical logical ranges; the second file must still start at generation `1/0` and keep its own visible extent/file-size head.
- Runtime per-file registries are not enough by themselves; durable `PUBLISHED_GENERATION` records also need `meta_offset`, otherwise restart recovery collapses all files back into one recovered head.
- The smallest durable recovery shape is `visible_heads_by_meta_offset` plus a compatibility mirror of the last replayed head; this keeps existing single-head assertions working while enabling worker bootstrap to seed all recovered files.
- Changing the published-generation on-disk prefix without bumping `kManifestJournalFormatVersion` is unsafe even when tests stay green: older files from the previous format number will be routed into the new decoder path and can misparse silently.
- The minimal protection is a focused recovery test that writes a hand-crafted old-format file and asserts modern recovery stops at `manifest journal file header version mismatch` before any payload decode.
