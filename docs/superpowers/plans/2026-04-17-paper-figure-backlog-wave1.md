# Paper Figure Backlog Wave 1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 先补 `~/论文补图清单.md` 中当前能直接落地的新增图，并单独产出运行过程图可观测性盘点文档。

**Architecture:** 继续复用 `tests/benchmarks/build_paper_supplement_bundle.py` 作为统一图生成入口。结构图走 Mermaid Markdown，数据图走现有 SVG 生成路径；运行过程图这批不直接生成，而是在 review 文档里逐项盘点现有产物是否够画。

**Tech Stack:** Python 3、Markdown + Mermaid、现有 supplement CSV/JSON、仓库内 review 文档

---

### Task 1: 建立新增图的红灯检查

**Files:**
- Modify: `tests/benchmarks/build_paper_supplement_bundle.py`
- Test: 一次性内联 Python 检查

- [ ] **Step 1: 写第一批新增图的缺失检查**

```bash
python3 - <<'PY'
from pathlib import Path
root = Path("docs/review/paper_supplement_bundle/figures")
targets = [
    "f6_research_problem_scope.md",
    "f7_three_layer_tension.md",
    "f8_stage_synchronous_timeline.md",
    "f9_minimal_contract_layers.md",
    "f10_state_transition.md",
    "f11_confirmation_boundary.md",
    "f12_module_observability_map.md",
    "f13_observation_pipeline.md",
    "f22_ablation_contribution.svg",
    "f26_applicability_map.svg",
    "x5_ke6_fault_heatmap.svg",
]
missing = [name for name in targets if not (root / name).exists()]
print("\n".join(missing))
raise SystemExit(1 if missing else 0)
PY
```

- [ ] **Step 2: 运行红灯检查，确认当前这些图确实不存在**

Run:

```bash
python3 - <<'PY'
from pathlib import Path
root = Path("docs/review/paper_supplement_bundle/figures")
targets = [
    "f6_research_problem_scope.md",
    "f7_three_layer_tension.md",
    "f8_stage_synchronous_timeline.md",
    "f9_minimal_contract_layers.md",
    "f10_state_transition.md",
    "f11_confirmation_boundary.md",
    "f12_module_observability_map.md",
    "f13_observation_pipeline.md",
    "f22_ablation_contribution.svg",
    "f26_applicability_map.svg",
    "x5_ke6_fault_heatmap.svg",
]
missing = [name for name in targets if not (root / name).exists()]
print("\n".join(missing))
raise SystemExit(1 if missing else 0)
PY
```

Expected: `FAIL`，并打印缺失文件名


### Task 2: 实现第一批新增图

**Files:**
- Modify: `tests/benchmarks/build_paper_supplement_bundle.py`
- Modify: `docs/review/paper_supplement_bundle/README.md`
- Modify: `docs/review/paper_supplement_bundle/indexes/bundle_index.json`

- [ ] **Step 1: 为 F6–F13 增加 Mermaid 图源生成入口**

需要新增一个集中入口，例如：

```python
def generate_f6_f13_sources(output_dir: pathlib.Path) -> List[str]:
    ...
```

输出文件固定为：

```text
f6_research_problem_scope.md
f7_three_layer_tension.md
f8_stage_synchronous_timeline.md
f9_minimal_contract_layers.md
f10_state_transition.md
f11_confirmation_boundary.md
f12_module_observability_map.md
f13_observation_pipeline.md
```

- [ ] **Step 2: 为 F22 增加消融贡献图**

使用：

```text
docs/review/paper_supplement_bundle/tables/T5_ablation_results.csv
```

输出：

```text
docs/review/paper_supplement_bundle/figures/f22_ablation_contribution.svg
```

图内容至少体现：

```text
横轴：ablation_item + workload
系列：throughput_delta_pct / sync_wait_delta_pct
```

- [ ] **Step 3: 为 F26 增加成功区间—敏感因素—退化条件地图**

使用：

```text
data/F5_stage_length_summary.csv
data/F5_sync_frequency_summary.csv
data/F5_backend_fluctuation_summary.csv
.tachyon-validation/experiments/bpv1_full_after_off_fix_20260415/sweep_summary.tsv
```

输出：

```text
docs/review/paper_supplement_bundle/figures/f26_applicability_map.svg
```

要求：

```text
至少覆盖四条边界轴：working-set / stage-length / sync-frequency / backend-fluctuation
每条轴给出“收益保持 / 敏感退化 / 明显退化”这类区间摘要
```

- [ ] **Step 4: 为 X5 增加 KE6 故障矩阵热力图**

使用：

```text
docs/review/paper_supplement_bundle/tables/T4_ke6_fault_matrix.csv
```

输出：

```text
docs/review/paper_supplement_bundle/figures/x5_ke6_fault_heatmap.svg
```

要求：

```text
至少展示 scenario、fault_stage、final_result、contract_ok
用颜色表达 PASS / FAIL / expected_fault / success 等结果类别
```

- [ ] **Step 5: 把新增图接进 README 和 bundle index**

要求新增图出现在：

```text
docs/review/paper_supplement_bundle/README.md
docs/review/paper_supplement_bundle/indexes/bundle_index.json
```

- [ ] **Step 6: 跑语法检查**

Run:

```bash
python3 -m py_compile tests/benchmarks/build_paper_supplement_bundle.py
```

Expected: `PASS`


### Task 3: 重建 bundle 并验证第一批新增图

**Files:**
- Modify: `docs/review/paper_supplement_bundle/figures/*`

- [ ] **Step 1: 重建补图 bundle**

Run:

```bash
python3 tests/benchmarks/build_paper_supplement_bundle.py
```

Expected: `PASS`

- [ ] **Step 2: 运行绿灯检查**

```bash
python3 - <<'PY'
from pathlib import Path
root = Path("docs/review/paper_supplement_bundle/figures")
targets = [
    "f6_research_problem_scope.md",
    "f7_three_layer_tension.md",
    "f8_stage_synchronous_timeline.md",
    "f9_minimal_contract_layers.md",
    "f10_state_transition.md",
    "f11_confirmation_boundary.md",
    "f12_module_observability_map.md",
    "f13_observation_pipeline.md",
    "f22_ablation_contribution.svg",
    "f26_applicability_map.svg",
    "x5_ke6_fault_heatmap.svg",
]
missing = [name for name in targets if not (root / name).exists()]
print("\n".join(missing))
raise SystemExit(1 if missing else 0)
PY
```

Expected: `PASS`

- [ ] **Step 3: 抽样核对新增图内容**

Run:

```bash
sed -n '1,12p' docs/review/paper_supplement_bundle/figures/f6_research_problem_scope.md
sed -n '1,12p' docs/review/paper_supplement_bundle/figures/f22_ablation_contribution.svg
sed -n '1,12p' docs/review/paper_supplement_bundle/figures/f26_applicability_map.svg
sed -n '1,12p' docs/review/paper_supplement_bundle/figures/x5_ke6_fault_heatmap.svg
```

Expected:

```text
F6 为 Mermaid 结构图
F22/F26/X5 为真实 SVG
标题不带编号
```


### Task 4: 盘点运行过程图与附录时序图的可观测性

**Files:**
- Create: `docs/review/PAPER_RUNTIME_FIGURE_OBSERVABILITY_AUDIT.md`

- [ ] **Step 1: 列出需要盘点的图项**

文档必须覆盖：

```text
F14 F15 F16 F17 F18 F19 F20 F21
F23 F24 F25
X1 X2 X3 X4
```

- [ ] **Step 2: 对每项写四栏结论**

每项至少写：

```text
目标图
需要字段
当前可用证据路径
结论：可直接画 / 需要补导出 / 当前不可画
```

- [ ] **Step 3: 用现有 run 产物做证据抽查**

Run:

```bash
find .tachyon-validation/longtests -maxdepth 2 -type f | rg 'pool_timeseries|mechanism_timeseries|tail_latency_timeseries|runtime_guard|capacity_runtime|summary.json|matrix_summary.tsv'
find .tachyon-validation/recovery_smokes -maxdepth 3 -type f | rg 'result.json|decision.out|phase_snapshots'
find .tachyon-validation/ke6_smokes -maxdepth 4 -type f | rg 'result.tsv|result.json|phase_snapshots'
```

Expected: 能为盘点文档提供真实路径，而不是空泛描述
