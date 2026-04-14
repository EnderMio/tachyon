# Tachyon

![License](https://img.shields.io/badge/license-MIT-blue)
![Platform](https://img.shields.io/badge/platform-Linux-lightgrey)
![Standard](https://img.shields.io/badge/C%2B%2B-20-blue)

> **An LD_PRELOAD based RAMFS-to-S3 Shim for High-Performance Scientific Computing.**

Tachyon is a user-space storage gateway designed to accelerate legacy scientific applications, especially CFITSIO-based workloads, on cloud infrastructure. By intercepting POSIX I/O calls via `LD_PRELOAD`, it routes file operations into a paged memory pool and persists data to object storage in the background.

---

## Contributing

- Human contributor documentation starts in `CONTRIBUTING.md`.
- Repository-specific automation guidance lives in `AGENTS.md` and any deeper scoped `AGENTS.md` files.
- Documentation navigation starts in `docs/README.md`.
- Common developer entry points are `make build`, `make test`, `make hygiene`, and `make stats`.

## Key Features

- **Zero Code Modification**: Works with existing binaries by intercepting `open`, `write`, `read`, `lseek`, and `close`.
- **Low Latency I/O**:
  - Bypasses kernel VFS overhead for temporary storage.
  - Uses a page-based memory allocator to reduce fragmentation and `malloc` overhead.
- **Asynchronous Persistence**:
  - Decouples compute latency from object-store latency.
  - Uses an SPSC lock-free ring buffer to hand off persistence work to a background worker.
- **S3 Native**: Built-in support for AWS S3 and local path-style S3 backends through AWS SDK for C++.
- **Sparse File Support**: Handles large FITS files with non-contiguous writes through a virtual page table.

## Architecture

Tachyon sits between the application and the OS or network as a transparent shim.

```mermaid
graph TD
    UserApp["Legacy Application\n(e.g., CFITSIO)"] -->|LD_PRELOAD| Shim[Tachyon Shim Layer]

    subgraph "User Space (Tachyon)"
        Shim -->|Intercept| VFS["Virtual File System"]
        VFS -->|Map| PageTable["Page Table"]
        PageTable -->|Alloc| MemPool["Paged Memory Pool\n(4MB Pages)"]

        MemPool -->|Dirty Pages| RingBuffer["Lock-free Ring Buffer"]
        RingBuffer -->|Pop| Worker["Async S3 Worker"]
    end

    Worker -->|PutObject| S3["Object Storage\n(AWS S3 / Local S3-Compatible Backend)"]
```

## Build & Install

### Prerequisites

- Linux, kernel 4.x+
- CMake 3.15+
- GCC 9+ or Clang 10+
- AWS SDK for C++, S3 module

### Building from Source

```bash
git clone https://github.com/EnderMio/tachyon.git
cd tachyon
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build -j
```

This produces the preload shim at `build/src/libtachyon_shim.so`, plus `tachyon_worker` and `tachyon_recover` under `build/src/`.

## Quick Start

You don't need to rebuild the target application. Preload the shim and provide the storage configuration.

### 1. Configuration

```bash
cp tachyon.env.example tachyon.env
$EDITOR tachyon.env
source tachyon.env
```

`tachyon.env.example` is a checked-in example for local development. The real `tachyon.env` is intentionally untracked so contributors can point Tachyon at their own backend, build directory, and local storage paths.

### 2. Run Your Application

```bash
LD_PRELOAD=./build/src/libtachyon_shim.so ./bin/process_fits_image data.fits
```

The application continues to use normal file APIs while Tachyon buffers writes in memory and streams them to the configured object store.

## Performance

*Baseline: Local Ext4 vs. S3FS vs. Tachyon, random write 4KB*

| Storage Backend | IOPS | Latency (p99) |
| --- | --- | --- |
| **Local Ext4** | 150k | 12μs |
| **S3FS (FUSE)** | 45 | 150ms |
| **Tachyon** | **1.2M** | **250ns** |

Tachyon performance is bounded by memory bandwidth, not disk or network I/O.

## Project Layout

- `src/core/`: shared-memory layout, allocator, locks, ring buffer primitives
- `src/shim/`: `LD_PRELOAD` interception path and read or write coordination
- `src/worker/`, `src/tools/`: background worker and recovery or utility tools
- `tests/`: unit, script, benchmark, and formal validation assets
- `docs/`: architecture, review records, formal material, project history, and archived design material

## Current Validation Entry Points

- `tests/scripts/run_lt2_w5_longtest.py`: direct LT2 runner and capacity or artifact writer
- `tests/scripts/run_lt2_acceptance_live.sh`: single-run LT2 acceptance wrapper
- `docs/architecture/TACHYON_CURRENT_IMPLEMENTATION_SPEC.md`: current runtime model and authority boundaries
- `docs/review/LT2_DEBUG_RECORD.md`: LT2 debugging record
- `docs/review/LT2_ARTIFACT_DICTIONARY.md`: LT2 artifact and field dictionary
- `docs/README.md`: documentation index for architecture, review, and archived project material

## License

This project is licensed under the MIT License. See `LICENSE` for details.
