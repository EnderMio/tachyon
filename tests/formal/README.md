# H5.I Model Check PoC

## Purpose
This folder contains a bounded state-space checker for H5.i:
- per-file lock ordering and ownership transitions;
- recover retry rules;
- CRC publish visibility ordering.

## Run
```bash
python3 tests/formal/h5i_model_check.py
```

For task evidence collection:
```bash
python3 tests/formal/h5i_model_check.py > /tmp/h5i_model_check.out 2>&1
```

## Required Output Markers
The checker prints these keys:
- `H5I_MODEL_CHECK_PASS`
- `H5I_STATE_SPACE_SIZE`
- `H5I_STATE_SPACE_MIN_OK`
- `H5I_INVARIANTS_CHECKED`
- `H5I_TRANSITIONS_DEFINED`
- `H5I_TRANSITIONS_COVERED`
- `H5I_TRANSITIONS_DEFINED_MIN_OK`
- `H5I_TRANSITION_COVERAGE_OK`
- `H5I_COUNTEREXAMPLE_COUNT`

## Invariant Mapping
- `INV_LOCK_ORDER_NO_DEADLOCK` -> `inv_lock_order_no_deadlock`
- `INV_RETRY_ETIMEDOUT_ONLY` -> `inv_retry_etimedout_only`
- `INV_CRC_VALID_AFTER_PUBLISH` -> `inv_crc_valid_after_publish`
- `INV_RECOVER_COMMIT_REQUIRES_CHECK` -> `inv_recover_commit_requires_check`
