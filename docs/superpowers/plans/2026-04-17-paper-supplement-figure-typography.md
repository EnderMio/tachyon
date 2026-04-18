# Paper Supplement Figure Typography Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把论文补件图的字体改成中文 serif 栈，并去掉图内标题编号，同时保持文件名、索引路径和 bundle 结构不变。

**Architecture:** 只修改 `tests/benchmarks/build_paper_supplement_bundle.py` 这一处生成器，把标题文本与字体族抽成统一常量/辅助函数，再重新生成 `docs/review/paper_supplement_bundle/figures/` 下现有图。验证只做一次性红绿检查，不向 `tests/` 增加长期测试文件。

**Tech Stack:** Python 3、SVG 文本模板、Markdown 图源、现有 paper supplement bundle 生成脚本

---

### Task 1: 建立一次性红灯检查

**Files:**
- Modify: `tests/benchmarks/build_paper_supplement_bundle.py`
- Test: 一次性内联 Python 检查，不写入仓库

- [ ] **Step 1: 写失败检查，锁定当前问题**

```bash
python3 - <<'PY'
from pathlib import Path
root = Path("docs/review/paper_supplement_bundle/figures")
targets = [
    root / "f4_thesis_elapsed.svg",
    root / "f5_backend_fluctuation_throughput.svg",
    root / "f1_system_architecture.md",
]
bad = []
for path in targets:
    text = path.read_text(encoding="utf-8")
    if "Helvetica" in text:
        bad.append(f"{path}: Helvetica")
    if "F4-" in text or "F5-" in text or "# F1 " in text or "# F2 " in text or "# F3 " in text:
        bad.append(f"{path}: numbered-title")
print("\n".join(bad))
raise SystemExit(1 if bad else 0)
PY
```

- [ ] **Step 2: 运行失败检查，确认当前确实是红灯**

Run:

```bash
python3 - <<'PY'
from pathlib import Path
root = Path("docs/review/paper_supplement_bundle/figures")
targets = [
    root / "f4_thesis_elapsed.svg",
    root / "f5_backend_fluctuation_throughput.svg",
    root / "f1_system_architecture.md",
]
bad = []
for path in targets:
    text = path.read_text(encoding="utf-8")
    if "Helvetica" in text:
        bad.append(f"{path}: Helvetica")
    if "F4-" in text or "F5-" in text or "# F1 " in text or "# F2 " in text or "# F3 " in text:
        bad.append(f"{path}: numbered-title")
print("\n".join(bad))
raise SystemExit(1 if bad else 0)
PY
```

Expected: `FAIL`，输出至少包含 `Helvetica` 和 `numbered-title`


### Task 2: 修改图生成器

**Files:**
- Modify: `tests/benchmarks/build_paper_supplement_bundle.py`
- Test: `python3 -m py_compile tests/benchmarks/build_paper_supplement_bundle.py`

- [ ] **Step 1: 在生成器里定义统一字体栈与标题清洗函数**

```python
TITLE_FONT_FAMILY = "STKaiti, KaiTi, Kaiti SC, serif"
BODY_FONT_FAMILY = "STSong, Songti SC, SimSun, serif"


def strip_figure_prefix(title: str) -> str:
    prefixes = (
        "F1 ", "F2 ", "F3 ",
        "F4-1 ", "F4-2 ", "F4-3 ", "F4-4 ",
        "F5-1 ", "F5-2 ", "F5-3 ", "F5-4 ",
        "F5-5 ", "F5-6 ", "F5-7 ", "F5-8 ",
    )
    for prefix in prefixes:
        if title.startswith(prefix):
            return title[len(prefix):]
    return title
```

- [ ] **Step 2: 用字体常量替换 SVG 里的 `Helvetica`，并让标题先过 `strip_figure_prefix()`**

```python
clean_title = strip_figure_prefix(title)
f'<text ... font-family="{TITLE_FONT_FAMILY}">{clean_title}</text>'
f'<text ... font-family="{BODY_FONT_FAMILY}">{y_label}</text>'
f'<text ... font-family="{BODY_FONT_FAMILY}">{x_label}</text>'
```

- [ ] **Step 3: 让 Mermaid Markdown 图源标题也走同一清洗函数**

```python
f"# {strip_figure_prefix(title)}"
```

- [ ] **Step 4: 跑语法检查**

Run:

```bash
python3 -m py_compile tests/benchmarks/build_paper_supplement_bundle.py
```

Expected: `PASS`


### Task 3: 重建产物并做绿灯验证

**Files:**
- Modify: `docs/review/paper_supplement_bundle/figures/*.svg`
- Modify: `docs/review/paper_supplement_bundle/figures/f1_system_architecture.md`
- Modify: `docs/review/paper_supplement_bundle/figures/f2_write_path_sequence.md`
- Modify: `docs/review/paper_supplement_bundle/figures/f3_recovery_flow.md`

- [ ] **Step 1: 重新生成 bundle 图**

Run:

```bash
python3 tests/benchmarks/build_paper_supplement_bundle.py
```

Expected: `PASS`

- [ ] **Step 2: 运行绿灯检查，确认标题去编号且不再使用 Helvetica**

```bash
python3 - <<'PY'
from pathlib import Path
root = Path("docs/review/paper_supplement_bundle/figures")
targets = sorted(root.glob("*"))
bad = []
for path in targets:
    text = path.read_text(encoding="utf-8")
    if "Helvetica" in text:
        bad.append(f"{path}: Helvetica")
    if any(token in text for token in ("F4-", "F5-", "# F1 ", "# F2 ", "# F3 ")):
        bad.append(f"{path}: numbered-title")
print("\n".join(bad))
raise SystemExit(1 if bad else 0)
PY
```

Expected: `PASS`

- [ ] **Step 3: 抽样核对生成结果**

Run:

```bash
sed -n '1,12p' docs/review/paper_supplement_bundle/figures/f4_thesis_elapsed.svg
sed -n '1,12p' docs/review/paper_supplement_bundle/figures/f5_backend_fluctuation_throughput.svg
sed -n '1,8p' docs/review/paper_supplement_bundle/figures/f1_system_architecture.md
```

Expected: 标题不带编号；标题字体为楷体栈；坐标/刻度/图例字体为宋体栈
