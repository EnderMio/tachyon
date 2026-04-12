# LT2 产物字典

本文档专门解释 LT2 longtest 相关产物。

它回答四类问题：

- 这个文件是什么。
- 这个文件主要回答什么问题。
- 真出问题时应该先看它，还是把它放到后面看。
- 它和哪些别的文件需要交叉验证。

本文档配套 [LT2_DEBUG_RECORD.md](/home/ender/Workspace/Tachyon/docs/review/LT2_DEBUG_RECORD.md) 使用：

- `LT2_DEBUG_RECORD.md` 负责讲时间线、误判、修复过程。
- 本文档负责讲产物层级、文件用途、字段含义、排查顺序。

## 1. 阅读原则

LT2 产物是分层的，不是一堆平铺文件。

第一层是整轮 run 的汇总目录，例如：

- `.tachyon-validation/longtests/lt2_acceptance_live_r1/`

第二层是单个 profile 的运行目录，例如：

- `.tachyon-validation/longtests/lt2_acceptance_live_r1/runs/lt2_acceptance_live_r1_gt_shm_read50_write50/`

第三层是原始日志、CSV、状态文件。

排查时要记住下面这条信任顺序：

1. 原始日志和原始时间序列优先。
2. 单 profile 摘要次之。
3. 顶层汇总再次之。
4. Markdown 报告最后看。

换句话说：

- `single_session_worker.log`、`single_session_bench.log`、`pool_timeseries.csv`、`mechanism_timeseries.csv` 的权威性高于 `round_summary.log`。
- `round_summary.log`、单 profile `status.env` 的权威性高于顶层 `summary.json`、`report.md`。
- 如果顶层 `decision.out` 和底层原始证据冲突，优先相信底层。

## 2. 目录层级

### 2.1 顶层目录

典型例子：

- `.tachyon-validation/longtests/lt2_acceptance_live_r1/`

这一层主要记录：

- 这整轮 run 的最终结论
- 这整轮 run 的配置快照
- 多 profile 汇总
- 容量、后端、环境相关汇总
- git 快照

### 2.2 单 profile 目录

典型例子：

- `.tachyon-validation/longtests/lt2_acceptance_live_r1/runs/lt2_acceptance_live_r1_gt_shm_read50_write50/`

这一层主要记录：

- 某一个 profile 的真实执行状态
- bench 原始日志
- 后台进程原始日志
- 共享内存采样
- 压力机制采样
- 局部 sidecar 状态
- 局部看门狗状态

### 2.3 目录间关系

顶层文件常常只是把单 profile 目录里的结果重新压缩一遍。

所以排查时最好这样理解：

- 顶层目录回答“系统最后怎么总结这轮 run”
- 单 profile 目录回答“这轮 run 实际发生了什么”

## 3. 顶层产物字典

### 3.1 `decision.out`

它是什么：

- 顶层机器可读结论文件。
- 格式是 `KEY=value`。

它主要回答什么问题：

- 系统把这轮 run 判成了什么。
- 顶层失败原因是什么。
- timeout、压力、容量、后端、清理器等高层状态是什么。

什么时候看：

- 第一眼先看它。

和谁交叉验证：

- `status.env`
- `matrix_summary.tsv`
- 对应 profile 目录里的 `decision.out`
- 原始 CSV 和原始日志

常见字段组：

- verdict 组
  - `recommendation`
  - `status`
  - `failure_stage`
  - `failure_reason`
- timeout 组
  - `shim_sync_wait_timeout_ms`
  - `shim_read_miss_timeout_ms`
  - `shim_wait_timeouts_match`
- 压力组
  - `pressure_liveness_status`
  - `pressure_terminal_outcome`
  - `pressure_gate_throttled_count_max`
  - `pressure_backpressure_enter_throttled_total_max`
  - `pressure_backpressure_exit_throttled_total_max`
  - `pressure_backpressure_wait_timeout_total_max`
- manifest 组
  - `manifest_truth_status`
  - `manifest_truth_summary`
- 后端组
  - `LT2_BACKEND_KIND`
  - `LT2_BACKEND_PROFILE_VERSION`
  - `LT2_BACKEND_PRE_CLEANUP_STATUS`
  - `LT2_BACKEND_POST_CLEANUP_STATUS`
- 运行时容量守卫组
  - `LT2_RUNTIME_GUARD_STATUS`
  - `LT2_RUNTIME_GUARD_TRIPPED`
  - `LT2_RUNTIME_GUARD_THRESHOLD_FREE_BYTES`
  - `LT2_RUNTIME_GUARD_MIN_FREE_BYTES`
- 容量裁决组
  - `LT2_CAPACITY_ADMISSION_OK`
  - `LT2_CAPACITY_RUNTIME_SAFE`
  - `LT2_CAPACITY_COMPARABLE_RUN_OK`
- git 组
  - `LT2_GIT_COMMIT`
  - `LT2_GIT_STATUS_SHORT_NONEMPTY`

补充说明：

- 这个文件里经常同时出现 `LT2_` 大写前缀字段和不带前缀的小写别名。
- 一般可以把它理解成两套同义信息：
  - 大写前缀字段更像环境导出风格
  - 小写字段更像汇总别名

### 3.2 `status.env`

它是什么：

- 顶层执行状态文件。
- 格式同样是 `KEY=value`。

它主要回答什么问题：

- 这轮执行过程有没有真的跑完。
- 路径、日志、产物指针都落在哪里。
- 哪些子模块的报告已经生成。

什么时候看：

- 看完顶层 `decision.out` 立刻看。

和谁交叉验证：

- 顶层 `decision.out`
- `matrix_summary.tsv`
- 单 profile `status.env`

常见字段组：

- 输出路径
  - `LT2_SHIM_WAIT_CONFIG_REPORT`
  - `LT2_CAPACITY_PLAN_REPORT`
  - `LT2_CAPACITY_VERDICT_REPORT`
  - `LT2_RUNTIME_GUARD_REPORT`
- 子模块状态
  - janitor
  - backend cleanup
  - runtime guard
  - capacity

### 3.3 `matrix_summary.tsv`

它是什么：

- 多 profile 汇总表。
- 每个 profile 占一行。

它主要回答什么问题：

- 多条 profile 的结果是否一致。
- 某条 profile 的 bench、读校验、共享内存、压力状态是否互相打架。

什么时候看：

- 顶层 `decision.out` 和 `status.env` 之后马上看。

和谁交叉验证：

- 单 profile `decision.out`
- 单 profile `status.env`
- `round_summary.log`
- `single_session_worker.log`
- `single_session_bench.log`

重点列：

- 路径列
  - `run_dir`
  - `decision_file`
  - `tail_latency_timeseries`
  - `pool_timeseries`
  - `mechanism_timeseries`
  - `status_file`
- 执行结果列
  - `run_rc`
  - `recommendation`
  - `decision_present`
  - `decision_evidence_status`
- bench 列
  - `bench_seq_read_ops_total`
  - `bench_rand_read_ops_total`
  - `bench_hot_write_ops_total`
  - `bench_cold_write_ops_total`
  - `bench_correctness_summary`
- 压力列
  - `mechanism_last_gate_state`
  - `mechanism_backpressure_enter_throttled_total_max`
  - `mechanism_backpressure_exit_throttled_total_max`
  - `mechanism_backpressure_wait_timeout_total_max`
- provenance 列
  - `original_failure_class`
  - `original_failure_stage`
  - `original_failure_rc`
  - `original_failure_source`

### 3.4 `matrix_summary.json`

它是什么：

- `matrix_summary.tsv` 的 JSON 版本。

它主要回答什么问题：

- 给脚本和程序读取。

什么时候看：

- 人工排查时通常放在 TSV 之后。

和谁交叉验证：

- `matrix_summary.tsv`

### 3.5 `summary.json`

它是什么：

- 顶层结构化摘要。

它主要回答什么问题：

- 用一个 JSON 看完整轮 run 的总体画像。

什么时候看：

- 适合快速浏览，不适合做争议裁决。

和谁交叉验证：

- 顶层 `decision.out`
- `matrix_summary.tsv`
- 单 profile 原始文件

风险点：

- 这里的内容已经经过额外汇总。
- `profile_count` 把 `runs/latest` 误算进去的 bug 就发生在这一层。

### 3.6 `stability_summary.csv`

它是什么：

- 整轮 run 的稳定性压缩表。

它主要回答什么问题：

- 哪条 profile 更早出现共享内存异常。
- 哪条 profile 卡在 `THROTTLED`。
- 哪条 profile 队列峰值更高。

什么时候看：

- 需要横向比较多条 profile 的稳定性时看。

和谁交叉验证：

- `matrix_summary.tsv`
- `pool_timeseries.csv`
- `mechanism_timeseries.csv`

### 3.7 `report.md`

它是什么：

- 给人看的 Markdown 报告。

它主要回答什么问题：

- 让人快速浏览整体结果。

什么时候看：

- 放在最后看。

和谁交叉验证：

- `summary.json`
- 顶层 `decision.out`

### 3.8 `manifest.json`

它是什么：

- 这轮 run 的上下文快照。

它主要回答什么问题：

- 这轮结果对应什么 backend、什么 capacity model、什么 git 状态、什么输出目录。

什么时候看：

- 做审计、做复现、做横向比较时看。

和谁交叉验证：

- `decision.out`
- `git_commit.txt`
- `git_status_short.txt`

### 3.9 `trace.log`

它是什么：

- wrapper 层事件流水。

它主要回答什么问题：

- 哪些 sidecar 起了。
- 文件按什么顺序落盘。
- 某个阶段有没有卡住。

什么时候看：

- 怀疑 wrapper 顺序有问题时看。

和谁交叉验证：

- `matrix_runner.stdout.log`
- 单 profile `status.env`
- `watchdog.log`

### 3.10 `matrix_runner.stdout.log` / `matrix_runner.stderr.log`

它是什么：

- 矩阵执行脚本自己的标准输出和标准错误。

它主要回答什么问题：

- shell wrapper 自己有没有出错。
- 标准输出重定向有没有正常工作。

什么时候看：

- 怀疑脚本层故障时看。

和谁交叉验证：

- `trace.log`
- 单 profile `stdout.log`
- 单 profile `stderr.log`

### 3.11 `system_timeseries.csv`

它是什么：

- 宿主机外部状态采样。

它主要回答什么问题：

- 问题发生时，宿主机层面同步出现了什么变化。

什么时候看：

- 怀疑外部环境或系统资源参与了问题时看。

和谁交叉验证：

- `pool_timeseries.csv`
- `mechanism_timeseries.csv`
- `runtime_capacity_guard.json`

常见列：

- `sample_epoch`
- `sample_utc`
- `run_dir`
- `worker_pid`
- `worker_alive`
- `worker_rss_kib`
- `worker_fd_count`

## 4. 单 profile 目录产物字典

### 4.1 `runs/<profile>/decision.out`

它是什么：

- 单个 profile 的判定文件。

它主要回答什么问题：

- 这条 profile 自己被判成什么。

什么时候看：

- 顶层结论和底层原始证据打架时，第一个就该看它。

和谁交叉验证：

- 顶层 `decision.out`
- `round_summary.log`
- `status.env`

### 4.2 `runs/<profile>/status.env`

它是什么：

- 单个 profile 的执行状态文件。

它主要回答什么问题：

- 这条 profile 有没有真的开始、跑了几轮、最后停在哪个 case。

什么时候看：

- 怀疑某条 profile 根本没跑完时看。

和谁交叉验证：

- `decision.out`
- `single_session_bench.log`
- `round_1_single_session_health.log`

常见字段：

- `ROUND`
- `PASS_ROUNDS`
- `FAIL_ROUNDS`
- `CASE_FAILURES`
- `LAST_CASE`
- `LAST_RC`
- `LAST_LOG`
- `STDOUT_LOG`
- `STDERR_LOG`
- `TRACE_LOG`
- `HEARTBEAT_LOG`
- `FAULT_INJECTION_STATUS_FILE`
- `RUNTIME_GUARD_FILE`

### 4.3 `pool_timeseries.csv`

它是什么：

- 共享内存池状态的原始时间序列。

它主要回答什么问题：

- 共享内存池有没有进入高压区。
- 最后池子是正常、异常还是损坏。

什么时候看：

- 怀疑共享内存异常时看。

和谁交叉验证：

- `derived_stability_timeseries.csv`
- `round_summary.log`
- `mechanism_timeseries.csv`

关键列：

- `sample_epoch` / `sample_utc`
  - 采样时间。
- `sample_rc`
  - 这次采样本身是否成功。
- `shm_name`
  - 当前共享内存对象名。
- `state` / `state_code`
  - 池子状态，常见值如 `READY`、`CORRUPTED`。
- `ring_has_data`
  - ring buffer 是否有数据。
- `total_pages`
  - 总页数。
- `used_pages` / `free_pages`
  - 已使用页数和空闲页数。
- `dirty_pages`
  - 脏页数。
- `pinned_pages`
  - 被固定页数。
- `dirty_orphan_files`
  - 残留脏 orphan 文件数。
- `backpressure_gate_state`
  - 采样点上 gate 是 `DISABLED`、`OPEN` 还是 `THROTTLED`。
- `backpressure_high_pages` / `backpressure_low_pages`
  - 高低水位。
- `sample_error`
  - 采样错误标记。
- `abnormal_state`
  - 是否命中异常状态。
- `anomaly`
  - 异常文字标签。

### 4.4 `mechanism_timeseries.csv`

它是什么：

- 后台机制运行状态的原始时间序列。

它主要回答什么问题：

- 系统是否真的受到 `>SHM` 压力。
- 背压进入/退出是否成对。
- 有没有 wait timeout。
- 队列和 read miss 是怎么增长的。

什么时候看：

- 怀疑压力判定有误时看。

和谁交叉验证：

- `single_session_worker.log`
- `round_summary.log`
- `pool_timeseries.csv`

关键列：

- `round`
  - 第几轮。
- `sample_epoch` / `sample_utc`
  - 采样时间。
- `source`
  - 采样来源，常见值如 `runtime_guard_worker_log`、`single_session_worker_log`。
- `event_read_miss_total`
  - 累计 read miss 数。
- `range_get_requests`
  - 累计 range GET 请求数。
- `range_get_bytes`
  - 累计 range GET 字节数。
- `range_get_avg_bytes`
  - 平均每次 range GET 字节数。
- `mpu_queue_depth_samples`
  - 队列深度采样数。
- `mpu_queue_depth_sum`
  - 队列深度累计和。
- `mpu_queue_depth_peak`
  - 队列深度峰值。
- `backpressure_gate_state`
  - 当前采样点 gate 状态。
- `file_dirty_pages` / `file_pinned_pages`
  - 文件层面的脏页/固定页数。
- `mpu_queue_pending` / `mpu_queue_inflight`
  - 当前 pending / inflight。
- `mpu_queue_pending_peak` / `mpu_queue_inflight_peak`
  - 峰值。
- `mpu_queue_depth_nonzero_samples`
  - 队列非 0 的采样次数。
- `mpu_queue_depth_ge_2_samples`
  - 队列深度大于等于 2 的采样次数。
- `mpu_queue_depth_ge_4_samples`
  - 队列深度大于等于 4 的采样次数。
- `backpressure_notify_open_total`
  - 发出 `notify_open` 的累计次数。
- `backpressure_enter_throttled_total`
  - 进入 `THROTTLED` 的累计次数。
- `backpressure_exit_throttled_total`
  - 退出 `THROTTLED` 的累计次数。
- `backpressure_wait_wakeup_total`
  - 被唤醒次数。
- `backpressure_wait_timeout_total`
  - wait timeout 次数。
- `event_write_total`
  - 写事件总数。
- `event_fsync_total`
  - fsync 事件总数。
- `event_close_total`
  - close 事件总数。
- `upload_part_requests`
  - multipart part 请求数。
- `write_amplification`
  - file-scope 写放大，也就是 `upload_bytes / logical_file_bytes`。
- `reason_tag`
  - 这一条机制样本对应的触发原因，常见值如 `EMERGENCY_FINALIZE`、`FSYNC`、`FILE_CLOSE`、`AGGREGATED_NONTERMINAL`。
- `dirty_write_amplification`
  - dirty-scope 写放大，也就是 `upload_bytes / logical_dirty_bytes`。
- `emergency_finalize_total`
  - 紧急 finalize 次数。
- `read_miss_pool_pending` / `read_miss_pool_inflight`
  - read miss 相关池子当前 pending / inflight。
- `dispatcher_fsync_wait_pending_ms_max`
  - fsync 等待时间峰值。
- `dispatcher_fsync_total_ms_max`
  - fsync 总耗时峰值。
- `dispatcher_file_close_wait_pending_ms_max`
  - close wait pending 峰值。
- `dispatcher_file_close_total_ms_max`
  - close 总耗时峰值。
- `dispatcher_eviction_pressure_ms_max`
  - eviction pressure 峰值。

补充理解：

- `write_amplification` 和 `dirty_write_amplification` 不是同一个口径。
- `write_amplification` 用来看 run 级、file-scope 的稳定成本。
- `dirty_write_amplification` 用来看某一次 finalize / fsync 面对“当前剩余脏区”时的局部成本。
- 终态 `FSYNC` 样本可能出现很高的 `dirty_write_amplification`，因为这时分母只剩最后一小段脏区，但分子仍然是当前 MPU 生命周期累计成功上传字节。
- 如果你看到 `dirty_write_amplification=192` 而 `write_amplification=1.000000`，意思不是 run 级放大到了 `192x`，而是“整文件已经累计上传完，只剩最后 `8 MiB` 脏区在做终态收口”。

### 4.5 `tail_latency_timeseries.csv`

它是什么：

- bench 尾延迟时间序列。

它主要回答什么问题：

- 读、写、fsync 延迟有没有恶化。

什么时候看：

- 怀疑性能劣化时看。

和谁交叉验证：

- `single_session_bench.log`
- `matrix_summary.tsv`

关键列：

- `write_p95_us` / `write_p99_us`
- `read_p95_us` / `read_p99_us`
- `fsync_p95_us` / `fsync_p99_us`

### 4.6 `round_summary.log`

它是什么：

- 单轮 run 的人工可读压缩摘要。

它主要回答什么问题：

- 共享内存、后台机制、bench、读校验这几条线大体上发生了什么。

什么时候看：

- 进入单 profile 目录后优先看。

和谁交叉验证：

- `pool_timeseries.csv`
- `mechanism_timeseries.csv`
- `single_session_bench.log`

### 4.7 `derived_stability_timeseries.csv`

它是什么：

- 从 `pool_timeseries.csv` 派生出来的辅助时间序列。

它主要回答什么问题：

- 异常持续了多久。
- 最老脏页代理年龄怎么变化。

什么时候看：

- 怀疑“异常时间太长”“脏页长期积压”时看。

和谁交叉验证：

- `pool_timeseries.csv`

关键列：

- `state`
- `ring_has_data`
- `used_pages`
- `free_pages`
- `dirty_pages`
- `pinned_pages`
- `backpressure_gate_state`
- `oldest_dirty_age_proxy_sec`

### 4.8 `single_session_worker.log`

它是什么：

- 后台进程原始日志。

它主要回答什么问题：

- 是否发出了 `terminal_open`
- 是否发出了 `notify_open`
- 哪一轮进入了 `THROTTLED`
- 哪一轮由什么原因恢复为 `OPEN`

什么时候看：

- 一旦怀疑 tail 判定有误，立刻看它。

和谁交叉验证：

- `mechanism_timeseries.csv`
- `round_summary.log`

### 4.9 `single_session_bench.log`

它是什么：

- bench 原始日志。

它主要回答什么问题：

- bench 自己是不是超时了。
- 为什么返回码是某个值。
- 读写到底跑了多少。

什么时候看：

- 怀疑 bench 根本没跑起来、或者 case 级失败被吞掉时看。

和谁交叉验证：

- `status.env`
- `matrix_summary.tsv`

### 4.10 `round_1_single_session_health.log`

它是什么：

- 单轮健康检查日志。

它主要回答什么问题：

- 收尾健康检查本身是否通过。

什么时候看：

- `LAST_CASE=single_session_health` 时看。

和谁交叉验证：

- `status.env`
- `matrix_summary.tsv`

### 4.11 `stdout.log` / `stderr.log`

它是什么：

- 单 profile 执行的标准输出和标准错误。

它主要回答什么问题：

- 脚本层、路径层、外部命令层有没有异常。

什么时候看：

- 怀疑 wrapper 或 sidecar 本身出错时看。

和谁交叉验证：

- `trace.log`
- `matrix_runner.stdout.log`
- `matrix_runner.stderr.log`

### 4.12 `heartbeat.log`

它是什么：

- 主流程心跳日志。

它主要回答什么问题：

- 主脚本是否持续存活。

什么时候看：

- 怀疑整轮 run 卡死时看。

和谁交叉验证：

- `watchdog.log`
- `watchdog.status.env`

### 4.13 `watchdog.log`

它是什么：

- 看门狗运行日志。

它主要回答什么问题：

- 看门狗什么时候启动。
- 是谁先退出。
- 有没有因为超时触发处理。

什么时候看：

- 怀疑 run 被看门狗处理过时看。

和谁交叉验证：

- `watchdog.status.env`
- `heartbeat.log`

### 4.14 `watchdog.status.env`

它是什么：

- 看门狗状态文件。

它主要回答什么问题：

- 看门狗当时认为主流程是什么状态。

什么时候看：

- 判断“主流程自己结束”还是“看门狗介入”时看。

和谁交叉验证：

- `watchdog.log`
- `fault_injection.status.env`

关键字段：

- `WATCHDOG_STATE`
- `WATCHDOG_DETAIL`
- `WATCHDOG_HEARTBEAT_AGE_SEC`
- `WATCHDOG_PID_ALIVE`
- `RUNNER_STATE`
- `RUNNER_LAST_EVENT`
- `WORKER_PID`
- `WORKER_PID_ALIVE`
- `FAULT_INJECTION_RESULT`

### 4.15 `watchdog.stdout.log` / `watchdog.stderr.log`

它是什么：

- 看门狗进程自己的标准输出和标准错误。

它主要回答什么问题：

- 看门狗自身有没有启动失败或参数错误。

什么时候看：

- `watchdog.status.env` 信息不足时看。

### 4.16 `fault_injection.status.env`

它是什么：

- 故障注入模块状态文件。

它主要回答什么问题：

- 这轮 run 是否打开了故障注入。

什么时候看：

- 怀疑某轮结果受故障注入影响时看。

### 4.17 `runtime_guard.env`

它是什么：

- 单 profile 运行时守卫状态文件。

它主要回答什么问题：

- sidecar 有没有启动。
- 当前是否触发。
- 最后一次局部采样是什么。

什么时候看：

- 怀疑局部运行时守卫没起、没写、没触发时看。

和谁交叉验证：

- `runtime_guard_timeseries.csv`
- 顶层 `runtime_capacity_guard.json`

关键字段：

- `ENABLED`
- `STATUS`
- `SAMPLE_INTERVAL_SEC`
- `SAMPLE_COUNT`
- `TRIGGERED`
- `LAST_FREE_PAGES`
- `LAST_MPU_QUEUE_PENDING`
- `LAST_WRITE_AMPLIFICATION`
- `LAST_RANGE_GET_REQUESTS_TOTAL`
- `LAST_WORKER_BP_ENTER_TOTAL`
- `LAST_WORKER_BP_TIMEOUT_TOTAL`
- `LAST_BENCH_BP_ENTER_COUNT`
- `REASON`
- `TIMESERIES_FILE`

### 4.18 `runtime_guard_timeseries.csv`

它是什么：

- 单 profile 运行时守卫时间序列。

它主要回答什么问题：

- 守卫是基于哪些局部输入判断的。

什么时候看：

- 想知道“为什么没有触发”或者“为什么在那一刻触发”时看。

和谁交叉验证：

- `runtime_guard.env`
- `pool_timeseries.csv`
- `mechanism_timeseries.csv`

关键列：

- `mechanism_reason_tag`
- `guard_enabled`
- `inputs_ready`
- `free_pages`
- `mpu_queue_pending`
- `write_amplification`
- `dirty_write_amplification`
- `upload_part_requests_delta`
- `emergency_finalize_total_delta`
- `range_get_requests_delta`
- `worker_backpressure_enter_delta`
- `worker_backpressure_timeout_delta`
- `bench_backpressure_enter_delta`
- `bench_backpressure_timeout_delta`
- `abnormal_sample`
- `consecutive_abnormal_samples`
- `triggered`
- `reason`

补充理解：

- `mechanism_reason_tag` 是 runtime guard 当前消费到的机制样本原因。
- 现在 guard 会显式忽略 `FSYNC` 和 `FILE_CLOSE` 这类终态收尾样本，原因会记成 `ignored_mechanism_reason_tag=...`。
- guard 记录 `write_amplification` 只是为了保留现场；真正的压力判据主要看 `dirty_write_amplification` 和队列 / 背压 / finalize delta 的组合。

### 4.19 `sink_preflight.env`

它是什么：

- 输出 sink 预检文件。

它主要回答什么问题：

- `stdout.log`、`stderr.log`、`trace.log` 和矩阵级 sink 目标是不是按预期设置。

什么时候看：

- 怀疑日志写丢或写错地方时看。

### 4.20 `worker.pid`

它是什么：

- 后台进程 pid 文件。

它主要回答什么问题：

- 这轮 run 关联的 worker 进程是谁。

什么时候看：

- 需要把 `watchdog.status.env`、`system_timeseries.csv`、原始系统进程信息对起来时看。

## 5. 容量、后端、环境产物字典

### 5.1 `backend_ready.json`

它是什么：

- 后端预检结果。

它主要回答什么问题：

- 对象存储后端有没有真的就绪。
- bucket、endpoint、容器状态是什么。

关键字段：

- `status`
- `blocked_reason`
- `bucket`
- `endpoint`
- `health_url`
- `container_name`
- `container_reused`
- `container_started`
- `runtime_root`

### 5.2 `backend_s3_cleanup_pre.json` / `backend_s3_cleanup_post.json`

它是什么：

- run 前后对象存储清理报告。

它主要回答什么问题：

- 前置环境是否干净。
- 运行后是否把对象前缀清回去了。

### 5.3 `capacity_plan.json`

它是什么：

- 容量规划结果。

它主要回答什么问题：

- required free 怎么算出来的。
- threshold 怎么算出来的。
- 这次计算绑定了哪些关键参数。

关键字段：

- `selected_target_bytes`
  - 这轮 profile 最终选中的目标 workload 大小。
- `published_budget_bytes`
  - 后端已发布预算。
- `transient_stage_window_bytes`
  - 运行中临时阶段窗口。
- `backend_allocation_quantum_bytes`
  - 后端最小分配粒度。
- `planned_peak_extra_bytes`
  - 计划中的峰值额外占用。
- `host_reserve_bytes`
  - 宿主机保底预留。
- `admission_required_free_bytes`
  - 准入时要求的最少空闲空间。
- `reserve_ratio_pct`
  - 预留比例。
- `host_snapshot`
  - 计算时看的真实宿主机快照。
- `plan_fingerprint`
  - 这次容量模型绑定的关键参数指纹。

### 5.4 `runtime_capacity_guard.json`

它是什么：

- 顶层运行时容量守卫结果。

它主要回答什么问题：

- 整轮 run 执行期间有没有跌破警戒线。

关键字段：

- `status`
- `armed`
- `tripped`
- `threshold_free_bytes`
- `last_free_bytes`
- `min_free_bytes`
- `peak_drop_bytes`
- `aggregate_free_bytes`
- `aggregate_peak_drop_bytes`
- `breach_streak`
- `consecutive_breach_samples`
- `root_reports`
- `artifact_root_reports`
- `artifact_same_fs_growth_bytes`
- `artifact_same_fs_peak_growth_bytes`
- `artifact_adjusted_initial_free_bytes`
- `artifact_adjusted_last_free_bytes`
- `artifact_adjusted_min_free_bytes`
- `artifact_adjusted_peak_drop_bytes`
- `reason`

补充理解：

- `peak_drop_bytes`
  - 原始观测到的 free bytes 最大跌幅。
- `artifact_same_fs_growth_bytes`
  - 当前时刻，和 backend 在同一文件系统上的证据目录一共比起点多长出来多少字节。
- `artifact_adjusted_peak_drop_bytes`
  - 把同盘证据增长扣掉以后，容量裁决应该使用的最大跌幅。
- `artifact_root_reports`
  - 每个 artifact root 的 `st_dev`、是否同盘、初始体积、当前体积、增长体积。

### 5.5 `capacity_runtime.jsonl`

它是什么：

- 顶层运行时容量逐点采样。

它主要回答什么问题：

- 剩余空间什么时候开始掉、掉到什么程度。

关键字段：

- `free_bytes`
- `artifact_same_fs_growth_bytes`
- `artifact_same_fs_peak_growth_bytes`
- `artifact_adjusted_free_bytes`
- `artifact_adjusted_peak_drop_bytes`
- `host_reserve_bytes`
- `breach`
- `breach_streak`
- `bottleneck_volume_dir`
- `bottleneck_free_bytes`
- `bottleneck_threshold_free_bytes`

补充理解：

- 这份逐点采样里，`free_bytes` 是原始宿主机观察值。
- `artifact_adjusted_free_bytes` 是把同盘证据增长加回去以后的修正值。
- 长测目录和 backend volume 在同一文件系统上时，判断 comparable-run 压力要优先看修正值。

### 5.6 `capacity_verdict.json`

它是什么：

- 容量侧最终裁决。

它主要回答什么问题：

- 这轮是不是被容量挡住了。
- 被挡在哪一层。

关键字段：

- `admission_ok`
- `runtime_safe`
- `comparable_run_ok`
- `comparable_run_status`
- `blocking_stage`
- `blocking_reason`
- `raw_metrics_summary`
- `normalized_metrics_summary`

重点看 `normalized_metrics_summary` 里的这些字段：

- `peak_drop_bytes`
  - verdict 实际采用的跌幅。新口径优先取 artifact-adjusted 值。
- `raw_peak_drop_bytes`
  - 原始运行时容量守卫观测到的跌幅。
- `artifact_same_fs_growth_bytes`
  - 这轮 run 自己在同盘证据目录里长出来的体积。
- `free_drop_vs_plan`
  - 实际采用跌幅与 `planned_peak_extra_bytes` 的比值。

### 5.7 `shim_wait_config.env`

它是什么：

- 等待超时配置快照。

它主要回答什么问题：

- `sync wait` 和 `read miss wait` 分别来自哪。
- 两者是否一致。

关键字段：

- `TACHYON_SHIM_SYNC_WAIT_TIMEOUT_MS`
- `TACHYON_SHIM_SYNC_WAIT_TIMEOUT_SOURCE`
- `TACHYON_SHIM_READ_MISS_TIMEOUT_MS`
- `TACHYON_SHIM_READ_MISS_TIMEOUT_SOURCE`
- `TACHYON_SHIM_WAIT_TIMEOUTS_MATCH`
- `TACHYON_SHIM_WAIT_TIMEOUT_WARNING`

### 5.8 `shm_janitor_pre.env` / `shm_janitor_post.env`

它是什么：

- `/dev/shm` 清理器状态文件。

它主要回答什么问题：

- 共享内存残留有没有清理掉。

关键字段：

- `SHM_JANITOR_STATUS`
- `SHM_JANITOR_CANDIDATE_COUNT`
- `SHM_JANITOR_REMOVED_COUNT`
- `SHM_JANITOR_SKIPPED_FRESH_COUNT`
- `SHM_JANITOR_SKIPPED_MISMATCH_COUNT`
- `SHM_JANITOR_SKIPPED_LIVE_OWNER_COUNT`
- `SHM_JANITOR_OWNER_AWARE`
- `SHM_JANITOR_REASON`

### 5.9 `shm_janitor_*.stdout.log` / `shm_janitor_*.stderr.log`

它是什么：

- 清理器标准输出和标准错误。

它主要回答什么问题：

- 清理器到底删了什么。
- 为什么失败。

## 6. 字段解读要点

### 6.1 `recommendation` 和 `status` 的区别

- `recommendation` 更像“结论建议”，常见值如 `PASS`、`FAIL`、`COMPLETED`、`MISSING_DECISION`。
- `status` 更像执行状态，常见值如 `SUCCESS`、`FAILED`。
- 两者应该互相支持；一旦一个说 PASS 一个说 FAILED，就要回到底层文件核对。

### 6.2 `pressure_terminal_outcome` 的意义

- 这是压力路径最终停在什么状态。
- 常见值：
  - `OPEN`
  - `UNBOUNDED`
  - `UNKNOWN`
- 如果这里是 `UNBOUNDED`，要立刻去看：
  - `mechanism_timeseries.csv`
  - `single_session_worker.log`
  - `pressure_liveness_summary`

### 6.3 `decision_present` 和 `decision_evidence_status`

- `decision_present=1` 只说明 decision 文件存在。
- `decision_evidence_status=COMPLETE` 才更接近“证据链齐了”。
- `decision_present=1` 但 evidence 不完整，仍然不能算可信成功。

### 6.4 `original_failure_*`

- 这组字段是 provenance，告诉你最早的失败从哪里冒出来。
- 一旦顶层摘要说 PASS，但 `original_failure_class=CASE_FAIL` 或 `original_failure_rc!=0`，立刻回到底层核对。

### 6.5 `backpressure_enter_throttled_total` 和 `backpressure_exit_throttled_total`

- 两者大体成对，说明系统进入高压后又恢复出来。
- `enter > exit` 且最后状态停在 `THROTTLED`，要高度怀疑：
  - 真有尾部未恢复
  - 或者最后一次采样停早了

### 6.6 `wait_timeout_total`

- 这个值非常敏感。
- 它一旦非 0，通常说明等待路径真超时了，不只是高压。

### 6.7 `min_free_bytes`、`threshold_free_bytes`、`admission_required_free_bytes`

- `admission_required_free_bytes`
  - 开跑前要求的最少空闲空间。
- `threshold_free_bytes`
  - 跑起来以后运行时守卫的警戒线。
- `min_free_bytes`
  - 实际运行期间观察到的最低空闲空间。

判断逻辑：

- `free_before >= admission_required_free_bytes` 才能安全起跑。
- `min_free_bytes >= threshold_free_bytes` 说明运行期间没有触发运行时容量 breach。

### 6.8 `raw_peak_drop_bytes`、`artifact_adjusted_peak_drop_bytes`、`free_drop_vs_plan`

- `raw_peak_drop_bytes`
  - 宿主机从 run 开始到最低点，原始 free bytes 一共掉了多少。
- `artifact_adjusted_peak_drop_bytes`
  - 把和 backend 同盘的证据目录增长扣掉以后，真正归因给 backend/run 压力的跌幅。
- `free_drop_vs_plan`
  - 上面那个“真正用于裁决的跌幅”除以 `planned_peak_extra_bytes` 的结果。

判断逻辑：

- 长测目录和 backend volume 同盘时，先看 `artifact_same_fs_growth_bytes` 有没有很大。
- 如果 `raw_peak_drop_bytes` 很大，但 `artifact_adjusted_peak_drop_bytes` 明显回落，说明原始跌幅里混进了证据文件增长。
- 只有修正后的 `free_drop_vs_plan` 仍然很高，`over_stressed` 结论才站得住。

## 7. 典型排查路径

### 7.1 顶层说 PASS，但你怀疑是假阳性

顺序：

1. 顶层 `decision.out`
2. 顶层 `status.env`
3. `matrix_summary.tsv`
4. 单 profile `status.env`
5. `single_session_bench.log`
6. `pool_timeseries.csv`

重点看：

- bench 计数是不是全 0
- `original_failure_*` 是否已经写出 case fail
- `pool_timeseries.csv` 最后是否已经 `CORRUPTED`

### 7.2 顶层说 `UNBOUNDED`，你怀疑是假阴性

顺序：

1. `matrix_summary.tsv`
2. `mechanism_timeseries.csv`
3. `single_session_worker.log`
4. `round_summary.log`

重点看：

- `enter_throttled_total` 和 `exit_throttled_total` 是否只差最后一跳
- worker log 尾部是否出现 `event=terminal_open`
- worker log 尾部是否出现 `event=notify_open`

### 7.3 怀疑是环境或容量问题

顺序：

1. `capacity_plan.json`
2. `runtime_capacity_guard.json`
3. `capacity_runtime.jsonl`
4. `capacity_verdict.json`
5. `backend_s3_cleanup_pre/post.json`
6. `backend_ready.json`

重点看：

- `blocking_stage`
- `blocking_reason`
- `threshold_free_bytes`
- `min_free_bytes`
- `artifact_same_fs_growth_bytes`
- `artifact_adjusted_peak_drop_bytes`
- `normalized_metrics_summary.free_drop_vs_plan`
- 前后 cleanup 是否都成功

如果顶层 verdict 写的是 `over_stressed`，再多看两步：

1. `runtime_capacity_guard.json` 里同盘 artifact 增长有没有达到 GiB 级
2. `capacity_verdict.json` 里的 `peak_drop_bytes` 用的是原始值还是修正值

### 7.4 怀疑 sidecar、看门狗、输出 sink 自己坏了

顺序：

1. `trace.log`
2. `sink_preflight.env`
3. `runtime_guard.env`
4. `watchdog.log`
5. `watchdog.status.env`
6. `stdout.log` / `stderr.log`
7. `matrix_runner.stdout.log` / `matrix_runner.stderr.log`

## 8. 与实录文档的关系

如果你想知道：

- “哪一轮是误判”
- “哪一次为什么会误判”
- “哪笔提交改变了什么”

去看 [LT2_DEBUG_RECORD.md](/home/ender/Workspace/Tachyon/docs/review/LT2_DEBUG_RECORD.md)。

如果你想知道：

- “这个文件是什么”
- “这个字段是什么意思”
- “这两份文件打架时该信谁”

看本文档。
