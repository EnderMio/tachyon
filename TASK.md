# 当前任务 (Task)

## 任务背景
`PLAN.md` 中 `Phase F -> F3 -> F3.4` 已验收通过，M3（Worker 消费侧唤醒链路）完成收口。

当前进入 `Phase F -> F4`：需要将现有人工复验命令沉淀为可重复执行的最小回归脚本，固定覆盖“触发/解除/超时”三类背压场景，降低后续回归的人为操作漂移。

## 执行步骤
1. 环境校验：执行 `source tachyon.env`，记录本轮关键参数与共享内存可达性检查结果；若出现 `/dev/shm` 权限限制，按既有流程提权后重跑。
2. 新增脚本 `tests/scripts/test_backpressure_guard.sh`（可复用已验证命令模板）：
   - 采用独立 `RUN_ROOT` 留档（放置每轮 `hold.log`/`write.log`/`worker.log`/`stats.log`）。
   - 覆盖并判定三类场景：`event=enter_throttled`（触发）、`event=notify_open` 或 `event=exit_throttled|event=wakeup`（解除）、`event=timeout`（超时）。
   - 输出固定汇总 marker（例如 `__BP_TRIGGER_OK`、`__BP_RELEASE_OK`、`__BP_TIMEOUT_OK`、`__BP_CMD_RC`）。
3. 执行静态与运行验证：
   - `bash -n tests/scripts/test_backpressure_guard.sh`
   - `bash tests/scripts/test_backpressure_guard.sh | tee /tmp/test_backpressure_guard_latest.out`
4. 在反馈区追加原样证据：
   - 脚本输出的固定 marker 与 `__BP_CMD_RC`。
   - marker grep 结果（至少包含 `event=enter_throttled`、`event=notify_open|event=exit_throttled|event=wakeup`、`event=timeout`）。
   - `RUN_ROOT` 路径与关键日志文件路径。
5. 边界声明：明确说明是否修改业务代码文件；若无修改请明确“仅新增/修改测试脚本与 TASK.md”。

## 验收标准
- [ ] 已新增 `tests/scripts/test_backpressure_guard.sh`，并具备可执行的最小回归能力。
- [ ] 脚本已覆盖并输出三类场景证据：触发、解除、超时。
- [ ] `bash -n` 与脚本实跑均完成，且 `__BP_CMD_RC=0`。
- [ ] 已提供固定 marker、grep 原样证据、`RUN_ROOT` 与日志路径。
- [ ] 日志中不得出现 `Bad file descriptor`、`SyntaxError`、`No such file` 等命令级错误。
- [ ] 已明确声明是否修改业务代码文件。

---
## Worker 反馈区
**@Worker：请在你的任务结束后，将执行结果、命令行输出或错误日志追加 (Append) 到此分隔线下方。**
