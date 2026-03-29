#!/usr/bin/env bash
set -u -o pipefail
set +e

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "${ROOT_DIR}"

if [[ ! -f "tachyon.env" ]]; then
  echo "[H6B2-SUP] ERROR: tachyon.env not found at project root." >&2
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
      echo "[H6B2-SUP] ERROR: output root must not be on tmpfs or a memory-backed disk (path=${path}; ${reason})" >&2
      exit 2
      ;;
    *)
      echo "[H6B2-SUP] ERROR: failed to inspect output root mount (path=${path}; ${reason:-unknown error})" >&2
      exit 2
      ;;
  esac
}

TOTAL_TARGET_SEC="${H6B2_SUP_TARGET_SEC:-36000}"
CASE_SET="${H6B2_CASE_SET:-full}"
CASE_MAX_ATTEMPTS="${H6B2_CASE_MAX_ATTEMPTS:-3}"
STRESS_ROUNDS="${H6B2_STRESS_ROUNDS:-5}"
ROUND_COOLDOWN_SEC="${H6B2_ROUND_COOLDOWN_SEC:-2}"
NOFILE_LIMIT="${H6B2_NOFILE_LIMIT:-65535}"
AUTO_BUILD="${H6B2_SUP_AUTO_BUILD:-1}"
BUILD_JOBS="${H6B2_BUILD_JOBS:-4}"
RUN_PURPOSE="${H6B2_RUN_PURPOSE:-preflight_precheck}"
EXEC_MODEL="${H6B2_EXEC_MODEL:-short_matrix_loop}"

RUN_TS="$(date +%Y%m%d_%H%M%S)"
SUP_RUN_ID="${H6B2_SUP_RUN_ID:-h6b2_super_${RUN_TS}_$$_${RANDOM}}"
SUP_ROOT="${H6B2_SUP_LOG_ROOT:-${ROOT_DIR}/tmp/tachyon_h6b2_10h_supervised}"
SUP_ROOT="$(resolve_path "${SUP_ROOT}")"
ensure_output_root_not_memory_backed "${SUP_ROOT}"
WINDOW_LOG_ROOT="${H6B2_LOG_ROOT:-${ROOT_DIR}/tmp/tachyon_h6b2_10h}"
WINDOW_LOG_ROOT="$(resolve_path "${WINDOW_LOG_ROOT}")"
SUP_DIR="${SUP_ROOT}/${SUP_RUN_ID}"
mkdir -p "${SUP_DIR}"

TRACE_LOG="${SUP_DIR}/trace.log"
STATUS_FILE="${SUP_DIR}/status.env"
DECISION_FILE="${SUP_DIR}/decision.out"
PID_FILE="${SUP_DIR}/controller.pid"
SEGMENT_LIST="${SUP_DIR}/segments.log"
echo "$$" > "${PID_FILE}"
touch "${TRACE_LOG}" "${SEGMENT_LIST}"

log() {
  local msg="$1"
  local ts
  ts="$(date '+%Y-%m-%d %H:%M:%S %Z')"
  echo "[${ts}] ${msg}" | tee -a "${TRACE_LOG}"
}

emit_supervised_guard_reject() {
  local reason="$1"
  log '__H6B2_SUPERVISED_GUARD_REJECT=1'
  log "__H6B2_SUPERVISED_GUARD_REASON=${reason}"
  log "__H6B2_SUPERVISED_EXEC_MODEL=${EXEC_MODEL}"
  log "__H6B2_SUPERVISED_RUN_PURPOSE=${RUN_PURPOSE}"
  cat > "${DECISION_FILE}" <<EOF_GUARD
H6B2_SUP_EXEC_MODEL=${EXEC_MODEL}
H6B2_SUP_RUN_PURPOSE=${RUN_PURPOSE}
H6B2_SUP_MODEL_GUARD_OK=0
H6B2_SUP_MODEL_GUARD_REASON=${reason}
H6B2_SUP_RECOMMENDATION=KEEP_BLOCKED
EOF_GUARD
  exit 64
}

if [[ "${RUN_PURPOSE}" != 'preflight_precheck' ]]; then
  emit_supervised_guard_reject 'supervised_wrapper_is_preflight_precheck_only'
fi

if [[ "${EXEC_MODEL}" != 'short_matrix_loop' ]]; then
  emit_supervised_guard_reject 'segment_restart_breaks_single_session_soak'
fi

log '__H6B2_SUPERVISED_MODEL_GUARD_OK=1'
log '__H6B2_SUPERVISED_ALLOWED_CONTEXT=preflight_precheck'

extract_decision_value() {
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

write_status() {
  local state="$1"
  local last_event="$2"
  local now elapsed remaining
  now="$(date +%s)"
  elapsed=$((now - START_EPOCH))
  remaining=$((TOTAL_TARGET_SEC - elapsed))
  if (( remaining < 0 )); then
    remaining=0
  fi

  cat > "${STATUS_FILE}.tmp" <<EOF
SUP_RUN_ID=${SUP_RUN_ID}
STATE=${state}
START_EPOCH=${START_EPOCH}
START_UTC=${START_UTC}
TARGET_SEC=${TOTAL_TARGET_SEC}
ELAPSED_SEC=${elapsed}
REMAINING_SEC=${remaining}
SEGMENT_COUNT=${SEGMENT_COUNT}
LAST_SEGMENT_RUN_ID=${LAST_SEGMENT_RUN_ID}
LAST_SEGMENT_RC=${LAST_SEGMENT_RC}
LAST_EVENT=${last_event}
EOF
  mv "${STATUS_FILE}.tmp" "${STATUS_FILE}"
}

abort_handler() {
  log "received termination signal, controller aborted"
  write_status "ABORTED" "terminated_by_signal"
  cat > "${DECISION_FILE}" <<EOF
H6B2_SUP_RUN_ID=${SUP_RUN_ID}
H6B2_SUP_STATE=ABORTED
EOF
  exit 130
}
trap abort_handler INT TERM

require_cmd() {
  local name="$1"
  if ! command -v "${name}" >/dev/null 2>&1; then
    echo "[H6B2-SUP] ERROR: command not found: ${name}" >&2
    exit 1
  fi
}

require_cmd bash
require_cmd cmake
require_cmd timeout
require_cmd awk
require_cmd grep

if [[ "${AUTO_BUILD}" == "1" ]]; then
  log "preflight build start: cmake --build build -j${BUILD_JOBS}"
  cmake --build build -j"${BUILD_JOBS}" > "${SUP_DIR}/preflight_build.out" 2>&1
  build_rc=$?
  if [[ "${build_rc}" -ne 0 ]]; then
    log "preflight build failed rc=${build_rc}"
    write_status "FAILED" "build_failed"
    cat > "${DECISION_FILE}" <<EOF
H6B2_SUP_RUN_ID=${SUP_RUN_ID}
H6B2_SUP_STATE=BLOCKED_BUILD
H6B2_SUP_BUILD_RC=${build_rc}
EOF
    exit 1
  fi
  log "preflight build success"
fi

START_EPOCH="$(date +%s)"
START_UTC="$(date -u '+%Y-%m-%dT%H:%M:%SZ')"
SEGMENT_COUNT=0
LAST_SEGMENT_RUN_ID="NA"
LAST_SEGMENT_RC="NA"
SUP_LOCK_WAIT_SAMPLE_COUNT=0
SUP_LOCK_WAIT_P50_MS=NA
SUP_LOCK_WAIT_P95_MS=NA
SUP_LOCK_WAIT_P99_MS=NA
SUP_LOCK_WAIT_P999_MS=NA
SUP_LOCK_TIMEOUT_OR_FAIL_COUNT=0
SUP_LOCK_TIMEOUT_OR_FAIL_RATE_PPM=0
SUP_FILE_CLOSE_PRECHECK_FAIL_TOTAL_COUNT=0
SUP_FILE_CLOSE_PRECHECK_FAIL_UNRESOLVED_COUNT=0
SUP_BENCH_SAMPLE_COUNT=0
SUP_BENCH_READ_MBPS=0
SUP_BENCH_WRITE_MBPS=0
SUP_BENCH_READ_IOPS=0
SUP_BENCH_WRITE_IOPS=0
SUP_LOCK_WAIT_SOURCE=none
SUP_BENCH_SOURCE=none
SUP_SEGMENT_RECOMMENDATION=INCOMPLETE

write_status "RUNNING" "initialized"
log "controller start run_id=${SUP_RUN_ID} target_sec=${TOTAL_TARGET_SEC}"
log "controller dir=${SUP_DIR}"

while true; do
  now_epoch="$(date +%s)"
  elapsed=$((now_epoch - START_EPOCH))
  remaining=$((TOTAL_TARGET_SEC - elapsed))
  if (( remaining <= 0 )); then
    break
  fi

  SEGMENT_COUNT=$((SEGMENT_COUNT + 1))
  segment_ts="$(date +%Y%m%d_%H%M%S)"
  segment_run_id="${SUP_RUN_ID}_seg${SEGMENT_COUNT}_${segment_ts}"
  segment_launcher_log="${SUP_DIR}/segment_${SEGMENT_COUNT}_launcher.log"
  LAST_SEGMENT_RUN_ID="${segment_run_id}"
  LAST_SEGMENT_RC="RUNNING"
  write_status "RUNNING" "segment=${SEGMENT_COUNT} start remaining=${remaining}"

  log "launch segment=${SEGMENT_COUNT} run_id=${segment_run_id} remaining_sec=${remaining}"
  echo "SEGMENT=${SEGMENT_COUNT} RUN_ID=${segment_run_id} START_EPOCH=${now_epoch} REMAINING_AT_START=${remaining}" >> "${SEGMENT_LIST}"

  env \
    H6B2_RUN_ID="${segment_run_id}" \
    H6B2_TARGET_SEC="${remaining}" \
    H6B2_CASE_SET="${CASE_SET}" \
    H6B2_RUN_PURPOSE="${RUN_PURPOSE}" \
    H6B2_EXEC_MODEL="${EXEC_MODEL}" \
    H6B2_CASE_MAX_ATTEMPTS="${CASE_MAX_ATTEMPTS}" \
    H6B2_STRESS_ROUNDS="${STRESS_ROUNDS}" \
    H6B2_ROUND_COOLDOWN_SEC="${ROUND_COOLDOWN_SEC}" \
    H6B2_NOFILE_LIMIT="${NOFILE_LIMIT}" \
    H6B2_AUTO_BUILD=0 \
    H6B2_LOG_ROOT="${WINDOW_LOG_ROOT}" \
    bash tests/scripts/run_h6b2_10h_window.sh > "${segment_launcher_log}" 2>&1
  seg_rc=$?

  LAST_SEGMENT_RC="${seg_rc}"
  write_status "RUNNING" "segment=${SEGMENT_COUNT} rc=${seg_rc}"
  log "segment=${SEGMENT_COUNT} run_id=${segment_run_id} exit_rc=${seg_rc}"
  echo "SEGMENT=${SEGMENT_COUNT} RUN_ID=${segment_run_id} END_EPOCH=$(date +%s) RC=${seg_rc}" >> "${SEGMENT_LIST}"

  segment_decision="${WINDOW_LOG_ROOT}/${segment_run_id}/decision.out"
  if [[ -f "${segment_decision}" ]]; then
    SUP_LOCK_WAIT_SAMPLE_COUNT="$(extract_decision_value "${segment_decision}" "lock_wait_sample_count" "0")"
    SUP_LOCK_WAIT_SOURCE="$(extract_decision_value "${segment_decision}" "lock_wait_sample_source" "none")"
    SUP_LOCK_WAIT_P50_MS="$(extract_decision_value "${segment_decision}" "lock_wait_p50_ms" "NA")"
    SUP_LOCK_WAIT_P95_MS="$(extract_decision_value "${segment_decision}" "lock_wait_p95_ms" "NA")"
    SUP_LOCK_WAIT_P99_MS="$(extract_decision_value "${segment_decision}" "lock_wait_p99_ms" "NA")"
    SUP_LOCK_WAIT_P999_MS="$(extract_decision_value "${segment_decision}" "lock_wait_p999_ms" "NA")"
    SUP_LOCK_TIMEOUT_OR_FAIL_COUNT="$(extract_decision_value "${segment_decision}" "lock_timeout_or_fail_count" "0")"
    SUP_LOCK_TIMEOUT_OR_FAIL_RATE_PPM="$(extract_decision_value "${segment_decision}" "lock_timeout_or_fail_rate_ppm" "0")"
    SUP_FILE_CLOSE_PRECHECK_FAIL_TOTAL_COUNT="$(extract_decision_value "${segment_decision}" "file_close_precheck_fail_total_count" "0")"
    SUP_FILE_CLOSE_PRECHECK_FAIL_UNRESOLVED_COUNT="$(extract_decision_value "${segment_decision}" "file_close_precheck_fail_unresolved_count" "0")"
    SUP_BENCH_SAMPLE_COUNT="$(extract_decision_value "${segment_decision}" "bench_sample_count" "0")"
    SUP_BENCH_SOURCE="$(extract_decision_value "${segment_decision}" "bench_sample_source" "none")"
    SUP_BENCH_READ_MBPS="$(extract_decision_value "${segment_decision}" "bench_read_mbps" "0")"
    SUP_BENCH_WRITE_MBPS="$(extract_decision_value "${segment_decision}" "bench_write_mbps" "0")"
    SUP_BENCH_READ_IOPS="$(extract_decision_value "${segment_decision}" "bench_read_iops" "0")"
    SUP_BENCH_WRITE_IOPS="$(extract_decision_value "${segment_decision}" "bench_write_iops" "0")"
    SUP_SEGMENT_RECOMMENDATION="$(extract_decision_value "${segment_decision}" "H6B2_RECOMMENDATION" "INCOMPLETE")"

    if grep -q '^H6B2_WINDOW_OK=1$' "${segment_decision}" && \
       grep -q '^H6B2_FINAL_SUCCESS_ROUND=1$' "${segment_decision}" && \
       [[ "${SUP_SEGMENT_RECOMMENDATION}" == "COMPLETED" ]] && \
       (( SUP_LOCK_WAIT_SAMPLE_COUNT > 0 )) && \
       (( SUP_BENCH_SAMPLE_COUNT > 0 )); then
      now_epoch="$(date +%s)"
      elapsed=$((now_epoch - START_EPOCH))
      if (( elapsed >= TOTAL_TARGET_SEC )); then
        log "segment=${SEGMENT_COUNT} satisfied window target and nonzero sample gate"
        break
      fi
    fi
    log "segment=${SEGMENT_COUNT} decision_gate lock_wait_source=${SUP_LOCK_WAIT_SOURCE} lock_wait_count=${SUP_LOCK_WAIT_SAMPLE_COUNT} bench_source=${SUP_BENCH_SOURCE} bench_count=${SUP_BENCH_SAMPLE_COUNT} recommendation=${SUP_SEGMENT_RECOMMENDATION}"
  fi

  now_epoch="$(date +%s)"
  elapsed=$((now_epoch - START_EPOCH))
  if (( elapsed >= TOTAL_TARGET_SEC )); then
    break
  fi

  log "segment=${SEGMENT_COUNT} ended before full window or without final success proof; restarting with remaining budget"
  sleep 3
done

END_EPOCH="$(date +%s)"
END_UTC="$(date -u '+%Y-%m-%dT%H:%M:%SZ')"
TOTAL_DURATION=$((END_EPOCH - START_EPOCH))
WINDOW_OK=0
SUP_NONZERO_GATE_ENFORCED=1
SUP_NONZERO_GATE_HIT=0
SUP_FINAL_RECOMMENDATION="INCOMPLETE"
if (( TOTAL_DURATION >= TOTAL_TARGET_SEC )); then
  WINDOW_OK=1
fi
if (( SUP_LOCK_WAIT_SAMPLE_COUNT == 0 || SUP_BENCH_SAMPLE_COUNT == 0 )); then
  SUP_NONZERO_GATE_HIT=1
fi
if (( WINDOW_OK == 1 )); then
  SUP_FINAL_RECOMMENDATION="COMPLETED"
fi
if (( SUP_NONZERO_GATE_HIT == 1 )); then
  SUP_FINAL_RECOMMENDATION="KEEP_BLOCKED"
fi

write_status "COMPLETED" "done"
cat > "${DECISION_FILE}" <<EOF
H6B2_SUP_RUN_ID=${SUP_RUN_ID}
H6B2_SUP_START_UTC=${START_UTC}
H6B2_SUP_END_UTC=${END_UTC}
H6B2_SUP_TARGET_SEC=${TOTAL_TARGET_SEC}
H6B2_SUP_DURATION_SEC=${TOTAL_DURATION}
H6B2_SUP_WINDOW_OK=${WINDOW_OK}
H6B2_SUP_SEGMENT_COUNT=${SEGMENT_COUNT}
H6B2_SUP_LAST_SEGMENT_RUN_ID=${LAST_SEGMENT_RUN_ID}
H6B2_SUP_LAST_SEGMENT_RC=${LAST_SEGMENT_RC}
H6B2_SUP_LOCK_WAIT_SAMPLE_COUNT=${SUP_LOCK_WAIT_SAMPLE_COUNT}
H6B2_SUP_LOCK_WAIT_SOURCE=${SUP_LOCK_WAIT_SOURCE}
H6B2_SUP_LOCK_WAIT_P50_MS=${SUP_LOCK_WAIT_P50_MS}
H6B2_SUP_LOCK_WAIT_P95_MS=${SUP_LOCK_WAIT_P95_MS}
H6B2_SUP_LOCK_WAIT_P99_MS=${SUP_LOCK_WAIT_P99_MS}
H6B2_SUP_LOCK_WAIT_P999_MS=${SUP_LOCK_WAIT_P999_MS}
H6B2_SUP_LOCK_TIMEOUT_OR_FAIL_COUNT=${SUP_LOCK_TIMEOUT_OR_FAIL_COUNT}
H6B2_SUP_LOCK_TIMEOUT_OR_FAIL_RATE_PPM=${SUP_LOCK_TIMEOUT_OR_FAIL_RATE_PPM}
H6B2_SUP_FILE_CLOSE_PRECHECK_FAIL_TOTAL_COUNT=${SUP_FILE_CLOSE_PRECHECK_FAIL_TOTAL_COUNT}
H6B2_SUP_FILE_CLOSE_PRECHECK_FAIL_UNRESOLVED_COUNT=${SUP_FILE_CLOSE_PRECHECK_FAIL_UNRESOLVED_COUNT}
H6B2_SUP_BENCH_SAMPLE_COUNT=${SUP_BENCH_SAMPLE_COUNT}
H6B2_SUP_BENCH_SOURCE=${SUP_BENCH_SOURCE}
H6B2_SUP_BENCH_READ_MBPS=${SUP_BENCH_READ_MBPS}
H6B2_SUP_BENCH_WRITE_MBPS=${SUP_BENCH_WRITE_MBPS}
H6B2_SUP_BENCH_READ_IOPS=${SUP_BENCH_READ_IOPS}
H6B2_SUP_BENCH_WRITE_IOPS=${SUP_BENCH_WRITE_IOPS}
H6B2_SUP_NONZERO_GATE_ENFORCED=${SUP_NONZERO_GATE_ENFORCED}
H6B2_SUP_NONZERO_GATE_HIT=${SUP_NONZERO_GATE_HIT}
H6B2_SUP_SEGMENT_RECOMMENDATION=${SUP_SEGMENT_RECOMMENDATION}
H6B2_SUP_RECOMMENDATION=${SUP_FINAL_RECOMMENDATION}
EOF

log "controller completed duration_sec=${TOTAL_DURATION} window_ok=${WINDOW_OK} segments=${SEGMENT_COUNT} recommendation=${SUP_FINAL_RECOMMENDATION} nonzero_gate_hit=${SUP_NONZERO_GATE_HIT}"
log "artifacts: status=${STATUS_FILE} decision=${DECISION_FILE} segment_list=${SEGMENT_LIST}"
exit 0
