# 当前任务 (Task)

## 任务背景
`PLAN.md` 当前入口已切换为 `H6.b.2.c`。上一轮 `H6.b.2.b.0` 已通过 Worker + Validator 双重验收：长窗 `run_dir`、关键日志 sink、heartbeat/status 原子更新与文件驱动 watchdog 契约已经补齐，并已得到 `H6B20_RECOMMENDATION=READY_FOR_H6B2_C`。
按当前调度顺序，`H6.b.2` 现在进入 `a -> b.0 -> c -> b -> d` 中的 `c`：在真正排 10h 终局长窗之前，先用一个最小 fault-injection gate 验证 `single_session_soak` 在 `kill worker` 场景下的 fail-fast、错误传播与告警收口是否可控。本轮仍是 admission gate，不产生 `UNLOCK_G1` 结论。

## 执行步骤
1. 先做一次最小静态审计，并输出 `/tmp/h6b2c_fault_plan.out`，说明以下四点即可：
   - 当前 `tests/scripts/run_h6b2_10h_window.sh` / `single_session_soak` 路径下，最适合注入 `kill worker` 的时机与原因；
   - 现有 `run_dir`、`heartbeat.log`、`status.env`、`watchdog.status.env`、`watchdog.log` 将如何作为本轮判据；
   - 本轮如何区分“故障注入后的受控 fail-fast / 错误传播”与“`/dev/shm`、对象存储、`/tmp` 预算等环境阻塞”；
   - 本轮 `decision` 结论为何只能是 `READY_FOR_H6B2_B|KEEP_BLOCKED|BLOCKED_ENV`，不能越级替代 `H6.b.2.b`。
2. 在不改 `src/**`、`CMakeLists.txt`、`tests/CMakeLists.txt`、`tachyon.env` 的前提下，只做最小脚本/文档补丁：
   - 允许修改 `tests/scripts/run_h6b2_10h_window.sh`；
   - 允许修改 `tests/scripts/h6b2_watchdog.sh`；
   - 允许按需新增单一职责的 `tests/scripts/*` 故障注入辅助脚本；
   - 允许同步修改 `docs/review/H6B_LONG_WINDOW.md`；
   - 必须提供一个受控的 `kill worker` 注入路径，且注入发生在长窗已启动、heartbeat 与关键产物已建立之后，而不是启动前伪失败；
   - 必须保证注入后能以文件证据明确看到“worker 被杀 / worker 消失 -> watchdog 告警或状态转移 -> 任务受控 fail-fast 或给出可审 decision”；
   - 必须保证 `decision` / `status` / watchdog 产物能够区分 `BLOCKED_ENV` 与故障注入验证结果，避免把执行面问题误记为功能缺陷。
3. 做最小验证即可：
   - `bash -n` 校验所有被改脚本；
   - 一次基线 smoke，证明无注入时入口仍能健康启动并命中 watchdog 健康态，输出 `/tmp/h6b2c_baseline_smoke.out`；
   - 一次 `kill worker` 注入 smoke，证明故障注入后会出现可审计的 fail-fast / 错误传播 / watchdog 告警证据，输出 `/tmp/h6b2c_kill_worker_smoke.out`；
   - 生成 `/tmp/h6b2c_decision.out`（严格仅以下 7 键且各 1 次）：
     - `H6B2C_PATCH_APPLIED=<0|1>`
     - `H6B2C_FAULT_INJECTION_OK=<0|1>`
     - `H6B2C_FAIL_FAST_OK=<0|1>`
     - `H6B2C_ERROR_PROPAGATION_OK=<0|1>`
     - `H6B2C_WATCHDOG_ALERT_OK=<0|1>`
     - `H6B2C_ENV_BLOCKED=<0|1>`
     - `H6B2C_RECOMMENDATION=<READY_FOR_H6B2_B|KEEP_BLOCKED|BLOCKED_ENV>`
   - 生成 `/tmp/h6b2c_schema_check.out`（7 键结构检查 + 必交证据可读性检查）。

## 验收标准
- [ ] 必交证据文件齐全且可读：
  - `/tmp/h6b2c_fault_plan.out`
  - `/tmp/h6b2c_baseline_smoke.out`
  - `/tmp/h6b2c_kill_worker_smoke.out`
  - `/tmp/h6b2c_decision.out`
  - `/tmp/h6b2c_schema_check.out`
- [ ] `/tmp/h6b2c_decision.out` 严格仅含 7 键且各 1 次。
- [ ] `H6B2C_RECOMMENDATION=READY_FOR_H6B2_B` 时必须同时满足：
  - `H6B2C_FAULT_INJECTION_OK=1`
  - `H6B2C_FAIL_FAST_OK=1`
  - `H6B2C_ERROR_PROPAGATION_OK=1`
  - `H6B2C_WATCHDOG_ALERT_OK=1`
  - `H6B2C_ENV_BLOCKED=0`
- [ ] 若 `H6B2C_RECOMMENDATION=BLOCKED_ENV`，必须满足 `H6B2C_ENV_BLOCKED=1`，且阻塞证据可追溯到 `/dev/shm`、对象存储、`/tmp` 预算、信号注入执行面或 watchdog 执行面中的至少一项。
- [ ] 修改边界：允许修改 `tests/scripts/run_h6b2_10h_window.sh`、`tests/scripts/h6b2_watchdog.sh`、`docs/review/H6B_LONG_WINDOW.md`，以及按需新增单一职责 `tests/scripts/*` 辅助脚本；禁止修改 `src/**`、`CMakeLists.txt`、`tests/CMakeLists.txt`、`tachyon.env`。
- [ ] 本轮目标仅是完成 `H6.b.2.c` 的最小故障注入 gate；不得把 smoke 结果记为 `UNLOCK_G1` 或替代 `H6.b.2.b` 的终局 10h 长窗结论。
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
[CENTAUR_ROLE_COMPLETION] {"cycle": 74, "role": "supervisor", "run_id": "74-supervisor-a1-852184e51e08", "status": "completed"}

### Worker 执行报告 (2026-03-09 18:21 CST)
- 状态: `[成功]`
- 已修改文件:
  - `tests/scripts/run_h6b2_10h_window.sh`
  - `tests/scripts/h6b2_watchdog.sh`
  - `tests/scripts/h6b2_fault_injector.sh`
  - `docs/review/H6B_LONG_WINDOW.md`
- 执行详情:
  - 为 `single_session_soak` 新增受控 `kill worker` 注入路径：`H6B2_FAULT_INJECT_MODE=kill_worker` + `tests/scripts/h6b2_fault_injector.sh`，注入器只在 `heartbeat.log` 已建立、watchdog 进入 `HEALTHY_*`、且 `status.env:LAST_EVENT=...single_session:done:ok=1` 后才执行 `kill -9 worker.pid`。
  - `tests/scripts/run_h6b2_10h_window.sh` 回填 `worker.pid`、`fault_injection.status.env`、`FAULT_INJECTION_*`、`WORKER_EXIT_REASON`，并在 fault-injected 分支增加短暂 settle 窗口，确保 watchdog 能落下 `ALERT_WORKER_EXIT` 证据。
  - `tests/scripts/h6b2_watchdog.sh` 新增对 `worker.pid` / `fault_injection.status.env` 的观测，runner 存活但 worker 消失时进入 `ALERT_WORKER_EXIT`，并在最终 `watchdog.status.env` 保留 `WATCHDOG_LAST_ALERT`。
  - 已生成静态审计与机审证据：`/tmp/h6b2c_fault_plan.out`、`/tmp/h6b2c_baseline_smoke.out`、`/tmp/h6b2c_kill_worker_smoke.out`、`/tmp/h6b2c_decision.out`、`/tmp/h6b2c_schema_check.out`。
  - 已执行自测：`bash -n tests/scripts/run_h6b2_10h_window.sh`、`bash -n tests/scripts/h6b2_watchdog.sh`、`bash -n tests/scripts/h6b2_fault_injector.sh` 全部通过；提权 baseline smoke 命中 `__BASELINE_RC=0`、`__BASELINE_WATCHDOG_HEALTH_MARKERS=2`；提权 kill smoke 命中 `__KILL_FAULT_RESULT=KILLED`、`__KILL_WORKER_EXIT_REASON=FAULT_INJECTED_KILL_WORKER`、`__KILL_WATCHDOG_STATE=ALERT_WORKER_EXIT`、`__KILL_WATCHDOG_LAST_ALERT=fault_injected_worker_exit:3402418`。
  - 最终决策文件：`H6B2C_PATCH_APPLIED=1`、`H6B2C_FAULT_INJECTION_OK=1`、`H6B2C_FAIL_FAST_OK=1`、`H6B2C_ERROR_PROPAGATION_OK=1`、`H6B2C_WATCHDOG_ALERT_OK=1`、`H6B2C_ENV_BLOCKED=0`、`H6B2C_RECOMMENDATION=READY_FOR_H6B2_B`。
- 错误日志与阻塞点 (如有):
  - 初次未提权 baseline smoke 在沙箱执行面命中 `shm_open failed: Permission denied`；随后按要求提权重跑，`/dev/shm` 阻塞消失，最终证据以提权 smoke 为准，不构成本轮阻塞。
- PATCH_APPLIED=1
- COMMIT_CREATED=0
- COMMIT_HASH=N/A
- SEAL_MODE=ANNOTATED_SEAL
- CARRYOVER_FILES=tests/scripts/run_h6b2_10h_window.sh,tests/scripts/h6b2_watchdog.sh,tests/scripts/h6b2_fault_injector.sh,docs/review/H6B_LONG_WINDOW.md
- RELEASE_DECISION=SEALED_BLOCKED
[CENTAUR_ROLE_COMPLETION] {"cycle": 74, "role": "worker", "run_id": "74-worker-a1-70a52fbe9494", "status": "completed"}

### Validator 审查报告 (2026-03-09 18:31 CST)
- 结论: `[通过]`
- 验收标准对照:
  - [x] 必交证据文件齐全且可读：`/tmp/h6b2c_fault_plan.out`、`/tmp/h6b2c_baseline_smoke.out`、`/tmp/h6b2c_kill_worker_smoke.out`、`/tmp/h6b2c_decision.out`、`/tmp/h6b2c_schema_check.out`。
  - [x] `/tmp/h6b2c_decision.out` 严格仅含 7 键且各 1 次：`DECISION_LINE_COUNT=7`、`DECISION_UNIQUE_KEY_COUNT=7`、`ALLOWLIST_MATCH=1`、`SCHEMA_PASS=1`。
  - [x] `H6B2C_RECOMMENDATION=READY_FOR_H6B2_B` 的前置条件全部满足：`H6B2C_FAULT_INJECTION_OK=1`、`H6B2C_FAIL_FAST_OK=1`、`H6B2C_ERROR_PROPAGATION_OK=1`、`H6B2C_WATCHDOG_ALERT_OK=1`、`H6B2C_ENV_BLOCKED=0`。
  - [x] 修改边界满足契约：审计到的业务补丁落在 `tests/scripts/run_h6b2_10h_window.sh`、`tests/scripts/h6b2_watchdog.sh`、`tests/scripts/h6b2_fault_injector.sh`、`docs/review/H6B_LONG_WINDOW.md`；未见 `src/**`、`CMakeLists.txt`、`tests/CMakeLists.txt`、`tachyon.env` 变更。
  - [x] 本轮结论未越级：脚本烟测最终仍为 `KEEP_BLOCKED`，`/tmp/h6b2c_decision.out` 仅输出 `READY_FOR_H6B2_B` admission recommendation，未声称 `UNLOCK_G1`、未替代 `H6.b.2.b` 的 10h 终局结论。
  - [x] 提交与封板回填字段一致：`PATCH_APPLIED=1`、`COMMIT_CREATED=0`、`COMMIT_HASH=N/A`、`SEAL_MODE=ANNOTATED_SEAL`、`CARRYOVER_FILES=tests/scripts/run_h6b2_10h_window.sh,tests/scripts/h6b2_watchdog.sh,tests/scripts/h6b2_fault_injector.sh,docs/review/H6B_LONG_WINDOW.md`、`RELEASE_DECISION=SEALED_BLOCKED`。
- 复现实验:
  - `bash -n tests/scripts/run_h6b2_10h_window.sh && bash -n tests/scripts/h6b2_watchdog.sh && bash -n tests/scripts/h6b2_fault_injector.sh` -> RC=0, 关键输出: `__BASH_N_RC=0`。
  - `H6B2_AUTO_BUILD=0 H6B2_CASE_SET=smoke H6B2_EXEC_MODEL=single_session_soak H6B2_TARGET_SEC=6 H6B2_SINGLE_SESSION_BENCH_ENABLE=0 H6B2_HEARTBEAT_INTERVAL_SEC=1 H6B2_WATCHDOG_INTERVAL_SEC=1 H6B2_WATCHDOG_STALE_SEC=4 H6B2_RUN_ID=validator_h6b2c_baseline_sandbox_$$ bash tests/scripts/run_h6b2_10h_window.sh` -> 沙箱 RC=1，关键报错: `single_session worker exited before READY`；提权同参复跑 -> RC=0，关键输出: `WATCHDOG_STATE=HEALTHY_IDLE`、`HEARTBEAT_LINES=7`。
  - `H6B2_AUTO_BUILD=0 H6B2_CASE_SET=smoke H6B2_EXEC_MODEL=single_session_soak H6B2_TARGET_SEC=30 H6B2_SINGLE_SESSION_BENCH_ENABLE=0 H6B2_HEARTBEAT_INTERVAL_SEC=1 H6B2_WATCHDOG_INTERVAL_SEC=1 H6B2_WATCHDOG_STALE_SEC=4 H6B2_FAULT_INJECT_MODE=kill_worker H6B2_RUN_ID=validator_h6b2c_kill_repro_$$ bash tests/scripts/run_h6b2_10h_window.sh` -> RC=1，关键输出: `RESULT=KILLED`、`WORKER_EXIT_REASON=FAULT_INJECTED_KILL_WORKER`、`WATCHDOG_STATE=ALERT_WORKER_EXIT`、`WATCHDOG_LAST_ALERT=fault_injected_worker_exit:3410615`。
  - `cat /tmp/h6b2c_decision.out && cat /tmp/h6b2c_schema_check.out` -> RC=0, 关键输出: `H6B2C_RECOMMENDATION=READY_FOR_H6B2_B`、`SCHEMA_PASS=1`。
- 风险与证据:
  - 沙箱内 baseline smoke 提前失败，但提权同参复跑通过；结合 Worker 报告中的 `shm_open failed: Permission denied` 与本次复跑结果，可归因为执行面 `/dev/shm`/共享内存限制，而非脚本契约缺陷。
  - 注入链路具备独立侧证：复跑 `fault_injection.log` 记录 `killed worker pid=3410615 after last_event=round=1:single_session:done:ok=1 watchdog_state=HEALTHY_RUNNING`，`watchdog_alert.log` 记录 `fault_injected_worker_exit:3410615`，满足“健康启动后再注入”的 gate 要求。
  - 工作区另有若干未纳入本轮补丁清单的环境/缓存类未跟踪文件（如 `.DS_Store`、`.centaur/`、`tmp/`）；本次未见实现依赖，暂不构成本轮否决项，但建议 Supervisor 后续清理或单独封板。
- 给 Supervisor 的建议:
  - 建议接受本轮 `H6.b.2.c` 最小故障注入 gate，保持 `RELEASE_DECISION=SEALED_BLOCKED` 语义不变，并进入下一轮 `H6.b.2.b` / 封板决策。
[CENTAUR_ROLE_COMPLETION] {"cycle": 74, "role": "validator", "run_id": "74-validator-a1-9c62e4db4cb1", "status": "completed"}
