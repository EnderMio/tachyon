# Paper Supplement Gap Closure Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 严格对照 `~/论文补件清单.md`，把当前补件包从“主包已形成但仍有明显缺口”推进到“缺口被显式收严，并补齐能在当前仓库内真实落盘的部分”。

**Architecture:** 先收严补件构建脚本，让 `T3/T4/T6/F5` 只反映真实存在且字段齐备的证据，再单独为 `T5` 设计最小真实消融 lane。所有输出继续落在 `docs/review/paper_supplement_bundle/`，不把“脚本可生成”冒充成“已经完成”。

**Tech Stack:** Python 3 补件生成脚本、现有 benchmark runner、shell/JSON/CSV 产物、仓库内 review 文档。

---

### Task 1: 锁定补件缺口与输出目标

**Files:**
- Create: `docs/superpowers/plans/2026-04-16-paper-supplement-gap-closure.md`
- Modify: `docs/review/PAPER_SUPPLEMENT_CHECKLIST_DRAFT.md`
- Modify: `tests/benchmarks/build_paper_supplement_bundle.py`

- [ ] **Step 1: 盘点当前严格缺口**

Run:

```bash
sed -n '1,240p' ~/论文补件清单.md
sed -n '1,260p' docs/review/PAPER_SUPPLEMENT_CHECKLIST_DRAFT.md
python3 tests/benchmarks/build_paper_supplement_bundle.py
```

Expected:
- 能重新生成当前补件包；
- 明确 `T5` 未完成、`F5` 部分完成、`T4` 未全绿；
- 不出现把不存在的实验结果写成已完成的情况。

- [ ] **Step 2: 明确表结构收严目标**

需要落地的目标：

```text
T3: 增加严格宽表，行=workload，列=POSIX/RAMFS/网关的关键指标
T4: 每个 KE6 scenario 补故障时系统状态、session_id、sync_request_seq/sync_ack_seq、契约状态
T6: 对“收益边界”降级或引用完整 F5 轴
F5: 从单一 working-set 轴扩展到所有当前真实存在的边界轴；不存在的轴不伪造
```

- [ ] **Step 3: 在对照稿里把当前执行边界写清**

在 `docs/review/PAPER_SUPPLEMENT_CHECKLIST_DRAFT.md` 中加入或改写：

```text
- 本轮先收严主包输出口径，再补最小真实消融 lane。
- 不把 runner 能支持的参数面自动等同于“已有实验结果”。
- T5 只有在真实 run 落盘后才会改状态。
```

### Task 2: 收严 T3/T4/T6/F5 补件脚本

**Files:**
- Modify: `tests/benchmarks/build_paper_supplement_bundle.py`
- Modify: `docs/review/paper_supplement_bundle/README.md`

- [ ] **Step 1: 先写会失败的脚本级断言检查**

Run:

```bash
python3 - <<'PY'
import csv
from pathlib import Path

bundle = Path("docs/review/paper_supplement_bundle")
t3 = bundle / "tables/T3_main_results.csv"
t4 = bundle / "tables/T4_ke6_fault_matrix.csv"
assert t3.exists(), "missing T3_main_results.csv"
assert t4.exists(), "missing T4_ke6_fault_matrix.csv"
rows = list(csv.DictReader(t4.open()))
required = {"scenario", "expected_result", "recover_result", "final_result", "session_id_before"}
missing = required - set(rows[0].keys())
assert not missing, f"missing columns: {sorted(missing)}"
print("baseline structure present")
PY
```

Expected:
- 当前基线应通过最基本结构检查；
- 但还没有宽表 T3、也没有更完整的 T4 故障时状态列。

- [ ] **Step 2: 为 T3 增加宽表导出**

在 `tests/benchmarks/build_paper_supplement_bundle.py` 中新增一个独立导出，而不是覆盖现有长表：

```text
tables/T3_main_results.csv         继续保留长表
tables/T3_main_results_wide.csv    新增宽表
```

宽表列至少包含：

```text
workload
posix_total_time_s posix_throughput_mib_s posix_avg_latency_us posix_p95_us posix_p99_us posix_sync_wait_s
ramfs_total_time_s ramfs_throughput_mib_s ramfs_avg_latency_us ramfs_p95_us ramfs_p99_us ramfs_sync_wait_s
gateway_total_time_s gateway_throughput_mib_s gateway_avg_latency_us gateway_p95_us gateway_p99_us gateway_sync_wait_s
source_run
```

其中 backend 映射固定为：

```text
native_posix -> posix
shm_only     -> ramfs
tachyon      -> gateway
```

- [ ] **Step 3: 为 T4 KE6 表补故障时系统状态列**

从现有 `phase_snapshots_dir/*.json` 中补以下列到 `T4_ke6_fault_matrix.csv`：

```text
fault_time_system_state
fault_time_sync_request_seq
fault_time_sync_ack_seq
fault_time_sync_ack_errno
fault_time_write_epoch
fault_time_committed_epoch
fault_time_dirty_pages
fault_time_pinned_pages
fault_time_dirty_orphan
```

规则：

```text
kill_* 场景优先读 after_kill.json
recover/verify 类 fault 场景若没有 after_kill，则取 before_kill.json，并在表里显式保留来源 phase
若快照不存在，留空，但不得伪造
```

- [ ] **Step 4: 收严 T6 和 README 状态文案**

`T6_claim_evidence_mapping.csv` 需要把状态改成只反映真实证据：

```text
收益边界：如果 F5 全轴还不齐，状态=待补 或 部分支撑
阶段确认语义：如果 T4 场景未全绿，证据说明里明确写“已有实测但未全绿”
```

`README.md` 需要同步写明：

```text
- T3 已有长表和宽表
- T4 有全矩阵实测，但未全绿
- T5 是否完成取决于真实消融 run
- F5 仅覆盖真实存在的轴
```

### Task 3: 设计并实现 T5 最小真实消融 lane

**Files:**
- Modify: `tests/benchmarks/build_paper_supplement_bundle.py`
- Modify: `tests/benchmarks/run_thesis_final_suite.py`
- Modify: `tests/benchmarks/run_fits_real_world_suite.py`
- Create or Modify: `docs/review/paper_supplement_bundle/tables/T5_ablation_results.csv`

- [ ] **Step 1: 先定义 T5 的真实可跑 lane，不做语义偷换**

候选 lane 只允许来自当前代码能真实表达的差异：

```text
A: 关闭前端快路径/受管状态近似 -> native_posix
B: 关闭异步写回 -> 需要显式 sync-persist lane；若当前没有，就必须补最小 lane
C: 改变阶段确认策略 -> 需要显式 barrier/ack 语义变体；若当前没有，就必须补最小 lane
```

执行规则：

```text
若某 lane 只能“近似”而不是等价，必须在表里写明 lane_definition 和 validity_note
若完全不存在，就不能把 T5 标记完成
```

- [ ] **Step 2: 先做最小失败检查**

Run:

```bash
python3 - <<'PY'
from pathlib import Path
path = Path("docs/review/paper_supplement_bundle/tables/T5_ablation_results.csv")
print("exists", path.exists())
PY
```

Expected:
- 当前大概率不存在或内容不足；
- 这是后续最小实现的红灯。

- [ ] **Step 3: 为缺失 lane 补最小 runner/config 支持**

最小改动要求：

```text
不改产品主语义
只增加 benchmark/runner 可选择的 lane
每个 lane 必须能输出与 T3 相同维度的核心指标
```

优先级：

```text
先补“关闭异步写回” lane
再补“阶段确认策略变体” lane
最后再决定“前端受管状态”是直接引用 native_posix/shm_only，还是需要单独 lane
```

- [ ] **Step 4: 导出 T5 表**

表头至少包含：

```text
ablation_item
variant
baseline_variant
workload
elapsed_delta_pct
throughput_delta_pct
avg_latency_delta_pct
p95_delta_pct
p99_delta_pct
sync_wait_delta_pct
benefit_breakdown
lane_definition
validity_note
source_run
```

### Task 4: 生成新主包并验证

**Files:**
- Modify: `docs/review/PAPER_SUPPLEMENT_CHECKLIST_DRAFT.md`
- Modify: `docs/review/paper_supplement_bundle/README.md`
- Modify: `tests/benchmarks/build_paper_supplement_bundle.py`

- [ ] **Step 1: 重建补件包**

Run:

```bash
python3 tests/benchmarks/build_paper_supplement_bundle.py
```

Expected:
- exit code 0；
- `docs/review/paper_supplement_bundle/` 被刷新；
- 新的 `T3_main_results_wide.csv` 存在；
- `T4_ke6_fault_matrix.csv` 有新增故障时状态列；
- 若 T5 已实现，则 `T5_ablation_results.csv` 存在。

- [ ] **Step 2: 校验关键文件与字段**

Run:

```bash
python3 - <<'PY'
import csv
from pathlib import Path

root = Path("docs/review/paper_supplement_bundle/tables")
for rel, cols in {
    "T3_main_results_wide.csv": {"workload", "posix_total_time_s", "ramfs_total_time_s", "gateway_total_time_s"},
    "T4_ke6_fault_matrix.csv": {"scenario", "fault_time_system_state", "session_id_before", "contract_ok"},
    "T6_claim_evidence_mapping.csv": {"主张", "状态", "当前证据"},
}.items():
    path = root / rel
    rows = list(csv.DictReader(path.open()))
    assert rows, f"{rel} empty"
    missing = cols - set(rows[0].keys())
    assert not missing, f"{rel} missing {sorted(missing)}"
print("supplement tables verified")
PY
```

Expected:
- 所列关键表结构完整；
- 若 `T5_ablation_results.csv` 已生成，可追加一条同类校验。

- [ ] **Step 3: 重写对照稿结论**

把 `docs/review/PAPER_SUPPLEMENT_CHECKLIST_DRAFT.md` 更新为新的逐项结论：

```text
完成：写 completed
部分完成：写 partial，并说明缺什么
未完成：写 missing，并说明为什么当前仓库没有真实结果
```

- [ ] **Step 4: 做最终验证再汇报**

Run:

```bash
python3 tests/benchmarks/build_paper_supplement_bundle.py
git status --short
```

Expected:
- 补件脚本可重复运行；
- 工作区只出现本轮相关改动；
- 汇报时只声明已经 fresh 验证过的状态。
