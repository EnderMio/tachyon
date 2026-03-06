# 当前任务 (Task)

## 任务背景
`H6.a` 已完成并通过验收（提交：`a4202cb000d01b57a0c2f0f1964c007fb0da8da7`，结论 `H6A_RECOMMENDATION=PROCEED_H6B`）。
当前任务位于 `PLAN.md -> Phase H -> H6.b`，目标是在可写 `/dev/shm` 执行面完成连续 24~48 小时稳定性窗口审计，形成可审计的解锁建议（`G1/G2/G3`）。

## 执行步骤
1. 基线快照与边界确认
   - 执行并留档：
     - `git status --short > /tmp/h6b_git_status_pre.out`
     - `git diff --name-only > /tmp/h6b_diff_name_pre.out`
   - 固定任务边界：本轮禁止修改业务代码（`src/**`、`tests/scripts/**`），仅允许新增/更新 `docs/review/H6B_LONG_WINDOW.md` 与在 `TASK.md` 反馈区追加。

2. 环境前置检查（必须先做）
   - 执行并留档：
     - `bash -lc 'source tachyon.env; echo "__H6B_ENV_LOADED=$?"' > /tmp/h6b_env_check.out 2>&1`
     - `bash -lc 'probe="/dev/shm/tachyon_h6b_probe_$$"; : > "${probe}" && echo "__SHM_RW_PROBE=1" && rm -f "${probe}" || echo "__SHM_RW_PROBE=0"' > /tmp/h6b_shm_probe.out 2>&1`
   - 若 `__SHM_RW_PROBE=0`，本轮判定 `BLOCKED_ENV`，但仍需完成决策文件、审计文档与回填字段。

3. 连续长窗审计执行（24~48 小时）
   - 在可写 `/dev/shm` 执行面运行长窗脚本，至少覆盖以下回归命令并持续采样：
     - `bash tests/scripts/test_read_miss_rollback.sh`
     - `READ_MISS_STRESS_ROUNDS=5 bash tests/scripts/test_read_miss_rollback_stress.sh`
     - `bash tests/scripts/test_recovery_auto.sh`
     - `bash tests/scripts/test_backpressure_guard.sh`
     - `bash tests/scripts/test_crc32_guard.sh`
   - 将完整长窗日志归档到 `/tmp/h6b_window_run.out`，并生成 `/tmp/h6b_metrics_summary.out`（至少包含 `PASS/FAIL/timeout/retry` 统计与窗口时长）。

4. 生成结论与解锁建议
   - 生成 `/tmp/h6b_decision.out`（仅 6 键且各 1 次）：
     - `H6B_WINDOW_OK=<0|1>`
     - `H6B_MIN_REGRESSION_OK=<0|1>`
     - `H6B_TIMEOUT_RATE_OK=<0|1>`
     - `H6B_RETRY_STABILITY_OK=<0|1>`
     - `H6B_READY_FOR_G123=<0|1>`
     - `H6B_RECOMMENDATION=<UNLOCK_G1|KEEP_BLOCKED|BLOCKED_ENV>`
   - 生成 `/tmp/h6b_unlock_recommendation.out`，明确 `G1/G2/G3` 的解锁或继续阻塞建议与证据依据。
   - 新增或更新 `docs/review/H6B_LONG_WINDOW.md`，至少包含：执行面说明、窗口配置、命令清单、关键指标、结论与风险。

5. 提交与封板回填
   - 执行并留档：
     - `git status --short > /tmp/h6b_git_status_post.out`
     - `git diff --name-only > /tmp/h6b_diff_name_post.out`
   - 若结论为 `UNLOCK_G1`，优先原子提交（仅允许暂存 `docs/review/H6B_LONG_WINDOW.md`）：
     - `git add docs/review/H6B_LONG_WINDOW.md`
     - `git commit -m "docs: record H6b long-window stability audit"`
     - `git log --oneline -n 5 > /tmp/h6b_git_log_post.out`
     - `git show --name-only --oneline HEAD > /tmp/h6b_last_commit_files.out`
   - 在反馈区追加以下字段（键名不可改）：
     - `PATCH_APPLIED=<0|1>`
     - `COMMIT_CREATED=<0|1>`
     - `COMMIT_HASH=<hash|N/A>`
     - `SEAL_MODE=<NONE|SPLIT_COMMIT|ANNOTATED_SEAL>`
     - `CARRYOVER_FILES=<comma-separated|NONE>`
     - `RELEASE_DECISION=<COMMITTED|SEALED_BLOCKED|BLOCKED_ENV|BLOCKED_SPEC>`

## 验收标准
- [ ] 证据文件齐全且可读：`/tmp/h6b_git_status_pre.out`、`/tmp/h6b_diff_name_pre.out`、`/tmp/h6b_env_check.out`、`/tmp/h6b_shm_probe.out`、`/tmp/h6b_window_run.out`、`/tmp/h6b_metrics_summary.out`、`/tmp/h6b_decision.out`、`/tmp/h6b_unlock_recommendation.out`、`/tmp/h6b_git_status_post.out`、`/tmp/h6b_diff_name_post.out`（若提交成功，还需 `git_log/last_commit` 两份证据）。
- [ ] `docs/review/H6B_LONG_WINDOW.md` 已创建或更新，且包含“执行面说明、窗口配置、命令清单、关键指标、结论与风险”。
- [ ] `/tmp/h6b_decision.out` 仅包含 6 个必填键且各出现 1 次；若 `H6B_RECOMMENDATION=UNLOCK_G1`，则其余 5 键必须全部为 `1`。
- [ ] 任务边界满足：不得修改 `src/**`、`tests/scripts/**` 业务代码文件。
- [ ] 提交与封板字段一致性满足：
  - `COMMIT_CREATED=1 -> COMMIT_HASH` 有效且 `SEAL_MODE=NONE`。
  - `COMMIT_CREATED=0 && PATCH_APPLIED=1 -> SEAL_MODE!=NONE && CARRYOVER_FILES!=NONE`。

---
## Worker 反馈区
**@Worker：请在你的任务结束后，将执行结果、命令行输出或错误日志追加 (Append) 到此分隔线下方。**
