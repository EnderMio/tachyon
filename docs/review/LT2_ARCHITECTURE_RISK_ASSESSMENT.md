# LT2 Architecture Risk Assessment

## 结论摘要

- 当前 LT2 问题不再适合继续以增量式 debug / 局部补丁为主线推进。
- 过去两周的修复与探针工作已经证明：
  - stale-read / active MPU uploaded-part reclaim 是真实根因之一；
  - `READ_MISS` timeout 对齐不是当前主杠杆；
  - pressure/finalize 仍是剩余风险面，但 fresh probe 暂未复现出自维持死锁；
  - Seaweed guard/cleanup 已进入长测主流程，但环境层仍不能被绝对排除。
- 因此当前最合理的动作是：先做一轮**有边界的 LT2 架构评估**，再通过 go/no-go gate 决定是否进入**局部重构**。

## 评估范围

### 必须纳入首轮评估的生产边界

1. `src/shim/shim.cpp`
   - 评估目标：`READ_MISS` 触发、`FETCHING -> READY` 等待契约、shim 侧 timeout 语义。
2. `src/core/layout.hpp`
   - 评估目标：`Page` / `FileMeta` 状态与 active MPU 生命周期的共享元数据契约。
3. `src/core/shm_manager.hpp`
   - 评估目标：共享内存数据平面与 worker/shim 对同一页状态的可见性边界。
4. `src/core/file_registry.hpp`
   - 评估目标：文件级索引、active MPU state 与 page ownership 的挂接方式。
5. `src/core/backpressure.hpp`
   - 评估目标：`OPEN` / `THROTTLED` 状态与 LT2 finalization admission 的契约边界。
6. `src/worker/s3_worker.cpp`
   - 评估目标：LT2 核心 fault line。
   - 必审子图：
     - `snapshot_active_mpu_reclaim_state()`
     - `snapshot_active_mpu_pressure_state()`
     - `active_mpu_needs_pressure_finalize()`
     - uploaded-part reclaim / runtime evict 保护门
     - read-miss rehydration 与 active MPU 可见性边界

### 必须纳入首轮评估的 harness 边界

1. `tests/scripts/run_lt2_w5_longtest.py`
   - 评估目标：direct runner 如何定义 LT2 成败、如何暴露 timeout / verify / pressure 信号。
2. `tests/scripts/run_lt2_historical_gate.sh`
   - 评估目标：historical wrapper 如何刻画旧 failure shape，是否仍代表 canonical regression gate。

## 首轮明确不碰的范围

以下模块首轮只读，不进入重构面：

- `tests/scripts/longtest_common.py`
  - 原因：Seaweed guard/cleanup 目前已成为稳定验证面，修改会污染 LT2 本体判断。
- allocator 与通用回收基础设施
  - 例如：`src/core/allocator.hpp` / `src/core/allocator.cpp`
  - 原因：blast radius 过大，且当前证据尚未表明 bug 根因位于通用 allocator 本身。
- LT1 / 非 LT2 子系统
  - 原因：首轮评估必须压缩到 LT2 自身数据路径，否则很快失控为全系统 review。
- shim 的通用拦截语义
  - 原因：当前证据尚不足以说明需要改 POSIX interception 语义本身。

## 当前问题定义

基于现有静态与运行时证据，LT2 更准确的问题表述为：

- 这是一个由 **stale-read correctness** 与 **pressure/finalize liveness risk** 共同构成、并受环境可用性影响的复合故障域；
- 其中 stale-read 相关的 active MPU uploaded-part reclaim 问题曾真实存在，并已经通过主线保护门被明显围住；
- pressure/finalize 仍是剩余风险面，但在 fresh guarded probe 中，尚未被证实为当前主线上的稳定死锁主因；
- 继续 patch 最大的问题不是“修不好”，而是会进一步模糊 LT2 真实契约：究竟谁负责读可见性、谁负责 finalize admission、谁负责 pressure 下的单调前进。

## 关键证据

### 支持“需要架构评估”的证据

- `LT2_DEBUG.md` 明确记录 stale-read 与 pressure/finalize 是两个真实 bug，而不是同一噪声：
  - stale-read 修复是真实且必要的；
  - 后续 narrow pressure-finalize pin guard 又进一步改变了 direct LT2 outcome。
- `READ_MISS` timeout 单变量 A/B 已补做，但不改变 pass/fail 结论，说明当前主因不是简单 timeout 旋钮。
- fresh guarded probe 能命中 `THROTTLED + 持续 read-miss`，但仍能恢复前进，说明当前问题不是“稳定死锁”，而是更像契约边界不清导致的条件性退化。

### 支持“不要直接大重构”的证据

- `LT2_DEBUG.md` 记录 direct runner 与 historical gate 在最新 repair target 上都曾达到通过。
- 近期新鲜 probe 通过，说明系统并未表现为全面性、稳定性崩坏。
- 因此现阶段不支持“推倒重来”，只支持**围绕 LT2 核心数据路径做局部评估与局部重构候选设计**。

## 推荐的最小重构候选边界

如果 go/no-go gate 最终判定进入局部重构，首轮只允许动一个边界：

`src/worker/s3_worker.cpp` 中 **active MPU reclaim / read-miss rehydration / pressure-finalize policy** 这一组交叉逻辑。

推荐原因：

- stale-read 与 finalize policy 的 fault line 都在这一组逻辑中汇合；
- 可以在不改 shim 语义、不改 Seaweed guard、不改 LT1 的前提下单独审视；
- blast radius 相对可控，且能继续沿用现有 LT2 runner 与 historical gate 做验证。

## Go / No-Go Gate

### Go：进入局部重构

满足以下条件时，允许进入局部重构：

1. 根因被证明主要局限在 LT2 的 read/finalize contract 内。
2. 不需要改 shim interception 语义。
3. 不需要改 LT1 或通用 allocator/backpressure 基础设施。
4. 可以用现有 `run_lt2_w5_longtest.py` 与 `run_lt2_historical_gate.sh` 验证成败。
5. 可以定义出单一成功标准：
   - correctness 不再出现 stale-read / mismatch；
   - direct runner 与 historical gate 连续稳定通过；
   - 不引入新的环境耦合或 guard 依赖。

### No-Go：升级为更广设计重构

出现以下任一条件时，局部重构应中止，升级为更大 redesign：

1. 要修 LT2 必须同时改 `shim`、`worker`、`allocator/backpressure` 三个以上边界。
2. stale-read、timeout、finalize gating 在局部改动后只是“换地方出现”。
3. 无法用现有 LT2 harness 给出清晰回归判定。
4. 需要引入新的 wrapper / guard / special case 才能维持通过。

## 当前建议

- **停止继续做 symptom-level patch。**
- **立即进入 LT2 架构评估。**
- 首轮评估完成前，不再新增 LT2 局部补丁；只允许整理证据、明确契约、定义局部重构边界。

## 继续 patch 的最大风险

如果不先做这轮评估，而是继续 patch，最大风险是：

- 把 LT2 的真实契约继续埋进 guard、wrapper、timeout、special case；
- 让 stale-read、read-miss、finalize、pressure 的责任边界越来越不可见；
- 最终使每次“修复”都更难验证，也更容易在别的运行面上回归。

## 评估输出物

本轮架构评估结束时，必须产出以下最小结果：

1. **Contract Map**
   - 列清 `READ_MISS`、active MPU uploaded parts、base object visibility、finalize admission 的责任边界。
2. **Risk Decision**
   - 明确给出 Go / No-Go。
3. **If Go: Local Refactor Charter**
   - 仅允许覆盖 LT2 fault line 子图，不得扩到全系统。
4. **If No-Go: Redesign Charter**
   - 单独立项，不再继续用 patch 模式消耗时间。
