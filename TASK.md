# 当前任务 (Task)

## 任务背景
`PLAN.md` 中 Phase E（Proposal 5.2 文件级一致性闭环）已完成验收，当前切换到 **Phase F / F1（Proposal 5.1 自适应背压工程化第一步）**。本任务目标是先落地“水位观测与门控元数据”基础设施，只做可观测能力与状态表达，不在本轮引入真实写阻塞行为。

## 执行步骤
1. 先做静态落点确认：梳理 `SuperBlock`、共享内存初始化、`stats` 输出路径，确定背压元数据的最小存储位置与默认值策略（高水位/低水位/状态位）。
2. 实现 F1 最小补丁（仅元数据与观测，不改写入语义）：
   - 在共享内存元数据结构中新增背压相关字段（建议包含高水位阈值、低水位阈值、当前门控状态或等价状态位）；
   - 在初始化流程中填充默认值，确保旧行为兼容（默认 no-op，不阻塞现有写路径）；
   - 提供统一读取接口或辅助函数，避免后续 F2/F3 重复计算。
3. 将背压元数据接入可观测出口：
   - 在 `tachyon_recover stats` 或等价诊断输出中打印当前水位阈值与状态；
   - 输出格式保持可 grep（后续脚本可直接复用）。
4. 做最小防回归验证并附原样输出：
   - `cmake -S . -B build`
   - `cmake --build build -j`
   - `bash -n tests/scripts/test_crc32_guard.sh`
   - `source tachyon.env && rm -f /dev/shm/tachyon_shm_pool >/dev/null 2>&1 || true; ./build/src/tachyon_worker >/tmp/tachyon_worker_f1.log 2>&1 & WPID=$!; sleep 2; ./build/src/tachyon_recover stats; RC=$?; kill -9 $WPID >/dev/null 2>&1 || true; wait $WPID 2>/dev/null || true; echo "__CMD_RC=$RC"`

## 验收标准
- [ ] 仅完成 F1 范围：新增“背压水位与门控状态”元数据与观测链路；未引入真实写阻塞逻辑（保持默认 no-op 兼容）。
- [ ] `tachyon_recover stats`（或等价诊断输出）可见背压阈值/状态字段，且格式可复用为后续脚本 marker。
- [ ] 构建通过：`cmake -S . -B build` 与 `cmake --build build -j` 均成功。
- [ ] 最小运行验证完成并附关键输出（包含 `__CMD_RC` 与背压相关 stats 行）。

---
## Worker 反馈区
**@Worker：请在你的任务结束后，将执行结果、命令行输出或错误日志追加 (Append) 到此分隔线下方。**
