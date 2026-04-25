# Performance Validation Harnesses Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Implement three reusable benchmark harnesses that validate alternating-call nonlinear overhead, W2 application-side hardware counters, and F4 backpressure / `R_T` behavior.

**Architecture:** Extend the existing microbenchmark execution layer instead of building a second benchmark stack. Keep the C++ binary responsible for timing and API counts, add lightweight Python runners for orchestration and analysis, and add the minimum shim telemetry needed for the `tc`-based backpressure validation.

**Tech Stack:** C++20, CMake, Python 3 standard library, POSIX fd APIs, `perf stat`, `tc`, existing Tachyon worker/shim benchmark runners.

---

### Task 1: Harness 1 RED Tests

**Files:**
- Modify: `tests/benchmarks/test_api_k_vector_microbench.py`

- [ ] **Step 1: Write failing tests for the formal alternating case and analysis summary**

Add tests that require:
- `parse_cases("write_lseek_alternating")` succeeds.
- `DEFAULT_CASES` contains `write_lseek_alternating`.
- a new analysis helper computes `linear_sum_us_per_pair`, `measured_us_per_pair`, `nonlinear_penalty_us_per_pair`, `absolute_penalty_us`, and `penalty_ratio` from synthetic `write`, `lseek`, and `write_lseek_alternating` rows.

- [ ] **Step 2: Run tests to verify RED**

Run:

```bash
python3 -m unittest tests/benchmarks/test_api_k_vector_microbench.py
```

Expected: FAIL because the new case and analysis helper do not exist yet.

### Task 2: Harness 1 GREEN Implementation

**Files:**
- Modify: `tests/benchmarks/api_k_vector_microbench.cpp`
- Modify: `tests/benchmarks/run_api_k_vector_microbench.py`

- [ ] **Step 1: Add the formal alternating case in the C++ benchmark**

Implement `write_lseek_alternating` as the formal case name and keep `mixed_w2_like` as a backward-compatible alias.

- [ ] **Step 2: Add alternating analysis output in the Python runner**

Implement:
- a reusable analysis helper for alternating `write + lseek`
- `analysis.json` output under the run directory
- `absolute_penalty_us`
- preservation of existing `raw_samples.csv`, `k_vector.csv`, and `fit_summary.json`

- [ ] **Step 3: Run tests to verify GREEN**

Run:

```bash
python3 -m unittest tests/benchmarks/test_api_k_vector_microbench.py
```

Expected: PASS.

- [ ] **Step 4: Run a smoke benchmark**

Run:

```bash
python3 tests/benchmarks/run_api_k_vector_microbench.py --quick --cases write,lseek,write_lseek_alternating --backends native_posix,shm_only --bench-bin build/tests/api_k_vector_microbench --run-id alternating-harness-smoke
```

Expected: run directory contains `raw_samples.csv`, `fit_summary.json`, and `analysis.json`.

### Task 3: Harness 2 RED Tests

**Files:**
- Create: `tests/benchmarks/test_run_w2_perf_stat.py`
- Create: `tests/benchmarks/run_w2_perf_stat.py`

- [ ] **Step 1: Write failing tests for perf-stat orchestration**

Cover:
- fixed W2 workload parameters
- perf event set includes `LLC-load-misses`
- output contract includes `results.csv`, `aggregate_summary.json`, `analysis.json`, and `perf_raw`
- result normalization supports `per_run`, `per_write_op`, and `per_mib_written`

- [ ] **Step 2: Run tests to verify RED**

Run:

```bash
python3 -m unittest tests/benchmarks/test_run_w2_perf_stat.py
```

Expected: FAIL because the runner does not exist yet.

### Task 4: Harness 2 GREEN Implementation

**Files:**
- Create: `tests/benchmarks/run_w2_perf_stat.py`
- Create: `tests/benchmarks/test_run_w2_perf_stat.py`

- [ ] **Step 1: Implement the W2 perf-stat runner**

The runner must:
- run `native_posix` and `shm_only`
- wrap only the application benchmark process with `perf stat`
- collect the fixed W2 workload parameters from the spec
- emit raw perf outputs and structured summaries

- [ ] **Step 2: Verify tests**

Run:

```bash
python3 -m unittest tests/benchmarks/test_run_w2_perf_stat.py
```

Expected: PASS.

- [ ] **Step 3: Run a smoke command**

Run:

```bash
python3 tests/benchmarks/run_w2_perf_stat.py --repeat 1 --output-dir tests/benchmarks/runs/w2-perf-stat-smoke
```

Expected: run directory contains structured artifacts and at least one raw perf output file.

### Task 5: Harness 3 RED Tests

**Files:**
- Create: `tests/benchmarks/test_run_f4_backpressure_tc.py`
- Create: `tests/benchmarks/run_f4_backpressure_tc.py`

- [ ] **Step 1: Write failing tests for rate-plan and tc command generation**

Cover:
- `lambda_in` to rate-plan generation
- prediction formulas for `t_block_pred_*` and `p_block_pred`
- `tc` command generation restricted to `lo` and `dst port 4566`
- output contract fields

- [ ] **Step 2: Run tests to verify RED**

Run:

```bash
python3 -m unittest tests/benchmarks/test_run_f4_backpressure_tc.py
```

Expected: FAIL because the runner does not exist yet.

### Task 6: Harness 3 GREEN Implementation

**Files:**
- Create: `tests/benchmarks/run_f4_backpressure_tc.py`
- Create: `tests/benchmarks/test_run_f4_backpressure_tc.py`
- Modify: `src/shim/shim.cpp`
- Modify: `tests/CMakeLists.txt`

- [ ] **Step 1: Add minimal shim observability for backpressure waits**

Expose:
- `backpressure_wait_episode_count`
- `backpressure_wait_ns_total`
- `backpressure_wait_ns_max`

These values must flow into the structured benchmark outputs consumed by the runner.

- [ ] **Step 2: Implement the F4 tc runner**

The runner must:
- perform one unshaped calibration run
- derive default rate tiers
- apply and clean up `tc` rules on `lo`
- emit `results.csv`, `aggregate_summary.json`, `prediction_vs_observation.json`, `rate_plan.json`, `tc_state_before.txt`, and `tc_state_after.txt`

- [ ] **Step 3: Verify tests**

Run:

```bash
python3 -m unittest tests/benchmarks/test_run_f4_backpressure_tc.py
```

Expected: PASS.

- [ ] **Step 4: Run a dry-run smoke**

Run:

```bash
python3 tests/benchmarks/run_f4_backpressure_tc.py --dry-run --output-dir tests/benchmarks/runs/f4-backpressure-tc-dryrun
```

Expected: runner emits plan artifacts without mutating `tc`.

### Task 7: Final Verification

**Files:**
- Modify: `docs/review/API_K_VECTOR_MICROBENCH.md`
- Modify: `docs/review/PERFORMANCE_API_VECTOR_MODEL.md`

- [ ] **Step 1: Update docs for the new harness entry points**

Document how to run:
- alternating nonlinear analysis
- W2 perf stat
- F4 `tc` backpressure validation

- [ ] **Step 2: Run end-to-end verification**

Run:

```bash
python3 -m unittest tests/benchmarks/test_api_k_vector_microbench.py
python3 -m unittest tests/benchmarks/test_run_w2_perf_stat.py
python3 -m unittest tests/benchmarks/test_run_f4_backpressure_tc.py
cmake --build build --target api_k_vector_microbench test_shim_posix_probe -j 2
git diff --check -- docs src tests
```

Expected: unit tests pass, build succeeds, and diff check is clean.
