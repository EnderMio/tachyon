# PLAN

更新时间: 2026-03-09 17:52 CST

## 状态图例
- `[ ]` 待执行
- `[x]` 已完成
- `[!]` 阻塞（需先完成诊断/前置依赖）
- `[~]` 废弃（明确不再执行）

## 当前关键路径（P0）
- `H1.2.e.2` 根因闭环、`H2` 测试侧收敛与 `H1.3.b` 证据收口已完成（`dc3ef20` 已原子提交 CRC 写前失效补丁）。
- `H3.a.1.a -> H3.a.1.b(已完成, ROOT_CAUSE=ENV_BLOCKED) -> H3.a.2.a(已完成, MATRIX_STATS_VIEW_DRIFT=1) -> H3.a.2.b(已完成, BLOCKED_ENV/ALIGNED_STATS_FAILED) -> H3.a.2.c(已通过) -> H3.a.2.d(已完成, SEAL_MODE=ANNOTATED_SEAL) -> H3.b(已完成, READY_FOR_H4) -> H4(已完成, timeout=lease=500ms + 20/20通过 + timeout命中0) -> H5.a/H5.b/H5.c(已完成) -> H5.d/H5.e(已完成) -> H5.f(已完成:SEAL_PATCH_VERIFIED) -> H5.g(已完成:NON_ENV_CONSTANTS_LOCKED) -> H5.g.1(已完成:COMMITTED/f7ad573) -> H5.i(已完成:FORMAL_POC/c77df15) -> H5.h(已完成:TEST_REVIEW/75914a1) -> H5.j(已完成:CONTENT_ASSERT/475e298) -> H5.k(已完成:REQUEST_CONTEXT_BIND/d0ee25f) -> H5.l(已完成:STRESS_MARKER_GATE/ea8343b) -> H6.a(已完成:SHORT_WINDOW_AUDIT/a4202cb) -> H6.b(稳定性门禁) -> H6.c(unit/internal/integration/benchmark 统一规划与评估，可在 `H6.b.2.b.0` 后穿插推进) -> J3(benchmarks 评估与报告)`（`H6.b.2.0` 已完成并达成单次连续 `36008s`；`H6.b.2.1` 已完成并补齐单会话观测链路/非零样本硬门禁/canonical 证据刷新；`H6.b.2.pre` 已人工验收通过并给出 `H6B2PRE_RECOMMENDATION=READY_FOR_H6B2_A`；`H6.b.2.a` 已完成并给出 `H6B2A_RECOMMENDATION=READY_FOR_H6B2_B`；`H6.b.2.b.0` 已完成并给出 `H6B20_RECOMMENDATION=READY_FOR_H6B2_C`；当前入口切换为 `H6.b.2.c`，后续执行顺序为 `c -> b -> d`）
- `G1/G2/G3` 维持门禁冻结（`H6` 稳定性窗口尚未完成；需通过 `H6.a/H6.b` 后再评估解锁，`unit/internal integration` 与 `benchmarks` 评估后置）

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
- [!] G1: 低风险先拆 `worker_s3_bootstrap.*`（桶校验/错误码映射/S3->Registry 同步），要求行为零变更且编译通过。（阻塞：`H6` 稳定性窗口审计未完成，尚未形成 G1 解锁结论）
- [!] G2: 主收益拆 `worker_upload_pipeline.*`（CRC 预检 + MPU 管线 + 提交/收敛），要求 Worker/Recover 失败语义与锁序约束不退化。（阻塞：依赖 `H6` 审计结论 + `G1` 解锁，当前禁止并行推进）
- [!] G3: 收尾拆 `worker_cache_policy.*`（预取/驱逐/紧急 flush/read-miss 相关策略），并将 `s3_worker.cpp` 收敛为主循环与事件分发壳层。（阻塞：依赖 `G2` + `H6` 通过）

## Phase H: Per-File Lock 长尾延迟收敛（新增，优先级 P0）
- [x] H0: 定义长尾 SLO 与观测口径（至少覆盖 `lock_wait_ms` 的 `p50/p95/p99/p99.9`、`timeout_rate`、`retry_success_rate`），形成统一 marker/schema 草案。
- [x] H1: 落地最小观测埋点（Worker/Recover 锁等待路径），并提供低开销开关与样例日志，保证不改变现有失败语义。（已完成：`H2` 放行 + `H1.3.b` 证据收口闭环）
  - [x] H1.1: 完成基线原子化收敛：将历史遗漏改动按功能拆分为 3 个 commit（`44fe9ea`、`fe051d1`、`2bf6a6e`），不再将其作为 H1 回退对象。
  - [~] H1.2: 对 `source tachyon.env && bash tests/scripts/test_recovery_auto.sh` 进行连续 5 轮复验，要求 `RC=0` 全通过并保留每轮关键日志。（历史分支归档：`H2` 与 `H1.3.b` 已完成主线收口，不再作为执行入口）
    - [x] H1.2.a: 先做失败现场复盘取证（同一执行面），固定输出“轮次/RC/__CMD_RC/PASS 命中/关键报错上下文/meta_offset”并确认失败是否稳定位于 `recover-orphans commit`。
    - [x] H1.2.b: 基于 H1.2.a 证据输出唯一根因假设与最小修复建议（仅诊断，不改业务代码），明确归属为“测试并发窗口 / 参数口径 / 实现路径”中的哪一类。
    - [~] H1.2.c: 在 H1.2.b 后执行单点最小修复并复跑连续 5 轮，提交逐轮 `RC/__CMD_RC/[Recovery-Auto] PASS` 证据，恢复 H1.2 的“5/5 全绿”验收口径。（历史归档：该分支被 H1.2.d/e/e.2 的替代路径覆盖）
    - [x] H1.2.d: 对 H1.2.c 失败轮做单因子静态诊断，锁定 `recover-orphans summary: recovered=0, failed=1` 的唯一根因，并给出排他性证据（禁止直接重跑补绿）。
    - [~] H1.2.e: 基于 H1.2.d 结论实施替代最小补丁并复跑连续 5 轮，提交逐轮 `RC/__CMD_RC/[Recovery-Auto] PASS/recovered=1,failed=0` 证据后再恢复 H1.2 门禁。（历史归档：已由 `H1.3.b` 的独立验证 + 提交收口）
      - [~] H1.2.e.1: 清理/隔离 `tests/scripts/test_recovery_auto.sh` 残留改动并在“仅 `src/shim/shim.cpp` + `TASK.md`”范围内复跑 5 轮，提交边界与功能双证据后恢复 H1.2.e 放行条件。（历史归档：后续由 `H1.2.e.2` 根因闭环与 `H1.3.b` 提交验证覆盖）
      - [x] H1.2.e.2: 对“脚本并发窗口 vs 锁实现”做根因闭环诊断（先对照、再埋点、后判定）。（已完成：e.2.c 判定“测试脚本并发窗口主因”，修复入口切换至 H2）
        - [x] H1.2.e.2.a: 在同执行面完成 A/B/C 三组 20 轮对照复验（A=当前脚本；B=仅加 `DD_PID TERM+wait` 的临时脚本；C=validator 等效执行口径），统一输出逐轮 `__ROUND_RC/__CMD_RC/PASS/recovered,failed/锁超时` 统计与组间差异。
        - [x] H1.2.e.2.b: 在不改变失败语义前提下补充 recover commit 锁路径可观测性（仅日志/指标），至少覆盖 `meta_offset/owner_session/lock_epoch/wait_ms/timeout`，并复跑最小样本验证日志有效。
        - [x] H1.2.e.2.c: 基于 e.2.a + e.2.b 证据输出唯一根因判定与最小修复入口决策（测试脚本窗口 or 锁实现路径二选一），明确后续进入 H1.3（若已稳定）或 H2/H3（若需代码修复）。（已完成：唯一主因=测试脚本并发窗口；入口=H2；本轮不直接进入 H1.3）
  - [x] H1.3: 提交边界与兼容性证据（仅目标源码文件 + `TASK.md` 追加；旧前缀 `[Upload][FSYNC]`、`[Recover]`、`[Stats]` grep 仍可命中）。（已完成：`H1.3.b` 验证通过并完成 `src/shim/shim.cpp` 原子提交）
    - [~] H1.3.a: 针对 H1.3 缺失 marker 做静态+运行态诊断（不改业务代码/测试脚本），提交“命令覆盖 -> marker 产出”映射与唯一根因判定。（废弃：本轮通过 `src/shim/shim.cpp` 的最小补丁验证直接完成收口）
    - [x] H1.3.b: 基于 H1.3.a 结论执行最小收口动作（最小修复或验收口径修订二选一），复跑并提交完整兼容证据。（已完成：`dc3ef20 fix(shim): invalidate crc metadata before first write`）
- [x] H2: 测试侧收窄并发窗口（`test_recovery_auto.sh`），减少 `dd` 与 recover commit 的无效竞争，提交前后对比证据。（已放行：按澄清口径“Step3 = Step1 + tests/scripts/test_recovery_auto.sh（且不新增其它目标外文件）”验收通过）
  - [~] H2.a: 修订并执行“边界一致性”无歧义复验（废弃：人工确认语义后已可直接按 H2 证据放行，无需重复复验）。
  - [~] H2.b: 在 H2.a 口径下重跑 20 轮并提交最终放行证据（废弃：同上，已由 H2 既有 20 轮证据满足）。
- [x] H3: 在 recover commit 路径落地“有限重试 + 退避”最小补丁，确保可恢复且不放大临界区，并补齐旧前缀兼容证据。（已完成：`H3B_TOTAL_ROUNDS=20`、`H3B_PASS_ROUNDS=20`、`H3B_FAIL_ROUNDS=0`、`H3B_ETIMEDOUT_RETRY_ONLY=1`、`H3B_RELEASE_DECISION=READY_FOR_H4`）
  - [x] H3.a: 在 H3 回归命令中补齐并回填旧前缀/观测字段命中证据（`[Upload][FSYNC]`、`[Stats]`、`obs_v1` 字段）；若仍缺失，输出唯一根因并回写为阻塞结论（不盲目补绿）。（已完成：`H3.a.2.d` 封板验收通过并形成可审计映射）
    - [x] H3.a.1: 先做“命令覆盖 -> 输出源 -> marker 产出”映射诊断（不改业务代码），明确 `[Upload][FSYNC]`、`[Stats]`、`obs_v1` 各自来源与当前回归采集盲区，并输出唯一根因。（已完成：`H3.a.1.b.2` 三选一排他归因收口，`ROOT_CAUSE=ENV_BLOCKED`）
      - [x] H3.a.1.a: 先做证据前置校验（固定输出 `TACHYON_LOCK_OBS_ENABLE` + 多输出源联合采集 + 独立 `tachyon_recover stats` 留档；所有共享内存相关命令必须在可访问 `/dev/shm` 的提权执行面运行），并判定是否属于环境阻塞（`BLOCKED_ENV`）。（已完成：`__SHM_RW_PROBE=1`、`__H3A1A_SINGLE_RC=0`、`__H3A1A_STATS_RC=0`，判定 `READY_FOR_H3A1B`）
      - [x] H3.a.1.b: 基于 H3.a.1.a 的统一证据，输出且仅输出 1 条唯一根因（采集盲区 / 开关未启用 / 环境阻塞 三选一），并给出 H3.a.2 单路径收口方案。（已完成：b.1 实值补证 + b.2 排他归因，结论 `ROOT_CAUSE=ENV_BLOCKED`）
        - [x] H3.a.1.b.1: 仅补前置证据实值（提权执行面重跑并回填 `__OBS_ENABLE`、`__SHM_RW_PROBE`、`__H3A1A_SINGLE_RC`、`__H3A1A_STATS_RC` 与 `READY_FOR_H3A1B` 来源），不改业务代码。（已完成：`__OBS_ENABLE=<UNSET>`、`__SHM_RW_PROBE=1`、`__H3A1A_SINGLE_RC=0`、`__H3A1A_STATS_RC=1`，判定 `BLOCKED_ENV`）
        - [x] H3.a.1.b.2: 基于 `H3.a.1.b.1` 的实值证据重提三选一排他分析，输出且仅输出 `ROOT_CAUSE=<...>`，并回填 `H3.a.2` 单路径收口方案。（已完成：排除 `COLLECTOR_BLIND_SPOT`/`OBS_SWITCH_DISABLED`，保留 `ENV_BLOCKED`，并给出 `H3.a.2` 单路径方案）
    - [x] H3.a.2: 基于 H3.a.1.b 结论补齐采集口径并完成最小复验，要求至少一次命中 `[Upload][FSYNC]`、`[Stats]`、`obs_v1(meta_offset/owner_session/lock_epoch/wait_ms/timeout)`；若仍缺失则维持阻塞并输出唯一根因。（已完成：`H3.a.2.d` 封板通过，`READY_FOR_H3B` 放行条件满足）
      - [x] H3.a.2.a: 在提权执行面定位并固化 `test_recovery_auto` 与 `tachyon_recover stats` 的 `TACHYON_SHM_NAME`/段生命周期一致性，必须补齐三阶段 `/dev/shm` 快照（pre/post_recovery/post_stats）+ worker 运行态 SHM 证据 + 单标签决策矩阵，输出唯一阻塞子因与最小消解动作（仅诊断，不改业务代码）。（已完成：`H3A2A_EVIDENCE_COMPLETE=1`，矩阵唯一命中 `MATRIX_STATS_VIEW_DRIFT=1`，决策 `H3A2A_DECISION=READY_FOR_H3A2B`）
      - [x] H3.a.2.b: 基于 H3.a.2.a 结论重跑单路径复验并回填 marker，要求至少一次命中 `[Upload][FSYNC]`、`[Stats]`、`obs_v1(meta_offset/owner_session/lock_epoch/wait_ms/timeout)`；若任一缺失仅回写 `BLOCKED_ENV`。（已完成：`H3A2B_EVIDENCE_COMPLETE=1`，决策 `H3A2B_DECISION=BLOCKED_ENV`，子因 `H3A2B_SUBCAUSE=ALIGNED_STATS_FAILED`）
      - [x] H3.a.2.c: 在提权执行面完成“三路诊断 + 同轮最小补丁 + 复验”，运行证据满足 `READY_FOR_H3B`；后续通过 `H3.a.2.d` 完成同文件多主题差异封板并解除审计阻塞。
      - [x] H3.a.2.d: 在不回退代码前提下完成“同文件多主题差异”封板：按 hunk 给出来源归属（前序遗留/本轮新增）并形成可审计提交拆分方案或等效标注；复跑 H3.a.2.c 验收最小集后输出唯一放行结论。（已完成：证据齐全、hunk 唯一归属、`H3A2D_RELEASE_DECISION=READY_FOR_H3B`）
  - [x] H3.b: 基于 H3.a.2 证据在 `recover commit` 路径实施“仅 ETIMEDOUT 触发”的有限重试 + 退避最小补丁，并完成 20 轮收敛验证。（已完成：本轮无新增业务代码改动，`READY_FOR_H4`）
- [x] H4: 复核并调优 `timeout/lease` 参数，提交参数依据与回归结果，避免 `ETIMEDOUT` 常态化。（已完成：`H4_TOTAL_ROUNDS=20`、`H4_PASS_ROUNDS=20`、`H4_FAIL_ROUNDS=0`、`H4_TIMEOUT_HITS_COMMIT=0`、`H4_TIMEOUT_HITS_PRECHECK=0`、`H4_ETIMEDOUT_RETRY_ONLY_PRESERVED=1`、`H4_RELEASE_DECISION=READY_FOR_H5`）
- [x] H5: 建立长尾门禁回归（脚本化），把 `RC=0` 扩展为“功能通过 + 分位延迟阈值通过 + timeout 频率阈值通过”。（`H5.h`、`H5.j`、`H5.k`、`H5.l` 已完成，进入 `H6.a`）
  - [x] H5.a: 增加 Per-File Lock 参数“环境变量可覆盖”入口（`worker/recover/shim`），默认值保持与集中配置一致，未设置环境变量时行为零变化。（已完成：6 个 lock 参数支持 env 覆盖，非法值回退默认）
  - [x] H5.b: 在 Worker/Recover/Shim 启动阶段打印 Per-File Lock 生效值（`timeout/lease` 与来源 `default|env`），并纳入 H5 回归留证。（已完成：三端均打印 component/timeout/lease/source）
  - [x] H5.c: 增加 `recover commit` 重试参数的环境变量可覆盖（`retry_max`、`backoff_base_ms`），并在 Recover 启动/命令入口打印生效值与来源（`default|env`）。（已完成：env 覆盖生效且默认兼容保持）
  - [x] H5.d: 增加 Worker 上传重试参数的环境变量可覆盖（`upload_retry_count`、`upload_retry_base_delay_ms`），并在 Worker 启动打印生效值与来源（`default|env`）。（已完成：默认兼容与覆盖生效均通过，非法输入回退默认并打印 `key/raw/reason`）
  - [x] H5.e: 增加 Worker 并发与连接参数的环境变量可覆盖（`background_flush_min/max_threads`、`background_flush_debounce_ms`、`s3_max_connections`），并在 Worker 启动打印生效值与来源（`default|env`）。（已完成：6 项参数全部支持 env 覆盖并完成默认/覆盖双轮验证）
  - [x] H5.f: 登记并预留“缓存/淘汰策略参数”环境变量化入口（`spear/eviction` 相关阈值与批次），默认先不启用；待 H5 主门禁稳定后进入实施。（已完成：`H5.f.1` 封板补录通过，放行条件恢复）
    - [x] H5.f.1: 仅做封板最小修复（不改业务代码）：补齐 `SEALED_BLOCKED` 的阻塞原因、hunk 归属与下一最小动作，完成 Validator 快速复核后再恢复 `H5.f` 放行判定。（已完成：`H5F1_VALIDATOR_READY=1`、`H5F1_READY_FOR_VALIDATOR=1`）
  - [x] H5.g: 明确并固化“不做环境变量化”的常量清单（`S3 multipart min part size`、`owner tag`、`virtual fd start`）；在文档与代码注释中标注“协议/安全边界，禁止运行时覆盖”。（已完成：Validator 通过，`H5G_READY_FOR_VALIDATOR=1`）
  - [x] H5.g.1: 按“提交与封板闸门”完成 `CARRYOVER_FILES` 收口（优先原子提交；若不可提交则输出 hunk 归属与下一最小动作），清理 `src/worker/s3_worker.cpp`、`src/tools/tachyon_recover.cpp`、`src/shim/shim.cpp` 的未提交状态。（已完成：`COMMIT_CREATED=1`、`COMMIT_HASH=f7ad573c43429858cdd8d4fa95fcf887b5e1d980`）
  - [x] H5.i: 形式化规格 + 模型检查试点（先覆盖 `per-file lock/recover retry/CRC 发布时序` 的最小状态机），输出不变量、反例轨迹与落地建议。（已完成：`H5I_MODEL_CHECK_PASS=1`、`H5I_STATE_SPACE_SIZE=2716`、`H5I_TRANSITIONS_COVERED=16/16`、`H5I_TRACE_MEANINGFUL=1`、提交 `c77df15f5d87329268787c6bb889ffe023cfdb41`）
  - [x] H5.h: 进入 `H6` 前完成测试代码全面 review（覆盖面、断言有效性、脚本并发窗口、假阳性/假阴性风险），并输出可执行修复清单。（已完成：提交 `75914a1be9c8368a76afc2787b57809312fc0b76`，结论 `H5H_RECOMMENDATION=BLOCK_H6`）
  - [x] H5.j: 修复 P0-1（`tests/scripts/test_recovery_auto.sh`）：恢复成功后补齐对象内容一致性断言（至少校验长度 + 内容摘要/字节一致性），并提供通过与失败路径证据。（已完成：提交 `475e298fca59556aaf09a8058945dece208e6eab`，Validator 复核通过）
  - [x] H5.k: 修复 P0-2（`tests/scripts/test_backpressure_guard.sh`）：将 release/timeout 判定与本次写请求上下文强绑定（`RUN_ID + WRITE_TARGET + request_tag`），消除无关事件误通过。（已完成：`d0ee25f46ac15c5ea14155f34e864d1b044cbedc`）
  - [x] H5.l: 修复至少 1 项 P1（优先 `test_read_miss_rollback_stress.sh` per-round marker 校验），提交“降低假阳性/假阴性”的可审计证据。（已完成：提交 `ea8343b6f450b120c9cb1388b681bfccb95192c7`，Validator 通过，`H5L_RECOMMENDATION=PROCEED_H6A`）
- [ ] H6: 完成连续稳定性窗口审计（建议 10 小时）并出具是否解除 G1/G2/G3 阻塞的结论。（`H6.a` 已通过并放行 `H6.b`；不以前置要求 `unit/internal integration/benchmarks` 全量评估）
  - [x] H6.a: 完成稳定性窗口预检与短窗审计（构建 + 最小回归 + 指标留档），输出是否具备进入 `H6.b` 长窗审计的前置条件。（已完成：提交 `a4202cb000d01b57a0c2f0f1964c007fb0da8da7`，`H6A_RECOMMENDATION=PROCEED_H6B`）
  - [!] H6.b: 在 `H6.a` 放行后执行连续 10 小时审计，提交分位延迟/timeout/retry 汇总与 `G1/G2/G3` 解锁建议。（阻塞：`H6.b.2` 终局审计尚未完成）
    - [x] H6.b.1: 在同一提权执行面执行“受时长约束的 H6 等价审计”（目标 `3600s`），语义以 `TASK.md` 的 `[CENTAUR_TASK_CONTRACT] CONTRACT_ID=H6B1_EQUIV_1H_V1` 为准；共享内存相关命令必须提权执行，非提权证据无效。（已完成：`H6B1B_WINDOW_RC=0`、`H6B1B_WINDOW_DURATION_SEC=3661`，后续 `wait_ms` 采样问题已由补丁短测修复；按人类闸门接受不再复跑）
      - [x] H6.b.1.a: 先完成“时长门控 + 采样链路”诊断修复（不改 `src/**`、`tests/scripts/**`）：显式证明停止条件为 `now-start>=TARGET_SEC`（`H6.b.1.b` 中为 `3600`），并修复 `wait_ms` 样本提取口径；输出最小复验证据与阻塞/放行结论。（已完成：`H6B1A_WINDOW_DURATION_SEC=936`、`H6B1A_STOP_REASON=duration_target_reached`、`H6B1A_RECOMMENDATION=KEEP_BLOCKED`）
      - [x] H6.b.1.a.1: 在不改 `src/**`、`tests/scripts/**` 前提下完成“wait 指标键口径收敛”：定位 `tachyon_recover stats` 可稳定提取的锁等待样本键（`wait_ms` 或等价替代键），更新提取规则与机审说明，并给出 `H6B1A1_READY_FOR_H6B1B=<0|1>` 决策。（已完成：`H6B1A1_SOURCE_KEY=OBS_V1_WAIT_MS`、`H6B1A1_EXTRACTION_RULE_OK=1`、`H6B1A1_READY_FOR_H6B1B=0`、`H6B1A1_RECOMMENDATION=BLOCKED_ENV`）
      - [x] H6.b.1.a.2: 在不改 `src/**`、`tests/scripts/**` 前提下执行最小环境解阻：执行链路内临时导出 `TACHYON_LOCK_OBS_ENABLE=1`，重跑最小采样窗口并仅校验 `obs_v1.*wait_ms` 产出，输出 `H6B1A2_READY_FOR_H6B1B=<0|1>`。（已完成：`H6B1A2_OBS_SWITCH_EFFECTIVE=1`、`H6B1A2_WAIT_SOURCE_EVIDENCE_OK=1`、`H6B1A2_WAIT_SAMPLE_PIPELINE_OK=1`、`H6B1A2_READY_FOR_H6B1B=1`、`H6B1A2_RECOMMENDATION=PROCEED_H6B1B`）
      - [x] H6.b.1.b.0: 工作时段短窗预检（目标 `600s`）：在不改 `src/**`、`tests/scripts/**` 前提下，先验证提权执行面稳定性与证据链完整性，输出 `H6B1B0_RECOMMENDATION=READY_FOR_H6B1B|KEEP_BLOCKED|BLOCKED_ENV`。（已完成：`WINDOW_DURATION_SEC=624`、`H6B1B0_RECOMMENDATION=KEEP_BLOCKED`、`UNIQUE_BLOCKER_SUBCAUSE=PIPELINE_UNSTABLE_UNDER_ESCALATED_WINDOW`）
      - [~] H6.b.1.b.1: 纯诊断型任务（逐命令 FD 快照 + 首错栈）。（废弃：根据人类闸门“禁止纯诊断任务，改为同轮修复闭环”）
      - [x] H6.b.1.b.2: 同轮完成 `EMFILE/PIPELINE_UNSTABLE` 根因修复并复验（允许修改 `src/**` 与必要测试脚本），已完成“补丁 + 命令矩阵回归 + 决策文件”一体化交付；流程缺口已由 `H6.b.1.b.3` 封板对齐任务补齐。
      - [x] H6.b.1.b.3: 仅做封板与证据链对齐（不改业务代码）：重建 post 快照与补丁范围证据，回填 `CARRYOVER_FILES/HUNK_OWNERSHIP` 覆盖 `src/shim/shim.cpp` 与 `src/worker/s3_worker.cpp`，输出 `READY_FOR_H6B1B|KEEP_BLOCKED` 决策。（已完成：`H6B1B3_RECOMMENDATION=READY_FOR_H6B1B`）
      - [x] H6.b.1.b.4: 修复 UNKNOWN_SENTINEL 可见性缺口（允许修改 `src/**` 与必要测试脚本）。（已完成：通过 `H6.b.1.b.4.a` 收敛存在性约束，Validator 负例补测通过，`READY_FOR_H6B1B`）
        - [x] H6.b.1.b.4.a: 最小外科修复“只读懒注册存在性约束”：`access/stat/open(readonly)` 仅在 preload 命中或远端存在性确认后创建 UNKNOWN sentinel；真实缺失对象必须保持 `ENOENT`，并补齐“随机缺失 key 负例”机审与决策文件闭环。（已完成：`H6B1B4A_RECOMMENDATION=READY_FOR_H6B1B`）
      - [x] H6.b.1.b.5.a: 全测试统一规划前置任务（覆盖 `unit/internal/integration/scripts/benchmark`）：输出统一覆盖矩阵、分层门禁（PR/预发/长窗/发布）与执行优先级，形成机审可复算的总蓝图；本轮执行口径升级为“高自主 + mode 矩阵 + 样本阈值 + stress 强制项 + 计数键”；在蓝图落地前不推进长窗。（已完成：蓝图主体 + `H6.b.1.b.5.b` 补证闭环）
      - [x] H6.b.1.b.5.b: 封板前补证任务：补齐 benchmark smoke 独立复现产物、`TASK.md` append-only pre/post 快照与 diff 证据、`docs/review/H6B_LONG_WINDOW.md` 与 `inventory/decision` 量化值一致性，输出唯一放行决策 `READY_FOR_H6B1B5|KEEP_BLOCKED|BLOCKED_ENV`。（已完成：`H6B1B5B_RECOMMENDATION=READY_FOR_H6B1B5`）
      - [x] H6.b.1.b.5: 测试体系加固实施（语义一致性与边界场景）：基于 `H6.b.1.b.5.a` 蓝图将“`access/stat/open/read` 一致性”升级为机审断言，并补齐 preload budget/高基数/跨会话场景回归，修复“只看 RC/PASS 不看语义一致性”的缺口。（已完成：`H6B1B5_READY_FOR_H6B1B=1`，Validator 复核通过）
      - [x] H6.b.1.b.5.c: 长窗产物治理与模型校准（10h 失败复盘闭环）：问题定义已明确，但执行落地未完成（脚本仍为串行短测拼接，默认本地产物回收缺失）。（已由 `H6.b.1.b.5.e` 收口并通过 Validator）
      - [~] H6.b.1.b.5.d: 修正后方案合同化（废弃）：该节点在“脚本模型未去短测化、ENOSPC 防线未工程化落地”前过早推进到终局合同执行，执行顺序不合理，已改为先落地工程修复再回到终局合同。
      - [x] H6.b.1.b.5.e: 去短测化与 ENOSPC 防线最小落地：在不改 `src/**` 前提下，先执行“对象存储 + /tmp 先验后清（必要时清理）”前置动作，再修复 `run_h6b2_10h_*` 与 `test_recovery_auto.sh` 的执行模型和产物策略，输出 smoke 级证据证明“短测仅预检、单会话模式可用、`ENOSPC->BLOCKED_ENV` 生效、/tmp 不再线性膨胀”。（已完成：`H6B1B5E_READY_FOR_H6B2_CORRECTED=1`，Validator 复核通过）
      - [x] H6.b.1.b: 在 `H6.b.1.a.2` 放行后，按 `CONTRACT_ID=H6B1_EQUIV_1H_V1` 重跑单次连续 1 小时等价审计，输出 `H6B_RECOMMENDATION=PROCEED_H6B2|KEEP_BLOCKED|BLOCKED_ENV`。（已执行：1h 等价窗口达成；本轮按人类闸门跳过“修复后再次 1h 复跑”）
    - [!] H6.b.2: 在 `H6.b.1.b` 后补齐单次连续 10 小时窗口（目标 `36000s`），用于最终稳定性复核与解锁确认（仅 `H6.b.2` 可形成 `UNLOCK_G1` 结论）。（阻塞：终局 10h 解锁结论未出；`H6.b.2.pre` 已人工验收通过并给出 `H6B2PRE_RECOMMENDATION=READY_FOR_H6B2_A`；`H6.b.2.a` 已完成并锁死终局执行模型；`H6.b.2.b.0` 已完成并补齐长窗输出 sink/heartbeat/watchdog 契约；`H6.b.2.c` 已完成并给出 `H6B2C_RECOMMENDATION=READY_FOR_H6B2_B`；新增 `H6.b.2.b.pre` / `H6.b.2.b.smoke` 作为 `2026-03-10 00:00` 正式发车前的准备窗口；当前入口切换为 `H6.b.2.b.pre`；执行顺序保持 `a -> b.0 -> c -> b.pre -> b.smoke -> b -> d`）
      - [x] H6.b.2.0: 夜间无人值守快跑入口：先补强 10h 稳定性统计与 benchmark 指标（可机审键 + 产物路径 + heartbeat），随后直接发起单次连续 `36000s` 单会话审计并留存启动证据（PID/开始时间/预计结束时间）。（已完成：启动证据齐全、`H6B20_RECOMMENDATION=RUNNING_10H`、最终窗口 `H6B2_WINDOW_DURATION_SEC=36008`）
      - [x] H6.b.2.1: 单会话观测链路补齐与硬门禁：在不改 `src/**` 前提下修复 `single_session_soak` 统计采集源，确保 `lock_wait_sample_count>0` 且 `bench_sample_count>0`；新增硬门禁“任一样本为 0 则 `KEEP_BLOCKED`”，并用短窗 + 单次 10h 启动复验产出可机审证据。（已完成：短窗补证后锁样本 `81`、bench 样本 `9`，canonical 证据回刷后 `H6B21_RECOMMENDATION=READY_FOR_H6B2_PRE`）
      - [x] H6.b.2.pre: 并行预检矩阵（提速门禁）：在隔离执行面并行运行多 lane 短窗（默认 `4 lanes x 3600s`；若异构时长则 `lane_plan.csv` 为唯一时长来源），单 lane 仍保持“单 worker + 单 SHM + 不重置”，并完成敏感性 lanes（锁超时/租约、背压水位、重试参数）；preflight 必须补齐对象存储可达性，输出 per-lane quartet（`window/decision/metrics/status`）与 `decision_keys.allowlist`；若命中 `ENOSPC/RC77` 或共享内存/对象存储不可达，只允许得出 `BLOCKED_ENV` 并回流环境解阻任务；仅用于“是否进入终局 10h 稳态审计”判定，不得直接形成解锁结论。（已完成：`4 lanes x 300s` 证据齐全，`H6B2PRE_RECOMMENDATION=READY_FOR_H6B2_A`；`retry_sensitivity` 已收敛为 runtime-surface 校验，行为性 retry 留给 `H6.b.2.c`；本轮由 Supervisor 基于 `/tmp/h6b2pre_*` 人工验收，独立 Validator 跳过）
      - [x] H6.b.2.a: 执行模型切换落地：`H6.b.2` 正式运行必须使用“单 worker + 单 SHM + 全程不重置”单会话模式；“循环短测矩阵”仅保留为 preflight，不得作为最终通过判据。（已完成：终局入口锁定为 `single_session_soak`，`short_matrix_loop` 仅限 `preflight_precheck`，`H6B2A_RECOMMENDATION=READY_FOR_H6B2_B`）
      - [x] H6.b.2.b.0: 长窗观测与守护护栏（前置短任务）：在不改 `src/**` 前提下补齐 log sink preflight、固定 `run_dir` 产物、heartbeat/status 原子更新与文件驱动 watchdog；禁止将关键输出吸收到 `/dev/null`，且守护方案必须可由普通 shell 进程持续轮询，不依赖常驻 agent/对话记忆。（已完成：`H6B20_RECOMMENDATION=READY_FOR_H6B2_C`；提权正向 smoke 命中 `RUN_RC=0`、`ARTIFACT_READY=1`、`WATCHDOG_STATE_AT_SAMPLE=HEALTHY_RUNNING`；负向 `/dev/null` sink preflight 以 `RC=65` fail-fast；Validator 复核通过）
      - [x] H6.b.2.c: 故障注入扩展窗口（前置短任务，建议 `30~120min/故障类`）：至少完成 `kill worker` 或 `netem/后端错误` 之一，验证 fail-fast、错误传播与恢复可控；该窗口单独出结论，不参与 `UNLOCK_G1`，但作为 10h 长窗前的 fail-fast gate。（已完成：受控 `kill worker` 注入路径、`worker.pid`/`fault_injection.status.env`/watchdog 告警证据链已落地；提权 baseline smoke 命中 `__BASELINE_RC=0`、`__BASELINE_WATCHDOG_STATE=HEALTHY_IDLE`，kill smoke 命中 `__KILL_FAULT_RESULT=KILLED`、`__KILL_WORKER_EXIT_REASON=FAULT_INJECTED_KILL_WORKER`、`__KILL_WATCHDOG_STATE=ALERT_WORKER_EXIT`；`H6B2C_RECOMMENDATION=READY_FOR_H6B2_B`，Validator 复核通过）
      - [ ] H6.b.2.b.pre: 今夜发车前指标/证据 review（`2026-03-09` 晚间准备窗口）：对照 `实验设计与指标清单.md` 审计 `H6.b.2.b` 所需的应用层/系统层/机制层指标，明确“今晚必须有 / 5 分钟 rehearsal 可验证 / 可后置到 H6.c/J3”的边界，并锁定 `THRESHOLD_PROFILE_ID`、`THRESHOLD_DIFF_NOTE`、正式发车命令与 `2026-03-10 00:00` 前后的 launch checklist。
      - [ ] H6.b.2.b.smoke: 今夜发车前 5 分钟同路径 rehearsal：复用正式 `terminal_long_window + single_session_soak` 路径与 `run_dir/heartbeat/watchdog/sink` 契约，验证能否稳定发车、落盘关键指标与机审 decision；结论上限仅 `READY_FOR_H6B2_B|KEEP_BLOCKED|BLOCKED_ENV`，不得产出 `UNLOCK_G1`。
      - [ ] H6.b.2.b: 终局单次连续 `36000s` 稳态窗口（按人类离场后的可用时间最终调度；当前目标窗口为 `2026-03-10 00:00` 之后）：在 `H6.b.2.b.0`、`H6.b.2.c`、`H6.b.2.b.pre` 与 `H6.b.2.b.smoke` 通过后执行大文件顺序、随机写+seek、混合负载、回稳观测，以长尾延迟为主目标输出 `p95/p99/波动率/timeout_rate/retry_success_rate` 判定，并给出 `UNLOCK_G1|KEEP_BLOCKED|BLOCKED_ENV`；`decision` 必须回填 `THRESHOLD_PROFILE_ID` / `THRESHOLD_DIFF_NOTE`，且优先级固定为 `BLOCKED_ENV > KEEP_BLOCKED > UNLOCK_G1`；允许对明显环境阻塞/硬门禁失败执行 fail-fast 早停，但若无早停则完整窗口仍为唯一解锁依据。
      - [ ] H6.b.2.d: 决策收口：汇总 `H6.b.2.c` 的故障边界证据与 `H6.b.2.b` 的终局长窗结果，最终结论仅允许 `UNLOCK_G1|KEEP_BLOCKED|BLOCKED_ENV`；任一 `ENOSPC` 直接归类 `BLOCKED_ENV`；结论必须附机审文件与可复算指标。
  - [ ] H6.c: 实验体系评估与收口（重构为“实验产品化规划先行、实现/批量执行后置”；可在 `H6.b.2.b.0` 完成后与长窗排班穿插推进，但不替代 `H6.b.2` 的稳定性门禁）。
    - [ ] H6.c.1: 对齐正式实验分组定义，补出真实 `G2=SHM-only` 的最小落地方案与现有 `ramfs_direct` 差距清单。
    - [ ] H6.c.2: 规划 `W2/W3/W4` 参数化 harness（优先 `W2` 小随机写 + seek），明确工作负载参数、固定种子与重复运行口径。
    - [ ] H6.c.3: 规划统一指标面（`syscall/CPU/context switch/READ_MISS/Range GET/UploadPart/U/W`），明确哪些进入 `H6.b.2`，哪些后置到 `J3`。
    - [ ] H6.c.4: 规划实验汇总产物（环境指纹、聚合统计、表图输出）作为 `J3` 前置输入。

## Phase I: Proposal 5.3 智能缓存与白盒可观测性（新增）
- [ ] I1: 形成缓存策略基线设计（LRU/LFU 选型、热度定义、淘汰触发阈值、回收预算），并给出与现有 `read_miss/flush` 的兼容边界。
- [ ] I2: 落地最小缓存淘汰原型（优先 LRU），要求不破坏现有一致性语义与锁序约束。
- [ ] I3: 落地连续大文件异步预取（Prefetch）最小原型，提交命中率与尾延迟对比证据。
- [ ] I4: 暴露 Prometheus 指标（延迟分位、队列深度、命中率、超时率、重试成功率），并保留现有文本 marker 兼容性。
- [ ] I5: 新增缓存策略与预取回归脚本，覆盖“收益场景 + 负路径 + 回退路径”。

## Phase J: 毕业门禁（v1.0.0 Criteria，对齐 PROPOSAL §6）
- [ ] J1: 建立混沌并发回归（网络断连、进程随机 kill、并发读写冲突），输出固定判定报告模板。
- [ ] J2: 完成长稳运行审计（建议 24h+），验收“100% 最终一致性 + 零内存泄漏”。
- [ ] J3: 产出标准化 Benchmark 报告（同硬件下对比原生 S3 SDK 吞吐/延迟/CPU），并完成 benchmarks 脚本/代码评估与误差源登记。
- [ ] J4: 发布前总验收（H/I/J 全通过）并形成 `v1.0.0` 发布决议清单。

## Phase K: 工程债与代码卫生（未来任务）
- [!] K1: 处理 `S3Factory` 事实弃用状态（当前无调用点）：在 `H2~H5` 长尾门禁收敛后执行“保留并标记 deprecated”或“删除并回归验证”二选一，并提交影响面清单与兼容性证据。（阻塞：避免在稳定性收敛窗口引入非关键路径扰动）
