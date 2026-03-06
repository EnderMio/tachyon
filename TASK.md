# 当前任务 (Task)

## 任务背景
基于人工指令“希望尝试形式化规格 + 模型检查”，在不替代 `H5.h` 闸门的前提下，新增并行任务 `H5.i`。
本任务目标是对 `per-file lock / recover retry / CRC 发布时序` 建立最小形式化规格与可执行模型检查 PoC，输出可审计证据与后续落地建议。

## 执行步骤
1. 前置快照与边界确认
   - 执行并留档：
     - `git status --short > /tmp/h5i_git_status_pre.out`
     - `git diff --name-only > /tmp/h5i_diff_name_pre.out`
   - 任务边界：禁止修改业务代码文件；仅允许修改以下路径：
     - `docs/formal/*`
     - `tests/formal/*`
     - `TASK.md`（仅反馈区追加）
   - 若发现任务边界外业务代码脏改风险，立即停止并回填唯一阻塞原因。

2. 准备目录并产出最小形式化规格
   - 创建目录（若不存在）：
     - `mkdir -p docs/formal tests/formal`
   - 新建并填写 `docs/formal/H5I_SPEC.md`，至少包含：
     - 状态变量定义（lock owner/epoch、retry counter、crc meta state）。
     - 关键转移（acquire/release、timeout/retry、crc invalidate/publish）。
     - 不变量（至少 4 条）：
       - 无锁序反转导致死锁。
       - 非 `ETIMEDOUT` 错误不进入重试分支。
       - CRC `VALID` 仅在 publish 后可见。
       - recover commit 成功路径不会跳过一致性检查。

3. 产出可执行模型检查 PoC
   - 新建 `tests/formal/h5i_model_check.py`（有界状态探索器），并新建 `tests/formal/README.md`（运行说明）。
   - 运行并留档：
     - `python3 tests/formal/h5i_model_check.py > /tmp/h5i_model_check.out 2>&1`
   - 模型输出至少包含键（键名不可改）：
     - `H5I_MODEL_CHECK_PASS=<0|1>`
     - `H5I_STATE_SPACE_SIZE=<int>`
     - `H5I_STATE_SPACE_MIN_OK=<0|1>`（`H5I_STATE_SPACE_SIZE>=20` 时为 `1`）
     - `H5I_INVARIANTS_CHECKED=<int>`
     - `H5I_TRANSITIONS_DEFINED=<int>`
     - `H5I_TRANSITIONS_COVERED=<int>`
     - `H5I_TRANSITIONS_DEFINED_MIN_OK=<0|1>`（`H5I_TRANSITIONS_DEFINED>=4` 时为 `1`）
     - `H5I_TRANSITION_COVERAGE_OK=<0|1>`（`DEFINED>0` 且 `COVERED == DEFINED` 时为 `1`）
     - `H5I_COUNTEREXAMPLE_COUNT=<int>`

4. 形成实现可追溯映射与决策
   - 产出 `/tmp/h5i_traceability.out`，必须满足：
     - 每条不变量均有对应映射条目（脚本/marker/日志证据点），或显式标注 `GAP`。
     - 汇总键（键名不可改）：
       - `H5I_TRACE_TOTAL_INVARIANTS=<int>`
       - `H5I_TRACE_MAPPED_COUNT=<int>`
       - `H5I_TRACE_GAP_COUNT=<int>`
       - `H5I_TRACE_COMPLETE=<0|1>`（`MAPPED_COUNT + GAP_COUNT == TOTAL_INVARIANTS` 时为 `1`）
       - `H5I_TRACE_INV_ALIGNED=<0|1>`（`H5I_TRACE_TOTAL_INVARIANTS == H5I_INVARIANTS_CHECKED` 时为 `1`）
       - `H5I_TRACE_MEANINGFUL=<0|1>`（`TRACE_COMPLETE=1` 且 `MAPPED_COUNT>=2` 且 `GAP_COUNT<TOTAL_INVARIANTS` 时为 `1`）
   - 产出 `/tmp/h5i_decision.out`，至少包含键（键名不可改）：
     - `H5I_EVIDENCE_COMPLETE=<0|1>`
     - `H5I_SPEC_COMPLETE=<0|1>`
     - `H5I_MODEL_CHECK_PASS=<0|1>`
     - `H5I_STATE_SPACE_MIN_OK=<0|1>`
     - `H5I_TRANSITIONS_DEFINED_MIN_OK=<0|1>`
     - `H5I_TRANSITION_COVERAGE_OK=<0|1>`
     - `H5I_COUNTEREXAMPLE_COUNT=<int>`
     - `H5I_TRACE_COMPLETE=<0|1>`
     - `H5I_TRACE_INV_ALIGNED=<0|1>`
     - `H5I_TRACE_MEANINGFUL=<0|1>`
     - `H5I_READY_FOR_VALIDATOR=<0|1>`
     - `H5I_RECOMMENDATION=<KEEP_PILOT|EXPAND_SCOPE|BLOCKED_ENV>`
     - `H5I_DECISION_CONSISTENT=<0|1>`
     - `H5I_MIN_ACTION=<...>`
   - 决策一致性硬约束（必须满足）：
      - 若 `H5I_MODEL_CHECK_PASS=1`，则 `H5I_COUNTEREXAMPLE_COUNT=0`。
      - 若 `H5I_COUNTEREXAMPLE_COUNT>0`，则 `H5I_RECOMMENDATION!=KEEP_PILOT`。
      - 若 `H5I_STATE_SPACE_MIN_OK=0` 或 `H5I_TRANSITIONS_DEFINED_MIN_OK=0` 或 `H5I_TRANSITION_COVERAGE_OK=0`，则 `H5I_RECOMMENDATION!=KEEP_PILOT`。
      - 若 `H5I_TRACE_MEANINGFUL=0` 或 `H5I_TRACE_INV_ALIGNED=0`，则 `H5I_RECOMMENDATION!=KEEP_PILOT`。
      - 若 `H5I_RECOMMENDATION=KEEP_PILOT`，则必须同时满足：
        - `H5I_MODEL_CHECK_PASS=1`
        - `H5I_COUNTEREXAMPLE_COUNT=0`
        - `H5I_STATE_SPACE_MIN_OK=1`
        - `H5I_TRANSITIONS_DEFINED_MIN_OK=1`
        - `H5I_TRANSITION_COVERAGE_OK=1`
        - `H5I_TRACE_INV_ALIGNED=1`
        - `H5I_TRACE_MEANINGFUL=1`
   - `H5I_DECISION_CONSISTENT` 计算规则（可复算，禁止主观填写）：
      - 令 A=`(H5I_MODEL_CHECK_PASS==1 -> H5I_COUNTEREXAMPLE_COUNT==0)`；
      - 令 B=`(H5I_COUNTEREXAMPLE_COUNT>0 -> H5I_RECOMMENDATION!=KEEP_PILOT)`；
      - 令 C=`((H5I_STATE_SPACE_MIN_OK==0 || H5I_TRANSITIONS_DEFINED_MIN_OK==0 || H5I_TRANSITION_COVERAGE_OK==0) -> H5I_RECOMMENDATION!=KEEP_PILOT)`；
      - 令 D=`((H5I_TRACE_MEANINGFUL==0 || H5I_TRACE_INV_ALIGNED==0) -> H5I_RECOMMENDATION!=KEEP_PILOT)`；
      - 令 E=`(H5I_RECOMMENDATION==KEEP_PILOT -> H5I_MODEL_CHECK_PASS==1 && H5I_COUNTEREXAMPLE_COUNT==0 && H5I_STATE_SPACE_MIN_OK==1 && H5I_TRANSITIONS_DEFINED_MIN_OK==1 && H5I_TRANSITION_COVERAGE_OK==1 && H5I_TRACE_INV_ALIGNED==1 && H5I_TRACE_MEANINGFUL==1)`；
      - 当且仅当 `A && B && C && D && E` 为真时，`H5I_DECISION_CONSISTENT=1`，否则为 `0`。

5. 提交优先收口与字段回填
   - 优先路径：形成原子提交，仅允许暂存：
     - `docs/formal/H5I_SPEC.md`
     - `tests/formal/h5i_model_check.py`
     - `tests/formal/README.md`
     - `TASK.md`（仅反馈区追加）
   - 留档：
     - `git status --short > /tmp/h5i_git_status_post.out`
     - `git diff --name-only > /tmp/h5i_diff_name_post.out`
     - 若提交成功：
       - `git log --oneline -n 5 > /tmp/h5i_git_log_post.out`
       - `git show --name-only --oneline -n 1 > /tmp/h5i_last_commit_files.out`

6. 在反馈区回填提交与封板字段（键名不可改）
   - `PATCH_APPLIED=<0|1>`
   - `COMMIT_CREATED=<0|1>`
   - `COMMIT_HASH=<hash|N/A>`
   - `SEAL_MODE=<NONE|SPLIT_COMMIT|ANNOTATED_SEAL>`
   - `CARRYOVER_FILES=<comma-separated|NONE>`
   - `RELEASE_DECISION=<COMMITTED|SEALED_BLOCKED|BLOCKED_ENV|BLOCKED_SPEC>`

## 验收标准
- [ ] 必交证据文件存在且可读：`/tmp/h5i_git_status_pre.out`、`/tmp/h5i_diff_name_pre.out`、`/tmp/h5i_model_check.out`、`/tmp/h5i_traceability.out`、`/tmp/h5i_decision.out`、`/tmp/h5i_git_status_post.out`、`/tmp/h5i_diff_name_post.out`；若走提交路径还需 `/tmp/h5i_git_log_post.out`、`/tmp/h5i_last_commit_files.out`。
- [ ] 仓库内必须新增/更新：`docs/formal/H5I_SPEC.md`、`tests/formal/h5i_model_check.py`、`tests/formal/README.md`。
- [ ] 模型检查输出必须满足：`H5I_INVARIANTS_CHECKED>=4`、`H5I_STATE_SPACE_SIZE>=20`、`H5I_STATE_SPACE_MIN_OK=1`、`H5I_TRANSITIONS_DEFINED>=4`、`H5I_TRANSITIONS_DEFINED_MIN_OK=1`、`H5I_TRANSITION_COVERAGE_OK=1`、`H5I_MODEL_CHECK_PASS=1`、`H5I_COUNTEREXAMPLE_COUNT=0`。
- [ ] 可追溯映射完整性必须满足：`H5I_TRACE_COMPLETE=1`、`H5I_TRACE_TOTAL_INVARIANTS>=4`、`H5I_TRACE_TOTAL_INVARIANTS==H5I_INVARIANTS_CHECKED`、`H5I_TRACE_INV_ALIGNED=1`、`H5I_TRACE_MAPPED_COUNT>=2`、`H5I_TRACE_GAP_COUNT<H5I_TRACE_TOTAL_INVARIANTS`、`H5I_TRACE_MEANINGFUL=1`。
- [ ] 决策一致性必须满足：`H5I_DECISION_CONSISTENT=1`，且 `H5I_RECOMMENDATION` 与模型结果满足第 4 步硬约束。
- [ ] 任务边界满足：不得修改业务代码文件。
- [ ] `H5I_EVIDENCE_COMPLETE=1` 且 `H5I_READY_FOR_VALIDATOR=1`。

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
- [ ] 若 `RELEASE_DECISION=SEALED_BLOCKED`，必须在反馈区给出阻塞原因与下一最小动作。
- [ ] 若 `RELEASE_DECISION=BLOCKED_SPEC`，需标注冲突条款并按契约冲突流程分流。

---
## Worker 反馈区
**@Worker：请在任务结束后，将执行结果、命令输出或错误日志追加 (Append) 到此分隔线下方。**
