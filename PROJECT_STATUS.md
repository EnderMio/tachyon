# PROJECT_STATUS

更新时间: 2026-02-27
状态: GREEN (当前主线通过)

## 1. 项目当前结论
- `READ_MISS rollback` 相关业务逻辑已通过。
- 验收体系已完成收口，核心问题从“功能正确性”转为“回归维持与环境稳定性监控”。
- 当前可将本状态作为后续开发和回归的基线版本。

## 2. 当前目标
在不回退现有行为的前提下，维持以下三点长期稳定:
- 非沙盒正式验收路径固定可复现。
- `gating` 与 `diagnostic` 验收模式职责清晰且不混用。
- 单轮证据可追踪 (`RUN_ID`, `LOG_DIR`) 且不受历史日志污染。

## 3. 已完成事项
### 3.1 业务逻辑修复
- Worker 在 `READ_MISS` 下载失败时执行安全回退，不再走高风险错误状态流转。
- Shim 等待逻辑可识别回退状态并返回可重试错误，避免无界等待。

### 3.2 验收体系修复
- 已引入 `READ_MISS_MODE`:
  - `gating`: 正式判定模式。
  - `diagnostic`: 排障辅助模式。
- 单轮日志隔离已生效:
  - 每轮产出唯一 `__RUN_ID` 与 `__LOG_DIR`。
  - 避免跨轮日志复用造成误判。
- `SKIP(77)` 语义已收紧:
  - 仅用于明确外部不可用场景（DNS/连接拒绝/连接超时/503/504）。

### 3.3 文档与流程收口
- `TASK.md`、`PLAN.md`、`PROJECT_STATUS.md` 口径已对齐。
- 非沙盒准则已固化为正式验收硬约束。

## 4. 最新验证证据（非沙盒宿主机）
### 4.1 Gating Single
- 命令: `READ_MISS_MODE=gating bash tests/scripts/test_read_miss_rollback.sh`
- 退出码: `RC=0`
- 关键标记:
  - `__MISS_INJECT_METHOD=delete`
  - `__FIRST_READ_FAILED=1`
  - `__GREP_OK=1`
  - `__CMP_OK=1`
- 结果: 通过（无 `__SKIP_*`）

### 4.2 Gating Stress (5 轮)
- 命令: `READ_MISS_MODE=gating READ_MISS_STRESS_ROUNDS=5 bash tests/scripts/test_read_miss_rollback_stress.sh`
- 退出码: `RC=0`
- 汇总标记:
  - `__STRESS_PASS=5`
  - `__STRESS_FAIL=0`
  - `__STRESS_SKIP=0`
- 结果: 通过

### 4.3 Diagnostic Single
- 命令: `READ_MISS_MODE=diagnostic bash tests/scripts/test_read_miss_rollback.sh`
- 退出码: `RC=0`
- 关键标记:
  - `__MISS_INJECT_METHOD=delete`
  - `__FIRST_READ_FAILED=1`
  - `__GREP_OK=1`
  - `__CMP_OK=1`
- 结果: 通过（本轮未触发 fallback）

## 5. 正式判定规则（当前基线）
- 正式验收环境: 非沙盒宿主机（可访问 `host.orb.internal` 且具备真实 `/dev/shm` 权限）。
- 通过线保持不变:
  - `gating single`: `RC=0` 且三核心标记齐全。
  - `gating stress`: `FAIL=0` 且 `PASS>=1`。
- 否决条件:
  - 全 `SKIP` 视为未收口。
  - 任何沙盒结果不得作为最终结论。

## 6. 风险与关注项
- 外部依赖风险:
  - S3/SeaweedFS 可用性波动会影响 `SKIP` 比例与验收时延。
- 流程风险:
  - 若并发跑多组测试，可能造成日志/进程相互污染。
- 维护风险:
  - 后续若修改 `tests/scripts` 逻辑，需防止 `gating` 与 `diagnostic` 语义漂移。

## 7. 下一阶段工作
- 将当前通过结果作为回归基线接入日常验证。
- 每次重大改动后至少执行:
  1. `gating single`
  2. `gating stress (>=5 rounds)`
- 若出现回归，先定位为“环境问题 or 逻辑问题”，再决定是否进入代码修复流程。
