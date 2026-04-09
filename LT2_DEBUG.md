# LT2 Debug Ledger

Last updated: 2026-03-16
Worktree: `/Users/ender/Workspace/Tachyon/.worktrees/fix-lt2-prethrottle`
Branch: `fix/lt2-prethrottle`
Base commit: `7a8e49359517675e680dc160a8636ad647ac4510`

## Worktree Ownership

- Code owner worktree:
  - `/Users/ender/Workspace/Tachyon/.worktrees/fix-lt2-prethrottle`
  - owns `src/worker/s3_worker.cpp`
  - owns `tests/scripts/run_h6b2_10h_window.sh`
  - owns `LT2_DEBUG.md`
  - owns `tests/scripts/run_worker_gdb_wrapper.sh`
  - owns `tests/scripts/run_worker_under_gdb.sh`
- GDB script owner worktree:
  - `/Users/ender/Workspace/Tachyon/.worktrees/fix-lt2-gdb-trace-debug-20260316`
  - owns `tests/scripts/lt2_worker_trace.gdb`
- Hard rule:
  - no second worktree or subagent may carry an uncommitted copy of those same files
  - duplicated dirty copies were cleaned on 2026-03-16 after a scheduling error was found

## Goal

Fix the `>SHM mixed read50/write50 120s` LT2 historical failing lane without regressing the rest of the pipeline.

Minimum credible pass bar:

- `round=1 ... result=PASS`
- no `event=timeout phase=wait_page_ready`
- no `benchmark: Connection timed out`
- final `RESULT ... termination_reason=duration_limit`

## Current Ground Truth

1. The current repair commit `72d6a8f5cfe36c70032ec38722a1cf8cc8fb9ee9` now passes both:
   - direct LT2 20s / 120s validation
   - historical gate `5/5`
2. The latest trustworthy historical-gate repro before the latest pressure-finalize fix again hit
   the original failure:
   - `event=timeout phase=wait_page_ready`
   - `page_state=FETCHING`
   - `benchmark: Connection timed out`
3. A same-HEAD Batch 0 A/B on `run_lt2_w5_longtest.py` shows the current branch is **not** only broken in `bp_mode=auto`:
   - `bp_mode=off` also failed on `>SHM`
   - `bp_mode=auto` also failed on `>SHM`
   - both runs ended with `H6B2_RECOMMENDATION=INSUFFICIENT_EVIDENCE`
   - both runs kept very high `event_read_miss_total` / `range_get_requests`
   - neither run showed worker backpressure entry/timeout counters climbing
4. So the current branch disease is broader than "auto-backpressure only":
   - the old `READ_MISS wait_page_ready timeout` is still reproducible in the historical-gate path
   - the current direct LT2 runner can also fail in a gate-open / backpressure-disabled shape with heavy read-miss pressure
5. The pressure/backpressure variants observed earlier are still relevant, but they do **not** supersede the old bug:
   - a flush-heavy pre-throttle variant can fail as `BACKPRESSURE_TIMEOUT` with a read-miss/range-get storm
   - a finalize-only pre-throttle variant can fall back to the original `READ_MISS wait_page_ready timeout`
6. So the current disease is not just "late throttle rescue"; it is the interaction between dispatcher/pool progress, pre-throttle pressure handling, and sustained `FETCHING` progress for read-miss pages.
7. A newer 20s direct probe on the current dirty tree surfaced a stronger correctness-specific signal:
   - `>SHM` failed with `PHASE phase=steady_state_failed stage=verify`
   - the bench reported `mixed_read_data_mismatch` with `errno=0`, not a shim timeout
   - the failing block sat inside a page that worker had already fetched and marked `READY`
8. Current mainline priority therefore shifts from more pressure-rescue tuning to validating and fixing a likely stale-read bug around active MPU uploaded-part reclaim.
9. After disabling unsafe pre-complete uploaded-part reclaim, the direct runner split into two clear outcomes:
   - the 20s probe now passes end-to-end
   - the 120s probe no longer shows data mismatch, but still fails on app-side `read` timeout / `Connection timed out`
10. So the stale-read fix is real and necessary, but it was not the whole LT2 fix by itself. It
    removed one correctness bug and exposed the remaining liveness/pressure failure more cleanly.
11. A later pressure-finalize candidate fix also changed the direct LT2 outcome materially:
    - 20s direct LT2 now passes with a narrow pressure-finalize pin guard
    - 120s direct LT2 also passes with the same narrow pressure-finalize pin guard
    - the `>SHM` lane no longer ends with `benchmark: Connection timed out`
    - worker now emits repeated `EMERGENCY_FINALIZE` successes instead of looping in
      `THROTTLED` with "no safe finalize candidate yet"
12. Current leading repair interpretation:
    - the stale-read bug and the pressure/finalize deadlock were separate real bugs
    - active-MPU uploaded-part reclaim had to be disabled for correctness
    - pressure recovery also needed a narrow escape hatch so the hot active MPU file could still
      finalize under throttled pressure despite a tiny residual pin window
13. Historical gate is now also green on the repaired tree:
    - `PASS_COUNT=5`
    - `ALL_PASS=1`
    - every run recorded `round1_pass=1`
    - every run recorded `wait_page_ready_timeout_absent=1`
    - every run recorded `connection_timeout_absent=1`
    - every run recorded `duration_limit_present=1`

## Evidence

### Run Pair: `lt2_bp_ab_off_120s` vs `lt2_bp_ab_auto_120s`

Artifacts:

- `.tachyon-validation/longtests/lt2_bp_ab_off_120s/matrix_summary.tsv`
- `.tachyon-validation/longtests/lt2_bp_ab_off_120s/status.env`
- `.tachyon-validation/longtests/lt2_bp_ab_off_120s/runs/lt2_bp_ab_off_120s_gt_shm_read50_write50/decision.out`
- `.tachyon-validation/longtests/lt2_bp_ab_auto_120s/matrix_summary.tsv`
- `.tachyon-validation/longtests/lt2_bp_ab_auto_120s/status.env`
- `.tachyon-validation/longtests/lt2_bp_ab_auto_120s/runs/lt2_bp_ab_auto_120s_gt_shm_read50_write50/decision.out`

Protocol:

- same HEAD: `7a8e49359517675e680dc160a8636ad647ac4510`
- same direct runner: `run_lt2_w5_longtest.py`
- same lane shape:
  - `mixed 50/50`
  - `<SHM 50%`
  - `>SHM 150%`
  - `120s`
  - `TACHYON_SHIM_SYNC_WAIT_TIMEOUT_MS=30000`
- only variable changed:
  - `--bp-mode off`
  - `--bp-mode auto`

Observed:

- both runs finished with overall `final_status=FAILED`
- both runs had only `successful_profiles=1/2`
- in both runs the failing profile was `>SHM+read50_write50`
- in both runs the failing profile ended with:
  - `H6B2_RECOMMENDATION=INSUFFICIENT_EVIDENCE`
  - `bench_correctness_summary=status=insufficient_evidence`
- off run `>SHM`:
  - `event_read_miss_total=2252`
  - `range_get_requests=2773`
  - `queue_depth_peak_max=121`
  - `mechanism_last_gate_state=DISABLED`
  - `mechanism_backpressure_enter_throttled_total_max=0`
  - `mechanism_backpressure_wait_timeout_total_max=0`
- auto run `>SHM`:
  - `event_read_miss_total=2227`
  - `range_get_requests=2747`
  - `queue_depth_peak_max=112`
  - `mechanism_last_gate_state=OPEN`
  - `mechanism_backpressure_enter_throttled_total_max=0`
  - `mechanism_backpressure_wait_timeout_total_max=0`

Interpretation:

- This A/B did **not** support the narrower claim "the current branch is only broken in auto backpressure mode".
- On the current dirty repair tree, `>SHM` can fail even when shim backpressure is disabled.
- Therefore the next repair priority stays on worker-side dispatcher / read-miss / queue progress observability first, not on tuning shim backpressure policy first.
- It also means Batch 1 must trace **all** `READ_MISS` activity on the single bench file and then filter by the failed tuple after the run.

### Run: `lt2_bench_fail_probe_20s`

Artifacts:

- `.tachyon-validation/longtests/lt2_bench_fail_probe_20s/status.env`
- `.tachyon-validation/longtests/lt2_bench_fail_probe_20s/runs/lt2_bench_fail_probe_20s_gt_shm_read50_write50/round_1_single_session_bench.log`
- `.tachyon-validation/longtests/lt2_bench_fail_probe_20s/runs/lt2_bench_fail_probe_20s_gt_shm_read50_write50/single_session_worker.log`

Observed:

- overall run still failed with only `successful_profiles=1/2`
- the `>SHM` bench no longer ended with only a bare `benchmark: Success`; the added marker showed:
  - `PHASE phase=steady_state_failed stage=verify`
  - `mixed_read_verify_status=mixed_read_data_mismatch`
  - `block_idx=989`
  - `offset=64815104`
  - `errno=0`
- that failing block lives inside the 4 MiB page `[62914560, 67108863]`
- worker tracing for that same page showed a full read-miss lifecycle completing:
  - `dispatcher_pop`
  - `submit_result=ACCEPTED`
  - `pool_dequeue`
  - `get_done result=success expected_bytes=4194304 bytes_read=4194304`
  - `ready`

Interpretation:

- This failure shape is more specific than the earlier `INSUFFICIENT_EVIDENCE` summary.
- The failing page was not merely "missing" or stuck in `FETCHING`; worker fetched it and marked it `READY`, but the returned contents were still wrong for the current session.
- That makes a stale-read / wrong-source correctness bug a stronger immediate candidate than "worker was simply too slow again".
- The highest-confidence structural suspect is active MPU reclaim:
  - `finish_mpu_part_task()` marks `state->committed_parts[idx] = true` immediately after `UploadPart` succeeds
  - pressure/file-close reclaim can then free clean resident pages covered by those parts before `CompleteMultipartUpload`
  - `handle_read_miss()` later rehydrates via `GetObject(key, range)` from the visible base object only
- Until the read path can source data from active MPU committed parts, reclaiming those resident pages is not safe.

### Validation: `lt2_stale_read_guard_20s`

Artifacts:

- `.tachyon-validation/longtests/lt2_stale_read_guard_20s/status.env`
- `.tachyon-validation/longtests/lt2_stale_read_guard_20s/report.md`

Observed:

- overall run passed with:
  - `final_status=SUCCESS`
  - `decision=PASS`
  - `successful_profiles=2/2`
- the `>SHM` profile also passed:
  - `recommendation=COMPLETED`
  - `bench_correctness_summary=status=ok`
  - `read_verify_mismatches_total=0`

Interpretation:

- The stale-read guard changed the direct 20s outcome materially, from `mixed_read_data_mismatch` to a full two-profile `PASS`.
- That makes the reclaim-before-complete hypothesis strong enough to keep as mainline behavior, not just as a debug experiment.

### Validation: `lt2_stale_read_guard_120s`

Artifacts:

- `.tachyon-validation/longtests/lt2_stale_read_guard_120s/status.env`
- `.tachyon-validation/longtests/lt2_stale_read_guard_120s/report.md`
- `.tachyon-validation/longtests/lt2_stale_read_guard_120s/runs/lt2_stale_read_guard_120s_gt_shm_read50_write50/round_1_single_session_bench.log`
- `.tachyon-validation/longtests/lt2_stale_read_guard_120s/runs/lt2_stale_read_guard_120s_gt_shm_read50_write50/round_2_single_session_bench.log`

Observed:

- overall run still failed with `successful_profiles=1/2`
- the `>SHM` profile no longer showed `mixed_read_data_mismatch`
- instead, both failing rounds ended with:
  - `PHASE phase=steady_state_failed stage=read errno=110`
  - `benchmark: Connection timed out`
- `>SHM` remained `INSUFFICIENT_EVIDENCE`
- pressure symptoms were still present:
  - `read_miss_max=807`
  - `range_get_requests_max=1019`
  - `queue_depth_peak_max=56`
  - `mechanism_last_gate_state=THROTTLED`
  - `mechanism_backpressure_enter_throttled_total_max=2`

Interpretation:

- The stale-read guard removed the correctness regression, but did not remove the longer-duration liveness failure.
- Mainline should therefore keep the correctness guard and resume pressure/liveness work on a cleaner baseline.
- The key remaining question is no longer "why did a READY page contain stale data?" but "why does the 120s `>SHM` lane still devolve into app-side read timeout after the stale-read path is closed?"

### Validation: `lt2_pressure_finalize_pin_guard_narrow_20s`

Artifacts:

- `.tachyon-validation/longtests/lt2_pressure_finalize_pin_guard_narrow_20s/status.env`
- `.tachyon-validation/longtests/lt2_pressure_finalize_pin_guard_narrow_20s/report.md`
- `.tachyon-validation/longtests/lt2_pressure_finalize_pin_guard_narrow_20s/runs/lt2_pressure_finalize_pin_guard_narrow_20s_gt_shm_read50_write50/single_session_worker.log`

Observed:

- overall run passed with:
  - `final_status=SUCCESS`
  - `decision=PASS`
  - `successful_profiles=2/2`
- the `>SHM` worker log now shows pressure finalize arming on the hot file:
  - `Emergency finalize for active MPU file ... pinned_pages=1 meta_has_pending_mpu=0 allow_pending_mpu=1`
  - `reason_tag=EMERGENCY_FINALIZE result=success`
  - `Emergency finalize completed`
- the `>SHM` profile remained correctness-clean:
  - no `mixed_read_data_mismatch`
  - no `benchmark: Connection timed out`

Interpretation:

- A hard `file_has_pinned_pages()` veto was blocking a valid recovery path.
- The useful exception is narrower than "ignore all pins":
  - allow pressure finalize under `allow_pending_mpu_work`
  - tolerate a single residual pinned page
  - also tolerate explicit same-file MPU pending/inflight pins

### Validation: `lt2_pressure_finalize_pin_guard_narrow_120s`

Artifacts:

- `.tachyon-validation/longtests/lt2_pressure_finalize_pin_guard_narrow_120s/status.env`
- `.tachyon-validation/longtests/lt2_pressure_finalize_pin_guard_narrow_120s/report.md`
- `.tachyon-validation/longtests/lt2_pressure_finalize_pin_guard_narrow_120s/runs/lt2_pressure_finalize_pin_guard_narrow_120s_gt_shm_read50_write50/single_session_worker.log`

Observed:

- overall run passed with:
  - `final_status=SUCCESS`
  - `decision=PASS`
  - `successful_profiles=2/2`
- the `>SHM` profile also passed:
  - `recommendation=COMPLETED`
  - `bench_correctness_summary=status=ok`
  - `read_verify_mismatches_total=0`
- repeated pressure finalize successes appeared in the `>SHM` worker log:
  - multiple `Emergency finalize for active MPU file ... pinned_pages=1 meta_has_pending_mpu=0 allow_pending_mpu=1`
  - multiple `reason_tag=EMERGENCY_FINALIZE result=success`
  - later clean candidates also succeeded with `pinned_pages=0`
- the prior failure signatures were absent:
  - no `PHASE phase=steady_state_failed stage=read errno=110`
  - no `benchmark: Connection timed out`
  - no `event=timeout phase=wait_page_ready`

Interpretation:

- The pressure/liveness failure was not just "worker too slow". The hot-file pressure path was
  vetoing its own only viable recovery candidate.
- Allowing pressure finalize through a narrow pin exception is enough to keep the direct 120s
  `>SHM` lane alive on the current tree.
- The next required check is historical-gate rerun, not more blind direct-run tuning.

### Validation: `lt2_historical_gate_postfix_20260316`

Artifacts:

- `.tachyon-validation/longtests/lt2_historical_gate_postfix_20260316/historical_gate.env`
- `.tachyon-validation/longtests/lt2_historical_gate_postfix_20260316/historical_gate_summary.tsv`
- `.tachyon-validation/longtests/lt2_historical_gate_postfix_20260316/lt2_historical_gate_postfix_05/runs/lt2_historical_gate_postfix_05_gt_shm_read50_write50/round_1_single_session_bench.log`
- `.tachyon-validation/longtests/lt2_historical_gate_postfix_20260316/lt2_historical_gate_postfix_05/runs/lt2_historical_gate_postfix_05_gt_shm_read50_write50/decision.out`

Observed:

- the wrapper finished with:
  - `PASS_COUNT=5`
  - `ALL_PASS=1`
- `historical_gate_summary.tsv` shows all five runs with:
  - `rc=0`
  - `round1_pass=1`
  - `wait_page_ready_timeout_absent=1`
  - `connection_timeout_absent=1`
  - `duration_limit_present=1`
  - `gate_pass=1`
- latest `>SHM` gate sample (`run_index=5`) ended cleanly with:
  - `PHASE phase=steady_state_done duration_limit_seconds=120`
  - `RESULT workload=mixed ... termination_reason=duration_limit`
  - `mixed_read_verify_mismatches=0`
  - `H6B2_RECOMMENDATION=COMPLETED`
- the repaired pressure shape remained active but healthy:
  - `mechanism_timeseries_max_backpressure_enter_throttled_total=11`
  - `mechanism_timeseries_max_backpressure_wait_timeout_total=0`
  - `mechanism_timeseries_max_emergency_finalize_total=11`
  - `mechanism_timeseries_last_gate_state=OPEN`

Interpretation:

- The LT2 repair target is now met on both the direct runner and the historical gate.
- The old `wait_page_ready` timeout path is no longer reproducible on the latest repair commit in
  the canonical historical wrapper.
- The narrow pressure-finalize pin guard is not merely masking the symptom with timeout inflation;
  worker still encounters throttle pressure, but now exits it via successful finalize instead of
  stalling into app-side timeout.

### Run: `lt2_gdb_trace_debug_r1`

Artifacts:

- `.tachyon-validation/longtests/lt2_gdb_trace_debug_r1/historical_gate_summary.tsv`
- `.tachyon-validation/longtests/lt2_gdb_trace_debug_r1/matrix_runner.stdout.log`
- `.tachyon-validation/longtests/lt2_gdb_trace_debug_r1/runs/lt2_gdb_trace_debug_r1_gt_shm_read50_write50/round_1_single_session_bench.log`
- `.tachyon-validation/longtests/lt2_gdb_trace_debug_r1/runs/lt2_gdb_trace_debug_r1_gt_shm_read50_write50/single_session_worker.log`
- `/tmp/tachyon_lt2_worker_gdb_tachyon_h6b2_single_lt2_gdb_trace_debug_r1_gt_shm_read50_write50_844734.log`

Observed:

- this used a true debug worker from `build-lt2-gdb-debug/`, not the older `RelWithDebInfo` harness
- `<SHM` passed
- `>SHM` failed in round 1
- historical gate summary recorded:
  - `round1_pass=1`
  - `wait_page_ready_timeout_absent=0`
  - `connection_timeout_absent=0`
  - `duration_limit_present=0`
  - `gate_pass=0`
- the bench log again showed the original failure shape:
  - `event=timeout phase=wait_page_ready`
  - `page_state=FETCHING`
  - `benchmark: Connection timed out`
- worker-side pressure symptoms were still present:
  - `EMERGENCY_FINALIZE` did run
  - later `BACKGROUND` and `EMERGENCY_FLUSH` resumed
  - upload pressure climbed again before the app-side timeout

Interpretation:

- This is a preserved pre-fix historical repro, not the current branch state anymore.
- It remains useful as the clearest baseline for the old failure shape:
  - `event=timeout phase=wait_page_ready`
  - `page_state=FETCHING`
  - `benchmark: Connection timed out`
- The next useful debugger work, if needed later, is still improving event selection so we can see whether pages stall:
  - before `read_miss_pool.submit`
  - after submit but before `handle_read_miss`
  - or inside `handle_read_miss` / after recovery churn

## Static Analysis Summary

Current static conclusions to preserve before cleaning temporary worktrees:

- `READ_MISS` lifecycle:
  - shim first flips `ALLOCATED -> FETCHING`, then pushes `READ_MISS`, then waits up to `5s`
  - worker dispatcher is single-threaded and can delay `submit` behind sync / close / adaptive-eviction work
  - `FETCHING` staying stuck is more consistent with "not yet submitted" or "handler/network stalled" than with a completed rollback
- candidate starvation:
  - the strongest low-risk fix area is rescue-attempt gating under contention
  - do **not** relax CRC32, missing-part completeness, finalize dirty checks, or `mpu_part_pool` correctness-sensitive boundaries first
- `pin_count` sources:
  - a non-zero page pin can come from foreground shim I/O or worker MPU upload-body snapshots
  - pressure finalize must not be blocked forever by a tiny residual pin window on the hot file
  - the safe compromise on the current tree is to tolerate only:
    - a single residual pinned page under `allow_pending_mpu_work`
    - or explicit same-file MPU pending/inflight work
- reopen/refill pressure:
  - current recovery can reopen too early relative to `target_free_pages`
  - same-file background queueing and prefetch can refill pressure too quickly after reopen
- GDB efficiency:
  - logs should classify first
  - GDB should only be used on a single failed tuple
  - the most valuable tuple is `path + meta_offset + page_offset + file_offset`

## 2026-03-16 Implementation Update

### Batch 1 Landed

- `src/worker/s3_worker.cpp`
  - added stable `lt2_read_miss_v1` tracing for the single bench file path prefix `/tachyon/h6b2_single_bench_`
  - traced `dispatcher_pop -> submit_result -> pool_dequeue -> handler_start -> HeadObject(if needed) -> GetObject -> READY/rollback`
  - exported new `bench_q3_v1` mechanism fields:
    - `read_miss_pool_pending`
    - `read_miss_pool_inflight`
    - `read_miss_pool_pending_peak`
    - `read_miss_pool_inflight_peak`
    - `dispatcher_fsync_wait_pending_ms_max`
    - `dispatcher_fsync_total_ms_max`
    - `dispatcher_file_close_wait_pending_ms_max`
    - `dispatcher_file_close_total_ms_max`
    - `dispatcher_eviction_pressure_ms_max`
- `tests/scripts/run_h6b2_10h_window.sh`
  - wired the new mechanism fields into `mechanism_timeseries.csv`
  - wired them into `decision.out`, `status.env`, and summary strings

### Batch 2 Minimal Behavior Fix Landed

- `maybe_run_adaptive_eviction()` now computes `foreground_quiet` from the previous foreground-busy timestamp before marking the current tick busy.
- `emergency_finalize_active_mpu_files()` is now allowed to run with `allow_pending_mpu_work=1` only when the bounded pressure finalize scan is already armed.
- No timeout was increased.
- No CRC32, dirty-page, missing-part, or finalize integrity contract was relaxed.

### Validation: `lt2_batch12_probe_120s`

Artifacts:

- `.tachyon-validation/longtests/lt2_batch12_probe_120s/matrix_summary.tsv`
- `.tachyon-validation/longtests/lt2_batch12_probe_120s/runs/lt2_batch12_probe_120s_gt_shm_read50_write50/decision.out`
- `.tachyon-validation/longtests/lt2_batch12_probe_120s/runs/lt2_batch12_probe_120s_gt_shm_read50_write50/single_session_worker.log`

Observed:

- build passed for:
  - `tachyon_worker`
  - `tachyon_shim`
  - `thesis_io_workload`
  - `tachyon_recover`
- `<SHM` passed.
- `>SHM` did **not** reproduce the old app-side timeout shape:
  - no `event=timeout phase=wait_page_ready`
  - no `benchmark: Connection timed out`
- the new tracing and mechanism fields did land in the worker log and result artifacts.
- but the run still did **not** satisfy the credible LT2 pass bar:
  - `single_session_bench` returned `RC=2`
  - bench log ended with `benchmark: Success`
  - no final `RESULT ... termination_reason=duration_limit` line was captured
  - outer recommendation therefore became `INSUFFICIENT_EVIDENCE`

Interpretation:

- this run is evidence that the old timeout was **not** hit on this direct 120s replay.
- it is **not** enough to declare LT2 fixed, because the result artifact is still incomplete.

### Follow-up Fix: Runtime Guard CSV Tail Pollution

The new mechanism columns exposed a shell-side bug:

- `runtime_guard` parsed `mechanism_timeseries.csv` with positional `IFS=, read ...`
- after tail-appending new columns, the old last variable swallowed the entire CSV suffix
- symptom in the first 120s probe:
  - `runtime_guard_last_emergency_finalize_total_delta=0,0,0,1,1,102,6848,0,4133,173`

Fix applied:

- switched the runtime-guard mechanism parse to array indexing by fixed column number for the original fields
- this makes future tail-appended mechanism columns safe

### Smoke Check: `lt2_batch12_smoke_20s`

Artifacts:

- `.tachyon-validation/longtests/lt2_batch12_smoke_20s/runs/lt2_batch12_smoke_20s_gt_shm_read50_write50/decision.out`
- `.tachyon-validation/longtests/lt2_batch12_smoke_20s/runs/lt2_batch12_smoke_20s_gt_shm_read50_write50/mechanism_timeseries.csv`

Observed:

- `runtime_guard_last_emergency_finalize_total_delta=0` is now clean again
- new mechanism fields still export correctly
- `lt2_read_miss_v1` traces are present
- this was only a short artifact-integrity smoke run, not an LT2 fix claim

### Run: `lt2_preclean_gate_120s`

Artifacts:

- `.tachyon-validation/longtests/lt2_preclean_gate_120s/historical_gate_summary.tsv`
- `.tachyon-validation/longtests/lt2_preclean_gate_120s/runs/lt2_preclean_gate_120s_gt_shm_read50_write50/round_1_single_session_bench.log`
- `.tachyon-validation/longtests/lt2_preclean_gate_120s/runs/lt2_preclean_gate_120s_gt_shm_read50_write50/single_session_worker.log`

Observed:

- `<SHM` passed.
- `>SHM` failed.
- `range_get_requests=1586`
- `event_read_miss_total=1395`
- app still hit `benchmark: Connection timed out`

Interpretation:

- A runtime preclean attempt reintroduced a read-miss/range-get storm.
- This direction is regressive and must not be merged.

### Run: `lt2_file_close_reclaim_120s`

Artifacts:

- `.tachyon-validation/longtests/lt2_file_close_reclaim_120s/historical_gate_summary.tsv`
- `.tachyon-validation/longtests/lt2_file_close_reclaim_120s/matrix_runner.stdout.log`
- `.tachyon-validation/longtests/lt2_file_close_reclaim_120s/runs/lt2_file_close_reclaim_120s_gt_shm_read50_write50/round_1_single_session_bench.log`
- `.tachyon-validation/longtests/lt2_file_close_reclaim_120s/runs/lt2_file_close_reclaim_120s_gt_shm_read50_write50/single_session_worker.log`

Observed:

- `<SHM` passed.
- `>SHM` still failed.
- no `wait_page_ready timeout`
- `range_get_requests=0`
- `event_read_miss_total=0`
- no `EMERGENCY_FINALIZE`
- worker reclaimed uploaded clean pages during `FILE_CLOSE` finalize:
  - `reclaimed_pages=88 pool_free_pages=127`
  - later total reclaimed during finalize: `216`
- shim still logged:
  - `event=enter_throttled used_pages=216`
  - `event=timeout used_pages=216`
  - `benchmark: Connection timed out`

Interpretation:

- `FILE_CLOSE` reclaim is useful and non-regressive.
- It is still too late: the shim can already be throttled before close-time reclaim saves the pool.

### Run: `lt2_pressure_finalize_120s`

Artifacts:

- `.tachyon-validation/longtests/lt2_pressure_finalize_120s/historical_gate_summary.tsv`
- `.tachyon-validation/longtests/lt2_pressure_finalize_120s/matrix_runner.stdout.log`
- `.tachyon-validation/longtests/lt2_pressure_finalize_120s/runs/lt2_pressure_finalize_120s_gt_shm_read50_write50/round_1_single_session_bench.log`
- `.tachyon-validation/longtests/lt2_pressure_finalize_120s/runs/lt2_pressure_finalize_120s_gt_shm_read50_write50/single_session_worker.log`

Observed:

- round 1 still failed with `BACKPRESSURE_TIMEOUT`
- still no old `wait_page_ready timeout`
- still no `range_get_requests` or `event_read_miss_total` regression
- `emergency_finalize_total=0`
- no `Backpressure throttle rescue allowing bounded finalize`
- worker hit `pool_free_pages=39`, while shim entered `THROTTLED` at `used_pages=216`

Interpretation:

- The new rescue path did not actually arm.
- Root cause of this failed attempt is a threshold mismatch:
  - shim throttles at `free_pages=39`
  - worker still early-returned above its `15%` eviction trigger (`255 * 15% = 38.25`)
- So the worker never reached the new finalize logic before the shim timeout started.

Follow-up constraint from parallel review:

- It is reasonable to relax the `dispatch contended` fairness gate under `THROTTLED + no demand read-miss`.
- It is not yet justified to broadly relax the same-file `mpu pending/inflight` exclusion without stronger evidence.

### Run: `lt2_pressure_finalize_120s_v3`

Artifacts:

- `.tachyon-validation/longtests/lt2_pressure_finalize_120s_v3/matrix_runner.stdout.log`
- `.tachyon-validation/longtests/lt2_pressure_finalize_120s_v3/runs/lt2_pressure_finalize_120s_v3_gt_shm_read50_write50/round_summary.log`
- `.tachyon-validation/longtests/lt2_pressure_finalize_120s_v3/runs/lt2_pressure_finalize_120s_v3_gt_shm_read50_write50/round_1_single_session_bench.log`
- `.tachyon-validation/longtests/lt2_pressure_finalize_120s_v3/runs/lt2_pressure_finalize_120s_v3_gt_shm_read50_write50/single_session_worker.log`

Observed:

- `<SHM` passed.
- `>SHM` round 1 still failed with `BACKPRESSURE_TIMEOUT`.
- the old `wait_page_ready timeout` shape still did not reproduce.
- `EMERGENCY_FINALIZE` did fire on `>SHM`:
  - `emergency_finalize_total=2`
  - worker reclaimed `50` pages after emergency finalize
  - worker notified shim open at `used_pages=166`
- the rescue was not sufficient:
  - bench still ended with `benchmark: Connection timed out`
  - bench log shows repeated `enter_throttled/wakeup` cycles before the final timeout
- read-miss/range-get churn remained materially present:
  - `event_read_miss_total=275`
  - `range_get_requests=365`
  - `max_write_amplification=27.921053`
- the last successful emergency finalize itself was expensive:
  - `materialize_missing_ms=8563`
  - `missing_parts=132`
  - `upload_part_requests=164`
  - `write_amplification=6.089623`
- immediately after reopen, background MPU scheduling resumed and pool occupancy climbed again:
  - reopen at `pool_free_pages=88`
  - later the pool fell back to `pool_free_pages=39`
  - another `EMERGENCY_FLUSH` reclaimed `50` pages, but the bench had already timed out

Interpretation:

- The current branch is no longer failing because rescue never arms.
- It is now failing because rescue arms too late and is too expensive once armed.
- Emergency finalize currently needs to materialize too many missing parts, so it behaves like a last-ditch upload amplifier instead of a cheap pre-throttle relief path.
- The system also re-enters pressure too quickly after reopen, which means the post-rescue scheduling policy is still too aggressive for this lane.

### Run: `lt2_prethrottle_gate_120s_r1`

Artifacts:

- `.tachyon-validation/longtests/lt2_prethrottle_gate_120s_r1/matrix_runner.stdout.log`
- `.tachyon-validation/longtests/lt2_prethrottle_gate_120s_r1/runs/lt2_prethrottle_gate_120s_r1_gt_shm_read50_write50/round_summary.log`
- `.tachyon-validation/longtests/lt2_prethrottle_gate_120s_r1/runs/lt2_prethrottle_gate_120s_r1_gt_shm_read50_write50/round_1_single_session_bench.log`
- `.tachyon-validation/longtests/lt2_prethrottle_gate_120s_r1/runs/lt2_prethrottle_gate_120s_r1_gt_shm_read50_write50/single_session_worker.log`

Observed:

- `<SHM` passed with final `termination_reason=duration_limit`.
- `>SHM` round 1 still failed with `BACKPRESSURE_TIMEOUT`.
- bench still ended with:
  - `event=timeout used_pages=216`
  - `benchmark: Connection timed out`
- old `event=timeout phase=wait_page_ready` still did not reproduce.
- the pre-throttle patch did move maintenance earlier:
  - worker entered the new pressure window at `free_pages=86..88`
  - worker triggered `EMERGENCY_FINALIZE` at `free_pages=87`
  - finalize still had `missing_parts=128`
- but the patch was regressive overall because it opened too much maintenance in the OPEN pressure window:
  - `max_event_read_miss_total=912`
  - `max_range_get_requests=1132`
  - `max_upload_part_requests=288`
  - `max_write_amplification=59.538462`
  - `max_emergency_finalize_total=1`
  - repeated `EMERGENCY_FLUSH` in the pressure window, eventually reaching `emergency_flush_total=97`
- the worker still ended up stuck at the same hard floor:
  - `min_free_pages=39`
  - repeated `Throttled gate persisted; no safe finalize candidate yet`

Interpretation:

- The direction "start looking earlier than the old 15% trigger" was correct.
- The implementation "allow pre-throttle emergency flush in the whole pressure window" was wrong.
- In this lane, pre-throttle `EMERGENCY_FLUSH` spam amplifies upload traffic and read-miss churn much faster than it relieves pressure.
- Therefore this variant must not be kept as-is.

### Run: `lt2_prethrottle_finalize_only_120s_r1`

Artifacts:

- `.tachyon-validation/longtests/lt2_prethrottle_finalize_only_120s_r1/matrix_runner.stdout.log`
- `.tachyon-validation/longtests/lt2_prethrottle_finalize_only_120s_r1/runs/lt2_prethrottle_finalize_only_120s_r1_gt_shm_read50_write50/round_summary.log`
- `.tachyon-validation/longtests/lt2_prethrottle_finalize_only_120s_r1/runs/lt2_prethrottle_finalize_only_120s_r1_gt_shm_read50_write50/round_1_single_session_bench.log`
- `.tachyon-validation/longtests/lt2_prethrottle_finalize_only_120s_r1/runs/lt2_prethrottle_finalize_only_120s_r1_gt_shm_read50_write50/single_session_worker.log`

Observed:

- `<SHM` passed with final `termination_reason=duration_limit`.
- `>SHM` round 1 failed with `LOCK_TIMEOUT`.
- the old failure shape returned:
  - `event=timeout phase=wait_page_ready`
  - `page_state=FETCHING`
  - `benchmark: Connection timed out`
- this variant materially reduced the worst churn from `lt2_prethrottle_gate_120s_r1`, but did not remove the disease:
  - `max_emergency_flush_total=2`
  - `max_emergency_finalize_total=12`
  - `max_event_read_miss_total=130`
  - `max_range_get_requests=169`
  - `max_upload_part_requests=197`
  - `max_write_amplification=12.475806`
- pre-throttle finalize scanning still spent long stretches blocked on candidate safety:
  - repeated `Pre-throttle pressure window persisted; no safe finalize candidate yet`
  - most of those lines carried `demand_read_miss_active=1`
- when a finalize candidate finally became eligible, it was still expensive:
  - `free_pages=78`
  - `missing_parts=163`
  - `materialize_missing_ms=8380`
  - `upload_part_requests=195`
  - `write_amplification=6.964286`
- the bench had already entered repeated throttled/read-miss wait cycles before that finalize completed.

Interpretation:

- Removing pre-throttle flush spam was the right correction.
- But "earlier finalize scan only" is still insufficient, because demand read-miss activity can keep the worker in a long "no safe finalize candidate yet" loop while pool pressure keeps rising.
- Once finalize finally runs, it is still too expensive to guarantee a sustained recovery window for read-miss progress.
- Therefore the next fix must target why `demand_read_miss_active` keeps blocking cheap reclaim/finalize candidates in the pre-throttle window, rather than simply moving the same late finalize a few pages earlier.

## Code State On This Branch

Kept for now:

- `FILE_CLOSE` finalize timing logs
- `FILE_CLOSE` close timing logs
- `reclaim_uploaded_clean_pages_for_file_close(...)`
- `H6B2_WORKER_BIN` / `H6B2_WORKER_PKILL_PATTERN` override path in `tests/scripts/run_h6b2_10h_window.sh`
- gdb helper scripts:
  - `tests/scripts/run_worker_gdb_wrapper.sh`
  - `tests/scripts/lt2_worker_trace.gdb`

Current experimental patch on top of the previous branch state:

- In the worker `flush_pool` background handler, defer same-file `BACKGROUND` upload attempts while:
  - the file already has demand read-miss work in `read_miss_pool`
  - and the pool is already inside the adaptive pressure window (`free_pages < target_free_pages`)
- Intent:
  - stop immediately refilling MPU/upload pressure on the same file while demand read-miss is trying to drain
  - preserve the existing finalize safety gate
  - avoid returning to pre-throttle `EMERGENCY_FLUSH` spam

Do not keep / do not retry blindly:

- generic runtime `adaptive_preclean` in `maybe_run_adaptive_eviction()`
- any reclaim that causes read-miss/range-get storms during steady-state runtime
- any reclaim of resident pages that are only covered by active MPU uploaded parts before `CompleteMultipartUpload`

## Current Patch Under Validation

Patch intent:

1. Move worker pressure maintenance earlier, from the old `15% free` deep-pressure gate to the existing `target_free_pages` pressure window.
2. In that pre-throttle window, do not re-enable generic runtime clean reclaim, because prior evidence showed that direction can recreate read-miss/range-get storms.
3. Make the code path match its own log message: once the worker decides contention pressure is severe enough to allow bounded maintenance, finalize scanning should no longer be blocked just because the ring still has events.
4. After `lt2_prethrottle_gate_120s_r1`, further narrow the pressure-window policy:
   - keep earlier finalize scanning
   - but skip `EMERGENCY_FLUSH` and emergency clean fallback while the gate is still OPEN
   - reserve those more destructive actions for actual `THROTTLED` / deeper-pressure phases

Concrete branch changes:

- `maybe_run_adaptive_eviction()` now enters maintenance whenever `free_pages < target_free_pages`, not only when free ratio has already dropped below the old deep-pressure trigger.
- runtime clean reclaim still stays off in the pre-throttle window; it is limited to the old deeper-pressure path.
- pre-throttle pressure now explicitly prefers finalize scan over runtime clean reclaim.
- bounded finalize scan is now allowed across the whole pressure window, instead of only the narrow `THROTTLED + no demand read-miss` case.
- pre-throttle OPEN pressure now skips `EMERGENCY_FLUSH`; if there is no safe finalize candidate yet, it records that fact and waits instead of uploading more parts immediately.
- new mainline safety correction:
  - disable reclaim of active-MPU uploaded-clean resident pages before MPU completion, because `READ_MISS` still rehydrates from the base object only

Expected validation signal if this patch helps:

- first `>SHM` pressure episode should trigger worker maintenance before the bench has already burned most of its 30s backpressure wait budget
- `EMERGENCY_FINALIZE` should happen earlier, with materially smaller `missing_parts`
- fewer long stretches of `Throttled gate persisted; no safe finalize candidate yet`
- if the old failure still happens, the next question is whether candidate safety filters (`read_miss_pool` / `mpu_part_pool` / pinned pages) are now the dominant blocker

Local verification before rerun:

- rebuilt: `tachyon_worker`, `tachyon_shim`, `thesis_io_workload`, `tachyon_recover`
- tests passed: `test_alloc`, `test_shm`

## Root-Cause Hypothesis In Progress

The pool reaches a state where read-miss progress and MPU residency fight over the same resident budget before `FILE_CLOSE` reclaim can run, and the current rescue paths still do not create a cheap enough recovery window soon enough.

Suspected mechanism:

1. dirty or in-flight MPU pressure drives resident pool usage up
2. active MPU residency rules suppress ordinary clean-page eviction
3. shim enters throttled state at high occupancy
4. the worker then spends too long in `no safe finalize candidate yet`, usually with `demand_read_miss_active=1`
5. read-miss pages stay in `FETCHING` long enough for the shim's absolute wait deadline to expire
6. when finalize finally runs, it materializes many missing parts and amplifies upload cost
7. once reopened, background scheduling can quickly refill the pool and re-enter pressure

This means the next fix must reduce or isolate pre-throttle occupancy while read-miss is active, without reviving app-visible read-miss churn, and without relying on a very expensive late finalize.

Current stronger hypothesis after `lt2_bench_fail_probe_20s`:

- the branch also carries a correctness bug, not just a liveness/pressure bug
- specifically, pages fully covered by active MPU uploaded parts can be reclaimed before the MPU is completed
- a later `READ_MISS` for those pages goes through `GetObject(key, range)` and therefore reloads the older base object contents
- that produces session-visible stale data and explains the observed `mixed_read_data_mismatch` after worker already logged `READY`

## Guardrails

1. Do not claim LT2 fixed without rerunning the historical lane and meeting the minimum credible pass bar.
2. Do not merge runtime reclaim changes that increase `range_get_requests` or `event_read_miss_total`.
3. Do not touch `TASK.md`.
4. Keep main worktree user changes untouched; all code work stays inside repo-local `.worktrees/`.

## Debugger Status

- `gdb` is usable in this environment for `tachyon_worker`.
- Default `build/` status:
  - `gdb -q -batch -ex 'file ./build/src/tachyon_worker' -ex 'start' -ex 'bt'` reaches `main`
  - symbol-level breakpoints resolve for:
    - `handle_read_miss(...)`
    - `maybe_run_adaptive_eviction(...)`
    - `emergency_finalize_active_mpu_files(...)`
  - limitation:
    - the default worker binary does **not** carry source line info
    - `gdb` can do function/address-level debugging there, but not smooth source-level stepping/listing
  - build evidence:
    - `build/CMakeCache.txt` has empty `CMAKE_BUILD_TYPE`
    - `build/src/CMakeFiles/tachyon_worker.dir/flags.make` compiles with `-std=gnu++20 -Wall -Wextra -Wpedantic -Werror` and no `-g`
- Dedicated debugable worker:
  - older `build-gdb/` was only `RelWithDebInfo`, so it was not reliable enough for source-line LT2 tracing
  - current LT2 debug build is `build-lt2-gdb-debug/` with `-DCMAKE_BUILD_TYPE=Debug`
  - built `build-lt2-gdb-debug/src/tachyon_worker`
  - `gdb -q -batch -ex 'file ./build-lt2-gdb-debug/src/tachyon_worker' -ex 'start' -ex 'bt'` stops at:
    - `main () at src/worker/s3_worker.cpp:6442`
  - `info line` now resolves exact source lines for:
    - `handle_read_miss` on the current source file
    - `maybe_run_adaptive_eviction` on the current source file
- Practical consequence:
  - `gdb` is not the blocker
  - for LT2, use `build-lt2-gdb-debug/src/tachyon_worker` if we want source-level stepping around read-miss / pressure / finalize interaction

### GDB LT2 Harness

- Prepared LT2-specific debugger entrypoints in the active worktree:
  - `tests/scripts/run_worker_under_gdb.sh`
  - `tests/scripts/lt2_worker_trace.gdb`
- `run_h6b2_10h_window.sh` on this worktree already carries a local `H6B2_WORKER_BIN` override path, so LT2 can launch a wrapper instead of the default worker binary.
- The gdb command file is currently aimed at:
  - pressure-window contention logging around `maybe_run_adaptive_eviction()`
  - finalize-candidate skip logging around the read-miss guard in `emergency_finalize_active_mpu_files()`
  - `handle_read_miss()` entry into `GetObject` and successful `READY` transition after the fetch
- Corrected the gdb trace harness after line-drift:
  - `EMERGENCY_FINALIZE` begin trace now breaks at `src/worker/s3_worker.cpp:5437`
  - read-miss success trace now breaks at `src/worker/s3_worker.cpp:6142`
  - removed an invalid error-path breakpoint that optimized into a different function
  - switched runtime filters from `break ... if local_var` to unconditional breakpoints with `commands`-time `if`, because local-variable conditions were rejected while sourcing the script

### Current GDB Execution Status

- `gdb` inferior execution is now working in this environment.
- Minimal smoke evidence:
  - `gdb -q -batch -ex 'file /Users/ender/Workspace/Tachyon/.worktrees/fix-lt2-prethrottle/build-lt2-gdb-debug/src/tachyon_worker' -ex 'start' -ex 'bt'`
  - stopped successfully at `main () at .../src/worker/s3_worker.cpp:6442`
- This repository is wired for LT2 worker-under-gdb runs:
  - `tests/scripts/run_h6b2_10h_window.sh` accepts `H6B2_WORKER_BIN`
  - `tests/scripts/run_h6b2_10h_window.sh` accepts `H6B2_WORKER_PKILL_PATTERN`
  - `tests/scripts/run_worker_under_gdb.sh` launches the worker under `gdb`
  - the GDB command file lives in the dedicated script-owner worktree:
    - `/Users/ender/Workspace/Tachyon/.worktrees/fix-lt2-gdb-trace-debug-20260316/tests/scripts/lt2_worker_trace.gdb`
- The current blocker is no longer `ptrace`.
- The real remaining GDB limitation is trace selectivity:
  - current script cleanly emits `read_miss_dequeue`
  - it still misses the most useful `submit/handle_read_miss/finalize` tags
  - so the next iteration must recalibrate those breakpoints instead of treating the debugger environment as broken

## Next Questions

1. Do we want to keep all LT2-specific instrumentation, or trim any now-redundant debug-only observability before merge?
2. Should the historical gate wrapper be promoted into regular regression coverage for this branch family, since it now cleanly detects the original failure shape?
3. Is there still a worthwhile follow-up optimization to reduce read-miss volume and tail latency under `>SHM`, even though correctness and gate liveness are now restored?

## Validation Notes After Background-Flush Deferral Patch

### Run: `lt2_bg_defer_120s_r1`

Artifacts:

- `.tachyon-validation/longtests/lt2_bg_defer_120s_r1/status.env`
- `.tachyon-validation/longtests/lt2_bg_defer_120s_r1/report.md`
- `.tachyon-validation/longtests/lt2_bg_defer_120s_r1/backend_s3_cleanup_pre.json`

Observed:

- This run did **not** reach LT2 execution.
- The runner stopped in pre-cleanup with `BLOCKED_ENV`.
- Concrete blocker:
  - `aws command failed rc=255`
  - `Could not connect to the endpoint URL: "http://host.orb.internal:9000/..."`
- Additional probe in the current execution environment also failed for `http://127.0.0.1:9000/`.

Interpretation:

- This result says nothing about whether the background-flush deferral patch helps LT2.
- The current environment cannot currently reach the configured S3-compatible endpoint, so any LT2 result here would be an environment false negative.
- Do not attribute `lt2_bg_defer_120s_r1` to LT2 logic; it is purely `BLOCKED_ENV`.
3. Which resident pages at `used_pages=216` are actually blocking forward progress after part-aware eviction is in place?
4. Can shim backpressure be released earlier when worker proves reclaimable uploaded-clean capacity exists?
