# 当前任务 (Task)

## 任务背景
`PLAN.md` 中 `H5.i` 已完成并通过 Validator 验收（提交 `c77df15f5d87329268787c6bb889ffe023cfdb41`）。
根据当前门禁策略，进入 `H6.a/H6.b` 前必须先完成 `H5.h`：对测试代码进行全面 review，产出可执行修复清单，避免把测试缺陷误判为系统稳定性问题。
本任务对应 `PLAN.md` 路径：`Phase H -> H5 -> H5.h`。

## 执行步骤
1. 前置快照与任务边界确认
   - 执行并留档：
     - `git status --short > /tmp/h5h_git_status_pre.out`
     - `git diff --name-only > /tmp/h5h_diff_name_pre.out`
   - 任务边界：禁止修改业务代码文件；仅允许修改：
     - `docs/review/H5H_TEST_REVIEW.md`（新建）
     - `TASK.md`（仅反馈区追加）
   - 若发现任务边界外业务代码脏改导致无法审查，立即停止并回填唯一阻塞原因。

2. 建立测试资产清单与覆盖映射
   - 对 `tests/scripts` 与 `tests/formal` 执行静态盘点，产出：
     - `/tmp/h5h_test_inventory.out`（脚本清单、入口命令、目标能力、依赖环境）
     - `/tmp/h5h_assertion_matrix.out`（每个关键脚本的“断言项 -> 覆盖目标 -> 失败信号 -> 潜在漏检”映射）
   - 覆盖范围至少包括：
     - `test_read_miss_rollback.sh`
     - `test_read_miss_rollback_stress.sh`
     - `test_recovery_auto.sh`
     - `test_backpressure_guard.sh`
     - `test_crc32_guard.sh`

3. 执行测试代码质量审查（仅静态审查 + 语法校验）
   - 对第 2 步覆盖脚本进行逐项审查，最少输出以下四类发现：
     - 覆盖盲区（Coverage Gap）
     - 断言有效性问题（Assertion Weakness）
     - 并发窗口风险（Concurrency Window）
     - 假阳性/假阴性风险（False Positive/False Negative）
   - 每条发现必须绑定文件路径与行号证据。
   - 执行并留档语法校验：
     - `bash -n tests/scripts/test_read_miss_rollback.sh`
     - `bash -n tests/scripts/test_read_miss_rollback_stress.sh`
     - `bash -n tests/scripts/test_recovery_auto.sh`
     - `bash -n tests/scripts/test_backpressure_guard.sh`
     - `bash -n tests/scripts/test_crc32_guard.sh`
     - 统一输出到 `/tmp/h5h_syntax_check.out`。

4. 产出可执行审查报告与放行建议
   - 新建 `docs/review/H5H_TEST_REVIEW.md`，至少包含：
     - 审查范围与方法
     - 覆盖地图（脚本 -> 目标能力 -> 当前结论）
     - 发现清单（按严重级别分组，含路径/行号/影响）
     - 可执行修复清单（P0/P1/P2，给出最小动作）
     - `H6` 放行建议与前置条件
   - 产出 `/tmp/h5h_decision.out`，键名不可改：
     - `H5H_REVIEW_COMPLETE=<0|1>`
     - `H5H_TOTAL_FINDINGS=<int>`
     - `H5H_P0_COUNT=<int>`
     - `H5H_ACTIONABLE_FIXES=<int>`
     - `H5H_BLOCKERS_FOR_H6=<int>`
     - `H5H_READY_FOR_VALIDATOR=<0|1>`
     - `H5H_RECOMMENDATION=<PROCEED_H6A|BLOCK_H6|BLOCKED_ENV>`
     - `H5H_DECISION_CONSISTENT=<0|1>`
   - 决策一致性硬约束：
     - 若 `H5H_BLOCKERS_FOR_H6>0`，则 `H5H_RECOMMENDATION!=PROCEED_H6A`。
     - 若 `H5H_RECOMMENDATION=PROCEED_H6A`，则必须满足：`H5H_REVIEW_COMPLETE=1`、`H5H_P0_COUNT=0`、`H5H_BLOCKERS_FOR_H6=0`、`H5H_ACTIONABLE_FIXES>=1`。
     - 当且仅当以上硬约束满足时，`H5H_DECISION_CONSISTENT=1`。

5. 提交与封板回填
   - 优先路径：形成原子提交，仅允许暂存：
     - `docs/review/H5H_TEST_REVIEW.md`
     - `TASK.md`（仅反馈区追加）
   - 留档：
     - `git status --short > /tmp/h5h_git_status_post.out`
     - `git diff --name-only > /tmp/h5h_diff_name_post.out`
     - 若提交成功：
       - `git log --oneline -n 5 > /tmp/h5h_git_log_post.out`
       - `git show --name-only --oneline -n 1 > /tmp/h5h_last_commit_files.out`
   - 在反馈区回填字段（键名不可改）：
     - `PATCH_APPLIED=<0|1>`
     - `COMMIT_CREATED=<0|1>`
     - `COMMIT_HASH=<hash|N/A>`
     - `SEAL_MODE=<NONE|SPLIT_COMMIT|ANNOTATED_SEAL>`
     - `CARRYOVER_FILES=<comma-separated|NONE>`
     - `RELEASE_DECISION=<COMMITTED|SEALED_BLOCKED|BLOCKED_ENV|BLOCKED_SPEC>`

## 验收标准
- [ ] 必交证据文件存在且可读：`/tmp/h5h_git_status_pre.out`、`/tmp/h5h_diff_name_pre.out`、`/tmp/h5h_test_inventory.out`、`/tmp/h5h_assertion_matrix.out`、`/tmp/h5h_syntax_check.out`、`/tmp/h5h_decision.out`、`/tmp/h5h_git_status_post.out`、`/tmp/h5h_diff_name_post.out`；若提交成功还需 `/tmp/h5h_git_log_post.out`、`/tmp/h5h_last_commit_files.out`。
- [ ] 仓库内必须新增/更新：`docs/review/H5H_TEST_REVIEW.md`。
- [ ] 审查报告必须包含：覆盖地图、严重级别分组发现清单、可执行修复清单（P0/P1/P2）、`H6` 放行建议。
- [ ] 发现清单不少于 8 条，且每条都包含文件路径与行号证据。
- [ ] 决策字段满足一致性：`H5H_REVIEW_COMPLETE=1`、`H5H_READY_FOR_VALIDATOR=1`、`H5H_DECISION_CONSISTENT=1`。
- [ ] 若 `H5H_RECOMMENDATION=PROCEED_H6A`，则必须满足 `H5H_P0_COUNT=0` 且 `H5H_BLOCKERS_FOR_H6=0`。
- [ ] 任务边界满足：不得修改业务代码文件。

---
## Worker 反馈区
**@Worker：请在你的任务结束后，将执行结果、命令行输出或错误日志追加 (Append) 到此分隔线下方。**
