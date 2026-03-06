# 当前任务 (Task)

## 任务背景
根据人工闸门新增要求：进入 `H6`（稳定性窗口审计）之前，必须先完成测试代码的充分且全面 review。
本任务位于 `PLAN.md` 的 `Phase H -> H5.h`，目标是先审查测试脚本质量与契约覆盖，再决定是否放行 `H6.a`。

## 执行步骤
1. 前置快照与边界确认
   - 执行并留档：
     - `git status --short > /tmp/h5h_git_status_pre.out`
     - `git diff --name-only > /tmp/h5h_diff_name_pre.out`
   - 任务边界：本轮禁止修改业务代码与测试代码；仅允许在 `TASK.md` 反馈区追加报告。
   - 若发现任务边界外脏改风险，立即停止并回填唯一阻塞原因。

2. 测试代码清单与静态体检
   - 生成 review 目标清单（至少覆盖 `tests/scripts` 与根目录测试入口）：
     - `rg --files tests Testing > /tmp/h5h_test_file_list.out`
     - `printf '%s\n' run_cfitsio_test.sh >> /tmp/h5h_test_file_list.out`
     - `sort -u /tmp/h5h_test_file_list.out -o /tmp/h5h_test_file_list.out`
   - 对清单中的 shell 脚本执行语法检查并留档：
     - 输出文件：`/tmp/h5h_bash_n.out`
     - 每个脚本记录格式：`__BASH_N|<file>|RC=<int>`。

3. 全面 review 与风险分级（核心）
   - 产出覆盖矩阵：`/tmp/h5h_coverage_matrix.out`，至少包含以下列（可用 `|` 分隔）：
     - `SCRIPT`
     - `ASSERTION_TARGET`（断言对象/契约）
     - `KEY_MARKERS`（关键 marker）
     - `BLIND_SPOT`（潜在盲区）
   - 产出风险清单：`/tmp/h5h_risk_register.out`，至少包含：
     - `H5H_P0_COUNT=<int>`
     - `H5H_P1_COUNT=<int>`
     - 每条风险的“证据 + 影响 + 最小修复动作”。
   - 产出放行决策：`/tmp/h5h_decision.out`，至少包含键（键名不可改）：
     - `H5H_EVIDENCE_COMPLETE=<0|1>`
     - `H5H_REVIEW_SCOPE_COMPLETE=<0|1>`
     - `H5H_READY_FOR_H6A=<0|1>`
     - `H5H_BLOCK_REASON=<NONE|INSUFFICIENT_COVERAGE|ASSERTION_GAP|FLAKY_WINDOW|INSUFFICIENT_EVIDENCE>`
     - `H5H_MIN_ACTION=<...>`
     - `H5H_READY_FOR_VALIDATOR=<0|1>`

4. 结果一致性自检与回填
   - 执行并留档：
     - `git status --short > /tmp/h5h_git_status_post.out`
     - `git diff --name-only > /tmp/h5h_diff_name_post.out`
   - 在反馈区显式回填以下字段（键名不可改）：
     - `PATCH_APPLIED=<0|1>`
     - `COMMIT_CREATED=<0|1>`
     - `COMMIT_HASH=<hash|N/A>`
     - `SEAL_MODE=<NONE|SPLIT_COMMIT|ANNOTATED_SEAL>`
     - `CARRYOVER_FILES=<comma-separated|NONE>`
     - `RELEASE_DECISION=<COMMITTED|SEALED_BLOCKED|BLOCKED_ENV|BLOCKED_SPEC>`
   - 本轮默认口径（纯 review，无代码改动）：
     - `PATCH_APPLIED=0`
     - `COMMIT_CREATED=0`
     - `COMMIT_HASH=N/A`
     - `SEAL_MODE=ANNOTATED_SEAL`
     - `CARRYOVER_FILES=NONE`
     - `RELEASE_DECISION=SEALED_BLOCKED`

## 验收标准
- [ ] 证据文件齐全且可读：`/tmp/h5h_git_status_pre.out`、`/tmp/h5h_diff_name_pre.out`、`/tmp/h5h_test_file_list.out`、`/tmp/h5h_bash_n.out`、`/tmp/h5h_coverage_matrix.out`、`/tmp/h5h_risk_register.out`、`/tmp/h5h_decision.out`、`/tmp/h5h_git_status_post.out`、`/tmp/h5h_diff_name_post.out`。
- [ ] 覆盖矩阵至少覆盖 5 个核心测试入口，并对每个入口给出 `ASSERTION_TARGET/KEY_MARKERS/BLIND_SPOT`。
- [ ] 风险清单必须包含分级计数（`H5H_P0_COUNT/H5H_P1_COUNT`）与可执行最小修复动作。
- [ ] `H5H_EVIDENCE_COMPLETE=1` 且 `H5H_READY_FOR_VALIDATOR=1`。
- [ ] 任务边界满足：不得新增业务代码与测试代码改动（允许 `TASK.md` 仅追加反馈）。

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
- [ ] 若 `RELEASE_DECISION=SEALED_BLOCKED`，必须在反馈区给出阻塞原因与下一最小动作。
- [ ] 若 `RELEASE_DECISION=BLOCKED_SPEC`，需标注冲突条款并按契约冲突流程分流。

---
## Worker 反馈区
**@Worker：请在任务结束后，将执行结果、命令输出或错误日志追加 (Append) 到此分隔线下方。**
