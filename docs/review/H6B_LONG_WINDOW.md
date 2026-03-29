# H6.b.1 H6-Equivalent 1h Audit

> Historical record from an earlier H6 review cycle. Keep this file for audit context only, it is not active contributor guidance or a current execution checklist.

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

## H6.b.1.b.0 10 分钟短窗预检（2026-03-07）

### 执行面与窗口结果
- 执行模式：`H6B1B0_EXEC_PLANE=ESCALATED`（见 `/tmp/h6b1b0_escalated_cmd_trace.out` 与 `/tmp/h6b1b0_window_run.out`）。
- 窗口：`WINDOW_TARGET_SEC=600`，`WINDOW_DURATION_SEC=624`，满足 10 分钟短窗要求。
- 轮次与通过：`TOTAL_ROUNDS=4`，`PASS_ROUNDS=0`，`FAIL_ROUNDS=4`。
- 命令层统计：`COMMAND_ATTEMPTS=24`，`COMMAND_FAILURES=16`。

### 最小命令矩阵观察
- `bash tests/scripts/test_read_miss_rollback.sh`：多轮 `RC=0`。
- `READ_MISS_STRESS_ROUNDS=5 bash tests/scripts/test_read_miss_rollback_stress.sh`：每轮汇总 `pass=0 fail=5`。
- `bash tests/scripts/test_recovery_auto.sh`：稳定报错 `pool usage did not exceed 0 within 20s`。
- `bash tests/scripts/test_backpressure_guard.sh`：未观察到 `enter_throttled`，并出现 `fopen(write) failed: Too many open files`。
- `bash tests/scripts/test_crc32_guard.sh`：出现 `fopen: Too many open files`。
- `./build/src/tachyon_recover stats`：`STATS_SAMPLE_COUNT=4`，采样窗口内均可读。

### 指标与决策
- `H6B1B0_WINDOW_OK=1`
- `H6B1B0_PIPELINE_OK=0`
- `H6B1B0_TIMEOUT_SIGNAL_OK=1`
- `H6B1B0_RETRY_SIGNAL_OK=1`
- `H6B1B0_READY_FOR_H6B1B=0`
- `H6B1B0_RECOMMENDATION=KEEP_BLOCKED`
- `H6B1B0_LOCK_WAIT_SAMPLE_COUNT=0`

结论：本轮仅完成 10 分钟提权面预检，不替代 `H6.b.1.b` 正式 1 小时等价审计；当前命令矩阵未稳定通过，维持阻塞。

### 风险与下一最小动作
- 唯一阻塞子因：`PIPELINE_UNSTABLE_UNDER_ESCALATED_WINDOW`。
- 证据摘要：`read_miss_stress` 持续失败，`recovery_auto` 无有效池占用增长，`backpressure_guard/crc32_guard` 出现 `Too many open files`。
- 下一最小动作：先执行 1 轮受控诊断（逐命令采集 FD 快照与首个报错栈），定位 `read_miss_stress` 首故障点后再决定是否进入 `H6.b.1.b` 1 小时窗口。

### 本轮证据索引
- `/tmp/h6b1b0_git_status_pre.out`
- `/tmp/h6b1b0_diff_name_pre.out`
- `/tmp/h6b1b0_env_check.out`
- `/tmp/h6b1b0_shm_probe.out`
- `/tmp/h6b1b0_window_run.out`
- `/tmp/h6b1b0_round_summary.out`
- `/tmp/h6b1b0_escalated_cmd_trace.out`
- `/tmp/h6b1b0_stats_samples.out`
- `/tmp/h6b1b0_metrics_summary.out`
- `/tmp/h6b1b0_decision.out`
- `/tmp/h6b1b0_next_action.out`
- `/tmp/h6b1b0_git_status_post.out`
- `/tmp/h6b1b0_diff_name_post.out`

## H6.b.1.b.2 同轮补丁闭环（2026-03-07）

### 前置复现与根因假设
- 复现证据：`/tmp/h6b1b2_repro.out` 命中 `fopen(write) failed: Too many open files`。
- 根因假设：Worker 启动阶段 `sync_s3_to_registry` 预加载 S3 元数据时可耗尽 `FileRegistry` 槽位（`max_files=1024`），导致新的运行时写入文件名无法 `create_or_get`，Shim 在写路径返回 `EMFILE`。

### 最小补丁摘要
- 修改文件：`src/worker/s3_worker.cpp`。
- 修改点：`sync_s3_to_registry` 增加预加载预算与保留槽位策略。
  - 新增 `reserve_slots=max(64,max_files/4)`（上限 `max_files-1`）与 `preload_budget=max_files-reserve_slots`。
  - 创建前先 `registry.find`，仅当新建条目时消耗预算。
  - 达到预算后停止继续预加载并打印保留槽位日志。
- 目标：防止启动预同步挤占全部槽位，从而消解运行时新文件写入链路上的 `EMFILE`。

### 同轮回归结果（提权执行）
- `bash tests/scripts/test_read_miss_rollback.sh` -> `RC=0`
- `READ_MISS_STRESS_ROUNDS=5 bash tests/scripts/test_read_miss_rollback_stress.sh` -> `RC=0`
- `bash tests/scripts/test_recovery_auto.sh` -> `RC=0`
- `bash tests/scripts/test_backpressure_guard.sh` -> `RC=0`
- `bash tests/scripts/test_crc32_guard.sh` -> `RC=0`
- `source tachyon.env; ./build/src/tachyon_recover stats` -> `RC=0`
- `Too many open files` 扫描：补丁前命中 `1`（复现文件），补丁后矩阵日志命中 `0`（见 `/tmp/h6b1b2_marker_scan.out`）。

### 决策
- `H6B1B2_PATCH_APPLIED=1`
- `H6B1B2_MATRIX_OK=1`
- `H6B1B2_EMFILE_CLEARED=1`
- `H6B1B2_ROOT_CAUSE_FIXED=1`
- `H6B1B2_READY_FOR_H6B1B=1`
- `H6B1B2_RECOMMENDATION=READY_FOR_H6B1B`

结论：`H6.b.1.b.2` 已完成“补丁落地 + 回归验证 + 决策闭环”，建议进入 `H6.b.1.b` 后续长窗审计；本轮不形成 `H6.b.2` 或 `UNLOCK_G1` 结论。

### 本轮证据索引
- `/tmp/h6b1b2_git_status_pre.out`
- `/tmp/h6b1b2_diff_name_pre.out`
- `/tmp/h6b1b2_env_check.out`
- `/tmp/h6b1b2_shm_probe.out`
- `/tmp/h6b1b2_repro.out`
- `/tmp/h6b1b2_patch_summary.out`
- `/tmp/h6b1b2_read_miss_single.out`
- `/tmp/h6b1b2_read_miss_stress.out`
- `/tmp/h6b1b2_recovery_auto.out`
- `/tmp/h6b1b2_backpressure_guard.out`
- `/tmp/h6b1b2_crc32_guard.out`
- `/tmp/h6b1b2_stats.out`
- `/tmp/h6b1b2_marker_scan.out`
- `/tmp/h6b1b2_metrics_summary.out`
- `/tmp/h6b1b2_decision.out`
- `/tmp/h6b1b2_next_action.out`

## H6.b.1.b.3 封板与证据链对齐（2026-03-07）

### 对齐目标
- 修复 `H6.b.1.b.2` 的流程阻塞点：封板字段未覆盖最终补丁集，且 post 证据快照未完整锚定最终工作区状态。
- 本轮不改业务代码，仅完成证据链与封板映射对齐，恢复可审计性。

### 对齐前后差异说明
- 对齐前，来自 earlier audit feedback：`patch_summary`/post 快照与最终代码状态存在时间线断层，`src/shim/shim.cpp` 未纳入封板映射。
- 对齐后（本轮）：
  - 以当前工作区快照重建 `git_status_pre/post` 与 `diff_name_pre/post`；
  - 重新固定补丁范围文件清单，显式包含 `src/shim/shim.cpp`、`src/worker/s3_worker.cpp`、`docs/review/H6B_LONG_WINDOW.md`；
  - 在 `TASK.md` 反馈区回填 `CARRYOVER_FILES/HUNK_OWNERSHIP`，覆盖最终补丁集。

### 最终补丁范围（封板口径）
- `src/shim/shim.cpp`
- `src/worker/s3_worker.cpp`
- `docs/review/H6B_LONG_WINDOW.md`

### 结论
- `H6B1B3_PATCHSET_ALIGNED=1`
- `H6B1B3_EVIDENCE_CHAIN_ALIGNED=1`
- `H6B1B3_SEAL_FIELDS_ALIGNED=1`
- `H6B1B3_NO_NEW_CODE_CHANGE=1`
- `H6B1B3_READY_FOR_H6B1B=1`
- `H6B1B3_RECOMMENDATION=READY_FOR_H6B1B`

结论：`H6.b.1.b.3` 封板与证据链对齐完成，可进入 `H6.b.1.b` 的 1 小时等价审计。

## H6.b.1.b.4 UNKNOWN_SENTINEL 语义缺口收敛（2026-03-07）

### 最小补丁摘要
- 修改文件：`src/shim/shim.cpp`。
- 变更点：
  - 新增只读路径统一入口 `find_or_register_readonly_meta(...)`，为 preload budget 未入表对象懒注册 `UNKNOWN` sentinel。
  - `open_tachyon_handle` 读路径复用该入口，避免 `open` 与可见性接口语义分叉。
  - `access/stat` 改为复用同一入口；`stat` 在 `UNKNOWN` 阶段返回 `st_size=0`，read-miss 完成后反映真实大小。
- 目标：消除“对象可读但 `access/stat` 判不存在”的语义分叉。

### 可见性一致性验证
- 证据：`/tmp/h6b1b4_visibility_probe.out`。
- 关键结果：
  - `H6B1B4_PRELOAD_BUDGET_HIT=1`
  - `H6B1B4_UNKNOWN_SENTINEL_CASE=1`（`STAT_SIZE_BEFORE=0`，读后 `STAT_SIZE_AFTER=36`）
  - `H6B1B4_ACCESS_RC=0`
  - `H6B1B4_STAT_RC=0`
  - `H6B1B4_READ_RC=36`
  - `H6B1B4_VISIBILITY_PARITY=1`

### 回归矩阵结果
- 证据：`/tmp/h6b1b4_regression_matrix.out`。
- 命令：
  - `bash tests/scripts/test_read_miss_rollback.sh` -> `RC=0`
  - `bash tests/scripts/test_recovery_auto.sh` -> `RC=0`
  - `bash tests/scripts/test_backpressure_guard.sh` -> `RC=0`
  - `bash tests/scripts/test_crc32_guard.sh` -> `RC=0`
- 汇总：`TOTAL_CASES=4`，`PASS_CASES=4`，`FAIL_CASES=0`。

### 决策
- `H6B1B4_PATCH_APPLIED=1`
- `H6B1B4_VISIBILITY_PARITY_OK=1`
- `H6B1B4_PRELOAD_BUDGET_CASE_OK=1`
- `H6B1B4_REGRESSION_OK=1`
- `H6B1B4_READY_FOR_H6B1B=1`
- `H6B1B4_RECOMMENDATION=READY_FOR_H6B1B`

结论：`H6.b.1.b.4` 已完成补丁 + 可见性闭环 + 回归闭环，建议维持 `READY_FOR_H6B1B`。

## H6.b.1.b.4.a 只读懒注册存在性收紧（2026-03-07）

### 最小补丁摘要
- 修改文件：`src/shim/shim.cpp`。
- 变更点：
  - 在只读元数据 miss 路径新增统一存在性探测 `resolve_readonly_meta_presence(...)`。
  - `find_or_register_readonly_meta(...)` 改为“懒注册后立即探测”：探测失败则回滚注册（释放页链与 meta 槽）并返回 `ENOENT`。
  - `access/stat/open(readonly)` 继续共用同一入口，避免“`access/stat` 成功、`read` 失败”的 API 分叉。
- 目标：禁止“未命中即无条件创建 UNKNOWN sentinel”导致的缺失 key 假阳性可见性。

### 正反可见性验证
- 正例证据：`/tmp/h6b1b4a_visibility_positive.out`
  - `H6B1B4A_POS_ACCESS_RC=0`
  - `H6B1B4A_POS_STAT_RC=0`
  - `H6B1B4A_POS_OPEN_RC=0`
  - `H6B1B4A_POS_READ_RC=64`
  - `H6B1B4A_POS_PARITY_OK=1`
- 负例证据：`/tmp/h6b1b4a_visibility_negative.out`
  - `H6B1B4A_NEG_ACCESS_RC=-1`
  - `H6B1B4A_NEG_STAT_RC=-1`
  - `H6B1B4A_NEG_OPEN_RC=-1`
  - `H6B1B4A_NEG_READ_RC=-1`
  - `H6B1B4A_NEG_PARITY_OK=1`

### 回归矩阵结果
- 证据：`/tmp/h6b1b4a_regression_matrix.out`
- 命令：
  - `bash tests/scripts/test_read_miss_rollback.sh` -> `RC=0`
  - `bash tests/scripts/test_recovery_auto.sh` -> `RC=0`
  - `bash tests/scripts/test_backpressure_guard.sh` -> `RC=0`
  - `bash tests/scripts/test_crc32_guard.sh` -> `RC=0`
- 汇总：`TOTAL_CASES=4`，`PASS_CASES=4`，`FAIL_CASES=0`，`H6B1B4A_REGRESSION_OK=1`。

### 决策
- `H6B1B4A_PATCH_APPLIED=1`
- `H6B1B4A_POSITIVE_PARITY_OK=1`
- `H6B1B4A_MISSING_KEY_NEGATIVE_OK=1`
- `H6B1B4A_REGRESSION_OK=1`
- `H6B1B4A_READY_FOR_H6B1B=1`
- `H6B1B4A_RECOMMENDATION=READY_FOR_H6B1B`

结论：`H6.b.1.b.4.a` 已完成“存在性收紧 + 正反闭环 + 回归闭环”，建议进入 `READY_FOR_H6B1B`。

## H6.b.1.b.5.a 全测试统一蓝图固化（2026-03-07）

### 摘要
- 本轮不修改业务代码，目标是输出可机审的“mode 矩阵 + 语义维度矩阵”与四层门禁方案，作为 `H6.b.1.b.5` 的实施输入。
- 交付主文档：`docs/review/H6_TEST_UNIFIED_PLAN.md`。

### 量化结果
- 资产盘点：`SAMPLE_UNIT=3`、`SAMPLE_INTERNAL=4`、`SAMPLE_INTEGRATION=4`、`SAMPLE_SCRIPTS=5`、`SAMPLE_BENCHMARKS=4`、`SAMPLE_TOTAL=20`、`SAMPLE_RECOUNT_MATCH=1`。
- 决策指标：
  - `H6B1B5A_INVENTORY_FAMILY_COUNT=5`
  - `H6B1B5A_MODE_COUNT=4`
  - `H6B1B5A_SEMANTIC_DIM_COUNT=5`
  - `H6B1B5A_STRESS_CASE_COUNT=5`
  - `H6B1B5A_GATE_LAYER_COUNT=4`
  - `H6B1B5A_MATRIX_COMPLETE=1`
  - `H6B1B5A_MATRIX_SCHEMA_OK=1`
  - `H6B1B5A_FAMILY_QUOTA_OK=1`
  - `H6B1B5A_POS_NEG_PAIR_OK=1`
  - `H6B1B5A_BENCH_BASELINE_OK=1`
  - `H6B1B5A_GATE_POLICY_OK=1`

### 结论
- `H6B1B5A_READY_FOR_H6B1B5=1`
- `H6B1B5A_RECOMMENDATION=READY_FOR_H6B1B5`

结论：`H6.b.1.b.5.a` 已完成“全测试统一蓝图”固化，可进入 `H6.b.1.b.5` 执行节点。

## H6.b.1.b.5.a 审查回流修订（2026-03-07）

### 修订触发
- 六角色并发评审识别出门禁命令可执行性与统计口径一致性缺口，需回流修订文档与证据口径。

### 关键修订
- benchmark 命令改为现有 CLI 可执行形式（`run_suite.py --mode baseline|noisy|both`；`run_thesis_final_suite.py` 不再使用 `--repeat`）。
- PR 层新增 `ctest --test-dir build -N` 零测试阻塞检查，避免 `RC=0` 假绿。
- 增补统一规则：`gate_policy` 阈值优先；PR smoke `repeat=1` 例外；其余层 `repeat>=3`。
- 补齐 `RC77 -> BLOCKED_ENV` 与 preflight 语义；硬件指纹缺失直接阻塞。
- `read` 负例断言收紧为 `-1 + errno=ENOENT`，并补齐样本到 case 映射（20 对 20）。

### 结论
- 修订后设计可执行性与可审计性显著提升，已可作为 `H6.b.1.b.5` 的实施输入基线。

## H6.b.2.a 终局执行模型 Guard 收敛（2026-03-09）

### 当前执行口径
- `tests/scripts/run_h6b2_10h_window.sh` 默认以 `H6B2_RUN_PURPOSE=terminal_long_window` + `H6B2_EXEC_MODEL=single_session_soak` 进入终局长窗。
- `short_matrix_loop` 仅允许在 `H6B2_RUN_PURPOSE=preflight_precheck` 场景下使用；若试图直接以 `short_matrix_loop` 进入终局长窗，脚本会拒绝并输出 `__H6B2_MODEL_GUARD_REJECT=1`。
- `tests/scripts/run_h6b2_10h_supervised.sh` 明确收敛为 `preflight_precheck` 包装器；若尝试将其用于终局长窗或传入 `single_session_soak`，脚本会拒绝并输出 `__H6B2_SUPERVISED_GUARD_REJECT=1`。

### 约束说明
- `H6.b.2.b` 的终局长窗只接受 `single_session_soak`，不得再通过 segment/restart 拼接运行结果替代单会话语义。
- `short_matrix_loop` 仍可保留为 preflight/precheck 诊断路径，但其结果不能替代 `H6.b.2.b` 的 10h 终局结论。

### 结论
- 本轮仅完成执行模型 guard 收敛，不形成 `UNLOCK_G1` 或 `H6.b.2.b` 长窗通过结论。

## H6.b.2.b.0 长窗观测/守护护栏补齐（2026-03-09）

### 固化后的启动契约
- `tests/scripts/run_h6b2_10h_window.sh` 在进入 `single_session_soak` 主循环前即固定创建 `run_dir`，并同步落下最小观测产物：`stdout.log`、`stderr.log`、`trace.log`、`heartbeat.log`、`status.env`。
- 脚本新增 sink preflight：启动时解析 `/proc/$$/fd/1` 与 `/proc/$$/fd/2`，若任一关键输出面解析到 `/dev/null`，则立即拒绝执行并在 `decision.out`/`status.env` 中留下阻塞原因。
- sink preflight 通过后，主脚本会把自身 stdout/stderr 追加写入 `run_dir/stdout.log` 与 `run_dir/stderr.log`，避免长窗“只在终端里短暂出现、之后不可追溯”。

### Heartbeat 与文件驱动 watchdog
- 主脚本新增后台 heartbeat sidecar，按固定周期向 `heartbeat.log` 追加 `epoch/state/last_event/pid/stdout_bytes/stderr_bytes/trace_bytes`。
- 新增 `tests/scripts/h6b2_watchdog.sh`，仅依赖 `runner.pid`、`heartbeat.log`、`status.env`、`stdout.log`、`stderr.log`、`trace.log` 做轮询判定，不依赖 agent 会话内存。
- watchdog 判定口径收敛为：
  - `HEALTHY_RUNNING`：PID 存活 + heartbeat 新鲜 + stdout/stderr/trace 至少一项增长；
  - `ALERT_SINK`：最小产物缺失，或 `status.env` 中 `SINK_PREFLIGHT_OK!=1`；
  - `ALERT_HEARTBEAT_STALE`：PID 仍存活但 heartbeat 年龄超过阈值；
  - `COMPLETED/ABORTED`：依据 `status.env` 的终态收敛退出。

### 结论
- 本轮仅补齐 `H6.b.2` 长窗启动观测、sink guard 与 watchdog 护栏，不形成 `H6.b.2.c` / `H6.b.2.b` 的通过结论。

## H6.b.2.c `kill worker` 最小故障注入 gate（2026-03-09）

### 注入时机与入口
- `tests/scripts/run_h6b2_10h_window.sh` 新增 `H6B2_FAULT_INJECT_MODE=kill_worker`，仅在 `single_session_soak` 路径下生效。
- 注入器 `tests/scripts/h6b2_fault_injector.sh` 会等待 `heartbeat.log` 已开始追加、`watchdog.status.env` 进入 `HEALTHY_*`、且 `status.env:LAST_EVENT` 已到达 `single_session:done:ok=1` 后再执行 `kill -9 worker.pid`，避免把启动前失败误记成故障注入成功。

### 文件证据与判据
- 主脚本新增 `worker.pid`、`fault_injection.log`、`fault_injection.status.env`，并把 `FAULT_INJECTION_*` / `WORKER_EXIT_REASON` 回填到 `status.env` 与 `decision.out`。
- `tests/scripts/h6b2_watchdog.sh` 新增对 `worker.pid` 与 `fault_injection.status.env` 的观测；当 runner 仍存活但 worker 消失时，会进入 `ALERT_WORKER_EXIT`，若命中注入则细化为 `fault_injected_worker_exit:<pid>`。
- 因此本轮可以用 `heartbeat.log`、`status.env`、`watchdog.status.env`、`watchdog.log`、`watchdog_alert.log`、`fault_injection.status.env` 组成“worker 被杀 -> watchdog 告警 -> runner 受控退出/给出 KEEP_BLOCKED 或 BLOCKED_ENV”完整证据链。

### 结论边界
- `H6.b.2.c` 只验证 fail-fast、错误传播与 watchdog 告警收口；即使 smoke 成功，也只能给出 `READY_FOR_H6B2_B|KEEP_BLOCKED|BLOCKED_ENV`，不能越级替代 `H6.b.2.b` 的 10 小时单会话终局结论，更不能形成 `UNLOCK_G1`。
