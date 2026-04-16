# F2 写路径时序图

```mermaid
sequenceDiagram
    participant App
    participant Shim as tachyon_shim
    participant Meta as FileMeta
    participant RB as SharedRingBuffer
    participant Worker as tachyon_worker

    App->>Shim: write()/fsync()/fclose()
    Shim->>Meta: locate or allocate pages
    Shim->>Meta: update write_epoch and file size
    Shim->>RB: push WRITE_PAGE / FSYNC / FILE_CLOSE
    Worker->>RB: pop event
    Worker->>Worker: stage extents and upload
    Worker->>Meta: advance sync_ack_seq / publish manifest
    Shim-->>App: return success or errno
```
