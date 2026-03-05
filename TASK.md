# 当前任务 (Task)

## 任务背景
`PLAN.md` 中 `Phase H (P0)` 的 `H0` 已验收完成，已形成长尾 SLO 与统一 `obs_v1` 观测口径。
当前进入 `H1`：在不改变现有失败语义与脚本兼容性的前提下，为 Worker/Recover 的锁等待关键路径落地最小观测埋点，为后续 H2~H5 提供真实分位数据基础。

## 执行步骤
1. 仅在最小边界内改码（禁止越界）：
   - 允许修改：`src/worker/s3_worker.cpp`、`src/tools/tachyon_recover.cpp`。
   - 不允许修改：锁算法实现（如 `core/per_file_rwlock.hpp`）、事件协议、测试脚本断言逻辑。
2. 在以下关键路径补齐 `obs_v1` 追加式 marker（保留旧前缀，不替换旧日志正文）：
   - `worker/upload precheck`
   - `worker/fsync/file_close precheck`（含 ack/reclaim 相关锁等待点）
   - `recover/recover-orphans commit`（含 precheck/upload/commit 关键锁点）
3. 埋点字段至少包含：
   - `component`、`path`、`phase`、`op`、`meta_offset`、`wait_ms`、`retry_idx`、`retry_max`、`result`、`errno`。
   - 锁等待耗时必须覆盖成功与失败两条路径，确保后续可计算分位数。
4. 提供低开销开关并默认关闭：
   - 建议使用环境变量开关（例如 `TACHYON_LOCK_OBS_ENABLE`），默认不输出新增字段或只输出最小必要字段。
   - 开启后输出格式必须为追加段：`| obs_v1 key=value ...`。
5. 完成本地验证并在反馈区给出证据：
   - 构建验证：`cmake -S . -B build && cmake --build build -j`。
   - 运行最小回归：`source tachyon.env && bash tests/scripts/test_recovery_auto.sh`（若环境受限需注明并给等价证据）。
   - 提供样例日志（至少 3 行，覆盖 worker + recover，且包含 `obs_v1` 字段）。
   - 提供兼容性证据：证明旧 marker 前缀（如 `[Upload][FSYNC]`、`[Recover]`、`[Stats]`）仍可 grep 命中。

## 验收标准
- [ ] `src/worker/s3_worker.cpp` 与 `src/tools/tachyon_recover.cpp` 完成 H1 最小观测埋点，且默认低开销关闭，不改变既有错误码与控制流语义。
- [ ] 新增日志采用 `| obs_v1 key=value` 追加式格式，字段覆盖 `wait_ms/result/errno` 与重试维度，且成功/失败路径均有观测。
- [ ] 构建命令通过（`RC=0`），并提交最小回归或等价受限说明。
- [ ] 提供样例日志与 grep 证据，证明“新增可观测字段可用 + 旧脚本锚点未破坏”。
- [ ] 本轮改动边界符合任务要求（仅目标源码文件 + `TASK.md` 追加反馈）。

---
## Worker 反馈区
**@Worker：请在你的任务结束后，将执行结果、命令行输出或错误日志追加 (Append) 到此分隔线下方。**
