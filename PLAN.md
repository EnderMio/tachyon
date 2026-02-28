# PLAN

更新时间: 2026-03-01 02:53 CST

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

## Phase F: Proposal 5.1 自适应背压工程化（进行中）
- [x] F1: 落地 M1“水位观测与门控元数据”最小补丁（新增高/低水位配置与状态快照接口，默认 no-op 兼容）。
- [x] F2: 落地 M2“Shim 写路径背压原型”补丁（高水位阻塞、低水位唤醒、超时失败语义统一）。
- [ ] F3: 落地 M3“Worker 消费侧唤醒链路”补丁（消费后通知等待写线程，保持 `allocator_lock` 锁顺序约束）。
- [ ] F4: 新增背压最小回归脚本并验证（覆盖触发/解除/超时三类场景，输出固定 marker）。

## Phase G: `s3_worker.cpp` 拆分重构（条件触发）
- [ ] G0: 拆分启动门槛达成（建议在 F3 验收后启动）：`gating single`、`gating stress`、`recovery_auto`、`test_crc32_guard.sh`、背压脚本全绿，且 48 小时内无 P0/P1 回归。
- [ ] G1: 低风险先拆 `worker_s3_bootstrap.*`（桶校验/错误码映射/S3->Registry 同步），要求行为零变更且编译通过。
- [ ] G2: 主收益拆 `worker_upload_pipeline.*`（CRC 预检 + MPU 管线 + 提交/收敛），要求 Worker/Recover 失败语义与锁序约束不退化。
- [ ] G3: 收尾拆 `worker_cache_policy.*`（预取/驱逐/紧急 flush/read-miss 相关策略），并将 `s3_worker.cpp` 收敛为主循环与事件分发壳层。
