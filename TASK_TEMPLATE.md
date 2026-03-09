# 当前任务 (Task)

## 任务背景
（简述为什么要做这个任务，以及它在 `PLAN.md` 中的位置）

## 执行步骤
1. ...
2. ...

## 验收标准
- [ ] 必须通过的测试或必须没有报错。
- [ ] 必须创建或修改的具体文件。

## 提交与封板回填字段（必填，键名不可改）
- `PATCH_APPLIED=<0|1>`
- `COMMIT_CREATED=<0|1>`
- `COMMIT_HASH=<hash|N/A>`
- `SEAL_MODE=<NONE|SPLIT_COMMIT|ANNOTATED_SEAL>`
- `CARRYOVER_FILES=<comma-separated|NONE>`
- `RELEASE_DECISION=<COMMITTED|SEALED_BLOCKED|BLOCKED_ENV|BLOCKED_SPEC>`

## 回填一致性规则
- [ ] 若 `COMMIT_CREATED=1`，则 `COMMIT_HASH` 必须有效且 `SEAL_MODE=NONE`。
- [ ] 若 `COMMIT_CREATED=0` 且 `PATCH_APPLIED=1`，则 `SEAL_MODE!=NONE` 且 `CARRYOVER_FILES!=NONE`。
- [ ] 若 `RELEASE_DECISION=COMMITTED`，必须可由 `git show --name-only <COMMIT_HASH>` 审计。
- [ ] 若 `RELEASE_DECISION=SEALED_BLOCKED`，必须在反馈区给出 hunk 归属与下一最小动作。
- [ ] 若 `RELEASE_DECISION=BLOCKED_SPEC`，需标注冲突条款并按契约冲突流程分流。

---
## Worker 反馈区
**@Worker：请在任务结束后，将执行结果、命令输出或错误日志追加 (Append) 到此分隔线下方。**

