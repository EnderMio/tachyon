# 当前任务 (Task)

## 任务背景
`PLAN.md` 当前入口已切换为 `H6.b.2.b.pre`。根据人类最新排班约束，正式无人值守 `36000s` 长窗更适合在 `2026-03-10 00:00` 之后启动；当前时段距离该窗口仍约 5 小时，因此不应现在直接消耗 `H6.b.2.b` 的终局窗口。
按更新后的调度顺序，`H6.b.2` 现在先进入 `a -> b.0 -> c -> b.pre -> b.smoke -> b -> d` 中的 `b.pre`：对照 `实验设计与指标清单.md` 做一次更充分全面的指标/证据 review，明确“今晚正式长窗必须有的指标”“5 分钟 rehearsal 可先验证的指标”“可后置到 `H6.c/J3` 的论文级指标”，并固化今夜发车 checklist。

## 执行步骤
1. 只做静态 review 与文档级固化，不启动 `36000s` 长窗；阅读并交叉核对以下材料：
   - `实验设计与指标清单.md`
   - `PLAN.md` 中 `H6.b.2` / `H6.c` 当前节点
   - `docs/review/H6B_LONG_WINDOW.md`
   - `TASK.md` 上一版 `H6.b.2.b` 的终局指标要求
2. 输出 `/tmp/h6b2b_pre_metric_review.out`，至少包含以下三组内容：
   - `H6.b.2.b` 今晚必须具备的指标与证据：至少覆盖 `P95`、`P99`、`LATENCY_VOLATILITY`、`TIMEOUT_RATE`、`RETRY_SUCCESS_RATE`、`LOCK_WAIT_SAMPLE_COUNT`、`BENCH_SAMPLE_COUNT`、`WATCHDOG_FINAL_STATE`、`STATUS_LAST_EVENT`、`THRESHOLD_PROFILE_ID`、`THRESHOLD_DIFF_NOTE`；
   - 5 分钟同路径 rehearsal（下一轮 `H6.b.2.b.smoke`）可以先验证哪些项，哪些项必须等正式 `36000s` 窗口才有资格作为终局证据；
   - 可明确后置到 `H6.c/J3` 的指标/实验项，例如正式 `G2=SHM-only`、`strace -c`、CPU/context switch、队列分布、`READ_MISS/Range GET/UploadPart/U/W` 全量面板、自动出图/环境指纹 pipeline。
3. 输出 `/tmp/h6b2b_pre_launch_checklist.out`，给出今夜 `2026-03-10 00:00` 前后的 launch checklist，至少包含：
   - 正式发车的单一命令行；
   - `/dev/shm`、对象存储、`/tmp` 预算、watchdog 执行面、log sink、run_dir 的 preflight 检查项；
   - 若 preflight 失败，分别应回流到 `BLOCKED_ENV`、`KEEP_BLOCKED` 还是后置 `H6.c` 的分流规则；
   - 明确下一轮 `H6.b.2.b.smoke` 的目标与边界：仅做 5 分钟同路径 rehearsal，不得产出 `UNLOCK_G1`。
4. 如有必要，只允许最小文档补丁：
   - 允许修改 `docs/review/H6B_LONG_WINDOW.md`；
   - 禁止修改 `src/**`、`tests/scripts/**`、`CMakeLists.txt`、`tests/CMakeLists.txt`、`tachyon.env`；
   - 文档补丁只能用于同步 launch checklist、指标口径或 `H6.c/J3` 后置边界，不得偷偷放宽 `H6.b.2.b` 的 `36000s` 条件或阈值要求。
5. 生成 `/tmp/h6b2b_pre_decision.out`（严格仅以下 6 键且各 1 次）：
   - `H6B2BPRE_PATCH_APPLIED=<0|1>`
   - `H6B2BPRE_METRIC_AUDIT_OK=<0|1>`
   - `H6B2BPRE_LAUNCH_CHECKLIST_OK=<0|1>`
   - `H6B2BPRE_READY_FOR_SMOKE=<0|1>`
   - `H6B2BPRE_ENV_BLOCKED=<0|1>`
   - `H6B2BPRE_RECOMMENDATION=<READY_FOR_H6B2_B_SMOKE|KEEP_BLOCKED|BLOCKED_ENV>`
6. 生成 `/tmp/h6b2b_pre_schema_check.out`（6 键结构检查 + 必交证据可读性检查）。

## 验收标准
- [ ] 必交证据文件齐全且可读：
  - `/tmp/h6b2b_pre_metric_review.out`
  - `/tmp/h6b2b_pre_launch_checklist.out`
  - `/tmp/h6b2b_pre_decision.out`
  - `/tmp/h6b2b_pre_schema_check.out`
- [ ] `/tmp/h6b2b_pre_decision.out` 严格仅含 6 键且各 1 次。
- [ ] `H6B2BPRE_RECOMMENDATION=READY_FOR_H6B2_B_SMOKE` 时必须同时满足：
  - `H6B2BPRE_METRIC_AUDIT_OK=1`
  - `H6B2BPRE_LAUNCH_CHECKLIST_OK=1`
  - `H6B2BPRE_READY_FOR_SMOKE=1`
  - `H6B2BPRE_ENV_BLOCKED=0`
- [ ] `/tmp/h6b2b_pre_metric_review.out` 必须明确区分：
  - 今晚 `H6.b.2.b` 必须具备的终局指标；
  - 下一轮 `H6.b.2.b.smoke` 可先验证的 rehearsal 指标；
  - 可后置到 `H6.c/J3` 的论文级指标/实验项。
- [ ] 若发生文档修改，边界仅允许 `docs/review/H6B_LONG_WINDOW.md`；禁止修改 `src/**`、`tests/scripts/**`、`CMakeLists.txt`、`tests/CMakeLists.txt`、`tachyon.env`。
- [ ] 本轮只做 review + checklist 固化，不得启动正式 `36000s` 长窗，不得把任何 review 结论记为 `UNLOCK_G1`。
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
