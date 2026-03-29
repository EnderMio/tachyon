# tests/formal AGENTS

Scope: `tests/formal/**`

## OVERVIEW

H5.i bounded model-check 与 invariant checker 目录，输出面向机审和可归档证据。

## WHERE TO LOOK

| Task | Location | Notes |
| --- | --- | --- |
| Operator guide | `README.md` | 运行命令与 required markers |
| Checker implementation | `h5i_model_check.py` | state exploration 与 marker emission |

## COMMANDS

```bash
python3 tests/formal/h5i_model_check.py
python3 tests/formal/h5i_model_check.py > /tmp/h5i_model_check.out 2>&1
```

## CONVENTIONS

- 严格保留 `README.md` 里列出的 `H5I_*` output markers。
- 保持 invariant ID、README 映射与实现输出同步。
- 该目录产物要保持 deterministic、grep-friendly、machine-readable，它不是普通调试日志脚本。

## ANTI-PATTERNS

- 不要改 marker key、counterexample 前缀或输出顺序，除非同轮更新契约文档。
- 不要把无关实验揉进 `h5i_model_check.py`。状态模型实质变化请新建 checker 或同步更新文档。
- 不要让 `README.md` 与实现在运行命令、invariant 列表或输出 schema 上漂移。
