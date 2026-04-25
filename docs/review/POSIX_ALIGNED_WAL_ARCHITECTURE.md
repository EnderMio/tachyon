# Tachyon POSIX-Aligned WAL Architecture

生成时间: 2026-04-25
状态: architecture review spec, not an implementation patch
相关文档:
- `docs/architecture/TACHYON_CURRENT_IMPLEMENTATION_SPEC.md`
- `docs/review/TACHYON_THESIS_THREE_PILLARS.md`
- `docs/review/PERFORMANCE_API_VECTOR_MODEL.md`
- `docs/review/BACKPRESSURE_MECHANISM_CURRENT.md`

## 1. 目标

本文给出 Tachyon 下一步架构应遵循的 POSIX 语义对齐设计。核心判断是：

Tachyon 不是一个普通的异步上传缓存，而是一套用户态 POSIX 接口实现。因此系统边界必须先由 POSIX 可见语义定义，再决定 local durable、manifest、remote closeout 如何承接这些语义。

本文只定义架构，不要求当前工作区已经实现。当前代码中的局部优化、deferred manifest journal、remote closeout queue 和论文图表刷新都不应替代这个语义设计。

## 2. POSIX 语义基线

本文采用以下语义边界作为设计前提。参考标准为 The Open Group POSIX 接口说明：

- `write()` 成功返回表示调用方提交的字节已经进入文件对象的可见字节流；它不是持久化完成边界。
- `read()` 应从当前文件状态中返回已可见字节；对同一打开文件描述符上的顺序读写，文件偏移和已写字节必须按 POSIX 方式表现。
- `lseek()` 调整的是打开文件描述符的文件偏移，不应隐含 durable 或 remote commit。
- `fsync()` / `fdatasync()` 是本地持久化边界。它们应等待文件相关数据或必要元数据到达本地持久介质，使崩溃恢复能重建对应文件状态。
- `close()` 释放文件描述符。它可以报告此前延迟到 close 的错误，但不应被设计成远端对象存储完成点。把 remote closeout 绑定到 close 会把 Tachyon 扩展语义错误地伪装成 POSIX close 语义。

因此 Tachyon 应将语义拆成四个层次：

| 层次 | 解决的问题 | 典型操作 |
| --- | --- | --- |
| POSIX visible | 应用现在能读到什么、文件大小是多少、fd 偏移是多少 | `write`, `read`, `lseek` |
| Local durable | 崩溃后能恢复到哪个本地状态 | `fsync`, `fdatasync`, recovery replay |
| Checkpoint / manifest | 后台如何把本地 durable 状态折叠成可索引、可 GC 的版本 | checkpoint, manifest publish, compaction |
| Remote commit | 远端对象存储是否已经完成清账 | `drain`, `fence`, `commit_complete` |

外部参考链接:
- `write`: https://pubs.opengroup.org/onlinepubs/9799919799/functions/write.html
- `read`: https://pubs.opengroup.org/onlinepubs/9799919799/functions/read.html
- `lseek`: https://pubs.opengroup.org/onlinepubs/9799919799/functions/lseek.html
- `fsync`: https://pubs.opengroup.org/onlinepubs/9799919799/functions/fsync.html
- `close`: https://pubs.opengroup.org/onlinepubs/9799919799/functions/close.html

## 3. 当前架构问题

当前实现的问题不是单点性能 bug，而是语义层次混在一起。

从当前代码可以看到：

- `shim_fwrite()` 在前台路径更新 SHM page、dirty range、epoch，并投递 `PUBLISH_INTENT`。
- `shim_fsync_handle()` 通过 `BARRIER_BOOKKEEPING` 进入 worker ACK 等待。
- `shim_fclose()` 通过 `PUBLISH_RESULT` 投递 close 事件，且仍有条件等待 worker ACK。
- `stage_file_pages_locally_durable()` 不只是复制 dirty span，还调用 `maybe_publish_manifest_generation_for_file_size()`。
- `ManifestPublicationState::publish()` 会扫描 staged extents、计算 retired extents、写 manifest journal、更新 visible generation、修剪 pin 统计并丢弃 staged extents。

这导致 `fsync` 或 close 相关路径承载了过多职责：

1. 前台 POSIX 可见状态。
2. 本地 durable 接受。
3. immutable extent staging。
4. manifest generation publish。
5. remote closeout 触发。
6. GC / retired extent 记账。

W2 中表现出来的巨大 barrier 时间和 worker CPU 消耗，说明这个结构把本该后台批处理的 manifest/checkpoint 工作放到了同步边界附近。继续小修 manifest publish 的局部开销，只会把问题推迟，不会改变架构方向。

## 4. 方案取舍

### 4.1 方案 A: 保留 manifest-first，同步点继续等待 manifest publish

这个方案最接近当前实现。`write()` 产生 dirty page，worker stage immutable extent，然后同步点等待 manifest generation 达到目标。

优点：

- 复用当前 manifest-visible authority。
- 读路径和 recovery 继续围绕 visible generation 建模。

缺点：

- `fsync` 被迫继承 manifest publish、extent retirement、journal append 和 GC 记账开销。
- W2 这类高频小写加同步阶段会被 manifest CPU 主导。
- close 很容易重新变成重同步点，与 POSIX close 的最小语义不匹配。

结论：不推荐作为下一代架构。

### 4.2 方案 B: WAL-first，本地 durable 边界与 manifest publish 分离

这个方案把 `fsync` 的最小正确性边界降为 local WAL commit：worker 或前台协助把目标 dirty records 写入本地 WAL，落 commit marker，并对 WAL 执行 `fdatasync()`。ACK 只表示该 WAL commit 可恢复，不表示 manifest/checkpoint 已完成，更不表示 remote closeout 已完成。

优点：

- 与 POSIX `fsync` 语义对齐：保证本地崩溃可恢复，而不是保证远端清账。
- manifest/checkpoint 可以后台批量化，避免同步点反复扫描和发布 generation。
- close 只需释放 fd，并在需要时保证 closeout 事件被有界接受。
- recovery 逻辑清晰：读取 checkpoint，再 replay committed WAL records。

缺点：

- 需要新增 WAL record、commit marker、replay 和 checkpoint compaction 契约。
- 读路径要明确“运行时 visible state”和“恢复后 durable state”的关系。
- 需要迁移当前 manifest recovery 测试。

结论：推荐采用。

### 4.3 方案 C: 前台同步写 local durable extent，后台只做 remote

这个方案让 `fsync` 直接把 dirty span materialize 成 local durable extent，ACK 后后台只负责 remote closeout。

优点：

- recovery 可直接读取 extent，少一层 WAL replay。
- 比方案 A 少一些 manifest publish 工作。

缺点：

- `fsync` 仍然需要做 extent 规范化、覆盖合并和本地 payload materialization。
- 对小写/随机写 workload 不友好，容易产生大量碎片 extent。
- 后续仍要补 checkpoint/manifest compact，否则 GC 和 read-miss authority 会变复杂。

结论：可作为过渡实现，但不应作为最终语义模型。

## 5. 推荐设计: WAL-First POSIX Runtime

推荐架构由四个相互独立但有序衔接的 authority 组成。

### 5.1 POSIX-visible FileState

`FileState` 是应用当前看到的文件状态。它存在于 SHM 中，由 shim 前台路径维护：

- 文件大小。
- 每个 open handle 的 cursor。
- dirty page / dirty range。
- write epoch。
- pathname 到 file identity 的映射。
- 同进程或跨进程读写互斥需要的 per-file lock。

`write()` 的返回条件：

1. 有足够 bounded reservation 可容纳该写入带来的 dirty state。
2. 字节已经复制到 SHM page 或等价的用户态 page-cache backing。
3. 文件大小、dirty range、epoch 已更新。
4. 必要的 dirty notification 已被合并记录。

`write()` 不等待 local WAL commit，不等待 manifest publish，不等待 remote closeout。

### 5.2 Local WAL durable boundary

WAL 是本地崩溃恢复的 durable authority。它记录从某个 checkpoint 之后的文件状态变化。

建议 WAL 记录分为：

| Record | 内容 | 用途 |
| --- | --- | --- |
| `BEGIN_TX` | tx id, file id, base epoch | 标识一次 durable batch |
| `WRITE_RANGE` | file id, offset, length, payload checksum, payload bytes 或 payload pointer | 重放写入 |
| `TRUNCATE` | file id, new size | 重放截断 |
| `FDATASYNC_MARK` | tx id, covered ranges | 表示数据持久化边界 |
| `FSYNC_MARK` | tx id, covered metadata | 表示数据和必要元数据持久化边界 |
| `COMMIT_TX` | tx id, checksum, record count | 原子提交边界 |

`fsync()` 的返回条件：

1. 选定该 fd 对应 file id 当前需要覆盖的 dirty epochs。
2. 将对应 dirty ranges 追加到 WAL。
3. 写入 `COMMIT_TX`。
4. 对 WAL fd 执行 `fdatasync()`。
5. 将这些 epochs 标记为 local durable。

`fdatasync()` 与 `fsync()` 的差别只体现在是否要求持久化会影响后续数据读取的元数据。Tachyon 内部必须把 file size、extent map 或 checkpoint pointer 中影响读取的数据纳入必要元数据。

### 5.3 Background checkpoint / manifest

manifest 不再是 `fsync` 的 ACK 条件。它是后台把 WAL 折叠成可索引、可回收、可远端提交的 checkpoint surface。

后台 worker 周期性执行：

1. 读取 committed WAL records。
2. 合并相邻或覆盖 ranges。
3. materialize local durable extents 或 checkpoint image。
4. publish manifest generation。
5. 标记 WAL prefix 可截断。
6. 驱动 retired extents GC。

这个过程可以被 backpressure 或显式 `drain/fence` 观察，但普通 `write`、`lseek`、`close` 不应等待它。`fsync` 只在 WAL 空间不足或 WAL writer 失败时暴露错误。

### 5.4 Remote commit extension

remote closeout 是 Tachyon 对对象存储的扩展，不是 POSIX close 的一部分。

建议保留三个显式控制点：

| 控制点 | 语义 |
| --- | --- |
| `drain` | 等待本地后台队列处理到指定 checkpoint 或当前队列为空 |
| `fence` | 创建一个可等待的后台进度边界，返回 fence id |
| `commit_complete` | 查询或等待某个 fence/checkpoint 的远端对象存储完成 |

论文和 benchmark 应继续分开报告：

- 前端完成时间：应用 API 返回或 benchmark foreground phase 完成。
- 后端清账时间：local durable replay、checkpoint/manifest、remote closeout 到达指定 fence 的时间。

## 6. API 语义表

| API / 控制点 | 前台返回条件 | Local durable 保证 | Remote commit 保证 |
| --- | --- | --- | --- |
| `write` | 字节进入 POSIX-visible FileState，dirty state 被有界记录 | 不保证 | 不保证 |
| `read` | 从当前 visible FileState 或已发布 checkpoint 返回一致字节 | 不改变 | 不保证 |
| `lseek` | fd cursor 更新成功 | 不改变 | 不保证 |
| `fsync` | 覆盖范围对应 WAL commit 已 `fdatasync()` | 保证恢复到该 fsync 边界 | 不保证 |
| `fdatasync` | 数据及读取必要元数据对应 WAL commit 已 `fdatasync()` | 保证恢复到该 fdatasync 边界 | 不保证 |
| `close` | fd 释放；必要 close event 被有界接受；此前错误可返回 | 不新增强制保证，除非应用先 `fsync` | 不保证 |
| `drain` | 本地后台队列到达目标边界 | 可观察 | 可按参数选择是否等待 |
| `fence` | 创建后台进度边界 | 可观察 | 可观察 |
| `commit_complete` | 目标 fence/checkpoint 远端完成 | 已由 local durable 支撑 | 保证 |

这个表是论文和测试应共同使用的契约。若实现暂时比表中更强，例如 close 仍等待 worker ACK，论文中也不应把它描述成目标语义，而应列为待迁移实现差距。

## 7. 数据流

### 7.1 `write`

1. shim 校验 fd、session、path intercept。
2. 通过 bounded reservation 检查 SHM page pool 和 dirty accounting。
3. 获取 per-file write lock。
4. 写入 SHM page 或 page backing。
5. 更新 file size、dirty range、write epoch。
6. 若文件还没有 pending dirty notification，投递或设置一个合并标志。
7. 返回应用。

关键点：前台只做合并标志或轻量 notification，不为每个 64 KiB 行写强制产生 manifest publish 工作。

### 7.2 `fsync` / `fdatasync`

1. 获取目标 file id 的 dirty epoch snapshot。
2. 将 snapshot 转换为 WAL batch。
3. 追加 payload 和 metadata records。
4. 写 `COMMIT_TX`。
5. `fdatasync(WAL fd)`。
6. 更新 per-file local durable epoch。
7. 唤醒后台 checkpoint worker。
8. 返回应用。

如果 WAL 空间不足，允许在 `fsync` 内等待 WAL checkpoint 释放空间；这是 local durable 资源约束，不是 remote closeout 等待。

### 7.3 `close`

1. 若 fd 无效，返回 `EBADF`。
2. 若该 handle 存在未报告错误，按 POSIX close 风格返回错误。
3. 释放进程内 handle。
4. 对文件级后台 closeout 只做 bounded accept：能入队则入队，队列满则返回可诊断错误或记录延迟错误策略。
5. 不等待 manifest publish，不等待 WAL checkpoint，不等待 remote complete。

若用户希望 close 后崩溃可恢复到最新写入，应用应显式调用 `fsync` 或使用 Tachyon 提供的更强控制点。这比把 close 隐式变重更符合 POSIX 分层。

### 7.4 Recovery

1. 找到最新完整 checkpoint。
2. 打开 WAL。
3. 顺序扫描 records。
4. 忽略 torn tail 和没有 `COMMIT_TX` 的事务。
5. 校验 checksum 和 record count。
6. replay committed `WRITE_RANGE` / `TRUNCATE` 到 recovered FileState。
7. 重建 local durable epoch、file size、extent/checkpoint index。
8. 对已 local durable 但未 remote complete 的 checkpoint 重新入队 remote closeout。

恢复后可见状态必须等价于“最新 checkpoint + 所有 committed WAL records”。未 committed 的 WAL tail 不可见。

## 8. 背压和有界资源

WAL-first 不表示可靠性工作零成本。它只是把成本放在正确的语义边界上。

需要三类背压：

| 资源 | 控制对象 | 前台何时被影响 |
| --- | --- | --- |
| SHM page pool | POSIX-visible dirty/resident pages | `write` 分配或 reservation 失败 |
| WAL capacity | 未 checkpoint 的 committed/uncommitted WAL bytes | `fsync` 需要提交但 WAL 无空间 |
| Remote queue | 未 remote complete 的 checkpoint/extent | `drain/fence/commit_complete` 或极端资源耗尽 |

普通 `write` 的背压不应等待 remote queue 消耗速度；它只应被 SHM/reservation 约束影响。`fsync` 可被 WAL local durable 约束影响。remote queue 只在显式控制点或全局资源危机时影响前台。

## 9. 对 W2 和 F4 的意义

W2 的问题暴露在 barrier 阶段：full Tachyon 的 write 时间并不夸张，但 `fsync`/barrier 时间被 worker local durable + manifest publish 放大。WAL-first 后，W2 的同步边界应主要测到 WAL append + local `fdatasync`，不再测到每轮 manifest visible generation 发布。

F4 的 write p95 则应继续拆成：

$$
L_T(W\mid g)=A(W\mid g)+k_T^T M_T(W\mid g)+R_T(W\mid g)+e_T(W\mid g)
$$

其中 WAL-first 的目标不是让 $R_T=0$，而是让 $R_T$ 只出现在对应语义边界：

- `write` p95 中主要剩 SHM reservation、dirty metadata、锁和内存拷贝。
- `fsync` p95 中出现 WAL local durable 成本。
- `drain/fence/commit_complete` 中出现 checkpoint/manifest/remote closeout 成本。

因此论文中的“前台效率”应避免声称异步可靠性零成本，而应证明成本被移动到了正确的、可观测的控制点。

## 10. 迁移计划

建议按最小可验证阶段迁移。

### Phase 1: 契约和观测冻结

- 固化 API 语义表。
- 增加 close/fsync/drain/fence/commit_complete 的契约测试。
- 在 telemetry 中区分 `foreground_return_time`、`local_wal_commit_time`、`checkpoint_publish_time`、`remote_commit_time`。

### Phase 2: WAL record 和 replay

- 新增 WAL writer/reader。
- 单测 torn tail、checksum failure、missing commit、multi-file replay。
- recovery 从 checkpoint + WAL replay 重建 FileState。

### Phase 3: `fsync` 切到 WAL commit

- `fsync` ACK 只等待 WAL commit durable。
- manifest publish 从 `fsync` ACK 条件中移出。
- W2 重新测 barrier 时间，确认 worker CPU 从同步边界移走。

### Phase 4: close 轻量化

- close 释放 fd。
- closeout event 使用 bounded accept。
- remote closeout 完成由 `commit_complete` 观察。

### Phase 5: checkpoint / manifest 后台化

- worker 批量消费 committed WAL prefix。
- publish manifest/checkpoint。
- 截断 WAL prefix。
- 驱动 remote closeout 和 GC。

### Phase 6: benchmark 和论文产物重绘

- 重新生成所有正式 CSV 和 SVG，保留 LT2 12h 原始结果。
- 图中不显示 run path、编号、`refactored`、初始化排除等实现痕迹。
- W2/F4 分别报告前端完成时间和后端清账时间。

## 11. 验证矩阵

| 维度 | 必要测试 |
| --- | --- |
| POSIX visible | write-read-after-write, seek overwrite, sparse write, truncate, multiple fd cursor |
| fsync durable | fsync 后崩溃恢复、fdatasync file size 边界、WAL torn tail |
| close | close 不等待 remote、close 错误传播、close 后 handle 失效 |
| recovery | checkpoint + WAL replay、uncommitted tail discard、checksum corruption fail-fast |
| remote extension | fence 创建、commit_complete 等待、drain 不污染 write p95 |
| backpressure | SHM full、WAL full、remote queue full 三类压力分别触发正确前台边界 |
| performance | W2 barrier、F4 write p95、k-vector、foreground/backend split telemetry |

## 12. 不变量

1. 应用可见状态由 POSIX-visible FileState 决定，不由 remote completion 决定。
2. 崩溃恢复状态由最新 checkpoint 加 committed WAL records 决定。
3. `fsync` ACK 不能早于 WAL commit durable。
4. manifest publish 不能成为 `write` 或 close 的隐式完成条件。
5. remote complete 只能由 `drain/fence/commit_complete` 或后台 telemetry 观察。
6. 所有队列都必须有界；队列满必须体现为对应语义边界上的等待或错误，而不是无限缓存。
7. benchmark 必须分开统计前端完成时间和后端清账时间。

## 13. 结论

Tachyon 的合理架构不是“把当前 manifest publish 路径继续优化到足够快”，而是把 POSIX 语义边界重新摆正：

- `write` 负责可见性。
- `fsync` / `fdatasync` 负责本地可恢复性。
- checkpoint / manifest 负责后台索引和压缩。
- remote closeout 负责对象存储清账。
- `drain/fence/commit_complete` 负责显式观察远端完成。

这套分层才能同时支撑前台效率、运行兼容性和崩溃可恢复性三条论文主线。
