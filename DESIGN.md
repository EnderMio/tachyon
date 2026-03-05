# DESIGN

更新时间: 2026-03-05 16:04 CST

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
