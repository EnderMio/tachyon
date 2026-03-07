# H6.b.1 H6-Equivalent 1h Audit

## 提权执行面说明
- 执行时间（UTC）: 2026-03-07T05:48:23Z ~ 2026-03-07T05:54:47Z
- 执行模式: `H6B_EXEC_PLANE=ESCALATED`（见 `/tmp/h6b1_exec_plane.out`）
- 环境加载: `__H6B_ENV_LOADED=0`（见 `/tmp/h6b1_env_check.out`）
- `/dev/shm` 探测: `__SHM_RW_PROBE=1`（见 `/tmp/h6b1_shm_probe.out`）
- 提权命令轨迹: `/tmp/h6b1_escalated_cmd_trace.out`（覆盖 5 条命令矩阵 + `tachyon_recover stats`，均带 `EXEC_PLANE=ESCALATED` 与 `RC`）

## 1 小时窗口配置
- 契约: `CONTRACT_ID=H6B1_EQUIV_1H_V1`
- 目标窗口: `H6B_WINDOW_TARGET_SEC=3600`
- 本轮与 H6.b 的关系: **仅时长目标差异（1h）**，命令矩阵、决策键与判定语义保持一致。
- 实际窗口: `H6B_WINDOW_DURATION_SEC=384`（未达到 3600）

## 命令矩阵与执行结果
1. `bash tests/scripts/test_read_miss_rollback.sh`（5/5 轮通过）
2. `READ_MISS_STRESS_ROUNDS=5 bash tests/scripts/test_read_miss_rollback_stress.sh`（5/5 轮通过）
3. `bash tests/scripts/test_recovery_auto.sh`（5/5 轮通过）
4. `bash tests/scripts/test_backpressure_guard.sh`（5/5 轮通过）
5. `bash tests/scripts/test_crc32_guard.sh`（5/5 轮通过）
6. `./build/src/tachyon_recover stats`（采样 6 次）

## 关键指标
- `H6B_TOTAL_ROUNDS=5`
- `H6B_PASS_ROUNDS=5`
- `H6B_FAIL_ROUNDS=0`
- `H6B_COMMAND_ATTEMPTS=31`
- `H6B_TIMEOUT_COUNT=0`
- `H6B_RETRY_COUNT=0`
- `H6B_RETRY_SUCCESS_COUNT=0`
- `H6B_TIMEOUT_RATE=0.000000`
- `H6B_RETRY_SUCCESS_RATE=1.000000`（按口径：`RETRY_COUNT=0` 记为 `1.0`）
- `H6B_STATS_SAMPLE_COUNT=6`
- `H6B_LOCK_WAIT_SAMPLE_COUNT=0`
- `H6B_LOCK_WAIT_MS_P50/P95/P99/P999=NA`

## 决策与风险
- `H6B_WINDOW_OK=0`
- `H6B_MIN_REGRESSION_OK=0`（`LOCK_WAIT` 样本为 0，按契约强制为 0）
- `H6B_TIMEOUT_RATE_OK=1`
- `H6B_RETRY_STABILITY_OK=1`
- `H6B_READY_FOR_G123=0`
- `H6B_RECOMMENDATION=KEEP_BLOCKED`

结论：本轮不满足进入最终解锁条件，维持阻塞；仅给出 `H6.b.2` 进入建议，`G1/G2/G3` 暂态保持 `LOCKED`。

## 证据索引
- `/tmp/h6b1_git_status_pre.out`
- `/tmp/h6b1_diff_name_pre.out`
- `/tmp/h6b1_exec_plane.out`
- `/tmp/h6b1_env_check.out`
- `/tmp/h6b1_shm_probe.out`
- `/tmp/h6b1_window_run.out`
- `/tmp/h6b1_round_summary.out`
- `/tmp/h6b1_escalated_cmd_trace.out`
- `/tmp/h6b1_stats_samples.out`
- `/tmp/h6b1_metrics_summary.out`
- `/tmp/h6b1_decision.out`
- `/tmp/h6b1_unlock_recommendation.out`
- `/tmp/h6b1_git_status_post.out`
- `/tmp/h6b1_diff_name_post.out`

## H6.b.1.a 时长门控 + wait_ms 采样链路诊断（2026-03-07）

### 执行面与窗口结果
- 执行模式：`H6B1A_EXEC_PLANE=ESCALATED`（`/tmp/h6b1a_exec_plane.out`）
- 环境加载：`__H6B1A_ENV_LOADED=0`（`/tmp/h6b1a_env_check.out`）
- `/dev/shm` 探针：`__SHM_RW_PROBE=1`（`/tmp/h6b1a_shm_probe.out`）
- 窗口：`H6B1A_WINDOW_START_TS=2026-03-07T06:59:20Z`，`H6B1A_WINDOW_END_TS=2026-03-07T07:14:56Z`，`H6B1A_WINDOW_DURATION_SEC=936`，`H6B1A_WINDOW_TARGET_SEC=900`
- 终止原因：`H6B1A_STOP_REASON=duration_target_reached`

### 停止条件诊断（固定轮次 vs 时长门控）
- `ROUND` 摘要行全部携带 `STOP_BASIS=duration_gate`（见 `/tmp/h6b1a_round_summary.out`）。
- 结束行为：`END_TS=... STOP_RULE=duration_gate STOP_REASON=duration_target_reached WINDOW_DURATION_SEC=936 TARGET_SEC=900`。
- 结论：本轮结束依据为时长门控，不存在“固定轮次即停”作为终止条件。

### 采样链路诊断（wait_ms 提取）
- `tachyon_recover stats` 采样总数：`H6B1A_STATS_SAMPLE_COUNT=30`。
- 采样节奏校验：`__H6B1A_STATS_MAX_GAP_SEC=111`（满足“每 180 秒至少 1 次”）。
- `wait_ms` 提取结果：`H6B1A_LOCK_WAIT_SAMPLE_COUNT=0`。
- 实际观测字段：`timeout_ms`、`lease_ms`、`[Stats][Backpressure]...`；未发现 `wait_ms=<number>` token。
- 结论：采样调度链路正常，但 `wait_ms` 指标源字段缺失，导致锁等待样本仍为 0。

### 进入 H6.b.1.b 建议
- `H6B1A_DURATION_GATE_OK=1`
- `H6B1A_STOP_RULE_OK=1`
- `H6B1A_WAIT_SAMPLE_PIPELINE_OK=0`
- `H6B1A_READY_FOR_H6B1B=0`
- `H6B1A_RECOMMENDATION=KEEP_BLOCKED`

建议：暂不进入 `H6.b.1.b`；先补齐 `tachyon_recover stats` 的稳定 wait 指标键（或明确替代键），再更新提取规则并复跑长窗口。

### 本轮证据索引
- `/tmp/h6b1a_git_status_pre.out`
- `/tmp/h6b1a_diff_name_pre.out`
- `/tmp/h6b1a_exec_plane.out`
- `/tmp/h6b1a_env_check.out`
- `/tmp/h6b1a_shm_probe.out`
- `/tmp/h6b1a_escalated_cmd_trace.out`
- `/tmp/h6b1a_window_run.out`
- `/tmp/h6b1a_round_summary.out`
- `/tmp/h6b1a_stats_samples.out`
- `/tmp/h6b1a_metrics_summary.out`
- `/tmp/h6b1a_wait_sample_diag.out`
- `/tmp/h6b1a_decision.out`

### 补充说明（时长与 1 小时关系）
- 本次 `H6.b.1.a` 诊断窗口实际时长为 `936s`（`15m36s`），**小于 1 小时（3600s）**。
- 该结果符合 `H6.b.1.a` 的 900 秒诊断目标，但不能作为“1 小时窗口已完成”的证据。

## H6.b.1.a.1 锁等待样本键与提取规则收敛（2026-03-07）

### 候选键扫描结果
- 扫描样本源：`/tmp/h6b1_stats_samples.out`、`/tmp/h6b1a_stats_samples.out`、`/tmp/h6b1a_window_run.out`、`/tmp/h6b1_window_run.out`（`/tmp/h6b_stats_samples.out` 缺失）。
- `wait_ms=<number>`：命中 `0`。
- `lock_wait_ms=<number>`：命中 `0`。
- `obs_v1.*wait_ms=<number>`：命中 `0`。
- `wait_ns=<number>`：命中 `0`。
- 证据：`/tmp/h6b1a1_source_scan.out`、`/tmp/h6b1a1_candidate_matrix.out`。

### 最终采样口径与提取规则
- `H6B1A1_SOURCE_KEY=OBS_V1_WAIT_MS`
- `H6B1A1_SOURCE_PATTERN=obs_v1.*wait_ms=[0-9]+`
- `H6B1A1_UNIT=ms`
- `H6B1A1_NORMALIZATION_RULE=identity(wait_ms)`
- `H6B1A1_TOTAL_WAIT_SAMPLES=0`（见 `/tmp/h6b1a1_extract_results.out`）。

### 对 H6.b.1.b 的放行/阻塞建议
- `H6B1A1_SOURCE_EVIDENCE_OK=0`
- `H6B1A1_EXTRACTION_RULE_OK=1`
- `H6B1A1_WAIT_SAMPLE_PIPELINE_OK=0`
- `H6B1A1_READY_FOR_H6B1B=0`
- `H6B1A1_RECOMMENDATION=BLOCKED_ENV`
- 唯一阻塞子因：字段缺失（现有证据中未出现 `obs_v1.*wait_ms` 采样字段，且观测开关记录为 `__OBS_ENABLE=<UNSET>`）。
- 下一最小动作：在执行链路中临时导出 `TACHYON_LOCK_OBS_ENABLE=1` 并重跑最小采样窗口，仅产出 `obs_v1.*wait_ms` 证据后再复核放行。

## H6.b.1.a.2 环境解阻与放行判定（2026-03-07）

### 观测开关前后对比证据
- 环境前后值：
  - `/tmp/h6b1a2_env_before.out` -> `TACHYON_LOCK_OBS_ENABLE=<UNSET>`
  - `/tmp/h6b1a2_env_after_export.out` -> `TACHYON_LOCK_OBS_ENABLE=1`
- 最小对照（同命令、提权执行面）：
  - `obs_switch=OFF`：`/tmp/h6b1a2_round3_read_miss_obs_off.out`，`obs_v1.*wait_ms` 命中 `0`
  - `obs_switch=ON`：`/tmp/h6b1a2_round4_read_miss_obs_on.out`，`obs_v1.*wait_ms` 命中 `17`
- 尝试矩阵：`/tmp/h6b1a2_attempt_matrix.out`（共 6 次尝试，最终在提权 + 开关 ON 路径稳定产出样本）。

### `obs_v1.*wait_ms` 扫描与样本计数
- 扫描文件：`/tmp/h6b1a2_source_scan.out`
- 提取汇总：`/tmp/h6b1a2_extract_results.out`
  - `/tmp/h6b1a2_stats_sample_1.out..4.out`：`sample_count=0`
  - `/tmp/h6b1a2_round2_read_miss_single.out`：`sample_count=17`
  - `/tmp/h6b1a2_round3_read_miss_obs_off.out`：`sample_count=0`
  - `/tmp/h6b1a2_round4_read_miss_obs_on.out`：`sample_count=17`
  - `H6B1A2_TOTAL_WAIT_SAMPLES=34`
- 口径约束：仅按 `obs_v1.*wait_ms=<number>` 计数；`timeout_ms`、`lease_ms`、`[Stats][Backpressure]` 仅作 guard 证据，不计入 wait 样本。

### 对 H6.b.1.b 的放行建议
- `H6B1A2_SOURCE_KEY=OBS_V1_WAIT_MS`
- `H6B1A2_OBS_SWITCH_EFFECTIVE=1`
- `H6B1A2_WAIT_SOURCE_EVIDENCE_OK=1`
- `H6B1A2_WAIT_SAMPLE_PIPELINE_OK=1`
- `H6B1A2_READY_FOR_H6B1B=1`
- `H6B1A2_RECOMMENDATION=PROCEED_H6B1B`

结论：`H6.b.1.a.2` 已完成“环境解阻 + 样本链路打通”，建议进入 `H6.b.1.b`。
