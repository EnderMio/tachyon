# Design: W4 Parameter Matrix Redesign

## Objective

重做 `W4` 参数矩阵图的表达方式，使它回答的问题收束到“`Tachyon` 在 `W4` 参数变化下的稳定完成区间与性能区间”，而不是把不等价对照 lane 的能力边界误画成目标系统失败。

这轮设计只处理图的职责、图面语义、数据分层与 builder 生成逻辑，不要求新增 fresh run，也不改变 `W4` 原始 run 数据。

## Problem

当前 [w4_parameter_matrix.svg](/home/ender/Workspace/Tachyon/docs/review/paper_supplement_bundle/figures/w4_parameter_matrix.svg) 的主要问题有四个：

1. 它把 `Tachyon` 失败和对照 lane 的能力边界画成同一种 `FAIL`
   - 当前矩阵里 `FAIL` 全来自 `shm_only`
   - 但读者第一眼只会看到“W4 图里有大量 FAIL”

2. 它把不等价的 backend 放在同一视觉层级
   - `native_posix` 是主机文件系统基线
   - `shm_only` 是纯共享内存 lane
   - `tachyon` 是真正带后端持久化的目标系统
   - 三者职责不同，不能用同一种失败语义直接并排比较

3. 它把两类不同性质的信息塞进同一单元格
   - “能否完成”
   - “完成时性能多少”
   - “失败属于哪一类”
   这三个问题叠在一起，单元格表达过载

4. 它把 `shm_only` 的后果性失败误当成独立失败类型
   - `capacity_fail` 是根因
   - `flush_reopen_fail` 是前面写失败后的 CFITSIO 后继症状
   - 对图来说，把它们分别写成两种大写 `FAIL` 没有帮助

## Scope

### In Scope

- 重定义 `W4` 参数矩阵图的职责
- 将当前单张三-backend 矩阵拆成“主图 + 辅助对照图”
- 重定义 `shm_only` 在 `1GiB` 参数点的显示语义
- 调整 `build_paper_supplement_bundle.py` 中 `W4` 图生成逻辑
- 调整 supplement bundle 中与该图直接相关的说明文字、索引和 README

### Out Of Scope

- 重新运行 `W4` create/update 矩阵
- 修改 `W4_parameter_matrix.csv` 的原始行级数据结构
- 修改 `run_cfitsio_suite.py` 的 case matrix
- 改动其他论文图的结构

## Design Goals

1. 主图只回答一个核心问题
   - `Tachyon` 在不同 `W4` 参数点下是否稳定完成，以及完成时吞吐落在哪个区间

2. 对照图只回答对照问题
   - `native_posix`、`shm_only`、`tachyon` 在同一参数点下分别表现如何
   - 若某个对照 lane 超出自身适用范围，应明确写成“适用范围边界”，而不是泛化成目标系统失败

3. 图面语义要让读者第一眼读对
   - 不能依赖长段图注来纠正误读

4. 继续使用现有 bundle 数据
   - 不新增一次性图脚本
   - 继续由 `build_paper_supplement_bundle.py` 统一生成

## Chosen Structure

### 1. 主图：`Tachyon W4` 稳定区间矩阵

新增一张 `tachyon` 专用主图，建议文件名：

- `figures/w4_tachyon_matrix.svg`

它只包含：

- `paper_w4_create_v1`
- `paper_w4_update_v1`
- `backend=tachyon`

图面形式：

- 行：参数点 `case_label`
- 单元格填色：按 `throughput_mib_per_s` 分段着色
- 单元格文本：直接写吞吐值，例如 `57.9 MiB/s`
- 若 `tachyon` 在未来某参数点失败：
  - 用醒目的异常填色
  - 只在 `tachyon` 自己失败时显示 `FAIL`

主图不再承担：

- 对照 lane 失效类型展示
- `shm_only` 能力边界说明

### 2. 辅助图：全 backend 对照矩阵

保留一张三-backend 对照矩阵，但降级为辅助图，建议文件名：

- `figures/w4_backend_comparison_matrix.svg`

它继续显示三列：

- `POSIX`
- `RAMFS`
- `Tachyon`

但语义要改：

- `native_posix` 和 `tachyon` 完成时仍显示吞吐
- `shm_only` 的 `1GiB` 失败格不再标 `FAIL`
- 统一改为：
  - `超出纯内存对照适用范围`
  - 图内缩写可用 `超出范围`

辅助图的作用是：

- 告诉读者：这组参数点下，不同 lane 的适用范围不同
- 说明 `shm_only` 的大图像失败不是 `tachyon` 主线失败

辅助图不再强调失败类别细分。

## Failure Semantics

### `tachyon`

- `status=ok`：显示吞吐
- `status!=ok`：显示真实失败

### `native_posix`

- `status=ok`：显示吞吐
- `status!=ok`：显示真实失败

### `shm_only`

需要新增图面解释层，不修改底层 CSV 的 `status/failure_class` 原值。

显示规则：

- 若 `status=ok`：显示吞吐
- 若 `status!=ok` 且该点已经满足当前 `shm_only` 纯内存 lane 的已知越界条件：
  - 当前 bundle 证据下，等价于 `W4 1GiB` 参数点
  - 图面语义改成“超出纯内存对照适用范围”
- 其他失败：
  - 才显示真实失败

这里的核心判断不是“把失败藏起来”，而是把已经知道属于 lane 能力边界的参数点，改成正确的人类可读语义。

### 为什么 `capacity_fail` 和 `flush_reopen_fail` 在图里都归到“超出范围”

因为在当前 `shm_only` 的 `W4 1GiB update` 路径里：

- 根因是共享内存池顶满
- `fits_flush_file failed with status 106`
- `ffflus could not reopen the current HDU`

后两者是前者的后继表现。

对矩阵图来说，继续把它们拆成：

- `CAP FAIL`
- `REOPEN FAIL`

只会增加视觉噪音，不会增加解释力。

## Visual Design

### 主图

- 标题：`W4 参数矩阵：Tachyon 稳定完成区间`
- 副标题：说明“单元格显示 `Tachyon` 在对应参数点的写阶段吞吐；仅当 `Tachyon` 自身失败时标异常”
- 使用连续色带表达吞吐高低
- `create` 与 `update` 可分上下两个 panel，避免一张长表过重

### 辅助图

- 标题：`W4 参数矩阵：不同 backend 的适用范围与吞吐对照`
- 副标题：明确写出
  - `RAMFS` 为纯共享内存对照
  - `1GiB` 失败格表示超出纯内存对照适用范围，不代表 `Tachyon` 失败

### 颜色规则

- 正常吞吐：使用 backend 统一浅底色 + 吞吐强调文字，或统一吞吐色带
- `Tachyon` 真失败：暖色异常
- `shm_only` 超出范围：中性灰色或浅斜线语义块

重点是：

- “超出范围”必须在视觉上和“产品失败”明显区分
- 不能继续用红色失败块占据整张图的高注意力区域

## Builder Changes

在 `tests/benchmarks/build_paper_supplement_bundle.py` 中：

1. 保留 `build_w4_parameter_matrix_rows()`
   - 继续作为统一原始表

2. 用现有 `W4_parameter_matrix.csv` 同时生成两张图
   - `w4_tachyon_matrix.svg`
   - `w4_backend_comparison_matrix.svg`

3. 当前 `w4_parameter_matrix.svg` 退出主包主叙事
   - 可以删除
   - 或由 `w4_backend_comparison_matrix.svg` 取代其原路径
   - 选择哪种方式，以对现有 README / 索引改动最小为准

4. 对 `shm_only` 单元格新增一个展示层判定函数
   - 输入：`backend/status/failure_class/image_bytes`
   - 输出：图面类别，例如
     - `ok`
     - `out_of_scope_ramfs`
     - `runtime_fail`

5. 图例重写
   - 不再给 `capacity_fail` / `flush_reopen_fail` 分别出图例
   - 改为：
     - `正常完成`
     - `Tachyon/Posix 真实失败`
     - `RAMFS 超出适用范围`

## Documentation Changes

需要同步更新：

- `docs/review/paper_supplement_bundle/README.md`
- 与该图相关的 bundle index 项
- 若 `PAPER_RUNTIME_FIGURE_OBSERVABILITY_AUDIT.md` 或补件说明中提到该图语义，也要改成新口径

说明文字必须明确：

- `shm_only` 在此处是纯共享内存对照
- `1GiB` 参数点上的不可完成是 lane 适用范围边界
- 不代表 `Tachyon` 主线失败

## Alternatives Considered

### A. 只在现有三列图标题里补一句说明

不选。

原因：

- 图面本身仍然会先误导，再靠图注补救
- 不能满足“第一眼就读对”的要求

### B. 保留三列图，但把 `FAIL` 改成更小的脚注

不选。

原因：

- 仍然把不等价 lane 放在同一视觉层级
- 依然不聚焦 `Tachyon` 主问题

### C. 只保留 `Tachyon` 图，不再给对照图

不选。

原因：

- 会丢掉“不同 lane 适用范围不同”这层辅助信息
- 对 supplement bundle 不够完整

## Acceptance Criteria

- supplement bundle 中存在一张只服务 `Tachyon` 主叙事的 `W4` 主图
- supplement bundle 中存在一张说明 backend 适用范围差异的 `W4` 辅助图
- 图面中不再出现会被误读成 “`Tachyon` 失败” 的大面积 `shm_only FAIL`
- `shm_only` 的 `1GiB` 失败点改为“超出纯内存对照适用范围”语义
- 原始 `W4_parameter_matrix.csv` 不需要重跑即可复用
- 图生成继续由 `build_paper_supplement_bundle.py` 统一完成

## Non-Goals

- 不把 `shm_only` 包装成和 `Tachyon` 等价的正式候选系统
- 不在这轮引入更多 `W4` 指标维度
- 不在这轮把参数矩阵扩展成论文正文的主结果表替代品
