# Design: Paper Figure Backlog Wave 1

## Objective

基于 `~/论文补图清单.md`，先补一批当前仓库里已经具备稳定文本或稳定数据前提、可以直接落地的新增图，并把运行过程图那一批与这批工作明确分离。

本轮目标不是“把清单全部打勾”，而是先把两类事情拆开：

1. 立刻能画出来的结构图、总览图和结果重绘图；
2. 必须先做可观测性盘点、不能凭想象硬画的运行过程图。

## Scope

### In Scope

第一批直接落地的图：

- `F6` 研究问题落点图
- `F7` 三层矛盾统一图
- `F8` 阶段同步型工作负载时间线图
- `F9` 最小语义契约层级图
- `F10` 状态转移图
- `F11` 确认边界推进图
- `F12` 模块—数据结构—可观测量映射图
- `F13` 实验观测框架图
- `F22` 消融贡献拆分图
- `F26` 成功区间—敏感因素—退化条件地图
- `X5` 故障矩阵热力图

此外，补一份运行过程图可观测性盘点文档，覆盖：

- `F14–F21`
- `F23–F25`
- `X1–X4`

### Out Of Scope

- 不在本轮伪造 `F14–F21` 或 `X1–X4` 的运行时序图
- 不新增新的 benchmark runner
- 不修改论文正文主文档
- 不改现有 `F1–F5` 图的语义，只在现有 bundle 中追加新增图

## Constraints

1. 新图继续由 `tests/benchmarks/build_paper_supplement_bundle.py` 统一生成。
2. 输出继续落在 `docs/review/paper_supplement_bundle/figures/`。
3. 结构图优先用 Markdown + Mermaid，结果图优先用现有 SVG 生成风格。
4. 标题继续使用已建立的“去编号”规则，字体继续使用楷体标题 + 宋体正文栈。
5. 不因为“论文补图清单里写了可观测”就假设当前仓库一定留有足够数据。

## Chosen Design

采用“一套 bundle 生成器，分两段推进”的设计。

### 第一段：直接生成新增结构图和结果重绘图

#### `F6–F13`

这 8 张图本质上是稳定语义和模块关系的结构化表达，适合直接用 Mermaid 生成。理由：

- 源信息已经在论文文本、实现规格和现有补件说明中稳定存在；
- 它们不依赖额外采样数据；
- Mermaid 便于后续论文改稿时继续改结构和术语。

#### `F22`

`F22` 用 `T5_ablation_results.csv` 直接生成 contribution bar chart。图的核心不是绝对性能值，而是三条消融 lane 对吞吐和同步等待的退化幅度。

选用 grouped bar chart：

- 横轴：`ablation_item`
- 两个系列：`throughput_delta_pct`、`sync_wait_delta_pct`
- 每个 workload 单独一张图或合并为单图中的双 workload 分组

本轮选择单张综合图，保留 workload 标签，减少图数量膨胀。

#### `F26`

`F26` 不是替代 `F5` 的趋势图，而是对 `F5` 四条边界轴做“总览地图”。它回答的问题是：

- 哪些因素主要影响收益保持区间；
- 哪些因素进入敏感区后会导致明显退化；
- 哪些因素进一步恶化后进入失效或高风险区。

本轮不做统计学习或复杂 heatmap，而是用 rule-based risk map：

- 工作集规模：基于 `working-set throughput/read-p99`
- 阶段长度：基于 `stage-length throughput/read-p99`
- 同步频率：基于 `sync-frequency throughput/sync-wait`
- 后端波动：基于 `backend-fluctuation throughput/sync-wait`

每条轴用三档或四档人工分区：

- 收益保持
- 敏感退化
- 明显退化

这是对现有真实趋势证据的摘要图，不引入新的判据体系。

#### `X5`

`X5` 用 `T4_ke6_fault_matrix.csv` 直接生成 scenario × outcome 的热力图。重点是展示：

- 故障类型
- 故障阶段
- 最终结果
- 契约符合性

由于当前 `KE6` 只有 7 个 product-scope scenario，图会偏小，但足够作为附录/答辩冗余图。

### 第二段：只做可观测性盘点，不硬画运行过程图

对 `F14–F21`、`F23–F25`、`X1–X4`，新增一份 review 文档，逐项回答：

- 目标图需要哪些字段；
- 当前仓库哪些 run / csv / json / log 已经具备这些字段；
- 是否足以直接画图；
- 如果不足，缺的是哪一级数据。

这样下一轮画运行过程图时，就不会在“状态能观测”与“现有 run 已导出足够可画字段”之间混淆。

## File-Level Plan

### `tests/benchmarks/build_paper_supplement_bundle.py`

新增三类入口：

1. `generate_f6_f13_sources()`
2. `generate_f22_f26_x5_figures()`
3. `build_figure_backlog_index()` 或等价索引补充逻辑

### `docs/review/paper_supplement_bundle/figures/`

新增：

- `f6_research_problem_scope.md`
- `f7_three_layer_tension.md`
- `f8_stage_synchronous_timeline.md`
- `f9_minimal_contract_layers.md`
- `f10_state_transition.md`
- `f11_confirmation_boundary.md`
- `f12_module_observability_map.md`
- `f13_observation_pipeline.md`
- `f22_ablation_contribution.svg`
- `f26_applicability_map.svg`
- `x5_ke6_fault_heatmap.svg`

### `docs/review/`

新增一份运行过程图可观测性盘点文档，例如：

- `docs/review/PAPER_RUNTIME_FIGURE_OBSERVABILITY_AUDIT.md`

## Acceptance Criteria

### First-Wave Figures

以下文件必须真实生成并落盘：

- `f6_research_problem_scope.md`
- `f7_three_layer_tension.md`
- `f8_stage_synchronous_timeline.md`
- `f9_minimal_contract_layers.md`
- `f10_state_transition.md`
- `f11_confirmation_boundary.md`
- `f12_module_observability_map.md`
- `f13_observation_pipeline.md`
- `f22_ablation_contribution.svg`
- `f26_applicability_map.svg`
- `x5_ke6_fault_heatmap.svg`

### Bundle Integration

- 新图必须出现在 `docs/review/paper_supplement_bundle/figures/`
- `README.md` 和 `bundle_index.json` 必须能索引到新增图
- 不破坏现有 `F1–F5` 生成

### Observability Audit

盘点文档必须覆盖：

- `F14–F21`
- `F23–F25`
- `X1–X4`

每项至少写清：

- 目标图意图
- 需要字段
- 当前证据来源
- 结论：可直接画 / 需要补导出 / 当前不可画
