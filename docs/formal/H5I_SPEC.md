# H5.I Minimal Formal Spec

## Goal
This document defines a minimal formal specification for the H5.i pilot.
It models three coupled concerns without replacing `H5.h` gate logic:
- per-file lock order and ownership;
- recover retry behavior under timeout and non-timeout errors;
- CRC metadata visibility ordering (invalidate -> publish -> valid visible).

## State Variables
- `lock_a_owner`: `NONE | WRITER | RECOVER`
- `lock_b_owner`: `NONE | WRITER | RECOVER`
- `lock_epoch`: integer, monotonically incremented on lock release cycles
- `waiting_actor`: `NONE | WRITER | RECOVER`
- `waiting_on`: `NONE | A | B`
- `error_code`: `NONE | ETIMEDOUT | EIO`
- `retry_counter`: integer, bounded in model (`0..3`)
- `in_retry_branch`: boolean
- `crc_meta_state`: `INVALID | COMPUTED | PUBLISHED | VALID`
- `publish_epoch`: integer, incremented only by `crc_publish`
- `consistency_checked`: boolean
- `recover_commit_success`: boolean

## Transition System
- `writer_acquire_a`: writer acquires lock A when free.
- `writer_acquire_b`: writer acquires lock B only after owning A.
- `recover_acquire_a`: recover acquires lock A when free.
- `recover_acquire_b`: recover acquires lock B only after owning A.
- `release_actor_locks`: actor releases its held locks; advances `lock_epoch`.
- `set_error_etimedout`: inject timeout error.
- `set_error_eio`: inject non-timeout error.
- `handle_error`: enters retry branch only for `ETIMEDOUT`.
- `clear_error`: clears error and exits retry branch.
- `crc_invalidate`: resets CRC metadata to `INVALID`.
- `crc_compute`: `INVALID -> COMPUTED`.
- `crc_publish`: `COMPUTED -> PUBLISHED`, increments `publish_epoch`.
- `crc_observe_valid`: `PUBLISHED -> VALID` (visibility event).
- `recover_check_consistency`: records consistency check completion.
- `recover_commit`: succeeds only after consistency check and proper lock ownership.

## Invariants
- `INV_LOCK_ORDER_NO_DEADLOCK`: no lock-order inversion deadlock state is reachable.
- `INV_RETRY_ETIMEDOUT_ONLY`: retry branch may only be active when `error_code == ETIMEDOUT`.
- `INV_CRC_VALID_AFTER_PUBLISH`: `crc_meta_state == VALID` implies `publish_epoch > 0`.
- `INV_RECOVER_COMMIT_REQUIRES_CHECK`: successful recover commit implies consistency check executed.

## Bounded Exploration
- Initial state: no lock owner, no error, retry off, CRC invalid, no successful commit.
- Search strategy: breadth-first state exploration with depth bound (`max_depth=9`).
- Acceptance in this PoC:
  - all invariants hold;
  - transitions are fully covered at least once;
  - explored state count is at least 20.

## Expected Deliverables
- Executable checker: `tests/formal/h5i_model_check.py`
- Run log marker file: `/tmp/h5i_model_check.out`
- Traceability map: `/tmp/h5i_traceability.out`
- Decision file: `/tmp/h5i_decision.out`
