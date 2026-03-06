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
   - 若发现**本轮新增**了任务边界外业务代码改动，立即停止并回填唯一阻塞原因。
   - 若存在历史遗留业务代码脏改且**无封板映射**（hunk 归属 + 阻塞原因 + 下一最小动作），必须先阻塞并转入封板任务，不得直接推进本任务。
   - 仅当历史遗留脏改已具备有效封板映射，且不影响本任务审查时，才可继续执行。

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
   - 执行并留档语法校验（命令必须按以下顺序执行，且需兼容 `set -e` 执行面）：
     - `: > /tmp/h5h_syntax_check.out`
     - `rc=0; bash -n tests/scripts/test_read_miss_rollback.sh >> /tmp/h5h_syntax_check.out 2>&1 || rc=$?; echo "__SYNTAX_RC_READ_MISS=${rc}" >> /tmp/h5h_syntax_check.out`
     - `rc=0; bash -n tests/scripts/test_read_miss_rollback_stress.sh >> /tmp/h5h_syntax_check.out 2>&1 || rc=$?; echo "__SYNTAX_RC_READ_MISS_STRESS=${rc}" >> /tmp/h5h_syntax_check.out`
     - `rc=0; bash -n tests/scripts/test_recovery_auto.sh >> /tmp/h5h_syntax_check.out 2>&1 || rc=$?; echo "__SYNTAX_RC_RECOVERY_AUTO=${rc}" >> /tmp/h5h_syntax_check.out`
     - `rc=0; bash -n tests/scripts/test_backpressure_guard.sh >> /tmp/h5h_syntax_check.out 2>&1 || rc=$?; echo "__SYNTAX_RC_BACKPRESSURE_GUARD=${rc}" >> /tmp/h5h_syntax_check.out`
     - `rc=0; bash -n tests/scripts/test_crc32_guard.sh >> /tmp/h5h_syntax_check.out 2>&1 || rc=$?; echo "__SYNTAX_RC_CRC32_GUARD=${rc}" >> /tmp/h5h_syntax_check.out`
   - 语法校验通过判定（硬约束）：
     - 上述 5 个 `__SYNTAX_RC_*` 必须全部为 `0`。
     - 若任一 `!=0`，则 `H5H_RECOMMENDATION!=PROCEED_H6A` 且 `H5H_BLOCKERS_FOR_H6>=1`。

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
   - 字段完整性硬约束：
     - `/tmp/h5h_decision.out` 必须包含且仅包含上述 8 个键各 1 条记录（禁止漏键）。
     - 数值字段类型必须可解析：`*_COUNT` 为非负整数，布尔字段为 `0|1`。
   - 决策一致性硬约束：
     - 若 `H5H_REVIEW_COMPLETE=0`，则 `H5H_DECISION_CONSISTENT=0`（禁止“未完成审查却一致”）。
     - 若 `H5H_BLOCKERS_FOR_H6>0`，则 `H5H_RECOMMENDATION!=PROCEED_H6A`。
     - 若 `H5H_RECOMMENDATION=PROCEED_H6A`，则必须满足：`H5H_REVIEW_COMPLETE=1`、`H5H_P0_COUNT=0`、`H5H_BLOCKERS_FOR_H6=0`、`H5H_ACTIONABLE_FIXES>=1`。
     - 若 `H5H_RECOMMENDATION=BLOCKED_ENV`，则必须满足：`H5H_BLOCKERS_FOR_H6>=1`。
   - `H5H_DECISION_CONSISTENT` 计算规则（可复算）：
     - 令 A=`(H5H_REVIEW_COMPLETE==1)`；
     - 令 B=`(H5H_BLOCKERS_FOR_H6>0 -> H5H_RECOMMENDATION!=PROCEED_H6A)`；
     - 令 C=`(H5H_RECOMMENDATION==PROCEED_H6A -> H5H_P0_COUNT==0 && H5H_BLOCKERS_FOR_H6==0 && H5H_ACTIONABLE_FIXES>=1)`；
     - 令 D=`(H5H_RECOMMENDATION==BLOCKED_ENV -> H5H_BLOCKERS_FOR_H6>=1)`；
     - 当且仅当 `A && B && C && D` 为真时，`H5H_DECISION_CONSISTENT=1`，否则为 `0`。

5. 提交与封板回填
   - 优先路径：形成原子提交，仅允许暂存：
     - `docs/review/H5H_TEST_REVIEW.md`
     - `TASK.md`（仅反馈区追加）
   - 留档：
     - `git status --short > /tmp/h5h_git_status_post.out`
     - `git diff --name-only > /tmp/h5h_diff_name_post.out`
     - 若提交成功：
       - `git log --oneline -n 5 > /tmp/h5h_git_log_post.out`
       - `git show --name-only --oneline HEAD > /tmp/h5h_last_commit_files.out`
   - 在反馈区回填字段（键名不可改）：
     - `PATCH_APPLIED=<0|1>`
     - `COMMIT_CREATED=<0|1>`
     - `COMMIT_HASH=<hash|N/A>`
     - `SEAL_MODE=<NONE|SPLIT_COMMIT|ANNOTATED_SEAL>`
     - `CARRYOVER_FILES=<comma-separated|NONE>`
     - `RELEASE_DECISION=<COMMITTED|SEALED_BLOCKED|BLOCKED_ENV|BLOCKED_SPEC>`
   - 字段一致性（硬约束）：
     - 若 `COMMIT_CREATED=1`，则 `COMMIT_HASH` 必须为有效 hash，且 `SEAL_MODE=NONE`。
     - 若 `COMMIT_CREATED=0` 且 `PATCH_APPLIED=1`，则 `SEAL_MODE!=NONE` 且 `CARRYOVER_FILES!=NONE`。
     - 若 `RELEASE_DECISION=COMMITTED`，默认以 `HEAD` 作为本轮审计对象，且 `git show --name-only --oneline HEAD` 必须可审计本轮提交文件。
     - 若 `RELEASE_DECISION=SEALED_BLOCKED`，必须给出阻塞原因与下一最小动作。

## 验收标准
- [ ] 必交证据文件存在且可读：`/tmp/h5h_git_status_pre.out`、`/tmp/h5h_diff_name_pre.out`、`/tmp/h5h_test_inventory.out`、`/tmp/h5h_assertion_matrix.out`、`/tmp/h5h_syntax_check.out`、`/tmp/h5h_decision.out`、`/tmp/h5h_git_status_post.out`、`/tmp/h5h_diff_name_post.out`；若提交成功还需 `/tmp/h5h_git_log_post.out`、`/tmp/h5h_last_commit_files.out`。
- [ ] 仓库内必须新增/更新：`docs/review/H5H_TEST_REVIEW.md`。
- [ ] 审查报告必须包含：覆盖地图、严重级别分组发现清单、可执行修复清单（P0/P1/P2）、`H6` 放行建议。
- [ ] 发现清单需覆盖四类风险（Coverage Gap / Assertion Weakness / Concurrency Window / False Positive/False Negative），每类至少 1 条；每条都包含文件路径与行号证据，且至少 2 条包含可直接执行的最小修复动作。
- [ ] 决策字段满足一致性：`H5H_REVIEW_COMPLETE=1`、`H5H_READY_FOR_VALIDATOR=1`、`H5H_DECISION_CONSISTENT=1`。
- [ ] `/tmp/h5h_decision.out` 字段完整性满足：8 个必填键均存在且仅出现 1 次，`*_COUNT` 为非负整数，布尔字段为 `0|1`。
- [ ] 若 `H5H_RECOMMENDATION=PROCEED_H6A`，则必须满足 `H5H_P0_COUNT=0` 且 `H5H_BLOCKERS_FOR_H6=0`。
- [ ] `/tmp/h5h_syntax_check.out` 必须包含 5 个 RC 键：`__SYNTAX_RC_READ_MISS`、`__SYNTAX_RC_READ_MISS_STRESS`、`__SYNTAX_RC_RECOVERY_AUTO`、`__SYNTAX_RC_BACKPRESSURE_GUARD`、`__SYNTAX_RC_CRC32_GUARD`。
- [ ] `/tmp/h5h_syntax_check.out` 中上述 5 个 RC 值必须全部为 `0`。
- [ ] 提交与封板字段一致性必须满足：`COMMIT_CREATED=1 -> COMMIT_HASH` 有效且 `SEAL_MODE=NONE`；`COMMIT_CREATED=0 && PATCH_APPLIED=1 -> SEAL_MODE!=NONE && CARRYOVER_FILES!=NONE`。
- [ ] 若 `RELEASE_DECISION=COMMITTED`，必须可由 `git show --name-only --oneline HEAD` 审计；若 `RELEASE_DECISION=SEALED_BLOCKED`，必须给出阻塞原因与下一最小动作。
- [ ] 任务边界满足：不得修改业务代码文件。

---
## Worker 反馈区
**@Worker：请在你的任务结束后，将执行结果、命令行输出或错误日志追加 (Append) 到此分隔线下方。**
