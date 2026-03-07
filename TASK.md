# 当前任务 (Task)

## 任务背景
本任务位于 `PLAN.md -> Phase H -> H6.b.1.b.0`。
上一轮 `H6.b.1.a.2` 已放行 `H6.b.1.b`，但根据人类闸门微调，当前为工作时段，先执行 10 分钟短窗预检，避免直接占用 1 小时执行窗口。
本任务目标是快速验证提权执行面稳定性与证据链完整性；不替代正式 1 小时等价审计。

## [CENTAUR_TASK_CONTRACT]
- `CONTRACT_ID=H6B1B0_PRECHECK_10M_V1`
- `WINDOW_TARGET_SEC=600`
- `FINAL_UNLOCK_ALLOWED=0`
- `ALLOWED_RECOMMENDATION=READY_FOR_H6B1B|KEEP_BLOCKED|BLOCKED_ENV`
- `NO_SUBSTITUTE_FOR_H6B1B=1`

## 执行步骤
1. 前置检查与边界留证
- 留档：
  - `/tmp/h6b1b0_git_status_pre.out`
  - `/tmp/h6b1b0_diff_name_pre.out`
  - `/tmp/h6b1b0_env_check.out`
  - `/tmp/h6b1b0_shm_probe.out`
- 边界约束：不得修改 `src/**`、`tests/scripts/**`；仅允许更新 `docs/review/H6B_LONG_WINDOW.md` 与在 `TASK.md` 反馈区追加。

2. 10 分钟短窗预检（必须提权执行）
- 在同一执行面持续运行到 `WINDOW_DURATION_SEC >= 600`（不得少于 10 分钟）。
- 最小命令矩阵：
  - `bash tests/scripts/test_read_miss_rollback.sh`
  - `READ_MISS_STRESS_ROUNDS=5 bash tests/scripts/test_read_miss_rollback_stress.sh`
  - `bash tests/scripts/test_recovery_auto.sh`
  - `bash tests/scripts/test_backpressure_guard.sh`
  - `bash tests/scripts/test_crc32_guard.sh`
  - `./build/src/tachyon_recover stats`（周期采样）
- 留档：
  - `/tmp/h6b1b0_window_run.out`
  - `/tmp/h6b1b0_round_summary.out`
  - `/tmp/h6b1b0_escalated_cmd_trace.out`
  - `/tmp/h6b1b0_stats_samples.out`

3. 指标汇总与决策
- 生成 `/tmp/h6b1b0_metrics_summary.out`，至少包含：`WINDOW_DURATION_SEC`、`PASS/FAIL`、`timeout/retry`、`H6B1B0_LOCK_WAIT_SAMPLE_COUNT`。
- 生成 `/tmp/h6b1b0_decision.out`（仅 6 键且各 1 次）：
  - `H6B1B0_WINDOW_OK=<0|1>`
  - `H6B1B0_PIPELINE_OK=<0|1>`
  - `H6B1B0_TIMEOUT_SIGNAL_OK=<0|1>`
  - `H6B1B0_RETRY_SIGNAL_OK=<0|1>`
  - `H6B1B0_READY_FOR_H6B1B=<0|1>`
  - `H6B1B0_RECOMMENDATION=<READY_FOR_H6B1B|KEEP_BLOCKED|BLOCKED_ENV>`
- 生成 `/tmp/h6b1b0_next_action.out`，明确是否进入 `H6.b.1.b`（1 小时等价审计）与下一最小动作。
- 更新 `docs/review/H6B_LONG_WINDOW.md`，追加 `H6.b.1.b.0` 小节（执行面、短窗指标、结论、风险）。

4. 收尾与回填
- 留档：
  - `/tmp/h6b1b0_git_status_post.out`
  - `/tmp/h6b1b0_diff_name_post.out`
- 本任务默认不要求提交；在反馈区回填提交/封板字段。

## 验收标准
- [ ] 证据文件齐全且可读：`/tmp/h6b1b0_git_status_pre.out`、`/tmp/h6b1b0_diff_name_pre.out`、`/tmp/h6b1b0_env_check.out`、`/tmp/h6b1b0_shm_probe.out`、`/tmp/h6b1b0_window_run.out`、`/tmp/h6b1b0_round_summary.out`、`/tmp/h6b1b0_escalated_cmd_trace.out`、`/tmp/h6b1b0_stats_samples.out`、`/tmp/h6b1b0_metrics_summary.out`、`/tmp/h6b1b0_decision.out`、`/tmp/h6b1b0_next_action.out`、`/tmp/h6b1b0_git_status_post.out`、`/tmp/h6b1b0_diff_name_post.out`。
- [ ] `/tmp/h6b1b0_decision.out` 仅 6 键且各 1 次，键名与枚举值严格匹配。
- [ ] 若 `H6B1B0_RECOMMENDATION=READY_FOR_H6B1B`，必须满足：`H6B1B0_WINDOW_OK=1`、`H6B1B0_PIPELINE_OK=1`、`H6B1B0_READY_FOR_H6B1B=1`。
- [ ] 若 `H6B1B0_RECOMMENDATION=KEEP_BLOCKED|BLOCKED_ENV`，必须给出唯一阻塞子因与下一最小动作。
- [ ] 任务边界满足：不得修改 `src/**`、`tests/scripts/**`。
- [ ] `docs/review/H6B_LONG_WINDOW.md` 已追加 `H6.b.1.b.0` 小节，且结论与 `H6B1B0_RECOMMENDATION` 一致。
- [ ] 本任务不形成 `H6.b.2` 放行或 `UNLOCK_G1` 结论。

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
