# Tachyon API Call-Count Cost Model

生成时间: 2026-04-24
作用域: Tachyon 对应用层观测事件的通用性能收益模型；W2 `w2_small_random_seek` 与 F4 `realworld_write_p95` 只是代入实例
状态: review model, not a new benchmark result

## 1. 目标

本文把 Tachyon 的性能收益写成一个可审计的调用次数-开销模型。模型目标不是预测所有机器上的绝对延迟，而是解释同一实验环境、同一 workload 口径下，任意目标观测事件类型 $g$ 的延迟分布如何变化。$g$ 可以是 `write`、`read`、`fsync`、`close`，也可以是 benchmark 明确定义的阶段事件。

这里不把 $g$ 当成和 backend 一样的机制下标。$g$ 是对工作负载事件流的选择条件：先用事件选择算子 $S_g$ 从 workload 的事件全集中取出目标事件，再对这些事件形成延迟随机变量，最后用分位数算子 $Q_p$ 提取 p95/p99。

W2 与 F4 是本文的两个代入例子，用来说明：

- 为什么 W2 的热路径写延迟显著下降。
- 为什么 F4 real-world 写 p95 只小幅变化，甚至 full Tachyon 略慢于 native。
- 为什么只报告系统调用压缩比例不足以解释最终 p95/p99。

核心原则：

1. `native_posix` 和 `tachyon` 是不同机制，应分别建模。
2. `shm_only` 是 Tachyon 的消融版本，用于估计 Tachyon 前台路径成本。
3. 模型先从 API 调用次数和单次调用开销出发；列向量只是把多个 API 的调用次数压缩成紧凑记法。
4. full Tachyon 额外包含可靠性残余成本，代表 local durable、remote closeout、同步点泄漏和后台干扰。

## 2. 调用次数与单位开销

Tachyon 当前通过 `LD_PRELOAD` 接管 18 个 libc/POSIX API 符号。记这些 API 的集合为：

$$
\mathcal{A}=
\{\mathrm{fopen},\mathrm{fopen64},\mathrm{open},\mathrm{open64},
\mathrm{read},\mathrm{write},\mathrm{lseek},\mathrm{lseek64},
\mathrm{close},\mathrm{fsync},\mathrm{fdatasync},
\mathrm{unlink},\mathrm{unlinkat},\mathrm{remove},
\mathrm{access},\mathrm{fstat},\mathrm{fstat64},\mathrm{stat}\}.
$$

对 workload $W$ 和 backend $b$，先固定一个测量窗口 $\Omega_b(W)$。该窗口必须只覆盖目标应用阶段；例如 W2 使用已初始化后的 benchmark 主体，F4 使用 source 初始化排除后的 target/transform 写阶段。$b$ 主要取 $N$、$S$ 或 $T$，分别代表 `native_posix`、`shm_only` 和 full `tachyon`。

令 $\mathcal{E}_b(W)$ 是 $\Omega_b(W)$ 内捕获的所有应用层观测事件集合。定义事件选择算子 $S_g(\cdot)$，用于从全量事件集合中选出目标事件类型 $g$：

$$
\mathcal{I}_b(W\mid g)=S_g(\mathcal{E}_b(W)),\qquad
N_b(W\mid g)=|\mathcal{I}_b(W\mid g)|.
$$

因此 $W\mid g$ 表示“workload $W$ 经 $S_g$ 选择后的目标事件口径”。对每个事件样本 $i\in\mathcal{I}_b(W\mid g)$，令 $\omega_i$ 是该事件样本的归因区间。$\omega_i$ 的定义必须由 benchmark 固定，例如“从目标 API 入口到其返回”、“一次 read miss 从入口到返回”，或“一个阶段事件内的 open/read/write/fsync/close 序列”。同一个实验表中必须使用同一种 $\omega_i$ 定义。

对任意 API $a\in\mathcal{A}$，先定义事件 $i$ 的 API 调用次数：

$$
m_{i,a,b}(W\mid g)=C_{a,b}(\omega_i).
$$

其中 $C_{a,b}(\omega_i)$ 是归因区间 $\omega_i$ 内应用侧观察到的 API $a$ 调用次数。再令 $c_{i,a,j,b}(W\mid g)$ 表示事件 $i$ 中第 $j$ 次 API $a$ 调用在 backend $b$ 下贡献的前台路径开销。这样，事件 $i$ 的前台 API 路径开销可以先直接写成：

$$
P_{i,b}(W\mid g)
=\sum_{a\in\mathcal{A}}\sum_{j=1}^{m_{i,a,b}(W\mid g)} c_{i,a,j,b}(W\mid g).
$$

这是最直接的形式：总开销等于每类 API 的调用次数乘以这些调用各自的开销后求和。为了得到可解释、可比较的低维模型，用 $k_{a,b}$ 表示在固定实验口径下 API $a$ 的经验单位开销，则：

$$
P_{i,b}(W\mid g)\approx \sum_{a\in\mathcal{A}} k_{a,b}\,m_{i,a,b}(W\mid g).
$$

这里的 $k_{a,b}$ 不是自然常量，也不是断言每一次 API 调用都有相同耗时。它是在 $W\mid g$ 口径下，对 API $a$ 在 backend $b$ 中贡献的经验单位开销。该系数已经吸收了这个 workload 中的数据载荷大小分布、访问局部性、稳态 cache 状态、稳态并发深度、内存带宽竞争和 backend 配置等因素。上式是面向该实验口径的线性摘要；未被线性项解释的短时调度扰动、cache 突变和非线性排队效应进入后续的残差项 $e_b(W\mid g)$，full Tachyon 额外的可靠性相关影响进入 $R_T(W\mid g)$。

列向量只是在这一步引入，用来简写上面的求和。令 $I_b$ 从 $\mathcal{I}_b(W\mid g)$ 中均匀随机抽取，定义调用次数随机列向量：

$$
M_b(W\mid g)=
\begin{bmatrix}
m_{I_b,\mathrm{fopen},b}(W\mid g) \\
m_{I_b,\mathrm{fopen64},b}(W\mid g) \\
m_{I_b,\mathrm{open},b}(W\mid g) \\
m_{I_b,\mathrm{open64},b}(W\mid g) \\
m_{I_b,\mathrm{read},b}(W\mid g) \\
m_{I_b,\mathrm{write},b}(W\mid g) \\
m_{I_b,\mathrm{lseek},b}(W\mid g) \\
m_{I_b,\mathrm{lseek64},b}(W\mid g) \\
m_{I_b,\mathrm{close},b}(W\mid g) \\
m_{I_b,\mathrm{fsync},b}(W\mid g) \\
m_{I_b,\mathrm{fdatasync},b}(W\mid g) \\
m_{I_b,\mathrm{unlink},b}(W\mid g) \\
m_{I_b,\mathrm{unlinkat},b}(W\mid g) \\
m_{I_b,\mathrm{remove},b}(W\mid g) \\
m_{I_b,\mathrm{access},b}(W\mid g) \\
m_{I_b,\mathrm{fstat},b}(W\mid g) \\
m_{I_b,\mathrm{fstat64},b}(W\mid g) \\
m_{I_b,\mathrm{stat},b}(W\mid g)
\end{bmatrix}.
$$

同时定义单位开销系数列向量：

$$
k_b=
\begin{bmatrix}
k_{\mathrm{fopen},b} \\
k_{\mathrm{fopen64},b} \\
k_{\mathrm{open},b} \\
k_{\mathrm{open64},b} \\
k_{\mathrm{read},b} \\
k_{\mathrm{write},b} \\
k_{\mathrm{lseek},b} \\
k_{\mathrm{lseek64},b} \\
k_{\mathrm{close},b} \\
k_{\mathrm{fsync},b} \\
k_{\mathrm{fdatasync},b} \\
k_{\mathrm{unlink},b} \\
k_{\mathrm{unlinkat},b} \\
k_{\mathrm{remove},b} \\
k_{\mathrm{access},b} \\
k_{\mathrm{fstat},b} \\
k_{\mathrm{fstat64},b} \\
k_{\mathrm{stat},b}
\end{bmatrix}.
$$

于是：

$$
k_b^T M_b(W\mid g)
=\sum_{a\in\mathcal{A}} k_{a,b}\,m_{I_b,a,b}(W\mid g).
$$

这里先把 $M_b(W\mid g)$ 定义为工作负载经 $S_g$ 选择后的调用次数随机向量，不把分位数写进向量下标。p95/p99 只在最后通过分位数算子 $Q_p(\cdot)$ 作用到延迟随机变量上。若未来需要研究尾部条件 API 调用次数，可以另行定义条件随机向量 $M_b(W\mid g)\mid L_b(W\mid g)\ge Q_p(L_b(W\mid g))$，本文不使用该扩展。

注意：

- $m_{i,a,b}(W\mid g)$ 是调用次数，$k_{a,b}$ 是单位开销；二者相乘后才是 API $a$ 对该事件前台路径开销的贡献。
- $M_b(W\mid g)$ 描述的是经 $S_g$ 选择后的应用侧 API 调用次数；$g=\mathrm{write}$ 时它服务于 write p95/p99，换成 read/fsync/close 时公式不变，不等价于 `strace -c total`。
- 对 native，API 调用通常会进入真实 libc/kernel/file-system 路径。
- 对 Tachyon，命中 `/tachyon` 或虚拟 fd 的 API 调用被 shim 消化，通常不再变成同名 kernel syscall。
- 因此同一坐标名在不同机制公式里的单位成本不同，不能把 native、`shm_only` 和 full Tachyon 强行合成一个 backend-agnostic 系数。

## 3. Native 机制公式

对 `native_posix`，单次目标事件延迟随机变量建模为：

$$
L_N(W\mid g)=A(W\mid g)+k_N^{T}M_N(W\mid g)+e_N(W\mid g)
$$

其中：

- $L_N(W\mid g)$ 是 native 在 $S_g$ 选择后的单次目标事件延迟随机变量，$T_{N,p}(W\mid g)=Q_p(L_N(W\mid g))$ 是其 p95/p99。当前 W2/F4 写延迟实验取 $g=\mathrm{write}$。
- $A(W\mid g)$ 是经 $S_g$ 选择后的应用/库层本身成本，例如 CFITSIO、用户态循环、buffer 准备。这部分不属于 POSIX 路径优化目标。
- $M_N(W\mid g)$ 是 native 下、经 $S_g$ 选择后的 API 调用次数随机列向量。
- $k_N$ 是 native API 成本系数列向量：

$$
k_N=k_b\mid_{b=N}
$$

$k_N^{T}M_N(W\mid g)$ 表示 native 前台 POSIX/kernel/file-system 路径成本。$k_{\mathrm{fsync},N}$、$k_{\mathrm{write},N}$、$k_{\mathrm{lseek},N}$ 等不必相等；一次 `fsync` 的成本通常远高于一次 `lseek`。

展开到调用次数后，native 公式就是：

$$
L_N(W\mid g)
\approx A(W\mid g)+\sum_{a\in\mathcal{A}}k_{a,N}\,m_{I_N,a,N}(W\mid g)+e_N(W\mid g).
$$

$e_N(W\mid g)$ 是剩余误差，包括调度抖动、cache 状态等未显式建模因素。

## 4. Tachyon 机制公式

Tachyon 的前台路径仍由应用 API 触发，但单位成本变成 shim 机制成本。Tachyon 前台 API 成本系数为 $k_T=k_b\mid_{b=T}$。

这里的 $k_{a,T}$ 代表 API $a$ 进入 Tachyon 前台 shim 后的合并成本。例如 $k_{\mathrm{write},T}$ 包含写入 shared memory、页状态更新、dirty 标记、epoch 更新、必要锁开销等；$k_{\mathrm{read},T}$、$k_{\mathrm{close},T}$、$k_{\mathrm{fsync},T}$ 则对应各自的 shim 路径成本。它们都不是同名 native syscall 的内核成本。

`shm_only` 是 Tachyon 前台路径的消融版本：

$$
L_S(W\mid g)=A(W\mid g)+k_T^{T}M_S(W\mid g)+e_S(W\mid g)
$$

即：

$$
L_S(W\mid g)
\approx A(W\mid g)+\sum_{a\in\mathcal{A}}k_{a,T}\,m_{I_S,a,S}(W\mid g)+e_S(W\mid g).
$$

full Tachyon 在 `shm_only` 基础上增加可靠性残余成本：

$$
L_T(W\mid g)=A(W\mid g)+k_T^{T}M_T(W\mid g)+R_T(W\mid g)+e_T(W\mid g)
$$

即：

$$
L_T(W\mid g)
\approx A(W\mid g)+\sum_{a\in\mathcal{A}}k_{a,T}\,m_{I_T,a,T}(W\mid g)+R_T(W\mid g)+e_T(W\mid g).
$$

其中：

- $L_S(W\mid g)$ 是 `shm_only` 的单次目标事件延迟随机变量，$T_{S,p}(W\mid g)=Q_p(L_S(W\mid g))$。
- $L_T(W\mid g)$ 是 full Tachyon 的单次目标事件延迟随机变量，$T_{T,p}(W\mid g)=Q_p(L_T(W\mid g))$。
- $R_T(W\mid g)$ 是 full Tachyon 相比 `shm_only` 多出的单次目标事件可靠性残余成本随机变量。

本文不直接假设 $R_T(W\mid g)$ 可由单独实验逐项观测。实际报告中使用 full Tachyon 与 `shm_only` 的分位数差作为其尾延迟影响的消融估计：

$$
\mathrm{ReliabilityTax}_{p}(W\mid g)=T_{T,p}(W\mid g)-T_{S,p}(W\mid g).
$$

如果需要进一步展开，可定义可靠性向量：

$$
Y_T(W\mid g)=
\begin{bmatrix}
\mathrm{local\_durable\_bytes} \\
\mathrm{manifest\_publish\_count} \\
\mathrm{remote\_closeout\_bytes} \\
\mathrm{fsync\_wait\_events} \\
\mathrm{close\_wait\_events} \\
\mathrm{backpressure\_wait\_events} \\
\mathrm{worker\_interference\_level}
\end{bmatrix}_{T}(W\mid g)
$$

以及系数列向量 $r_T$：

$$
R_T(W\mid g)=r_T^{T}Y_T(W\mid g)
$$

主文可以保留 $R_T(W\mid g)$ 作为合并随机变量；补充材料或后续实验可用 $r_T^{T}Y_T(W\mid g)$ 解释其来源。

## 5. 收益模型

先定义分位数结果：

$$
T_{b,p}(W\mid g)=Q_p(L_b(W\mid g)),\qquad b\in\{N,S,T\}.
$$

单次目标事件层面的随机收益为：

$$
\Delta L(W\mid g)
=L_N(W\mid g)-L_T(W\mid g)
=k_N^{T}M_N(W\mid g)-k_T^{T}M_T(W\mid g)-R_T(W\mid g)
 +\left[e_N(W\mid g)-e_T(W\mid g)\right].
$$

展开成调用次数和单位开销，就是：

$$
\Delta L(W\mid g)
\approx
\sum_{a\in\mathcal{A}}
\left[
k_{a,N}\,m_{I_N,a,N}(W\mid g)-k_{a,T}\,m_{I_T,a,T}(W\mid g)
\right]
-R_T(W\mid g)+e_\Delta(W\mid g).
$$

论文中报告的分位数收益定义为：

$$
\mathrm{Gain}_{p}(W\mid g)=T_{N,p}(W\mid g)-T_{T,p}(W\mid g)
=Q_p(L_N(W\mid g))-Q_p(L_T(W\mid g)).
$$

注意 $\mathrm{Gain}_{p}(W\mid g)$ 不是严格等于 $Q_p(\Delta L(W\mid g))$；分位数差和差值分位数一般不能交换。因此主文使用下面的消融可观测形式，而不是直接把随机收益分位数化。

上面的 $\Delta L(W\mid g)$ 不要求 native 与 Tachyon 的事件样本逐一配对；它只是两个随机延迟变量的差值模型。若进一步把 $M_N(W\mid g)$ 与 $M_T(W\mid g)$ 统一为同一个 $M(W\mid g)$，则使用了一个更强的耦合假设：两种机制下应用程序的目标事件序列和控制流是同构的，底层 I/O 机制只改变每个事件的开销，不改变应用发起哪些 API 调用、调用顺序和重试路径。

在这个耦合假设下，单次目标事件层面的机制差可写为：

$$
\Delta L(W\mid g)\approx \left(k_N-k_T\right)^T M(W\mid g)-R_T(W\mid g)+e_\Delta(W\mid g).
$$

也就是：

$$
\Delta L(W\mid g)
\approx
\sum_{a\in\mathcal{A}}
\left(k_{a,N}-k_{a,T}\right)m_{I,a}(W\mid g)
-R_T(W\mid g)+e_\Delta(W\mid g).
$$

其中 $\sum_{a\in\mathcal{A}}\left(k_{a,N}-k_{a,T}\right)m_{I,a}(W\mid g)$ 是前台 API 路径替换带来的随机收益，$R_T(W\mid g)$ 是 full Tachyon 为可靠性和异步后台工作付出的随机残余成本。

可观测消融形式：

$$
\begin{aligned}
\mathrm{FrontNet}_{p}(W\mid g)
&=T_{N,p}(W\mid g)-T_{S,p}(W\mid g) \\
&=Q_p(L_N(W\mid g))-Q_p(L_S(W\mid g)), \\
\mathrm{ReliabilityTax}_{p}(W\mid g)
&=T_{T,p}(W\mid g)-T_{S,p}(W\mid g) \\
&=Q_p(L_T(W\mid g))-Q_p(L_S(W\mid g)), \\
\mathrm{Gain}_{p}(W\mid g)
&=\mathrm{FrontNet}_{p}(W\mid g)-\mathrm{ReliabilityTax}_{p}(W\mid g).
\end{aligned}
$$

这个形式不要求直接估计 $A(W\mid g)$；在同一 workload/同一阶段对比中，应用层成本随机变量主要通过消融差分抵消。$\mathrm{FrontNet}_{p}(W\mid g)$ 是 native 与 `shm_only` 的分位数差，解释为 API 路径替换的可观测净收益；$\mathrm{ReliabilityTax}_{p}(W\mid g)$ 是 full Tachyon 与 `shm_only` 的分位数差，作为 $R_T(W\mid g)$ 对尾延迟影响的可观测估计，而不是声称 $Q_p(R_T(W\mid g))$ 与该差值严格相等。

## 6. 变量分类

因变量：

$$
T_{N,p}(W\mid g),\quad T_{S,p}(W\mid g),\quad T_{T,p}(W\mid g),\quad
\mathrm{Gain}_{p}(W\mid g),\quad \mathrm{FrontNet}_{p}(W\mid g),\quad
\mathrm{ReliabilityTax}_{p}(W\mid g),\quad
\mathrm{Speedup}_{p}(W\mid g)=\frac{T_{N,p}(W\mid g)}{T_{T,p}(W\mid g)}.
$$

基本观测量：

$$
m_{i,a,b}(W\mid g),\quad c_{i,a,j,b}(W\mid g).
$$

其中 $m_{i,a,b}(W\mid g)$ 是经 $S_g$ 选择后的事件 $i$ 内 API $a$ 的调用次数，$c_{i,a,j,b}(W\mid g)$ 是该事件内第 $j$ 次 API $a$ 调用的前台路径开销。实际低维报告通常不逐次拟合 $c_{i,a,j,b}(W\mid g)$，而是用经验单位开销 $k_{a,b}$ 近似。

自变量或随机输入：

$$
W,\quad S_g,\quad M_N(W\mid g),\quad M_S(W\mid g),\quad M_T(W\mid g),\quad R_T(W\mid g),\quad Y_T(W\mid g)\ \text{(如果展开可靠性项)}.
$$

系数：

$$
k_{a,N},\quad k_{a,T},\quad k_N,\quad k_T,\quad r_T\ \text{(如果展开可靠性项)}.
$$

这些系数不是自然常数；它们是在固定机器、固定实验配置、固定 workload 口径下的经验系数。主文通常不需要逐项拟合所有系数，只需要用消融结果估计合并后的 $\mathrm{FrontNet}$ 与 $\mathrm{ReliabilityTax}$。

隐含但被差分抵消或合并的项：

$$
A(W\mid g)\ \text{(应用/库层本身成本随机变量)},\quad
e_b(W\mid g)\ \text{(调度、cache、系统噪声等剩余误差随机变量)}.
$$

## 7. k-vector 微基准测量

具体测量流程见 `docs/review/API_K_VECTOR_MICROBENCH.md`。该 harness 使用 C++ fd-path 微基准控制 API 调用次数向量 $M$，再由 Python runner 对 `native_posix` 与 `shm_only` 分别拟合 $k_N$ 与 $k_T$：

$$
\min_{k_b\ge 0}\lVert M_b k_b-L_b\rVert_2^2,\qquad b\in\{N,S\}.
$$

这里 `shm_only` 只用于估计 Tachyon 前台路径成本 $k_T$，不触发 full Tachyon 的 local durable 和 remote closeout 工作。因此该微基准不估计 $R_T(W\mid g)$；$R_T(W\mid g)$ 仍通过 full Tachyon 与 `shm_only` 的宏观消融差值解释。

第一版微基准只覆盖无缓冲 fd-path POSIX API，故意排除 `fopen/fopen64` 和 stdio buffering。正式测量必须记录 `bytes_per_op`、`alignment_bytes`、`warmup_mode`、CPU governor、backend、case 集合与 solver 类型；若 `fit_summary.json` 中出现 `governor_warning`，该 run 只能作为 smoke 或工程排错证据，不应直接写入论文主结果。

`warmup_mode=cold` 拟合的是包含首次页分配、缺页中断和清零成本的冷路径系数。`warmup_mode=logical_4k` 会在正式计时前通过同一 fd 写接口按 4KiB 步长触碰目标逻辑范围，用于拟合排除瞬态初始化后的稳态前台成本。同一张表中不得混合这两种 $k$ 口径。

## 8. W2 代入

证据来源：

- `tests/benchmarks/runs/q1-w2-repro-64m-20260424-r1/results.csv`
- `tests/benchmarks/runs/q1-w2-repro-64m-clean-time-20260424-r1/logs/tachyon_clean_time.stdout.log`
- `tests/benchmarks/runs/q1-w2-repro-64m-clean-detail-20260424-r1/logs/tachyon_clean.strace_detail.log`

本节只是通用模型在 $g=\mathrm{write}$ 时的一个实例。令 $W_{\mathrm{W2}}=\mathrm{w2\_small\_random\_seek}$。

W2 write p95：

$$
\begin{aligned}
T_{N,p95}(W_{\mathrm{W2}}\mid \mathrm{write}) &= 38.425\ \mu s, \\
T_{S,p95}(W_{\mathrm{W2}}\mid \mathrm{write}) &= 1.347\ \mu s, \\
T_{T,p95}(W_{\mathrm{W2}}\mid \mathrm{write}) &= 3.873\ \mu s, \\
\mathrm{FrontNet}_{p95}(W_{\mathrm{W2}}\mid \mathrm{write}) &= 38.425-1.347=37.078\ \mu s, \\
\mathrm{ReliabilityTax}_{p95}(W_{\mathrm{W2}}\mid \mathrm{write}) &= 3.873-1.347=2.526\ \mu s, \\
\mathrm{Gain}_{p95}(W_{\mathrm{W2}}\mid \mathrm{write}) &= 37.078-2.526=34.552\ \mu s, \\
\mathrm{Speedup}_{p95}(W_{\mathrm{W2}}\mid \mathrm{write}) &= 38.425/3.873=9.92\times.
\end{aligned}
$$

W2 write p99：

$$
\begin{aligned}
T_{N,p99}(W_{\mathrm{W2}}\mid \mathrm{write}) &= 48.162\ \mu s, \\
T_{S,p99}(W_{\mathrm{W2}}\mid \mathrm{write}) &= 2.107\ \mu s, \\
T_{T,p99}(W_{\mathrm{W2}}\mid \mathrm{write}) &= 6.394\ \mu s, \\
\mathrm{FrontNet}_{p99}(W_{\mathrm{W2}}\mid \mathrm{write}) &= 48.162-2.107=46.055\ \mu s, \\
\mathrm{ReliabilityTax}_{p99}(W_{\mathrm{W2}}\mid \mathrm{write}) &= 6.394-2.107=4.287\ \mu s, \\
\mathrm{Gain}_{p99}(W_{\mathrm{W2}}\mid \mathrm{write}) &= 46.055-4.287=41.768\ \mu s, \\
\mathrm{Speedup}_{p99}(W_{\mathrm{W2}}\mid \mathrm{write}) &= 48.162/6.394=7.53\times.
\end{aligned}
$$

W2 的 native API/kernel 路径调用次数很高。64MiB W2 summary 中 native 侧观测到整个测量窗口内的聚合调用次数：

$$
C_{\mathrm{write},N}(\Omega_N)=25386,\quad
C_{\mathrm{lseek},N}(\Omega_N)=25321,\quad
C_{\mathrm{fsync},N}(\Omega_N)=27.
$$

clean Tachyon detail 只在 strace 口径下观测到 33 个文件相关 syscall；应用的高频 POSIX 调用被 shim 消化在用户态路径中。因此 W2 在 $W_{\mathrm{W2}}\mid \mathrm{write}$ 口径下的 $(k_N-k_T)^{T}M(W_{\mathrm{W2}}\mid \mathrm{write})$ 很大，显著大于 $R_T(W_{\mathrm{W2}}\mid \mathrm{write})$。

## 9. F4 代入

证据来源：

- `docs/review/paper_supplement_bundle/data/F4_realworld_write_p95_refactored.csv`

本节也是 $g=\mathrm{write}$ 的代入实例，不限制模型只能用于 write。令 $W_{\mathrm{F4}}=\mathrm{realworld\_write\_p95}$。F4 refactored write p95 使用 `source` 初始化排除后的 target/transform 写阶段：

$$
\begin{aligned}
T_{N,p95}(W_{\mathrm{F4}}\mid \mathrm{write}) &= 36.535\ \mu s, \\
T_{S,p95}(W_{\mathrm{F4}}\mid \mathrm{write}) &= 27.842\ \mu s, \\
T_{T,p95}(W_{\mathrm{F4}}\mid \mathrm{write}) &= 37.464\ \mu s, \\
\mathrm{FrontNet}_{p95}(W_{\mathrm{F4}}\mid \mathrm{write}) &= 36.535-27.842=8.693\ \mu s, \\
\mathrm{ReliabilityTax}_{p95}(W_{\mathrm{F4}}\mid \mathrm{write}) &= 37.464-27.842=9.623\ \mu s, \\
\mathrm{Gain}_{p95}(W_{\mathrm{F4}}\mid \mathrm{write}) &= 8.693-9.623=-0.929\ \mu s, \\
\mathrm{Speedup}_{p95}(W_{\mathrm{F4}}\mid \mathrm{write}) &= 36.535/37.464=0.975\times.
\end{aligned}
$$

解释：

- F4 的 write 事件仍有前台路径替换收益，$\mathrm{FrontNet}_{p95}(W_{\mathrm{F4}}\mid \mathrm{write})=8.693\ \mu s$。
- 但 full Tachyon 的可靠性残余成本为 $9.623\ \mu s$，略高于前台净收益。
- 因此最终 $\mathrm{Gain}_{p95}(W_{\mathrm{F4}}\mid \mathrm{write})<0$，表现为 full Tachyon write p95 略慢于 native。

这不否定热路径 syscall/API 压缩；它说明 F4 的 p95 结果由前台收益与可靠性残余成本共同决定。

## 10. 论文表述建议

推荐主文表述：

For a workload $W$, target event selector $S_g$, and percentile operator $Q_p$, native POSIX cost is modeled after event selection as

$$
L_N(W\mid g)=A(W\mid g)+k_N^{T}M_N(W\mid g)+e_N(W\mid g).
$$

Tachyon replaces the native POSIX/kernel path with a shared-memory front-end and pays an additional durability residual:

$$
L_T(W\mid g)=A(W\mid g)+k_T^{T}M_T(W\mid g)+R_T(W\mid g)+e_T(W\mid g).
$$

Therefore,

$$
\mathrm{Gain}_{p}(W\mid g)=Q_p(L_N(W\mid g))-Q_p(L_T(W\mid g)).
$$

中文解释：

Tachyon 的收益不是由系统调用数量单独决定，而是由 $S_g$ 选择后的目标事件口径下，API 路径替换收益与可靠性残余成本的差决定。W2 的 write 事件中 native API/kernel 路径强度高，所以收益显著；F4 的 write 事件中前台收益较小，且 full Tachyon 的可靠性残余成本接近或超过前台收益，因此 write p95 没有明显改善。若目标指标换成 read、fsync、close 或阶段级事件，只需要重新定义 $S_g$ 与 $\omega_i$，主公式不变。

### 10.1 R_T 微观闭环表述

`R_T(W\mid g)` 在本文主公式中仍作为可靠性残余随机变量存在，但当前已经有
独立的 hard-gate 微观闭环证据。详见：

- `docs/review/PERFORMANCE_MODEL_AND_EXPERIMENTS.md`
- `docs/review/PERFORMANCE_MEASUREMENT_THEORY.md`
- `tests/benchmarks/runs/rt-closure-mu-evict-20260426T204600Z-h12288-bp53`

该 run 的关键结论是：前台 backpressure wait 与 worker 端
`mu_evict_observed_mib_per_s` 闭合，而不是与 proxy/S3 上传速率
`mu_wan_observed_mib_per_s` 闭合。严格水位下界为 `high-low+1=10` 页；
实测批量释放为 12 页。代入实际释放页数后，单次 gate wait 预测与 shim
实测等待的残差为 0.53 到 0.71 ms。

因此论文中可将 $R_T$ 分成两层报告：

1. 宏观层：继续用
   $\mathrm{ReliabilityTax}_p=T_{T,p}-T_{S,p}$ 描述 full Tachyon 相对
   `shm_only` 的端到端残余影响。
2. 微观层：对 backpressure hard gate，使用

$$
T_{gate}
=\frac{\mathrm{page\_size}\cdot
\mathrm{evicted\_pages\_during\_episode}}
{\mu_{evict,observed}}
$$

解释单次阻塞等待。

该区分避免把 $R_T$ 错误摊入 $k_T$，也避免把 $\mu_{WAN}$ 错当作前台
gate reopen 的直接排空速率。

## 11. 使用边界

1. 不应把 `strace -c total` 直接当成 $M_b(W\mid g)$，因为它可能包含 `clock_nanosleep`、`sched_yield`、runner shell、telemetry 等非热路径噪声。本文的 $M_b(W\mid g)$ 必须按第 2 节定义；若报告汇总均值 $\mathbb{E}[M_b(W\mid g)]$，则只能在目标测量窗口 $\Omega_b(W)$ 内按被统计目标事件样本数 $N_b(W\mid g)$ 归一化。
2. W2 的 clean detail 口径应解释为“已初始化后应用热路径”，不包含 `source tachyon.env` 和 `run_shim.sh` 初始化。
3. F4 的 refactored 口径排除了 source FITS 初始化；主值来自 target/transform 写阶段。
4. $k_N$、$k_T$、$R_T(W\mid g)$ 只在固定实验口径下比较有意义，不能跨机器或跨协议直接外推。$k_b$ 是 $W\mid g$ 下的经验单位开销向量，已经包含该实验中的载荷大小分布、稳态 cache 状态和稳态并发开销；若 workload 发生明显相变，例如 block size、并发深度、cache hit rate 或后台压力跨越新的区间，应重新估计 $k_b$，而不是沿用旧系数。
5. 将 $M_N(W\mid g)$ 与 $M_T(W\mid g)$ 合并为 $M(W\mid g)$ 时，需要应用控制流不依赖底层 I/O 机制返回延迟。若应用存在基于延迟的 adaptive retry、timeout、backoff、prefetch 调整、batch size 调整或错误恢复路径，则两种机制下的事件序列可能不再同构，此时耦合假设会产生偏差，应回到未耦合形式 $k_N^T M_N(W\mid g)-k_T^T M_T(W\mid g)$。
