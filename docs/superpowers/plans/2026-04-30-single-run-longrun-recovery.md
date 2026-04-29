# Single-Run Longrun Recovery Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build auditable support for one continuous high-pressure H6B2 run that injects a worker fault, recovers in the same run, continues workload, and emits the data needed for the longrun steady-state/recovery figure.

**Architecture:** `tests/scripts/run_h6b2_10h_window.sh` remains the single source of truth for the experiment and emits timestamped throughput, recovery timeline, event, pressure, and decision artifacts from the same run directory. `tests/benchmarks/build_paper_supplement_bundle.py` only renders F26 when an explicit run directory satisfies the same-run evidence contract; it never discovers or stitches longrun recovery evidence implicitly.

**Tech Stack:** Bash orchestration, `tachyon_recover recover-orphans`, Python standard-library CSV/JSON parsing, SVG generation in the existing supplement builder.

---

## File Structure

- Modify `tests/benchmarks/test_build_paper_supplement_bundle.py`: add focused unit tests for explicit run-dir resolution, missing-evidence diagnostics, valid same-run export, and SVG rendering.
- Modify `tests/benchmarks/build_paper_supplement_bundle.py`: add F26 single-run longrun recovery validation, CSV exports, SVG renderer, CLI/env run-dir plumbing, data indexes, and provenance rows.
- Modify `tests/scripts/run_h6b2_10h_window.sh`: add `H6B2_LONGRUN_RECOVERY_ENABLE=1`, timestamped `bench_timeseries.csv`, `fault_recovery_timeline.csv`, `fault_recovery_events.jsonl`, owner takeover/recover/restart state, pressure evidence windows, and decision fields.
- Do not commit existing untracked `dist/` build artifacts.

## Task 1: Builder Contract Tests

**Files:**
- Modify: `tests/benchmarks/test_build_paper_supplement_bundle.py`

- [ ] **Step 1: Add F26 fixture helpers**

Add local helpers that write one synthetic longrun recovery run under a temporary directory. The fixture must include `decision.out`, `bench_timeseries.csv`, `pool_timeseries.csv`, `mechanism_timeseries.csv`, and `fault_recovery_timeline.csv`.

```python
def write_single_run_recovery_fixture(root: pathlib.Path, *, valid: bool = True) -> pathlib.Path:
    run_dir = root / "h6b2_single_run_recovery"
    run_dir.mkdir(parents=True)
    target_sec = "43200" if valid else "120"
    (run_dir / "decision.out").write_text(
        "\n".join(
            [
                "H6B2_RUN_ID=h6b2_fixture",
                "H6B2_START_UTC=2026-04-30T00:00:00Z",
                f"H6B2_TARGET_SEC={target_sec}",
                "H6B2_WINDOW_OK=1",
                "H6B2_FAULT_INJECT_AT_SEC=21600",
                "H6B2_LONGRUN_RECOVERY_ENABLED=1",
                "H6B2_SINGLE_RUN_RECOVERY_EVIDENCE_OK=1",
                "H6B2_FAULT_RECOVERY_DURATION_SEC=8.5",
                "H6B2_FAULT_RECOVERY_TAKEOVER_WAIT_SEC=5.0",
                "H6B2_FAULT_RECOVERY_OWNER_SESSION_BEFORE=101",
                "H6B2_FAULT_RECOVERY_OWNER_SESSION_AFTER=102",
                "H6B2_POST_RECOVERY_ROUNDS=3",
                "H6B2_PRESSURE_EVIDENCE_BEFORE_FAULT_OK=1",
                "H6B2_PRESSURE_EVIDENCE_AFTER_RECOVERY_OK=1",
                "H6B2_PRESSURE_EVIDENCE_WINDOW_SEC=600",
                "H6B2_PRESSURE_EVIDENCE_SUMMARY=before_dirty=3;after_dirty=2",
                "",
            ]
        ),
        encoding="utf-8",
    )
    (run_dir / "bench_timeseries.csv").write_text(
        "run_id,round,sample_epoch,sample_utc,elapsed_sec,elapsed_hours,workload,read_mbps,write_mbps,read_iops,write_iops,throughput_mib_per_s,elapsed_seconds,source_log\n"
        "h6b2_fixture,1,1777507200,2026-04-30T00:00:00Z,0,0.0,mixed,1,9,1,9,10,1,round_1.log\n"
        "h6b2_fixture,2,1777528800,2026-04-30T06:00:00Z,21600,6.0,mixed,2,8,2,8,10,1,round_2.log\n"
        "h6b2_fixture,3,1777550400,2026-04-30T12:00:00Z,43200,12.0,mixed,3,7,3,7,10,1,round_3.log\n",
        encoding="utf-8",
    )
    (run_dir / "pool_timeseries.csv").write_text(
        "sample_epoch,sample_utc,sample_rc,shm_name,state,state_code,ring_has_data,total_pages,used_pages,free_pages,dirty_pages,pinned_pages,dirty_orphan_files,backpressure_gate_state,backpressure_gate_state_code,backpressure_high_pages,backpressure_low_pages,sample_error,abnormal_state,anomaly\n"
        "1777507200,2026-04-30T00:00:00Z,0,tachyon,READY,2,1,100,10,90,3,1,0,OPEN,0,80,40,0,0,none\n"
        "1777550400,2026-04-30T12:00:00Z,0,tachyon,READY,2,1,100,8,92,2,1,0,OPEN,0,80,40,0,0,none\n",
        encoding="utf-8",
    )
    (run_dir / "mechanism_timeseries.csv").write_text(
        "round,sample_epoch,sample_utc,source,event_read_miss_total,range_get_requests,range_get_bytes,range_get_avg_bytes,mpu_queue_depth_samples,mpu_queue_depth_sum,mpu_queue_depth_peak,backpressure_gate_state,file_pending_remote_commit_pages,file_pinned_pages,mpu_queue_pending,mpu_queue_inflight,mpu_queue_pending_peak,mpu_queue_inflight_peak,mpu_queue_depth_nonzero_samples,mpu_queue_depth_ge_2_samples,mpu_queue_depth_ge_4_samples,backpressure_high_pages,backpressure_low_pages,backpressure_notify_open_total,backpressure_enter_throttled_total,backpressure_exit_throttled_total,backpressure_wait_wakeup_total,backpressure_wait_timeout_total,event_write_total,event_fsync_total,event_close_total,upload_part_requests,write_amplification,emergency_finalize_total,read_miss_pool_pending,read_miss_pool_inflight,read_miss_pool_pending_peak,read_miss_pool_inflight_peak,dispatcher_fsync_wait_pending_ms_max,dispatcher_fsync_total_ms_max,dispatcher_file_close_wait_pending_ms_max,dispatcher_file_close_total_ms_max,dispatcher_eviction_pressure_ms_max,reason_tag,dirty_write_amplification,remote_closeout_queue_observed,remote_closeout_queue_pending,remote_closeout_queue_inflight,remote_closeout_queue_pending_peak,remote_closeout_queue_inflight_peak,remote_closeout_queue_depth_samples,remote_closeout_queue_depth_sum,remote_closeout_queue_depth_nonzero_samples,remote_closeout_queue_depth_ge_2_samples,remote_closeout_queue_depth_ge_4_samples,remote_closeout_queue_depth_peak\n"
        "1,1777528800,2026-04-30T06:00:00Z,fixture,1,1,4096,4096,1,1,1,OPEN,1,1,1,0,1,0,1,0,0,80,40,0,1,1,0,0,1,1,1,1,1.0,0,0,0,0,0,0,0,0,0,0,fixture,1.0,1,1,0,1,0,1,1,1,0,0,1\n",
        encoding="utf-8",
    )
    (run_dir / "fault_recovery_timeline.csv").write_text(
        "run_id,event,phase,event_epoch,event_utc,elapsed_sec,duration_since_prev_sec,recovery_elapsed_sec,worker_pid,owner_session,detail\n"
        "h6b2_fixture,fault_inject_start,fault,1777528800,2026-04-30T06:00:00Z,21600,,0,123,101,kill_worker\n"
        "h6b2_fixture,recover_done,recover,1777528808,2026-04-30T06:00:08Z,21608,8,8,123,101,recover-orphans\n"
        "h6b2_fixture,worker_ready_after_recovery,restart,1777528810,2026-04-30T06:00:10Z,21610,2,10,456,102,READY\n",
        encoding="utf-8",
    )
    return run_dir
```

- [ ] **Step 2: Add RED tests**

Add tests named:

- `test_single_run_recovery_dir_requires_explicit_source`
- `test_single_run_recovery_missing_evidence_writes_diagnostic_without_svg`
- `test_single_run_recovery_valid_fixture_exports_csv_and_svg`
- `test_parse_args_accepts_single_run_recovery_dir`

Expected assertions:

- no CLI arg and no `H6B2_LONGRUN_RECOVERY_RUN_DIR` resolves to `None`;
- invalid fixture writes `data/F26_single_run_longrun_recovery_missing.csv` and does not create `figures/f26_single_run_longrun_recovery.svg`;
- valid fixture writes `data/F26_single_run_longrun_recovery.csv`, `data/F26_single_run_longrun_recovery_timeline.csv`, and `figures/f26_single_run_longrun_recovery.svg`;
- rendered SVG contains `12 小时`, `故障注入`, and `恢复`.

- [ ] **Step 3: Run RED**

Run:

```bash
python3 -m unittest tests.benchmarks.test_build_paper_supplement_bundle.PaperSupplementBundleFigureTest.test_single_run_recovery_dir_requires_explicit_source tests.benchmarks.test_build_paper_supplement_bundle.PaperSupplementBundleFigureTest.test_single_run_recovery_missing_evidence_writes_diagnostic_without_svg tests.benchmarks.test_build_paper_supplement_bundle.PaperSupplementBundleFigureTest.test_single_run_recovery_valid_fixture_exports_csv_and_svg tests.benchmarks.test_build_paper_supplement_bundle.PaperSupplementBundleFigureTest.test_parse_args_accepts_single_run_recovery_dir
```

Expected: FAIL because the builder functions and CLI argument do not exist yet.

## Task 2: Builder Implementation

**Files:**
- Modify: `tests/benchmarks/build_paper_supplement_bundle.py`
- Modify: `tests/benchmarks/test_build_paper_supplement_bundle.py`

- [ ] **Step 1: Implement decision parsing and explicit source resolution**

Add helpers:

- `read_key_value_file(path: pathlib.Path) -> Dict[str, str]`
- `resolve_single_run_longrun_recovery_dir(cli_value: Optional[pathlib.Path]) -> Optional[pathlib.Path]`

Resolution order: CLI arg first, then `H6B2_LONGRUN_RECOVERY_RUN_DIR`, else `None`.

- [ ] **Step 2: Implement evidence validation**

Add `validate_single_run_longrun_recovery_dir(run_dir: pathlib.Path, *, allow_smoke: bool = False) -> Tuple[bool, List[str], Dict[str, str]]`.

The validator must require:

- all required files in the same `run_dir`;
- `H6B2_SINGLE_RUN_RECOVERY_EVIDENCE_OK=1`;
- `H6B2_LONGRUN_RECOVERY_ENABLED=1`;
- `H6B2_WINDOW_OK=1`;
- `H6B2_TARGET_SEC >= 43200`, unless `allow_smoke=True`;
- `H6B2_FAULT_INJECT_AT_SEC=21600`, unless `allow_smoke=True`;
- both pressure evidence fields equal `1`;
- owner session fields are present and differ.

- [ ] **Step 3: Implement CSV export and SVG render**

Add `generate_f26_single_run_longrun_recovery(output_dir, run_dir, *, allow_smoke=False, write_auxiliary_figures=True) -> List[str]`.

It must:

- on invalid evidence, write `data/F26_single_run_longrun_recovery_missing.csv` with `run_dir,reason` rows and remove any stale F26 SVG;
- on valid evidence, copy normalized throughput rows into `data/F26_single_run_longrun_recovery.csv`;
- copy timeline rows into `data/F26_single_run_longrun_recovery_timeline.csv`;
- render `figures/f26_single_run_longrun_recovery.svg` only when `write_auxiliary_figures=True`;
- return the SVG relative path only when it wrote the SVG.

- [ ] **Step 4: Wire CLI/main/indexes/provenance**

Add parser option:

```python
parser.add_argument(
    "--single-run-longrun-recovery-dir",
    type=pathlib.Path,
    default=None,
    help="Explicit H6B2 run dir for F26 single-run longrun recovery evidence.",
)
```

In `main()`, resolve the dir and call `generate_f26_single_run_longrun_recovery`. Include returned data/source entries in `runtime_context` or the data index so the run dir is auditable.

- [ ] **Step 5: Run GREEN tests**

Run the four tests from Task 1 again. Expected: PASS.

- [ ] **Step 6: Run focused builder regression**

Run:

```bash
python3 -m unittest tests.benchmarks.test_build_paper_supplement_bundle.PaperSupplementBundleFigureTest
```

Expected: PASS.

- [ ] **Step 7: Commit builder batch**

```bash
git add tests/benchmarks/build_paper_supplement_bundle.py tests/benchmarks/test_build_paper_supplement_bundle.py
git commit -m "feat: gate F26 on explicit single-run recovery evidence"
```

## Task 3: H6B2 Contract Tests

**Files:**
- Modify: `tests/scripts/run_h6b2_10h_window.sh`

- [ ] **Step 1: Run syntax baseline**

Run:

```bash
bash -n tests/scripts/run_h6b2_10h_window.sh
```

Expected: PASS before edits.

- [ ] **Step 2: Add minimal shell-test mode hooks only if needed**

If the real script cannot be smoke-tested in the current environment, add no-op test seams guarded by `H6B2_TEST_FAKE_*` variables. These hooks must never run by default and must be documented in comments near the guarded branch.

- [ ] **Step 3: Add RED smoke command for new environment validation**

Run the shortest feasible script invocation with `H6B2_LONGRUN_RECOVERY_ENABLE=1`, small target, and fake hooks if necessary. Expected before implementation: fail on unsupported or missing longrun recovery fields.

## Task 4: H6B2 Longrun Recovery Implementation

**Files:**
- Modify: `tests/scripts/run_h6b2_10h_window.sh`

- [ ] **Step 1: Add configuration and artifact headers**

Add variables:

- `LONGRUN_RECOVERY_ENABLE="${H6B2_LONGRUN_RECOVERY_ENABLE:-0}"`
- `FAULT_INJECT_AT_SEC="${H6B2_FAULT_INJECT_AT_SEC:-21600}"`
- `PRESSURE_EVIDENCE_WINDOW_SEC="${H6B2_PRESSURE_EVIDENCE_WINDOW_SEC:-600}"`
- `BENCH_TIMESERIES_FILE`
- `FAULT_RECOVERY_TIMELINE_FILE`
- `FAULT_RECOVERY_EVENTS_FILE`

Initialize CSV headers exactly as specified in the design.

- [ ] **Step 2: Add timestamped bench timeseries**

Extend `collect_benchmark_samples` so every valid sample also appends `bench_timeseries.csv` with:

`run_id,round,sample_epoch,sample_utc,elapsed_sec,elapsed_hours,workload,read_mbps,write_mbps,read_iops,write_iops,throughput_mib_per_s,elapsed_seconds,source_log`

Keep `bench_samples.log` unchanged.

- [ ] **Step 3: Add recovery event emitters**

Add Bash helpers:

- `emit_fault_recovery_event event phase detail worker_pid owner_session`
- `append_fault_recovery_timeline event phase detail worker_pid owner_session`
- `record_owner_session_snapshot phase`
- `wait_for_longrun_owner_takeover`
- `run_longrun_recover_orphans`
- `restart_longrun_worker_and_wait_ready`

Events must use `START_EPOCH` for elapsed time and must write both CSV and JSONL.

- [ ] **Step 4: Add longrun recovery state machine**

In `run_single_session_soak`, when a successful round completes and `elapsed >= FAULT_INJECT_AT_SEC`, execute exactly once:

1. emit `fault_inject_start`;
2. `kill -9` current worker;
3. wait for exit and emit `fault_inject_done`;
4. wait owner takeover and emit `restart_takeover_ready`;
5. execute `tachyon_recover recover-orphans` and emit `recover_start`/`recover_done`;
6. restart worker on the same `TACHYON_SHM_NAME`;
7. wait READY and emit `worker_ready_after_recovery`;
8. continue normal rounds until `TARGET_SEC`.

The old `H6B2_FAULT_INJECT_MODE=kill_worker` fail-fast path must remain unchanged.

- [ ] **Step 5: Add pressure evidence computation**

At finalize, evaluate before/after windows around `FAULT_INJECT_AT_SEC` using existing pool/mechanism/runtime guard files. Set:

- `H6B2_PRESSURE_EVIDENCE_BEFORE_FAULT_OK`
- `H6B2_PRESSURE_EVIDENCE_AFTER_RECOVERY_OK`
- `H6B2_PRESSURE_EVIDENCE_WINDOW_SEC`
- `H6B2_PRESSURE_EVIDENCE_SUMMARY`

Accept at least one nonzero pressure signal in each window, using dirty/used pages, queue pending/inflight, backpressure events, or remote closeout/read-miss backlog.

- [ ] **Step 6: Add final evidence gate fields**

Set `H6B2_SINGLE_RUN_RECOVERY_EVIDENCE_OK=1` only when:

- longrun recovery mode was enabled;
- fault injected once;
- `recover-orphans` returned success;
- worker became READY after restart;
- owner session changed;
- at least one post-recovery round passed;
- `bench_timeseries.csv`, resource timeseries, and recovery timeline exist;
- pressure evidence before and after fault are both OK.

- [ ] **Step 7: Run verification**

Run:

```bash
bash -n tests/scripts/run_h6b2_10h_window.sh
python3 -m unittest tests.benchmarks.test_build_paper_supplement_bundle.PaperSupplementBundleFigureTest
```

If environment allows a short fake-hook smoke, run it and inspect generated `decision.out`, `bench_timeseries.csv`, `fault_recovery_timeline.csv`, and `fault_recovery_events.jsonl`.

- [ ] **Step 8: Commit H6B2 batch**

```bash
git add tests/scripts/run_h6b2_10h_window.sh
git commit -m "feat: add H6B2 same-run recovery evidence"
```

## Self-Review

- Spec coverage: plan covers explicit run-dir builder contract, timestamped throughput, same-run F26 gating, `recover-orphans`, owner takeover/session switch, pressure evidence, and same-run recovery decision fields.
- Placeholder scan: no unresolved placeholder tokens or open-ended implementation placeholders remain; optional fake hooks are explicitly guarded and only allowed if needed for local smoke testing.
- Type consistency: builder helpers use `pathlib.Path`, Python standard-library CSV/JSON, and existing `write_csv`/`write_text` utilities; H6B2 fields match the spec key names.
