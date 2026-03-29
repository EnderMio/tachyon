# Project Status

更新时间: 2026-03-29
状态: `YELLOW`

本文件记录当前状态快照。更早的调度记录、验收叙事与迁移前原文保留在仓库历史中。

## 当前结论

- `READ_MISS rollback`、`recovery_auto`、`run_cfitsio_test.sh` 基线链路已稳定收口。
- Per-File Lock、CRC32 校验链路、自适应背压最小工程化与相关脚本化回归已完成。
- `H6` 是当前主阻塞，短窗、预检、single-session 执行模型切换、watchdog 护栏与故障注入前置任务已完成，但终局 `36000s` 长窗尚未完成。
- `G1/G2/G3` 继续冻结，直到 `H6.b.2.b` 给出稳定性结论。

## 当前阻塞与分流

- 活动入口是 `H6.b.2.b.ready`，需要先完成指标 review、launch checklist 和 5 分钟同路径 rehearsal。
- `H6.b.2.b` 才能给出正式长窗结论，短窗与 rehearsal 只能证明 readiness，不能直接解除 `G1`。
- `BLOCKED_ENV` 继续用于 `/dev/shm` 权限、对象存储可达性、`/tmp` 预算、`ENOSPC`、watchdog 执行面、log sink 或 `run_dir` 约束。
- `BLOCKED_SPEC` 继续用于阈值、契约、schema 或验收口径之间无法同时满足的冲突。

## 长窗 evidence 约束

- 正式执行模型是 `single_session_soak`，长窗产物必须落到固定 `run_dir`，不能写到 memory-backed root。
- `/dev/null` sink preflight 仍是启动前 fail-fast 护栏；未通过时只能按执行面阻塞分流，不得继续生成窗口结论。
- evidence 仍要覆盖 `stdout/stderr/trace`、`heartbeat`、`status`、watchdog 状态、decision 文件、`THRESHOLD_PROFILE_ID`、`THRESHOLD_DIFF_NOTE`。
- `LOCK_WAIT_SAMPLE_COUNT` 与 `BENCH_SAMPLE_COUNT` 必须非零，否则长窗结论无效。
- benchmark 默认产物根仍是 `tests/benchmarks/runs/<run_id>`，长窗与 benchmark 的机器可读 marker 语义保持不变。

## 近期已完成节点

- `H6.a` 已完成，给出进入 `H6.b` 的前置放行。
- `H6.b.1` 已完成，1 小时等价审计、采样链路修复、统一测试规划与执行模型去短测化已收口。
- `H6.b.2.0` 已完成，单次连续 `36008s` 长窗启动与留证链路已跑通。
- `H6.b.2.1` 已完成，单会话观测链路已补齐，锁样本与 benchmark 样本恢复非零。
- `H6.b.2.pre`、`H6.b.2.a`、`H6.b.2.b.0`、`H6.b.2.c` 已完成，说明 readiness 护栏、固定产物契约和故障注入 fail-fast gate 已具备。

## 基线锚点

- 不可变基线 Tag: `v0.5.0-read-miss-stable`
- Tag 提交: `cfeb740488df4480d01b9df6cf8c27ce880685de`
- 历史稳定推进点: `main@591456c`
- 当前长窗阈值与 checklist 参考: `docs/review/H6B_LONG_WINDOW.md`

## 下一步

1. 完成 `H6.b.2.b.ready` review 与 rehearsal。
2. 执行 `H6.b.2.b` 单次连续 `36000s` 长窗。
3. 依据长窗结论决定 `G1` 是否解锁，并继续 `H6.c` 的实验体系收口。
