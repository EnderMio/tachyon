# Tachyon System Diagrams

## Scope
These diagrams describe the current architecture around `shim -> shared memory -> worker/recover -> S3`, derived from:
- `src/shim/shim.cpp`
- `src/core/layout.hpp`
- `src/core/file_registry.hpp`
- `src/core/allocator.hpp`
- `src/core/ring_buffer.hpp`
- `src/core/shm_manager.hpp`
- `src/worker/s3_worker.cpp`
- `src/tools/tachyon_recover.cpp`

---

## 1) Flowchart (Write/Read-Miss Main Path)

```mermaid
flowchart LR
    A[Legacy App / CFITSIO] -->|LD_PRELOAD POSIX I/O| B[Shim Layer]
    B -->|open/fwrite/fread/fsync| C[TachyonShimContext]

    C --> D[SharedMemoryManager]
    C --> E[FileRegistry]
    C --> F[PageAllocator]
    C --> G[PerFileRWLockTable]
    C --> H[SharedRingBuffer]

    E --> I[FileMeta[]]
    F --> J[Page[]]
    H -->|WRITE_PAGE/FSYNC/FILE_CLOSE/READ_MISS| K[S3 Worker]

    K -->|PutObject/GetObject/Multipart| L[(S3-compatible object store)]
    M[tachyon_recover] -->|stats/recover-orphans| D
    M -->|verify & recover| L

    B -->|non-intercept path| N[Host libc / OS]
```

---

## 2) Use Case Diagram (PlantUML)

```plantuml
@startuml
left to right direction
actor "Legacy App\n(CFITSIO)" as App
actor "Operator" as Ops
actor "CI/Review" as CI
actor "S3-compatible object store" as S3

rectangle "Tachyon" {
  usecase "Transparent POSIX\nI/O Interception" as UC1
  usecase "Buffered Write\n& Async Flush" as UC2
  usecase "Read-Miss Fetch\nfrom Object Storage" as UC3
  usecase "Recover Orphans\n& Consistency Check" as UC4
  usecase "Runtime Stats\n(obs_v1 markers)" as UC5
  usecase "Long-Window Regression\n(H6 scripts)" as UC6
}

App --> UC1
App --> UC2
App --> UC3
Ops --> UC4
Ops --> UC5
CI --> UC6

UC2 --> S3
UC3 --> S3
UC4 --> S3
@enduml
```

---

## 3) Class Diagram (PlantUML)

```plantuml
@startuml
skinparam classAttributeIconSize 0

class TachyonShimContext {
  +shm: SharedMemoryManager
  +registry: FileRegistry
  +allocator: PageAllocator
  +sb: SuperBlock*
  +ready: bool
}

class SharedMemoryManager {
  -name_: string
  -size_: size_t
  -fd_: int
  -base_ptr_: void*
  -is_creator_: bool
  +get_base(): void*
  +get_ptr(offset): void*
}

class FileRegistry {
  +find(filename): FileMeta*
  +create_or_get(filename): FileMeta*
  +release_file(meta)
}

class PageAllocator {
  +allocate(): uint32_t
  +deallocate(page_offset)
  +deallocate_chain(head_offset)
}

class PerFileRWLockTable {
  +try_acquire_read(...)
  +try_acquire_write(...)
  +is_enabled(): bool
}

class VirtualFDPool {
  +allocate(handle): int
  +get(fd): TachyonHandle*
  +remove(fd): TachyonHandle*
}

class TachyonHandle {
  +meta: FileMeta*
  +cursor: size_t
  +session_id: uint64_t
}

class SuperBlock {
  +state: SharedMemoryState
  +ring_buffer: SharedRingBuffer
  +allocator_lock: SpinLock
}

class FileMeta {
  +id: uint32_t
  +filename[256]
  +file_size: uint64_t
  +first_page_offset: uint32_t
  +last_page_offset: uint32_t
  +sync_request_seq/sync_ack_seq
  +file_crc32/file_crc32_state
}

class Page {
  +next_offset: uint32_t
  +data_offset: uint32_t
  +data_len: uint32_t
  +state: PageState
  +write_epoch/committed_epoch
}

class SharedRingBuffer {
  +push(type,arg1,arg2): bool
  +pop(out): bool
  +read_index/write_index
}

class BufferEvent {
  +type: EventType
  +arg1: uint32_t
  +arg2: uint32_t
}

class S3Worker
class TachyonRecover

TachyonShimContext *-- SharedMemoryManager
TachyonShimContext *-- FileRegistry
TachyonShimContext *-- PageAllocator
TachyonShimContext --> SuperBlock

FileRegistry --> SuperBlock
FileRegistry --> FileMeta
PageAllocator --> SuperBlock
PageAllocator --> Page
PerFileRWLockTable --> SuperBlock

VirtualFDPool o-- TachyonHandle
TachyonHandle --> FileMeta
SuperBlock *-- SharedRingBuffer
SharedRingBuffer *-- BufferEvent

S3Worker --> SharedRingBuffer
S3Worker --> FileMeta
S3Worker --> Page
S3Worker --> SuperBlock
TachyonRecover --> SuperBlock
@enduml
```

---

## 4) ER Diagram (Shared-Memory Metadata Model)

```mermaid
erDiagram
    SUPER_BLOCK ||--o{ FILE_META : manages
    SUPER_BLOCK ||--o{ PAGE : owns
    SUPER_BLOCK ||--o{ RING_EVENT : queues
    SUPER_BLOCK ||--o{ PER_FILE_RWLOCK : maps

    FILE_META ||--o{ PAGE : chains_via_offsets
    FILE_META ||--|| PER_FILE_RWLOCK : lock_slot

    SUPER_BLOCK {
      int magic
      int version
      int total_pages
      int used_pages
      int file_index_capacity
      int per_file_lock_area_capacity
      int state
      int backpressure_gate_state
    }

    FILE_META {
      int id
      string filename
      int file_size
      int first_page_offset
      int last_page_offset
      int sync_request_seq
      int sync_ack_seq
      int file_crc32
      int file_crc32_state
    }

    PAGE {
      int offset
      int next_offset
      int data_offset
      int data_len
      int state
      int write_epoch
      int committed_epoch
      int pin_count
      int file_offset
    }

    RING_EVENT {
      int slot
      int type
      int arg1
      int arg2
    }

    PER_FILE_RWLOCK {
      int slot
      int reader_count
      int writer_active
      int owner_session_id
      int lease_deadline_ns
      int lock_epoch
    }
```

---

## Notes
- This is an in-memory metadata ER model, not a relational DB schema.
- For release docs, keep one source of truth and regenerate images from these textual diagrams.
