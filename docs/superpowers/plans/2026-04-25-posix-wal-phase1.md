# POSIX WAL Phase 1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Introduce a local WAL durable boundary and move `fsync` off the worker manifest ACK path while keeping `close` as accept-only.

**Architecture:** Add a repo-local WAL module for append/load of committed transactions, reuse existing dirty-page snapshot metadata from the shim/runtime, and make `shim_fsync_handle()` commit dirty spans into the WAL plus `fdatasync()` locally. Keep manifest publish and remote closeout in the background for now; they are no longer the correctness boundary for `fsync`.

**Tech Stack:** C++20, CMake, standalone internal tests, existing Tachyon shim/core/worker runtime.

---

### Task 1: Add Local WAL Core

**Files:**
- Create: `src/core/local_wal.hpp`
- Create: `src/core/local_wal.cpp`
- Modify: `src/core/config.hpp`
- Modify: `src/core/config.cpp`
- Modify: `tests/CMakeLists.txt`
- Test: `tests/internal/test_local_wal.cpp`

- [ ] **Step 1: Write the failing test**

```cpp
bool case_committed_transaction_survives_reload() {
    const auto wal_path = make_unique_wal_path("committed_reload");
    cleanup_file(wal_path);

    std::string error;
    tachyon::core::LocalWalAppendRequest request{};
    request.file_id = 7;
    request.tx_id = 11;
    request.visible_file_size = 5;
    request.records.push_back(tachyon::core::LocalWalWriteRange{
        .file_offset = 0,
        .write_epoch = 3,
        .data = {'H', 'E', 'L', 'L', 'O'},
    });

    const bool append_ok = tachyon::core::append_local_wal_transaction(wal_path, request, &error);
    if (!append_ok) {
        cleanup_file(wal_path);
        return false;
    }

    tachyon::core::LocalWalReplayState state{};
    const auto load = tachyon::core::load_local_wal_replay_state(wal_path, &state);
    cleanup_file(wal_path);

    return load.status == tachyon::core::LocalWalLoadStatus::OK &&
           state.committed_transactions.size() == 1 &&
           state.committed_transactions[0].file_id == 7 &&
           state.committed_transactions[0].records.size() == 1 &&
           std::string(state.committed_transactions[0].records[0].data.begin(),
                       state.committed_transactions[0].records[0].data.end()) == "HELLO";
}
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cmake --build build --target test_local_wal -j2`
Expected: FAIL with missing `core/local_wal.hpp` symbols or target source file not found.

- [ ] **Step 3: Write minimal implementation**

```cpp
namespace tachyon::core {

enum class LocalWalLoadStatus : uint8_t {
    OK = 0,
    CORRUPTED = 1,
};

struct LocalWalWriteRange {
    uint64_t file_offset{0};
    uint32_t write_epoch{0};
    std::vector<char> data;
};

struct LocalWalAppendRequest {
    uint32_t file_id{0};
    uint64_t tx_id{0};
    uint64_t visible_file_size{0};
    std::vector<LocalWalWriteRange> records;
};

struct LocalWalCommittedTransaction {
    uint32_t file_id{0};
    uint64_t tx_id{0};
    uint64_t visible_file_size{0};
    std::vector<LocalWalWriteRange> records;
};

struct LocalWalReplayState {
    std::vector<LocalWalCommittedTransaction> committed_transactions;
};

bool append_local_wal_transaction(const std::filesystem::path& wal_path,
                                  const LocalWalAppendRequest& request,
                                  std::string* error);

LocalWalLoadResult load_local_wal_replay_state(const std::filesystem::path& wal_path,
                                               LocalWalReplayState* out_state);

}  // namespace tachyon::core
```

- [ ] **Step 4: Run test to verify it passes**

Run: `cmake --build build --target test_local_wal -j2 && ctest --test-dir build --output-on-failure -R test_local_wal`
Expected: target builds; `test_local_wal` passes.

- [ ] **Step 5: Commit**

```bash
git add src/core/local_wal.hpp src/core/local_wal.cpp src/core/config.hpp src/core/config.cpp tests/CMakeLists.txt tests/internal/test_local_wal.cpp
git commit -m "feat: add local wal core primitives"
```

### Task 2: Cut `fsync` Over To Local WAL Durable

**Files:**
- Modify: `src/shim/shim.cpp`
- Modify: `src/core/local_wal.hpp`
- Modify: `src/core/local_wal.cpp`
- Modify: `src/core/config.hpp`
- Modify: `src/core/config.cpp`
- Test: `tests/internal/test_manifest_barrier_ack.cpp`
- Test: `tests/internal/test_local_wal_fsync.cpp`

- [ ] **Step 1: Write the failing test**

```cpp
bool case_fsync_commits_dirty_pages_to_local_wal() {
    setenv("TACHYON_PERSISTENCE_MODE", "full", 1);
    setenv("TACHYON_LOCAL_WAL_PATH", wal_path.c_str(), 1);
    TachyonConfig::Reload();

    auto fixture = make_shim_fixture_with_single_dirty_page("ABCDE", 5, 9);
    const int rc = shim_fsync_handle(fixture.handle);
    if (rc != 0) {
        return false;
    }

    tachyon::core::LocalWalReplayState state{};
    const auto load = tachyon::core::load_local_wal_replay_state(wal_path, &state);
    return load.status == tachyon::core::LocalWalLoadStatus::OK &&
           state.committed_transactions.size() == 1 &&
           state.committed_transactions[0].records.size() == 1 &&
           state.committed_transactions[0].records[0].write_epoch == 9 &&
           fixture.page->local_durable_epoch.load(std::memory_order_acquire) == 9;
}
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cmake --build build --target test_local_wal_fsync -j2`
Expected: FAIL because `shim_fsync_handle()` still waits on worker ACK and does not emit WAL transactions.

- [ ] **Step 3: Write minimal implementation**

```cpp
static int shim_commit_file_dirty_pages_to_local_wal(TachyonHandle* handle,
                                                     TachyonShimContext& ctx,
                                                     uint32_t meta_offset,
                                                     uint64_t* out_tx_id);

int shim_fsync_handle(TachyonHandle* handle) {
    auto& ctx = TachyonShimContext::Get();
    uint32_t meta_offset = TachyonConfig::NULL_OFFSET;
    if (!resolve_meta_offset(ctx, handle, &meta_offset)) {
        return -1;
    }

    uint64_t tx_id = 0;
    if (shim_commit_file_dirty_pages_to_local_wal(handle, ctx, meta_offset, &tx_id) != 0) {
        return -1;
    }
    return 0;
}
```

- [ ] **Step 4: Run test to verify it passes**

Run: `cmake --build build --target test_local_wal_fsync -j2 && ctest --test-dir build --output-on-failure -R "test_local_wal_fsync|test_manifest_barrier_ack"`
Expected: new fsync test passes; barrier ACK contract test updated to reflect WAL-local semantics and passes.

- [ ] **Step 5: Commit**

```bash
git add src/shim/shim.cpp src/core/local_wal.hpp src/core/local_wal.cpp src/core/config.hpp src/core/config.cpp tests/internal/test_manifest_barrier_ack.cpp tests/internal/test_local_wal_fsync.cpp
git commit -m "feat: route fsync through local wal durable commit"
```

### Task 3: Keep `close` Accept-Only And Stop Waiting For Worker Completion

**Files:**
- Modify: `src/shim/shim.cpp`
- Modify: `tests/internal/test_manifest_barrier_ack.cpp`
- Modify: `tests/internal/test_shm_only_publish_result_ack.cpp`

- [ ] **Step 1: Write the failing test**

```cpp
bool case_close_returns_after_enqueue_without_waiting_for_ack() {
    return !tachyon_test_shim_sync_event_should_wait_for_worker_ack(
               ManifestEventType::PUBLISH_RESULT);
}
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cmake --build build --target test_manifest_barrier_ack test_shm_only_publish_result_ack -j2 && ctest --test-dir build --output-on-failure -R "test_manifest_barrier_ack|test_shm_only_publish_result_ack"`
Expected: FAIL if close path still blocks on worker completion or tests still encode old semantics.

- [ ] **Step 3: Write minimal implementation**

```cpp
int shim_fclose(void* cookie) {
    // queue closeout request if possible
    // do not call shim_wait_fsync_ack() for ManifestEventType::PUBLISH_RESULT
    delete handle;
    return sync_rc;
}
```

- [ ] **Step 4: Run test to verify it passes**

Run: `cmake --build build --target test_manifest_barrier_ack test_shm_only_publish_result_ack -j2 && ctest --test-dir build --output-on-failure -R "test_manifest_barrier_ack|test_shm_only_publish_result_ack"`
Expected: close contract tests pass; close remains accept-only while fsync no longer depends on worker manifest ACK.

- [ ] **Step 5: Commit**

```bash
git add src/shim/shim.cpp tests/internal/test_manifest_barrier_ack.cpp tests/internal/test_shm_only_publish_result_ack.cpp
git commit -m "fix: keep close accept-only under posix wal semantics"
```

### Task 4: Recovery Replay For Committed WAL Transactions

**Files:**
- Modify: `src/tools/tachyon_recover.cpp`
- Modify: `src/core/local_wal.hpp`
- Modify: `src/core/local_wal.cpp`
- Test: `tests/internal/test_local_wal_recover.cpp`

- [ ] **Step 1: Write the failing test**

```cpp
bool case_recover_replays_only_committed_wal_transactions() {
    append_committed_tx_for_file(wal_path, 3, "HELLO");
    append_torn_uncommitted_tail(wal_path);

    LocalWalReplayState state{};
    const auto load = load_local_wal_replay_state(wal_path, &state);
    return load.status == LocalWalLoadStatus::OK &&
           load.ignored_torn_tail &&
           state.committed_transactions.size() == 1;
}
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cmake --build build --target test_local_wal_recover -j2`
Expected: FAIL because recovery code does not consume local WAL state yet.

- [ ] **Step 3: Write minimal implementation**

```cpp
bool replay_local_wal_transactions(SharedMemoryManager& shm,
                                   SuperBlock* sb,
                                   FileMeta* metas,
                                   const tachyon::core::LocalWalReplayState& wal_state,
                                   std::string* error);
```

- [ ] **Step 4: Run test to verify it passes**

Run: `cmake --build build --target test_local_wal_recover tachyon_recover -j2 && ctest --test-dir build --output-on-failure -R "test_local_wal_recover"`
Expected: committed WAL replay test passes; torn tail is ignored; uncommitted tail remains invisible.

- [ ] **Step 5: Commit**

```bash
git add src/tools/tachyon_recover.cpp src/core/local_wal.hpp src/core/local_wal.cpp tests/internal/test_local_wal_recover.cpp
git commit -m "feat: replay committed local wal transactions in recovery"
```
