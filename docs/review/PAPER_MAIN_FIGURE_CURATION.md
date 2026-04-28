# 论文正文图取舍记录

更新时间: 2026-04-28

## 0. 结论

当前 `paper_supplement_bundle` 的正文图应压缩为 6 个 figure slots，其中 Fig. 2 已由原先的写路径、阶段同步、确认边界、恢复、契约和状态图合并为一张生命周期图。其余图进入附录、表格或仅保留为审计证据。

判断标准固定为三条：

1. 证据唯一性：是否直接证明 T6 中的一条核心主张。
2. 视觉优越性：是否比正文一句话或小表更强。
3. 信息自洽性：读者只看标题、坐标轴、图例和图注，是否能读出结论。

对应的机器可扫清单位于：

- [figure_curation_decision.csv](/home/ender/Workspace/Tachyon/docs/review/paper_supplement_bundle/indexes/figure_curation_decision.csv)

## 1. 正文 Figure Slots

| Slot | 正文角色 | 来源资产 | 对应主张 | 处理动作 |
| --- | --- | --- | --- | --- |
| Fig. 1 | System architecture | `f1_system_architecture.svg` | 前端接纳语义、对象存储网关定位 | 保留但重写图注：强调标准文件 API 到对象存储的语义网关，不把它包装成单纯加速器。 |
| Fig. 2 | Write and confirmation lifecycle | `f2_write_confirmation_lifecycle.svg`，由 `f2_write_path_sequence.svg` + `f8_stage_synchronous_timeline.svg` + `f11_confirmation_boundary.svg` 合并，并吸收 `f3/f9/f10` | 前端接纳、局部可见性、阶段确认、已确认版本安全 | 已合并为一张生命周期图；这 6 张源图不得分别进入正文。 |
| Fig. 3 | End-to-end capability cost | `f4_thesis_elapsed.svg` | 性能收益区间 | 保留但改口径：这是能力代价图，不是性能胜利图。图注说明对象网关可能增加端到端时间，换来容量、确认边界与恢复语义。 |
| Fig. 4 | Foreground admission cost | `f4_api_k_vector.svg` | 性能收益区间 | 保留但强制澄清 `fsync/fdatasync`：这里展示的是本地接纳/前台返回成本，不代表远端对象已完成持久化。 |
| Fig. 5 | End-to-end time decomposition | `f4_residual_breakdown.svg` | 性能收益区间 | 重画为 3-4 个代表负载，解释前台收益被阶段等待、对象完成、后台排空吸收。避免把全部 workload 塞进正文。 |
| Fig. 6 | Boundary and decoupling | `f4_rt_wan_evict_decoupling.svg` + `x8_workingset_sync_heatmap.svg` | 收益边界 | 合并为双子图：一半证明远端上传与本地释放解耦，一半标出工作集规模与同步频率下的有效区/失效区。 |

## 2. 附录图

这些图有证据价值，但正文信息密度或叙事优先级不足：

| 图 | 原因 | 附录用途 |
| --- | --- | --- |
| `f4_rt_gate_closure.svg` | 只有当论文把 `$R_T$` 模型作为核心贡献时才进入正文。当前更适合作为模型校验。 | 支撑可靠性等待模型。 |
| `f4_api_k_ecdf.svg` | 是 `f4_api_k_vector` 的统计支撑，但正文不需要完整 ECDF 面板。 | 证明接口单位代价不是单次异常值。 |
| `f4_api_k_distribution_density.svg` | 展示方式更像补充可视化，正文必要性低。 | 低优先级补充图。 |
| `f4_api_call_vector.svg` | 文本节点过多，正文不可读。 | 说明接口向量来源，或改表。 |
| `f22_ablation_contribution.svg` | 支撑消融，但不在 T6 最小主张链上。 | 若正文写 ablation 段，可附录引用。 |
| `f23_workingset_offset_heatmap.svg` | 需要解释读法，自解释性弱。 | 仅当正文讨论 W4 访问局部性时放附录。 |
| `w4_tachyon_matrix.svg` | 可证明 CFITSIO 参数覆盖，但表格信息密度更高。 | 附录主图或改表。 |
| `w4_backend_comparison_matrix.svg` | 太高、标签密集，不适合正文。 | 附录对照。 |
| `w4_parameter_matrix.svg` | 与 backend comparison 信息重叠。 | 附录低优先级；避免和 `w4_backend_comparison_matrix.svg` 同时占大版面。 |
| `x5_ke6_fault_heatmap.svg` | 功能性证据重要，但 T4 表更清楚。 | 附录或表格旁证。 |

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

## 4. 必须改的口径

1. `f4_api_k_vector.svg`：`fsync/fdatasync` 的优势只能解释为前台返回边界不同，不能暗示远端对象同步完成。
2. `f4_thesis_elapsed.svg`：不要把对象网关端到端变慢包装成性能胜利；它证明的是能力-代价折中。
3. `f4_residual_breakdown.svg`：标题中的 residual 应改成普通读者可理解的 time decomposition。
4. `$R_T$` 图组：正文若不用模型推导，就不要让模型校验图占正文主位。
5. `x8_workingset_sync_heatmap.svg`：若进正文，必须标出边界区，而不是只给两张热力图。

## 5. 后续最小动作

1. 重画 Fig. 4 和 Fig. 5，处理 `fsync/fdatasync` 语义与 workload 过密问题。
2. 决定 Fig. 6 使用 `x8` 还是 `$R_T$`：若论文主线是系统适用边界，用 `x8`；若主线是理论模型，用 `f4_rt_gate_closure`。
3. 重新打包补件归档，确保合并后的 Fig. 2 与图取舍清单进入 tar 包。
