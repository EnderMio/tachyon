# 当前任务 (Task)

## 任务背景
`PLAN.md` 已将 `H5.d/H5.e` 验收通过，当前关键路径推进到 `Phase H -> H5.f`。
本轮目标是“登记并预留缓存/淘汰策略参数的环境变量化入口”，但默认必须保持未启用，避免在 H5 主门禁收敛阶段引入行为扰动。

## 执行步骤
1. 边界与封板前置检查
   - 先留档：`git status --short > /tmp/h5f_git_status_pre.out`。
   - 先留档：`git diff -- src/worker/s3_worker.cpp TASK.md > /tmp/h5f_diff_pre.out`。
   - 若发现本轮新增了任务边界外业务代码改动，停止实现并在反馈区回写阻塞原因。

2. 预留入口实现（仅登记，不启用）
   - 允许改动文件：
     - `src/worker/s3_worker.cpp`
   - 在 Worker 启动配置阶段新增“缓存/淘汰策略参数预留入口”，至少覆盖以下 key（键名固定）：
     - `TACHYON_SPEAR_MIN_CONFIDENCE`
     - `TACHYON_SPEAR_PREFETCH_PAGES`
     - `TACHYON_SPEAR_MIN_FREE_HEADROOM_RATIO_PCT`
     - `TACHYON_EVICTION_TRIGGER_FREE_RATIO_PCT`
     - `TACHYON_EVICTION_TARGET_FREE_RATIO_PCT`
     - `TACHYON_EVICTION_BATCH_PAGES`
     - `TACHYON_EVICTION_TICK_MS`
     - `TACHYON_EMERGENCY_FLUSH_MAX_FILES_PER_PASS`
   - 要求：
     - 允许解析并记录来源（`default|env`），非法输入回退默认并打印告警（含 `key/raw/reason`）。
     - 启动阶段打印一次预留参数生效视图（至少包含 `component`、`group=cache_policy_reserved`、`key`、`value`、`source`）。
     - **默认不启用行为变更**：本轮不得把上述 env 值接入 SPEAR/eviction 实际决策路径；现有 `constexpr` 行为保持不变。

3. 构建与验证
   - 至少执行：`cmake --build build -j`，留档 `/tmp/h5f_build.out`。
   - 默认轮（提权执行面）：`source tachyon.env && bash tests/scripts/test_recovery_auto.sh`，留档 `/tmp/h5f_default_run.out`。
   - 预留轮（提权执行面）：注入本轮新增 cache/eviction env 后执行同一脚本，留档 `/tmp/h5f_reserved_run.out`。
   - marker 扫描与断言，产出 `/tmp/h5f_marker_scan.out`：
     - 默认轮应命中 `group=cache_policy_reserved source=default`；
     - 预留轮应命中 `group=cache_policy_reserved` 且对应 key 的 `source=env`；
     - 兼容 marker（如 `[Stats]`）至少一次命中。
   - 若受执行面限制导致不可验证，仅允许回写 `BLOCKED_ENV` 并给出下一最小动作。

4. 决策回填（含提交/封板字段）
   - 产出 `/tmp/h5f_decision.out`，至少包含：
     - `H5F_RESERVED_KEYS_READY=<0|1>`
     - `H5F_RESERVED_LOGGING_READY=<0|1>`
     - `H5F_NO_BEHAVIOR_CHANGE=<0|1>`
     - `H5F_BUILD_RC=<0|1>`
     - `H5F_DEFAULT_RUN_RC=<0|1>`
     - `H5F_RESERVED_RUN_RC=<0|1>`
     - `H5F_RELEASE_DECISION=<READY_FOR_H5G|BLOCKED_ENV|BLOCKED_IMPL>`
     - `H5F_MIN_ACTION=<若阻塞，下一步最小动作一句话>`
     - `PATCH_APPLIED=<0|1>`
     - `COMMIT_CREATED=<0|1>`
     - `COMMIT_HASH=<hash|N/A>`
     - `SEAL_MODE=<NONE|SPLIT_COMMIT|ANNOTATED_SEAL>`
     - `CARRYOVER_FILES=<comma-separated|NONE>`
     - `RELEASE_DECISION=<COMMITTED|SEALED_BLOCKED|BLOCKED_ENV|BLOCKED_SPEC>`

5. 边界复核
   - 回填“本轮实际改动文件清单 + 每个文件一句改动意图”。
   - 严禁新增任务边界外业务代码改动。

## 验收标准
- [ ] 已提交证据文件：`/tmp/h5f_git_status_pre.out`、`/tmp/h5f_diff_pre.out`、`/tmp/h5f_build.out`、`/tmp/h5f_default_run.out`、`/tmp/h5f_reserved_run.out`、`/tmp/h5f_marker_scan.out`、`/tmp/h5f_decision.out`。
- [ ] 改动范围仅限：`src/worker/s3_worker.cpp`（`TASK.md` 仅允许追加反馈）。
- [ ] 预留入口已建立：上述 8 个 key 全部可解析并打印 `group=cache_policy_reserved` 视图。
- [ ] 默认不启用成立：未引入 SPEAR/eviction 运行时行为变化（原有常量驱动路径保持不变）。
- [ ] 已回填提交与封板字段（键名不可改）：`PATCH_APPLIED`、`COMMIT_CREATED`、`COMMIT_HASH`、`SEAL_MODE`、`CARRYOVER_FILES`、`RELEASE_DECISION`。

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
**@Worker：请在你的任务结束后，将执行结果、命令输出或错误日志追加 (Append) 到此分隔线下方。**
