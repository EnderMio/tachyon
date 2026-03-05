# PLAN

更新时间: 2026-03-05 15:32 CST

## Phase A: 基线稳定性（已完成）
- [x] A1: `READ_MISS rollback` 单轮链路收口（`gating single` 通过）。
- [x] A2: `READ_MISS rollback` 压力链路收口（`gating stress` 通过，`FAIL=0`）。
- [x] A3: `recovery_auto` 隔离治理完成（SHM/PID/Object）并验证 cleanup 开关行为。

## Phase B: 执行入口标准化（已完成）
- [x] B1: 改造 `run_cfitsio_test.sh`，对齐 RUN_ID/SHM/PID 隔离与 Fail-Fast 标准，移除全局 `pkill` 依赖。
- [x] B2: 在非沙盒环境验证 `run_cfitsio_test.sh`（执行 `bash -n` + 单次真实运行，保留完整输出与关键 markers）。
- [x] B3: 将 B1/B2 结果回填 `PROJECT_STATUS.md`，形成可审计证据。

## Phase C: 向 Proposal 目标推进（已完成）
- [x] C1: 形成“自适应背压（Adaptive Backpressure）”现状诊断清单（代码路径 + 风险点）。
- [x] C2: 设计最小可验证实验（MVP）及验收基线（避免直接大改核心路径）。

## Phase D: 文件级一致性护栏（已完成）
- [x] D1: 静态梳理“同文件并发读写”关键路径，形成锁点候选与现有互斥缺口清单。
- [x] D2: 设计最小化“Per-File RW-Lock + CRC32”验证方案与验收基线（仅方案，不改代码）。

## Phase E: D2 方案工程化落地（已完成）
- [x] E1: 落地 P1“锁基础设施”最小补丁（`PerFileRWLock` 结构、共享内存初始化、RAII API、超时接口），保证默认行为可回退且编译通过。
- [x] E2: 落地 P2“Shim 路径接入”补丁（`open/truncate`、`fwrite/fread`、`fsync/fclose`），完成错误码映射与锁顺序断言。
- [x] E3: 落地 P3“Worker + Recover 路径接入”补丁（`upload_file_to_s3`、`FSYNC/FILE_CLOSE`、`recover-orphans`），确保网络调用不持 `allocator_lock`。
- [x] E4: 落地 P4“CRC32 挂点与验证任务”补丁，接通写后/上传前校验与回归脚本。

## Phase F: Proposal 5.1 自适应背压工程化（已完成）
- [x] F1: 落地 M1“水位观测与门控元数据”最小补丁（新增高/低水位配置与状态快照接口，默认 no-op 兼容）。
- [x] F2: 落地 M2“Shim 写路径背压原型”补丁（高水位阻塞、低水位唤醒、超时失败语义统一）。
- [x] F3: 落地 M3“Worker 消费侧唤醒链路”补丁（已收口：F3.2~F3.4 验收通过，复验同轮闭环证据稳定命中）。
  - [~] F3.1: 清理任务边界外改动并提交最小差异（废弃：根据人工指令，`.centaur*`、`CODE_MAP.md`、`LESSONS.md` 为会话易变文件，不再要求清理）。
  - [x] F3.2: 静态分析 Worker/Shim 背压唤醒链路（先于运行实验），定位 `notify_open` 缺失的候选根因并输出最小修复建议（仅分析，不改代码）。
  - [x] F3.3: 基于 F3.2 结论执行最小复现场景（已通过：F3.3.a/F3.3.b 均通过，且已形成同轮闭环证据）。
    - [x] F3.3.a: 先修正并固化 hold/触发命令，确保最小场景稳定出现 Shim `event=enter_throttled` 与 `event=timeout|wakeup`，且命令层面无语法/FD 错误。
    - [x] F3.3.b: 在 F3.3.a 的稳定场景上执行“高低水位梯度取证（优先 `high/low=4/3`，其次 `3/2`）+ file_close 强制回收路径”，补齐 Worker `event=notify_open` 同轮证据，并提交 `used_pages` 穿越（`>=high -> <low`）与 `__WRITE_RC`、`__STATS_RC`、`[Stats][Backpressure]`。
    - [~] F3.3.c: 条件分支（仅当 F3.3.b 仍失败）：新增最小可观测补丁输出 `notify_open` skip 原因（`non_throttled` / `used_ge_low` / `cas_fail`），单轮复验并回填唯一根因。（废弃：F3.3.b 已通过，条件未触发）
  - [x] F3.4: 在当前工作区复跑 F3 验收命令，提交 `__WRITE_RC`、`__STATS_RC` 与 marker grep 证据。
- [x] F4: 新增背压最小回归脚本并验证（覆盖触发/解除/超时三类场景，输出固定 marker）。

## Phase G: `s3_worker.cpp` 拆分重构（受长尾门禁约束）
- [x] G0: 拆分启动门槛达成（2026-03-05 已完成归因复核与全矩阵 6/6 通过，解除阻塞并进入 G1）。
  - [x] G0.1: 静态诊断 `test_read_miss_rollback.sh` 的 `first_read_expected_fail` 失败根因（`__MISS_INJECT_METHOD=delete` 后 `__RC1=0`），输出唯一根因假设与最小补丁建议（仅分析，不改代码）。
  - [x] G0.2: 静态诊断 `recovery_auto` 的 orphan precheck `expected_size != actual_size` 根因（`56623104` vs `57671680`），追踪尺寸来源与写入完成时序，输出最小补丁建议（仅分析，不改代码）。
  - [x] G0.3: 按 G0.1/G0.2 结论实施最小外科补丁并执行局部回归（`gating single` + `recovery_auto` 普通/cleanup 双分支已通过，功能口径达成）。
  - [x] G0.4: 在干净归因视图下完成 G0.3 改动范围一致性复核 + G0 全矩阵复验 + 失败信号审计（6/6 `RC=0`）；`per-file lock timeout` 抖动登记为后续稳定性观察项。
- [!] G1: 低风险先拆 `worker_s3_bootstrap.*`（桶校验/错误码映射/S3->Registry 同步），要求行为零变更且编译通过。（阻塞：先完成 H0/H1，建立长尾基线与统一观测口径）
- [!] G2: 主收益拆 `worker_upload_pipeline.*`（CRC 预检 + MPU 管线 + 提交/收敛），要求 Worker/Recover 失败语义与锁序约束不退化。（阻塞：H2~H5 未完成，当前禁止在无尾延迟门禁下推进）
- [!] G3: 收尾拆 `worker_cache_policy.*`（预取/驱逐/紧急 flush/read-miss 相关策略），并将 `s3_worker.cpp` 收敛为主循环与事件分发壳层。（阻塞：依赖 G2 + H5 通过）

## Phase H: Per-File Lock 长尾延迟收敛（新增，优先级 P0）
- [ ] H0: 定义长尾 SLO 与观测口径（至少覆盖 `lock_wait_ms` 的 `p50/p95/p99/p99.9`、`timeout_rate`、`retry_success_rate`），形成统一 marker/schema 草案。
- [ ] H1: 落地最小观测埋点（Worker/Recover 锁等待路径），并提供低开销开关与样例日志，保证不改变现有失败语义。
- [ ] H2: 测试侧收窄并发窗口（`test_recovery_auto.sh`），减少 `dd` 与 recover commit 的无效竞争，提交前后对比证据。
- [ ] H3: 在 recover commit 路径落地“有限重试 + 退避”最小补丁，确保可恢复且不放大临界区。
- [ ] H4: 复核并调优 `timeout/lease` 参数，提交参数依据与回归结果，避免 `ETIMEDOUT` 常态化。
- [ ] H5: 建立长尾门禁回归（脚本化），把 `RC=0` 扩展为“功能通过 + 分位延迟阈值通过 + timeout 频率阈值通过”。
- [ ] H6: 完成连续稳定性窗口审计（建议 24~48 小时）并出具是否解除 G1/G2/G3 阻塞的结论。
