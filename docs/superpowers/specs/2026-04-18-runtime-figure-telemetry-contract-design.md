# Design: Runtime Figure Telemetry Contract

## Objective

把 `docs/review/PAPER_RUNTIME_FIGURE_OBSERVABILITY_AUDIT.md` 中仍然缺证据面的运行图，统一切换到“结构化 telemetry 契约”上，不再依赖零散日志后解析。

这轮设计的目标不是临时补图，而是把论文运行图需要的证据面正式固化成仓库级默认产物。

## Scope

### In Scope

- 为 `benchmark / real-world` 单次 run 增加默认连续 telemetry 产物
- 为 `recovery / KE6` 增加默认阶段事件与阶段耗时产物
- 让 `build_paper_supplement_bundle.py` 只消费这些结构化产物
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

运行图以后只认结构化 telemetry，不再由 supplement builder 直接从 `worker log`、`decision.out`、`phase snapshot` 等零散证据中猜图。

### 2. 两类稳定产物

#### A. 连续运行 telemetry

适用对象：

- `benchmark`
- `real-world`
- `LT2`

用途：

- 支撑 `F14/F17/F18/F19/F24/X1-X4`

要求：

- 作为默认产物输出
- 放在 run 目录内的固定 telemetry 子树中
- 命名和时间语义对齐 LT2 现有时序口径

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

### 3. Builder 边界

`tests/benchmarks/build_paper_supplement_bundle.py` 只消费结构化 telemetry 产物。

它的职责是：

- 读取 telemetry
- 生成图
- 更新 bundle 索引

它不再负责：

- 直接解析零散日志推断运行过程
- 从非契约证据中拼接时间轴

## Chosen Structure

### Benchmark / Real-World

默认输出连续 telemetry，用作单次 run 图源基线。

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

## Why This Design

相比“按图项各补一列字段”或“继续主要靠日志后解析”，这套设计更合理，原因只有三点：

1. 证据面稳定
   - 图是否能画，不再取决于某个日志格式有没有碰巧保留下来。
2. 口径统一
   - `X1-X4` 都来自 benchmark / real-world 自己的单次 run，而不是混用 LT2 长测图源。
3. 长期可复用
   - 这套产物不仅服务这次论文补图，也服务以后任何运行过程审查与复现实验。

## Acceptance Criteria

- 运行图补导出能力成为默认产物契约，不依赖临时特权开关
- `benchmark / real-world` 有稳定连续 telemetry
- `recovery / KE6` 有稳定阶段事件与阶段耗时 telemetry
- supplement builder 能只靠结构化 telemetry 生成 `F14/F17-F21/F24/F25/X1-X4`
- `F23` 继续明确列为本轮不覆盖
