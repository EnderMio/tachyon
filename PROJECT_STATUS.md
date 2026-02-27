# PROJECT_STATUS

更新时间: 2026-02-28（本地验收时间）
状态: GREEN（基线稳定，隔离治理完成）

## 1. 当前结论
- `READ_MISS rollback` 主链路通过，非沙盒 `gating single + gating stress` 已稳定通过。
- 并发污染治理已从 SHM/PID 层扩展到对象层，测试可信度显著提升。
- 当前可将 `main@591456c` 作为“基线之上的稳定推进点”。

## 2. 基线与版本锚点
- 不可变基线 Tag: `v0.5.0-read-miss-stable`
- Tag 指向提交: `cfeb740488df4480d01b9df6cf8c27ce880685de`
- 当前主线提交: `591456c feat(test-isolation): isolate shm/object lifecycle and harden worker cleanup paths`

## 3. 已完成里程碑
- READ_MISS 测试体系收口：
  - `gating single` 通过（核心 markers 齐全）。
  - `gating stress` 通过（`PASS=5, FAIL=0, SKIP=0`）。
- 并发隔离（测试基础设施）：
  - SHM 隔离：`TACHYON_SHM_NAME` 按 `RUN_ID` 唯一化。
  - 进程隔离：移除全局 `pkill`，改为 `WORKER_PID` 精确回收。
  - 对象隔离：`TARGET_FILE` 按 `RUN_ID` 唯一化，避免并发共享 key。
- 对象生命周期治理：
  - `RECOVERY_AUTO_CLEANUP_S3` 开关已落地（`0/1`）。
  - 在 `RECOVERY_AUTO_CLEANUP_S3=1` 下，对象删除后 `head-object` 返回 404，验证通过。

## 4. 最新非沙盒验证证据
- `tests/scripts/test_read_miss_rollback.sh`:
  - `RC=0`
  - `__FIRST_READ_FAILED=1`
  - `__GREP_OK=1`
  - `__CMP_OK=1`
- `tests/scripts/test_read_miss_rollback_stress.sh`:
  - `RC=0`
  - `__STRESS_PASS=5`
  - `__STRESS_FAIL=0`
  - `__STRESS_SKIP=0`
- `tests/scripts/test_recovery_auto.sh`:
  - 单次运行 `RC=0`，`[Recovery-Auto] PASS`
  - 并发 A/B 运行均 `RC=0`，`__SHM_NAME` 不同，`__TARGET_FILE` 不同
  - 清理开关 `RECOVERY_AUTO_CLEANUP_S3=1`：对象清理成功，`head-object` 404

## 5. 当前风险面
- 外部依赖风险：S3/SeaweedFS 可用性波动仍可能造成测试时延与偶发失败。
- 覆盖范围风险：并发隔离已覆盖 read_miss/recovery_auto，其他脚本需按同标准继续审计。
- 流程风险：若非沙盒准则被绕过，结论可信度会下降。

## 6. 正式判定规则
- 正式验收环境仅限非沙盒宿主机（可访问 `host.orb.internal` 且具备真实 `/dev/shm`）。
- `gating single` 通过条件：`RC=0` 且三核心 marker 完整。
- `gating stress` 通过条件：`FAIL=0` 且 `PASS>=1`。
- 全 `SKIP` 视为未收口，不可判定通过。

## 7. 当前工作区状态
- 已提交最新隔离治理提交：`591456c`
- 当前工作区未跟踪项：`TASK.md`（本地派工文件）
- 其余代码状态：干净

## 8. 下一阶段工作
- 将并发隔离标准推广到其余测试脚本（统一 RUN_ID/SHM/对象命名策略）。
- 在重要合并前固定执行：
  - `gating single`
  - `gating stress (>=5 rounds)`
  - `recovery_auto` 单次 + 并发烟测 + cleanup 开关验证
