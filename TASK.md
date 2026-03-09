# 当前任务 (Task)

## 任务背景
`PLAN.md` 当前入口已切换为 `H6.b.2.a`。上一轮 `H6.b.2.pre` 已由 Supervisor 基于 `/tmp/h6b2pre_*` 证据人工验收通过：`decision.out` 10 键齐全、`schema_check` 为 `SCHEMA_PASS=1`、4 个 lane 的 `window/decision/metrics/status` 四件套齐全，最终结论为 `H6B2PRE_RECOMMENDATION=READY_FOR_H6B2_A`。
本轮目标是把 `H6.b.2` 的终局执行入口彻底收敛到“`single_session_soak` = 单 worker + 单 SHM + 全程不重置”的单会话模型，并让 `short_matrix_loop` 明确退回为 preflight 专用，不能再被误当成 `H6.b.2.b` 的通过依据。同时补齐 `docs/review/H6B_LONG_WINDOW.md`，让文档口径与当前执行模型一致。

## 执行步骤
1. 先做静态审计与前后快照，禁止直接拍补丁：
   - 输出 `/tmp/h6b2a_git_status_pre.out`
   - 输出 `/tmp/h6b2a_diff_name_pre.out`
   - 输出 `/tmp/h6b2a_audit.out`，至少说明：
     - `tests/scripts/run_h6b2_10h_window.sh` 当前哪些入口仍可能让 `short_matrix_loop` 混入终局长窗语义；
     - `tests/scripts/run_h6b2_10h_supervised.sh` 当前是否仍允许 segment/restart 破坏“单 worker + 单 SHM + 不重置”；
     - `docs/review/H6B_LONG_WINDOW.md` 与 `PLAN.md` / `DESIGN.md` 的口径差异点。
2. 在不改 `src/**`、`CMakeLists.txt`、`tests/CMakeLists.txt`、`tachyon.env` 的前提下，落地最小执行模型 guard：
   - 允许修改 `tests/scripts/run_h6b2_10h_window.sh`；
   - 允许修改 `tests/scripts/run_h6b2_10h_supervised.sh`；
   - 允许同步修改 `docs/review/H6B_LONG_WINDOW.md`；
   - 必须确保 `H6.b.2.b`/终局长窗入口只能走 `single_session_soak`，并显式输出“单 worker + 单 SHM + 全程不重置”约束 marker；
   - 必须确保 `short_matrix_loop` 只能作为 preflight/precheck 使用；若被用于终局长窗入口，脚本必须明确拒绝或阻塞，并输出可机审 marker；
   - 不得为了通过 guard 而修改 `src/**` 或弱化既有内容一致性断言。
3. 完成最小 smoke 级验证（真实 `/dev/shm` 相关步骤继续使用提权真实环境）：
   - `bash -n` 校验所有被改脚本；
   - 运行一次正向 smoke，证明终局入口实际走的是 `single_session_soak`，并落地：
     - `/tmp/h6b2a_single_session_smoke.out`
     - `/tmp/h6b2a_single_session_status.out`
   - 运行一次负向 guard smoke，故意尝试让终局入口走 `short_matrix_loop`，并落地：
     - `/tmp/h6b2a_guard_reject.out`
   - 若人类闸门要求缩短 smoke 时长，必须在证据中显式写出真实 `target_sec`，但不得把缩短 smoke 伪装为 `H6.b.2.b` 正式长窗。
4. 生成本轮机审结论：
   - `/tmp/h6b2a_decision_keys.allowlist`
   - `/tmp/h6b2a_decision.out`（严格仅以下 7 键且各 1 次）：
     - `H6B2A_PATCH_APPLIED=<0|1>`
     - `H6B2A_SINGLE_SESSION_MODEL_OK=<0|1>`
     - `H6B2A_SHORT_LOOP_REJECTED=<0|1>`
     - `H6B2A_DOC_SYNC_OK=<0|1>`
     - `H6B2A_ENV_BLOCKED=<0|1>`
     - `H6B2A_READY_FOR_H6B2_B=<0|1>`
     - `H6B2A_RECOMMENDATION=<READY_FOR_H6B2_B|KEEP_BLOCKED|BLOCKED_ENV>`
   - `/tmp/h6b2a_schema_check.out`（7 键结构检查 + allowlist 校验 + 证据可读性检查）
5. 输出 post 快照并在反馈区回填流程字段：
   - `/tmp/h6b2a_git_status_post.out`
   - `/tmp/h6b2a_diff_name_post.out`

## 验收标准
- [ ] 必交证据文件齐全且可读：
  - `/tmp/h6b2a_git_status_pre.out`
  - `/tmp/h6b2a_diff_name_pre.out`
  - `/tmp/h6b2a_audit.out`
  - `/tmp/h6b2a_single_session_smoke.out`
  - `/tmp/h6b2a_single_session_status.out`
  - `/tmp/h6b2a_guard_reject.out`
  - `/tmp/h6b2a_decision_keys.allowlist`
  - `/tmp/h6b2a_decision.out`
  - `/tmp/h6b2a_schema_check.out`
  - `/tmp/h6b2a_git_status_post.out`
  - `/tmp/h6b2a_diff_name_post.out`
- [ ] `/tmp/h6b2a_decision.out` 严格仅含 7 键且各 1 次，且键集与 `/tmp/h6b2a_decision_keys.allowlist` 完全一致。
- [ ] `H6B2A_RECOMMENDATION=READY_FOR_H6B2_B` 时必须同时满足：
  - `H6B2A_PATCH_APPLIED=1`
  - `H6B2A_SINGLE_SESSION_MODEL_OK=1`
  - `H6B2A_SHORT_LOOP_REJECTED=1`
  - `H6B2A_DOC_SYNC_OK=1`
  - `H6B2A_ENV_BLOCKED=0`
  - `H6B2A_READY_FOR_H6B2_B=1`
- [ ] 若 `H6B2A_RECOMMENDATION=BLOCKED_ENV`，必须满足 `H6B2A_ENV_BLOCKED=1`，且阻塞证据可追溯到 `/dev/shm`、对象存储、`/tmp` 预算或脚本执行环境中的至少一项。
- [ ] 修改边界：允许修改 `tests/scripts/run_h6b2_10h_window.sh`、`tests/scripts/run_h6b2_10h_supervised.sh`、`docs/review/H6B_LONG_WINDOW.md`；禁止修改 `src/**`、`CMakeLists.txt`、`tests/CMakeLists.txt`、`tachyon.env`。
- [ ] 本轮目标仅是固化 `H6.b.2` 的终局执行模型与 guard；不得直接把 smoke 结果记为 `UNLOCK_G1` 或替代 `H6.b.2.b` 的 10h 长窗结论。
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
