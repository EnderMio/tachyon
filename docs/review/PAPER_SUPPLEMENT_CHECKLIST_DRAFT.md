# 论文补件对照稿

更新时间: 2026-04-27
对应清单: `~/论文补件清单.md`  
图项对齐: `~/论文补图清单.md`

## 0. 当前结论

按当前仓库快照，补件主包与原始证据索引已经补齐，当前可以按清单判为 `Pass`。此前未闭合的 `F23` 与 `X8` 现在也已经有真实数据和图资产落盘。

`X8` 的直接资产位置:

- [X8_workingset_sync_heatmap.csv](/home/ender/Workspace/Tachyon/docs/review/paper_supplement_bundle/data/X8_workingset_sync_heatmap.csv)
- [x8_workingset_sync_heatmap.svg](/home/ender/Workspace/Tachyon/docs/review/paper_supplement_bundle/figures/x8_workingset_sync_heatmap.svg)

当前已经真实落盘的主包目录:

- [paper_supplement_bundle/README.md](/home/ender/Workspace/Tachyon/docs/review/paper_supplement_bundle/README.md)
- [T1_experiment_platform.csv](/home/ender/Workspace/Tachyon/docs/review/paper_supplement_bundle/tables/T1_experiment_platform.csv)
- [T2_workload_definition.csv](/home/ender/Workspace/Tachyon/docs/review/paper_supplement_bundle/tables/T2_workload_definition.csv)
- [T3_main_results.csv](/home/ender/Workspace/Tachyon/docs/review/paper_supplement_bundle/tables/T3_main_results.csv)
- [T3_main_results_wide.csv](/home/ender/Workspace/Tachyon/docs/review/paper_supplement_bundle/tables/T3_main_results_wide.csv)
- [T4_recovery_phase_matrix.csv](/home/ender/Workspace/Tachyon/docs/review/paper_supplement_bundle/tables/T4_recovery_phase_matrix.csv)
- [T4_ke6_fault_matrix.csv](/home/ender/Workspace/Tachyon/docs/review/paper_supplement_bundle/tables/T4_ke6_fault_matrix.csv)
- [T6_claim_evidence_mapping.csv](/home/ender/Workspace/Tachyon/docs/review/paper_supplement_bundle/tables/T6_claim_evidence_mapping.csv)
- [D2_summary_statistics.csv](/home/ender/Workspace/Tachyon/docs/review/paper_supplement_bundle/data/D2_summary_statistics.csv)
- [F5_stage_length_summary.csv](/home/ender/Workspace/Tachyon/docs/review/paper_supplement_bundle/data/F5_stage_length_summary.csv)
- [F5_backend_fluctuation_summary.csv](/home/ender/Workspace/Tachyon/docs/review/paper_supplement_bundle/data/F5_backend_fluctuation_summary.csv)
- [D4_recovery_contract_summary.csv](/home/ender/Workspace/Tachyon/docs/review/paper_supplement_bundle/data/D4_recovery_contract_summary.csv)

按清单逐项判断:

| 条目 | 当前状态 | 结论 |
| --- | --- | --- |
| T1 | 已完成 | 已有主表，字段齐。 |
| T2 | 已完成 | 已有主表，字段齐。 |
| T3 | 已完成 | thesis 已切到 repeat=30 且包含 W2 的正式主 run；real-world、W4 保持真实 run。 |
| T4 | 已完成 | recovery phase 表和 KE6 产品主线矩阵都已有真实实测产物，当前 7 个 scenario 全绿。 |
| T5 | 已完成（扩展版） | 三条论文口径消融均已做成真实 lane；当前已覆盖 thesis sequential/random64k/mixed/w3_cfitsio_trace、real-world pipeline_transform，以及 cfitsio create/update。 |
| T6 | 已完成 | 已形成对照表；“收益边界”现在由 working-set、LT2 阶段长度、sync-frequency、backend fluctuation 四条真实轴共同支撑。 |
| F1 | 已完成 | 已导出独立图源。 |
| F2 | 已完成 | 已导出独立图源。 |
| F3 | 已完成 | 已导出独立图源。 |
| F4 | 已完成 | 已生成 4 张主结果图。 |
| F5 | 已完成 | 已有 working-set、LT2 阶段长度、sync-frequency、backend fluctuation 四条真实轴。 |
| D1 | 已完成 | 已有原始数据索引。 |
| D2 | 已完成 | 已有汇总统计表。 |
| D3 | 已完成 | 已有运行时状态索引。 |
| D4 | 已完成 | 已有恢复证据摘要表和 phase snapshots。 |

因此，当前已经可以按清单总验收判为 `Pass`。

## 1. T1 实验平台与参数总表

已完成。主表位置:

- [T1_experiment_platform.csv](/home/ender/Workspace/Tachyon/docs/review/paper_supplement_bundle/tables/T1_experiment_platform.csv)

该表已覆盖清单要求字段:

- CPU 型号/核数
- 内存
- 磁盘/文件系统
- 对象存储后端类型/版本
- 网络环境
- Linux 版本
- 编译器/运行时版本
- 页大小
- 页池容量
- 对象分段大小
- 后台并发度
- 背压阈值

真实来源:

- [tachyon.env](/home/ender/Workspace/Tachyon/tachyon.env)
- `lscpu`
- `free -h`
- `df -Th /home`
- worker 日志中的 runtime knobs

## 2. T2 工作负载定义表

已完成。主表位置:

- [T2_workload_definition.csv](/home/ender/Workspace/Tachyon/docs/review/paper_supplement_bundle/tables/T2_workload_definition.csv)

该表已经包含:

- 顺序大文件读写
- 小文件/随机写近似
- 混合 I/O
- CFITSIO 真实负载

每行字段包括:

- 文件规模
- 文件数量
- 读写比例
- 请求粒度
- 并发度
- 同步频率
- 重复次数

## 3. T3 主结果总表

已完成。主表位置:

- [T3_main_results.csv](/home/ender/Workspace/Tachyon/docs/review/paper_supplement_bundle/tables/T3_main_results.csv)
- [T3_main_results_wide.csv](/home/ender/Workspace/Tachyon/docs/review/paper_supplement_bundle/tables/T3_main_results_wide.csv)

本表的真实来源不是推导，而是三组真实 run:

- thesis:
  - [paper_t3_thesis_r30_w2_dropcache_20260427/decision.out](/home/ender/Workspace/Tachyon/tests/benchmarks/runs/paper_t3_thesis_r30_w2_dropcache_20260427/decision.out)
  - `THESIS_SUITE_STATUS=SUCCESS`
  - `THESIS_SUITE_REPEAT=30`
  - `THESIS_SUITE_TOTAL_CASES=450`
  - `THESIS_SUITE_DROP_CACHES_BEFORE_SAMPLE=1`
  - workloads: `sequential,random64k,w2_small_random_seek,mixed,w3_cfitsio_trace`
- real-world:
  - [paper_t3_realworld_r4_20260416_homefs/decision.out](/home/ender/Workspace/Tachyon/tests/benchmarks/runs/paper_t3_realworld_r4_20260416_homefs/decision.out)
  - `FITS_REAL_WORLD_SUITE_STATUS=SUCCESS`
  - `FITS_REAL_WORLD_SUITE_REPEAT=3`
- W4:
  - [paper_t3_w4_r1_20260416/decision.out](/home/ender/Workspace/Tachyon/tests/benchmarks/runs/v2_protocol/paper_t3_w4_r1_20260416/decision.out)
  - `V2_PROTOCOL_STATUS=SUCCESS`
  - `V2_PROTOCOL_REPEAT=3`

当前主表已给出:

- 总完成时间
- 阶段吞吐
- 平均延迟
- p95 延迟
- p99 延迟
- 同步等待时间

其中:

- 长表 [T3_main_results.csv](/home/ender/Workspace/Tachyon/docs/review/paper_supplement_bundle/tables/T3_main_results.csv) 保留逐 workload/backend 行。
- 宽表 [T3_main_results_wide.csv](/home/ender/Workspace/Tachyon/docs/review/paper_supplement_bundle/tables/T3_main_results_wide.csv) 对应清单里“行=workload，列=POSIX/RAMFS/网关”的交付口径。

补充说明:

- thesis 原生 runner 没有直接输出 `write_avg_latency_us/read_avg_latency_us` 字段，所以主包在汇总时基于 `write_seconds/write_ops` 与 `read_seconds/read_ops` 做了派生。
- W4 原生 runner 也没有直接输出 `sync_wait_seconds`，主包用 `flush_seconds + close_seconds` 做了派生。
- 这些派生都已写进主包脚本 [build_paper_supplement_bundle.py](/home/ender/Workspace/Tachyon/tests/benchmarks/build_paper_supplement_bundle.py)，不是手工填表。

## 4. T4 故障注入结果矩阵（实测）

当前状态已完成，可以按产品主线故障矩阵写成全绿。

已经真实存在的两层表:

- 恢复 phase 表:
  - [T4_recovery_phase_matrix.csv](/home/ender/Workspace/Tachyon/docs/review/paper_supplement_bundle/tables/T4_recovery_phase_matrix.csv)
- KE6 矩阵表:
  - [T4_ke6_fault_matrix.csv](/home/ender/Workspace/Tachyon/docs/review/paper_supplement_bundle/tables/T4_ke6_fault_matrix.csv)

恢复 phase 表来源:

- [paper_t4_smoke_20260416_e/result.json](/home/ender/Workspace/Tachyon/.tachyon-validation/recovery_smokes/paper_t4_smoke_20260416_e/result.json)
- [paper_t4_smoke_20260416_e/decision.out](/home/ender/Workspace/Tachyon/.tachyon-validation/recovery_smokes/paper_t4_smoke_20260416_e/decision.out)
- [before_kill.json](/home/ender/Workspace/Tachyon/.tachyon-validation/recovery_smokes/paper_t4_smoke_20260416_e/phase_snapshots/before_kill.json)
- [after_kill.json](/home/ender/Workspace/Tachyon/.tachyon-validation/recovery_smokes/paper_t4_smoke_20260416_e/phase_snapshots/after_kill.json)
- [after_recover.json](/home/ender/Workspace/Tachyon/.tachyon-validation/recovery_smokes/paper_t4_smoke_20260416_e/phase_snapshots/after_recover.json)
- [after_restart_ready.json](/home/ender/Workspace/Tachyon/.tachyon-validation/recovery_smokes/paper_t4_smoke_20260416_e/phase_snapshots/after_restart_ready.json)

这张表已经明确给出:

- 故障时系统状态
- `sync_request_seq/sync_ack_seq`
- `session_id`
- 页残留 / dirty_orphan
- `write_epoch/committed_epoch`
- 恢复前后文件一致性

KE6 产品主线矩阵实测来源:

- [paper_t4_ke6_full_20260416_fixnetem/result.tsv](/home/ender/Workspace/Tachyon/.tachyon-validation/ke6_smokes/paper_t4_ke6_full_20260416_fixnetem/result.tsv)
- [paper_t4_ke6_full_20260416_fixnetem/result.json](/home/ender/Workspace/Tachyon/.tachyon-validation/ke6_smokes/paper_t4_ke6_full_20260416_fixnetem/result.json)
- [paper_t4_ke6_full_20260416_fixnetem/decision.out](/home/ender/Workspace/Tachyon/.tachyon-validation/ke6_smokes/paper_t4_ke6_full_20260416_fixnetem/decision.out)

当前补件主线采用“只保留产品相关故障”的口径。`permission_denied` 仍然不在主线矩阵里，因为它依赖 backend 的鉴权语义，不属于 Tachyon 产品主线故障模型。

按当前主包口径，矩阵结果是:

- 7 个 scenario 中:
  - 7 个 `PASS`
  - 0 个 `FAIL`

所以，T4 现在可以诚实写成:

- 已有真实 recovery 实测证据
- 已有 KE6 产品主线矩阵实测结果表
- 且产品主线故障矩阵已经全绿

## 5. T5 消融实验结果表

已完成真实扩展版。

主表位置:

- [T5_ablation_results.csv](/home/ender/Workspace/Tachyon/docs/review/paper_supplement_bundle/tables/T5_ablation_results.csv)

当前已经真实落盘的三条 lane 是:

- 去掉前端受管状态:
  `TACHYON_EXPERIMENT_FRONTEND_MANAGED=off`
- 去掉异步写回:
  `TACHYON_EXPERIMENT_WRITEBACK_MODE=sync_persist`
- 改变阶段确认策略:
  `TACHYON_EXPERIMENT_CONFIRMATION_MODE=upload_done_ack`

这三条都不是拿 `native_posix` 或 `shm_only` 冒充出来的假 lane，而是当前 Tachyon 代码路径里的真实运行时变体。

当前已稳定落盘并可直接进入主包的 workload 组包括:

- thesis 最小组:
  [paper_t5_thesis_baseline_20260416/decision.out](/home/ender/Workspace/Tachyon/tests/benchmarks/runs/paper_t5_thesis_baseline_20260416/decision.out)
- thesis 扩展组:
  [paper_t5_thesis_extended_baseline_20260420/decision.out](/home/ender/Workspace/Tachyon/tests/benchmarks/runs/paper_t5_thesis_extended_baseline_20260420/decision.out)
- real-world:
  [paper_t5_realworld_baseline_20260416/decision.out](/home/ender/Workspace/Tachyon/tests/benchmarks/runs/paper_t5_realworld_baseline_20260416/decision.out)
- cfitsio:
  [paper_t5_cfitsio_baseline_20260420/decision.out](/home/ender/Workspace/Tachyon/tests/benchmarks/runs/paper_t5_cfitsio_baseline_20260420/decision.out)

当前已经可以稳定覆盖:

- 3 条消融项
- 7 个真实 workload
- `cfitsio:create`
- `cfitsio:update`
- `thesis:sequential`
- `thesis:random64k`
- `thesis:mixed`
- `thesis:w3_cfitsio_trace`
- `realworld:pipeline_transform`
- `elapsed / throughput / avg latency / p95 / p99 / sync_wait` 六类 delta
- `benefit_breakdown / lane_definition / validity_note / source_run` 四类解释字段

需要明确的边界:

- 当前已经不是只有两个 workload 的“最小真实版”，而是 thesis 扩展组和 cfitsio 组都已经并入。
- cfitsio 组采用的是与 thesis/real-world 不同的最小可比口径：`image=16MiB, block=1MiB, update_count=256`。这样做是因为默认大 case 在 `sync_persist` 下会被放大到不适合补件的分钟级重负载。
- 如果后续需要更强统计显著性，应该增加 repeat 或补专门统计 run，而不是回退到“未完成”。

## 6. T6 主张—证据对照表

已形成对照表，当前主张与证据回指链已经闭合。

位置:

- [T6_claim_evidence_mapping.csv](/home/ender/Workspace/Tachyon/docs/review/paper_supplement_bundle/tables/T6_claim_evidence_mapping.csv)

当前状态:

- 机制类主张:
  - 前端接纳语义
  - 局部可见性
  - 阶段确认语义
  - 已确认版本安全
  已可支撑
- 性能收益区间:
  已由 T3/F4 支撑
- 收益边界:
  已由 F5 的 working-set、LT2 阶段长度、sync-frequency、backend fluctuation 四条真实轴，以及 X8 的 `working-set × sync-frequency` 联合 sweep 共同支撑
  直接资产:
  - [X8_workingset_sync_heatmap.csv](/home/ender/Workspace/Tachyon/docs/review/paper_supplement_bundle/data/X8_workingset_sync_heatmap.csv)
  - [x8_workingset_sync_heatmap.svg](/home/ender/Workspace/Tachyon/docs/review/paper_supplement_bundle/figures/x8_workingset_sync_heatmap.svg)

## 7. F1 系统总体架构图

已完成。图源位置:

- [f1_system_architecture.svg](/home/ender/Workspace/Tachyon/docs/review/paper_supplement_bundle/figures/f1_system_architecture.svg)

它已覆盖:

- 应用接口层
- 前端受管状态层
- 后台写回控制层
- 对象存储后端

## 8. F2 写路径时序图

已完成。图源位置:

- [f2_write_path_sequence.svg](/home/ender/Workspace/Tachyon/docs/review/paper_supplement_bundle/figures/f2_write_path_sequence.svg)

它已覆盖:

- `write`
- 页定位/分配
- 事件环发布
- 后台写回
- 确认推进

## 9. F3 恢复流程图

已完成。图源位置:

- [f3_recovery_flow.svg](/home/ender/Workspace/Tachyon/docs/review/paper_supplement_bundle/figures/f3_recovery_flow.svg)

它已覆盖:

- 检测共享内存恢复
- `session_id` 更新
- 终止陈旧同步上下文
- 回到最近已确认版本
- 切换到 `READY`

## 10. F4 性能图组

已完成。当前已有 4 张主结果图:

- [f4_thesis_elapsed.svg](/home/ender/Workspace/Tachyon/docs/review/paper_supplement_bundle/figures/f4_thesis_elapsed.svg)
- [f4_realworld_throughput.svg](/home/ender/Workspace/Tachyon/docs/review/paper_supplement_bundle/figures/f4_realworld_throughput.svg)
- [f4_realworld_write_p95.svg](/home/ender/Workspace/Tachyon/docs/review/paper_supplement_bundle/figures/f4_realworld_write_p95.svg)
- [f4_realworld_sync_wait.svg](/home/ender/Workspace/Tachyon/docs/review/paper_supplement_bundle/figures/f4_realworld_sync_wait.svg)

这 4 张图分别覆盖:

- 吞吐对比
- 总完成时间对比
- 延迟分布中的代表性尾延迟
- 同步等待

当前限制:

- 还没有把 W4 单独画成独立图组
- 但 F4 作为“主结果图组”已经不再缺失

## 11. F5 边界实验趋势图

已完成。

当前已有:

- [f5_workingset_throughput.svg](/home/ender/Workspace/Tachyon/docs/review/paper_supplement_bundle/figures/f5_workingset_throughput.svg)
- [f5_workingset_read_p99.svg](/home/ender/Workspace/Tachyon/docs/review/paper_supplement_bundle/figures/f5_workingset_read_p99.svg)
- [f5_stage_length_throughput.svg](/home/ender/Workspace/Tachyon/docs/review/paper_supplement_bundle/figures/f5_stage_length_throughput.svg)
- [f5_stage_length_read_p99.svg](/home/ender/Workspace/Tachyon/docs/review/paper_supplement_bundle/figures/f5_stage_length_read_p99.svg)
- [f5_sync_frequency_throughput.svg](/home/ender/Workspace/Tachyon/docs/review/paper_supplement_bundle/figures/f5_sync_frequency_throughput.svg)
- [f5_sync_frequency_sync_wait.svg](/home/ender/Workspace/Tachyon/docs/review/paper_supplement_bundle/figures/f5_sync_frequency_sync_wait.svg)
- [f5_backend_fluctuation_throughput.svg](/home/ender/Workspace/Tachyon/docs/review/paper_supplement_bundle/figures/f5_backend_fluctuation_throughput.svg)
- [f5_backend_fluctuation_sync_wait.svg](/home/ender/Workspace/Tachyon/docs/review/paper_supplement_bundle/figures/f5_backend_fluctuation_sync_wait.svg)
- [f5_index.csv](/home/ender/Workspace/Tachyon/docs/review/paper_supplement_bundle/indexes/f5_index.csv)
- [F5_stage_length_summary.csv](/home/ender/Workspace/Tachyon/docs/review/paper_supplement_bundle/data/F5_stage_length_summary.csv)
- [F5_sync_frequency_summary.csv](/home/ender/Workspace/Tachyon/docs/review/paper_supplement_bundle/data/F5_sync_frequency_summary.csv)
- [F5_backend_fluctuation_summary.csv](/home/ender/Workspace/Tachyon/docs/review/paper_supplement_bundle/data/F5_backend_fluctuation_summary.csv)

它们当前真实覆盖:

- 工作集规模 `alpha`
- 背压模式 `auto/off` 下的 working-set 趋势
- LT2 阶段长度 `1m/10m/30m/2h/12h` 下的派生吞吐与 read p99 趋势
- `fsync_interval_ops=0/1/8/32` 下的吞吐与同步等待趋势
- 本地 S3 loopback 上 `delay/jitter = 0/0, 5/1, 15/5, 40/15 ms` 下的吞吐与同步等待趋势

所以 F5 现在可以判为已完成。

## 12. D1 原始实验数据

已完成。主索引位置:

- [D1_raw_data_index.csv](/home/ender/Workspace/Tachyon/docs/review/paper_supplement_bundle/indexes/D1_raw_data_index.csv)

它已经索引到:

- thesis 原始 run
- real-world 原始 run
- W4 原始 run
- recovery 原始 run
- KE6 原始 run
- F5 working-set 原始 run
- F5 stage-length 原始 run
- F5 backend fluctuation 原始 run
- F5 sync-frequency 原始 run
- LT2 runtime telemetry 根目录

## 13. D2 汇总统计数据

已完成。位置:

- [D2_summary_statistics.csv](/home/ender/Workspace/Tachyon/docs/review/paper_supplement_bundle/data/D2_summary_statistics.csv)

当前字段:

- 均值
- 标准差
- `ci95_half_width`
- `ci95_lower`
- `ci95_upper`
- `count`

覆盖来源:

- thesis
- real-world
- W4

## 14. D3 运行时状态数据

已完成。索引位置:

- [D3_runtime_state_index.csv](/home/ender/Workspace/Tachyon/docs/review/paper_supplement_bundle/indexes/D3_runtime_state_index.csv)

当前已索引:

- `pool_timeseries.csv`
- `mechanism_timeseries.csv`
- `tail_latency_timeseries.csv`
- `system_timeseries.csv`
- `runtime_guard_timeseries.csv`
- `capacity_runtime.jsonl`
- recovery phase snapshots

这已经覆盖清单要求的:

- 页池占用
- 背压触发次数
- 后台队列深度
- `sync_request_seq/sync_ack_seq`
- `write_epoch/committed_epoch`

## 15. D4 故障恢复证据

已完成。位置:

- [D4_recovery_contract_summary.csv](/home/ender/Workspace/Tachyon/docs/review/paper_supplement_bundle/data/D4_recovery_contract_summary.csv)

原始证据来源:

- [paper_t4_smoke_20260416_e/result.json](/home/ender/Workspace/Tachyon/.tachyon-validation/recovery_smokes/paper_t4_smoke_20260416_e/result.json)
- [phase_snapshots/](/home/ender/Workspace/Tachyon/.tachyon-validation/recovery_smokes/paper_t4_smoke_20260416_e/phase_snapshots)
- [tachyon_recovery_auto_expected.bin](/home/ender/Workspace/Tachyon/.tachyon-validation/recovery_smokes/paper_t4_smoke_20260416_e/tachyon_recovery_auto_expected.bin)
- [tachyon_recovery_auto_recovered.bin](/home/ender/Workspace/Tachyon/.tachyon-validation/recovery_smokes/paper_t4_smoke_20260416_e/tachyon_recovery_auto_recovered.bin)

已经能直接回答清单要求的三类证据:

- 恢复前后文件结果差异
- 旧会话失效证据
- 最近已确认版本锚定证据

## 16. 总验收判断

当前可以判为 `Pass`。

判断依据:

1. `T1–T6`、`F1–F5`、`D1–D4` 都已经在主包或索引中有真实文件落点。
2. `F5` 的四条必含变量已经全部补齐。
3. `T6` 中“收益边界”已经能回指到四条真实边界轴，并有 `X8` 的联合二维 sweep 补足多变量证据。
4. `X8` 的直接落点已经在主包中闭合到可引用资产：
   [X8_workingset_sync_heatmap.csv](/home/ender/Workspace/Tachyon/docs/review/paper_supplement_bundle/data/X8_workingset_sync_heatmap.csv)、
   [x8_workingset_sync_heatmap.svg](/home/ender/Workspace/Tachyon/docs/review/paper_supplement_bundle/figures/x8_workingset_sync_heatmap.svg)。

## 17. 下一最小动作

最小后续动作应该是:

1. 按当前 `indexes/` 把主包和原始证据一起归档，形成可直接提交/传输的 `tar.gz` 包。
2. 如果后续还要增强说服力，优先增加 repeat 或 workload 覆盖，而不是重写当前补件结构。
