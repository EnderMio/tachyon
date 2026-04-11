# AGENTS.md: 仓库协作指南

本文件描述 Tachyon 仓库的活动指导。保持文档、代码与验证产物可由文件系统快照重建，优先记录证据、保留可审计差异、避免依赖隐式上下文。更早的流程记录保留在仓库历史中，现存审计与评审材料见 `docs/review/`。

## 0. 仓库地图与层级 AGENTS

生成时间: 2026-03-29 17:26 CST  
Commit: `a1c7ad5`  
Branch: `main`

### 0.1 概览

- Tachyon 是 `CMake + C++20` 的 `LD_PRELOAD` 存储 shim，产品代码主树在 `src/`，验证主树在 `tests/`。
- 根 `AGENTS.md` 提供全局仓库约定。子目录 `AGENTS.md` 只补充其作用域内的局部规则，不重复根规则。
- 目录作用域遵循标准继承语义，离文件更近的 `AGENTS.md` 优先级更高。

### 0.2 目录职责

- `src/`：产品代码，含 `core`、`shim`、`worker`、`tools`
- `tests/`：C++、shell、Python 验证树，局部规则下沉到 `tests/scripts/`、`tests/benchmarks/`、`tests/formal/`
- `docs/`、`ARCHITECTURE/`：设计、评审、规格与长期决策文档
- `build/`、`.worktrees/`、`.tachyon-validation/`、`.sisyphus/`：生成物或辅助域，不作为源码真源

### 0.3 快速索引

| 任务 | 位置 | 说明 |
| --- | --- | --- |
| 共享内存 ABI / allocator / locks | `src/core/` | `layout.hpp`、`allocator.cpp`、`per_file_rwlock.hpp` |
| `LD_PRELOAD` 读写链路 | `src/shim/shim.cpp` | 拦截、背压、read-miss 协调 |
| worker / recover / CRC 工具 | `src/worker/`、`src/tools/` | 常驻后台与 CLI 入口 |
| 测试注册与 CTest 边界 | `tests/CMakeLists.txt` | unit 与 standalone/script tests 分流 |
| 脚本编排与决策产物 | `tests/scripts/` | `decision.out`、`status.env`、`__KEY=` marker |
| 基准产物 | `tests/benchmarks/` | 默认输出根为 `tests/benchmarks/runs` |

### 0.4 常用命令

```bash
cmake -S . -B build
cmake --build build -j
ctest --test-dir build --output-on-failure
bash run_cfitsio_test.sh
```

### 0.5 已下沉的局部规则

- `src/core/AGENTS.md`
- `tests/scripts/AGENTS.md`
- `tests/benchmarks/AGENTS.md`
- `tests/formal/AGENTS.md`

## 1. 活动文档与历史文档

- 当前协作以仓库内活动指导为准，优先查看作用域内的 `AGENTS.md` 与相关 `README.md`。
- 需要历史过程或迁移背景时，优先查仓库历史与现存 `docs/review/` 审计材料，不要把旧流程重新当作活动入口。
- 需要结构化工作项、阶段计划或封板记录时，直接写入对应的 review/spec/plan 文档，并保留固定 traceability 字段；不要依赖根目录模板文件。

## 2. 持久化协作原则

1. **文件快照可重建**：关键状态、命令结果与决策依据应写入文件或结构化产物，不依赖口头上下文。
2. **先诊断后修改**：没有日志证据、静态链路分析或契约证据前，不改业务逻辑。
3. **最小改动优先**：聚焦当前目标，避免顺手改 unrelated 行为或格式。
4. **保留可审计差异**：提交或封板信息必须能解释本轮改动范围与遗留项。
5. **历史材料只读参考**：不要把旧流程文档重新当成活动要求写回源码树。

## 3. 技术红线

1. **保持无状态恢复能力**：禁止引入依赖“对话记忆”的机制，状态必须可由文件快照完全重建。
2. **拒绝掩耳盗铃补丁**：严禁硬编码配置或临时绕过鉴权、环境问题，必须定位根因。
3. **保护主骨架**：严禁破坏 Lazy Initialization 与 Fail-Fast；修改核心入口时，要先核对初始化顺序、错误退出路径与恢复语义。
4. **平滑演进约束**：若涉及调度或 CLI 入口演进，先稳定外壳与接口，再调整核心循环。

## 4. 排查与验证要求

1. **环境校验**：检查环境变量、依赖与必要文件是否存在，先做 Pre-flight Check。
2. **现场保护**：保留 `stdout`、`stderr` 与 Return Code；并发问题补充线程或进程状态。
3. **静态隔离**：沿代码路径锁定唯一根因假设，再决定修改面。
4. **局部验证**：优先跑与修改面直接相关的命令、测试或检查。
5. **回归复核**：高风险改动补充契约校验，确保环境阻塞、断言失败与真实回归可区分。

## 5. 提交与封板字段

以下字段仍是活动 traceability 契约，键名保持固定，便于机审与审计：

- `PATCH_APPLIED=<0|1>`
- `COMMIT_CREATED=<0|1>`
- `COMMIT_HASH=<hash|N/A>`
- `SEAL_MODE=<NONE|SPLIT_COMMIT|ANNOTATED_SEAL>`
- `CARRYOVER_FILES=<comma-separated|NONE>`
- `RELEASE_DECISION=<COMMITTED|SEALED_BLOCKED|BLOCKED_ENV|BLOCKED_SPEC>`

其中 `BLOCKED_SPEC` 表示本轮命中规格、契约或验收口径之间的冲突，当前结果因此需要按规格阻塞分流；它不是环境阻塞，也不记为实现失败。

一致性规则：

1. 若 `COMMIT_CREATED=1`，则 `COMMIT_HASH` 必须为有效 hash，且 `SEAL_MODE=NONE`。
2. 若 `COMMIT_CREATED=0` 且 `PATCH_APPLIED=1`，则 `SEAL_MODE` 不得为 `NONE`，并必须给出 `CARRYOVER_FILES`。
3. 若 `RELEASE_DECISION=COMMITTED`，应可由 `git show --name-only <COMMIT_HASH>` 审计。
4. 若 `RELEASE_DECISION=SEALED_BLOCKED`，需要说明 hunk 归属、阻塞原因与下一最小动作。
5. 若 `RELEASE_DECISION=BLOCKED_SPEC`，需要写明冲突条款来源与定位、冲突判定依据、分流结论，以及下一最小动作。
6. `BLOCKED_SPEC` 只用于规格或契约本身互相冲突、缺失或无法同时满足的情况；若阻塞来自环境、依赖或执行面条件，继续使用 `BLOCKED_ENV`。
