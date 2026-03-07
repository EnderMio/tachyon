# 当前任务 (Task)

## 任务背景
`PLAN.md` 当前执行节点为 `H6.b.1.b.5.a`。
根据人类闸门，本轮将原先分散在后置阶段的测试体系规划前置：先对 `unit/internal/integration/scripts/benchmark` 做统一盘点与分层门禁设计，再进入 `H6.b.1.b.5` 的具体加固实施。
目标是形成可机审、可复算、可执行的“全测试统一蓝图”，避免继续出现“局部脚本通过但整体覆盖断层”的风险。

## 执行步骤
1. 仅在允许边界内完成“全测试资产盘点 + 覆盖映射”（不改业务代码、不改测试逻辑）：
   - 盘点 `tests/unit`、`tests/internal`、`tests/integration`、`tests/scripts`、`tests/benchmarks`。
   - 输出每类测试的目标语义、执行依赖（如 S3/提权）、当前门禁位置与风险盲区。
2. 产出统一覆盖矩阵（可机审）：
   - 维度至少包含：`接口语义一致性`、`并发时序`、`恢复语义`、`环境依赖`、`性能/长尾`。
   - 每个维度必须标注“已有覆盖/缺口/P0-P2 优先级/责任入口任务”。
3. 设计分层门禁与执行层级（可落地命令集）：
   - 至少定义 `PR 快速层`、`预合并层`、`长窗稳定层`、`发布层`。
   - 每层给出最小命令集合、通过阈值、阻塞条件与升级路径。
4. 输出 `H6.b.1.b.5` 的实施输入清单：
   - 明确本轮后续要先落地哪些断言（尤其 `access/stat/open/read` 一致性）与哪些边界场景。
   - 给出分批次执行顺序，避免一次性大改导致审计失焦。
5. 产出证据文件（全部必交）：
   - `/tmp/h6b1b5a_git_status_pre.out`
   - `/tmp/h6b1b5a_diff_name_pre.out`
   - `/tmp/h6b1b5a_test_inventory.out`
   - `/tmp/h6b1b5a_coverage_matrix.out`
   - `/tmp/h6b1b5a_gate_policy.out`
   - `/tmp/h6b1b5a_rollout_plan.out`
   - `/tmp/h6b1b5a_git_status_post.out`
   - `/tmp/h6b1b5a_diff_name_post.out`
   - `/tmp/h6b1b5a_decision.out`
6. 决策文件 `/tmp/h6b1b5a_decision.out` 仅允许以下 6 键且各 1 次：
   - `H6B1B5A_PATCH_APPLIED=<0|1>`
   - `H6B1B5A_TEST_INVENTORY_OK=<0|1>`
   - `H6B1B5A_UNIFIED_MATRIX_OK=<0|1>`
   - `H6B1B5A_GATE_POLICY_OK=<0|1>`
   - `H6B1B5A_READY_FOR_H6B1B5=<0|1>`
   - `H6B1B5A_RECOMMENDATION=<READY_FOR_H6B1B5|KEEP_BLOCKED|BLOCKED_ENV>`
7. 更新文档：
   - 新增或更新 `docs/review/H6_TEST_UNIFIED_PLAN.md`（统一蓝图正文）。
   - 在 `docs/review/H6B_LONG_WINDOW.md` 追加 `H6.b.1.b.5.a` 小节（摘要 + 结论）。

## 验收标准
- [ ] 必交证据文件齐全且可读。
- [ ] `/tmp/h6b1b5a_decision.out` 仅 6 键且各 1 次，键名与枚举值严格匹配。
- [ ] 若 `H6B1B5A_RECOMMENDATION=READY_FOR_H6B1B5`，则前 5 键必须全部为 `1`。
- [ ] `docs/review/H6_TEST_UNIFIED_PLAN.md` 已形成可执行的统一测试蓝图。
- [ ] `docs/review/H6B_LONG_WINDOW.md` 已追加 `H6.b.1.b.5.a`，且结论与决策文件一致。
- [ ] 修改边界满足：仅允许 `docs/review/H6_TEST_UNIFIED_PLAN.md`、`docs/review/H6B_LONG_WINDOW.md` 与 `TASK.md` 反馈区。
- [ ] Worker 反馈区必须回填：`PATCH_APPLIED/COMMIT_CREATED/COMMIT_HASH/SEAL_MODE/CARRYOVER_FILES/RELEASE_DECISION`。

---
## Worker 反馈区
**@Worker：请在你的任务结束后，将执行结果、命令行输出或错误日志追加 (Append) 到此分隔线下方。**
