# Tachyon Performance Measurement Theory

生成时间: 2026-04-26
状态: theory document for future experiments

## 1. 目标与范围

本文给出 Tachyon 前台 API 单位开销向量 $k$ 与后台可靠性残余成本 $R_T$ 的统一测量理论。它服务于后续实验设计、论文图表解释和新 workload 性能预测，不替代具体 runner 的实践说明。

现有实践入口包括：

- `docs/review/API_K_VECTOR_MICROBENCH.md`: 记录 API $k$ 向量微基准的执行命令、正式 run 口径、artifact 字段和 warmup 细节。
- `docs/review/PERFORMANCE_API_VECTOR_MODEL.md`: 记录面向 workload 的 API 调用次数-开销模型。
- `docs/review/BACKPRESSURE_MECHANISM_CURRENT.md`: 记录当前共享内存页池背压机制。

本文回答三个理论问题：

1. 如何从受控微基准中提取 $k_N$ 与 $k_T$。
2. 如何用 $k^T M$ 解释前台路径收益。
3. 为什么 full Tachyon 的 $R_T$ 不能用静态向量代数解释，而需要流体队列模型。

符号约定：

- $N$ 表示 `native_posix` 机制。
- $S$ 表示 `shm_only` 消融机制。
- $T$ 表示 full Tachyon 机制。
- $k_N$ 是 native API 单位开销向量。
- $k_T$ 是 Tachyon 前台 API 单位开销向量；实践上由 `shm_only` 测量。
- $R_T$ 是 full Tachyon 相对纯前台路径额外承担的可靠性残余成本。

## 2. 总体延迟分解

对 workload $W$、目标事件类型 $g$ 和 backend $b$，先固定测量窗口 $\Omega_b(W)$。该窗口必须覆盖同一语义阶段，例如 benchmark 主体阶段、目标写阶段或某个明确的 API 事件集合。

令 $\mathcal{E}_b(W)$ 为窗口内捕获的所有应用层观测事件集合。定义事件选择算子 $S_g(\cdot)$：

$$
\mathcal{I}_b(W\mid g)=S_g(\mathcal{E}_b(W)).
$$

对 $\mathcal{I}_b(W\mid g)$ 中的单个事件样本 $i$，其延迟可写成：

$$
L_{i,b}(W\mid g)
=A_i(W\mid g)+P_{i,b}(W\mid g)+R_{i,b}(W\mid g)+e_{i,b}(W\mid g).
$$

其中：

- $A_i(W\mid g)$ 是应用和库层自身成本，例如循环控制、业务计算、buffer 准备和 CFITSIO 内部逻辑。
- $P_{i,b}(W\mid g)$ 是前台 API 路径成本。
- $R_{i,b}(W\mid g)$ 是可靠性残余成本。对 native 和 `shm_only`，通常取 $R_{i,N}=0$、$R_{i,S}=0$。对 full Tachyon，$R_{i,T}$ 包含 local durable、remote closeout、后台竞争、背压等待和同步边界泄漏。
- $e_{i,b}(W\mid g)$ 是未显式建模的残差，包括调度噪声、cache 状态突变、NUMA 影响、设备短时抖动和测量误差。

对 `native_posix`：

$$
L_N(W\mid g)=A(W\mid g)+k_N^T M_N(W\mid g)+e_N(W\mid g).
$$

对 `shm_only`：

$$
L_S(W\mid g)=A(W\mid g)+k_T^T M_S(W\mid g)+e_S(W\mid g).
$$

对 full Tachyon：

$$
L_T(W\mid g)=A(W\mid g)+k_T^T M_T(W\mid g)+R_T(W\mid g)+e_T(W\mid g).
$$

这里的关键区分是：$k^T M$ 是前台路径项，$R_T$ 是后台可靠性残余项。二者的数学结构不同，不能把 $R_T$ 平均摊入每个 API 的 $k_T$ 后仍宣称它是纯前台成本。

## 3. API 调用次数向量与单位开销

设 Tachyon 当前关注的 fd-path API 集合为：

$$
\mathcal{A}=
\{\mathrm{open},\mathrm{open64},\mathrm{read},\mathrm{write},
\mathrm{lseek},\mathrm{lseek64},\mathrm{close},\mathrm{fsync},
\mathrm{fdatasync},\mathrm{unlink},\mathrm{unlinkat},\mathrm{remove},
\mathrm{access},\mathrm{fstat},\mathrm{fstat64},\mathrm{stat}\}.
$$

stdio 缓冲 API 如 `fopen`、`fwrite`、`fread` 可在模型层扩展，但第一轮 $k$ 微基准不直接纳入。原因是 stdio 会在 libc 用户态 buffer 中重排底层 `read/write` 次数和时点，容易把库层成本 $A$ 混入 API 路径成本 $k$。

对事件样本 $i$，定义 API $a$ 在归因区间 $\omega_i$ 内的调用次数：

$$
m_{i,a,b}(W\mid g)=C_{a,b}(\omega_i).
$$

若直接写每一次调用的真实成本，可得：

$$
P_{i,b}(W\mid g)
=\sum_{a\in\mathcal{A}}\sum_{j=1}^{m_{i,a,b}(W\mid g)}
c_{i,a,j,b}(W\mid g).
$$

为了得到可解释的低维模型，用经验单位开销 $k_{a,b}$ 近似该 API 在固定实验口径下的平均贡献：

$$
P_{i,b}(W\mid g)\approx
\sum_{a\in\mathcal{A}}k_{a,b}m_{i,a,b}(W\mid g).
$$

把各 API 调用次数排列成列向量 $M_b(W\mid g)$，把单位开销排列成列向量 $k_b$，则：

$$
k_b^T M_b(W\mid g)
=\sum_{a\in\mathcal{A}}k_{a,b}m_{i,a,b}(W\mid g).
$$

$k_{a,b}$ 不是自然常量。它是固定机器、固定 payload、固定 alignment、固定 warmup、固定并发和固定 backend 配置下的经验系数。它吸收了该实验口径中的访问局部性、cache 稳态、内存带宽竞争、锁竞争和控制路径状态。改变这些条件就等价于改变 $k$ 的定义域。

## 4. 微基准实验口径控制

微基准测试的目标是在隔离环境中高频执行受控系统路径，控制调用次数矩阵 $M$，降低应用固有成本 $A$ 和随机误差 $e$ 对 $k$ 估计的影响。

测量前必须固定以下变量：

- 运行模式：使用 `shm_only` 测量 Tachyon 前台路径，使可靠性残余项满足 $R_T=0$。
- 应用层噪声：使用纯 C/C++ benchmark，剔除业务计算，使 $A$ 主要剩下循环控制、计时边界和必要数据准备。
- warmup 口径：正式测量前通过系统自身接口预热目标逻辑范围，使文件状态、页状态、指令路径和分支预测进入稳态。预热时间记录但不进入正式计时窗口。
- payload 与 alignment：例如固定为 $4096$ B payload 与 $4096$ B alignment。跨页、非对齐和不同 block size 产生的是另一组 $k$。
- CPU 频率与环境：微秒级 $k$ 对 CPU governor、noisy neighbor、NUMA 和后台进程敏感，正式数据必须记录环境口径。
- 并发度：单线程 $k$ 不能直接代入多线程 workload。若目标 workload 的瓶颈包含锁竞争和内存总线压力，微基准必须用对应并发度重新测量。

## 5. 单维隔离测量

理想情况下，每次实验只让调用次数向量 $M$ 中一个维度非零。以测量 $k_{\mathrm{write},T}$ 为例，设计执行 $N$ 次 `write` 调用的循环。

设正式窗口总时间为 $L_{\mathrm{total}}$，空循环或基准循环时间为 $L_{\mathrm{baseline}}$。若仅 `write` 维度非零，则：

$$
L_{\mathrm{total}}
=L_{\mathrm{baseline}}+N\cdot k_{\mathrm{write},T}+e.
$$

因此：

$$
k_{\mathrm{write},T}
=\frac{L_{\mathrm{total}}-L_{\mathrm{baseline}}}{N}.
$$

该公式成立需要满足：

1. 编译器不能消除循环或重排关键路径，因此 benchmark 需要在基准循环和正式循环中加入编译器内存屏障。
2. $N$ 必须足够大，使 $e/N$ 相对较小。
3. 正式窗口内不能包含 cold allocation、首次缺页、首次文件结构创建等一次性成本，除非实验目标明确是 cold-k。
4. `Clock::now()` 不应插入每一次 API 调用内部；否则计时指令本身会污染亚微秒级 API 成本。正式 $k$ 口径只在批量窗口前后计时。

### 5.1 计时开销处理

当前 harness 并不是不做空循环差分，而是只做批量窗口级差分。C++ benchmark 对同一个 case 记录：

$$
L_{\mathrm{net}}(N)
=L_{\mathrm{measured}}(N)-L_{\mathrm{baseline}}(N).
$$

其中 $L_{\mathrm{baseline}}(N)$ 是 $N$ 次空循环与 compiler barrier 的总时间，$L_{\mathrm{measured}}(N)$ 是同样循环结构中执行目标 API 的总时间。这样，循环控制、compiler barrier 和批量窗口边界上的两次计时调用主要通过差分抵消；剩余误差再被 $N$ 摊薄。

不采用“每次 API 前后调用 `Clock::now()`，再跑逐次空计时循环相减”的原因是：逐次计时只能近似扣除 `Clock::now()` 的平均耗时，不能消除计时动作对被测路径本身的扰动。每次 API 前后的计时会改变指令流水、分支预测、cache 驻留和样本记录内存写入；这些影响会与真实 API 路径交织在一起，尤其会污染 Tachyon 这类亚微秒级共享内存前台路径。

因此正式 $k$ 测量只允许：

$$
\mathrm{now} \rightarrow \underbrace{\mathrm{API},\ldots,\mathrm{API}}_{N\ \mathrm{次}}
\rightarrow \mathrm{now},
$$

而不使用：

$$
\underbrace{\mathrm{now}\rightarrow\mathrm{API}\rightarrow\mathrm{now}}_{N\ \mathrm{次}}.
$$

在分布图口径中，进一步对多个 batch size 拟合：

$$
L_{\mathrm{net}}(N)=\alpha+\beta N+\epsilon.
$$

这里截距 $\alpha$ 吸收固定计时边界、固定 setup 残差和少量批量级常量成本；单位 API 成本取斜率 $\beta$，再进入每个 repeat 的 NNLS 求解。

## 6. 多维联合拟合

许多 API 无法完全隔离。例如 `open_only` 循环必然包含 `close`，`fsync` case 通常包含前置 `write`，`read` 需要已有文件内容。对这类路径，必须使用联合拟合。

构造 $S$ 个微基准 case。对 case $s$，记录净耗时 $L_s$ 和 API 调用次数向量 $M_s$：

$$
L_s \approx k^T M_s+e_s.
$$

堆叠所有 case 后得到：

$$
L \approx M k+e.
$$

估计 $k$ 时求解非负最小二乘问题：

$$
\hat{k}
=\arg\min_{k\ge0}\lVert Mk-L\rVert_2^2.
$$

使用 NNLS 的原因是 API 单位成本在物理意义上不应为负。若设计矩阵列相关，普通最小二乘可能把某些 API 的成本解释成负数，再由其他 API 吸收误差，这会破坏模型解释性。

设计 case 时必须避免完全共线。例如：

- `open_only` 产生 `open + close`。
- `close_only` 单独产生 `close`。
- 两者共同使 solver 能拆分 $k_{\mathrm{open}}$ 与 $k_{\mathrm{close}}$。

因此正式 $k$ 向量中的 `open` 不是简单把 `open_only` 当作 open 成本，而是在矩阵中用 `open_only` 与 `close_only` 共同分离：

$$
L_{\mathrm{open\_only}}
\approx N_{\mathrm{open}}\cdot k_{\mathrm{open}}
+N_{\mathrm{close}}\cdot k_{\mathrm{close}}.
$$

$$
L_{\mathrm{close\_only}}
\approx N_{\mathrm{close}}\cdot k_{\mathrm{close}}.
$$

同步 API 同理：

$$
L_{\mathrm{fsync\ case}}
\approx N_{\mathrm{write}}\cdot k_{\mathrm{write}}
+N_{\mathrm{fsync}}\cdot k_{\mathrm{fsync}}.
$$

这比手写差分更稳健，因为所有 case 的误差会在同一个优化问题中统一分配。

## 7. $k$ 分布与不确定性

单次 full-run 只能给出一个点估计 $\hat{k}$。若需要画分布图或估计置信区间，不能使用逐次 API 计时，因为每次调用前后插入 `Clock::now()` 会改变被测路径。

更合适的方法是多批次批量拟合：

1. 选择多个 batch size，例如 $100,500,1000,5000$。
2. 对每个 batch size 运行同一组 case，仍只在批量窗口前后计时。
3. 对每个 case 的 $(N,L_{\mathrm{net}})$ 做线性拟合，得到该 case 的单位斜率。
4. 对每个 repeat，把所有 case 的斜率组成观测向量，再构造设计矩阵并求解一次 NNLS。
5. 每个 repeat 得到一个完整的 $\hat{k}^{(r)}$，所有 repeat 形成 $k$ 的经验分布。

第 4 步很重要。对于 `open`、`fsync` 这类耦合 API，不应在分布图中手写：

$$
\hat{k}_{\mathrm{open}}
=\hat{k}_{\mathrm{open\_only}}-\hat{k}_{\mathrm{close}}.
$$

更稳健的口径是每个 repeat 都解一次：

$$
\hat{k}^{(r)}
=\arg\min_{k\ge0}\lVert M^{(r)}k-L^{(r)}\rVert_2^2.
$$

这样分布图与正式 $k$ 向量使用同一种数学估计器。`open` 这类派生维度的分布宽度才主要反映机制波动，而不是两个独立斜率相减后放大的估计误差。

分布图的解释边界：

- 它展示的是 $\hat{k}$ 估计值在 repeat 间的稳定性，不是单次 API latency 分布。
- 若 repeat 数很少，拟合 CDF 只能作为可视化辅助，不能过度解释尾部形状。
- 若某个 API 的绝对值很小，纳秒级扰动会造成较大的相对波动，需要同时报告绝对范围。

## 8. API 类型与测量策略

不同 API 的数据面和控制面属性不同，测量策略也不同。

### 8.1 控制面 API

`lseek`、`fstat`、`stat`、`access` 等 API 主要体现控制面路径。它们通常没有大 payload 拷贝，但可能访问 fd 表、inode/dentry 状态、Tachyon 文件表或元数据锁。

测量要求：

- 对同一文件描述符或同一路径执行高频调用。
- 确保 fd/path 已经稳定存在。
- 防止 open fd 数量达到系统或 Tachyon 配额上限。
- 对路径类 API，需要避免首次路径解析和首次元数据创建混入 warm-k。

### 8.2 数据面 API

`read` 和 `write` 受 payload、alignment、跨页行为和内存拷贝路径影响。它们的 $k$ 必须按目标 workload 的 block size 与对齐方式测量。

测量要求：

- 固定 `bytes_per_op`。
- 固定 `alignment_bytes`。
- 通过 `logical_4k` 或其他明确 warmup 口径预热逻辑页。
- 避免正式窗口内触发共享内存池耗尽和强制回收；否则测到的是 $k_T+R_T$，不是纯前台 $k_T$。

### 8.3 生命周期 API

`open`、`open64`、`close`、`unlink`、`remove` 这类 API 容易涉及文件表创建、fd 分配、路径状态和资源释放。它们通常比 `write` 更容易出现 repeat 间波动。

测量要求：

- 明确 case 是否包含伴随 API。例如 `open_only` 实际包含 `open + close`。
- 使用设计矩阵分离耦合 API。
- 提高文件表容量配置，避免配额错误被误认为性能波动。

### 8.4 同步 API

`fsync` 与 `fdatasync` 包含同步语义。它们通常需要在写入特定数据量后调用，然后通过联合拟合扣除 `write` 成本。

测量要求：

- 预热阶段必须清理首次同步的脏页负担。
- 正式窗口中的同步数据量必须固定。
- 在 `shm_only` 下，测得的是 Tachyon 前台同步路径成本，不代表 full Tachyon 的远端提交完成时间。

## 9. 从 $k^T M$ 到宏观收益

测得 $k_N$ 与 $k_T$ 后，可以把真实 workload 的调用次数向量 $M(W\mid g)$ 代入：

$$
\Delta P(W\mid g)
\approx (k_N-k_T)^T M(W\mid g).
$$

若应用层成本 $A$ 在两种机制下近似相同，且 full Tachyon 的 $R_T$ 不进入目标事件窗口，则前台收益应主要由 $\Delta P$ 解释。

实际观测差值可写为：

$$
\Delta L(W\mid g)
=L_N(W\mid g)-L_S(W\mid g)
\approx (k_N-k_T)^T M(W\mid g)+e_\Delta(W\mid g).
$$

其中：

$$
e_\Delta(W\mid g)=e_N(W\mid g)-e_S(W\mid g)+\Delta A(W\mid g).
$$

验证时需要报告残差：

$$
\mathrm{Residual}(W\mid g)
=\Delta L_{\mathrm{observed}}(W\mid g)
-(k_N-k_T)^T M(W\mid g).
$$

若残差落在重复实验误差范围内，说明 API 路径成本降低足以解释前台收益。若残差很大，需要检查：

- workload 的 $M(W\mid g)$ 是否使用了同一测量窗口。
- $k$ 的 payload、alignment、warmup 和并发口径是否匹配。
- 是否存在 $R_T$ 或后台干扰进入了目标事件窗口。
- 是否存在非线性 cache、锁竞争或调度效应。

## 10. 为什么 $R_T$ 需要流体队列模型

前台开销 $k^T M$ 是静态向量代数：一个事件调用了多少 API，每类 API 单位成本是多少，二者相乘求和。

$R_T$ 不具备这种结构。它不是均匀附着在每次 API 调用上的固定成本，而是由共享内存页池水位、后台排空速率和高低水位门控共同决定。当前 Tachyon 背压机制满足：

$$
used\_pages \ge high \Rightarrow \text{前台进入等待}
$$

$$
used\_pages < low \Rightarrow \text{worker 打开 gate 并唤醒前台}.
$$

因此 $R_T$ 更适合用流体队列模型描述。

定义：

- $C$：共享内存页池总容量，单位为 byte。
- $\theta_{high}$：进入限流的高水位比例。
- $\theta_{low}$：解除限流的低水位比例。
- $\lambda_{in}$：前台在不受背压限制时的数据产生率，单位为 byte/s。
- $\mu_{WAN}$：远端对象存储上传、proxy upstream 或 remote closeout 的实际速率，单位为 byte/s。
- $\mu_{evict}$：worker 通过 clean reclaim、local durable stage、uploaded-clean release 或 closeout 等路径使 `used_pages` 下降的有效页池释放速率，单位为 byte/s。
- $\mu_{out}$：仅作为泛称使用。正式 $R_T$ gate 预测必须显式说明它指的是 $\mu_{WAN}$ 还是 $\mu_{evict}$。

这一区分来自当前 Tachyon 的分层异步释放架构。传统同步透传模型中，前台
gate 的 reopen 直觉上受远端对象存储带宽 $\mu_{WAN}$ 控制；但 Tachyon
允许 worker 先把页面推进到本地 durable 或 clean-reclaimable 状态，再由
后台继续完成远端持久化。因此，前台单次 hard gate 等待的直接物理量是
$\mu_{evict}$，不是 proxy 观测到的 $\mu_{WAN}$。$\mu_{WAN}$ 仍然决定长期
远端积压和后台 drain 压力；若本地 durable / clean release 空间被耗尽，
$\mu_{evict}$ 也会退化或进入 `EXPLICIT_FAIL`。但在一个尚未耗尽本地释放
层级的 burst 窗口内，二者可以显著不同。

可释放水位区间为：

$$
\Delta C=C(\theta_{high}-\theta_{low}).
$$

当前代码实现必须作为该模型的锚点。shim 在 `used_pages >= high` 时进入
`THROTTLED`，在 `used_pages < low` 时重新打开 gate；worker 侧也只在
`used_pages < low` 时发布 open 通知。因此当前 Tachyon 的背压等待不是
“释放当前写入所需空间后立即唤醒”的 $D_{needed}$ 模型，而是高低水位
门控模型。若将水位写成离散页数，则正式实验应同时报告连续流体近似和
离散 gate 边界：

代码锚点必须在实验报告中显式保留：

- `src/shim/shim.cpp` 中 `wait_for_backpressure_gate_open_impl()` 在
  `used_pages >= high_watermark_pages` 时把 gate 从 `OPEN` 推进到
  `THROTTLED`。
- 同一函数只在 `used_pages < low_watermark_pages` 时把 gate 从
  `THROTTLED` 重新推进到 `OPEN`。
- `src/worker/pressure_authority.cpp` 中
  `maybe_notify_backpressure_gate_open()` 在 `used_pages >= low_watermark_pages`
  时直接返回，只有 `used_pages < low_watermark_pages` 才发布 open 通知。

因此正式 $R_T$ 实验必须把 hard gate 的排空体积作为预测对象。任何基于
“当前写入块所需空间” $D_{needed}$ 的单次唤醒假设，都只能用于讨论未来
实现变体，不能作为当前 Tachyon 的闭环预测公式。

$$
T_{block,fluid}
=\frac{\mathrm{page\_size}\cdot(high\_pages-low\_pages)}
{\mu_{evict}}.
$$

由于 reopen 条件是严格的 `used_pages < low`，离散页数的保守口径为：

$$
T_{block,gate}
=\frac{\mathrm{page\_size}\cdot(high\_pages-low\_pages+1)}
{\mu_{evict}}.
$$

实际单次 wait 均值应与这一区间对齐，而不是与 $D_{needed}/\mu_{evict}$
对齐，除非后续实现改为按单次分配需求唤醒。

## 11. $R_T$ 的两种状态

### 11.1 稳态非阻塞区

若：

$$
\lambda_{in}\le \mu_{evict},
$$

则后台排空速度不低于前台产生速度，页池水位不会持续爬升到高水位。此时：

$$
R_T(W\mid g)\approx 0.
$$

full Tachyon 退化为：

$$
L_T(W\mid g)\approx A(W\mid g)+k_T^T M_T(W\mid g)+e_T(W\mid g).
$$

### 11.2 周期阻塞区

若：

$$
\lambda_{in}>\mu_{evict},
$$

则页池水位会周期性触及高水位，前台被迫等待后台排空至低水位。

从低水位填充到高水位的时间为：

$$
T_{fill}
=\frac{\Delta C}{\lambda_{in}-\mu_{evict}}.
$$

触及高水位后，前台停止继续消耗页池，后台从高水位排空至低水位的时间为：

$$
T_{block}
=\frac{\Delta C}{\mu_{evict}}.
$$

总周期为：

$$
T_{cycle}=T_{fill}+T_{block}.
$$

前台事件落入阻塞窗口的概率近似为：

$$
P_{block}
=\frac{T_{block}}{T_{cycle}}
=1-\frac{\mu_{evict}}{\lambda_{in}}.
$$

这个式子说明：只要 $\lambda_{in}$ 明显高于 $\mu_{evict}$，尾部分位数很容易命中阻塞区。

## 12. $R_T$ 与分位数预测

对目标分位数 $p$，若：

$$
P_{block}<1-p,
$$

则 $p$ 分位事件大概率仍落在非阻塞填充阶段，可靠性残余对该分位数的影响接近零：

$$
Q_p(R_T(W\mid g))\approx 0.
$$

若：

$$
P_{block}\ge 1-p,
$$

则 $p$ 分位事件会命中阻塞区，可靠性残余的量级由排空时间决定：

$$
Q_p(R_T(W\mid g))\approx T_{block}.
$$

因此：

- 对 p50，只有当 $P_{block}\ge 0.5$ 时，中位数才会被背压显著抬高。
- 对 p95，只要 $P_{block}\ge 0.05$，尾延迟就可能捕获阻塞。
- 对 p99，只要 $P_{block}\ge 0.01$，极尾部就可能被 $R_T$ 主导。

这解释了为什么减少系统调用能显著改善某些热路径微基准，却不必然改善连续大写 workload 的 p95。若 $\lambda_{in}$ 远大于 $\mu_{evict}$，p95 观测到的是 $T_{block}$ 量级的等待，而不是微秒级的 $k_T$ 优化。

## 13. $\lambda_{in}$、$\mu_{WAN}$ 与 $\mu_{evict}$ 的测量

$\lambda_{in}$ 应代表“前台在没有背压阻塞时的理想数据产生率”。可由两种方式估计：

1. 用 `shm_only` 宏观消融 run 直接测量前台完成吞吐。
2. 用 $k_T^T M$ 推导单事件前台时间，再计算：

$$
\lambda_{in}
=\frac{\mathrm{DataSize}_{event}}
{A(W\mid g)+k_T^T M_T(W\mid g)}.
$$

若 $A$ 难以单独测量，可用 `shm_only` 的前台完成时间作为 $A+k_T^T M$ 的实测代理。

连续写入 workload 可能具有 bursty 特征，因此正式报告中应区分：

$$
\lambda_{in,avg}
=\frac{\mathrm{logical\_write\_bytes}}
{\mathrm{foreground\_completion\_seconds}}
$$

和由前台写入阶段分段估计的 $\lambda_{in,peak}$。若 runner 只能稳定得到
$\lambda_{in,avg}$，则 $P_{block}$ 与 $T_{fill}$ 的结论必须标注为
“平均流体模型”。若采集到分段前台速率，则应优先用
$\lambda_{in,peak}$ 判断 burst 区间是否会触发局部背压，即使
$\lambda_{in,avg}\le\mu_{evict}$。

$\mu_{WAN}$ 代表远端持久化或上传链路的实际速率，不是配置带宽。它可以由以下观测得到：

- worker 上传字节数除以后台对象完成时间。
- throttle proxy 记录的实际 upstream bytes 与 elapsed time。
- full Tachyon run 中 background object-store completion 或 backend drain 字段。

$\mu_{WAN}$ 用于解释长期 remote backlog、后台 drain after foreground 和
远端持久化边界。若网络限速工具只限制 socket 出口，而本地 TCP buffer
或 LocalStack CPU 成为瓶颈，则应优先使用观测到的 $\mu_{WAN}$，而不是
配置的限速值。

$\mu_{evict}$ 代表前台 hard gate reopen 所依赖的有效页池释放速率。它
不能从 proxy upstream bytes 自动推出，必须由 worker 在 pressure episode
内直接记录：

- `gate_episode_duration_ns`：从进入 `THROTTLED` 到发布 notify-open 的时间。
- `evicted_pages_during_gate_episode`：该 episode 内使页池重新满足
  `used_pages < low` 的有效释放页数。
- `notify_open_source`：触发释放的主路径，例如 clean reclaim、
  uploaded-clean release、local durable stage 或 remote closeout。

对应观测值为：

$$
\mu_{evict,observed}
=\frac{\mathrm{page\_size}\cdot
\mathrm{evicted\_pages\_during\_gate\_episode}}
{\mathrm{gate\_episode\_duration}}.
$$

若当前 runner 只有 proxy 或 S3 upload 吞吐，则它只能报告
$\mu_{WAN,observed}$，不能用来直接闭合前台 gate 等待公式。此时可把
proxy-based $T_{block}$ 作为“若前台强同步等待 WAN 上传”的反事实上界，
而不是 Tachyon 分层异步释放机制下的直接预测值。

## 14. $R_T$ 的实证估计口径

实践中 $R_T$ 可用两类实验估计。

### 14.1 宏观消融口径

在同一 workload、同一测量窗口和同一目标事件类型 $g$ 下，比较 full Tachyon 与 `shm_only`：

$$
\mathrm{ReliabilityTax}_p(W\mid g)
=Q_p(L_T(W\mid g))-Q_p(L_S(W\mid g)).
$$

该值包含 local durable、remote closeout、后台资源竞争、背压等待和同步边界差异，是最直接的端到端残余观测。

### 14.2 背压流体模型口径

通过受控实验改变 $\mu_{WAN}$ 或压力恢复路径，并记录：

- $\lambda_{in}$。
- $\mu_{WAN}$。
- $\mu_{evict}$。
- $\theta_{high}$ 与 $\theta_{low}$。
- `backpressure_wait_episode_count`。
- `backpressure_wait_ns_total`。
- `backpressure_wait_ns_max`。
- foreground completion 与 backend drain 时间。

然后用：

$$
T_{block}
=\frac{C(\theta_{high}-\theta_{low})}{\mu_{evict}}
$$

和：

$$
P_{block}
=1-\frac{\mu_{evict}}{\lambda_{in}}
$$

预测阻塞概率与阻塞量级，并与实际 wait episode 对齐。正式报告中应把
上式的分母写成 $\mu_{evict}$；若仍写 $\mu_{out}$，必须在图注或表头
中明确 $\mu_{out}\equiv\mu_{evict}$，不能混用为 $\mu_{WAN}$。

### 14.3 正式 $R_T$ 闭环实验口径

正式闭环实验必须同时包含宏观消融和内部背压遥测，不能只跑 full
Tachyon 的限速组。最小实验矩阵为：

1. 固定 workload $W$、目标事件 $g$、输入规模、page size、pool size、
   high/low watermark、warmup 和机器环境。
2. 跑 `shm_only` baseline，得到 $Q_p(L_S(W\mid g))$。
3. 跑 full Tachyon calibration，得到无受控限速下的
   $\lambda_{in,avg}$，并尽可能估计 $\lambda_{in,peak}$。
4. 通过 throttle proxy 或网络整形控制 $\mu_{WAN}$，至少覆盖：
   $\mu_{WAN}>\lambda_{in}$、$\mu_{WAN}\approx0.9\lambda_{in}$、
   $\mu_{WAN}\approx0.7\lambda_{in}$、$\mu_{WAN}\approx0.5\lambda_{in}$。
   该步骤制造远端 drain 压力，但不等价于直接设定 $\mu_{evict}$。
5. 每个速率档至少重复 3 次，正式论文图表优先使用 5 次或更多重复。

每个 full Tachyon 速率档必须记录：

- `lambda_in_avg_mib_per_s`。
- `lambda_in_peak_mib_per_s`，若无法稳定估计则留空并声明平均模型。
- `mu_wan_configured_mib_per_s`。
- `mu_wan_observed_mib_per_s`。
- `mu_evict_observed_mib_per_s`。
- `page_size_bytes`。
- `high_pages` 与 `low_pages`。
- `logical_write_bytes`。
- `gate_episode_duration_ns`。
- `evicted_pages_during_gate_episode`。
- `notify_open_source`。
- `backpressure_wait_episode_count`。
- `backpressure_wait_ns_total`。
- `backpressure_wait_ns_max`。
- `write_p95_us` 与 `write_p99_us`。
- `foreground_completion_seconds`。
- `background_object_store_completion_seconds`。
- `backend_drain_after_foreground_seconds`。
- `sync_wait_seconds`。

为了避免假阴性，正式 run 必须证明 workload 足以击穿页池水位。最低验收口径为：

$$
\mathrm{logical\_write\_bytes}
\ge 3\cdot \mathrm{page\_size}\cdot high\_pages.
$$

若该条件不满足，`backpressure_wait_episode_count=0` 不能被解释为
$R_T\approx0$，只能标注为 `insufficient_pool_penetration`。

内部 wait 观测定义为：

$$
T_{wait,observed,mean}
=\frac{\mathrm{backpressure\_wait\_ns\_total}}
{\mathrm{backpressure\_wait\_episode\_count}}.
$$

若 `backpressure_wait_episode_count=0`，该项不定义；此时只允许报告
“未观测到 wait episode”，不能计算单次等待均值。

端到端可靠性 tax 定义为：

$$
\mathrm{ReliabilityTax}_p(W\mid g,\mu_{WAN},\mu_{evict})
=Q_p(L_T(W\mid g,\mu_{WAN},\mu_{evict}))-Q_p(L_S(W\mid g)).
$$

预测项按第 12 节的分位数规则生成：

$$
\widehat{R}_{T,p,fluid}=
\begin{cases}
0, & P_{block}<1-p,\\
T_{block,fluid}, & P_{block}\ge1-p,
\end{cases}
$$

$$
\widehat{R}_{T,p,gate}=
\begin{cases}
0, & P_{block}<1-p,\\
T_{block,gate}, & P_{block}\ge1-p.
\end{cases}
$$

最终残差报告为：

$$
residual_{p,fluid}
=\mathrm{ReliabilityTax}_p-\widehat{R}_{T,p,fluid},
$$

$$
residual_{p,gate}
=\mathrm{ReliabilityTax}_p-\widehat{R}_{T,p,gate}.
$$

闭环成立需要同时满足三类证据：

1. 随着 $\mu_{evict}/\lambda_{in}$ 降低，$P_{block}$ 单调升高；同时报告
   $\mu_{WAN}$ 以解释远端积压和后台 drain。
2. `backpressure_wait_episode_count`、`backpressure_wait_ns_total` 和
   `backpressure_wait_ns_max` 随阻塞档位增强而升高。
3. $\mathrm{ReliabilityTax}_p$ 从接近 0 过渡到
   $T_{block,fluid}$ 与 $T_{block,gate}$ 的量级区间，且残差不随限速强度
   非线性放大。

若宏观 tax 明显增加但内部 wait episode 不增加，应检查 $R_T$ 是否落在
close、foreground completion、backend drain 或 sync wait 窗口，而不是
write 事件窗口。若内部 wait episode 增加但 write p95/p99 没有变化，则
说明目标分位数没有命中阻塞窗口，或 $P_{block}<1-p$。

闭环证据链由三层互相约束：

- 变量隔离层：`shm_only` baseline 给出
  $Q_p(L_S(W\mid g))$，它是 $A+k_T^TM$ 的实测代理，并排除了 full
  Tachyon 的后台网络、worker closeout 与背压等待。它不能省略，否则
  $\mathrm{ReliabilityTax}_p$ 没有绝对基线。
- 内部物理层：`backpressure_wait_ns_total` 与
  `backpressure_wait_episode_count` 给出实际进入 hard gate 的总等待时间
  和 episode 数，二者的商必须与基于 $\mu_{evict,observed}$ 的
  $T_{block,fluid}$ 到 $T_{block,gate}$ 区间同量级。
- 外部统计层：full Tachyon 与 `shm_only` 的端到端分位数差值给出
  $\mathrm{ReliabilityTax}_p$。该值应在 $P_{block}\ge1-p$ 的档位进入
  $T_{block}$ 量级，在 $P_{block}<1-p$ 的档位接近 0。

残差判读采用稳定性而不是单点相等作为验收标准。真实机器上的
$residual_{p,fluid}$ 与 $residual_{p,gate}$ 会包含 TCP buffer 驻留、
线程唤醒、上下文切换、CPU 时钟抖动、LocalStack 或对象存储短时波动等
固定误差。若残差在不同 $\mu_{evict}$ 档位下保持小且近似稳定，可以认为
宏观性能劣化主要由可预测的高低水位背压机制解释。若残差随限速增强而
非线性放大，则说明模型缺少额外变量，例如后台线程池饱和、代理限速与
真实释放速率不一致、测量窗口错位、或目标事件 $g$ 未覆盖实际等待位置。

## 15. 整体预测工作流

预测一个新 workload 的性能时，按以下顺序执行：

1. 固定测量窗口 $\Omega_b(W)$ 与目标事件 $g$。
2. 采集 workload 的调用次数向量 $M(W\mid g)$。
3. 在相同 payload、alignment、warmup 和并发口径下测量 $k_N$ 与 $k_T$。
4. 计算前台理论收益：

$$
\Delta P(W\mid g)\approx(k_N-k_T)^T M(W\mid g).
$$

5. 用 `shm_only` 或 $k_T^T M$ 估计 $\lambda_{in}$。
6. 用 full Tachyon 或受控 throttle 实验分别测量 $\mu_{WAN}$ 与
   $\mu_{evict}$；若缺少 worker episode telemetry，只能报告
   $\mu_{WAN}$ 与 proxy-based 反事实上界。
7. 若 $\lambda_{in}\le\mu_{evict}$，预测 full Tachyon 主要由前台替换收益控制。
8. 若 $\lambda_{in}>\mu_{evict}$，计算 $P_{block}$ 与 $T_{block}$，判断目标分位数是否会被 $R_T$ 主导。
9. 报告残差：

$$
e_{\Delta}
=\Delta L_{\mathrm{observed}}
-\Delta P_{\mathrm{predicted}}
-\Delta R_{T,\mathrm{predicted}}.
$$

残差不是失败本身，而是模型边界的诊断信号。它提示需要检查窗口定义、调用次数采样、并发口径、背景噪声或非线性资源竞争。

## 16. 重要边界条件

1. $k$ 只解释前台 API 路径，不解释后台可靠性工作。
2. $R_T$ 不是 API 单位成本，不应直接塞进 $k_T$。
3. `shm_only` 不是最终产品机制，而是用于隔离 $k_T$ 的消融 backend。
4. full Tachyon 的 close/fence/drain 语义可能改变 $R_T$ 被哪个事件窗口观测到，因此必须明确前台完成时间和后台清账时间。
5. 单线程 $k$ 不能直接解释多线程 workload 的锁竞争尾延迟。
6. cold-k 与 warm-k 不能混用。cold-k 包含 OS 缺页和物理页清零，warm-k 解释稳态路径。
7. 若应用控制流会根据 I/O 延迟自适应重试或改变并发，则 native 与 Tachyon 的 $M(W\mid g)$ 可能不再可耦合，$(k_N-k_T)^T M$ 只能作为局部近似。
8. 若 workload 持续写入大文件且 $\lambda_{in}\gg\mu_{evict}$，p95/p99 可能由 $R_T$ 主导，即使 $k_T<k_N$ 也不会表现为尾延迟下降。
9. 当前实现的 backpressure reopen 条件是 `used_pages < low`，因此正式
   $R_T$ 模型应使用 high/low watermark 排空体积；$D_{needed}$ 不是当前
   实现的主预测公式。
10. 若 workload 总写入量不足以越过 high watermark，未观测到背压等待不
    能证明 $R_T\approx0$。
11. 若只报告 $\lambda_{in,avg}$，则结论限定为平均流体模型；bursty workload
    需要额外报告 $\lambda_{in,peak}$ 或声明未覆盖瞬态峰值。
12. $\mu_{WAN}$ 与 $\mu_{evict}$ 不可混用。前者解释远端持久化和 drain
    压力，后者解释前台 hard gate reopen。若只观测到 $\mu_{WAN}$，则
    不能宣称 $T_{wait,observed}$ 已由 gate 模型直接闭环。

## 17. 与 F4 现象的关系

F4 连续写入大数据时，Tachyon 前台可以更快地产生共享内存脏页，即 $k_T$ 降低会提高 $\lambda_{in}$。如果 worker 的有效页池释放速率 $\mu_{evict}$ 小于该产生率，页池水位会触发高水位门控。

此时 p95 写延迟测到的主要不是一次 `write` 的 API 路径成本，而是：

$$
L_T(W\mid \mathrm{write})
\approx A+k_T^T M+R_T+e_T.
$$

当 $Q_{0.95}(R_T)$ 接近 $T_{block}$ 时，微秒级 $k_T$ 收益会被毫秒级或秒级排空等待覆盖。这不是系统调用优化无效，而是优化目标从“前台 API 路径”转移到了“后台排空能力和页池水位控制”。

### 17.1 F4 机制闭环：WAN 与前台 gate 恢复解耦

2026-04-26 的
`tests/benchmarks/runs/rt-closure-mu-evict-20260426T204600Z-h12288-bp53`
是当前 $R_T$ 微观 gate 闭环的正式证据。该 run 使用
`pipeline_transform`，`width=16384`，`height=12288`，`repeat=1`。full
Tachyon 组使用 256 MiB pool，page size 为 4 MiB，显式水位为
`high_pages=53`、`low_pages=44`；`shm_only` baseline 使用 1536 MiB
pool 和 `383/383` 水位，避免 baseline 触发背压。该 run 的
`lambda_in_mib_per_s` 为 249.027，总写入量相当于 high watermark 的
7.245 倍，超过 3 倍击穿门槛。

四个 WAN/proxy shaped 档位都完成且观测到 hard gate episode：

| rate label | wait episodes | $\mu_{WAN}$ MiB/s | $\mu_{evict}$ MiB/s | wait mean ms | 10-page pred ms | 12-page pred ms | 12-page residual ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `control_above_lambda` | 4 | 27.718 | 303.297 | 158.975 | 131.884 | 158.261 | 0.714 |
| `near_threshold` | 4 | 26.991 | 380.570 | 126.756 | 105.106 | 126.127 | 0.629 |
| `moderate` | 4 | 28.978 | 281.979 | 170.785 | 141.855 | 170.226 | 0.559 |
| `heavy` | 3 | 28.884 | 269.205 | 178.833 | 148.586 | 178.303 | 0.530 |

这组数据支持两个结论。

第一，$\mu_{WAN}$ 与前台 gate wait 明显解耦。proxy 观测到的
$\mu_{WAN}$ 约为 27 到 29 MiB/s；若前台必须同步等待 WAN drain，单次
gate wait 会接近秒级。实际 wait mean 是 126 到 179 ms，并与 worker
观测到的 $\mu_{evict}$ 对齐。Tachyon 的 local durable、uploaded-clean
release 和 adaptive reclaim 使前台 hard gate 的 reopen 由本地页池有效
释放速率主导，而不是由远端对象存储上传速率直接主导。

第二，严格的 `high-low+1` 公式是当前实现的最小水位下界，而不是本次
批量回收路径的完整实测体积。`high=53`、`low=44` 给出离散下界 10 页；
但 worker `notify_open` 日志显示每个 shaped episode 都从
`used_pages_enter_throttled=53` 释放到 `used_pages_notify_open=41`，
即实际释放 12 页。因而代码锚定的微观闭环公式应写成：

$$
T_{gate,observed}
=\frac{\mathrm{page\_size}\cdot
\mathrm{evicted\_pages\_during\_episode}}
{\mu_{evict,observed}}.
$$

使用 12 页实测释放量后，shim wait mean 与 worker gate episode duration
在 0.53 到 0.71 ms 残差内闭合。该残差量级主要包含 shim/worker 观测点
差异、futex/atomic 唤醒、线程调度和计时噪声。

### 17.1.1 重复实验统计置信度

2026-04-27 的
`tests/benchmarks/runs/rt-closure-mu-evict-clean-var-10x-20260427`
在同一 `width=16384`、`height=12288`、256 MiB pool、
`high_pages=53`、`low_pages=44` 口径下执行 10 次独立重复。正式聚合
只包含 `s01` 到 `s10` 的成功样本；一次 `s08-failed-close110` 校准失败
保留为审计证据，不进入统计。

统计有两种互补口径：

1. 样本级口径：先对每个 repeat 内的 episode residual 求均值，再统计
   10 个 repeat。这是论文中表达 repeat 间稳定性的主口径。
2. episode 级口径：把所有 episode row 直接合并后统计。这展示原始
   wakeup、调度和计时抖动分布。

样本级结果如下：

| rate label | samples | episode rows | residual mean across samples ms | stddev ms | wait mean across samples ms | predicted mean across samples ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `control_above_lambda` | 10 | 47 | 0.630 | 0.228 | 137.195 | 136.565 |
| `near_threshold` | 10 | 71 | 0.714 | 0.119 | 116.703 | 115.990 |
| `moderate` | 10 | 51 | 0.589 | 0.069 | 125.566 | 124.977 |
| `heavy` | 10 | 67 | 0.659 | 0.190 | 115.777 | 115.118 |

Overall 样本级残差为 `0.651 +/- 0.088 ms`。对应的 236 条 episode
row 原始分布为 `0.645 +/- 0.332 ms`。两者共同说明：repeat 间的平均
预测偏差稳定在约 0.65 ms，而单个 episode 内仍保留操作系统唤醒、
调度和计时边界带来的亚毫秒级抖动。

论文中可写：

> Across ten independent repeats, the gate-level prediction error remains
> stable at 0.651 +/- 0.088 ms when each repeat is summarized by its mean
> residual. The raw 236-episode distribution is 0.645 +/- 0.332 ms, reflecting
> intra-run wakeup and scheduling jitter.

### 17.2 F4 p95 blindspot

同一 `rt-closure-mu-evict-20260426T204600Z-h12288-bp53` run 不应用来宣称
宏观 p95 性能提升。它的 `write_p95` reliability tax 为负值，说明本轮
p95 统计没有捕获背压 episode 的正向成本。

这不是与 $R_T$ 闭环矛盾，而是分位数选择的盲区。以 `heavy` 档位为例，
`transform_write_ops=12288`，`backpressure_wait_wakeup_total=3`，wait
episode 占比约为 0.024%，远低于 p95 的 5% 覆盖范围。稀疏的毫秒级
gate wait 可以由内部探针精确观测，但不一定进入常规 p95 write latency。

因此，论文中应把本 run 用作“微观 $R_T$ gate 机制闭环”和“分层异步释放
解耦 WAN”的证据，而不是作为最终宏观性能提升图。宏观性能仍应使用多次
repeat 的主实验、消融表和目标分位数统计；内部机制解释必须同时报告
`backpressure_wait_*`、`gate_episode_*`、`mu_wan_observed_mib_per_s` 与
`mu_evict_observed_mib_per_s`。
