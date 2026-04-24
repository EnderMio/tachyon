# Tachyon Thesis Three-Pillar Framing

生成时间: 2026-04-24
状态: thesis framing note, not a benchmark result
相关文档: `docs/review/PERFORMANCE_API_VECTOR_MODEL.md`

## 1. 总体主线

Tachyon 的论文主线可以概括为三个相互耦合的问题：

1. 前台效率
2. 运行兼容性
3. 崩溃可恢复性

一句话表述：

Tachyon 的核心挑战是在保持 POSIX 应用运行兼容性和崩溃可恢复性的同时，尽可能降低应用可观测的前台路径开销。

这三个词比“性能、安全性、透明性”更准确：

- “性能”太宽。本文真正关心的是应用前台观测到的热路径开销，而不是所有系统吞吐或所有后台成本。
- “安全性”容易被理解成 security。本文讨论的是 crash/recovery safety，即崩溃后数据状态能否一致恢复。
- “透明性”太窄。Tachyon 不只是让应用无修改运行，还必须在资源受限条件下把 POSIX 语义接到异步持久化语义上。

推荐术语：

| 中文 | 英文 | 作用 |
| --- | --- | --- |
| 前台效率 | Foreground Efficiency | 解释应用可观测热路径成本 |
| 运行兼容性 | Operational Compatibility | 解释 POSIX 语义与 Tachyon 异步语义如何对接 |
| 崩溃可恢复性 | Crash Recoverability | 解释已接受数据在故障后如何一致恢复 |

## 2. 前台效率

前台效率回答的问题是：

应用看到的热路径成本有没有降下来，以及为什么有些 workload 降得明显、有些 workload 不明显？

这一部分的主要内容包括：

- 调用次数-开销模型。
- native、`shm_only`、full Tachyon 三者对比。
- 前台路径替换收益 `FrontNet`。
- 可靠性残余成本 `ReliabilityTax`。
- 系统调用/API 调用压缩。
- 前台 kernel CPU 时间。
- p95/p99 延迟。
- 锁、metadata、queue、backpressure 和异步持久化对前台的残余影响。

现有数学模型主要属于这一部分。它的核心作用是解释：

在选定事件口径 $W\mid g$ 下，应用观测到的前台延迟由 API 调用次数、单位调用开销、可靠性残余成本和噪声共同决定。

现有模型见：

`docs/review/PERFORMANCE_API_VECTOR_MODEL.md`

该模型支撑的主张不是“Tachyon 一定更快”，而是：

Tachyon 把前台 POSIX/kernel 路径替换为用户态共享内存路径，但最终收益取决于前台路径收益是否大于可靠性残余成本。

因此前台效率章节应该使用模型解释 W2 与 F4 的差异：

- W2 中 native API/kernel 路径强度高，前台路径替换收益明显大于可靠性残余成本。
- F4 中前台收益较小，full Tachyon 的可靠性残余成本接近或超过前台收益，因此 write p95 没有明显改善。

## 3. 运行兼容性

运行兼容性回答的问题是：

如何把同步 POSIX 程序接到异步、本地 durable、远端 closeout 的存储机制上，同时不让资源无限增长、不让语义失控？

这一部分应该讲系统设计，而不只是讲 `LD_PRELOAD`。

主要内容包括：

- POSIX 透明接口：
  - `open`
  - `read`
  - `write`
  - `lseek`
  - `close`
  - `fsync`
  - `fdatasync`
- fd/path 映射：
  - 应用看到普通文件语义。
  - 内部维护虚拟 fd、shared memory page、page state、worker queue。
- 写入语义拆分：
  - 普通 `write` 进入前端页池和本地 durable queue。
  - `close` 保证 local durable accept，不等待远端完成。
  - `drain`、`fence`、`commit_complete` 提供后端清账的观测或控制点。
- 资源约束：
  - page pool 容量。
  - durable queue 容量。
  - remote closeout queue 容量。
  - backpressure。
  - worker 并发。
  - 不依赖无限缓存来伪装异步。
- 语义边界：
  - 哪些 POSIX 行为被保持。
  - 哪些完成语义被拆分。
  - 哪些远端完成状态必须通过显式控制点观察。

这一节的关键词应是：

语义映射 + 透明接入 + 有界资源行为。

运行兼容性不是单纯透明性。透明性只说明应用不需要改代码；运行兼容性还要求系统在真实负载、有限资源和异步后台工作存在时，仍然保持可解释的语义契约。

## 4. 崩溃可恢复性

崩溃可恢复性回答的问题是：

如果进程、worker 或机器崩溃，已经被系统接受的数据能否恢复到一致状态？

这一部分不是 security，而是 storage correctness under failure。

主要内容包括：

- 接受边界：
  - 什么叫 local durable accept。
  - `close` 返回时系统承诺了什么。
  - remote closeout 未完成时系统承诺了什么。
- 持久化结构：
  - local durable extent。
  - manifest。
  - journal。
  - page epoch。
  - dirty range。
  - commit record。
- 恢复流程：
  - 重启后如何扫描 local durable 状态。
  - 如何重建文件视图。
  - 如何处理已 local durable 但未 remote closeout 的数据。
  - remote closeout 如何幂等重放。
- 故障矩阵：
  - `write` 后崩溃。
  - local durable stage 中崩溃。
  - manifest publish 前后崩溃。
  - `close` 返回前后崩溃。
  - remote closeout 中崩溃。
- 验证方式：
  - crash injection。
  - recovery checker。
  - manifest consistency check。
  - data checksum / CRC 校验。

这一节的核心主张是：

Tachyon 把远端完成从前台路径中移出，但不会把已接受数据的恢复责任移出系统；恢复边界由 local durable accept 和 manifest/recovery 协议定义。

## 5. 三者关系

三条主线之间的关系是：

- 运行兼容性定义系统对 POSIX 应用承诺什么。
- 崩溃可恢复性证明这些承诺在故障后仍然成立。
- 前台效率解释在这些承诺存在的情况下，前台路径还能节省多少成本。

更具体地说：

1. 如果只追求前台效率，系统可以简单地把所有写入留在内存中，但这会破坏崩溃可恢复性。
2. 如果只追求崩溃可恢复性，系统可以让每次 `write` 都同步持久化，但这会破坏前台效率。
3. 如果只追求透明接入，系统可以隐藏所有异步后台状态，但这会让资源约束、远端完成和故障边界不可观测。

Tachyon 的设计空间正是在这三者之间取得工程上可解释的平衡。

## 6. 建议的论文组织方式

可以把论文叙事组织为：

1. Problem / Motivation:
   - POSIX 应用需要同步接口。
   - 对象/远端存储倾向异步和批量化。
   - 直接同步映射会带来高前台开销。
2. Design:
   - 运行兼容性是设计主体。
   - 解释 shim、shared memory、page state、local durable queue、remote closeout、drain/fence/commit_complete。
3. Correctness / Recovery:
   - 崩溃可恢复性是可靠性主体。
   - 解释 local durable accept、manifest、journal、恢复不变量和 crash matrix。
4. Evaluation:
   - 前台效率是性能主体。
   - 使用调用次数-开销模型解释 W2/F4 等实验结果。

也可以将三条主线作为论文贡献点：

1. Tachyon provides operational compatibility between POSIX applications and asynchronous durable storage under bounded resources.
2. Tachyon preserves crash recoverability by separating local durable acceptance from remote closeout completion.
3. Tachyon improves foreground efficiency by replacing high-cost POSIX/kernel paths with a shared-memory front-end, while exposing the residual cost of durability through explicit ablations.

中文对应：

1. Tachyon 在有界资源条件下实现 POSIX 应用与异步持久化存储之间的运行兼容性。
2. Tachyon 通过区分 local durable accept 与 remote closeout completion 维护崩溃可恢复性。
3. Tachyon 通过共享内存前端替换高成本 POSIX/kernel 路径提升前台效率，并通过消融实验解释可靠性残余成本。

## 7. 三条主线在论文中如何体现

三条主线不应只作为术语出现，而应分别体现在问题定义、系统设计、模型或不变量、实验验证和图表材料中。

### 7.1 前台效率的体现方式

前台效率主要出现在 evaluation 和性能模型部分。它回答：

Tachyon 是否降低了应用实际观测到的热路径成本？为什么某些 workload 变快，某些 workload 没有明显变快？

论文中应这样体现：

| 位置 | 应体现的内容 |
| --- | --- |
| Motivation | POSIX 同步 I/O 的前台路径太重，尤其是频繁 `write`、`lseek`、`fsync`、kernel crossing 和同步等待。 |
| Design | shared memory front-end、前端页池、本地 durable queue、后台 worker 如何把远端完成移出前台。 |
| Model | 调用次数-开销模型：调用次数、单位开销、可靠性残余成本、分位数收益。 |
| Evaluation | W2/F4、syscall/API 压缩、前台 CPU、p95/p99、`native_posix` / `shm_only` / full Tachyon 消融。 |
| Discussion | 为什么系统调用减少不一定等于最终延迟下降，因为 local durable、锁、metadata、worker 干扰会形成 `ReliabilityTax`。 |

建议图表包括：

- write/read/fsync 等目标事件的 p95/p99。
- syscall/API 调用次数对比。
- 前台 kernel CPU 时间。
- `native_posix`、`shm_only`、full Tachyon 三组对比。
- `FrontNet` 和 `ReliabilityTax` 分解图。
- 不同 block size、并发度或 workload 下的敏感性结果。

关键表述：

Tachyon 的前台效率收益来自前台 POSIX/kernel 路径替换，但最终是否变快取决于该收益是否大于可靠性与后台协调带来的残余成本。

英文可写为：

Tachyon improves foreground efficiency only when the saved native POSIX/kernel path cost exceeds the residual cost introduced by durability and background coordination.

### 7.2 运行兼容性的体现方式

运行兼容性主要出现在 design section。它回答：

一个原本依赖 POSIX 同步语义的应用，如何无修改运行在 Tachyon 的异步持久化机制上？

运行兼容性不是单纯“透明拦截”，而是“语义对接”。

论文中应这样体现：

| 位置 | 应体现的内容 |
| --- | --- |
| Motivation | POSIX 应用期待同步接口，但 Tachyon 内部为了效率拆分了前台接受、本地 durable、远端 closeout。 |
| API Contract | 明确 `write`、`close`、`fsync`、`drain`、`fence`、`commit_complete` 分别保证什么。 |
| Design | `LD_PRELOAD` shim、虚拟 fd、path mapping、shared memory page、worker queue。 |
| Resource Bound | 页池容量、durable queue 容量、remote closeout queue、backpressure、worker 并发限制。 |
| Semantic Boundary | 哪些 POSIX 行为保持，哪些完成语义被拆开，哪些状态需要显式观测。 |

建议加入一张语义表：

| 操作 | 前台返回条件 | 本地 durable 保证 | 远端完成保证 | 失败后语义 |
| --- | --- | --- | --- | --- |
| `write` | 数据进入前端页池 / durable queue accept | 不一定完成 | 不保证 | 依赖后续 durable accept 边界 |
| `close` | local durable accept 完成 | 保证 | 不等待 | 可恢复到 close 接受边界 |
| `fsync` | 按定义的本地 durable 或 fence 语义 | 明确说明 | 是否等待远端需明确 |
| `drain` | 等待后台队列清账 | 可观测 | 可观测 | 控制点 |
| `commit_complete` | 远端 closeout 完成 | 已完成 | 已完成 | 全局完成点 |

也建议加入一张系统状态流图：

POSIX call -> shim -> fd/path mapping -> shared memory page -> local durable queue -> manifest -> remote closeout -> drain/fence/commit_complete

关键表述：

Tachyon 通过对外保持 POSIX 风格同步接口，对内拆分前台接受、本地持久化和远端完成，并用有界队列与显式控制点维持运行兼容性。

英文可写为：

Tachyon preserves operational compatibility by exposing a POSIX-facing synchronous interface while internally splitting acceptance, local durability, and remote completion into separately bounded stages.

### 7.3 崩溃可恢复性的体现方式

崩溃可恢复性主要出现在 correctness / recovery section。它回答：

系统返回成功之后，如果进程、worker 或机器崩溃，数据能不能恢复到一个一致状态？

它不是 security，而是 failure correctness。

论文中应这样体现：

| 位置 | 应体现的内容 |
| --- | --- |
| Failure Model | 哪些故障被考虑：应用崩溃、worker 崩溃、机器重启、remote closeout 中断。 |
| Accept Boundary | 什么叫 local durable accept，`close` 返回意味着什么。 |
| Persistent State | local durable extent、manifest、journal、epoch、dirty range、commit record。 |
| Recovery Protocol | 重启后如何扫描、重建文件视图、重放 remote closeout、处理未完成任务。 |
| Invariants | 恢复过程中必须始终成立的条件。 |
| Validation | crash injection、manifest check、CRC/data checksum、故障矩阵测试。 |

应明确写出的恢复不变量包括：

- 已 publish 的 manifest 不能指向不可恢复的数据。
- `close` 返回后的 local durable accept 数据必须能被 recovery 找回。
- remote closeout 可以重复执行，不能破坏最终对象状态。
- page epoch / dirty range 必须能区分旧数据和新数据。
- recovery 后文件视图必须对应某个明确的接受边界。

建议加入一张故障矩阵：

| 崩溃点 | 系统状态 | 恢复期望 |
| --- | --- | --- |
| `write` 返回前 | 未承诺 | 可丢弃或回到旧状态 |
| `write` 返回后、local durable 前 | 取决于 write 语义 | 必须和契约一致 |
| local durable stage 中 | 部分写入 | 不能 publish 半更新 |
| manifest publish 前 | 数据可能存在但不可见 | recovery 不应错误暴露 |
| manifest publish 后 | 数据已承诺 | recovery 必须可见 |
| `close` 返回后 | local durable accept 已完成 | recovery 必须恢复 |
| remote closeout 中 | 远端未清账 | recovery 应能重放或继续 |

关键表述：

Tachyon 将远端完成移出前台路径，但不会把已接受写入的恢复责任移出系统。

英文可写为：

Tachyon decouples remote completion from the foreground path, but it does not decouple recovery responsibility from accepted writes.

### 7.4 三条主线的组合方式

最好不要把三条主线完全割裂，而是形成递进关系：

1. 运行兼容性定义系统承诺：
   - 应用调用什么。
   - 系统什么时候返回。
   - 返回意味着什么。
2. 崩溃可恢复性证明承诺在故障后仍成立：
   - `close`、local durable accept、manifest、recovery 如何保证状态一致。
3. 前台效率解释在这些承诺存在时还能省多少成本：
   - 为什么拆分语义后能减少前台路径。
   - 为什么可靠性残余成本仍会影响尾延迟。

核心总句：

Tachyon 的贡献不是单纯让 POSIX I/O 更快，而是在运行兼容性和崩溃可恢复性的约束下，重新组织前台路径，使应用观测到的同步开销尽可能小。
