# Design: Performance Validation Harnesses

## Objective

为当前性能理论模型补齐三组可复跑、可审计、可用于论文引用的正式实验 harness。

这轮设计聚焦三个问题：

1. 前台线性 `k^T M` 模型之外，是否存在稳定的组合调用非线性开销。
2. 端到端 W2 中，原生 POSIX 相比 `shm_only` 多出来的前台残差，是否伴随稳定的硬件事件放大。
3. 当后台排空速率 `mu_out` 被人为压低到小于前台数据产生速率 `lambda_in` 时，Tachyon 的背压阻塞时间与阻塞概率，是否与当前 `R_T` / fluid queue 模型一致。

这套 harness 的目标不是替代论文主 benchmark，也不是临时写几条一次性分析命令。它必须成为仓库内的正式验证入口，能够在后续反复重跑、换参数、补图和复核。

## Scope

### In Scope

- 扩展 `tests/benchmarks/api_k_vector_microbench.cpp`，增加正式的组合调用微基准 case。
- 扩展 `tests/benchmarks/run_api_k_vector_microbench.py`，增加前台非线性开销验证模式与结构化汇总。
- 新增 W2 端到端 `perf stat` runner，采集应用进程侧硬件性能计数器。
- 新增 F4 `tc` 限速 runner，验证 `R_T` / backpressure 预测。
- 为上述三组实验定义稳定的 artifact layout、CSV/JSON 字段与统计口径。
- 为 `R_T` 验证补齐最小必要的背压等待观测量。

### Out Of Scope

- 不修改论文主 suite 的默认执行路径。
- 不把 `perf stat`、`tc` 整形或微基准验证强行塞进 `run_thesis_final_suite.py`。
- 不在本轮重新设计前台 `k` 模型本身的数学形式。
- 不把所有 workload 一次性纳入这套验证 harness；本轮只覆盖 `W2` 和 `F4`。
- 不把 LocalStack / Docker 生命周期管理抽象成新的通用基础设施；继续复用现有 helper。

## Background

当前仓库已经具备三个相关基础，但还没有形成正式验证体系：

1. `api_k_vector_microbench.cpp` 已有单 API 循环 case，并已存在一个事实上的混合 case `mixed_w2_like`，其单次迭代执行 `lseek(fd, 0)` 后接 `write(fd, buf, bytes_per_op)`。
2. 已有若干基于 `perf record` 的分析脚本，可以为写路径和生命周期路径做人工排查，但这些脚本的目标是临时分析，不是稳定实验契约。
3. `run_thesis_final_suite.py` 已能输出 W2/F4 主结果与 runtime telemetry，但还没有“硬件事件解释残差”和“限速验证 `R_T`”这两条正式证据链。

因此，本轮不另起一套独立 benchmark 生态，而是沿着现有二进制和 runner 扩展，把三组实验固化成仓库级默认入口。

## Chosen Design

采用“复用现有执行层，新增三个轻量正式 runner”的设计。

### Why This Design

### Option A: 扩展现有微基准与 benchmark runner（Chosen）

- 优点：复用当前 `json` 输出、warmup 口径、`native_posix/shm_only/tachyon` 环境拼装、artifact 目录约定和 worker/shim 生命周期管理。
- 优点：实验结果天然与现有 `docs/review/`、论文图表和 benchmark run 目录对齐。
- 缺点：必须谨慎维护已有字段兼容性，不能随意改变现有 `api_k_vector_microbench` 契约。

### Option B: 另写独立二进制与脚本

- 优点：实现速度快，临时分析灵活。
- 缺点：会复制环境管理、JSON/CSV 口径和 artifact 结构，长期维护最差。

### Option C: 直接把三组实验并入 thesis 主 suite

- 优点：入口看起来更少。
- 缺点：会把论文主 benchmark、机制验证、硬件解释和网络整形绑成一个大入口，语义混乱。

选择 Option A。

## Harness Overview

本轮引入三个正式 harness：

1. 前台组合调用非线性开销：
   `tests/benchmarks/run_api_k_vector_microbench.py --analysis alternating_write_lseek`
2. W2 端到端硬件计数器：
   `tests/benchmarks/run_w2_perf_stat.py`
3. F4 背压 / `R_T` 限速验证：
   `tests/benchmarks/run_f4_backpressure_tc.py`

这三个入口彼此独立，artifact 各自归档，不共享隐式状态。

## Harness 1: Alternating Write + Lseek Microbenchmark

### Purpose

验证原生 POSIX 在混合调用模式下，单轮 `write + lseek` 的实测耗时是否显著大于独立 `k_write + k_lseek` 之和，并与 `shm_only` 对照。

### Execution Layer

- 扩展 `tests/benchmarks/api_k_vector_microbench.cpp`
- 正式 case 名称定为 `write_lseek_alternating`
- 兼容保留 `mixed_w2_like` 作为旧别名，但新 runner 只使用正式名称

### Per-Iteration Semantics

单次迭代固定执行：

1. `lseek(fd, 0, SEEK_SET)`
2. `write(fd, buf, bytes_per_op)`

一轮迭代即一个 pair，不再把单轮混合迭代误解释成两个独立样本。

### Default Parameters

- `backends = native_posix, shm_only`
- `iterations = 10000`
- `bytes_per_op = 4096`
- `alignment = 4096`
- `warmup_mode = logical_4k`

默认使用 `logical_4k`，因为这组实验要验证稳态组合开销，而不是缺页分配路径。

### Output Contract

执行层继续输出当前基础 JSON 字段：

- `case`
- `iterations`
- `bytes_per_op`
- `alignment_bytes`
- `warmup_mode`
- `baseline_us`
- `measured_us`
- `api_counts`

分析 runner 额外生成结构化汇总：

- `linear_sum_us_per_pair`
- `measured_us_per_pair`
- `nonlinear_penalty_us_per_pair`
- `absolute_penalty_us`
- `penalty_ratio`
- `backend`
- `run_id`

### Acceptance Criteria

- `native_posix` 与 `shm_only` 均能跑通 `write_lseek_alternating`
- 汇总中明确给出独立线性和、混合实测和非线性罚项
- 产物可直接用于表格与论文文字，不需要后手工计算

## Harness 2: W2 End-to-End Perf Stat

### Purpose

为 W2 中线性 `k^T M` 模型外的前台残差提供应用进程侧硬件计数器证据。

### Execution Layer

新增 runner：

- `tests/benchmarks/run_w2_perf_stat.py`

它复用现有 benchmark binary 与 shim/worker 启动方式，但不修改 `run_thesis_final_suite.py` 主流程。

### Fixed Workload Parameters

- `workload = w2_small_random_seek`
- `total_bytes = 536870912`
- `seed = 20260226`
- `fsync_interval_ops = 1000000000`
- `skip_final_fsync = true`

### Backends

只跑：

- `native_posix`
- `shm_only`

这组实验的目标是解释前台残差，因此 `shm_only` 是 Tachyon 前台最干净的代理。

### Perf Scope

`perf stat` 只包裹应用 benchmark 进程，不做系统级 `-a` 采样。

原因：

- 需要隔离应用前台行为；
- 避免把 worker 线程和后台网络活动混入结果；
- 保证 `native_posix` 与 `shm_only` 的可比性。

### Default Perf Events

主事件集：

- `context-switches`
- `branches`
- `branch-misses`
- `L1-dcache-loads`
- `L1-dcache-load-misses`
- `LLC-load-misses`

辅助 sanity 事件：

- `cycles`
- `instructions`
- `page-faults`

### Repeats and Aggregation

- 默认 `repeat = 5`
- 每次 run 单独执行完整 W2

每个 backend 输出：

- `mean`
- `stddev`
- `median`
- `p95`，若样本不足则留空

归一化字段：

- `per_run`
- `per_write_op`
- `per_mib_written`

### Output Contract

run 目录固定包含：

- `results.csv`
- `aggregate_summary.json`
- `analysis.json`
- `perf_raw/`
- `manifest.json`

`analysis.json` 至少包含：

- `delta_context_switches`
- `delta_branch_misses`
- `delta_l1d_load_misses`
- `ratio_context_switches`
- `ratio_branch_misses`
- `ratio_l1d_load_misses`

### Acceptance Criteria

- 两个 backend 均能完成完整 W2 `perf stat` 运行
- 原始 perf 输出与结构化汇总同时保存
- 汇总可直接回答“模型外残差是否伴随硬件事件显著放大”

## Harness 3: F4 Backpressure / R_T Validation with tc

### Purpose

在受控限速条件下，验证当前 `R_T` / fluid queue 模型对阻塞时间和阻塞概率的预测是否合理。

### Execution Layer

新增 runner：

- `tests/benchmarks/run_f4_backpressure_tc.py`

它负责：

1. 跑一轮无整形的 `tachyon` F4 校准；
2. 自动生成限速档位；
3. 在 `lo` 上对 LocalStack 流量做 `tc` 整形；
4. 跑带限速的 F4；
5. 输出理论预测与实测对照。

### Why Limit lo Instead of a Physical NIC

当前对象存储端点是 `127.0.0.1:4566`，LocalStack 与应用在同机。

因此真实上传链路走的是 loopback `lo`。如果去限物理网卡，实验不会真正压住 Tachyon 到 LocalStack 的流量，结论无效。

### Backend Scope

这组实验只跑：

- `tachyon`

`native_posix` 和 `shm_only` 不具备相同的“前台写入池 + 后台排空 + 高低水位门控”机制，不纳入这组验证。

### Calibration and Rate Plan

runner 先跑一轮不整形 F4，估算：

- `lambda_in = logical_write_bytes / foreground_completion_seconds`

然后自动生成默认档位：

- `control_above_lambda = 1.2 * lambda_in`
- `near_threshold = 0.9 * lambda_in`
- `moderate = 0.7 * lambda_in`
- `heavy = 0.5 * lambda_in`

### Required New Observability

现有 counters 不足以稳定表示单次背压阻塞时长，因此本轮需要新增最小观测量：

- `backpressure_wait_episode_count`
- `backpressure_wait_ns_total`
- `backpressure_wait_ns_max`

这三个量应来自 shim 侧，并写入 benchmark 结构化结果中。

### Prediction Contract

runner 固定计算：

- `delta_watermark_bytes = (high_pages - low_pages) * page_size`
- `t_block_pred_configured = delta_watermark_bytes / mu_out_configured`
- `t_block_pred_observed = delta_watermark_bytes / mu_out_observed`
- `p_block_pred = max(0, 1 - mu_out / lambda_in)`

其中：

- `mu_out_configured` 来自 `tc` 设定值
- `mu_out_observed` 来自 runtime telemetry 实测上传速率

### Transport-Layer Boundary

`tc` 限制的是网络层发送速率，而本机 LocalStack 场景仍然经过 TCP 发送缓冲区。

因此在 `mu_out` 刚刚低于 `lambda_in` 的区间里，超出的数据可能先在内核 TCP send buffer 中堆积，而不会立刻让 worker 的 socket write/send 路径阻塞。共享内存页池水位和 shim 背压信号会在发送缓冲逐步填满后才表现出来。

这意味着：

- 短时 run 中，实测 `p_block` 可能低于纯 fluid 模型预测；
- 较长窗口下，这种瞬态效应会被摊薄，观测值应更接近模型；
- runner 的结果解释必须同时保留“按配置速率预测”和“按实测速率预测”两列，避免把 TCP 缓冲瞬态误判成模型失败。

### tc Safety Rules

runner 必须满足以下安全约束：

- 只操作 `lo`
- 只匹配 `dst port 4566`
- 使用固定且可识别的 qdisc/filter handle
- 运行前保存 `tc qdisc show dev lo` 与 `tc filter show dev lo`
- 若发现非本 harness 的既有规则，则直接阻塞退出
- 无论成功失败都在 `finally` 中清理
- 保存清理前后快照

### Output Contract

run 目录固定包含：

- `results.csv`
- `aggregate_summary.json`
- `prediction_vs_observation.json`
- `rate_plan.json`
- `tc_state_before.txt`
- `tc_state_after.txt`
- `manifest.json`

每一行结果至少包含：

- `rate_label`
- `rate_limit_mib_per_s`
- `foreground_completion_seconds`
- `background_object_store_completion_seconds`
- `backpressure_wait_episode_count`
- `backpressure_wait_ns_total`
- `backpressure_wait_ns_max`
- `t_block_pred_configured`
- `t_block_pred_observed`
- `p_block_pred`

### Acceptance Criteria

- 校准 run 和至少一个限速 run 能自动完成
- `tc` 状态快照与清理证据齐全
- 汇总能直接回答“当 `mu_out < lambda_in` 时，阻塞时间和阻塞比例是否按模型方向变化”

## Shared Artifact Rules

三组 harness 统一遵守以下规则：

- 结果根目录固定在 `tests/benchmarks/runs/<run_id>`
- 保留 `manifest.json` 记录完整命令行、build 信息、环境摘要和关键参数
- 所有派生分析结果必须来自结构化 CSV/JSON，而不是要求用户手工读日志
- `/tmp` 禁止作为默认数据目录；默认使用 `tests/benchmarks/runs` 或 `/var/tmp`
- build 默认使用受限并行度；正式 runner 内不得默认执行 `cmake --build ... -j` 无上限构建

## Testing Strategy

### Unit / Contract Tests

- 为 `write_lseek_alternating` 新增现有 `api_k_vector_microbench` 的参数与 JSON 契约测试
- 为 `run_w2_perf_stat.py` 新增参数解析与结果解析测试
- 为 `run_f4_backpressure_tc.py` 新增 rate plan、prediction 计算和 `tc` 命令拼装测试

### Smoke Validation

- `write_lseek_alternating` 在 `native_posix` 和 `shm_only` 各跑一轮小迭代 smoke
- `run_w2_perf_stat.py` 用小 repeat 做一轮 smoke
- `run_f4_backpressure_tc.py` 至少提供一个 `--dry-run` 与一个小规模真实整形 smoke

## Risks and Boundaries

- `perf` 事件名称在不同内核上可能存在别名差异，因此 runner 需要对缺失事件给出清晰报错，而不是静默丢字段。
- `tc` 限速依赖权限与系统环境；若运行环境不允许修改 `lo` 的 qdisc，runner 必须明确返回环境阻塞。
- 端到端 W2 `perf stat` 只能提供物理伴随证据，不能单独构成完整因果证明；论文中应把它表述为“支持组合调用额外耗散的实证证据”。
- `write_lseek_alternating` 只验证一种混合模式；它证明的是“组合调用存在额外成本的实例”，不是对所有 API 组合的普适上界。

## Acceptance Criteria

- 三组正式入口均有稳定路径、参数解析与 artifact 契约。
- Alternating microbenchmark 能输出独立线性和、混合实测和非线性罚项。
- W2 `perf stat` harness 能稳定输出应用进程侧硬件事件统计与结构化对照。
- F4 `tc` harness 能在受控限速下输出 `R_T` 预测与实测对照。
- 所有结果均能以结构化产物直接服务论文和复核，不依赖手工读终端日志。
