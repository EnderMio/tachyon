# H5.h Test Review Report

> Historical record from an earlier H5 review cycle. Keep this file for audit context only; it is not current contributor workflow guidance.

## 审查范围与方法
- 范围：`tests/scripts/*.sh` 与 `tests/formal/*`，重点覆盖以下关键脚本：
  - `tests/scripts/test_read_miss_rollback.sh`
  - `tests/scripts/test_read_miss_rollback_stress.sh`
  - `tests/scripts/test_recovery_auto.sh`
  - `tests/scripts/test_backpressure_guard.sh`
  - `tests/scripts/test_crc32_guard.sh`
- 方法：
  - 静态代码审查（断言语义、失败信号、并发窗口、跳过逻辑）
  - `bash -n` 语法校验（证据文件：`/tmp/h5h_syntax_check.out`）
  - 断言覆盖映射（证据文件：`/tmp/h5h_assertion_matrix.out`）

## 覆盖地图（脚本 -> 目标能力 -> 当前结论）
| 脚本 | 目标能力 | 当前结论 |
|---|---|---|
| `tests/scripts/test_read_miss_rollback.sh` | 单轮 read-miss 注入与回滚恢复闭环 | 基本路径完整；存在失败原因未绑定与外部错误误分类风险 |
| `tests/scripts/test_read_miss_rollback_stress.sh` | 多轮稳定性统计（PASS/FAIL/SKIP） | 聚合统计可用；缺少每轮关键断言回放校验 |
| `tests/scripts/test_recovery_auto.sh` | 进程中断后 orphan 恢复与对象可见性 | 恢复路径可验证；缺失对象内容一致性断言（高风险） |
| `tests/scripts/test_backpressure_guard.sh` | 背压进入/释放/超时路径观测 | 事件观测齐全；释放判定与目标请求未强绑定（高风险） |
| `tests/scripts/test_crc32_guard.sh` | CRC32 正常路径 + 篡改后 fail-fast | 关键 marker 存在；并发收尾窗口导致潜在不稳定 |
| `tests/formal/h5i_model_check.py` | 锁顺序/重试/CRC 可见性/recover 提交不变量 | 建模质量良好；未纳入脚本回归链路 |

## 发现清单（按严重级别）

### P0
1. **[Coverage Gap] 恢复后仅验证对象存在，未验证内容完整性**
- 证据：`tests/scripts/test_recovery_auto.sh:287-289`（`recover-orphans` 后只调用 `verify_s3_object_exists`）。
- 影响：对象“存在”但内容损坏/截断时仍可能通过，无法保证恢复正确性。
- 最小修复动作（可直接执行）：
  - 在 recover 成功后追加“下载并校验内容”步骤（例如 `aws s3api get-object` 到临时文件后与预期长度/摘要比对）。

2. **[Assertion Weakness + False Positive] 背压释放断言未绑定本次写请求上下文**
- 证据：`tests/scripts/test_backpressure_guard.sh:248-251`（任意 `notify_open` 或 `exit_throttled|wakeup` 即置 `BP_RELEASE_OK=1`）。
- 影响：日志中无关事件即可触发通过，可能掩盖本轮目标写请求未真正完成释放。
- 最小修复动作（可直接执行）：
  - 在触发写入时打印唯一 request/tag（包含 `RUN_ID` + `WRITE_TARGET`），并将 release 判定 grep 收敛为同一 tag 的事件链。

### P1
3. **[Concurrency Window] CRC32 测试在异常收尾阶段存在竞争窗口**
- 证据：`tests/scripts/test_crc32_guard.sh:184-186`（worker kill 后立即 kill `BAD_WRITER_PID`，未做有界等待 + 状态校验）。
- 影响：可能在 metadata 尚未稳定时提前中断，导致偶发不产出预期 orphan，增加非确定性失败。
- 最小修复动作：
  - 用“TERM + 有界 wait + 超时后 KILL”的屏障替代直接 KILL，并记录 writer 退出原因。

4. **[Assertion Weakness] read-miss 首次读取失败仅校验 rc 非零，未绑定错误类型**
- 证据：`tests/scripts/test_read_miss_rollback.sh:392-408`。
- 影响：任意非预期错误（例如 shim 参数错误）也会被计入“符合预期失败”。
- 最小修复动作：
  - 对 `FIRST_READ_LOG` 增加错误模式白名单（例如 miss/ENOENT 对应 marker）并拒绝未知错误类型。

5. **[False Positive/False Negative] 外部故障识别正则过宽，可能吞掉真实回归**
- 证据：`tests/scripts/test_read_miss_rollback.sh:53-61,132-135`（`is_external_text` 命中后 `exit 77`）。
- 影响：内部缺陷若携带通用网络关键字可能被判定为外部原因跳过，降低失败信号可信度。
- 最小修复动作：
  - 将 external 判定改为“错误源 + 场景”双因子（例如限定 awscli 调用阶段 + endpoint 信息）。

6. **[Coverage Gap] 压测脚本缺少每轮关键 marker 校验**
- 证据：`tests/scripts/test_read_miss_rollback_stress.sh:55-76`。
- 影响：单轮脚本若出现“错误地返回 0”，压测聚合仍会判定 PASS，漏检率上升。
- 最小修复动作：
  - 每轮在 `round_log` 中验证 `__FIRST_READ_FAILED=1`、`__CMP_OK=1` 与 PASS marker 再计入 `PASS_COUNT`。

### P2
7. **[Coverage Gap] formal 检查未并入脚本回归入口**
- 证据：`tests/formal/README.md:10-17` 仅描述手工运行入口。
- 影响：关键不变量退化时，脚本回归链路无法第一时间拦截。
- 最小修复动作：
  - 在 CI 或 nightly 脚本增加 `python3 tests/formal/h5i_model_check.py` 并校验关键输出键。

8. **[Concurrency Window + False Negative] 日志等待逻辑在子进程退出时提前中断**
- 证据：`tests/scripts/test_backpressure_guard.sh:57-60`（`HOLD_PID` 退出即 break）。
- 影响：日志刷新滞后场景下可能错过本应可见 marker，产生偶发误报失败。
- 最小修复动作：
  - 在进程退出后增加短暂 drain 窗口并二次 grep（例如 1-2 秒）。

## 可执行修复清单
### P0
- `tests/scripts/test_recovery_auto.sh`：恢复后增加对象内容一致性校验（长度 + 摘要/字节比对）。
- `tests/scripts/test_backpressure_guard.sh`：release/timeout 断言与本次 `RUN_ID`、`WRITE_TARGET` 强绑定。

### P1
- `tests/scripts/test_crc32_guard.sh`：bad writer 收尾改为屏障式等待（TERM->wait->KILL）。
- `tests/scripts/test_read_miss_rollback.sh`：首次失败原因白名单化，external 分类收窄。
- `tests/scripts/test_read_miss_rollback_stress.sh`：纳入 round log marker 机审。

### P2
- `tests/formal/h5i_model_check.py`：接入 CI/nightly。
- `tests/scripts/test_backpressure_guard.sh`：进程退出后的日志 flush/drain 二次检测。

## H6 放行建议与前置条件
- 建议：`BLOCK_H6`
- 原因：存在 2 项 P0（恢复完整性断言缺失、背压释放判定弱绑定），当前测试可产生“伪通过”。
- 放行前置条件（最小集合）：
  1. 完成 P0 两项修复并通过对应脚本回归。
  2. 至少完成 1 项 P1（推荐优先 `test_read_miss_rollback_stress.sh` 的 per-round marker 校验），降低误判概率。
  3. 保持 `bash -n` 语法校验 5/5 通过。
