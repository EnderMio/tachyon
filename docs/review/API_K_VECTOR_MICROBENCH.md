# API k-Vector Microbenchmark

生成时间: 2026-04-25
状态: measurement harness

理论背景见 `docs/review/PERFORMANCE_MEASUREMENT_THEORY.md`。本文只记录当前 harness 的执行口径、artifact 字段和正式数据筛选规则。

## 1. 目标

本微基准用于测量 `PERFORMANCE_API_VECTOR_MODEL.md` 中的经验单位开销向量 $k_b$。第一版只覆盖无缓冲 fd-path POSIX API，不覆盖 `fopen/fopen64` 或 `fread/fwrite` 这类 stdio 缓冲路径。

原因是 stdio 会把应用调用先吸收到 libc 用户态 buffer 中，真实底层 `read/write` 的次数和时点由 libc flush/fill 策略决定。把这部分纳入 $k$ 会把应用/库层成本 $A$ 与 Tachyon/native 的 API 路径成本混在一起。

## 2. 覆盖范围

当前 API 维度为：

$$
\{\mathrm{open},\mathrm{open64},\mathrm{read},\mathrm{write},
\mathrm{lseek},\mathrm{lseek64},\mathrm{close},\mathrm{fsync},
\mathrm{fdatasync},\mathrm{unlink},\mathrm{unlinkat},\mathrm{remove},
\mathrm{access},\mathrm{fstat},\mathrm{fstat64},\mathrm{stat}\}.
$$

其中 `native_posix` 拟合 $k_N$，`shm_only` 拟合 Tachyon 前台路径成本 $k_T$。full Tachyon 的 local durable、remote closeout、后台干扰和 close/fence 残余成本不在这个 harness 中拟合，仍按模型中的 $R_T(W\mid g)$ 或消融差值解释。

## 3. 产物

Runner:

```bash
python3 tests/benchmarks/run_api_k_vector_microbench.py \
  --quick \
  --backends native_posix \
  --bench-bin build/tests/api_k_vector_microbench \
  --run-id api-k-vector-smoke-native
```

正式测量时去掉 `--quick`，并显式设置迭代数：

```bash
TACHYON_MAX_FILES=32768 \
python3 tests/benchmarks/run_api_k_vector_microbench.py \
  --backends native_posix,shm_only \
  --bench-bin build-perf-relwithdebinfo/tests/api_k_vector_microbench \
  --iterations 10000 \
  --bytes-per-op 4096 \
  --alignment 4096 \
  --warmup-mode logical_4k \
  --data-root /var/tmp/tachyon-api-k-vector \
  --run-id api-k-vector-full-warm-10k-mf32768-YYYYMMDD-HHMMSS
```

正式论文口径不传 `--collect-latency-samples`。该选项只用于辅助诊断逐次调用分布；启用后，C++ measured loop 会在每次操作前后执行 `Clock::now()`，因此其结果不能作为 $k$ 向量拟合或论文主图来源。

输出目录默认位于：

```text
tests/benchmarks/runs/<run-id>/
```

核心产物：

- `raw_samples.csv`: 每个 backend/case 的原始计时、调用次数和 `alignment_bytes`。
- `k_vector.csv`: 每个 backend/API 的拟合单位开销，单位为微秒。
- `fit_summary.json`: solver、残差、CPU governor 摘要、路径和全量系数。
- `raw_json/`: C++ 微基准二进制直接输出的单 case JSON。
- `logs/`: 每个 case 的命令、stdout、stderr；`shm_only` 还包含 worker log。
- `api_latency_samples.csv`: 只有显式传入 `--collect-latency-samples` 时生成；属于辅助诊断产物，不是正式 $k$ 向量源。

论文 bundle 只接受完整正式 warm-k run：

- 后端必须为 `native_posix,shm_only`。
- case 集合必须覆盖 17 个默认 case。
- `iterations >= 10000`、`bytes_per_op=4096`、`alignment_bytes=4096`、`warmup_mode=logical_4k`。
- `collect_latency_samples=false`。
- 每个 backend 的拟合 rank 必须达到 16。
- CPU governor 不得出现 warning。

## 4. cold-k 与 warm-k 口径

Runner 通过 `--warmup-mode` 明确区分两种 k 向量口径：

- `cold`: 默认模式。正式计时窗口包含首次分配共享内存页、OS 缺页中断、内核清零和 Tachyon 首次页初始化成本。该口径适合解释冷启动或首次触达路径。
- `logical_4k`: warm-k 模式。正式计时前，C++ benchmark 通过同一个 fd/POSIX 写入接口预热本 case 的逻辑数据范围；每隔 4096 字节执行一次单字节写入，然后把 fd offset 重置为 0。预热时间记录为 `warmup_us`，不进入 `measured_us`，也不计入 `api_counts`。

`logical_4k` 不直接访问 `/dev/shm` 地址空间。它必须通过系统自身接口建立 Tachyon 的文件大小、页索引、READY 状态和 dirty 元数据；否则只能触发部分物理页分配，不能保证系统状态机进入稳态。

对于顺序 `write`，预热范围为：

$$
\mathrm{warmup\_bytes}=\mathrm{iterations}\times\mathrm{bytes\_per\_op}.
$$

对于 `mixed_w2_like`，当前 case 每次都 `lseek(fd, 0)` 后重写同一逻辑块，因此预热范围为：

$$
\mathrm{warmup\_bytes}=\mathrm{bytes\_per\_op}.
$$

每个 raw JSON、`raw_samples.csv` 和 `fit_summary.json` 都记录 warmup 口径。论文或图表中不得把 `cold` 与 `logical_4k` 结果混表拟合。

## 5. 环境口径

数据根默认使用 `/var/tmp/tachyon-api-k-vector`，避免把测量数据写入 `/tmp` 这类可能挂载为 tmpfs 的内存文件系统。`shm_only` backend 不再通过 `run_shim.sh` 或 `run_worker.sh` 间接启动，因为这些脚本会重新 `source tachyon.env`，容易把 runner 传入的 build 目录、shim 路径或实验环境覆盖掉。Runner 从 `--bench-bin` 推导同一 build tree 内的 worker 与 shim：

```text
<build>/tests/api_k_vector_microbench
<build>/src/tachyon_worker
<build>/src/libtachyon_shim.so
```

`fit_summary.json` 的 `paths` 字段会记录 `build_dir`、`worker_bin` 与 `shim_lib`。`shm_only` backend 会直接启动该 worker，并只在 benchmark 子进程环境中设置 `LD_PRELOAD=<build>/src/libtachyon_shim.so`。Worker 环境不会带 `LD_PRELOAD`。

Runner 会自动设置：

```text
TACHYON_BUILD_DIR=<build>
TACHYON_PERSISTENCE_MODE=shm_only
TACHYON_SHM_NAME=tachyon_api_k_vector_<run>_<case>
TACHYON_PAGE_SIZE=4194304
TACHYON_POOL_SIZE=1073741824
TACHYON_MAX_FILES=1024
TACHYON_PREFIX=/tachyon/
```

正式 full run 中，`unlink/unlinkat/remove` 等生命周期 case 会创建大量 Tachyon 文件，建议显式设置：

```text
TACHYON_MAX_FILES=32768
```

Runner 只读检查 CPU governor，并在 `fit_summary.json` 中记录：

```json
"cpu_governors": {
  "observed": 1,
  "governors": {"schedutil": 20},
  "governor_warning": "non_performance_governor:schedutil"
}
```

若出现 `governor_warning`，该 run 可用于 smoke 或工程排错，但不应直接作为论文主数据。正式微秒级测量应使用固定 CPU 频率策略，例如 `performance` governor，并在实验记录中保留该状态。

## 6. 本轮 write-path 证据

2026-04-25 的排查发现，旧 artifact `api-k-vector-warm-write-200k-20260425-061127` 中 `shm_only write = 2.081688665 us` 不能作为论文数据使用。原因不是 Tachyon write 稳态路径退化，而是 runner 当时通过 `run_shim.sh/run_worker.sh` 间接启动，测量口径与 perf 脚本不一致。

修正 runner 后，`tests/benchmarks/runs/api-k-vector-warm-write-direct-120k-20260425-064016/raw_samples.csv` 给出同一 build、同一 4KiB payload、同一 `logical_4k` warm 口径下的结果：

```text
native_posix write: 0.7793789416666667 us
shm_only write:     0.5833716083333332 us
```

同进程 perf attach 证据保存在 `/var/tmp/api-write-perf-sameproc2-20260425-063121`。该 run 使用 `ATTACH_AFTER_PREWARM=1`，benchmark 先在同一进程内完成 `logical_4k` 预热，再写 `ready_file` 暂停，脚本用 `perf record -p <pid>` attach 后写 `resume_file` 开始 measured phase。record JSON 中 `paused_before_measure=true`，perf report 中没有 `run_warmup_for_open_fd`、`clear_page_erms` 或缺页处理路径。结果为：

```text
native_write_record:   0.810887 us
shm_only_write_record: 0.627715 us
```

热点解释也与模型一致：native 主要消耗在内核 `generic_perform_write/copy_folio_from_iter_atomic`，`shm_only` 主要消耗在用户态 `__memmove_avx_unaligned_erms`、`try_get_page_for_cursor`、`shim_push_ring_event_bounded` 和 backpressure/ring event 检查。后续引用 warm write k 向量时，应使用 direct runner 产物或同进程 attach perf 产物，不得混用旧的 `run_shim.sh` 间接启动结果。

## 7. 拟合方法

每个 C++ case 输出：

$$
L_{\mathrm{net}}=L_{\mathrm{measured}}-L_{\mathrm{baseline}}.
$$

对于单 API case，单位成本近似为：

$$
k_{a,b}\approx \frac{L_{\mathrm{net}}}{m_{a,b}}.
$$

Runner 对全部 case 构建设计矩阵 $M$ 和观测向量 $L$，求解：

$$
\min_{k\ge 0}\lVert Mk-L\rVert_2^2.
$$

优先使用 `scipy.optimize.nnls`。若 SciPy 不可用，则使用 `numpy.linalg.lstsq` 后截断负系数；若 NumPy 也不可用，则使用内置 coordinate-descent NNLS。实际 solver 写入 `fit_summary.json`，便于审计。

`mixed_w2_like` 不是单维测量项，而是交叉验证项：它产生 `lseek + write` 的组合调用，用于观察拟合残差是否能解释 W2 风格热路径。

## 8. 解释边界

1. $k_N$ 和 $k_T$ 是固定机器、固定 payload、固定 alignment、固定 backend 配置下的经验系数，不是跨机器常量。
2. `alignment_bytes` 是结果字段的一部分；不同 alignment 产生的新结果不能直接混表拟合。
3. `warmup_mode` 是结果字段的一部分；`cold` 与 `logical_4k` 解释的问题不同，不能互相替代。
4. `fsync` 与 `fdatasync` case 包含窗口内的 `write` 调用，拟合时通过 `write` 列扣除写成本，剩余部分归入同步 API。
5. `logical_4k` 下，`fsync` 和 `fdatasync` 的预热写入会在正式计时前执行对应同步调用，避免第一次 measured sync 承担预热脏页的清账成本。
6. `open_only/open64_only` case 包含窗口内的 `close` 调用，拟合时通过 `close_only` case 分离 close 成本。
7. 当前 harness 解释的是前台 API 路径成本。full Tachyon 的可靠性残余成本仍应通过 `tachyon - shm_only` 的宏观消融差值解释。
