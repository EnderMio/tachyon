# 当前任务 (Task)

## 任务背景
`PLAN.md` 中 Phase D 已收口（D1/D2 已验收），当前进入 Phase E 的首个实现批次 **E1**。本任务只落地 D2 方案里的 P1（锁基础设施），为后续 E2/E3/E4 提供可复用底座；本轮禁止改动业务路径语义（例如 `fwrite/fread/fsync/upload` 的加锁接入）。

## 执行步骤
1. 先做静态落点确认：定位共享内存布局与初始化入口，确保新增结构不会破坏现有内存布局可解释性。
2. 仅实现 Per-File RW-Lock 基础设施（不接入业务调用点）：
   - 在核心层新增 `PerFileRWLock` 数据结构与 RAII guard（R/W 两类）；
   - 支持 `meta_offset` 键寻址、`owner_session_id`、`lease_deadline_ns`、`lock_epoch`、超时申请接口；
   - 在共享内存格式化流程里完成锁表初始化（与 `max_files` 对齐）。
3. 增加最小开关或兼容路径：默认行为可回退（即即使锁功能未启用，也不改变当前主链路行为）。
4. 执行最小验证并附原样输出：
   - `cmake -S . -B build`
   - `cmake --build build -j`

## 验收标准
- [ ] 必须实现 E1 范围内的锁基础设施，包含：锁结构、RAII guard、超时接口、共享内存初始化。
- [ ] 必须明确保持“仅基础设施落地，不接入业务路径”的边界；不得改写 `fwrite/fread/fsync/upload/recover` 的运行语义。
- [ ] 必须创建或修改以下文件：`src/core/layout.hpp`、`src/core/allocator.cpp`，并新增至少 1 个锁相关核心文件（如 `src/core/per_file_rwlock.hpp`）。
- [ ] 必须完成编译验证（上述两条命令均成功），并在反馈区附关键输出与返回码。

---
## Worker 反馈区
**@Worker：请在你的任务结束后，将执行结果、命令行输出或错误日志追加 (Append) 到此分隔线下方。**
