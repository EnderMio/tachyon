# 确认边界推进图

```mermaid
sequenceDiagram
    participant App as 应用
    participant Shim as shim
    participant Meta as FileMeta
    participant Ring as 事件环
    participant Worker as worker

    App->>Shim: fsync()
    Shim->>Meta: sync_request_seq += 1
    Shim->>Ring: push(meta_offset, req_seq)
    Worker->>Ring: pop(FSYNC)
    Worker->>Worker: 完成当前阶段收敛
    Worker->>Meta: sync_ack_seq = req_seq
    Worker->>Meta: sync_ack_errno = 0
    Shim->>Meta: poll ack 序列
    Meta-->>Shim: ack_seq >= req_seq
    Shim-->>App: barrier 确认成立
```
