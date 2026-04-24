# S3 Worker Incremental Split Design

日期: 2026-04-12  
状态: Draft  
范围: `src/worker/s3_worker.cpp` 的近期可落地拆分设计  
非目标: 本文不要求重写 worker 运行时模型，不要求在本轮中引入新的 service architecture，也不要求把 active MPU / manifest / budget / reclaim 的核心语义重新设计一遍。

## 1. 背景

当前 `src/worker/s3_worker.cpp` 约 `9816` 行，已经同时承担以下职责：

- worker 运行时调参与环境解析
- LT2 / H6B2 pressure authority 观测与 terminal outcome 发布
- shared-memory owner heartbeat / snapshot / 观测辅助
- active MPU 生命周期、upload/finalize/reclaim 主逻辑
- adaptive eviction 与 emergency maintenance
- S3 helper、startup sync、read-miss 下载逻辑
- worker `main()` 启动与主事件循环

这带来三个直接问题：

1. 代码阅读门槛过高。外部贡献者需要在单文件内来回切换多个问题域。
2. 改动半径过大。任何局部修改都容易与不相关职责发生文本级冲突。
3. 验证边界不清。很多 helper 目前只能通过大文件上下文来理解，导致重构时不敢动。

仓库已经存在一些天然的邻接模块，例如：

- `src/worker/manifest_journal.*`
- `src/worker/immutable_extent_catalog.*`
- `src/worker/active_mpu_policy.*`

这说明 worker 目录已经接受“按稳定职责切文件”的组织方式。`s3_worker.cpp` 目前更像是调试与实现迭代阶段保留的集中落点，而不是理想的长期形态。

## 2. 目标

本轮拆分的目标只有一个：在尽量不改语义的前提下，把 `s3_worker.cpp` 从“单文件承担几乎全部 worker 逻辑”的状态，收敛成“入口清楚、主题边界清楚、核心高风险逻辑暂时原地保留”的结构。

具体要求：

- 不改变 LT2、read-miss、manifest、budget、GC、pressure authority 的现有运行时语义。
- 不引入新的 authority source，不改变已有 machine-readable artifact 契约。
- 不把本轮变成 `WorkerContext` 重设计或 service 框架重写。
- 优先拆低耦合、高可识别的主题块。
- 最终让 `main()` 所在文件只保留启动、初始化、主循环与高层编排。

## 3. 非目标

以下内容明确不在本轮内：

- 不重写 active MPU / finalize / reclaim 主算法。
- 不重构 manifest publication、budget ledger、GC 的领域模型。
- 不把现有全局状态一次性全部改成依赖注入。
- 不为“文件行数更漂亮”做机械切分。
- 不为了拆分而更改日志 schema、LT2 采样字段或 `status.env` / `decision.out` 契约。

## 4. 设计原则

### 4.1 先按稳定职责边界拆，不先按“代码量平均”拆

如果把一大块高耦合状态机硬切成几份，只会把问题从“大文件”换成“跨文件耦合地狱”。本轮应优先拆：

- 输入输出稳定
- 依赖方向清楚
- 能作为纯 helper / 边缘控制面存在
- 可以先靠声明和少量共享 state 过渡

### 4.2 高风险主逻辑先留在原地

第一轮不碰以下两类高风险主逻辑边界：

- active MPU / upload / finalize / reclaim 主体
- 与 active MPU 强耦合的 scatter-gather upload stream 体系

原因不是它们不该拆，而是它们与 manifest、budget、reclaim、pressure rescue 的语义交叉太深。第一轮先把外围低耦合块剥走，再看核心主体剩余形状。

### 4.3 允许短期保留跨文件共享全局

本轮的目标是结构收敛，不是一次性完成依赖治理。允许短期保留：

- 现有全局 tuning/state
- 少量 `extern` 或 worker-private header 暴露
- 由 `main()` 统一初始化后交给各模块使用

前提是：

- 依赖方向单向；
- 不新增第二套真相源；
- 不扩大当前共享状态的可写范围。

## 5. 候选方案比较

### 方案 A：只拆 `main()` 和配置辅助

做法：

- 把 `main()` 移到 `worker_main.cpp`
- 把环境解析、默认值、打印配置移到 `worker_runtime_tuning.cpp`
- 其余逻辑留在 `s3_worker.cpp`

优点：

- 风险最低
- 最容易快速落地

缺点：

- `s3_worker.cpp` 仍然可能在 `7000+` 行
- 可读性改善有限
- 不能显著降低后续 review 冲突半径

### 方案 B：中等强度的主题拆分

做法：

- 按稳定主题拆 4 到 6 个实现文件
- 高风险 active MPU 主逻辑暂留在 `s3_worker.cpp`
- `main()` 单独收入口文件

优点：

- 近期可落地
- 可读性与协作收益明显
- 语义漂移风险仍可控

缺点：

- 短期会留下少量共享 state 和跨文件 helper
- 第一轮后结构更清楚，但还不是最终形态

### 方案 C：完整 service 化

做法：

- 引入 `WorkerContext`
- 把 worker 改造成多个 service / handler
- 系统性收束全局状态

优点：

- 长期结构最好

缺点：

- 超出“近期可落地”
- 语义漂移风险高
- 验证成本显著上升

### 推荐

采用 **方案 B**。

理由：

- 它能在不重写运行时模型的前提下，把单文件复杂度降到合理水平；
- 它不要求第一轮就进入 active MPU 核心解耦；
- 它给后续真正的大拆分留下明确边界，而不是继续堆在一个文件里。

## 6. 推荐模块边界

### 6.1 `worker_runtime_tuning.{hpp,cpp}`

职责：

- 默认常量
- 环境解析
- tuning 结构体
- 配置打印
- 纯数值 helper

预期迁移内容：

- `WorkerRuntimeSetting`
- `WorkerRuntimeTuning`
- `WorkerCachePolicyReservedTuning`
- `trim_copy`
- `parse_int64_strict`
- `parse_double_strict`
- `resolve_worker_runtime_tuning`
- `resolve_worker_cache_policy_reserved_tuning`
- `print_worker_runtime_setting`
- `print_worker_runtime_tuning`
- `print_worker_cache_policy_reserved_tuning`

不放入的内容：

- 依赖 runtime 主循环状态的逻辑
- 与 active MPU/eviction/read-miss 绑定的行为函数

### 6.2 `shared_memory_owner.{hpp,cpp}`

职责：

- shared-memory owner snapshot
- owner heartbeat
- `/proc` owner state 读取
- per-file lock 观测辅助
- debug order / blocking checks

预期迁移内容：

- `SharedMemoryOwnerSnapshot`
- `read_proc_start_time_ticks`
- `read_shared_memory_owner_snapshot`
- `publish_shared_memory_owner_heartbeat`
- `PerFileLockObsSnapshot`
- `snapshot_per_file_lock_obs`
- `verify_per_file_lock_order`
- `verify_network_call_outside_allocator_lock`

不放入的内容：

- manifest / upload / reclaim 主路径

### 6.3 `pressure_authority.{hpp,cpp}`

职责：

- LT2/H6B2 control-plane pressure authority
- backpressure 观测与 terminal outcome 发布
- mechanism snapshot 的控制面部分

预期迁移内容：

- `BenchQ3BackpressureObserverState`
- `record_bench_q3_event`
- `initialize_bench_q3_backpressure_observer`
- `maybe_begin_pressure_authority_throttled_episode`
- `maybe_publish_pressure_authority_open`
- `observe_bench_q3_backpressure`
- `BenchQ3MechanismSnapshot`
- 与 `pressure_authority_now_ns()`、`format_bench_q3_ratio()` 相关的 helper

保留在 `s3_worker.cpp` 的内容：

- 直接耦合 active MPU snapshot 的部分，如果当前还和上传状态混得太深

### 6.4 `s3_read_miss.{hpp,cpp}`

职责：

- S3 辅助函数
- bucket 检查
- startup sync
- read-miss 下载路径
- shm_only persistence 模式下的 read-miss rollback

预期迁移内容：

- `map_http_code_to_tachyon_error`
- `sync_s3_to_registry`
- read-miss S3 下载处理
- `is_shm_only_persistence_mode`
- `rollback_shm_only_read_miss_page`
- `rollback_fetching_read_miss_page`
- `run_shm_only_event_loop`

不放入的内容：

- active MPU finalize 主路径

### 6.5 `adaptive_eviction.{hpp,cpp}`

职责：

- eviction ratio / batch / interval 配置读取
- emergency state
- emergency maintenance 调度辅助
- low-value eviction 选择逻辑

预期迁移内容：

- `is_low_value_page_for_eviction`
- `worker_eviction_trigger_free_ratio`
- `worker_eviction_target_free_ratio`
- `worker_eviction_batch_pages`
- `worker_emergency_local_durable_stage_max_files_per_pass`
- `worker_eviction_tick_interval`
- `worker_emergency_finalize_min_interval`
- `AdaptiveEvictionEmergencyState`
- `snapshot_adaptive_eviction_state`
- `reset_adaptive_eviction_episode`
- `request_worker_forced_abort`
- 以及主要的 adaptive eviction loop helper

保留在 `s3_worker.cpp` 的内容：

- 如果某些函数直接穿透 active MPU 主体状态太深，可以暂留，等第二轮再收

### 6.6 `worker_main.cpp`

职责：

- SDK 初始化
- config / shared memory 初始化
- runtime tuning 初始化
- 线程和 sidecar 启动
- 主事件循环
- 退出和清理

要求：

- `main()` 文件不再承担大量领域 helper
- 它只做“拼装”和“高层流程”

## 7. 第一轮明确不拆的区域

以下区域继续留在 `s3_worker.cpp`：

- `MPUState`
- upload/finalize/reclaim 主体
- `BackgroundFlushPool`
- scatter-gather stream / upload body 相关类
- 与 manifest publication / budget ledger 深耦合的 active MPU 行为

这样做的结果是：第一轮之后，`s3_worker.cpp` 仍然是 worker 的核心实现文件，但它会更接近“active MPU + flush/finalize/reclaim 主体”，而不是“什么都在里面”。

这正是本轮想要的中间态。

## 8. 依赖方向

目标依赖方向如下：

```text
worker_main
  -> worker_runtime_tuning
  -> shared_memory_owner
  -> pressure_authority
  -> adaptive_eviction
  -> s3_read_miss
  -> s3_worker_core_remaining

s3_read_miss
  -> immutable_extent_catalog / manifest_journal / core

pressure_authority
  -> core / worker private structs

adaptive_eviction
  -> core / worker private structs / active_mpu_policy
```

要求：

- 新文件可以依赖已有 worker 邻接模块；
- 不允许反向让 `manifest_journal.*` 或 `immutable_extent_catalog.*` 依赖这些新拆出来的运行时边缘模块；
- 避免形成新的循环依赖。

## 9. 迁移顺序

建议顺序：

1. `worker_runtime_tuning`
2. `shared_memory_owner`
3. `pressure_authority`
4. `s3_read_miss`
5. `adaptive_eviction`
6. `worker_main.cpp`

理由：

- 先拆低耦合工具块，建立拆分节奏；
- 再拆控制面和 I/O 边缘；
- 最后收入口；
- 把 active MPU 主体留到外围稳定之后再看。

## 10. 每一步的完成标准

每一步都满足以下条件后才进入下一步：

1. 行为不变  
   不新增或删除 machine-readable field，不改变 runtime contract。

2. 编译边界清楚  
   新文件进入 `src/CMakeLists.txt`，旧文件只删除已迁出的实现，不留下重复定义。

3. focused 验证通过  
   至少跑与 worker 直接相关的 focused 套件，而不是只做全量 smoke。

4. diff 可审计  
   每一步只搬一个主题，避免“一次搬半个 worker”。

## 11. 验证策略

本轮拆分属于“结构重组但不改语义”，验证重点是：

- 编译通过
- focused worker/shim tests 通过
- LT2 关键 orchestrator 契约不漂移

建议最小验证集：

- `cmake --build build -j`
- `ctest --test-dir build --output-on-failure -R 'test_manifest_journal_recovery|test_overlay_read_visibility|test_manifest_barrier_ack|test_backend_budget_gc|test_pressure_authority_state_machine|test_pressure_reclaim_ledger|test_pressure_authority_integration|test_shim_pressure_outcome|test_active_mpu_policy|test_shm'`
- `python3 tests/scripts/test_run_lt2_w5_longtest.py`

如某一步只涉及 worker private helper，允许先跑更小的 focused 集合，再在阶段边界补齐。

## 12. 风险

### 12.1 共享全局继续扩散

风险：

- 拆文件后，如果顺手把越来越多全局暴露到 header，会形成新的隐式耦合。

缓解：

- 每个新 header 只暴露本主题真正需要的声明；
- 不把所有 worker internals 都做成 public header。

### 12.2 在结构重组中误改行为

风险：

- 最常见的是挪代码时顺手改初始化顺序、默认值或日志/guard 时机。

缓解：

- 每一步只拆一个主题；
- 不在同一提交中混入“顺手优化”。

### 12.3 `main()` 收口时引入启动顺序回归

风险：

- 入口文件收整通常最容易误动初始化顺序。

缓解：

- 把 `main()` 收口放到最后；
- 在前几步里先保持现有初始化代码原位。

## 13. 预期结果

完成第一轮后，worker 目录结构会从：

```text
active_mpu_policy.*
immutable_extent_catalog.*
manifest_journal.*
s3_worker.cpp
```

变成大致：

```text
active_mpu_policy.*
adaptive_eviction.*
immutable_extent_catalog.*
manifest_journal.*
pressure_authority.*
s3_read_miss.*
shared_memory_owner.*
worker_main.cpp
worker_runtime_tuning.*
s3_worker.cpp
```

其中：

- `worker_main.cpp` 负责入口与编排；
- `s3_worker.cpp` 收缩为核心 active MPU / flush / finalize / reclaim 主体；
- 其他文件承担稳定边缘职责；
- 整个 worker 不再由一个近万行文件作为唯一落点。

## 14. 下一阶段

第一轮拆分完成后，再评估是否进入第二轮：

- 把 active MPU 主体继续拆成 `active_mpu_runtime.*`
- 引入更明确的 worker-private context
- 收紧全局状态暴露面

第二轮的前提是第一轮已经稳定，而不是现在就提前设计到位。
