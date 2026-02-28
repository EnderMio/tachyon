# DESIGN

更新时间: 2026-03-01 02:53 CST

## 1. Per-File RW-Lock 基础设施设计沉淀（来自 E1 验收）

### 1.1 目标边界
- 本阶段仅落地锁基础设施，不接入 `fwrite/fread/fsync/upload/recover` 业务调用路径。
- 目标是提供可复用、可回退的并发控制底座，为 E2/E3/E4 接入做准备。

### 1.2 数据结构与关键字段
- `PerFileRWLock`（共享内存内驻留）：
  - `owner_session_id`
  - `lease_deadline_ns`
  - `lock_epoch`
- 锁表元信息（`SuperBlock` 预留区）：
  - `per_file_lock_area_offset`
  - `per_file_lock_area_capacity`
  - `per_file_locking_enabled`

### 1.3 寻址与接口
- 以 `meta_offset` 作为文件锁条目的稳定键进行寻址。
- 提供超时申请接口：
  - `try_acquire_read`
  - `try_acquire_write`
- 提供 RAII 封装：
  - `PerFileReadGuard`
  - `PerFileWriteGuard`

### 1.4 初始化与兼容策略
- 锁表在共享内存格式化阶段完成初始化，容量与 `max_files` 对齐。
- 默认 `per_file_locking_enabled=0`，即保留兼容回退路径，避免未接入阶段改变主链路语义。

### 1.5 后续接入约束（对 E2/E3/E4 生效）
- 在完整接入前，禁止把锁基础设施“半接入”到单一路径导致行为不一致。
- 网络调用路径（尤其上传）不得在持有全局分配器锁时执行，防止放大临界区阻塞。

## 2. Shim 路径接入设计沉淀（来自 E2 验收）

### 2.1 接入范围与目标
- 接入范围限定在 `src/shim/shim.cpp`，覆盖 `open/truncate`、`fwrite/fread`、`fsync/fclose` 的 Tachyon 路径。
- 目标是在不改变非 Tachyon 与回退语义的前提下，把 E1 锁能力落到业务关键段。

### 2.2 关键实现约束
- 统一 `meta_offset` 解析入口：新增 `resolve_meta_offset`，避免事件路径分散计算偏移带来的不一致。
- 读写语义分离：
  - 读路径使用 `PerFileReadGuard`（`fread`、`append` 光标读取）。
  - 写路径使用 `PerFileWriteGuard`（`truncate`、`fwrite`、`fsync`、`fclose` 状态推进）。
- `fsync` 同步逻辑抽到 `static` 内部函数 `shim_fsync_handle_locked`，在持写锁上下文复用，减少分叉路径。

### 2.3 错误语义与死锁防护
- Per-File 锁获取超时统一映射为 `errno=ETIMEDOUT`，保证同类失败可预期。
- 引入 `allocator_lock` 持有深度检查：禁止“持有 allocator_lock 再阻塞等待 Per-File 锁”，违例快速失败并置 `errno=EDEADLK`。

### 2.4 兼容回退策略
- 当 `per_file_locking_enabled=0` 时，Guard 获取走 no-op 成功路径，主链路保持现有基线语义。

## 3. Worker + Recover 路径接入设计沉淀（来自 E3 验收）

### 3.1 接入范围与最小边界
- Worker 侧接入范围限定在 `src/worker/s3_worker.cpp` 的三类关键链路：
  - `upload_file_to_s3` 状态推进关键段（precheck/dirty 扫描/finalize dirty-check）。
  - `FSYNC/FILE_CLOSE` 事件处理中的 precheck/ack/reclaim 关键段。
  - `handle_mpu_upload_part` 上传后 dirty 状态收敛段（`mark_uploaded_pages_clean` 前）。
- Recover 侧接入范围限定在 `src/tools/tachyon_recover.cpp` 的 `recover-orphans`：
  - 上传前脏态判断关键段。
  - 上传后状态收敛关键段（`mark_file_pages_clean` 前后）。

### 3.2 锁顺序与临界区纪律
- 统一执行顺序约束：禁止“持有 `allocator_lock` 再等待 Per-File 锁”。
- Worker 与 Recover 均引入 `allocator_lock` 深度可观测机制，在锁顺序违例时快速失败并置 `errno=EDEADLK`，同时输出可诊断日志。
- 网络调用必须在 `allocator_lock` 临界区外执行，关键调用点（`CreateMultipartUpload`、`UploadPart`、`PutObject`、`CompleteMultipartUpload`）前均执行显式检查。

### 3.3 锁失败语义统一
- Worker/Recover 统一 Per-File 写锁参数（超时窗口与租约窗口保持一致）。
- 同类失败语义统一：
  - 锁顺序违例：`errno=EDEADLK`
  - 锁获取超时：`errno=ETIMEDOUT`
  - 参数/偏移异常：`EIO/EINVAL/EOVERFLOW`（按上下文映射）

## 4. CRC32 一致性闭环设计沉淀（来自 E4 验收）

### 4.1 元数据扩展与状态机
- 在 `FileMeta` 新增三元组字段：`file_crc32`、`file_crc32_file_size`、`file_crc32_state`，用于表达“校验值 + 对应文件长度 + 有效性状态”。
- CRC32 状态采用两态机：
  - `VALID`：存在可比对的稳定快照。
  - `UNKNOWN`：写入失败或无法计算后进入失效态，避免错误复用旧校验值。
- 元数据操作接口统一收敛为：`reset` / `invalidate` / `publish` / `load` 四类原语，减少调用方直接操作原子字段。

### 4.2 计算模型与一致性约束
- 统一使用 `compute_file_crc32_snapshot` 基于页链快照计算整文件 CRC32。
- 计算前提与防御：
  - 校验 `page_size`、页偏移合法性与链路 hop 上限，防止环链与越界。
  - 按 `file_offset` 排序后拼接逻辑内容；洞洞区域以零填充参与 CRC，保证文件语义一致。
- 空文件 CRC 约定值为 `0`，与 reset 语义一致。

### 4.3 三条关键接入链路
- Shim 写后刷新：`shim_fwrite` 在 `bytes_written > 0` 后立刻重算并发布 CRC 元数据；计算失败时仅失效元数据并输出诊断日志，不吞掉主写入结果。
- Worker 上传前复核：`upload_file_to_s3` 在 precheck 锁内执行 CRC32 比对；
  - 无历史元数据时 seed 并继续（兼容旧数据）。
  - 失配时统一 `errno=EILSEQ` + `MISMATCH` 日志 + 返回 `false`。
- Recover 上传前复核：`recover-orphans` 采用与 Worker 同等策略与同类错误语义，避免双实现分叉。

### 4.4 失败语义与兼容策略
- 统一失败分类：
  - CRC 计算失败：`errno=EIO`。
  - CRC 失配：`errno=EILSEQ`。
- “seed-on-missing” 是兼容过渡策略：旧文件在首次校验时补齐元数据，不阻塞上传；一旦进入 `VALID`，后续严格比对。

### 4.5 测试与可审计性
- 新增 `tests/scripts/test_crc32_guard.sh`，形成最小端到端护栏：
  - 正常路径输出 `__CRC_OK`。
  - 篡改路径输出 `__CRC_MISMATCH_DETECTED` 且 `__CMD_RC=1`。
- 新增 `tachyon_crc_tamper` 工具用于稳定构造元数据失配，避免依赖随机竞争条件。

### 4.6 已知技术债（进入后续阶段跟踪）
- 当前写后刷新采用“整文件重算”模型，大文件与高频小写场景存在 O(file_size) 级写放大风险。
- 后续可评估增量 CRC、批处理刷新或基于脏区间的分段校验，以降低写路径尾延迟。

## 5. 自适应背压 F1 设计沉淀（来自 F1 验收）

### 5.1 目标边界
- 本阶段仅落地“背压元数据 + 可观测链路”，不引入真实写阻塞/唤醒行为。
- 兼容要求：默认值必须保持 no-op，不改变现有写路径语义。

### 5.2 SuperBlock 元数据扩展
- 在 `SuperBlock` 新增三项原子字段：
  - `backpressure_high_watermark_pages`
  - `backpressure_low_watermark_pages`
  - `backpressure_gate_state`（`DISABLED/OPEN/THROTTLED`）
- 通过复用原预留 padding 保持 ring buffer 相对布局语义不变（`_padding_final` 从 40 调整为 28）。

### 5.3 初始化与默认策略
- 在共享内存格式化阶段初始化：
  - `high_watermark_pages = total_pages`
  - `low_watermark_pages = total_pages`
  - `gate_state = DISABLED`
- 该默认组合对应 no-op：不会触发额外背压门控动作，便于 F2/F3 渐进接入。

### 5.4 统一快照接口
- 新增 `core/backpressure.hpp`：
  - `BackpressureSnapshot`（高水位/低水位/门控状态三元快照）
  - `read_backpressure_snapshot(const SuperBlock*)`（统一读取入口）
  - `backpressure_gate_state_to_cstr(...)`（状态字符串映射）
- 目的：避免 F2/F3 在多处重复读取与状态字符串拼接。

### 5.5 观测出口规范
- `tachyon_recover stats` 新增固定 marker 行：
  - `[Stats][Backpressure] high_pages=... low_pages=... gate_state=... gate_state_code=... no_op=...`
- 该格式为后续脚本复用的稳定 grep 锚点，`no_op=1` 作为兼容模式判据。

## 6. 自适应背压 F2 设计沉淀（来自 F2 验收）

### 6.1 目标边界
- 仅改动 `src/shim/shim.cpp` 写路径：在 `shim_fwrite` 主循环接入门控等待，不在本阶段引入 Worker 通知机制。
- 保持兼容原则：未显式配置背压水位时必须保持 no-op。

### 6.2 状态与配置模型
- 新增 `ShimBackpressureEnvConfig`，通过环境变量驱动最小实验参数：
  - `TACHYON_BP_HIGH_PAGES`
  - `TACHYON_BP_LOW_PAGES`
  - `TACHYON_BP_WAIT_TIMEOUT_MS`
- 仅当高/低水位同时存在时启用门控配置；若只提供其一则输出 `event=partial_config_ignored` 并忽略。
- 低水位若高于高水位会自动 clamp，并输出 `event=clamp_low_watermark` marker。

### 6.3 写路径门控语义
- 在 `shim_fwrite` 的 `while (remaining > 0)` 循环头部插入 `wait_for_backpressure_gate_open()`：
  - `OPEN && used_pages >= high` -> 切换为 `THROTTLED`（`event=enter_throttled`）。
  - `THROTTLED && used_pages < low` -> 切换为 `OPEN`（`event=exit_throttled`）。
  - 截止时间到达仍为 `THROTTLED` -> `errno=ETIMEDOUT` 并返回失败（`event=timeout`）。
- 当 `gate_state=DISABLED` 时直接放行，保证默认语义与 F1 基线一致。

### 6.4 锁序与并发纪律
- 背压判定读取 `used_pages` 时使用短生命周期 `ShimAllocatorLockGuard`，仅做快照读取，不在临界区内 sleep/等待。
- 保持既有红线：不存在“持 `allocator_lock` 阻塞等待门控/Per-File 锁”的实现路径。
- F2 等待策略采用 1ms 轮询，仅作为原型；后续由 F3 消费侧通知链路替换为事件驱动唤醒。

### 6.5 可观测性约定
- Shim 侧固定 marker 集合：
  - `event=config`
  - `event=enter_throttled`
  - `event=exit_throttled`
  - `event=timeout`
  - `event=invalid_config`（配置解析失败场景）
- Recover stats 继续复用 F1 marker：
  - `[Stats][Backpressure] high_pages=... low_pages=... gate_state=... gate_state_code=... no_op=...`
