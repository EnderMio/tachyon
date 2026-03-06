# 当前任务 (Task)

## 任务背景
`H5.h` 已完成并通过 Validator，但审查结论为 `H5H_RECOMMENDATION=BLOCK_H6`，其中首个 P0 为：`tests/scripts/test_recovery_auto.sh` 在 recover 成功后仅校验对象存在，缺少对象内容一致性断言。
本任务用于落地 `PLAN.md` 路径 `Phase H -> H5 -> H5.j`，优先修复该 P0，恢复 `H6` 放行前置条件的一部分。

## 执行步骤
1. 前置快照与任务边界确认
   - 执行并留档：
     - `git status --short > /tmp/h5j_git_status_pre.out`
     - `git diff --name-only > /tmp/h5j_diff_name_pre.out`
   - 任务边界：仅允许修改
     - `tests/scripts/test_recovery_auto.sh`
     - `TASK.md`（仅反馈区追加）
   - 若发现本轮新增任务边界外业务代码改动，立即停止并在反馈区回填阻塞原因。

2. 落地恢复后内容一致性断言（P0 修复）
   - 在 `tests/scripts/test_recovery_auto.sh` 的 recover 成功路径中，保留现有“对象存在”校验，并新增“对象内容一致性”校验，至少同时包含：
     - 长度一致性（恢复对象 vs 预期源文件）
     - 内容一致性（哈希或字节级比较，二选一即可）
   - 失败时必须 `exit 1` 并输出可机审 marker（键名可新增，但语义必须清晰可判定）。
   - 成功路径需输出“内容一致性校验通过” marker。

3. 最小验证与证据留档
   - 执行并留档语法检查：
     - `bash -n tests/scripts/test_recovery_auto.sh > /tmp/h5j_syntax_check.out 2>&1; echo "__H5J_SYNTAX_RC=$?" >> /tmp/h5j_syntax_check.out`
   - 执行一次最小回归并留档：
     - `source tachyon.env && bash tests/scripts/test_recovery_auto.sh > /tmp/h5j_recovery_auto.out 2>&1; echo "__H5J_RUN_RC=$?" >> /tmp/h5j_recovery_auto.out`
   - 扫描关键 marker 并留档到 `/tmp/h5j_marker_scan.out`（至少包含 recover 成功、内容一致性校验结果、PASS/FAIL 结论）。

4. 生成决策文件
   - 生成 `/tmp/h5j_decision.out`（键名不可改）：
     - `H5J_PATCH_APPLIED=<0|1>`
     - `H5J_SYNTAX_OK=<0|1>`
     - `H5J_RUN_OK=<0|1>`
     - `H5J_CONTENT_ASSERT_OK=<0|1>`
     - `H5J_READY_FOR_VALIDATOR=<0|1>`
     - `H5J_RECOMMENDATION=<PROCEED_H5K|BLOCKED_ENV|BLOCKED_PATCH>`
   - 一致性要求：
     - 若 `H5J_SYNTAX_OK=0` 或 `H5J_CONTENT_ASSERT_OK=0`，则 `H5J_READY_FOR_VALIDATOR=0`。
     - 若 `H5J_RECOMMENDATION=PROCEED_H5K`，则 `H5J_PATCH_APPLIED=1` 且 `H5J_SYNTAX_OK=1` 且 `H5J_RUN_OK=1` 且 `H5J_CONTENT_ASSERT_OK=1`。

5. 提交与封板回填（必填字段）
   - 优先原子提交，仅允许暂存：
     - `tests/scripts/test_recovery_auto.sh`
     - `TASK.md`（仅反馈区追加）
   - 留档：
     - `git status --short > /tmp/h5j_git_status_post.out`
     - `git diff --name-only > /tmp/h5j_diff_name_post.out`
     - 若提交成功：
       - `git log --oneline -n 5 > /tmp/h5j_git_log_post.out`
       - `git show --name-only --oneline HEAD > /tmp/h5j_last_commit_files.out`
   - 在反馈区回填（键名不可改）：
     - `PATCH_APPLIED=<0|1>`
     - `COMMIT_CREATED=<0|1>`
     - `COMMIT_HASH=<hash|N/A>`
     - `SEAL_MODE=<NONE|SPLIT_COMMIT|ANNOTATED_SEAL>`
     - `CARRYOVER_FILES=<comma-separated|NONE>`
     - `RELEASE_DECISION=<COMMITTED|SEALED_BLOCKED|BLOCKED_ENV|BLOCKED_SPEC>`

## 验收标准
- [ ] 必交证据文件存在且可读：`/tmp/h5j_git_status_pre.out`、`/tmp/h5j_diff_name_pre.out`、`/tmp/h5j_syntax_check.out`、`/tmp/h5j_recovery_auto.out`、`/tmp/h5j_marker_scan.out`、`/tmp/h5j_decision.out`、`/tmp/h5j_git_status_post.out`、`/tmp/h5j_diff_name_post.out`；若提交成功还需 `/tmp/h5j_git_log_post.out`、`/tmp/h5j_last_commit_files.out`。
- [ ] `tests/scripts/test_recovery_auto.sh` 必须新增恢复后内容一致性断言，且同时覆盖“长度一致性 + 内容一致性（哈希或字节比对）”。
- [ ] `bash -n tests/scripts/test_recovery_auto.sh` 必须通过（`__H5J_SYNTAX_RC=0`）。
- [ ] 最小回归必须产出 `__H5J_RUN_RC=0`，且 marker 扫描可证明“recover 成功 + 内容一致性校验通过”。
- [ ] `/tmp/h5j_decision.out` 必须包含且仅包含 6 个必填键各 1 次，且字段一致性规则成立。
- [ ] 提交与封板字段一致性必须满足：`COMMIT_CREATED=1 -> COMMIT_HASH` 有效且 `SEAL_MODE=NONE`；`COMMIT_CREATED=0 && PATCH_APPLIED=1 -> SEAL_MODE!=NONE && CARRYOVER_FILES!=NONE`。
- [ ] 任务边界满足：不得修改任务边界外业务代码文件。

---
## Worker 反馈区
**@Worker：请在你的任务结束后，将执行结果、命令行输出或错误日志追加 (Append) 到此分隔线下方。**
