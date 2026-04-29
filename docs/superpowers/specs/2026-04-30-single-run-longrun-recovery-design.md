# Design: Single-Run Long-Window Recovery Evidence

## Objective

制作一张可用于论文主证据链的“长时间稳态与恢复”图。该图必须来自同一次连续实验，展示系统在 12 小时高压 workload 下的吞吐量与资源状态，并在同一时间轴上标注故障注入点、恢复窗口和恢复耗时。

本设计明确拒绝把现有 12 小时 LT2 长测和独立 recovery / KE6 drill 拼成一张主证据图。组合证据只能说明两个能力分别存在，不能证明同一次极端运行中的恢复能力。

## Scope

### In Scope

- 扩展 `tests/scripts/run_h6b2_10h_window.sh` 的 `single_session_soak` 路径，使其支持单次长窗内故障、恢复、重启并继续运行。
- 将正式运行目标设为 `H6B2_TARGET_SEC=43200`。
- 将故障注入默认点设为第 6 小时，即 `H6B2_FAULT_INJECT_AT_SEC=21600`。
- 新增长窗恢复事件产物，用于从同一个 run 目录重建时间轴。
- 新增带时间戳的吞吐时序产物，用于从同一个 run 重建 0-12 小时吞吐曲线。
- 扩展 supplement builder，使其只在显式指定的同一 run 内具备长窗、吞吐、资源、压力和恢复事件证据时生成该图。
- 输出图表数据 CSV 和 SVG，并保留 source provenance。

### Out Of Scope

- 不使用既有 `F15/F16` 的 12 小时 LT2 数据与 `F20/F21/F25` 的独立恢复数据拼图。
- 不改变 `short_matrix_loop`、KE6 fault matrix 或 `test_recovery_auto.sh` 的既有语义。
- 不重写长窗 runner；本轮只扩展 `single_session_soak` 这条正式长稳路径。
- 不要求本轮提交实际跑完 12 小时实验。实现提交需要支持和验证短窗 smoke，正式 12 小时证据由后续运行产物封存。

## Current State

仓库已有三块相关能力：

- `run_h6b2_10h_window.sh` 已有 `single_session_soak`，语义是单 worker、单 SHM、全程不重置。
- `run_h6b2_10h_window.sh` 已输出 `bench_samples.log`、`pool_timeseries.csv`、`mechanism_timeseries.csv`、`tail_latency_timeseries.csv`、`decision.out`。
- `test_recovery_auto.sh` 已输出 recovery lifecycle 事件和阶段耗时，但它是独立 recovery drill，不是长窗 workload 中的同一次 run。

现有 `H6B2_FAULT_INJECT_MODE=kill_worker` 只把 worker 杀掉并让长窗受控失败。它能证明故障被观测，但不能证明恢复后继续稳态运行。因此本轮需要把故障处理从“受控终止”升级为“受控恢复并继续”。

另一个现状约束是：`bench_samples.log` 当前没有稳定时间戳，只能服务 run 级均值和聚合；它不能单独作为 0-12 小时吞吐曲线的数据源。因此本轮必须新增 timestamped throughput artifact，而不是把现有 `bench_samples.log` 误当成时序文件。

## Chosen Design

采用“扩展 H6B2 single-session 状态机”的方案。

在 `single_session_soak` 主循环中加入一次性 fault-recovery 状态：

1. 正常启动 worker、pool sampler、runtime guard 和 benchmark rounds。
2. 当 `elapsed >= H6B2_FAULT_INJECT_AT_SEC` 且尚未注入故障时，等待当前成功 round 完成，在下一 round 开始前进入 fault-recovery block。
3. 记录 `fault_inject_start`，对当前 worker 执行 `kill -9`。
4. 等待 worker 确认退出，记录 `fault_inject_done`。
5. 等待 owner takeover 条件满足，记录 `restart_takeover_ready`。
6. 执行 `tachyon_recover recover-orphans`，记录 `recover_start` 和 `recover_done`。
7. 重新启动 `tachyon_worker`，使用同一个 `TACHYON_SHM_NAME` 和 run 目录。
8. 等待系统回到 `READY`，记录 `worker_ready_after_recovery`，并校验 owner session 已切换。
9. 继续执行原有 benchmark round、采样和 guard 逻辑直到 `H6B2_TARGET_SEC` 到达。

这条新路径不得复用旧 `H6B2_FAULT_INJECT_MODE=kill_worker` 的 fail-fast 结果分类。旧模式在 worker 消失后会把 run 标为 `FAULT_INJECTED` 并返回失败；本设计需要新增长窗恢复模式，建议命名为 `H6B2_LONGRUN_RECOVERY_ENABLE=1`，并在该模式下由主 loop 同步执行 kill、recover、restart 和继续运行。

`tachyon_recover recover-orphans` 必须在和原 run 一致的 `TACHYON_SHM_NAME`、S3 endpoint/bucket/credential、recover retry 设置下运行。裸 `tachyon_recover` 或 `tachyon_recover stats` 不能视为恢复动作。

worker 重启前必须处理 owner takeover 语义：

- `recover-orphans` 前记录 killed owner 状态。
- takeover wait 计入恢复窗口。
- 新 worker READY 后记录新的 owner pid/session。
- 若 session 未切换或 READY 不可信，`H6B2_SINGLE_RUN_RECOVERY_EVIDENCE_OK` 不得为 1。

如果 recovery 或 restart 失败，runner 以 `KEEP_BLOCKED` 或 `BLOCKED_ENV` 退出，并在 `decision.out` 中明确失败阶段。它不得伪造恢复完成或继续生成主证据图。

## Time And Pressure Semantics

本图的统一时间零点为 `START_EPOCH`。所有图源必须能转换到同一个 `elapsed_sec` / `elapsed_hours` 坐标。

新增吞吐时序文件：

- `bench_timeseries.csv`

`bench_timeseries.csv` 字段：

- `run_id`
- `round`
- `sample_epoch`
- `sample_utc`
- `elapsed_sec`
- `elapsed_hours`
- `workload`
- `read_mbps`
- `write_mbps`
- `read_iops`
- `write_iops`
- `throughput_mib_per_s`
- `elapsed_seconds`
- `source_log`

`bench_samples.log` 可以继续作为兼容聚合输入，但 `F26` 吞吐曲线必须使用 `bench_timeseries.csv` 或同等 timestamped contract。

“高压 workload”不能只由目标时长推断。正式证据需要在故障前窗口和恢复后窗口都满足最小压力证据。建议默认窗口为故障点前后各 10 分钟，可由实现暴露为环境变量。

压力证据字段写入 `decision.out`：

- `H6B2_PRESSURE_EVIDENCE_BEFORE_FAULT_OK`
- `H6B2_PRESSURE_EVIDENCE_AFTER_RECOVERY_OK`
- `H6B2_PRESSURE_EVIDENCE_WINDOW_SEC`
- `H6B2_PRESSURE_EVIDENCE_SUMMARY`

压力证据可以来自同一 run 的 `pool_timeseries.csv`、`mechanism_timeseries.csv` 和 `runtime_guard_timeseries.csv`，至少应覆盖以下一类有效信号：

- dirty / used pages 在窗口内达到非零且有回收波动。
- mpu queue pending/inflight 在窗口内出现非零。
- backpressure gate 或 worker backpressure counters 在窗口内出现有效事件。
- upload/read-miss/remote closeout backlog 在窗口内出现非零。

如果故障点处于空闲窗口，即使 recover 成功，也只能标为缺少高压证据；builder 不得生成主证据图。

## Artifact Contract

新增文件：

- `fault_recovery_timeline.csv`
- `fault_recovery_events.jsonl`
- `bench_timeseries.csv`

`fault_recovery_timeline.csv` 字段：

- `run_id`
- `event`
- `elapsed_sec`
- `elapsed_hours`
- `unix_epoch`
- `phase`
- `duration_sec`
- `worker_pid`
- `result`
- `annotation`

必要事件：

- `run_start`
- `worker_ready_initial`
- `fault_inject_start`
- `fault_inject_done`
- `restart_takeover_ready`
- `recover_start`
- `recover_done`
- `worker_restart_start`
- `worker_ready_after_recovery`
- `post_recovery_benchmark_ok`
- `run_end`

`decision.out` 新增字段：

- `H6B2_LONGRUN_RECOVERY_ENABLED`
- `H6B2_FAULT_INJECT_AT_SEC`
- `H6B2_FAULT_RECOVERY_TIMELINE_FILE`
- `H6B2_FAULT_RECOVERY_EVENT_FILE`
- `H6B2_FAULT_RECOVERY_RESULT`
- `H6B2_FAULT_RECOVERY_DURATION_SEC`
- `H6B2_FAULT_RECOVERY_TAKEOVER_WAIT_SEC`
- `H6B2_FAULT_RECOVERY_OWNER_SESSION_BEFORE`
- `H6B2_FAULT_RECOVERY_OWNER_SESSION_AFTER`
- `H6B2_POST_RECOVERY_ROUNDS`
- `H6B2_BENCH_TIMESERIES_FILE`
- `H6B2_PRESSURE_EVIDENCE_BEFORE_FAULT_OK`
- `H6B2_PRESSURE_EVIDENCE_AFTER_RECOVERY_OK`
- `H6B2_PRESSURE_EVIDENCE_WINDOW_SEC`
- `H6B2_PRESSURE_EVIDENCE_SUMMARY`
- `H6B2_SINGLE_RUN_RECOVERY_EVIDENCE_OK`

兼容性要求：

- 不删除现有字段。
- 不改变已有 `bench_samples.log` 行格式。
- 不改变已有 `pool_timeseries.csv`、`mechanism_timeseries.csv` 字段。
- 新图表 builder 只能消费新增文件和已有同 run 产物，不能从历史 bundle 隐式补齐缺失字段。

## Figure Design

新增 SVG 建议命名：

- `docs/review/paper_supplement_bundle/figures/f26_single_run_longrun_recovery.svg`

新增数据表建议命名：

- `docs/review/paper_supplement_bundle/data/F26_single_run_longrun_recovery.csv`

图分三层：

1. Throughput lane
   - x 轴：elapsed hours，范围覆盖 0 到至少 12。
   - y 轴：由 `bench_timeseries.csv` 派生的 per-round throughput / read-write MB/s。
   - 标注第 6 小时故障点和恢复结束点。

2. Resource lane
   - 来自同一 run 的 `pool_timeseries.csv` 与 `mechanism_timeseries.csv`。
   - 展示 `used_pages` / `dirty_pages` / `free_pages` 和关键 queue/backpressure 指标。
   - 恢复窗口内用半透明 band 标出。

3. Recovery lane
   - 来自 `fault_recovery_timeline.csv`。
   - 显示 `fault_inject_done -> worker_ready_after_recovery` 的恢复耗时。
   - 标出 post-recovery benchmark 恢复确认点。

图题和图注必须写明：

- single run
- same run directory
- same telemetry clock
- fault injection at 6 h
- recovery duration from the same run

## Builder Source Contract

`F26` 不走隐式 auto-discovery。builder 必须通过显式参数或环境变量接收 run 目录，建议入口名：

- CLI: `--single-run-longrun-recovery-dir <run_dir>`
- 环境变量 fallback: `H6B2_LONGRUN_RECOVERY_RUN_DIR=<run_dir>`

`F26` 生成前必须验证：

- `decision.out`、`bench_timeseries.csv`、`pool_timeseries.csv`、`mechanism_timeseries.csv`、`fault_recovery_timeline.csv` 都位于同一个 run directory 下。
- `decision.out` 中 `H6B2_SINGLE_RUN_RECOVERY_EVIDENCE_OK=1`。
- `H6B2_WINDOW_OK=1` 且 `H6B2_TARGET_SEC >= 43200`，除非 builder 显式处于 test/smoke fixture 模式。
- `H6B2_FAULT_INJECT_AT_SEC=21600`，除非 builder 显式处于 test/smoke fixture 模式。
- `H6B2_PRESSURE_EVIDENCE_BEFORE_FAULT_OK=1`。
- `H6B2_PRESSURE_EVIDENCE_AFTER_RECOVERY_OK=1`。

如果任一条件不满足，builder 可以写缺证据诊断 CSV，但不得输出主证据 SVG。

## Acceptance Criteria

- 短窗 smoke 可用较小参数验证同一状态机，例如 `H6B2_TARGET_SEC=120`、`H6B2_FAULT_INJECT_AT_SEC=60`。
- smoke run 生成 `fault_recovery_timeline.csv`、`fault_recovery_events.jsonl` 和 `bench_timeseries.csv`。
- smoke run 在故障后执行 recover、重启 worker，并至少完成一个 post-recovery benchmark round。
- `decision.out` 中 `H6B2_SINGLE_RUN_RECOVERY_EVIDENCE_OK=1` 只在同一 run 同时满足以下条件时出现：
  - 达到目标窗口。
  - 故障已注入。
  - `tachyon_recover recover-orphans` 完成。
  - takeover wait 已计入恢复窗口。
  - worker 重启后 READY。
  - owner session 切换可信。
  - 故障后至少一个 benchmark round 成功。
  - 同一 run 存在 timestamped 吞吐、资源和恢复时间线数据。
  - 故障前后压力证据均满足。
- builder 在缺少这些条件时不生成 `F26` 图，或生成明确的缺证据记录而不是拼接旧证据。
- 正式论文证据必须来自 `H6B2_TARGET_SEC=43200`、`H6B2_FAULT_INJECT_AT_SEC=21600` 的完成 run。

## Risks And Controls

- 风险：恢复期间 benchmark round 正在运行，可能产生前台失败。
  - 控制：故障注入只发生在 round 边界，沿用 `single_session:done:ok=1` 后的安全点。
- 风险：恢复工具对活跃 owner 判断仍处于 takeover 等待期。
  - 控制：timeline 记录 recover start、takeover wait 和 recover done；失败不被压成 PASS。
- 风险：runner 继续运行但 telemetry clock 不一致。
  - 控制：所有新增事件都记录 unix epoch 与 elapsed sec，并以 `START_EPOCH` 为统一零点。
- 风险：吞吐图缺少真实时间轴。
  - 控制：新增 `bench_timeseries.csv`，`bench_samples.log` 只保留聚合兼容用途。
- 风险：故障注入时系统并不处于高压状态。
  - 控制：`H6B2_SINGLE_RUN_RECOVERY_EVIDENCE_OK` 依赖故障前后压力窗口证据。
- 风险：正式 12 小时运行成本高。
  - 控制：实现阶段使用短窗 smoke 验证状态机和图表生成，正式证据单独运行并封存 artifact。

## Implementation Order

1. 为 `run_h6b2_10h_window.sh` 增加短窗可测的 fault-recovery 状态机测试。
2. 实现新增事件文件、`bench_timeseries.csv` 和 `decision.out` 字段。
3. 扩展 `single_session_soak`，在成功 round 边界执行 kill、takeover wait、`recover-orphans`、restart、继续运行。
4. 实现故障前后压力窗口判定，并把判定写入 `decision.out`。
5. 增加 builder 单元测试，要求 `F26` 只接受显式指定的同一 run 证据。
6. 实现 `F26` 数据导出和 SVG 生成。
7. 跑短窗 smoke 验证。
8. 后续用正式 12 小时参数运行并提交/封存产物。
