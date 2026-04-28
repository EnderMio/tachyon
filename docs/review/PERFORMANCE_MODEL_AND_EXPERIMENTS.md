# Tachyon Performance Model and Experiment Map

生成时间: 2026-04-27
状态: review map and writing guide

## 1. 目标

本文把 Tachyon 当前性能模型、性能实验和论文表述口径集中到一个入口。
它不替代单个实验文档，而是说明各文档如何共同支撑论文中的性能主张。

核心问题有三个：

1. 前台 API 路径收益如何建模。
2. full Tachyon 的可靠性残余成本 $R_T$ 如何从前台收益中剥离。
3. 为什么某些 workload 的 p95 不直接反映微观背压事件。

## 2. 文档入口

- `docs/review/PERFORMANCE_API_VECTOR_MODEL.md`: 调用次数-单位开销模型。
  它定义 $L_N$、$L_S$、$L_T$、$k_N$、$k_T$、$R_T$、`FrontNet`、
  `ReliabilityTax` 和 `Gain`。
- `docs/review/API_K_VECTOR_MICROBENCH.md`: API $k$ 向量微基准口径。
  它记录 fd-path POSIX API 覆盖范围、warm-k/cold-k、NNLS 拟合、
  以及哪些 artifact 可作为正式 $k$ 数据。
- `docs/review/PERFORMANCE_MEASUREMENT_THEORY.md`: 统一测量理论。
  它连接 API $k^TM$ 前台收益与 $R_T$ 背压流体模型。
- `docs/review/BACKPRESSURE_MECHANISM_CURRENT.md`: 当前背压实现与
  worker telemetry 口径。
- `tests/benchmarks/runs/rt-closure-mu-evict-20260426T204600Z-h12288-bp53`:
  当前 $R_T$ hard-gate 微观闭环机制 run。
- `tests/benchmarks/runs/rt-closure-mu-evict-clean-var-10x-20260427`:
  当前 $R_T$ hard-gate 微观闭环 10 次重复统计 run。

## 3. 总体模型

对 workload $W$ 和目标事件选择器 $S_g$，native、`shm_only` 和 full
Tachyon 的目标事件延迟写成：

$$
L_N(W\mid g)=A(W\mid g)+k_N^TM_N(W\mid g)+e_N(W\mid g),
$$

$$
L_S(W\mid g)=A(W\mid g)+k_T^TM_S(W\mid g)+e_S(W\mid g),
$$

$$
L_T(W\mid g)=A(W\mid g)+k_T^TM_T(W\mid g)+R_T(W\mid g)+e_T(W\mid g).
$$

其中：

- $k_N^TM_N$ 是 native POSIX/kernel/file-system 前台路径成本。
- $k_T^TM_T$ 是 Tachyon shim/shared-memory 前台路径成本。
- `shm_only` 用于隔离 $k_T$，不承担 full Tachyon 后台可靠性路径。
- $R_T$ 是 full Tachyon 的可靠性残余成本，包括 local durable、
  remote closeout、后台资源竞争、同步边界泄漏和 backpressure wait。

可观测消融形式为：

$$
\mathrm{FrontNet}_p=T_{N,p}-T_{S,p},
$$

$$
\mathrm{ReliabilityTax}_p=T_{T,p}-T_{S,p},
$$

$$
\mathrm{Gain}_p=\mathrm{FrontNet}_p-\mathrm{ReliabilityTax}_p.
$$

该式是论文解释性能收益的主线：Tachyon 的最终收益不是由系统调用数量
单独决定，而是由前台路径替换收益减去可靠性残余成本决定。

## 4. API k-Vector 实验职责

API $k$ 微基准只测量前台路径，不测量 full Tachyon 的可靠性残余项。

正式 $k$ 口径：

- 后端：`native_posix,shm_only`。
- 目标：拟合 $k_N$ 与 $k_T$。
- payload：当前正式口径为 4096 B。
- alignment：当前正式口径为 4096 B。
- warmup：`logical_4k` 用于稳态 warm-k。
- solver：NNLS。
- 不使用逐次 API `Clock::now()` latency samples 作为正式 $k$ 数据。

重要边界：

- `shm_only` 的 $k_T$ 是 Tachyon 前台路径成本。
- full Tachyon 的 local durable、remote closeout 和背压等待不应塞入
  $k_T$。
- 如果测量窗口触发共享内存池耗尽或 worker recovery，测到的是
  $k_T+R_T$，不再是纯前台 $k_T$。

## 5. R_T 闭环实验职责

$R_T$ 不能用静态 API 向量解释。它由共享内存页池水位、worker 释放能力
和 gate high/low hysteresis 决定。

当前实现的 hard gate 规则是：

$$
used\_pages \ge high \Rightarrow THROTTLED,
$$

$$
used\_pages < low \Rightarrow OPEN.
$$

因此，前台 gate wait 的直接物理量不是远端上传速率 $\mu_{WAN}$，而是
本地页池有效释放速率 $\mu_{evict}$。

本次有效闭环 run:

```text
tests/benchmarks/runs/rt-closure-mu-evict-20260426T204600Z-h12288-bp53
```

该 run 是机制发现与表格解释的单次证据。统计置信度使用后续 10 次独立
重复聚合：

```text
tests/benchmarks/runs/rt-closure-mu-evict-clean-var-10x-20260427
```

该聚合只包含 `s01` 到 `s10` 的成功样本；一次 `s08-failed-close110`
校准失败被保留为审计证据，但不进入统计。

实验配置：

- workload: `pipeline_transform`
- input: `width=16384`, `height=12288`
- repeat: `1`
- full Tachyon pool: `268435456` bytes
- page size: `4194304` bytes
- full Tachyon watermarks: `high_pages=53`, `low_pages=44`
- baseline `shm_only` pool: `1610612736` bytes
- baseline watermarks: `383/383`
- logical write / high pool ratio: `7.245`
- `lambda_in_mib_per_s`: `249.027`

核心数据：

| rate label | episodes | $\mu_{WAN}$ MiB/s | $\mu_{evict}$ MiB/s | wait mean ms | 10-page pred ms | 12-page pred ms | 12-page residual ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `control_above_lambda` | 4 | 27.718 | 303.297 | 158.975 | 131.884 | 158.261 | 0.714 |
| `near_threshold` | 4 | 26.991 | 380.570 | 126.756 | 105.106 | 126.127 | 0.629 |
| `moderate` | 4 | 28.978 | 281.979 | 170.785 | 141.855 | 170.226 | 0.559 |
| `heavy` | 3 | 28.884 | 269.205 | 178.833 | 148.586 | 178.303 | 0.530 |

结论：

- $\mu_{WAN}$ 约为 27 到 29 MiB/s，不能解释单次 gate wait。
- $\mu_{evict}$ 为 269 到 381 MiB/s，与单次 gate wait 闭合。
- 严格 `high-low+1` 给出 10 页下界；实测 worker 批量释放 12 页。
- 使用实际释放页数后，预测残差为 0.53 到 0.71 ms。

论文建议表述：

> The microphysical backpressure model closes at sub-millisecond residual
> once the model is parameterized by the actual batch-reclaimed pages observed
> by the worker telemetry.

中文表述：

> 当模型使用 Worker 实际观测到的批量释放页数后，$R_T$ 单次门控等待
> 预测与 Shim 实测等待在亚毫秒量级闭合。

10 次重复实验给出统计置信度：

| rate label | samples | episode rows | residual mean across samples ms | stddev ms | wait mean across samples ms | predicted mean across samples ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `control_above_lambda` | 10 | 47 | 0.630 | 0.228 | 137.195 | 136.565 |
| `near_threshold` | 10 | 71 | 0.714 | 0.119 | 116.703 | 115.990 |
| `moderate` | 10 | 51 | 0.589 | 0.069 | 125.566 | 124.977 |
| `heavy` | 10 | 67 | 0.659 | 0.190 | 115.777 | 115.118 |

Overall: 10 个样本、236 个 episode rows，按“每个样本先求 residual mean，
再统计 10 个样本”的口径，残差为 `0.651 +/- 0.088 ms`。按 episode row
逐行统计的原始分布为 `0.645 +/- 0.332 ms`。论文主句使用前者表达 repeat
间稳定性，后者作为原始 episode 级分布。

推荐论文表述：

> Across ten independent repeats, the gate-level prediction error remains
> stable at 0.651 +/- 0.088 ms when each repeat is summarized by its mean
> residual. The raw 236-episode distribution is 0.645 +/- 0.332 ms, which
> captures intra-run scheduling and wakeup jitter.

## 6. WAN-Foreground Decoupling

这组 $R_T$ 实验直接证明，前台 hard gate reopen 不等同于等待 WAN/S3
上传完成。

传统同步透传模型会把前台等待写成：

$$
T_{gate}\propto \frac{page\_size\cdot pages}{\mu_{WAN}}.
$$

Tachyon 的实际路径是：

$$
T_{gate}\propto \frac{page\_size\cdot pages}{\mu_{evict}}.
$$

其中 $\mu_{evict}$ 由 worker 的 uploaded-clean release、local durable
stage、adaptive reclaim 和相关页池释放动作决定。$\mu_{WAN}$ 仍然影响
长期 remote backlog、backend drain 和系统可持续吞吐，但不直接控制本次
burst 窗口内的前台 gate wait。

论文中应使用“decoupling”或“isolation from WAN critical path”，避免写成
“WAN 完全无影响”。更稳妥的表述是：WAN 不在该微观 gate reopen 的直接
critical path 上，但仍影响长期稳态。

## 7. p95 Statistical Blindspot

本次 $R_T$ run 不适合用来宣称宏观 write p95 性能提升。原因是 wait
episode 过于稀疏。

以 `heavy` 档位为例：

- `transform_write_ops=12288`
- `backpressure_wait_wakeup_total=3`
- wait episode 占比约 `0.024%`

该比例远低于 p95 的 5% 覆盖范围。因此，常规 write p95 可以完全错过
这些毫秒级 gate wait。这不是 $R_T$ 不存在，而是统计选择器 $Q_{0.95}$
没有命中稀疏事件。

论文中可以把它写成方法论结论：

> In buffered fluid systems, sparse gate episodes may be invisible to p95
> latency even when they dominate the microphysical reliability tax. Internal
> probes are required to evaluate the actual disturbance.

中文表述：

> 对带大缓冲池的流体系统，仅看 p95 可能低估稀疏背压事件；必须同时
> 报告内部 `backpressure_wait_*`、`gate_episode_*` 和
> `mu_evict_observed_*` 探针。

## 8. 2026-04-27 宏观主实验收拢

正式 thesis 主实验已切换到：

```text
tests/benchmarks/runs/paper_t3_thesis_r30_w2_dropcache_20260427
```

执行口径：

- backends: `native_posix,shm_only,tachyon`
- workloads: `sequential,random64k,w2_small_random_seek,mixed,w3_cfitsio_trace`
- total bytes: `536870912`
- warmup runs: `0`
- repeat: `30`
- cache discipline: 每个 sample 前执行 `sync` 和
  `sudo -n tee /proc/sys/vm/drop_caches`
- result: `THESIS_SUITE_TOTAL_CASES=450`, `THESIS_SUITE_FAILED_CASES=0`,
  `THESIS_SUITE_STATUS=SUCCESS`

该 run 已通过同一 `tmux` TTY 内的 sudo ticket 执行内核级
`drop_caches`。`manifest.json` 记录
`drop_caches_before_sample=true`，`decision.out` 记录
`THESIS_SUITE_DROP_CACHES_BEFORE_SAMPLE=1`，`results.csv` 中 450 行
`temperature_label` 全部为 `cold`。因此这组数据可以作为强制冷缓存
repeat=30 主评测基线。

核心宏观数据如下：

| workload | backend | elapsed s | throughput MiB/s | write p95 us | sync wait s | samples |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| `sequential` | native | 3.377 | 307.166 | 14.258 | 0.161026 | 30 cold |
| `sequential` | shm_only | 4.087 | 251.748 | 6.515 | 0.000038 | 30 cold |
| `sequential` | Tachyon | 5.709 | 179.615 | 7.566 | 1.725234 | 30 cold |
| `random64k` | native | 1.683 | 309.267 | 15.112 | 0.064685 | 30 cold |
| `random64k` | shm_only | 1.920 | 268.489 | 8.076 | 0.000032 | 30 cold |
| `random64k` | Tachyon | 2.378 | 215.510 | 8.972 | 0.690469 | 30 cold |
| `w2_small_random_seek` | native | 4.341 | 118.123 | 6.657 | 1.782500 | 30 cold |
| `w2_small_random_seek` | shm_only | 4.643 | 110.502 | 2.487 | 0.000125 | 30 cold |
| `w2_small_random_seek` | Tachyon | 5.700 | 89.937 | 3.385 | 2.245642 | 30 cold |
| `mixed` | native | 2.073 | 251.455 | 14.855 | 0.055873 | 30 cold |
| `mixed` | shm_only | 2.354 | 221.801 | 7.797 | 0.000032 | 30 cold |
| `mixed` | Tachyon | 2.534 | 202.224 | 8.606 | 0.533882 | 30 cold |
| `w3_cfitsio_trace` | native | 0.014 | 0.853 | 7.243 | 0.013248 | 30 cold |
| `w3_cfitsio_trace` | shm_only | 0.002 | 5.025 | 2.985 | 0.000023 | 30 cold |
| `w3_cfitsio_trace` | Tachyon | 0.017 | 0.681 | 8.819 | 0.015006 | 30 cold |

这轮主实验给出的叙事边界很重要：

1. W2 的 write p95 仍支持前台 API 路径优势：native 为 `6.657 us`，
   `shm_only` 为 `2.487 us`，full Tachyon 为 `3.385 us`。这应解释为
   $k^TM$ 前台路径收益，而不是 full Tachyon 端到端吞吐提升。
2. W2 的端到端吞吐并未提升。full Tachyon 为 `89.937 MiB/s`，低于
   native 的 `118.123 MiB/s` 和 `shm_only` 的 `110.502 MiB/s`。主要
   可观测差异是同步等待：full Tachyon `2.245642 s`，native
   `1.782500 s`，`shm_only` 近似为零。这说明可靠性/同步边界成本已经
   进入宏观总时间。
3. sequential、random64k 和 mixed 中，full Tachyon 也低于 native 与
   `shm_only`。这应写成大块内存移动、local durable/WAL、后台清账与同步
   边界成本压过前台 API 收益，而不是写成全局加速。
4. 这轮宏观主实验不再依赖页缓存热态，因此可以作为主文强制冷缓存
   端到端数据；但它仍不是 $R_T$ hard-gate 机制实验。稀疏背压和
   WAN-foreground decoupling 的证据仍来自第 5 到第 7 节的 F4
   $R_T$ closure run。
5. `w3_cfitsio_trace` 的 trace replay 极短，吞吐数值主要反映固定同步与
   harness 开销，不宜单独作为宏观吞吐结论。

补充包已同步切到该 run：

- `tables/T3_main_results.csv`
- `tables/T3_main_results_wide.csv`
- `data/D2_summary_statistics.csv`
- `data/D2_effect_size_statistics.csv`
- `figures/f4_thesis_elapsed.svg`

D2 thesis 统计不再混入旧 `paper_d2_thesis_*` 小样本 run；当前 thesis
统计每个 workload/backend/metric 的 `count` 均为 30。

## 9. 写作边界

可以直接使用的结论：

1. Tachyon 的前台 API 路径收益应由 $k_N^TM_N-k_T^TM_T$ 解释。
2. full Tachyon 的可靠性残余成本 $R_T$ 应从前台 $k$ 向量中剥离。
3. F4 $R_T$ 机制 run 证明 microphysical hard-gate 模型能用
   $\mu_{evict}$ 和实际释放页数闭合；10 次重复 run 进一步给出
   `0.651 +/- 0.088 ms` 的样本级残差稳定性。
4. $\mu_{WAN}$ 与 $\mu_{evict}$ 不可混用；前者解释远端 drain，后者解释
   前台 gate reopen。
5. p95 可能错过稀疏 gate episode，需要内部 telemetry 补充。

不应直接使用的结论：

1. 不应说本次单 repeat run 证明宏观 p95 性能提升。
2. 不应说 WAN 对 Tachyon 没有任何影响；它仍影响长期 backlog 和 drain。
3. 不应把 `high-low+1` 的 10 页预测称为错误；它是最小水位下界，而不是
   本次 batch reclaim 的实际释放体积。
4. 不应把 $R_T$ 作为某个 API 的固定单位成本塞入 $k_T$。

## 10. 后续实验整理优先级

1. `rt-closure-mu-evict-clean-var-10x-20260427` 已纳入 paper supplement：
   `data/F4_rt_gate_closure.csv`、`figures/f4_rt_gate_closure.svg`、
   `data/F4_rt_wan_evict_decoupling.csv` 与
   `figures/f4_rt_wan_evict_decoupling.svg`。
2. 主性能图使用 `paper_t3_thesis_r30_w2_dropcache_20260427` 等多
   repeat macro suite，不混入单 repeat mechanism run。
3. 若需要在主文中报告宏观 ReliabilityTax，使用 full Tachyon 与
   `shm_only` 的同口径多 repeat 分位数差；若需要解释微观 gate wait，
   使用本次 $R_T$ telemetry run。
