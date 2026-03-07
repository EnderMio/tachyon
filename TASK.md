# 当前任务 (Task)

## 任务背景
`PLAN.md` 当前执行节点为 `H6.b.1.b.5`。
上一轮 `H6.b.1.b.4.a` 已通过 Validator 验收并收敛“真实缺失对象 `access/stat` 假阳性可见”问题，但长窗放行仍受阻于测试体系缺口：当前脚本对 `RC/PASS` 依赖较重，尚未把 `access/stat/open/read` 语义一致性升级为稳定机审断言。
本轮目标是在不扩展业务需求的前提下，完成测试体系加固并形成可复算放行结论，为后续 `H6.b.1.b` 1 小时等价审计提供质量前置保障。

## 执行步骤
1. 在允许边界内完成最小测试补丁（优先 `tests/scripts/**`）：将 `access/stat/open/read` 一致性升级为机审断言，至少覆盖以下两类语义场景：
   - 正例：preload budget 命中对象的一致可用。
   - 负例：随机缺失 key 的一致失败（不得出现“可见但不可读”）。
2. 补齐边界场景回归（至少覆盖以下两项，并输出结构化结果）：
   - 高基数/批量 key 场景（避免单 key 偶然通过）。
   - 跨会话场景（重启或独立会话下语义仍一致）。
3. 执行最小回归集并留证：
   - `bash tests/scripts/test_read_miss_rollback.sh`
   - `bash tests/scripts/test_recovery_auto.sh`
   - `bash tests/scripts/test_backpressure_guard.sh`
   - `bash tests/scripts/test_crc32_guard.sh`
4. 产出证据文件（全部必交）：
   - `/tmp/h6b1b5_git_status_pre.out`
   - `/tmp/h6b1b5_diff_name_pre.out`
   - `/tmp/h6b1b5_patch_summary.out`
   - `/tmp/h6b1b5_parity_matrix.out`
   - `/tmp/h6b1b5_boundary_matrix.out`
   - `/tmp/h6b1b5_regression_matrix.out`
   - `/tmp/h6b1b5_git_status_post.out`
   - `/tmp/h6b1b5_diff_name_post.out`
   - `/tmp/h6b1b5_decision.out`
5. 决策文件 `/tmp/h6b1b5_decision.out` 仅允许以下 6 键且各 1 次：
   - `H6B1B5_PATCH_APPLIED=<0|1>`
   - `H6B1B5_PARITY_ASSERTIONS_OK=<0|1>`
   - `H6B1B5_BOUNDARY_SCENARIOS_OK=<0|1>`
   - `H6B1B5_REGRESSION_OK=<0|1>`
   - `H6B1B5_READY_FOR_H6B1B=<0|1>`
   - `H6B1B5_RECOMMENDATION=<READY_FOR_H6B1B|KEEP_BLOCKED|BLOCKED_ENV>`
6. 更新 `docs/review/H6B_LONG_WINDOW.md`，追加 `H6.b.1.b.5` 小节（测试补丁摘要、场景覆盖结果、决策结论）。

## 验收标准
- [ ] 必交证据文件齐全且可读。
- [ ] `/tmp/h6b1b5_decision.out` 仅 6 键且各 1 次，键名与枚举值严格匹配。
- [ ] 若 `H6B1B5_RECOMMENDATION=READY_FOR_H6B1B`，则前 5 键必须全部为 `1`。
- [ ] `docs/review/H6B_LONG_WINDOW.md` 已追加 `H6.b.1.b.5`，且结论与决策文件一致。
- [ ] 修改边界满足：仅允许 `tests/scripts/**`、`docs/review/H6B_LONG_WINDOW.md` 与 `TASK.md` 反馈区。
- [ ] Worker 反馈区必须回填：`PATCH_APPLIED/COMMIT_CREATED/COMMIT_HASH/SEAL_MODE/CARRYOVER_FILES/RELEASE_DECISION`。

---
## Worker 反馈区
**@Worker：请在你的任务结束后，将执行结果、命令行输出或错误日志追加 (Append) 到此分隔线下方。**
