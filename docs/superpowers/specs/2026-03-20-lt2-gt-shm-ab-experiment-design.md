# Design: LT2 `gt_shm` `InvalidDigest` A/B 定罪实验

## Objective

为 `LT2` 的 `gt_shm` lane 设计一轮严格的、可证伪的 A/B 定罪实验，用来验证当前最强根因假设：

- `InvalidDigest` 源于 multipart upload 在 `zero-copy` 路径上直接引用 live SHM page；
- 这些 page 在 `UploadPart` 摘要/发送窗口内仍可能被写线程改写；
- 因此导致 MPU sticky-failed，并在后续 round 的第一次 prefill `fsync` 上回传 `EIO`。

本设计只定义调查实验，不定义修复方案。

## Background

当前已确认的证据链如下：

1. `gt_shm` 的 round 3 `prefill errno=5` 实际落在第一次 prefill `fsync`，不是 prefill write。
2. worker 日志显示该 `fsync` 失败前，active MPU 已因更早的 `UploadPart ... InvalidDigest` 进入 failed 状态。
3. soak loop 复用同一 worker / 同一 SHM，会把上一轮留下的坏 MPU 状态带入下一轮。
4. `src/worker/s3_worker.cpp` 中 multipart upload 现有实现包含 zero-copy streaming 路径，且这一能力来自明确的功能性引入：`1ef0413 feat(s3): implement incremental MPU streaming to eliminate write amplification`。

过去一周 LT2 相关提交主要集中在 `timeout`、`runtime guard`、`pressure`、`recovery`、`runner evidence` 等外围补丁，因此本轮调查必须避免再次回到“边猜边补”的路径。

## Scope

本实验仅覆盖 `gt_shm` lane 的 `InvalidDigest -> sticky MPU failed -> next-round fsync EIO` 根因链。

### In Scope

- 为 `gt_shm` 设计缩小版 repro。
- 对比 `zero-copy` 与 `stable-buffer/materialized upload` 两组行为差异。
- 以最小 instrumentation 记录失败 `part` 的路径与关联页变更证据。
- 产出可复跑命令、实验工件和结论口径。

### Out Of Scope

- 不处理 `lt_shm` lane。
- 不做 `timeout`、`runtime guard`、`recovery`、`runner evidence` 方面的新修补。
- 不在本轮实验中提交正式修复。
- 不把实验性开关误当作可合并产品行为。

## Hypothesis

单一假设如下：

> `gt_shm` 的 `InvalidDigest` 来自 `zero-copy` multipart body 直接引用 live SHM page；这些 page 在 `UploadPart` 的摘要/发送窗口内仍会被写线程改写，因此摘要与真正发送的 payload 不一致，最终被 S3 拒绝为 `InvalidDigest`。

如果该假设成立，则：

- `A` 组（现状 zero-copy）能够复现 `InvalidDigest`；
- `B` 组（强制 stable-buffer/materialized upload）在相同 repro 条件下应显著减弱或消失；
- `A` 组失败 `part` 的关联页应能观察到上传窗口内的 `write_epoch` 变化或等价“再次写入”证据。

如果 `A/B` 表现无显著差异，则该假设被削弱，后续调查应转向 `AWS SDK body/hash 行为` 或 `part 组装边界`，而不是回到 pressure/timeout 补丁。

## Candidate Approaches

### Option A: A/B 对照 + 最小打点（Chosen)

- `A`：保持现有 `build_upload_part_segments()` 行为，允许 `no-gap` 路径继续走 zero-copy。
- `B`：增加临时实验开关，强制 multipart body 在上传前 materialize 成稳定 buffer。
- 两组使用同一个缩小 repro，只允许“上传体是否冻结”作为唯一实验变量。

优点：

- 具备真正的可证伪性；
- 能直接回答“zero-copy 是否是主因”；
- 比单纯加日志更接近定罪。

缺点：

- 需要一个仅用于实验的临时行为开关；
- 需要严格约束 A/B 的其余执行条件完全一致。

### Option B: 只做法证打点

- 不做行为对照，只记录失败 `part/page/write_epoch`。

优点：侵入最小。

缺点：容易得到“高度相关”而不是“定罪”。

### Option C: 离线回放 / 模拟

- 导出失败 `part` 页快照，离线比对摘要与发送体。

优点：理论上证据干净。

缺点：实现成本高，且不一定比 A/B 更快获得结论。

## Chosen Design

采用 **Option A: A/B 对照 + 最小打点**。

实验必须拆成四个阶段，避免在执行中临时改口径。

## Phase 0: Repro 校准

### Goal

先证明缩小版 repro 能在 `A` 组下以固定预算打出 `InvalidDigest`，否则后续 A/B 没有比较意义。

### Requirements

- 保持 mixed read/write 负载特征。
- 保持同 worker / 同 SHM / active MPU carryover 条件。
- 不追求 8 小时，只追求在固定预算内触发 `InvalidDigest`。
- 输出目录必须独立，避免工件互相污染。

### Calibration Budget

- 固定同一条 repro 命令，连续执行 `3` 次。
- 每次运行预算上限为 `30` 分钟，超出即记为 `no_InvalidDigest_within_budget`。
- Phase 0 期间允许调整的只有 workload-shaping 输入（例如数据规模、round 限制、对象大小、读写比例、输出目录）。
- Phase 0 明确禁止修改 worker / shim / runner 的 `timeout`、`guard`、`recovery`、`retry semantics`。

### Success Criteria

- `A` 组在 `3` 次中至少 `2` 次于 `30` 分钟预算内出现 `InvalidDigest`；
- 且至少 `1` 次继续沿着 `InvalidDigest -> sticky MPU failed -> next-round fsync EIO` 传播。

如果 Phase 0 不成功，本实验必须先停在 repro 校准，不得直接宣称 A/B 结果无差异。

## Phase 1: 最小 Instrumentation

### Worker 侧记录目标

在 `src/worker/s3_worker.cpp` 仅补以下证据：

- 失败 `part_number`
- `part_offset`
- `part_size`
- 本次上传走的是 `zero-copy` 还是 `materialized`
- 失败 `part` 对应的精确页映射：`page_offset`、`file_offset`、`copy_start`、`copy_end`
- 关联页在上传窗口开始时的 `write_epoch` 快照
- 上传结束/失败时同一批关联页的 `write_epoch` 或等价重写标志

建议关注位置：

- `build_upload_part_segments()`
- `handle_mpu_upload_part()`
- finalization / fsync 传播点附近

### Shim 侧记录目标

在 `src/shim/shim.cpp` 不做广撒日志，只记录：

- “当前正被上传关联的页”在上传窗口内是否被再次写入
- 写入命中的精确页与其对应的 `part` 字节范围

不记录无关 pressure 噪音，不增加新的 backpressure/timeout/recovery 行为。

### Upload Window Definition

为避免把无关写入误记成因果证据，本实验将“上传窗口”固定定义为：

- 起点：`UploadPartRequest` body 完成构造、即将调用实际 `UploadPart` 前；
- 终点：`UploadPart` 返回 success/failure，或 body stream 被销毁，以先发生者为准。

只有满足以下条件的写入，才可作为定罪证据：

- 命中的是失败 `part` 的重叠页；
- 命中的字节区间与该 `part` 实际发送区间重叠；
- 发生时间落在上述上传窗口内。

## Phase 2: A/B 对照执行

### A 组

- 保持现状行为。
- `no-gap` 路径继续走 zero-copy。

### Primary And Secondary Endpoints

- `Primary endpoint`：一次 run 中是否出现 `InvalidDigest`。
- `Secondary endpoint`：是否继续传播为 `sticky MPU failed -> next-round fsync EIO`。

本实验先比较 `Primary endpoint`，再把 `Secondary endpoint` 作为传播链佐证。

### B 组

- 通过临时实验开关，强制 multipart body 在上传前 materialize 成稳定 buffer。
- 此开关仅用于实验，不得作为修复口径直接保留。

### Equivalence Rules

除“上传体是否冻结”外，A/B 必须保证以下条件一致：

- 相同 repro 命令主体
- 相同 workload 与参数
- 相同 part 切分
- 相同 upload 并发与重试策略
- 相同 remote baseline 初始条件
- 相同输出结构与日志采样范围

此外，以下控制量必须满足：

- `create_multipart_upload_requests`、`upload_part_requests`、`complete_multipart_upload_requests`、`abort_multipart_upload_requests` 的语义必须一致；
- `part_size`、`part_count`、`upload_parallelism`、`retry_max` 必须完全一致；
- 若 `retries_triggered`、`part_count`、`request_count` 出现额外分叉，则该组结果降级为 `non-conviction`，不得直接下结论。

`B` 组如果因避免了初始 `InvalidDigest` 而不再进入 carryover sticky-failed 状态，这是预期结果，不视为“控制失效”；carryover 只作为 `Secondary endpoint` 的传播观察项，而不是 A/B 初始等价性前提。

## Phase 3: 结论分流口径

### Conviction Success

满足以下全部条件，才可判定该假设获得强支持：

1. 在固定 `3` 次 runs/arm、每次 `30` 分钟预算下，`A` 组至少 `2/3` 次出现 `InvalidDigest`；
2. 同一预算下，`B` 组 `0/3` 次出现 `InvalidDigest`；
3. `A` 组失败 `part` 明确走了 zero-copy；
4. 失败 `part` 的重叠页在上传窗口内出现 `write_epoch` 变化或等价“再次写入”证据；
5. 至少 `1` 个 `A` 组 run 继续传播为 `sticky MPU failed -> next-round fsync EIO`。

### Conviction Failure

出现以下任一情况，则该假设不能成立为主结论：

- `A/B` 两组同样失败；
- `A` 失败时并未走 zero-copy；
- `A` 失败但失败 `part` 的重叠页没有任何上传窗口内变化证据；
- `B` 在 `3/3` 或 `>=2/3` runs 中仍出现同型 `InvalidDigest`；
- A/B 的 `part_count`、`request_count`、`retry` 语义出现额外分叉，导致实验失去对照资格。

### Required Next Branch On Failure

若定罪失败，下一跳只能进入以下分支之一：

- `AWS SDK body/hash behavior`
- `part 组装边界 / segment builder`

不得退回去继续做 `pressure`、`timeout`、`runtime guard` 类外围补丁。

## Outputs

本实验结束后必须交付：

- 一份固定的 repro 命令集
- `A` / `B` 两组独立输出目录
- 一份对照结论：`supports hypothesis` / `weakens hypothesis`
- 关键证据引用：失败 `part`、路径类型、页变更证据、`InvalidDigest` 与后续 `fsync EIO` 的传播链

## Execution Discipline

- 一次只验证这一条假设。
- 在本实验结束前，暂停任何 `timeout`、`runtime guard`、`recovery`、`runner evidence` 修补。
- 不把 `lt_shm` 混入本轮。
- 不接受“看起来更稳定了”作为结论。
- 每轮都保留可复跑命令与工件路径。
- 如果 A/B 结果因控制量漂移而降级为 `non-conviction`，只能先修正实验设计，不能直接解释成支持或反对该假设。

## Files Expected To Change During Execution

本 spec 预期后续实验执行时仅涉及有限文件：

- `src/worker/s3_worker.cpp`
- `src/shim/shim.cpp`
- 可能新增一个仅用于实验控制的轻量开关位置（优先复用现有 runtime/env 配置入口，而不是扩大改动面）
- 输出工件目录位于 `.tachyon-validation/` 下的新独立实验目录

## Review Standard

如果这份设计被执行，评审人应该只问三个问题：

1. `A/B` 是否真的只差一个变量？
2. 证据是否真的证明了“上传窗口内内容变化”？
3. 若实验失败，是否严格按预定义分支转向，而不是再次回到外围补丁？
