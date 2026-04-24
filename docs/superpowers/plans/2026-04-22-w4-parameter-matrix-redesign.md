# W4 Parameter Matrix Redesign Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把当前单张 `W4` 三-backend 参数矩阵重构成“`Tachyon` 主图 + backend 对照辅助图”，并把 `shm_only` 的 `1GiB` 失败改成“超出纯内存对照适用范围”的展示语义。

**Architecture:** 保留 `data/W4_parameter_matrix.csv` 作为唯一原始表，在 `tests/benchmarks/build_paper_supplement_bundle.py` 中新增一层图面分类与双图生成逻辑。主图只消费 `backend=tachyon` 的行，辅助图继续消费三个 backend，但对 `shm_only` 的已知越界点改用中性“超出范围”语义，而不是红色 `FAIL`。

**Tech Stack:** Python 3、SVG 文本生成、一次性 Python 校验脚本、现有 supplement bundle builder

---

### Task 1: 写红灯校验脚本，锁定当前图面问题

**Files:**
- Create: `/tmp/w4_parameter_matrix_red_check.py`（一次性脚本，不入库）
- Modify: `none`
- Test: `tests/benchmarks/build_paper_supplement_bundle.py`

- [ ] **Step 1: 写一次性红灯脚本**

```python
import pathlib
import shutil
import tempfile

from tests.benchmarks import build_paper_supplement_bundle as bundle


def main() -> int:
    temp_dir = pathlib.Path(tempfile.mkdtemp(prefix="w4-matrix-red-"))
    try:
        data_dir = temp_dir / "data"
        fig_dir = temp_dir / "figures"
        data_dir.mkdir(parents=True, exist_ok=True)
        fig_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(
            pathlib.Path("docs/review/paper_supplement_bundle/data/W4_parameter_matrix.csv"),
            data_dir / "W4_parameter_matrix.csv",
        )
        bundle.generate_w4_parameter_matrix_figure(temp_dir)
        svg = (fig_dir / "w4_parameter_matrix.svg").read_text(encoding="utf-8")
        assert "w4_tachyon_matrix.svg" in svg, "current builder still emits single old matrix"
        return 0
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
```

- [ ] **Step 2: 运行红灯脚本，确认当前行为不符合新设计**

Run: `PYTHONPATH=. python3 /tmp/w4_parameter_matrix_red_check.py`

Expected: `AssertionError: current builder still emits single old matrix`

### Task 2: 实现 W4 双图生成与新语义分类

**Files:**
- Modify: `tests/benchmarks/build_paper_supplement_bundle.py`
- Test: `/tmp/w4_parameter_matrix_green_check.py`（一次性脚本，不入库）

- [ ] **Step 1: 在 builder 中加入 W4 图面分类 helper**

需要加入：

```python
def classify_w4_display_state(row: Dict[str, str]) -> str:
    backend = str(row.get("backend") or "")
    status = str(row.get("status") or "").strip().lower()
    image_bytes = optional_int(row.get("image_bytes"))
    if status == "ok":
        return "ok"
    if backend == "shm_only" and image_bytes is not None and image_bytes >= 1024 * 1024 * 1024:
        return "out_of_scope_ramfs"
    return "failed"
```

- [ ] **Step 2: 把原来的单图函数拆成双图函数**

目标：

```python
def generate_w4_parameter_matrix_figures(output_dir: pathlib.Path) -> List[str]:
    ...
    return [
        relpath(figures_dir / "w4_tachyon_matrix.svg"),
        relpath(figures_dir / "w4_backend_comparison_matrix.svg"),
    ]
```

要求：

- `w4_tachyon_matrix.svg`
  - 只画 `backend=tachyon`
  - 标题使用 `W4 参数矩阵：Tachyon 稳定完成区间`
- `w4_backend_comparison_matrix.svg`
  - 保留三列
  - `shm_only` 的 `1GiB` 失败显示为 `超出范围`
  - 不再出现 `CAP FAIL` / `REOPEN FAIL`

- [ ] **Step 3: 让旧路径 `w4_parameter_matrix.svg` 指向辅助图语义**

实现方式：

```python
write_text(figures_dir / "w4_backend_comparison_matrix.svg", svg_text + "\n")
write_text(figures_dir / "w4_parameter_matrix.svg", svg_text + "\n")
```

这样能把现有 README / index 的破坏面降到最低，同时新增主图文件。

- [ ] **Step 4: 把主流程接到新函数**

替换：

```python
figure_paths.extend(generate_w4_parameter_matrix_figure(output_dir))
```

为：

```python
figure_paths.extend(generate_w4_parameter_matrix_figures(output_dir))
```

- [ ] **Step 5: 写一次性绿灯脚本**

```python
import pathlib
import shutil
import tempfile

from tests.benchmarks import build_paper_supplement_bundle as bundle


def main() -> int:
    temp_dir = pathlib.Path(tempfile.mkdtemp(prefix="w4-matrix-green-"))
    try:
        data_dir = temp_dir / "data"
        fig_dir = temp_dir / "figures"
        data_dir.mkdir(parents=True, exist_ok=True)
        fig_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(
            pathlib.Path("docs/review/paper_supplement_bundle/data/W4_parameter_matrix.csv"),
            data_dir / "W4_parameter_matrix.csv",
        )
        produced = bundle.generate_w4_parameter_matrix_figures(temp_dir)
        assert "figures/w4_tachyon_matrix.svg" in produced
        assert "figures/w4_backend_comparison_matrix.svg" in produced
        tachyon_svg = (fig_dir / "w4_tachyon_matrix.svg").read_text(encoding="utf-8")
        compare_svg = (fig_dir / "w4_backend_comparison_matrix.svg").read_text(encoding="utf-8")
        assert "超出范围" not in tachyon_svg
        assert "CAP FAIL" not in compare_svg
        assert "REOPEN FAIL" not in compare_svg
        assert "超出范围" in compare_svg
        return 0
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
```

- [ ] **Step 6: 运行绿灯脚本**

Run: `PYTHONPATH=. python3 /tmp/w4_parameter_matrix_green_check.py`

Expected: exit code `0`

### Task 3: 更新 bundle README/索引并重生成产物

**Files:**
- Modify: `tests/benchmarks/build_paper_supplement_bundle.py`
- Modify: `docs/review/paper_supplement_bundle/README.md`
- Modify: `docs/review/paper_supplement_bundle/indexes/bundle_index.json`
- Modify: `docs/review/paper_supplement_bundle/figures/w4_parameter_matrix.svg`
- Create: `docs/review/paper_supplement_bundle/figures/w4_tachyon_matrix.svg`
- Create: `docs/review/paper_supplement_bundle/figures/w4_backend_comparison_matrix.svg`

- [ ] **Step 1: 更新 README 生成内容**

要求：

- 已生成图列表里包含：
  - `docs/review/paper_supplement_bundle/figures/w4_tachyon_matrix.svg`
  - `docs/review/paper_supplement_bundle/figures/w4_backend_comparison_matrix.svg`
- 限制说明中不再把旧 `FAIL` 语义默认成产品失败

- [ ] **Step 2: 运行 builder 重生成 bundle**

Run: `PYTHONPATH=. python3 tests/benchmarks/build_paper_supplement_bundle.py`

Expected: exit code `0`

- [ ] **Step 3: 核对新图内容**

Run:

```bash
rg -n "CAP FAIL|REOPEN FAIL|超出范围|Tachyon 稳定完成区间" \
  docs/review/paper_supplement_bundle/figures/w4_tachyon_matrix.svg \
  docs/review/paper_supplement_bundle/figures/w4_backend_comparison_matrix.svg \
  docs/review/paper_supplement_bundle/figures/w4_parameter_matrix.svg
```

Expected:

- `w4_tachyon_matrix.svg` 包含 `Tachyon 稳定完成区间`
- `w4_backend_comparison_matrix.svg` 和 `w4_parameter_matrix.svg` 包含 `超出范围`
- 三个文件都不包含 `CAP FAIL`
- 三个文件都不包含 `REOPEN FAIL`

- [ ] **Step 4: 核对索引和 README 已纳入新图**

Run:

```bash
rg -n "w4_tachyon_matrix|w4_backend_comparison_matrix|w4_parameter_matrix" \
  docs/review/paper_supplement_bundle/README.md \
  docs/review/paper_supplement_bundle/indexes/bundle_index.json
```

Expected: 新旧路径同时可见，旧路径只作为辅助图别名存在
