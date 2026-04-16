# F1 系统总体架构图

```mermaid
flowchart LR
    App[Legacy App / CFITSIO / POSIX caller] -->|LD_PRELOAD| Shim[tachyon_shim]
    Shim -->|intercepted path| Shm[POSIX shared memory data plane]
    Shim -->|non-intercept path| Host[host libc / kernel VFS]
    Shm --> Worker[tachyon_worker]
    Worker --> S3[(S3-compatible object store)]
    Recover[tachyon_recover] --> Shm
    Recover --> S3
```
