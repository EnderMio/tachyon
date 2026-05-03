# Tachyon 论文补件主包

本目录按 `~/论文补件清单.md` 组织当前仓库里已经真实存在的补件材料；其中图项部分同时对齐 `~/论文补图清单.md`。

子目录：
- `tables/`：T1、T2、T3、T4、T5、T6
- `figures/`：只保留论文正文 Figure Slots 的 6 张 SVG
- `figures/`：另保留 1 张显式长稳态恢复证据图
- `data/`：D2/D4 等直接可引用表
- `indexes/`：原始产物与证据路径索引

当前限制：
- T3 同时保留长表和宽表。宽表中的 `avg/p95/p99 latency` 取同一 backend 下读写两侧均值中的较大值，读写拆分列也一并保留。
- T4 的 KE6 表按产品相关故障口径纳入 7 个 scenario；当前统计为 7 PASS。
- T5 已完成真实扩展版：三条 lane 均为真实 run，当前表覆盖 7 个 workload：CFITSIO 创建、CFITSIO 更新、图像转换流水线、混合 I/O、随机 64KiB、顺序大文件、CFITSIO 轨迹重放。
- D2 现在同时给出均值、标准差、95% 置信区间，以及按 backend 对比整理的效应量与区间重叠表；当前不额外引入外部统计库，所以不在主包里伪造 p 值。
- T4 现在除产品相关故障矩阵外，额外给出跨多轮 KE6 run 的 scenario 级可靠性摘要；如果本机缺少 KE6 本地证据，则该部分会自然缺席。
- CFITSIO 参数矩阵现在拆成对象网关主图和实现对照图；前台页池的 1GiB 越界点用“-”标示，不再误标成对象网关失败。
- 运行过程数据仍保留在 `data/` 与 `indexes/`；过程快照类弱图不纳入论文主图候选。
- F4 `$R_T$` 重复实验数据仍保留在 `data/`，其中远端上传与本地释放解耦结果已吸收进 Fig. 6。
- F5 扫描数据仍覆盖 工作集规模、同步频率、后端波动、阶段长度 4 条真实轴；对应低信息趋势图暂不放入论文主图。
- X8 联合扫描仍保留在 `data/`，工作集与同步频率边界已吸收进 Fig. 6。
- `figures/` 保留正文 Figure Slots 的 6 张 SVG；显式长稳态恢复证据图单独保留，附录、面板源和低信息图只保留数据表与索引以便审计。
- 现有图项按论文可读性与证据密度筛选，不再追求旧编号清单的逐项覆盖。

已生成图：
- `figures/f1_system_architecture.svg`
- `figures/f2_write_confirmation_lifecycle.svg`
- `figures/f26_single_run_longrun_recovery.svg`
- `figures/f4_api_k_vector.svg`
- `figures/f4_residual_breakdown.svg`
- `figures/f4_thesis_elapsed.svg`
- `figures/f6_boundary_decoupling.svg`
