# 当前任务 (Task)

## 任务背景
`PLAN.md` 路径：`Phase H -> H4`。

上一轮 `H3.b` 已通过验收：`H3B_TOTAL_ROUNDS=20`、`H3B_PASS_ROUNDS=20`、`H3B_FAIL_ROUNDS=0`，并确认 `recover commit` 路径满足“仅 `ETIMEDOUT` 触发重试”。当前进入 H4，目标是复核并最小调优 `timeout/lease` 参数，降低锁竞争长尾与 `ETIMEDOUT` 常态化风险，同时保持 H3 语义边界不回退。

## 执行步骤
1. 基线留证（提权执行面）
   - 回填并留档：`git status --short`、`git diff -- src/tools/tachyon_recover.cpp src/worker/s3_worker.cpp src/core/per_file_rwlock.hpp`。
   - 产出文件：`/tmp/h4_git_status_pre.out`、`/tmp/h4_diff_pre.out`。
2. 参数审计与依据输出（先诊断）
   - 静态梳理当前 `timeout/lease` 参数来源、默认值、调用点与生效链路（至少覆盖 Worker/Recover 路径）。
   - 输出“参数 -> 代码位置 -> 当前值 -> 风险判断 -> 是否建议调整”的结构化审计结果。
   - 产出文件：`/tmp/h4_timeout_lease_audit.out`。
3. 最小调优实施（仅在证据支撑下）
   - 若审计结论显示需要调优，只允许最小外科改动，业务代码改动范围仅限：
     - `src/tools/tachyon_recover.cpp`
     - `src/worker/s3_worker.cpp`
     - `src/core/per_file_rwlock.hpp`
   - 若无需改动，必须在决策文件中明确 `H4_PATCH_APPLIED=0` 与理由。
   - 严禁改变 H3 语义边界：
     - 不得将重试扩展到非 `ETIMEDOUT`；
     - 不得引入无限重试；
     - 不得扩大锁临界区。
4. 构建与 20 轮回归
   - 至少执行：`cmake --build build -j`，留档 `/tmp/h4_build.out`。
   - 提权执行面复跑：`source tachyon.env && bash tests/scripts/test_recovery_auto.sh` 共 20 轮，逐轮留证 `RC/__CMD_RC/[Recovery-Auto] PASS`。
   - 产出文件：`/tmp/h4_rounds.out`。
5. timeout/lease 效果统计与决策回填
   - 基于本轮回归日志统计 `ETIMEDOUT` 相关信号（至少包含 `commit`/`precheck` 锁超时命中次数）。
   - 产出文件：`/tmp/h4_timeout_stats.out`、`/tmp/h4_decision.out`。
   - `/tmp/h4_decision.out` 至少包含：
     - `H4_PATCH_APPLIED=<0|1>`
     - `H4_TOTAL_ROUNDS=<int>`
     - `H4_PASS_ROUNDS=<int>`
     - `H4_FAIL_ROUNDS=<int>`
     - `H4_TIMEOUT_HITS_COMMIT=<int>`
     - `H4_TIMEOUT_HITS_PRECHECK=<int>`
     - `H4_ETIMEDOUT_RETRY_ONLY_PRESERVED=<0|1>`
     - `H4_RELEASE_DECISION=<READY_FOR_H5|BLOCKED_ENV|BLOCKED_IMPL>`
     - `H4_MIN_ACTION=<若阻塞，下一步最小动作一句话>`
     - `PATCH_APPLIED=<0|1>`
     - `COMMIT_CREATED=<0|1>`
     - `COMMIT_HASH=<hash|N/A>`
     - `SEAL_MODE=<NONE|SPLIT_COMMIT|ANNOTATED_SEAL>`
     - `CARRYOVER_FILES=<comma-separated|NONE>`
     - `RELEASE_DECISION=<COMMITTED|SEALED_BLOCKED|BLOCKED_ENV|BLOCKED_SPEC>`
6. 边界复核
   - 回填“本轮实际改动文件清单 + 每个文件一句改动意图”。
   - 严禁新增任务边界外业务代码改动。

## 验收标准
- [ ] 已提交证据文件：`/tmp/h4_git_status_pre.out`、`/tmp/h4_diff_pre.out`、`/tmp/h4_timeout_lease_audit.out`、`/tmp/h4_build.out`、`/tmp/h4_rounds.out`、`/tmp/h4_timeout_stats.out`、`/tmp/h4_decision.out`。
- [ ] 若发生业务代码改动，改动范围仅限 `src/tools/tachyon_recover.cpp`、`src/worker/s3_worker.cpp`、`src/core/per_file_rwlock.hpp`（`TASK.md` 仅允许追加反馈）。
- [ ] `H4_TOTAL_ROUNDS=20` 且 `H4_PASS_ROUNDS=20` 且 `H4_FAIL_ROUNDS=0`；否则必须阻塞并给出唯一最小动作。
- [ ] `H4_ETIMEDOUT_RETRY_ONLY_PRESERVED=1`（不得放宽到非 `ETIMEDOUT` 重试）。
- [ ] 已回填提交与封板字段（键名不可改）：`PATCH_APPLIED`、`COMMIT_CREATED`、`COMMIT_HASH`、`SEAL_MODE`、`CARRYOVER_FILES`、`RELEASE_DECISION`。

---
## Worker 反馈区
**@Worker：请在你的任务结束后，将执行结果、命令行输出或错误日志追加 (Append) 到此分隔线下方。**
