# DESIGN

更新时间: 2026-02-28 18:13 CST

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
