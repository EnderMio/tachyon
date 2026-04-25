# API k-Vector Microbench Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a reproducible microbenchmark path that measures and fits native POSIX and Tachyon `shm_only` API unit-cost vectors for the foreground performance model.

**Architecture:** A small C++ benchmark binary generates controlled unbuffered fd-based POSIX API call mixes and emits JSON records with call counts and timing. A Python runner executes the binary for `native_posix` and `shm_only`, subtracts baseline loop cost, fits non-negative API cost coefficients, and writes CSV/JSON artifacts under `tests/benchmarks/runs`. The first version intentionally excludes `fopen/fopen64` and any stdio buffering path.

**Tech Stack:** C++20, POSIX fd APIs, CMake, Python 3 standard library with optional NumPy/SciPy.

---

### Task 1: Runner Math and Schema Tests

**Files:**
- Create: `tests/benchmarks/test_api_k_vector_microbench.py`
- Create: `tests/benchmarks/run_api_k_vector_microbench.py`

- [ ] **Step 1: Write failing Python tests**

Create `tests/benchmarks/test_api_k_vector_microbench.py` with tests for:
- `diff_cost_us(total_us, baseline_us, iterations)`
- `fit_k_vector(rows, api_names)` non-negative output
- result rows carrying `alignment_bytes`
- CPU governor summary parsing preserving non-performance governors as warnings

- [ ] **Step 2: Verify RED**

Run:

```bash
python3 -m unittest tests/benchmarks/test_api_k_vector_microbench.py
```

Expected: failure because `run_api_k_vector_microbench` does not exist or does not define the tested functions.

- [ ] **Step 3: Implement minimal runner helpers**

Create `tests/benchmarks/run_api_k_vector_microbench.py` with:
- `API_NAMES` for fd-path APIs only: `open`, `open64`, `read`, `write`, `lseek`, `lseek64`, `close`, `fsync`, `fdatasync`, `unlink`, `unlinkat`, `remove`, `access`, `fstat`, `fstat64`, `stat`
- dataclass or dict helpers for raw rows
- `diff_cost_us`
- `fit_k_vector`
- `read_cpu_governors`
- CSV/JSON writer helpers

- [ ] **Step 4: Verify GREEN**

Run:

```bash
python3 -m unittest tests/benchmarks/test_api_k_vector_microbench.py
```

Expected: all tests pass.

- [ ] **Step 5: Commit**

```bash
git add tests/benchmarks/test_api_k_vector_microbench.py tests/benchmarks/run_api_k_vector_microbench.py
git commit -m "bench: add api k-vector fitting helpers"
```

### Task 2: C++ Microbenchmark Binary

**Files:**
- Create: `tests/benchmarks/api_k_vector_microbench.cpp`
- Modify: `tests/CMakeLists.txt`

- [ ] **Step 1: Add failing build target expectation**

Run:

```bash
cmake --build build --target api_k_vector_microbench -j2
```

Expected: target missing before CMake integration.

- [ ] **Step 2: Add benchmark binary**

Create `tests/benchmarks/api_k_vector_microbench.cpp` that:
- accepts `--case`, `--path`, `--iterations`, `--bytes-per-op`, `--alignment`, `--json-out`
- uses only fd-based POSIX calls
- writes data under the supplied path
- uses `/var/tmp` only through runner defaults, not hardcoded hidden temp files
- emits JSON with `case`, `iterations`, `bytes_per_op`, `alignment_bytes`, `baseline_us`, `measured_us`, and `api_counts`
- supports `noop`, `write`, `read`, `lseek`, `lseek64`, `fstat`, `fstat64`, `fsync`, `fdatasync`, `open_only`, `open64_only`, `close_only`, `stat`, `access`, `unlink`, `unlinkat`, `remove`, and `mixed_w2_like`

- [ ] **Step 3: Register CMake target**

Add:

```cmake
tachyon_add_standalone_binary(api_k_vector_microbench benchmarks/api_k_vector_microbench.cpp)
```

near the existing benchmark binary registrations in `tests/CMakeLists.txt`.

- [ ] **Step 4: Verify build and smoke**

Run:

```bash
cmake -S . -B build -DCMAKE_PREFIX_PATH=/home/ender/Workspace/Tachyon/.deps/aws-sdk-install -DAWSSDK_DIR=/home/ender/Workspace/Tachyon/.deps/aws-sdk-install/lib/cmake/AWSSDK
cmake --build build --target api_k_vector_microbench -j2
build/tests/api_k_vector_microbench --case write --path /var/tmp/tachyon-api-k-vector-smoke.dat --iterations 8 --bytes-per-op 4096 --alignment 4096 --json-out /var/tmp/tachyon-api-k-vector-smoke.json
python3 -m json.tool /var/tmp/tachyon-api-k-vector-smoke.json >/dev/null
```

Expected: build succeeds and JSON parses.

- [ ] **Step 5: Commit**

```bash
git add tests/benchmarks/api_k_vector_microbench.cpp tests/CMakeLists.txt
git commit -m "bench: add api k-vector microbenchmark binary"
```

### Task 3: End-to-End Runner

**Files:**
- Modify: `tests/benchmarks/run_api_k_vector_microbench.py`
- Modify: `tests/benchmarks/test_api_k_vector_microbench.py`

- [ ] **Step 1: Add failing runner orchestration tests**

Extend tests to cover:
- default output paths rooted under `tests/benchmarks/runs`
- default data root `/var/tmp/tachyon-api-k-vector`
- `build_command` wraps `shm_only` cases with `run_shim.sh`
- `shm_only` environment sets `TACHYON_PERSISTENCE_MODE=shm_only`

- [ ] **Step 2: Verify RED**

Run:

```bash
python3 -m unittest tests/benchmarks/test_api_k_vector_microbench.py
```

Expected: new orchestration tests fail.

- [ ] **Step 3: Implement CLI orchestration**

Add CLI support:
- `--bench-bin`
- `--backends native_posix,shm_only`
- `--cases`
- `--iterations`
- `--quick`
- `--bytes-per-op`
- `--alignment`
- `--data-root /var/tmp/tachyon-api-k-vector`
- `--output-root tests/benchmarks/runs`
- `--run-id`

For `shm_only`, start `run_worker.sh` with `TACHYON_PERSISTENCE_MODE=shm_only` and a unique `TACHYON_SHM_NAME`, then execute the benchmark through `run_shim.sh`.

- [ ] **Step 4: Verify unit tests**

Run:

```bash
python3 -m unittest tests/benchmarks/test_api_k_vector_microbench.py
```

Expected: all tests pass.

- [ ] **Step 5: Verify quick native smoke**

Run:

```bash
python3 tests/benchmarks/run_api_k_vector_microbench.py --quick --backends native_posix --bench-bin build/tests/api_k_vector_microbench --run-id api-k-vector-smoke-native
```

Expected: creates `tests/benchmarks/runs/api-k-vector-smoke-native/raw_samples.csv`, `k_vector.csv`, and `fit_summary.json`.

- [ ] **Step 6: Commit**

```bash
git add tests/benchmarks/run_api_k_vector_microbench.py tests/benchmarks/test_api_k_vector_microbench.py
git commit -m "bench: add api k-vector runner"
```

### Task 4: Documentation and Final Verification

**Files:**
- Modify: `docs/review/PERFORMANCE_API_VECTOR_MODEL.md`
- Create: `docs/review/API_K_VECTOR_MICROBENCH.md`

- [ ] **Step 1: Document measured k-vector workflow**

Create `docs/review/API_K_VECTOR_MICROBENCH.md` describing:
- why fd-path APIs are first-version scope
- why `/var/tmp` is the default data root
- how `native_posix` and `shm_only` map to $k_N$ and $k_T$
- how to run quick smoke and longer measurements
- how to interpret `solver`, `governor_warning`, `alignment_bytes`, and residual fields

- [ ] **Step 2: Link from model doc**

Add a short section to `docs/review/PERFORMANCE_API_VECTOR_MODEL.md` pointing to the microbenchmark workflow.

- [ ] **Step 3: Run verification**

Run:

```bash
python3 -m unittest tests/benchmarks/test_api_k_vector_microbench.py
cmake --build build --target api_k_vector_microbench -j2
python3 tests/benchmarks/run_api_k_vector_microbench.py --quick --backends native_posix --bench-bin build/tests/api_k_vector_microbench --run-id api-k-vector-smoke-native-final
git diff --check -- docs tests
```

Expected: all commands pass.

- [ ] **Step 4: Commit**

### Task 5: Warm-k Logical 4KiB Prefault Mode

**Files:**
- Modify: `tests/benchmarks/api_k_vector_microbench.cpp`
- Modify: `tests/benchmarks/run_api_k_vector_microbench.py`
- Modify: `tests/benchmarks/test_api_k_vector_microbench.py`

- [ ] **Step 1: Write failing runner tests**

Extend `tests/benchmarks/test_api_k_vector_microbench.py` with tests that require:
- `build_command(..., warmup_mode="logical_4k")` passes `--warmup-mode logical_4k` to the C++ benchmark.
- `normalize_raw_record()` preserves `warmup_mode`, `warmup_bytes`, `warmup_step_bytes`, and `warmup_us`.
- `parse_args()` accepts `--warmup-mode logical_4k`.

- [ ] **Step 2: Verify RED**

Run:

```bash
python3 -m unittest tests/benchmarks/test_api_k_vector_microbench.py
```

Expected: failure because the runner does not yet accept or preserve warmup metadata.

- [ ] **Step 3: Implement runner support**

Modify `tests/benchmarks/run_api_k_vector_microbench.py` so:
- CLI accepts `--warmup-mode cold|logical_4k` with default `cold`.
- `build_command()` appends `--warmup-mode <mode>`.
- `run_case()` forwards `warmup_mode`.
- raw CSV and fit summary include warmup fields.

- [ ] **Step 4: Add C++ warmup mode**

Modify `tests/benchmarks/api_k_vector_microbench.cpp` so:
- `Options` carries `warmup_mode`.
- CLI accepts `--warmup-mode cold|logical_4k`.
- JSON emits `warmup_mode`, `warmup_bytes`, `warmup_step_bytes`, and `warmup_us`.
- `write`, `fsync`, `fdatasync`, and `mixed_w2_like` can prewarm their measured logical byte range before the measured window.
- The prewarm path opens the target file once, writes one byte every 4096 bytes through POSIX `write` after seeking to each offset, then seeks back to zero before measured writes start.
- The prewarm path uses uncounted setup calls so the measured API vector remains the same as the formal measured window.

- [ ] **Step 5: Verify unit tests and native JSON smoke**

Run:

```bash
python3 -m unittest tests/benchmarks/test_api_k_vector_microbench.py
cmake --build build-perf-relwithdebinfo --target api_k_vector_microbench -j 2
build-perf-relwithdebinfo/tests/api_k_vector_microbench --case write --path /var/tmp/tachyon-api-k-vector-warm-smoke.dat --iterations 4 --bytes-per-op 4096 --alignment 4096 --warmup-mode logical_4k --json-out /var/tmp/tachyon-api-k-vector-warm-smoke.json
python3 -m json.tool /var/tmp/tachyon-api-k-vector-warm-smoke.json >/dev/null
```

Expected: unit tests pass, build succeeds, and JSON contains `warmup_mode=logical_4k`, `warmup_bytes=16384`, `warmup_step_bytes=4096`, and non-negative `warmup_us`.

- [ ] **Step 6: Verify Tachyon shm_only quick smoke**

Run:

```bash
python3 tests/benchmarks/run_api_k_vector_microbench.py --quick --backends shm_only --cases write --bench-bin build-perf-relwithdebinfo/tests/api_k_vector_microbench --warmup-mode logical_4k --run-id api-k-vector-warm-shm-smoke
```

Expected: runner creates raw JSON/CSV artifacts with `warmup_mode=logical_4k`, `unit_us` based only on the measured window, and no leaked worker process.

```bash
git add docs/review/API_K_VECTOR_MICROBENCH.md docs/review/PERFORMANCE_API_VECTOR_MODEL.md
git commit -m "docs: document api k-vector microbench workflow"
```

### Self-Review

- Scope is limited to fd-path POSIX APIs and excludes stdio buffering.
- The plan keeps full Tachyon reliability residuals out of first-version k-vector fitting.
- The default data path uses `/var/tmp`, not `/tmp`.
- CPU governor handling is read-only and auditable.
- Every implementation task includes tests or smoke verification before commit.
