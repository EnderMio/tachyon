# Tachyon 论文补件主包

本目录按 `~/论文补件清单.md` 组织当前仓库里已经真实存在的补件材料；其中图项部分同时对齐 `~/论文补图清单.md`。

子目录：
- `tables/`：T1、T2、T3、T4、T5、T6
- `figures/`：F1-F5 基础图与边界图，F6-F26 结构/运行/边界图，以及 X1-X10 附录图
- `data/`：D2/D4 等直接可引用表
- `indexes/`：原始产物与证据路径索引

当前限制：
- T3 同时保留长表和宽表。宽表中的 `avg/p95/p99 latency` 取同一 backend 下读写两侧均值中的较大值，读写拆分列也一并保留。
- T5 已完成最小真实版：三条 lane 均为真实 run，当前表基于 thesis sequential + FITS pipeline_transform 两个最小 workload。
- 运行过程图已接入结构化 runtime telemetry 子流水线；本次额外生成 13 张 runtime figure。
- F4 refactored 写 p95 图使用 `realworld-write-p95-512m-disk-source-20260424-2`，source FITS 固定在 `/var/tmp` ext4 且只作为初始化阶段记录；主图/主 CSV 的 `write_p95_us` 使用 transform/target 写，历史 F4 对照只作为 mixed-methodology 参考，不作为同口径提升率。
- F5 当前覆盖 working-set 规模、LT2 阶段长度、sync-frequency、backend fluctuation 四条真实轴。
- 收益边界相关主张已有四条单轴趋势和 X8 联合 sweep 共同支撑。
- 当前已经覆盖补图清单中的全部图项。

已生成图：
- `docs/review/paper_supplement_bundle/figures/f1_system_architecture.md`
- `docs/review/paper_supplement_bundle/figures/f2_write_path_sequence.md`
- `docs/review/paper_supplement_bundle/figures/f3_recovery_flow.md`
- `docs/review/paper_supplement_bundle/figures/f6_research_problem_scope.md`
- `docs/review/paper_supplement_bundle/figures/f7_three_layer_tension.md`
- `docs/review/paper_supplement_bundle/figures/f8_stage_synchronous_timeline.md`
- `docs/review/paper_supplement_bundle/figures/f9_minimal_contract_layers.md`
- `docs/review/paper_supplement_bundle/figures/f10_state_transition.md`
- `docs/review/paper_supplement_bundle/figures/f11_confirmation_boundary.md`
- `docs/review/paper_supplement_bundle/figures/f12_module_observability_map.md`
- `docs/review/paper_supplement_bundle/figures/f13_observation_pipeline.md`
- `docs/review/paper_supplement_bundle/figures/f4_thesis_elapsed.svg`
- `docs/review/paper_supplement_bundle/figures/f4_realworld_throughput.svg`
- `docs/review/paper_supplement_bundle/figures/f4_realworld_write_p95.svg`
- `docs/review/paper_supplement_bundle/figures/f4_realworld_write_p95_refactored.svg`
- `docs/review/paper_supplement_bundle/figures/f4_realworld_sync_wait.svg`
- `docs/review/paper_supplement_bundle/figures/f5_workingset_throughput.svg`
- `docs/review/paper_supplement_bundle/figures/f5_workingset_read_p99.svg`
- `docs/review/paper_supplement_bundle/figures/f5_stage_length_throughput.svg`
- `docs/review/paper_supplement_bundle/figures/f5_stage_length_read_p99.svg`
- `docs/review/paper_supplement_bundle/figures/f5_backend_fluctuation_throughput.svg`
- `docs/review/paper_supplement_bundle/figures/f5_backend_fluctuation_sync_wait.svg`
- `docs/review/paper_supplement_bundle/figures/x9_backend_fluctuation_sync_wait.svg`
- `docs/review/paper_supplement_bundle/figures/x6_queue_depth_sync_wait_correlation.svg`
- `docs/review/paper_supplement_bundle/figures/x7_dirty_ratio_throughput_correlation.svg`
- `docs/review/paper_supplement_bundle/figures/f5_sync_frequency_throughput.svg`
- `docs/review/paper_supplement_bundle/figures/f5_sync_frequency_sync_wait.svg`
- `docs/review/paper_supplement_bundle/figures/f23_workingset_offset_heatmap.svg`
- `docs/review/paper_supplement_bundle/figures/x8_workingset_sync_heatmap.svg`
- `docs/review/paper_supplement_bundle/figures/f15_frontend_resource_evolution.svg`
- `docs/review/paper_supplement_bundle/figures/f16_backend_writeback_evolution.svg`
- `docs/review/paper_supplement_bundle/figures/f22_ablation_contribution.svg`
- `docs/review/paper_supplement_bundle/figures/f14_runtime_overview.svg`
- `docs/review/paper_supplement_bundle/figures/f17_sync_sequence.svg`
- `docs/review/paper_supplement_bundle/figures/f18_epoch_progress.svg`
- `docs/review/paper_supplement_bundle/figures/f19_barrier_window.svg`
- `docs/review/paper_supplement_bundle/figures/x1_sequential_single_run.svg`
- `docs/review/paper_supplement_bundle/figures/x2_random64k_single_run.svg`
- `docs/review/paper_supplement_bundle/figures/x3_mixed_single_run.svg`
- `docs/review/paper_supplement_bundle/figures/x4_pipeline_transform_single_run.svg`
- `docs/review/paper_supplement_bundle/figures/f24_object_request_mix.svg`
- `docs/review/paper_supplement_bundle/figures/f21_recovery_convergence.svg`
- `docs/review/paper_supplement_bundle/figures/f25_recovery_stage_durations.svg`
- `docs/review/paper_supplement_bundle/figures/f20_fault_injection_timeline.svg`
- `docs/review/paper_supplement_bundle/figures/x10_abnormal_sample_snapshots.svg`
- `docs/review/paper_supplement_bundle/figures/f26_applicability_map.svg`
- `docs/review/paper_supplement_bundle/figures/x5_ke6_fault_heatmap.svg`
