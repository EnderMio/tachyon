# LT2 Architecture Risk Assessment

## 结论摘要

- LT2 manifest-authoritative overlay redesign 已经落地，当前文档不再作为行动计划，而是记录 cutover 后的剩余风险、运行时契约和验收口径。
- 当前 shipped 模型把 visibility authority 收敛到 manifest generation，并把 immutable extent staging、durable manifest journal recovery、worker-native budget ledger、replay-safe GC 和 generation-linked barrier ACK 一并纳入主线运行时。
- `base_object_ready`、`committed_parts[]` 和 resident-page 启发式不再是 LT2 可见性或发布 authority，只允许作为兼容观察信号存在。
- 当前风险主要集中在 recovery、budget/GC、rehydration 和长测环境守卫，而不是“是否还需要先做架构评估”。

## 已落地的运行时模型

### Authority 与 publish

- `ManifestPublicationState` 与 durable manifest journal 现在共同定义 visible generation 的唯一 truth。
- 每次 publish 都基于 immutable staged extents 生成新的 visible head，并把 `persisted_base_visible`、visible extent ids、retired extent ids durable 化。
- shim 侧 barrier 消费只接受 worker 写入的 `sync_requested_generation` / `sync_acked_generation`，不再在前台合成 generation truth。

### Recovery 与读可见性

- `resolve_read_segments_for_visible_manifest(...)` 负责把逻辑读取切分到 manifest extents 和可选 `PERSISTED_BASE` 段。未覆盖区间且 `persisted_base_visible=false` 时必须显式失败。
- manifest recovery 允许忽略 EOF torn tail，但对完整 framing 的 magic、version、size、checksum、type 破坏保持 fail-fast。
- durable recovery 必须按 `meta_offset` 重建 visible heads，避免多文件 generation 在重启后被折叠。

### Budget 与 GC

- `BackendBudgetLedger` 现在是容量 authority，显式跟踪 `staged`、`visible`、`retired`、`orphan` 四类字节，并在 publish 前后执行 admission 与 commit。
- replay-safe GC 依赖 durable pending queues、reader pin accounting 和 recovery-safe sweep。retired/orphan 回收能延迟，但不能改写 visible generation。
- Task 11 的最终修复恢复了 adaptive eviction safety，但没有把 legacy authority 输入重新带回 manifest visibility 决策。

## 剩余风险与持续契约

### 1. Manifest recovery 仍是首要 correctness 风险

- journal header 或 record framing 损坏必须在 recovery 时明确暴露为 corruption，而不是静默退回 READY。
- 兼容旧格式时必须依赖 format version 拦截，不能在不 bump `kManifestJournalFormatVersion` 的前提下偷偷改 record shape。

### 2. Budget/GC 必须继续保持 replay-safe

- publish commit、retired enqueue、orphan debt 和 recovery reconciliation 之间仍然存在实现复杂度，任何一步丢 durable state 都会表现为预算泄漏或误拒绝 `backend budget exhausted`。
- reader pins 只应该延迟 reclaim，不应该阻止新的 visible generation 发布。

### 3. 环境守卫仍会影响长测结论

- `run_lt2_w5_longtest.py`、capacity guard 和 historical gate 仍依赖 Seaweed、shim/worker 进程编排和 output-root 契约。
- 若 guard/preflight 返回 `RC=77` 或 `BLOCKED_ENV`，需要与产品失败分流记录，不能误报为 runtime correctness 回归。

## 验收与证据面

### 必须持续保持 green 的 focused 套件

- `ctest --test-dir build --output-on-failure -R 'test_layout|test_manifest_layout|test_manifest_journal_recovery|test_immutable_extent_staging|test_overlay_read_visibility|test_manifest_barrier_ack|test_backend_budget_gc|test_fsync_ack_serialization|test_sync_barrier_recovery|test_shm'`
- `python3 tests/scripts/test_run_lt2_w5_longtest.py`
- `python3 tests/scripts/test_run_lt2_w5_capacity_guard.py`
- `LONGTEST_SEAWEED_GUARD_DISABLE=0 LONGTEST_SEAWEED_PRUNE_EMPTY_VOLUMES=1 python3 tests/scripts/run_lt2_w5_longtest.py ...`
- `bash tests/scripts/run_lt2_historical_gate.sh ...`

### 机器可读证据契约

- direct runner 与 historical gate 需要继续产出 `status.env`、`decision.out`、`historical_gate.env`、`historical_gate_summary.tsv`、bench logs 和 worker logs。
- 最终 handoff bundle 必须记录 `PATCH_APPLIED`、`COMMIT_CREATED`、`COMMIT_HASH`、`SEAL_MODE`、`CARRYOVER_FILES`、`RELEASE_DECISION`，并明确区分 `COMMITTED`、`SEALED_BLOCKED`、`BLOCKED_ENV`、`BLOCKED_SPEC`。

## release/tag 状态

- 最终 tag `lt2-handoff-ready` 与 `v0.6.0-lt2-overlay-authority` 只应存在于完整 acceptance matrix 绿灯之后。
- 本次 Task 12 运行没有执行 git commit/tag；handoff bundle 必须明确记录“未创建”，而不是推测或补写 release 状态。
