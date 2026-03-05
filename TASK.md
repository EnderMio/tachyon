# 当前任务 (Task)

## 任务背景
`PLAN.md` 中 `Phase G -> G0` 已解除阻塞，当前进入下一个待执行项 `G1`。本任务目标是进行**低风险拆分**：先把 `s3_worker.cpp` 中“启动与接线类职责”（桶校验 / 错误码映射 / S3->Registry 同步辅助）抽离到 `worker_s3_bootstrap.*`，在不改变运行语义的前提下，降低主文件耦合度，为后续 `G2/G3` 拆分建立稳定边界。

## 执行步骤
1. 先做静态边界梳理（先诊断后改动）：
   - 在 `src/worker/s3_worker.cpp` 中定位“可归入 bootstrap 职责”的函数/辅助结构，形成清单并在报告中给出原始行号证据。
   - 明确“本轮不迁移”的高风险路径（如 upload 主管线、cache policy、read-miss 关键状态机）。
2. 实施最小拆分补丁（只做 G1 范围）：
   - 新增 `src/worker/worker_s3_bootstrap.hpp` 与 `src/worker/worker_s3_bootstrap.cpp`。
   - 将第 1 步确认的 bootstrap 逻辑迁移至新文件，并在 `src/worker/s3_worker.cpp` 完成最小接线替换。
   - 如构建系统需要，补齐对应构建清单（仅限为编译通过所需的最小改动）。
3. 执行构建验证：
   - `cmake -S . -B build`
   - `cmake --build build -j`
4. 执行最小回归（真实 `/dev/shm` 环境）：
   - `source tachyon.env && READ_MISS_MODE=gating bash tests/scripts/test_read_miss_rollback.sh`
   - `source tachyon.env && bash tests/scripts/test_recovery_auto.sh`
   - `source tachyon.env && bash tests/scripts/test_crc32_guard.sh`
   - 若 `test_recovery_auto.sh` 因 `per-file lock timeout` 首次失败，允许按既有 SOP 最多重试 2 次，并在报告中保留首次失败与重试通过证据。
5. 在反馈区追加完整报告：
   - 变更文件清单（含新增文件）。
   - 迁移函数清单（旧位置 -> 新位置）与 `s3_worker.cpp` 体量变化（行数前后对比）。
   - 构建/回归命令的 `RC`、关键 marker、日志路径。
   - 边界声明（是否存在 TASK 范围外改动）。

## 验收标准
- [ ] 仅在 G1 边界内完成拆分：新增 `src/worker/worker_s3_bootstrap.hpp`、`src/worker/worker_s3_bootstrap.cpp`，并最小修改 `src/worker/s3_worker.cpp`（及必要构建清单）。
- [ ] `cmake -S . -B build` 与 `cmake --build build -j` 均 `RC=0`。
- [ ] 三条最小回归命令最终均 `RC=0`，且关键 marker 齐全（`READ_MISS rollback PASS`、`[Recovery-Auto] PASS`、`[CRC32-Guard] PASS`）。
- [ ] 提交可复核证据：迁移函数映射、行数变化、命令输出路径、重试说明（如发生）。
- [ ] 不得引入 TASK 范围外业务改动。

---
## Worker 反馈区
**@Worker：请在你的任务结束后，将执行结果、命令行输出或错误日志追加 (Append) 到此分隔线下方。**
