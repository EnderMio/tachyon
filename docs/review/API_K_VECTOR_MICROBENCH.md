# API k-Vector Microbenchmark

生成时间: 2026-04-25
状态: measurement harness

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
python3 tests/benchmarks/run_api_k_vector_microbench.py \
  --backends native_posix,shm_only \
  --bench-bin build/tests/api_k_vector_microbench \
  --iterations 1000000 \
  --bytes-per-op 4096 \
  --alignment 4096 \
  --data-root /var/tmp/tachyon-api-k-vector \
  --run-id api-k-vector-YYYYMMDD
```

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

## 4. 环境口径

数据根默认使用 `/var/tmp/tachyon-api-k-vector`，避免把测量数据写入 `/tmp` 这类可能挂载为 tmpfs 的内存文件系统。`shm_only` backend 需要仓库根目录存在有效 `tachyon.env`，runner 会自动设置：

```text
TACHYON_PERSISTENCE_MODE=shm_only
TACHYON_SHM_NAME=tachyon_api_k_vector_<run>_<case>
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

## 5. 拟合方法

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

## 6. 解释边界

1. $k_N$ 和 $k_T$ 是固定机器、固定 payload、固定 alignment、固定 backend 配置下的经验系数，不是跨机器常量。
2. `alignment_bytes` 是结果字段的一部分；不同 alignment 产生的新结果不能直接混表拟合。
3. `fsync` 与 `fdatasync` case 包含窗口内的 `write` 调用，拟合时通过 `write` 列扣除写成本，剩余部分归入同步 API。
4. `open_only/open64_only` case 包含窗口内的 `close` 调用，拟合时通过 `close_only` case 分离 close 成本。
5. 当前 harness 解释的是前台 API 路径成本。full Tachyon 的可靠性残余成本仍应通过 `tachyon - shm_only` 的宏观消融差值解释。
