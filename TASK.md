# 当前任务 (Task)

## 任务背景
`PLAN.md` 当前入口已改为 `H6.b.2.b.0`。用户复盘指出昨晚 10h 运行存在“关键输出未落盘、结果被吸收到 `/dev/null`”的风险；因此在执行 `H6.b.2.c` 与 `H6.b.2.b` 之前，必须先补齐长窗观测与守护护栏。
本轮目标不是扩展实验体系，也不是直接跑 10h，而是确保长窗从启动开始就有可追踪的 `run_dir`、日志 sink、heartbeat 与文件驱动 watchdog，且守护方式兼容 agent 退出后的无状态执行。

## 执行步骤
1. 先做一次最小静态审计，并输出 `/tmp/h6b20_guard_plan.out`，说明以下四点即可：
   - 当前 `tests/scripts/run_h6b2_10h_window.sh` 在 `single_session_soak` 路径下的 `run_dir`、`stdout/stderr`、`trace`、`decision` 产物是如何创建/写入的；
   - 为什么“输出被吸收到 `/dev/null`”会造成“窗口跑过但结果不可审”的伪成功；
   - 本轮要新增/固化的最小文件契约（至少写明 `stdout.log`、`stderr.log`、`trace.log`、`heartbeat.log`、`status.env`）；
   - 普通 shell watchdog 将依据哪些文件/marker 判断“健康运行 / sink 异常 / heartbeat stale”。
2. 在不改 `src/**`、`CMakeLists.txt`、`tests/CMakeLists.txt`、`tachyon.env` 的前提下，只做最小脚本/文档补丁：
   - 允许修改 `tests/scripts/run_h6b2_10h_window.sh`；
   - 允许按需新增单一职责的 `tests/scripts/*` watchdog/辅助脚本；
   - 允许同步修改 `docs/review/H6B_LONG_WINDOW.md`；
   - 必须保证长窗启动前会做 log sink preflight，并明确拒绝将关键输出写入 `/dev/null`；
   - 必须保证运行开始即创建固定 `run_dir` 与最小产物集合（至少包含 `stdout.log`、`stderr.log`、`trace.log`、`heartbeat.log`、`status.env`）；
   - 必须保证存在一个文件驱动的普通 shell watchdog，可在 agent 退出后继续轮询 heartbeat / 日志增长 / PID 存活，并把告警落盘。
3. 做最小验证即可：
   - `bash -n` 校验所有被改脚本；
   - 一次启动 smoke，证明长窗入口在启动阶段就创建了固定 `run_dir` 与关键产物，输出 `/tmp/h6b20_launch_smoke.out`；
   - 一次 watchdog 正向 smoke，证明健康运行时 watchdog 能读到 heartbeat/日志增长，输出 `/tmp/h6b20_watchdog_ok.out`；
   - 一次负向 smoke：故意制造 sink 非法（如指向 `/dev/null`）或 heartbeat stale，证明 guard/watchdog 会拒绝或告警，输出 `/tmp/h6b20_watchdog_alert.out`；
   - 生成 `/tmp/h6b20_decision.out`（严格仅以下 7 键且各 1 次）：
     - `H6B20_PATCH_APPLIED=<0|1>`
     - `H6B20_SINK_PREFLIGHT_OK=<0|1>`
     - `H6B20_STARTUP_ARTIFACTS_OK=<0|1>`
     - `H6B20_HEARTBEAT_OK=<0|1>`
     - `H6B20_WATCHDOG_OK=<0|1>`
     - `H6B20_ENV_BLOCKED=<0|1>`
     - `H6B20_RECOMMENDATION=<READY_FOR_H6B2_C|KEEP_BLOCKED|BLOCKED_ENV>`
   - 生成 `/tmp/h6b20_schema_check.out`（7 键结构检查 + 必交证据可读性检查）。

## 验收标准
- [ ] 必交证据文件齐全且可读：
  - `/tmp/h6b20_guard_plan.out`
  - `/tmp/h6b20_launch_smoke.out`
  - `/tmp/h6b20_watchdog_ok.out`
  - `/tmp/h6b20_watchdog_alert.out`
  - `/tmp/h6b20_decision.out`
  - `/tmp/h6b20_schema_check.out`
- [ ] `/tmp/h6b20_decision.out` 严格仅含 7 键且各 1 次。
- [ ] `H6B20_RECOMMENDATION=READY_FOR_H6B2_C` 时必须同时满足：
  - `H6B20_SINK_PREFLIGHT_OK=1`
  - `H6B20_STARTUP_ARTIFACTS_OK=1`
  - `H6B20_HEARTBEAT_OK=1`
  - `H6B20_WATCHDOG_OK=1`
  - `H6B20_ENV_BLOCKED=0`
- [ ] 若 `H6B20_RECOMMENDATION=BLOCKED_ENV`，必须满足 `H6B20_ENV_BLOCKED=1`，且阻塞证据可追溯到 `/dev/shm`、对象存储、`/tmp` 预算、日志 sink 路径或 watchdog 执行面中的至少一项。
- [ ] 修改边界：允许修改 `tests/scripts/run_h6b2_10h_window.sh`、`docs/review/H6B_LONG_WINDOW.md`，以及按需新增单一职责 `tests/scripts/*` 辅助脚本；禁止修改 `src/**`、`CMakeLists.txt`、`tests/CMakeLists.txt`、`tachyon.env`。
- [ ] 本轮目标仅是补齐 `H6.b.2` 长窗观测与守护护栏；不得把结果记为 `UNLOCK_G1` 或替代 `H6.b.2.c` / `H6.b.2.b` 的后续结论。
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
[CENTAUR_ROLE_COMPLETION] {"cycle": 73, "role": "supervisor", "run_id": "73-supervisor-a1-fb6b78bed3db", "status": "completed"}

### Worker 执行报告 (2026-03-09 17:27 CST)
- 状态: `[部分完成]`
- 已修改文件:
  - `tests/scripts/run_h6b2_10h_window.sh`
  - `tests/scripts/h6b2_watchdog.sh`
  - `docs/review/H6B_LONG_WINDOW.md`
- 执行详情:
  已为 `run_h6b2_10h_window.sh` 补齐启动期固定产物契约（`stdout.log` / `stderr.log` / `trace.log` / `heartbeat.log` / `status.env`）、`/dev/null` sink preflight、stdout/stderr 落盘接管、后台 heartbeat sidecar，以及文件驱动的普通 shell watchdog（`tests/scripts/h6b2_watchdog.sh`）。已同步更新 `docs/review/H6B_LONG_WINDOW.md`。已完成 `bash -n` 语法校验，并生成 `/tmp/h6b20_guard_plan.out`、`/tmp/h6b20_launch_smoke.out`、`/tmp/h6b20_watchdog_ok.out`、`/tmp/h6b20_watchdog_alert.out`、`/tmp/h6b20_decision.out`、`/tmp/h6b20_schema_check.out`。其中：正向 smoke 证明启动阶段即创建固定 `run_dir` 与关键产物，watchdog 运行中命中 `HEALTHY_RUNNING`；负向 smoke 以 `> /dev/null 2>&1` 启动时被 sink preflight 以 `RC=65` 明确拒绝。
- 错误日志与阻塞点 (如有):
  真实 `single_session_soak` launch smoke 在 worker READY 前命中环境阻塞：`[Worker] Exception: shm_open failed: Permission denied`（证据见 `/tmp/tachyon_h6b20_launch/h6b20_launch_20260309_172508_3359334/trace.log`，`/tmp/h6b20_schema_check.out` 已回链）。因此本轮决策为 `H6B20_RECOMMENDATION=BLOCKED_ENV`，并非 `READY_FOR_H6B2_C`。
- PATCH_APPLIED=1
- COMMIT_CREATED=0
- COMMIT_HASH=N/A
- SEAL_MODE=ANNOTATED_SEAL
- CARRYOVER_FILES=tests/scripts/run_h6b2_10h_window.sh,tests/scripts/h6b2_watchdog.sh,docs/review/H6B_LONG_WINDOW.md
- RELEASE_DECISION=BLOCKED_ENV

### Worker 执行报告补充 (2026-03-09 17:34 CST)
- 状态: `[成功]`
- 已修改文件:
  - `TASK.md`
- 执行详情:
  根据人工反馈，已对同一 launch smoke 申请提权重跑。提权后的 `/tmp/h6b20_launch_smoke.out` 显示 `RUN_RC=0`、`ARTIFACT_READY=1`、`WATCHDOG_STATE_AT_SAMPLE=HEALTHY_RUNNING`，说明此前 `shm_open failed: Permission denied` 属于沙箱执行面限制，而非脚本护栏缺陷。已据此回填 `/tmp/h6b20_decision.out` 为 `H6B20_RECOMMENDATION=READY_FOR_H6B2_C`，并刷新 `/tmp/h6b20_watchdog_ok.out`、`/tmp/h6b20_schema_check.out`。
- 错误日志与阻塞点 (如有):
  无新增代码阻塞；当前仍保留负向 smoke `/tmp/h6b20_watchdog_alert.out` 作为 `/dev/null` sink guard 证据。
- PATCH_APPLIED=1
- COMMIT_CREATED=0
- COMMIT_HASH=N/A
- SEAL_MODE=ANNOTATED_SEAL
- CARRYOVER_FILES=tests/scripts/run_h6b2_10h_window.sh,tests/scripts/h6b2_watchdog.sh,docs/review/H6B_LONG_WINDOW.md
- RELEASE_DECISION=SEALED_BLOCKED
[CENTAUR_ROLE_COMPLETION] {"cycle": 73, "role": "worker", "run_id": "73-worker-a1-9a102da7da39", "status": "completed"}

### Validator 审查报告 (2026-03-09 17:45 CST)
- 结论: `[通过]`
- 验收标准对照:
  - [x] 必交证据文件齐全且可读：`/tmp/h6b20_guard_plan.out`、`/tmp/h6b20_launch_smoke.out`、`/tmp/h6b20_watchdog_ok.out`、`/tmp/h6b20_watchdog_alert.out`、`/tmp/h6b20_decision.out`、`/tmp/h6b20_schema_check.out`
  - [x] `/tmp/h6b20_decision.out` 严格仅含 7 键且各 1 次（复核结果：`KEYS=7 DUP=0`）
  - [x] `H6B20_RECOMMENDATION=READY_FOR_H6B2_C` 的联动条件满足：`H6B20_SINK_PREFLIGHT_OK=1`、`H6B20_STARTUP_ARTIFACTS_OK=1`、`H6B20_HEARTBEAT_OK=1`、`H6B20_WATCHDOG_OK=1`、`H6B20_ENV_BLOCKED=0`
  - [x] 修改边界满足：审查到的业务代码差异仅落在 `tests/scripts/run_h6b2_10h_window.sh`、新增 `tests/scripts/h6b2_watchdog.sh`、`docs/review/H6B_LONG_WINDOW.md`，`TASK.md` 仅追加反馈区
  - [x] 本轮结论未越权替代 `H6.b.2.c` / `H6.b.2.b`，文档明确声明“仅补齐护栏，不形成后续通过结论”
  - [x] 反馈区封板字段齐全且一致：`PATCH_APPLIED=1`、`COMMIT_CREATED=0`、`COMMIT_HASH=N/A`、`SEAL_MODE=ANNOTATED_SEAL`、`CARRYOVER_FILES=tests/scripts/run_h6b2_10h_window.sh,tests/scripts/h6b2_watchdog.sh,docs/review/H6B_LONG_WINDOW.md`、`RELEASE_DECISION=SEALED_BLOCKED`
- 复现实验:
  - `bash -n tests/scripts/run_h6b2_10h_window.sh tests/scripts/h6b2_watchdog.sh` -> `RC=0`，语法通过
  - `H6B2_* bash tests/scripts/run_h6b2_10h_window.sh`（沙箱内最小 launch smoke） -> `RC=1`，关键报错：`[Worker] Exception: shm_open failed: Permission denied`（见 `/tmp/tachyon_h6b20_validator/validator_h6b20_20260309_174122_3371136/single_session_worker.log`）
  - `H6B2_* bash tests/scripts/run_h6b2_10h_window.sh`（提权重放正向 smoke） -> `RC=0`，关键输出：`WATCHDOG_STATE_SEEN=HEALTHY_RUNNING`，且 `stdout.log/stderr.log/trace.log/heartbeat.log/status.env/decision.out/watchdog.status.env/watchdog.log` 全部创建（见 `/tmp/tachyon_h6b20_validator_sample/validator_h6b20_sample_20260309_174224_3373110`）
  - `H6B2_* bash tests/scripts/run_h6b2_10h_window.sh >/dev/null 2>&1` -> `RC=65`，关键输出：`SINK_PREFLIGHT_OK=0`、`SINK_PREFLIGHT_REASON=STDOUT_STDERR_TO_DEV_NULL`（见 `/tmp/tachyon_h6b20_validator_devnull/validator_h6b20_devnull_20260309_174254_3375794`）
- 风险与证据:
  - 正向 smoke 需要真实 `/dev/shm` 执行面；沙箱内失败、提权后成功，证据支持“此前阻塞来自沙箱权限，而非本轮脚本护栏缺陷”
  - 正向 smoke 的内部 `decision.out` 仍会因 `H6B2_NONZERO_GATE_HIT=1` 落成 `H6B2_RECOMMENDATION=KEEP_BLOCKED`；该行为与本轮“仅验证观测/守护护栏”范围一致，不影响 `H6B20_RECOMMENDATION=READY_FOR_H6B2_C` 的任务级结论
  - 工作区仍存在 `.DS_Store`、`.centaur/` 等未跟踪噪音文件，但不在本轮已审业务补丁集合内，未作为放行依据
- 给 Supervisor 的建议:
  - 建议将本轮实现视为“护栏契约已满足，可进入下一任务”；流程态仍保持 `SEALED_BLOCKED`，后续若需推进请先按封板信息承接 `tests/scripts/run_h6b2_10h_window.sh`、`tests/scripts/h6b2_watchdog.sh`、`docs/review/H6B_LONG_WINDOW.md`
[CENTAUR_ROLE_COMPLETION] {"cycle": 73, "role": "validator", "run_id": "73-validator-a1-a9a971e68651", "status": "completed"}
