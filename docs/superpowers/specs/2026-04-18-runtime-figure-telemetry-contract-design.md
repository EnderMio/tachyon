# Design: Runtime Figure Telemetry Contract

## Objective

把 `docs/review/PAPER_RUNTIME_FIGURE_OBSERVABILITY_AUDIT.md` 中仍然缺证据面的运行图，统一切换到“结构化 telemetry 契约”上，不再依赖零散日志后解析。

这轮设计的目标不是临时补图，而是把论文运行图需要的证据面正式固化成仓库级默认产物。

## Scope

### In Scope

- 为 `benchmark / real-world` 单次 run 增加默认连续 telemetry 产物
- 为 `recovery / KE6` 增加默认阶段事件与阶段耗时产物
- 让 `build_paper_supplement_bundle.py` 的运行图子流水线只消费这些结构化产物
- 使下列图项具备稳定图源：
  - `F14`
  - `F17`
  - `F18`
  - `F19`
  - `F20`
  - `F21`
  - `F24`
  - `F25`
  - `X1`
  - `X2`
  - `X3`
  - `X4`

### Out Of Scope

- `F23` 偏移/热点热力图
  - 这需要 offset/page 级访问 trace，和本轮运行图 telemetry 不是同一层能力
- 为了补图去引入一次性论文脚本或临时专用开关
- 继续扩大已有图的语义范围

## Design

### 1. 统一原则

运行图以后只认结构化 telemetry，不再由 supplement builder 的运行图子流水线直接从 `worker log`、`decision.out`、`phase snapshot` 等零散证据中猜图。

这里说的是运行图，不是整个 supplement bundle。

现有主结果表、恢复矩阵、索引和其他非运行图产物，继续保留当前输入链路；本轮不把整套 builder 重写成另一套系统。

### 2. 两类稳定产物

#### A. 连续运行 telemetry

适用对象：

- `benchmark`
- `real-world`
- `LT2`

用途：

- 支撑 `F14/F17/F18/F19/F24/X1-X4`

要求：

- 对支持该语义的 run 作为默认产物输出
- 放在 run 目录内的固定 telemetry 子树中
- 命名和时间语义对齐 LT2 现有时序口径
- 默认覆盖范围限定为运行图真正需要的样本，不做全矩阵无差别高频采样
- 必须有明确体量预算；若超预算，应降采样或压缩，而不是继续堆日志

#### B. 生命周期事件 telemetry

适用对象：

- `recovery smoke`
- `KE6`

用途：

- 支撑 `F20/F21/F25`

要求：

- 作为默认产物输出
- 记录阶段事件与阶段耗时
- 不再只保留 phase snapshot，而要能重建阶段推进时间轴
- 现有 `phase_snapshots` 保留，作为兼容证据与交叉核对材料；新事件流成为运行图主图源

### 3. Builder 边界

`tests/benchmarks/build_paper_supplement_bundle.py` 的运行图子流水线只消费结构化 telemetry 产物。

它的职责是：

- 读取 telemetry
- 生成图
- 更新 bundle 索引

它不再负责：

- 直接解析零散日志推断运行过程
- 从非契约证据中拼接时间轴

它继续保留：

- 现有 `F1-F5`
- 现有 `T1-T6`
- 现有索引与非运行图证据整理

## Chosen Structure

### Benchmark / Real-World

默认输出连续 telemetry，用作单次 run 图源基线。

这里的“默认”指：

- 对 `tachyon` backend 的 `measured` sample 默认输出
- 不要求 `warmup` sample 输出这套高频内部 telemetry
- 不要求 `native_posix` / `shm_only` 伪装出本不存在的内部状态

因此，`X1-X4` 的统一口径是：

- 都来自 `benchmark / real-world` 自己的单次 `tachyon` run
- 不混用 LT2 长测 run

这条链负责：

- `F14`
- `F17`
- `F18`
- `F19`
- `F24`
- `X1`
- `X2`
- `X3`
- `X4`

### Recovery / KE6

默认输出阶段事件与阶段耗时。

这条链负责：

- `F20`
- `F21`
- `F25`

### LT2

LT2 在本轮里的角色是：

- 作为连续 telemetry 的参考 schema 与时间语义基线
- 继续支撑已经落地的 `F15/F16`

LT2 不是本轮 `X1-X4` 的图源，也不是本轮必须补齐 `F17/F18/F19/F24` 新字段的主战场。

## Why This Design

相比“按图项各补一列字段”或“继续主要靠日志后解析”，这套设计更合理，原因只有三点：

1. 证据面稳定
   - 图是否能画，不再取决于某个日志格式有没有碰巧保留下来。
2. 口径统一
   - `X1-X4` 都来自 benchmark / real-world 自己的单次 run，而不是混用 LT2 长测图源。
3. 长期可复用
   - 这套产物不仅服务这次论文补图，也服务以后任何运行过程审查与复现实验。

## Transition

这轮需要新增一批专门的 telemetry run 作为运行图基线。

过渡规则是：

- 旧 bundle 不破坏
- 现有 `F1-F5/T1-T6` 不因这轮改造而改输入
- 新运行图在 fresh telemetry run 落盘后再接入 builder
- builder 在过渡期允许“旧输入链继续服务旧图，新 telemetry 链服务新运行图”

## Acceptance Criteria

- 运行图补导出能力成为默认产物契约，不依赖临时特权开关
- `benchmark / real-world` 的 `tachyon measured` 单次 run 有稳定连续 telemetry
- `recovery / KE6` 有稳定阶段事件与阶段耗时 telemetry
- supplement builder 的运行图子流水线能只靠结构化 telemetry 生成 `F14/F17-F21/F24/F25/X1-X4`
- 旧 bundle 现有 `F1-F5/T1-T6` 生成不被这轮改造破坏
- 新 telemetry 有明确体量预算，默认实现不能回到 GiB 级证据膨胀
- `F23` 继续明确列为本轮不覆盖
