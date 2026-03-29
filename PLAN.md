# Roadmap

更新时间: 2026-03-29

本文件记录当前路线与阶段顺序。更早的流程树、任务分派与迁移前快照保留在仓库历史中。

## 稳定参考

- 基线 Proposal 仍见 `PROPOSAL.md`，当前阶段顺序继续以其目标分组为准。
- 不可变基线 Tag: `v0.5.0-read-miss-stable`
- Tag 提交: `cfeb740488df4480d01b9df6cf8c27ce880685de`
- 历史稳定推进点: `main@591456c`
- 长窗阈值、evidence contract 与 readiness checklist 见 `docs/review/H6B_LONG_WINDOW.md`。
- 结构化工作项模板见 `TASK_TEMPLATE.md`，`TASK.md` 仅作可选工作笔记。

## 当前优先级

1. 完成 `H6` 连续稳定性审计。
2. 依据 `H6` 结论决定是否解除 `G1/G2/G3` 冻结。
3. 在稳定性结论落定后，再推进实验产品化、worker 拆分、缓存与发布门禁。

## 当前执行入口

- 活动入口是 `H6.b.2.b.ready`，目标是完成今夜发车前的 review、checklist 与 5 分钟同路径 rehearsal。
- 若 readiness 通过，下一步是 `H6.b.2.b`，执行单次连续 `36000s` 的终局长窗。
- `H6.b.2.b` 的正式输出仍是 `UNLOCK_G1`、`KEEP_BLOCKED` 或 `BLOCKED_ENV` 之一。
- `BLOCKED_ENV` 继续用于 `/dev/shm`、对象存储、`/tmp` 预算、watchdog 执行面、log sink、`run_dir` 或 `ENOSPC` 等执行面约束。
- `BLOCKED_SPEC` 继续保留给规格、阈值或验收契约彼此冲突的情况，不用于环境或实现问题分流。

## 长窗与 benchmark 证据语义

- 正式长窗必须使用 `single_session_soak` 执行模型，不得用短窗矩阵替代终局结论。
- 长窗 evidence 需要保留固定 `run_dir`、`stdout/stderr`、`trace`、`heartbeat`、`status`、watchdog 结果与 decision 文件。
- `/dev/null` sink preflight 继续视为启动前 fail-fast 护栏；正式长窗与 rehearsal 都不能跳过这一步。
- `LOCK_WAIT_SAMPLE_COUNT` 与 `BENCH_SAMPLE_COUNT` 仍需为非零，缺任一项都不能视为长窗有效。
- `THRESHOLD_PROFILE_ID` 与 `THRESHOLD_DIFF_NOTE` 仍是正式结论的一部分。
- benchmark 默认产物根仍是 `tests/benchmarks/runs/<run_id>`，除非具体 runner 明确覆盖。

## 已完成的基础阶段

- `A` 到 `F` 已完成，基线稳定性、入口标准化、Per-File Lock + CRC32、背压原型与回归脚本已落地。
- `H0` 到 `H5` 已完成，长尾观测、重试与参数口径已收口。
- `H6.a`、`H6.b.1`、`H6.b.2.0`、`H6.b.2.1`、`H6.b.2.pre`、`H6.b.2.a`、`H6.b.2.b.0`、`H6.b.2.c` 已完成。

## 后续顺序

1. `H6.b.2.b.ready`，完成 readiness review 与 rehearsal。
2. `H6.b.2.b`，执行单次连续 `36000s` 长窗并形成最终稳定性结论。
3. `H6.c`，补齐实验体系产品化与 benchmark 规划。
4. `G1 -> G2 -> G3`，在 `H6` 放行后分步拆分 `s3_worker.cpp`。
5. `I1 -> I5`，推进缓存策略、prefetch 与 Prometheus 可观测性。
6. `J1 -> J4`，完成混沌回归、长稳审计、benchmark 报告与发布决议。
7. `K1`，处理 `S3Factory` 工程债。
