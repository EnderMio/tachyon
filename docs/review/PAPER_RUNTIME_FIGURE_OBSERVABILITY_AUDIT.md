# 论文运行过程图可观测性盘点

更新时间: 2026-04-18

## 0. 盘点范围

本文件对应 `~/论文补图清单.md` 中依赖运行时原始证据的图项，回答的问题是：

- 当前仓库里的真实 run 产物，是否已经足够直接画图。
- 已经画出来的图，证据口径是否干净。
- 还没画的图，到底缺的是哪一级原始导出。

本轮复核后，运行过程相关图项已经全部有真实图和对应数据出口。`F14–F25`、`X1–X4`、`X8`、`X10` 都已经纳入主包，不再存在“图项定义了，但当前仓库没有可直接落图证据”的缺口。

## 1. 当前已经确认的证据面

### 1.1 runtime telemetry smoke 单次 run 时序面

代表性路径：

- `tests/benchmarks/runs/runtime_telemetry_smoke_thesis_triplet_v1`
- `tests/benchmarks/runs/runtime_telemetry_smoke_realworld`
- `docs/review/paper_supplement_bundle/data/F14_runtime_overview.csv`
- `docs/review/paper_supplement_bundle/data/F17_sync_sequence_timeseries.csv`
- `docs/review/paper_supplement_bundle/data/F18_epoch_progress_timeseries.csv`
- `docs/review/paper_supplement_bundle/data/F19_barrier_window_timeseries.csv`
- `docs/review/paper_supplement_bundle/data/X1_sequential_single_run_timeseries.csv`
- `docs/review/paper_supplement_bundle/data/X2_random64k_single_run_timeseries.csv`
- `docs/review/paper_supplement_bundle/data/X3_mixed_single_run_timeseries.csv`
- `docs/review/paper_supplement_bundle/data/X4_pipeline_transform_single_run_timeseries.csv`

这组证据已经包含：

- 应用推进时序
- `sync_request_seq` / `sync_ack_seq` / `sync_gap`
- `max_write_epoch` / `max_committed_epoch` / `commit_lag`
- 页池状态
- 后台队列状态
- marker 级阶段标记

它们不是后处理硬拼，而是 `runtime_telemetry_manifest.json` + 结构化 `runtime_telemetry/*` 导出整理出来的 bundle 数据。

### 1.2 LT2 12h 长测资源与后台机制面

代表性路径：

- `.tachyon-validation/longtests/lt2_acceptance_12h_worker_split_20260413_230436/runs/lt2_acceptance_12h_worker_split_20260413_230436_gt_shm_read50_write50/pool_timeseries.csv`
- `.tachyon-validation/longtests/lt2_acceptance_12h_worker_split_20260413_230436/runs/lt2_acceptance_12h_worker_split_20260413_230436_gt_shm_read50_write50/mechanism_timeseries.csv`
- `docs/review/paper_supplement_bundle/data/F15_frontend_resource_evolution.csv`
- `docs/review/paper_supplement_bundle/data/F16_backend_writeback_evolution.csv`

这组证据已经覆盖：

- `used_pages/free_pages/dirty_pages/pinned_pages`
- `backpressure_gate_state`
- `backpressure_high_pages/backpressure_low_pages`
- `mpu_queue_pending/mpu_queue_inflight`
- `event_read_miss_total/range_get_requests/range_get_bytes/upload_part_requests`

`F15/F16` 现在不只是有 SVG，连 bundle 级 CSV 也已经补齐，索引和产物一致。

### 1.3 recovery 生命周期事件面

代表性路径：

- `.tachyon-validation/recovery_smokes/runtime_telemetry_recovery_smoke_v3/lifecycle_events.jsonl`
- `.tachyon-validation/recovery_smokes/runtime_telemetry_recovery_smoke_v3/lifecycle_summary.json`
- `docs/review/paper_supplement_bundle/data/F21_recovery_convergence_timeline.csv`
- `docs/review/paper_supplement_bundle/data/F25_recovery_stage_durations.csv`

这组证据已经包含：

- recover 前后关键事件时间戳
- `session_id`
- `system_state`
- `sync_request_seq` / `sync_ack_seq` / `sync_gap`
- `max_write_epoch` / `max_committed_epoch` / `commit_lag`
- recover / verify / restart_ready 等阶段耗时摘要

因此，恢复相关图已经不再停留在 phase snapshot 级别。

### 1.4 KE6 runtime 故障生命周期面

代表性路径：

- `.tachyon-validation/ke6_smokes/runtime_telemetry_ke6_runtime_netem_pass_v2/result.json`
- `.tachyon-validation/ke6_smokes/runtime_telemetry_ke6_runtime_netem_pass_v2/*/lifecycle_events.jsonl`
- `docs/review/paper_supplement_bundle/data/F20_fault_injection_timeline.csv`
- `docs/review/paper_supplement_bundle/figures/x5_ke6_fault_heatmap.svg`

这组证据已经包含：

- scenario 元数据
- fault class / fault stage / observed stage
- 事件时间线
- 故障暴露前后的状态快照字段

所以 `F20` 和 `X5` 现在都有独立证据面。

### 1.5 W4 offset 访问轨迹面

代表性路径：

- `tests/benchmarks/runs/v2_protocol/paper_t3_w4_r1_20260416/suite_runs/w4/*/logs/tachyon_single_update_*.events.jsonl`
- `docs/review/paper_supplement_bundle/data/F23_workingset_offset_heatmap.csv`
- `docs/review/paper_supplement_bundle/figures/f23_workingset_offset_heatmap.svg`

这组证据已经包含：

- `ts_us`
- `phase`
- `offset_bytes`
- `length_bytes`
- `mode=update`

因此，`F23` 不再依赖日志文本硬抠，而是直接建立在结构化 `events.jsonl` 上。

### 1.6 working-set × sync-frequency 联合 sweep 面

代表性路径：

- `tests/benchmarks/runs/paper_x8_joint_sweep_v1/sweep_summary.csv`
- `tests/benchmarks/runs/paper_x8_joint_sweep_v1/sweep_summary.json`
- `docs/review/paper_supplement_bundle/data/X8_workingset_sync_heatmap.csv`
- `docs/review/paper_supplement_bundle/figures/x8_workingset_sync_heatmap.svg`

这组证据已经包含：

- `working_set_mib = 8,16,24,32`
- `fsync_interval_ops = 0,1,8,32`
- 每格 3 次 measured run 的均值
- 吞吐
- 同步等待
- 平均延迟
- p99

因此，`X8` 现在不再是把两条单轴 sweep 硬拼成二维图，而是真实联合 sweep。

## 2. 逐项结论

### F14 运行总览图组

- 结论：已可直接画，且已纳入主包。
- 当前资产：`data/F14_runtime_overview.csv`、`figures/f14_runtime_overview.svg`
- 证据说明：当前导出已经改为统一时间基准，零点为写阶段开始。图内包含阶段条带、应用推进、写尾延迟、读尾延迟、同步等待、页池状态、确认收敛、后台队列七个观测块。页池与后台队列按离散采样点展示，不再用连续折线暗示未观测到的中间过程。

### F15 前端资源演化图组

- 结论：已可直接画，且已纳入主包。
- 当前资产：`data/F15_frontend_resource_evolution.csv`、`figures/f15_frontend_resource_evolution.svg`
- 证据说明：来自 LT2 `pool_timeseries.csv` 的结构化导出，已经覆盖页池占用、脏页积压、背压高低水位与 gate 状态。

### F16 后台写回演化图组

- 结论：已可直接画，且已纳入主包。
- 当前资产：`data/F16_backend_writeback_evolution.csv`、`figures/f16_backend_writeback_evolution.svg`
- 证据说明：来自 LT2 `mechanism_timeseries.csv` 的结构化导出，已经覆盖后台队列、上传并发、读 miss、range get 和 upload part 请求速率。

### F17 同步序列推进图组

- 结论：已可直接画，且已纳入主包。
- 当前资产：`data/F17_sync_sequence_timeseries.csv`、`figures/f17_sync_sequence.svg`
- 证据说明：`sync_request_seq` / `sync_ack_seq` / `sync_gap` 现已统一到与 F14 相同的单调时钟基准，零点为写阶段开始，不再沿用页池采样器自己的相对时间。

### F18 页面版本推进图组

- 结论：已可直接画，且已纳入主包。
- 当前资产：`data/F18_epoch_progress_timeseries.csv`、`figures/f18_epoch_progress.svg`
- 证据说明：`max_write_epoch` / `max_committed_epoch` / `commit_lag` 现已统一到与 F14 相同的单调时钟基准，零点为写阶段开始，不再沿用页池采样器自己的相对时间。

### F19 同步边界收敛图组

- 结论：已可直接画，且已纳入主包。
- 当前资产：`data/F19_barrier_window_timeseries.csv`、`figures/f19_barrier_window.svg`
- 证据说明：当前截取 barrier 局部时间窗时，已经改为直接使用应用事件的单调时钟来计算 `barrier start/end`，并把页池与后台样本统一投影到同一写阶段起点时间基准上，不再混用不同来源各自的相对时间轴。

### F20 故障注入演化图组

- 结论：已可直接画，且已纳入主包。
- 当前资产：`data/F20_fault_injection_timeline.csv`、`figures/f20_fault_injection_timeline.svg`
- 证据说明：当前使用的是 runtime KE6 lifecycle 事件链，不再只是 scenario 级结果表。

### F21 恢复收敛图组

- 结论：已可直接画，且已纳入主包。
- 当前资产：`data/F21_recovery_convergence_timeline.csv`、`figures/f21_recovery_convergence.svg`
- 证据说明：当前使用的是 recovery lifecycle 事件链，可以直接展示 `SYNCING`、recover、verify、restart_ready 的收敛过程。

### F23 工作集/偏移访问热力图

- 结论：已可直接画，且已纳入主包。
- 当前资产：`data/F23_workingset_offset_heatmap.csv`、`figures/f23_workingset_offset_heatmap.svg`
- 证据说明：当前直接使用 W4 `tachyon_single_update_*.events.jsonl` 的结构化 `ts_us/phase/offset_bytes/length_bytes` 事件，按归一化执行时间 × 文件偏移聚合，不再依赖文本日志。

### F24 对象请求组成图

- 结论：已可直接画，且已纳入主包。
- 当前资产：`data/F24_object_request_mix.csv`、`figures/f24_object_request_mix.svg`
- 证据说明：当前图已经能稳定展示对象请求数量组成。
- 口径边界：它现在不是 upload bytes 分布图，也不是 part-size 分布图。若正文主张写到这两层，需要额外导出。

### F25 恢复子阶段耗时图

- 结论：已可直接画，且已纳入主包。
- 当前资产：`data/F25_recovery_stage_durations.csv`、`figures/f25_recovery_stage_durations.svg`
- 证据说明：当前直接来自 `lifecycle_summary.json` 中的 recover / verify / restart_ready 等结构化阶段耗时。

### X1 单次 run 时序图：sequential

- 结论：已可直接画，且已纳入主包。
- 当前资产：`data/X1_sequential_single_run_timeseries.csv`、`figures/x1_sequential_single_run.svg`

### X2 单次 run 时序图：random64k

- 结论：已可直接画，且已纳入主包。
- 当前资产：`data/X2_random64k_single_run_timeseries.csv`、`figures/x2_random64k_single_run.svg`

### X3 单次 run 时序图：mixed

- 结论：已可直接画，且已纳入主包。
- 当前资产：`data/X3_mixed_single_run_timeseries.csv`、`figures/x3_mixed_single_run.svg`

### X4 单次 run 时序图：pipeline_transform

- 结论：已可直接画，且已纳入主包。
- 当前资产：`data/X4_pipeline_transform_single_run_timeseries.csv`、`figures/x4_pipeline_transform_single_run.svg`

### X10 异常样本个例图

- 结论：已可直接画，且已纳入主包。
- 当前资产：`data/X10_abnormal_sample_snapshots.csv`、`figures/x10_abnormal_sample_snapshots.svg`
- 证据说明：当前使用 `runtime_netem_blackhole` 的 runtime KE6 lifecycle 样本，不展示抽象结果表，而展示 `before_kill/after_kill/after_recover/after_restart_ready` 四个关键快照状态，字段来自同一条 `result.json + lifecycle_events.jsonl + phase_snapshots/*` 证据链。

### X8 工作集规模 × 同步频率二维热力图

- 结论：已可直接画，且已纳入主包。
- 当前资产：`data/X8_workingset_sync_heatmap.csv`、`figures/x8_workingset_sync_heatmap.svg`
- 证据说明：当前使用 `paper_x8_joint_sweep_v1` 的真实联合 sweep，直接测量 `working_set_mib × fsync_interval_ops` 的二维点阵，并在图中分别展示吞吐和同步等待。

## 3. 汇总结论

### 已经纳入主包

- `F14`
- `F15`
- `F16`
- `F17`
- `F18`
- `F19`
- `F20`
- `F21`
- `F24`
- `F25`
- `F23`
- `X1`
- `X2`
- `X3`
- `X4`
- `X8`
- `X10`

## 4. 下一最小动作

当前这一组运行过程相关补图已经全部有真实证据和主包落点。下一轮如果还要增强，不再是“补缺项”，而是提高说服力：

1. 为 `X8` 扩更多工作集或 barrier 频率点位，增强二维边界图分辨率。
2. 为 `F23` 增加更多 W4 trace 变体，展示不同访问形态而不只是一条 representative trace。
