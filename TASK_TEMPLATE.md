# 工作项模板

## 任务背景
- 说明任务目标、触发原因与相关上下文。
- 如有历史材料，仅引用必要链接或文件路径，不把历史流程当活动要求。

## 执行步骤
1. ...
2. ...

## 验收标准
- [ ] 必须通过的测试、检查或无报错条件。
- [ ] 必须创建或修改的具体文件。
- [ ] 需要保留的 machine-readable 产物、marker 或返回码语义。

## Traceability 字段（必填，键名不可改）
- `PATCH_APPLIED=<0|1>`
- `COMMIT_CREATED=<0|1>`
- `COMMIT_HASH=<hash|N/A>`
- `SEAL_MODE=<NONE|SPLIT_COMMIT|ANNOTATED_SEAL>`
- `CARRYOVER_FILES=<comma-separated|NONE>`
- `RELEASE_DECISION=<COMMITTED|SEALED_BLOCKED|BLOCKED_ENV|BLOCKED_SPEC>`

`BLOCKED_SPEC` 表示本轮被规格、契约或验收口径冲突阻塞，需要按规格阻塞分流；该结论不计入实现失败，也不应替代 `BLOCKED_ENV`。

## 回填一致性规则
- [ ] 若 `COMMIT_CREATED=1`，则 `COMMIT_HASH` 必须有效且 `SEAL_MODE=NONE`。
- [ ] 若 `COMMIT_CREATED=0` 且 `PATCH_APPLIED=1`，则 `SEAL_MODE!=NONE` 且 `CARRYOVER_FILES!=NONE`。
- [ ] 若 `RELEASE_DECISION=COMMITTED`，必须可由 `git show --name-only <COMMIT_HASH>` 审计。
- [ ] 若 `RELEASE_DECISION=SEALED_BLOCKED`，必须记录 hunk 归属、阻塞原因与下一最小动作。
- [ ] 若 `RELEASE_DECISION=BLOCKED_SPEC`，必须记录冲突条款来源与定位、冲突判定依据、分流结论，以及下一最小动作，并明确该结论不计入实现失败。

## 执行记录
- 在本节追加执行结果、命令输出摘要、错误日志路径或补充说明。
