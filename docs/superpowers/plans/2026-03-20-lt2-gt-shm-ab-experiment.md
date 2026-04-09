# LT2 `gt_shm` `InvalidDigest` A/B Experiment Implementation Plan

> **For agentic workers:** REQUIRED: Use superpowers:subagent-driven-development (if subagents available) or superpowers:executing-plans to implement this plan. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Execute a controlled A/B experiment for LT2 `gt_shm` that can either strongly support or weaken the hypothesis that `InvalidDigest` is caused by zero-copy multipart upload over mutable SHM-backed pages.

**Architecture:** Keep the investigation narrow. First calibrate a shortened `gt_shm` repro on the existing LT2 wrapper. Then add only the minimal experiment controls needed for A/B comparison: one worker-side body-mode switch and one focused evidence path for failing `part` → overlapping page mapping and upload-window write detection. Finally run the fixed A/B budget, collect artifacts into isolated output roots, and write a verdict document that follows the pre-approved conviction criteria.

**Tech Stack:** C++ worker/shim code in `src/`, Python LT2 wrapper in `tests/scripts/`, existing CMake build in `build/`, LT2 longtest runner `tests/scripts/run_lt2_w5_longtest.py`, artifact review under `.tachyon-validation/` and `docs/review/`

---

### Task 1: Create isolated workspace and pin the baseline repro command

**Files:**
- Reference: `docs/superpowers/specs/2026-03-20-lt2-gt-shm-ab-experiment-design.md`
- Reference: `tests/scripts/run_lt2_w5_longtest.py`
- Reference: `tests/scripts/run_w5_ke7_matrix.sh`
- Reference: `tests/scripts/run_h6b2_10h_window.sh`
- Reference: `.worktrees/`

- [ ] **Step 1: Create the investigation worktree**

Run:

```bash
git worktree add ".worktrees/lt2-gt-shm-ab" -b "analysis/lt2-gt-shm-ab"
```

Expected: a clean isolated worktree at `.worktrees/lt2-gt-shm-ab`.

- [ ] **Step 2: Build the current binaries in the worktree**

Run from `.worktrees/lt2-gt-shm-ab`:

```bash
cmake --build build -j4 --target tachyon_worker thesis_io_workload
```

Expected: `tachyon_worker` and `thesis_io_workload` rebuild without errors before any experiment code changes.

- [ ] **Step 3: Record the fixed Phase 0 repro command**

Use this command shape for every calibration run:

```bash
python3 tests/scripts/run_lt2_w5_longtest.py \
  --output-dir ".tachyon-validation/experiments/lt2_gt_shm_ab/phase0/a_run_1" \
  --run-id "lt2_gt_shm_ab_phase0_a_run_1" \
  --profile-scope gt_shm \
  --profile-target-sec 900 \
  --mixed-read-pcts 50 \
  --gt-shm-ratio-pct 150
```

Expected: one shortened `gt_shm`-only LT2 run with inherited wrapper defaults and no changes to timeout/guard/recovery logic.

- [ ] **Step 4: Write down the only allowed Phase 0 adjustments**

Keep a short note beside the command stating that only these inputs may change during calibration:
- `--profile-target-sec`
- `--mixed-read-pcts`
- `--gt-shm-ratio-pct`
- explicit output directory / run id

Also note explicitly that the wrapper defaults for `bp_mode=auto` and `bp_wait_timeout_ms=30000` are inherited baseline, not calibration knobs.

Expected: no Phase 0 drift into `timeout`, `guard`, `recovery`, or retry-semantics tuning.

### Task 2: Prove the shortened A-arm repro is worth comparing

**Files:**
- Verify: `.tachyon-validation/experiments/lt2_gt_shm_ab/phase0/`
- Reference: `tests/scripts/run_lt2_w5_longtest.py`
- Reference: `tests/scripts/run_h6b2_10h_window.sh`

- [ ] **Step 1: Run the Phase 0 command three times with isolated outputs**

Run three copies of the command from Task 1, changing only `--output-dir` and `--run-id` to:

```text
.tachyon-validation/experiments/lt2_gt_shm_ab/phase0/a_run_1
.tachyon-validation/experiments/lt2_gt_shm_ab/phase0/a_run_2
.tachyon-validation/experiments/lt2_gt_shm_ab/phase0/a_run_3
```

Expected: three comparable `gt_shm` calibration runs under the fixed 30-minute budget per run.

- [ ] **Step 1.5: Verify each run started from a fresh remote baseline**

For each Phase 0 run, inspect the wrapper outputs and confirm:

```bash
rg -n "backend_guard_status|backend_pre_cleanup_status|backend_post_cleanup_status|run_id|profile_scope" \
  ".tachyon-validation/experiments/lt2_gt_shm_ab/phase0/a_run_1"
```

Expected: each run uses a unique `run_id` / object namespace and reports clean pre/post cleanup status before being considered comparable.

- [ ] **Step 2: Check for the primary endpoint in each run**

For each run directory, inspect:

```bash
rg -n "InvalidDigest|sticky MPU|FSYNC|FILE_CLOSE|Input/output error" \
  ".tachyon-validation/experiments/lt2_gt_shm_ab/phase0/a_run_1"
```

Expected: at least `2/3` runs show `InvalidDigest` within budget.

- [ ] **Step 3: Check for the secondary propagation chain in at least one run**

Inspect the surviving run with the clearest evidence:

```bash
rg -n "InvalidDigest|Active MPU state already failed|\[Upload\]\[FSYNC\] Failed|errno=5" \
  ".tachyon-validation/experiments/lt2_gt_shm_ab/phase0/a_run_1/runs"
```

Expected: at least one run shows `InvalidDigest -> sticky MPU failed -> next-round fsync EIO`.

- [ ] **Step 4: Stop if Phase 0 does not meet the spec budget**

If fewer than `2/3` runs hit `InvalidDigest`, adjust only the allowed workload-shaping inputs and repeat Phase 0. Do **not** start instrumentation or A/B execution until the budget is met.

Expected: the experiment never claims A/B parity from a non-working baseline.

### Task 3: Add the worker-side experiment mode and failing-part evidence

**Files:**
- Modify: `src/worker/s3_worker.cpp`
- Reference: `docs/superpowers/specs/2026-03-20-lt2-gt-shm-ab-experiment-design.md`

- [ ] **Step 1: Add an experiment-only body mode switch**

Implement a minimal env-controlled mode with a default that preserves current behavior:

```text
TACHYON_EXPERIMENT_MPU_BODY_MODE=zero_copy|materialized
TACHYON_EXPERIMENT_UPLOAD_WATCH_FILE=/abs/or/relative/path/to/upload_watch.tsv
```

Requirements:
- default when unset: `zero_copy`
- invalid values: log once and fall back to `zero_copy`
- no changes to part sizing, request count semantics, or retry policy

Expected: one narrow knob controls only whether multipart bodies are frozen before upload, and one explicit file path controls where upload-window watch metadata is published.

- [ ] **Step 2: Emit failing-part path evidence from `build_upload_part_segments()`**

Add focused trace output that records for each uploaded part:
- `part_number`
- `part_offset`
- `part_size`
- `body_mode=zero_copy|materialized`
- the exact overlapping page list used by the part: `page_offset`, `file_offset`, `copy_start`, `copy_end`
- the starting `write_epoch` snapshot for those pages

Expected: a later failure can be mapped back to the exact SHM-backed byte ranges that were sent.

- [ ] **Step 3: Emit upload-window start/end evidence from `handle_mpu_upload_part()`**

Record a compact trace at:
- upload-window start: immediately after body construction and before `UploadPart`
- upload-window end: immediately after `UploadPart` returns or the stream is torn down

Each trace record should include:
- `part_number`
- `body_mode`
- whether the call returned success/failure
- the end-of-window `write_epoch` snapshot for the same pages

Expected: the worker log alone can show whether a failing `part` saw page mutation during the upload window.

- [ ] **Step 4: Rebuild only the affected binaries**

Run:

```bash
cmake --build build -j4 --target tachyon_worker thesis_io_workload
```

Expected: the experiment-mode plumbing compiles cleanly before any A/B execution.

### Task 4: Add the shim-side overlap trace without widening scope

**Files:**
- Modify: `src/shim/shim.cpp`
- Modify: `src/worker/s3_worker.cpp`

- [ ] **Step 1: Add a minimal watch contract for overlapping upload pages**

Implement one concrete, experiment-only watch-file contract shared by worker and shim:

- worker writes the active upload window to `TACHYON_EXPERIMENT_UPLOAD_WATCH_FILE`
- file format is TSV with one row per watched page:

```text
window_id\tstate\tpart_number\tpage_offset\tfile_offset\tcopy_start\tcopy_end\tstart_write_epoch
```

- `state=active` when `UploadPart` is in flight
- `state=cleared` when the upload window ends
- shim consults this file only when the env var is set, caches it by file mtime, and ignores it otherwise

Keep the watch scope limited to the exact pages belonging to the current part.

Constraints:
- no generic tracing framework
- no global pressure logging
- no timeout/guard/recovery changes

Expected: the shim can tell when a write lands on a page currently being uploaded, using one bounded interface instead of ad hoc cross-process tracing.

- [ ] **Step 2: Log only overlap writes that satisfy the spec window**

When a write hits a watched page during an active upload window, emit a compact record with:
- `page_offset`
- `file_offset`
- overwritten byte range within the page
- updated `write_epoch`
- the associated `part_number`

Expected: overlap evidence is precise enough to distinguish true part-byte overlap from unrelated writes elsewhere.

- [ ] **Step 3: Rebuild after shim changes**

Run:

```bash
cmake --build build -j4 --target tachyon_worker thesis_io_workload
```

Expected: the shim evidence path compiles and still keeps the experiment surface area small.

### Task 5: Verify the default arm remains behaviorally equivalent before the comparison

**Files:**
- Verify: `src/worker/s3_worker.cpp`
- Verify: `src/shim/shim.cpp`
- Verify: `.tachyon-validation/experiments/lt2_gt_shm_ab/smoke_a/`

- [ ] **Step 1: Run one smoke A-arm with explicit default mode**

Run:

```bash
TACHYON_EXPERIMENT_MPU_BODY_MODE=zero_copy \
TACHYON_EXPERIMENT_UPLOAD_WATCH_FILE=".tachyon-validation/experiments/lt2_gt_shm_ab/smoke_a/upload_watch.tsv" \
python3 tests/scripts/run_lt2_w5_longtest.py \
  --output-dir ".tachyon-validation/experiments/lt2_gt_shm_ab/smoke_a" \
  --run-id "lt2_gt_shm_ab_smoke_a" \
  --profile-scope gt_shm \
  --profile-target-sec 600 \
  --mixed-read-pcts 50 \
  --gt-shm-ratio-pct 150
```

Expected: the run still behaves like the existing `gt_shm` lane, plus the new focused experiment traces.

- [ ] **Step 2: Verify trace fields appear without changing control counts**

Inspect:

```bash
rg -n "body_mode=|part_number=|write_epoch|upload-window" \
  ".tachyon-validation/experiments/lt2_gt_shm_ab/smoke_a"
```

And compare control metrics in the worker log / decision artifacts:

```bash
rg -n "upload_part_requests|create_multipart_upload_requests|complete_multipart_upload_requests|retry_max|retries_triggered" \
  ".tachyon-validation/experiments/lt2_gt_shm_ab/smoke_a"
```

Expected: the trace exists, while `part_size`, request semantics, and retry policy remain unchanged from the chosen repro settings.

- [ ] **Step 3: Verify the smoke run used a fresh remote baseline**

Inspect:

```bash
rg -n "backend_guard_status|backend_pre_cleanup_status|backend_post_cleanup_status|run_id" \
  ".tachyon-validation/experiments/lt2_gt_shm_ab/smoke_a"
```

Expected: the smoke run proves the watch-file instrumentation can execute without losing the clean-start object baseline.

### Task 6: Run the fixed A/B budget and guard the control variables

**Files:**
- Verify: `.tachyon-validation/experiments/lt2_gt_shm_ab/arm_a/`
- Verify: `.tachyon-validation/experiments/lt2_gt_shm_ab/arm_b/`
- Reference: `docs/superpowers/specs/2026-03-20-lt2-gt-shm-ab-experiment-design.md`

- [ ] **Step 1: Run arm A three times**

Run the calibrated repro command three times with:

```bash
TACHYON_EXPERIMENT_MPU_BODY_MODE=zero_copy
TACHYON_EXPERIMENT_UPLOAD_WATCH_FILE=<arm_a_run_specific_output_dir>/upload_watch.tsv
```

Output roots:

```text
.tachyon-validation/experiments/lt2_gt_shm_ab/arm_a/run_1
.tachyon-validation/experiments/lt2_gt_shm_ab/arm_a/run_2
.tachyon-validation/experiments/lt2_gt_shm_ab/arm_a/run_3
```

Expected: exactly `3` A-arm runs at the fixed budget from the spec.

- [ ] **Step 2: Run arm B three times**

Run the same command three times with:

```bash
TACHYON_EXPERIMENT_MPU_BODY_MODE=materialized
TACHYON_EXPERIMENT_UPLOAD_WATCH_FILE=<arm_b_run_specific_output_dir>/upload_watch.tsv
```

Output roots:

```text
.tachyon-validation/experiments/lt2_gt_shm_ab/arm_b/run_1
.tachyon-validation/experiments/lt2_gt_shm_ab/arm_b/run_2
.tachyon-validation/experiments/lt2_gt_shm_ab/arm_b/run_3
```

Expected: exactly `3` B-arm runs with the same workload and runner settings.

- [ ] **Step 2.5: Verify every A/B run starts from the same remote baseline class**

For all six runs, inspect:

```bash
rg -n "backend_guard_status|backend_pre_cleanup_status|backend_post_cleanup_status|run_id|profile_scope" \
  ".tachyon-validation/experiments/lt2_gt_shm_ab/arm_a" \
  ".tachyon-validation/experiments/lt2_gt_shm_ab/arm_b"
```

Expected: every run has a unique run namespace and clean pre/post cleanup status, so A/B do not inherit different remote-object starting conditions.

- [ ] **Step 3: Reject any run set that violates the control rules**

For each arm, compare:

```bash
rg -n "create_multipart_upload_requests|upload_part_requests|complete_multipart_upload_requests|abort_multipart_upload_requests|part_size|part_count|request_count|upload_parallelism|retry_max|retries_triggered" \
  ".tachyon-validation/experiments/lt2_gt_shm_ab/arm_a" \
  ".tachyon-validation/experiments/lt2_gt_shm_ab/arm_b"
```

Expected: no arm-level divergence in `part_count`, total request-count semantics, `retry_max`, or upload concurrency. If control variables drift, label the experiment `non-conviction` and do not interpret it.

### Task 7: Write the verdict document from the fixed criteria only

**Files:**
- Create: `docs/review/LT2_GT_SHM_AB_EXPERIMENT.md`
- Reference: `docs/superpowers/specs/2026-03-20-lt2-gt-shm-ab-experiment-design.md`
- Reference: `.tachyon-validation/experiments/lt2_gt_shm_ab/`

- [ ] **Step 1: Build the run matrix table**

In `docs/review/LT2_GT_SHM_AB_EXPERIMENT.md`, add one row per run with:
- arm
- run path
- `InvalidDigest` seen or not
- sticky MPU seen or not
- next-round `fsync EIO` seen or not
- body mode
- failing `part_number`
- overlapping-page mutation evidence present or absent
- control variables valid or `non-conviction`

Expected: a reader can audit every run without reading raw logs first.

- [ ] **Step 2: Apply the conviction criteria exactly as written in the spec**

The verdict must be one of:
- `supports hypothesis`
- `weakens hypothesis`
- `non-conviction`

Expected: no free-form interpretation outside the spec’s thresholds.

- [ ] **Step 3: Handle `weakens hypothesis` and `non-conviction` differently**

If the verdict is `weakens hypothesis`, end the document with exactly one next branch:
- `AWS SDK body/hash behavior`
- `part 组装边界 / segment builder`

If the verdict is `non-conviction`, do **not** jump to a new root-cause branch. Instead, end the document with a short section named `Experiment Design Fix Needed` that states which control variable drift or watch-window ambiguity must be fixed before rerunning A/B.

Expected: `weakens hypothesis` moves to the next root-cause branch, while `non-conviction` loops back only to experiment-design repair.

### Task 8: Verify the plan outputs before handoff

**Files:**
- Verify: `docs/review/LT2_GT_SHM_AB_EXPERIMENT.md`
- Verify: `docs/superpowers/specs/2026-03-20-lt2-gt-shm-ab-experiment-design.md`
- Verify: `.tachyon-validation/experiments/lt2_gt_shm_ab/`

- [ ] **Step 1: Re-check the output document against the spec thresholds**

Confirm the verdict document explicitly references:
- `3` runs per arm
- `30` minute budget
- `2/3` vs `0/3` conviction threshold
- overlap-page mutation evidence
- primary vs secondary endpoint distinction

Expected: the final write-up cannot silently loosen the agreed criteria.

- [ ] **Step 2: Confirm the artifact tree is complete and isolated**

Verify the following directories exist and are separate:

```text
.tachyon-validation/experiments/lt2_gt_shm_ab/phase0/
.tachyon-validation/experiments/lt2_gt_shm_ab/smoke_a/
.tachyon-validation/experiments/lt2_gt_shm_ab/arm_a/
.tachyon-validation/experiments/lt2_gt_shm_ab/arm_b/
```

Expected: a future reviewer can reproduce or audit without mixing arms or calibration output.

- [ ] **Step 3: Hand off without committing**

Prepare the final handoff with:
- the spec path
- the plan path
- the verdict doc path
- the A/B artifact root

Do **not** create a git commit during this investigation unless the user explicitly asks for one later.

Expected: the debugging work remains reviewable and reversible while the root-cause investigation is still active.
