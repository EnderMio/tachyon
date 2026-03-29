# tests/scripts AGENTS

Scope: `tests/scripts/**`

## OVERVIEW

Shell 和 Python 编排树，负责回归 gate、长窗运行、矩阵实验与 machine-readable 决策产物。

## WHERE TO LOOK

| Task | Location | Notes |
| --- | --- | --- |
| Protocol orchestrator | `run_v2_protocol_suite.sh` | suite fan-out 与 output-root 校验 |
| Long-window / H6B2 flow | `run_h6b2_10h_window.sh`, `run_h6b2_10h_supervised.sh` | admission / evidence gate |
| Regression example | `test_read_miss_rollback.sh` | `__KEY=` marker、`exit 77` skip |
| Shared helpers | `longtest_common.py` | 共享 decision / report 协议 |

## COMMANDS

```bash
bash tests/scripts/run_v2_protocol_suite.sh --help
bash tests/scripts/test_read_miss_rollback.sh
python3 tests/scripts/run_longtest_suite.py --help
```

## CONVENTIONS

- `test_*` 更偏断言或回归面，`run_*` 更偏 orchestrator，常见形态是 `set -u -o pipefail` 加手工返回码分类。
- `test_*.sh` 通常走更严格的 `set -euo pipefail`。不要把两类脚本强行统一成一种错误处理模型。
- `tachyon.env` 与外部命令，如 `aws`、`timeout`、`pkill`、`tc`、`python3`、已构建二进制，都是 preflight 依赖，不是可选便利项。
- 保留 machine-readable 产物与 marker：`decision.out`、`status.env`、`manifest.json`、`protocol_summary.*`、`__SKIP_*`、`__STRESS_*`、其他 `__KEY=value` 行。
- 维持 `RC=77` 与 `BLOCKED_ENV` 语义，让环境阻塞与产品回归保持可区分。
- 遵守 output-root 约束。协议或长窗脚本明确拒绝 tmpfs、ramfs 或其他 memory-backed 输出根。

## ANTI-PATTERNS

- 不要重命名 marker key 或 artifact filename，除非同轮更新所有 parser 与 contract test。
- 不要把关键长窗 evidence sink 重定向到 `/dev/null`。
- 不要把 skip、blocked-env、assertion failure 压平成同一种非零返回路径。
- 不要把脚本产物塞进 `build/`。这些文件有独立证据根与清理策略。
