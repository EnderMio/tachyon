# DESIGN

更新时间: 2026-02-28 23:06 CST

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
