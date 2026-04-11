#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "${ROOT_DIR}"

if [[ -f "${ROOT_DIR}/tachyon.env" ]]; then
  set -a
  # shellcheck disable=SC1091
  source "${ROOT_DIR}/tachyon.env" >/dev/null 2>&1
  set +a
fi

log() {
  printf '%s %s\n' '[LT2_GATE]' "$*" >&2
}

fail() {
  log "ERROR: $*"
  exit 1
}

usage() {
  cat <<'EOF'
Usage: bash tests/scripts/run_lt2_historical_gate.sh [options]

Options:
  --output-dir <path>          Exact output directory for single-run mode (`--repeat 1` only).
  --output-root <path>         Root directory for repeated LT2 historical-gate runs.
  --run-id-prefix <prefix>     Stable prefix used to derive per-run run_id values.
  --repeat <n>                 Number of consecutive runs required. Default: 1.
  --profile-target-sec <sec>   Per-profile target seconds. Default: 300.
  --sample-interval-sec <sec>  External sample interval passed to the LT2 runner. Default: 10.
  --fd-interval-sec <sec>      External FD sample interval passed to the LT2 runner. Default: 20.
  --help                       Show this message.

Short contract lane pinned by this wrapper:
  >SHM mixed read50/write50
  TACHYON_SHIM_SYNC_WAIT_TIMEOUT_MS=30000
  No extra TACHYON_SHIM_READ_MISS_TIMEOUT_MS override is applied here.
EOF
}

is_uint() {
  [[ "$1" =~ ^[0-9]+$ ]]
}

read_env_key() {
  local env_file="$1"
  local key="$2"
  [[ -f "${env_file}" ]] || return 1
  python3 - "${env_file}" "${key}" <<'PY'
import pathlib
import sys

env_path = pathlib.Path(sys.argv[1])
key = sys.argv[2]
for raw_line in env_path.read_text(encoding='utf-8').splitlines():
    if not raw_line or raw_line.startswith('#') or '=' not in raw_line:
        continue
    cur_key, value = raw_line.split('=', 1)
    if cur_key == key:
        print(value)
        raise SystemExit(0)
raise SystemExit(1)
PY
}

publish_file_atomically() {
  local src="$1"
  local dest="$2"
  local tmp="${dest}.tmp.$$"
  cp "${src}" "${tmp}"
  mv -f "${tmp}" "${dest}"
}

publish_symlink_atomically() {
  local target="$1"
  local link_path="$2"
  local tmp_link="${link_path}.tmp.$$"
  rm -f "${tmp_link}"
  ln -s "${target}" "${tmp_link}"
  mv -Tf "${tmp_link}" "${link_path}"
}

RUNNER="tests/scripts/run_lt2_w5_longtest.py"
OUTPUT_DIR=''
OUTPUT_ROOT="${ROOT_DIR}/.tachyon-validation/longtests/lt2_historical_gate"
RUN_ID_PREFIX='lt2_historical_gate'
REPEAT=1
PROFILE_TARGET_SEC=300
SAMPLE_INTERVAL_SEC=10
FD_INTERVAL_SEC=20

while [[ $# -gt 0 ]]; do
  case "$1" in
    --output-dir)
      [[ $# -ge 2 ]] || fail "--output-dir requires a value"
      OUTPUT_DIR="$2"
      shift 2
      ;;
    --output-root)
      [[ $# -ge 2 ]] || fail "--output-root requires a value"
      OUTPUT_ROOT="$2"
      shift 2
      ;;
    --run-id-prefix)
      [[ $# -ge 2 ]] || fail "--run-id-prefix requires a value"
      RUN_ID_PREFIX="$2"
      shift 2
      ;;
    --repeat)
      [[ $# -ge 2 ]] || fail "--repeat requires a value"
      REPEAT="$2"
      shift 2
      ;;
    --profile-target-sec)
      [[ $# -ge 2 ]] || fail "--profile-target-sec requires a value"
      PROFILE_TARGET_SEC="$2"
      shift 2
      ;;
    --sample-interval-sec)
      [[ $# -ge 2 ]] || fail "--sample-interval-sec requires a value"
      SAMPLE_INTERVAL_SEC="$2"
      shift 2
      ;;
    --fd-interval-sec)
      [[ $# -ge 2 ]] || fail "--fd-interval-sec requires a value"
      FD_INTERVAL_SEC="$2"
      shift 2
      ;;
    --help|-h)
      usage
      exit 0
      ;;
    *)
      fail "unknown argument: $1"
      ;;
  esac
done

for value_name in REPEAT PROFILE_TARGET_SEC SAMPLE_INTERVAL_SEC FD_INTERVAL_SEC; do
  value="${!value_name}"
  if ! is_uint "${value}" || (( value <= 0 )); then
    fail "${value_name} must be a positive integer (got '${value}')"
  fi
done

if [[ -n "${OUTPUT_DIR}" ]] && (( REPEAT != 1 )); then
  fail "--output-dir only supports --repeat 1"
fi

ARTIFACT_LAYOUT='direct'
SESSION_ROOT=''
WORK_SUMMARY_ROOT=''
WORK_SUMMARY_TSV=''
WORK_SUMMARY_ENV=''
PUBLISHED_SUMMARY_TSV=''
PUBLISHED_SUMMARY_ENV=''
LATEST_LINK=''

if [[ -n "${OUTPUT_DIR}" ]]; then
  WORK_SUMMARY_ROOT="${OUTPUT_DIR}"
  PUBLISHED_SUMMARY_TSV="${OUTPUT_DIR}/historical_gate_summary.tsv"
  PUBLISHED_SUMMARY_ENV="${OUTPUT_DIR}/historical_gate.env"
  WORK_SUMMARY_TSV="${PUBLISHED_SUMMARY_TSV}"
  WORK_SUMMARY_ENV="${PUBLISHED_SUMMARY_ENV}"
else
  ARTIFACT_LAYOUT='sessionized'
  mkdir -p "${OUTPUT_ROOT}" "${OUTPUT_ROOT}/sessions"
  session_stamp="$(date -u '+%Y%m%dT%H%M%SZ')"
  SESSION_ROOT="$(mktemp -d "${OUTPUT_ROOT}/sessions/${RUN_ID_PREFIX}_${session_stamp}_XXXXXX")"
  WORK_SUMMARY_ROOT="${SESSION_ROOT}"
  WORK_SUMMARY_TSV="${SESSION_ROOT}/historical_gate_summary.tsv"
  WORK_SUMMARY_ENV="${SESSION_ROOT}/historical_gate.env"
  PUBLISHED_SUMMARY_TSV="${OUTPUT_ROOT}/historical_gate_summary.tsv"
  PUBLISHED_SUMMARY_ENV="${OUTPUT_ROOT}/historical_gate.env"
  LATEST_LINK="${OUTPUT_ROOT}/latest"
fi
mkdir -p "${WORK_SUMMARY_ROOT}"

printf '%s\n' $'run_index\trun_id\trc\trunner_status\trun_status\tround1_pass\twait_page_ready_timeout_absent\tconnection_timeout_absent\tduration_limit_present\tpressure_liveness_ok\tpressure_terminal_bounded\tpressure_metrics_present\tpressure_queue_signal_present\tpressure_throttled_signal_present\tpressure_metadata_preserved\tcapacity_admission_ok\tcapacity_runtime_safe\tcapacity_comparable_run_ok\tcapacity_gate_ready\tgate_pass\trun_dir\tpressure_liveness_status\tpressure_terminal_outcome\tpressure_gate_throttled_count\tpressure_enter_throttled_total\tpressure_exit_throttled_total\tpressure_wait_wakeup_total\tpressure_wait_timeout_total\tpressure_queue_pending_max\tpressure_queue_inflight_max\tcapacity_comparable_run_status\tcapacity_blocking_stage\tcapacity_blocking_reason\trunner_failure_class\trunner_failure_stage\trunner_failure_signature\trunner_failure_rc\trunner_failure_source\trunner_failure_reason' > "${WORK_SUMMARY_TSV}"

export TACHYON_SHIM_SYNC_WAIT_TIMEOUT_MS=30000

pass_count=0
fail_count=0
blocked_count=0
all_pass=1
last_blocked_runner_failure_class=''
last_blocked_runner_failure_stage=''
last_blocked_runner_failure_signature=''
last_blocked_runner_failure_rc=''
last_blocked_runner_failure_source=''
last_blocked_runner_failure_reason=''
last_blocked_pressure_liveness_status=''
last_blocked_pressure_terminal_outcome=''
last_blocked_pressure_wait_timeout_total=''

for (( run_index = 1; run_index <= REPEAT; run_index++ )); do
  if [[ -n "${OUTPUT_DIR}" ]]; then
    run_id="${RUN_ID_PREFIX}"
    run_dir="${OUTPUT_DIR}"
  else
    printf -v run_suffix '%02d' "${run_index}"
    run_id="${RUN_ID_PREFIX}_${run_suffix}"
    run_dir="${WORK_SUMMARY_ROOT}/${run_id}"
  fi
  stdout_log="${run_dir}.wrapper.stdout.log"
  stderr_log="${run_dir}.wrapper.stderr.log"
  mkdir -p "${run_dir}"

  log "run_index=${run_index} run_id=${run_id} output_dir=${run_dir}"
  set +e
  python3 "${RUNNER}" \
    --output-dir "${run_dir}" \
    --run-id "${run_id}" \
    --profile-target-sec "${PROFILE_TARGET_SEC}" \
    --sample-interval-sec "${SAMPLE_INTERVAL_SEC}" \
    --fd-interval-sec "${FD_INTERVAL_SEC}" \
    --mixed-read-pcts '50' \
    --profile-scope gt_shm \
    --lt-shm-ratio-pct 50 \
    --gt-shm-ratio-pct 150 >"${stdout_log}" 2>"${stderr_log}"
  rc=$?
  set -e

  matrix_stdout_log="${run_dir}/matrix_runner.stdout.log"
  runner_decision_file="${run_dir}/decision.out"
  bench_log="$(find "${run_dir}" -type f -name 'round_*_single_session_bench.log' | sort | tail -n 1 || true)"

  round1_pass=0
  wait_page_ready_timeout_absent=0
  connection_timeout_absent=0
  duration_limit_present=0
  gate_pass=0
  manifest_truth_ready=0
  runner_status=''
  runner_failure_class=''
  runner_failure_stage=''
  runner_failure_signature=''
  runner_failure_rc=''
  runner_failure_source=''
  runner_failure_reason=''
  pressure_liveness_status=''
  pressure_terminal_outcome=''
  pressure_gate_throttled_count=''
  pressure_enter_throttled_total=''
  pressure_exit_throttled_total=''
  pressure_wait_wakeup_total=''
  pressure_wait_timeout_total=''
  pressure_queue_pending_max=''
  pressure_queue_inflight_max=''
  pressure_liveness_ok=0
  pressure_terminal_bounded=0
  pressure_metrics_present=0
  pressure_queue_signal_present=0
  pressure_throttled_signal_present=0
  pressure_metadata_preserved=1
  pressure_authority_gate_ready=0
  capacity_admission_ok=0
  capacity_runtime_safe=0
  capacity_comparable_run_ok=0
  capacity_gate_ready=0
  capacity_comparable_run_status=''
  capacity_blocking_stage=''
  capacity_blocking_reason=''
  run_status='FAIL'

  if [[ -f "${matrix_stdout_log}" ]] && grep -Eq 'result=PASS' "${matrix_stdout_log}"; then
    round1_pass=1
  fi
  if [[ -n "${bench_log}" ]] && [[ -f "${bench_log}" ]] && ! grep -Eq 'event=timeout.*phase=wait_page_ready|phase=wait_page_ready.*event=timeout' "${bench_log}"; then
    wait_page_ready_timeout_absent=1
  fi
  if [[ -n "${bench_log}" ]] && [[ -f "${bench_log}" ]] && ! grep -Fq 'benchmark: Connection timed out' "${bench_log}"; then
    connection_timeout_absent=1
  fi
  if [[ -n "${bench_log}" ]] && [[ -f "${bench_log}" ]] && grep -Fq 'termination_reason=duration_limit' "${bench_log}"; then
    duration_limit_present=1
  fi
  if manifest_truth_status="$(read_env_key "${runner_decision_file}" 'manifest_truth_status' 2>/dev/null || true)"; then
    if [[ "${manifest_truth_status}" == 'ok' ]]; then
      manifest_truth_ready=1
    fi
  fi
  runner_status="$(read_env_key "${runner_decision_file}" 'status' 2>/dev/null || true)"
  runner_failure_class="$(read_env_key "${runner_decision_file}" 'original_failure_class' 2>/dev/null || true)"
  runner_failure_stage="$(read_env_key "${runner_decision_file}" 'original_failure_stage' 2>/dev/null || true)"
  runner_failure_signature="$(read_env_key "${runner_decision_file}" 'original_failure_signature' 2>/dev/null || true)"
  runner_failure_rc="$(read_env_key "${runner_decision_file}" 'original_failure_rc' 2>/dev/null || true)"
  runner_failure_source="$(read_env_key "${runner_decision_file}" 'original_failure_source' 2>/dev/null || true)"
  runner_failure_reason="$(read_env_key "${runner_decision_file}" 'original_failure_reason' 2>/dev/null || true)"
  runner_original_failure_class="${runner_failure_class}"
  runner_original_failure_stage="${runner_failure_stage}"
  runner_original_failure_signature="${runner_failure_signature}"
  runner_original_failure_rc="${runner_failure_rc}"
  runner_original_failure_source="${runner_failure_source}"
  if [[ -z "${runner_failure_stage}" ]]; then
    runner_failure_stage="$(read_env_key "${runner_decision_file}" 'failure_stage' 2>/dev/null || true)"
  fi
  if [[ -z "${runner_failure_reason}" ]]; then
    runner_failure_reason="$(read_env_key "${runner_decision_file}" 'failure_reason' 2>/dev/null || true)"
  fi
  if [[ -z "${runner_failure_signature}" && ( -n "${runner_failure_class}" || -n "${runner_failure_stage}" || -n "${runner_failure_rc}" || -n "${runner_failure_source}" ) ]]; then
    runner_failure_signature="class=${runner_failure_class};stage=${runner_failure_stage};rc=${runner_failure_rc};source=${runner_failure_source}"
  fi
  pressure_liveness_status="$(read_env_key "${runner_decision_file}" 'pressure_liveness_status' 2>/dev/null || true)"
  pressure_terminal_outcome="$(read_env_key "${runner_decision_file}" 'pressure_terminal_outcome' 2>/dev/null || true)"
  pressure_gate_throttled_count="$(read_env_key "${runner_decision_file}" 'pressure_gate_throttled_count_max' 2>/dev/null || true)"
  pressure_enter_throttled_total="$(read_env_key "${runner_decision_file}" 'pressure_backpressure_enter_throttled_total_max' 2>/dev/null || true)"
  pressure_exit_throttled_total="$(read_env_key "${runner_decision_file}" 'pressure_backpressure_exit_throttled_total_max' 2>/dev/null || true)"
  pressure_wait_wakeup_total="$(read_env_key "${runner_decision_file}" 'pressure_backpressure_wait_wakeup_total_max' 2>/dev/null || true)"
  pressure_wait_timeout_total="$(read_env_key "${runner_decision_file}" 'pressure_backpressure_wait_timeout_total_max' 2>/dev/null || true)"
  pressure_queue_pending_max="$(read_env_key "${runner_decision_file}" 'pressure_queue_pending_max' 2>/dev/null || true)"
  pressure_queue_inflight_max="$(read_env_key "${runner_decision_file}" 'pressure_queue_inflight_max' 2>/dev/null || true)"
  if [[ "$(read_env_key "${runner_decision_file}" 'capacity_admission_ok' 2>/dev/null || true)" == '1' ]]; then
    capacity_admission_ok=1
  fi
  if [[ "$(read_env_key "${runner_decision_file}" 'capacity_runtime_safe' 2>/dev/null || true)" == '1' ]]; then
    capacity_runtime_safe=1
  fi
  if [[ "$(read_env_key "${runner_decision_file}" 'capacity_comparable_run_ok' 2>/dev/null || true)" == '1' ]]; then
    capacity_comparable_run_ok=1
  fi
  capacity_comparable_run_status="$(read_env_key "${runner_decision_file}" 'capacity_comparable_run_status' 2>/dev/null || true)"
  capacity_blocking_stage="$(read_env_key "${runner_decision_file}" 'capacity_blocking_stage' 2>/dev/null || true)"
  capacity_blocking_reason="$(read_env_key "${runner_decision_file}" 'capacity_blocking_reason' 2>/dev/null || true)"
  if [[ "${pressure_liveness_status}" == 'ok' ]]; then
    pressure_liveness_ok=1
  fi
  if [[ "${pressure_terminal_outcome}" == 'OPEN' || "${pressure_terminal_outcome}" == 'EXPLICIT_FAIL' ]]; then
    pressure_terminal_bounded=1
  fi
  if is_uint "${pressure_gate_throttled_count}" && is_uint "${pressure_enter_throttled_total}" && \
     is_uint "${pressure_exit_throttled_total}" && is_uint "${pressure_wait_wakeup_total}" && \
     is_uint "${pressure_wait_timeout_total}" && is_uint "${pressure_queue_pending_max}" && \
     is_uint "${pressure_queue_inflight_max}"; then
    pressure_metrics_present=1
    if (( pressure_queue_pending_max > 0 || pressure_queue_inflight_max > 0 || pressure_wait_timeout_total > 0 || pressure_wait_wakeup_total > 0 )); then
      pressure_queue_signal_present=1
    fi
    if (( pressure_gate_throttled_count > 0 || pressure_enter_throttled_total > 0 )); then
      pressure_throttled_signal_present=1
    fi
    if (( pressure_wait_timeout_total > 0 )) && [[ -z "${runner_original_failure_signature}" ]] && [[ -z "${runner_original_failure_class}" ]] && [[ -z "${runner_original_failure_stage}" ]] && [[ -z "${runner_original_failure_rc}" ]] && [[ -z "${runner_original_failure_source}" ]]; then
      pressure_metadata_preserved=0
    fi
  fi
  if (( pressure_liveness_ok == 1 )) && (( pressure_terminal_bounded == 1 )) && (( pressure_metrics_present == 1 )) && \
     (( pressure_queue_signal_present == 1 )) && (( pressure_throttled_signal_present == 1 )) && (( pressure_metadata_preserved == 1 )); then
    pressure_authority_gate_ready=1
  fi
  if (( capacity_admission_ok == 1 )) && (( capacity_runtime_safe == 1 )) && (( capacity_comparable_run_ok == 1 )); then
    capacity_gate_ready=1
  fi
  if [[ -z "${runner_status}" ]]; then
    case "${rc}" in
      0) runner_status='SUCCESS' ;;
      2) runner_status='BLOCKED_ENV' ;;
      *) runner_status='FAILED' ;;
    esac
  fi

  if (( rc == 0 )) && (( wait_page_ready_timeout_absent == 1 )) && (( connection_timeout_absent == 1 )) && \
     (( manifest_truth_ready == 1 )) && (( pressure_authority_gate_ready == 1 )) && (( capacity_gate_ready == 1 )); then
    gate_pass=1
    run_status='PASS'
    pass_count=$((pass_count + 1))
  else
    all_pass=0
    if (( pressure_metadata_preserved != 1 )); then
      run_status='FAIL'
      fail_count=$((fail_count + 1))
    elif [[ "${runner_status}" == 'BLOCKED_ENV' ]] || (( rc == 2 )); then
      run_status='BLOCKED_ENV'
      blocked_count=$((blocked_count + 1))
      last_blocked_runner_failure_class="${runner_failure_class}"
      last_blocked_runner_failure_stage="${runner_failure_stage}"
      last_blocked_runner_failure_signature="${runner_failure_signature}"
      last_blocked_runner_failure_rc="${runner_failure_rc}"
      last_blocked_runner_failure_source="${runner_failure_source}"
      last_blocked_runner_failure_reason="${runner_failure_reason}"
      last_blocked_pressure_liveness_status="${pressure_liveness_status}"
      last_blocked_pressure_terminal_outcome="${pressure_terminal_outcome}"
      last_blocked_pressure_wait_timeout_total="${pressure_wait_timeout_total}"
    else
      run_status='FAIL'
      fail_count=$((fail_count + 1))
    fi
  fi

  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' \
    "${run_index}" "${run_id}" "${rc}" "${runner_status}" "${run_status}" "${round1_pass}" "${wait_page_ready_timeout_absent}" \
    "${connection_timeout_absent}" "${duration_limit_present}" "${pressure_liveness_ok}" "${pressure_terminal_bounded}" "${pressure_metrics_present}" \
    "${pressure_queue_signal_present}" "${pressure_throttled_signal_present}" "${pressure_metadata_preserved}" \
    "${capacity_admission_ok}" "${capacity_runtime_safe}" "${capacity_comparable_run_ok}" "${capacity_gate_ready}" "${gate_pass}" "${run_dir}" \
    "${pressure_liveness_status}" "${pressure_terminal_outcome}" "${pressure_gate_throttled_count}" "${pressure_enter_throttled_total}" "${pressure_exit_throttled_total}" \
    "${pressure_wait_wakeup_total}" "${pressure_wait_timeout_total}" "${pressure_queue_pending_max}" "${pressure_queue_inflight_max}" \
    "${capacity_comparable_run_status}" "${capacity_blocking_stage}" "${capacity_blocking_reason}" \
    "${runner_failure_class}" "${runner_failure_stage}" "${runner_failure_signature}" "${runner_failure_rc}" "${runner_failure_source}" "${runner_failure_reason}" >> "${WORK_SUMMARY_TSV}"
done

historical_gate_status='PASS'
historical_gate_rc=0
if (( all_pass != 1 )); then
  if (( fail_count > 0 )); then
    historical_gate_status='FAIL'
    historical_gate_rc=1
  else
    historical_gate_status='BLOCKED_ENV'
    historical_gate_rc=2
  fi
fi

cat > "${WORK_SUMMARY_ENV}" <<EOF_SUMMARY
RUNNER=${RUNNER}
OUTPUT_DIR=${OUTPUT_DIR}
OUTPUT_ROOT=${OUTPUT_ROOT}
RUN_ID_PREFIX=${RUN_ID_PREFIX}
REPEAT=${REPEAT}
PROFILE_TARGET_SEC=${PROFILE_TARGET_SEC}
SAMPLE_INTERVAL_SEC=${SAMPLE_INTERVAL_SEC}
FD_INTERVAL_SEC=${FD_INTERVAL_SEC}
TACHYON_SHIM_SYNC_WAIT_TIMEOUT_MS=${TACHYON_SHIM_SYNC_WAIT_TIMEOUT_MS}
PASS_COUNT=${pass_count}
FAIL_COUNT=${fail_count}
BLOCKED_COUNT=${blocked_count}
BLOCKED_ENV_COUNT=${blocked_count}
LAST_BLOCKED_RUNNER_FAILURE_CLASS=${last_blocked_runner_failure_class}
LAST_BLOCKED_RUNNER_FAILURE_STAGE=${last_blocked_runner_failure_stage}
LAST_BLOCKED_RUNNER_FAILURE_SIGNATURE=${last_blocked_runner_failure_signature}
LAST_BLOCKED_RUNNER_FAILURE_RC=${last_blocked_runner_failure_rc}
LAST_BLOCKED_RUNNER_FAILURE_SOURCE=${last_blocked_runner_failure_source}
LAST_BLOCKED_RUNNER_FAILURE_REASON=${last_blocked_runner_failure_reason}
LAST_BLOCKED_PRESSURE_LIVENESS_STATUS=${last_blocked_pressure_liveness_status}
LAST_BLOCKED_PRESSURE_TERMINAL_OUTCOME=${last_blocked_pressure_terminal_outcome}
LAST_BLOCKED_PRESSURE_WAIT_TIMEOUT_TOTAL=${last_blocked_pressure_wait_timeout_total}
ALL_PASS=${all_pass}
HISTORICAL_GATE_STATUS=${historical_gate_status}
HISTORICAL_GATE_RC=${historical_gate_rc}
SUMMARY_ROOT=${WORK_SUMMARY_ROOT}
SUMMARY_TSV=${WORK_SUMMARY_TSV}
ARTIFACT_LAYOUT=${ARTIFACT_LAYOUT}
SESSION_ROOT=${SESSION_ROOT}
EOF_SUMMARY

if [[ -n "${OUTPUT_DIR}" ]]; then
  PUBLISHED_SUMMARY_TSV="${WORK_SUMMARY_TSV}"
  PUBLISHED_SUMMARY_ENV="${WORK_SUMMARY_ENV}"
else
  publish_file_atomically "${WORK_SUMMARY_TSV}" "${PUBLISHED_SUMMARY_TSV}"
  publish_file_atomically "${WORK_SUMMARY_ENV}" "${PUBLISHED_SUMMARY_ENV}"
  publish_symlink_atomically "${WORK_SUMMARY_ROOT}" "${LATEST_LINK}"
fi

log "historical_gate=${historical_gate_status} pass_count=${pass_count}/${REPEAT} fail_count=${fail_count} blocked_count=${blocked_count} summary=${PUBLISHED_SUMMARY_ENV}"
exit "${historical_gate_rc}"
