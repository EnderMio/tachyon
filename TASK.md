# 当前任务 (Task)

## 任务背景
`PLAN.md` 当前入口为 `H6.b.2.pre`。上一轮 `H6.b.2.1` 已完成并通过补证收口：单会话锁等待样本与 benchmark 样本均已恢复为非零，canonical 机审链已回刷到最新补丁结果，最终结论为 `H6B21_RECOMMENDATION=READY_FOR_H6B2_PRE`。
本轮在现有主线基础上吸收了 `/tmp/h6b2_prep_20260308_192329_2646051` 中可复用草案：默认采用 `4 lanes x 3600s` 的并行短窗预检矩阵；若时长异构，则必须输出 `lane_plan.csv` 作为唯一时长事实源；lane 级证据需固定为 `window/decision/metrics/status` 四件套；preflight 需补齐对象存储可达性与脚本可执行性检查。本轮目标仍仅是判断是否进入 `H6.b.2.a / H6.b.2.b`，不得直接产出 `UNLOCK_G1`。

## 执行步骤
1. 执行 preflight 与边界快照（共享内存相关真实运行保持提权执行），并落地：
   - `/tmp/h6b2pre_git_status_pre.out`
   - `/tmp/h6b2pre_diff_name_pre.out`
   - `/tmp/h6b2pre_preflight.out`（至少包含：`TACHYON_LOCK_OBS_ENABLE` 实值、`/dev/shm` 可写探针、`df -h /tmp`、CPU 并行度探针、对象存储可达性、目标脚本可执行性）
2. 先做静态盘点，再确定 lane 设计（禁止拍脑袋新增核心参数语义）：
   - 输出 `/tmp/h6b2pre_lane_inventory.out`，列出本轮实际采用的 lane 名称、隔离标识（`RUN_ID`/`SHM_NAME`）、环境变量覆盖项、以及对应敏感性目的；
   - 固定输出 `/tmp/h6b2pre_lane_plan.csv` 作为时长事实源，默认 4 行：`baseline`、`lock_sensitivity`、`backpressure_sensitivity`、`retry_sensitivity`，每行至少包含 `lane_id,target_sec`；
   - 默认每 lane `3600s`；若实际采用异构时长或经人类闸门缩短，`lane_plan.csv` 必须反映真实目标时长；
   - 若某敏感性维度在现有脚本暴露面上不可配置，必须在 inventory 中显式标记 `UNSUPPORTED_KNOB`，并在结论中计入 blocker；不得为此修改 `src/**`。
3. 在不改 `src/**` 前提下复用/补齐 `tests/scripts/**` 的最小执行封装，并完成并行短窗预检矩阵：
   - 每个 lane 必须保持“单 worker + 单 SHM + lane 内不重置”的单会话模式；
   - 每个 lane 必须输出独立证据四件套：
     - `/tmp/h6b2pre_lane_<lane_id>_window.out`
     - `/tmp/h6b2pre_lane_<lane_id>_decision.out`
     - `/tmp/h6b2pre_lane_<lane_id>_metrics.out`
     - `/tmp/h6b2pre_lane_<lane_id>_status.out`
   - 所有 lane 都必须保留 `lock_wait` / `bench` / `timeout` / `recommendation` 关键摘要，且产物前缀不得串线；
   - 若任一 lane 命中 `ENOSPC`、`RC77` 或 `/dev/shm`/S3/`/tmp` 环境阻塞，只允许收敛到 `BLOCKED_ENV`，不得在本轮擅自扩展为业务代码返工。
4. 生成矩阵汇总与机审结论：
   - `/tmp/h6b2pre_lane_matrix.tsv`（每个 lane 一行，至少包含：`lane`、`target_sec`、`rc`、`lock_sample_count`、`bench_sample_count`、`timeout_or_fail_count`、`recommendation`、`artifact_prefix`）
   - `/tmp/h6b2pre_metrics_aggregate.out`
   - `/tmp/h6b2pre_machine_assert.out`
   - `/tmp/h6b2pre_decision_keys.allowlist`（严格列出本轮 `decision.out` 允许出现的 10 个键名）
   - `/tmp/h6b2pre_decision.out`（严格仅以下 10 键且各 1 次）：
     - `H6B2PRE_PATCH_APPLIED=<0|1>`
     - `H6B2PRE_BASELINE_OK=<0|1>`
     - `H6B2PRE_LANE_COUNT=<non-negative integer>`
     - `H6B2PRE_PASS_COUNT=<non-negative integer>`
     - `H6B2PRE_SENSITIVITY_OK=<0|1>`
     - `H6B2PRE_ARTIFACTS_OK=<0|1>`
     - `H6B2PRE_ENV_BLOCKED=<0|1>`
     - `H6B2PRE_BLOCKER_COUNT=<non-negative integer>`
     - `H6B2PRE_READY_FOR_H6B2_A=<0|1>`
     - `H6B2PRE_RECOMMENDATION=<READY_FOR_H6B2_A|KEEP_BLOCKED|BLOCKED_ENV>`
   - `/tmp/h6b2pre_schema_check.out`（10 键结构检查 + allowlist 校验 + 必交证据可读性检查）
5. 输出 post 快照并在反馈区回填流程字段：
   - `/tmp/h6b2pre_git_status_post.out`
   - `/tmp/h6b2pre_diff_name_post.out`

## 验收标准
- [ ] 必交证据文件齐全且可读：
  - `/tmp/h6b2pre_git_status_pre.out`
  - `/tmp/h6b2pre_diff_name_pre.out`
  - `/tmp/h6b2pre_preflight.out`
  - `/tmp/h6b2pre_lane_inventory.out`
  - `/tmp/h6b2pre_lane_plan.csv`
  - `/tmp/h6b2pre_lane_matrix.tsv`
  - `/tmp/h6b2pre_metrics_aggregate.out`
  - `/tmp/h6b2pre_machine_assert.out`
  - `/tmp/h6b2pre_decision_keys.allowlist`
  - `/tmp/h6b2pre_decision.out`
  - `/tmp/h6b2pre_schema_check.out`
  - `/tmp/h6b2pre_git_status_post.out`
  - `/tmp/h6b2pre_diff_name_post.out`
- [ ] `/tmp/h6b2pre_decision.out` 严格仅含 10 键且各 1 次，且键集与 `/tmp/h6b2pre_decision_keys.allowlist` 完全一致。
- [ ] 每个 lane 均存在独立 `window/decision/metrics/status` 四件套，且 lane 前缀不串线。
- [ ] `H6B2PRE_RECOMMENDATION=READY_FOR_H6B2_A` 时必须同时满足：
  - `H6B2PRE_PATCH_APPLIED=1`
  - `H6B2PRE_BASELINE_OK=1`
  - `H6B2PRE_LANE_COUNT>=4`
  - `H6B2PRE_PASS_COUNT=H6B2PRE_LANE_COUNT`
  - `H6B2PRE_SENSITIVITY_OK=1`
  - `H6B2PRE_ARTIFACTS_OK=1`
  - `H6B2PRE_ENV_BLOCKED=0`
  - `H6B2PRE_BLOCKER_COUNT=0`
  - `H6B2PRE_READY_FOR_H6B2_A=1`
- [ ] 若 `H6B2PRE_RECOMMENDATION=BLOCKED_ENV`，必须满足 `H6B2PRE_ENV_BLOCKED=1`，且阻塞证据可追溯到 `ENOSPC`、`RC77`、`/dev/shm` 不可写、对象存储不可达或 `/tmp` 预算不足中的至少一项。
- [ ] 修改边界：允许修改 `tests/scripts/**` 与必要 `docs/review/**`；禁止修改 `src/**`、`CMakeLists.txt`、`tests/CMakeLists.txt`、`tachyon.env`。
- [ ] 本轮结论仅用于判断是否进入 `H6.b.2.a / H6.b.2.b`；不得直接给出 `UNLOCK_G1`。
- [ ] 反馈区必须回填以下字段（键名固定）：
  - `PATCH_APPLIED=<0|1>`
  - `COMMIT_CREATED=<0|1>`
  - `COMMIT_HASH=<hash|N/A>`
  - `SEAL_MODE=<NONE|SPLIT_COMMIT|ANNOTATED_SEAL>`
  - `CARRYOVER_FILES=<comma-separated|NONE>`
  - `RELEASE_DECISION=<COMMITTED|SEALED_BLOCKED|BLOCKED_ENV|BLOCKED_SPEC>`
- [ ] 回填一致性规则：
  - 若 `COMMIT_CREATED=1`，则 `COMMIT_HASH` 必须有效且 `SEAL_MODE=NONE`；
  - 若 `COMMIT_CREATED=0` 且 `PATCH_APPLIED=1`，则 `SEAL_MODE!=NONE` 且 `CARRYOVER_FILES!=NONE`。

---
## Worker 反馈区
**@Worker：请在你的任务结束后，将执行结果、命令行输出或错误日志追加 (Append) 到此分隔线下方。**
[CENTAUR_ROLE_COMPLETION] {"cycle": 71, "role": "supervisor", "run_id": "71-supervisor-a1-193f19f09bb5", "status": "completed"}

### Worker 执行报告 (2026-03-09 14:09:31 CST)
- 状态: 
- 已修改文件:
  - [H6B2PRE] completed matrix_run_id=h6b2pre_20260309_140931_3281618_32319 decision=BLOCKED_ENV
[H6B2PRE] artifacts decision=/tmp/h6b2pre_decision.out matrix=/tmp/h6b2pre_lane_matrix.tsv schema=/tmp/h6b2pre_schema_check.out
- 执行详情:
  按人工闸门将 H6.b.2.pre 并行矩阵从默认 3600s 缩短为 ，新增最小封装脚本 [H6B2PRE] completed matrix_run_id=h6b2pre_20260309_140932_3281751_7557 decision=BLOCKED_ENV
[H6B2PRE] artifacts decision=/tmp/h6b2pre_decision.out matrix=/tmp/h6b2pre_lane_matrix.tsv schema=/tmp/h6b2pre_schema_check.out，落地产物  与各 lane  四件套。自测执行 [H6B2PRE] completed matrix_run_id=h6b2pre_20260309_140932_3281885_614 decision=BLOCKED_ENV
[H6B2PRE] artifacts decision=/tmp/h6b2pre_decision.out matrix=/tmp/h6b2pre_lane_matrix.tsv schema=/tmp/h6b2pre_schema_check.out（提权），结果： 为 ，，，， 为 。preflight 复核显示  可写、对象存储可达、 预算充足；阻塞点收敛为  在当前  暴露面下标记 。
- 错误日志与阻塞点 (如有):
  无新的运行时错误；唯一 blocker 见 ：。
- 提交与封板回填字段:
  - 
  - 
  - 
  - 
  - 
  - 

### Worker 执行报告（更正） (2026-03-09 14:12:07 CST)
- 状态: `[成功]`
- 已修改文件:
  - `tests/scripts/run_h6b2_pre_matrix.sh`
- 执行详情:
  更正说明：上一条 `Worker 执行报告` 在追加时被 shell 反引号误触发，内容污染；本条为有效回填结果。
  已按人工闸门将 H6.b.2.pre 并行矩阵缩短为 `4 lanes x 300s`，新增最小封装脚本 `tests/scripts/run_h6b2_pre_matrix.sh`，并用提权执行 `bash -lc 'H6B2PRE_TARGET_SEC=300 bash tests/scripts/run_h6b2_pre_matrix.sh'` 完成矩阵。随后用复用模式 `H6B2PRE_REUSE_EXISTING=1` 从已完成的 `matrix_run_id=h6b2pre_20260309_140304_3264564_14433` 回刷固定路径证据，修复了误追加命令对 `/tmp/h6b2pre_*` 的覆盖。
  关键结果：`/tmp/h6b2pre_decision.out` 为 `H6B2PRE_RECOMMENDATION=KEEP_BLOCKED`，`H6B2PRE_BASELINE_OK=1`，`H6B2PRE_PASS_COUNT=3`，`H6B2PRE_SENSITIVITY_OK=0`；`/tmp/h6b2pre_schema_check.out` 为 `SCHEMA_PASS=1`。preflight 显示 `/dev/shm` 可写、对象存储可达、`/tmp` 预算充足。
- 错误日志与阻塞点 (如有):
  无新的运行时错误。唯一 blocker 为 `retry_sensitivity`：`/tmp/h6b2pre_lane_retry_sensitivity_metrics.out` 中 `support_status=UNSUPPORTED_KNOB:single_session_soak_only_invokes_tachyon_recover_stats_and_bench_path_not_commit_retry`，因此本轮仅能给出 `KEEP_BLOCKED`，不能推进到 `H6.b.2.a`。
- 提交与封板回填字段:
  - `PATCH_APPLIED=1`
  - `COMMIT_CREATED=0`
  - `COMMIT_HASH=N/A`
  - `SEAL_MODE=ANNOTATED_SEAL`
  - `CARRYOVER_FILES=tests/scripts/run_h6b2_pre_matrix.sh`
  - `RELEASE_DECISION=SEALED_BLOCKED`
