#!/usr/bin/env bash
set -u -o pipefail
set +e

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "${ROOT_DIR}"

if [[ ! -f "tachyon.env" ]]; then
  echo "[H6B2] ERROR: tachyon.env not found at project root." >&2
  exit 1
fi

# shellcheck disable=SC1091
source tachyon.env

resolve_path() {
  python3 - "$ROOT_DIR" "$1" <<'PY'
import pathlib
import sys
root = pathlib.Path(sys.argv[1])
raw = pathlib.Path(sys.argv[2]).expanduser()
path = raw if raw.is_absolute() else root / raw
print(path.resolve())
PY
}

ensure_output_root_not_memory_backed() {
  local path="$1"
  local reason=''
  local rc=0
  reason="$(python3 - "${path}" <<'PY'
import os
import pathlib
import sys

def decode_mount_field(value: str) -> str:
    return value.replace('\\040', ' ').replace('\\011', '\\t').replace('\\012', '\\n').replace('\\134', '\\\\')

def nearest_existing(path: pathlib.Path) -> pathlib.Path:
    candidate = path
    while not candidate.exists():
        parent = candidate.parent
        if parent == candidate:
            break
        candidate = parent
    return candidate

def linux_reason(candidate: pathlib.Path):
    target = os.path.realpath(str(candidate))
    best_mount = None
    best_fstype = None
    with open('/proc/self/mountinfo', encoding='utf-8') as fp:
        for line in fp:
            left, right = line.rstrip('\n').split(' - ', 1)
            fields = left.split()
            mount_point = decode_mount_field(fields[4])
            fstype = right.split()[0]
            normalized_mount = mount_point.rstrip('/') or '/'
            if target == mount_point or target.startswith(normalized_mount + '/'):
                if best_mount is None or len(mount_point) > len(best_mount):
                    best_mount = mount_point
                    best_fstype = fstype
    if best_fstype in {'tmpfs', 'ramfs'}:
        return f'{best_fstype} mount {best_mount}'
    return None

candidate = nearest_existing(pathlib.Path(sys.argv[1]).expanduser())
try:
    if sys.platform.startswith('linux'):
        reason = linux_reason(candidate)
    else:
        reason = None
except Exception as exc:
    print(f'ERROR:{exc}')
    sys.exit(2)
if reason is not None:
    print(reason)
    sys.exit(1)
PY
)" || rc=$?
  case "${rc}" in
    0)
      ;;
    1)
      echo "[H6B2] ERROR: output root must not be on tmpfs or a memory-backed disk (path=${path}; ${reason})" >&2
      exit 2
      ;;
    *)
      echo "[H6B2] ERROR: failed to inspect output root mount (path=${path}; ${reason:-unknown error})" >&2
      exit 2
      ;;
  esac
}

parse_fault_inject_schedule() {
  local raw="$1"
  local target_sec="$2"
  local enforce_target_bound="${3:-0}"
  local normalized_raw token previous
  local -a values

  normalized_raw="${raw//,/ }"
  normalized_raw="${normalized_raw//;/ }"
  if [[ -z "${normalized_raw//[[:space:]]/}" ]]; then
    echo "[H6B2] ERROR: H6B2_FAULT_INJECT_AT_SECS must contain at least one positive integer." >&2
    return 2
  fi

  previous=0
  values=()
  for token in ${normalized_raw}; do
    if ! [[ "${token}" =~ ^[1-9][0-9]*$ ]]; then
      echo "[H6B2] ERROR: H6B2_FAULT_INJECT_AT_SECS contains invalid value '${token}'." >&2
      return 2
    fi
    if (( enforce_target_bound == 1 && token >= target_sec )); then
      echo "[H6B2] ERROR: every H6B2_FAULT_INJECT_AT_SECS value must be less than H6B2_TARGET_SEC (got ${token} >= ${target_sec})." >&2
      return 2
    fi
    if (( token <= previous )); then
      echo "[H6B2] ERROR: H6B2_FAULT_INJECT_AT_SECS must be strictly increasing." >&2
      return 2
    fi
    values+=("${token}")
    previous="${token}"
  done

  (IFS=,; printf '%s\n' "${values[*]}")
}

TARGET_SEC="${H6B2_TARGET_SEC:-36000}"
CASE_MAX_ATTEMPTS="${H6B2_CASE_MAX_ATTEMPTS:-3}"
ROUND_COOLDOWN_SEC="${H6B2_ROUND_COOLDOWN_SEC:-2}"
STRESS_ROUNDS="${H6B2_STRESS_ROUNDS:-5}"
CASE_SET="${H6B2_CASE_SET:-full}" # full|smoke
AUTO_BUILD="${H6B2_AUTO_BUILD:-1}"
BUILD_JOBS="${H6B2_BUILD_JOBS:-4}"
NOFILE_LIMIT="${H6B2_NOFILE_LIMIT:-65535}"
RUN_PURPOSE="${H6B2_RUN_PURPOSE:-terminal_long_window}" # terminal_long_window|preflight_precheck
EXEC_MODEL="${H6B2_EXEC_MODEL:-single_session_soak}" # short_matrix_loop|single_session_soak
SINGLE_SESSION_CASE_TIMEOUT="${H6B2_SINGLE_SESSION_CASE_TIMEOUT:-240}"
SINGLE_SESSION_LOOP_INTERVAL_SEC="${H6B2_SINGLE_SESSION_LOOP_INTERVAL_SEC:-10}"
SINGLE_SESSION_BENCH_ENABLE="${H6B2_SINGLE_SESSION_BENCH_ENABLE:-1}"
SINGLE_SESSION_BENCH_TIMEOUT="${H6B2_SINGLE_SESSION_BENCH_TIMEOUT:-}"
SINGLE_SESSION_BENCH_TOTAL_BYTES="${H6B2_SINGLE_SESSION_BENCH_TOTAL_BYTES:-8388608}"
SINGLE_SESSION_BENCH_WORKLOAD="${H6B2_SINGLE_SESSION_BENCH_WORKLOAD:-mixed}"
SINGLE_SESSION_BENCH_IO_SIZE_BYTES="${H6B2_SINGLE_SESSION_BENCH_IO_SIZE_BYTES:-}"
SINGLE_SESSION_BENCH_PREFILL_IO_SIZE_BYTES="${H6B2_SINGLE_SESSION_BENCH_PREFILL_IO_SIZE_BYTES:-}"
SINGLE_SESSION_BENCH_PREFILL_FSYNC_INTERVAL_OPS="${H6B2_SINGLE_SESSION_BENCH_PREFILL_FSYNC_INTERVAL_OPS:-}"
SINGLE_SESSION_BENCH_SKIP_PREFILL_FINAL_FSYNC="${H6B2_SINGLE_SESSION_BENCH_SKIP_PREFILL_FINAL_FSYNC:-0}"
SINGLE_SESSION_BENCH_FSYNC_INTERVAL_OPS="${H6B2_SINGLE_SESSION_BENCH_FSYNC_INTERVAL_OPS:-}"
SINGLE_SESSION_BENCH_OP_SLEEP_US="${H6B2_SINGLE_SESSION_BENCH_OP_SLEEP_US:-}"
SINGLE_SESSION_BENCH_DURATION_SEC="${H6B2_SINGLE_SESSION_BENCH_DURATION_SEC:-}"
SINGLE_SESSION_THROUGHPUT_SAMPLE_INTERVAL_MS="${H6B2_SINGLE_SESSION_THROUGHPUT_SAMPLE_INTERVAL_MS:-1000}"
SINGLE_SESSION_BENCH_MIXED_READ_PCT="${H6B2_SINGLE_SESSION_BENCH_MIXED_READ_PCT:-}"
SINGLE_SESSION_BENCH_MIXED_SEQ_READ_PCT="${H6B2_SINGLE_SESSION_BENCH_MIXED_SEQ_READ_PCT:-}"
SINGLE_SESSION_BENCH_MIXED_HOT_WRITE_PCT="${H6B2_SINGLE_SESSION_BENCH_MIXED_HOT_WRITE_PCT:-}"
SINGLE_SESSION_BENCH_MIXED_HOT_REGION_BYTES="${H6B2_SINGLE_SESSION_BENCH_MIXED_HOT_REGION_BYTES:-}"
FAULT_INJECT_MODE="${H6B2_FAULT_INJECT_MODE:-none}" # none|kill_worker
LONGRUN_RECOVERY_ENABLE="${H6B2_LONGRUN_RECOVERY_ENABLE:-0}" # 0|1
FAULT_INJECT_AT_SEC="${H6B2_FAULT_INJECT_AT_SEC:-21600}"
if [[ -z "${H6B2_FAULT_INJECT_AT_SECS+x}" && -z "${H6B2_FAULT_INJECT_AT_SEC+x}" ]] && (( TARGET_SEC >= 43200 )) && [[ "${LONGRUN_RECOVERY_ENABLE}" == '1' ]]; then
  FAULT_INJECT_AT_SECS_RAW='10800,21600,32400'
else
  FAULT_INJECT_AT_SECS_RAW="${H6B2_FAULT_INJECT_AT_SECS:-${FAULT_INJECT_AT_SEC}}"
fi
FAULT_INJECT_SCHEDULE_CSV=''
FAULT_INJECT_COUNT=0
FAULT_INJECT_SCHEDULE=()
PRESSURE_EVIDENCE_WINDOW_SEC="${H6B2_PRESSURE_EVIDENCE_WINDOW_SEC:-600}"
LONGRUN_RECOVERY_OWNER_TAKEOVER_TIMEOUT_SEC="${H6B2_LONGRUN_RECOVERY_OWNER_TAKEOVER_TIMEOUT_SEC:-30}"
LONGRUN_RECOVERY_RECOVER_TIMEOUT_SEC="${H6B2_LONGRUN_RECOVERY_RECOVER_TIMEOUT_SEC:-300}"
if ! [[ "${LONGRUN_RECOVERY_OWNER_TAKEOVER_TIMEOUT_SEC}" =~ ^[1-9][0-9]*$ ]]; then
  echo "[H6B2] ERROR: H6B2_LONGRUN_RECOVERY_OWNER_TAKEOVER_TIMEOUT_SEC must be a positive integer (got '${LONGRUN_RECOVERY_OWNER_TAKEOVER_TIMEOUT_SEC}')." >&2
  exit 2
fi
if ! [[ "${LONGRUN_RECOVERY_RECOVER_TIMEOUT_SEC}" =~ ^[1-9][0-9]*$ ]]; then
  echo "[H6B2] ERROR: H6B2_LONGRUN_RECOVERY_RECOVER_TIMEOUT_SEC must be a positive integer (got '${LONGRUN_RECOVERY_RECOVER_TIMEOUT_SEC}')." >&2
  exit 2
fi
LONGRUN_RECOVERY_READ_MISS_TIMEOUT_MS=$(((LONGRUN_RECOVERY_OWNER_TAKEOVER_TIMEOUT_SEC + LONGRUN_RECOVERY_RECOVER_TIMEOUT_SEC + 60) * 1000))
BP_WAIT_TIMEOUT_MS="${H6B2_BP_WAIT_TIMEOUT_MS:-30000}"
if [[ -v H6B2_SHIM_READ_MISS_TIMEOUT_MS ]]; then
  SHIM_READ_MISS_TIMEOUT_MS="${H6B2_SHIM_READ_MISS_TIMEOUT_MS}"
elif [[ "${LONGRUN_RECOVERY_ENABLE}" == '1' ]]; then
  SHIM_READ_MISS_TIMEOUT_MS="${LONGRUN_RECOVERY_READ_MISS_TIMEOUT_MS}"
else
  SHIM_READ_MISS_TIMEOUT_MS="${BP_WAIT_TIMEOUT_MS}"
fi
MIN_FREE_GIB="${H6B2_MIN_FREE_GIB:-}"
if [[ -z "${MIN_FREE_GIB}" ]] && (( TARGET_SEC >= 43200 )) && [[ "${LONGRUN_RECOVERY_ENABLE}" == '1' ]]; then
  MIN_FREE_GIB=24
fi
if [[ -z "${MIN_FREE_GIB}" ]]; then
  MIN_FREE_GIB=0
fi
SHM_PREFLIGHT_HEADROOM_PCT="${H6B2_SHM_PREFLIGHT_HEADROOM_PCT:-125}"
DURABLE_PREFLIGHT_HEADROOM_PCT="${H6B2_DURABLE_PREFLIGHT_HEADROOM_PCT:-150}"
WAL_RETENTION_MODE="${H6B2_WAL_RETENTION_MODE:-bounded}"
DURABLE_PREFLIGHT_EXPECTED_ACCEPTED_BYTES_OVERRIDE="${H6B2_DURABLE_PREFLIGHT_EXPECTED_ACCEPTED_BYTES:-}"
BUILD_DIR_RAW="${TACHYON_BUILD_DIR:-./build}"
BUILD_DIR="$(resolve_path "${BUILD_DIR_RAW}")"
RECOVER_BIN="${BUILD_DIR}/src/tachyon_recover"
SHIM_LIB="${BUILD_DIR}/src/libtachyon_shim.so"
BENCH_BIN="${BUILD_DIR}/tests/thesis_io_workload"
COMPACT_LOG_FILTER_BIN="${ROOT_DIR}/tests/scripts/compact_h6b2_log.py"
WORKER_BIN_RAW="${H6B2_WORKER_BIN:-${BUILD_DIR}/src/tachyon_worker}"
WORKER_BIN="$(resolve_path "${WORKER_BIN_RAW}")"
WORKER_PKILL_PATTERN="${H6B2_WORKER_PKILL_PATTERN:-${BUILD_DIR}/src/tachyon_worker}"

if [[ "${EXEC_MODEL}" == "single_session_soak" ]]; then
  export TACHYON_LOCK_TIMEOUT_MS_SHIM="${TACHYON_LOCK_TIMEOUT_MS_SHIM:-1000}"
  export TACHYON_LOCK_LEASE_MS_SHIM="${TACHYON_LOCK_LEASE_MS_SHIM:-${TACHYON_LOCK_TIMEOUT_MS_SHIM}}"
fi

RUN_TS="$(date +%Y%m%d_%H%M%S)"
RUN_ID="${H6B2_RUN_ID:-h6b2_${RUN_TS}_$$_${RANDOM}}"

if [[ -n "${SINGLE_SESSION_BENCH_DURATION_SEC}" ]] && ! [[ "${SINGLE_SESSION_BENCH_DURATION_SEC}" =~ ^[1-9][0-9]*$ ]]; then
  echo "[H6B2] ERROR: H6B2_SINGLE_SESSION_BENCH_DURATION_SEC must be a positive integer when set (got '${SINGLE_SESSION_BENCH_DURATION_SEC}')." >&2
  exit 2
fi
if ! [[ "${SINGLE_SESSION_BENCH_TOTAL_BYTES}" =~ ^[1-9][0-9]*$ ]]; then
  echo "[H6B2] ERROR: H6B2_SINGLE_SESSION_BENCH_TOTAL_BYTES must be a positive integer (got '${SINGLE_SESSION_BENCH_TOTAL_BYTES}')." >&2
  exit 2
fi
if [[ -n "${SINGLE_SESSION_BENCH_IO_SIZE_BYTES}" ]] && ! [[ "${SINGLE_SESSION_BENCH_IO_SIZE_BYTES}" =~ ^[1-9][0-9]*$ ]]; then
  echo "[H6B2] ERROR: H6B2_SINGLE_SESSION_BENCH_IO_SIZE_BYTES must be a positive integer when set (got '${SINGLE_SESSION_BENCH_IO_SIZE_BYTES}')." >&2
  exit 2
fi
if [[ -n "${SINGLE_SESSION_BENCH_PREFILL_IO_SIZE_BYTES}" ]] && ! [[ "${SINGLE_SESSION_BENCH_PREFILL_IO_SIZE_BYTES}" =~ ^[1-9][0-9]*$ ]]; then
  echo "[H6B2] ERROR: H6B2_SINGLE_SESSION_BENCH_PREFILL_IO_SIZE_BYTES must be a positive integer when set (got '${SINGLE_SESSION_BENCH_PREFILL_IO_SIZE_BYTES}')." >&2
  exit 2
fi
if [[ -n "${SINGLE_SESSION_BENCH_PREFILL_FSYNC_INTERVAL_OPS}" ]] && ! [[ "${SINGLE_SESSION_BENCH_PREFILL_FSYNC_INTERVAL_OPS}" =~ ^[0-9]+$ ]]; then
  echo "[H6B2] ERROR: H6B2_SINGLE_SESSION_BENCH_PREFILL_FSYNC_INTERVAL_OPS must be a non-negative integer when set (got '${SINGLE_SESSION_BENCH_PREFILL_FSYNC_INTERVAL_OPS}')." >&2
  exit 2
fi
if [[ -n "${SINGLE_SESSION_BENCH_FSYNC_INTERVAL_OPS}" ]] && ! [[ "${SINGLE_SESSION_BENCH_FSYNC_INTERVAL_OPS}" =~ ^[0-9]+$ ]]; then
  echo "[H6B2] ERROR: H6B2_SINGLE_SESSION_BENCH_FSYNC_INTERVAL_OPS must be a non-negative integer when set (got '${SINGLE_SESSION_BENCH_FSYNC_INTERVAL_OPS}')." >&2
  exit 2
fi
if [[ -n "${SINGLE_SESSION_BENCH_OP_SLEEP_US}" ]] && ! [[ "${SINGLE_SESSION_BENCH_OP_SLEEP_US}" =~ ^[0-9]+$ ]]; then
  echo "[H6B2] ERROR: H6B2_SINGLE_SESSION_BENCH_OP_SLEEP_US must be a non-negative integer when set (got '${SINGLE_SESSION_BENCH_OP_SLEEP_US}')." >&2
  exit 2
fi
if [[ "${SINGLE_SESSION_BENCH_SKIP_PREFILL_FINAL_FSYNC}" != "0" && "${SINGLE_SESSION_BENCH_SKIP_PREFILL_FINAL_FSYNC}" != "1" ]]; then
  echo "[H6B2] ERROR: H6B2_SINGLE_SESSION_BENCH_SKIP_PREFILL_FINAL_FSYNC must be 0 or 1 (got '${SINGLE_SESSION_BENCH_SKIP_PREFILL_FINAL_FSYNC}')." >&2
  exit 2
fi
LOG_ROOT="${H6B2_LOG_ROOT:-${ROOT_DIR}/tmp/tachyon_h6b2_10h}"
LOG_ROOT="$(resolve_path "${LOG_ROOT}")"
ensure_output_root_not_memory_backed "${LOG_ROOT}"
RUN_DIR="${LOG_ROOT}/${RUN_ID}"
mkdir -p "${RUN_DIR}"
ln -sfn "${RUN_DIR}" "${LOG_ROOT}/latest"
TACHYON_LOCAL_WAL_PATH="${TACHYON_LOCAL_WAL_PATH:-${RUN_DIR}/tachyon_local_wal.bin}"
TACHYON_MANIFEST_JOURNAL_PATH="${TACHYON_MANIFEST_JOURNAL_PATH:-${RUN_DIR}/tachyon_manifest_journal.bin}"
MANIFEST_PAYLOAD_STORE_PATH="${TACHYON_MANIFEST_JOURNAL_PATH}.payload"
TACHYON_LOCAL_WAL_RETENTION_MODE="${WAL_RETENTION_MODE}"
export TACHYON_LOCAL_WAL_PATH TACHYON_MANIFEST_JOURNAL_PATH TACHYON_LOCAL_WAL_RETENTION_MODE

STDOUT_LOG="${RUN_DIR}/stdout.log"
STDERR_LOG="${RUN_DIR}/stderr.log"
TRACE_LOG="${RUN_DIR}/trace.log"
HEARTBEAT_LOG="${RUN_DIR}/heartbeat.log"
SUMMARY_LOG="${RUN_DIR}/round_summary.log"
STATUS_FILE="${RUN_DIR}/status.env"
DECISION_FILE="${RUN_DIR}/decision.out"
WAIT_SAMPLES_FILE="${RUN_DIR}/lock_wait_samples_ms.log"
BENCH_SAMPLES_FILE="${RUN_DIR}/bench_samples.log"
REAL_TIME_THROUGHPUT_FILE="${RUN_DIR}/real_time_throughput.csv"
TAIL_LATENCY_TIMESERIES_FILE="${RUN_DIR}/tail_latency_timeseries.csv"
MECHANISM_TIMESERIES_FILE="${RUN_DIR}/mechanism_timeseries.csv"
POOL_TIMESERIES_FILE="${RUN_DIR}/pool_timeseries.csv"
POOL_TIMESERIES_LOG="${RUN_DIR}/pool_timeseries_sampler.log"
POOL_TIMESERIES_PID_FILE="${RUN_DIR}/pool_timeseries.pid"
POOL_TIMESERIES_SHM_NAME_FILE="${RUN_DIR}/pool_timeseries_shm_name.env"
RUNTIME_GUARD_FILE="${RUN_DIR}/runtime_guard.env"
RUNTIME_GUARD_TIMESERIES_FILE="${RUN_DIR}/runtime_guard_timeseries.csv"
RUNTIME_GUARD_PID_FILE="${RUN_DIR}/runtime_guard.pid"
RUNTIME_GUARD_MECHANISM_SAMPLE_FILE="${RUN_DIR}/runtime_guard_mechanism_samples.out"
PID_FILE="${RUN_DIR}/runner.pid"
WORKER_PID_FILE="${RUN_DIR}/worker.pid"
SINK_PREFLIGHT_FILE="${RUN_DIR}/sink_preflight.env"
WATCHDOG_TRACE_LOG="${RUN_DIR}/watchdog.log"
WATCHDOG_ALERT_LOG="${RUN_DIR}/watchdog_alert.log"
WATCHDOG_STATUS_FILE="${RUN_DIR}/watchdog.status.env"
WATCHDOG_PID_FILE="${RUN_DIR}/watchdog.pid"
WATCHDOG_STDOUT_LOG="${RUN_DIR}/watchdog.stdout.log"
WATCHDOG_STDERR_LOG="${RUN_DIR}/watchdog.stderr.log"
FAULT_INJECTION_LOG="${RUN_DIR}/fault_injection.log"
FAULT_INJECTION_STATUS_FILE="${RUN_DIR}/fault_injection.status.env"
FAULT_INJECTOR_PID_FILE="${RUN_DIR}/fault_injector.pid"
FAULT_RECOVERY_TIMELINE_FILE="${RUN_DIR}/fault_recovery_timeline.csv"
FAULT_RECOVERY_EVENTS_FILE="${RUN_DIR}/fault_recovery_events.jsonl"
SHM_JANITOR_REPORT_FILE="${RUN_DIR}/shm_janitor.env"
SHM_JANITOR_LOG="${RUN_DIR}/shm_janitor.log"
POOL_SAMPLE_INTERVAL_SEC="${H6B2_POOL_SAMPLE_INTERVAL_SEC:-5}"
POOL_SAMPLE_TIMEOUT_SEC="${H6B2_POOL_SAMPLE_TIMEOUT_SEC:-15}"
RUNTIME_GUARD_SAMPLE_INTERVAL_SEC="${H6B2_RUNTIME_GUARD_SAMPLE_INTERVAL_SEC:-${POOL_SAMPLE_INTERVAL_SEC}}"

touch "${STDOUT_LOG}" "${STDERR_LOG}" "${TRACE_LOG}" "${HEARTBEAT_LOG}" \
  "${SUMMARY_LOG}" "${WAIT_SAMPLES_FILE}" "${BENCH_SAMPLES_FILE}" \
  "${WATCHDOG_TRACE_LOG}" "${WATCHDOG_ALERT_LOG}" "${WATCHDOG_STATUS_FILE}" \
  "${WATCHDOG_STDOUT_LOG}" "${WATCHDOG_STDERR_LOG}" \
  "${FAULT_INJECTION_LOG}" "${FAULT_INJECTION_STATUS_FILE}" \
  "${POOL_TIMESERIES_LOG}"
printf '%s\n' 'round,sample_epoch,sample_utc,source,write_p95_us,write_p99_us,read_p95_us,read_p99_us,fsync_p95_us,fsync_p99_us' > "${TAIL_LATENCY_TIMESERIES_FILE}"
printf '%s\n' 'run_id,bucket_start_sec,bucket_end_sec,bucket_mid_sec,elapsed_hours,workload,completed_mib,throughput_mib_per_s,source_round,source_log' > "${REAL_TIME_THROUGHPUT_FILE}"
printf '%s\n' 'round,sample_epoch,sample_utc,source,event_read_miss_total,range_get_requests,range_get_bytes,range_get_avg_bytes,mpu_queue_depth_samples,mpu_queue_depth_sum,mpu_queue_depth_peak,backpressure_gate_state,file_pending_remote_commit_pages,file_pinned_pages,mpu_queue_pending,mpu_queue_inflight,mpu_queue_pending_peak,mpu_queue_inflight_peak,mpu_queue_depth_nonzero_samples,mpu_queue_depth_ge_2_samples,mpu_queue_depth_ge_4_samples,backpressure_high_pages,backpressure_low_pages,backpressure_notify_open_total,backpressure_enter_throttled_total,backpressure_exit_throttled_total,backpressure_wait_wakeup_total,backpressure_wait_timeout_total,event_write_total,event_fsync_total,event_close_total,upload_part_requests,write_amplification,emergency_finalize_total,read_miss_pool_pending,read_miss_pool_inflight,read_miss_pool_pending_peak,read_miss_pool_inflight_peak,dispatcher_fsync_wait_pending_ms_max,dispatcher_fsync_total_ms_max,dispatcher_file_close_wait_pending_ms_max,dispatcher_file_close_total_ms_max,dispatcher_eviction_pressure_ms_max,reason_tag,dirty_write_amplification,remote_closeout_queue_observed,remote_closeout_queue_pending,remote_closeout_queue_inflight,remote_closeout_queue_pending_peak,remote_closeout_queue_inflight_peak,remote_closeout_queue_depth_samples,remote_closeout_queue_depth_sum,remote_closeout_queue_depth_nonzero_samples,remote_closeout_queue_depth_ge_2_samples,remote_closeout_queue_depth_ge_4_samples,remote_closeout_queue_depth_peak,local_durable_bytes,local_durable_extent_count,manifest_visible_generation,manifest_retained_wal_ref_count,wal_segment_count,wal_logical_bytes,wal_allocated_bytes,wal_segments_examined,wal_segments_removed,wal_bytes_removed,wal_active_segment_base_offset,wal_protected_ref_count,wal_pending_ref_count' > "${MECHANISM_TIMESERIES_FILE}"
printf '%s\n' 'sample_epoch,sample_utc,pool_sample_epoch,pool_sample_utc,mechanism_round,mechanism_sample_epoch,mechanism_sample_utc,mechanism_reason_tag,guard_enabled,inputs_ready,free_pages,mpu_queue_pending,write_amplification,dirty_write_amplification,upload_part_requests_delta,emergency_finalize_total_delta,range_get_requests_delta,worker_backpressure_enter_delta,worker_backpressure_timeout_delta,bench_backpressure_enter_delta,bench_backpressure_timeout_delta,abnormal_sample,consecutive_abnormal_samples,triggered,reason' > "${RUNTIME_GUARD_TIMESERIES_FILE}"
printf '%s\n' 'run_id,event,phase,event_epoch,event_utc,elapsed_sec,duration_since_prev_sec,recovery_elapsed_sec,worker_pid,owner_session,detail' > "${FAULT_RECOVERY_TIMELINE_FILE}"
: > "${FAULT_RECOVERY_EVENTS_FILE}"
echo "$$" > "${PID_FILE}"

mechanism_contract_grep_pattern() {
  printf '%s\n' 'bench_q3_v1|runtime_mechanism_v1'
}

HEARTBEAT_INTERVAL_SEC="${H6B2_HEARTBEAT_INTERVAL_SEC:-5}"
WATCHDOG_ENABLE="${H6B2_WATCHDOG_ENABLE:-1}"
WATCHDOG_INTERVAL_SEC="${H6B2_WATCHDOG_INTERVAL_SEC:-5}"
WATCHDOG_STALE_SEC="${H6B2_WATCHDOG_STALE_SEC:-20}"
STDOUT_SINK_TARGET='UNKNOWN'
STDERR_SINK_TARGET='UNKNOWN'
SINK_PREFLIGHT_OK=0
SINK_PREFLIGHT_REASON='UNSET'
DISK_PREFLIGHT_OK=0
DISK_PREFLIGHT_REASON='UNSET'
DISK_PREFLIGHT_REQUIRED_KB=0
DISK_PREFLIGHT_LOG_ROOT_AVAILABLE_KB=0
DISK_PREFLIGHT_LOCAL_WAL_AVAILABLE_KB=0
DISK_PREFLIGHT_MANIFEST_AVAILABLE_KB=0
WORKER_PID='UNSET'
WORKER_EXIT_REASON='NOT_STARTED'
FAULT_INJECTION_REQUESTED=0
FAULT_INJECTION_TRIGGERED=0
FAULT_INJECTION_PHASE='DISABLED'
FAULT_INJECTION_RESULT='DISABLED'
FAULT_INJECTION_REASON='not_requested'
LONGRUN_RECOVERY_TRIGGERED=0
LONGRUN_RECOVERY_COMPLETED=0
LONGRUN_RECOVERY_TRIGGERED_COUNT=0
LONGRUN_RECOVERY_COMPLETED_COUNT=0
LONGRUN_RECOVERY_RECOVER_OK_COUNT=0
LONGRUN_RECOVERY_WORKER_READY_COUNT=0
LONGRUN_RECOVERY_WORKER_PID_SWITCHED_COUNT=0
LONGRUN_RECOVERY_RESULT='DISABLED'
LONGRUN_RECOVERY_REASON='not_enabled'
LONGRUN_RECOVERY_START_EPOCH=0
LONGRUN_RECOVERY_LAST_EVENT_EPOCH=0
LONGRUN_RECOVERY_TRIGGER_ELAPSED_SEC=0
LONGRUN_RECOVERY_FIRST_TRIGGER_ELAPSED_SEC=0
LONGRUN_RECOVERY_LAST_RECOVERY_DONE_ELAPSED_SEC=0
LONGRUN_RECOVERY_TRIGGER_ELAPSED_SECS=''
LONGRUN_RECOVERY_DURATION_SEC=0
LONGRUN_RECOVERY_DURATION_SECS=''
LONGRUN_RECOVERY_TAKEOVER_WAIT_SEC=0
LONGRUN_RECOVERY_TAKEOVER_WAIT_SECS=''
LONGRUN_RECOVERY_OWNER_SESSION_BEFORE='NA'
LONGRUN_RECOVERY_OWNER_SESSION_AFTER='NA'
LONGRUN_RECOVERY_WORKER_PID_BEFORE='NA'
LONGRUN_RECOVERY_WORKER_PID_AFTER='NA'
LONGRUN_RECOVERY_POST_RECOVERY_THROUGHPUT_SAMPLE_COUNT=0
LONGRUN_RECOVERY_WORKER_READY_AFTER_RESTART=0
LONGRUN_RECOVERY_RECOVER_OK=0
LONGRUN_RECOVERY_EVIDENCE_MISSING_ITEMS='not_evaluated'
SINGLE_RUN_RECOVERY_EVIDENCE_OK=0
PRESSURE_EVIDENCE_BEFORE_FAULT_OK=0
PRESSURE_EVIDENCE_AFTER_RECOVERY_OK=0
PRESSURE_EVIDENCE_SUMMARY='not_evaluated'
FINAL_RECOMMENDATION='UNSET'
ACTIVE_SINGLE_SESSION_SHM_NAME=''
SINGLE_SESSION_SHM_CLEANUP_DONE=0
HEARTBEAT_PID='UNSET'
DURABLE_PREFLIGHT_OK=0
DURABLE_PREFLIGHT_REASON='not_run'
DURABLE_PREFLIGHT_AVAILABLE_BYTES=0
DURABLE_PREFLIGHT_REQUIRED_BYTES=0
DURABLE_PREFLIGHT_EXPECTED_ACCEPTED_BYTES=0
WAL_BYTES=0
WAL_LOGICAL_BYTES=0
WAL_ALLOCATED_BYTES=0
MANIFEST_JOURNAL_BYTES=0
MANIFEST_PAYLOAD_BYTES=0
ACCEPTED_PAYLOAD_BYTES=0
MANIFEST_PAYLOAD_TO_ACCEPTED_RATIO='0.000000'
DURABLE_STORE_SUMMARY='not_evaluated'
RUNTIME_GUARD_ENABLED=0
RUNTIME_GUARD_PID='UNSET'
RUNTIME_GUARD_SAMPLE_COUNT=0
RUNTIME_GUARD_CONSECUTIVE_ABNORMAL_SAMPLES=0
RUNTIME_GUARD_LAST_ABNORMAL_SAMPLE=0
RUNTIME_GUARD_TRIGGERED=0
RUNTIME_GUARD_TRIGGER_ROUND=0
RUNTIME_GUARD_TRIGGER_POOL_SAMPLE_EPOCH=0
RUNTIME_GUARD_TRIGGER_MECHANISM_SAMPLE_EPOCH=0
RUNTIME_GUARD_LAST_POOL_SAMPLE_EPOCH=0
RUNTIME_GUARD_LAST_POOL_SAMPLE_UTC='NA'
RUNTIME_GUARD_LAST_MECHANISM_ROUND=0
RUNTIME_GUARD_LAST_MECHANISM_SAMPLE_EPOCH=0
RUNTIME_GUARD_LAST_MECHANISM_SAMPLE_UTC='NA'
RUNTIME_GUARD_LAST_FREE_PAGES='NA'
RUNTIME_GUARD_LAST_MPU_QUEUE_PENDING='NA'
RUNTIME_GUARD_LAST_WRITE_AMPLIFICATION='NA'
RUNTIME_GUARD_LAST_DIRTY_WRITE_AMPLIFICATION='NA'
RUNTIME_GUARD_LAST_UPLOAD_PART_REQUESTS_DELTA='NA'
RUNTIME_GUARD_LAST_EMERGENCY_FINALIZE_TOTAL_DELTA='NA'
RUNTIME_GUARD_LAST_RANGE_GET_REQUESTS_TOTAL='NA'
RUNTIME_GUARD_LAST_RANGE_GET_REQUESTS_DELTA='NA'
RUNTIME_GUARD_LAST_WORKER_BP_ENTER_TOTAL='NA'
RUNTIME_GUARD_LAST_WORKER_BP_ENTER_DELTA='NA'
RUNTIME_GUARD_LAST_WORKER_BP_TIMEOUT_TOTAL='NA'
RUNTIME_GUARD_LAST_WORKER_BP_TIMEOUT_DELTA='NA'
RUNTIME_GUARD_LAST_BENCH_BP_ENTER_COUNT=0
RUNTIME_GUARD_LAST_BENCH_BP_ENTER_DELTA='NA'
RUNTIME_GUARD_LAST_BENCH_BP_TIMEOUT_COUNT=0
RUNTIME_GUARD_LAST_BENCH_BP_TIMEOUT_DELTA='NA'
RUNTIME_GUARD_LAST_MECHANISM_REASON_TAG='NA'
RUNTIME_GUARD_REASON='not_triggered'
RUNTIME_GUARD_STATUS='UNINITIALIZED'
RUNTIME_GUARD_RC77_ACCOUNTED=0
RUNTIME_GUARD_FAILFAST_RECORDED=0
FINALIZE_DONE=0
EXIT_CLEANUP_DONE=0

if [[ "${FAULT_INJECT_MODE}" == 'kill_worker' ]]; then
  FAULT_INJECTION_REQUESTED=1
  FAULT_INJECTION_PHASE='ARMED'
  FAULT_INJECTION_RESULT='ARMED'
  FAULT_INJECTION_REASON='waiting_for_post_round_healthy_state'
fi

if [[ "${EXEC_MODEL}" != "short_matrix_loop" && "${EXEC_MODEL}" != "single_session_soak" ]]; then
  echo "[H6B2] ERROR: unsupported H6B2_EXEC_MODEL='${EXEC_MODEL}' (allowed: short_matrix_loop|single_session_soak)." >&2
  exit 2
fi

if [[ "${FAULT_INJECT_MODE}" != 'none' && "${FAULT_INJECT_MODE}" != 'kill_worker' ]]; then
  echo "[H6B2] ERROR: unsupported H6B2_FAULT_INJECT_MODE='${FAULT_INJECT_MODE}' (allowed: none|kill_worker)." >&2
  exit 2
fi

if [[ "${LONGRUN_RECOVERY_ENABLE}" != '0' && "${LONGRUN_RECOVERY_ENABLE}" != '1' ]]; then
  echo "[H6B2] ERROR: H6B2_LONGRUN_RECOVERY_ENABLE must be 0 or 1 (got '${LONGRUN_RECOVERY_ENABLE}')." >&2
  exit 2
fi

if ! [[ "${TARGET_SEC}" =~ ^[1-9][0-9]*$ ]]; then
  echo "[H6B2] ERROR: H6B2_TARGET_SEC must be a positive integer (got '${TARGET_SEC}')." >&2
  exit 2
fi

if [[ "${WAL_RETENTION_MODE}" != 'append_only' && "${WAL_RETENTION_MODE}" != 'bounded' ]]; then
  echo "[H6B2] ERROR: H6B2_WAL_RETENTION_MODE must be append_only or bounded (got '${WAL_RETENTION_MODE}')." >&2
  exit 2
fi

if [[ "${LONGRUN_RECOVERY_ENABLE}" == '1' ]]; then
  if [[ "${EXEC_MODEL}" != 'single_session_soak' ]]; then
    echo "[H6B2] ERROR: longrun_recovery_requires_single_session_soak (H6B2_EXEC_MODEL='${EXEC_MODEL}')." >&2
    exit 2
  fi
  if [[ "${FAULT_INJECT_MODE}" != 'none' ]]; then
    echo "[H6B2] ERROR: H6B2_LONGRUN_RECOVERY_ENABLE=1 must use H6B2_FAULT_INJECT_MODE=none; old kill_worker fault injection remains fail-fast." >&2
    exit 2
  fi
  if [[ "${SINGLE_SESSION_BENCH_WORKLOAD}" != 'mixed' ]]; then
    echo "[H6B2] ERROR: H6B2_LONGRUN_RECOVERY_ENABLE=1 requires H6B2_SINGLE_SESSION_BENCH_WORKLOAD=mixed for continuous duration and throughput samples." >&2
    exit 2
  fi
fi

if ! [[ "${SINGLE_SESSION_THROUGHPUT_SAMPLE_INTERVAL_MS}" =~ ^[1-9][0-9]*$ ]]; then
  echo "[H6B2] ERROR: H6B2_SINGLE_SESSION_THROUGHPUT_SAMPLE_INTERVAL_MS must be a positive integer (got '${SINGLE_SESSION_THROUGHPUT_SAMPLE_INTERVAL_MS}')." >&2
  exit 2
fi

if ! [[ "${BP_WAIT_TIMEOUT_MS}" =~ ^[1-9][0-9]*$ ]]; then
  echo "[H6B2] ERROR: H6B2_BP_WAIT_TIMEOUT_MS must be a positive integer (got '${BP_WAIT_TIMEOUT_MS}')." >&2
  exit 2
fi
if ! [[ "${SHIM_READ_MISS_TIMEOUT_MS}" =~ ^[1-9][0-9]*$ ]]; then
  echo "[H6B2] ERROR: H6B2_SHIM_READ_MISS_TIMEOUT_MS must be a positive integer (got '${SHIM_READ_MISS_TIMEOUT_MS}')." >&2
  exit 2
fi
if ! [[ "${MIN_FREE_GIB}" =~ ^[0-9]+$ ]]; then
  echo "[H6B2] ERROR: H6B2_MIN_FREE_GIB must be a non-negative integer (got '${MIN_FREE_GIB}')." >&2
  exit 2
fi

if ! [[ "${FAULT_INJECT_AT_SEC}" =~ ^[1-9][0-9]*$ ]]; then
  echo "[H6B2] ERROR: H6B2_FAULT_INJECT_AT_SEC must be a positive integer (got '${FAULT_INJECT_AT_SEC}')." >&2
  exit 2
fi
FAULT_INJECT_SCHEDULE_CSV="$(parse_fault_inject_schedule "${FAULT_INJECT_AT_SECS_RAW}" "${TARGET_SEC}" "${LONGRUN_RECOVERY_ENABLE}")"
parse_schedule_rc=$?
if [[ "${parse_schedule_rc}" -ne 0 ]]; then
  exit "${parse_schedule_rc}"
fi
IFS=',' read -r -a FAULT_INJECT_SCHEDULE <<< "${FAULT_INJECT_SCHEDULE_CSV}"
FAULT_INJECT_COUNT="${#FAULT_INJECT_SCHEDULE[@]}"
if (( FAULT_INJECT_COUNT <= 0 )); then
  echo "[H6B2] ERROR: H6B2_FAULT_INJECT_AT_SECS produced an empty schedule." >&2
  exit 2
fi
FAULT_INJECT_AT_SEC="${FAULT_INJECT_SCHEDULE[0]}"
if [[ "${LONGRUN_RECOVERY_ENABLE}" != '1' ]] && (( FAULT_INJECT_COUNT != 1 )); then
  echo "[H6B2] ERROR: multiple H6B2_FAULT_INJECT_AT_SECS values require H6B2_LONGRUN_RECOVERY_ENABLE=1." >&2
  exit 2
fi

if [[ -z "${SINGLE_SESSION_BENCH_TIMEOUT}" ]]; then
  if [[ "${LONGRUN_RECOVERY_ENABLE}" == '1' ]]; then
    SINGLE_SESSION_BENCH_TIMEOUT=$((TARGET_SEC + (FAULT_INJECT_COUNT * LONGRUN_RECOVERY_RECOVER_TIMEOUT_SEC) + 120))
  else
    SINGLE_SESSION_BENCH_TIMEOUT=120
  fi
fi

if ! [[ "${SINGLE_SESSION_BENCH_TIMEOUT}" =~ ^[1-9][0-9]*$ ]]; then
  echo "[H6B2] ERROR: H6B2_SINGLE_SESSION_BENCH_TIMEOUT must be a positive integer (got '${SINGLE_SESSION_BENCH_TIMEOUT}')." >&2
  exit 2
fi

if ! [[ "${PRESSURE_EVIDENCE_WINDOW_SEC}" =~ ^[1-9][0-9]*$ ]]; then
  echo "[H6B2] ERROR: H6B2_PRESSURE_EVIDENCE_WINDOW_SEC must be a positive integer (got '${PRESSURE_EVIDENCE_WINDOW_SEC}')." >&2
  exit 2
fi

if ! [[ "${DURABLE_PREFLIGHT_HEADROOM_PCT}" =~ ^[1-9][0-9]*$ ]]; then
  echo "[H6B2] ERROR: H6B2_DURABLE_PREFLIGHT_HEADROOM_PCT must be a positive integer (got '${DURABLE_PREFLIGHT_HEADROOM_PCT}')." >&2
  exit 2
fi

if [[ -n "${DURABLE_PREFLIGHT_EXPECTED_ACCEPTED_BYTES_OVERRIDE}" ]] && ! [[ "${DURABLE_PREFLIGHT_EXPECTED_ACCEPTED_BYTES_OVERRIDE}" =~ ^[0-9]+$ ]]; then
  echo "[H6B2] ERROR: H6B2_DURABLE_PREFLIGHT_EXPECTED_ACCEPTED_BYTES must be an unsigned integer when set (got '${DURABLE_PREFLIGHT_EXPECTED_ACCEPTED_BYTES_OVERRIDE}')." >&2
  exit 2
fi

if [[ "${RUN_PURPOSE}" != "terminal_long_window" && "${RUN_PURPOSE}" != "preflight_precheck" ]]; then
  echo "[H6B2] ERROR: unsupported H6B2_RUN_PURPOSE='${RUN_PURPOSE}' (allowed: terminal_long_window|preflight_precheck)." >&2
  exit 2
fi

if [[ "${EXEC_MODEL}" == 'single_session_soak' && "${RUN_PURPOSE}" == 'terminal_long_window' ]]; then
  RUNTIME_GUARD_ENABLED=1
  RUNTIME_GUARD_STATUS='ARMED'
else
  RUNTIME_GUARD_STATUS='DISABLED_EXEC_MODEL_OR_RUN_PURPOSE'
fi

declare -a CASE_NAMES=()
declare -a CASE_TIMEOUTS=()
declare -a CASE_CMDS=()

add_case() {
  CASE_NAMES+=("$1")
  CASE_TIMEOUTS+=("$2")
  CASE_CMDS+=("$3")
}

if [[ "${CASE_SET}" == "smoke" ]]; then
  add_case "read_miss_gating" 240 "READ_MISS_MODE=gating bash tests/scripts/test_read_miss_rollback.sh"
  add_case "read_miss_stress" 420 "READ_MISS_MODE=gating READ_MISS_STRESS_ROUNDS=${STRESS_ROUNDS} bash tests/scripts/test_read_miss_rollback_stress.sh"
  add_case "recovery_auto" 420 "bash tests/scripts/test_recovery_auto.sh"
else
  add_case "read_miss_gating" 240 "READ_MISS_MODE=gating bash tests/scripts/test_read_miss_rollback.sh"
  add_case "read_miss_stress" 420 "READ_MISS_MODE=gating READ_MISS_STRESS_ROUNDS=${STRESS_ROUNDS} bash tests/scripts/test_read_miss_rollback_stress.sh"
  add_case "recovery_auto" 420 "bash tests/scripts/test_recovery_auto.sh"
  add_case "backpressure_guard" 300 "bash tests/scripts/test_backpressure_guard.sh"
  add_case "crc32_guard" 240 "bash tests/scripts/test_crc32_guard.sh"
fi

log() {
  local msg="$1"
  local ts
  ts="$(date '+%Y-%m-%d %H:%M:%S %Z')"
  echo "[${ts}] ${msg}" | tee -a "${TRACE_LOG}"
}

extract_result_token() {
  local line="$1"
  local key="$2"
  printf '%s
' "${line}" | awk -v want="${key}" '{for (i = 1; i <= NF; ++i) { split($i, kv, "="); if (kv[1] == want) { print kv[2]; exit } }}'
}

normalize_float_token() {
  local value="$1"
  awk -v value="${value}" 'BEGIN {
    if (value ~ /^[-+]?[0-9]+([.][0-9]+)?([eE][-+]?[0-9]+)?$/) {
      printf "%.6f", value + 0
    }
  }'
}

normalize_uint_token() {
  local value="$1"
  if [[ "${value}" =~ ^[0-9]+$ ]]; then
    printf '%s
' "${value}"
  fi
}

round_up_div_u64() {
  local numerator="$1"
  local denominator="$2"
  awk -v n="${numerator}" -v d="${denominator}" 'BEGIN {
    if (n !~ /^[0-9]+$/ || d !~ /^[1-9][0-9]*$/) {
      print 0;
      exit;
    }
    printf "%.0f\n", int((n + d - 1) / d);
  }'
}

mul_u64() {
  local left="$1"
  local right="$2"
  awk -v l="${left}" -v r="${right}" 'BEGIN {
    if (l !~ /^[0-9]+$/ || r !~ /^[0-9]+$/) {
      print 0;
      exit;
    }
    printf "%.0f\n", l * r;
  }'
}

file_size_bytes() {
  local path="$1"
  if [[ ! -e "${path}" ]]; then
    printf '%s\n' '0'
    return 0
  fi
  stat -c '%s' "${path}" 2>/dev/null || printf '%s\n' '0'
}

wal_segment_allocated_bytes() {
  local wal_path="$1"
  local parent prefix total size
  total=0
  if [[ -e "${wal_path}" ]]; then
    size="$(file_size_bytes "${wal_path}")"
    if [[ "${size}" =~ ^[0-9]+$ ]]; then
      total=$((total + size))
    fi
  fi

  parent="$(dirname "${wal_path}")"
  prefix="$(basename "${wal_path}").seg."
  if [[ -d "${parent}" ]]; then
    while IFS= read -r segment_path; do
      [[ -n "${segment_path}" ]] || continue
      size="$(file_size_bytes "${segment_path}")"
      if [[ "${size}" =~ ^[0-9]+$ ]]; then
        total=$((total + size))
      fi
    done < <(find "${parent}" -maxdepth 1 -type f -name "${prefix}*" 2>/dev/null | sort)
  fi
  printf '%s\n' "${total}"
}

wal_segment_logical_bytes() {
  local wal_path="$1"
  python3 - "${wal_path}" <<'PY'
import pathlib
import re
import sys

wal_path = pathlib.Path(sys.argv[1])
parent = wal_path.parent if str(wal_path.parent) else pathlib.Path(".")
prefix = wal_path.name + ".seg."
segments = []
if wal_path.exists():
    try:
        segments.append((0, wal_path.stat().st_size))
    except OSError:
        pass
if parent.exists():
    pattern = re.compile(r"^" + re.escape(prefix) + r"([1-9][0-9]*)$")
    for child in parent.iterdir():
        match = pattern.match(child.name)
        if not match:
            continue
        try:
            segments.append((int(match.group(1)), child.stat().st_size))
        except OSError:
            continue
logical = 0
for base, size in segments:
    logical = max(logical, base + size)
print(logical)
PY
}

df_available_bytes_for_path() {
  local path="$1"
  local existing_path
  existing_path="${path}"
  while [[ ! -e "${existing_path}" ]]; do
    local parent
    parent="$(dirname "${existing_path}")"
    if [[ "${parent}" == "${existing_path}" ]]; then
      break
    fi
    existing_path="${parent}"
  done
  df -Pk "${existing_path}" 2>/dev/null | awk 'NR == 2 && $4 ~ /^[0-9]+$/ { printf "%.0f\n", $4 * 1024 }'
}

bench_expected_write_bytes_per_round() {
  local io_size block_count op_count read_pct steady_write_ops prefill_bytes steady_write_bytes total_write_bytes

  case "${SINGLE_SESSION_BENCH_WORKLOAD}" in
    sequential|w2_small_random_seek)
      printf '%s\n' "${SINGLE_SESSION_BENCH_TOTAL_BYTES}"
      return 0
      ;;
    random64k)
      io_size="${SINGLE_SESSION_BENCH_IO_SIZE_BYTES:-65536}"
      block_count="$(round_up_div_u64 "${SINGLE_SESSION_BENCH_TOTAL_BYTES}" "${io_size}")"
      op_count="$((SINGLE_SESSION_BENCH_TOTAL_BYTES / io_size))"
      if (( op_count < 1 )); then
        op_count=1
      fi
      prefill_bytes="$(mul_u64 "${block_count}" "${io_size}")"
      steady_write_ops="$(((op_count + 1) / 2))"
      steady_write_bytes="$(mul_u64 "${steady_write_ops}" "${io_size}")"
      printf '%s\n' "$((prefill_bytes + steady_write_bytes))"
      return 0
      ;;
    mixed)
      io_size="${SINGLE_SESSION_BENCH_IO_SIZE_BYTES:-65536}"
      block_count="$(round_up_div_u64 "${SINGLE_SESSION_BENCH_TOTAL_BYTES}" "${io_size}")"
      prefill_bytes="$(mul_u64 "${block_count}" "${io_size}")"
      if [[ -n "${SINGLE_SESSION_BENCH_DURATION_SEC}" ]]; then
        total_write_bytes="${SINGLE_SESSION_BENCH_TOTAL_BYTES}"
      else
        op_count="$((SINGLE_SESSION_BENCH_TOTAL_BYTES / io_size))"
        if (( op_count < 1 )); then
          op_count=1
        fi
        read_pct="${SINGLE_SESSION_BENCH_MIXED_READ_PCT:-25}"
        if ! [[ "${read_pct}" =~ ^[0-9]+$ ]]; then
          read_pct=25
        fi
        if (( read_pct > 100 )); then
          read_pct=100
        fi
        steady_write_ops="$(((op_count * (100 - read_pct) + 99) / 100))"
        steady_write_bytes="$(mul_u64 "${steady_write_ops}" "${io_size}")"
        total_write_bytes="$((prefill_bytes + steady_write_bytes))"
      fi
      printf '%s\n' "${total_write_bytes}"
      return 0
      ;;
    *)
      printf '%s\n' "${SINGLE_SESSION_BENCH_TOTAL_BYTES}"
      return 0
      ;;
  esac
}

durable_store_expected_accepted_bytes() {
  if [[ -n "${DURABLE_PREFLIGHT_EXPECTED_ACCEPTED_BYTES_OVERRIDE}" ]]; then
    printf '%s\n' "${DURABLE_PREFLIGHT_EXPECTED_ACCEPTED_BYTES_OVERRIDE}"
    return 0
  fi

  if [[ "${SINGLE_SESSION_BENCH_ENABLE}" != '1' ]]; then
    printf '%s\n' '0'
    return 0
  fi

  if [[ -n "${SINGLE_SESSION_BENCH_DURATION_SEC}" && "${WAL_RETENTION_MODE}" == 'append_only' ]]; then
    printf '%s\n' 'UNKNOWN'
    return 0
  fi

  local per_round loop_interval estimated_rounds
  per_round="$(bench_expected_write_bytes_per_round)"
  loop_interval="${SINGLE_SESSION_LOOP_INTERVAL_SEC:-1}"
  if ! [[ "${loop_interval}" =~ ^[1-9][0-9]*$ ]]; then
    loop_interval=1
  fi
  estimated_rounds=$(((TARGET_SEC + loop_interval - 1) / loop_interval + 1))
  if (( estimated_rounds < 1 )); then
    estimated_rounds=1
  fi
  mul_u64 "${per_round}" "${estimated_rounds}"
}

durable_store_required_bytes() {
  local expected_bytes="$1"
  local headroom_pct="$2"
  if [[ "${WAL_RETENTION_MODE}" == 'bounded' ]]; then
    printf '%s\n' '0'
    return 0
  fi
  awk -v expected="${expected_bytes}" -v pct="${headroom_pct}" 'BEGIN {
    if (expected !~ /^[0-9]+$/ || pct !~ /^[1-9][0-9]*$/) {
      print 0;
      exit;
    }
    printf "%.0f\n", int((expected * pct + 99) / 100);
  }'
}

longrun_durable_store_preflight() {
  if [[ "${EXEC_MODEL}" != 'single_session_soak' || "${RUN_PURPOSE}" != 'terminal_long_window' ]]; then
    DURABLE_PREFLIGHT_OK=1
    DURABLE_PREFLIGHT_REASON='SKIPPED_NON_LONGRUN'
    DURABLE_PREFLIGHT_EXPECTED_ACCEPTED_BYTES=0
    DURABLE_PREFLIGHT_REQUIRED_BYTES=0
    DURABLE_PREFLIGHT_AVAILABLE_BYTES="$(df_available_bytes_for_path "${RUN_DIR}")"
    if [[ -z "${DURABLE_PREFLIGHT_AVAILABLE_BYTES}" ]] || ! [[ "${DURABLE_PREFLIGHT_AVAILABLE_BYTES}" =~ ^[0-9]+$ ]]; then
      DURABLE_PREFLIGHT_AVAILABLE_BYTES=0
    fi
    log '__H6B2_DURABLE_PREFLIGHT_OK=1'
    log '__H6B2_DURABLE_PREFLIGHT_REASON=SKIPPED_NON_LONGRUN'
    return 0
  fi

  DURABLE_PREFLIGHT_EXPECTED_ACCEPTED_BYTES="$(durable_store_expected_accepted_bytes)"
  if [[ "${DURABLE_PREFLIGHT_EXPECTED_ACCEPTED_BYTES}" == 'UNKNOWN' ]]; then
    DURABLE_PREFLIGHT_EXPECTED_ACCEPTED_BYTES=0
    DURABLE_PREFLIGHT_REQUIRED_BYTES=0
    DURABLE_PREFLIGHT_AVAILABLE_BYTES="$(df_available_bytes_for_path "${RUN_DIR}")"
    if [[ -z "${DURABLE_PREFLIGHT_AVAILABLE_BYTES}" ]] || ! [[ "${DURABLE_PREFLIGHT_AVAILABLE_BYTES}" =~ ^[0-9]+$ ]]; then
      DURABLE_PREFLIGHT_AVAILABLE_BYTES=0
    fi
    DURABLE_PREFLIGHT_OK=0
    DURABLE_PREFLIGHT_REASON='duration_bench_requires_explicit_durable_capacity'
    log '__H6B2_DURABLE_PREFLIGHT_OK=0'
    log "__H6B2_DURABLE_PREFLIGHT_REASON=${DURABLE_PREFLIGHT_REASON}"
    log '__SKIP_STEP=longrun_durable_store_preflight'
    return 1
  fi
  DURABLE_PREFLIGHT_REQUIRED_BYTES="$(durable_store_required_bytes "${DURABLE_PREFLIGHT_EXPECTED_ACCEPTED_BYTES}" "${DURABLE_PREFLIGHT_HEADROOM_PCT}")"
  DURABLE_PREFLIGHT_AVAILABLE_BYTES="$(df_available_bytes_for_path "${RUN_DIR}")"
  if [[ -z "${DURABLE_PREFLIGHT_AVAILABLE_BYTES}" ]] || ! [[ "${DURABLE_PREFLIGHT_AVAILABLE_BYTES}" =~ ^[0-9]+$ ]]; then
    DURABLE_PREFLIGHT_AVAILABLE_BYTES=0
    DURABLE_PREFLIGHT_OK=0
    DURABLE_PREFLIGHT_REASON='durable_store_df_unavailable'
    log '__H6B2_DURABLE_PREFLIGHT_OK=0'
    log "__H6B2_DURABLE_PREFLIGHT_REASON=${DURABLE_PREFLIGHT_REASON}"
    return 1
  fi

  log "__H6B2_DURABLE_PREFLIGHT_WAL_RETENTION_MODE=${WAL_RETENTION_MODE}"
  log "__H6B2_DURABLE_PREFLIGHT_EXPECTED_ACCEPTED_BYTES=${DURABLE_PREFLIGHT_EXPECTED_ACCEPTED_BYTES}"
  log "__H6B2_DURABLE_PREFLIGHT_HEADROOM_PCT=${DURABLE_PREFLIGHT_HEADROOM_PCT}"
  log "__H6B2_DURABLE_PREFLIGHT_REQUIRED_BYTES=${DURABLE_PREFLIGHT_REQUIRED_BYTES}"
  log "__H6B2_DURABLE_PREFLIGHT_AVAILABLE_BYTES=${DURABLE_PREFLIGHT_AVAILABLE_BYTES}"

  if [[ "${WAL_RETENTION_MODE}" == 'append_only' ]] && (( DURABLE_PREFLIGHT_AVAILABLE_BYTES < DURABLE_PREFLIGHT_REQUIRED_BYTES )); then
    DURABLE_PREFLIGHT_OK=0
    DURABLE_PREFLIGHT_REASON='insufficient_durable_store_space'
    ENOSPC_BLOCKED_ENV_HIT=1
    log '__H6B2_DURABLE_PREFLIGHT_OK=0'
    log '__H6B2_DURABLE_PREFLIGHT_REASON=insufficient_durable_store_space'
    log "__ENOSPC_CLASSIFIED_AS_BLOCKED_ENV case=longrun_durable_store_preflight available_bytes=${DURABLE_PREFLIGHT_AVAILABLE_BYTES} required_bytes=${DURABLE_PREFLIGHT_REQUIRED_BYTES} expected_accepted_bytes=${DURABLE_PREFLIGHT_EXPECTED_ACCEPTED_BYTES} headroom_pct=${DURABLE_PREFLIGHT_HEADROOM_PCT}"
    return 1
  fi

  DURABLE_PREFLIGHT_OK=1
  DURABLE_PREFLIGHT_REASON='OK'
  log '__H6B2_DURABLE_PREFLIGHT_OK=1'
  log '__H6B2_DURABLE_PREFLIGHT_REASON=OK'
  return 0
}

record_durable_store_evidence() {
  WAL_ALLOCATED_BYTES="$(wal_segment_allocated_bytes "${TACHYON_LOCAL_WAL_PATH}")"
  WAL_LOGICAL_BYTES="$(wal_segment_logical_bytes "${TACHYON_LOCAL_WAL_PATH}")"
  WAL_BYTES="${WAL_ALLOCATED_BYTES}"
  MANIFEST_JOURNAL_BYTES="$(file_size_bytes "${TACHYON_MANIFEST_JOURNAL_PATH}")"
  MANIFEST_PAYLOAD_BYTES="$(file_size_bytes "${MANIFEST_PAYLOAD_STORE_PATH}")"
  if [[ -z "${ACCEPTED_PAYLOAD_BYTES}" ]] || ! [[ "${ACCEPTED_PAYLOAD_BYTES}" =~ ^[0-9]+$ ]]; then
    ACCEPTED_PAYLOAD_BYTES=0
  fi
  MANIFEST_PAYLOAD_TO_ACCEPTED_RATIO="$(awk -v payload="${MANIFEST_PAYLOAD_BYTES}" -v accepted="${ACCEPTED_PAYLOAD_BYTES}" 'BEGIN {
    if (accepted <= 0) {
      printf "0.000000";
    } else {
      printf "%.6f", payload / accepted;
    }
  }')"
  DURABLE_STORE_SUMMARY="wal_bytes=${WAL_BYTES};wal_logical_bytes=${WAL_LOGICAL_BYTES};wal_allocated_bytes=${WAL_ALLOCATED_BYTES};manifest_journal_bytes=${MANIFEST_JOURNAL_BYTES};manifest_payload_bytes=${MANIFEST_PAYLOAD_BYTES};accepted_payload_bytes=${ACCEPTED_PAYLOAD_BYTES};manifest_payload_to_accepted_ratio=${MANIFEST_PAYLOAD_TO_ACCEPTED_RATIO};wal_retention_mode=${WAL_RETENTION_MODE};preflight_ok=${DURABLE_PREFLIGHT_OK};preflight_required_bytes=${DURABLE_PREFLIGHT_REQUIRED_BYTES};preflight_available_bytes=${DURABLE_PREFLIGHT_AVAILABLE_BYTES}"
}

is_plain_float_token() {
  [[ "$1" =~ ^[-+]?[0-9]+([.][0-9]+)?$ ]]
}

single_session_shm_path() {
  local shm_name="$1"
  if [[ -z "${shm_name}" ]] || [[ "${shm_name}" == 'UNSET' ]]; then
    return 1
  fi
  printf '/dev/shm/%s\n' "${shm_name#/}"
}

cleanup_single_session_shm() {
  local shm_name="$1"
  local shm_path cleanup_state

  if [[ -z "${shm_name}" ]] || [[ "${shm_name}" == 'UNSET' ]]; then
    return 0
  fi
  if (( SINGLE_SESSION_SHM_CLEANUP_DONE == 1 )) && [[ "${shm_name}" == "${ACTIVE_SINGLE_SESSION_SHM_NAME:-}" ]]; then
    return 0
  fi

  shm_path="$(single_session_shm_path "${shm_name}")" || return 0
  cleanup_state='not_present'
  if [[ -e "${shm_path}" ]]; then
    if rm -f "${shm_path}" >/dev/null 2>&1; then
      cleanup_state='removed'
    else
      cleanup_state='remove_failed'
    fi
  else
    rm -f "${shm_path}" >/dev/null 2>&1 || true
  fi

  log "single_session_shm_cleanup shm_name=${shm_name} shm_path=${shm_path} result=${cleanup_state}"
  if [[ "${shm_name}" == "${ACTIVE_SINGLE_SESSION_SHM_NAME:-}" ]]; then
    SINGLE_SESSION_SHM_CLEANUP_DONE=1
  fi
}

cleanup_single_session_shm_on_exit() {
  cleanup_single_session_shm "${ACTIVE_SINGLE_SESSION_SHM_NAME:-}"
}

single_session_shm_preflight() {
  local shm_name="$1"
  local shm_path probe_path avail_kb pool_size_bytes required_kb required_kb_raw headroom_pct

  shm_path="$(single_session_shm_path "${shm_name}")" || return 1
  pool_size_bytes="${TACHYON_POOL_SIZE:-}"
  if [[ -n "${pool_size_bytes}" ]] && ! [[ "${pool_size_bytes}" =~ ^[0-9]+$ ]]; then
    pool_size_bytes="$(numfmt --from=auto "${pool_size_bytes}" 2>/dev/null || true)"
  fi
  if [[ -z "${pool_size_bytes}" ]] || ! [[ "${pool_size_bytes}" =~ ^[0-9]+$ ]]; then
    log '__H6B2_SHM_PREFLIGHT_OK=0'
    log '__H6B2_SHM_PREFLIGHT_REASON=invalid_pool_size'
    log "__H6B2_SHM_PREFLIGHT_TACHYON_POOL_SIZE=${TACHYON_POOL_SIZE:-UNSET}"
    log '__SKIP_STEP=shm_capacity_preflight'
    return 1
  fi

  headroom_pct="${SHM_PREFLIGHT_HEADROOM_PCT:-}"
  if [[ -z "${headroom_pct}" ]] || ! [[ "${headroom_pct}" =~ ^[1-9][0-9]*$ ]]; then
    log '__H6B2_SHM_PREFLIGHT_OK=0'
    log '__H6B2_SHM_PREFLIGHT_REASON=invalid_headroom_pct'
    log "__H6B2_SHM_PREFLIGHT_HEADROOM_PCT_RAW=${SHM_PREFLIGHT_HEADROOM_PCT:-UNSET}"
    log '__SKIP_STEP=shm_capacity_preflight'
    return 1
  fi

  probe_path="/dev/shm/h6b2_single_probe_${RUN_ID}_$$"
  if ! ( : > "${probe_path}" ) 2>/dev/null; then
    log '__H6B2_SHM_PREFLIGHT_OK=0'
    log '__H6B2_SHM_PREFLIGHT_REASON=shm_preflight_rw'
    log '__SKIP_STEP=shm_preflight_rw'
    return 1
  fi
  rm -f "${probe_path}" >/dev/null 2>&1 || true

  avail_kb="$(df -Pk /dev/shm 2>/dev/null | awk 'NR==2 { print $4 }')"
  if [[ -z "${avail_kb}" ]] || ! [[ "${avail_kb}" =~ ^[0-9]+$ ]]; then
    log '__H6B2_SHM_PREFLIGHT_OK=0'
    log '__H6B2_SHM_PREFLIGHT_REASON=shm_df_unavailable'
    return 1
  fi

  required_kb_raw=$(((pool_size_bytes + 1023) / 1024))
  required_kb=$(((required_kb_raw * headroom_pct + 99) / 100))
  log "__H6B2_SHM_PREFLIGHT_SHM_NAME=${shm_name}"
  log "__H6B2_SHM_PREFLIGHT_SHM_PATH=${shm_path}"
  log "__H6B2_SHM_PREFLIGHT_AVAILABLE_KB=${avail_kb}"
  log "__H6B2_SHM_PREFLIGHT_REQUIRED_RAW_KB=${required_kb_raw}"
  log "__H6B2_SHM_PREFLIGHT_HEADROOM_PCT=${headroom_pct}"
  log "__H6B2_SHM_PREFLIGHT_REQUIRED_KB=${required_kb}"
  if (( avail_kb < required_kb )); then
    ENOSPC_BLOCKED_ENV_HIT=1
    log '__H6B2_SHM_PREFLIGHT_OK=0'
    log '__H6B2_SHM_PREFLIGHT_REASON=insufficient_dev_shm_space'
    log '__SKIP_STEP=shm_capacity_preflight'
    log "__ENOSPC_CLASSIFIED_AS_BLOCKED_ENV case=single_session_preflight shm_name=${shm_name} available_kb=${avail_kb} required_kb=${required_kb} required_raw_kb=${required_kb_raw} headroom_pct=${headroom_pct}"
    return 1
  fi

  log '__H6B2_SHM_PREFLIGHT_OK=1'
  log '__H6B2_SHM_PREFLIGHT_REASON=OK'
  return 0
}

run_single_session_shm_janitor() {
  local janitor_script='./tests/scripts/cleanup_stale_shm.sh'
  local janitor_rc age_sec janitor_status

  age_sec="${H6B2_SHM_JANITOR_AGE_SEC:-900}"
  : > "${SHM_JANITOR_LOG}"
  rm -f "${SHM_JANITOR_REPORT_FILE}" >/dev/null 2>&1 || true
  log "__H6B2_SHM_JANITOR_SCRIPT=${janitor_script}"
  log "__H6B2_SHM_JANITOR_REPORT=${SHM_JANITOR_REPORT_FILE}"
  log "__H6B2_SHM_JANITOR_LOG=${SHM_JANITOR_LOG}"
  log "__H6B2_SHM_JANITOR_AGE_SEC=${age_sec}"
  log '__H6B2_SHM_JANITOR_PREFIXES=tachyon_h6b2_single_,tachyon_shm_pool_thesis_suite_'

  if [[ ! -f "${janitor_script}" ]]; then
    log '__H6B2_SHM_JANITOR_OK=0'
    log '__H6B2_SHM_JANITOR_REASON=script_missing'
    log '__SKIP_STEP=shm_janitor'
    return 1
  fi

  timeout 120 bash "${janitor_script}" \
    --prefix 'tachyon_h6b2_single_' \
    --prefix 'tachyon_shm_pool_thesis_suite_' \
    --age-sec "${age_sec}" \
    --report "${SHM_JANITOR_REPORT_FILE}" \
    >"${SHM_JANITOR_LOG}" 2>&1
  janitor_rc=$?
  log "__H6B2_SHM_JANITOR_RC=${janitor_rc}"
  if [[ "${janitor_rc}" -ne 0 ]]; then
    log '__H6B2_SHM_JANITOR_OK=0'
    log '__H6B2_SHM_JANITOR_REASON=command_failed'
    log '__SKIP_STEP=shm_janitor'
    return 1
  fi

  if [[ ! -f "${SHM_JANITOR_REPORT_FILE}" ]]; then
    log '__H6B2_SHM_JANITOR_OK=0'
    log '__H6B2_SHM_JANITOR_REASON=report_missing'
    log '__SKIP_STEP=shm_janitor'
    return 1
  fi

  janitor_status="$(read_kv_file "${SHM_JANITOR_REPORT_FILE}" 'SHM_JANITOR_STATUS' '')"
  if [[ -z "${janitor_status}" ]]; then
    log '__H6B2_SHM_JANITOR_OK=0'
    log '__H6B2_SHM_JANITOR_REASON=status_missing'
    log '__SKIP_STEP=shm_janitor'
    return 1
  fi

  log "__H6B2_SHM_JANITOR_STATUS=${janitor_status}"
  log '__H6B2_SHM_JANITOR_OK=1'
  log '__H6B2_SHM_JANITOR_REASON=OK'
  return 0
}

resolve_fd_target() {
  local fd="$1"
  local raw_target='UNKNOWN'
  raw_target="$(readlink -f "/proc/$$/fd/${fd}" 2>/dev/null || readlink "/proc/$$/fd/${fd}" 2>/dev/null || true)"
  if [[ -z "${raw_target}" ]]; then
    raw_target='UNKNOWN'
  fi
  printf '%s\n' "${raw_target}"
}

read_kv_file() {
  local file="$1"
  local key="$2"
  local fallback="$3"
  local value
  value="$(awk -F '=' -v k="${key}" '$1 == k { print substr($0, index($0, "=") + 1); exit }' "${file}" 2>/dev/null)"
  if [[ -z "${value}" ]]; then
    value="${fallback}"
  fi
  printf '%s\n' "${value}"
}

json_escape_string() {
  python3 - "$1" <<'PY'
import json
import sys
print(json.dumps(sys.argv[1], ensure_ascii=True)[1:-1])
PY
}

pid_file_value() {
  local file="$1"
  local fallback="${2:-}"
  local value

  if [[ -f "${file}" ]]; then
    value="$(tr -d '[:space:]' < "${file}" 2>/dev/null || true)"
  else
    value=''
  fi
  if [[ -z "${value}" ]]; then
    value="${fallback}"
  fi
  printf '%s\n' "${value}"
}

runtime_guard_summary_value() {
  printf 'status=%s;enabled=%s;sample_count=%s;triggered=%s;trigger_round=%s;last_abnormal_sample=%s;consecutive_abnormal_samples=%s;last_free_pages=%s;last_mpu_queue_pending=%s;last_write_amplification=%s;last_dirty_write_amplification=%s;last_upload_part_requests_delta=%s;last_emergency_finalize_total_delta=%s;last_range_get_requests_delta=%s;last_worker_bp_enter_delta=%s;last_worker_bp_timeout_delta=%s;last_bench_bp_enter_delta=%s;last_bench_bp_timeout_delta=%s;last_mechanism_reason_tag=%s;reason=%s\n' \
    "${RUNTIME_GUARD_STATUS}" "${RUNTIME_GUARD_ENABLED}" "${RUNTIME_GUARD_SAMPLE_COUNT}" \
    "${RUNTIME_GUARD_TRIGGERED}" "${RUNTIME_GUARD_TRIGGER_ROUND}" "${RUNTIME_GUARD_LAST_ABNORMAL_SAMPLE}" \
    "${RUNTIME_GUARD_CONSECUTIVE_ABNORMAL_SAMPLES}" "${RUNTIME_GUARD_LAST_FREE_PAGES}" \
    "${RUNTIME_GUARD_LAST_MPU_QUEUE_PENDING}" "${RUNTIME_GUARD_LAST_WRITE_AMPLIFICATION}" \
    "${RUNTIME_GUARD_LAST_DIRTY_WRITE_AMPLIFICATION}" \
    "${RUNTIME_GUARD_LAST_UPLOAD_PART_REQUESTS_DELTA}" "${RUNTIME_GUARD_LAST_EMERGENCY_FINALIZE_TOTAL_DELTA}" \
    "${RUNTIME_GUARD_LAST_RANGE_GET_REQUESTS_DELTA}" "${RUNTIME_GUARD_LAST_WORKER_BP_ENTER_DELTA}" \
    "${RUNTIME_GUARD_LAST_WORKER_BP_TIMEOUT_DELTA}" "${RUNTIME_GUARD_LAST_BENCH_BP_ENTER_DELTA}" \
    "${RUNTIME_GUARD_LAST_BENCH_BP_TIMEOUT_DELTA}" "${RUNTIME_GUARD_LAST_MECHANISM_REASON_TAG}" \
    "${RUNTIME_GUARD_REASON}"
}

write_runtime_guard_state() {
  local runtime_guard_pid_value
  runtime_guard_pid_value="$(pid_file_value "${RUNTIME_GUARD_PID_FILE}" "${RUNTIME_GUARD_PID}")"
  cat > "${RUNTIME_GUARD_FILE}.tmp" <<EOF_RUNTIME_GUARD
RUN_ID=${RUN_ID}
RUN_DIR=${RUN_DIR}
ENABLED=${RUNTIME_GUARD_ENABLED}
STATUS=${RUNTIME_GUARD_STATUS}
SAMPLE_INTERVAL_SEC=${RUNTIME_GUARD_SAMPLE_INTERVAL_SEC}
SAMPLE_COUNT=${RUNTIME_GUARD_SAMPLE_COUNT}
CONSECUTIVE_ABNORMAL_SAMPLES=${RUNTIME_GUARD_CONSECUTIVE_ABNORMAL_SAMPLES}
LAST_ABNORMAL_SAMPLE=${RUNTIME_GUARD_LAST_ABNORMAL_SAMPLE}
TRIGGERED=${RUNTIME_GUARD_TRIGGERED}
TRIGGER_ROUND=${RUNTIME_GUARD_TRIGGER_ROUND}
TRIGGER_POOL_SAMPLE_EPOCH=${RUNTIME_GUARD_TRIGGER_POOL_SAMPLE_EPOCH}
TRIGGER_MECHANISM_SAMPLE_EPOCH=${RUNTIME_GUARD_TRIGGER_MECHANISM_SAMPLE_EPOCH}
LAST_POOL_SAMPLE_EPOCH=${RUNTIME_GUARD_LAST_POOL_SAMPLE_EPOCH}
LAST_POOL_SAMPLE_UTC=${RUNTIME_GUARD_LAST_POOL_SAMPLE_UTC}
LAST_MECHANISM_ROUND=${RUNTIME_GUARD_LAST_MECHANISM_ROUND}
LAST_MECHANISM_SAMPLE_EPOCH=${RUNTIME_GUARD_LAST_MECHANISM_SAMPLE_EPOCH}
LAST_MECHANISM_SAMPLE_UTC=${RUNTIME_GUARD_LAST_MECHANISM_SAMPLE_UTC}
LAST_FREE_PAGES=${RUNTIME_GUARD_LAST_FREE_PAGES}
LAST_MPU_QUEUE_PENDING=${RUNTIME_GUARD_LAST_MPU_QUEUE_PENDING}
LAST_WRITE_AMPLIFICATION=${RUNTIME_GUARD_LAST_WRITE_AMPLIFICATION}
LAST_DIRTY_WRITE_AMPLIFICATION=${RUNTIME_GUARD_LAST_DIRTY_WRITE_AMPLIFICATION}
LAST_UPLOAD_PART_REQUESTS_DELTA=${RUNTIME_GUARD_LAST_UPLOAD_PART_REQUESTS_DELTA}
LAST_EMERGENCY_FINALIZE_TOTAL_DELTA=${RUNTIME_GUARD_LAST_EMERGENCY_FINALIZE_TOTAL_DELTA}
LAST_RANGE_GET_REQUESTS_TOTAL=${RUNTIME_GUARD_LAST_RANGE_GET_REQUESTS_TOTAL}
LAST_RANGE_GET_REQUESTS_DELTA=${RUNTIME_GUARD_LAST_RANGE_GET_REQUESTS_DELTA}
LAST_WORKER_BP_ENTER_TOTAL=${RUNTIME_GUARD_LAST_WORKER_BP_ENTER_TOTAL}
LAST_WORKER_BP_ENTER_DELTA=${RUNTIME_GUARD_LAST_WORKER_BP_ENTER_DELTA}
LAST_WORKER_BP_TIMEOUT_TOTAL=${RUNTIME_GUARD_LAST_WORKER_BP_TIMEOUT_TOTAL}
LAST_WORKER_BP_TIMEOUT_DELTA=${RUNTIME_GUARD_LAST_WORKER_BP_TIMEOUT_DELTA}
LAST_BENCH_BP_ENTER_COUNT=${RUNTIME_GUARD_LAST_BENCH_BP_ENTER_COUNT}
LAST_BENCH_BP_ENTER_DELTA=${RUNTIME_GUARD_LAST_BENCH_BP_ENTER_DELTA}
LAST_BENCH_BP_TIMEOUT_COUNT=${RUNTIME_GUARD_LAST_BENCH_BP_TIMEOUT_COUNT}
LAST_BENCH_BP_TIMEOUT_DELTA=${RUNTIME_GUARD_LAST_BENCH_BP_TIMEOUT_DELTA}
LAST_MECHANISM_REASON_TAG=${RUNTIME_GUARD_LAST_MECHANISM_REASON_TAG}
REASON=${RUNTIME_GUARD_REASON}
TIMESERIES_FILE=${RUNTIME_GUARD_TIMESERIES_FILE}
PID_FILE=${RUNTIME_GUARD_PID_FILE}
PID=${runtime_guard_pid_value}
WORKER_PID_FILE=${WORKER_PID_FILE}
SUMMARY=$(runtime_guard_summary_value)
EOF_RUNTIME_GUARD
  mv "${RUNTIME_GUARD_FILE}.tmp" "${RUNTIME_GUARD_FILE}"
}

sync_runtime_guard_state() {
  RUNTIME_GUARD_ENABLED="$(read_kv_file "${RUNTIME_GUARD_FILE}" 'ENABLED' "${RUNTIME_GUARD_ENABLED}")"
  RUNTIME_GUARD_STATUS="$(read_kv_file "${RUNTIME_GUARD_FILE}" 'STATUS' "${RUNTIME_GUARD_STATUS}")"
  RUNTIME_GUARD_PID="$(pid_file_value "${RUNTIME_GUARD_PID_FILE}" "$(read_kv_file "${RUNTIME_GUARD_FILE}" 'PID' "${RUNTIME_GUARD_PID}")")"
  RUNTIME_GUARD_SAMPLE_COUNT="$(read_kv_file "${RUNTIME_GUARD_FILE}" 'SAMPLE_COUNT' "${RUNTIME_GUARD_SAMPLE_COUNT}")"
  RUNTIME_GUARD_CONSECUTIVE_ABNORMAL_SAMPLES="$(read_kv_file "${RUNTIME_GUARD_FILE}" 'CONSECUTIVE_ABNORMAL_SAMPLES' "${RUNTIME_GUARD_CONSECUTIVE_ABNORMAL_SAMPLES}")"
  RUNTIME_GUARD_LAST_ABNORMAL_SAMPLE="$(read_kv_file "${RUNTIME_GUARD_FILE}" 'LAST_ABNORMAL_SAMPLE' "${RUNTIME_GUARD_LAST_ABNORMAL_SAMPLE}")"
  RUNTIME_GUARD_TRIGGERED="$(read_kv_file "${RUNTIME_GUARD_FILE}" 'TRIGGERED' "${RUNTIME_GUARD_TRIGGERED}")"
  RUNTIME_GUARD_TRIGGER_ROUND="$(read_kv_file "${RUNTIME_GUARD_FILE}" 'TRIGGER_ROUND' "${RUNTIME_GUARD_TRIGGER_ROUND}")"
  RUNTIME_GUARD_TRIGGER_POOL_SAMPLE_EPOCH="$(read_kv_file "${RUNTIME_GUARD_FILE}" 'TRIGGER_POOL_SAMPLE_EPOCH' "${RUNTIME_GUARD_TRIGGER_POOL_SAMPLE_EPOCH}")"
  RUNTIME_GUARD_TRIGGER_MECHANISM_SAMPLE_EPOCH="$(read_kv_file "${RUNTIME_GUARD_FILE}" 'TRIGGER_MECHANISM_SAMPLE_EPOCH' "${RUNTIME_GUARD_TRIGGER_MECHANISM_SAMPLE_EPOCH}")"
  RUNTIME_GUARD_LAST_POOL_SAMPLE_EPOCH="$(read_kv_file "${RUNTIME_GUARD_FILE}" 'LAST_POOL_SAMPLE_EPOCH' "${RUNTIME_GUARD_LAST_POOL_SAMPLE_EPOCH}")"
  RUNTIME_GUARD_LAST_POOL_SAMPLE_UTC="$(read_kv_file "${RUNTIME_GUARD_FILE}" 'LAST_POOL_SAMPLE_UTC' "${RUNTIME_GUARD_LAST_POOL_SAMPLE_UTC}")"
  RUNTIME_GUARD_LAST_MECHANISM_ROUND="$(read_kv_file "${RUNTIME_GUARD_FILE}" 'LAST_MECHANISM_ROUND' "${RUNTIME_GUARD_LAST_MECHANISM_ROUND}")"
  RUNTIME_GUARD_LAST_MECHANISM_SAMPLE_EPOCH="$(read_kv_file "${RUNTIME_GUARD_FILE}" 'LAST_MECHANISM_SAMPLE_EPOCH' "${RUNTIME_GUARD_LAST_MECHANISM_SAMPLE_EPOCH}")"
  RUNTIME_GUARD_LAST_MECHANISM_SAMPLE_UTC="$(read_kv_file "${RUNTIME_GUARD_FILE}" 'LAST_MECHANISM_SAMPLE_UTC' "${RUNTIME_GUARD_LAST_MECHANISM_SAMPLE_UTC}")"
  RUNTIME_GUARD_LAST_FREE_PAGES="$(read_kv_file "${RUNTIME_GUARD_FILE}" 'LAST_FREE_PAGES' "${RUNTIME_GUARD_LAST_FREE_PAGES}")"
  RUNTIME_GUARD_LAST_MPU_QUEUE_PENDING="$(read_kv_file "${RUNTIME_GUARD_FILE}" 'LAST_MPU_QUEUE_PENDING' "${RUNTIME_GUARD_LAST_MPU_QUEUE_PENDING}")"
  RUNTIME_GUARD_LAST_WRITE_AMPLIFICATION="$(read_kv_file "${RUNTIME_GUARD_FILE}" 'LAST_WRITE_AMPLIFICATION' "${RUNTIME_GUARD_LAST_WRITE_AMPLIFICATION}")"
  RUNTIME_GUARD_LAST_DIRTY_WRITE_AMPLIFICATION="$(read_kv_file "${RUNTIME_GUARD_FILE}" 'LAST_DIRTY_WRITE_AMPLIFICATION' "${RUNTIME_GUARD_LAST_DIRTY_WRITE_AMPLIFICATION}")"
  RUNTIME_GUARD_LAST_UPLOAD_PART_REQUESTS_DELTA="$(read_kv_file "${RUNTIME_GUARD_FILE}" 'LAST_UPLOAD_PART_REQUESTS_DELTA' "${RUNTIME_GUARD_LAST_UPLOAD_PART_REQUESTS_DELTA}")"
  RUNTIME_GUARD_LAST_EMERGENCY_FINALIZE_TOTAL_DELTA="$(read_kv_file "${RUNTIME_GUARD_FILE}" 'LAST_EMERGENCY_FINALIZE_TOTAL_DELTA' "${RUNTIME_GUARD_LAST_EMERGENCY_FINALIZE_TOTAL_DELTA}")"
  RUNTIME_GUARD_LAST_RANGE_GET_REQUESTS_TOTAL="$(read_kv_file "${RUNTIME_GUARD_FILE}" 'LAST_RANGE_GET_REQUESTS_TOTAL' "${RUNTIME_GUARD_LAST_RANGE_GET_REQUESTS_TOTAL}")"
  RUNTIME_GUARD_LAST_RANGE_GET_REQUESTS_DELTA="$(read_kv_file "${RUNTIME_GUARD_FILE}" 'LAST_RANGE_GET_REQUESTS_DELTA' "${RUNTIME_GUARD_LAST_RANGE_GET_REQUESTS_DELTA}")"
  RUNTIME_GUARD_LAST_WORKER_BP_ENTER_TOTAL="$(read_kv_file "${RUNTIME_GUARD_FILE}" 'LAST_WORKER_BP_ENTER_TOTAL' "${RUNTIME_GUARD_LAST_WORKER_BP_ENTER_TOTAL}")"
  RUNTIME_GUARD_LAST_WORKER_BP_ENTER_DELTA="$(read_kv_file "${RUNTIME_GUARD_FILE}" 'LAST_WORKER_BP_ENTER_DELTA' "${RUNTIME_GUARD_LAST_WORKER_BP_ENTER_DELTA}")"
  RUNTIME_GUARD_LAST_WORKER_BP_TIMEOUT_TOTAL="$(read_kv_file "${RUNTIME_GUARD_FILE}" 'LAST_WORKER_BP_TIMEOUT_TOTAL' "${RUNTIME_GUARD_LAST_WORKER_BP_TIMEOUT_TOTAL}")"
  RUNTIME_GUARD_LAST_WORKER_BP_TIMEOUT_DELTA="$(read_kv_file "${RUNTIME_GUARD_FILE}" 'LAST_WORKER_BP_TIMEOUT_DELTA' "${RUNTIME_GUARD_LAST_WORKER_BP_TIMEOUT_DELTA}")"
  RUNTIME_GUARD_LAST_BENCH_BP_ENTER_COUNT="$(read_kv_file "${RUNTIME_GUARD_FILE}" 'LAST_BENCH_BP_ENTER_COUNT' "${RUNTIME_GUARD_LAST_BENCH_BP_ENTER_COUNT}")"
  RUNTIME_GUARD_LAST_BENCH_BP_ENTER_DELTA="$(read_kv_file "${RUNTIME_GUARD_FILE}" 'LAST_BENCH_BP_ENTER_DELTA' "${RUNTIME_GUARD_LAST_BENCH_BP_ENTER_DELTA}")"
  RUNTIME_GUARD_LAST_BENCH_BP_TIMEOUT_COUNT="$(read_kv_file "${RUNTIME_GUARD_FILE}" 'LAST_BENCH_BP_TIMEOUT_COUNT' "${RUNTIME_GUARD_LAST_BENCH_BP_TIMEOUT_COUNT}")"
  RUNTIME_GUARD_LAST_BENCH_BP_TIMEOUT_DELTA="$(read_kv_file "${RUNTIME_GUARD_FILE}" 'LAST_BENCH_BP_TIMEOUT_DELTA' "${RUNTIME_GUARD_LAST_BENCH_BP_TIMEOUT_DELTA}")"
  RUNTIME_GUARD_LAST_MECHANISM_REASON_TAG="$(read_kv_file "${RUNTIME_GUARD_FILE}" 'LAST_MECHANISM_REASON_TAG' "${RUNTIME_GUARD_LAST_MECHANISM_REASON_TAG}")"
  RUNTIME_GUARD_REASON="$(read_kv_file "${RUNTIME_GUARD_FILE}" 'REASON' "${RUNTIME_GUARD_REASON}")"
}

last_csv_data_line() {
  local csv_file="$1"
  awk 'NR > 1 { line = $0 } END { if (line != "") { print line } }' "${csv_file}" 2>/dev/null
}

runtime_guard_float_ge() {
  local value="$1"
  local threshold="$2"
  awk -v value="${value}" -v threshold="${threshold}" 'BEGIN {
    if (value ~ /^[-+]?[0-9]+([.][0-9]+)?$/ && threshold ~ /^[-+]?[0-9]+([.][0-9]+)?$/ && (value + 0) >= (threshold + 0)) {
      exit 0
    }
    exit 1
  }'
}

runtime_guard_counter_delta() {
  local current="$1"
  local previous="$2"
  if [[ "${current}" =~ ^[0-9]+$ ]]; then
    if [[ "${previous}" =~ ^[0-9]+$ ]]; then
      if (( current >= previous )); then
        printf '%s\n' "$((current - previous))"
        return 0
      fi
      printf '%s\n' "${current}"
      return 0
    fi
    printf '%s\n' "${current}"
    return 0
  fi
  printf '%s\n' 'NA'
}

runtime_guard_log_line_count() {
  local log_file="$1"
  local pattern="$2"
  if [[ ! -f "${log_file}" ]]; then
    printf '%s\n' '0'
    return 0
  fi
  rg -c "${pattern}" "${log_file}" 2>/dev/null || printf '%s\n' '0'
}

runtime_guard_reason_for_sample() {
  local free_pages="$1"
  local mpu_queue_pending="$2"
  local write_amplification="$3"
  local dirty_write_amplification="$4"
  local upload_part_requests_delta="$5"
  local emergency_finalize_total_delta="$6"
  local range_get_requests_delta="$7"
  local worker_bp_enter_delta="$8"
  local worker_bp_timeout_delta="$9"
  local bench_bp_enter_delta="${10}"
  local bench_bp_timeout_delta="${11}"
  local abnormal_reason_tag="${12}"
  local mechanism_reason_tag="${13}"
  local mechanism_round="${14}"
  local mechanism_sample_epoch="${15}"
  local pool_sample_epoch="${16}"
  printf 'abnormal_reason_tag=%s;mechanism_reason_tag=%s;free_pages=%s;mpu_queue_pending=%s;write_amplification=%s;dirty_write_amplification=%s;upload_part_requests_delta=%s;emergency_finalize_total_delta=%s;range_get_requests_delta=%s;worker_bp_enter_delta=%s;worker_bp_timeout_delta=%s;bench_bp_enter_delta=%s;bench_bp_timeout_delta=%s;mechanism_round=%s;mechanism_sample_epoch=%s;pool_sample_epoch=%s\n' \
    "${abnormal_reason_tag}" "${mechanism_reason_tag}" \
    "${free_pages}" "${mpu_queue_pending}" "${write_amplification}" "${dirty_write_amplification}" \
    "${upload_part_requests_delta}" "${emergency_finalize_total_delta}" \
    "${range_get_requests_delta}" "${worker_bp_enter_delta}" "${worker_bp_timeout_delta}" \
    "${bench_bp_enter_delta}" "${bench_bp_timeout_delta}" \
    "${mechanism_round}" "${mechanism_sample_epoch}" "${pool_sample_epoch}"
}

append_runtime_guard_sample() {
  local sample_epoch sample_utc pool_line mechanism_line
  local pool_sample_epoch pool_sample_utc mechanism_round mechanism_sample_epoch mechanism_sample_utc
  local free_pages mpu_queue_pending upload_part_requests_delta write_amplification dirty_write_amplification emergency_finalize_total_delta
  local range_get_requests_total worker_bp_enter_total worker_bp_timeout_total
  local range_get_requests_delta worker_bp_enter_delta worker_bp_timeout_delta
  local bench_log bench_bp_enter_count bench_bp_timeout_count bench_bp_enter_delta bench_bp_timeout_delta
  local guard_enabled inputs_ready abnormal_sample triggered reason worker_pid trigger_now
  local abnormal_reason_tag required_abnormal_samples mechanism_reason_tag guard_judgement_enabled

  guard_enabled="${RUNTIME_GUARD_ENABLED}"
  if [[ "${guard_enabled}" != '1' ]]; then
    RUNTIME_GUARD_STATUS='DISABLED_EXEC_MODEL_OR_RUN_PURPOSE'
    write_runtime_guard_state
    return 0
  fi

  sample_epoch="$(date +%s)"
  sample_utc="$(date -u '+%Y-%m-%dT%H:%M:%SZ')"
  pool_line="$(last_csv_data_line "${POOL_TIMESERIES_FILE}")"
  append_runtime_guard_live_mechanism_sample || true
  mechanism_line="$(last_csv_data_line "${MECHANISM_TIMESERIES_FILE}")"
  if [[ -z "${pool_line}" ]]; then
    RUNTIME_GUARD_STATUS='WAITING_FOR_INPUTS'
    write_runtime_guard_state
    return 0
  fi

  IFS=, read -r pool_sample_epoch pool_sample_utc _pool_sample_rc _pool_shm_name _pool_state _pool_state_code _pool_ring_has_data _pool_total_pages _pool_used_pages free_pages _pool_dirty_pages _pool_pinned_pages _pool_dirty_orphan_files _pool_gate_state _pool_gate_state_code _pool_high_pages _pool_low_pages _pool_sample_error _pool_abnormal_state _pool_anomaly <<< "${pool_line}"

  if [[ -z "${pool_sample_epoch}" ]] || [[ "${pool_sample_epoch}" == "${RUNTIME_GUARD_LAST_POOL_SAMPLE_EPOCH}" ]]; then
    return 0
  fi

  mechanism_round='NA'
  mechanism_sample_epoch='NA'
  mechanism_sample_utc='NA'
  mpu_queue_pending='NA'
  upload_part_requests_delta='NA'
  write_amplification='NA'
  dirty_write_amplification='NA'
  emergency_finalize_total_delta='NA'
  range_get_requests_total='NA'
  worker_bp_enter_total='NA'
  worker_bp_timeout_total='NA'
  mechanism_reason_tag='NA'
  inputs_ready=0
  if [[ -n "${mechanism_line}" ]]; then
    local -a mechanism_cols
    IFS=, read -r -a mechanism_cols <<< "${mechanism_line}"
    mechanism_round="${mechanism_cols[0]:-NA}"
    mechanism_sample_epoch="${mechanism_cols[1]:-NA}"
    mechanism_sample_utc="${mechanism_cols[2]:-NA}"
    range_get_requests_total="${mechanism_cols[5]:-NA}"
    mpu_queue_pending="${mechanism_cols[14]:-NA}"
    worker_bp_enter_total="${mechanism_cols[24]:-NA}"
    worker_bp_timeout_total="${mechanism_cols[27]:-NA}"
    upload_part_requests_delta="${mechanism_cols[31]:-NA}"
    write_amplification="${mechanism_cols[32]:-NA}"
    emergency_finalize_total_delta="${mechanism_cols[33]:-NA}"
    mechanism_reason_tag="${mechanism_cols[43]:-NA}"
    dirty_write_amplification="${mechanism_cols[44]:-NA}"
  fi

  range_get_requests_delta="$(runtime_guard_counter_delta "${range_get_requests_total}" "${RUNTIME_GUARD_LAST_RANGE_GET_REQUESTS_TOTAL}")"
  worker_bp_enter_delta="$(runtime_guard_counter_delta "${worker_bp_enter_total}" "${RUNTIME_GUARD_LAST_WORKER_BP_ENTER_TOTAL}")"
  worker_bp_timeout_delta="$(runtime_guard_counter_delta "${worker_bp_timeout_total}" "${RUNTIME_GUARD_LAST_WORKER_BP_TIMEOUT_TOTAL}")"
  bench_log="${RUN_DIR}/round_${ROUND}_single_session_bench.log"
  if [[ -f "${RUN_DIR}/round_${ROUND}_single_session_continuous_bench.log" ]]; then
    bench_log="${RUN_DIR}/round_${ROUND}_single_session_continuous_bench.log"
  fi
  bench_bp_enter_count="$(runtime_guard_log_line_count "${bench_log}" '\[Shim\]\[Backpressure\].*event=enter_throttled')"
  bench_bp_timeout_count="$(runtime_guard_log_line_count "${bench_log}" '\[Shim\]\[Backpressure\].*event=timeout|benchmark: Connection timed out')"
  bench_bp_enter_delta="$(runtime_guard_counter_delta "${bench_bp_enter_count}" "${RUNTIME_GUARD_LAST_BENCH_BP_ENTER_COUNT}")"
  bench_bp_timeout_delta="$(runtime_guard_counter_delta "${bench_bp_timeout_count}" "${RUNTIME_GUARD_LAST_BENCH_BP_TIMEOUT_COUNT}")"

  if [[ "${free_pages}" =~ ^[0-9]+$ && "${mpu_queue_pending}" =~ ^[0-9]+$ && "${upload_part_requests_delta}" =~ ^[0-9]+$ && "${emergency_finalize_total_delta}" =~ ^[0-9]+$ && "${range_get_requests_delta}" =~ ^[0-9]+$ && "${worker_bp_enter_delta}" =~ ^[0-9]+$ && "${worker_bp_timeout_delta}" =~ ^[0-9]+$ && "${bench_bp_enter_delta}" =~ ^[0-9]+$ && "${bench_bp_timeout_delta}" =~ ^[0-9]+$ ]] && runtime_guard_float_ge "${write_amplification}" "0.0" && runtime_guard_float_ge "${dirty_write_amplification}" "0.0"; then
    inputs_ready=1
  fi

  abnormal_sample=0
  reason="${RUNTIME_GUARD_REASON}"
  abnormal_reason_tag='none'
  required_abnormal_samples=3
  guard_judgement_enabled=1
  if [[ "${mechanism_reason_tag}" == 'FSYNC' || "${mechanism_reason_tag}" == 'FILE_CLOSE' ]]; then
    guard_judgement_enabled=0
    reason="ignored_mechanism_reason_tag=${mechanism_reason_tag}"
  fi
  if (( inputs_ready == 1 && guard_judgement_enabled == 1 )) && (( free_pages == 0 )) && (( mpu_queue_pending >= 32 )) && runtime_guard_float_ge "${dirty_write_amplification}" "8.0" && ((( upload_part_requests_delta >= 16 )) || (( emergency_finalize_total_delta >= 2 ))); then
    abnormal_sample=1
    abnormal_reason_tag='legacy_pool_exhausted'
  elif (( inputs_ready == 1 && guard_judgement_enabled == 1 )) && (( bench_bp_timeout_delta >= 1 )); then
    abnormal_sample=1
    abnormal_reason_tag='bench_backpressure_timeout'
    required_abnormal_samples=1
  elif (( inputs_ready == 1 && guard_judgement_enabled == 1 )) && (( bench_bp_enter_delta >= 1 )) && runtime_guard_float_ge "${dirty_write_amplification}" "2.5" && (( upload_part_requests_delta >= 32 )); then
    abnormal_sample=1
    abnormal_reason_tag='bench_enter_throttled_finalize_pressure'
    required_abnormal_samples=1
  elif (( inputs_ready == 1 && guard_judgement_enabled == 1 )) && runtime_guard_float_ge "${dirty_write_amplification}" "4.0" && (( upload_part_requests_delta >= 64 )) && ((( range_get_requests_delta >= 64 )) || (( worker_bp_enter_delta >= 1 )) || (( worker_bp_timeout_delta >= 1 ))); then
    abnormal_sample=1
    abnormal_reason_tag='worker_finalize_pressure'
    required_abnormal_samples=2
  fi
  if (( abnormal_sample == 1 )); then
    reason="$(runtime_guard_reason_for_sample "${free_pages}" "${mpu_queue_pending}" "${write_amplification}" "${dirty_write_amplification}" "${upload_part_requests_delta}" "${emergency_finalize_total_delta}" "${range_get_requests_delta}" "${worker_bp_enter_delta}" "${worker_bp_timeout_delta}" "${bench_bp_enter_delta}" "${bench_bp_timeout_delta}" "${abnormal_reason_tag}" "${mechanism_reason_tag}" "${mechanism_round}" "${mechanism_sample_epoch}" "${pool_sample_epoch}")"
  fi

  if (( abnormal_sample == 1 )); then
    RUNTIME_GUARD_CONSECUTIVE_ABNORMAL_SAMPLES=$((RUNTIME_GUARD_CONSECUTIVE_ABNORMAL_SAMPLES + 1))
  else
    RUNTIME_GUARD_CONSECUTIVE_ABNORMAL_SAMPLES=0
  fi

  RUNTIME_GUARD_SAMPLE_COUNT=$((RUNTIME_GUARD_SAMPLE_COUNT + 1))
  RUNTIME_GUARD_LAST_ABNORMAL_SAMPLE="${abnormal_sample}"
  RUNTIME_GUARD_LAST_POOL_SAMPLE_EPOCH="${pool_sample_epoch}"
  RUNTIME_GUARD_LAST_POOL_SAMPLE_UTC="${pool_sample_utc:-NA}"
  RUNTIME_GUARD_LAST_MECHANISM_ROUND="${mechanism_round:-NA}"
  RUNTIME_GUARD_LAST_MECHANISM_SAMPLE_EPOCH="${mechanism_sample_epoch:-NA}"
  RUNTIME_GUARD_LAST_MECHANISM_SAMPLE_UTC="${mechanism_sample_utc:-NA}"
  RUNTIME_GUARD_LAST_FREE_PAGES="${free_pages:-NA}"
  RUNTIME_GUARD_LAST_MPU_QUEUE_PENDING="${mpu_queue_pending:-NA}"
  RUNTIME_GUARD_LAST_WRITE_AMPLIFICATION="${write_amplification:-NA}"
  RUNTIME_GUARD_LAST_DIRTY_WRITE_AMPLIFICATION="${dirty_write_amplification:-NA}"
  RUNTIME_GUARD_LAST_UPLOAD_PART_REQUESTS_DELTA="${upload_part_requests_delta:-NA}"
  RUNTIME_GUARD_LAST_EMERGENCY_FINALIZE_TOTAL_DELTA="${emergency_finalize_total_delta:-NA}"
  RUNTIME_GUARD_LAST_RANGE_GET_REQUESTS_TOTAL="${range_get_requests_total:-NA}"
  RUNTIME_GUARD_LAST_RANGE_GET_REQUESTS_DELTA="${range_get_requests_delta:-NA}"
  RUNTIME_GUARD_LAST_WORKER_BP_ENTER_TOTAL="${worker_bp_enter_total:-NA}"
  RUNTIME_GUARD_LAST_WORKER_BP_ENTER_DELTA="${worker_bp_enter_delta:-NA}"
  RUNTIME_GUARD_LAST_WORKER_BP_TIMEOUT_TOTAL="${worker_bp_timeout_total:-NA}"
  RUNTIME_GUARD_LAST_WORKER_BP_TIMEOUT_DELTA="${worker_bp_timeout_delta:-NA}"
  RUNTIME_GUARD_LAST_BENCH_BP_ENTER_COUNT="${bench_bp_enter_count:-0}"
  RUNTIME_GUARD_LAST_BENCH_BP_ENTER_DELTA="${bench_bp_enter_delta:-NA}"
  RUNTIME_GUARD_LAST_BENCH_BP_TIMEOUT_COUNT="${bench_bp_timeout_count:-0}"
  RUNTIME_GUARD_LAST_BENCH_BP_TIMEOUT_DELTA="${bench_bp_timeout_delta:-NA}"
  RUNTIME_GUARD_LAST_MECHANISM_REASON_TAG="${mechanism_reason_tag:-NA}"

  trigger_now=0
  triggered="${RUNTIME_GUARD_TRIGGERED}"
  if (( RUNTIME_GUARD_TRIGGERED == 0 )) && (( abnormal_sample == 1 )) && (( RUNTIME_GUARD_CONSECUTIVE_ABNORMAL_SAMPLES >= required_abnormal_samples )); then
    RUNTIME_GUARD_TRIGGERED=1
    RUNTIME_GUARD_TRIGGER_ROUND="${mechanism_round:-0}"
    RUNTIME_GUARD_TRIGGER_POOL_SAMPLE_EPOCH="${pool_sample_epoch:-0}"
    RUNTIME_GUARD_TRIGGER_MECHANISM_SAMPLE_EPOCH="${mechanism_sample_epoch:-0}"
    RUNTIME_GUARD_REASON="${reason}"
    RUNTIME_GUARD_STATUS='TRIGGERED'
    trigger_now=1
    triggered=1
  else
    if (( RUNTIME_GUARD_TRIGGERED == 1 )); then
      RUNTIME_GUARD_STATUS='TRIGGERED'
    elif (( inputs_ready == 1 )); then
      RUNTIME_GUARD_STATUS='ARMED'
    else
      RUNTIME_GUARD_STATUS='WAITING_FOR_INPUTS'
    fi
    if (( RUNTIME_GUARD_TRIGGERED == 0 )); then
      RUNTIME_GUARD_REASON='not_triggered'
    fi
    triggered="${RUNTIME_GUARD_TRIGGERED}"
  fi

  local -a runtime_guard_fields=(
    "${sample_epoch}" "${sample_utc}" "${pool_sample_epoch:-NA}" "${pool_sample_utc:-NA}"
    "${mechanism_round:-NA}" "${mechanism_sample_epoch:-NA}" "${mechanism_sample_utc:-NA}" "${mechanism_reason_tag:-NA}"
    "${guard_enabled}" "${inputs_ready}" "${free_pages:-NA}" "${mpu_queue_pending:-NA}"
    "${write_amplification:-NA}" "${dirty_write_amplification:-NA}" "${upload_part_requests_delta:-NA}" "${emergency_finalize_total_delta:-NA}"
    "${range_get_requests_delta:-NA}" "${worker_bp_enter_delta:-NA}" "${worker_bp_timeout_delta:-NA}"
    "${bench_bp_enter_delta:-NA}" "${bench_bp_timeout_delta:-NA}"
    "${abnormal_sample}" "${RUNTIME_GUARD_CONSECUTIVE_ABNORMAL_SAMPLES}" "${triggered}" "${reason}"
  )
  printf '%s\n' "$(IFS=,; printf '%s' "${runtime_guard_fields[*]}")" >> "${RUNTIME_GUARD_TIMESERIES_FILE}"
  write_runtime_guard_state

  if (( trigger_now == 1 )); then
    log "runtime_guard_triggered reason=${RUNTIME_GUARD_REASON}"
    worker_pid="$(pid_file_value "${WORKER_PID_FILE}" "${WORKER_PID:-}")"
    terminate_pid_and_children "${worker_pid}" 'runtime_guard_worker' 2
  fi
}

runtime_guard_loop() {
  local main_pid="$1"
  local interval_s="$2"

  while kill -0 "${main_pid}" >/dev/null 2>&1; do
    append_runtime_guard_sample
    if [[ "${RUNTIME_GUARD_TRIGGERED}" == '1' ]]; then
      break
    fi
    sleep "${interval_s}"
  done
}

start_runtime_guard_sidecar() {
  local guard_pid

  if [[ "${RUNTIME_GUARD_ENABLED}" != '1' ]]; then
    printf '%s\n' 'DISABLED' > "${RUNTIME_GUARD_PID_FILE}"
    write_runtime_guard_state
    return 0
  fi
  if ! [[ "${RUNTIME_GUARD_SAMPLE_INTERVAL_SEC}" =~ ^[0-9]+$ ]] || (( RUNTIME_GUARD_SAMPLE_INTERVAL_SEC <= 0 )); then
    RUNTIME_GUARD_STATUS='DISABLED_INVALID_INTERVAL'
    printf '%s\n' 'DISABLED' > "${RUNTIME_GUARD_PID_FILE}"
    write_runtime_guard_state
    log "runtime_guard_sidecar_disabled invalid_interval_sec=${RUNTIME_GUARD_SAMPLE_INTERVAL_SEC}"
    return 0
  fi
  if [[ "$(pid_file_value "${RUNTIME_GUARD_PID_FILE}" "${RUNTIME_GUARD_PID:-}")" =~ ^[0-9]+$ ]]; then
    return 0
  fi

  runtime_guard_loop "$$" "${RUNTIME_GUARD_SAMPLE_INTERVAL_SEC}" >> "${TRACE_LOG}" 2>&1 &
  guard_pid="$!"
  RUNTIME_GUARD_PID="${guard_pid}"
  printf '%s\n' "${guard_pid}" > "${RUNTIME_GUARD_PID_FILE}"
  write_runtime_guard_state
  log "runtime_guard_sidecar_started pid=${guard_pid} csv=${RUNTIME_GUARD_TIMESERIES_FILE} interval_sec=${RUNTIME_GUARD_SAMPLE_INTERVAL_SEC}"
}

stop_runtime_guard_sidecar() {
  local guard_pid

  guard_pid="$(pid_file_value "${RUNTIME_GUARD_PID_FILE}" "${RUNTIME_GUARD_PID:-}")"
  terminate_pid_and_children "${guard_pid}" 'runtime_guard' 2
  RUNTIME_GUARD_PID='UNSET'
  if [[ "${RUNTIME_GUARD_TRIGGERED}" != '1' ]]; then
    RUNTIME_GUARD_STATUS='STOPPED'
    RUNTIME_GUARD_REASON='not_triggered'
  fi
  write_runtime_guard_state
}

mark_runtime_guard_blocked_env() {
  LAST_CASE='runtime_guard'
  LAST_LOG="${RUNTIME_GUARD_TIMESERIES_FILE}"
  LAST_CLASS='BLOCKED_ENV'
  LAST_RC=77
  WORKER_EXIT_REASON='RUNTIME_GUARD_BLOCKED_ENV'
  if [[ "${RUNTIME_GUARD_RC77_ACCOUNTED}" != '1' ]]; then
    RC77_HIT_COUNT=$((RC77_HIT_COUNT + 1))
    RUNTIME_GUARD_RC77_ACCOUNTED=1
  fi
}

terminate_pid_and_children() {
  local pid="$1"
  local label="$2"
  local grace_sec="${3:-5}"
  local status elapsed_tenths

  if [[ -z "${pid}" ]] || ! [[ "${pid}" =~ ^[0-9]+$ ]]; then
    return 0
  fi
  if ! kill -0 "${pid}" >/dev/null 2>&1; then
    log "cleanup_process target=${label} pid=${pid} result=already_stopped"
    return 0
  fi

  if command -v pkill >/dev/null 2>&1; then
    pkill -TERM -P "${pid}" >/dev/null 2>&1 || true
  fi
  kill -TERM "${pid}" >/dev/null 2>&1 || true

  status='terminated'
  elapsed_tenths=0
  while kill -0 "${pid}" >/dev/null 2>&1; do
    if (( elapsed_tenths >= grace_sec * 10 )); then
      status='killed'
      if command -v pkill >/dev/null 2>&1; then
        pkill -KILL -P "${pid}" >/dev/null 2>&1 || true
      fi
      kill -KILL "${pid}" >/dev/null 2>&1 || true
      break
    fi
    sleep 0.1
    elapsed_tenths=$((elapsed_tenths + 1))
  done

  wait "${pid}" 2>/dev/null || true
  log "cleanup_process target=${label} pid=${pid} result=${status}"
}

cleanup_runtime_processes() {
  local source_tag="${1:-EXIT}"
  local worker_pid_cleanup watchdog_pid_cleanup fault_injector_pid_cleanup

  if (( EXIT_CLEANUP_DONE == 1 )); then
    return 0
  fi
  EXIT_CLEANUP_DONE=1

  log "cleanup_begin source=${source_tag}"
  fault_injector_pid_cleanup="$(pid_file_value "${FAULT_INJECTOR_PID_FILE}" '')"
  terminate_pid_and_children "${fault_injector_pid_cleanup}" 'fault_injector' 2
  stop_runtime_guard_sidecar
  stop_pool_timeseries_sidecar
  watchdog_pid_cleanup="$(pid_file_value "${WATCHDOG_PID_FILE}" '')"
  terminate_pid_and_children "${watchdog_pid_cleanup}" 'watchdog' 2
  worker_pid_cleanup="$(pid_file_value "${WORKER_PID_FILE}" "${WORKER_PID:-}")"
  terminate_pid_and_children "${worker_pid_cleanup}" 'worker' 3
  terminate_pid_and_children "${HEARTBEAT_PID:-}" 'heartbeat' 1
  cleanup_single_session_shm_on_exit
  log "cleanup_complete source=${source_tag}"
}

sync_fault_injection_state() {
  FAULT_INJECTION_PHASE="$(read_kv_file "${FAULT_INJECTION_STATUS_FILE}" 'PHASE' "${FAULT_INJECTION_PHASE}")"
  FAULT_INJECTION_RESULT="$(read_kv_file "${FAULT_INJECTION_STATUS_FILE}" 'RESULT' "${FAULT_INJECTION_RESULT}")"
  FAULT_INJECTION_REASON="$(read_kv_file "${FAULT_INJECTION_STATUS_FILE}" 'REASON' "${FAULT_INJECTION_REASON}")"
  FAULT_INJECTION_TRIGGERED="$(read_kv_file "${FAULT_INJECTION_STATUS_FILE}" 'TRIGGERED' "${FAULT_INJECTION_TRIGGERED}")"
}

write_fault_injection_status() {
  cat > "${FAULT_INJECTION_STATUS_FILE}.tmp" <<EOF_FAULT
RUN_ID=${RUN_ID}
RUN_DIR=${RUN_DIR}
MODE=${FAULT_INJECT_MODE}
REQUESTED=${FAULT_INJECTION_REQUESTED}
TRIGGERED=${FAULT_INJECTION_TRIGGERED}
PHASE=${FAULT_INJECTION_PHASE}
RESULT=${FAULT_INJECTION_RESULT}
REASON=${FAULT_INJECTION_REASON}
WORKER_PID_FILE=${WORKER_PID_FILE}
WORKER_PID=${WORKER_PID}
WATCHDOG_STATUS_FILE=${WATCHDOG_STATUS_FILE}
EOF_FAULT
  mv "${FAULT_INJECTION_STATUS_FILE}.tmp" "${FAULT_INJECTION_STATUS_FILE}"
}

write_bootstrap_status() {
  local state="$1"
  local last_event="$2"
  sync_fault_injection_state
  sync_runtime_guard_state
  cat > "${STATUS_FILE}.tmp" <<EOF_BOOTSTRAP
RUN_ID=${RUN_ID}
STATE=${state}
EXEC_MODEL=${EXEC_MODEL}
RUN_DIR=${RUN_DIR}
STDOUT_LOG=${STDOUT_LOG}
STDERR_LOG=${STDERR_LOG}
TRACE_LOG=${TRACE_LOG}
HEARTBEAT_LOG=${HEARTBEAT_LOG}
PID_FILE=${PID_FILE}
WATCHDOG_PID_FILE=${WATCHDOG_PID_FILE}
WORKER_PID_FILE=${WORKER_PID_FILE}
WORKER_PID=${WORKER_PID}
SINK_PREFLIGHT_OK=${SINK_PREFLIGHT_OK}
SINK_PREFLIGHT_REASON=${SINK_PREFLIGHT_REASON}
STDOUT_SINK_TARGET=${STDOUT_SINK_TARGET}
STDERR_SINK_TARGET=${STDERR_SINK_TARGET}
DISK_PREFLIGHT_OK=${DISK_PREFLIGHT_OK}
DISK_PREFLIGHT_REASON=${DISK_PREFLIGHT_REASON}
DISK_PREFLIGHT_REQUIRED_KB=${DISK_PREFLIGHT_REQUIRED_KB}
DISK_PREFLIGHT_LOG_ROOT_AVAILABLE_KB=${DISK_PREFLIGHT_LOG_ROOT_AVAILABLE_KB}
DISK_PREFLIGHT_LOCAL_WAL_AVAILABLE_KB=${DISK_PREFLIGHT_LOCAL_WAL_AVAILABLE_KB}
DISK_PREFLIGHT_MANIFEST_AVAILABLE_KB=${DISK_PREFLIGHT_MANIFEST_AVAILABLE_KB}
DURABLE_PREFLIGHT_OK=${DURABLE_PREFLIGHT_OK}
DURABLE_PREFLIGHT_REASON=${DURABLE_PREFLIGHT_REASON}
DURABLE_PREFLIGHT_AVAILABLE_BYTES=${DURABLE_PREFLIGHT_AVAILABLE_BYTES}
DURABLE_PREFLIGHT_REQUIRED_BYTES=${DURABLE_PREFLIGHT_REQUIRED_BYTES}
DURABLE_PREFLIGHT_EXPECTED_ACCEPTED_BYTES=${DURABLE_PREFLIGHT_EXPECTED_ACCEPTED_BYTES}
DURABLE_PREFLIGHT_HEADROOM_PCT=${DURABLE_PREFLIGHT_HEADROOM_PCT}
WAL_RETENTION_MODE=${WAL_RETENTION_MODE}
FAULT_INJECTION_MODE=${FAULT_INJECT_MODE}
FAULT_INJECTION_STATUS_FILE=${FAULT_INJECTION_STATUS_FILE}
FAULT_INJECTION_RESULT=${FAULT_INJECTION_RESULT}
FAULT_INJECTION_REASON=${FAULT_INJECTION_REASON}
FAULT_INJECTION_TRIGGERED=${FAULT_INJECTION_TRIGGERED}
WORKER_EXIT_REASON=${WORKER_EXIT_REASON}
RUNTIME_GUARD_FILE=${RUNTIME_GUARD_FILE}
RUNTIME_GUARD_TIMESERIES_FILE=${RUNTIME_GUARD_TIMESERIES_FILE}
RUNTIME_GUARD_PID_FILE=${RUNTIME_GUARD_PID_FILE}
RUNTIME_GUARD_PID=${RUNTIME_GUARD_PID}
RUNTIME_GUARD_ENABLED=${RUNTIME_GUARD_ENABLED}
RUNTIME_GUARD_STATUS=${RUNTIME_GUARD_STATUS}
RUNTIME_GUARD_SAMPLE_COUNT=${RUNTIME_GUARD_SAMPLE_COUNT}
RUNTIME_GUARD_CONSECUTIVE_ABNORMAL_SAMPLES=${RUNTIME_GUARD_CONSECUTIVE_ABNORMAL_SAMPLES}
RUNTIME_GUARD_LAST_ABNORMAL_SAMPLE=${RUNTIME_GUARD_LAST_ABNORMAL_SAMPLE}
RUNTIME_GUARD_TRIGGERED=${RUNTIME_GUARD_TRIGGERED}
RUNTIME_GUARD_TRIGGER_ROUND=${RUNTIME_GUARD_TRIGGER_ROUND}
RUNTIME_GUARD_REASON=${RUNTIME_GUARD_REASON}
RUNTIME_GUARD_SUMMARY=$(runtime_guard_summary_value)
FINAL_RECOMMENDATION=${FINAL_RECOMMENDATION}
LAST_EVENT=${last_event}
EOF_BOOTSTRAP
  mv "${STATUS_FILE}.tmp" "${STATUS_FILE}"
}

record_sink_preflight() {
  STDOUT_SINK_TARGET="$(resolve_fd_target 1)"
  STDERR_SINK_TARGET="$(resolve_fd_target 2)"
  SINK_PREFLIGHT_OK=1
  SINK_PREFLIGHT_REASON='OK'

  if [[ "${STDOUT_SINK_TARGET}" == '/dev/null' ]]; then
    SINK_PREFLIGHT_OK=0
    SINK_PREFLIGHT_REASON='STDOUT_TO_DEV_NULL'
  fi
  if [[ "${STDERR_SINK_TARGET}" == '/dev/null' ]]; then
    SINK_PREFLIGHT_OK=0
    if [[ "${SINK_PREFLIGHT_REASON}" == 'OK' ]]; then
      SINK_PREFLIGHT_REASON='STDERR_TO_DEV_NULL'
    else
      SINK_PREFLIGHT_REASON='STDOUT_STDERR_TO_DEV_NULL'
    fi
  fi

  cat > "${SINK_PREFLIGHT_FILE}.tmp" <<EOF_SINK
RUN_ID=${RUN_ID}
RUN_DIR=${RUN_DIR}
STDOUT_LOG=${STDOUT_LOG}
STDERR_LOG=${STDERR_LOG}
TRACE_LOG=${TRACE_LOG}
HEARTBEAT_LOG=${HEARTBEAT_LOG}
STDOUT_SINK_TARGET=${STDOUT_SINK_TARGET}
STDERR_SINK_TARGET=${STDERR_SINK_TARGET}
SINK_PREFLIGHT_OK=${SINK_PREFLIGHT_OK}
SINK_PREFLIGHT_REASON=${SINK_PREFLIGHT_REASON}
EOF_SINK
  mv "${SINK_PREFLIGHT_FILE}.tmp" "${SINK_PREFLIGHT_FILE}"
}

attach_launch_sinks() {
  exec 3>&1 4>&2
  exec > >(tee -a "${STDOUT_LOG}" >&3)
  exec 2> >(tee -a "${STDERR_LOG}" >&4)
}

status_value() {
  local key="$1"
  local fallback="$2"
  local value
  value="$(awk -F '=' -v k="${key}" '$1 == k { print substr($0, index($0, "=") + 1); exit }' "${STATUS_FILE}" 2>/dev/null)"
  if [[ -z "${value}" ]]; then
    value="${fallback}"
  fi
  printf '%s\n' "${value}"
}

heartbeat_loop() {
  local main_pid="$1"
  local interval_s="$2"
  local heartbeat_seq=0
  local state last_event now_epoch now_utc stdout_bytes stderr_bytes trace_bytes

  while kill -0 "${main_pid}" >/dev/null 2>&1; do
    heartbeat_seq=$((heartbeat_seq + 1))
    state="$(status_value STATE 'BOOTSTRAP')"
    last_event="$(status_value LAST_EVENT 'bootstrap')"
    now_epoch="$(date +%s)"
    now_utc="$(date -u '+%Y-%m-%dT%H:%M:%SZ')"
    stdout_bytes="$(wc -c < "${STDOUT_LOG}" | tr -d ' ')"
    stderr_bytes="$(wc -c < "${STDERR_LOG}" | tr -d ' ')"
    trace_bytes="$(wc -c < "${TRACE_LOG}" | tr -d ' ')"
    printf 'ts=%s epoch=%s seq=%s state=%s last_event=%s pid=%s stdout_bytes=%s stderr_bytes=%s trace_bytes=%s\n' \
      "${now_utc}" "${now_epoch}" "${heartbeat_seq}" "${state}" "${last_event}" "${main_pid}" \
      "${stdout_bytes}" "${stderr_bytes}" "${trace_bytes}" >> "${HEARTBEAT_LOG}"
    sleep "${interval_s}"
  done
}

start_heartbeat_sidecar() {
  heartbeat_loop "$$" "${HEARTBEAT_INTERVAL_SEC}" &
  HEARTBEAT_PID="$!"
  log "heartbeat_sidecar_started pid=${HEARTBEAT_PID} interval_sec=${HEARTBEAT_INTERVAL_SEC}"
}

kv_line_metric() {
  local kv_line="$1"
  local metric_key="$2"
  local fallback="$3"
  local metric_value

  metric_value="$(printf '%s\n' "${kv_line}" | awk -v search_key="${metric_key}" '
    {
      for (field_idx = 1; field_idx <= NF; ++field_idx) {
        split($field_idx, key_value, "=")
        if (key_value[1] == search_key) {
          print substr($field_idx, length(search_key) + 2)
          exit
        }
      }
    }
  ')"
  if [[ -z "${metric_value}" ]]; then
    metric_value="${fallback}"
  fi
  printf '%s\n' "${metric_value}"
}

write_pool_timeseries_shm_name() {
  local shm_name="$1"
  cat > "${POOL_TIMESERIES_SHM_NAME_FILE}.tmp" <<EOF_POOL_SHM
TACHYON_SHM_NAME=${shm_name}
EOF_POOL_SHM
  mv "${POOL_TIMESERIES_SHM_NAME_FILE}.tmp" "${POOL_TIMESERIES_SHM_NAME_FILE}"
}

current_pool_timeseries_shm_name() {
  local shm_name
  shm_name="$(read_kv_file "${POOL_TIMESERIES_SHM_NAME_FILE}" 'TACHYON_SHM_NAME' "${TACHYON_SHM_NAME:-UNSET}")"
  printf '%s\n' "${shm_name}"
}

pool_timeseries_metric() {
  kv_line_metric "$@"
}

pressure_window_signal_summary() {
  local start_sec="$1"
  local end_sec="$2"
  python3 - "${POOL_TIMESERIES_FILE}" "${MECHANISM_TIMESERIES_FILE}" "${RUNTIME_GUARD_TIMESERIES_FILE}" "${START_EPOCH}" "${start_sec}" "${end_sec}" <<'PY'
import csv
import pathlib
import sys

pool_path = pathlib.Path(sys.argv[1])
mechanism_path = pathlib.Path(sys.argv[2])
guard_path = pathlib.Path(sys.argv[3])
start_epoch = int(sys.argv[4])
window_start = int(sys.argv[5])
window_end = int(sys.argv[6])

metrics = {
    "pool_dirty_max": 0,
    "pool_used_max": 0,
    "pool_gate_throttled": 0,
    "mechanism_queue_max": 0,
    "mechanism_backpressure_events": 0,
    "mechanism_remote_backlog": 0,
    "guard_pressure_events": 0,
}

def as_int(value):
    try:
        return int(float(str(value or "0")))
    except Exception:
        return 0

def in_window(row, field="sample_epoch"):
    epoch = as_int(row.get(field))
    elapsed = epoch - start_epoch
    return window_start <= elapsed <= window_end

if pool_path.is_file():
    with pool_path.open(newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            if not in_window(row):
                continue
            metrics["pool_dirty_max"] = max(metrics["pool_dirty_max"], as_int(row.get("dirty_pages")))
            metrics["pool_used_max"] = max(metrics["pool_used_max"], as_int(row.get("used_pages")))
            if row.get("backpressure_gate_state") == "THROTTLED":
                metrics["pool_gate_throttled"] += 1

if mechanism_path.is_file():
    with mechanism_path.open(newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            if not in_window(row):
                continue
            queue_max = max(
                as_int(row.get("mpu_queue_pending")),
                as_int(row.get("mpu_queue_inflight")),
                as_int(row.get("mpu_queue_pending_peak")),
                as_int(row.get("mpu_queue_inflight_peak")),
                as_int(row.get("read_miss_pool_pending")),
                as_int(row.get("read_miss_pool_inflight")),
            )
            metrics["mechanism_queue_max"] = max(metrics["mechanism_queue_max"], queue_max)
            metrics["mechanism_backpressure_events"] += (
                as_int(row.get("backpressure_enter_throttled_total"))
                + as_int(row.get("backpressure_wait_wakeup_total"))
                + as_int(row.get("backpressure_wait_timeout_total"))
            )
            metrics["mechanism_remote_backlog"] = max(
                metrics["mechanism_remote_backlog"],
                as_int(row.get("remote_closeout_queue_pending")),
                as_int(row.get("remote_closeout_queue_inflight")),
                as_int(row.get("file_pending_remote_commit_pages")),
            )

if guard_path.is_file():
    with guard_path.open(newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            if not in_window(row):
                continue
            metrics["guard_pressure_events"] += (
                as_int(row.get("worker_backpressure_enter_delta"))
                + as_int(row.get("worker_backpressure_timeout_delta"))
                + as_int(row.get("bench_backpressure_enter_delta"))
                + as_int(row.get("bench_backpressure_timeout_delta"))
            )

ok = any(value > 0 for value in metrics.values())
summary = ";".join(f"{key}={value}" for key, value in metrics.items())
print(f"ok={1 if ok else 0};window_start_sec={window_start};window_end_sec={window_end};{summary}")
PY
}

append_pool_timeseries_anomaly() {
  local current_value="$1"
  local next_value="$2"

  if [[ "${current_value}" == 'none' ]]; then
    printf '%s\n' "${next_value}"
    return 0
  fi

  printf '%s|%s\n' "${current_value}" "${next_value}"
}

append_pool_timeseries_sample() {
  local sample_epoch sample_utc sample_rc sample_output pool_line shm_name
  local state state_code ring_has_data total_pages used_pages free_pages dirty_pages pinned_pages
  local dirty_orphan_files backpressure_gate_state backpressure_gate_state_code
  local backpressure_high_pages backpressure_low_pages anomaly sample_error abnormal_state

  sample_epoch="$(date +%s)"
  sample_utc="$(date -u '+%Y-%m-%dT%H:%M:%SZ')"
  shm_name="$(current_pool_timeseries_shm_name)"
  if [[ "${shm_name}" == 'UNSET' ]]; then
    printf '[POOL_TS] sample_epoch=%s skipped=1 reason=shm_name_unset
' "${sample_epoch}" >> "${POOL_TIMESERIES_LOG}"
    return 0
  fi
  sample_output="$(timeout "${POOL_SAMPLE_TIMEOUT_SEC}" bash -lc "set +e; cd '${ROOT_DIR}' && source tachyon.env >/dev/null 2>&1 && if [[ -f '${POOL_TIMESERIES_SHM_NAME_FILE}' ]]; then source '${POOL_TIMESERIES_SHM_NAME_FILE}' >/dev/null 2>&1; fi; '${RECOVER_BIN}' stats" 2>&1)"
  sample_rc=$?
  pool_line="$(printf '%s\n' "${sample_output}" | grep -F '[Stats][PoolGlobal]' | tail -n 1 || true)"

  state='NA'
  state_code='NA'
  ring_has_data='NA'
  total_pages='NA'
  used_pages='NA'
  free_pages='NA'
  dirty_pages='NA'
  pinned_pages='NA'
  dirty_orphan_files='NA'
  backpressure_gate_state='NA'
  backpressure_gate_state_code='NA'
  backpressure_high_pages='NA'
  backpressure_low_pages='NA'
  sample_error=0
  abnormal_state=0
  anomaly='none'

  if [[ "${sample_rc}" -ne 0 ]]; then
    sample_error=1
    anomaly="$(append_pool_timeseries_anomaly "${anomaly}" "sample_rc_${sample_rc}")"
  fi

  if [[ -z "${pool_line}" ]]; then
    sample_error=1
    anomaly="$(append_pool_timeseries_anomaly "${anomaly}" 'pool_line_missing')"
  else
    state="$(pool_timeseries_metric "${pool_line}" 'state' 'NA')"
    state_code="$(pool_timeseries_metric "${pool_line}" 'state_code' 'NA')"
    ring_has_data="$(pool_timeseries_metric "${pool_line}" 'ring_has_data' 'NA')"
    total_pages="$(pool_timeseries_metric "${pool_line}" 'total_pages' 'NA')"
    used_pages="$(pool_timeseries_metric "${pool_line}" 'used_pages' 'NA')"
    free_pages="$(pool_timeseries_metric "${pool_line}" 'free_pages' 'NA')"
    dirty_pages="$(pool_timeseries_metric "${pool_line}" 'dirty_pages' 'NA')"
    pinned_pages="$(pool_timeseries_metric "${pool_line}" 'pinned_pages' 'NA')"
    dirty_orphan_files="$(pool_timeseries_metric "${pool_line}" 'dirty_orphan_files' 'NA')"
    backpressure_gate_state="$(pool_timeseries_metric "${pool_line}" 'backpressure_gate_state' 'NA')"
    backpressure_gate_state_code="$(pool_timeseries_metric "${pool_line}" 'backpressure_gate_state_code' 'NA')"
    backpressure_high_pages="$(pool_timeseries_metric "${pool_line}" 'backpressure_high_pages' 'NA')"
    backpressure_low_pages="$(pool_timeseries_metric "${pool_line}" 'backpressure_low_pages' 'NA')"
  fi

  if [[ "${state}" != 'NA' && "${state}" != 'READY' ]]; then
    abnormal_state=1
    anomaly="$(append_pool_timeseries_anomaly "${anomaly}" "state_${state}")"
  fi
  if [[ "${backpressure_gate_state}" == 'THROTTLED' ]]; then
    abnormal_state=1
    anomaly="$(append_pool_timeseries_anomaly "${anomaly}" 'gate_throttled')"
  fi
  if [[ "${total_pages}" =~ ^[0-9]+$ && "${used_pages}" =~ ^[0-9]+$ && "${free_pages}" =~ ^[0-9]+$ ]]; then
    if (( used_pages + free_pages != total_pages )); then
      abnormal_state=1
      anomaly="$(append_pool_timeseries_anomaly "${anomaly}" 'accounting_mismatch')"
    fi
  fi
  if [[ "${used_pages}" =~ ^[0-9]+$ && "${dirty_pages}" =~ ^[0-9]+$ ]] && (( dirty_pages > used_pages )); then
    abnormal_state=1
    anomaly="$(append_pool_timeseries_anomaly "${anomaly}" 'dirty_gt_used')"
  fi
  if [[ "${used_pages}" =~ ^[0-9]+$ && "${pinned_pages}" =~ ^[0-9]+$ ]] && (( pinned_pages > used_pages )); then
    abnormal_state=1
    anomaly="$(append_pool_timeseries_anomaly "${anomaly}" 'pinned_gt_used')"
  fi

  printf '%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s\n' \
    "${sample_epoch}" "${sample_utc}" "${sample_rc}" "${shm_name}" \
    "${state}" "${state_code}" "${ring_has_data}" "${total_pages}" \
    "${used_pages}" "${free_pages}" "${dirty_pages}" "${pinned_pages}" \
    "${dirty_orphan_files}" "${backpressure_gate_state}" "${backpressure_gate_state_code}" \
    "${backpressure_high_pages}" "${backpressure_low_pages}" \
    "${sample_error}" "${abnormal_state}" "${anomaly}" >> "${POOL_TIMESERIES_FILE}"

  if (( sample_error == 1 )); then
    printf '[POOL_TS] sample_epoch=%s sample_rc=%s shm_name=%s anomaly=%s\n' \
      "${sample_epoch}" "${sample_rc}" "${shm_name}" "${anomaly}" >> "${POOL_TIMESERIES_LOG}"
    printf '%s\n' "${sample_output}" >> "${POOL_TIMESERIES_LOG}"
  fi
}

pool_timeseries_loop() {
  local main_pid="$1"
  local interval_s="$2"

  while kill -0 "${main_pid}" >/dev/null 2>&1; do
    append_pool_timeseries_sample
    sleep "${interval_s}"
  done
}

start_pool_timeseries_sidecar() {
  local sampler_pid

  if (( POOL_TIMESERIES_ACTIVE == 1 )); then
    return 0
  fi
  if ! [[ "${POOL_SAMPLE_INTERVAL_SEC}" =~ ^[0-9]+$ ]] || (( POOL_SAMPLE_INTERVAL_SEC <= 0 )); then
    log "pool_timeseries_sidecar_disabled invalid_interval_sec=${POOL_SAMPLE_INTERVAL_SEC}"
    printf '%s\n' 'DISABLED' > "${POOL_TIMESERIES_PID_FILE}"
    return 0
  fi

  printf '%s\n' 'sample_epoch,sample_utc,sample_rc,shm_name,state,state_code,ring_has_data,total_pages,used_pages,free_pages,dirty_pages,pinned_pages,dirty_orphan_files,backpressure_gate_state,backpressure_gate_state_code,backpressure_high_pages,backpressure_low_pages,sample_error,abnormal_state,anomaly' > "${POOL_TIMESERIES_FILE}"
  : > "${POOL_TIMESERIES_LOG}"
  pool_timeseries_loop "$$" "${POOL_SAMPLE_INTERVAL_SEC}" >> "${POOL_TIMESERIES_LOG}" 2>&1 &
  sampler_pid="$!"
  POOL_TIMESERIES_PID="${sampler_pid}"
  POOL_TIMESERIES_ACTIVE=1
  printf '%s\n' "${sampler_pid}" > "${POOL_TIMESERIES_PID_FILE}"
  log "pool_timeseries_sidecar_started pid=${sampler_pid} csv=${POOL_TIMESERIES_FILE} interval_sec=${POOL_SAMPLE_INTERVAL_SEC}"
}

stop_pool_timeseries_sidecar() {
  local sampler_pid

  sampler_pid="$(pid_file_value "${POOL_TIMESERIES_PID_FILE}" "${POOL_TIMESERIES_PID:-}")"
  terminate_pid_and_children "${sampler_pid}" 'pool_timeseries' 2
  POOL_TIMESERIES_ACTIVE=0
  POOL_TIMESERIES_PID='UNSET'
}

record_pool_timeseries_summary() {
  POOL_TIMESERIES_SAMPLE_COUNT="$(awk -F ',' 'NR > 1 { count++ } END { print count + 0 }' "${POOL_TIMESERIES_FILE}" 2>/dev/null)"
  POOL_TIMESERIES_SAMPLE_ERROR_COUNT="$(awk -F ',' 'NR > 1 && $18 == 1 { count++ } END { print count + 0 }' "${POOL_TIMESERIES_FILE}" 2>/dev/null)"
  POOL_TIMESERIES_ABNORMAL_STATE_COUNT="$(awk -F ',' 'NR > 1 && $19 == 1 { count++ } END { print count + 0 }' "${POOL_TIMESERIES_FILE}" 2>/dev/null)"
  POOL_TIMESERIES_GATE_THROTTLED_COUNT="$(awk -F ',' 'NR > 1 && $14 == "THROTTLED" { count++ } END { print count + 0 }' "${POOL_TIMESERIES_FILE}" 2>/dev/null)"
  POOL_TIMESERIES_MAX_USED_PAGES="$(awk -F ',' 'NR > 1 && $9 ~ /^[0-9]+$/ { if ($9 > max_value) { max_value = $9 } } END { print max_value + 0 }' "${POOL_TIMESERIES_FILE}" 2>/dev/null)"
  POOL_TIMESERIES_MIN_FREE_PAGES="$(awk -F ',' 'NR > 1 && $10 ~ /^[0-9]+$/ { if (!seen || $10 < min_value) { min_value = $10; seen = 1 } } END { print seen ? min_value : 0 }' "${POOL_TIMESERIES_FILE}" 2>/dev/null)"
  POOL_TIMESERIES_MAX_DIRTY_PAGES="$(awk -F ',' 'NR > 1 && $11 ~ /^[0-9]+$/ { if ($11 > max_value) { max_value = $11 } } END { print max_value + 0 }' "${POOL_TIMESERIES_FILE}" 2>/dev/null)"
  POOL_TIMESERIES_MAX_PINNED_PAGES="$(awk -F ',' 'NR > 1 && $12 ~ /^[0-9]+$/ { if ($12 > max_value) { max_value = $12 } } END { print max_value + 0 }' "${POOL_TIMESERIES_FILE}" 2>/dev/null)"
  POOL_TIMESERIES_LAST_STATE="$(awk -F ',' 'NR > 1 { last_state = $5 } END { if (last_state == "") { last_state = "NA" } print last_state }' "${POOL_TIMESERIES_FILE}" 2>/dev/null)"
  POOL_TIMESERIES_LAST_GATE_STATE="$(awk -F ',' 'NR > 1 { last_gate_state = $14 } END { if (last_gate_state == "") { last_gate_state = "NA" } print last_gate_state }' "${POOL_TIMESERIES_FILE}" 2>/dev/null)"
  if (( POOL_TIMESERIES_ABNORMAL_STATE_COUNT > 0 )); then
    POOL_TIMESERIES_ABNORMAL_STATE_SEEN=1
  else
    POOL_TIMESERIES_ABNORMAL_STATE_SEEN=0
  fi

  printf 'POOL_TIMESERIES path=%s samples=%s sample_errors=%s abnormal_state_seen=%s abnormal_state_count=%s gate_throttled_samples=%s max_used_pages=%s min_free_pages=%s max_dirty_pages=%s max_pinned_pages=%s last_state=%s last_gate_state=%s\n' \
    "${POOL_TIMESERIES_FILE}" "${POOL_TIMESERIES_SAMPLE_COUNT}" \
    "${POOL_TIMESERIES_SAMPLE_ERROR_COUNT}" "${POOL_TIMESERIES_ABNORMAL_STATE_SEEN}" \
    "${POOL_TIMESERIES_ABNORMAL_STATE_COUNT}" "${POOL_TIMESERIES_GATE_THROTTLED_COUNT}" \
    "${POOL_TIMESERIES_MAX_USED_PAGES}" "${POOL_TIMESERIES_MIN_FREE_PAGES}" \
    "${POOL_TIMESERIES_MAX_DIRTY_PAGES}" "${POOL_TIMESERIES_MAX_PINNED_PAGES}" \
    "${POOL_TIMESERIES_LAST_STATE}" "${POOL_TIMESERIES_LAST_GATE_STATE}" >> "${SUMMARY_LOG}"
  log "pool_timeseries_summary path=${POOL_TIMESERIES_FILE} samples=${POOL_TIMESERIES_SAMPLE_COUNT} abnormal_state_seen=${POOL_TIMESERIES_ABNORMAL_STATE_SEEN}"
}

record_mechanism_timeseries_summary() {
  MECHANISM_TIMESERIES_SAMPLE_COUNT="$(awk -F ',' 'NR > 1 { count++ } END { print count + 0 }' "${MECHANISM_TIMESERIES_FILE}" 2>/dev/null)"
  MECHANISM_TIMESERIES_MAX_EVENT_READ_MISS_TOTAL="$(awk -F ',' 'NR > 1 && $5 ~ /^[0-9]+$/ { if ($5 > max_value) { max_value = $5 } } END { print max_value + 0 }' "${MECHANISM_TIMESERIES_FILE}" 2>/dev/null)"
  MECHANISM_TIMESERIES_MAX_RANGE_GET_REQUESTS="$(awk -F ',' 'NR > 1 && $6 ~ /^[0-9]+$/ { if ($6 > max_value) { max_value = $6 } } END { print max_value + 0 }' "${MECHANISM_TIMESERIES_FILE}" 2>/dev/null)"
  MECHANISM_TIMESERIES_MAX_RANGE_GET_BYTES="$(awk -F ',' 'NR > 1 && $7 ~ /^[0-9]+$/ { if ($7 > max_value) { max_value = $7 } } END { print max_value + 0 }' "${MECHANISM_TIMESERIES_FILE}" 2>/dev/null)"
  MECHANISM_TIMESERIES_MAX_RANGE_GET_AVG_BYTES="$(awk -F ',' 'NR > 1 && $8 ~ /^[0-9]+([.][0-9]+)?$/ { if ($8 + 0 > max_value) { max_value = $8 + 0 } } END { printf "%.3f", max_value + 0 }' "${MECHANISM_TIMESERIES_FILE}" 2>/dev/null)"
  MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_SAMPLES="$(awk -F ',' 'NR > 1 && $9 ~ /^[0-9]+$/ { if ($9 > max_value) { max_value = $9 } } END { print max_value + 0 }' "${MECHANISM_TIMESERIES_FILE}" 2>/dev/null)"
  MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_SUM="$(awk -F ',' 'NR > 1 && $10 ~ /^[0-9]+$/ { if ($10 > max_value) { max_value = $10 } } END { print max_value + 0 }' "${MECHANISM_TIMESERIES_FILE}" 2>/dev/null)"
  MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_PEAK="$(awk -F ',' 'NR > 1 && $11 ~ /^[0-9]+$/ { if ($11 > max_value) { max_value = $11 } } END { print max_value + 0 }' "${MECHANISM_TIMESERIES_FILE}" 2>/dev/null)"
  MECHANISM_TIMESERIES_MAX_FILE_PENDING_REMOTE_COMMIT_PAGES="$(awk -F ',' 'NR > 1 && $13 ~ /^[0-9]+$/ { if ($13 > max_value) { max_value = $13 } } END { print max_value + 0 }' "${MECHANISM_TIMESERIES_FILE}" 2>/dev/null)"
  MECHANISM_TIMESERIES_MAX_FILE_PINNED_PAGES="$(awk -F ',' 'NR > 1 && $14 ~ /^[0-9]+$/ { if ($14 > max_value) { max_value = $14 } } END { print max_value + 0 }' "${MECHANISM_TIMESERIES_FILE}" 2>/dev/null)"
  MECHANISM_TIMESERIES_MAX_MPU_QUEUE_PENDING="$(awk -F ',' 'NR > 1 && $15 ~ /^[0-9]+$/ { if ($15 > max_value) { max_value = $15 } } END { print max_value + 0 }' "${MECHANISM_TIMESERIES_FILE}" 2>/dev/null)"
  MECHANISM_TIMESERIES_MAX_MPU_QUEUE_INFLIGHT="$(awk -F ',' 'NR > 1 && $16 ~ /^[0-9]+$/ { if ($16 > max_value) { max_value = $16 } } END { print max_value + 0 }' "${MECHANISM_TIMESERIES_FILE}" 2>/dev/null)"
  MECHANISM_TIMESERIES_MAX_MPU_QUEUE_PENDING_PEAK="$(awk -F ',' 'NR > 1 && $17 ~ /^[0-9]+$/ { if ($17 > max_value) { max_value = $17 } } END { print max_value + 0 }' "${MECHANISM_TIMESERIES_FILE}" 2>/dev/null)"
  MECHANISM_TIMESERIES_MAX_MPU_QUEUE_INFLIGHT_PEAK="$(awk -F ',' 'NR > 1 && $18 ~ /^[0-9]+$/ { if ($18 > max_value) { max_value = $18 } } END { print max_value + 0 }' "${MECHANISM_TIMESERIES_FILE}" 2>/dev/null)"
  MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_NONZERO_SAMPLES="$(awk -F ',' 'NR > 1 && $19 ~ /^[0-9]+$/ { if ($19 > max_value) { max_value = $19 } } END { print max_value + 0 }' "${MECHANISM_TIMESERIES_FILE}" 2>/dev/null)"
  MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_GE_2_SAMPLES="$(awk -F ',' 'NR > 1 && $20 ~ /^[0-9]+$/ { if ($20 > max_value) { max_value = $20 } } END { print max_value + 0 }' "${MECHANISM_TIMESERIES_FILE}" 2>/dev/null)"
  MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_GE_4_SAMPLES="$(awk -F ',' 'NR > 1 && $21 ~ /^[0-9]+$/ { if ($21 > max_value) { max_value = $21 } } END { print max_value + 0 }' "${MECHANISM_TIMESERIES_FILE}" 2>/dev/null)"
  MECHANISM_TIMESERIES_MAX_BACKPRESSURE_NOTIFY_OPEN_TOTAL="$(awk -F ',' 'NR > 1 && $24 ~ /^[0-9]+$/ { if ($24 > max_value) { max_value = $24 } } END { print max_value + 0 }' "${MECHANISM_TIMESERIES_FILE}" 2>/dev/null)"
  MECHANISM_TIMESERIES_MAX_BACKPRESSURE_ENTER_THROTTLED_TOTAL="$(awk -F ',' 'NR > 1 && $25 ~ /^[0-9]+$/ { if ($25 > max_value) { max_value = $25 } } END { print max_value + 0 }' "${MECHANISM_TIMESERIES_FILE}" 2>/dev/null)"
  MECHANISM_TIMESERIES_MAX_BACKPRESSURE_EXIT_THROTTLED_TOTAL="$(awk -F ',' 'NR > 1 && $26 ~ /^[0-9]+$/ { if ($26 > max_value) { max_value = $26 } } END { print max_value + 0 }' "${MECHANISM_TIMESERIES_FILE}" 2>/dev/null)"
  MECHANISM_TIMESERIES_MAX_BACKPRESSURE_WAIT_WAKEUP_TOTAL="$(awk -F ',' 'NR > 1 && $27 ~ /^[0-9]+$/ { if ($27 > max_value) { max_value = $27 } } END { print max_value + 0 }' "${MECHANISM_TIMESERIES_FILE}" 2>/dev/null)"
  MECHANISM_TIMESERIES_MAX_BACKPRESSURE_WAIT_TIMEOUT_TOTAL="$(awk -F ',' 'NR > 1 && $28 ~ /^[0-9]+$/ { if ($28 > max_value) { max_value = $28 } } END { print max_value + 0 }' "${MECHANISM_TIMESERIES_FILE}" 2>/dev/null)"
  MECHANISM_TIMESERIES_MAX_UPLOAD_PART_REQUESTS="$(awk -F ',' 'NR > 1 && $32 ~ /^[0-9]+$/ { if ($32 > max_value) { max_value = $32 } } END { print max_value + 0 }' "${MECHANISM_TIMESERIES_FILE}" 2>/dev/null)"
  MECHANISM_TIMESERIES_MAX_WRITE_AMPLIFICATION="$(awk -F ',' 'NR > 1 && $33 ~ /^[0-9]+([.][0-9]+)?$/ { if ($33 + 0 > max_value) { max_value = $33 + 0 } } END { printf "%.6f", max_value + 0 }' "${MECHANISM_TIMESERIES_FILE}" 2>/dev/null)"
  MECHANISM_TIMESERIES_MAX_DIRTY_WRITE_AMPLIFICATION="$(awk -F ',' 'NR > 1 && $45 ~ /^[0-9]+([.][0-9]+)?$/ { if ($45 + 0 > max_value) { max_value = $45 + 0 } } END { printf "%.6f", max_value + 0 }' "${MECHANISM_TIMESERIES_FILE}" 2>/dev/null)"
  MECHANISM_TIMESERIES_MAX_EMERGENCY_FINALIZE_TOTAL="$(awk -F ',' 'NR > 1 && $34 ~ /^[0-9]+$/ { if ($34 > max_value) { max_value = $34 } } END { print max_value + 0 }' "${MECHANISM_TIMESERIES_FILE}" 2>/dev/null)"
  MECHANISM_TIMESERIES_MAX_READ_MISS_POOL_PENDING="$(awk -F ',' 'NR > 1 && $35 ~ /^[0-9]+$/ { if ($35 > max_value) { max_value = $35 } } END { print max_value + 0 }' "${MECHANISM_TIMESERIES_FILE}" 2>/dev/null)"
  MECHANISM_TIMESERIES_MAX_READ_MISS_POOL_INFLIGHT="$(awk -F ',' 'NR > 1 && $36 ~ /^[0-9]+$/ { if ($36 > max_value) { max_value = $36 } } END { print max_value + 0 }' "${MECHANISM_TIMESERIES_FILE}" 2>/dev/null)"
  MECHANISM_TIMESERIES_MAX_READ_MISS_POOL_PENDING_PEAK="$(awk -F ',' 'NR > 1 && $37 ~ /^[0-9]+$/ { if ($37 > max_value) { max_value = $37 } } END { print max_value + 0 }' "${MECHANISM_TIMESERIES_FILE}" 2>/dev/null)"
  MECHANISM_TIMESERIES_MAX_READ_MISS_POOL_INFLIGHT_PEAK="$(awk -F ',' 'NR > 1 && $38 ~ /^[0-9]+$/ { if ($38 > max_value) { max_value = $38 } } END { print max_value + 0 }' "${MECHANISM_TIMESERIES_FILE}" 2>/dev/null)"
  MECHANISM_TIMESERIES_MAX_DISPATCHER_FSYNC_WAIT_PENDING_MS="$(awk -F ',' 'NR > 1 && $39 ~ /^[0-9]+$/ { if ($39 > max_value) { max_value = $39 } } END { print max_value + 0 }' "${MECHANISM_TIMESERIES_FILE}" 2>/dev/null)"
  MECHANISM_TIMESERIES_MAX_DISPATCHER_FSYNC_TOTAL_MS="$(awk -F ',' 'NR > 1 && $40 ~ /^[0-9]+$/ { if ($40 > max_value) { max_value = $40 } } END { print max_value + 0 }' "${MECHANISM_TIMESERIES_FILE}" 2>/dev/null)"
  MECHANISM_TIMESERIES_MAX_DISPATCHER_FILE_CLOSE_WAIT_PENDING_MS="$(awk -F ',' 'NR > 1 && $41 ~ /^[0-9]+$/ { if ($41 > max_value) { max_value = $41 } } END { print max_value + 0 }' "${MECHANISM_TIMESERIES_FILE}" 2>/dev/null)"
  MECHANISM_TIMESERIES_MAX_DISPATCHER_FILE_CLOSE_TOTAL_MS="$(awk -F ',' 'NR > 1 && $42 ~ /^[0-9]+$/ { if ($42 > max_value) { max_value = $42 } } END { print max_value + 0 }' "${MECHANISM_TIMESERIES_FILE}" 2>/dev/null)"
  MECHANISM_TIMESERIES_MAX_DISPATCHER_EVICTION_PRESSURE_MS="$(awk -F ',' 'NR > 1 && $43 ~ /^[0-9]+$/ { if ($43 > max_value) { max_value = $43 } } END { print max_value + 0 }' "${MECHANISM_TIMESERIES_FILE}" 2>/dev/null)"
  MECHANISM_TIMESERIES_MAX_LOCAL_DURABLE_BYTES="$(awk -F ',' 'NR > 1 && $57 ~ /^[0-9]+$/ { if ($57 > max_value) { max_value = $57 } } END { print max_value + 0 }' "${MECHANISM_TIMESERIES_FILE}" 2>/dev/null)"
  MECHANISM_TIMESERIES_MAX_LOCAL_DURABLE_EXTENT_COUNT="$(awk -F ',' 'NR > 1 && $58 ~ /^[0-9]+$/ { if ($58 > max_value) { max_value = $58 } } END { print max_value + 0 }' "${MECHANISM_TIMESERIES_FILE}" 2>/dev/null)"
  MECHANISM_TIMESERIES_MAX_MANIFEST_VISIBLE_GENERATION="$(awk -F ',' 'NR > 1 && $59 ~ /^[0-9]+$/ { if ($59 > max_value) { max_value = $59 } } END { print max_value + 0 }' "${MECHANISM_TIMESERIES_FILE}" 2>/dev/null)"
  MECHANISM_TIMESERIES_MAX_MANIFEST_RETAINED_WAL_REF_COUNT="$(awk -F ',' 'NR > 1 && $60 ~ /^[0-9]+$/ { if ($60 > max_value) { max_value = $60 } } END { print max_value + 0 }' "${MECHANISM_TIMESERIES_FILE}" 2>/dev/null)"
  MECHANISM_TIMESERIES_MAX_WAL_SEGMENT_COUNT="$(awk -F ',' 'NR > 1 && $61 ~ /^[0-9]+$/ { if ($61 > max_value) { max_value = $61 } } END { print max_value + 0 }' "${MECHANISM_TIMESERIES_FILE}" 2>/dev/null)"
  MECHANISM_TIMESERIES_MAX_WAL_LOGICAL_BYTES="$(awk -F ',' 'NR > 1 && $62 ~ /^[0-9]+$/ { if ($62 > max_value) { max_value = $62 } } END { print max_value + 0 }' "${MECHANISM_TIMESERIES_FILE}" 2>/dev/null)"
  MECHANISM_TIMESERIES_MAX_WAL_ALLOCATED_BYTES="$(awk -F ',' 'NR > 1 && $63 ~ /^[0-9]+$/ { if ($63 > max_value) { max_value = $63 } } END { print max_value + 0 }' "${MECHANISM_TIMESERIES_FILE}" 2>/dev/null)"
  MECHANISM_TIMESERIES_MAX_WAL_SEGMENTS_EXAMINED="$(awk -F ',' 'NR > 1 && $64 ~ /^[0-9]+$/ { if ($64 > max_value) { max_value = $64 } } END { print max_value + 0 }' "${MECHANISM_TIMESERIES_FILE}" 2>/dev/null)"
  MECHANISM_TIMESERIES_MAX_WAL_SEGMENTS_REMOVED="$(awk -F ',' 'NR > 1 && $65 ~ /^[0-9]+$/ { if ($65 > max_value) { max_value = $65 } } END { print max_value + 0 }' "${MECHANISM_TIMESERIES_FILE}" 2>/dev/null)"
  MECHANISM_TIMESERIES_MAX_WAL_BYTES_REMOVED="$(awk -F ',' 'NR > 1 && $66 ~ /^[0-9]+$/ { if ($66 > max_value) { max_value = $66 } } END { print max_value + 0 }' "${MECHANISM_TIMESERIES_FILE}" 2>/dev/null)"
  MECHANISM_TIMESERIES_MAX_WAL_ACTIVE_SEGMENT_BASE_OFFSET="$(awk -F ',' 'NR > 1 && $67 ~ /^[0-9]+$/ { if ($67 > max_value) { max_value = $67 } } END { print max_value + 0 }' "${MECHANISM_TIMESERIES_FILE}" 2>/dev/null)"
  MECHANISM_TIMESERIES_MAX_WAL_PROTECTED_REF_COUNT="$(awk -F ',' 'NR > 1 && $68 ~ /^[0-9]+$/ { if ($68 > max_value) { max_value = $68 } } END { print max_value + 0 }' "${MECHANISM_TIMESERIES_FILE}" 2>/dev/null)"
  MECHANISM_TIMESERIES_MAX_WAL_PENDING_REF_COUNT="$(awk -F ',' 'NR > 1 && $69 ~ /^[0-9]+$/ { if ($69 > max_value) { max_value = $69 } } END { print max_value + 0 }' "${MECHANISM_TIMESERIES_FILE}" 2>/dev/null)"
  MECHANISM_TIMESERIES_LAST_GATE_STATE="$(awk -F ',' 'NR > 1 { last_gate_state = $12 } END { if (last_gate_state == "") { last_gate_state = "NA" } print last_gate_state }' "${MECHANISM_TIMESERIES_FILE}" 2>/dev/null)"

  printf 'MECHANISM_TIMESERIES path=%s samples=%s max_event_read_miss_total=%s max_range_get_requests=%s max_range_get_bytes=%s max_range_get_avg_bytes=%s max_mpu_queue_depth_samples=%s max_mpu_queue_depth_sum=%s max_mpu_queue_depth_peak=%s max_file_pending_remote_commit_pages=%s max_file_pinned_pages=%s max_mpu_queue_pending=%s max_mpu_queue_inflight=%s max_mpu_queue_pending_peak=%s max_mpu_queue_inflight_peak=%s max_mpu_queue_depth_nonzero_samples=%s max_mpu_queue_depth_ge_2_samples=%s max_mpu_queue_depth_ge_4_samples=%s max_backpressure_notify_open_total=%s max_backpressure_enter_throttled_total=%s max_backpressure_exit_throttled_total=%s max_backpressure_wait_wakeup_total=%s max_backpressure_wait_timeout_total=%s max_upload_part_requests=%s max_write_amplification=%s max_dirty_write_amplification=%s max_emergency_finalize_total=%s max_read_miss_pool_pending=%s max_read_miss_pool_inflight=%s max_read_miss_pool_pending_peak=%s max_read_miss_pool_inflight_peak=%s max_dispatcher_fsync_wait_pending_ms=%s max_dispatcher_fsync_total_ms=%s max_dispatcher_file_close_wait_pending_ms=%s max_dispatcher_file_close_total_ms=%s max_dispatcher_eviction_pressure_ms=%s max_local_durable_bytes=%s max_local_durable_extent_count=%s max_manifest_visible_generation=%s max_manifest_retained_wal_ref_count=%s max_wal_segment_count=%s max_wal_logical_bytes=%s max_wal_allocated_bytes=%s max_wal_segments_examined=%s max_wal_segments_removed=%s max_wal_bytes_removed=%s max_wal_active_segment_base_offset=%s max_wal_protected_ref_count=%s max_wal_pending_ref_count=%s last_gate_state=%s last_source=%s\n' \
    "${MECHANISM_TIMESERIES_FILE}" "${MECHANISM_TIMESERIES_SAMPLE_COUNT}" \
    "${MECHANISM_TIMESERIES_MAX_EVENT_READ_MISS_TOTAL}" "${MECHANISM_TIMESERIES_MAX_RANGE_GET_REQUESTS}" \
    "${MECHANISM_TIMESERIES_MAX_RANGE_GET_BYTES}" "${MECHANISM_TIMESERIES_MAX_RANGE_GET_AVG_BYTES}" \
    "${MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_SAMPLES}" "${MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_SUM}" \
    "${MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_PEAK}" "${MECHANISM_TIMESERIES_MAX_FILE_PENDING_REMOTE_COMMIT_PAGES}" \
    "${MECHANISM_TIMESERIES_MAX_FILE_PINNED_PAGES}" "${MECHANISM_TIMESERIES_MAX_MPU_QUEUE_PENDING}" \
    "${MECHANISM_TIMESERIES_MAX_MPU_QUEUE_INFLIGHT}" "${MECHANISM_TIMESERIES_MAX_MPU_QUEUE_PENDING_PEAK}" \
    "${MECHANISM_TIMESERIES_MAX_MPU_QUEUE_INFLIGHT_PEAK}" "${MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_NONZERO_SAMPLES}" \
    "${MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_GE_2_SAMPLES}" "${MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_GE_4_SAMPLES}" \
    "${MECHANISM_TIMESERIES_MAX_BACKPRESSURE_NOTIFY_OPEN_TOTAL}" "${MECHANISM_TIMESERIES_MAX_BACKPRESSURE_ENTER_THROTTLED_TOTAL}" \
    "${MECHANISM_TIMESERIES_MAX_BACKPRESSURE_EXIT_THROTTLED_TOTAL}" "${MECHANISM_TIMESERIES_MAX_BACKPRESSURE_WAIT_WAKEUP_TOTAL}" \
    "${MECHANISM_TIMESERIES_MAX_BACKPRESSURE_WAIT_TIMEOUT_TOTAL}" "${MECHANISM_TIMESERIES_MAX_UPLOAD_PART_REQUESTS}" \
    "${MECHANISM_TIMESERIES_MAX_WRITE_AMPLIFICATION}" "${MECHANISM_TIMESERIES_MAX_DIRTY_WRITE_AMPLIFICATION}" "${MECHANISM_TIMESERIES_MAX_EMERGENCY_FINALIZE_TOTAL}" \
    "${MECHANISM_TIMESERIES_MAX_READ_MISS_POOL_PENDING}" "${MECHANISM_TIMESERIES_MAX_READ_MISS_POOL_INFLIGHT}" \
    "${MECHANISM_TIMESERIES_MAX_READ_MISS_POOL_PENDING_PEAK}" "${MECHANISM_TIMESERIES_MAX_READ_MISS_POOL_INFLIGHT_PEAK}" \
    "${MECHANISM_TIMESERIES_MAX_DISPATCHER_FSYNC_WAIT_PENDING_MS}" "${MECHANISM_TIMESERIES_MAX_DISPATCHER_FSYNC_TOTAL_MS}" \
    "${MECHANISM_TIMESERIES_MAX_DISPATCHER_FILE_CLOSE_WAIT_PENDING_MS}" "${MECHANISM_TIMESERIES_MAX_DISPATCHER_FILE_CLOSE_TOTAL_MS}" \
    "${MECHANISM_TIMESERIES_MAX_DISPATCHER_EVICTION_PRESSURE_MS}" \
    "${MECHANISM_TIMESERIES_MAX_LOCAL_DURABLE_BYTES}" "${MECHANISM_TIMESERIES_MAX_LOCAL_DURABLE_EXTENT_COUNT}" \
    "${MECHANISM_TIMESERIES_MAX_MANIFEST_VISIBLE_GENERATION}" "${MECHANISM_TIMESERIES_MAX_MANIFEST_RETAINED_WAL_REF_COUNT}" \
    "${MECHANISM_TIMESERIES_MAX_WAL_SEGMENT_COUNT}" "${MECHANISM_TIMESERIES_MAX_WAL_LOGICAL_BYTES}" \
    "${MECHANISM_TIMESERIES_MAX_WAL_ALLOCATED_BYTES}" "${MECHANISM_TIMESERIES_MAX_WAL_SEGMENTS_EXAMINED}" \
    "${MECHANISM_TIMESERIES_MAX_WAL_SEGMENTS_REMOVED}" "${MECHANISM_TIMESERIES_MAX_WAL_BYTES_REMOVED}" \
    "${MECHANISM_TIMESERIES_MAX_WAL_ACTIVE_SEGMENT_BASE_OFFSET}" "${MECHANISM_TIMESERIES_MAX_WAL_PROTECTED_REF_COUNT}" \
    "${MECHANISM_TIMESERIES_MAX_WAL_PENDING_REF_COUNT}" \
    "${MECHANISM_TIMESERIES_LAST_GATE_STATE}" \
    "${LAST_MECHANISM_SAMPLE_SOURCE:-none}" >> "${SUMMARY_LOG}"
  log "mechanism_timeseries_summary path=${MECHANISM_TIMESERIES_FILE} samples=${MECHANISM_TIMESERIES_SAMPLE_COUNT}"
}

launch_watchdog() {
  local watchdog_pid
  if [[ "${WATCHDOG_ENABLE}" != '1' ]]; then
    printf '%s\n' 'DISABLED' > "${WATCHDOG_PID_FILE}"
    log 'watchdog disabled by H6B2_WATCHDOG_ENABLE=0'
    return 0
  fi

  nohup bash "${ROOT_DIR}/tests/scripts/h6b2_watchdog.sh" "${RUN_DIR}" \
    >> "${WATCHDOG_STDOUT_LOG}" 2>> "${WATCHDOG_STDERR_LOG}" < /dev/null &
  watchdog_pid="$!"
  printf '%s\n' "${watchdog_pid}" > "${WATCHDOG_PID_FILE}"
  log "watchdog_started pid=${watchdog_pid} trace=${WATCHDOG_TRACE_LOG} status=${WATCHDOG_STATUS_FILE}"
}

launch_fault_injector() {
  local injector_pid
  if [[ "${FAULT_INJECT_MODE}" != 'kill_worker' ]]; then
    write_fault_injection_status
    return 0
  fi

  write_fault_injection_status
  nohup bash "${ROOT_DIR}/tests/scripts/h6b2_fault_injector.sh" "${RUN_DIR}" \
    >> "${FAULT_INJECTION_LOG}" 2>&1 < /dev/null &
  injector_pid="$!"
  printf '%s\n' "${injector_pid}" > "${FAULT_INJECTOR_PID_FILE}"
  log "fault_injection_armed mode=${FAULT_INJECT_MODE} injector_pid=${injector_pid} target_pid_file=${WORKER_PID_FILE}"
}

stats_json_value() {
  local json_file="$1"
  local dotted_key="$2"
  local fallback="$3"
  python3 - "${json_file}" "${dotted_key}" "${fallback}" <<'PY'
import json
import pathlib
import sys

path = pathlib.Path(sys.argv[1])
dotted_key = sys.argv[2]
fallback = sys.argv[3]
try:
    data = json.loads(path.read_text(encoding="utf-8"))
except Exception:
    print(fallback)
    sys.exit(0)
value = data
for part in dotted_key.split("."):
    if isinstance(value, dict) and part in value:
        value = value[part]
    else:
        print(fallback)
        sys.exit(0)
if value is None:
    print(fallback)
elif isinstance(value, bool):
    print("true" if value else "false")
else:
    print(value)
PY
}

capture_longrun_stats_json() {
  local output_file="$1"
  local shm_name="${2:-${ACTIVE_SINGLE_SESSION_SHM_NAME:-${TACHYON_SHM_NAME:-}}}"
  if [[ -z "${shm_name}" ]]; then
    printf '%s\n' 'missing_longrun_shm_name' > "${output_file}.stderr"
    return 1
  fi
  H6B2_LONGRUN_SHM_NAME="${shm_name}" timeout 15 bash -lc '
    set +e
    cd "$1" || exit 1
    source tachyon.env >/dev/null 2>&1
    export TACHYON_SHM_NAME="${H6B2_LONGRUN_SHM_NAME}"
    "$2" stats --json
  ' bash "${ROOT_DIR}" "${RECOVER_BIN}" \
    > "${output_file}" 2>"${output_file}.stderr"
}

current_owner_session() {
  local snapshot_file="$1"
  local session_id
  capture_longrun_stats_json "${snapshot_file}" || true
  session_id="$(stats_json_value "${snapshot_file}" 'session_id' 'NA')"
  printf '%s\n' "${session_id}"
}

emit_fault_recovery_event() {
  local event_name="$1"
  local phase_name="$2"
  local detail="$3"
  local worker_pid_value="${4:-NA}"
  local owner_session_value="${5:-NA}"
  local now_epoch now_utc elapsed duration_since_prev recovery_elapsed escaped_detail

  now_epoch="$(date +%s)"
  now_utc="$(date -u '+%Y-%m-%dT%H:%M:%SZ')"
  elapsed=$((now_epoch - START_EPOCH))
  duration_since_prev=''
  if (( LONGRUN_RECOVERY_LAST_EVENT_EPOCH > 0 )); then
    duration_since_prev=$((now_epoch - LONGRUN_RECOVERY_LAST_EVENT_EPOCH))
  fi
  LONGRUN_RECOVERY_LAST_EVENT_EPOCH="${now_epoch}"
  recovery_elapsed=''
  if (( LONGRUN_RECOVERY_START_EPOCH > 0 )); then
    recovery_elapsed=$((now_epoch - LONGRUN_RECOVERY_START_EPOCH))
  fi

  printf '%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s\n' \
    "${RUN_ID}" "${event_name}" "${phase_name}" "${now_epoch}" "${now_utc}" \
    "${elapsed}" "${duration_since_prev}" "${recovery_elapsed}" \
    "${worker_pid_value}" "${owner_session_value}" "${detail//,/;}" >> "${FAULT_RECOVERY_TIMELINE_FILE}"

  escaped_detail="$(json_escape_string "${detail}")"
  printf '{"run_id":"%s","event":"%s","phase":"%s","event_epoch":%s,"event_utc":"%s","elapsed_sec":%s,"duration_since_prev_sec":"%s","recovery_elapsed_sec":"%s","worker_pid":"%s","owner_session":"%s","detail":"%s"}\n' \
    "${RUN_ID}" "${event_name}" "${phase_name}" "${now_epoch}" "${now_utc}" \
    "${elapsed}" "${duration_since_prev}" "${recovery_elapsed}" \
    "${worker_pid_value}" "${owner_session_value}" "${escaped_detail}" >> "${FAULT_RECOVERY_EVENTS_FILE}"
}

append_csv_value() {
  local current="$1"
  local value="$2"
  if [[ -z "${current}" || "${current}" == 'NA' ]]; then
    printf '%s\n' "${value}"
  else
    printf '%s,%s\n' "${current}" "${value}"
  fi
}

wait_for_longrun_owner_takeover() {
  local start_epoch now_epoch elapsed snapshot_file takeover_eligible owner_status heartbeat_age threshold
  snapshot_file="${RUN_DIR}/longrun_owner_takeover_wait.json"
  start_epoch="$(date +%s)"
  emit_fault_recovery_event 'restart_wait_owner_start' 'restart' 'waiting_for_owner_takeover' "${WORKER_PID}" "${LONGRUN_RECOVERY_OWNER_SESSION_BEFORE}"
  while true; do
    capture_longrun_stats_json "${snapshot_file}" || true
    takeover_eligible="$(stats_json_value "${snapshot_file}" 'owner.takeover_eligible' 'false')"
    owner_status="$(stats_json_value "${snapshot_file}" 'owner.status' 'unknown')"
    heartbeat_age="$(stats_json_value "${snapshot_file}" 'owner.heartbeat_age_ms' 'NA')"
    threshold="$(stats_json_value "${snapshot_file}" 'owner.takeover_threshold_ms' 'NA')"
    if [[ "${takeover_eligible}" == 'true' ]]; then
      now_epoch="$(date +%s)"
      LONGRUN_RECOVERY_TAKEOVER_WAIT_SEC=$((now_epoch - start_epoch))
      emit_fault_recovery_event 'restart_takeover_ready' 'restart' "owner_status=${owner_status};heartbeat_age_ms=${heartbeat_age};threshold_ms=${threshold}" "${WORKER_PID}" "${LONGRUN_RECOVERY_OWNER_SESSION_BEFORE}"
      return 0
    fi
    now_epoch="$(date +%s)"
    elapsed=$((now_epoch - start_epoch))
    if (( elapsed >= LONGRUN_RECOVERY_OWNER_TAKEOVER_TIMEOUT_SEC )); then
      LONGRUN_RECOVERY_TAKEOVER_WAIT_SEC="${elapsed}"
      LONGRUN_RECOVERY_RESULT='FAILED'
      LONGRUN_RECOVERY_REASON="owner_takeover_timeout status=${owner_status} age_ms=${heartbeat_age} threshold_ms=${threshold}"
      emit_fault_recovery_event 'restart_takeover_timeout' 'restart' "${LONGRUN_RECOVERY_REASON}" "${WORKER_PID}" "${LONGRUN_RECOVERY_OWNER_SESSION_BEFORE}"
      return 1
    fi
    sleep 0.2
  done
}

run_longrun_recover_orphans() {
  local recover_log recover_rc shm_name
  recover_log="${RUN_DIR}/longrun_recover_orphans.out"
  shm_name="${ACTIVE_SINGLE_SESSION_SHM_NAME:-${TACHYON_SHM_NAME:-}}"
  if [[ -z "${shm_name}" ]]; then
    LONGRUN_RECOVERY_RESULT='FAILED'
    LONGRUN_RECOVERY_REASON='recover-orphans_missing_longrun_shm_name'
    emit_fault_recovery_event 'recover_failed' 'recover' "${LONGRUN_RECOVERY_REASON};log=${recover_log}" "${WORKER_PID}" "${LONGRUN_RECOVERY_OWNER_SESSION_BEFORE}"
    return 1
  fi
  emit_fault_recovery_event 'recover_start' 'recover' 'tachyon_recover recover-orphans' "${WORKER_PID}" "${LONGRUN_RECOVERY_OWNER_SESSION_BEFORE}"
  H6B2_LONGRUN_SHM_NAME="${shm_name}" timeout "${LONGRUN_RECOVERY_RECOVER_TIMEOUT_SEC}" bash -lc '
    set +e
    cd "$1" || exit 1
    source tachyon.env >/dev/null 2>&1
    export TACHYON_SHM_NAME="${H6B2_LONGRUN_SHM_NAME}"
    "$2" recover-orphans
  ' bash "${ROOT_DIR}" "${RECOVER_BIN}" \
    > "${recover_log}" 2>&1
  recover_rc=$?
  if [[ "${recover_rc}" -ne 0 ]]; then
    LONGRUN_RECOVERY_RESULT='FAILED'
    LONGRUN_RECOVERY_REASON="recover-orphans_failed rc=${recover_rc}"
    emit_fault_recovery_event 'recover_failed' 'recover' "${LONGRUN_RECOVERY_REASON};log=${recover_log}" "${WORKER_PID}" "${LONGRUN_RECOVERY_OWNER_SESSION_BEFORE}"
    return 1
  fi
  LONGRUN_RECOVERY_RECOVER_OK=1
  emit_fault_recovery_event 'recover_done' 'recover' "recover-orphans_ok log=${recover_log}" "${WORKER_PID}" "${LONGRUN_RECOVERY_OWNER_SESSION_BEFORE}"
  return 0
}

restart_longrun_worker_and_wait_ready() {
  local worker_log="$1"
  local single_shm_name="$2"
  local new_worker_pid snapshot_file
  emit_fault_recovery_event 'worker_restart_start' 'restart' 'starting_tachyon_worker' 'NA' "${LONGRUN_RECOVERY_OWNER_SESSION_BEFORE}"
  export TACHYON_SHM_NAME="${single_shm_name}"
  "${WORKER_BIN}" > >(python3 -u "${COMPACT_LOG_FILTER_BIN}" --mode worker >>"${worker_log}") 2>&1 &
  new_worker_pid="$!"
  WORKER_PID="${new_worker_pid}"
  LONGRUN_RECOVERY_WORKER_PID_AFTER="${new_worker_pid}"
  WORKER_EXIT_REASON='RUNNING'
  printf '%s\n' "${new_worker_pid}" > "${WORKER_PID_FILE}"
  write_fault_injection_status
  write_pool_timeseries_shm_name "${single_shm_name}"
  if ! wait_for_worker_ready_single_session "${new_worker_pid}" "${worker_log}" 30; then
    LONGRUN_RECOVERY_RESULT='FAILED'
    LONGRUN_RECOVERY_REASON='worker_restart_ready_timeout'
    emit_fault_recovery_event 'worker_ready_after_recovery_failed' 'restart' "${LONGRUN_RECOVERY_REASON}" "${new_worker_pid}" "${LONGRUN_RECOVERY_OWNER_SESSION_BEFORE}"
    return 1
  fi
  snapshot_file="${RUN_DIR}/longrun_after_restart_ready.json"
  LONGRUN_RECOVERY_OWNER_SESSION_AFTER="$(current_owner_session "${snapshot_file}")"
  LONGRUN_RECOVERY_WORKER_READY_AFTER_RESTART=1
  WORKER_EXIT_REASON='READY'
  write_fault_injection_status
  emit_fault_recovery_event 'worker_ready_after_recovery' 'restart' 'READY' "${new_worker_pid}" "${LONGRUN_RECOVERY_OWNER_SESSION_AFTER}"
  return 0
}

perform_longrun_recovery_now() {
  local _elapsed="$1"
  local worker_log="$2"
  local single_shm_name="$3"
  local old_worker_pid snapshot_file kill_wait_start now_epoch
  local recovery_index scheduled_sec duration_sec

  if [[ "${LONGRUN_RECOVERY_ENABLE}" != '1' ]] || (( LONGRUN_RECOVERY_TRIGGERED_COUNT >= FAULT_INJECT_COUNT )); then
    return 0
  fi

  recovery_index=$((LONGRUN_RECOVERY_TRIGGERED_COUNT + 1))
  scheduled_sec="${FAULT_INJECT_SCHEDULE[$LONGRUN_RECOVERY_TRIGGERED_COUNT]}"
  LONGRUN_RECOVERY_TRIGGERED=1
  LONGRUN_RECOVERY_TRIGGERED_COUNT=$((LONGRUN_RECOVERY_TRIGGERED_COUNT + 1))
  LONGRUN_RECOVERY_RESULT='RUNNING'
  LONGRUN_RECOVERY_REASON='running'
  LONGRUN_RECOVERY_START_EPOCH="$(date +%s)"
  if (( LONGRUN_RECOVERY_FIRST_TRIGGER_ELAPSED_SEC <= 0 )); then
    LONGRUN_RECOVERY_FIRST_TRIGGER_ELAPSED_SEC=$((LONGRUN_RECOVERY_START_EPOCH - START_EPOCH))
    LONGRUN_RECOVERY_TRIGGER_ELAPSED_SEC="${LONGRUN_RECOVERY_FIRST_TRIGGER_ELAPSED_SEC}"
  fi
  LONGRUN_RECOVERY_TRIGGER_ELAPSED_SECS="$(append_csv_value "${LONGRUN_RECOVERY_TRIGGER_ELAPSED_SECS}" "$((LONGRUN_RECOVERY_START_EPOCH - START_EPOCH))")"
  LONGRUN_RECOVERY_LAST_EVENT_EPOCH=0
  old_worker_pid="${WORKER_PID}"
  LONGRUN_RECOVERY_WORKER_PID_BEFORE="${old_worker_pid}"
  snapshot_file="${RUN_DIR}/longrun_before_fault.json"
  LONGRUN_RECOVERY_OWNER_SESSION_BEFORE="$(current_owner_session "${snapshot_file}")"
  emit_fault_recovery_event 'fault_inject_start' 'fault' "kill_worker_for_recover_and_continue index=${recovery_index};scheduled_sec=${scheduled_sec}" "${old_worker_pid}" "${LONGRUN_RECOVERY_OWNER_SESSION_BEFORE}"
  kill -9 "${old_worker_pid}" >/dev/null 2>&1 || true
  kill_wait_start="$(date +%s)"
  while kill -0 "${old_worker_pid}" >/dev/null 2>&1; do
    now_epoch="$(date +%s)"
    if (( now_epoch - kill_wait_start >= 10 )); then
      break
    fi
    sleep 0.1
  done
  wait "${old_worker_pid}" 2>/dev/null || true
  FAULT_INJECTION_REQUESTED=1
  FAULT_INJECTION_TRIGGERED=1
  FAULT_INJECTION_PHASE='LONGRUN_RECOVERY'
  FAULT_INJECTION_RESULT='KILLED'
  FAULT_INJECTION_REASON="longrun_recovery_kill_worker_index_${recovery_index}_scheduled_${scheduled_sec}"
  WORKER_EXIT_REASON='LONGRUN_RECOVERY_FAULT_INJECTED'
  write_fault_injection_status
  emit_fault_recovery_event 'fault_inject_done' 'fault' 'worker_killed' "${old_worker_pid}" "${LONGRUN_RECOVERY_OWNER_SESSION_BEFORE}"

  if ! wait_for_longrun_owner_takeover; then
    LAST_CASE='longrun_recovery_owner_takeover'
    LAST_LOG="${FAULT_RECOVERY_TIMELINE_FILE}"
    LAST_CLASS='BLOCKED_ENV'
    LAST_RC=77
    return 1
  fi
  if ! run_longrun_recover_orphans; then
    LAST_CASE='longrun_recovery_recover_orphans'
    LAST_LOG="${RUN_DIR}/longrun_recover_orphans.out"
    LAST_CLASS='KEEP_BLOCKED'
    LAST_RC=1
    return 1
  fi
  LONGRUN_RECOVERY_RECOVER_OK_COUNT=$((LONGRUN_RECOVERY_RECOVER_OK_COUNT + 1))
  if ! restart_longrun_worker_and_wait_ready "${worker_log}" "${single_shm_name}"; then
    LAST_CASE='longrun_recovery_worker_restart'
    LAST_LOG="${worker_log}"
    LAST_CLASS='KEEP_BLOCKED'
    LAST_RC=1
    return 1
  fi
  LONGRUN_RECOVERY_WORKER_READY_COUNT=$((LONGRUN_RECOVERY_WORKER_READY_COUNT + 1))
  if [[ "${old_worker_pid}" != "${LONGRUN_RECOVERY_WORKER_PID_AFTER}" ]]; then
    LONGRUN_RECOVERY_WORKER_PID_SWITCHED_COUNT=$((LONGRUN_RECOVERY_WORKER_PID_SWITCHED_COUNT + 1))
  fi

  LONGRUN_RECOVERY_COMPLETED_COUNT=$((LONGRUN_RECOVERY_COMPLETED_COUNT + 1))
  LONGRUN_RECOVERY_RESULT='RECOVERED'
  LONGRUN_RECOVERY_REASON='recovered_and_continued'
  now_epoch="$(date +%s)"
  duration_sec=$((now_epoch - LONGRUN_RECOVERY_START_EPOCH))
  LONGRUN_RECOVERY_DURATION_SEC="${duration_sec}"
  LONGRUN_RECOVERY_DURATION_SECS="$(append_csv_value "${LONGRUN_RECOVERY_DURATION_SECS}" "${duration_sec}")"
  LONGRUN_RECOVERY_TAKEOVER_WAIT_SECS="$(append_csv_value "${LONGRUN_RECOVERY_TAKEOVER_WAIT_SECS}" "${LONGRUN_RECOVERY_TAKEOVER_WAIT_SEC}")"
  LONGRUN_RECOVERY_LAST_RECOVERY_DONE_ELAPSED_SEC=$((now_epoch - START_EPOCH))
  if (( LONGRUN_RECOVERY_COMPLETED_COUNT >= FAULT_INJECT_COUNT )); then
    LONGRUN_RECOVERY_COMPLETED=1
    LONGRUN_RECOVERY_RECOVER_OK=1
    LONGRUN_RECOVERY_WORKER_READY_AFTER_RESTART=1
  fi
  emit_fault_recovery_event 'fault_recovery_done' 'done' "${LONGRUN_RECOVERY_REASON}" "${WORKER_PID}" "${LONGRUN_RECOVERY_OWNER_SESSION_AFTER}"
  return 0
}

perform_next_longrun_recovery_if_due() {
  local elapsed="$1"
  local worker_log="$2"
  local single_shm_name="$3"
  local next_fault_sec

  if [[ "${LONGRUN_RECOVERY_ENABLE}" != '1' ]] || (( LONGRUN_RECOVERY_TRIGGERED_COUNT >= FAULT_INJECT_COUNT )); then
    return 0
  fi
  next_fault_sec="${FAULT_INJECT_SCHEDULE[$LONGRUN_RECOVERY_TRIGGERED_COUNT]}"
  if (( elapsed < next_fault_sec )); then
    return 0
  fi
  perform_longrun_recovery_now "${elapsed}" "${worker_log}" "${single_shm_name}"
}

perform_longrun_recovery_if_due() {
  perform_next_longrun_recovery_if_due "$@"
}

single_session_worker_alive() {
  local worker_pid="$1"
  if [[ -z "${worker_pid}" ]] || ! [[ "${worker_pid}" =~ ^[0-9]+$ ]]; then
    return 1
  fi
  kill -0 "${worker_pid}" >/dev/null 2>&1
}

single_session_benchmark_alive() {
  local bench_pid="$1"
  if [[ -z "${bench_pid}" ]] || ! [[ "${bench_pid}" =~ ^[0-9]+$ ]]; then
    return 1
  fi
  kill -0 "${bench_pid}" >/dev/null 2>&1
}

sleep_until_fault_inject_at_sec() {
  local bench_pid="$1"
  local now_epoch elapsed sleep_for next_fault_sec

  if (( LONGRUN_RECOVERY_TRIGGERED_COUNT >= FAULT_INJECT_COUNT )); then
    return 0
  fi
  next_fault_sec="${FAULT_INJECT_SCHEDULE[$LONGRUN_RECOVERY_TRIGGERED_COUNT]}"

  while true; do
    if ! single_session_benchmark_alive "${bench_pid}"; then
      LONGRUN_RECOVERY_RESULT='FAILED'
      LONGRUN_RECOVERY_REASON='continuous_benchmark_exited_before_fault_injection'
      LAST_CASE='single_session_continuous_bench'
      LAST_LOG="${RUN_DIR}/round_${ROUND}_single_session_continuous_bench.log"
      LAST_CLASS='CASE_FAIL'
      LAST_RC=1
      return 1
    fi

    now_epoch="$(date +%s)"
    elapsed=$((now_epoch - START_EPOCH))
    if (( elapsed >= next_fault_sec )); then
      return 0
    fi
    sleep_for=$((next_fault_sec - elapsed))
    if (( sleep_for > 1 )); then
      sleep_for=1
    fi
    sleep "${sleep_for}"
  done
}

perform_longrun_recovery_during_continuous_benchmark() {
  local bench_pid="$1"
  local worker_log="$2"
  local single_shm_name="$3"
  local now_epoch elapsed

  while (( LONGRUN_RECOVERY_TRIGGERED_COUNT < FAULT_INJECT_COUNT )); do
    if ! sleep_until_fault_inject_at_sec "${bench_pid}"; then
      log "single_session continuous benchmark ended before fault injection elapsed_target_sec=${FAULT_INJECT_SCHEDULE[$LONGRUN_RECOVERY_TRIGGERED_COUNT]}"
      return 1
    fi
    if ! single_session_benchmark_alive "${bench_pid}"; then
      LONGRUN_RECOVERY_RESULT='FAILED'
      LONGRUN_RECOVERY_REASON='continuous_benchmark_exited_before_fault_injection'
      LAST_CASE='single_session_continuous_bench'
      LAST_LOG="${RUN_DIR}/round_${ROUND}_single_session_continuous_bench.log"
      LAST_CLASS='CASE_FAIL'
      LAST_RC=1
      return 1
    fi
    now_epoch="$(date +%s)"
    elapsed=$((now_epoch - START_EPOCH))
    if ! perform_next_longrun_recovery_if_due "${elapsed}" "${worker_log}" "${single_shm_name}"; then
      return 1
    fi
  done
  return 0
}

allow_watchdog_fault_capture() {
  local settle_sec
  settle_sec=$((WATCHDOG_INTERVAL_SEC + 1))
  if (( settle_sec < 2 )); then
    settle_sec=2
  fi
  log "fault_injection_settle_wait=${settle_sec}s"
  sleep "${settle_sec}"
}

guard_exec_model_contract() {
  if [[ "${EXEC_MODEL}" == 'short_matrix_loop' ]] && [[ "${RUN_PURPOSE}" != 'preflight_precheck' ]]; then
    log '__H6B2_MODEL_GUARD_REJECT=1'
    log '__H6B2_MODEL_GUARD_REASON=terminal_long_window_requires_single_session_soak'
    log "__H6B2_MODEL_GUARD_EXEC_MODEL=${EXEC_MODEL}"
    log "__H6B2_MODEL_GUARD_RUN_PURPOSE=${RUN_PURPOSE}"
    cat > "${DECISION_FILE}" <<EOF_GUARD
H6B2_EXEC_MODEL=${EXEC_MODEL}
H6B2_RUN_PURPOSE=${RUN_PURPOSE}
H6B2_MODEL_GUARD_OK=0
H6B2_MODEL_GUARD_REASON=terminal_long_window_requires_single_session_soak
H6B2_TAIL_LATENCY_TIMESERIES_FILE=${TAIL_LATENCY_TIMESERIES_FILE}
H6B2_TAIL_LATENCY_TIMESERIES_SAMPLE_COUNT=0
H6B2_MECHANISM_TIMESERIES_FILE=${MECHANISM_TIMESERIES_FILE}
H6B2_MECHANISM_TIMESERIES_SAMPLE_COUNT=0
H6B2_TAIL_LATENCY_DRIFT_SUMMARY=insufficient_data
H6B2_RECOMMENDATION=KEEP_BLOCKED
tail_latency_timeseries_file=${TAIL_LATENCY_TIMESERIES_FILE}
tail_latency_timeseries_sample_count=0
mechanism_timeseries_file=${MECHANISM_TIMESERIES_FILE}
mechanism_timeseries_sample_count=0
tail_latency_drift_summary=insufficient_data
EOF_GUARD
    return 64
  fi

  log '__H6B2_MODEL_GUARD_OK=1'
  log "__H6B2_RUN_PURPOSE=${RUN_PURPOSE}"
  if [[ "${EXEC_MODEL}" == 'short_matrix_loop' ]]; then
    log '__H6B2_SHORT_LOOP_ALLOWED_CONTEXT=preflight_precheck'
  fi
  return 0
}

safe_du_kb() {
  local p="$1"
  local out
  out="$(du -sk "${p}" 2>/dev/null | awk '{print $1}' || true)"
  if [[ -z "${out}" ]]; then
    out=0
  fi
  printf '%s\n' "${out}"
}

emit_tmp_usage_markers() {
  local tag="$1"
  local tmp_use_pct recovery_kb log_root_kb
  tmp_use_pct="$(df -Pk /tmp | awk 'NR==2{gsub(/%/,"",$5); print $5}')"
  recovery_kb="$(safe_du_kb /tmp/tachyon_recovery_auto)"
  log_root_kb="$(safe_du_kb "${LOG_ROOT}")"
  log "__TMP_USAGE_MARKER tag=${tag} tmp_use_pct=${tmp_use_pct} recovery_auto_kb=${recovery_kb} h6b2_log_root_kb=${log_root_kb}"
}

path_dirname() {
  local path="$1"
  if [[ "${path}" == */* ]]; then
    local dir="${path%/*}"
    if [[ -z "${dir}" ]]; then
      dir='/'
    fi
    printf '%s\n' "${dir}"
  else
    printf '%s\n' '.'
  fi
}

disk_free_kb_for_path() {
  local path="$1"
  df -Pk "${path}" 2>/dev/null | awk 'NR==2 { print $4 }'
}

run_disk_space_preflight() {
  local local_wal_dir manifest_dir label available
  local_wal_dir="$(path_dirname "${TACHYON_LOCAL_WAL_PATH}")"
  manifest_dir="$(path_dirname "${TACHYON_MANIFEST_JOURNAL_PATH}")"
  DISK_PREFLIGHT_REQUIRED_KB=$((MIN_FREE_GIB * 1024 * 1024))
  DISK_PREFLIGHT_LOG_ROOT_AVAILABLE_KB="$(disk_free_kb_for_path "${LOG_ROOT}")"
  DISK_PREFLIGHT_LOCAL_WAL_AVAILABLE_KB="$(disk_free_kb_for_path "${local_wal_dir}")"
  DISK_PREFLIGHT_MANIFEST_AVAILABLE_KB="$(disk_free_kb_for_path "${manifest_dir}")"

  if (( DISK_PREFLIGHT_REQUIRED_KB <= 0 )); then
    DISK_PREFLIGHT_OK=1
    DISK_PREFLIGHT_REASON='disabled'
    log "disk_preflight status=disabled min_free_gib=${MIN_FREE_GIB} log_root_avail_kb=${DISK_PREFLIGHT_LOG_ROOT_AVAILABLE_KB:-NA}"
    return 0
  fi

  for label in LOG_ROOT LOCAL_WAL MANIFEST; do
    case "${label}" in
      LOG_ROOT) available="${DISK_PREFLIGHT_LOG_ROOT_AVAILABLE_KB}" ;;
      LOCAL_WAL) available="${DISK_PREFLIGHT_LOCAL_WAL_AVAILABLE_KB}" ;;
      MANIFEST) available="${DISK_PREFLIGHT_MANIFEST_AVAILABLE_KB}" ;;
    esac
    if [[ -z "${available}" ]] || ! [[ "${available}" =~ ^[0-9]+$ ]]; then
      DISK_PREFLIGHT_OK=0
      DISK_PREFLIGHT_REASON="${label}_df_unavailable"
      log "disk_preflight status=blocked reason=${DISK_PREFLIGHT_REASON} required_kb=${DISK_PREFLIGHT_REQUIRED_KB}"
      return 77
    fi
    if (( available < DISK_PREFLIGHT_REQUIRED_KB )); then
      DISK_PREFLIGHT_OK=0
      DISK_PREFLIGHT_REASON="insufficient_${label}_free_space"
      ENOSPC_BLOCKED_ENV_HIT=1
      log "disk_preflight status=blocked reason=${DISK_PREFLIGHT_REASON} available_kb=${available} required_kb=${DISK_PREFLIGHT_REQUIRED_KB}"
      return 77
    fi
  done

  DISK_PREFLIGHT_OK=1
  DISK_PREFLIGHT_REASON='OK'
  log "disk_preflight status=ok min_free_gib=${MIN_FREE_GIB} required_kb=${DISK_PREFLIGHT_REQUIRED_KB} log_root_avail_kb=${DISK_PREFLIGHT_LOG_ROOT_AVAILABLE_KB} local_wal_avail_kb=${DISK_PREFLIGHT_LOCAL_WAL_AVAILABLE_KB} manifest_avail_kb=${DISK_PREFLIGHT_MANIFEST_AVAILABLE_KB}"
  return 0
}

write_disk_preflight_blocked_decision() {
  cat > "${DECISION_FILE}" <<EOF_DISK_FAIL
H6B2_RUN_ID=${RUN_ID}
H6B2_EXEC_MODEL=${EXEC_MODEL}
H6B2_RUN_PURPOSE=${RUN_PURPOSE}
H6B2_TARGET_SEC=${TARGET_SEC}
H6B2_LONGRUN_RECOVERY_ENABLED=${LONGRUN_RECOVERY_ENABLE}
H6B2_FAULT_INJECT_AT_SEC=${FAULT_INJECT_AT_SEC}
H6B2_FAULT_INJECT_AT_SECS=${FAULT_INJECT_SCHEDULE_CSV}
H6B2_FAULT_INJECTION_COUNT=${FAULT_INJECT_COUNT}
H6B2_DISK_PREFLIGHT_OK=${DISK_PREFLIGHT_OK}
H6B2_DISK_PREFLIGHT_REASON=${DISK_PREFLIGHT_REASON}
H6B2_DISK_PREFLIGHT_MIN_FREE_GIB=${MIN_FREE_GIB}
H6B2_DISK_PREFLIGHT_REQUIRED_KB=${DISK_PREFLIGHT_REQUIRED_KB}
H6B2_DISK_PREFLIGHT_LOG_ROOT_AVAILABLE_KB=${DISK_PREFLIGHT_LOG_ROOT_AVAILABLE_KB}
H6B2_DISK_PREFLIGHT_LOCAL_WAL_AVAILABLE_KB=${DISK_PREFLIGHT_LOCAL_WAL_AVAILABLE_KB}
H6B2_DISK_PREFLIGHT_MANIFEST_AVAILABLE_KB=${DISK_PREFLIGHT_MANIFEST_AVAILABLE_KB}
H6B2_RECOMMENDATION=BLOCKED_ENV
disk_preflight_ok=${DISK_PREFLIGHT_OK}
disk_preflight_reason=${DISK_PREFLIGHT_REASON}
disk_preflight_min_free_gib=${MIN_FREE_GIB}
disk_preflight_required_kb=${DISK_PREFLIGHT_REQUIRED_KB}
disk_preflight_log_root_available_kb=${DISK_PREFLIGHT_LOG_ROOT_AVAILABLE_KB}
disk_preflight_local_wal_available_kb=${DISK_PREFLIGHT_LOCAL_WAL_AVAILABLE_KB}
disk_preflight_manifest_available_kb=${DISK_PREFLIGHT_MANIFEST_AVAILABLE_KB}
EOF_DISK_FAIL
}

write_status() {
  local state="$1"
  local last_event="$2"
  local now elapsed remaining
  sync_fault_injection_state
  sync_runtime_guard_state
  now="$(date +%s)"
  elapsed=$((now - START_EPOCH))
  remaining=$((TARGET_SEC - elapsed))
  if (( remaining < 0 )); then
    remaining=0
  fi

  cat > "${STATUS_FILE}.tmp" <<EOF_STATUS
RUN_ID=${RUN_ID}
STATE=${state}
EXEC_MODEL=${EXEC_MODEL}
RUN_DIR=${RUN_DIR}
STDOUT_LOG=${STDOUT_LOG}
STDERR_LOG=${STDERR_LOG}
TRACE_LOG=${TRACE_LOG}
HEARTBEAT_LOG=${HEARTBEAT_LOG}
PID_FILE=${PID_FILE}
WATCHDOG_PID_FILE=${WATCHDOG_PID_FILE}
WORKER_PID_FILE=${WORKER_PID_FILE}
WORKER_PID=${WORKER_PID}
START_EPOCH=${START_EPOCH}
START_UTC=${START_UTC}
TARGET_SEC=${TARGET_SEC}
ELAPSED_SEC=${elapsed}
REMAINING_SEC=${remaining}
ROUND=${ROUND}
PASS_ROUNDS=${PASS_ROUNDS}
FAIL_ROUNDS=${FAIL_ROUNDS}
CASE_FAILURES=${CASE_FAILURES}
RC77_HIT_COUNT=${RC77_HIT_COUNT}
ENOSPC_BLOCKED_ENV_HIT=${ENOSPC_BLOCKED_ENV_HIT}
LAST_EVENT=${last_event}
LAST_CASE=${LAST_CASE}
LAST_RC=${LAST_RC}
LAST_CLASS=${LAST_CLASS}
LAST_LOG=${LAST_LOG}
FINAL_SUCCESS_ROUND=${FINAL_SUCCESS_ROUND}
SINK_PREFLIGHT_OK=${SINK_PREFLIGHT_OK}
SINK_PREFLIGHT_REASON=${SINK_PREFLIGHT_REASON}
STDOUT_SINK_TARGET=${STDOUT_SINK_TARGET}
STDERR_SINK_TARGET=${STDERR_SINK_TARGET}
FAULT_INJECTION_MODE=${FAULT_INJECT_MODE}
FAULT_INJECTION_STATUS_FILE=${FAULT_INJECTION_STATUS_FILE}
FAULT_INJECTION_RESULT=${FAULT_INJECTION_RESULT}
FAULT_INJECTION_REASON=${FAULT_INJECTION_REASON}
FAULT_INJECTION_TRIGGERED=${FAULT_INJECTION_TRIGGERED}
WORKER_EXIT_REASON=${WORKER_EXIT_REASON}
RUNTIME_GUARD_FILE=${RUNTIME_GUARD_FILE}
RUNTIME_GUARD_TIMESERIES_FILE=${RUNTIME_GUARD_TIMESERIES_FILE}
RUNTIME_GUARD_PID_FILE=${RUNTIME_GUARD_PID_FILE}
RUNTIME_GUARD_PID=${RUNTIME_GUARD_PID}
RUNTIME_GUARD_ENABLED=${RUNTIME_GUARD_ENABLED}
RUNTIME_GUARD_STATUS=${RUNTIME_GUARD_STATUS}
RUNTIME_GUARD_SAMPLE_COUNT=${RUNTIME_GUARD_SAMPLE_COUNT}
RUNTIME_GUARD_CONSECUTIVE_ABNORMAL_SAMPLES=${RUNTIME_GUARD_CONSECUTIVE_ABNORMAL_SAMPLES}
RUNTIME_GUARD_LAST_ABNORMAL_SAMPLE=${RUNTIME_GUARD_LAST_ABNORMAL_SAMPLE}
RUNTIME_GUARD_TRIGGERED=${RUNTIME_GUARD_TRIGGERED}
RUNTIME_GUARD_TRIGGER_ROUND=${RUNTIME_GUARD_TRIGGER_ROUND}
RUNTIME_GUARD_TRIGGER_POOL_SAMPLE_EPOCH=${RUNTIME_GUARD_TRIGGER_POOL_SAMPLE_EPOCH}
RUNTIME_GUARD_TRIGGER_MECHANISM_SAMPLE_EPOCH=${RUNTIME_GUARD_TRIGGER_MECHANISM_SAMPLE_EPOCH}
RUNTIME_GUARD_LAST_POOL_SAMPLE_EPOCH=${RUNTIME_GUARD_LAST_POOL_SAMPLE_EPOCH}
RUNTIME_GUARD_LAST_POOL_SAMPLE_UTC=${RUNTIME_GUARD_LAST_POOL_SAMPLE_UTC}
RUNTIME_GUARD_LAST_MECHANISM_ROUND=${RUNTIME_GUARD_LAST_MECHANISM_ROUND}
RUNTIME_GUARD_LAST_MECHANISM_SAMPLE_EPOCH=${RUNTIME_GUARD_LAST_MECHANISM_SAMPLE_EPOCH}
RUNTIME_GUARD_LAST_MECHANISM_SAMPLE_UTC=${RUNTIME_GUARD_LAST_MECHANISM_SAMPLE_UTC}
RUNTIME_GUARD_LAST_FREE_PAGES=${RUNTIME_GUARD_LAST_FREE_PAGES}
RUNTIME_GUARD_LAST_MPU_QUEUE_PENDING=${RUNTIME_GUARD_LAST_MPU_QUEUE_PENDING}
RUNTIME_GUARD_LAST_WRITE_AMPLIFICATION=${RUNTIME_GUARD_LAST_WRITE_AMPLIFICATION}
RUNTIME_GUARD_LAST_DIRTY_WRITE_AMPLIFICATION=${RUNTIME_GUARD_LAST_DIRTY_WRITE_AMPLIFICATION}
RUNTIME_GUARD_LAST_MECHANISM_REASON_TAG=${RUNTIME_GUARD_LAST_MECHANISM_REASON_TAG}
RUNTIME_GUARD_LAST_UPLOAD_PART_REQUESTS_DELTA=${RUNTIME_GUARD_LAST_UPLOAD_PART_REQUESTS_DELTA}
RUNTIME_GUARD_LAST_EMERGENCY_FINALIZE_TOTAL_DELTA=${RUNTIME_GUARD_LAST_EMERGENCY_FINALIZE_TOTAL_DELTA}
RUNTIME_GUARD_REASON=${RUNTIME_GUARD_REASON}
RUNTIME_GUARD_SUMMARY=$(runtime_guard_summary_value)
FINAL_RECOMMENDATION=${FINAL_RECOMMENDATION}
EOF_STATUS
  mv "${STATUS_FILE}.tmp" "${STATUS_FILE}"
}

detect_enospc() {
  local log_file="$1"
  grep -Eiq '(No space left on device|ENOSPC)' "${log_file}" 2>/dev/null
}

detect_backpressure_timeout() {
  local log_file="$1"
  grep -Eiq '(\[Shim\]\[Backpressure\].*event=timeout|__BP_TIMEOUT_OK=1|__BP_CONTEXT_ASSERT_(PASS|RESULT)=.*timeout=1)' "${log_file}" 2>/dev/null
}

detect_pressure_terminal_authority_event() {
  local log_file="$1"
  grep -Eiq '(\[Shim\]\[Backpressure\].*event=authority_fail.*terminal_outcome=EXPLICIT_FAIL|original_failure_class=)' "${log_file}" 2>/dev/null
}

classify_failure() {
  local rc="$1"
  local log_file="$2"
  if [[ "${rc}" -eq 77 ]]; then
    echo "BLOCKED_ENV"
    return 0
  fi
  if detect_enospc "${log_file}"; then
    if detect_pressure_terminal_authority_event "${log_file}"; then
      echo "CASE_FAIL"
      return 0
    fi
    ENOSPC_BLOCKED_ENV_HIT=1
    echo "BLOCKED_ENV"
    return 0
  fi
  if grep -Eiq \
    '(shm_open failed:[[:space:]]*Permission denied|/dev/shm.*Permission denied|__SKIP_EXTERNAL=1|__SKIP_STEP=shm_preflight_rw)' \
    "${log_file}" 2>/dev/null; then
    echo "BLOCKED_ENV"
    return 0
  fi
  if grep -Eiq '(Too many open files|EMFILE)' "${log_file}" 2>/dev/null; then
    echo "EMFILE"
    return 0
  fi
  if grep -Eiq 'pool usage did not exceed 0 within' "${log_file}" 2>/dev/null; then
    echo "POOL_USAGE_TIMEOUT"
    return 0
  fi
  if detect_backpressure_timeout "${log_file}"; then
    echo "BACKPRESSURE_TIMEOUT"
    return 0
  fi
  if grep -Eiq 'Connection timed out' "${log_file}" 2>/dev/null; then
    echo "LOCK_TIMEOUT"
    return 0
  fi
  echo "CASE_FAIL"
}

cleanup_stale_processes() {
  if command -v pkill >/dev/null 2>&1; then
    pkill -9 -f "${WORKER_PKILL_PATTERN}" >/dev/null 2>&1 || true
    pkill -9 -f 'tachyon_shim' >/dev/null 2>&1 || true
  fi
}

repair_for_class() {
  local klass="$1"
  case "${klass}" in
    BLOCKED_ENV)
      local probe="/dev/shm/h6b2_probe_${RUN_ID}_$$"
      if ! ( : > "${probe}" ) 2>/dev/null; then
        log 'repair BLOCKED_ENV: /dev/shm probe failed; retry after short backoff'
      else
        rm -f "${probe}" >/dev/null 2>&1 || true
        log 'repair BLOCKED_ENV: /dev/shm probe ok; retrying'
      fi
      cleanup_stale_processes
      sleep 2
      ;;
    EMFILE)
      ulimit -n "${NOFILE_LIMIT}" >/dev/null 2>&1 || true
      cleanup_stale_processes
      log 'repair EMFILE: raised nofile and cleaned stale worker processes'
      sleep 2
      ;;
    POOL_USAGE_TIMEOUT)
      cleanup_stale_processes
      log 'repair POOL_USAGE_TIMEOUT: cleaned stale workers, running warm-up read_miss'
      timeout 240 bash -lc "cd '${ROOT_DIR}' && source tachyon.env >/dev/null 2>&1 && READ_MISS_MODE=diagnostic bash tests/scripts/test_read_miss_rollback.sh" \
        >/tmp/h6b2_warmup_read_miss.out 2>&1 || true
      sleep 2
      ;;
    LOCK_TIMEOUT|BACKPRESSURE_TIMEOUT)
      cleanup_stale_processes
      log "repair ${klass}: clean stale workers and retry"
      sleep 2
      ;;
    *)
      sleep 1
      ;;
  esac
}

run_case_with_retries() {
  local case_name="$1"
  local case_timeout="$2"
  local case_cmd="$3"
  local attempt rc klass log_file

  for attempt in $(seq 1 "${CASE_MAX_ATTEMPTS}"); do
    log_file="${RUN_DIR}/round_${ROUND}_${case_name}_attempt_${attempt}.log"
    LAST_CASE="${case_name}"
    LAST_LOG="${log_file}"
    LAST_RC='NA'
    LAST_CLASS='RUNNING'
    write_status 'RUNNING' "case=${case_name} attempt=${attempt}"

    timeout "${case_timeout}" bash -lc "set -u -o pipefail; set +e; cd '${ROOT_DIR}'; source tachyon.env >/dev/null 2>&1; export TACHYON_LOCK_OBS_ENABLE=1; export H6B2_POOL_TIMESERIES_SHM_NAME_FILE='${POOL_TIMESERIES_SHM_NAME_FILE}'; ${case_cmd}" \
      >"${log_file}" 2>&1
    rc=$?

    LAST_RC="${rc}"
    if [[ "${rc}" -eq 0 ]]; then
      LAST_CLASS='OK'
      write_status 'RUNNING' "case=${case_name} attempt=${attempt} rc=0"
      echo "ROUND=${ROUND} CASE=${case_name} ATTEMPT=${attempt} RC=0 CLASS=OK LOG=${log_file}" >> "${SUMMARY_LOG}"
      return 0
    fi

    klass="$(classify_failure "${rc}" "${log_file}")"
    LAST_CLASS="${klass}"
    if [[ "${klass}" == 'BLOCKED_ENV' ]] && detect_enospc "${log_file}"; then
      log "__ENOSPC_CLASSIFIED_AS_BLOCKED_ENV case=${case_name} attempt=${attempt}"
    fi
    write_status 'RUNNING' "case=${case_name} attempt=${attempt} rc=${rc} class=${klass}"
    echo "ROUND=${ROUND} CASE=${case_name} ATTEMPT=${attempt} RC=${rc} CLASS=${klass} LOG=${log_file}" >> "${SUMMARY_LOG}"
    if [[ "${rc}" -eq 77 ]]; then
      RC77_HIT_COUNT=$((RC77_HIT_COUNT + 1))
    fi

    if [[ "${attempt}" -lt "${CASE_MAX_ATTEMPTS}" ]]; then
      repair_for_class "${klass}"
    fi
  done

  return 1
}

collect_wait_samples() {
  local stats_file sample_file sample_count source_tag
  local worker_log total_lines start_line
  local -a round_case_logs
  stats_file="${RUN_DIR}/round_${ROUND}_recover_stats.out"
  sample_file="${RUN_DIR}/round_${ROUND}_lock_wait_samples.out"
  source_tag='recover_stats'
  : > "${sample_file}"

  timeout 30 bash -lc "set +e; cd '${ROOT_DIR}' && source tachyon.env >/dev/null 2>&1 && '${RECOVER_BIN}' stats" > "${stats_file}" 2>&1

  grep -Eo 'wait_ms=[0-9]+' "${stats_file}" 2>/dev/null \
    | sed -E 's/wait_ms=([0-9]+)/\1/' >> "${sample_file}" || true

  sample_count="$(wc -l < "${sample_file}" | tr -d ' ')"
  if [[ "${sample_count}" -eq 0 ]]; then
    source_tag='fallback_case_logs'
    shopt -s nullglob
    round_case_logs=("${RUN_DIR}"/round_"${ROUND}"_*.log)
    shopt -u nullglob
    if [[ "${#round_case_logs[@]}" -gt 0 ]]; then
      grep -hEo 'wait_ms=[0-9]+' "${round_case_logs[@]}" 2>/dev/null \
        | sed -E 's/wait_ms=([0-9]+)/\1/' >> "${sample_file}" || true
    fi
    sample_count="$(wc -l < "${sample_file}" | tr -d ' ')"
    if [[ "${sample_count}" -eq 0 ]] && [[ "${EXEC_MODEL}" == 'single_session_soak' ]]; then
      worker_log="${RUN_DIR}/single_session_worker.log"
      if [[ -f "${worker_log}" ]]; then
        total_lines="$(wc -l < "${worker_log}" | tr -d ' ')"
        if [[ -z "${total_lines}" ]]; then
          total_lines=0
        fi
        start_line=$((WAIT_WORKER_LOG_LAST_LINE + 1))
        if (( total_lines >= start_line )); then
          sed -n "${start_line},${total_lines}p" "${worker_log}" 2>/dev/null \
            | grep -Eo 'wait_ms=[0-9]+' \
            | sed -E 's/wait_ms=([0-9]+)/\1/' >> "${sample_file}" || true
        fi
        WAIT_WORKER_LOG_LAST_LINE="${total_lines}"
        sample_count="$(wc -l < "${sample_file}" | tr -d ' ')"
        if [[ "${sample_count}" -gt 0 ]]; then
          source_tag='single_session_worker_log'
        fi
      fi
    fi
    if [[ "${sample_count}" -eq 0 ]]; then
      source_tag='none'
    fi
    log "round=${ROUND} wait_samples source=${source_tag} count=${sample_count}"
  else
    log "round=${ROUND} wait_samples source=${source_tag} count=${sample_count}"
  fi

  if [[ "${sample_count}" -gt 0 ]]; then
    cat "${sample_file}" >> "${WAIT_SAMPLES_FILE}"
  fi

  LAST_WAIT_SAMPLE_SOURCE="${source_tag}"
  LAST_WAIT_SAMPLE_COUNT="${sample_count}"
}

collect_round_lock_health() {
  local -a round_case_logs
  local obs_file

  ROUND_LOCK_OBS_COUNT=0
  ROUND_LOCK_TIMEOUT_COUNT=0
  ROUND_FILE_CLOSE_PRECHECK_FAIL_TOTAL_COUNT=0
  ROUND_FILE_CLOSE_PRECHECK_FAIL_COUNT=0

  shopt -s nullglob
  round_case_logs=("${RUN_DIR}"/round_"${ROUND}"_*.log)
  shopt -u nullglob

  if [[ "${#round_case_logs[@]}" -eq 0 ]]; then
    log "round=${ROUND} lock_obs source=case_logs count=0 timeout_or_fail=0 file_close_precheck_fail_total=0 file_close_precheck_fail_unresolved=0"
    return 0
  fi

  obs_file="${RUN_DIR}/round_${ROUND}_lock_obs.out"
  grep -h 'obs_v1' "${round_case_logs[@]}" > "${obs_file}" 2>/dev/null || true

  if [[ -s "${obs_file}" ]]; then
    ROUND_LOCK_OBS_COUNT="$(wc -l < "${obs_file}" | tr -d ' ')"
    ROUND_LOCK_TIMEOUT_COUNT="$(grep -E 'timeout=1|result=fail' "${obs_file}" | wc -l | tr -d ' ')"
    ROUND_FILE_CLOSE_PRECHECK_FAIL_TOTAL_COUNT="$(
      awk '
        /phase=file_close_precheck/ && ($0 ~ /timeout=1/ || $0 ~ /result=fail/) {
          retry_idx = 0;
          retry_max = 0;
          if (match($0, /retry_idx=[0-9]+/)) {
            retry_idx = substr($0, RSTART + 10, RLENGTH - 10) + 0;
          }
          if (match($0, /retry_max=[0-9]+/)) {
            retry_max = substr($0, RSTART + 10, RLENGTH - 10) + 0;
          }
          if (retry_idx >= retry_max) {
            count++;
          }
        }
        END { print count + 0 }
      ' "${obs_file}"
    )"
    ROUND_FILE_CLOSE_PRECHECK_FAIL_COUNT="$(
      awk '
        function extract_int(key, fallback,    re, value) {
          re = key "=[0-9]+";
          if (match($0, re)) {
            value = substr($0, RSTART + length(key) + 1, RLENGTH - length(key) - 1);
            return value + 0;
          }
          return fallback;
        }
        function extract_word(key, fallback,    re, value) {
          re = key "=[a-z_]+";
          if (match($0, re)) {
            value = substr($0, RSTART + length(key) + 1, RLENGTH - length(key) - 1);
            return value;
          }
          return fallback;
        }
        /phase=file_close_precheck/ {
          meta_offset = extract_int("meta_offset", -1);
          if (meta_offset < 0) {
            next;
          }
          timeout = extract_int("timeout", 0);
          retry_idx = extract_int("retry_idx", 0);
          retry_max = extract_int("retry_max", 0);
          result = extract_word("result", "unknown");

          if (result == "ok") {
            unresolved_fail_count[meta_offset] = 0;
            next;
          }

          if ((timeout == 1 || result == "fail") && retry_idx >= retry_max) {
            unresolved_fail_count[meta_offset] = unresolved_fail_count[meta_offset] + 1;
          }
        }
        END {
          total_unresolved = 0;
          for (meta in unresolved_fail_count) {
            total_unresolved += unresolved_fail_count[meta];
          }
          print total_unresolved + 0;
        }
      ' "${obs_file}"
    )"
  fi

  LOCK_OBS_COUNT=$((LOCK_OBS_COUNT + ROUND_LOCK_OBS_COUNT))
  LOCK_TIMEOUT_COUNT=$((LOCK_TIMEOUT_COUNT + ROUND_LOCK_TIMEOUT_COUNT))
  FILE_CLOSE_PRECHECK_FAIL_TOTAL_COUNT=$((FILE_CLOSE_PRECHECK_FAIL_TOTAL_COUNT + ROUND_FILE_CLOSE_PRECHECK_FAIL_TOTAL_COUNT))
  FILE_CLOSE_PRECHECK_FAIL_COUNT=$((FILE_CLOSE_PRECHECK_FAIL_COUNT + ROUND_FILE_CLOSE_PRECHECK_FAIL_COUNT))

  log "round=${ROUND} lock_obs source=case_logs count=${ROUND_LOCK_OBS_COUNT} timeout_or_fail=${ROUND_LOCK_TIMEOUT_COUNT} file_close_precheck_fail_total=${ROUND_FILE_CLOSE_PRECHECK_FAIL_TOTAL_COUNT} file_close_precheck_fail_unresolved=${ROUND_FILE_CLOSE_PRECHECK_FAIL_COUNT}"
}

collect_benchmark_samples() {
  local stats_file sample_file sample_count source_tag tail_sample_count sample_epoch sample_utc
  local elapsed_sec elapsed_hours
  local -a round_case_logs

  stats_file="${RUN_DIR}/round_${ROUND}_recover_stats.out"
  sample_file="${RUN_DIR}/round_${ROUND}_bench_samples.out"
  source_tag='stats_and_case_logs'
  : > "${sample_file}"

  shopt -s nullglob
  round_case_logs=("${RUN_DIR}"/round_"${ROUND}"_*.log)
  shopt -u nullglob

  awk '
    function clean(v) {
      gsub(/[^0-9.]/, "", v);
      return v;
    }
    {
      read_mbps = "";
      write_mbps = "";
      read_iops = "";
      write_iops = "";
      write_p95_us = "NA";
      write_p99_us = "NA";
      read_p95_us = "NA";
      read_p99_us = "NA";
      fsync_p95_us = "NA";
      fsync_p99_us = "NA";
      seq_read_ops = "0";
      rand_read_ops = "0";
      hot_write_ops = "0";
      cold_write_ops = "0";
      mixed_read_verify_ok = "0";
      mixed_read_verify_samples = "0";
      mixed_read_verify_mismatches = "0";
      mixed_read_verify_sample_stride = "0";
      mixed_read_verify_expected_tag_bytes = "0";
      accepted_payload_bytes = "0";
      for (i = 1; i <= NF; i++) {
        split($i, kv, "=");
        key = kv[1];
        val = clean(kv[2]);
        if (key == "bench_read_mbps" || key == "read_mbps") read_mbps = val;
        else if (key == "bench_write_mbps" || key == "write_mbps") write_mbps = val;
        else if (key == "bench_read_iops" || key == "read_iops") read_iops = val;
        else if (key == "bench_write_iops" || key == "write_iops") write_iops = val;
        else if (key == "write_p95_us") write_p95_us = val;
        else if (key == "write_p99_us") write_p99_us = val;
        else if (key == "read_p95_us") read_p95_us = val;
        else if (key == "read_p99_us") read_p99_us = val;
        else if (key == "fsync_p95_us") fsync_p95_us = val;
        else if (key == "fsync_p99_us") fsync_p99_us = val;
        else if (key == "seq_read_ops") seq_read_ops = val;
        else if (key == "rand_read_ops") rand_read_ops = val;
        else if (key == "hot_write_ops") hot_write_ops = val;
        else if (key == "cold_write_ops") cold_write_ops = val;
        else if (key == "mixed_read_verify_ok") mixed_read_verify_ok = val;
        else if (key == "mixed_read_verify_samples") mixed_read_verify_samples = val;
        else if (key == "mixed_read_verify_mismatches") mixed_read_verify_mismatches = val;
        else if (key == "mixed_read_verify_sample_stride") mixed_read_verify_sample_stride = val;
        else if (key == "mixed_read_verify_expected_tag_bytes") mixed_read_verify_expected_tag_bytes = val;
        else if (key == "accepted_payload_bytes" || key == "logical_write_bytes") accepted_payload_bytes = val;
      }
      if (read_mbps != "" && write_mbps != "" && read_iops != "" && write_iops != "") {
        print read_mbps " " write_mbps " " read_iops " " write_iops " " write_p95_us " " write_p99_us " " read_p95_us " " read_p99_us " " fsync_p95_us " " fsync_p99_us " " seq_read_ops " " rand_read_ops " " hot_write_ops " " cold_write_ops " " mixed_read_verify_ok " " mixed_read_verify_samples " " mixed_read_verify_mismatches " " mixed_read_verify_sample_stride " " mixed_read_verify_expected_tag_bytes " " accepted_payload_bytes;
      }
    }
  ' "${stats_file}" "${round_case_logs[@]}" 2>/dev/null >> "${sample_file}" || true

  sample_count="$(wc -l < "${sample_file}" | tr -d ' ')"
  tail_sample_count=0
  if [[ "${sample_count}" -eq 0 ]]; then
    source_tag='none'
  fi
  if [[ "${sample_count}" -gt 0 ]]; then
    cat "${sample_file}" >> "${BENCH_SAMPLES_FILE}"
    tail_sample_count="$(awk '
      NF >= 10 && $5 ~ /^[0-9]+([.][0-9]+)?$/ && $6 ~ /^[0-9]+([.][0-9]+)?$/ && $7 ~ /^[0-9]+([.][0-9]+)?$/ && $8 ~ /^[0-9]+([.][0-9]+)?$/ && $9 ~ /^[0-9]+([.][0-9]+)?$/ && $10 ~ /^[0-9]+([.][0-9]+)?$/ {
        count++;
      }
      END {
        print count + 0;
      }
    ' "${sample_file}" 2>/dev/null)"
    if [[ "${tail_sample_count}" -gt 0 ]]; then
      sample_epoch="$(date +%s)"
      sample_utc="$(date -u '+%Y-%m-%dT%H:%M:%SZ')"
      elapsed_sec=$((sample_epoch - START_EPOCH))
      elapsed_hours="$(awk -v sec="${elapsed_sec}" 'BEGIN { printf "%.6f", sec / 3600.0 }')"
      awk -v round="${ROUND}" -v sample_epoch="${sample_epoch}" -v sample_utc="${sample_utc}" -v source="${source_tag}" '
        BEGIN {
          OFS = ",";
        }
        NF >= 10 && $5 ~ /^[0-9]+([.][0-9]+)?$/ && $6 ~ /^[0-9]+([.][0-9]+)?$/ && $7 ~ /^[0-9]+([.][0-9]+)?$/ && $8 ~ /^[0-9]+([.][0-9]+)?$/ && $9 ~ /^[0-9]+([.][0-9]+)?$/ && $10 ~ /^[0-9]+([.][0-9]+)?$/ {
          print round, sample_epoch, sample_utc, source, $5, $6, $7, $8, $9, $10;
        }
      ' "${sample_file}" >> "${TAIL_LATENCY_TIMESERIES_FILE}"
    fi
  fi
  log "round=${ROUND} bench_samples source=${source_tag} count=${sample_count}"
  log "round=${ROUND} tail_latency_timeseries source=${source_tag} count=${tail_sample_count}"

  LAST_BENCH_SAMPLE_SOURCE="${source_tag}"
  LAST_BENCH_SAMPLE_COUNT="${sample_count}"
  if [[ "${tail_sample_count}" -gt 0 ]]; then
    LAST_TAIL_LATENCY_SAMPLE_SOURCE="${source_tag}"
  else
    LAST_TAIL_LATENCY_SAMPLE_SOURCE='none'
  fi
  LAST_TAIL_LATENCY_SAMPLE_COUNT="${tail_sample_count}"
}

percentile_from_wait_samples() {
  local percentile="$1"
  local samples_file="$2"
  local count rank

  if [[ ! -s "${samples_file}" ]]; then
    printf '%s\n' "NA"
    return 0
  fi

  count="$(wc -l < "${samples_file}" | tr -d ' ')"
  if [[ -z "${count}" || "${count}" -eq 0 ]]; then
    printf '%s\n' "NA"
    return 0
  fi

  rank="$(awk -v c="${count}" -v p="${percentile}" '
    BEGIN {
      r = int((c * p + 99.999) / 100);
      if (r < 1) r = 1;
      if (r > c) r = c;
      print r;
    }
  ')"

  sort -n "${samples_file}" | awk -v idx="${rank}" '
    NR == idx { print; found=1; exit }
    END { if (!found) print "NA" }
  '
}

mean_from_bench_samples() {
  local samples_file="$1"
  local column="$2"
  if [[ ! -s "${samples_file}" ]]; then
    printf '%s\n' "0"
    return 0
  fi
  awk -v col="${column}" '
    {
      value = $col + 0;
      sum += value;
      n++;
    }
    END {
      if (n == 0) {
        print 0;
      } else {
        printf "%.3f\n", sum / n;
      }
    }
  ' "${samples_file}"
}

sum_from_bench_samples() {
  local samples_file="$1"
  local column="$2"
  if [[ ! -s "${samples_file}" ]]; then
    printf '%s\n' '0'
    return 0
  fi
  awk -v col="${column}" '
    NF >= col && $col ~ /^[0-9]+([.][0-9]+)?$/ {
      sum += $col + 0;
      seen = 1;
    }
    END {
      if (!seen) {
        print 0;
      } else {
        printf "%.0f\n", sum;
      }
    }
  ' "${samples_file}"
}

max_from_bench_samples() {
  local samples_file="$1"
  local column="$2"
  if [[ ! -s "${samples_file}" ]]; then
    printf '%s\n' '0'
    return 0
  fi
  awk -v col="${column}" '
    NF >= col && $col ~ /^[0-9]+([.][0-9]+)?$/ {
      value = $col + 0;
      if (!seen || value > max_value) {
        max_value = value;
      }
      seen = 1;
    }
    END {
      if (!seen) {
        print 0;
      } else {
        printf "%.0f\n", max_value;
      }
    }
  ' "${samples_file}"
}

compute_tail_latency_drift_summary() {
  local csv_file="$1"

  if [[ ! -s "${csv_file}" ]]; then
    printf '%s\n' 'insufficient_data'
    return 0
  fi

  awk -F ',' '
    function observe(metric_name, metric_value,    numeric_value) {
      if (metric_value !~ /^[0-9]+([.][0-9]+)?$/) {
        return
      }

      numeric_value = metric_value + 0
      if (!(metric_name in seen)) {
        seen[metric_name] = 1
        first[metric_name] = numeric_value
        min_value[metric_name] = numeric_value
        max_value[metric_name] = numeric_value
      }
      last[metric_name] = numeric_value
      if (numeric_value < min_value[metric_name]) {
        min_value[metric_name] = numeric_value
      }
      if (numeric_value > max_value[metric_name]) {
        max_value[metric_name] = numeric_value
      }
    }

    NR > 1 {
      observe("write_p95", $5)
      observe("write_p99", $6)
      observe("read_p95", $7)
      observe("read_p99", $8)
      observe("fsync_p95", $9)
      observe("fsync_p99", $10)
    }

    END {
      if (!("write_p95" in seen) && !("write_p99" in seen) && !("read_p95" in seen) && !("read_p99" in seen) && !("fsync_p95" in seen) && !("fsync_p99" in seen)) {
        print "insufficient_data"
        exit
      }

      sep = ""
      split("write_p95 write_p99 read_p95 read_p99 fsync_p95 fsync_p99", ordered_metrics, " ")
      for (metric_idx = 1; metric_idx <= 6; ++metric_idx) {
        metric_name = ordered_metrics[metric_idx]
        if (!(metric_name in seen)) {
          continue
        }
        printf "%s%s_first_last_delta_us=%.3f;%s_span_us=%.3f", \
          sep, metric_name, last[metric_name] - first[metric_name], metric_name, max_value[metric_name] - min_value[metric_name]
        sep = ";"
      }
      printf "\n"
    }
  ' "${csv_file}"
}

build_mechanism_consistency_summary() {
  local -a issues=()

  if [[ "${MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_SAMPLES}" =~ ^[0-9]+$ && "${MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_NONZERO_SAMPLES}" =~ ^[0-9]+$ ]] && (( MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_NONZERO_SAMPLES > MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_SAMPLES )); then
    issues+=("queue_depth_nonzero_gt_samples")
  fi
  if [[ "${MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_NONZERO_SAMPLES}" =~ ^[0-9]+$ && "${MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_GE_2_SAMPLES}" =~ ^[0-9]+$ ]] && (( MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_GE_2_SAMPLES > MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_NONZERO_SAMPLES )); then
    issues+=("queue_depth_ge2_gt_nonzero")
  fi
  if [[ "${MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_GE_2_SAMPLES}" =~ ^[0-9]+$ && "${MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_GE_4_SAMPLES}" =~ ^[0-9]+$ ]] && (( MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_GE_4_SAMPLES > MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_GE_2_SAMPLES )); then
    issues+=("queue_depth_ge4_gt_ge2")
  fi
  if [[ "${MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_SUM}" =~ ^[0-9]+$ && "${MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_PEAK}" =~ ^[0-9]+$ ]] && (( MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_SUM > 0 && MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_PEAK > MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_SUM )); then
    issues+=("queue_depth_peak_gt_sum")
  fi
  if [[ "${MECHANISM_TIMESERIES_MAX_MPU_QUEUE_PENDING}" =~ ^[0-9]+$ && "${MECHANISM_TIMESERIES_MAX_MPU_QUEUE_PENDING_PEAK}" =~ ^[0-9]+$ ]] && (( MECHANISM_TIMESERIES_MAX_MPU_QUEUE_PENDING > MECHANISM_TIMESERIES_MAX_MPU_QUEUE_PENDING_PEAK )); then
    issues+=("queue_pending_gt_pending_peak")
  fi
  if [[ "${MECHANISM_TIMESERIES_MAX_MPU_QUEUE_INFLIGHT}" =~ ^[0-9]+$ && "${MECHANISM_TIMESERIES_MAX_MPU_QUEUE_INFLIGHT_PEAK}" =~ ^[0-9]+$ ]] && (( MECHANISM_TIMESERIES_MAX_MPU_QUEUE_INFLIGHT > MECHANISM_TIMESERIES_MAX_MPU_QUEUE_INFLIGHT_PEAK )); then
    issues+=("queue_inflight_gt_inflight_peak")
  fi
  if [[ "${MECHANISM_TIMESERIES_MAX_BACKPRESSURE_ENTER_THROTTLED_TOTAL}" =~ ^[0-9]+$ && "${MECHANISM_TIMESERIES_MAX_BACKPRESSURE_EXIT_THROTTLED_TOTAL}" =~ ^[0-9]+$ ]] && (( MECHANISM_TIMESERIES_MAX_BACKPRESSURE_EXIT_THROTTLED_TOTAL > MECHANISM_TIMESERIES_MAX_BACKPRESSURE_ENTER_THROTTLED_TOTAL )); then
    issues+=("backpressure_exit_gt_enter")
  fi

  if (( ${#issues[@]} == 0 )); then
    printf '%s\n' 'ok'
    return 0
  fi

  local summary
  summary="$(IFS=';'; printf '%s' "${issues[*]}")"
  printf '%s\n' "${summary}"
}

mechanism_sample_has_terminal() {
  local sample_file="$1"
  grep -Eq '(^|[[:space:]])result=(success|failure)([[:space:]]|$)' "${sample_file}"
}

aggregate_mechanism_sample_lines() {
  local sample_file="$1"
  awk '
    function kv(key, fallback,    idx, parts) {
      for (idx = 1; idx <= NF; ++idx) {
        split($idx, parts, "=")
        if (parts[1] == key) {
          return parts[2]
        }
      }
      return fallback
    }

    BEGIN {
      sample_count = 0
      metric_count = split("event_read_miss_total range_get_requests range_get_bytes mpu_queue_depth_samples mpu_queue_depth_sum mpu_queue_depth_peak file_pending_remote_commit_pages file_pinned_pages mpu_queue_pending mpu_queue_inflight mpu_queue_pending_peak mpu_queue_inflight_peak mpu_queue_depth_nonzero_samples mpu_queue_depth_ge_2_samples mpu_queue_depth_ge_4_samples backpressure_high_pages backpressure_low_pages backpressure_notify_open_total backpressure_enter_throttled_total backpressure_exit_throttled_total backpressure_wait_wakeup_total backpressure_wait_timeout_total event_write_total event_fsync_total event_close_total upload_part_requests read_miss_pool_pending read_miss_pool_inflight read_miss_pool_pending_peak read_miss_pool_inflight_peak dispatcher_fsync_wait_pending_ms_max dispatcher_fsync_total_ms_max dispatcher_file_close_wait_pending_ms_max dispatcher_file_close_total_ms_max dispatcher_eviction_pressure_ms_max remote_closeout_queue_observed remote_closeout_queue_pending remote_closeout_queue_inflight remote_closeout_queue_pending_peak remote_closeout_queue_inflight_peak remote_closeout_queue_depth_samples remote_closeout_queue_depth_sum remote_closeout_queue_depth_nonzero_samples remote_closeout_queue_depth_ge_2_samples remote_closeout_queue_depth_ge_4_samples remote_closeout_queue_depth_peak", metrics, " ")
      for (metric_idx = 1; metric_idx <= metric_count; ++metric_idx) {
        max_value[metrics[metric_idx]] = 0
      }
      max_write_amplification = 0.0
      max_dirty_write_amplification = 0.0
      emergency_finalize_total = 0
      last_gate_state = "NA"
    }

    {
      sample_count++
      for (metric_idx = 1; metric_idx <= metric_count; ++metric_idx) {
        metric_name = metrics[metric_idx]
        metric_value = kv(metric_name, "0")
        if (metric_value ~ /^[0-9]+$/ && (sample_count == 1 || metric_value + 0 > max_value[metric_name] + 0)) {
          max_value[metric_name] = metric_value + 0
        }
      }

      gate_state = kv("backpressure_gate_state", "")
      if (gate_state != "") {
        last_gate_state = gate_state
      }

      write_amplification = kv("write_amplification", "")
      if (write_amplification ~ /^[-+]?[0-9]+([.][0-9]+)?$/ && (sample_count == 1 || write_amplification + 0 > max_write_amplification + 0)) {
        max_write_amplification = write_amplification + 0
      }
      dirty_write_amplification = kv("dirty_write_amplification", "")
      if (dirty_write_amplification ~ /^[-+]?[0-9]+([.][0-9]+)?$/ && (sample_count == 1 || dirty_write_amplification + 0 > max_dirty_write_amplification + 0)) {
        max_dirty_write_amplification = dirty_write_amplification + 0
      }
      if (kv("reason_tag", "") == "EMERGENCY_FINALIZE") {
        emergency_finalize_total++
      }
    }

    END {
      if (sample_count == 0) {
        exit 1
      }

      printf "bench_q3_v1 result=aggregated"
      for (metric_idx = 1; metric_idx <= metric_count; ++metric_idx) {
        metric_name = metrics[metric_idx]
        printf " %s=%s", metric_name, max_value[metric_name]
      }
      printf " backpressure_gate_state=%s write_amplification=%.6f emergency_finalize_total=%s reason_tag=AGGREGATED_NONTERMINAL dirty_write_amplification=%.6f\n", last_gate_state, max_write_amplification + 0, emergency_finalize_total + 0, max_dirty_write_amplification + 0
    }
  ' "${sample_file}"
}

select_mechanism_sample_line() {
  local sample_file="$1"
  local selection_mode="${2:-default}"
  local terminal_pattern='(^|[[:space:]])result=(success|failure)([[:space:]]|$)'
  local non_cleanup_terminal_line
  local terminal_line

  if [[ "${selection_mode}" == 'runtime_guard_live' ]]; then
    non_cleanup_terminal_line="$(
      grep -E "${terminal_pattern}" "${sample_file}" 2>/dev/null | awk '
        function kv(key, fallback,    idx, parts) {
          for (idx = 1; idx <= NF; ++idx) {
            split($idx, parts, "=")
            if (parts[1] == key) {
              return parts[2]
            }
          }
          return fallback
        }

        {
          reason_tag = kv("reason_tag", "")
          if (reason_tag != "FSYNC" && reason_tag != "FILE_CLOSE") {
            last_line = $0
          }
        }

        END {
          if (last_line != "") {
            print last_line
          }
        }
      '
    )"
    if [[ -n "${non_cleanup_terminal_line}" ]]; then
      printf '%s\n' "${non_cleanup_terminal_line}"
      return 0
    fi

    if grep -Eqv "${terminal_pattern}" "${sample_file}" 2>/dev/null; then
      aggregate_mechanism_sample_lines <(grep -Ev "${terminal_pattern}" "${sample_file}" 2>/dev/null)
      return $?
    fi
  fi

  terminal_line="$(grep -E "${terminal_pattern}" "${sample_file}" 2>/dev/null | tail -n 1 || true)"
  if [[ -n "${terminal_line}" ]]; then
    printf '%s\n' "${terminal_line}"
    return 0
  fi

  aggregate_mechanism_sample_lines "${sample_file}"
}

append_mechanism_timeseries_row_from_line() {
  local mechanism_line="$1"
  local source_tag="$2"
  local sample_round="${3:-${ROUND}}"
  local sample_epoch sample_utc
  local event_read_miss_total range_get_requests range_get_bytes range_get_avg_bytes
  local mpu_queue_depth_samples mpu_queue_depth_sum mpu_queue_depth_peak backpressure_gate_state
  local file_pending_remote_commit_pages file_pinned_pages mpu_queue_pending mpu_queue_inflight
  local mpu_queue_pending_peak mpu_queue_inflight_peak
  local mpu_queue_depth_nonzero_samples mpu_queue_depth_ge_2_samples mpu_queue_depth_ge_4_samples
  local backpressure_high_pages backpressure_low_pages backpressure_notify_open_total
  local backpressure_enter_throttled_total backpressure_exit_throttled_total
  local backpressure_wait_wakeup_total backpressure_wait_timeout_total
  local event_write_total event_fsync_total event_close_total
  local upload_part_requests write_amplification dirty_write_amplification emergency_finalize_total reason_tag
  local read_miss_pool_pending read_miss_pool_inflight
  local read_miss_pool_pending_peak read_miss_pool_inflight_peak
  local dispatcher_fsync_wait_pending_ms_max dispatcher_fsync_total_ms_max
  local dispatcher_file_close_wait_pending_ms_max dispatcher_file_close_total_ms_max
  local dispatcher_eviction_pressure_ms_max
  local remote_closeout_queue_observed
  local remote_closeout_queue_pending remote_closeout_queue_inflight
  local remote_closeout_queue_pending_peak remote_closeout_queue_inflight_peak
  local remote_closeout_queue_depth_samples remote_closeout_queue_depth_sum
  local remote_closeout_queue_depth_nonzero_samples remote_closeout_queue_depth_ge_2_samples
  local remote_closeout_queue_depth_ge_4_samples remote_closeout_queue_depth_peak
  local local_durable_bytes local_durable_extent_count manifest_visible_generation
  local manifest_retained_wal_ref_count wal_segment_count wal_logical_bytes wal_allocated_bytes
  local wal_segments_examined wal_segments_removed wal_bytes_removed wal_active_segment_base_offset
  local wal_protected_ref_count wal_pending_ref_count
  local -a mechanism_fields

  if [[ -z "${mechanism_line}" ]] || [[ -z "${source_tag}" ]]; then
    return 1
  fi

  event_read_miss_total="$(kv_line_metric "${mechanism_line}" 'event_read_miss_total' '0')"
  range_get_requests="$(kv_line_metric "${mechanism_line}" 'range_get_requests' '0')"
  range_get_bytes="$(kv_line_metric "${mechanism_line}" 'range_get_bytes' '0')"
  range_get_avg_bytes=0
  mpu_queue_depth_samples="$(kv_line_metric "${mechanism_line}" 'mpu_queue_depth_samples' '0')"
  mpu_queue_depth_sum="$(kv_line_metric "${mechanism_line}" 'mpu_queue_depth_sum' '0')"
  mpu_queue_depth_peak="$(kv_line_metric "${mechanism_line}" 'mpu_queue_depth_peak' '0')"
  backpressure_gate_state="$(kv_line_metric "${mechanism_line}" 'backpressure_gate_state' 'NA')"
  file_pending_remote_commit_pages="$(kv_line_metric "${mechanism_line}" 'file_pending_remote_commit_pages' '0')"
  file_pinned_pages="$(kv_line_metric "${mechanism_line}" 'file_pinned_pages' '0')"
  mpu_queue_pending="$(kv_line_metric "${mechanism_line}" 'mpu_queue_pending' '0')"
  mpu_queue_inflight="$(kv_line_metric "${mechanism_line}" 'mpu_queue_inflight' '0')"
  mpu_queue_pending_peak="$(kv_line_metric "${mechanism_line}" 'mpu_queue_pending_peak' '0')"
  mpu_queue_inflight_peak="$(kv_line_metric "${mechanism_line}" 'mpu_queue_inflight_peak' '0')"
  mpu_queue_depth_nonzero_samples="$(kv_line_metric "${mechanism_line}" 'mpu_queue_depth_nonzero_samples' '0')"
  mpu_queue_depth_ge_2_samples="$(kv_line_metric "${mechanism_line}" 'mpu_queue_depth_ge_2_samples' '0')"
  mpu_queue_depth_ge_4_samples="$(kv_line_metric "${mechanism_line}" 'mpu_queue_depth_ge_4_samples' '0')"
  backpressure_high_pages="$(kv_line_metric "${mechanism_line}" 'backpressure_high_pages' '0')"
  backpressure_low_pages="$(kv_line_metric "${mechanism_line}" 'backpressure_low_pages' '0')"
  backpressure_notify_open_total="$(kv_line_metric "${mechanism_line}" 'backpressure_notify_open_total' '0')"
  backpressure_enter_throttled_total="$(kv_line_metric "${mechanism_line}" 'backpressure_enter_throttled_total' '0')"
  backpressure_exit_throttled_total="$(kv_line_metric "${mechanism_line}" 'backpressure_exit_throttled_total' '0')"
  backpressure_wait_wakeup_total="$(kv_line_metric "${mechanism_line}" 'backpressure_wait_wakeup_total' '0')"
  backpressure_wait_timeout_total="$(kv_line_metric "${mechanism_line}" 'backpressure_wait_timeout_total' '0')"
  event_write_total="$(kv_line_metric "${mechanism_line}" 'event_write_total' '0')"
  event_fsync_total="$(kv_line_metric "${mechanism_line}" 'event_fsync_total' '0')"
  event_close_total="$(kv_line_metric "${mechanism_line}" 'event_close_total' '0')"
  upload_part_requests="$(kv_line_metric "${mechanism_line}" 'upload_part_requests' '0')"
  write_amplification="$(kv_line_metric "${mechanism_line}" 'write_amplification' '0.000000')"
  dirty_write_amplification="$(kv_line_metric "${mechanism_line}" 'dirty_write_amplification' '0.000000')"
  emergency_finalize_total="$(kv_line_metric "${mechanism_line}" 'emergency_finalize_total' '0')"
  reason_tag="$(kv_line_metric "${mechanism_line}" 'reason_tag' 'NA')"
  read_miss_pool_pending="$(kv_line_metric "${mechanism_line}" 'read_miss_pool_pending' '0')"
  read_miss_pool_inflight="$(kv_line_metric "${mechanism_line}" 'read_miss_pool_inflight' '0')"
  read_miss_pool_pending_peak="$(kv_line_metric "${mechanism_line}" 'read_miss_pool_pending_peak' '0')"
  read_miss_pool_inflight_peak="$(kv_line_metric "${mechanism_line}" 'read_miss_pool_inflight_peak' '0')"
  dispatcher_fsync_wait_pending_ms_max="$(kv_line_metric "${mechanism_line}" 'dispatcher_fsync_wait_pending_ms_max' '0')"
  dispatcher_fsync_total_ms_max="$(kv_line_metric "${mechanism_line}" 'dispatcher_fsync_total_ms_max' '0')"
  dispatcher_file_close_wait_pending_ms_max="$(kv_line_metric "${mechanism_line}" 'dispatcher_file_close_wait_pending_ms_max' '0')"
  dispatcher_file_close_total_ms_max="$(kv_line_metric "${mechanism_line}" 'dispatcher_file_close_total_ms_max' '0')"
  dispatcher_eviction_pressure_ms_max="$(kv_line_metric "${mechanism_line}" 'dispatcher_eviction_pressure_ms_max' '0')"
  remote_closeout_queue_observed="$(kv_line_metric "${mechanism_line}" 'remote_closeout_queue_observed' '0')"
  remote_closeout_queue_pending="$(kv_line_metric "${mechanism_line}" 'remote_closeout_queue_pending' '0')"
  remote_closeout_queue_inflight="$(kv_line_metric "${mechanism_line}" 'remote_closeout_queue_inflight' '0')"
  remote_closeout_queue_pending_peak="$(kv_line_metric "${mechanism_line}" 'remote_closeout_queue_pending_peak' '0')"
  remote_closeout_queue_inflight_peak="$(kv_line_metric "${mechanism_line}" 'remote_closeout_queue_inflight_peak' '0')"
  remote_closeout_queue_depth_samples="$(kv_line_metric "${mechanism_line}" 'remote_closeout_queue_depth_samples' '0')"
  remote_closeout_queue_depth_sum="$(kv_line_metric "${mechanism_line}" 'remote_closeout_queue_depth_sum' '0')"
  remote_closeout_queue_depth_nonzero_samples="$(kv_line_metric "${mechanism_line}" 'remote_closeout_queue_depth_nonzero_samples' '0')"
  remote_closeout_queue_depth_ge_2_samples="$(kv_line_metric "${mechanism_line}" 'remote_closeout_queue_depth_ge_2_samples' '0')"
  remote_closeout_queue_depth_ge_4_samples="$(kv_line_metric "${mechanism_line}" 'remote_closeout_queue_depth_ge_4_samples' '0')"
  remote_closeout_queue_depth_peak="$(kv_line_metric "${mechanism_line}" 'remote_closeout_queue_depth_peak' '0')"
  local_durable_bytes="$(kv_line_metric "${mechanism_line}" 'local_durable_bytes' '0')"
  local_durable_extent_count="$(kv_line_metric "${mechanism_line}" 'local_durable_extent_count' '0')"
  manifest_visible_generation="$(kv_line_metric "${mechanism_line}" 'manifest_visible_generation' '0')"
  manifest_retained_wal_ref_count="$(kv_line_metric "${mechanism_line}" 'manifest_retained_wal_ref_count' '0')"
  wal_segment_count="$(kv_line_metric "${mechanism_line}" 'wal_segment_count' '0')"
  wal_logical_bytes="$(kv_line_metric "${mechanism_line}" 'wal_logical_bytes' '0')"
  wal_allocated_bytes="$(kv_line_metric "${mechanism_line}" 'wal_allocated_bytes' '0')"
  wal_segments_examined="$(kv_line_metric "${mechanism_line}" 'wal_segments_examined' '0')"
  wal_segments_removed="$(kv_line_metric "${mechanism_line}" 'wal_segments_removed' '0')"
  wal_bytes_removed="$(kv_line_metric "${mechanism_line}" 'wal_bytes_removed' '0')"
  wal_active_segment_base_offset="$(kv_line_metric "${mechanism_line}" 'wal_active_segment_base_offset' '0')"
  wal_protected_ref_count="$(kv_line_metric "${mechanism_line}" 'wal_protected_ref_count' '0')"
  wal_pending_ref_count="$(kv_line_metric "${mechanism_line}" 'wal_pending_ref_count' '0')"

  if [[ "${range_get_requests}" =~ ^[0-9]+$ ]] && (( range_get_requests > 0 )) && [[ "${range_get_bytes}" =~ ^[0-9]+$ ]]; then
    range_get_avg_bytes="$(awk -v total_bytes="${range_get_bytes}" -v request_count="${range_get_requests}" 'BEGIN { printf "%.3f", total_bytes / request_count }')"
  fi

  sample_epoch="$(date +%s)"
  sample_utc="$(date -u '+%Y-%m-%dT%H:%M:%SZ')"
  mechanism_fields=(
    "${sample_round}" "${sample_epoch}" "${sample_utc}" "${source_tag}"
    "${event_read_miss_total}" "${range_get_requests}" "${range_get_bytes}" "${range_get_avg_bytes}"
    "${mpu_queue_depth_samples}" "${mpu_queue_depth_sum}" "${mpu_queue_depth_peak}" "${backpressure_gate_state}"
    "${file_pending_remote_commit_pages}" "${file_pinned_pages}" "${mpu_queue_pending}" "${mpu_queue_inflight}"
    "${mpu_queue_pending_peak}" "${mpu_queue_inflight_peak}"
    "${mpu_queue_depth_nonzero_samples}" "${mpu_queue_depth_ge_2_samples}" "${mpu_queue_depth_ge_4_samples}"
    "${backpressure_high_pages}" "${backpressure_low_pages}" "${backpressure_notify_open_total}"
    "${backpressure_enter_throttled_total}" "${backpressure_exit_throttled_total}"
    "${backpressure_wait_wakeup_total}" "${backpressure_wait_timeout_total}"
    "${event_write_total}" "${event_fsync_total}" "${event_close_total}"
    "${upload_part_requests}" "${write_amplification}" "${emergency_finalize_total}"
    "${read_miss_pool_pending}" "${read_miss_pool_inflight}"
    "${read_miss_pool_pending_peak}" "${read_miss_pool_inflight_peak}"
    "${dispatcher_fsync_wait_pending_ms_max}" "${dispatcher_fsync_total_ms_max}"
    "${dispatcher_file_close_wait_pending_ms_max}" "${dispatcher_file_close_total_ms_max}"
    "${dispatcher_eviction_pressure_ms_max}" "${reason_tag}" "${dirty_write_amplification}"
    "${remote_closeout_queue_observed}"
    "${remote_closeout_queue_pending}" "${remote_closeout_queue_inflight}"
    "${remote_closeout_queue_pending_peak}" "${remote_closeout_queue_inflight_peak}"
    "${remote_closeout_queue_depth_samples}" "${remote_closeout_queue_depth_sum}"
    "${remote_closeout_queue_depth_nonzero_samples}" "${remote_closeout_queue_depth_ge_2_samples}"
    "${remote_closeout_queue_depth_ge_4_samples}" "${remote_closeout_queue_depth_peak}"
    "${local_durable_bytes}" "${local_durable_extent_count}" "${manifest_visible_generation}"
    "${manifest_retained_wal_ref_count}" "${wal_segment_count}" "${wal_logical_bytes}"
    "${wal_allocated_bytes}" "${wal_segments_examined}" "${wal_segments_removed}"
    "${wal_bytes_removed}" "${wal_active_segment_base_offset}" "${wal_protected_ref_count}"
    "${wal_pending_ref_count}"
  )
  printf '%s\n' "$(IFS=,; printf '%s' "${mechanism_fields[*]}")" >> "${MECHANISM_TIMESERIES_FILE}"
}

append_runtime_guard_live_mechanism_sample() {
  local worker_log sample_count total_lines start_line mechanism_line

  if [[ "${EXEC_MODEL}" != 'single_session_soak' ]]; then
    return 0
  fi
  worker_log="${RUN_DIR}/single_session_worker.log"
  if [[ ! -f "${worker_log}" ]]; then
    return 0
  fi

  start_line=$((RUNTIME_GUARD_MECHANISM_WORKER_LOG_LAST_LINE + 1))
  total_lines="$(wc -l < "${worker_log}" | tr -d ' ')"
  if [[ -z "${total_lines}" ]]; then
    total_lines=0
  fi
  if (( total_lines < start_line )); then
    RUNTIME_GUARD_MECHANISM_WORKER_LOG_LAST_LINE="${total_lines}"
    return 0
  fi

  : > "${RUNTIME_GUARD_MECHANISM_SAMPLE_FILE}"
  if (( total_lines >= start_line )); then
    sed -n "${start_line},${total_lines}p" "${worker_log}" 2>/dev/null | grep -E "$(mechanism_contract_grep_pattern)" >> "${RUNTIME_GUARD_MECHANISM_SAMPLE_FILE}" || true
  fi
  RUNTIME_GUARD_MECHANISM_WORKER_LOG_LAST_LINE="${total_lines}"

  sample_count="$(wc -l < "${RUNTIME_GUARD_MECHANISM_SAMPLE_FILE}" | tr -d ' ')"
  if [[ -z "${sample_count}" ]] || (( sample_count == 0 )); then
    return 0
  fi

  mechanism_line="$(select_mechanism_sample_line "${RUNTIME_GUARD_MECHANISM_SAMPLE_FILE}" 'runtime_guard_live' 2>/dev/null || true)"
  if [[ -z "${mechanism_line}" ]]; then
    return 0
  fi

  append_mechanism_timeseries_row_from_line "${mechanism_line}" 'runtime_guard_worker_log' "${ROUND:-0}" || true
}

collect_mechanism_samples() {
  local sample_file source_tag mechanism_line
  local sample_count worker_log total_lines start_line
  local worker_log_wait_round
  local -a round_case_logs

  sample_file="${RUN_DIR}/round_${ROUND}_mechanism_samples.out"
  source_tag='none'
  mechanism_line=''
  : > "${sample_file}"

  shopt -s nullglob
  round_case_logs=("${RUN_DIR}"/round_"${ROUND}"_*.log)
  shopt -u nullglob

  if [[ "${#round_case_logs[@]}" -gt 0 ]]; then
    grep -hE "$(mechanism_contract_grep_pattern)" "${round_case_logs[@]}" 2>/dev/null >> "${sample_file}" || true
  fi

  sample_count="$(wc -l < "${sample_file}" | tr -d ' ')"
  if [[ "${sample_count}" -gt 0 ]]; then
    source_tag='round_case_logs'
    mechanism_line="$(select_mechanism_sample_line "${sample_file}" 2>/dev/null || true)"
  fi

  if [[ "${sample_count}" -eq 0 ]] && [[ "${EXEC_MODEL}" == 'single_session_soak' ]]; then
    worker_log="${RUN_DIR}/single_session_worker.log"
    if [[ -f "${worker_log}" ]]; then
      start_line=$((MECHANISM_WORKER_LOG_LAST_LINE + 1))
      for worker_log_wait_round in 0 1 2 3 4 5 6 7 8 9; do
        total_lines="$(wc -l < "${worker_log}" | tr -d ' ')"
        if [[ -z "${total_lines}" ]]; then
          total_lines=0
        fi

        : > "${sample_file}"
        if (( total_lines >= start_line )); then
          sed -n "${start_line},${total_lines}p" "${worker_log}" 2>/dev/null | grep -E "$(mechanism_contract_grep_pattern)" >> "${sample_file}" || true
        fi

        sample_count="$(wc -l < "${sample_file}" | tr -d ' ')"
        if [[ "${sample_count}" -eq 0 ]]; then
          MECHANISM_WORKER_LOG_LAST_LINE="${total_lines}"
          break
        fi

        source_tag='single_session_worker_log'
        mechanism_line="$(select_mechanism_sample_line "${sample_file}" 2>/dev/null || true)"
        if mechanism_sample_has_terminal "${sample_file}"; then
          MECHANISM_WORKER_LOG_LAST_LINE="${total_lines}"
          break
        fi

        if (( worker_log_wait_round >= 9 )); then
          break
        fi
        sleep 0.2
      done
    fi
  fi

  if [[ -z "${mechanism_line}" ]] && [[ "${sample_count}" -gt 0 ]]; then
    mechanism_line="$(select_mechanism_sample_line "${sample_file}" 2>/dev/null || true)"
  fi

  sample_count=0
  if [[ "${source_tag}" != 'none' ]] && append_mechanism_timeseries_row_from_line "${mechanism_line}" "${source_tag}" "${ROUND}"; then
    sample_count=1
  fi

  log "round=${ROUND} mechanism_timeseries source=${source_tag} count=${sample_count}"
  LAST_MECHANISM_SAMPLE_SOURCE="${source_tag}"
  LAST_MECHANISM_SAMPLE_COUNT="${sample_count}"
}

wait_for_worker_ready_single_session() {
  local worker_pid="$1"
  local worker_log="$2"
  local timeout_s="${3:-15}"
  local start_ts now elapsed state owner_pid snapshot_file shm_name shm_path
  start_ts="$(date +%s)"
  snapshot_file="${RUN_DIR}/single_session_ready_stats.json"
  shm_name="${TACHYON_SHM_NAME:-}"
  shm_path=''
  if [[ -n "${shm_name}" ]]; then
    shm_path="/dev/shm/${shm_name#/}"
  fi

  while true; do
    if ! kill -0 "${worker_pid}" >/dev/null 2>&1; then
      log 'single_session worker exited before READY'
      tail -n 120 "${worker_log}" | tee -a "${TRACE_LOG}" >/dev/null 2>&1 || true
      return 1
    fi

    if [[ -n "${shm_path}" ]] && [[ ! -e "${shm_path}" ]]; then
      sleep 0.2
      continue
    fi

    capture_longrun_stats_json "${snapshot_file}" "${shm_name}" || true
    state="$(stats_json_value "${snapshot_file}" 'system_state.name' 'NA')"
    owner_pid="$(stats_json_value "${snapshot_file}" 'owner.pid' 'NA')"
    if [[ "${state}" == 'READY' && "${owner_pid}" == "${worker_pid}" ]]; then
      return 0
    fi

    now="$(date +%s)"
    elapsed=$((now - start_ts))
    if (( elapsed >= timeout_s )); then
      log "single_session READY timeout after ${timeout_s}s state=${state} owner_pid=${owner_pid} expected_worker_pid=${worker_pid}"
      return 1
    fi
    sleep 0.2
  done
}

run_single_session_benchmark() {
  local single_shm_name="$1"
  local bench_log="$2"
  local bench_target_file bench_rc result_line
  local bench_start_epoch bench_end_epoch
  local throughput_mib elapsed_seconds transfer_bytes logical_write_bytes read_bytes
  local write_ops read_ops seq_read_ops rand_read_ops hot_write_ops cold_write_ops
  local mixed_read_verify_ok mixed_read_verify_samples mixed_read_verify_mismatches
  local mixed_read_verify_sample_stride mixed_read_verify_expected_tag_bytes
  local read_mbps write_mbps read_iops write_iops
  local write_p95_us write_p99_us read_p95_us read_p99_us fsync_p95_us fsync_p99_us
  local -a bench_cmd

  bench_target_file="/tachyon/h6b2_single_bench_${RUN_ID}.dat"
  : > "${bench_log}"

  bench_cmd=("${BENCH_BIN}" "${bench_target_file}" "${SINGLE_SESSION_BENCH_WORKLOAD}" "${SINGLE_SESSION_BENCH_TOTAL_BYTES}" "${ROUND}")
  if [[ -n "${SINGLE_SESSION_BENCH_IO_SIZE_BYTES}" ]]; then
    bench_cmd+=(--io-size-bytes "${SINGLE_SESSION_BENCH_IO_SIZE_BYTES}")
  fi
  if [[ -n "${SINGLE_SESSION_BENCH_PREFILL_IO_SIZE_BYTES}" ]]; then
    bench_cmd+=(--prefill-io-size-bytes "${SINGLE_SESSION_BENCH_PREFILL_IO_SIZE_BYTES}")
  fi
  if [[ -n "${SINGLE_SESSION_BENCH_PREFILL_FSYNC_INTERVAL_OPS}" ]]; then
    bench_cmd+=(--prefill-fsync-interval-ops "${SINGLE_SESSION_BENCH_PREFILL_FSYNC_INTERVAL_OPS}")
  fi
  if [[ -n "${SINGLE_SESSION_BENCH_FSYNC_INTERVAL_OPS}" ]]; then
    bench_cmd+=(--fsync-interval-ops "${SINGLE_SESSION_BENCH_FSYNC_INTERVAL_OPS}")
  fi
  if [[ -n "${SINGLE_SESSION_BENCH_OP_SLEEP_US}" ]]; then
    bench_cmd+=(--op-sleep-us "${SINGLE_SESSION_BENCH_OP_SLEEP_US}")
  fi
  if [[ "${SINGLE_SESSION_BENCH_SKIP_PREFILL_FINAL_FSYNC}" == "1" ]]; then
    bench_cmd+=(--skip-prefill-final-fsync)
  fi
  if [[ -n "${SINGLE_SESSION_BENCH_DURATION_SEC}" ]]; then
    bench_cmd+=(--duration-seconds "${SINGLE_SESSION_BENCH_DURATION_SEC}")
  fi
  if [[ -n "${SINGLE_SESSION_BENCH_MIXED_READ_PCT}" ]]; then
    bench_cmd+=(--mixed-read-pct "${SINGLE_SESSION_BENCH_MIXED_READ_PCT}")
  fi
  if [[ -n "${SINGLE_SESSION_BENCH_MIXED_SEQ_READ_PCT}" ]]; then
    bench_cmd+=(--mixed-seq-read-pct "${SINGLE_SESSION_BENCH_MIXED_SEQ_READ_PCT}")
  fi
  if [[ -n "${SINGLE_SESSION_BENCH_MIXED_HOT_WRITE_PCT}" ]]; then
    bench_cmd+=(--mixed-hot-write-pct "${SINGLE_SESSION_BENCH_MIXED_HOT_WRITE_PCT}")
  fi
  if [[ -n "${SINGLE_SESSION_BENCH_MIXED_HOT_REGION_BYTES}" ]]; then
    bench_cmd+=(--mixed-hot-region-bytes "${SINGLE_SESSION_BENCH_MIXED_HOT_REGION_BYTES}")
  fi

  bench_start_epoch="$(date +%s)"
  (
    set -u -o pipefail
    set +e
    cd "${ROOT_DIR}"
    source tachyon.env >/dev/null 2>&1
    export TACHYON_BUILD_DIR="${BUILD_DIR}"
    export LD_PRELOAD="${SHIM_LIB}"
    export TACHYON_SHM_NAME="${single_shm_name}"
    timeout "${SINGLE_SESSION_BENCH_TIMEOUT}" "${bench_cmd[@]}"
  ) > >(python3 -u "${COMPACT_LOG_FILTER_BIN}" --mode bench >"${bench_log}") 2>&1
  bench_rc=$?
  bench_end_epoch="$(date +%s)"
  if [[ "${bench_rc}" -ne 0 ]]; then
    log "round=${ROUND} single_session_bench source=single_session_bench rc=${bench_rc} status=failed"
    return "${bench_rc}"
  fi

  result_line="$(grep '^RESULT ' "${bench_log}" 2>/dev/null | tail -n1)"
  if [[ -z "${result_line}" ]]; then
    log "round=${ROUND} single_session_bench source=single_session_bench rc=0 status=missing_result_line"
    return 1
  fi

  throughput_mib="$(normalize_float_token "$(extract_result_token "${result_line}" 'throughput_mib_per_s')")"
  elapsed_seconds="$(normalize_float_token "$(extract_result_token "${result_line}" 'elapsed_seconds')")"
  transfer_bytes="$(normalize_uint_token "$(extract_result_token "${result_line}" 'transfer_bytes')")"
  logical_write_bytes="$(normalize_uint_token "$(extract_result_token "${result_line}" 'logical_write_bytes')")"
  write_ops="$(normalize_uint_token "$(extract_result_token "${result_line}" 'write_ops')")"
  read_ops="$(normalize_uint_token "$(extract_result_token "${result_line}" 'read_ops')")"
  seq_read_ops="$(normalize_uint_token "$(extract_result_token "${result_line}" 'seq_read_ops')")"
  rand_read_ops="$(normalize_uint_token "$(extract_result_token "${result_line}" 'rand_read_ops')")"
  hot_write_ops="$(normalize_uint_token "$(extract_result_token "${result_line}" 'hot_write_ops')")"
  cold_write_ops="$(normalize_uint_token "$(extract_result_token "${result_line}" 'cold_write_ops')")"
  write_p95_us="$(normalize_float_token "$(extract_result_token "${result_line}" 'write_p95_us')")"
  write_p99_us="$(normalize_float_token "$(extract_result_token "${result_line}" 'write_p99_us')")"
  read_p95_us="$(normalize_float_token "$(extract_result_token "${result_line}" 'read_p95_us')")"
  read_p99_us="$(normalize_float_token "$(extract_result_token "${result_line}" 'read_p99_us')")"
  fsync_p95_us="$(normalize_float_token "$(extract_result_token "${result_line}" 'fsync_p95_us')")"
  fsync_p99_us="$(normalize_float_token "$(extract_result_token "${result_line}" 'fsync_p99_us')")"
  mixed_read_verify_ok="$(normalize_uint_token "$(extract_result_token "${result_line}" 'mixed_read_verify_ok')")"
  mixed_read_verify_samples="$(normalize_uint_token "$(extract_result_token "${result_line}" 'mixed_read_verify_samples')")"
  mixed_read_verify_mismatches="$(normalize_uint_token "$(extract_result_token "${result_line}" 'mixed_read_verify_mismatches')")"
  mixed_read_verify_sample_stride="$(normalize_uint_token "$(extract_result_token "${result_line}" 'mixed_read_verify_sample_stride')")"
  mixed_read_verify_expected_tag_bytes="$(normalize_uint_token "$(extract_result_token "${result_line}" 'mixed_read_verify_expected_tag_bytes')")"

  if ! is_plain_float_token "${throughput_mib}" || \
     ! is_plain_float_token "${elapsed_seconds}" || \
     ! [[ "${transfer_bytes}" =~ ^[0-9]+$ ]] || \
     ! [[ "${logical_write_bytes}" =~ ^[0-9]+$ ]] || \
     ! [[ "${write_ops}" =~ ^[0-9]+$ ]] || \
     ! [[ "${read_ops}" =~ ^[0-9]+$ ]] || \
     ! [[ "${seq_read_ops}" =~ ^[0-9]+$ ]] || \
     ! [[ "${rand_read_ops}" =~ ^[0-9]+$ ]] || \
     ! [[ "${hot_write_ops}" =~ ^[0-9]+$ ]] || \
     ! [[ "${cold_write_ops}" =~ ^[0-9]+$ ]] || \
     ! [[ "${mixed_read_verify_ok}" =~ ^[0-9]+$ ]] || \
     ! [[ "${mixed_read_verify_samples}" =~ ^[0-9]+$ ]] || \
     ! [[ "${mixed_read_verify_mismatches}" =~ ^[0-9]+$ ]] || \
     ! [[ "${mixed_read_verify_sample_stride}" =~ ^[0-9]+$ ]] || \
     ! [[ "${mixed_read_verify_expected_tag_bytes}" =~ ^[0-9]+$ ]] || \
     ! is_plain_float_token "${write_p95_us}" || \
     ! is_plain_float_token "${write_p99_us}" || \
     ! is_plain_float_token "${read_p95_us}" || \
     ! is_plain_float_token "${read_p99_us}" || \
     ! is_plain_float_token "${fsync_p95_us}" || \
     ! is_plain_float_token "${fsync_p99_us}"; then
    log "round=${ROUND} single_session_bench source=single_session_bench rc=0 status=invalid_result_tokens line='${result_line}'"
    return 1
  fi

  read_bytes="$(awk -v total="${transfer_bytes}" -v written="${logical_write_bytes}" 'BEGIN{value = total - written; if (value < 0) value = 0; printf "%.0f", value}')"
  read_mbps="$(awk -v b="${read_bytes}" -v e="${elapsed_seconds}" 'BEGIN{if (e <= 0) { printf "0.000000" } else { printf "%.6f", (b / 1048576.0) / e }}')"
  write_mbps="$(awk -v b="${logical_write_bytes}" -v e="${elapsed_seconds}" 'BEGIN{if (e <= 0) { printf "0.000000" } else { printf "%.6f", (b / 1048576.0) / e }}')"
  read_iops="$(awk -v ops="${read_ops}" -v e="${elapsed_seconds}" 'BEGIN{if (e <= 0) { printf "0.000000" } else { printf "%.6f", ops / e }}')"
  write_iops="$(awk -v ops="${write_ops}" -v e="${elapsed_seconds}" 'BEGIN{if (e <= 0) { printf "0.000000" } else { printf "%.6f", ops / e }}')"

  printf 'bench_v1 source=single_session_bench workload=%s read_mbps=%s write_mbps=%s read_iops=%s write_iops=%s write_p95_us=%s write_p99_us=%s read_p95_us=%s read_p99_us=%s fsync_p95_us=%s fsync_p99_us=%s throughput_mib_per_s=%s transfer_bytes=%s elapsed_seconds=%s seq_read_ops=%s rand_read_ops=%s hot_write_ops=%s cold_write_ops=%s mixed_read_verify_ok=%s mixed_read_verify_samples=%s mixed_read_verify_mismatches=%s mixed_read_verify_sample_stride=%s mixed_read_verify_expected_tag_bytes=%s accepted_payload_bytes=%s logical_write_bytes=%s\n' \
    "${SINGLE_SESSION_BENCH_WORKLOAD}" "${read_mbps}" "${write_mbps}" "${read_iops}" "${write_iops}" \
    "${write_p95_us}" "${write_p99_us}" "${read_p95_us}" "${read_p99_us}" "${fsync_p95_us}" "${fsync_p99_us}" \
    "${throughput_mib}" "${transfer_bytes}" "${elapsed_seconds}" "${seq_read_ops}" "${rand_read_ops}" "${hot_write_ops}" "${cold_write_ops}" \
    "${mixed_read_verify_ok}" "${mixed_read_verify_samples}" "${mixed_read_verify_mismatches}" "${mixed_read_verify_sample_stride}" "${mixed_read_verify_expected_tag_bytes}" "${logical_write_bytes}" "${logical_write_bytes}" \
    >> "${bench_log}"

  log "round=${ROUND} single_session_bench source=single_session_bench count=1 throughput_mib_per_s=${throughput_mib} read_mbps=${read_mbps} write_mbps=${write_mbps} read_iops=${read_iops} write_iops=${write_iops} write_p99_us=${write_p99_us} read_p99_us=${read_p99_us} fsync_p99_us=${fsync_p99_us}"
  return 0
}

run_single_session_continuous_recovery_benchmark() {
  local single_shm_name="$1"
  local worker_log="$2"
  local bench_log="${RUN_DIR}/round_${ROUND}_single_session_continuous_bench.log"
  local bench_target_file bench_rc result_line bench_pid
  local throughput_mib elapsed_seconds transfer_bytes logical_write_bytes read_bytes
  local write_ops read_ops seq_read_ops rand_read_ops hot_write_ops cold_write_ops
  local mixed_read_verify_ok mixed_read_verify_samples mixed_read_verify_mismatches
  local mixed_read_verify_sample_stride mixed_read_verify_expected_tag_bytes
  local read_mbps write_mbps read_iops write_iops
  local write_p95_us write_p99_us read_p95_us read_p99_us fsync_p95_us fsync_p99_us
  local -a bench_cmd

  bench_target_file="/tachyon/h6b2_continuous_bench_${RUN_ID}.dat"
  : > "${bench_log}"
  LAST_CASE='single_session_continuous_bench'
  LAST_LOG="${bench_log}"
  LAST_CLASS='RUNNING'
  LAST_RC='NA'

  bench_cmd=("${BENCH_BIN}" "${bench_target_file}" "${SINGLE_SESSION_BENCH_WORKLOAD}" "${SINGLE_SESSION_BENCH_TOTAL_BYTES}" "${ROUND}")
  bench_cmd+=("--duration-seconds" "${TARGET_SEC}")
  bench_cmd+=("--throughput-csv-path" "${REAL_TIME_THROUGHPUT_FILE}")
  bench_cmd+=("--throughput-sample-interval-ms" "${SINGLE_SESSION_THROUGHPUT_SAMPLE_INTERVAL_MS}")
  bench_cmd+=("--throughput-start-epoch-sec" "${START_EPOCH}")
  bench_cmd+=("--throughput-run-id" "${RUN_ID}")
  bench_cmd+=("--throughput-source-round" "single_run")
  bench_cmd+=("--throughput-source-log" "${bench_log}")
  if [[ -n "${SINGLE_SESSION_BENCH_IO_SIZE_BYTES}" ]]; then
    bench_cmd+=(--io-size-bytes "${SINGLE_SESSION_BENCH_IO_SIZE_BYTES}")
  fi
  if [[ -n "${SINGLE_SESSION_BENCH_PREFILL_IO_SIZE_BYTES}" ]]; then
    bench_cmd+=(--prefill-io-size-bytes "${SINGLE_SESSION_BENCH_PREFILL_IO_SIZE_BYTES}")
  fi
  if [[ -n "${SINGLE_SESSION_BENCH_PREFILL_FSYNC_INTERVAL_OPS}" ]]; then
    bench_cmd+=(--prefill-fsync-interval-ops "${SINGLE_SESSION_BENCH_PREFILL_FSYNC_INTERVAL_OPS}")
  fi
  if [[ -n "${SINGLE_SESSION_BENCH_FSYNC_INTERVAL_OPS}" ]]; then
    bench_cmd+=(--fsync-interval-ops "${SINGLE_SESSION_BENCH_FSYNC_INTERVAL_OPS}")
  fi
  if [[ -n "${SINGLE_SESSION_BENCH_OP_SLEEP_US}" ]]; then
    bench_cmd+=(--op-sleep-us "${SINGLE_SESSION_BENCH_OP_SLEEP_US}")
  fi
  if [[ "${SINGLE_SESSION_BENCH_SKIP_PREFILL_FINAL_FSYNC}" == "1" ]]; then
    bench_cmd+=(--skip-prefill-final-fsync)
  fi
  if [[ -n "${SINGLE_SESSION_BENCH_MIXED_READ_PCT}" ]]; then
    bench_cmd+=(--mixed-read-pct "${SINGLE_SESSION_BENCH_MIXED_READ_PCT}")
  fi
  if [[ -n "${SINGLE_SESSION_BENCH_MIXED_SEQ_READ_PCT}" ]]; then
    bench_cmd+=(--mixed-seq-read-pct "${SINGLE_SESSION_BENCH_MIXED_SEQ_READ_PCT}")
  fi
  if [[ -n "${SINGLE_SESSION_BENCH_MIXED_HOT_WRITE_PCT}" ]]; then
    bench_cmd+=(--mixed-hot-write-pct "${SINGLE_SESSION_BENCH_MIXED_HOT_WRITE_PCT}")
  fi
  if [[ -n "${SINGLE_SESSION_BENCH_MIXED_HOT_REGION_BYTES}" ]]; then
    bench_cmd+=(--mixed-hot-region-bytes "${SINGLE_SESSION_BENCH_MIXED_HOT_REGION_BYTES}")
  fi

  log "round=${ROUND} single_session_continuous_bench start duration_sec=${TARGET_SEC} timeout_sec=${SINGLE_SESSION_BENCH_TIMEOUT}"
  (
    set -u -o pipefail
    set +e
    cd "${ROOT_DIR}"
    source tachyon.env >/dev/null 2>&1
    export TACHYON_BUILD_DIR="${BUILD_DIR}"
    export LD_PRELOAD="${SHIM_LIB}"
    export TACHYON_SHM_NAME="${single_shm_name}"
    export TACHYON_BP_WAIT_TIMEOUT_MS="${BP_WAIT_TIMEOUT_MS}"
    export TACHYON_SHIM_READ_MISS_TIMEOUT_MS="${SHIM_READ_MISS_TIMEOUT_MS}"
    timeout "${SINGLE_SESSION_BENCH_TIMEOUT}" "${bench_cmd[@]}" &
    bench_child_pid="$!"
    wait "${bench_child_pid}"
  ) > >(python3 -u "${COMPACT_LOG_FILTER_BIN}" --mode bench >"${bench_log}") 2>&1 &
  bench_pid="$!"

  if ! perform_longrun_recovery_during_continuous_benchmark "${bench_pid}" "${worker_log}" "${single_shm_name}"; then
    terminate_pid_and_children "${bench_pid}" 'single_session_continuous_bench' 2
    wait "${bench_pid}" 2>/dev/null || true
    return 1
  fi

  wait "${bench_pid}"
  bench_rc=$?
  if [[ "${bench_rc}" -ne 0 ]]; then
    LAST_RC="${bench_rc}"
    LAST_CLASS="$(classify_failure "${bench_rc}" "${bench_log}")"
    log "round=${ROUND} single_session_continuous_bench rc=${bench_rc} status=failed class=${LAST_CLASS}"
    return "${bench_rc}"
  fi

  result_line="$(grep '^RESULT ' "${bench_log}" 2>/dev/null | tail -n1)"
  if [[ -z "${result_line}" ]]; then
    LAST_RC=1
    LAST_CLASS='CASE_FAIL'
    log "round=${ROUND} single_session_continuous_bench rc=0 status=missing_result_line"
    return 1
  fi

  throughput_mib="$(normalize_float_token "$(extract_result_token "${result_line}" 'throughput_mib_per_s')")"
  elapsed_seconds="$(normalize_float_token "$(extract_result_token "${result_line}" 'elapsed_seconds')")"
  transfer_bytes="$(normalize_uint_token "$(extract_result_token "${result_line}" 'transfer_bytes')")"
  logical_write_bytes="$(normalize_uint_token "$(extract_result_token "${result_line}" 'logical_write_bytes')")"
  write_ops="$(normalize_uint_token "$(extract_result_token "${result_line}" 'write_ops')")"
  read_ops="$(normalize_uint_token "$(extract_result_token "${result_line}" 'read_ops')")"
  seq_read_ops="$(normalize_uint_token "$(extract_result_token "${result_line}" 'seq_read_ops')")"
  rand_read_ops="$(normalize_uint_token "$(extract_result_token "${result_line}" 'rand_read_ops')")"
  hot_write_ops="$(normalize_uint_token "$(extract_result_token "${result_line}" 'hot_write_ops')")"
  cold_write_ops="$(normalize_uint_token "$(extract_result_token "${result_line}" 'cold_write_ops')")"
  write_p95_us="$(normalize_float_token "$(extract_result_token "${result_line}" 'write_p95_us')")"
  write_p99_us="$(normalize_float_token "$(extract_result_token "${result_line}" 'write_p99_us')")"
  read_p95_us="$(normalize_float_token "$(extract_result_token "${result_line}" 'read_p95_us')")"
  read_p99_us="$(normalize_float_token "$(extract_result_token "${result_line}" 'read_p99_us')")"
  fsync_p95_us="$(normalize_float_token "$(extract_result_token "${result_line}" 'fsync_p95_us')")"
  fsync_p99_us="$(normalize_float_token "$(extract_result_token "${result_line}" 'fsync_p99_us')")"
  mixed_read_verify_ok="$(normalize_uint_token "$(extract_result_token "${result_line}" 'mixed_read_verify_ok')")"
  mixed_read_verify_samples="$(normalize_uint_token "$(extract_result_token "${result_line}" 'mixed_read_verify_samples')")"
  mixed_read_verify_mismatches="$(normalize_uint_token "$(extract_result_token "${result_line}" 'mixed_read_verify_mismatches')")"
  mixed_read_verify_sample_stride="$(normalize_uint_token "$(extract_result_token "${result_line}" 'mixed_read_verify_sample_stride')")"
  mixed_read_verify_expected_tag_bytes="$(normalize_uint_token "$(extract_result_token "${result_line}" 'mixed_read_verify_expected_tag_bytes')")"

  if ! is_plain_float_token "${throughput_mib}" || \
     ! is_plain_float_token "${elapsed_seconds}" || \
     ! [[ "${transfer_bytes}" =~ ^[0-9]+$ ]] || \
     ! [[ "${logical_write_bytes}" =~ ^[0-9]+$ ]] || \
     ! [[ "${write_ops}" =~ ^[0-9]+$ ]] || \
     ! [[ "${read_ops}" =~ ^[0-9]+$ ]] || \
     ! [[ "${seq_read_ops}" =~ ^[0-9]+$ ]] || \
     ! [[ "${rand_read_ops}" =~ ^[0-9]+$ ]] || \
     ! [[ "${hot_write_ops}" =~ ^[0-9]+$ ]] || \
     ! [[ "${cold_write_ops}" =~ ^[0-9]+$ ]] || \
     ! [[ "${mixed_read_verify_ok}" =~ ^[0-9]+$ ]] || \
     ! [[ "${mixed_read_verify_samples}" =~ ^[0-9]+$ ]] || \
     ! [[ "${mixed_read_verify_mismatches}" =~ ^[0-9]+$ ]] || \
     ! [[ "${mixed_read_verify_sample_stride}" =~ ^[0-9]+$ ]] || \
     ! [[ "${mixed_read_verify_expected_tag_bytes}" =~ ^[0-9]+$ ]] || \
     ! is_plain_float_token "${write_p95_us}" || \
     ! is_plain_float_token "${write_p99_us}" || \
     ! is_plain_float_token "${read_p95_us}" || \
     ! is_plain_float_token "${read_p99_us}" || \
     ! is_plain_float_token "${fsync_p95_us}" || \
     ! is_plain_float_token "${fsync_p99_us}"; then
    LAST_RC=1
    LAST_CLASS='CASE_FAIL'
    log "round=${ROUND} single_session_continuous_bench rc=0 status=invalid_result_tokens line='${result_line}'"
    return 1
  fi

  read_bytes="$(awk -v total="${transfer_bytes}" -v written="${logical_write_bytes}" 'BEGIN{value = total - written; if (value < 0) value = 0; printf "%.0f", value}')"
  read_mbps="$(awk -v b="${read_bytes}" -v e="${elapsed_seconds}" 'BEGIN{if (e <= 0) { printf "0.000000" } else { printf "%.6f", (b / 1048576.0) / e }}')"
  write_mbps="$(awk -v b="${logical_write_bytes}" -v e="${elapsed_seconds}" 'BEGIN{if (e <= 0) { printf "0.000000" } else { printf "%.6f", (b / 1048576.0) / e }}')"
  read_iops="$(awk -v ops="${read_ops}" -v e="${elapsed_seconds}" 'BEGIN{if (e <= 0) { printf "0.000000" } else { printf "%.6f", ops / e }}')"
  write_iops="$(awk -v ops="${write_ops}" -v e="${elapsed_seconds}" 'BEGIN{if (e <= 0) { printf "0.000000" } else { printf "%.6f", ops / e }}')"

  printf 'bench_v1 source=single_session_continuous_bench workload=%s read_mbps=%s write_mbps=%s read_iops=%s write_iops=%s write_p95_us=%s write_p99_us=%s read_p95_us=%s read_p99_us=%s fsync_p95_us=%s fsync_p99_us=%s throughput_mib_per_s=%s transfer_bytes=%s elapsed_seconds=%s seq_read_ops=%s rand_read_ops=%s hot_write_ops=%s cold_write_ops=%s mixed_read_verify_ok=%s mixed_read_verify_samples=%s mixed_read_verify_mismatches=%s mixed_read_verify_sample_stride=%s mixed_read_verify_expected_tag_bytes=%s\n' \
    "${SINGLE_SESSION_BENCH_WORKLOAD}" "${read_mbps}" "${write_mbps}" "${read_iops}" "${write_iops}" \
    "${write_p95_us}" "${write_p99_us}" "${read_p95_us}" "${read_p99_us}" "${fsync_p95_us}" "${fsync_p99_us}" \
    "${throughput_mib}" "${transfer_bytes}" "${elapsed_seconds}" "${seq_read_ops}" "${rand_read_ops}" "${hot_write_ops}" "${cold_write_ops}" \
    "${mixed_read_verify_ok}" "${mixed_read_verify_samples}" "${mixed_read_verify_mismatches}" "${mixed_read_verify_sample_stride}" "${mixed_read_verify_expected_tag_bytes}" \
    >> "${bench_log}"

  LAST_RC=0
  LAST_CLASS='OK'
  log "round=${ROUND} single_session_continuous_bench source=single_session_continuous_bench count=1 throughput_mib_per_s=${throughput_mib} read_mbps=${read_mbps} write_mbps=${write_mbps} read_iops=${read_iops} write_iops=${write_iops} write_p99_us=${write_p99_us} read_p99_us=${read_p99_us} fsync_p99_us=${fsync_p99_us}"
  return 0
}

run_single_session_soak() {
  local worker_log="${RUN_DIR}/single_session_worker.log"
  local single_case_log single_bench_log rc klass bench_rc bench_klass
  local single_shm_name single_shm_path
  local effective_rc effective_bench_rc
  local worker_pid=''

  if [[ ! -x "${SHIM_LIB}" ]]; then
    log "single_session missing shim library: ${SHIM_LIB}"
    LAST_CLASS='BLOCKED_ENV'
    return 1
  fi
  if [[ "${SINGLE_SESSION_BENCH_ENABLE}" == '1' ]] && [[ ! -x "${BENCH_BIN}" ]]; then
    log "single_session missing benchmark binary: ${BENCH_BIN}"
    LAST_CLASS='BLOCKED_ENV'
    return 1
  fi

  single_shm_name="${H6B2_SINGLE_SESSION_SHM_NAME:-tachyon_h6b2_single_${RUN_ID}}"
  if ! run_single_session_shm_janitor; then
    LAST_CLASS='BLOCKED_ENV'
    LAST_CASE='single_session_shm_janitor'
    LAST_RC=77
    LAST_LOG="${SHM_JANITOR_LOG}"
    WORKER_EXIT_REASON='SHM_JANITOR_FAILED'
    write_fault_injection_status
    write_status 'RUNNING' 'single_session:shm_janitor_failed'
    return 1
  fi
  ACTIVE_SINGLE_SESSION_SHM_NAME="${single_shm_name}"
  SINGLE_SESSION_SHM_CLEANUP_DONE=0
  export TACHYON_SHM_NAME="${single_shm_name}"
  write_pool_timeseries_shm_name "${single_shm_name}"
  single_shm_path="$(single_session_shm_path "${single_shm_name}")"
  rm -f "${single_shm_path}" >/dev/null 2>&1 || true

  log "__H6B2_EXEC_MODEL=single_session_soak"
  log '__H6B2_SINGLE_SESSION_NO_CASE_LOOP=1'
  log "__H6B2_SINGLE_SESSION_SHM_NAME=${single_shm_name}"

  if ! single_session_shm_preflight "${single_shm_name}"; then
    LAST_CLASS='BLOCKED_ENV'
    LAST_CASE='single_session_preflight'
    LAST_RC=77
    LAST_LOG="${TRACE_LOG}"
    WORKER_EXIT_REASON='SHM_PREFLIGHT_FAILED'
    write_fault_injection_status
    write_status 'RUNNING' 'single_session:shm_preflight_failed'
    return 1
  fi

  log "single_session launching worker bin=${WORKER_BIN}"
  export TACHYON_SHM_NAME="${single_shm_name}"
  "${WORKER_BIN}" > >(python3 -u "${COMPACT_LOG_FILTER_BIN}" --mode worker >"${worker_log}") 2>&1 &
  worker_pid="$!"
  WORKER_PID="${worker_pid}"
  WORKER_EXIT_REASON='RUNNING'
  printf '%s\n' "${worker_pid}" > "${WORKER_PID_FILE}"
  write_fault_injection_status

  if ! wait_for_worker_ready_single_session "${worker_pid}" "${worker_log}" 15; then
    LAST_CLASS='BLOCKED_ENV'
    LAST_CASE='single_session_boot'
    LAST_RC=1
    LAST_LOG="${worker_log}"
    WORKER_EXIT_REASON='READY_TIMEOUT_OR_EARLY_EXIT'
    FAULT_INJECTION_REASON='worker_failed_before_fault_gate'
    write_fault_injection_status
    kill -9 "${worker_pid}" >/dev/null 2>&1 || true
    wait "${worker_pid}" 2>/dev/null || true
    return 1
  fi

  WORKER_EXIT_REASON='READY'
  write_fault_injection_status
  write_status 'RUNNING' 'single_session:worker_ready'
  start_pool_timeseries_sidecar
  start_runtime_guard_sidecar
  launch_fault_injector

  if [[ "${LONGRUN_RECOVERY_ENABLE}" == '1' ]]; then
    ROUND=1
    write_status 'RUNNING' "round=${ROUND}:single_session:continuous_bench_start"
    emit_tmp_usage_markers "single_session_continuous_bench"
    if run_single_session_continuous_recovery_benchmark "${single_shm_name}" "${worker_log}"; then
      echo "ROUND=${ROUND} CASE=single_session_continuous_bench ATTEMPT=1 RC=0 CLASS=OK LOG=${RUN_DIR}/round_${ROUND}_single_session_continuous_bench.log" >> "${SUMMARY_LOG}"
      PASS_ROUNDS=1
      FINAL_SUCCESS_ROUND=1
      collect_wait_samples
      collect_round_lock_health
      collect_benchmark_samples
      collect_mechanism_samples
      sync_runtime_guard_state
      if [[ "${RUNTIME_GUARD_TRIGGERED}" == '1' ]]; then
        mark_runtime_guard_blocked_env
        echo "ROUND=${ROUND} CASE=runtime_guard ATTEMPT=1 RC=77 CLASS=BLOCKED_ENV LOG=${RUNTIME_GUARD_TIMESERIES_FILE}" >> "${SUMMARY_LOG}"
        kill -9 "${WORKER_PID}" >/dev/null 2>&1 || true
        wait "${WORKER_PID}" 2>/dev/null || true
        return 1
      fi
      write_status 'RUNNING' "round=${ROUND}:single_session:continuous_bench_done"
      WORKER_EXIT_REASON='NORMAL_COMPLETION'
      write_fault_injection_status
      kill -9 "${WORKER_PID}" >/dev/null 2>&1 || true
      wait "${WORKER_PID}" 2>/dev/null || true
      return 0
    fi

    bench_rc=$?
    sync_runtime_guard_state
    collect_mechanism_samples
    if [[ "${RUNTIME_GUARD_TRIGGERED}" == '1' ]]; then
      mark_runtime_guard_blocked_env
      echo "ROUND=${ROUND} CASE=runtime_guard ATTEMPT=1 RC=77 CLASS=BLOCKED_ENV LOG=${RUNTIME_GUARD_TIMESERIES_FILE}" >> "${SUMMARY_LOG}"
    else
      LAST_RC="${bench_rc}"
      if [[ "${LAST_CLASS}" == 'RUNNING' || -z "${LAST_CLASS}" ]]; then
        LAST_CLASS="$(classify_failure "${bench_rc}" "${RUN_DIR}/round_${ROUND}_single_session_continuous_bench.log")"
      fi
      echo "ROUND=${ROUND} CASE=single_session_continuous_bench ATTEMPT=1 RC=${bench_rc} CLASS=${LAST_CLASS} LOG=${RUN_DIR}/round_${ROUND}_single_session_continuous_bench.log" >> "${SUMMARY_LOG}"
    fi
    FAIL_ROUNDS=1
    CASE_FAILURES=$((CASE_FAILURES + 1))
    write_status 'RUNNING' "round=${ROUND}:single_session:continuous_bench_failed:${LAST_CLASS}"
    kill -9 "${WORKER_PID}" >/dev/null 2>&1 || true
    wait "${WORKER_PID}" 2>/dev/null || true
    return 1
  fi

  while true; do
    local now_epoch elapsed target_reached round_ok
    now_epoch="$(date +%s)"
    elapsed=$((now_epoch - START_EPOCH))
    target_reached=0
    if (( elapsed >= TARGET_SEC )); then
      target_reached=1
    fi

    if (( target_reached == 1 && PASS_ROUNDS > 0 )); then
      FINAL_SUCCESS_ROUND=1
      break
    elif (( target_reached == 1 )); then
      LAST_CASE='single_session_target'
      LAST_LOG="${SUMMARY_LOG}"
      LAST_CLASS='CASE_FAIL'
      LAST_RC=1
      log "target_reached_without_successful_round elapsed_sec=${elapsed} pass_rounds=${PASS_ROUNDS} fail_rounds=${FAIL_ROUNDS}"
      write_status 'RUNNING' 'single_session:target_reached_without_successful_round'
      kill -9 "${worker_pid}" >/dev/null 2>&1 || true
      wait "${worker_pid}" 2>/dev/null || true
      return 1
    fi

    if (( FINAL_SUCCESS_ROUND == 1 )); then
      break
    fi

    sync_fault_injection_state
    sync_runtime_guard_state
    if ! single_session_worker_alive "${worker_pid}"; then
      if [[ "${RUNTIME_GUARD_TRIGGERED}" == '1' ]]; then
        mark_runtime_guard_blocked_env
      else
        LAST_CASE='single_session_worker'
        LAST_LOG="${FAULT_INJECTION_LOG}"
        if [[ "${FAULT_INJECTION_RESULT}" == 'KILLED' ]]; then
          LAST_CLASS='FAULT_INJECTED'
          LAST_RC=137
          WORKER_EXIT_REASON='FAULT_INJECTED_KILL_WORKER'
        else
          LAST_CLASS='WORKER_EXIT'
          LAST_RC=1
          WORKER_EXIT_REASON='WORKER_PID_EXITED_UNEXPECTEDLY'
        fi
      fi
      if [[ "${FAULT_INJECTION_RESULT}" == 'KILLED' && "${RUNTIME_GUARD_TRIGGERED}" != '1' ]]; then
        LAST_CLASS='FAULT_INJECTED'
        LAST_RC=137
        WORKER_EXIT_REASON='FAULT_INJECTED_KILL_WORKER'
      fi
      write_fault_injection_status
      log "single_session worker missing before round start class=${LAST_CLASS} reason=${WORKER_EXIT_REASON}"
      write_status 'RUNNING' "single_session:worker_missing:${WORKER_EXIT_REASON}"
      if [[ "${LAST_CLASS}" == 'FAULT_INJECTED' ]]; then
        allow_watchdog_fault_capture
      fi
      return 1
    fi

    ROUND=$((ROUND + 1))
    round_ok=1
    LAST_CASE='single_session_health'
    LAST_CLASS='RUNNING'
    LAST_RC='NA'
    single_case_log="${RUN_DIR}/round_${ROUND}_single_session_health.log"
    LAST_LOG="${single_case_log}"

    log "round=${ROUND} model=single_session_soak start elapsed_sec=${elapsed}"
    write_status 'RUNNING' "round=${ROUND}:single_session:start"
    emit_tmp_usage_markers "single_session_round_${ROUND}"

    timeout "${SINGLE_SESSION_CASE_TIMEOUT}" bash -lc "set -u -o pipefail; set +e; cd '${ROOT_DIR}'; source tachyon.env >/dev/null 2>&1; export TACHYON_SHM_NAME='${single_shm_name}'; export TACHYON_LOCK_OBS_ENABLE=1; '${RECOVER_BIN}' stats" \
      >"${single_case_log}" 2>&1
    rc=$?

    effective_rc="${rc}"
    LAST_RC="${effective_rc}"
    if [[ "${rc}" -ne 0 ]]; then
      round_ok=0
      sync_fault_injection_state
      sync_runtime_guard_state
      if [[ "${RUNTIME_GUARD_TRIGGERED}" == '1' ]]; then
        mark_runtime_guard_blocked_env
        klass='BLOCKED_ENV'
        effective_rc=77
      elif [[ "${FAULT_INJECTION_RESULT}" == 'KILLED' ]]; then
        klass='FAULT_INJECTED'
        WORKER_EXIT_REASON='FAULT_INJECTED_KILL_WORKER'
      else
        klass="$(classify_failure "${rc}" "${single_case_log}")"
      fi
      LAST_RC="${effective_rc}"
      LAST_CLASS="${klass}"
      CASE_FAILURES=$((CASE_FAILURES + 1))
      echo "ROUND=${ROUND} CASE=single_session_health ATTEMPT=1 RC=${effective_rc} CLASS=${klass} LOG=${single_case_log}" >> "${SUMMARY_LOG}"
      if [[ "${effective_rc}" -eq 77 && "${RUNTIME_GUARD_TRIGGERED}" != '1' ]]; then
        RC77_HIT_COUNT=$((RC77_HIT_COUNT + 1))
      fi
      if [[ "${klass}" == 'BLOCKED_ENV' ]] && detect_enospc "${single_case_log}"; then
        log "__ENOSPC_CLASSIFIED_AS_BLOCKED_ENV case=single_session_health round=${ROUND}"
      fi
      log "round=${ROUND} model=single_session_soak case failed rc=${effective_rc} class=${klass}"
    else
      LAST_CLASS='OK'
      echo "ROUND=${ROUND} CASE=single_session_health ATTEMPT=1 RC=0 CLASS=OK LOG=${single_case_log}" >> "${SUMMARY_LOG}"

      if [[ "${SINGLE_SESSION_BENCH_ENABLE}" == '1' ]]; then
        single_bench_log="${RUN_DIR}/round_${ROUND}_single_session_bench.log"
        if run_single_session_benchmark "${single_shm_name}" "${single_bench_log}"; then
          echo "ROUND=${ROUND} CASE=single_session_bench ATTEMPT=1 RC=0 CLASS=OK LOG=${single_bench_log}" >> "${SUMMARY_LOG}"
        else
          bench_rc=$?
          effective_bench_rc="${bench_rc}"
          sync_runtime_guard_state
          if [[ "${RUNTIME_GUARD_TRIGGERED}" == '1' ]]; then
            mark_runtime_guard_blocked_env
            bench_klass='BLOCKED_ENV'
            effective_bench_rc=77
          else
            bench_klass="$(classify_failure "${bench_rc}" "${single_bench_log}")"
          fi
          LAST_CASE='single_session_bench'
          LAST_LOG="${single_bench_log}"
          if [[ "${RUNTIME_GUARD_TRIGGERED}" == '1' ]]; then
            LAST_CASE='runtime_guard'
            LAST_LOG="${RUNTIME_GUARD_TIMESERIES_FILE}"
          fi
          LAST_RC="${effective_bench_rc}"
          LAST_CLASS="${bench_klass}"
          CASE_FAILURES=$((CASE_FAILURES + 1))
          round_ok=0
          echo "ROUND=${ROUND} CASE=single_session_bench ATTEMPT=1 RC=${effective_bench_rc} CLASS=${bench_klass} LOG=${single_bench_log}" >> "${SUMMARY_LOG}"
          if [[ "${effective_bench_rc}" -eq 77 && "${RUNTIME_GUARD_TRIGGERED}" != '1' ]]; then
            RC77_HIT_COUNT=$((RC77_HIT_COUNT + 1))
          fi
          log "round=${ROUND} model=single_session_soak bench failed rc=${effective_bench_rc} class=${bench_klass}"
        fi
      fi
    fi

    collect_wait_samples
    collect_round_lock_health
    collect_benchmark_samples
    collect_mechanism_samples
    sync_runtime_guard_state
    if [[ "${RUNTIME_GUARD_TRIGGERED}" == '1' ]]; then
      round_ok=0
      mark_runtime_guard_blocked_env
      if [[ "${RUNTIME_GUARD_FAILFAST_RECORDED}" != '1' ]]; then
        echo "ROUND=${ROUND} CASE=runtime_guard ATTEMPT=1 RC=77 CLASS=BLOCKED_ENV LOG=${RUNTIME_GUARD_TIMESERIES_FILE}" >> "${SUMMARY_LOG}"
        RUNTIME_GUARD_FAILFAST_RECORDED=1
      fi
      log "round=${ROUND} model=single_session_soak gate=fail reason=runtime_guard_blocked_env detail=${RUNTIME_GUARD_REASON}"
    fi
    if (( ROUND_FILE_CLOSE_PRECHECK_FAIL_COUNT > 0 )) && [[ "${LAST_CLASS}" != 'BLOCKED_ENV' ]]; then
      round_ok=0
      LAST_CLASS='LOCK_TIMEOUT'
      log "round=${ROUND} model=single_session_soak gate=fail reason=file_close_precheck_unresolved_timeout_or_fail count=${ROUND_FILE_CLOSE_PRECHECK_FAIL_COUNT}"
    fi

    if (( round_ok == 1 )); then
      PASS_ROUNDS=$((PASS_ROUNDS + 1))
      log "round=${ROUND} model=single_session_soak result=PASS"
      now_epoch="$(date +%s)"
      elapsed=$((now_epoch - START_EPOCH))
      worker_pid="${WORKER_PID}"
      now_epoch="$(date +%s)"
      elapsed=$((now_epoch - START_EPOCH))
      if (( elapsed >= TARGET_SEC )); then
        FINAL_SUCCESS_ROUND=1
      fi
    else
      FAIL_ROUNDS=$((FAIL_ROUNDS + 1))
      log "round=${ROUND} model=single_session_soak result=FAIL"
      if [[ "${LAST_CLASS}" == 'BLOCKED_ENV' ]]; then
        write_status 'RUNNING' "round=${ROUND}:single_session:blocked_env"
        if [[ "${WORKER_EXIT_REASON}" == 'READY' || "${WORKER_EXIT_REASON}" == 'RUNNING' || "${WORKER_EXIT_REASON}" == 'OK' ]]; then
          WORKER_EXIT_REASON='BLOCKED_ENV'
        fi
        write_fault_injection_status
        kill -9 "${worker_pid}" >/dev/null 2>&1 || true
        wait "${worker_pid}" 2>/dev/null || true
        return 1
      fi
      if [[ "${LAST_CLASS}" == 'FAULT_INJECTED' ]]; then
        write_status 'RUNNING' "round=${ROUND}:single_session:fault_injected"
        write_fault_injection_status
        allow_watchdog_fault_capture
        kill -9 "${worker_pid}" >/dev/null 2>&1 || true
        wait "${worker_pid}" 2>/dev/null || true
        return 1
      fi
    fi

    write_status 'RUNNING' "round=${ROUND}:single_session:done:ok=${round_ok}"
    if (( FINAL_SUCCESS_ROUND == 1 )); then
      break
    fi
    sleep "${SINGLE_SESSION_LOOP_INTERVAL_SEC}"
  done

  WORKER_EXIT_REASON='NORMAL_COMPLETION'
  write_fault_injection_status
  kill -9 "${worker_pid}" >/dev/null 2>&1 || true
  wait "${worker_pid}" 2>/dev/null || true
  return 0
}

finalize_and_exit() {
  local recommendation="$1"
  local end_epoch end_utc duration wait_count bench_count
  local wait_p50 wait_p95 wait_p99 wait_p999 lock_timeout_rate_ppm
  local bench_read_mbps bench_write_mbps bench_read_iops bench_write_iops
  local bench_seq_read_ops_total bench_rand_read_ops_total bench_hot_write_ops_total bench_cold_write_ops_total
  local bench_accepted_payload_bytes
  local bench_mixed_split_summary bench_mixed_read_verify_ok_total bench_mixed_read_verify_samples_total
  local bench_mixed_read_verify_mismatches_total bench_mixed_read_verify_sample_stride_max
  local bench_mixed_read_verify_expected_tag_bytes_max bench_correctness_summary bench_correctness_status
  local mechanism_dirty_pinned_summary mechanism_queue_backpressure_summary mechanism_consistency_summary runtime_guard_summary
  local wait_source bench_source base_recommendation effective_recommendation
  local nonzero_gate_hit nonzero_gate_enforced evidence_missing_hit evidence_missing_items evidence_status
  local lock_wait_zero_sample_hit bench_zero_sample_hit
  local tail_latency_count tail_latency_source tail_latency_nonzero_gate_hit tail_latency_zero_sample_hit tail_latency_drift_summary
  local pressure_evidence_override pressure_evidence_override_reason pressure_only_missing_items
  local pressure_gate_throttled_count pressure_enter_total pressure_exit_total pressure_wait_wakeup_total pressure_wait_timeout_total
  local pressure_queue_pending_max pressure_queue_inflight_max pressure_gate_state pressure_throttled_seen pressure_signal_seen pressure_bounded_terminal
  local pressure_before_summary pressure_after_summary pressure_fault_elapsed_sec pressure_after_start_sec pressure_before_start_sec pressure_before_end_sec pressure_after_end_sec
  local real_time_throughput_count recovery_timeline_count recovery_events_count worker_pid_switched
  local post_recovery_throughput_sample_count
  local longrun_recovery_missing_items longrun_recovery_contract_hit

  if (( FINALIZE_DONE == 1 )); then
    return 0
  fi
  FINALIZE_DONE=1

  sync_fault_injection_state
  stop_runtime_guard_sidecar
  sync_runtime_guard_state
  if (( POOL_TIMESERIES_ACTIVE == 1 )); then
    append_pool_timeseries_sample
    stop_pool_timeseries_sidecar
  fi
  sync_runtime_guard_state
  record_pool_timeseries_summary
  record_mechanism_timeseries_summary
  end_epoch="$(date +%s)"
  end_utc="$(date -u '+%Y-%m-%dT%H:%M:%SZ')"
  duration=$((end_epoch - START_EPOCH))
  wait_count="$(wc -l < "${WAIT_SAMPLES_FILE}" | tr -d ' ')"
  bench_count="$(wc -l < "${BENCH_SAMPLES_FILE}" | tr -d ' ')"
  real_time_throughput_count="$(awk -F ',' 'NR > 1 { count++ } END { print count + 0 }' "${REAL_TIME_THROUGHPUT_FILE}" 2>/dev/null)"
  recovery_timeline_count="$(awk -F ',' 'NR > 1 { count++ } END { print count + 0 }' "${FAULT_RECOVERY_TIMELINE_FILE}" 2>/dev/null)"
  recovery_events_count="$(wc -l < "${FAULT_RECOVERY_EVENTS_FILE}" 2>/dev/null | tr -d ' ')"
  tail_latency_count="$(awk -F ',' 'NR > 1 { count++ } END { print count + 0 }' "${TAIL_LATENCY_TIMESERIES_FILE}" 2>/dev/null)"
  wait_p50="$(percentile_from_wait_samples 50 "${WAIT_SAMPLES_FILE}")"
  wait_p95="$(percentile_from_wait_samples 95 "${WAIT_SAMPLES_FILE}")"
  wait_p99="$(percentile_from_wait_samples 99 "${WAIT_SAMPLES_FILE}")"
  wait_p999="$(percentile_from_wait_samples 99.9 "${WAIT_SAMPLES_FILE}")"
  bench_read_mbps="$(mean_from_bench_samples "${BENCH_SAMPLES_FILE}" 1)"
  bench_write_mbps="$(mean_from_bench_samples "${BENCH_SAMPLES_FILE}" 2)"
  bench_read_iops="$(mean_from_bench_samples "${BENCH_SAMPLES_FILE}" 3)"
  bench_write_iops="$(mean_from_bench_samples "${BENCH_SAMPLES_FILE}" 4)"
  bench_seq_read_ops_total="$(sum_from_bench_samples "${BENCH_SAMPLES_FILE}" 11)"
  bench_rand_read_ops_total="$(sum_from_bench_samples "${BENCH_SAMPLES_FILE}" 12)"
  bench_hot_write_ops_total="$(sum_from_bench_samples "${BENCH_SAMPLES_FILE}" 13)"
  bench_cold_write_ops_total="$(sum_from_bench_samples "${BENCH_SAMPLES_FILE}" 14)"
  bench_mixed_read_verify_ok_total="$(sum_from_bench_samples "${BENCH_SAMPLES_FILE}" 15)"
  bench_mixed_read_verify_samples_total="$(sum_from_bench_samples "${BENCH_SAMPLES_FILE}" 16)"
  bench_mixed_read_verify_mismatches_total="$(sum_from_bench_samples "${BENCH_SAMPLES_FILE}" 17)"
  bench_mixed_read_verify_sample_stride_max="$(max_from_bench_samples "${BENCH_SAMPLES_FILE}" 18)"
  bench_mixed_read_verify_expected_tag_bytes_max="$(max_from_bench_samples "${BENCH_SAMPLES_FILE}" 19)"
  bench_accepted_payload_bytes="$(sum_from_bench_samples "${BENCH_SAMPLES_FILE}" 20)"
  ACCEPTED_PAYLOAD_BYTES="${bench_accepted_payload_bytes}"
  record_durable_store_evidence
  bench_mixed_split_summary="seq_read_ops_total=${bench_seq_read_ops_total};rand_read_ops_total=${bench_rand_read_ops_total};hot_write_ops_total=${bench_hot_write_ops_total};cold_write_ops_total=${bench_cold_write_ops_total}"
  bench_correctness_status='insufficient_evidence'
  if (( bench_mixed_read_verify_mismatches_total > 0 )); then
    bench_correctness_status='mismatch'
  elif (( bench_mixed_read_verify_samples_total > 0 )); then
    bench_correctness_status='ok'
  fi
  bench_correctness_summary="status=${bench_correctness_status};read_verify_ok_total=${bench_mixed_read_verify_ok_total};read_verify_samples_total=${bench_mixed_read_verify_samples_total};read_verify_mismatches_total=${bench_mixed_read_verify_mismatches_total};sample_stride_max=${bench_mixed_read_verify_sample_stride_max};expected_tag_bytes_max=${bench_mixed_read_verify_expected_tag_bytes_max}"
  mechanism_dirty_pinned_summary="pool_max_dirty_pages=${POOL_TIMESERIES_MAX_DIRTY_PAGES};pool_max_pinned_pages=${POOL_TIMESERIES_MAX_PINNED_PAGES};mechanism_file_pending_remote_commit_pages_max=${MECHANISM_TIMESERIES_MAX_FILE_PENDING_REMOTE_COMMIT_PAGES};mechanism_file_pinned_pages_max=${MECHANISM_TIMESERIES_MAX_FILE_PINNED_PAGES}"
  mechanism_queue_backpressure_summary="queue_depth_samples_max=${MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_SAMPLES};queue_depth_sum_max=${MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_SUM};queue_depth_peak_max=${MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_PEAK};queue_pending_max=${MECHANISM_TIMESERIES_MAX_MPU_QUEUE_PENDING};queue_inflight_max=${MECHANISM_TIMESERIES_MAX_MPU_QUEUE_INFLIGHT};queue_pending_peak_max=${MECHANISM_TIMESERIES_MAX_MPU_QUEUE_PENDING_PEAK};queue_inflight_peak_max=${MECHANISM_TIMESERIES_MAX_MPU_QUEUE_INFLIGHT_PEAK};read_miss_pool_pending_max=${MECHANISM_TIMESERIES_MAX_READ_MISS_POOL_PENDING};read_miss_pool_inflight_max=${MECHANISM_TIMESERIES_MAX_READ_MISS_POOL_INFLIGHT};read_miss_pool_pending_peak_max=${MECHANISM_TIMESERIES_MAX_READ_MISS_POOL_PENDING_PEAK};read_miss_pool_inflight_peak_max=${MECHANISM_TIMESERIES_MAX_READ_MISS_POOL_INFLIGHT_PEAK};queue_depth_nonzero_samples_max=${MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_NONZERO_SAMPLES};queue_depth_ge_2_samples_max=${MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_GE_2_SAMPLES};queue_depth_ge_4_samples_max=${MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_GE_4_SAMPLES};backpressure_notify_open_total_max=${MECHANISM_TIMESERIES_MAX_BACKPRESSURE_NOTIFY_OPEN_TOTAL};backpressure_enter_throttled_total_max=${MECHANISM_TIMESERIES_MAX_BACKPRESSURE_ENTER_THROTTLED_TOTAL};backpressure_exit_throttled_total_max=${MECHANISM_TIMESERIES_MAX_BACKPRESSURE_EXIT_THROTTLED_TOTAL};backpressure_wait_wakeup_total_max=${MECHANISM_TIMESERIES_MAX_BACKPRESSURE_WAIT_WAKEUP_TOTAL};backpressure_wait_timeout_total_max=${MECHANISM_TIMESERIES_MAX_BACKPRESSURE_WAIT_TIMEOUT_TOTAL};upload_part_requests_max=${MECHANISM_TIMESERIES_MAX_UPLOAD_PART_REQUESTS};write_amplification_max=${MECHANISM_TIMESERIES_MAX_WRITE_AMPLIFICATION};dirty_write_amplification_max=${MECHANISM_TIMESERIES_MAX_DIRTY_WRITE_AMPLIFICATION};emergency_finalize_total_max=${MECHANISM_TIMESERIES_MAX_EMERGENCY_FINALIZE_TOTAL};dispatcher_fsync_wait_pending_ms_max=${MECHANISM_TIMESERIES_MAX_DISPATCHER_FSYNC_WAIT_PENDING_MS};dispatcher_fsync_total_ms_max=${MECHANISM_TIMESERIES_MAX_DISPATCHER_FSYNC_TOTAL_MS};dispatcher_file_close_wait_pending_ms_max=${MECHANISM_TIMESERIES_MAX_DISPATCHER_FILE_CLOSE_WAIT_PENDING_MS};dispatcher_file_close_total_ms_max=${MECHANISM_TIMESERIES_MAX_DISPATCHER_FILE_CLOSE_TOTAL_MS};dispatcher_eviction_pressure_ms_max=${MECHANISM_TIMESERIES_MAX_DISPATCHER_EVICTION_PRESSURE_MS};last_gate_state=${MECHANISM_TIMESERIES_LAST_GATE_STATE}"
  mechanism_consistency_summary="$(build_mechanism_consistency_summary)"
  runtime_guard_summary="$(runtime_guard_summary_value)"
  lock_timeout_rate_ppm=0
  if (( LOCK_OBS_COUNT > 0 )); then
    lock_timeout_rate_ppm=$(( LOCK_TIMEOUT_COUNT * 1000000 / LOCK_OBS_COUNT ))
  fi
  wait_source="${LAST_WAIT_SAMPLE_SOURCE:-none}"
  bench_source="${LAST_BENCH_SAMPLE_SOURCE:-none}"
  tail_latency_source="${LAST_TAIL_LATENCY_SAMPLE_SOURCE:-none}"
  tail_latency_drift_summary="$(compute_tail_latency_drift_summary "${TAIL_LATENCY_TIMESERIES_FILE}")"
  nonzero_gate_enforced=1
  nonzero_gate_hit=0
  evidence_missing_hit=0
  evidence_missing_items='NONE'
  evidence_status='COMPLETE'
  lock_wait_zero_sample_hit=0
  bench_zero_sample_hit=0
  tail_latency_nonzero_gate_hit=0
  tail_latency_zero_sample_hit=0
  if (( wait_count == 0 )); then
    lock_wait_zero_sample_hit=1
    evidence_missing_items='lock_wait'
  fi
  if (( bench_count == 0 )); then
    bench_zero_sample_hit=1
    if [[ "${evidence_missing_items}" == 'NONE' ]]; then
      evidence_missing_items='bench'
    else
      evidence_missing_items="${evidence_missing_items},bench"
    fi
  fi
  if (( MECHANISM_TIMESERIES_SAMPLE_COUNT == 0 )); then
    if [[ "${evidence_missing_items}" == 'NONE' ]]; then
      evidence_missing_items='mechanism'
    else
      evidence_missing_items="${evidence_missing_items},mechanism"
    fi
  fi
  if (( tail_latency_count == 0 )); then
    tail_latency_nonzero_gate_hit=1
    tail_latency_zero_sample_hit=1
    if [[ "${evidence_missing_items}" == 'NONE' ]]; then
      evidence_missing_items='tail_latency'
    else
      evidence_missing_items="${evidence_missing_items},tail_latency"
    fi
  fi
  if [[ "${evidence_missing_items}" != 'NONE' ]]; then
    nonzero_gate_hit=1
    evidence_missing_hit=1
    evidence_status='MISSING'
  fi

  pressure_evidence_override=0
  pressure_evidence_override_reason='none'
  pressure_only_missing_items=0
  case "${evidence_missing_items}" in
    bench|tail_latency|bench,tail_latency|tail_latency,bench)
      pressure_only_missing_items=1
      ;;
  esac
  pressure_gate_throttled_count=${POOL_TIMESERIES_GATE_THROTTLED_COUNT:-0}
  pressure_enter_total=${MECHANISM_TIMESERIES_MAX_BACKPRESSURE_ENTER_THROTTLED_TOTAL:-0}
  pressure_exit_total=${MECHANISM_TIMESERIES_MAX_BACKPRESSURE_EXIT_THROTTLED_TOTAL:-0}
  pressure_wait_wakeup_total=${MECHANISM_TIMESERIES_MAX_BACKPRESSURE_WAIT_WAKEUP_TOTAL:-0}
  pressure_wait_timeout_total=${MECHANISM_TIMESERIES_MAX_BACKPRESSURE_WAIT_TIMEOUT_TOTAL:-0}
  pressure_queue_pending_max=${MECHANISM_TIMESERIES_MAX_MPU_QUEUE_PENDING:-0}
  pressure_queue_inflight_max=${MECHANISM_TIMESERIES_MAX_MPU_QUEUE_INFLIGHT:-0}
  pressure_gate_state="${MECHANISM_TIMESERIES_LAST_GATE_STATE:-NA}"
  pressure_throttled_seen=0
  pressure_signal_seen=0
  pressure_bounded_terminal=0
  if (( pressure_gate_throttled_count > 0 || pressure_enter_total > 0 )); then
    pressure_throttled_seen=1
  fi
  if (( pressure_queue_pending_max > 0 || pressure_queue_inflight_max > 0 || pressure_wait_wakeup_total > 0 || pressure_wait_timeout_total > 0 )); then
    pressure_signal_seen=1
  fi
  if (( pressure_wait_timeout_total > 0 )); then
    if [[ -n "${LAST_CLASS}" || -n "${LAST_EVENT}" || -n "${LAST_CASE}" ]]; then
      pressure_bounded_terminal=1
    fi
  elif (( pressure_throttled_seen == 1 && pressure_exit_total > 0 )) && [[ "${pressure_gate_state}" == 'OPEN' ]]; then
    pressure_bounded_terminal=1
  elif (( pressure_throttled_seen == 1 && pressure_exit_total == 0 )) && [[ "${pressure_gate_state}" == 'THROTTLED' ]] && [[ -n "${LAST_LOG}" ]] && detect_pressure_terminal_authority_event "${LAST_LOG}"; then
    pressure_bounded_terminal=1
  fi

  if (( evidence_missing_hit == 1 && pressure_only_missing_items == 1 )); then
    if [[ "${LONGRUN_RECOVERY_ENABLE}" != '1' ]] && \
       (( MECHANISM_TIMESERIES_SAMPLE_COUNT > 0 && pressure_throttled_seen == 1 && pressure_signal_seen == 1 && pressure_bounded_terminal == 1 )); then
      if ! (( pressure_gate_throttled_count > 0 && pressure_enter_total == 0 )); then
        if ! (( pressure_enter_total > 0 && pressure_gate_throttled_count == 0 )); then
          pressure_evidence_override=1
          pressure_evidence_override_reason='pressure_authority_signals_sufficient'
          evidence_missing_hit=0
          nonzero_gate_hit=0
          evidence_status='COMPLETE'
          evidence_missing_items='NONE'
        fi
      fi
    fi
  fi

  pressure_fault_elapsed_sec="${LONGRUN_RECOVERY_FIRST_TRIGGER_ELAPSED_SEC}"
  if (( pressure_fault_elapsed_sec <= 0 )); then
    pressure_fault_elapsed_sec="${FAULT_INJECT_AT_SEC}"
  fi
  pressure_before_start_sec=$((pressure_fault_elapsed_sec - PRESSURE_EVIDENCE_WINDOW_SEC))
  if (( pressure_before_start_sec < 0 )); then
    pressure_before_start_sec=0
  fi
  pressure_before_end_sec="${pressure_fault_elapsed_sec}"
  pressure_after_start_sec="${pressure_fault_elapsed_sec}"
  if (( LONGRUN_RECOVERY_LAST_RECOVERY_DONE_ELAPSED_SEC > 0 )); then
    pressure_after_start_sec="${LONGRUN_RECOVERY_LAST_RECOVERY_DONE_ELAPSED_SEC}"
  elif (( LONGRUN_RECOVERY_DURATION_SEC > 0 )); then
    pressure_after_start_sec=$((pressure_fault_elapsed_sec + LONGRUN_RECOVERY_DURATION_SEC))
  fi
  pressure_after_end_sec=$((pressure_after_start_sec + PRESSURE_EVIDENCE_WINDOW_SEC))
  pressure_before_summary="$(pressure_window_signal_summary "${pressure_before_start_sec}" "${pressure_before_end_sec}")"
  pressure_after_summary="$(pressure_window_signal_summary "${pressure_after_start_sec}" "${pressure_after_end_sec}")"
  post_recovery_throughput_sample_count="$(awk -F ',' -v start="${pressure_after_start_sec}" '
    NR > 1 {
      bucket_mid = $4 + 0;
      throughput = $8 + 0;
      if (bucket_mid >= start && throughput > 0) {
        count++;
      }
    }
    END {
      print count + 0;
    }
  ' "${REAL_TIME_THROUGHPUT_FILE}" 2>/dev/null)"
  if [[ -z "${post_recovery_throughput_sample_count}" ]] || ! [[ "${post_recovery_throughput_sample_count}" =~ ^[0-9]+$ ]]; then
    post_recovery_throughput_sample_count=0
  fi
  LONGRUN_RECOVERY_POST_RECOVERY_THROUGHPUT_SAMPLE_COUNT="${post_recovery_throughput_sample_count}"
  PRESSURE_EVIDENCE_BEFORE_FAULT_OK="$(printf '%s\n' "${pressure_before_summary}" | sed -n 's/^ok=\([01]\).*/\1/p')"
  PRESSURE_EVIDENCE_AFTER_RECOVERY_OK="$(printf '%s\n' "${pressure_after_summary}" | sed -n 's/^ok=\([01]\).*/\1/p')"
  if [[ -z "${PRESSURE_EVIDENCE_BEFORE_FAULT_OK}" ]]; then
    PRESSURE_EVIDENCE_BEFORE_FAULT_OK=0
  fi
  if [[ -z "${PRESSURE_EVIDENCE_AFTER_RECOVERY_OK}" ]]; then
    PRESSURE_EVIDENCE_AFTER_RECOVERY_OK=0
  fi
  PRESSURE_EVIDENCE_SUMMARY="before:${pressure_before_summary}|after:${pressure_after_summary}"

  worker_pid_switched=0
  if (( LONGRUN_RECOVERY_WORKER_PID_SWITCHED_COUNT > 0 )); then
    worker_pid_switched=1
  elif (( FAULT_INJECT_COUNT == 1 )) && [[ "${LONGRUN_RECOVERY_WORKER_PID_BEFORE}" != 'NA' && "${LONGRUN_RECOVERY_WORKER_PID_AFTER}" != 'NA' && "${LONGRUN_RECOVERY_WORKER_PID_BEFORE}" != "${LONGRUN_RECOVERY_WORKER_PID_AFTER}" ]]; then
    worker_pid_switched=1
  fi
  longrun_recovery_missing_items='NONE'
  if [[ "${LONGRUN_RECOVERY_ENABLE}" == '1' ]]; then
    if (( LONGRUN_RECOVERY_TRIGGERED_COUNT < FAULT_INJECT_COUNT )); then
      longrun_recovery_missing_items='fault_injection'
    fi
    if (( LONGRUN_RECOVERY_COMPLETED_COUNT < FAULT_INJECT_COUNT )); then
      if [[ "${longrun_recovery_missing_items}" == 'NONE' ]]; then
        longrun_recovery_missing_items='recovery_complete'
      else
        longrun_recovery_missing_items="${longrun_recovery_missing_items},recovery_complete"
      fi
    fi
    if (( LONGRUN_RECOVERY_RECOVER_OK_COUNT < FAULT_INJECT_COUNT )); then
      if [[ "${longrun_recovery_missing_items}" == 'NONE' ]]; then
        longrun_recovery_missing_items='recover_orphans'
      else
        longrun_recovery_missing_items="${longrun_recovery_missing_items},recover_orphans"
      fi
    fi
    if (( LONGRUN_RECOVERY_WORKER_READY_COUNT < FAULT_INJECT_COUNT )); then
      if [[ "${longrun_recovery_missing_items}" == 'NONE' ]]; then
        longrun_recovery_missing_items='worker_ready_after_recovery'
      else
        longrun_recovery_missing_items="${longrun_recovery_missing_items},worker_ready_after_recovery"
      fi
    fi
    if (( LONGRUN_RECOVERY_WORKER_PID_SWITCHED_COUNT < FAULT_INJECT_COUNT )); then
      if [[ "${longrun_recovery_missing_items}" == 'NONE' ]]; then
        longrun_recovery_missing_items='worker_pid_switch'
      else
        longrun_recovery_missing_items="${longrun_recovery_missing_items},worker_pid_switch"
      fi
    fi
    if (( LONGRUN_RECOVERY_POST_RECOVERY_THROUGHPUT_SAMPLE_COUNT <= 0 )); then
      if [[ "${longrun_recovery_missing_items}" == 'NONE' ]]; then
        longrun_recovery_missing_items='post_recovery_throughput'
      else
        longrun_recovery_missing_items="${longrun_recovery_missing_items},post_recovery_throughput"
      fi
    fi
    if (( real_time_throughput_count <= 0 )); then
      if [[ "${longrun_recovery_missing_items}" == 'NONE' ]]; then
        longrun_recovery_missing_items='real_time_throughput'
      else
        longrun_recovery_missing_items="${longrun_recovery_missing_items},real_time_throughput"
      fi
    fi
    if (( recovery_timeline_count <= 0 )); then
      if [[ "${longrun_recovery_missing_items}" == 'NONE' ]]; then
        longrun_recovery_missing_items='fault_recovery_timeline'
      else
        longrun_recovery_missing_items="${longrun_recovery_missing_items},fault_recovery_timeline"
      fi
    fi
    if (( recovery_events_count <= 0 )); then
      if [[ "${longrun_recovery_missing_items}" == 'NONE' ]]; then
        longrun_recovery_missing_items='fault_recovery_events'
      else
        longrun_recovery_missing_items="${longrun_recovery_missing_items},fault_recovery_events"
      fi
    fi
    if (( POOL_TIMESERIES_SAMPLE_COUNT <= 0 )); then
      if [[ "${longrun_recovery_missing_items}" == 'NONE' ]]; then
        longrun_recovery_missing_items='pool_timeseries'
      else
        longrun_recovery_missing_items="${longrun_recovery_missing_items},pool_timeseries"
      fi
    fi
    if (( MECHANISM_TIMESERIES_SAMPLE_COUNT <= 0 )); then
      if [[ "${longrun_recovery_missing_items}" == 'NONE' ]]; then
        longrun_recovery_missing_items='mechanism_timeseries'
      else
        longrun_recovery_missing_items="${longrun_recovery_missing_items},mechanism_timeseries"
      fi
    fi
    if (( PRESSURE_EVIDENCE_BEFORE_FAULT_OK != 1 )); then
      if [[ "${longrun_recovery_missing_items}" == 'NONE' ]]; then
        longrun_recovery_missing_items='pressure_before_fault'
      else
        longrun_recovery_missing_items="${longrun_recovery_missing_items},pressure_before_fault"
      fi
    fi
    if (( PRESSURE_EVIDENCE_AFTER_RECOVERY_OK != 1 )); then
      if [[ "${longrun_recovery_missing_items}" == 'NONE' ]]; then
        longrun_recovery_missing_items='pressure_after_recovery'
      else
        longrun_recovery_missing_items="${longrun_recovery_missing_items},pressure_after_recovery"
      fi
    fi
  fi
  LONGRUN_RECOVERY_EVIDENCE_MISSING_ITEMS="${longrun_recovery_missing_items}"
  longrun_recovery_contract_hit=0
  if [[ "${LONGRUN_RECOVERY_ENABLE}" == '1' && "${LONGRUN_RECOVERY_EVIDENCE_MISSING_ITEMS}" != 'NONE' ]]; then
    longrun_recovery_contract_hit=1
  fi
  SINGLE_RUN_RECOVERY_EVIDENCE_OK=0
  if [[ "${LONGRUN_RECOVERY_ENABLE}" == '1' ]] && \
     (( LONGRUN_RECOVERY_TRIGGERED_COUNT == FAULT_INJECT_COUNT && LONGRUN_RECOVERY_COMPLETED_COUNT == FAULT_INJECT_COUNT && LONGRUN_RECOVERY_RECOVER_OK_COUNT == FAULT_INJECT_COUNT && LONGRUN_RECOVERY_WORKER_READY_COUNT == FAULT_INJECT_COUNT )) && \
     (( LONGRUN_RECOVERY_WORKER_PID_SWITCHED_COUNT == FAULT_INJECT_COUNT && LONGRUN_RECOVERY_POST_RECOVERY_THROUGHPUT_SAMPLE_COUNT > 0 && real_time_throughput_count > 0 && recovery_timeline_count > 0 && recovery_events_count > 0 )) && \
     (( POOL_TIMESERIES_SAMPLE_COUNT > 0 && MECHANISM_TIMESERIES_SAMPLE_COUNT > 0 && PRESSURE_EVIDENCE_BEFORE_FAULT_OK == 1 && PRESSURE_EVIDENCE_AFTER_RECOVERY_OK == 1 )); then
    SINGLE_RUN_RECOVERY_EVIDENCE_OK=1
  fi

  base_recommendation="${recommendation}"
  effective_recommendation="${recommendation}"
  if (( evidence_missing_hit == 1 )) && [[ "${effective_recommendation}" != 'BLOCKED_ENV' && "${effective_recommendation}" != 'ABORTED' && "${effective_recommendation}" != 'BLOCKED_BUILD' ]]; then
    effective_recommendation='INSUFFICIENT_EVIDENCE'
  fi
  if (( longrun_recovery_contract_hit == 1 )) && [[ "${effective_recommendation}" != 'BLOCKED_ENV' && "${effective_recommendation}" != 'ABORTED' && "${effective_recommendation}" != 'BLOCKED_BUILD' ]]; then
    effective_recommendation='KEEP_BLOCKED'
  fi
  FINAL_RECOMMENDATION="${effective_recommendation}"

  cat > "${DECISION_FILE}" <<EOF_DECISION
H6B2_RUN_ID=${RUN_ID}
H6B2_EXEC_MODEL=${EXEC_MODEL}
H6B2_RUN_PURPOSE=${RUN_PURPOSE}
H6B2_START_UTC=${START_UTC}
H6B2_END_UTC=${end_utc}
H6B2_TARGET_SEC=${TARGET_SEC}
H6B2_LOCAL_WAL_PATH=${TACHYON_LOCAL_WAL_PATH}
H6B2_MANIFEST_JOURNAL_PATH=${TACHYON_MANIFEST_JOURNAL_PATH}
H6B2_DISK_PREFLIGHT_OK=${DISK_PREFLIGHT_OK}
H6B2_DISK_PREFLIGHT_REASON=${DISK_PREFLIGHT_REASON}
H6B2_DISK_PREFLIGHT_MIN_FREE_GIB=${MIN_FREE_GIB}
H6B2_DISK_PREFLIGHT_REQUIRED_KB=${DISK_PREFLIGHT_REQUIRED_KB}
H6B2_DISK_PREFLIGHT_LOG_ROOT_AVAILABLE_KB=${DISK_PREFLIGHT_LOG_ROOT_AVAILABLE_KB}
H6B2_DISK_PREFLIGHT_LOCAL_WAL_AVAILABLE_KB=${DISK_PREFLIGHT_LOCAL_WAL_AVAILABLE_KB}
H6B2_DISK_PREFLIGHT_MANIFEST_AVAILABLE_KB=${DISK_PREFLIGHT_MANIFEST_AVAILABLE_KB}
H6B2_MANIFEST_PAYLOAD_STORE_PATH=${MANIFEST_PAYLOAD_STORE_PATH}
H6B2_DURABLE_PREFLIGHT_OK=${DURABLE_PREFLIGHT_OK}
H6B2_DURABLE_PREFLIGHT_REASON=${DURABLE_PREFLIGHT_REASON}
H6B2_DURABLE_PREFLIGHT_AVAILABLE_BYTES=${DURABLE_PREFLIGHT_AVAILABLE_BYTES}
H6B2_DURABLE_PREFLIGHT_REQUIRED_BYTES=${DURABLE_PREFLIGHT_REQUIRED_BYTES}
H6B2_DURABLE_PREFLIGHT_EXPECTED_ACCEPTED_BYTES=${DURABLE_PREFLIGHT_EXPECTED_ACCEPTED_BYTES}
H6B2_DURABLE_PREFLIGHT_HEADROOM_PCT=${DURABLE_PREFLIGHT_HEADROOM_PCT}
H6B2_WAL_RETENTION_MODE=${WAL_RETENTION_MODE}
H6B2_WAL_BYTES=${WAL_BYTES}
H6B2_WAL_LOGICAL_BYTES=${WAL_LOGICAL_BYTES}
H6B2_WAL_ALLOCATED_BYTES=${WAL_ALLOCATED_BYTES}
H6B2_MANIFEST_JOURNAL_BYTES=${MANIFEST_JOURNAL_BYTES}
H6B2_MANIFEST_PAYLOAD_BYTES=${MANIFEST_PAYLOAD_BYTES}
H6B2_ACCEPTED_PAYLOAD_BYTES=${ACCEPTED_PAYLOAD_BYTES}
H6B2_MANIFEST_PAYLOAD_TO_ACCEPTED_RATIO=${MANIFEST_PAYLOAD_TO_ACCEPTED_RATIO}
H6B2_DURABLE_STORE_SUMMARY=${DURABLE_STORE_SUMMARY}
H6B2_LONGRUN_RECOVERY_ENABLED=${LONGRUN_RECOVERY_ENABLE}
H6B2_FAULT_INJECT_AT_SEC=${FAULT_INJECT_AT_SEC}
H6B2_FAULT_INJECT_AT_SECS=${FAULT_INJECT_SCHEDULE_CSV}
H6B2_FAULT_INJECTION_COUNT=${FAULT_INJECT_COUNT}
H6B2_FAULT_RECOVERY_TRIGGER_ELAPSED_SEC=${LONGRUN_RECOVERY_TRIGGER_ELAPSED_SEC}
H6B2_FAULT_RECOVERY_TRIGGER_ELAPSED_SECS=${LONGRUN_RECOVERY_TRIGGER_ELAPSED_SECS}
H6B2_BENCH_WORKLOAD=${SINGLE_SESSION_BENCH_WORKLOAD}
H6B2_BENCH_TOTAL_BYTES=${SINGLE_SESSION_BENCH_TOTAL_BYTES}
H6B2_BENCH_IO_SIZE_BYTES=${SINGLE_SESSION_BENCH_IO_SIZE_BYTES}
H6B2_BENCH_PREFILL_IO_SIZE_BYTES=${SINGLE_SESSION_BENCH_PREFILL_IO_SIZE_BYTES}
H6B2_BENCH_PREFILL_FSYNC_INTERVAL_OPS=${SINGLE_SESSION_BENCH_PREFILL_FSYNC_INTERVAL_OPS}
H6B2_BENCH_SKIP_PREFILL_FINAL_FSYNC=${SINGLE_SESSION_BENCH_SKIP_PREFILL_FINAL_FSYNC}
H6B2_BENCH_FSYNC_INTERVAL_OPS=${SINGLE_SESSION_BENCH_FSYNC_INTERVAL_OPS}
H6B2_BENCH_OP_SLEEP_US=${SINGLE_SESSION_BENCH_OP_SLEEP_US}
H6B2_BENCH_DURATION_SEC=${SINGLE_SESSION_BENCH_DURATION_SEC}
H6B2_BENCH_TIMEOUT_SEC=${SINGLE_SESSION_BENCH_TIMEOUT}
H6B2_BP_WAIT_TIMEOUT_MS=${BP_WAIT_TIMEOUT_MS}
H6B2_SHIM_READ_MISS_TIMEOUT_MS=${SHIM_READ_MISS_TIMEOUT_MS}
H6B2_WINDOW_DURATION_SEC=${duration}
H6B2_WINDOW_OK=$([[ "${duration}" -ge "${TARGET_SEC}" ]] && echo 1 || echo 0)
H6B2_TOTAL_ROUNDS=${ROUND}
H6B2_PASS_ROUNDS=${PASS_ROUNDS}
H6B2_FAIL_ROUNDS=${FAIL_ROUNDS}
H6B2_CASE_FAILURES=${CASE_FAILURES}
H6B2_RC77_HIT_COUNT=${RC77_HIT_COUNT}
H6B2_ENOSPC_BLOCKED_ENV_HIT=${ENOSPC_BLOCKED_ENV_HIT}
H6B2_LOCK_WAIT_SAMPLE_COUNT=${wait_count}
H6B2_LOCK_WAIT_SOURCE=${wait_source}
H6B2_LOCK_WAIT_P50_MS=${wait_p50}
H6B2_LOCK_WAIT_P95_MS=${wait_p95}
H6B2_LOCK_WAIT_P99_MS=${wait_p99}
H6B2_LOCK_WAIT_P999_MS=${wait_p999}
H6B2_LOCK_OBS_COUNT=${LOCK_OBS_COUNT}
H6B2_LOCK_TIMEOUT_OR_FAIL_COUNT=${LOCK_TIMEOUT_COUNT}
H6B2_FILE_CLOSE_PRECHECK_FAIL_COUNT=${FILE_CLOSE_PRECHECK_FAIL_COUNT}
H6B2_FILE_CLOSE_PRECHECK_FAIL_TOTAL_COUNT=${FILE_CLOSE_PRECHECK_FAIL_TOTAL_COUNT}
H6B2_FILE_CLOSE_PRECHECK_FAIL_UNRESOLVED_COUNT=${FILE_CLOSE_PRECHECK_FAIL_COUNT}
H6B2_LOCK_TIMEOUT_OR_FAIL_RATE_PPM=${lock_timeout_rate_ppm}
H6B2_BENCH_SAMPLE_COUNT=${bench_count}
H6B2_BENCH_SOURCE=${bench_source}
H6B2_BENCH_READ_MBPS=${bench_read_mbps}
H6B2_BENCH_WRITE_MBPS=${bench_write_mbps}
H6B2_BENCH_READ_IOPS=${bench_read_iops}
H6B2_BENCH_WRITE_IOPS=${bench_write_iops}
H6B2_REAL_TIME_THROUGHPUT_FILE=${REAL_TIME_THROUGHPUT_FILE}
H6B2_REAL_TIME_THROUGHPUT_SAMPLE_COUNT=${real_time_throughput_count}
H6B2_BENCH_SEQ_READ_OPS_TOTAL=${bench_seq_read_ops_total}
H6B2_BENCH_RAND_READ_OPS_TOTAL=${bench_rand_read_ops_total}
H6B2_BENCH_HOT_WRITE_OPS_TOTAL=${bench_hot_write_ops_total}
H6B2_BENCH_COLD_WRITE_OPS_TOTAL=${bench_cold_write_ops_total}
H6B2_BENCH_MIXED_SPLIT_SUMMARY=${bench_mixed_split_summary}
H6B2_BENCH_MIXED_READ_VERIFY_OK_TOTAL=${bench_mixed_read_verify_ok_total}
H6B2_BENCH_MIXED_READ_VERIFY_SAMPLES_TOTAL=${bench_mixed_read_verify_samples_total}
H6B2_BENCH_MIXED_READ_VERIFY_MISMATCHES_TOTAL=${bench_mixed_read_verify_mismatches_total}
H6B2_BENCH_MIXED_READ_VERIFY_SAMPLE_STRIDE_MAX=${bench_mixed_read_verify_sample_stride_max}
H6B2_BENCH_MIXED_READ_VERIFY_EXPECTED_TAG_BYTES_MAX=${bench_mixed_read_verify_expected_tag_bytes_max}
H6B2_BENCH_CORRECTNESS_SUMMARY=${bench_correctness_summary}
H6B2_TAIL_LATENCY_TIMESERIES_FILE=${TAIL_LATENCY_TIMESERIES_FILE}
H6B2_TAIL_LATENCY_TIMESERIES_SAMPLE_COUNT=${tail_latency_count}
H6B2_TAIL_LATENCY_SOURCE=${tail_latency_source}
H6B2_TAIL_LATENCY_DRIFT_SUMMARY=${tail_latency_drift_summary}
H6B2_TAIL_LATENCY_NONZERO_GATE_ENFORCED=${nonzero_gate_enforced}
H6B2_TAIL_LATENCY_NONZERO_GATE_HIT=${tail_latency_nonzero_gate_hit}
H6B2_LOCK_WAIT_ZERO_SAMPLE_HIT=${lock_wait_zero_sample_hit}
H6B2_BENCH_ZERO_SAMPLE_HIT=${bench_zero_sample_hit}
H6B2_TAIL_LATENCY_ZERO_SAMPLE_HIT=${tail_latency_zero_sample_hit}
H6B2_NONZERO_GATE_ENFORCED=${nonzero_gate_enforced}
H6B2_NONZERO_GATE_HIT=${nonzero_gate_hit}
H6B2_EVIDENCE_STATUS=${evidence_status}
H6B2_EVIDENCE_MISSING=${evidence_missing_hit}
H6B2_EVIDENCE_MISSING_ITEMS=${evidence_missing_items}
H6B2_PRESSURE_EVIDENCE_OVERRIDE=${pressure_evidence_override}
H6B2_PRESSURE_EVIDENCE_OVERRIDE_REASON=${pressure_evidence_override_reason}
H6B2_WORKER_PID_FILE=${WORKER_PID_FILE}
H6B2_WORKER_EXIT_REASON=${WORKER_EXIT_REASON}
H6B2_FAULT_INJECTION_MODE=${FAULT_INJECT_MODE}
H6B2_FAULT_INJECTION_REQUESTED=${FAULT_INJECTION_REQUESTED}
H6B2_FAULT_INJECTION_TRIGGERED=${FAULT_INJECTION_TRIGGERED}
H6B2_FAULT_INJECTION_RESULT=${FAULT_INJECTION_RESULT}
H6B2_FAULT_INJECTION_REASON=${FAULT_INJECTION_REASON}
H6B2_FAULT_RECOVERY_TIMELINE_FILE=${FAULT_RECOVERY_TIMELINE_FILE}
H6B2_FAULT_RECOVERY_EVENT_FILE=${FAULT_RECOVERY_EVENTS_FILE}
H6B2_FAULT_RECOVERY_TIMELINE_EVENT_COUNT=${recovery_timeline_count}
H6B2_FAULT_RECOVERY_JSON_EVENT_COUNT=${recovery_events_count}
H6B2_FAULT_RECOVERY_RESULT=${LONGRUN_RECOVERY_RESULT}
H6B2_FAULT_RECOVERY_REASON=${LONGRUN_RECOVERY_REASON}
H6B2_FAULT_RECOVERY_DURATION_SEC=${LONGRUN_RECOVERY_DURATION_SEC}
H6B2_FAULT_RECOVERY_DURATION_SECS=${LONGRUN_RECOVERY_DURATION_SECS}
H6B2_FAULT_RECOVERY_TAKEOVER_WAIT_SEC=${LONGRUN_RECOVERY_TAKEOVER_WAIT_SEC}
H6B2_FAULT_RECOVERY_TAKEOVER_WAIT_SECS=${LONGRUN_RECOVERY_TAKEOVER_WAIT_SECS}
H6B2_FAULT_RECOVERY_COMPLETED_COUNT=${LONGRUN_RECOVERY_COMPLETED_COUNT}
H6B2_FAULT_RECOVERY_RECOVER_OK_COUNT=${LONGRUN_RECOVERY_RECOVER_OK_COUNT}
H6B2_FAULT_RECOVERY_WORKER_READY_COUNT=${LONGRUN_RECOVERY_WORKER_READY_COUNT}
H6B2_FAULT_RECOVERY_OWNER_SESSION_BEFORE=${LONGRUN_RECOVERY_OWNER_SESSION_BEFORE}
H6B2_FAULT_RECOVERY_OWNER_SESSION_AFTER=${LONGRUN_RECOVERY_OWNER_SESSION_AFTER}
H6B2_FAULT_RECOVERY_WORKER_PID_BEFORE=${LONGRUN_RECOVERY_WORKER_PID_BEFORE}
H6B2_FAULT_RECOVERY_WORKER_PID_AFTER=${LONGRUN_RECOVERY_WORKER_PID_AFTER}
H6B2_FAULT_RECOVERY_WORKER_PID_SWITCHED=${worker_pid_switched}
H6B2_FAULT_RECOVERY_WORKER_PID_SWITCHED_COUNT=${LONGRUN_RECOVERY_WORKER_PID_SWITCHED_COUNT}
H6B2_POST_RECOVERY_THROUGHPUT_SAMPLE_COUNT=${LONGRUN_RECOVERY_POST_RECOVERY_THROUGHPUT_SAMPLE_COUNT}
H6B2_LONGRUN_RECOVERY_EVIDENCE_MISSING_ITEMS=${LONGRUN_RECOVERY_EVIDENCE_MISSING_ITEMS}
H6B2_PRESSURE_EVIDENCE_BEFORE_FAULT_OK=${PRESSURE_EVIDENCE_BEFORE_FAULT_OK}
H6B2_PRESSURE_EVIDENCE_AFTER_RECOVERY_OK=${PRESSURE_EVIDENCE_AFTER_RECOVERY_OK}
H6B2_PRESSURE_EVIDENCE_WINDOW_SEC=${PRESSURE_EVIDENCE_WINDOW_SEC}
H6B2_PRESSURE_EVIDENCE_SUMMARY=${PRESSURE_EVIDENCE_SUMMARY}
H6B2_SINGLE_RUN_RECOVERY_EVIDENCE_OK=${SINGLE_RUN_RECOVERY_EVIDENCE_OK}
H6B2_RUNTIME_GUARD_FILE=${RUNTIME_GUARD_FILE}
H6B2_RUNTIME_GUARD_TIMESERIES_FILE=${RUNTIME_GUARD_TIMESERIES_FILE}
H6B2_RUNTIME_GUARD_PID_FILE=${RUNTIME_GUARD_PID_FILE}
H6B2_RUNTIME_GUARD_PID=${RUNTIME_GUARD_PID}
H6B2_RUNTIME_GUARD_ENABLED=${RUNTIME_GUARD_ENABLED}
H6B2_RUNTIME_GUARD_STATUS=${RUNTIME_GUARD_STATUS}
H6B2_RUNTIME_GUARD_SAMPLE_COUNT=${RUNTIME_GUARD_SAMPLE_COUNT}
H6B2_RUNTIME_GUARD_TRIGGERED=${RUNTIME_GUARD_TRIGGERED}
H6B2_RUNTIME_GUARD_TRIGGER_ROUND=${RUNTIME_GUARD_TRIGGER_ROUND}
H6B2_RUNTIME_GUARD_REASON=${RUNTIME_GUARD_REASON}
H6B2_RUNTIME_GUARD_LAST_ABNORMAL_SAMPLE=${RUNTIME_GUARD_LAST_ABNORMAL_SAMPLE}
H6B2_RUNTIME_GUARD_LAST_FREE_PAGES=${RUNTIME_GUARD_LAST_FREE_PAGES}
H6B2_RUNTIME_GUARD_LAST_MPU_QUEUE_PENDING=${RUNTIME_GUARD_LAST_MPU_QUEUE_PENDING}
H6B2_RUNTIME_GUARD_LAST_WRITE_AMPLIFICATION=${RUNTIME_GUARD_LAST_WRITE_AMPLIFICATION}
H6B2_RUNTIME_GUARD_LAST_DIRTY_WRITE_AMPLIFICATION=${RUNTIME_GUARD_LAST_DIRTY_WRITE_AMPLIFICATION}
H6B2_RUNTIME_GUARD_LAST_MECHANISM_REASON_TAG=${RUNTIME_GUARD_LAST_MECHANISM_REASON_TAG}
H6B2_RUNTIME_GUARD_LAST_UPLOAD_PART_REQUESTS_DELTA=${RUNTIME_GUARD_LAST_UPLOAD_PART_REQUESTS_DELTA}
H6B2_RUNTIME_GUARD_LAST_EMERGENCY_FINALIZE_TOTAL_DELTA=${RUNTIME_GUARD_LAST_EMERGENCY_FINALIZE_TOTAL_DELTA}
H6B2_RUNTIME_GUARD_SUMMARY=${runtime_guard_summary}
H6B2_POOL_TIMESERIES_FILE=${POOL_TIMESERIES_FILE}
H6B2_POOL_TIMESERIES_SAMPLE_COUNT=${POOL_TIMESERIES_SAMPLE_COUNT}
H6B2_POOL_TIMESERIES_SAMPLE_ERROR_COUNT=${POOL_TIMESERIES_SAMPLE_ERROR_COUNT}
H6B2_POOL_TIMESERIES_ABNORMAL_STATE_SEEN=${POOL_TIMESERIES_ABNORMAL_STATE_SEEN}
H6B2_POOL_TIMESERIES_ABNORMAL_STATE_COUNT=${POOL_TIMESERIES_ABNORMAL_STATE_COUNT}
H6B2_POOL_TIMESERIES_GATE_THROTTLED_COUNT=${POOL_TIMESERIES_GATE_THROTTLED_COUNT}
H6B2_POOL_TIMESERIES_MAX_USED_PAGES=${POOL_TIMESERIES_MAX_USED_PAGES}
H6B2_POOL_TIMESERIES_MIN_FREE_PAGES=${POOL_TIMESERIES_MIN_FREE_PAGES}
H6B2_POOL_TIMESERIES_MAX_DIRTY_PAGES=${POOL_TIMESERIES_MAX_DIRTY_PAGES}
H6B2_POOL_TIMESERIES_MAX_PINNED_PAGES=${POOL_TIMESERIES_MAX_PINNED_PAGES}
H6B2_POOL_TIMESERIES_LAST_STATE=${POOL_TIMESERIES_LAST_STATE}
H6B2_POOL_TIMESERIES_LAST_GATE_STATE=${POOL_TIMESERIES_LAST_GATE_STATE}
H6B2_MECHANISM_TIMESERIES_FILE=${MECHANISM_TIMESERIES_FILE}
H6B2_MECHANISM_TIMESERIES_SAMPLE_COUNT=${MECHANISM_TIMESERIES_SAMPLE_COUNT}
H6B2_MECHANISM_TIMESERIES_MAX_EVENT_READ_MISS_TOTAL=${MECHANISM_TIMESERIES_MAX_EVENT_READ_MISS_TOTAL}
H6B2_MECHANISM_TIMESERIES_MAX_RANGE_GET_REQUESTS=${MECHANISM_TIMESERIES_MAX_RANGE_GET_REQUESTS}
H6B2_MECHANISM_TIMESERIES_MAX_RANGE_GET_BYTES=${MECHANISM_TIMESERIES_MAX_RANGE_GET_BYTES}
H6B2_MECHANISM_TIMESERIES_MAX_RANGE_GET_AVG_BYTES=${MECHANISM_TIMESERIES_MAX_RANGE_GET_AVG_BYTES}
H6B2_MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_SAMPLES=${MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_SAMPLES}
H6B2_MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_SUM=${MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_SUM}
H6B2_MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_PEAK=${MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_PEAK}
H6B2_MECHANISM_TIMESERIES_MAX_FILE_PENDING_REMOTE_COMMIT_PAGES=${MECHANISM_TIMESERIES_MAX_FILE_PENDING_REMOTE_COMMIT_PAGES}
H6B2_MECHANISM_TIMESERIES_MAX_FILE_PINNED_PAGES=${MECHANISM_TIMESERIES_MAX_FILE_PINNED_PAGES}
H6B2_MECHANISM_TIMESERIES_MAX_MPU_QUEUE_PENDING=${MECHANISM_TIMESERIES_MAX_MPU_QUEUE_PENDING}
H6B2_MECHANISM_TIMESERIES_MAX_MPU_QUEUE_INFLIGHT=${MECHANISM_TIMESERIES_MAX_MPU_QUEUE_INFLIGHT}
H6B2_MECHANISM_TIMESERIES_MAX_MPU_QUEUE_PENDING_PEAK=${MECHANISM_TIMESERIES_MAX_MPU_QUEUE_PENDING_PEAK}
H6B2_MECHANISM_TIMESERIES_MAX_MPU_QUEUE_INFLIGHT_PEAK=${MECHANISM_TIMESERIES_MAX_MPU_QUEUE_INFLIGHT_PEAK}
H6B2_MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_NONZERO_SAMPLES=${MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_NONZERO_SAMPLES}
H6B2_MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_GE_2_SAMPLES=${MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_GE_2_SAMPLES}
H6B2_MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_GE_4_SAMPLES=${MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_GE_4_SAMPLES}
H6B2_MECHANISM_TIMESERIES_MAX_BACKPRESSURE_NOTIFY_OPEN_TOTAL=${MECHANISM_TIMESERIES_MAX_BACKPRESSURE_NOTIFY_OPEN_TOTAL}
H6B2_MECHANISM_TIMESERIES_MAX_BACKPRESSURE_ENTER_THROTTLED_TOTAL=${MECHANISM_TIMESERIES_MAX_BACKPRESSURE_ENTER_THROTTLED_TOTAL}
H6B2_MECHANISM_TIMESERIES_MAX_BACKPRESSURE_EXIT_THROTTLED_TOTAL=${MECHANISM_TIMESERIES_MAX_BACKPRESSURE_EXIT_THROTTLED_TOTAL}
H6B2_MECHANISM_TIMESERIES_MAX_BACKPRESSURE_WAIT_WAKEUP_TOTAL=${MECHANISM_TIMESERIES_MAX_BACKPRESSURE_WAIT_WAKEUP_TOTAL}
H6B2_MECHANISM_TIMESERIES_MAX_BACKPRESSURE_WAIT_TIMEOUT_TOTAL=${MECHANISM_TIMESERIES_MAX_BACKPRESSURE_WAIT_TIMEOUT_TOTAL}
H6B2_MECHANISM_TIMESERIES_MAX_UPLOAD_PART_REQUESTS=${MECHANISM_TIMESERIES_MAX_UPLOAD_PART_REQUESTS}
H6B2_MECHANISM_TIMESERIES_MAX_WRITE_AMPLIFICATION=${MECHANISM_TIMESERIES_MAX_WRITE_AMPLIFICATION}
H6B2_MECHANISM_TIMESERIES_MAX_DIRTY_WRITE_AMPLIFICATION=${MECHANISM_TIMESERIES_MAX_DIRTY_WRITE_AMPLIFICATION}
H6B2_MECHANISM_TIMESERIES_MAX_EMERGENCY_FINALIZE_TOTAL=${MECHANISM_TIMESERIES_MAX_EMERGENCY_FINALIZE_TOTAL}
H6B2_MECHANISM_TIMESERIES_MAX_READ_MISS_POOL_PENDING=${MECHANISM_TIMESERIES_MAX_READ_MISS_POOL_PENDING}
H6B2_MECHANISM_TIMESERIES_MAX_READ_MISS_POOL_INFLIGHT=${MECHANISM_TIMESERIES_MAX_READ_MISS_POOL_INFLIGHT}
H6B2_MECHANISM_TIMESERIES_MAX_READ_MISS_POOL_PENDING_PEAK=${MECHANISM_TIMESERIES_MAX_READ_MISS_POOL_PENDING_PEAK}
H6B2_MECHANISM_TIMESERIES_MAX_READ_MISS_POOL_INFLIGHT_PEAK=${MECHANISM_TIMESERIES_MAX_READ_MISS_POOL_INFLIGHT_PEAK}
H6B2_MECHANISM_TIMESERIES_MAX_DISPATCHER_FSYNC_WAIT_PENDING_MS=${MECHANISM_TIMESERIES_MAX_DISPATCHER_FSYNC_WAIT_PENDING_MS}
H6B2_MECHANISM_TIMESERIES_MAX_DISPATCHER_FSYNC_TOTAL_MS=${MECHANISM_TIMESERIES_MAX_DISPATCHER_FSYNC_TOTAL_MS}
H6B2_MECHANISM_TIMESERIES_MAX_DISPATCHER_FILE_CLOSE_WAIT_PENDING_MS=${MECHANISM_TIMESERIES_MAX_DISPATCHER_FILE_CLOSE_WAIT_PENDING_MS}
H6B2_MECHANISM_TIMESERIES_MAX_DISPATCHER_FILE_CLOSE_TOTAL_MS=${MECHANISM_TIMESERIES_MAX_DISPATCHER_FILE_CLOSE_TOTAL_MS}
H6B2_MECHANISM_TIMESERIES_MAX_DISPATCHER_EVICTION_PRESSURE_MS=${MECHANISM_TIMESERIES_MAX_DISPATCHER_EVICTION_PRESSURE_MS}
H6B2_MECHANISM_TIMESERIES_LAST_GATE_STATE=${MECHANISM_TIMESERIES_LAST_GATE_STATE}
H6B2_MECHANISM_DIRTY_PINNED_SUMMARY=${mechanism_dirty_pinned_summary}
H6B2_MECHANISM_QUEUE_BACKPRESSURE_SUMMARY=${mechanism_queue_backpressure_summary}
H6B2_MECHANISM_CONSISTENCY_SUMMARY=${mechanism_consistency_summary}
H6B2_LAST_CLASS=${LAST_CLASS}
H6B2_BASE_RECOMMENDATION=${base_recommendation}
lock_wait_sample_count=${wait_count}
lock_wait_sample_source=${wait_source}
lock_wait_p50_ms=${wait_p50}
lock_wait_p95_ms=${wait_p95}
lock_wait_p99_ms=${wait_p99}
lock_wait_p999_ms=${wait_p999}
lock_timeout_or_fail_count=${LOCK_TIMEOUT_COUNT}
lock_timeout_or_fail_rate_ppm=${lock_timeout_rate_ppm}
file_close_precheck_fail_total_count=${FILE_CLOSE_PRECHECK_FAIL_TOTAL_COUNT}
file_close_precheck_fail_unresolved_count=${FILE_CLOSE_PRECHECK_FAIL_COUNT}
local_wal_path=${TACHYON_LOCAL_WAL_PATH}
manifest_journal_path=${TACHYON_MANIFEST_JOURNAL_PATH}
manifest_payload_store_path=${MANIFEST_PAYLOAD_STORE_PATH}
durable_preflight_ok=${DURABLE_PREFLIGHT_OK}
durable_preflight_reason=${DURABLE_PREFLIGHT_REASON}
durable_preflight_available_bytes=${DURABLE_PREFLIGHT_AVAILABLE_BYTES}
durable_preflight_required_bytes=${DURABLE_PREFLIGHT_REQUIRED_BYTES}
durable_preflight_expected_accepted_bytes=${DURABLE_PREFLIGHT_EXPECTED_ACCEPTED_BYTES}
durable_preflight_headroom_pct=${DURABLE_PREFLIGHT_HEADROOM_PCT}
wal_retention_mode=${WAL_RETENTION_MODE}
wal_bytes=${WAL_BYTES}
wal_logical_bytes=${WAL_LOGICAL_BYTES}
wal_allocated_bytes=${WAL_ALLOCATED_BYTES}
manifest_journal_bytes=${MANIFEST_JOURNAL_BYTES}
manifest_payload_bytes=${MANIFEST_PAYLOAD_BYTES}
accepted_payload_bytes=${ACCEPTED_PAYLOAD_BYTES}
manifest_payload_to_accepted_ratio=${MANIFEST_PAYLOAD_TO_ACCEPTED_RATIO}
durable_store_summary=${DURABLE_STORE_SUMMARY}
bench_sample_count=${bench_count}
bench_sample_source=${bench_source}
real_time_throughput_file=${REAL_TIME_THROUGHPUT_FILE}
real_time_throughput_sample_count=${real_time_throughput_count}
bench_read_mbps=${bench_read_mbps}
bench_write_mbps=${bench_write_mbps}
bench_read_iops=${bench_read_iops}
bench_write_iops=${bench_write_iops}
bench_seq_read_ops_total=${bench_seq_read_ops_total}
bench_rand_read_ops_total=${bench_rand_read_ops_total}
bench_hot_write_ops_total=${bench_hot_write_ops_total}
bench_cold_write_ops_total=${bench_cold_write_ops_total}
bench_mixed_split_summary=${bench_mixed_split_summary}
bench_mixed_read_verify_ok_total=${bench_mixed_read_verify_ok_total}
bench_mixed_read_verify_samples_total=${bench_mixed_read_verify_samples_total}
bench_mixed_read_verify_mismatches_total=${bench_mixed_read_verify_mismatches_total}
bench_mixed_read_verify_sample_stride_max=${bench_mixed_read_verify_sample_stride_max}
bench_mixed_read_verify_expected_tag_bytes_max=${bench_mixed_read_verify_expected_tag_bytes_max}
bench_correctness_summary=${bench_correctness_summary}
tail_latency_timeseries_file=${TAIL_LATENCY_TIMESERIES_FILE}
tail_latency_timeseries_sample_count=${tail_latency_count}
tail_latency_sample_source=${tail_latency_source}
tail_latency_drift_summary=${tail_latency_drift_summary}
tail_latency_nonzero_gate_enforced=${nonzero_gate_enforced}
tail_latency_nonzero_gate_hit=${tail_latency_nonzero_gate_hit}
lock_wait_zero_sample_hit=${lock_wait_zero_sample_hit}
bench_zero_sample_hit=${bench_zero_sample_hit}
tail_latency_zero_sample_hit=${tail_latency_zero_sample_hit}
evidence_status=${evidence_status}
evidence_missing=${evidence_missing_hit}
evidence_missing_items=${evidence_missing_items}
longrun_recovery_enabled=${LONGRUN_RECOVERY_ENABLE}
fault_inject_at_sec=${FAULT_INJECT_AT_SEC}
fault_inject_at_secs=${FAULT_INJECT_SCHEDULE_CSV}
fault_injection_count=${FAULT_INJECT_COUNT}
fault_recovery_trigger_elapsed_sec=${LONGRUN_RECOVERY_TRIGGER_ELAPSED_SEC}
fault_recovery_trigger_elapsed_secs=${LONGRUN_RECOVERY_TRIGGER_ELAPSED_SECS}
fault_recovery_timeline_file=${FAULT_RECOVERY_TIMELINE_FILE}
fault_recovery_event_file=${FAULT_RECOVERY_EVENTS_FILE}
fault_recovery_result=${LONGRUN_RECOVERY_RESULT}
fault_recovery_duration_sec=${LONGRUN_RECOVERY_DURATION_SEC}
fault_recovery_duration_secs=${LONGRUN_RECOVERY_DURATION_SECS}
fault_recovery_takeover_wait_sec=${LONGRUN_RECOVERY_TAKEOVER_WAIT_SEC}
fault_recovery_takeover_wait_secs=${LONGRUN_RECOVERY_TAKEOVER_WAIT_SECS}
fault_recovery_completed_count=${LONGRUN_RECOVERY_COMPLETED_COUNT}
fault_recovery_recover_ok_count=${LONGRUN_RECOVERY_RECOVER_OK_COUNT}
fault_recovery_worker_ready_count=${LONGRUN_RECOVERY_WORKER_READY_COUNT}
fault_recovery_owner_session_before=${LONGRUN_RECOVERY_OWNER_SESSION_BEFORE}
fault_recovery_owner_session_after=${LONGRUN_RECOVERY_OWNER_SESSION_AFTER}
fault_recovery_worker_pid_before=${LONGRUN_RECOVERY_WORKER_PID_BEFORE}
fault_recovery_worker_pid_after=${LONGRUN_RECOVERY_WORKER_PID_AFTER}
fault_recovery_worker_pid_switched_count=${LONGRUN_RECOVERY_WORKER_PID_SWITCHED_COUNT}
post_recovery_throughput_sample_count=${LONGRUN_RECOVERY_POST_RECOVERY_THROUGHPUT_SAMPLE_COUNT}
longrun_recovery_missing=${LONGRUN_RECOVERY_EVIDENCE_MISSING_ITEMS}
pressure_evidence_before_fault_ok=${PRESSURE_EVIDENCE_BEFORE_FAULT_OK}
pressure_evidence_after_recovery_ok=${PRESSURE_EVIDENCE_AFTER_RECOVERY_OK}
pressure_evidence_window_sec=${PRESSURE_EVIDENCE_WINDOW_SEC}
pressure_evidence_summary=${PRESSURE_EVIDENCE_SUMMARY}
single_run_recovery_evidence_ok=${SINGLE_RUN_RECOVERY_EVIDENCE_OK}
runtime_guard_file=${RUNTIME_GUARD_FILE}
runtime_guard_timeseries_file=${RUNTIME_GUARD_TIMESERIES_FILE}
runtime_guard_pid_file=${RUNTIME_GUARD_PID_FILE}
runtime_guard_pid=${RUNTIME_GUARD_PID}
runtime_guard_enabled=${RUNTIME_GUARD_ENABLED}
runtime_guard_status=${RUNTIME_GUARD_STATUS}
runtime_guard_sample_count=${RUNTIME_GUARD_SAMPLE_COUNT}
runtime_guard_triggered=${RUNTIME_GUARD_TRIGGERED}
runtime_guard_trigger_round=${RUNTIME_GUARD_TRIGGER_ROUND}
runtime_guard_reason=${RUNTIME_GUARD_REASON}
runtime_guard_last_abnormal_sample=${RUNTIME_GUARD_LAST_ABNORMAL_SAMPLE}
runtime_guard_last_free_pages=${RUNTIME_GUARD_LAST_FREE_PAGES}
runtime_guard_last_mpu_queue_pending=${RUNTIME_GUARD_LAST_MPU_QUEUE_PENDING}
runtime_guard_last_write_amplification=${RUNTIME_GUARD_LAST_WRITE_AMPLIFICATION}
runtime_guard_last_dirty_write_amplification=${RUNTIME_GUARD_LAST_DIRTY_WRITE_AMPLIFICATION}
runtime_guard_last_mechanism_reason_tag=${RUNTIME_GUARD_LAST_MECHANISM_REASON_TAG}
runtime_guard_last_upload_part_requests_delta=${RUNTIME_GUARD_LAST_UPLOAD_PART_REQUESTS_DELTA}
runtime_guard_last_emergency_finalize_total_delta=${RUNTIME_GUARD_LAST_EMERGENCY_FINALIZE_TOTAL_DELTA}
runtime_guard_summary=${runtime_guard_summary}
pool_timeseries_file=${POOL_TIMESERIES_FILE}
pool_timeseries_sample_count=${POOL_TIMESERIES_SAMPLE_COUNT}
pool_timeseries_sample_error_count=${POOL_TIMESERIES_SAMPLE_ERROR_COUNT}
pool_timeseries_abnormal_state_seen=${POOL_TIMESERIES_ABNORMAL_STATE_SEEN}
pool_timeseries_abnormal_state_count=${POOL_TIMESERIES_ABNORMAL_STATE_COUNT}
pool_timeseries_gate_throttled_count=${POOL_TIMESERIES_GATE_THROTTLED_COUNT}
pool_timeseries_max_used_pages=${POOL_TIMESERIES_MAX_USED_PAGES}
pool_timeseries_min_free_pages=${POOL_TIMESERIES_MIN_FREE_PAGES}
pool_timeseries_max_dirty_pages=${POOL_TIMESERIES_MAX_DIRTY_PAGES}
pool_timeseries_max_pinned_pages=${POOL_TIMESERIES_MAX_PINNED_PAGES}
pool_timeseries_last_state=${POOL_TIMESERIES_LAST_STATE}
pool_timeseries_last_gate_state=${POOL_TIMESERIES_LAST_GATE_STATE}
mechanism_timeseries_file=${MECHANISM_TIMESERIES_FILE}
mechanism_timeseries_sample_count=${MECHANISM_TIMESERIES_SAMPLE_COUNT}
mechanism_timeseries_max_event_read_miss_total=${MECHANISM_TIMESERIES_MAX_EVENT_READ_MISS_TOTAL}
mechanism_timeseries_max_range_get_requests=${MECHANISM_TIMESERIES_MAX_RANGE_GET_REQUESTS}
mechanism_timeseries_max_range_get_bytes=${MECHANISM_TIMESERIES_MAX_RANGE_GET_BYTES}
mechanism_timeseries_max_range_get_avg_bytes=${MECHANISM_TIMESERIES_MAX_RANGE_GET_AVG_BYTES}
mechanism_timeseries_max_mpu_queue_depth_samples=${MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_SAMPLES}
mechanism_timeseries_max_mpu_queue_depth_sum=${MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_SUM}
mechanism_timeseries_max_mpu_queue_depth_peak=${MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_PEAK}
mechanism_timeseries_max_file_pending_remote_commit_pages=${MECHANISM_TIMESERIES_MAX_FILE_PENDING_REMOTE_COMMIT_PAGES}
mechanism_timeseries_max_file_pinned_pages=${MECHANISM_TIMESERIES_MAX_FILE_PINNED_PAGES}
mechanism_timeseries_max_mpu_queue_pending=${MECHANISM_TIMESERIES_MAX_MPU_QUEUE_PENDING}
mechanism_timeseries_max_mpu_queue_inflight=${MECHANISM_TIMESERIES_MAX_MPU_QUEUE_INFLIGHT}
mechanism_timeseries_max_mpu_queue_pending_peak=${MECHANISM_TIMESERIES_MAX_MPU_QUEUE_PENDING_PEAK}
mechanism_timeseries_max_mpu_queue_inflight_peak=${MECHANISM_TIMESERIES_MAX_MPU_QUEUE_INFLIGHT_PEAK}
mechanism_timeseries_max_mpu_queue_depth_nonzero_samples=${MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_NONZERO_SAMPLES}
mechanism_timeseries_max_mpu_queue_depth_ge_2_samples=${MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_GE_2_SAMPLES}
mechanism_timeseries_max_mpu_queue_depth_ge_4_samples=${MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_GE_4_SAMPLES}
mechanism_timeseries_max_backpressure_notify_open_total=${MECHANISM_TIMESERIES_MAX_BACKPRESSURE_NOTIFY_OPEN_TOTAL}
mechanism_timeseries_max_backpressure_enter_throttled_total=${MECHANISM_TIMESERIES_MAX_BACKPRESSURE_ENTER_THROTTLED_TOTAL}
mechanism_timeseries_max_backpressure_exit_throttled_total=${MECHANISM_TIMESERIES_MAX_BACKPRESSURE_EXIT_THROTTLED_TOTAL}
mechanism_timeseries_max_backpressure_wait_wakeup_total=${MECHANISM_TIMESERIES_MAX_BACKPRESSURE_WAIT_WAKEUP_TOTAL}
mechanism_timeseries_max_backpressure_wait_timeout_total=${MECHANISM_TIMESERIES_MAX_BACKPRESSURE_WAIT_TIMEOUT_TOTAL}
mechanism_timeseries_max_upload_part_requests=${MECHANISM_TIMESERIES_MAX_UPLOAD_PART_REQUESTS}
mechanism_timeseries_max_write_amplification=${MECHANISM_TIMESERIES_MAX_WRITE_AMPLIFICATION}
mechanism_timeseries_max_dirty_write_amplification=${MECHANISM_TIMESERIES_MAX_DIRTY_WRITE_AMPLIFICATION}
mechanism_timeseries_max_emergency_finalize_total=${MECHANISM_TIMESERIES_MAX_EMERGENCY_FINALIZE_TOTAL}
mechanism_timeseries_max_read_miss_pool_pending=${MECHANISM_TIMESERIES_MAX_READ_MISS_POOL_PENDING}
mechanism_timeseries_max_read_miss_pool_inflight=${MECHANISM_TIMESERIES_MAX_READ_MISS_POOL_INFLIGHT}
mechanism_timeseries_max_read_miss_pool_pending_peak=${MECHANISM_TIMESERIES_MAX_READ_MISS_POOL_PENDING_PEAK}
mechanism_timeseries_max_read_miss_pool_inflight_peak=${MECHANISM_TIMESERIES_MAX_READ_MISS_POOL_INFLIGHT_PEAK}
mechanism_timeseries_max_dispatcher_fsync_wait_pending_ms=${MECHANISM_TIMESERIES_MAX_DISPATCHER_FSYNC_WAIT_PENDING_MS}
mechanism_timeseries_max_dispatcher_fsync_total_ms=${MECHANISM_TIMESERIES_MAX_DISPATCHER_FSYNC_TOTAL_MS}
mechanism_timeseries_max_dispatcher_file_close_wait_pending_ms=${MECHANISM_TIMESERIES_MAX_DISPATCHER_FILE_CLOSE_WAIT_PENDING_MS}
mechanism_timeseries_max_dispatcher_file_close_total_ms=${MECHANISM_TIMESERIES_MAX_DISPATCHER_FILE_CLOSE_TOTAL_MS}
mechanism_timeseries_max_dispatcher_eviction_pressure_ms=${MECHANISM_TIMESERIES_MAX_DISPATCHER_EVICTION_PRESSURE_MS}
mechanism_timeseries_max_local_durable_bytes=${MECHANISM_TIMESERIES_MAX_LOCAL_DURABLE_BYTES}
mechanism_timeseries_max_local_durable_extent_count=${MECHANISM_TIMESERIES_MAX_LOCAL_DURABLE_EXTENT_COUNT}
mechanism_timeseries_max_manifest_visible_generation=${MECHANISM_TIMESERIES_MAX_MANIFEST_VISIBLE_GENERATION}
mechanism_timeseries_max_manifest_retained_wal_ref_count=${MECHANISM_TIMESERIES_MAX_MANIFEST_RETAINED_WAL_REF_COUNT}
mechanism_timeseries_max_wal_segment_count=${MECHANISM_TIMESERIES_MAX_WAL_SEGMENT_COUNT}
mechanism_timeseries_max_wal_logical_bytes=${MECHANISM_TIMESERIES_MAX_WAL_LOGICAL_BYTES}
mechanism_timeseries_max_wal_allocated_bytes=${MECHANISM_TIMESERIES_MAX_WAL_ALLOCATED_BYTES}
mechanism_timeseries_max_wal_segments_examined=${MECHANISM_TIMESERIES_MAX_WAL_SEGMENTS_EXAMINED}
mechanism_timeseries_max_wal_segments_removed=${MECHANISM_TIMESERIES_MAX_WAL_SEGMENTS_REMOVED}
mechanism_timeseries_max_wal_bytes_removed=${MECHANISM_TIMESERIES_MAX_WAL_BYTES_REMOVED}
mechanism_timeseries_max_wal_active_segment_base_offset=${MECHANISM_TIMESERIES_MAX_WAL_ACTIVE_SEGMENT_BASE_OFFSET}
mechanism_timeseries_max_wal_protected_ref_count=${MECHANISM_TIMESERIES_MAX_WAL_PROTECTED_REF_COUNT}
mechanism_timeseries_max_wal_pending_ref_count=${MECHANISM_TIMESERIES_MAX_WAL_PENDING_REF_COUNT}
mechanism_timeseries_last_gate_state=${MECHANISM_TIMESERIES_LAST_GATE_STATE}
mechanism_dirty_pinned_summary=${mechanism_dirty_pinned_summary}
mechanism_queue_backpressure_summary=${mechanism_queue_backpressure_summary}
mechanism_consistency_summary=${mechanism_consistency_summary}
base_recommendation=${base_recommendation}
last_class=${LAST_CLASS}
H6B2_FINAL_SUCCESS_ROUND=${FINAL_SUCCESS_ROUND}
H6B2_RECOMMENDATION=${effective_recommendation}
EOF_DECISION

  printf 'BENCH_MIXED_SPLIT summary=%s\n' "${bench_mixed_split_summary}" >> "${SUMMARY_LOG}"
  printf 'BENCH_CORRECTNESS summary=%s\n' "${bench_correctness_summary}" >> "${SUMMARY_LOG}"
  printf 'DURABLE_STORE summary=%s\n' "${DURABLE_STORE_SUMMARY}" >> "${SUMMARY_LOG}"
  printf 'MECHANISM_DIRTY_PINNED summary=%s\n' "${mechanism_dirty_pinned_summary}" >> "${SUMMARY_LOG}"
  printf 'MECHANISM_QUEUE_BACKPRESSURE summary=%s\n' "${mechanism_queue_backpressure_summary}" >> "${SUMMARY_LOG}"
  printf 'MECHANISM_CONSISTENCY summary=%s\n' "${mechanism_consistency_summary}" >> "${SUMMARY_LOG}"
  printf 'RUNTIME_GUARD summary=%s\n' "${runtime_guard_summary}" >> "${SUMMARY_LOG}"
  printf 'TAIL_LATENCY_DRIFT summary=%s\n' "${tail_latency_drift_summary}" >> "${SUMMARY_LOG}"
  printf 'EVIDENCE_GATE summary=status=%s;missing=%s;base_recommendation=%s;recommendation=%s\n' \
    "${evidence_status}" "${evidence_missing_items}" "${base_recommendation}" "${effective_recommendation}" >> "${SUMMARY_LOG}"
  printf 'PRESSURE_EVIDENCE_GATE summary=override=%s;reason=%s;throttled_count=%s;enter_total=%s;exit_total=%s;wait_timeout_total=%s;last_gate_state=%s\n' \
    "${pressure_evidence_override}" "${pressure_evidence_override_reason}" "${pressure_gate_throttled_count}" "${pressure_enter_total}" "${pressure_exit_total}" "${pressure_wait_timeout_total}" "${pressure_gate_state}" >> "${SUMMARY_LOG}"
  printf 'LONGRUN_RECOVERY summary=enabled=%s;triggered=%s;completed=%s;fault_count=%s;triggered_count=%s;completed_count=%s;result=%s;duration_sec=%s;duration_secs=%s;takeover_wait_sec=%s;takeover_wait_secs=%s;session_before=%s;session_after=%s;worker_pid_before=%s;worker_pid_after=%s;worker_pid_switched=%s;worker_pid_switched_count=%s;post_recovery_throughput_samples=%s;evidence_ok=%s\n' \
    "${LONGRUN_RECOVERY_ENABLE}" "${LONGRUN_RECOVERY_TRIGGERED}" "${LONGRUN_RECOVERY_COMPLETED}" "${FAULT_INJECT_COUNT}" "${LONGRUN_RECOVERY_TRIGGERED_COUNT}" "${LONGRUN_RECOVERY_COMPLETED_COUNT}" "${LONGRUN_RECOVERY_RESULT}" \
    "${LONGRUN_RECOVERY_DURATION_SEC}" "${LONGRUN_RECOVERY_DURATION_SECS}" \
    "${LONGRUN_RECOVERY_TAKEOVER_WAIT_SEC}" "${LONGRUN_RECOVERY_TAKEOVER_WAIT_SECS}" \
    "${LONGRUN_RECOVERY_OWNER_SESSION_BEFORE}" "${LONGRUN_RECOVERY_OWNER_SESSION_AFTER}" \
    "${LONGRUN_RECOVERY_WORKER_PID_BEFORE}" "${LONGRUN_RECOVERY_WORKER_PID_AFTER}" \
    "${worker_pid_switched}" "${LONGRUN_RECOVERY_WORKER_PID_SWITCHED_COUNT}" "${LONGRUN_RECOVERY_POST_RECOVERY_THROUGHPUT_SAMPLE_COUNT}" "${SINGLE_RUN_RECOVERY_EVIDENCE_OK}" >> "${SUMMARY_LOG}"
  if (( longrun_recovery_contract_hit == 1 )); then
    printf 'LONGRUN_RECOVERY_GATE summary=longrun_recovery_contract_incomplete;longrun_recovery_missing=%s;recommendation=%s\n' \
      "${LONGRUN_RECOVERY_EVIDENCE_MISSING_ITEMS}" "${effective_recommendation}" >> "${SUMMARY_LOG}"
    log "longrun_recovery_contract_incomplete longrun_recovery_missing=${LONGRUN_RECOVERY_EVIDENCE_MISSING_ITEMS} recommendation=${effective_recommendation}"
  fi

  LAST_CLASS='DONE'
  LAST_EVENT="finalized:${effective_recommendation}"
  write_fault_injection_status
  write_status 'COMPLETED' "${LAST_EVENT}"
  log "final_gate_nonzero lock_wait_source=${wait_source} lock_wait_count=${wait_count} bench_source=${bench_source} bench_count=${bench_count} mechanism_count=${MECHANISM_TIMESERIES_SAMPLE_COUNT} tail_latency_source=${tail_latency_source} tail_latency_count=${tail_latency_count} enforced=${nonzero_gate_enforced} hit=${nonzero_gate_hit}"
  log "final_gate_evidence status=${evidence_status} missing=${evidence_missing_items} base_recommendation=${base_recommendation} recommendation=${effective_recommendation}"
  log "final_gate_runtime_guard summary=${runtime_guard_summary}"
  log "completed run_id=${RUN_ID} model=${EXEC_MODEL} duration_sec=${duration} recommendation=${effective_recommendation}"
  log "artifacts: status=${STATUS_FILE} decision=${DECISION_FILE} summary=${SUMMARY_LOG} trace=${TRACE_LOG} stdout=${STDOUT_LOG} stderr=${STDERR_LOG} heartbeat=${HEARTBEAT_LOG} watchdog=${WATCHDOG_STATUS_FILE} real_time_throughput=${REAL_TIME_THROUGHPUT_FILE} tail_latency=${TAIL_LATENCY_TIMESERIES_FILE} mechanism=${MECHANISM_TIMESERIES_FILE} runtime_guard=${RUNTIME_GUARD_FILE} runtime_guard_timeseries=${RUNTIME_GUARD_TIMESERIES_FILE} fault_timeline=${FAULT_RECOVERY_TIMELINE_FILE} fault_events=${FAULT_RECOVERY_EVENTS_FILE}"
}

abort_handler() {
  trap - INT TERM
  log 'received termination signal, marking run as aborted'
  if (( FINALIZE_DONE == 0 )); then
    finalize_and_exit 'ABORTED'
  fi
  exit 130
}

exit_cleanup_handler() {
  local exit_code=$?
  trap - EXIT
  cleanup_runtime_processes "EXIT:${exit_code}"
}

trap abort_handler INT TERM
trap exit_cleanup_handler EXIT

require_cmd() {
  local name="$1"
  if ! command -v "${name}" >/dev/null 2>&1; then
    echo "[H6B2] ERROR: command not found: ${name}" >&2
    exit 1
  fi
}

require_cmd bash
require_cmd python3
require_cmd timeout
require_cmd grep
require_cmd sed
require_cmd wc
require_cmd df
require_cmd du
require_cmd awk
require_cmd sort
require_cmd readlink

if [[ ! -f "${COMPACT_LOG_FILTER_BIN}" ]]; then
  echo "[H6B2] ERROR: compact log filter not found: ${COMPACT_LOG_FILTER_BIN}" >&2
  exit 1
fi

record_sink_preflight
write_fault_injection_status
write_runtime_guard_state
write_bootstrap_status 'BOOTSTRAP' 'startup_artifacts_created'
if [[ "${SINK_PREFLIGHT_OK}" -ne 1 ]]; then
  cat > "${DECISION_FILE}" <<EOF_SINK_FAIL
H6B2_RUN_ID=${RUN_ID}
H6B2_EXEC_MODEL=${EXEC_MODEL}
H6B2_RUN_PURPOSE=${RUN_PURPOSE}
H6B2_SINK_PREFLIGHT_OK=0
H6B2_SINK_PREFLIGHT_REASON=${SINK_PREFLIGHT_REASON}
H6B2_STDOUT_SINK_TARGET=${STDOUT_SINK_TARGET}
H6B2_STDERR_SINK_TARGET=${STDERR_SINK_TARGET}
H6B2_TAIL_LATENCY_TIMESERIES_FILE=${TAIL_LATENCY_TIMESERIES_FILE}
H6B2_TAIL_LATENCY_TIMESERIES_SAMPLE_COUNT=0
H6B2_MECHANISM_TIMESERIES_FILE=${MECHANISM_TIMESERIES_FILE}
H6B2_MECHANISM_TIMESERIES_SAMPLE_COUNT=0
H6B2_RUNTIME_GUARD_FILE=${RUNTIME_GUARD_FILE}
H6B2_RUNTIME_GUARD_TIMESERIES_FILE=${RUNTIME_GUARD_TIMESERIES_FILE}
H6B2_RUNTIME_GUARD_PID_FILE=${RUNTIME_GUARD_PID_FILE}
H6B2_RUNTIME_GUARD_PID=${RUNTIME_GUARD_PID}
H6B2_RUNTIME_GUARD_ENABLED=${RUNTIME_GUARD_ENABLED}
H6B2_RUNTIME_GUARD_STATUS=${RUNTIME_GUARD_STATUS}
H6B2_RUNTIME_GUARD_SAMPLE_COUNT=${RUNTIME_GUARD_SAMPLE_COUNT}
H6B2_RUNTIME_GUARD_TRIGGERED=${RUNTIME_GUARD_TRIGGERED}
H6B2_RUNTIME_GUARD_REASON=${RUNTIME_GUARD_REASON}
H6B2_RUNTIME_GUARD_SUMMARY=$(runtime_guard_summary_value)
H6B2_TAIL_LATENCY_DRIFT_SUMMARY=insufficient_data
H6B2_RECOMMENDATION=KEEP_BLOCKED
tail_latency_timeseries_file=${TAIL_LATENCY_TIMESERIES_FILE}
tail_latency_timeseries_sample_count=0
mechanism_timeseries_file=${MECHANISM_TIMESERIES_FILE}
mechanism_timeseries_sample_count=0
runtime_guard_file=${RUNTIME_GUARD_FILE}
runtime_guard_timeseries_file=${RUNTIME_GUARD_TIMESERIES_FILE}
runtime_guard_pid_file=${RUNTIME_GUARD_PID_FILE}
runtime_guard_pid=${RUNTIME_GUARD_PID}
runtime_guard_enabled=${RUNTIME_GUARD_ENABLED}
runtime_guard_status=${RUNTIME_GUARD_STATUS}
runtime_guard_sample_count=${RUNTIME_GUARD_SAMPLE_COUNT}
runtime_guard_triggered=${RUNTIME_GUARD_TRIGGERED}
runtime_guard_reason=${RUNTIME_GUARD_REASON}
runtime_guard_summary=$(runtime_guard_summary_value)
tail_latency_drift_summary=insufficient_data
EOF_SINK_FAIL
  echo "[H6B2] ERROR: refusing to run because stdout/stderr sink resolves to /dev/null (stdout=${STDOUT_SINK_TARGET} stderr=${STDERR_SINK_TARGET})." >&2
  exit 65
fi

attach_launch_sinks
log "sink_preflight_ok stdout_target=${STDOUT_SINK_TARGET} stderr_target=${STDERR_SINK_TARGET}"
write_bootstrap_status 'PRECHECK' 'sink_preflight_ok'
if ! run_disk_space_preflight; then
  write_disk_preflight_blocked_decision
  write_bootstrap_status 'BLOCKED_ENV' 'disk_preflight_failed'
  echo "[H6B2] ERROR: disk preflight failed reason=${DISK_PREFLIGHT_REASON} required_kb=${DISK_PREFLIGHT_REQUIRED_KB} log_root_available_kb=${DISK_PREFLIGHT_LOG_ROOT_AVAILABLE_KB} local_wal_available_kb=${DISK_PREFLIGHT_LOCAL_WAL_AVAILABLE_KB} manifest_available_kb=${DISK_PREFLIGHT_MANIFEST_AVAILABLE_KB}" >&2
  exit 77
fi
write_bootstrap_status 'PRECHECK' 'disk_preflight_ok'
start_heartbeat_sidecar
write_bootstrap_status 'PRECHECK' 'heartbeat_started'
launch_watchdog
write_bootstrap_status 'PRECHECK' 'watchdog_started'

if [[ ! -x "${WORKER_BIN}" || ! -x "${RECOVER_BIN}" ]]; then
  echo "[H6B2] ERROR: required binaries missing (need worker='${WORKER_BIN}' and recover='${RECOVER_BIN}')." >&2
  exit 1
fi

if [[ "${AUTO_BUILD}" == '1' ]]; then
  write_bootstrap_status 'PRECHECK' 'build_started'
  log "preflight build start: cmake --build ${BUILD_DIR} -j${BUILD_JOBS}"
  cmake --build "${BUILD_DIR}" -j"${BUILD_JOBS}" > "${RUN_DIR}/preflight_build.out" 2>&1
  build_rc=$?
  if [[ "${build_rc}" -ne 0 ]]; then
    log "preflight build failed rc=${build_rc} (see ${RUN_DIR}/preflight_build.out)"
    finalize_and_exit 'BLOCKED_BUILD'
    exit 1
  fi
  log 'preflight build success'
fi

ulimit -n "${NOFILE_LIMIT}" >/dev/null 2>&1 || true
export TACHYON_LOCK_OBS_ENABLE=1

START_EPOCH="$(date +%s)"
START_UTC="$(date -u '+%Y-%m-%dT%H:%M:%SZ')"

ROUND=0
PASS_ROUNDS=0
FAIL_ROUNDS=0
CASE_FAILURES=0
RC77_HIT_COUNT=0
ENOSPC_BLOCKED_ENV_HIT=0
FINAL_SUCCESS_ROUND=0
LOCK_OBS_COUNT=0
LOCK_TIMEOUT_COUNT=0
FILE_CLOSE_PRECHECK_FAIL_TOTAL_COUNT=0
FILE_CLOSE_PRECHECK_FAIL_COUNT=0
ROUND_LOCK_OBS_COUNT=0
ROUND_LOCK_TIMEOUT_COUNT=0
ROUND_FILE_CLOSE_PRECHECK_FAIL_TOTAL_COUNT=0
ROUND_FILE_CLOSE_PRECHECK_FAIL_COUNT=0
LAST_WAIT_SAMPLE_SOURCE='none'
LAST_WAIT_SAMPLE_COUNT=0
LAST_BENCH_SAMPLE_SOURCE='none'
LAST_BENCH_SAMPLE_COUNT=0
LAST_TAIL_LATENCY_SAMPLE_SOURCE='none'
LAST_TAIL_LATENCY_SAMPLE_COUNT=0
LAST_MECHANISM_SAMPLE_SOURCE='none'
LAST_MECHANISM_SAMPLE_COUNT=0
POOL_TIMESERIES_ACTIVE=0
POOL_TIMESERIES_PID='UNSET'
POOL_TIMESERIES_SAMPLE_COUNT=0
POOL_TIMESERIES_SAMPLE_ERROR_COUNT=0
POOL_TIMESERIES_ABNORMAL_STATE_COUNT=0
POOL_TIMESERIES_ABNORMAL_STATE_SEEN=0
POOL_TIMESERIES_GATE_THROTTLED_COUNT=0
POOL_TIMESERIES_MAX_USED_PAGES=0
POOL_TIMESERIES_MIN_FREE_PAGES=0
POOL_TIMESERIES_MAX_DIRTY_PAGES=0
POOL_TIMESERIES_MAX_PINNED_PAGES=0
POOL_TIMESERIES_LAST_STATE='NA'
POOL_TIMESERIES_LAST_GATE_STATE='NA'
MECHANISM_TIMESERIES_SAMPLE_COUNT=0
MECHANISM_TIMESERIES_MAX_EVENT_READ_MISS_TOTAL=0
MECHANISM_TIMESERIES_MAX_RANGE_GET_REQUESTS=0
MECHANISM_TIMESERIES_MAX_RANGE_GET_BYTES=0
MECHANISM_TIMESERIES_MAX_RANGE_GET_AVG_BYTES=0
MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_SAMPLES=0
MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_SUM=0
MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_PEAK=0
MECHANISM_TIMESERIES_MAX_FILE_PENDING_REMOTE_COMMIT_PAGES=0
MECHANISM_TIMESERIES_MAX_FILE_PINNED_PAGES=0
MECHANISM_TIMESERIES_MAX_MPU_QUEUE_PENDING=0
MECHANISM_TIMESERIES_MAX_MPU_QUEUE_INFLIGHT=0
MECHANISM_TIMESERIES_MAX_MPU_QUEUE_PENDING_PEAK=0
MECHANISM_TIMESERIES_MAX_MPU_QUEUE_INFLIGHT_PEAK=0
MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_NONZERO_SAMPLES=0
MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_GE_2_SAMPLES=0
MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_GE_4_SAMPLES=0
MECHANISM_TIMESERIES_MAX_BACKPRESSURE_NOTIFY_OPEN_TOTAL=0
MECHANISM_TIMESERIES_MAX_BACKPRESSURE_ENTER_THROTTLED_TOTAL=0
MECHANISM_TIMESERIES_MAX_BACKPRESSURE_EXIT_THROTTLED_TOTAL=0
MECHANISM_TIMESERIES_MAX_BACKPRESSURE_WAIT_WAKEUP_TOTAL=0
MECHANISM_TIMESERIES_MAX_BACKPRESSURE_WAIT_TIMEOUT_TOTAL=0
MECHANISM_TIMESERIES_MAX_UPLOAD_PART_REQUESTS=0
MECHANISM_TIMESERIES_MAX_WRITE_AMPLIFICATION=0.000000
MECHANISM_TIMESERIES_MAX_DIRTY_WRITE_AMPLIFICATION=0.000000
MECHANISM_TIMESERIES_MAX_EMERGENCY_FINALIZE_TOTAL=0
MECHANISM_TIMESERIES_MAX_READ_MISS_POOL_PENDING=0
MECHANISM_TIMESERIES_MAX_READ_MISS_POOL_INFLIGHT=0
MECHANISM_TIMESERIES_MAX_READ_MISS_POOL_PENDING_PEAK=0
MECHANISM_TIMESERIES_MAX_READ_MISS_POOL_INFLIGHT_PEAK=0
MECHANISM_TIMESERIES_MAX_DISPATCHER_FSYNC_WAIT_PENDING_MS=0
MECHANISM_TIMESERIES_MAX_DISPATCHER_FSYNC_TOTAL_MS=0
MECHANISM_TIMESERIES_MAX_DISPATCHER_FILE_CLOSE_WAIT_PENDING_MS=0
MECHANISM_TIMESERIES_MAX_DISPATCHER_FILE_CLOSE_TOTAL_MS=0
MECHANISM_TIMESERIES_MAX_DISPATCHER_EVICTION_PRESSURE_MS=0
MECHANISM_TIMESERIES_LAST_GATE_STATE='NA'
WAIT_WORKER_LOG_LAST_LINE=0
MECHANISM_WORKER_LOG_LAST_LINE=0
RUNTIME_GUARD_MECHANISM_WORKER_LOG_LAST_LINE=0
LAST_CASE='NA'
LAST_RC='NA'
LAST_CLASS='INIT'
LAST_LOG='NA'
LAST_EVENT='initialized'

log "run_id=${RUN_ID} target_sec=${TARGET_SEC} case_set=${CASE_SET} case_attempts=${CASE_MAX_ATTEMPTS} exec_model=${EXEC_MODEL} bench_workload=${SINGLE_SESSION_BENCH_WORKLOAD} bench_total_bytes=${SINGLE_SESSION_BENCH_TOTAL_BYTES} bench_io_size_bytes=${SINGLE_SESSION_BENCH_IO_SIZE_BYTES:-NA} bench_prefill_io_size_bytes=${SINGLE_SESSION_BENCH_PREFILL_IO_SIZE_BYTES:-NA} bench_prefill_fsync_interval_ops=${SINGLE_SESSION_BENCH_PREFILL_FSYNC_INTERVAL_OPS:-default} bench_fsync_interval_ops=${SINGLE_SESSION_BENCH_FSYNC_INTERVAL_OPS:-default} bench_op_sleep_us=${SINGLE_SESSION_BENCH_OP_SLEEP_US:-0} bench_skip_prefill_final_fsync=${SINGLE_SESSION_BENCH_SKIP_PREFILL_FINAL_FSYNC} bench_duration_sec=${SINGLE_SESSION_BENCH_DURATION_SEC:-NA} bench_timeout_sec=${SINGLE_SESSION_BENCH_TIMEOUT} bp_wait_timeout_ms=${BP_WAIT_TIMEOUT_MS} shim_read_miss_timeout_ms=${SHIM_READ_MISS_TIMEOUT_MS} fault_inject_schedule=${FAULT_INJECT_SCHEDULE_CSV}"
log "run_dir=${RUN_DIR}"

guard_exec_model_contract
guard_rc=$?
if [[ "${guard_rc}" -ne 0 ]]; then
  exit "${guard_rc}"
fi

write_status 'RUNNING' 'initialized'

if ! longrun_durable_store_preflight; then
  LAST_CASE='longrun_durable_store_preflight'
  LAST_LOG="${TRACE_LOG}"
  LAST_CLASS='BLOCKED_ENV'
  LAST_RC=77
  write_status 'RUNNING' 'durable_store_preflight_failed'
  finalize_and_exit 'BLOCKED_ENV'
  exit 77
fi
write_status 'RUNNING' 'durable_store_preflight_ok'

if [[ "${EXEC_MODEL}" == 'short_matrix_loop' ]]; then
  write_pool_timeseries_shm_name "${TACHYON_SHM_NAME:-UNSET}"
  start_pool_timeseries_sidecar
fi

if [[ "${EXEC_MODEL}" == 'short_matrix_loop' ]]; then
  log '__H6B2_EXEC_MODEL=short_matrix_loop'
  log '__H6B2_SHORT_LOOP_SERIAL_CASE_EXECUTION=1'
  log '__H6B2_SHORT_LOOP_PURPOSE=preflight_precheck_only'

  while true; do
    now_epoch="$(date +%s)"
    elapsed=$((now_epoch - START_EPOCH))
    target_reached=0
    if (( elapsed >= TARGET_SEC )); then
      target_reached=1
    fi

    ROUND=$((ROUND + 1))
    round_ok=1
    log "round=${ROUND} start elapsed_sec=${elapsed} target_reached=${target_reached} model=short_matrix_loop"
    write_status 'RUNNING' "round=${ROUND}:start"
    emit_tmp_usage_markers "short_loop_round_${ROUND}"

    for i in "${!CASE_NAMES[@]}"; do
      name="${CASE_NAMES[$i]}"
      timeout_sec="${CASE_TIMEOUTS[$i]}"
      cmd="${CASE_CMDS[$i]}"
      if ! run_case_with_retries "${name}" "${timeout_sec}" "${cmd}"; then
        round_ok=0
        CASE_FAILURES=$((CASE_FAILURES + 1))
        log "round=${ROUND} case=${name} failed after retries"
      fi
    done

    collect_wait_samples
    collect_round_lock_health
    collect_benchmark_samples
    collect_mechanism_samples
    if (( ROUND_FILE_CLOSE_PRECHECK_FAIL_COUNT > 0 )); then
      round_ok=0
      LAST_CLASS='LOCK_TIMEOUT'
      log "round=${ROUND} model=short_matrix_loop gate=fail reason=file_close_precheck_unresolved_timeout_or_fail count=${ROUND_FILE_CLOSE_PRECHECK_FAIL_COUNT}"
    fi

    if (( round_ok == 1 )); then
      PASS_ROUNDS=$((PASS_ROUNDS + 1))
      log "round=${ROUND} result=PASS"
    else
      FAIL_ROUNDS=$((FAIL_ROUNDS + 1))
      log "round=${ROUND} result=FAIL"
    fi
    write_status 'RUNNING' "round=${ROUND}:done:ok=${round_ok}"

    now_epoch="$(date +%s)"
    elapsed=$((now_epoch - START_EPOCH))
    if (( elapsed >= TARGET_SEC )) && (( round_ok == 1 )); then
      FINAL_SUCCESS_ROUND=1
      break
    fi

    if (( elapsed >= TARGET_SEC )) && (( round_ok != 1 )); then
      if [[ "${LAST_CLASS}" == 'BLOCKED_ENV' ]]; then
        log 'target reached with BLOCKED_ENV failure; ending short loop'
        break
      fi
      if [[ "${LAST_CLASS}" == 'LOCK_TIMEOUT' ]]; then
        log 'target reached with LOCK_TIMEOUT gate failure; ending short loop as KEEP_BLOCKED'
        break
      fi
      log 'target reached but latest round failed; continuing until first clean round passes'
    fi

    sleep "${ROUND_COOLDOWN_SEC}"
  done

  if [[ "${FINAL_SUCCESS_ROUND}" -eq 1 ]]; then
    finalize_and_exit 'COMPLETED'
    exit 0
  fi

  if [[ "${LAST_CLASS}" == 'BLOCKED_ENV' || "${ENOSPC_BLOCKED_ENV_HIT}" -eq 1 ]]; then
    finalize_and_exit 'BLOCKED_ENV'
    exit 77
  fi

  finalize_and_exit 'KEEP_BLOCKED'
  exit 1
fi

if run_single_session_soak; then
  finalize_and_exit 'COMPLETED'
  exit 0
fi

if [[ "${LAST_CLASS}" == 'BLOCKED_ENV' || "${ENOSPC_BLOCKED_ENV_HIT}" -eq 1 ]]; then
  finalize_and_exit 'BLOCKED_ENV'
  exit 77
fi

finalize_and_exit 'KEEP_BLOCKED'
exit 1
