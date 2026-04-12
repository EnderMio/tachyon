# LT2 Architecture Risk Assessment

## 结论摘要

- LT2 manifest-authoritative overlay redesign 已经落地，当前文档不再作为行动计划，而是记录 cutover 后的剩余风险、运行时契约和验收口径。
- 当前 shipped 模型把 visibility authority 收敛到 manifest generation，并把 immutable extent staging、durable manifest journal recovery、worker-native budget ledger、replay-safe GC 和 generation-linked barrier ACK 一并纳入主线运行时。
- `base_object_ready`、`committed_parts[]` 和 resident-page 启发式不再是 LT2 可见性或发布 authority，只允许作为兼容观察信号存在。
- 当前风险主要集中在 recovery、budget/GC、rehydration、pressure-liveness closure 和长测环境守卫，而不是“是否还需要先做架构评估”。

## 已落地的运行时模型

### Authority 与 publish

- `ManifestPublicationState` 与 durable manifest journal 现在共同定义 visible generation 的唯一 truth。
- 每次 publish 都基于 immutable staged extents 生成新的 visible head，并把 `persisted_base_visible`、visible extent ids、retired extent ids durable 化。
- shim 侧 barrier 消费只接受 worker 写入的 `sync_requested_generation` / `sync_acked_generation`，不再在前台合成 generation truth。
- 这轮 closure 额外定义了 worker-owned `pressure authority`。它不是第二份 visible truth，而是单独回答 `THROTTLED` episode 如何走向 terminal outcome 的控制面 authority。
- 评审口径必须同时区分两件事。manifest-visible authority 决定 reader 现在能看到什么，pressure authority 决定压力下能否通过 `RECLAIM`、`FINALIZE`、`OPEN` 或 `EXPLICIT_FAIL` 收敛到有界结果。

### Reclaimability 与 visibility

- previous redesign 解决的是 authority correctness，也就是谁能决定 reader-visible state。它没有把 pressure reclaimability model 变成 visible truth，这一点在当前 closure 里继续保持不变。
- `reclaimability` 现在显式只服务 pressure rescue legality。它区分 reader-visible extents、active MPU non-visible extents、reclaimable uploaded-clean residency 和 reclaim-blocked residency，但不能反写 `ManifestVisibleHead` 或把 active MPU bookkeeping 变成读路径 authority。
- active MPU parts 在 `CompleteMultipartUpload` 之前仍然保持 non-reader-visible。系统允许 worker 依据 reclaimability 决定是否回收、finalize 或 explicit fail，但不允许把 MPU 中间态当成可读对象状态。

### Recovery 与读可见性

- `resolve_read_segments_for_visible_manifest(...)` 负责把逻辑读取切分到 manifest extents 和可选 `PERSISTED_BASE` 段。未覆盖区间且 `persisted_base_visible=false` 时必须显式失败。
- manifest recovery 允许忽略 EOF torn tail，但对完整 framing 的 magic、version、size、checksum、type 破坏保持 fail-fast。
- durable recovery 必须按 `meta_offset` 重建 visible heads，避免多文件 generation 在重启后被折叠。

### Budget 与 GC

- `BackendBudgetLedger` 现在是容量 authority，显式跟踪 `staged`、`visible`、`retired`、`orphan` 四类字节，并在 publish 前后执行 admission 与 commit。
- replay-safe GC 依赖 durable pending queues、reader pin accounting 和 recovery-safe sweep。retired/orphan 回收能延迟，但不能改写 visible generation。
- Task 11 的最终修复恢复了 adaptive eviction safety，但没有把 legacy authority 输入重新带回 manifest visibility 决策。

### Pressure-liveness closure

- 本轮 recurrence 的根因已经收敛为 pressure-liveness/control-plane gap，不是 authority correctness 回退。旧 redesign 解决了“谁定义 reader-visible truth”，但没有让任何单一组件对 `THROTTLED` 的 terminal outcome 负责。
- 在旧边界里，transport backpressure 能把系统推进到 `THROTTLED`，却没有单一 owner 保证 episode 一定收敛为 bounded result，于是 shim wait timeout 会退化成事实上的终态解释。这就是 recurrence 能在 authority correctness 已修复后继续出现的原因。
- 当前 closure layer 用 worker-owned pressure authority、reclaimability-vs-visibility separation 和 wrapper-side failure preservation 补齐这条缺口。目标不是更激进地调 timeout，而是让 `THROTTLED` 只以 `OPEN` 或 `EXPLICIT_FAIL` 结束，并保留 `original_failure_class` / `original_failure_signature`。

## 剩余风险与持续契约

### 1. Manifest recovery 仍是首要 correctness 风险

- journal header 或 record framing 损坏必须在 recovery 时明确暴露为 corruption，而不是静默退回 READY。
- 兼容旧格式时必须依赖 format version 拦截，不能在不 bump `kManifestJournalFormatVersion` 的前提下偷偷改 record shape。

### 2. Budget/GC 必须继续保持 replay-safe

- publish commit、retired enqueue、orphan debt 和 recovery reconciliation 之间仍然存在实现复杂度，任何一步丢 durable state 都会表现为预算泄漏或误拒绝 `backend budget exhausted`。
- reader pins 只应该延迟 reclaim，不应该阻止新的 visible generation 发布。

### 3. 环境守卫仍会影响长测结论

- `run_lt2_w5_longtest.py`、runtime guard、short contract gate 和 acceptance live wrapper 仍依赖本地 S3 backend、shim/worker 进程编排和 output-root 契约。
- 若 guard/preflight 返回 `RC=77` 或 `BLOCKED_ENV`，需要与产品失败分流记录，不能误报为 runtime correctness 回归。
- wrappers 现在还承担 failure-class preservation 契约。即使顶层结果被额外标记为 `BLOCKED_ENV` 或 gate block，也不能擦掉原始 product failure metadata，尤其不能把 pressure authority 的 terminal failure 重新折叠成纯 timeout 噪音。

## 验收与证据面

### 必须持续保持 green 的 focused 套件

- `ctest --test-dir build --output-on-failure -R 'test_layout|test_manifest_layout|test_manifest_journal_recovery|test_immutable_extent_staging|test_overlay_read_visibility|test_manifest_barrier_ack|test_backend_budget_gc|test_fsync_ack_serialization|test_sync_barrier_recovery|test_shm'`
- `ctest --test-dir build --output-on-failure -R 'test_pressure_authority_state_machine|test_pressure_reclaim_ledger|test_pressure_authority_integration|test_shim_pressure_outcome|test_active_mpu_policy|test_overlay_read_visibility|test_adaptive_eviction_throttled_clean_reclaim|test_layout|test_manifest_journal_recovery'`
- `python3 tests/scripts/test_run_lt2_w5_longtest.py`
- `python3 tests/scripts/test_run_lt2_w5_capacity_guard.py`
- `bash tests/scripts/run_lt2_historical_gate.sh --output-dir ".tachyon-validation/longtests/lt2_pressure_authority_gate" --run-id-prefix "lt2_pressure_authority_gate" --repeat 1 --profile-target-sec 300`
- `python3 tests/scripts/run_lt2_w5_longtest.py --output-dir ".tachyon-validation/longtests/lt2_gt_shm_pressure_authority_smoke" --run-id "lt2_gt_shm_pressure_authority_smoke" --profile-scope gt_shm --profile-target-sec 300 --mixed-read-pcts 50 --gt-shm-ratio-pct 150 --bp-wait-timeout-ms 30000`
- `bash tests/scripts/run_lt2_acceptance_live.sh --output-dir ".tachyon-validation/longtests/lt2_pressure_authority_acceptance" --run-id "lt2_pressure_authority_acceptance" --profile-target-sec 7200`

### 机器可读证据契约

- direct runner、short contract gate 与 acceptance live 需要继续产出 `status.env`、`decision.out`、`historical_gate.env`、`historical_gate_summary.tsv`、bench logs 和 worker logs；其中 acceptance live 继续复用 direct runner 的 `status.env` / `decision.out` 契约。
- 最终 handoff bundle 必须记录 `PATCH_APPLIED`、`COMMIT_CREATED`、`COMMIT_HASH`、`SEAL_MODE`、`CARRYOVER_FILES`、`RELEASE_DECISION`，并明确区分 `COMMITTED`、`SEALED_BLOCKED`、`BLOCKED_ENV`、`BLOCKED_SPEC`。

## release/tag 状态

- 当前主验收证据是 2026-04-12 的 12 小时 live run：`.tachyon-validation/longtests/lt2_acceptance_12h_write_amp_fix_20260412_002432/`。这轮 run 已经强于早期 2 小时 acceptance 与 short contract gate，后两者继续保留为回归入口和对照入口，不再单独决定最终放行。
- 旧计划里“完整 acceptance matrix 绿灯后再打最终 tag”的表述来自 cutover 阶段。当时 direct smoke、historical gate、2 小时 live 都还承担主放行职责。现在仓库已经有更强的 12 小时主证据，这条口径应视为历史背景，不再作为活动发布门槛。
- 12 小时主证据之后的 harness-only 修复，如果没有改产品 runtime 路径、没有改 `status.env` / `decision.out` / `historical_gate_*` 的 schema，也没有改 verdict contract，只需要补三类证据：
  - 根因闭合；
  - 针对该修复面的对抗样本或契约验证；
  - 当前 head 上的一轮 fresh short smoke。
- 这类后续修复不要求为了流程对称而重跑 2 小时或 12 小时 acceptance。是否重跑长测，取决于改动是否进入产品运行时语义，而不是取决于文档里旧的阶段门。
- 若 tag 指向的是 12 小时主证据之后的 harness-only 提交，tag 注释必须明确说明它继承的是哪一轮 12 小时证据，并且不能暗示“该 tag 所在提交重新跑过同一轮 12 小时 acceptance”，除非这件事真的发生过。
- Task 12 当时没有执行 git commit/tag；对应 handoff bundle 仍然应该如实写“未创建”，不补写历史上没有做过的 release 状态。
