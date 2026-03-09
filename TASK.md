# 当前任务 (Task)

## 任务背景
`PLAN.md` 当前入口仍为 `H6.b.2.a`。上一轮 `H6.b.2.pre` 已人工验收通过，当前不再扩展新取证面；本轮只做一件事：把 `H6.b.2.b` 的终局执行入口锁死为 `single_session_soak`，并确保 `short_matrix_loop` 只能留在 preflight/precheck。
按最新调度，`H6.b.2` 的执行顺序已调整为 `H6.b.2.a -> H6.b.2.c -> H6.b.2.b -> H6.b.2.d`：10h 长窗被后移为最终调度项，因此本轮仍只做 guard-only 最小任务。

## 执行步骤
1. 先做一次最小静态审计，并输出 `/tmp/h6b2a_guard_summary.out`，说明三点即可：
   - `tests/scripts/run_h6b2_10h_window.sh` 当前终局入口是否可能误走 `short_matrix_loop`；
   - `tests/scripts/run_h6b2_10h_supervised.sh` 当前是否仍允许 segment/restart 破坏终局单会话语义；
   - `docs/review/H6B_LONG_WINDOW.md` 是否落后于当前口径。
2. 在不改 `src/**`、`CMakeLists.txt`、`tests/CMakeLists.txt`、`tachyon.env` 的前提下，只做最小 guard 补丁：
   - 允许修改 `tests/scripts/run_h6b2_10h_window.sh`；
   - 允许修改 `tests/scripts/run_h6b2_10h_supervised.sh`；
   - 允许同步修改 `docs/review/H6B_LONG_WINDOW.md`；
   - 必须保证 `H6.b.2.b`/终局长窗入口只能走 `single_session_soak`；
   - 必须保证若试图用 `short_matrix_loop` 进入终局长窗，脚本会明确拒绝/阻塞并输出可机审 marker。
3. 做最小验证即可：
   - `bash -n` 校验所有被改脚本；
   - 一次正向 smoke，证明终局入口实际走 `single_session_soak`，输出 `/tmp/h6b2a_single_session_smoke.out`；
   - 一次负向 smoke，故意尝试让终局入口走 `short_matrix_loop`，输出 `/tmp/h6b2a_guard_reject.out`；
   - 生成 `/tmp/h6b2a_decision.out`（严格仅以下 6 键且各 1 次）：
     - `H6B2A_PATCH_APPLIED=<0|1>`
     - `H6B2A_MODEL_GUARD_OK=<0|1>`
     - `H6B2A_SHORT_LOOP_REJECTED=<0|1>`
     - `H6B2A_DOC_SYNC_OK=<0|1>`
     - `H6B2A_ENV_BLOCKED=<0|1>`
     - `H6B2A_RECOMMENDATION=<READY_FOR_H6B2_B|KEEP_BLOCKED|BLOCKED_ENV>`
   - 生成 `/tmp/h6b2a_schema_check.out`（6 键结构检查 + 必交证据可读性检查）。

## 验收标准
- [ ] 必交证据文件齐全且可读：
  - `/tmp/h6b2a_guard_summary.out`
  - `/tmp/h6b2a_single_session_smoke.out`
  - `/tmp/h6b2a_guard_reject.out`
  - `/tmp/h6b2a_decision.out`
  - `/tmp/h6b2a_schema_check.out`
- [ ] `/tmp/h6b2a_decision.out` 严格仅含 6 键且各 1 次。
- [ ] `H6B2A_RECOMMENDATION=READY_FOR_H6B2_B` 时必须同时满足：
  - `H6B2A_MODEL_GUARD_OK=1`
  - `H6B2A_SHORT_LOOP_REJECTED=1`
  - `H6B2A_DOC_SYNC_OK=1`
  - `H6B2A_ENV_BLOCKED=0`
- [ ] 若 `H6B2A_RECOMMENDATION=BLOCKED_ENV`，必须满足 `H6B2A_ENV_BLOCKED=1`，且阻塞证据可追溯到 `/dev/shm`、对象存储、`/tmp` 预算或脚本执行环境中的至少一项。
- [ ] 修改边界：允许修改 `tests/scripts/run_h6b2_10h_window.sh`、`tests/scripts/run_h6b2_10h_supervised.sh`、`docs/review/H6B_LONG_WINDOW.md`；禁止修改 `src/**`、`CMakeLists.txt`、`tests/CMakeLists.txt`、`tachyon.env`。
- [ ] 本轮目标仅是锁死终局执行模型；不得把 smoke 结果记为 `UNLOCK_G1` 或替代 `H6.b.2.b` 的 10h 长窗结论。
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
