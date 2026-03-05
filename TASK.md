# 当前任务 (Task)

## 任务背景
在最新调度中，项目目标从“功能正确 + 可恢复”升级为“低延迟 + 长尾可控”。
`PLAN.md` 已新增 `Phase H (P0)`，当前首个待执行项为 `H0`：先定义长尾 SLO 与统一观测口径，避免在缺乏量化基线时直接推进实现改动。

## 执行步骤
1. 现状静态盘点（只读分析）：
   - 梳理 `src/worker/s3_worker.cpp`、`src/tools/tachyon_recover.cpp`、`tests/scripts/test_recovery_auto.sh` 中与锁等待/超时/重试相关的现有日志与语义。
   - 在报告中给出证据（文件路径 + 行号 + 现有字段）。
2. 产出 H0 的 SLO 草案（必须量化）：
   - 至少覆盖指标：`lock_wait_ms` 的 `p50/p95/p99/p99.9`、`timeout_rate`、`retry_success_rate`。
   - 指标按关键路径分组：至少区分 `upload precheck`、`fsync/file_close precheck`、`recover commit`。
3. 定义统一观测口径与 marker/schema：
   - 给出统一日志字段集合（示例：`path`、`meta_offset`、`phase`、`wait_ms`、`retry_idx`、`retry_max`、`result`、`errno`）。
   - 给出兼容策略：如何与现有 marker 共存，避免破坏现有脚本 grep。
4. 输出 H1 最小实施边界（仅计划，不改代码）：
   - 明确 H1 需要改动的最小文件清单与每个文件职责。
   - 明确“本轮不做”的高风险改动边界（如锁算法重写、协议语义改造）。
5. 在反馈区追加完整分析报告：
   - SLO 表格（指标名、阈值、统计窗口、失败判定）。
   - 统一 schema 与样例日志行（建议格式）。
   - H1 改动边界清单与风险说明。

## 验收标准
- [ ] 提供可执行的 H0 SLO 草案，包含 `p50/p95/p99/p99.9`、`timeout_rate`、`retry_success_rate`，并按关键路径分组。
- [ ] 提供统一 marker/schema 方案，字段定义完整且包含与现有日志兼容策略。
- [ ] 提供 H1 的最小改动边界（文件清单 + 职责 + 非目标边界）。
- [ ] 报告包含可复核静态证据（文件路径 + 行号）。
- [ ] 本轮不得修改业务代码与测试脚本（仅允许在 `TASK.md` 反馈区追加报告）。

---
## Worker 反馈区
**@Worker：请在你的任务结束后，将执行结果、命令行输出或错误日志追加 (Append) 到此分隔线下方。**
