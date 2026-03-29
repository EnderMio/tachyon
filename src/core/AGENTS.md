# src/core AGENTS

Scope: `src/core/**`

## OVERVIEW

`src/core` 承载共享内存 ABI、allocator 状态、ring buffer 协议、per-file lock 调优与 crash-recovery 原语。

## WHERE TO LOOK

| Task | Location | Notes |
| --- | --- | --- |
| ABI / global structs | `layout.hpp` | `SuperBlock`、`FileMeta`、`Page` |
| Allocator / offsets | `allocator.cpp`, `allocator.hpp` | 布局计算、free/dirty lists |
| Per-file lock semantics | `per_file_rwlock.hpp`, `per_file_lock_tuning.hpp` | timeout / lease / env override |
| Event queue | `ring_buffer.hpp` | shim -> worker 事件总线 |
| Recovery-only primitives | `spinlock.hpp`, `sync_barrier_recovery.hpp` | crash recovery 与 barrier sweep |

## CONVENTIONS

- 把 `layout.hpp` 当 ABI 文件看待。结构体字段、顺序、原子类型、offset 变更时，同轮审计 `allocator.cpp`、CRC helper、worker 启动恢复、recover 工具与 shim 调用侧。
- 保持 `lease_ns >= timeout_ns`。修改 `per_file_lock_tuning.hpp` 时同时更新默认值、env override 与日志口径。
- `SpinLock::force_unlock()`、ring-buffer re-init、stale barrier sweep、锁表强制重置只允许出现在启动或恢复路径，不进入 steady-state I/O。
- 新增共享状态或事件类型时，必须同步更新 producer 与 consumer。本目录里的 enum 变更不能只改一侧。
- 保持 fail-fast。共享内存布局损坏、非法配置或不满足 `static_assert` 时，不做静默兼容。

## ANTI-PATTERNS

- 不要在持有 `allocator_lock` 时等待 per-file lock，也不要把网络或其他阻塞操作塞进 allocator 临界区。
- 不要削弱 `Page`、`SuperBlock` 对齐与 `static_assert` 约束来“凑编译通过”。
- 不要绕开 `PerFileLockTuning` 或 `TachyonConfig` 自造临时 env 开关。
