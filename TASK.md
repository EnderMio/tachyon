# 当前任务 (Task)

## 任务背景
`PLAN.md` 已确认 `Phase H` 的 `H5.g.1` 收口完成（`COMMIT_CREATED=1`，`COMMIT_HASH=f7ad573c43429858cdd8d4fa95fcf887b5e1d980`），并将稳定性审计阶段细化为 `H6.a -> H6.b`。
本轮执行 `H6.a`：在不新增业务代码改动的前提下，完成“稳定性窗口预检 + 短窗审计 + 证据化决策”，输出是否具备进入 `H6.b`（24~48 小时长窗审计）的前置条件。

## 执行步骤
1. 前置快照与边界确认
   - 执行并留档：
     - `git status --short > /tmp/h6a_git_status_pre.out`
     - `git diff --name-only > /tmp/h6a_diff_name_pre.out`
   - 任务边界：本轮禁止修改业务代码文件；仅允许在 `TASK.md` 反馈区追加报告。
   - 若发现新增业务代码脏改或任务边界漂移，立即停止执行并在反馈区回填唯一阻塞原因。

2. 短窗审计执行（提权执行面）
   - 以可访问 `/dev/shm` 的执行面运行以下命令并分别留档：
     - `READ_MISS_MODE=gating bash tests/scripts/test_read_miss_rollback.sh > /tmp/h6a_read_miss_single.out 2>&1`
     - `READ_MISS_STRESS_ROUNDS=5 bash tests/scripts/test_read_miss_rollback_stress.sh > /tmp/h6a_read_miss_stress.out 2>&1`
     - `source tachyon.env && bash tests/scripts/test_recovery_auto.sh > /tmp/h6a_recovery_auto.out 2>&1`
   - 汇总三条命令返回码到 `/tmp/h6a_rc_matrix.out`，至少包含：
     - `H6A_RC_READ_MISS_SINGLE=<int>`
     - `H6A_RC_READ_MISS_STRESS=<int>`
     - `H6A_RC_RECOVERY_AUTO=<int>`

3. 指标与放行判定
   - 统计关键坏信号并留档 `/tmp/h6a_signal_scan.out`，至少包含：
     - `H6A_LOCK_TIMEOUT_HITS=<int>`（扫描 `Connection timed out`）
     - `H6A_RECOVERY_FAIL_HITS=<int>`（扫描 `recovered=0, failed=1`）
   - 产出 `/tmp/h6a_decision.out`，至少包含以下键（键名不可改）：
     - `H6A_EVIDENCE_COMPLETE=<0|1>`
     - `H6A_SHORT_WINDOW_PASS=<0|1>`
     - `H6A_READY_FOR_H6B=<0|1>`
     - `H6A_UNLOCK_RECOMMENDATION=<HOLD_ALL|UNLOCK_G1_ONLY|UNLOCK_G1_G2_G3>`
     - `H6A_BLOCK_REASON=<NONE|ENV_PERMISSION|TEST_FAILURE|INSUFFICIENT_EVIDENCE|H6B_PENDING_WINDOW>`
     - `H6A_MIN_ACTION=<...>`
     - `H6A_READY_FOR_VALIDATOR=<0|1>`

4. 结果一致性自检与字段回填
   - 执行并留档：
     - `git status --short > /tmp/h6a_git_status_post.out`
     - `git diff --name-only > /tmp/h6a_diff_name_post.out`
   - 在反馈区显式回填以下键（键名不可改）：
     - `PATCH_APPLIED=<0|1>`
     - `COMMIT_CREATED=<0|1>`
     - `COMMIT_HASH=<hash|N/A>`
     - `SEAL_MODE=<NONE|SPLIT_COMMIT|ANNOTATED_SEAL>`
     - `CARRYOVER_FILES=<comma-separated|NONE>`
     - `RELEASE_DECISION=<COMMITTED|SEALED_BLOCKED|BLOCKED_ENV|BLOCKED_SPEC>`
   - 本轮默认收口口径（无代码改动路径）：
     - `PATCH_APPLIED=0`
     - `COMMIT_CREATED=0`
     - `COMMIT_HASH=N/A`
     - `SEAL_MODE=ANNOTATED_SEAL`
     - `CARRYOVER_FILES=NONE`
     - `RELEASE_DECISION=SEALED_BLOCKED`
     - 且 `H6A_BLOCK_REASON=H6B_PENDING_WINDOW`、`H6A_MIN_ACTION` 必须给出下一步可执行动作。

## 验收标准
- [ ] 必交证据文件存在且可读：`/tmp/h6a_git_status_pre.out`、`/tmp/h6a_diff_name_pre.out`、`/tmp/h6a_read_miss_single.out`、`/tmp/h6a_read_miss_stress.out`、`/tmp/h6a_recovery_auto.out`、`/tmp/h6a_rc_matrix.out`、`/tmp/h6a_signal_scan.out`、`/tmp/h6a_decision.out`、`/tmp/h6a_git_status_post.out`、`/tmp/h6a_diff_name_post.out`。
- [ ] 三条短窗审计命令返回码均为 `0`，且 `H6A_EVIDENCE_COMPLETE=1`。
- [ ] 任务边界满足：不得新增业务代码改动（允许 `TASK.md` 仅追加反馈）。
- [ ] `H6A_READY_FOR_VALIDATOR=1`，并输出明确的 `H6A_UNLOCK_RECOMMENDATION` 与 `H6A_MIN_ACTION`。
- [ ] 回填字段必须满足“无代码改动默认收口口径”：`PATCH_APPLIED=0`、`COMMIT_CREATED=0`、`COMMIT_HASH=N/A`、`SEAL_MODE=ANNOTATED_SEAL`、`CARRYOVER_FILES=NONE`、`RELEASE_DECISION=SEALED_BLOCKED`，且 `H6A_BLOCK_REASON=H6B_PENDING_WINDOW`。

---
## Worker 反馈区
**@Worker：请在你的任务结束后，将执行结果、命令行输出或错误日志追加 (Append) 到此分隔线下方。**
