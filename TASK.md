# 当前任务 (Task)

## 任务背景
本任务位于 `PLAN.md -> Phase H -> H6.b.1.b`。上一轮 `H6.b.1.a.2` 已通过（`H6B1A2_READY_FOR_H6B1B=1`），`obs_v1.*wait_ms` 样本链路已打通。
本轮需在同一提权执行面按 `H6` 等价语义完成单次连续 1 小时审计，输出是否进入 `H6.b.2` 的结论。

## [CENTAUR_TASK_CONTRACT]
- `CONTRACT_ID=H6B1_EQUIV_1H_V1`
- `WINDOW_TARGET_SEC=3600`
- `FINAL_UNLOCK_ALLOWED=0`
- `ALLOWED_RECOMMENDATION=PROCEED_H6B2|KEEP_BLOCKED|BLOCKED_ENV`
- `H6B_READY_FOR_G123` 在本任务必须固定为 `0`

## 执行步骤
1. 前置检查与边界留证
- 留档：
  - `/tmp/h6b1b_git_status_pre.out`
  - `/tmp/h6b1b_diff_name_pre.out`
  - `/tmp/h6b1b_env_check.out`
  - `/tmp/h6b1b_shm_probe.out`
- 边界约束：不得修改 `src/**`、`tests/scripts/**`；仅允许更新 `docs/review/H6B_LONG_WINDOW.md` 与在 `TASK.md` 反馈区追加。

2. 连续 1 小时等价审计（必须提权执行）
- 在同一执行面运行并持续到 `WINDOW_DURATION_SEC >= 3600`，不得用多段短窗拼接。
- 运行矩阵至少覆盖：
  - `bash tests/scripts/test_read_miss_rollback.sh`
  - `READ_MISS_STRESS_ROUNDS=5 bash tests/scripts/test_read_miss_rollback_stress.sh`
  - `bash tests/scripts/test_recovery_auto.sh`
  - `bash tests/scripts/test_backpressure_guard.sh`
  - `bash tests/scripts/test_crc32_guard.sh`
  - `./build/src/tachyon_recover stats`（周期采样）
- 留档：
  - `/tmp/h6b1b_window_run.out`
  - `/tmp/h6b1b_round_summary.out`
  - `/tmp/h6b1b_escalated_cmd_trace.out`
  - `/tmp/h6b1b_stats_samples.out`

3. 指标汇总与决策产出
- 生成 `/tmp/h6b1b_metrics_summary.out`（至少包含：窗口时长、PASS/FAIL、timeout/retry、`H6B_LOCK_WAIT_SAMPLE_COUNT`、`wait_ms` 分位）。
- 生成 `/tmp/h6b1b_decision.out`（仅 6 键且各 1 次）：
  - `H6B_WINDOW_OK=<0|1>`
  - `H6B_MIN_REGRESSION_OK=<0|1>`
  - `H6B_TIMEOUT_RATE_OK=<0|1>`
  - `H6B_RETRY_STABILITY_OK=<0|1>`
  - `H6B_READY_FOR_G123=<0|1>`
  - `H6B_RECOMMENDATION=<PROCEED_H6B2|KEEP_BLOCKED|BLOCKED_ENV>`
- 生成 `/tmp/h6b1b_unlock_recommendation.out`，说明进入 `H6.b.2` 或继续阻塞的证据依据。
- 更新 `docs/review/H6B_LONG_WINDOW.md`，追加 `H6.b.1.b` 小节（执行面、窗口时长、关键指标、结论与风险）。

4. 收尾与提交/封板回填
- 留档：
  - `/tmp/h6b1b_git_status_post.out`
  - `/tmp/h6b1b_diff_name_post.out`
- 若 `H6B_RECOMMENDATION=PROCEED_H6B2`，优先原子提交（仅允许暂存 `docs/review/H6B_LONG_WINDOW.md`）。
- 在反馈区回填固定字段（键名不可改）。

## 验收标准
- [ ] 证据文件齐全且可读：`/tmp/h6b1b_git_status_pre.out`、`/tmp/h6b1b_diff_name_pre.out`、`/tmp/h6b1b_env_check.out`、`/tmp/h6b1b_shm_probe.out`、`/tmp/h6b1b_window_run.out`、`/tmp/h6b1b_round_summary.out`、`/tmp/h6b1b_escalated_cmd_trace.out`、`/tmp/h6b1b_stats_samples.out`、`/tmp/h6b1b_metrics_summary.out`、`/tmp/h6b1b_decision.out`、`/tmp/h6b1b_unlock_recommendation.out`、`/tmp/h6b1b_git_status_post.out`、`/tmp/h6b1b_diff_name_post.out`。
- [ ] `/tmp/h6b1b_decision.out` 仅 6 键且各 1 次，键名与枚举值严格匹配。
- [ ] 若 `H6B_RECOMMENDATION=PROCEED_H6B2`，则 `H6B_WINDOW_OK=1`、`H6B_MIN_REGRESSION_OK=1`、`H6B_TIMEOUT_RATE_OK=1`、`H6B_RETRY_STABILITY_OK=1`，且 `H6B_READY_FOR_G123=0`。
- [ ] 若 `H6B_RECOMMENDATION=KEEP_BLOCKED|BLOCKED_ENV`，必须给出唯一阻塞子因与下一最小动作。
- [ ] 任务边界满足：不得修改 `src/**`、`tests/scripts/**`。
- [ ] `docs/review/H6B_LONG_WINDOW.md` 已追加 `H6.b.1.b` 小节，且结论与 `H6B_RECOMMENDATION` 一致。
- [ ] 提交与封板字段一致性满足：
  - `COMMIT_CREATED=1 -> COMMIT_HASH` 有效且 `SEAL_MODE=NONE`。
  - `COMMIT_CREATED=0 && PATCH_APPLIED=1 -> SEAL_MODE!=NONE && CARRYOVER_FILES!=NONE`。

## 提交与封板回填字段（必填，键名不可改）
- `PATCH_APPLIED=<0|1>`
- `COMMIT_CREATED=<0|1>`
- `COMMIT_HASH=<hash|N/A>`
- `SEAL_MODE=<NONE|SPLIT_COMMIT|ANNOTATED_SEAL>`
- `CARRYOVER_FILES=<comma-separated|NONE>`
- `RELEASE_DECISION=<COMMITTED|SEALED_BLOCKED|BLOCKED_ENV|BLOCKED_SPEC>`

## 回填一致性规则
- [ ] 若 `COMMIT_CREATED=1`，则 `COMMIT_HASH` 必须有效且 `SEAL_MODE=NONE`。
- [ ] 若 `COMMIT_CREATED=0` 且 `PATCH_APPLIED=1`，则 `SEAL_MODE!=NONE` 且 `CARRYOVER_FILES!=NONE`。
- [ ] 若 `RELEASE_DECISION=COMMITTED`，必须可由 `git show --name-only <COMMIT_HASH>` 审计。
- [ ] 若 `RELEASE_DECISION=SEALED_BLOCKED`，必须在反馈区给出 hunk 归属与下一最小动作。
- [ ] 若 `RELEASE_DECISION=BLOCKED_SPEC`，需标注冲突条款并按契约冲突流程分流。

---
## Worker 反馈区
**@Worker：请在任务结束后，将执行结果、命令输出或错误日志追加 (Append) 到此分隔线下方。**
