# 当前任务 (Task)

## 任务背景
`PLAN.md` 中 Phase E 的 E3（Worker + Recover 路径接入）已验收完成，当前进入 **E4（P4：CRC32 挂点与验证任务）**。本任务目标是补齐 `PROPOSAL 5.2` 的端到端一致性闭环：在“写后/上传前”建立 CRC32 校验链路，并落地可复用的最小回归脚本。

## 执行步骤
1. 先做静态落点确认：梳理当前文件元数据结构与写入/上传关键路径，明确 CRC32 的最小持久化位置与更新时机（写后更新、上传前校验、上传后状态推进）。
2. 实现 CRC32 元数据与挂点：
   - 在不破坏现有共享内存布局约束的前提下，为文件级一致性补充 CRC32 相关元数据（或等价校验状态位）；
   - 在 Shim 写路径接入“写后更新 CRC32”逻辑（覆盖 append/overwrite 的有效写入段）；
   - 保持 `per_file_locking_enabled=0` 回退语义不变。
3. 在 Worker/Recover 上传路径接入“上传前 CRC32 校验”：
   - Worker：`upload_file_to_s3` / MPU 提交前做本地 CRC32 复核并记录可诊断日志；
   - Recover：`recover-orphans` 上传前执行同等校验策略，保持与 Worker 一致的失败语义（返回码/`errno`/日志风格对齐）。
4. 新增最小回归脚本（放在 `tests/scripts/`）：
   - 覆盖“正常路径 CRC32 一致通过”与“篡改/不一致时快速失败”两类场景；
   - 输出固定 marker（例如 `__CRC_OK` / `__CRC_MISMATCH_DETECTED` / `__CMD_RC`）以便 Supervisor 审计。
5. 执行最小验证并附原样输出：
   - `cmake -S . -B build`
   - `cmake --build build -j`
   - `bash -n tests/scripts/<你的CRC脚本名>.sh`
   - `bash tests/scripts/<你的CRC脚本名>.sh`

## 验收标准
- [ ] 已完成 E4 范围的 CRC32 挂点：至少包含 Shim 写后更新、Worker 上传前校验、Recover 上传前校验三处关键链路，且无越界改动。
- [ ] Worker/Recover 的 CRC 校验失败语义一致（`errno`/返回码/日志可追踪）。
- [ ] 已新增并运行最小回归脚本（位于 `tests/scripts/`），输出包含成功与失配两类 marker。
- [ ] 构建验证通过：`cmake -S . -B build` 与 `cmake --build build -j` 均成功，并在反馈区附关键输出与返回码。

---
## Worker 反馈区
**@Worker：请在你的任务结束后，将执行结果、命令行输出或错误日志追加 (Append) 到此分隔线下方。**
