# Tachyon 论文补件主包

本目录按 `~/论文补件清单.md` 组织当前仓库里已经真实存在的补件材料。

子目录：
- `tables/`：T1、T2、T3、T4、T5、T6
- `figures/`：F1-F5 图源或导出图；F5 当前覆盖 working-set、LT2 阶段长度、sync-frequency 三条真实轴
- `data/`：D2/D4 等直接可引用表
- `indexes/`：原始产物与证据路径索引

当前限制：
- T3 同时保留长表和宽表。宽表中的 `avg/p95/p99 latency` 取同一 backend 下读写两侧均值中的较大值，读写拆分列也一并保留。
- T4 的 KE6 表已补故障时系统状态和 sync/session 现场列，但 `runtime_netem_blackhole` 与 `permission_denied` 仍未绿。
- T5 已完成最小真实版：三条 lane 均为真实 run，当前表基于 thesis sequential + FITS pipeline_transform 两个最小 workload。
- F5 当前覆盖 working-set 规模、LT2 阶段长度、sync-frequency 三条真实轴；backend fluctuation 仍待补。
- 收益边界相关主张目前只能写成“部分支撑”。

已生成图：
- `docs/review/paper_supplement_bundle/figures/f1_system_architecture.md`
- `docs/review/paper_supplement_bundle/figures/f2_write_path_sequence.md`
- `docs/review/paper_supplement_bundle/figures/f3_recovery_flow.md`
- `docs/review/paper_supplement_bundle/figures/f4_thesis_elapsed.svg`
- `docs/review/paper_supplement_bundle/figures/f4_realworld_throughput.svg`
- `docs/review/paper_supplement_bundle/figures/f4_realworld_write_p95.svg`
- `docs/review/paper_supplement_bundle/figures/f4_realworld_sync_wait.svg`
- `docs/review/paper_supplement_bundle/figures/f5_workingset_throughput.svg`
- `docs/review/paper_supplement_bundle/figures/f5_workingset_read_p99.svg`
- `docs/review/paper_supplement_bundle/figures/f5_stage_length_throughput.svg`
- `docs/review/paper_supplement_bundle/figures/f5_stage_length_read_p99.svg`
- `docs/review/paper_supplement_bundle/figures/f5_sync_frequency_throughput.svg`
- `docs/review/paper_supplement_bundle/figures/f5_sync_frequency_sync_wait.svg`

