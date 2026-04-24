# Tachyon 当前背压机制说明

## 范围

本文记录 `.worktrees/local-durable-mainline` 当前实现中的共享内存页池背压逻辑。它描述的是现有代码路径，不是新的设计提案。

背压机制的目标是：当前台继续写入会把共享内存页池耗尽时，先暂停前台写入，让 worker 有机会通过回收、local durable stage、remote finalize 等动作释放页池，然后再唤醒前台。

## 总体结构

当前背压是全局页池级别的门控，不是 per-file、per-thread 或 per-partition 背压。

核心路径分为三层：

1. 共享内存中的全局状态：记录高水位、低水位、gate 状态和唤醒序号。
2. shim 前台写路径：每轮写入前检查 gate，必要时等待。
3. worker 后台压力恢复路径：周期性回收或推进持久化，使页池重新低于低水位，然后唤醒 shim。

## 共享状态

共享状态位于 `src/core/layout.hpp` 和 `src/core/backpressure.hpp`。

`BackpressureGateState` 有三个状态：

- `DISABLED`：背压门禁用，shim 写路径不因 gate 等待。
- `OPEN`：背压启用，但当前允许写入。
- `THROTTLED`：背压启用，前台写入需要等待。

`SuperBlock` 中与背压相关的字段包括：

- `backpressure_high_watermark_pages`：进入限流的已用页高水位。
- `backpressure_low_watermark_pages`：解除限流的已用页低水位。
- `backpressure_gate_state`：当前 gate 状态。
- `backpressure_wakeup_seq`：唤醒等待 shim 的序号。
- `pressure_authority`：worker 向 shim 发布本轮压力处理结果的状态机。

设：

$$
used = used\_pages
$$

$$
free = total\_pages - used\_pages
$$

gate 的基本切换规则是：

$$
OPEN \land used \ge high \Rightarrow THROTTLED
$$

$$
THROTTLED \land used < low \Rightarrow OPEN
$$

等价地，从空闲页角度看：

$$
OPEN \land free \le total - high \Rightarrow THROTTLED
$$

$$
THROTTLED \land free > total - low \Rightarrow OPEN
$$

`high` 和 `low` 之间形成滞回区间，避免 gate 在临界点附近频繁开关。

## 配置解析

shim 侧配置解析位于 `src/shim/shim.cpp`。

主要环境变量：

- `TACHYON_BP_WAIT_TIMEOUT_MS`：前台等待背压解除的超时时间，默认 3000 ms。
- `TACHYON_BP_MODE=auto|off`：背压模式。
- `TACHYON_BP_HIGH_PAGES` 与 `TACHYON_BP_LOW_PAGES`：显式水位，必须同时设置。
- `TACHYON_EVICTION_TARGET_FREE_RATIO_PCT`：worker 目标空闲页比例，默认 35%。

自动配置规则：

- 如果同时设置了 `TACHYON_BP_HIGH_PAGES` 与 `TACHYON_BP_LOW_PAGES`，使用显式水位。
- 如果没有显式水位，且 persistence mode 不是 `shm_only`，自动使用：

$$
high = 0.85 \times total\_pages
$$

$$
low = 0.70 \times total\_pages
$$

- 如果是 `shm_only` 且没有显式水位，auto 模式下 gate 为 `DISABLED`。
- 当前实现中，`TACHYON_BP_MODE=off` 不是完全取消内存保护，而是使用 `mode_off_liveness_floor`，仍设置一个 critical liveness floor。

## shim 前台写路径

普通写入口位于 `src/shim/shim.cpp` 的 `shim_fwrite()`。

每轮写入 page 前，shim 会先调用：

$$
wait\_for\_backpressure\_gate\_open(ctx)
$$

这个调用发生在获取 per-file write lock 之前。原因是 worker 的 pressure recovery 路径也可能需要同一个 per-file write lock；如果前台持锁等待背压解除，worker 可能无法推进 local durable stage 或回收，形成互相阻塞。

`wait_for_backpressure_gate_open_impl()` 的逻辑是：

1. 读取 `BackpressureSnapshot`。
2. 如果 gate 是 `DISABLED`，直接放行。
3. 读取 `pressure_authority` 的 terminal outcome。
4. 如果 worker 发布了 `EXPLICIT_FAIL`，前台按该错误失败返回。
5. 读取当前 `used_pages`。
6. 根据 high/low 尝试切换 gate。
7. 如果 gate 为 `OPEN`，放行。
8. 如果 gate 为 `THROTTLED`，等待 `backpressure_wakeup_seq`。
9. 如果等待超过 `TACHYON_BP_WAIT_TIMEOUT_MS`，返回 `EAGAIN`。

等待唤醒由 `notify_backpressure_waiters()` 和 `wait_for_backpressure_wakeup()` 完成。Linux 下使用 futex 等待，同时也调用 C++ atomic notify。

## 分配失败后的兜底等待

除了写入前的水位门控，代码还保留了分配失败后的兜底路径。

页分配在 `try_get_page_for_cursor()` 中发生。它在持有全局 `allocator_lock` 时调用 `allocate_under_lock()`。如果 free list 为空，返回分配失败。

普通写路径遇到分配失败后会：

1. 释放 per-file write lock。
2. 调用 `wait_for_page_reclaim_retry()`。
3. 先等待 backpressure gate 打开。
4. 检查 retry 时间预算。
5. sleep 10 ms。
6. 回到分配逻辑重试。

因此当前实现有两层保护：

- 预防式水位门控：在接近耗尽前暂停前台。
- OOM 后兜底等待：分配真的失败后等待 worker 回收。

## worker 压力恢复路径

worker 主循环会周期性调用 adaptive eviction。入口位于 `src/worker/s3_worker.cpp`，核心实现位于 `src/worker/pressure_rescue.cpp`。

worker 首先计算目标空闲页数：

$$
target\_free\_pages =
\max(eviction\_target\_free\_pages,\ min\_free\_pages\_for\_gate\_open)
$$

其中默认 `eviction_target_free_pages` 约为总页数的 35%。在 persistence auto 模式下，默认 high/low 为 85%/70% used，所以：

$$
enter\_throttle \approx free \le 15\%
$$

$$
exit\_throttle \approx free > 30\%
$$

worker 目标 35% free，因此解除限流后还保留一定余量。

worker 在压力窗口中的动作大致按以下顺序推进：

1. 回收低价值 clean page。
2. 回收已经上传完成、可以安全丢弃的 clean page。
3. 如果 gate 已经 `THROTTLED`，允许更积极的 clean page 回收。
4. 推进 emergency local durable stage，使脏页先变为本地 durable。
5. 推进 active MPU finalize 或 remote closeout，使页面进入可回收状态。
6. 如果没有安全的回收或 finalize 路径，发布 `EXPLICIT_FAIL`。

当 worker 发现：

$$
used\_pages < low\_watermark\_pages
$$

它会调用 `maybe_notify_backpressure_gate_open()`：

1. 将 gate 从 `THROTTLED` CAS 到 `OPEN`。
2. 发布 `pressure_authority` 的 `TERMINAL_OPEN`。
3. 递增 `backpressure_wakeup_seq`。
4. 唤醒正在等待的 shim。

## pressure authority

`pressure_authority` 是 worker 向 shim 发布本轮压力处理结果的控制通道。它不是水位本身。

状态包括：

- `IDLE`：没有活动压力 episode。
- `THROTTLED`：worker 已经观察到压力并接管当前 episode。
- `TERMINAL`：本轮 episode 已有终态。

终态包括：

- `OPEN`：worker 已经释放足够页池空间，gate 可以打开。
- `EXPLICIT_FAIL`：worker 判断没有安全恢复路径，前台应失败返回。

`EXPLICIT_FAIL` 通常携带 `ENOSPC` 和 failure signature，用来区分是 reclaim 不合法、finalize 不足，还是 lease 内无法重新打开。

## 观测字段

worker telemetry 会记录背压相关字段，供 LT2、论文补充材料或运行时排查使用：

- `backpressure_gate_state`
- `backpressure_high_pages`
- `backpressure_low_pages`
- `backpressure_notify_open_total`
- `backpressure_enter_throttled_total`
- `backpressure_exit_throttled_total`
- `backpressure_wait_wakeup_total`
- `backpressure_wait_timeout_total`
- `dispatcher_eviction_pressure_ms_max`

这些字段描述的是页池压力控制过程，不等价于远端提交完成时间。

## 当前语义总结

当前背压机制可以压缩为：

$$
used \ge high \Rightarrow \text{前台停止继续消耗 SHM 页池}
$$

$$
\text{worker 回收 / stage / finalize}
$$

$$
used < low \Rightarrow \text{worker 打开 gate 并唤醒前台}
$$

如果 worker 无法在安全语义下释放足够页池空间：

$$
\text{worker 发布 } EXPLICIT\_FAIL \Rightarrow \text{前台返回错误}
$$

因此，它保护的是全局 SHM 页池容量和恢复活性。它不保证前台写延迟恒定；一旦进入 `THROTTLED`，前台写延迟会包含等待 worker 释放空间的时间。

## 实现限制

当前实现有几个重要限制：

- 背压粒度是全局页池，不是按文件、线程或分区隔离。
- `used_pages` 由全局 allocator 维护，读取时需要经过 allocator lock。
- 高水位 gate 只能阻止新的前台写继续消耗页池，不能取消已经提交到 worker 的后台工作。
- worker 释放压力可能需要 CPU、内存带宽、本地 durable I/O 或远端 closeout，因此“异步持久化”并不等于对前台完全零成本。
- 如果 workload 持续产生脏页的速度高于 worker 转换和回收速度，gate 会频繁进入 `THROTTLED`，前台延迟会被背压等待主导。
