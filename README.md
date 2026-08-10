# Tachyon

![License](https://img.shields.io/badge/license-MIT-blue)
![Platform](https://img.shields.io/badge/platform-Linux-lightgrey)
![Standard](https://img.shields.io/badge/C%2B%2B-20-blue)

> **A user-space POSIX I/O gateway for CFITSIO/FITS workloads with shared-memory fast paths, asynchronous S3 writeback, and crash recovery.**

Tachyon accelerates unmodified scientific applications by intercepting a targeted POSIX interface subset through `LD_PRELOAD`. File state and data pages are managed in shared memory, while a background worker advances manifest maintenance and persistence to an S3-compatible object store.

## Results

The front-end microbenchmarks and the end-to-end application benchmark answer different questions. The first isolates the local virtual return path; the second includes the complete Tachyon path and its background-system boundaries.

The results below correspond to the evaluation reported in my B.Eng. thesis at BUPT.

### Front-end fast path

| Operation | Native POSIX | Local virtual path (`shm_only`) |
| --- | ---: | ---: |
| `open` | 1.001 μs | **0.127 μs** |
| `write` | 0.716 μs | **0.403 μs** |

These warm interface microbenchmarks measure the front-end return path under the `logical_4k` warmup configuration. They exclude object-store writeback and other full-system residual costs. See the [API cost vector](docs/review/paper_supplement_bundle/data/F4_api_k_vector.csv) and [measurement methodology](docs/review/PERFORMANCE_MEASUREMENT_THEORY.md).

### End-to-end FITS pipeline

| Path | Mean runtime | Mean throughput |
| --- | ---: | ---: |
| Native POSIX | 8.107 s | 201.7 MiB/s |
| Local virtual path (`shm_only`) | 5.823 s | 265.9 MiB/s |
| Full Tachyon | **6.260 s** | **253.7 MiB/s** |

This three-path comparison separates front-end shared-memory gains from the additional cost of the complete object-storage path. See the [end-to-end result table](docs/review/paper_supplement_bundle/tables/T3_main_results.csv).

## Architecture

Tachyon sits between an unmodified application and local or remote storage.

```mermaid
graph TD
    UserApp["Scientific application\n(e.g., CFITSIO)"] -->|LD_PRELOAD| Shim[POSIX shim]

    subgraph "User space"
        Shim --> VFD[Virtual file state and cursors]
        VFD --> Pages[Shared-memory FileMeta and pages]
        Shim -->|sync and close boundaries| WAL[Local WAL]
        Pages --> Queue[Event queues]
        Queue --> Worker[Background worker]
        WAL --> Worker
    end

    Worker --> Manifest[Manifest and recovery state]
    Worker -->|writeback and read miss| S3[S3-compatible object storage]
```

For the current authority, recovery, and durability boundaries, see the [implementation specification](docs/architecture/TACHYON_CURRENT_IMPLEMENTATION_SPEC.md).

## Implementation

- **Targeted POSIX interception:** 18 interfaces covering stream and descriptor I/O, seeks, sync boundaries, metadata queries, and deletion.
- **Virtual file state:** virtual descriptors and per-handle user-space cursors preserve application-visible file position without kernel file objects for intercepted paths.
- **Shared-memory data plane:** `FileMeta` records, paged file data, allocators, locks, and queues form the foreground path shared with the worker.
- **Explicit durability boundaries:** local WAL commits occur at `fsync`, `fdatasync`, and configured `close` boundaries rather than on every hit-path write.
- **Asynchronous persistence:** manifest maintenance, object-store writeback, and read-miss completion are coordinated outside the common hit path.
- **Recovery and session isolation:** owner/session metadata, WAL replay, orphan recovery, and manifest validation support restart after interrupted work.

The product code is organized under `src/core/`, `src/shim/`, `src/worker/`, and `src/tools/`. Unit, integration, formal, recovery, and benchmark assets live under `tests/`.

## Recovery and Validation

- **53/53** fault-injection runs passed across **7 fault scenarios**.
- A **12-hour mixed-I/O run** injected worker failures at hours 3, 6, and 9.
- The three measured recovery windows were **55 s, 56 s, and 55 s** before the worker returned to `READY` and the workload continued.

The scenario-level counts are recorded in the [fault reliability summary](docs/review/paper_supplement_bundle/data/T4_fault_reliability_summary.csv). The long-run fault and restart events are recorded in the [12-hour recovery timeline](docs/review/paper_supplement_bundle/data/F26_single_run_longrun_recovery_timeline.csv). The [paper supplement index](docs/review/paper_supplement_bundle/README.md) links the associated tables and figures.

## Build and Quick Start

### Prerequisites

- Linux
- CMake 3.15+
- GCC 9+ or Clang 10+
- AWS SDK for C++, including the S3 module

### Build

```bash
git clone https://github.com/EnderMio/Tachyon.git
cd Tachyon
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build -j
```

This builds `build/src/libtachyon_shim.so`, `build/src/tachyon_worker`, and the recovery and validation tools.

### Configure and run

```bash
cp tachyon.env.example tachyon.env
$EDITOR tachyon.env

# Terminal 1: start the background worker.
./run_worker.sh

# Terminal 2: run an unmodified application through the shim.
./run_shim.sh <application> [args...]
```

`tachyon.env` is intentionally untracked so each user can select a build directory, shared-memory name, and S3-compatible backend without committing credentials or machine-local paths.

## Documentation

- [Documentation index](docs/README.md)
- [Current implementation specification](docs/architecture/TACHYON_CURRENT_IMPLEMENTATION_SPEC.md)
- [Performance measurement methodology](docs/review/PERFORMANCE_MEASUREMENT_THEORY.md)
- [API-vector performance model](docs/review/PERFORMANCE_API_VECTOR_MODEL.md)
- [Paper evidence bundle](docs/review/paper_supplement_bundle/README.md)

## Contributing

Human contributor guidance is in [CONTRIBUTING.md](CONTRIBUTING.md). Common developer entry points are `make build`, `make test`, `make hygiene`, and `make stats`.

## License

Tachyon is licensed under the MIT License. See [LICENSE](LICENSE).
