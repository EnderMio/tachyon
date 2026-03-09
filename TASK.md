# 当前任务 (Task)

## 任务背景
`PLAN.md` 当前入口已切换为 `H6.b.2.b.ready`。根据人类最新要求，原先拆开的 `H6.b.2.b.pre` 与 `H6.b.2.b.smoke` 已精简为统一的 readiness gate：先完成今夜发车前的指标/证据 review 与 launch checklist，再在条件满足时执行一次 5 分钟同路径 rehearsal。
当前时段距离正式无人值守 `36000s` 长窗的目标启动窗口 `2026-03-10 00:00` 仍有数小时，因此本轮不应直接消耗 `H6.b.2.b` 的终局窗口；本轮目标是用一轮合并任务把‘今晚是否适合发车’这件事审清楚。

## 执行步骤
1. 先做静态 review，不启动正式 `36000s` 长窗；阅读并交叉核对以下材料：
   - `实验设计与指标清单.md`
   - `PLAN.md` 中 `H6.b.2` / `H6.c` 当前节点
   - `docs/review/H6B_LONG_WINDOW.md`
   - `TASK.md` 上一版 `H6.b.2.b` / `H6.b.2.b.pre` 的终局指标与 checklist 要求
2. 输出 `/tmp/h6b2b_ready_review.out`，至少明确以下三组内容：
   - 今晚 `H6.b.2.b` 必须具备的终局指标与证据：至少覆盖 `P95`、`P99`、`LATENCY_VOLATILITY`、`TIMEOUT_RATE`、`RETRY_SUCCESS_RATE`、`LOCK_WAIT_SAMPLE_COUNT`、`BENCH_SAMPLE_COUNT`、`WATCHDOG_FINAL_STATE`、`STATUS_LAST_EVENT`、`THRESHOLD_PROFILE_ID`、`THRESHOLD_DIFF_NOTE`；
   - 本轮 5 分钟同路径 rehearsal 可以先验证哪些项，哪些项必须等正式 `36000s` 窗口才有资格作为终局证据；
   - 可明确后置到 `H6.c/J3` 的指标/实验项，例如正式 `G2=SHM-only`、`strace -c`、CPU/context switch、队列分布、`READ_MISS/Range GET/UploadPart/U/W` 全量面板、自动出图/环境指纹 pipeline。
3. 输出 `/tmp/h6b2b_ready_launch_checklist.out`，给出今夜 `2026-03-10 00:00` 前后的 launch checklist，至少包含：
   - 正式发车的单一命令行；
   - `/dev/shm`、对象存储、`/tmp` 预算、watchdog 执行面、log sink、`run_dir` 的 preflight 检查项；
   - 若 preflight 失败，分别应回流到 `BLOCKED_ENV`、`KEEP_BLOCKED` 还是后置 `H6.c` 的分流规则；
   - 本轮 5 分钟 rehearsal 的目标与边界：仅验证发车、落盘与 decision 收口，不得产出 `UNLOCK_G1`。
4. 若静态 review 未命中显式 `BLOCKED_ENV` 或规格阻塞，则执行一次 5 分钟同路径 rehearsal：
   - 必须复用正式 `terminal_long_window + single_session_soak` 路径与 `run_dir/heartbeat/watchdog/sink` 契约；
   - 不得启动正式 `36000s` 长窗，不得以短窗结果冒充 `UNLOCK_G1`；
   - 输出 `/tmp/h6b2b_ready_smoke.out`，至少包含启动信息、`run_id`、`run_dir`、退出 RC、`WATCHDOG_STATE`、`STATUS_LAST_EVENT`、关键产物路径与最终 recommendation。
5. 如有必要，只允许最小脚本/文档补丁：
   - 允许修改 `tests/scripts/run_h6b2_10h_window.sh`；
   - 允许修改 `tests/scripts/h6b2_watchdog.sh`；
   - 允许按需修改/新增单一职责 `tests/scripts/*` 辅助脚本；
   - 允许修改 `docs/review/H6B_LONG_WINDOW.md`；
   - 禁止修改 `src/**`、`CMakeLists.txt`、`tests/CMakeLists.txt`、`tachyon.env`；
   - 补丁只能用于 readiness gate 的发车、落盘、watchdog、decision 收口或 checklist 同步，不得放宽 `H6.b.2.b` 的 `36000s` 条件或阈值要求。
6. 生成 `/tmp/h6b2b_ready_decision.out`（严格仅以下 7 键且各 1 次）：
   - `H6B2BREADY_PATCH_APPLIED=<0|1>`
   - `H6B2BREADY_REVIEW_OK=<0|1>`
   - `H6B2BREADY_LAUNCH_CHECKLIST_OK=<0|1>`
   - `H6B2BREADY_SMOKE_STARTED=<0|1>`
   - `H6B2BREADY_SMOKE_OK=<0|1>`
   - `H6B2BREADY_ENV_BLOCKED=<0|1>`
   - `H6B2BREADY_RECOMMENDATION=<READY_FOR_H6B2_B|KEEP_BLOCKED|BLOCKED_ENV>`
7. 生成 `/tmp/h6b2b_ready_schema_check.out`（7 键结构检查 + 必交证据可读性检查）。

## 验收标准
- [ ] 必交证据文件齐全且可读：
  - `/tmp/h6b2b_ready_review.out`
  - `/tmp/h6b2b_ready_launch_checklist.out`
  - `/tmp/h6b2b_ready_smoke.out`（若 `H6B2BREADY_SMOKE_STARTED=1`）
  - `/tmp/h6b2b_ready_decision.out`
  - `/tmp/h6b2b_ready_schema_check.out`
- [ ] `/tmp/h6b2b_ready_decision.out` 严格仅含 7 键且各 1 次。
- [ ] `H6B2BREADY_RECOMMENDATION=READY_FOR_H6B2_B` 时必须同时满足：
  - `H6B2BREADY_REVIEW_OK=1`
  - `H6B2BREADY_LAUNCH_CHECKLIST_OK=1`
  - `H6B2BREADY_SMOKE_STARTED=1`
  - `H6B2BREADY_SMOKE_OK=1`
  - `H6B2BREADY_ENV_BLOCKED=0`
- [ ] `H6B2BREADY_RECOMMENDATION=BLOCKED_ENV` 时必须满足 `H6B2BREADY_ENV_BLOCKED=1`，且阻塞证据可追溯到 `/dev/shm`、对象存储、`/tmp` 预算、watchdog 执行面或其它明确执行面约束中的至少一项。
- [ ] `/tmp/h6b2b_ready_review.out` 必须明确区分：
  - 今晚 `H6.b.2.b` 必须具备的终局指标；
  - 本轮 rehearsal 可先验证的 readiness 指标；
  - 可后置到 `H6.c/J3` 的论文级指标/实验项。
- [ ] 本轮只做 readiness gate，不得启动正式 `36000s` 长窗，不得把任何 review/smoke 结论记为 `UNLOCK_G1`。
- [ ] 反馈区必须回填以下字段（键名固定）：
  - `PATCH_APPLIED=<0|1>`
  - `COMMIT_CREATED=<0|1>`
  - `COMMIT_HASH=<hash|N/A>`
  - `SEAL_MODE=<NONE|SPLIT_COMMIT|ANNOTATED_SEAL>`
  - `CARRYOVER_FILES=<comma-separated|NONE>`
  - `RELEASE_DECISION=<COMMITTED|SEALED_BLOCKED|BLOCKED_ENV|BLOCKED_SPEC>`

---
## Worker 反馈区
**@Worker：请在你的任务结束后，将执行结果、命令行输出或错误日志追加 (Append) 到此分隔线下方。**
