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
