# 论文正文图取舍记录

更新时间: 2026-04-29

## 0. 结论

当前 `paper_supplement_bundle` 的正文图已压缩为 6 个 figure slots，其中 Fig. 2 已由原先的写路径、阶段同步、确认边界、恢复、契约和状态图合并为一张生命周期图。其余图进入附录、表格或仅保留为审计证据；不再把旧编号清单逐项作为正文图目标。

判断标准固定为三条：

1. 证据唯一性：是否直接证明 T6 中的一条核心主张。
2. 视觉优越性：是否比正文一句话或小表更强。
3. 信息自洽性：读者只看标题、坐标轴、图例和图注，是否能读出结论。

对应的机器可扫清单位于：

- [figure_curation_decision.csv](/home/ender/Workspace/Tachyon/docs/review/paper_supplement_bundle/indexes/figure_curation_decision.csv)

## 1. 正文 Figure Slots

| Slot | 正文角色 | 来源资产 | 对应主张 | 完成状态 |
| --- | --- | --- | --- | --- |
| Fig. 1 | System architecture | `f1_system_architecture.svg` | 前端接纳语义、对象存储网关定位 | 已保留为语义网关架构图，图注口径强调标准文件 API 到对象存储的定位，不包装成单纯加速器。 |
| Fig. 2 | Write and confirmation lifecycle | `f2_write_confirmation_lifecycle.svg`，由 `f2_write_path_sequence.svg` + `f8_stage_synchronous_timeline.svg` + `f11_confirmation_boundary.svg` 合并，并吸收 `f3/f9/f10` | 前端接纳、局部可见性、阶段确认、已确认版本安全 | 已合并为一张生命周期图；这 6 张源图不得分别进入正文。 |
| Fig. 3 | End-to-end capability cost | `f4_thesis_elapsed.svg` | 性能收益区间 | 已改为能力-代价图；图注口径说明对象网关可能增加端到端时间，换来容量、确认边界与恢复语义。 |
| Fig. 4 | Foreground admission cost | `f4_api_k_vector.svg` | 性能收益区间 | 已澄清 `fsync/fdatasync`：这里展示的是本地接纳/前台返回成本，不代表远端对象已完成持久化。 |
| Fig. 5 | End-to-end time decomposition | `f4_residual_breakdown.svg` | 性能收益区间 | 已重画为 thesis-only 代表负载，解释前台收益被阶段等待、对象完成、后台排空吸收。 |
| Fig. 6 | Boundary and decoupling | `f6_boundary_decoupling.svg`，合并 `f4_rt_wan_evict_decoupling.svg` + `x8_workingset_sync_heatmap.svg` | 收益边界 | 已合并为双子图：一半证明远端上传与本地释放解耦，一半标出工作集规模与同步频率下的有效区/失效区。 |

## 2. 附录与支撑证据

这些资产有证据价值，但正文信息密度或叙事优先级不足。当前 `figures/` 目录只保留正文 Figure Slots 的 6 张 SVG；附录、面板源和低密度图只保留数据、表格或索引证据，不再作为独立 SVG 发布：

| 资产 | 原因 | 当前处理 |
| --- | --- | --- |
| `f4_rt_gate_closure.svg` | 只有当论文把 `$R_T$` 模型作为核心贡献时才进入正文。当前更适合作为模型校验。 | SVG 已从 `figures/` 删除；保留数据和索引支撑。 |
| `f4_api_k_ecdf.svg` | 是 `f4_api_k_vector` 的统计支撑，但正文不需要完整 ECDF 面板。 | SVG 已从 `figures/` 删除；保留 API 分布数据支撑。 |
| `f4_api_k_distribution_density.svg` | 展示方式更像补充可视化，正文必要性低。 | SVG 已从 `figures/` 删除；保留数据表和审计索引。 |
| `f4_api_call_vector.svg` | 文本节点过多，正文不可读。 | SVG 已从 `figures/` 删除；保留接口向量数据或表格来源。 |
| `f22_ablation_contribution.svg` | 支撑消融，但不在 T6 最小主张链上。 | SVG 已从 curated bundle 删除；保留 T5 表格证据。 |
| `f23_workingset_offset_heatmap.svg` | 需要解释读法，自解释性弱。 | SVG 已从 curated bundle 删除；保留数据表和审计索引。 |
| `w4_tachyon_matrix.svg` | 可证明 CFITSIO 参数覆盖，但表格信息密度更高。 | SVG 已从 curated bundle 删除；保留 `W4_parameter_matrix.csv`。 |
| `w4_backend_comparison_matrix.svg` | 太高、标签密集，不适合正文。 | SVG 已从 curated bundle 删除；保留 `W4_parameter_matrix.csv`。 |
| `w4_parameter_matrix.svg` | 与 backend comparison 信息重叠。 | SVG 已从 curated bundle 删除；保留 `W4_parameter_matrix.csv`。 |
| `x5_ke6_fault_heatmap.svg` | 功能性证据重要，但 T4 表更清楚。 | SVG 已从 curated bundle 删除；保留 T4 表格证据。 |

## 3. 表格化、合并或删除

| 图 | 决策 | 理由 |
| --- | --- | --- |
| `f2_write_path_sequence.svg` | 已吸收进 Fig. 2 | 与 `f8/f11` 重叠，单独上正文会重复。 |
| `f8_stage_synchronous_timeline.svg` | 已吸收进 Fig. 2 | 阶段同步语义已合并进生命周期图。 |
| `f11_confirmation_boundary.svg` | 已吸收进 Fig. 2 | 确认边界推进已合并进生命周期图。 |
| `f3_recovery_flow.svg` | 已吸收进 Fig. 2 | 恢复流程由 Fig. 2 的确认版本安全边界表达。 |
| `f9_minimal_contract_layers.svg` | 已吸收进 Fig. 2 | 层级概念由 Fig. 2 和正文定义承载，不单独占图。 |
| `f10_state_transition.svg` | 已吸收进 Fig. 2 | 状态机只保留本地受管、待写回、已确认、恢复锚点等必要语义。 |
| `x6_queue_depth_sync_wait_correlation.svg` | 表格化 | 只有 12 行数据点，视觉优越性不足。 |
| `x7_dirty_ratio_throughput_correlation.svg` | 表格化 | 只有 12 行数据点，趋势结论一句话或小表更清楚。 |

## 4. 已完成的口径修正

1. `f4_api_k_vector.svg`：`fsync/fdatasync` 的优势已解释为前台返回边界不同，不暗示远端对象同步完成。
2. `f4_thesis_elapsed.svg`：已按能力-代价折中解释，不把对象网关端到端变慢包装成性能胜利。
3. `f4_residual_breakdown.svg`：已改成普通读者可理解的 time decomposition 口径。
4. `$R_T$` 图组：独立 SVG 不再保留在 `figures/`；正文边界证据使用 Fig. 6，模型校验数据保留在 `data/` 与索引中。
5. `x8_workingset_sync_heatmap.svg`：独立 SVG 不再保留在 `figures/`；有效区/失效区已合并进 `f6_boundary_decoupling.svg`。

## 5. 数据新鲜度与封板状态

1. 所有 curated bundle 中仍作为 SVG 使用的图，数据源日期均不早于 2026-04-27；早于该日期且未重跑的数据图已从 SVG bundle 删除或降级为表格/审计证据。
2. Fig. 3 和 Fig. 5 使用 `tests/benchmarks/runs/paper_t3_thesis_r30_w2_dropcache_20260429_perf_r2`，使用 `RelWithDebInfo` thesis workload、`repeat=30`、`drop_caches_before_sample=1`，450 个 measured 样本全部成功。
3. Fig. 6 的 X8 面板使用 `tests/benchmarks/runs/paper_x8_joint_sweep_20260429_perf`，使用 `RelWithDebInfo` thesis workload 和同 build tree worker/shim。
4. API K-vector 相关图使用 `api-k-vector-full-warm-10k-mf32768-20260429-003406`；分布图继续使用不早于 2026-04-27 的正式分布 run。
5. 历史归档包 `docs/review/tachyon_paper_supplement_dropcache_20260427.tar.gz` 仅作为旧快照保留；当前封板状态以 `docs/review/paper_supplement_bundle/` 和 `indexes/paper_figure_source_provenance.csv` 为准。
