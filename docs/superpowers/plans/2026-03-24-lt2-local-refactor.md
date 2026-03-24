# LT2 Local Refactor Implementation Plan

> **For agentic workers:** REQUIRED: Use superpowers:subagent-driven-development (if subagents available) or superpowers:executing-plans to implement this plan. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Refactor the LT2 active-MPU reclaim / read-miss visibility / pressure-finalize contract into a small, testable worker boundary without changing shim semantics, Seaweed guard behavior, or unrelated subsystems.

**Architecture:** Keep the change local to `src/worker/`. First freeze a baseline using the current guarded LT2 runner and historical gate. Then extract the policy seam now buried inside `s3_worker.cpp` into a dedicated helper with standalone internal tests that model the contract directly. Finally reconnect the worker to the new seam and verify that both the direct LT2 smoke path and the historical wrapper still pass unchanged.

**Tech Stack:** C++ worker code in `src/worker/`, core metadata headers in `src/core/`, standalone internal tests in `tests/internal/`, CMake build in `src/CMakeLists.txt` and `tests/CMakeLists.txt`, LT2 harnesses in `tests/scripts/`, artifacts under `.tachyon-validation/`

---

## Chunk 1: Freeze the current LT2 baseline and define the refactor seam

### Task 1: Create an isolated worktree and record the baseline LT2 commands

**Files:**
- Reference: `docs/review/LT2_ARCHITECTURE_RISK_ASSESSMENT.md`
- Reference: `docs/review/LT2_ARCHITECTURE_RISK_ASSESSMENT.md`
- Reference: `tests/scripts/run_lt2_w5_longtest.py`
- Reference: `tests/scripts/run_lt2_historical_gate.sh`
- Reference: `src/worker/s3_worker.cpp`

- [ ] **Step 1: Create the isolated worktree**

Run:

```bash
git worktree add ".worktrees/lt2-local-refactor" -b "refactor/lt2-local-boundary"
```

Expected: a clean worktree at `.worktrees/lt2-local-refactor` for the bounded LT2 refactor only.

- [ ] **Step 2: Build the current worker and internal test targets before any code change**

Run from `.worktrees/lt2-local-refactor`:

```bash
cmake --build build -j4 --target tachyon_worker test_remote_base_fetch_guard test_sync_barrier_recovery
```

Expected: the current worker and adjacent internal regression targets build cleanly before the refactor starts.

- [ ] **Step 3: Record the direct guarded LT2 smoke command that must remain green**

Use this command shape unchanged during verification:

```bash
export LONGTEST_SEAWEED_GUARD_DISABLE=0 LONGTEST_SEAWEED_PRUNE_EMPTY_VOLUMES=1
python3 tests/scripts/run_lt2_w5_longtest.py \
  --output-dir ".tachyon-validation/longtests/lt2_local_refactor_smoke" \
  --run-id "lt2_local_refactor_smoke" \
  --profile-scope gt_shm \
  --profile-target-sec 120 \
  --mixed-read-pcts 50 \
  --gt-shm-ratio-pct 150
```

Expected: one storage-guarded LT2 `gt_shm` smoke run that remains the behavior-preservation baseline.

- [ ] **Step 4: Record the canonical historical-gate command that must remain green**

Use this command shape unchanged during verification:

```bash
bash tests/scripts/run_lt2_historical_gate.sh \
  --output-dir ".tachyon-validation/longtests/lt2_local_refactor_gate" \
  --run-id-prefix "lt2_local_refactor_gate" \
  --repeat 1 \
  --profile-target-sec 120
```

Expected: one canonical historical-gate run that preserves the current wrapper semantics: `TACHYON_SHIM_SYNC_WAIT_TIMEOUT_MS=30000` with no extra `READ_MISS` timeout override.

### Task 2: Define the extracted worker-side contract as a standalone seam

**Files:**
- Create: `src/worker/active_mpu_policy.hpp`
- Create: `src/worker/active_mpu_policy.cpp`
- Modify: `src/worker/s3_worker.cpp`
- Modify: `src/CMakeLists.txt`
- Modify: `tests/CMakeLists.txt`
- Create: `tests/internal/test_active_mpu_policy.cpp`

- [ ] **Step 1: Write the failing standalone internal test first**

Create `tests/internal/test_active_mpu_policy.cpp` as a standalone `main()` test following the repo’s existing internal-test pattern. The first version should compile against the intended new API and fail to build because the helper does not exist yet.

Use this concrete API in the test:

```cpp
#include "worker/active_mpu_policy.hpp"

using tachyon::worker::ActiveMpuPageVisibility;
using tachyon::worker::ActiveMpuPressureInputs;
using tachyon::worker::active_mpu_page_must_stay_resident;
using tachyon::worker::active_mpu_page_runtime_evictable;
using tachyon::worker::active_mpu_can_force_finalize_under_pressure;
```

Model these three contract checks in the test:

```cpp
bool forbids_reclaim_before_base_object_visibility();
bool forbids_runtime_evict_for_overlap_with_committed_part();
bool allows_pressure_finalize_only_for_narrow_escape_hatch();
```

Expected: the new test describes the exact LT2 contract and fails at compile time because `active_mpu_policy.hpp` and its symbols do not exist yet.

- [ ] **Step 2: Register the new standalone test target**

Add this line to `tests/CMakeLists.txt` near the existing internal regression targets:

```cmake
tachyon_add_standalone_test(test_active_mpu_policy internal/test_active_mpu_policy.cpp)
```

Expected: `test_active_mpu_policy` becomes a first-class `ctest` target once the helper exists.

- [ ] **Step 3: Add the new worker helper target sources**

Extend `src/CMakeLists.txt` so `tachyon_worker` compiles the new helper implementation alongside `worker/s3_worker.cpp`:

```cmake
add_executable(tachyon_worker worker/s3_worker.cpp worker/active_mpu_policy.cpp core/config.cpp)
```

Expected: the extracted worker policy seam is a normal production source, not a header-only experiment hidden inside the test target.

- [ ] **Step 4: Implement only the policy types and pure decisions**

In `src/worker/active_mpu_policy.hpp` and `.cpp`, add small, explicit data carriers and pure decision helpers only:

```cpp
namespace tachyon::worker {

struct ActiveMpuPageVisibility {
    bool active_mpu_present{false};
    bool base_object_ready{false};
    bool overlaps_uploaded_part{false};
};

struct ActiveMpuPressureInputs {
    bool gate_throttled{false};
    bool allow_pending_mpu_work{false};
    bool same_file_demand_read_miss_active{false};
    bool has_pending_mpu_part_work{false};
    uint32_t pinned_pages{0};
};

bool active_mpu_page_must_stay_resident(const ActiveMpuPageVisibility& inputs);
bool active_mpu_page_runtime_evictable(const ActiveMpuPageVisibility& inputs);
bool active_mpu_can_force_finalize_under_pressure(const ActiveMpuPressureInputs& inputs);

}  // namespace tachyon::worker
```

Rules to encode:
- active MPU + overlapping uploaded part + `base_object_ready=false` ⇒ page must stay resident
- active MPU + overlapping uploaded part ⇒ page is not runtime-evictable until visible through base object
- pressure finalize escape hatch is allowed only when `gate_throttled=true` and either pending MPU work exists or the narrow residual-pin case is satisfied

Expected: the core LT2 contract becomes explicit and independently testable without touching shim or Seaweed guard code.

- [ ] **Step 5: Run the new internal test and make it pass**

Run from `.worktrees/lt2-local-refactor`:

```bash
cmake --build build -j4 --target test_active_mpu_policy && ctest --test-dir build -R test_active_mpu_policy --output-on-failure
```

Expected: `test_active_mpu_policy` passes and proves the extracted contract behavior in isolation.

## Chunk 2: Reconnect the worker and preserve current LT2 behavior

### Task 3: Replace the inlined LT2 fault-line decisions inside `s3_worker.cpp`

**Files:**
- Modify: `src/worker/s3_worker.cpp`
- Reference: `src/worker/active_mpu_policy.hpp`
- Reference: `tests/internal/test_active_mpu_policy.cpp`

- [ ] **Step 1: Replace the active-MPU residency / runtime-evict guards with helper calls**

Refactor the existing LT2 fault-line logic in `s3_worker.cpp` so the worker constructs the new helper inputs and calls the extracted policy functions instead of keeping the decision logic inline.

The first replacement points are the current logic around:
- `snapshot_active_mpu_reclaim_state()`
- `snapshot_active_mpu_pressure_state()`
- `active_mpu_needs_pressure_finalize()`
- uploaded-part reclaim / runtime-evict guards near the stale-read protection comments

Keep these constraints:
- preserve current comments and log strings unless they become obviously inaccurate
- preserve current field names and metric emission
- do not change `handle_read_miss()` behavior in this task

Expected: `s3_worker.cpp` becomes thinner at the LT2 fault line, but runtime behavior remains the same.

- [ ] **Step 2: Rebuild and run the adjacent worker-side regressions**

Run:

```bash
cmake --build build -j4 --target tachyon_worker test_active_mpu_policy test_remote_base_fetch_guard test_sync_barrier_recovery && ctest --test-dir build -R 'test_active_mpu_policy|test_remote_base_fetch_guard|test_sync_barrier_recovery' --output-on-failure
```

Expected: the worker builds and the extracted-policy regression coexists cleanly with the adjacent internal regressions.

### Task 4: Prove the refactor preserved LT2 direct-runner and historical-gate behavior

**Files:**
- Verify: `tests/scripts/run_lt2_w5_longtest.py`
- Verify: `tests/scripts/run_lt2_historical_gate.sh`
- Verify: `.tachyon-validation/longtests/lt2_local_refactor_smoke/`
- Verify: `.tachyon-validation/longtests/lt2_local_refactor_gate/`

- [ ] **Step 1: Run the direct guarded LT2 smoke baseline after the refactor**

Run exactly the baseline command from Task 1 Step 3.

Expected:
- runner exits `0`
- `summary.json` reports `decision=PASS` or the same success semantics as the pre-refactor baseline
- Seaweed pre/post cleanup status is `ok`

- [ ] **Step 2: Run the single-repeat historical gate after the refactor**

Run exactly the baseline command from Task 1 Step 4.

Expected:
- wrapper exits `0`
- `historical_gate.env` shows `ALL_PASS=1`
- `historical_gate_summary.tsv` keeps `wait_page_ready_timeout_absent=1` and `connection_timeout_absent=1`

- [ ] **Step 3: Verify the artifact-level behavior, not just exit codes**

Run:

```bash
rg -n "decision|seaweed_pre_cleanup_status|seaweed_post_cleanup_status|shim_wait_timeout_warning" \
  ".tachyon-validation/longtests/lt2_local_refactor_smoke" \
  ".tachyon-validation/longtests/lt2_local_refactor_gate"
```

Expected: the post-refactor artifacts still show storage-safe execution and do not introduce a new timeout-warning failure shape.

- [ ] **Step 4: Stop if the refactor changes LT2 behavior before any additional cleanup**

If either the direct smoke or the historical gate regresses, stop the refactor there. Do **not** continue into broader cleanup, naming cleanup, or secondary extraction.

Expected: the local refactor stays behavior-preserving and bounded.

## Chunk 3: Hand-off rules

### Task 5: Decide whether the local refactor boundary is enough

**Files:**
- Reference: `docs/review/LT2_ARCHITECTURE_RISK_ASSESSMENT.md`
- Verify: `.tachyon-validation/longtests/lt2_local_refactor_smoke/summary.json`
- Verify: `.tachyon-validation/longtests/lt2_local_refactor_gate/historical_gate.env`

- [ ] **Step 1: Mark the local refactor as sufficient only if all verification layers agree**

Required exit criteria:
- `test_active_mpu_policy` passes
- adjacent internal regressions pass
- direct LT2 smoke remains green under Seaweed guard
- historical gate remains green
- no new shim timeout failure shape appears in artifacts

Expected: the team has an evidence-backed answer about whether the LT2 boundary can be locally refactored without broader redesign.

- [ ] **Step 2: Escalate immediately if any verification layer points outside the LT2 boundary**

Escalation triggers:
- need to modify `shim.cpp` semantics to keep the refactor green
- need to modify allocator/backpressure infrastructure outside the LT2 worker fault line
- direct smoke and historical gate disagree on whether the boundary is stable

Expected: the team chooses a broader redesign only when the bounded LT2 refactor has genuinely failed its scope gate.
