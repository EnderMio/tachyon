# Design: LT2 Backpressure Benchmark v1

## Objective

为 LT2 的背压机制定义一套可复跑、可缩放、可机审的 benchmark v1。

这套 benchmark 不修改产品语义，不替代 LT2 acceptance，也不把单次长测 verdict 直接当成背压研究结论。它只回答一个更聚焦的问题：

- 在给定工作集压力 `alpha = working_set_bytes / pool_size_bytes` 下，当前背压机制是否把系统维持在可运行、可完成、可恢复的受控状态；
- 如果关闭背压，同一压力区间会表现成什么样。

## Background

2026-04-15 已用现有 LT2 runner 做过一轮无侵入 sweep，得到三个已经成立的观察：

1. `bp_mode=auto` 下，`alpha=1.05~2.0` 的 `gt_shm` 点在当前机器和当前 budget 上全部通过。
2. `bp_mode=off` 下，同一 `gt_shm` 压力区间全部失败，失败 provenance 落在 bench 本体，而不是环境阻塞或容量 admission。
3. `alpha=0.95` 虽然仍小于名义 pool size，但已经出现明显 gate episode 和大量 read miss。

因此，v1 benchmark 的设计必须反映两个事实：

- 背压不是“有更好、无也能跑”的附加优化，而是 `>SHM` 压力区间里的必要控制机制。
- `alpha<1` 不能被粗暴解释成“无压区”，因为运行时真正的稳态容量边界由有效页数、dirty/pinned/in-flight 占用以及背压水位共同决定。

## Scope

### In Scope

- 复用现有 `tests/scripts/run_lt2_w5_longtest.py` 与 `tests/scripts/run_w5_ke7_matrix.sh`
- 以 `alpha` 为主轴做离散 sweep
- 对比 `bp_mode=auto` 与 `bp_mode=off`
- 固定输出目录结构和汇总接口
- 产出 machine-readable summary，供画图、写表和后续更长实验使用

### Out Of Scope

- 不修改 worker / shim / capacity policy 的产品逻辑
- 不新增论文级多 workload 全覆盖矩阵
- 不把 v1 benchmark 直接改造成 gate
- 不在本轮引入新的测试程序来验证测试脚本自身

## Definitions

### `alpha`

`alpha = working_set_bytes / pool_size_bytes`

在 CLI 和产物里使用百分数形式：

- `alpha_pct=50` 表示 `alpha=0.50`
- `alpha_pct=95` 表示 `alpha=0.95`
- `alpha_pct=200` 表示 `alpha=2.00`

对单个点，working set 由现有 LT2 runner 的 `<SHM` / `>SHM` ratio 参数决定：

- `lt_shm_ratio_pct = alpha_pct`
- `gt_shm_ratio_pct = alpha_pct`

### Control Region / Pressure Region

v1 不把 `<1` 与 `>1` 当作硬性机制边界，只把它们当作几何标签：

- `lt_shm`：工作集名义上小于 pool size
- `gt_shm`：工作集名义上大于 pool size

真正的压力边界以运行时观测为准，尤其关注：

- `pressure_gate_throttled_count_max`
- `pressure_queue_pending_max`
- `max_read_miss_total`
- `pressure_terminal_outcome`

## Chosen Design

采用“单 workload、离散 alpha sweep、auto/off 对照”的无侵入设计。

### Why This Design

### Option A: 直接复用现有 LT2 runner，加一层 benchmark orchestrator（Chosen）

- 优点：不改产品语义，复用现有证据链，产物天然兼容 LT2 审计面
- 缺点：受现有 runner workload 面限制，v1 先以 mixed workload 为主

### Option B: 另写一套轻量 bench harness

- 优点：接口可以更自由
- 缺点：会把 benchmark 结论和 LT2 现有证据面割裂，难以直接复用已有 verdict / summary 体系

### Option C: 直接把 benchmark 嵌进 frozen acceptance

- 优点：表面上少一个入口
- 缺点：会把“研究型 sweep”和“验收型 gate”混在一起，语义最差

选择 Option A。

## Benchmark Protocol

### Fixed Workload

v1 固定使用现有 LT2 mixed workload：

- `mixed_read_pcts=50`
- 单 profile steady-state
- `<SHM` 与 `>SHM` 分别独立跑

这是 v1 的故意收敛，不是长期限制。后续如果扩为 v2，再把 `mixed_read_pct`、更长 duration、更多 backend budget 作为额外轴。

v1 的 CLI 可以覆盖 `mixed_read_pct` 的数值，但仍然只允许一个 token。多 token 输入属于 v2 以后才讨论的协议扩展；在 v1 上必须直接报错，不能静默聚合成“只看第一行”的错表。

### Default Sweep Matrix

默认点位定义如下：

- `<SHM` control 点：`alpha_pct = 50, 95`
- `>SHM` pressure 点：`alpha_pct = 105, 125, 150, 200`
- `<SHM` 默认只跑 `bp_mode=auto`
- `>SHM` 默认跑 `bp_mode=auto,off`

因此默认总点数为 `2 + 4 * 2 = 10`

### Default Duration

默认每点 `profile_target_sec = 120`

原因：

- v1 首先是“机制辨识”和“形态确认”，不是长稳态验收
- 120 秒足够把当前机器上的控制区 / 压力区 / 失稳区分开
- 更长窗口属于后续实验扩展，不应成为 v1 接口的硬门槛

CLI 允许覆盖该值。

## Output Contract

### Root Layout

benchmark 根目录固定为一个独立 experiment root：

```text
<benchmark_root>/
  benchmark_manifest.json
  sweep_plan.tsv
  sweep_summary.tsv
  sweep_summary.json
  bpv1_a50_lt_auto/
  bpv1_a95_lt_auto/
  bpv1_a105_gt_auto/
  bpv1_a105_gt_off/
  ...
```

其中每个点目录沿用现有 LT2 输出契约，不另起炉灶：

- `summary.json`
- `status.env`
- `decision.out`
- `matrix_summary.tsv`
- `report.md`
- `runs/*/...`

### Root-Level Files

#### `benchmark_manifest.json`

记录本次 benchmark 的静态协议：

- benchmark kind / version
- run_id
- output_root
- default workload / duration
- lt / gt alpha 轴
- lt / gt bp mode 轴
- child runner path
- aggregator path

#### `sweep_plan.tsv`

一行一个 benchmark 点。字段固定为：

- `run_id`
- `alpha_pct`
- `ws_scope`
- `bp_mode`
- `profile_target_sec`
- `output_dir`

#### `sweep_summary.tsv`

这是 v1 的主汇总表。字段固定为：

- `run_id`
- `alpha_pct`
- `ws_scope`
- `bp_mode`
- `profile_target_sec`
- `rc`
- `final_status`
- `decision`
- `failure_stage`
- `failure_reason`
- `pressure_liveness_status`
- `pressure_terminal_outcome`
- `pressure_authority_enter_throttled_events_max`
- `pressure_authority_terminal_open_events_max`
- `pressure_authority_terminal_explicit_fail_events_max`
- `pool_gate_throttled_count_max`
- `backpressure_enter_max`
- `backpressure_exit_max`
- `backpressure_wait_wakeup_max`
- `backpressure_wait_timeout_max`
- `queue_pending_max`
- `queue_inflight_max`
- `max_read_miss_total`
- `capacity_comparable_run_status`
- `manifest_truth_status`
- `throughput_mib_per_s`
- `read_p99_us`
- `write_p99_us`
- `run_dir`

#### `sweep_summary.json`

JSON 版汇总，包含：

- `kind`
- `generated_at_utc`
- `sweep_root`
- `row_count`
- `success_count`
- `failure_count`
- `missing_count`
- `rows`

## Source-of-Truth Rules

v1 汇总必须遵守以下优先级：

1. 单点主聚合源：`summary.json`
2. 单点兼容审计源：`status.env`、`decision.out`
3. 单点性能补充源：`runs/*/tail_latency_timeseries.csv` 与 `runs/*/round_1_single_session_bench.log`

禁止把根目录 `manifest.json` 当成主 summary 源，因为它不承载完整 pressure 指标，也不承载完整性能列。

但 orchestrator 在做 `skip-existing` 指纹校验时，可以把 `manifest.json` 作为辅助真源，用来核对 `profile_scope` 和对应的 ratio 参数；这是为了防止同一个 `output_dir` 静默复用不兼容旧点位。

## Orchestrator Semantics

### Child Execution

benchmark orchestrator 必须显式通过 shell `source ./tachyon.env` 再调用现有 LT2 runner。

原因：

- 当前 `tachyon.env` 含有带默认展开的路径变量
- 单纯 Python 读取 env 文件会把部分嵌套默认值保留成字面量
- 这在 backend runtime root 上会制造假路径

因此，正式 runner 需要把 “shell source tachyon.env” 固化为契约，而不是依赖操作者记忆。

### Exit Code

benchmark orchestrator 的退出码只反映“编排是否完成”，不直接等价于“所有点都 PASS”。

默认规则：

- 全部计划点都被执行或显式跳过，并且 summary 成功生成：runner `rc=0`
- 参数非法、子 runner 无法启动、summary 构建失败：runner `rc!=0`

单点 `FAIL` 是 benchmark 数据，不是 orchestrator 自身失败。

这里的“summary 成功生成”是强契约，不是软约定：

- 每个已执行点都必须产出 `summary.json`
- orchestrator 必须对根聚合器启用 strict-missing
- 如果某个点 child `rc!=0` 但 `summary.json` 存在，该点记为 benchmark 数据，不升级为 orchestrator failure
- 如果某个点缺少 `summary.json`，无论 child `rc` 是多少，都属于 orchestrator failure

### Existing Artifact Reuse

v1 允许 `--skip-existing`，但只允许复用“协议指纹完全匹配”的点位。

最小指纹包括：

- `run_id`
- `profile_scope`
- `bp_mode`
- `profile_target_sec`
- `mixed_read_pcts`
- 当前点位的 `alpha_pct`

如果 `output_dir` 下已存在 point artifacts，但指纹与当前 sweep 不匹配，runner 必须直接报错，而不是：

- 静默跳过
- 继续覆盖写入
- 把旧结果混进新 sweep

## Interpretation Rules

### Expected Healthy Pattern

在 `bp_mode=auto` 下，如果系统仍处于可控状态，通常会看到：

- `pressure_gate_throttled_count_max > 0`
- `pressure_terminal_outcome = OPEN`
- `pressure_backpressure_wait_timeout_total_max = 0`
- `capacity_comparable_run_status = ok`

### Expected Uncontrolled Pattern

在 `bp_mode=off` 下，如果系统失去闭环，通常会看到：

- `pressure_gate_throttled_count_max = 0`
- `min_free_pages` 接近或达到 `0`
- bench provenance 失败
- `pressure_terminal_outcome = UNKNOWN`
- `capacity_comparable_run_status = insufficient_evidence`

### Important Caveat

`alpha<1` 不等于“无压力”。

原因很直接：

- 有效页数小于名义 `pool_size / page_size`
- auto persistence 默认高水位是 `85%`
- dirty、pinned、in-flight upload 和回收滞后都会进一步压缩稳态可用容量

因此，benchmark 解释必须以观测指标为准，而不是只看 `alpha` 与 `1.0` 的大小关系。

## v1 Success Criteria

只要满足以下条件，v1 就算落地成功：

1. 有一个正式 benchmark runner 可以按默认矩阵执行 sweep
2. 有一个正式 aggregator 可以从 root-level sweep plan 重建 summary
3. 现有 2026-04-15 这轮 sweep 可以被 aggregator 正确重建
4. 输出契约足以直接喂给后续画图和论文表格脚本

## Non-Goals For v1

- 不追求论文最终图全部到位
- 不追求长达数小时的每点 duration
- 不追求把 benchmark 直接嵌成 acceptance gate
- 不追求覆盖所有 workload 组合

## Immediate Follow-Up

v1 固化完成后，下一阶段才考虑：

- 多 `mixed_read_pct` 扩展
- 更长 duration
- 不同 backend budget
- 更细的 tail latency / throughput 绘图
- 如果需要，再讨论 benchmark 是否演化成更正式的 regression lane
