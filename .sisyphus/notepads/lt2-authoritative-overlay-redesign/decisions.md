# Decisions

- One-shot cutover.
- TDD required.
- End-state is worker-authoritative manifest / overlay / append-only extent-map.
- Freeze execution lane naming to branch `lt2/authoritative-overlay-cutover` and annotated pre-cutover tag `lt2-cutover-base`.
- Freeze publication vocabulary to `manifest generation publish`, `published extent record`, `durable manifest journal`, `reserve-on-stage, validate-before-publish, reclaim-after-retire`, and `manifest-unreachable + reader-unpinned + recovery-safe`.
- Freeze post-cutover truth model so `base_object_ready`, `committed_parts[]`, and resident-page heuristics are no longer runtime authority.
- Freeze the task-2 ABI surface as explicit `ManifestGenerationId`, `PublishedExtentRecord`, `ManifestPublishIntent`, `ManifestPublishResult`, `ManifestBarrierBookkeeping`, `ManifestReaderPinAccounting`, and `ManifestStageBudgetReservation` structs with size guards `16/56/48/48/32/32/32` bytes respectively.
- Freeze one-shot cutover semantics at `ManifestCutoverMode::ONE_SHOT == 1`, publish outcome numbering at `ManifestPublishOutcome::{PENDING=1,PUBLISHED=2,REJECTED=3,FAILED=4}`, and manifest ring event numbering at `ManifestEventType::{PUBLISH_INTENT=1,PUBLISH_RESULT=2,BARRIER_BOOKKEEPING=3,READER_PIN_ACCOUNTING=4,STAGE_BUDGET_RESERVATION=5}` with a `16`-byte `ManifestBufferEvent` envelope.
- Task 3 recovery path now resolves journal location from `TACHYON_MANIFEST_JOURNAL_PATH` override or `/tmp/tachyon_manifest_journal_<shm_name>.bin`, loads durable manifest state during worker restart before barrier/orphan/cache sweeps, and fails fast to `SharedMemoryState::CORRUPTED` when load status is `IO_ERROR` or `CORRUPTED`.
- Immutable extent staging now normalizes staged logical ranges with latest-write-wins semantics before publication, preserves non-overlapping residual ranges, and journals each normalized staged record through `append_manifest_staged_extent` so durability stays on the Task 3 journal substrate.
- Task 5 publishes manifest generations in two runtime slots: immediately after successful `CompleteMultipartUpload` inside `upload_file_to_s3()`, and in dispatcher-side `FSYNC` / `FILE_CLOSE` no-upload paths so truncate or retire-only commits still advance the durable visible boundary.
- Task 5 extends `ManifestJournalPublishedGenerationPrefix` with durable `visible_file_size` and bumps the journal format version to `2` so truncate EOF semantics survive restart and recovery.
- Task 5 runtime publish state is isolated by `meta_offset` in `s3_worker.cpp`; `ManifestPublicationState` remains the single-file state machine, while worker integration owns the per-file registry and bootstrap handoff.
- Task 5 durable recovery is also isolated by `meta_offset`: published journal records now carry file identity, recovery materializes `visible_heads_by_meta_offset`, and worker bootstrap seeds per-file publish states from that map instead of a one-shot global handoff.
- Task 5 bumps `kManifestJournalFormatVersion` to `3` because the `PUBLISHED_GENERATION` payload layout changed again when `meta_offset` was added; older version-2 files are now rejected explicitly at the file-header boundary instead of being decoded under the wrong layout.
- Task 6 makes worker `READ_MISS` manifest-authoritative: it now plans per-range sources from the visible manifest generation and copies immutable extent payloads directly, using S3 `GetObject` only for explicit `persisted_base_visible` segments.
- Task 6 encodes explicit base visibility in journal publish records (`ManifestJournalPublishedGenerationPrefix.reserved0` flag bit), so base fallback is a durable manifest contract rather than an inferred runtime heuristic.
- Task 6 introduces generation pin tokens in `ManifestPublicationState` and treats reader pin accounting as required state surface now (GC behavior remains deferred to Task 9).
