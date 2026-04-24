# Design: Backpressure Policy / Liveness Floor Split

## Objective

重定义当前 `bp_mode` 的语义边界：

- `bp_mode` 只控制“主动节流策略”；
- 系统存活所需的最小压力协作机制独立出来，作为不可关闭的 `liveness floor`。

目标结果不是让 `bp_mode=off` 和 `bp_mode=auto` 表现一致，而是让它们满足更合理的分工：

- `auto`：更早介入、更稳、更保守；
- `off`：不做主动节流，但在 `>SHM` 压力下只能变慢，不能因为关闭策略层而直接失活。

## Problem Statement

当前实现里，`bp_mode=off` 的实际含义不是“关闭主动背压”，而是接近“关闭背压活性协议”。

现象已经由 2026-04-15 的 10 点 sweep 固定下来：

- `auto` 在 `alpha=105/125/150/200` 下全部成功；
- `off` 在相同压力区间全部失败；
- 失败现场统一表现为：
  - `config_disabled`
  - `read_alloc_reclaim_retry` 或 `write_alloc_reclaim_retry`
  - `action=fail_wait`
  - bench 侧 `errno=11`

根因不是 worker 完全不做压力救援。实际现场里仍然能看到 `EMERGENCY_LOCAL_DURABLE_STAGE` 和 `EMERGENCY_FINALIZE`。问题在于：

1. `off` 会把 shim 的 gate 直接置为 `DISABLED`；
2. shim 不再进入正式的等待/唤醒/authority 协议，只剩“轮询到超时后返回 `EAGAIN`”；
3. worker 侧若干最强的 pressure-rescue 路径又写成了 `gate_throttled` 前提；
4. 结果就是前台和后台虽然都在跑，但它们不再通过一个正式的活性协议合作。

因此，`off` 失败不是单点 bug，而是当前语义设计的结构性结果。

## Non-Goals

- 不追求 `off` 和 `auto` 同吞吐、同尾延迟；
- 不把 `off` 改成“偷偷等价于 auto”；
- 不依赖“单纯加大 timeout”来掩盖问题；
- 不通过放大共享内存池或删除 `EAGAIN` 路径来回避背压设计问题；
- 不要求保留当前 `bp_mode=off` 的失败语义。

## Terms

### Policy Gate

策略层背压。它的职责是：

- 提前在高水位附近阻止前台继续放大压力；
- 把压力转化为更平滑的 steady-state；
- 让 worker 有更充足的时间窗口做后台维护。

它是性能/延迟策略，不是生存语义。

### Liveness Floor

不可关闭的最低生存保护。它的职责是：

- 当前台再继续推进会把池子推入 alloc starvation 时，阻止前台继续推进；
- 保证前台等待的是“后台压力救援是否取得进展”，而不是盲目轮询直到超时；
- 只有当后台明确证明“无路可救”时，前台才接收 terminal failure。

它是系统活性语义，不属于 `bp_mode`。

### Pressure Rescue

worker 为恢复空闲页而执行的一切压力维护动作，包括：

- clean reclaim
- uploaded-clean reclaim
- emergency local-durable stage
- emergency finalize
- contended maintenance
- 明确失败裁决

## Design Options

### Option A: 保持单一 gate，只把 timeout 调大

- 优点：改动最少
- 缺点：没有修正语义错误，只是把失败推迟

拒绝。

### Option B: 拆成 `policy gate` + `liveness floor`（Chosen）

- 优点：职责清晰，`off` 仍然成立，但不再意味着“关闭活性协议”
- 缺点：需要拆分 shim / worker 上若干当前绑定在 `gate_throttled` 上的逻辑

选择此方案。

### Option C: 直接让 `off` 等价于 `auto`

- 优点：最容易把 benchmark 变绿
- 缺点：失去 mode 对照意义，名字和行为完全不匹配

拒绝。

## Chosen Design

### 1. 两层语义分离

系统同时维护两套概念：

1. `policy gate`
2. `liveness episode`

它们可以同时存在，也可以只存在后者。

`bp_mode` 只决定第一层是否启用，不决定第二层是否存在。

### 2. `bp_mode` 的新语义

#### `bp_mode=auto`

- 启用 proactive gate；
- 使用策略性 `high/low watermark`；
- 可以提前进入 `THROTTLED`；
- worker 可以利用策略 gate 获得更稳定的维护窗口。

#### `bp_mode=off`

- 不启用 proactive gate；
- 不做“接近高水位就先挡住前台”的行为；
- 但一旦进入 alloc starvation 风险区，仍然必须启用 liveness floor；
- 前台在 liveness floor 下等待后台 rescue 进展，而不是超时直接 `fail_wait`。

### 3. 必须永远保留的逻辑

以下逻辑不能归到 `bp_mode`：

- 分配失败后的阻塞等待协议；
- worker -> shim 的 pressure authority 协议；
- 关键空闲页下限；
- emergency reclaim / flush / finalize；
- worker 发布“已恢复”与“明确失败”的能力；
- terminal failure 只能来自 rescue exhaustion，而不能来自 `mode_off` 本身。

### 4. 只属于 `bp_mode` 的逻辑

以下逻辑应归到策略层：

- `high_pages` / `low_pages`；
- `OPEN/THROTTLED` 主动切换；
- `enter_throttled` / `exit_throttled` / policy wait counters；
- 提前阻塞前台；
- 因 policy gate 打开而启用的保守型维护偏置。

### 5. 独立 tuning，不属于 `bp_mode`

以下参数需要独立存在：

- liveness wait timeout
- read-miss wait timeout
- sync wait timeout
- worker target free ratio
- eviction batch size
- emergency finalize min interval

它们影响“系统怎么等、怎么救”，但不定义 `auto/off` 语义。

## State Model

### Policy Layer

沿用现有概念：

- `DISABLED`
- `OPEN`
- `THROTTLED`

但它只表示策略层状态。

### Liveness Layer

复用并重新解释现有 `PressureAuthorityState`：

- `IDLE`
- `ACTIVE`
- `RECOVERED`
- `EXPLICIT_FAIL`

对应到当前实现时：

- `THROTTLED` phase 语义上等价于 `ACTIVE`
- `TERMINAL + OPEN` 语义上等价于 `RECOVERED`
- `TERMINAL + EXPLICIT_FAIL` 语义上等价于 `EXPLICIT_FAIL`

重点不是名字，而是这层状态机必须独立于 `policy gate` 存在。

## Required Invariants

### Invariant 1

`bp_mode=off` 时，系统仍然允许进入 liveness episode。

### Invariant 2

前台分配失败后，如果系统已经进入 liveness episode，前台必须等待 authority 结果，而不是仅靠本地 sleep/retry budget 决定失败。

### Invariant 3

worker 的 pressure rescue 合法性不能再用“`gate_throttled` 是否为真”作为唯一前提，而应改成“是否处于 critical pressure / liveness episode”。

### Invariant 4

`EXPLICIT_FAIL` 只能由 worker rescue policy 证明“无法 reclaim、无法 finalize、lease 也耗尽”后发布。

### Invariant 5

`auto` 和 `off` 的差异应体现为：

- 进入压力保护的时机不同；
- steady-state 代价不同；
- 吞吐/尾延迟不同；

而不是“一个能活，一个直接死”。

## Behavioral Matrix

### Case A: `auto`, 未接近高水位

- policy gate = `OPEN`
- liveness episode = `IDLE`
- 前台不阻塞

### Case B: `auto`, 达到高水位

- policy gate = `THROTTLED`
- worker 开始 pressure rescue
- 当前台等待时，依赖 authority / wakeup 结果恢复

### Case C: `off`, 尚未进入 critical pressure

- policy gate = `DISABLED`
- liveness episode = `IDLE`
- 前台允许继续推进

### Case D: `off`, 进入 critical pressure

- policy gate 仍可保持 `DISABLED`
- 但 liveness episode 必须变成 `ACTIVE`
- shim 必须等待 worker rescue 结果
- worker rescue 可以执行 reclaim / finalize / explicit_fail
- 成功恢复则前台继续；明确失败才允许终止

## Migration Requirements

### 1. Shim

当前 `mode=off -> gate=DISABLED -> return true` 的路径必须拆开。

改造后应满足：

- `policy gate disabled` 不等于 `skip liveness wait`
- alloc reclaim retry 必须先查询是否进入 liveness episode
- liveness episode 期间，前台等待 authority，而不是纯本地 retry budget

### 2. Worker Pressure Rescue

当前多处逻辑绑定了 `gate_throttled`：

- pressure authority episode 创建
- hot-page reclaim
- allow pressure finalize scan
- pressure finalize 合法性
- notify open

这些调用点要改成依据 `critical pressure` 或 `liveness episode` 判定，而不是依据 policy gate。

### 3. Authority Channel

`PressureAuthorityState` 应当成为 liveness floor 的正式状态机，而不是 `THROTTLED gate` 的附属物。

### 4. Telemetry

后续 telemetry 至少要区分两类事件：

- policy events
- liveness events

否则仍然会把“主动节流次数”和“活性恢复次数”混成一个概念。

最低 machine-readable 证据字段也要固定下来，至少包括：

- `pressure_authority_enter_throttled_events_max`
- `pressure_authority_terminal_open_events_max`
- `pressure_authority_terminal_explicit_fail_events_max`
- `pressure_terminal_outcome`

其中：

- `enter_throttled` 作为 liveness episode begin 的代理事件
- `terminal_open` 作为 recovered 的代理事件
- `terminal_explicit_fail` 作为 explicit_fail 的代理事件

这些字段要能在单点 `summary.json` / `status.env` 以及 benchmark 根汇总里被机审读取，不能只存在于 worker 原始日志。

## Acceptance Criteria

### Functional

- `bp_mode=off` 在 `>SHM` 下不应再因为 alloc reclaim timeout 直接失败；
- `bp_mode=off` 允许明显更差，但 run 应能完成；
- `bp_mode=auto` 的现有成功行为不得退化。

### Mechanism

- `off` 下仍然能看到 liveness episode begin / recovered / explicit_fail；
- `off` 下 worker rescue 仍会执行 reclaim / finalize；
- alloc reclaim 失败不再直接等价于 mode-off verdict。

### Benchmark-Level

在现有 backpressure benchmark v1 上：

- `auto` 继续作为稳定通过组；
- `off` 从“失败对照组”变成“通过但成本更高的对照组”；
- benchmark 结论改成比较代价，而不是比较生死。

## Risks

- 如果只改 shim，不改 worker `gate_throttled` 绑定，`off` 仍会缺少足够救援能力；
- 如果只改 worker，不改 shim 的等待协议，前台仍会以 timeout 形式提前失败；
- 如果把 `off` 变成“隐式 auto”，会破坏 benchmark 的 mode 对照意义。

## Decision

后续实现必须遵循以下边界：

- `bp_mode` 是策略层配置；
- `liveness floor` 是不可关闭的运行时语义；
- `off` 的目标行为是“无主动节流，但仍可存活”，不是“彻底关闭背压体系”。
