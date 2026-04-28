# Tachyon 论文补件主包

本目录按 `~/论文补件清单.md` 组织当前仓库里已经真实存在的补件材料；其中图项部分同时对齐 `~/论文补图清单.md`。

子目录：
- `tables/`：T1、T2、T3、T4、T5、T6
- `figures/`：论文主图候选与必要附录图；已剔除竖向柱状图、过程遥测快照、论文口径示意图和低信息图
- `data/`：D2/D4 等直接可引用表
- `indexes/`：原始产物与证据路径索引

当前限制：
- T3 同时保留长表和宽表。宽表中的 `avg/p95/p99 latency` 取同一 backend 下读写两侧均值中的较大值，读写拆分列也一并保留。
- T4 的 KE6 表按产品相关故障口径纳入 7 个 scenario；当前统计为 7 PASS。
- T5 已完成真实扩展版：三条 lane 均为真实 run，当前表覆盖 7 个 workload：CFITSIO 创建、CFITSIO 更新、图像转换流水线、混合 I/O、随机 64KiB、顺序大文件、CFITSIO 轨迹重放。
- D2 现在同时给出均值、标准差、95% 置信区间，以及按 backend 对比整理的效应量与区间重叠表；当前不额外引入外部统计库，所以不在主包里伪造 p 值。
- T4 现在除产品相关故障矩阵外，额外给出跨多轮 KE6 run 的 scenario 级可靠性摘要；如果本机缺少 KE6 本地证据，则该部分会自然缺席。
- CFITSIO 参数矩阵现在拆成对象网关主图和实现对照图；前台页池的 1GiB 越界点用“-”标示，不再误标成对象网关失败。
- 运行过程数据仍保留在 `data/` 与 `indexes/`；本次生成的 13 张过程快照类弱图已从论文主图候选中剔除。
- F4 `$R_T$` 重复实验已接入 10 次统计图：`f4_rt_gate_closure.svg` 对比可靠性等待时间的实测值与理论预测值，`f4_rt_wan_evict_decoupling.svg` 对比远端上传速率与本地释放速率。
- F5 扫描数据仍覆盖 工作集规模、同步频率、后端波动、阶段长度 4 条真实轴；对应低信息趋势图暂不放入论文主图。
- 收益边界相关主张由筛选后的核心图与二维扫描数据共同支撑。
- 已剔除竖向柱状图、流程遥测快照、论文口径示意图、低信息散点/柱图；保留数据表与索引以便审计。
- 现有图项按论文可读性与证据密度筛选，不再追求旧编号清单的逐项覆盖。

已生成图：
- `figures/f1_system_architecture.svg`
- `figures/f22_ablation_contribution.svg`
- `figures/f23_workingset_offset_heatmap.svg`
- `figures/f2_write_confirmation_lifecycle.svg`
- `figures/f4_api_call_vector.svg`
- `figures/f4_api_k_distribution_density.svg`
- `figures/f4_api_k_ecdf.svg`
- `figures/f4_api_k_vector.svg`
- `figures/f4_residual_breakdown.svg`
- `figures/f4_rt_gate_closure.svg`
- `figures/f4_rt_wan_evict_decoupling.svg`
- `figures/f4_thesis_elapsed.svg`
- `figures/w4_backend_comparison_matrix.svg`
- `figures/w4_parameter_matrix.svg`
- `figures/w4_tachyon_matrix.svg`
- `figures/x5_ke6_fault_heatmap.svg`
- `figures/x6_queue_depth_sync_wait_correlation.svg`
- `figures/x7_dirty_ratio_throughput_correlation.svg`
- `figures/x8_workingset_sync_heatmap.svg`

