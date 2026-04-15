# LT2 Backpressure Benchmark v1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 固化一套无侵入的 LT2 backpressure benchmark v1：复用现有 LT2 runner 执行默认 alpha sweep，并输出稳定的 root-level 汇总接口。

**Architecture:** 不改产品语义，不另写新的 bench。新增一个 root-level orchestrator 负责生成 sweep 计划、逐点调用现有 `run_lt2_w5_longtest.py`，再新增一个 aggregator 从每点 `summary.json + status.env/decision.out + matrix_summary.tsv` 重建 `sweep_summary.tsv/json`。规格文档负责把默认点位、目录结构、字段契约和 exit 语义写死。

**Tech Stack:** Python 3 orchestrator/aggregator under `tests/scripts/`, existing LT2 runner `tests/scripts/run_lt2_w5_longtest.py`, helper module `tests/scripts/longtest_common.py`, design docs in `docs/superpowers/`

## Current Evidence Baseline

当前用于引用和继续分析的 backpressure benchmark v1 基线 run 固定为：

- `.tachyon-validation/experiments/review_bpv1_a105_rerun_20260415_1740/`

这轮是 2026-04-15 在修正 pressure liveness 尾部误判后重新执行的 3 点 sweep，根汇总为：

- `success_count=2`
- `failure_count=1`
- `missing_count=0`
- `bpv1_a50_lt_auto = SUCCESS/PASS`
- `bpv1_a105_gt_auto = SUCCESS/PASS`
- `bpv1_a105_gt_off = FAILED/FAIL`

以下 run 不再作为 verdict 口径真源，只保留曲线/原始现场参考价值：

- `.tachyon-validation/experiments/review_bpv1_a105_live_20260415_160218/`

作废原因：

- 该 run 的 `bpv1_a105_gt_auto` 命中了旧版 `lt2_verdicts.py` 的尾部误判
- 旧规则把 worker 收尾阶段残留的 `THROTTLED` 尾状态判成了 `UNBOUNDED`
- bench 侧实际上已经完成并写出正常 `RESULT`

因此，后续文档、讨论和图表默认应以 rerun 基线为准；若引用旧 run，需要显式注明“旧 run 曲线可参考，旧 verdict 无效”。

---

### Task 1: 固化规格文档

**Files:**
- Create: `docs/superpowers/specs/2026-04-15-backpressure-benchmark-v1-design.md`
- Reference: `docs/superpowers/specs/2026-03-20-lt2-gt-shm-ab-experiment-design.md`
- Reference: `.tachyon-validation/experiments/backpressure_benchmark_v1_sweep_20260415_105342/sweep_summary.tsv`

- [ ] **Step 1: 写清 v1 的目标、范围与非目标**

要求写明：
- v1 只做无侵入 benchmark
- 不修改 worker / shim / capacity policy
- 不把 benchmark 直接当 acceptance gate

- [ ] **Step 2: 写清默认 sweep 轴和默认 duration**

默认轴固定为：

```text
lt alpha: 50,95
gt alpha: 105,125,150,200
lt bp_mode: auto
gt bp_mode: auto,off
profile_target_sec: 120
mixed_read_pcts: 50
```

- [ ] **Step 3: 写清 root-level 目录结构与字段契约**

必须把以下文件写成正式契约：

```text
benchmark_manifest.json
sweep_plan.tsv
sweep_summary.tsv
sweep_summary.json
```

- [ ] **Step 4: 写清 source-of-truth 优先级**

汇总必须以：

```text
summary.json -> status.env/decision.out -> matrix_summary.tsv
```

为准，明确禁止把单点根目录 `manifest.json` 当成 pressure 主汇总源。

### Task 2: 实现 root-level aggregator

**Files:**
- Create: `tests/scripts/aggregate_backpressure_benchmark_v1.py`
- Reference: `tests/scripts/longtest_common.py`
- Reference: `tests/scripts/lt2_outputs.py`

- [ ] **Step 1: 定义 CLI 与默认输出路径**

CLI 至少包含：

```text
--sweep-root <path>            required
--plan-tsv <path>             default: <sweep-root>/sweep_plan.tsv
--summary-tsv <path>          default: <sweep-root>/sweep_summary.tsv
--summary-json <path>         default: <sweep-root>/sweep_summary.json
--strict-missing              optional
```

- [ ] **Step 2: 从 `sweep_plan.tsv` 重建每点汇总**

每行必须读取：

```text
<run_dir>/summary.json
<run_dir>/status.env
<run_dir>/decision.out
<run_dir>/matrix_summary.tsv
<run_dir>/runs/*/tail_latency_timeseries.csv
<run_dir>/runs/*/round_1_single_session_bench.log
```

并输出固定列：

```text
run_id alpha_pct ws_scope bp_mode profile_target_sec rc final_status decision
failure_stage failure_reason pressure_liveness_status pressure_terminal_outcome
pool_gate_throttled_count_max backpressure_enter_max backpressure_exit_max
backpressure_wait_wakeup_max backpressure_wait_timeout_max
queue_pending_max queue_inflight_max max_read_miss_total
capacity_comparable_run_status manifest_truth_status
throughput_mib_per_s read_p99_us write_p99_us run_dir
```

- [ ] **Step 3: 增加缺失 run 的降级输出**

如果某个计划点缺少 `summary.json`，输出一行：

```text
rc=MISSING
failure_stage=missing_summary_json
```

并在 `--strict-missing` 下让脚本返回非零。

- [ ] **Step 4: 输出 `sweep_summary.json`**

JSON 必须包含：

```json
{
  "kind": "backpressure_benchmark_v1_summary",
  "generated_at_utc": "...",
  "sweep_root": "...",
  "row_count": 10,
  "success_count": 6,
  "failure_count": 4,
  "missing_count": 0,
  "rows": [...]
}
```

### Task 3: 实现 root-level runner

**Files:**
- Create: `tests/scripts/run_backpressure_benchmark_v1.py`
- Reference: `tests/scripts/run_lt2_w5_longtest.py`
- Reference: `tests/scripts/aggregate_backpressure_benchmark_v1.py`
- Reference: `tests/scripts/longtest_common.py`

- [ ] **Step 1: 定义 CLI 与默认 sweep 配置**

CLI 至少包含：

```text
--output-root <path>          default: .tachyon-validation/experiments
--output-dir <path>           optional explicit root
--run-id <id>                 optional
--profile-target-sec <sec>    default: 120
--mixed-read-pcts <list>      default: 50
--lt-alpha-pcts <list>        default: 50,95
--gt-alpha-pcts <list>        default: 105,125,150,200
--lt-bp-modes <list>          default: auto
--gt-bp-modes <list>          default: auto,off
--skip-existing
--fail-fast
--dry-run
```

- [ ] **Step 2: 把 sweep 计划固化成 root-level plan/manifest**

runner 启动后必须先写：

```text
<root>/benchmark_manifest.json
<root>/sweep_plan.tsv
```

每个计划点命名为：

```text
bpv1_a{alpha}_{lt|gt}_{mode}
```

- [ ] **Step 3: 用 shell source 方式调用现有 LT2 runner**

子命令必须通过：

```bash
bash -lc 'source ./tachyon.env >/dev/null 2>&1 && python3 tests/scripts/run_lt2_w5_longtest.py ...'
```

而不是单纯 Python 解析 `tachyon.env`。

原因要在代码注释或 manifest 里体现：
- 当前 env 文件包含带默认展开的路径变量
- benchmark runner 需要把 env bootstrap 固化为稳定行为

- [ ] **Step 4: 把单点失败视为数据，不视为 orchestrator 自身失败**

默认语义：
- 单点 `FAIL` 只记入数据
- 只要 sweep 全部执行完并成功聚合，runner `rc=0`
- 只有参数错误、子进程无法启动、聚合失败等编排错误才返回非零

- [ ] **Step 5: 运行结束后自动调用 aggregator**

结束时调用：

```bash
python3 tests/scripts/aggregate_backpressure_benchmark_v1.py --sweep-root <root>
```

并在终端打印：
- `benchmark_root`
- `sweep_plan.tsv`
- `sweep_summary.tsv`
- `sweep_summary.json`

### Task 4: 用现有 sweep 与 dry-run 验证接口

**Files:**
- Verify: `.tachyon-validation/experiments/backpressure_benchmark_v1_sweep_20260415_105342/`
- Verify: `tests/scripts/run_backpressure_benchmark_v1.py`
- Verify: `tests/scripts/aggregate_backpressure_benchmark_v1.py`

- [ ] **Step 1: 用现有 2026-04-15 sweep 回放 aggregator**

Run:

```bash
python3 tests/scripts/aggregate_backpressure_benchmark_v1.py \
  --sweep-root .tachyon-validation/experiments/backpressure_benchmark_v1_sweep_20260415_105342
```

Expected:
- `sweep_summary.tsv` 被稳定重建
- `auto` 组 `SUCCESS`
- `off` 组 `FAILED`

- [ ] **Step 2: 用 dry-run 验证 runner 的计划与目录结构**

Run:

```bash
python3 tests/scripts/run_backpressure_benchmark_v1.py \
  --output-dir .tachyon-validation/experiments/backpressure_benchmark_v1_dryrun \
  --dry-run
```

Expected:
- 生成 `benchmark_manifest.json`
- 生成 `sweep_plan.tsv`
- 不执行任何 LT2 子点
- 不要求生成 `sweep_summary.tsv`

- [ ] **Step 3: 人工 spot-check 一个 `gt auto` 和一个 `gt off` 点**

检查：

```bash
column -t -s $'\t' .tachyon-validation/experiments/backpressure_benchmark_v1_sweep_20260415_105342/sweep_summary.tsv
```

Expected:
- `bpv1_a105_gt_auto` 为 `SUCCESS/PASS`
- `bpv1_a105_gt_off` 为 `FAILED/FAIL`
- 两者 `queue_pending_max` 都存在，但只有 `auto` 有 gate episode

### Task 5: 收尾说明

**Files:**
- Modify: `docs/superpowers/specs/2026-04-15-backpressure-benchmark-v1-design.md`
- Verify: `tests/scripts/run_backpressure_benchmark_v1.py`
- Verify: `tests/scripts/aggregate_backpressure_benchmark_v1.py`

- [ ] **Step 1: 在规格里写清 runner exit 语义**

写明：
- 单点失败是数据
- orchestrator 非零只表示编排失败

- [ ] **Step 2: 在最终说明里写清当前已知结论**

要点固定为：
- `auto` 在当前 sweep 区间内全部成功
- `off` 在当前 `gt_shm` 区间内全部失败
- `alpha=95` 不是无压点

- [ ] **Step 3: 不新增持久测试程序**

本计划显式不新增 `tests/scripts/test_*` 或 `tests/*.py` 来验证 benchmark 脚本本身。验证只使用一次性命令和现有产物回放。
