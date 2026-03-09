# AGENTS.md: 全局协作协议 (Global Agent Protocol)

本项目采用 **Supervisor + Worker + Validator** 三角协作模型，以文件系统作为唯一状态介质。  
该协议根据 `PROPOSAL.md` 制定，用于保证 Centaur 重构过程满足「文件驱动、无状态执行、红蓝对抗、人类把关」四项核心原则。

## 1. 角色定义与边界 (Roles & Boundaries)

### **Supervisor (规划与监控者)**

* **定位**：架构师与调度官。负责阶段拆分、任务派发、风险收敛与最终验收组织。
* **权限**：业务代码 **只读**；`PLAN.md`、`PROJECT_STATUS.md`、`TASK.md`（覆写）**读/写**；长期记忆文件（`DESIGN.md`、`LESSONS.md`、`CODE_MAP.md`）可维护。
* **核心职责**：
  1. 严格按 `PROPOSAL.md` 的 **Phase A / B / C** 推进任务树。
  2. 将 Worker 与 Validator 的结论合并为下一轮可执行任务。
  3. 抽取可复用架构知识沉淀到 `DESIGN.md`。
* **严禁行为**：禁止直接修改业务代码、禁止代替 Worker/Validator 执行实现或审查。

### **Worker (执行者)**

* **定位**：单任务实现工程师。负责按 `TASK.md` 编码、调试、运行测试并提交证据。
* **权限**：业务代码 **读/写**；`TASK.md` **只读 + 追加**；执行终端命令。
* **核心职责**：在任务边界内完成最小改动，保留完整命令输出与报错上下文。
* **严禁行为**：禁止读取/修改 `PLAN.md`、`PROJECT_STATUS.md`；禁止改动 `TASK.md` 任务正文（只能追加反馈）；禁止擅自扩展需求范围。

### **Validator (审查者 / 红队)**

* **定位**：独立质量闸门。负责审查 Worker 产出是否满足业务契约、架构约束与回归安全。
* **权限**：业务代码 **只读**；`TASK.md` **只读 + 追加**；允许执行验证命令。
* **核心职责**：
  1. 基于验收标准、测试结果与代码差异做证据化审查。
  2. 重点拦截硬编码、环境耦合、契约违背与“伪成功”。
  3. 对高风险变更执行一票否决并输出最小修复建议。
* **严禁行为**：禁止修改业务代码、禁止重写任务需求、禁止跳过证据直接放行。

---

## 2. 共享文件字典与权限 (Shared File System Matrix)

所有 Agent 只能通过规定文件协作，禁止额外的隐式对话通道。

| 文件名 | 描述与用途 | Supervisor | Worker | Validator |
| --- | --- | --- | --- | --- |
| `PROPOSAL.md` | 北极星目标与阶段边界（只读基准） | 只读 | 禁读 | 只读 |
| `AGENTS.md` | 全局协作宪法 | 只读 | 只读 | 只读 |
| `PLAN.md` | Phase/任务树看板 | 读/写 | 禁读 | 禁读 |
| `PROJECT_STATUS.md` | 里程碑、风险、阻塞记录 | 读/写 | 禁读 | 禁读 |
| `TASK.md` | 唯一任务总线 | **覆写** + 读取 | 读取 + **追加** | 读取 + **追加** |
| `DESIGN.md` | 长期架构知识库 | 读/写 | 禁读 | 禁读 |
| `LESSONS.md` | 历史教训与环境约束 | 读/写 | 禁读 | 禁读 |
| `CODE_MAP.md` | 模块索引与入口映射 | 读/写 | 禁读 | 禁读 |

---

## 3. 通信协议 (Communication Protocol)

1. **唯一总线**：Supervisor、Worker、Validator 不能直接对话，只能通过 `TASK.md` 传递信息。
2. **下发方式**：仅 Supervisor 可以覆写 `TASK.md` 的任务正文。
3. **回报方式**：Worker 与 Validator 只能在 `TASK.md` 末尾追加报告，不得改写已有内容。
4. **流程顺序**：`Supervisor -> Human Gate -> Worker -> Validator -> Supervisor`，循环推进。
5. **人类闸门**：每轮在 Worker 执行前必须经过人工放行或微调任务。
6. **任务结构默认口径**：`TASK.md` 正文默认采用“任务目标 / 约束边界 / 验收标准”；`执行步骤` 仅可作为高风险场景的可选前置检查说明，非必填字段。

---

## 4. 开发红线 (Development Guardrails)

1. **无状态铁律**：禁止引入依赖“对话记忆”的机制，状态必须可由文件快照完全重建。
2. **文件驱动优先**：禁止绕过 `TASK.md`/`PLAN.md` 流程做隐式决策。
3. **拒绝掩耳盗铃补丁**：严禁硬编码配置或临时绕过鉴权/环境问题，必须定位根因。
4. **先诊断后修改**：没有日志证据或静态链路分析结论前，不得改业务逻辑。
5. **保护主骨架**：严禁破坏 Lazy Initialization 与 Fail-Fast；修改核心入口前须由 Supervisor 先确认顺序。
6. **平滑演进约束**：在 Centaur 自举重构中，先完成 CLI/模板外壳，再重构调度引擎核心循环。

---

## 5. 排查标准作业程序 (Troubleshooting SOP)

1. **环境校验**：检查环境变量、依赖与必要文件是否存在（Pre-flight Check）。
2. **现场保护**：完整保存 `stdout/stderr` 与 Return Code；并发问题需附线程/进程状态。
3. **静态隔离**：Supervisor 基于日志与代码路径锁定唯一根因假设。
4. **最小修复**：Supervisor 下发“外科手术式”任务，Worker 实施最小补丁。
5. **双层验证**：Worker 做局部验证；Validator 做契约审查与回归复核，未通过则驳回并回流到下一轮。

## 6. 验收契约冲突处理 (Spec Conflict Handling)

1. **结构化契约优先**：若 `TASK.md` 存在 `[CENTAUR_TASK_CONTRACT]`，以其机审结果为准。
2. **冲突优先级**：`forbidden_delta > allowed_delta > wording`。
3. **结论分流**：契约自冲突命中 `BLOCKED_SPEC`，不得记为 Worker 实现失败。

---

## 7. 提交与封板闸门 (Commit & Seal Gate)

为避免“代码已改但未提交/未封板”导致后续流程失真，新增以下强制规则：

1. **每轮结束态必须二选一**：
   - `COMMITTED`：本轮改动已原子提交，且满足“一提交一意图”。
   - `SEALED_BLOCKED`：本轮未提交，但已完成封板（hunk 归属 + 阻塞原因 + 下一最小动作）。
2. **禁止未封板跨轮推进**：若 `PATCH_APPLIED=1` 且 `COMMIT_CREATED=0`，下一轮不得直接进入新功能任务，必须先做封板任务。
3. **Supervisor 派工前硬检查**：
   - 固定回填 `git status --short` 与目标文件 `git diff`。
   - 发现“业务代码脏改且无封板映射”时，只能下发封板任务。
4. **Worker 提交纪律**：
   - 同文件多主题改动必须拆分为独立提交或完成 hunk 级标注。
   - 禁止将“当前根因修复 + 非本轮主题改动”混在一个不可审计差异中。
5. **Validator 一票否决条件**：
   - 若出现“功能通过但 `COMMIT_CREATED=0` 且 `SEAL_MODE` 缺失/无效”，必须驳回为流程阻塞，不得放行。

---

## 8. TASK 模板与必填字段 (Task Template & Mandatory Fields)

1. **统一模板文件**：`TASK_TEMPLATE.md` 为 `TASK.md` 的标准来源模板。
2. **每个任务正文必须包含三段**：`任务背景`、`执行步骤`、`验收标准`。
3. **每个任务必须包含“提交与封板回填字段”**（键名固定，便于机审）：
   - `PATCH_APPLIED=<0|1>`
   - `COMMIT_CREATED=<0|1>`
   - `COMMIT_HASH=<hash|N/A>`
   - `SEAL_MODE=<NONE|SPLIT_COMMIT|ANNOTATED_SEAL>`
   - `CARRYOVER_FILES=<comma-separated|NONE>`
   - `RELEASE_DECISION=<COMMITTED|SEALED_BLOCKED|BLOCKED_ENV|BLOCKED_SPEC>`
4. **字段一致性规则**：
   - 若 `COMMIT_CREATED=1`，则 `COMMIT_HASH` 必须为有效 hash，且 `SEAL_MODE=NONE`。
   - 若 `COMMIT_CREATED=0` 且 `PATCH_APPLIED=1`，则 `SEAL_MODE` 不得为 `NONE`，并必须给出 `CARRYOVER_FILES`。
   - 若命中 `BLOCKED_SPEC`，按第 6 节处理，不计入 Worker 实现失败。
