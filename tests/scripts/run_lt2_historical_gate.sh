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
  --repeat <n>                 Number of consecutive runs required. Default: 5.
  --profile-target-sec <sec>   Per-profile target seconds. Default: 120.
  --sample-interval-sec <sec>  External sample interval passed to the LT2 runner. Default: 10.
  --fd-interval-sec <sec>      External FD sample interval passed to the LT2 runner. Default: 20.
  --help                       Show this message.

Historical lane pinned by this wrapper:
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

RUNNER="tests/scripts/run_lt2_w5_longtest.py"
OUTPUT_DIR=''
OUTPUT_ROOT="${ROOT_DIR}/.tachyon-validation/longtests/lt2_historical_gate"
RUN_ID_PREFIX='lt2_historical_gate'
REPEAT=5
PROFILE_TARGET_SEC=120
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

SUMMARY_ROOT="${OUTPUT_ROOT}"
if [[ -n "${OUTPUT_DIR}" ]]; then
  SUMMARY_ROOT="${OUTPUT_DIR}"
fi
mkdir -p "${SUMMARY_ROOT}"
SUMMARY_TSV="${SUMMARY_ROOT}/historical_gate_summary.tsv"
SUMMARY_ENV="${SUMMARY_ROOT}/historical_gate.env"

printf '%s\n' $'run_index\trun_id\trc\trunner_status\trun_status\tround1_pass\twait_page_ready_timeout_absent\tconnection_timeout_absent\tduration_limit_present\tgate_pass\trun_dir' > "${SUMMARY_TSV}"

export TACHYON_SHIM_SYNC_WAIT_TIMEOUT_MS=30000

pass_count=0
fail_count=0
blocked_count=0
all_pass=1

for (( run_index = 1; run_index <= REPEAT; run_index++ )); do
  if [[ -n "${OUTPUT_DIR}" ]]; then
    run_id="${RUN_ID_PREFIX}"
    run_dir="${OUTPUT_DIR}"
  else
    printf -v run_suffix '%02d' "${run_index}"
    run_id="${RUN_ID_PREFIX}_${run_suffix}"
    run_dir="${OUTPUT_ROOT}/${run_id}"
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
  bench_log="$(find "${run_dir}/runs" -type f -name 'round_1_single_session_bench.log' | sort | head -n 1 || true)"

  round1_pass=0
  wait_page_ready_timeout_absent=0
  connection_timeout_absent=0
  duration_limit_present=0
  gate_pass=0
  manifest_truth_ready=0
  runner_status=''
  run_status='FAIL'

  if [[ -f "${matrix_stdout_log}" ]] && grep -Eq 'round=1 .*result=PASS|result=PASS .*round=1' "${matrix_stdout_log}"; then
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
  if [[ -z "${runner_status}" ]]; then
    case "${rc}" in
      0) runner_status='SUCCESS' ;;
      2) runner_status='BLOCKED_ENV' ;;
      *) runner_status='FAILED' ;;
    esac
  fi

  if (( rc == 0 )) && (( round1_pass == 1 )) && (( wait_page_ready_timeout_absent == 1 )) && \
     (( connection_timeout_absent == 1 )) && (( duration_limit_present == 1 )) && (( manifest_truth_ready == 1 )); then
    gate_pass=1
    run_status='PASS'
    pass_count=$((pass_count + 1))
  else
    all_pass=0
    if [[ "${runner_status}" == 'BLOCKED_ENV' ]] || (( rc == 2 )); then
      run_status='BLOCKED_ENV'
      blocked_count=$((blocked_count + 1))
    else
      run_status='FAIL'
      fail_count=$((fail_count + 1))
    fi
  fi

  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' \
    "${run_index}" "${run_id}" "${rc}" "${runner_status}" "${run_status}" "${round1_pass}" "${wait_page_ready_timeout_absent}" \
    "${connection_timeout_absent}" "${duration_limit_present}" "${gate_pass}" "${run_dir}" >> "${SUMMARY_TSV}"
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

cat > "${SUMMARY_ENV}" <<EOF_SUMMARY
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
ALL_PASS=${all_pass}
HISTORICAL_GATE_STATUS=${historical_gate_status}
HISTORICAL_GATE_RC=${historical_gate_rc}
SUMMARY_TSV=${SUMMARY_TSV}
EOF_SUMMARY

log "historical_gate=${historical_gate_status} pass_count=${pass_count}/${REPEAT} fail_count=${fail_count} blocked_count=${blocked_count} summary=${SUMMARY_ENV}"
exit "${historical_gate_rc}"
