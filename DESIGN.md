# DESIGN

更新时间: 2026-03-09 13:38 CST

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

## 7. 自适应背压 F3.2 静态诊断沉淀（来自 F3.2 验收）

### 7.1 根因模型（按置信度排序）
- 高置信度：门控状态迁移由 Shim 与 Worker 双路径持有，且 marker 语义不统一。
  - Shim 可在等待循环内完成 `THROTTLED -> OPEN` 并唤醒 waiters，但当前主要输出 `event=exit_throttled`。
  - Worker 的 `maybe_notify_backpressure_gate_open()` 在 `gate_state != THROTTLED` 时直接早退，导致 `event=notify_open` 易缺失且不可解释。
- 中置信度：Worker 触发 `notify_open` 的前置条件过窄（强绑定 `reclaimed_pages > 0` 与 `used < low`），覆盖面不足。
- 低置信度：配置边界（如未启用门控或 `low=0`）可导致 `notify_open` 天然不可达。

### 7.2 观测语义统一约束
- `event=notify_open` 必须定义为“门从 `THROTTLED` 进入 `OPEN` 且已触发唤醒”，与执行主体（Shim/Worker）解耦。
- 统一要求输出 `source` 字段（至少区分 `source=worker` / `source=shim_wait_loop`），避免多写入者场景下的证据歧义。
- 对所有早退路径补齐 `event=notify_open_skip`，至少包含：
  - `reason=gate_not_throttled`
  - `reason=used_not_below_low`
  - `reason=cas_lost`
- skip marker 需同时携带 `used/high/low/gate_state/wakeup_seq`，用于离线复盘。

### 7.3 配置边界与 fail-fast 约束
- 门控配置启用时必须满足 `high > low > 0`；不满足则进入 `event=invalid_backpressure_config` 快失败路径。
- `gate_state=DISABLED` 仍保留 no-op 兼容语义，但日志需显式标识“当前模式不产出 notify_open”。

### 7.4 对 F3.3/F3.4 的验证指引
- F3.3 最小复现需要先固定可达水位（`high>low>0`），再构造至少一次 `THROTTLED -> OPEN` 转换。
- 验收不再只看“Worker 是否打印 `notify_open`”，而是看“统一 `notify_open` 是否出现且 source 可解释”。
- F3.4 回归应对齐比例指标：`enter_throttled`、`notify_open`、`timeout` 三者关系可解释，且 `timeout` 相较基线下降。

## 8. G0.1 `READ_MISS rollback` 首读成功回归根因沉淀（来自 G0.1 验收）

### 8.1 结论与边界
- 唯一主根因：`FILE_CLOSE` 为异步消费，`fclose` 返回前没有“缓存回收完成”同步屏障；因此对象已 delete 但本地 `READY` 页仍可被首读命中，导致 `__RC1=0`。
- 该问题属于“测试时序与回收可见性”缺口，不是 `READ_MISS` 主协议错误。
- 最小修复边界：优先只改测试脚本时序，不改 Shim/Worker 主协议。

### 8.2 关键状态机（写入 -> 关闭 -> 删除 -> 首读）
1. 写入阶段：`shim_fwrite` 把目标页推进到 `PageState::READY`，`data_len` 有效。
2. 关闭阶段：`shim_fclose` 仅把 `FILE_CLOSE` 事件入队后返回，不等待 Worker 完成回收。
3. 删除阶段：脚本执行 `delete-object`，远端对象不可见。
4. 首读阶段：`open(O_RDONLY)` 复用既有 `FileMeta`，`get_page_for_cursor()` 先命中本地 `READY` 页。
5. 结果：`shim_fread` 直接内存拷贝成功返回，不触发 `READ_MISS`，`S3 GetObject Failed` 与 `__FIRST_READ_FAILED` 链路均不会出现。

### 8.3 设计约束（供后续任务复用）
- 不将 `fclose` 语义升级为“强同步 ACK”等待，以避免扩大对现有主链路延迟与锁序影响。
- 测试层需显式引入“回收完成屏障”，再执行 delete + first read。
- 建议屏障实现：轮询 `tachyon_recover list` 直到目标 key 收敛到 `Synced (S3)`（等价 `first_page_offset` 已清空）。

### 8.4 验收 marker 约定
- 屏障通过后再执行首读，期望链路恢复：
  - `__FIRST_READ_FAILED=1`
  - `__GREP_OK=1`
  - `__CMP_OK=1`
- 可新增脚本 marker：`__CACHE_RECLAIM_BARRIER_OK=1`，用于与原有 read-miss marker 解耦诊断。

## 9. G0.2 `recovery_auto` orphan precheck 尺寸失配根因沉淀（来自 G0.2 验收）

### 9.1 结论与边界
- 唯一主根因：文件级互斥在运行态未启用（`per_file_locking_enabled=0`），导致 `recover-orphans` precheck 与并发写入同时读取/更新同一 `FileMeta`，`expected_size` 与 `actual_size` 落在不同写入 epoch。
- 数值闭环：失配差值稳定为 `1048576`（1MiB），与 `test_recovery_auto.sh` 的 `dd bs=1M` 写粒度一致。
- 该问题属于并发互斥未生效下的口径采样竞态，不是 CRC32 算法本身错误。

### 9.2 关键状态机（写入 -> 元数据发布 -> precheck）
1. `shim_fwrite` 先推进 `meta->file_size`（actual 口径）。
2. 写调用尾部再发布 `file_crc32_file_size`（expected 口径）。
3. `recover-orphans` precheck 读取 `expected_size=file_crc32_file_size` 与 `actual_size=meta->file_size` 做一致性判定。
4. 当 precheck 与写入并发且无真实互斥时，会出现“actual 已前进一块、expected 仍旧值”的 1MiB 窗口失配。

### 9.3 最小修复边界
- 优先修复点：
  - 在 Worker 启动路径显式启用 `PerFileRWLockTable`（`set_enabled(true)`）。
  - 在 Worker/Recover 的 CRC32 precheck 日志补充统一尺寸 marker：`expected_size`、`actual_size`、`size_match`。
- 明确不改动：
  - 不改 S3 协议流程。
  - 不改 `compute_file_crc32_snapshot` 算法。
  - 不改 SHM layout 与页组织结构。

### 9.4 验收口径（供 G0.3/G0.4 复用）
- `recovery_auto` 普通分支与 cleanup 分支均需满足：
  - `RC=0` 且 `[Recovery-Auto] PASS`。
  - 不出现 `RECOVER_ORPHAN_PRECHECK][CRC32] MISMATCH`。
  - 出现 `expected_size == actual_size` 且 `size_match=1` 的统一 marker。

## 10. G0.4 锁超时抖动观察沉淀（来自 G0.4 验收）

### 10.1 现象与定性
- 现象：`recovery_auto` 在 `recover-orphans` 的 `RECOVER_ORPHAN_COMMIT` 阶段曾出现 `Failed to acquire per-file lock for commit: Connection timed out`。
- 定性：该失败对应 Per-File 写锁争用下的 `ETIMEDOUT` fail-fast，重试后通过，当前判定为并发窗口抖动，不等同于 CRC 回归或数据损坏。

### 10.2 触发窗口
- 在 `test_recovery_auto.sh` 流程中，后台 `dd` 与 `recover-orphans` 对同一文件可能并发，形成写锁竞争窗口。
- 竞争窗口出现时，precheck/commit 关键段可能遇到短时锁超时；窗口收敛后同轮可恢复通过。

### 10.3 最小收敛策略
- 测试侧优先：在 recover 前显式停止或等待后台 `dd` 退出，收窄竞争窗口。
- 实现侧备选：对 recover commit 锁获取增加有限次短重试与退避，避免偶发超时直接放大为流程失败。
- 参数侧复核：评估锁 `timeout/lease` 是否过紧，防止 `ETIMEDOUT` 常态化。

### 10.4 调度准则
- 若同轮全矩阵通过且锁超时可在有限重试内收敛，可放行当前里程碑，但必须登记为稳定性观察项。
- 后续阶段（G1~G3）每轮回归需持续审计 `ETIMEDOUT` 频次，避免拆分期间放大锁竞争风险。

## 11. Phase H0 长尾 SLO 与统一观测口径沉淀（来自 H0 验收）

### 11.1 SLO 分组与阈值（首版）
- 分组一：`upload_precheck`
  - `lock_wait_ms(p50/p95/p99/p99.9) <= 3/20/80/180 ms`
  - `timeout_rate <= 0.10%`（15 分钟滚动窗口）
  - `retry_success_rate >= 99.0%`（1 小时窗口，`retry_triggered >= 20` 才参与失败判定）
- 分组二：`fsync_file_close_precheck`
  - `lock_wait_ms(p50/p95/p99/p99.9) <= 5/25/100/220 ms`
  - `timeout_rate <= 0.20%`（15 分钟滚动窗口）
  - `retry_success_rate >= 98.0%`（1 小时窗口，`retry_triggered >= 20` 才参与失败判定）
- 分组三：`recover_commit`
  - `lock_wait_ms(p50/p95/p99/p99.9) <= 8/40/120/230 ms`
  - `timeout_rate <= 0.50%`（15 分钟滚动窗口）
  - `retry_success_rate >= 95.0%`（1 小时窗口，`retry_triggered >= 10` 才参与失败判定）

### 11.2 指标定义与统计纪律
- `lock_wait_ms`：单次 `try_acquire_write` 从调用到返回的耗时。
- `timeout_rate`：`result=timeout` 次数 / 总请求次数（按路径分组）。
- `retry_success_rate`：`success_after_retry / retry_triggered`（仅统计 `retry_idx > 0` 事件）。
- 分位失败判定：任一分位在连续 3 个窗口超阈值即判定 SLO 失败。

### 11.3 统一观测 schema（`obs_v1`）
- 最小字段集合：
  - `ts_ms`、`component`、`path`、`phase`、`op`
  - `meta_offset`、`file`
  - `wait_ms`、`retry_idx`、`retry_max`
  - `result`、`errno`、`run_id`
- `component` 约束为 `worker|recover`；`result` 约束为 `ok|timeout|error`。
- `path` 约束为 `upload_precheck|fsync_file_close_precheck|recover_commit`。

### 11.4 兼容策略（保护现有脚本锚点）
- 现有日志前缀与正文保持不变（如 `[Upload][FSYNC] ...`、`[Recover] ...`、`[Stats] ...`）。
- 新字段仅追加为后缀段：`| obs_v1 key=value ...`，禁止替换旧字符串。
- 冻结 `tachyon_recover stats` 既有文本格式，确保 `tests/scripts/test_recovery_auto.sh` 的 grep/sed 规则不回归。

### 11.5 H1 最小实施边界与非目标
- H1 必改文件与职责：
  - `src/worker/s3_worker.cpp`：补齐锁等待 `wait_ms/result/errno` 与上传重试 `retry_idx/retry_max` 观测输出。
  - `src/tools/tachyon_recover.cpp`：在 precheck/upload/commit 关键段补齐同口径 marker 与汇总计数。
- H1 非目标（本轮不做）：
  - 不改 `core/per_file_rwlock.hpp` 锁算法与 lease/timeout 机制。
  - 不改 ring-buffer 协议与 `main()` 事件顺序。
  - 不改 recover 语义级流程（如两阶段提交或大规模重写重试链路）。

## 12. H1.2.d CRC 元数据时序根因沉淀（来自 H1.2.d 验收）

### 12.1 唯一主根因
- 在 `shim_fwrite` 写路径中，页面写入/`file_size` 推进与 CRC 元数据发布不是原子动作：
  - 写入进行中若进程被 `SIGTERM/KILL` 中断，可能停留在“数据已变更但 CRC 元数据仍为旧 `VALID` 快照”状态。
  - 随后 `recover-orphans` precheck 读取当前快照与旧 CRC 对比，触发一致性失败并表现为 `recover-orphans summary: recovered=0, failed=1`。

### 12.2 崩溃安全语义约束
- 写路径应遵循“先失效、后发布”：
  1. 首次实际写入前立即执行 `invalidate_file_crc32_metadata(...)`。
  2. 写入成功完成后再执行 `publish_file_crc32_metadata(...)`。
- 约束目标：
  - 崩溃/信号中断窗口下，CRC 状态最多降级为 `UNKNOWN`，不得保留旧 `VALID` 快照。
  - recover/upload precheck 在 `UNKNOWN` 分支可走重算路径，避免把时序中断误判为稳定 `MISMATCH`。

### 12.3 可接受副作用
- 崩溃后首次 recover/upload 可能触发一次额外整文件 CRC 计算，带来短时性能成本。
- 该成本优先级低于一致性正确性；在 H1.2.e 闭环前不引入增量 CRC 优化。

## 13. H3.a 兼容 marker 采集契约（来自 H3 首轮驳回）

### 13.1 驳回事实
- H3 首轮中，功能指标已通过（构建通过、20 轮 `PASS`、无 `recovered=0, failed=1`），但兼容 marker 证据全部缺失：
  - `[Upload][FSYNC]=0`
  - `[Stats]=0`
  - `obs_v1=0`（含 `meta_offset/owner_session/lock_epoch/wait_ms/timeout` 字段未命中）
- 结论：当前问题优先级属于“观测采集口径缺失”，而非功能路径立即回退。

### 13.2 采集面最小契约
- H3/H4/H5 回归日志必须至少覆盖三类输出源，并在同一任务回填中给出命中证据：
  1. 测试脚本标准输出（`[Recovery-Auto]` 主链路）
  2. 上传路径输出（`[Upload][FSYNC]`）
  3. recover/stats 输出（`[Stats]` 与 `obs_v1` 字段）
- 若采集命令仅覆盖脚本标准输出，不能将 marker 缺失直接判定为“代码回归”。

### 13.3 验收门槛（H3.a 固定）
- 至少一次命中 `[Upload][FSYNC]`。
- 至少一次命中 `[Stats]`。
- 至少一次命中 `obs_v1` 且包含 `meta_offset/owner_session/lock_epoch/wait_ms/timeout`。
- 任一项不达标时，必须输出且仅输出 1 条唯一根因，并将状态写回阻塞分支（禁止仅靠重跑补绿）。

## 14. H3.a.1 marker 输出源映射与证据前置约束（来自 H3.a.1 驳回复盘）

### 14.1 三类 marker 的稳定输出源
- `[Upload][FSYNC]`：
  - 主要由 `src/worker/s3_worker.cpp` 的 FSYNC 锁获取/失败路径输出；
  - 运行时默认落在 worker 进程日志（`/tmp/tachyon_recovery_auto/<RUN_ID>/tachyon_recovery_auto_worker.log`），不保证出现在脚本主 stdout。
- `[Stats]`：
  - 由 `src/tools/tachyon_recover.cpp::show_stats(...)` 输出到 recover 进程 stdout；
  - 在 `test_recovery_auto.sh` 中常被 `stats="$(stats_snapshot)"` 命令替换捕获，可能被脚本主输出“吞掉”。
- `obs_v1`：
  - Worker 与 Recover 两侧均可输出，但受 `TACHYON_LOCK_OBS_ENABLE` 开关控制；
  - 未显式留证开关值时，不可将“obs_v1=0”直接判定为采集盲区或代码回归。

### 14.2 证据前置三联检查（H3.a 固定前置）
1. 输出并留档 `TACHYON_LOCK_OBS_ENABLE` 的实际值（含未设置场景）。
2. 联合采集脚本主输出与 `__LOG_DIR` 对应的 worker 日志，禁止只 grep 单一文件。
3. 独立执行 `./build/src/tachyon_recover stats 2>&1` 并单独留档，避免命令替换吞日志。

### 14.3 判定优先级（避免伪“唯一根因”）
- 若样本被 `shm_open failed: Permission denied` 提前打断，先判定 `BLOCKED_ENV`，暂停功能根因归因。
- 仅当环境可运行且开关值已留证后，才允许在“采集盲区 / 开关未启用 / 代码回归”中做唯一根因二选一或三选一判定。

### 14.4 共享内存提权执行硬规则
- 凡涉及 `/dev/shm`、`shm_open`、`TACHYON_SHM_NAME`、`test_recovery_auto.sh` 的命令，必须在提权执行面运行；非提权执行结果不纳入验收证据。
- 每轮需先做 `/dev/shm` 读写探针留证（示例 marker：`__SHM_RW_PROBE=1`）；若探针失败，必须先切换提权执行面再继续。
- 若提权执行后仍命中 `shm_open failed: Permission denied`，按 `BLOCKED_ENV` 归类并暂停功能根因归因，不得继续推进 H3.a.2/H3.b。

## 15. H3.a.1.b.2 排他归因与 H3.a.2 单路径执行契约（来自 H3.a.1.b.2 验收）

### 15.1 三选一排他结论（固定口径）
- 归因候选：`COLLECTOR_BLIND_SPOT`、`OBS_SWITCH_DISABLED`、`ENV_BLOCKED`。
- 本轮唯一结论：`ROOT_CAUSE=ENV_BLOCKED`。
- 排他依据：
  - `__H3A1A_STATS_RC=1` 与 `Invalid Shared Memory Magic` 同时出现，指向共享内存对象可读但格式/命名一致性异常；
  - `__OBS_ENABLE=<UNSET>` 仅能解释观测字段缺失，不能单独解释 stats 魔数校验失败；
  - `__H3A1A_SINGLE_RC=0` 不能推翻 stats 读取链路的环境阻塞信号。

### 15.2 H3.a.2 单路径执行协议（提权执行面）
1. 预检与冲突段清理：`source tachyon.env` 后清理 `/dev/shm/tachyon_shm_pool`，留证 `__PREP_RC`。
2. 基线链路：执行 `tests/scripts/test_recovery_auto.sh` 并留档，留证 `__H3A2_SINGLE_RC`。
3. stats 链路：执行 `./build/src/tachyon_recover stats` 并留档，留证 `__H3A2_STATS_RC`。
4. marker 断言：统一检索 `[Upload][FSYNC]`、`[Stats]`、`obs_v1(meta_offset/owner_session/lock_epoch/wait_ms/timeout)`。

### 15.3 放行与失败回写纪律
- 放行判据：
  - `__H3A2_SINGLE_RC=0` 且 `__H3A2_STATS_RC=0`；
  - 三类 marker 全部命中（可跨 recovery/stats 两份日志）。
- 失败回写：任一判据不满足时，仅允许回写一个阻塞标签：`BLOCKED_ENV`。
- 边界约束：H3.a.2 轮次默认不改业务代码，先完成证据口径闭环再进入 H3.b 补丁路径。

## 16. H3.a.2.a 证据矩阵与 H3.a.2.b 对齐复验契约（来自 H3.a.2.a 验收）

### 16.1 诊断结论与证据门槛
- 本轮 `H3.a.2.a` 在提权执行面达成 `H3A2A_EVIDENCE_COMPLETE=1`，证据链包含：
  - 三阶段 `/dev/shm` 快照（`pre/post_recovery/post_stats`）与差异文件；
  - 本轮新增 worker 日志目录锚定（`pre/post logdir` 差集绑定）；
  - fixed/default `stats` 双对照返回码与统一 marker 扫描（含 `__RG_RC`）。
- 关键结果：
  - `__H3A2A_SINGLE_RC=0`
  - `__H3A2A_STATS_FIXED_RC=1`
  - `__H3A2A_STATS_DEFAULT_RC=1`
  - `Invalid Shared Memory Magic` 命中，`[Stats]`/`[Upload][FSYNC]`/`obs_v1(...)` 未命中。

### 16.2 三位判定矩阵协议（固定规则）
- 三个位仅允许“证据完整时唯一命中”：
  - `MATRIX_NAME_MISMATCH`
  - `MATRIX_LIFECYCLE_GAP`
  - `MATRIX_STATS_VIEW_DRIFT`
- 当 `__SHM_RW_PROBE=1`、worker 日志可用、关键 rc 回填完整时，三个位必须且仅有一位为 `1`。
- 当上述前提任一不满足时，不允许强行三选一；必须回写：
  - `H3A2A_EVIDENCE_COMPLETE=0`
  - `H3A2A_DECISION=BLOCKED_ENV`
  - `H3A2A_SUBCAUSE=INSUFFICIENT_EVIDENCE`
- 本轮唯一命中为 `MATRIX_STATS_VIEW_DRIFT=1`，决策 `H3A2A_DECISION=READY_FOR_H3A2B`。

### 16.3 H3.a.2.b 最小复验动作（单路径）
- 先执行 `recovery_auto`，从其输出提取本轮 `__SHM_NAME`。
- 将 `TACHYON_SHM_NAME` 显式对齐到该运行态值后再执行 `tachyon_recover stats`。
- 与对照组（环境默认 `stats`）一起统一扫描三类 marker：
  - `[Upload][FSYNC]`
  - `[Stats]`
  - `obs_v1(meta_offset/owner_session/lock_epoch/wait_ms/timeout)`
- 放行仅在“对齐后 stats 成功 + 三类 marker 至少一次命中”时成立；否则维持 `BLOCKED_ENV`，禁止跳过对齐复验直接进入 H3.b。

## 17. H3.a.2.c 修复契约与审计封板规则（来自 2026-03-06 15:58 CST Validator 更正）

### 17.1 Recover creator 分支格式化先行契约
- 在 `tachyon_recover` 中，当共享内存以 creator 身份新建时，必须先执行 `format_shared_memory(shm.get_base())`，再进行 `TACHYON_MAGIC` 校验。
- 若先校验 magic 再格式化，会在“新建但未格式化”的合法场景触发伪失败（`Invalid Shared Memory Magic`），导致 `stats` 路径误报阻塞。
- 该契约属于初始化时序约束，适用于 `stats` 与 recover 工具后续新增命令分支。

### 17.2 同文件多主题差异的审计封板规则
- 当同一文件 diff 同时承载“当前根因修复”与“其他主题改动”时，功能通过不等于可放行，必须先完成可审计映射闭环。
- 允许的封板方式（二选一）：
  1. 提交拆分：按主题拆分为独立 commit，做到“一提交一意图”。
  2. 等效标注：在任务总线给出 hunk 级来源归属（前序遗留/本轮新增）与证据锚点，确保 Validator 可复核。
- 封板完成前，阶段决策应维持 `AUDIT_SEAL_PENDING`，不得直接解锁后续功能任务（如 H3.b）。

## 18. H3.b 收敛结论与 H4 约束（来自 2026-03-06 16:59 CST 验收）

### 18.1 Recover commit 重试语义确认
- H3.b 维持“仅 `ETIMEDOUT` 触发重试”的约束，不放宽到其他错误码。
- 非 `ETIMEDOUT` 错误保持 fail-fast，不允许引入隐式重试掩盖真实失败信号。
- 重试策略必须是有限次数，且不得扩大 `allocator_lock` 或 Per-File 锁临界区。

### 18.2 收敛证据口径（H3.b 固定）
- 20 轮回归必须满足：`H3B_TOTAL_ROUNDS=20`、`H3B_PASS_ROUNDS=20`、`H3B_FAIL_ROUNDS=0`。
- marker 至少一次同轮命中：`[Upload][FSYNC]`、`[Stats]`、`obs_v1(meta_offset/owner_session/lock_epoch/wait_ms/timeout)`。
- 决策字段应明确回填 `H3B_ETIMEDOUT_RETRY_ONLY=1` 与 `H3B_RELEASE_DECISION=READY_FOR_H4`。

### 18.3 H4 参数调优边界
- H4 允许复核/调优 `timeout/lease` 参数，但不得改变“仅 `ETIMEDOUT` 可重试”的协议边界。
- H4 的参数结论必须提供“调参依据 + 回归结果”双证据，避免凭经验值直接放大超时窗口。

## 19. H5.d/H5.e Worker 参数环境变量化契约（来自 2026-03-06 18:37 CST 验收）

### 19.1 参数集合与默认值（固定口径）
- 上传重试参数：
  - `TACHYON_UPLOAD_RETRY_COUNT`（默认 `3`）
  - `TACHYON_UPLOAD_RETRY_BASE_DELAY_MS`（默认 `200`）
- Worker 并发/连接参数：
  - `TACHYON_BACKGROUND_FLUSH_MIN_THREADS`（默认 `10`）
  - `TACHYON_BACKGROUND_FLUSH_MAX_THREADS`（默认 `16`）
  - `TACHYON_BACKGROUND_FLUSH_DEBOUNCE_MS`（默认 `200`）
  - `TACHYON_S3_MAX_CONNECTIONS`（默认 `64`）

### 19.2 输入校验与回退规则
- 非法输入不得导致崩溃，统一回退默认值并打印告警，告警至少包含 `key/raw/reason`。
- 参数关系约束：
  - `upload_retry_count >= 0`
  - `upload_retry_base_delay_ms > 0`
  - `background_flush_min_threads >= 1`
  - `background_flush_max_threads >= background_flush_min_threads`
  - `background_flush_debounce_ms > 0`
  - `s3_max_connections >= 1`

### 19.3 运行态可观测性契约
- Worker 启动阶段必须打印一次生效值与来源，最小字段：`component`、`key`、`value`、`source=default|env`。
- H5 默认/覆盖双轮验证的固定判据：
  - 默认轮命中 6 项 `source=default` 且值为 `3/200/10/16/200/64`。
  - 覆盖轮命中 6 项 `source=env` 且值与注入参数一致。

### 19.4 与 H3/H4 语义边界的耦合约束
- 参数环境变量化不得改变 `recover commit` 重试边界，仍保持“仅 `ETIMEDOUT` 触发重试”。
- 不得扩大 Per-File Lock 临界区，不得引入无限重试。

## 20. H5.i 形式化规格与模型检查最小契约（来自 2026-03-06 21:11 CST 验收）

### 20.1 最小状态机覆盖边界
- 试点模型必须至少显式建模三类状态：
  - Per-file 锁状态（owner/epoch/租约/超时）。
  - Recover 重试状态（仅 `ETIMEDOUT` 进入 retry 分支）。
  - CRC 元数据状态（`UNKNOWN/INVALID/VALID` 的发布时序）。
- 试点模型必须覆盖关键转移集合：
  - `acquire/release`
  - `timeout/retry`
  - `crc_invalidate/publish`
- 本轮基线结果：
  - `H5I_STATE_SPACE_SIZE=2716`
  - `H5I_TRANSITIONS_DEFINED=16`
  - `H5I_TRANSITIONS_COVERED=16`

### 20.2 协议级不变量（H5.i 固定口径）
- 无锁序反转导致死锁（锁获取顺序可达图无循环阻塞反例）。
- 非 `ETIMEDOUT` 错误不进入重试分支（保持 fail-fast 语义）。
- CRC `VALID` 仅在 publish 后可见（禁止“写前即 VALID”）。
- recover commit 成功路径不可跳过一致性检查。
- 本轮检查结果：`H5I_INVARIANTS_CHECKED=4`、`H5I_COUNTEREXAMPLE_COUNT=0`、`H5I_MODEL_CHECK_PASS=1`。

### 20.3 决策一致性与追溯映射约束
- 试点结论必须满足“可复算一致性”，禁止主观打分；`H5I_DECISION_CONSISTENT` 由 A/B/C/D/E 逻辑蕴含自动判定。
- 每条不变量必须有实现追溯映射或显式 `GAP`，且满足：
  - `H5I_TRACE_COMPLETE=1`
  - `H5I_TRACE_INV_ALIGNED=1`
  - `H5I_TRACE_MEANINGFUL=1`
- 仅当模型通过、覆盖达标、追溯有意义同时成立时，才允许 `H5I_RECOMMENDATION=KEEP_PILOT`。

### 20.4 使用边界与后续扩展纪律
- H5.i 结论定位为“协议一致性 PoC 证据增强项”，不替代 `H5.h` 测试代码审查闸门，也不单独触发 `H6`/`G1` 解锁。
- 当前模型为有界探索（`max_depth=9`）；若后续用于更高强度门禁，必须先扩展状态空间深度与故障注入维度，再更新放行阈值。

## 21. H5.h 测试放行契约（来自 2026-03-06 21:45 CST 验收）

### 21.1 H6 前置质量闸门（硬约束）
- `H5.h` 完成后若结论为 `H5H_RECOMMENDATION=BLOCK_H6`，则禁止进入 `H6.a/H6.b`，必须先完成修复分支并复验通过。
- 当前固定阻塞项（P0）：
  - `tests/scripts/test_recovery_auto.sh`：recover 成功后不得只校验“对象存在”，必须补齐“对象内容一致性”断言（至少长度 + 摘要/字节一致性）。
  - `tests/scripts/test_backpressure_guard.sh`：release/timeout 判定必须与本次写请求上下文绑定（`RUN_ID + WRITE_TARGET + request_tag`），禁止无关日志事件触发通过。

### 21.2 降低误判的最小加强项（P1 入口）
- 在进入 `H6` 前，至少落地 1 项 P1 修复，优先：
  - `tests/scripts/test_read_miss_rollback_stress.sh` 增加 per-round marker 机审（`__FIRST_READ_FAILED=1`、`__CMP_OK=1`、PASS marker）后再计入 `PASS_COUNT`。
- 该约束用于降低“单轮脚本误返回 0 导致压测聚合假绿”的假阴性风险。

### 21.3 调度落地规则
- Supervisor 在 `PLAN.md` 中将修复分支显式建树（`H5.j/H5.k/H5.l`），并将 `H6` 阻塞原因从“未 review”切换为“P0/P1 修复未完成”。
- Validator 对 `H6` 放行审查时，需明确复核上述契约是否闭环，不允许仅以“语法通过 + RC=0”替代质量闸门。

## 22. H5.k 背压断言上下文绑定契约（来自 2026-03-06 22:41 CST 验收）

### 22.1 判定绑定规则（硬约束）
- `tests/scripts/test_backpressure_guard.sh` 中的 `release/timeout` 判定必须绑定本次写请求上下文三元组：
  - `RUN_ID`
  - `WRITE_TARGET`
  - `request_tag`
- 判定输入必须先经过三元组过滤，仅允许基于“本次请求命中的上下文行”做结论；禁止直接对全量日志做宽松 grep 判定。

### 22.2 机审标记与失败语义
- 成功路径必须输出上下文绑定断言通过标记：
  - `__BP_CONTEXT_ASSERT_RESULT=上下文强绑定断言通过`
  - `__BP_CONTEXT_ASSERT_PASS=1`
- 失败路径必须输出失败标记并 `exit 1`：
  - `__BP_CONTEXT_ASSERT_RESULT=上下文强绑定断言失败`
  - `__BP_CONTEXT_ASSERT_FAIL=1`

### 22.3 对 H6 放行审查的约束
- `H6` 前置审查中，Validator 必须复核“命中三元组上下文 + `event=release|timeout` + 上下文断言 PASS”三联证据，不能仅以脚本 `RC=0` 作为放行条件。
- 若执行面存在 `/dev/shm` 权限限制导致假阴性，须先切换到可访问 `/dev/shm` 的执行面再做契约判定。

## 23. H5.l 压测逐轮 marker 闭环契约（来自 2026-03-06 23:25 CST 验收）

### 23.1 PASS 计数硬约束
- `tests/scripts/test_read_miss_rollback_stress.sh` 的单轮 `PASS` 计数必须满足“返回码与 marker 同轮闭环”：
  - `rc=0`
  - `__FIRST_READ_FAILED=1`
  - `__GREP_OK=1`
  - `__CMP_OK=1`
  - PASS 文案命中（兼容 canonical/legacy）
- 任一条件缺失时，该轮必须判定为失败且不可计入聚合 `PASS`。

### 23.2 逐轮机审输出契约
- 每轮必须输出最小机审字段：
  - `__STRESS_ROUND_<N>_RC`
  - `__STRESS_ROUND_<N>_FIRST_READ_FAILED`
  - `__STRESS_ROUND_<N>_GREP_OK`
  - `__STRESS_ROUND_<N>_CMP_OK`
  - `__STRESS_ROUND_<N>_PASS_MARKER_OK`
  - `__STRESS_ROUND_<N>_MARKER_OK`
  - `__STRESS_ROUND_<N>_RESULT`
- 聚合结果必须与逐轮字段一致（`__STRESS_PASS/__STRESS_FAIL/__STRESS_SKIP` 可由逐轮可复算）。

### 23.3 文案兼容与后续收敛
- 当前允许 PASS 文案双分支兼容（canonical/legacy）以避免脚本因日志文案迁移产生误判。
- 后续若 single-run 脚本统一 canonical 文案，可删除 legacy fallback，但必须同步更新 `H6` 审查口径与回归脚本证据规则。

## 24. FileRegistry 容量触顶与 `EMFILE` 语义契约（来自 2026-03-07 18:09 CST Validator 补充）

### 24.1 故障链路定义（固定口径）
- 当前实现中 `TACHYON_MAX_FILES=1024`（`tachyon.env`）是 FileRegistry 容量上限；触顶后新文件注册会失败（`file_free_head == NULL_OFFSET`）。
- Shim 在 create/write 路径会将该类注册失败映射为 `EMFILE`，外显日志通常为 `Too many open files`。
- Worker 启动阶段会执行 S3 对象到 FileRegistry 的批量同步；当同步后接近或达到上限时，新文件名写入会快速触发上述失败链路。

### 24.2 触发条件判定（与时长解耦）
- 该问题本质是容量阈值触发，不是“长任务专属问题”。
- 触发近似条件：
  - `已同步对象数 + 本轮新增唯一文件名数 >= TACHYON_MAX_FILES`。
- 因此长窗审计仅提高触发概率；短窗也可能在“启动即接近上限”时立即触发。

### 24.3 诊断与调度约束
- 在 `H6` 稳定性审计中，出现 `Too many open files` 时必须先判定是否为 FileRegistry 触顶，不得直接等价为 OS 级 FD 泄漏。
- 受控诊断最小证据集：
  - 每条命令前的 FD 快照；
  - `read_miss_stress` 首错误栈；
  - worker 日志中的 `Synced <N> files from S3` 与失败时刻对齐证据。
- 若容量触顶证据成立，应优先回写 `KEEP_BLOCKED` 并下发容量/生命周期根因任务；禁止直接推进 `H6.b.1.b` 1 小时等价审计盲重跑。

## 25. Preload Budget 下对象可见性修复契约（来自 H6.b.1.b.2 同轮修复）

### 25.1 问题定义（固定口径）
- 当 Worker 启动阶段命中 metadata preload budget 时，部分已存在于 S3 的对象不会进入 SHM 元数据表。
- 若后续读路径仅依赖已注册元数据，用户会看到“对象在 S3 存在，但 Tachyon 读返回 `ENOENT`”的功能性回退。

### 25.2 读路径懒注册协议
- `shim` 在只读打开路径 `find` 未命中时，允许执行 `create_or_get` 创建占位元数据，并将 `file_size` 标记为 `UNKNOWN_SENTINEL`。
- `worker::handle_read_miss` 识别 `UNKNOWN_SENTINEL` 后必须先 `HeadObject` 获取真实 `ContentLength`，再执行 `GetObject` 读取并回填 `meta->file_size`。
- 对空对象（`ContentLength=0`）可直接置 `READY + data_len=0`，但仍需完成元数据状态回填，避免后续路径重复误判。

### 25.3 调用语义约束
- `shim_fread` 在 `UNKNOWN_SENTINEL` 状态下不得提前按“已知 file_size”做 EOF 截断；需等待首轮 read-miss 回填真实大小后再按边界读取。
- `access/stat/fseek(SEEK_END)` 对未知大小占位元数据必须执行保护分支，禁止泄露错误大小语义或产生伪成功。

### 25.4 审计与放行规则
- 命中 preload budget 时，回归必须验证“pre-existing key 可读 + 可被 recover list 观察到”（不再接受 `ENOENT`）。
- 该修复属于可见性与读路径语义修复，不直接构成 `H6.b.2` 或 `UNLOCK_G1` 的放行依据。

## 26. 只读懒注册存在性约束契约（来自 H6.b.1.b.4 Validator 驳回）

### 26.1 问题定义（固定口径）
- `find_or_register_readonly_meta` 若在 `find` 未命中后无条件 `create_or_get`，会让真实缺失对象被注册为 `UNKNOWN_SENTINEL`。
- 当 `access/stat/open(readonly)` 共用该路径时，会出现“`access/stat` 成功但 `read` 失败”的假阳性可见性。

### 26.2 协议约束（硬约束）
- UNKNOWN sentinel 只允许在“存在性受控”前提下创建，至少满足以下之一：
  - 命中 preload 索引/预算内对象集合；
  - 远端存在性探测成功（例如 HEAD 成功）。
- 对真实缺失对象，`access/stat/open(readonly)` 必须保持 `ENOENT`，不得通过懒注册兜底。

### 26.3 调用路径一致性规则
- `access/stat/open(readonly)` 必须共享同一存在性判定结果，禁止出现单 API 特判导致的语义分叉。
- `read_miss` 仅负责“已确认存在对象”的大小回填与内容拉取，不承担“对象是否存在”的默认放行职责。

### 26.4 测试与放行约束
- 可见性回归必须同时包含：
  - 正例：preload budget 命中对象的 `access/stat/open/read` 一致性；
  - 负例：随机缺失 key 的 `access/stat/open/read` 一致性（预期统一 `ENOENT`/失败）。
- 若负例出现“可见但不可读”，一票否决当前轮放行，不得进入 `H6.b.1.b` 长窗审计。

## 27. H6 测试治理补证契约（来自 H6.b.1.b.5.a 验收回流）

### 27.1 门禁阈值优先级（固定口径）
- 当 `mode_matrix` 阈值与分层门禁阈值冲突时，统一以分层门禁阈值为准：`GLOBAL_PRIORITY=gate_policy_threshold_over_mode_matrix`。
- repeat 规则固定：
  - `PR` 层 benchmark smoke 允许 `repeat=1`；
  - `预合并/长窗/发布` 层 benchmark 必须 `repeat>=3`，并输出 `median+p95+p99`。

### 27.2 环境阻塞语义（固定口径）
- preflight 缺失关键依赖（凭证/二进制/硬件指纹/必要目录）时必须返回 `RC77`，并统一映射为 `BLOCKED_ENV`。
- `BLOCKED_ENV` 不计入 Worker 实现失败，但禁止将该轮结果标记为功能放行。

### 27.3 证据可审计性（固定口径）
- `TASK.md` 作为唯一总线，凡涉及“仅追加”约束的任务，必须提交 `pre/post` 快照与显式 diff 证据；仅口头声明“append-only”不构成可审计结论。
- 长窗摘要文档（如 `docs/review/H6B_LONG_WINDOW.md`）中的量化值必须与当轮 `inventory/decision` 同源回填，禁止保留历史值导致口径漂移。

### 27.4 放行前置条件
- `H6.b.1.b.5.a` 类规划节点即使核心产物齐全，若缺失独立复现实证或可审计补证链，仍应维持阻塞并拆分补证子任务后再放行到实施节点。

## 28. H6.b.2 长窗审计模型与产物生命周期契约（来自 2026-03-08 10h 失败复盘）

### 28.1 长窗模型定义（固定口径）
- `run_h6b2_10h_window.sh` 当前形态是“短测矩阵循环执行”（`read_miss/recovery_auto/backpressure/crc32`），并非“单 worker + 单 SHM + 全程不重置”的单次持续运行模型。
- 因此，`H6.b.2` 结论必须明确标注“本次是循环短测长窗”还是“单实例不重置长稳”；两种模型结果不得互相替代。

### 28.2 内容一致性校验与产物策略解耦（硬约束）
- `test_recovery_auto.sh` 的“长度 + 哈希”内容一致性校验是必要门禁，不允许删除。
- 但 `EXPECTED_SOURCE_FILE` 与 `RECOVERED_OBJECT_FILE` 在每轮长期滞留于 `/tmp` 并非必要条件；必须提供可配置的即时清理策略（默认清理，失败场景可保留）。
- 长窗任务的证据保留应遵循“保留日志与结构化决策，回收可重建的大体积中间文件”的原则。

### 28.3 环境容量防线（ENOSPC 语义）
- 当长窗执行命中 `No space left on device (ENOSPC)` 时，必须按 `BLOCKED_ENV` 处理，不得标记为功能通过。
- 长窗脚本应具备最小容量哨兵：在轮次边界记录 `/tmp` 使用率与关键目录体积（如 `/tmp/tachyon_recovery_auto`），并在接近阈值时提前告警或触发受控清理。

### 28.4 验收解释规则
- “在容量耗尽前连续多轮 PASS”（如 round 1~236）仅能证明该窗口内短测矩阵稳定，不能外推为“10 小时长窗已通过”。
- `H6.b.2` 放行必须基于“目标时长达成 + 终态轮成功 + 无容量阻塞”三条件同时成立。

## 29. H6.b.2 修正后长窗合同（长尾主目标优先）

### 29.1 目标与唯一结论
- `H6.b.2` 的首要目标是验证“单会话长稳下的长尾延迟收敛”，不是堆叠短测轮次。
- 解锁结论仅允许由终局稳态窗口产生：`UNLOCK_G1 | KEEP_BLOCKED | BLOCKED_ENV`。
- 故障注入窗口用于验证 fail-fast 与恢复可控，不参与 `UNLOCK_G1` 判定。

### 29.2 三层执行模型（固定分账）
- `H6.b.2.pre`（并行短窗）：并行 lanes 快速筛错 + 参数敏感性分析，仅决定“是否进入终局稳态 10h”。
- `H6.b.2.b`（终局稳态 10h）：单 worker + 单 SHM + 全程不重置；用于长尾延迟与稳态波动主判定。
- `H6.b.2.c`（故障注入扩展）：在稳态口径之外独立运行，输出恢复/负例路径证据。

### 29.3 终局稳态 10h 的操作阶段（建议口径）
- `00:00-02:00`：大文件顺序写读（顺序写 + 回读长度/hash 校验）。
- `02:00-04:00`：小粒度随机写 + seek（`64KiB` 粒度随机读写与 seek）。
- `04:00-08:00`：混合负载稳态（并发读写持续运行，观察分位与波动是否漂移）。
- `08:00-10:00`：扰动收敛回稳（降低突发，验证指标是否回落到稳态带内）。

### 29.4 长尾延迟观测映射（必须可机审）
- 长尾核心观测区间：`02:00-08:00`（随机 + 混合稳态）为主，`08:00-10:00` 用于回稳验证。
- 必采指标：吞吐、`p50/p95/p99`、波动率、`timeout_rate`、`retry_success_rate`。
- 资源与环境 marker：`/tmp` 使用率、关键目录体积、`/dev/shm` 状态。

### 29.5 硬规则与阻塞语义
- 命中 `ENOSPC` 必须归类 `BLOCKED_ENV`，不得拼接“已通过轮次”伪结论。
- 终局 10h 禁止“循环短测替代结论”；短窗结论不允许外推为解锁结论。
- 稳态窗口中功能断言必须保持“语义一致 + 内容一致性”，不得降级为仅 `RC/PASS`。

## 30. H6.b.2 执行总计划（人类确认版）

### 30.1 `H6.b.1.b.5.e`（先修工程阻塞）
- 修改 `tests/scripts/run_h6b2_10h_window.sh`：加入 `H6B2_EXEC_MODEL=short_matrix_loop|single_session_soak`，并把短测与单会话路径硬分离。
- 修改 `tests/scripts/run_h6b2_10h_supervised.sh`：终局模式禁止 segment 重启；segment 仅用于 precheck。
- 修改 `tests/scripts/test_recovery_auto.sh`：本地大文件默认清理，保留显式开关。
- 增加 `ENOSPC -> BLOCKED_ENV` 强制分流与 `/tmp` 容量 marker。
- 输出 smoke 证据：`short_loop(900s)`、`single_session(600s)`、`recovery_auto x2`。

### 30.2 `H6.b.2.pre`（并行短窗预检，提速）
- `4 lanes x 45~90min` 并行。
- 覆盖敏感性参数：锁超时/租约、背压水位、重试参数。
- 仅给“是否进入终局 10h”结论，不给 `UNLOCK_G1`。

### 30.3 `H6.b.2.b`（终局稳态 10h，唯一解锁依据）
- 用 `p95/p99/波动率/timeout_rate/retry_success_rate` 做判定。

### 30.4 `H6.b.2.c`（故障注入窗口，独立结论）
- 不参与 `UNLOCK_G1` 判定。

### 30.5 决策收口
- 最终结论只允许 `UNLOCK_G1 | KEEP_BLOCKED | BLOCKED_ENV`。
- 任一 `ENOSPC` 直接 `BLOCKED_ENV`。
- 所有结论必须附机审文件与可复算指标。

## 31. H6.b.1.b.5.e 执行模型与容量防线落地契约（来自 2026-03-08 17:49 CST 验收）

### 31.1 双执行模型分流（硬约束）
- `H6B2_EXEC_MODEL=short_matrix_loop|single_session_soak` 必须显式分流，不得混淆语义。
- `short_matrix_loop` 仅用于 preflight/precheck，必须输出“串行 case 执行”标记，禁止作为终局通过结论依据。
- `single_session_soak` 必须保持“单 worker + 单 SHM + 全程不重置”，且禁止用 case `for` 循环拼接替代单会话结论。

### 31.2 本地产物生命周期策略（硬约束）
- `test_recovery_auto.sh` 必须保留“长度 + hash”内容一致性断言，不得降级为仅存在性检查。
- `EXPECTED_SOURCE_FILE` 与 `RECOVERED_OBJECT_FILE` 默认回收开启；仅在显式调试开关下允许保留，并输出保留原因 marker。
- 连续复验需证明关键目录无线性膨胀，否则不得放行至长窗节点。

### 31.3 容量与环境分流语义（硬约束）
- `/tmp` 与关键目录体积必须在轮次内持续输出 marker；容量风险要先验后清并形成前后对比证据。
- 命中 `ENOSPC` 一律归类 `BLOCKED_ENV`，禁止记为功能失败或“已通过但环境问题可忽略”。
- 当对象桶可达且环境已洁净时允许 `cleanup_skipped`，但跳过必须显式落盘并可机审复算。

## 32. FSYNC ACK 串行化与锁竞争收敛契约（来自 2026-03-08 23:34 CST Worker 报告）

### 32.1 单文件 FSYNC ACK 串行化（硬约束）
- 同一 `meta_offset` 上不允许并行存在多个 in-flight FSYNC 请求。
- Shim 侧入队协议收敛为“单文件单 in-flight + ACK 完成后再放行下一请求”，避免 `sync_ack_errno` 串扰（smear）。
- 推荐实现形态（已落地）：`shim_has_fsync_inflight()`、`shim_wait_no_fsync_inflight()`、`shim_queue_fsync_request_serialized()`。

### 32.2 读锁作用域收缩（避免写锁饥饿）
- `shim_fread` 与只读探测路径在 `trigger_read_miss_and_wait` 前必须释放 `PerFileReadGuard`。
- read-miss 完成后再重入读锁执行数据拷贝，禁止“持读锁等待远端/异步事件”导致 `FILE_CLOSE precheck` 写锁持续超时。

### 32.3 FILE_CLOSE 回收的 pinned-page 防护
- `FILE_CLOSE` reclaim 前必须检查文件是否仍有 pinned 页；若存在 pinned 页，当前轮应跳过回收而非强行 `deallocate`。
- 该防护用于阻断 `deallocate on pinned page` 崩溃路径，保持 fail-fast 同时避免错误回收。

### 32.4 最小回归基线（H6.b.2 前固定）
- 模型测试 `test_fsync_ack_serialization` 必须稳定通过，且需覆盖“旧模型可复现串扰 / 新模型消除串扰”双断言。
- 10h 相关短窗/长窗观测中，`file_close_precheck` 不得再出现连续 `wait_ms=500/2000 + timeout=1` 模式；若复现，直接回退到 `KEEP_BLOCKED`。

## 33. H6.b.2 单会话观测链路与非零样本门禁契约（来自 2026-03-09 10h 复盘）

### 33.1 现象与结论边界
- `single_session_soak` 已完成单次连续 `36008s` 且 `FAIL_ROUNDS=0`，但最终 `decision.out` 同时出现：
  - `H6B2_LOCK_WAIT_SAMPLE_COUNT=0`
  - `H6B2_BENCH_SAMPLE_COUNT=0`
  - `H6B2_LOCK_WAIT_P50/P95/P99/P999=NA`
- 该结果只可证明“执行稳定性”，不能证明“长尾延迟与吞吐分布”。

### 33.2 根因归因（固定口径）
- 单会话健康检查路径若将 `tachyon_recover stats` 输出吸收到 `/dev/null`，`round_*_single_session_health.log` 将缺少可解析业务字段。
- `collect_wait_samples` 仅从 `recover_stats/case_logs` 抽取 `wait_ms=`；当数据源无该字段时样本恒为 0。
- `collect_round_lock_health` 依赖 `obs_v1` 文本；若日志无 `obs_v1`，`lock_obs_count` 恒为 0。
- benchmark 汇总依赖日志中的 `bench_*` 文本；若未产出字段，`bench_sample_count` 与吞吐/IOPS 汇总均为 0。

### 33.3 实施约束（H6.b.2 后续轮次强制）
- `single_session_soak` 必须保留可解析统计原文（禁止关键路径 `/dev/null` 吸收）。
- 统计采集链路需显式输出 `source=<...>` 与 `sample_count=<...>`，确保样本来源可追溯。
- 采集不到样本时必须走“阻塞分流”，不得以默认值填充后继续给出通过结论。

### 33.4 决策硬门禁（机审规则）
- 在 `H6.b.2` 相关 `decision.out` 中，若 `lock_wait_sample_count=0` 或 `bench_sample_count=0`，推荐值必须为 `KEEP_BLOCKED`（或等价阻塞枚举）。
- `UNLOCK_G1` 的前置条件必须包含“锁样本非零 + benchmark 样本非零 + 长窗完成”三者同时满足。

## 34. H6.b.2.1 单会话补证与 canonical 证据刷新契约（来自 2026-03-09 验收）

### 34.1 单会话 benchmark 补样约束
- `single_session_soak` 仅跑健康检查不足以自然产出 `bench_read_mbps/bench_write_mbps/read_iops/write_iops`；若要形成 benchmark 样本，必须追加真实 workload 子步骤并将结果落盘为可机审日志。
- benchmark 汇总的固定口径仍是“保留既有上游键名，不改 recommendation 消费接口”；新增补样步骤只能补足样本来源，不能改写历史键语义。

### 34.2 lock_wait 采样 fallback 约束
- `collect_wait_samples` 的主顺序保持 `recover_stats -> case_logs` 不变；仅当样本仍为 0 时，才允许启用 `single_session_worker.log` 的单会话 fallback。
- fallback 命中后必须显式标记 `source=single_session_worker_log`，并保持增量扫描语义，避免同一轮日志被重复计数。

### 34.3 canonical 证据回刷约束
- `H6.b.2.1` 的最终放行依据不是“任一临时 smoke 前缀成功”，而是 canonical 文件组已与最新补丁结果对齐：
  - `/tmp/h6b21_smoke_single.out`
  - `/tmp/h6b21_smoke_single_decision.out`
  - `/tmp/h6b21_smoke_single_status.out`
  - `/tmp/h6b21_machine_assert.out`
  - `/tmp/h6b21_decision.out`
  - `/tmp/h6b21_schema_check.out`
- 当有效补证结果落在非 canonical 前缀时，必须先执行原子回刷，再申请 Supervisor 放行；禁止直接以“旁路 smoke 成功”替代 canonical 决策链。
- 若补证轮次缺失 `/tmp/..._status.out`，允许从 `H6B2_RUN_ID` 对应 run 目录回退读取 `status.env`，但最终 canonical 输出口径必须保持不变。

### 34.4 验证环境语义
- 共享内存相关短窗在沙箱内可能出现 `shm_open failed: Permission denied`；该现象应优先归因为验证环境限制，而不是脚本功能回退。
- 涉及 `/dev/shm` 或真实 `shm_open` 的最终复验，必须保留“提权真实环境复跑 + `BLOCKED_ENV` 分流”纪律，避免把环境限制误记为实现失败。

## 35. H6.b.2 预检草案融合契约（来自 `/tmp/h6b2_prep_20260308_192329_2646051` 评审）

### 35.1 `H6.b.2.pre` 可直接吸收的执行约束
- 并行预检默认口径固定为 `4 lanes x 3600s`；若本轮采用异构时长，必须输出 `/tmp/h6b2pre_lane_plan.csv`，并以其作为唯一时长事实源。
- `H6.b.2.pre` preflight 除共享内存与 `/tmp` 探针外，必须补齐对象存储可达性与脚本可执行性检查，避免“运行面先天缺损却进入功能判定”。
- 每个 lane 的证据最小集合固定为四件套：`window.out`、`decision.out`、`metrics.out`、`status.out`；矩阵汇总不得只保留单一 summary，而丢失 lane 级原始证据。
- `decision_keys.allowlist` 应与 `schema_check` 同轮生成，供 Validator 快速执行“多余键/漏键/重复键”核对。

### 35.2 `H6.b.2.pre` 未直接采纳的草案项（避免 schema 漂移）
- 草案建议的 18 键 `H6B2PRE_*` 决策文件未直接落地；当前仓库继续采用“`decision.out` 固定 10 键 + `machine_assert/lane_matrix/allowlist` 承载扩展观测”的模式。
- 草案建议的 `READY_FOR_H6B2B` 也未直接采纳；因为 `H6.b.2.a` 仍是 `pre` 与 `b` 之间的独立切换节点，`pre` 的最高正向结论只能是 `READY_FOR_H6B2_A`。

### 35.3 `H6.b.2.b` 判定模板吸收口径
- 终局 `36000s` 稳态窗口的判定优先级固定为：`BLOCKED_ENV > KEEP_BLOCKED > UNLOCK_G1`，禁止在多条件并发命中时按实现偶然顺序落结论。
- `H6.b.2.b` 的 `decision.out` 必须回填：
  - `THRESHOLD_PROFILE_ID`
  - `THRESHOLD_DIFF_NOTE`
- 推荐阈值配置名固定引用 `DESIGN.md` 第 `11.1` 节，默认 profile 可记为 `H0_SLO_V1`；若本轮阈值与 `11.1` 不同，必须在 `THRESHOLD_DIFF_NOTE` 中写明偏离原因。
- `吞吐` 与 `p50` 属“必采非门禁指标”：必须记录并用于趋势解释，但不得单独触发 `KEEP_BLOCKED`。

### 35.4 `BLOCKED_ENV` 回流契约
- 若 `H6.b.2.pre` 或 `H6.b.2.b` 命中 `ENOSPC`、`RC77`、`SHM_RW_PROBE_OK=0`、`S3_REACHABLE=0` 或 `TMP_BUDGET_OK=0`，该轮应直接归类 `BLOCKED_ENV`，不得伪装为功能失败。
- 环境阻塞后的下一轮应优先下发“环境解阻最小任务”，且默认禁止修改 `src/**`；只有环境问题排净后，才允许返回功能性长窗审计主线。

## 36. H6.b.2.pre retry 语义与 BACKGROUND 上传边界（来自 2026-03-09 Worker 报告，Supervisor 人工验收）

### 36.1 `retry_sensitivity` 仅验证 runtime surface，不承担故障注入语义
- 在 `H6.b.2.pre` 的 `single_session_soak` 语义下，`retry_sensitivity` 的目标不是触发真实 `recover-orphans` commit-retry 行为，而是验证 retry 参数是否已通过运行时表面正确接线。
- 正向证据口径固定为：从 `round_*_single_session_health.log` 中解析 `[Recover][CommitRetry]` runtime marker，并验证 `source=env`、`retry_max=<注入值>`、`backoff_base_ms=<注入值>` 与 lane 注入值一致。
- 若上述 marker 与参数一致，则 `retry_sensitivity` 可在 `H6.b.2.pre` 记为通过；不得因为该 lane 未执行故障注入而记为 `UNSUPPORTED_KNOB`。
- 真正的 commit-retry 行为性验证（包括失败注入、重试成功率、回退语义）统一后移到 `H6.b.2.c`，避免把 preflight 与 chaos/fault-injection 混为一谈。

### 36.2 `BACKGROUND` 上传不得与前台写路径竞争同一把写锁
- `WRITE_PAGE` 触发的 `BACKGROUND` 路径可以负责调度/聚合/标记待上传工作，但不应在普通后台回调里直接进入 `upload_file_to_s3()` 的实际 MPU 上传流程。
- 原因：若 `BACKGROUND` 上传与前台 shim `write()` 竞争同一把 per-file write lock，前台 `250ms` 超时会先于后台 `500ms` 锁等待失败，从而把后台 flush 干扰放大为用户态 `benchmark: Connection timed out`。
- 与写路径竞争隔离后的固定口径是：真实上传收敛到显式同步屏障（`FSYNC`、`FILE_CLOSE`、`EMERGENCY_FLUSH`），普通 `WRITE_PAGE` 背景路径只保留“可延后”的预处理职责。
- 本条来自 `a6de142` / `3b56a70` 相关诊断与回归证据；由于该轮未经过独立 Validator，后续长窗前仍需至少一次针对性抽查，但架构边界本身已可作为后续实现与审查的固定口径。

## 37. H6.b.2 长窗调度与缩时策略（来自 2026-03-09 计划重排）

### 37.1 `H6.b.2` 仍是稳定性门禁，不等于完整论文实验体系
- `H6.b.2` 的职责是给出稳定性门禁结论，而不是一次性承载 `G2`、`W2/W3/W4`、系统层采样、自动出图等全部实验产品化建设。
- 实验体系建设应主要下沉到 `H6.c` / `J3`，避免把“能否解锁主线”与“论文实验是否齐套”绑死在同一个长任务上。

### 37.2 执行顺序调整为 `a -> c -> b -> d`
- `H6.b.2.a`：锁死终局执行模型，确保终局入口只能走 `single_session_soak`。
- `H6.b.2.c`：前置短任务 fault-injection / error-propagation gate，用于在投入 10h 前先筛掉明显错误路径。
- `H6.b.2.b`：最终调度的单次连续 `36000s` 长窗，仍是唯一 `UNLOCK_G1` 依据。
- `H6.b.2.d`：统一封板，只允许 `UNLOCK_G1 | KEEP_BLOCKED | BLOCKED_ENV` 三分流。

### 37.3 可以缩短“等待无效长测”的时间，但不能缩短“解锁证据等级”
- 已通过的 `H6.b.2.pre`、当前 `H6.b.2.a`、以及前置的 `H6.b.2.c` 都可作为 admission gate，帮助减少无效 10h 开跑次数。
- 这些短任务最多只能产出“可以进入终局长窗”或“继续阻塞/环境阻塞”的结论，不能直接替代 `H6.b.2.b` 的解锁证据。
- 若确需更短的论文级长期稳定性实验（如 24–48h），应后置到 `J2/J3`，而不是反向替换当前 10h 门禁。

### 37.4 `H6.b.2.b` 的 fail-fast 早停原则
- 若运行中已命中明确 `BLOCKED_ENV`、内容一致性硬失败、样本硬门禁失败或其它一票否决条件，允许尽早停止该轮长窗，以节省排班成本。
- 早停只用于“尽快确认失败/阻塞”，不能用于“提前宣布通过”。
- 只有未命中早停条件且完整跑完 `36000s` 的终局单会话窗口，才能作为 `UNLOCK_G1` 候选证据。

## 38. H6.b.2.a 终局执行模型 guard 契约（来自 2026-03-09 验收）

### 38.1 `terminal_long_window` 与 `single_session_soak` 绑定
- 当 `H6B2_RUN_PURPOSE=terminal_long_window` 时，终局长窗入口必须默认并锁定为 `single_session_soak`。
- `short_matrix_loop` 只允许出现在 `preflight_precheck`；若试图以该模型进入终局长窗，脚本必须输出 `__H6B2_MODEL_GUARD_REJECT=1` 并以非零返回快速拒绝。
- `H6.b.2.a` 的放行语义仅是“模型 guard 与文档口径已收敛”，最多得出 `READY_FOR_H6B2_B`，不得等价为 `UNLOCK_G1`。

### 38.2 supervised 包装器的职责边界
- `tests/scripts/run_h6b2_10h_supervised.sh` 仅用于 `preflight_precheck + short_matrix_loop` 的受控短窗包装，不得承载终局长窗入口。
- 若通过 supervised 包装器尝试运行 `terminal_long_window` 或其它非 precheck 组合，脚本必须输出 `__H6B2_SUPERVISED_GUARD_REJECT=1` 并阻塞执行。
- 该边界用于防止 segment/restart 语义破坏 `single_session_soak` 的“单 worker + 单 SHM + 全程不重置”合同。

### 38.3 验证环境与结论分流
- `single_session_soak` 的正向 smoke 可能依赖可写 `/dev/shm` 的执行面；若沙箱内因权限不足失败而提权复跑通过，应归类为“验证环境约束”，不是 guard 契约失效。
- 后续 `H6.b.2.c` / `H6.b.2.b` 若再次复用该路径，应先确认 `/dev/shm`、对象存储与 `/tmp` 预算，再判断 `BLOCKED_ENV` 还是功能阻塞。


## 39. H6.b.2 长窗文件驱动观测与守护契约（来自 2026-03-09 调度调整）

### 39.1 启动即校验的 log sink 契约
- `H6.b.2.c` / `H6.b.2.b` 在真正启动 workload 前，必须先完成 log sink preflight：`stdout.log`、`stderr.log`、`trace.log`、`heartbeat.log`、`status.env`、`decision.partial.out` 的目标路径必须明确、可写、且不能指向 `/dev/null`。
- 若任一关键 sink 缺失、不可写、被吸收到 `/dev/null`，脚本应在启动前 fail-fast，并将该轮归类为“执行面/观测契约失败”，而不是等长窗结束后再发现“无结果可审”。
- `run_dir` 必须在启动初期就固定创建，后续所有产物只允许落在该目录或其明确子路径下，避免 agent/人工追踪时依赖会话记忆。

### 39.2 heartbeat 与状态文件的最小不变量
- 长窗运行期间必须周期性写入 `heartbeat.log` 或等价状态文件，建议粒度为 `30~60s` 一次。
- heartbeat 至少应包含：时间戳、运行阶段、主进程 PID、最近一次日志更新时间、关键日志字节数或增量、当前 `run_dir`。
- `status.env` / `decision.partial.out` 应采用“固定文件 + 原子覆盖/重命名”模式更新，确保普通 shell watchdog 与后续 Validator 能基于文件快照重建状态。

### 39.3 watchdog 必须是“普通进程 + 文件轮询”，不是“常驻大模型”
- 允许新增单一职责的 shell watchdog，持续轮询 `run_dir`、PID 存活、heartbeat 新鲜度、日志尺寸增长与关键产物存在性。
- watchdog 的职责是“发现并落盘告警”，不是解释问题；最小输出可以是 `watchdog.status` / `watchdog.alert.out` 一类固定文件。
- 该方案必须兼容 agent 退出后的无状态执行：即使没有任何对话存活，只要 watchdog 进程和产物目录还在，后续任一 agent 都能从文件恢复现场。

### 39.4 观测失败的结论上限
- `H6.b.2.b.0`、`H6.b.2.c` 这类前置护栏任务，最多只能产出 `READY_FOR_H6B2_C`、`READY_FOR_H6B2_B`、`KEEP_BLOCKED` 或 `BLOCKED_ENV` 一类 admission 结论，不得越级写成 `UNLOCK_G1`。
- 对于“输出被吸收到 `/dev/null`”“heartbeat 停滞”“日志不增长”等问题，应优先判定为执行面契约缺失/守护缺失，而不是功能层稳定通过。

## 40. H6.b.2.b.0 验收后固定合同（来自 2026-03-09 Worker/Validator 双验收）

### 40.1 最小产物集合与健康态 marker
- `H6.b.2.c` / `H6.b.2.b` 复用长窗入口时，启动阶段就必须在固定 `run_dir` 内创建至少 8 个关键产物：`stdout.log`、`stderr.log`、`trace.log`、`heartbeat.log`、`status.env`、`decision.out|decision.partial.out`、`watchdog.status.env`、`watchdog.log`。
- 正向 smoke 的最小健康判据已收敛为：`RUN_RC=0`、`ARTIFACT_READY=1`、`WATCHDOG_STATE_AT_SAMPLE=HEALTHY_RUNNING`；若三者不同时成立，不得视作“观测与守护护栏已通过”。

### 40.2 sink preflight 的 fail-fast 语义
- `/dev/null` 属于明确禁止的关键输出 sink；若长窗以 `>/dev/null 2>&1` 或等价方式吞掉关键日志，脚本必须在 workload 启动前直接失败。
- 当前验证口径已固定：当 stdout/stderr 被吸到 `/dev/null` 时，入口脚本应以 `RC=65` 拒绝执行，并在判据文件中留下 `SINK_PREFLIGHT_OK=0` 与具体原因。

### 40.3 环境阻塞与功能阻塞的分流口径
- `single_session_soak` 的正向 smoke 仍可能受 `/dev/shm` 权限约束影响；若沙箱内报 `shm_open failed: Permission denied`，但提权后同一 smoke `RC=0` 且健康 marker 成立，应将其归类为 `BLOCKED_ENV` 证据，而非脚本缺陷。
- 因此，`H6.b.2.c` / `H6.b.2.b` 后续若沿用该入口，必须先检查 `/dev/shm` 可写性、对象存储可达性与 `/tmp` 预算，再决定是否继续诊断功能层失败。

## 41. H6.b.2.c `kill worker` 故障注入合同（来自 2026-03-09 Worker/Validator 双验收）

### 41.1 注入时机必须晚于健康态建立
- `kill worker` 不能发生在启动前伪失败阶段；注入器只能在 `heartbeat.log` 已建立、watchdog 已进入 `HEALTHY_*`、且 `status.env` 已出现 `LAST_EVENT=...single_session:done:ok=1` 后才允许执行。
- `worker.pid` 是注入目标的唯一文件锚点；所有 fault-injection 行为都应围绕该 PID 进行，而不是依赖临时 `pgrep` 或对话态记忆。

### 41.2 固定证据链必须可由文件快照复盘
- runner 必须同时回填 `worker.pid`、`fault_injection.status.env`、`WORKER_EXIT_REASON`，使后续审查者能够从文件系统直接判断“是否已注入、注入对象是谁、退出原因是什么”。
- watchdog 必须对“runner 仍在，但 worker 已消失且故障注入已 arm/命中”的场景输出明确告警；当前固定告警语义为 `ALERT_WORKER_EXIT`，并在 `watchdog.status.env` / `watchdog.log` 中留下 `fault_injected_worker_exit:<pid>` 一类 marker。
- 最小正反对照已收敛为：baseline 路径保持 `HEALTHY_IDLE`，`kill worker` 路径转入 `ALERT_WORKER_EXIT`；若两者无法区分，则故障注入 gate 不得放行。

### 41.3 结论上限与环境分流口径
- `H6.b.2.c` 的合法结论词表只允许 `READY_FOR_H6B2_B`、`KEEP_BLOCKED`、`BLOCKED_ENV`；该任务永远不能越级产出 `UNLOCK_G1`。
- 若沙箱内仍因 `/dev/shm` / 共享内存权限导致 `single_session_soak` 伪失败，而提权同参复跑通过，则应继续归类为执行面 `BLOCKED_ENV`，不是 fault-injection 契约缺陷。
- 因此，`H6.b.2.b` 复用该入口前，应先确认 `/dev/shm` 可写性、对象存储可达性和 `/tmp` 预算，再解释功能层结果。
