# 当前任务 (Task)

## 任务背景
`PLAN.md` 中 Phase E 的 E2（Shim 路径接入）已验收，当前进入 **E3（P3：Worker + Recover 路径接入）**。本任务目标是把 Per-File 锁能力接入 Worker 与 Recover 的关键事件链路（`upload_file_to_s3`、`FSYNC/FILE_CLOSE`、`recover-orphans`），并确保网络调用不在持有 `allocator_lock` 的临界区内执行。

## 执行步骤
1. 先做静态落点确认：梳理 `src/worker/s3_worker.cpp` 中 `upload_file_to_s3` 与 `FSYNC/FILE_CLOSE` 事件处理分支，以及 `src/tools/tachyon_recover.cpp` 中 `recover-orphans` 流程，明确 `meta_offset -> FileMeta` 解析与状态推进点。
2. 在 Worker 关键路径接入 Per-File 锁：
   - 对 `upload_file_to_s3` 及 `FSYNC/FILE_CLOSE` 涉及状态推进/一致性提交的关键段接入 `PerFileWriteGuard`；
   - 保证锁粒度最小化，网络调用（S3/SeaweedFS 相关）不得在持有 `allocator_lock` 时执行。
3. 在 Recover 关键路径接入 Per-File 锁：
   - `recover-orphans` 中与脏状态判断、上传后状态收敛相关的关键段接入同一套 Per-File 锁策略；
   - 保持与 Worker 路径一致的超时失败语义（同类失败保持一致 `errno/返回码` 约定）。
4. 落地锁顺序约束：
   - 明确避免“持有 `allocator_lock` 再阻塞等待 Per-File 锁”的路径；
   - 必要时增加断言或等价检查，违例需快速失败并输出可诊断日志。
5. 执行最小验证并附原样输出：
   - `cmake -S . -B build`
   - `cmake --build build -j`

## 验收标准
- [ ] `src/worker/s3_worker.cpp` 与 `src/tools/tachyon_recover.cpp` 完成 E3 范围的 Per-File 锁接入，且不越界修改 Shim 业务逻辑。
- [ ] 必须证明网络调用不在持有 `allocator_lock` 的临界区内执行（代码结构或显式检查可审计）。
- [ ] 必须保持 Worker/Recover 同类锁失败语义一致（超时与锁顺序违例的返回值/日志可追踪）。
- [ ] 必须完成编译验证（上述两条命令均成功），并在反馈区附关键输出与返回码。

---
## Worker 反馈区
**@Worker：请在你的任务结束后，将执行结果、命令行输出或错误日志追加 (Append) 到此分隔线下方。**
