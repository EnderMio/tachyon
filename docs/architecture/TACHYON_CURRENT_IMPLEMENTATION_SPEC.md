# TACHYON Current Implementation Spec

更新时间: 2026-03-29

## 1. 目的与范围

- 本文档描述 Tachyon 当前仓库里已经实现的体系结构，主线限定在 `shim -> shared memory -> worker/tools -> object storage`。
- 重点是当前代码、构建入口、验证入口和共享内存契约；未来设计愿景另行讨论，图示清单由 `docs/architecture/TACHYON_SYSTEM_DIAGRAMS.md` 提供补充。
- 讨论范围包括 `src/` 里的产品代码、`tests/` 里的验证面，以及与恢复、CRC、背压、read-miss 相关的活动约束。
- 本文默认运行场景是 Linux 上的 `LD_PRELOAD` 透明拦截，后端对象存储为 S3 兼容接口。

## 2. 系统上下文

Tachyon 是用户态存储 shim，运行在应用与宿主 I/O 栈之间。它拦截被配置前缀覆盖的 POSIX 文件路径，把热路径 I/O 映射到共享内存页池，把慢路径持久化和恢复交给后台执行体；未命中拦截前缀的路径继续走宿主 libc 和 OS。

```mermaid
flowchart LR
    App[Legacy App / CFITSIO / POSIX caller] -->|LD_PRELOAD| Shim[tachyon_shim]
    Shim -->|intercepted path| Shm[POSIX shared memory data plane]
    Shim -->|non-intercept path| Host[host libc / kernel VFS]
    Shm --> Worker[tachyon_worker]
    Worker --> S3[(S3-compatible object store)]
    Recover[tachyon_recover] --> Shm
    Recover --> S3
    CTest[ctest + scripts + benchmarks + formal checker] --> Shim
    CTest --> Worker
    CTest --> Recover
```

## 3. 代码库映射

### 3.1 产品目标映射

- `src/core/` 提供共享内存 ABI、布局、页分配器、ring buffer、CRC 辅助、per-file 锁和背压原语。
- `src/shim/` 提供 `LD_PRELOAD` 拦截层、路径规范化、虚拟 FD 池、前台读写语义和 read-miss 协调。
- `src/worker/` 提供 `tachyon_worker`，消费 ring buffer 事件，负责 immutable extent staging、manifest generation publish/recovery、read-miss 拉取、backend budget ledger 与 replay-safe GC。
- `src/tools/` 提供 `tachyon_recover` 与 `tachyon_crc_tamper` 等运维工具，其中恢复路径负责 orphan 收敛、共享内存 owner 检查和一致性修复辅助。

### 3.2 构建产物映射

- `tachyon_core` 是静态核心库，链接 AWS S3 依赖和共享内存相关核心实现。
- `tachyon_shim` 是 `SHARED` 库，对应 `LD_PRELOAD` 入口。
- `tachyon_worker` 是后台可执行程序；manifest publish、journal recovery、budget ledger 与 GC 组成当前对象存储数据面，`active_mpu_policy.cpp` 只保留兼容/守卫用途，不是 visibility authority。
- `tachyon_recover`、`tachyon_crc_tamper` 是运维与诊断工具，位于 steady-state I/O 热路径之外。

### 3.3 验证树映射

- `tests/CMakeLists.txt` 把验证面拆成 `GoogleTest` 单元测试、standalone 白盒测试、integration demo、benchmarks 和可选 S3 集成门。
- `tests/scripts/` 承载脚本编排与历史回归入口，根约定要求输出 `decision.out`、`status.env` 和 `__KEY=` marker 这类 machine-readable 产物。
- `tests/benchmarks/` 是性能 harness，不只跑可执行程序，还约束产物根目录和结果字段稳定性。
- `tests/formal/h5i_model_check.py` 是当前形式化检查入口，围绕锁顺序、recover retry 和 CRC 可见性做有界状态探索。

## 4. 核心运行时组件

### 4.1 `tachyon_shim`

- `TachyonShimContext` 以单例方式持有 `SharedMemoryManager`、`FileRegistry`、`PageAllocator` 和 `SuperBlock*`。
- 首个创建共享内存的进程负责调用 `format_shared_memory()`。后续进程只 attach，不重复格式化。
- 路径首先经过包装前缀规整，再用 `intercept_prefix` 判定是否进入 Tachyon 数据面。
- 当前这一步只覆盖前导 `!` 和 `file://localhost/...` 这类包装前缀剥离；它不负责 `..`、symlink、重复斜杠或更广义的 filesystem canonicalization。这一步决定 `access/stat/open/read` 看到的是同一条逻辑路径还是宿主路径。
- 虚拟 FD 命名空间从 `10000` 开始，避免与宿主 FD 冲突。句柄本体是 `TachyonHandle`，绑定 `FileMeta*`、游标和 `session_id`。
- per-file 锁 owner id 由 `session_id ^ kShimPerFileOwnerTag` 构成，shim 和 recover 用不同 owner tag 域隔离锁所有权语义。
- shim 还维护一份进程内 tombstone 路径集合，用来表达已删除路径的瞬时可见性，避免仅靠共享内存元数据回收就丢失删除语义。
- shim 层显式区分前台语义与异常防火墙，捕获异常后统一映射为 `errno=EIO`。

### 4.2 `tachyon_core`

- `SharedMemoryManager` 封装 `shm_open`、`ftruncate`、`mmap` 和位置无关 offset 访问。
- `FileRegistry` 提供 `find()` 与 `create_or_get()`。前者用于严格只读探测，后者承担槽位分配和元数据初始化。
- `FileRegistry` 的文件槽位分配基于 `file_free_head` 空闲链表，`create_or_get()` 走 O(1) 头弹，`release_file()` 走 O(1) 头插，并在回收时清零文件名、同步序列和 CRC 元数据。
- `PageAllocator` 以 offset 管理页描述符和数据区，支持单页分配、单页回收和整链回收。
- `SharedRingBuffer<4096>` 是多生产者、单消费者事件队列，活动事件类型为 `WRITE_PAGE`、`READ_MISS`、`FSYNC`、`FILE_CLOSE`。
- `PerFileRWLockTable` 提供 per-file 读写锁和 lease 语义，当前实现允许锁关闭，关闭时 guard 仍返回成功但不执行实际互斥。
- `file_crc32` 辅助层定义 `reset`、`invalidate`、`publish`、`load` 与基于页快照的 CRC 计算入口。
- `backpressure.hpp` 只提供水位快照、门状态读写和 futex 或 `atomic::notify_all` 唤醒原语，不直接改写写路径语义。

### 4.3 `tachyon_worker`

- `tachyon_worker` 是 ring buffer 的单消费者，也是对象存储交互主入口。
- 它链接 AWS SDK，并显式维护上传重试、后台 flush 线程池、multipart part size、并行度和 S3 client 连接数等运行参数。
- 当前 LT2 运行时以 manifest generation 为唯一可见性 authority。worker 先把写入内容 materialize 成 `ImmutableExtentCatalog` 中的 staged extent，再由 `ManifestPublicationState` 生成新的 visible head，并把发布结果 durable 到 manifest journal。
- `ManifestVisibleHead` 携带 `generation`、`file_size`、visible extents、`persisted_base_visible` 与 retired extent 集。shim 与 worker 的读写协调只消费这份 manifest truth，不再以 `base_object_ready`、`committed_parts[]` 或 resident-page 启发式决定可见性。
- `resolve_read_segments_for_visible_manifest(...)` 负责把逻辑读请求切分为 manifest extent 段和可选 `PERSISTED_BASE` 段。若 visible head 没有覆盖完整区间且 `persisted_base_visible=false`，读取必须 fail-fast，而不是回落到旧的 dual-truth 推断。
- `BackendBudgetLedger` 是 worker-native 的容量 authority。它显式跟踪 `staged`、`visible`、`retired`、`orphan` 四类字节，并在 publish 前后执行 admission、commit、abort 与 reclaim。
- replay-safe GC 通过 durable retired-orphan 队列和 reader pin accounting 推进。reader pin 只阻止仍被旧 generation 引用的 extent 提前回收，不改变哪一代对前台可见。
- LT2 当前还把 `PressureAuthorityState` 作为独立于 manifest-visible truth 的 control-plane authority。它只回答 `THROTTLED` episode 如何收敛，字段由 worker 单写，记录 owner、lease deadline、terminal outcome、`original_failure_*` provenance 和当前 episode id；shim 只消费，不写 terminal state。
- 这里要显式区分两类 authority。manifest-visible authority 回答“什么内容对 reader 可见”，pressure authority 回答“当前 `THROTTLED` 是否还能通过 `RECLAIM` 或 `FINALIZE` 走向有界 terminal outcome”。前者决定读可见性，后者决定压力下的进展与失败分类。
- `reclaimability` 也与 visibility 分离。worker 会跟踪 reader-visible extents、active MPU non-visible extents、reclaimable uploaded-clean residency 和 reclaim-blocked residency，但这些字段都不能反向成为 `ManifestVisibleHead` 的第二真相源。
- active MPU parts 在 `CompleteMultipartUpload` 之前仍然不是 reader-visible object state。pressure rescue 可以利用 reclaimability metadata 判断页或 extent 是否可回收、是否必须 finalize、或是否只能显式失败，但不能把 active MPU 中间态提前暴露给读路径。

### 4.4 `tachyon_recover` 与工具面

- `tachyon_recover` 负责共享内存 owner 消亡后的 orphan 收敛和一致性检查，作为独立恢复工具运行。
- 它读取 `owner_pid`、`owner_start_time_ticks`、`owner_heartbeat_ns`，结合 `/proc/<pid>/stat` 和 `kill(pid, 0)` 判断 owner 状态。
- recover 路径有独立的 commit retry 参数和 backoff，且 retry 只服务恢复提交，不回写正常前台 I/O 语义。
- `tachyon_crc_tamper` 等工具用于验证和诊断，服务于运维与测试入口。

## 5. 共享内存与元数据契约

### 5.1 ABI 骨架

- `layout.hpp` 是共享内存 ABI 文件，`SuperBlock`、`FileMeta`、`Page` 和 `PerFileRWLock` 的字段顺序、原子类型、对齐和大小都属于兼容性边界。
- 共享内存状态机当前包含 `UNKNOWN`、`FORMATTING`、`SYNCING`、`READY`、`DRAINING`、`CORRUPTED`。其中 `UNKNOWN=0` 用于非法或未初始化态，shim 和工具侧都依赖这组状态做行为分流。
- 位置无关访问通过 offset 完成。`SharedMemoryManager::get_ptr()` 负责 offset 到地址的解析，跨进程协同不依赖原始指针共享。
- `allocator_lock` 是全局元数据大锁。根据活动约束，不能持有它再等待 per-file 锁，也不能在它的临界区执行网络或其他阻塞操作。

### 5.2 `SuperBlock`

- `SuperBlock` 记录 `magic`、`version`、`page_size`、`pool_size`、`total_pages`、`used_pages`、文件元数据区域偏移和 ring buffer。
- 它还携带 `last_error`、`session_id`、per-file 锁表容量、背压门控元数据和共享内存 owner 元数据。
- 背压字段 `backpressure_high_watermark_pages`、`backpressure_low_watermark_pages`、`backpressure_gate_state`、`backpressure_wakeup_seq` 当前承担稳定观测面和门控元数据角色。
- owner 元数据由 `owner_pid`、`owner_start_time_ticks`、`owner_heartbeat_ns` 组成，worker 与 recover 都依赖这组三元组判断“当前 owner 是否仍然可信”。

### 5.3 `FileMeta`

- `FileMeta` 是文件级稳定元数据槽位，核心字段包括 `id`、页链首尾 offset、`file_size`、`filename[256]` 和 `is_valid`。
- 当前实现已把以下控制信息并入 `FileMeta`，`sync_request_seq`、`sync_ack_seq`、`sync_ack_errno`、`sync_requested_generation`、`sync_acked_generation`、SPEAR 线性步长预测字段、CRC32 值、CRC 对应文件长度和 CRC 状态。
- `FileRegistry::create_or_get()` 会显式初始化这些字段。`release_file()` 会清零敏感字段、重置 CRC，并把槽位头插回 free list。

### 5.6 Manifest authority 契约

- 当前 LT2 cutover 后，manifest journal 是可恢复的 durable authority，`ManifestPublicationState` 是运行时 publish surface，`ManifestVisibleHead` 是 shim/read path 消费的唯一可见视图。
- 每个 `meta_offset` 都有独立的 visible head、published generation 序列和 retired extent 集。恢复时必须按 `meta_offset` 重建 `visible_heads_by_meta_offset`，不能把多个文件折叠成单一 head。
- `ManifestPublishedGenerationRecord` 把 `persisted_base_visible`、visible extent ids、retired extent ids 作为 durable payload。EOF torn tail 可以忽略，但完整 framing 下的 magic、version、size、checksum、type 破坏都必须把恢复结果标记为 corruption 并阻止 READY。
- immutable extent 一旦 staged 完成，上传请求体就不再依赖 live SHM page residency。runtime 可以在 publish/GC 维度管理 extent 生命周期，而不是把前台页当作长期 authority。

### 5.4 `Page`

- `Page` 描述符固定为一个 cache-line，字段包括 `next_offset`、`data_offset`、`data_len`、`write_epoch`、`committed_epoch`、`state`、`pin_count` 和 `file_offset`。
- `PageState` 当前只定义 `FREE`、`ALLOCATED`、`FETCHING`、`READY`。没有额外的“已上传但不可读”中间态。
- 脏页判定依赖 `write_epoch != committed_epoch`，回收安全依赖 `pin_count == 0`。

### 5.5 CRC 与可见性

- 文件级 CRC 元数据只有 `UNKNOWN` 和 `VALID` 两态，默认空文件 CRC 为 `0`。
- 前台写入和恢复路径依赖“先失效，后发布”这一顺序。`invalidate_file_crc32_metadata()` 先把状态降为 `UNKNOWN`，成功计算后再通过 `publish_file_crc32_metadata()` 发布值和对应文件长度。
- `compute_file_crc32_snapshot()` 基于页链快照按 `file_offset` 排序计算，洞洞按零填充。快照不完整时显式返回 incomplete，并保留“不完整快照”语义。

## 6. 运行时数据路径

### 6.1 写入与同步主路径

前台写入首先落到共享内存，再通过 ring buffer 异步通知 worker。同步屏障不要求每次写入都立刻访问对象存储，但要求前台和后台对同一文件的 barrier 序列有单调可诊断的握手。

```mermaid
flowchart LR
    A[App write fsync fclose] --> B[tachyon_shim]
    B --> C[canonical path + virtual FD]
    C --> D[FileRegistry create_or_get]
    D --> E[PageAllocator allocate page]
    E --> F[update Page + FileMeta]
    F --> G[invalidate file CRC metadata]
    G --> H[ring_buffer push WRITE_PAGE or FSYNC or FILE_CLOSE]
    H --> I[tachyon_worker pop event]
    I --> J[stage immutable extents + publish manifest generation]
    J --> K[PutObject or Multipart Upload]
    K --> L[update ack seq or generation / CRC publish / budget ledger]
    L --> M[(S3-compatible object store)]
```

主约束如下。

- 前台写路径优先写共享内存页和文件元数据，不直接把网络调用塞进热路径。
- worker 在消费写路径事件后，先把要发布的范围固定成 immutable extents，再通过 `ManifestPublicationState::publish(...)` 生成新的 visible generation，并把结果 durable 到 manifest journal。
- `FSYNC` 和 `FILE_CLOSE` 事件是 ring buffer 上的显式同步屏障请求。
- `sync_request_seq` / `sync_ack_seq` 仍提供文件级 barrier ACK 契约，而 `sync_requested_generation` / `sync_acked_generation` 负责把 ACK 显式绑定到 worker 写入的 authoritative generation，避免 shim 自行合成可见性状态。
- shim 侧的 `shim_queue_sync_request_serialized()` 会先等待“没有更早的 fsync in flight”，再拿 per-file write guard，随后递增 `sync_request_seq`，把 `(meta_offset, req_seq)` 压入 ring buffer。
- worker 侧的 barrier 完成逻辑会在 `ack_seq >= req_seq` 的同时写入 `sync_acked_generation` 与 `sync_ack_errno`；shim 侧随后用 `shim_wait_fsync_ack()` 轮询 ACK，期间还会检测共享内存连接重置并把异常映射为 `ECONNRESET` 或 `ETIMEDOUT`。
- 发生异常时要 fail-fast 暴露错误，不允许静默掩盖共享内存损坏或队列协议破坏。

```mermaid
sequenceDiagram
    participant App
    participant Shim as tachyon_shim
    participant Meta as FileMeta
    participant RB as SharedRingBuffer
    participant Worker as tachyon_worker

    App->>Shim: fsync()/fclose()
    Shim->>Shim: shim_wait_no_fsync_inflight()
    Shim->>Meta: sync_request_seq += 1
    Shim->>RB: push(FSYNC or FILE_CLOSE, meta_offset, req_seq)
    Worker->>RB: pop(event)
    Worker->>Worker: flush/upload/reconcile
    Worker->>Meta: CAS sync_ack_seq=req_seq
    Worker->>Meta: sync_ack_errno=ack_errno
    Shim->>Meta: poll sync_ack_seq / sync_ack_errno
    Meta-->>Shim: ack_seq >= req_seq
    Shim-->>App: return success or errno
```

### 6.2 read-miss 路径

- 前台只读路径先查询当前 visible manifest generation，并通过 `resolve_read_segments_for_visible_manifest(...)` 计算本次逻辑读取需要的 extent 段、base 段或 fail-fast 结果。
- 对已在 visible head 中声明、但本地页未驻留的 extent，shim 通过 `READ_MISS` 事件把工作下发给 worker。
- 缺页期间页状态进入 `FETCHING`，完成后进入 `READY`。这些状态只描述本地 rehydration 进度，不再决定对象 truth。
- `READ_MISS` 负责按 manifest truth 拉取大小和内容，不负责替代存在性判定，也不能把 manifest 未覆盖的洞区伪装成“未知大小但存在”。

### 6.3 恢复与 orphan 收敛路径

- 恢复入口与 steady-state worker 分离，由 `tachyon_recover` 在共享内存 owner 异常终止后执行。
- recover 首先判断共享内存 owner 是 `alive`、`dead`、`reused_pid` 还是 `unknown`，再决定是否进入接管或保守退出。
- manifest recovery 会从 durable journal 重建每个 `meta_offset` 的 visible head、`persisted_base_visible`、retired extent 集和最近已发布 generation；EOF torn tail 允许忽略，但完整记录损坏必须中止 READY。
- budget/GC 恢复会基于 durable manifest 与 GC pending 状态重建 `BackendBudgetLedger` 的 `visible`、`retired`、`orphan` totals，再继续 incremental reclaim，避免 publish 已提交但回收队列未落盘时永久泄漏预算。
- 恢复过程复用 per-file 锁、CRC 元数据和对象存储对比，但不重写前台 POSIX 语义。
- 恢复提交允许有限 retry，且 formal spec 明确要求 retry 只在 `ETIMEDOUT` 分支生效。
- 当前 recover 常量把 owner takeover 阈值固定在 `5s`，recover-orphans commit retry 默认上限是 `2` 次，基础 backoff 是 `25ms`；这些值共同定义了恢复面当前的保守接管窗口。

## 7. 恢复与验证关系

```mermaid
flowchart TD
    Runtime[Runtime surfaces] --> SHM[shared memory metadata]
    Runtime --> S3[(S3-compatible object store)]
    Recover[tachyon_recover] --> SHM
    Recover --> S3

    subgraph Validation[Validation layers]
        CTest[ctest]
        Scripts[tests/scripts]
        Bench[tests/benchmarks]
        Formal[tests/formal/h5i_model_check.py]
    end

    CTest --> Runtime
    Scripts --> Runtime
    Scripts --> Recover
    Bench --> Runtime
    Formal --> Contract[lock order + retry + CRC visibility contract]
    Contract --> Recover
    Contract --> Runtime
```

该关系图表达当前仓库里的验证分层。

- `ctest` 是统一入口，覆盖 `GoogleTest` 单测、standalone 白盒测试、integration demo、bench 和可选 S3 集成项。
- `tests/scripts/` 覆盖长测、历史 gate、脚本编排和外部环境保护逻辑，并要求产出 machine-readable marker。
- `tests/benchmarks/` 校验的不只是性能数值，也包括 harness 生命周期、artifact 位置和结果字段稳定性。
- `tests/formal/h5i_model_check.py` 把锁顺序、recover retry 和 CRC 可见性压成可重复、确定性的状态空间检查，与运行时测试形成互补。

## 8. 构建与验证面

### 8.1 构建面

- 顶层产品构建依赖 CMake，`src/CMakeLists.txt` 生成 `tachyon_core`、`tachyon_shim`、`tachyon_worker`、`tachyon_recover` 和 `tachyon_crc_tamper`。
- `tachyon_core` 以 `POSITION_INDEPENDENT_CODE` 构建，供共享库、worker 和测试共用。
- 对象存储路径依赖 `aws-cpp-sdk-s3`、`aws-cpp-sdk-transfer` 和 `zstd`。
- 顶层测试在配置期硬依赖 `CFITSIO`，并通过 `FetchContent` 拉取 `googletest`。当前验证入口因此带有明确的构建期依赖。

### 8.2 `ctest` 面

- `unit_tests` 通过 `gtest_discover_tests()` 自动注册。
- standalone 测试通过 `tachyon_add_standalone_test()` 统一挂到 `add_test()`，只要求进程返回码为 `0`。
- 当前显式注册的白盒回归覆盖 layout、allocator、concurrency、`fsync` ACK 串行化、sync barrier recovery、manifest/barrier/budget 边界，以及 `active MPU policy` 兼容守卫（非 authority）和 remote-base fetch guard。
- integration 和 benchmark 可执行程序也挂在同一棵测试树下，说明当前仓库把功能、语义和性能入口放在同一个 CTest 编排层。

### 8.3 脚本与长测面

- `tests/scripts/` 负责 shell 和 Python harness，适合表达需要后台进程、环境守卫和长窗口观测的场景。
- 根协作约定把 `decision.out`、`status.env`、`manifest.json`、`protocol_summary.*` 和 `__KEY=` marker 定义为活动 machine-readable 契约，用于 CI、审计和脚本间传递结果。
- 当前脚本面还保留严格 preflight：`tachyon.env`、`aws`、`timeout`、`pkill`、`tc`、`python3` 和已构建二进制都可能是必需前提。
- 脚本返回码语义也属于契约面：`status.env` 和 `decision.out` 采用 `key=value` env 文件格式，`manifest.json` 承载更丰富的结构化字段，`__KEY=` marker 通过 stdout/stderr 暴露给外层 harness；`RC=77` 用于 skip 或外部环境阻塞分流，`BLOCKED_ENV` 是结果层分类，它们都与普通断言失败分开表达。与此同时，output-root 不能落到 tmpfs、ramfs 或其他 memory-backed 根。
- `run_lt2_w5_longtest.py`、`run_lt2_historical_gate.sh` 与 `run_lt2_acceptance_live.sh` 是当前 review 材料里的高价值回归样本，分别承担 direct runner、short contract gate 和 long-window acceptance live 入口角色。
- 这层脚本面也负责把 `decision.out`、`status.env`、`manifest.json` 与 runner stdout/stderr 组织成可归档证据，供 review 文档和历史 gate 消费。

### 8.4 benchmark 面

- benchmark 既是性能 harness，也是资源生命周期验证面。
- 活动设计约束要求 benchmark artifact 默认落在 `tests/benchmarks/runs/<run_id>`，并保持 CSV、JSON、text summary 字段稳定。
- benchmark runner 若启动 `tachyon_worker`、调用 shim wrapper 或采集 `perf`，setup 和 cleanup 必须对称，避免失败路径遗留后台状态。

### 8.5 formal 面

- `docs/formal/H5I_SPEC.md` 定义了形式化问题域，而当前真实输出契约以 `tests/formal/README.md` 和 `tests/formal/h5i_model_check.py` 为准，范围聚焦 per-file lock 顺序与 ownership、recover retry 行为，以及 CRC invalidate 到 publish 到 visible 顺序。
- 形式化检查的 machine-readable 输出至少包括 `H5I_MODEL_CHECK_PASS`、`H5I_STATE_SPACE_SIZE`、`H5I_STATE_SPACE_MIN_OK`、`H5I_INVARIANTS_CHECKED`、`H5I_TRANSITIONS_DEFINED`、`H5I_TRANSITIONS_COVERED`、`H5I_TRANSITIONS_DEFINED_MIN_OK`、`H5I_TRANSITION_COVERAGE_OK`、`H5I_COUNTEREXAMPLE_COUNT`。
- 这些 marker 的价值是把协议约束固化为稳定接口，并保持 deterministic、grep-friendly、machine-readable。

## 9. 运行与运维假设

- 平台假设是 Linux，且支持 `shm_open`、`mmap`、`LD_PRELOAD`、`/proc` 和 Linux futex 路径。
- 共享内存对象默认跨进程存活，`SharedMemoryManager` 析构不会调用 `shm_unlink`。清理需要显式工具或外部动作。
- 应用必须通过路径前缀命中 Tachyon 拦截面，否则自动回落到宿主 I/O。
- 对象存储配置来自环境，至少包括 endpoint、bucket、access key、secret key 等基本项。
- worker 和 recover 都依赖共享内存布局正确、owner 元数据可信、AWS SDK 可用以及对象存储接口可达。
- 锁超时、背压等待、recover retry 和 CRC 可见性属于运行时诊断面，需要保留原始 `stdout`、`stderr`、return code 和 marker 证据。

## 10. 已知边界与非目标

### 10.1 当前边界

- 当前主骨架是单个共享内存池、单消费者 ring buffer 和单个 `tachyon_worker` 进程模型。
- 背压在当前实现里主要承担观测和门状态表达角色，覆盖面聚焦于受控等待与唤醒契约。
- 前一轮 authoritative-overlay redesign 已经解决 authority correctness，做法是把 reader-visible truth 收敛到 manifest generation，并清退 shipped dual-truth visibility 模型。
- 这条 recurrence path 之所以仍能出现，根因不是 authority correctness 回退，而是 pressure-liveness closure 缺口。`THROTTLED` 可以由 transport/backpressure 观测到，但旧模型没有单一 owner 对 episode 的 terminal outcome 负责，结果是 shim wait timeout 会退化成事实上的终态仲裁。
- 当前 LT2 复杂度主要集中在 manifest publish、read-miss rehydration、budget admission 与 replay-safe GC 的交界处。新的 closure layer 是 worker-owned pressure authority + reclaimability-vs-visibility separation + wrapper failure preservation，它补的是压力控制面收敛，不是再次改写 visible truth。
- 恢复工具建立在 Linux 进程可见性和对象存储对比之上，作用域限定在当前节点的恢复与收敛。

### 10.2 作用域限定

- Tachyon 的产品定位聚焦于科学计算场景下的用户态存储 shim，不扩展为通用数据库、完整分布式文件系统或内核态 VFS 替代品。
- 当前实现采用共享内存前台落地与后台异步持久化分离，前台写入语义围绕 barrier 握手和可诊断一致性展开。
- `READ_MISS` 的职责集中在已确认对象的大小与内容回填；恢复专用原语集中在 recover 路径。
- ABI 稳定性、锁序纪律、CRC 可见性和 fail-fast 语义属于长期硬约束。

## 11. LT2 运行时验收入口

如果目标不是“理解 Tachyon 大体架构”，而是“验证 manifest-authoritative overlay runtime 是否仍然满足 LT2 契约”，当前仓库里最有价值的入口不是泛读所有模块，而是沿着固定 authority、恢复和 oracle 边界收缩搜索面。

### 11.1 首批必看边界

- `tests/scripts/run_lt2_w5_longtest.py`：direct runner，负责定义 LT2 的当前 matrix、artifact 布局、`status.env` / `decision.out` / `report.md` 写法，以及 failure stage 分类。
- `tests/scripts/run_lt2_historical_gate.sh`：short contract gate wrapper，负责把固定 `>SHM mixed50/50` lane 压成一个短窗治理/合同检查，并要求 `manifest_truth_status=ok`。
- `tests/scripts/run_lt2_acceptance_live.sh`：long-window acceptance wrapper，负责把 LT2 主放行门固定为单次 `gt_shm` live run，而不是重复短窗 gate。
- `src/worker/manifest_journal.cpp` / `src/worker/immutable_extent_catalog.cpp`：看 durable publish、recovery、extent staging、reader pin 与 read segment 解析。
- `src/worker/backend_budget_ledger.cpp` / `src/worker/backend_budget_gc.cpp`：看 publish admission、retired/orphan 计量与 replay-safe reclaim。
- `src/shim/shim.cpp`：看 `READ_MISS` 投递、`shim_queue_sync_request_serialized()`、`shim_wait_fsync_ack()` 与 generation-linked barrier ACK 消费。
- `src/core/layout.hpp` / `src/core/file_registry.hpp` / `src/core/backpressure.hpp`：看 `PageState=FETCHING/READY`、`FileMeta` generation/ACK 字段、backpressure gate/wakeup 和 file slot 生命周期。

### 11.2 先读哪些证据文件

- `status.env`：先看 `LT2_STATUS`、`LT2_FAILURE_STAGE`、`LT2_FAILURE_REASON`、runtime guard 状态和 matrix 总览字段。
- `decision.out`：看 recommendation、failure stage、artifact 路径和 guard/cleanup 报告落点。
- `report.md`：看 profile 级总结是否已经把问题压缩为 correctness、read timeout、pressure 或 guard 类故障。
- `matrix_summary.tsv`：看失败是否只集中在 `>SHM+read50_write50`，以及 `read_miss_max`、`range_get_requests_max`、`queue_depth_peak_max`、`mechanism_last_gate_state` 等聚合指标。
- `runs/*/round_1_single_session_bench.log`：看 app 侧失败形态，是 `verify`、`read errno=110`、还是 `wait_page_ready timeout`。
- `runs/*/single_session_worker.log`：看 worker 是否已经完成 `dispatcher_pop -> pool_dequeue -> get_done -> ready`，以及 pressure/finalize 是否持续推进。
- `shim_wait_config.env`、backend cleanup / runtime guard 报告：用于先排除 timeout 配置漂移、容量守卫与环境阻塞。

### 11.3 先做哪种故障分型

- 若 bench 日志是 `phase=steady_state_failed stage=verify` 且出现 `mixed_read_data_mismatch`，优先怀疑 manifest visible head 与 read segment 解析不一致、retired extent 过早回收、或 `persisted_base_visible` 判定漂移。
- 若 bench 日志是 `phase=steady_state_failed stage=read errno=110` 或 `event=timeout phase=wait_page_ready`，优先看 `READ_MISS` 事件是否被 worker 持续消费、页是否卡在 `FETCHING`、以及 queue/backpressure 指标是否显示 liveness 退化。
- 若 worker 反复进入 `THROTTLED`、publish 被 `backend budget exhausted` 拒绝或 GC 长期不前进，优先看 budget ledger totals、retired/orphan pending 队列和 reader pin accounting 是否卡住回收。
- 若 worker 反复进入 `THROTTLED`，还要检查 pressure authority 是否给出有界 terminal outcome。合法终态只有 `OPEN` 或 `EXPLICIT_FAIL`，shim 本地 wait timeout 不再是首要终态解释。
- 若 `status.env` / `decision.out` 直接落到 `BLOCKED_ENV`，先停在 preflight/guard 层，不要直接往 worker 正确性里钻。

### 11.4 最小定位顺序

1. 先从 `status.env` / `decision.out` 把失败分成 `BLOCKED_ENV`、correctness、read timeout、pressure/finalize、还是 harness 级失败。
2. 再确定失败只出现在 direct runner、short contract gate、acceptance live，还是多条入口同时命中。
3. 如果 direct runner 已经能复现，先沿 `run_lt2_w5_longtest.py -> worker log -> manifest journal or budget evidence -> bench log` 这条最短路径排查，不要一开始就扩大到 allocator 或通用 shim 语义。
4. 只有在 direct runner 与 worker 日志无法解释故障时，才回到 `layout.hpp`、`file_registry.hpp`、`backpressure.hpp` 检查共享元数据契约是否被破坏。
5. 每轮排查都保留 `status.env`、`decision.out`、`matrix_summary.tsv`、bench log、worker log 和 guard 报告；这些文件一起才构成可复查的 LT2 证据面。

### 11.5 当前最小判断框架

- LT2 当前不是“谁是 authority”不清的问题，当前 authority 已统一为 manifest generation；剩余验证重点是 publish、rehydration、budget、GC 四者在异常与压力下是否继续保持单调一致。
- 更具体地说，reader-visible authority 已闭合，但 pressure authority 现在是另一条必须单独验收的 runtime 契约。需要同时验证 reclaimability 不会污染 visibility，且每个 `THROTTLED` episode 都会在 worker control plane 下走到 bounded terminal outcome。
- 当前最值得优先验证的 seam 是 `manifest publish / read-miss rehydration / backend budget GC` 三者的交界。
- 在缺少明确证据前，不应把 LT2 失败直接归因到 allocator、通用 backpressure 基础设施或非 LT2 子系统。

### 11.6 Pressure-liveness 验收命令

- 针对 pressure authority closure 的 focused validation，当前计划固定使用以下命令：
- `ctest --test-dir build --output-on-failure -R 'test_pressure_authority_state_machine|test_pressure_reclaim_ledger|test_pressure_authority_integration|test_shim_pressure_outcome|test_active_mpu_policy|test_overlay_read_visibility|test_adaptive_eviction_throttled_clean_reclaim|test_layout|test_manifest_journal_recovery'`
- `python3 tests/scripts/test_run_lt2_w5_longtest.py`
- `python3 tests/scripts/test_run_lt2_w5_capacity_guard.py`
- `bash tests/scripts/run_lt2_historical_gate.sh --output-dir ".tachyon-validation/longtests/lt2_pressure_authority_gate" --run-id-prefix "lt2_pressure_authority_gate" --repeat 1 --profile-target-sec 300`
- `python3 tests/scripts/run_lt2_w5_longtest.py --output-dir ".tachyon-validation/longtests/lt2_gt_shm_pressure_authority_smoke" --run-id "lt2_gt_shm_pressure_authority_smoke" --profile-scope gt_shm --profile-target-sec 300 --mixed-read-pcts 50 --gt-shm-ratio-pct 150 --bp-wait-timeout-ms 30000`
- `bash tests/scripts/run_lt2_acceptance_live.sh --output-dir ".tachyon-validation/longtests/lt2_pressure_authority_acceptance" --run-id "lt2_pressure_authority_acceptance" --profile-target-sec 7200`

## 12. 与图示文档的关系

- `docs/architecture/TACHYON_SYSTEM_DIAGRAMS.md` 保留为图示补充，适合快速查看结构图、类图和共享内存 ER 模型。
- 本文档作为当前实现的主说明，负责把组件职责、契约边界、运行路径和验证面收束到一份可连续阅读的架构 SPEC。
