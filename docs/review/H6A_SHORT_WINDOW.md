# H6.a Short-Window Stability Audit

> Historical record from an earlier H6 review cycle. Keep this file for audit context only; it is not active contributor guidance or a current execution checklist.

## 执行面说明
- 执行时间: 2026-03-06
- 执行目录: `/Users/ender/Workspace/Tachyon`
- 环境加载: `source tachyon.env` 成功（`__H6A_ENV_LOADED=0`）
- `/dev/shm` 可写探测: `__SHM_RW_PROBE=1`
- 说明: 初次探测在沙箱内出现 `/dev/shm` 权限拒绝，随后在可写 `/dev/shm` 的执行面重跑探测与回归脚本并留档。

## 命令清单
1. 基线与边界快照
- `git status --short > /tmp/h6a_git_status_pre.out`
- `git diff --name-only > /tmp/h6a_diff_name_pre.out`

2. 环境预检
- `bash -lc 'source tachyon.env; echo "__H6A_ENV_LOADED=$?"' > /tmp/h6a_env_check.out 2>&1`
- `bash -lc 'probe="/dev/shm/tachyon_h6a_probe_$$"; : > "${probe}" && echo "__SHM_RW_PROBE=1" && rm -f "${probe}" || echo "__SHM_RW_PROBE=0"' > /tmp/h6a_shm_probe.out 2>&1`

3. 构建与最小回归
- `cmake --build build -j4 > /tmp/h6a_build.out 2>&1` (rc=0)
- `bash tests/scripts/test_read_miss_rollback.sh > /tmp/h6a_read_miss_single.out 2>&1` (rc=0)
- `bash tests/scripts/test_read_miss_rollback_stress.sh > /tmp/h6a_read_miss_stress.out 2>&1` (rc=0)
- `bash tests/scripts/test_recovery_auto.sh > /tmp/h6a_recovery_auto.out 2>&1` (rc=0)
- `bash tests/scripts/test_backpressure_guard.sh > /tmp/h6a_backpressure_guard.out 2>&1` (rc=0)
- `bash tests/scripts/test_crc32_guard.sh > /tmp/h6a_crc32_guard.out 2>&1` (rc=0)
- marker 汇总: `/tmp/h6a_marker_scan.out`
- 结论键值: `/tmp/h6a_decision.out`

## 关键指标摘要
- 构建结果: 成功（`/tmp/h6a_build.out`）
- 最小回归脚本返回码: 5/5 成功（全部 rc=0）
- 关键 PASS marker:
  - `[ReadMiss-Rollback] PASS`
  - `__STRESS_PASS=10`, `__STRESS_FAIL=0`
  - `[Recovery-Auto] PASS`
  - `[CRC32-Guard] PASS`
  - `__BP_CMD_RC=0`
- marker 扫描全局计数（来自 `/tmp/h6a_marker_scan.out`）:
  - `PASS_count=47`
  - `FAIL_count=17`
  - `timeout_count=5`
  - `retry_count=25`
  - `obs_v1_count=0`

## 结论
- `H6A_PRECHECK_OK=1`
- `H6A_BUILD_OK=1`
- `H6A_MIN_REGRESSION_OK=1`
- `H6A_METRIC_EVIDENCE_OK=1`
- `H6A_READY_FOR_H6B=1`
- `H6A_RECOMMENDATION=PROCEED_H6B`

## 风险与说明
- `FAIL_count` 为关键字命中统计，不等价于“用例失败次数”；需结合脚本返回码与 PASS marker 解读。
- `obs_v1_count=0` 表示本轮日志未出现该字样；若 H6.b 依赖该观测维度，需在下一轮明确增加对应 marker 或观测点。
- 回归依赖外部执行面（`/dev/shm`、S3/本地环境）稳定性；建议在 H6.b 固化执行面前置检查，避免因运行面差异造成伪回归。
