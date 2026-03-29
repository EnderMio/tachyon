# Current Work Note

更新时间: 2026-03-29

本文件现在只是可选工作笔记或临时 scratchpad，不再承担集中任务编排职责，也不是必须追加的工作流通道。活动路线请看 `PLAN.md`，当前状态请看 `PROJECT_STATUS.md`，更早的任务分派与旧记录保留在仓库历史中。

## 当前关注点

- 当前活动入口是 `H6.b.2.b.ready`。
- 当前目标是完成 readiness review、launch checklist，以及在 preflight 清晰时执行 5 分钟同路径 rehearsal。
- 正式 `36000s` 长窗仍是单独步骤 `H6.b.2.b`，不能用 rehearsal 结果替代。

## 建议用法

- 需要临时记录背景、待办、命令或 open questions 时，可以直接在这里写短笔记。
- 需要结构化工作项时，优先从 `TASK_TEMPLATE.md` 复制模板。
- 需要长期留存的结论、阈值或 evidence contract 时，应回写到对应活动文档、review 文档或运行产物目录，而不是只留在这里。

## 仍保留的 traceability 语义

以下字段仍是有效的机器可读 traceability 契约，键名不要改，必要时可在具体工作项或运行记录中使用：

- `PATCH_APPLIED=<0|1>`
- `COMMIT_CREATED=<0|1>`
- `COMMIT_HASH=<hash|N/A>`
- `SEAL_MODE=<NONE|SPLIT_COMMIT|ANNOTATED_SEAL>`
- `CARRYOVER_FILES=<comma-separated|NONE>`
- `RELEASE_DECISION=<COMMITTED|SEALED_BLOCKED|BLOCKED_ENV|BLOCKED_SPEC>`

补充说明：

- `BLOCKED_ENV` 用于环境、依赖或执行面阻塞。
- `BLOCKED_SPEC` 用于规格、阈值、schema 或验收口径彼此冲突。
- `SEALED_BLOCKED` 仍表示已改动但未提交，需要说明 hunk 归属、阻塞原因与下一最小动作。

## 当前活动参考

- 活动路线: `PLAN.md`
- 当前状态: `PROJECT_STATUS.md`
- 长窗 review 与 checklist: `docs/review/H6B_LONG_WINDOW.md`
- 历史快照: 仓库历史中的 `PLAN.md`、`PROJECT_STATUS.md` 与 `TASK.md` 旧版本
