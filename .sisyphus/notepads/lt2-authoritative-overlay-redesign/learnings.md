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
