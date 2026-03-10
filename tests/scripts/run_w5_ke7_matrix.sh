#!/usr/bin/env bash
set -u -o pipefail
set +e

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "${ROOT_DIR}"

if [[ ! -f "tachyon.env" ]]; then
  echo "[W5KE7] ERROR: tachyon.env not found at project root." >&2
  exit 1
fi

source tachyon.env

log() {
  printf '%s %s\n' '[W5KE7]' "$*" >&2
}

require_cmd() {
  local name="$1"
  if ! command -v "${name}" >/dev/null 2>&1; then
    echo "[W5KE7] ERROR: command not found: ${name}" >&2
    exit 1
  fi
}

is_uint() {
  [[ "$1" =~ ^[0-9]+$ ]]
}

ensure_positive_uint() {
  local name="$1"
  local value="$2"

  if ! is_uint "${value}" || (( value <= 0 )); then
    echo "[W5KE7] ERROR: ${name} must be a positive integer (got '${value}')." >&2
    exit 2
  fi
}

read_key() {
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

compute_target_bytes() {
  local label="$1"
  local ratio_pct="$2"
  local override_bytes="$3"
  local value

  if [[ -n "${override_bytes}" ]]; then
    value="${override_bytes}"
  else
    ensure_positive_uint "${label}_RATIO_PCT" "${ratio_pct}"
    value=$((TACHYON_POOL_SIZE * ratio_pct / 100))
  fi

  ensure_positive_uint "${label}" "${value}"
  printf '%s\n' "${value}"
}

build_mechanism_timeseries() {
  local pool_file="$1"
  local out_file="$2"

  mkdir -p "$(dirname "${out_file}")"
  printf '%s\n' 'sample_epoch	sample_utc	state	state_code	used_pages	free_pages	dirty_pages	pinned_pages	dirty_orphan_files	backpressure_gate_state	backpressure_gate_state_code	abnormal_state	anomaly' > "${out_file}"
  if [[ ! -r "${pool_file}" ]]; then
    return 0
  fi

  awk -F ',' '
    NR > 1 {
      printf "%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n",
        $1, $2, $5, $6, $9, $10, $11, $12, $13, $14, $15, $19, $20
    }
  ' "${pool_file}" >> "${out_file}"
}

write_index_header() {
  printf '%s\n' 'profile	target_bytes	run_dir	decision_file	tail_latency_timeseries	pool_timeseries	mechanism_timeseries	status_file	run_rc	recommendation' > "${INDEX_FILE}"
}

append_index_row() {
  local profile="$1"
  local target_bytes="$2"
  local run_dir="$3"
  local decision_file="$4"
  local tail_latency_timeseries="$5"
  local pool_timeseries="$6"
  local mechanism_timeseries="$7"
  local status_file="$8"
  local run_rc="$9"
  local recommendation="${10}"

  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' \
    "${profile}" \
    "${target_bytes}" \
    "${run_dir}" \
    "${decision_file}" \
    "${tail_latency_timeseries}" \
    "${pool_timeseries}" \
    "${mechanism_timeseries}" \
    "${status_file}" \
    "${run_rc}" \
    "${recommendation}" \
    >> "${INDEX_FILE}"
}

run_profile() {
  local profile_label="$1"
  local profile_slug="$2"
  local target_bytes="$3"
  local run_id="${MATRIX_RUN_ID}_${profile_slug}"
  local run_dir="${RUNS_ROOT}/${run_id}"
  local decision_file="${run_dir}/decision.out"
  local status_file="${run_dir}/status.env"
  local tail_latency_timeseries="${run_dir}/tail_latency_timeseries.csv"
  local pool_timeseries="${run_dir}/pool_timeseries.csv"
  local mechanism_timeseries="${run_dir}/mechanism_timeseries.tsv"
  local run_rc
  local recommendation

  log "profile=${profile_label} target_bytes=${target_bytes} run_id=${run_id}"
  H6B2_LOG_ROOT="${RUNS_ROOT}" \
    H6B2_RUN_ID="${run_id}" \
    H6B2_EXEC_MODEL="${EXEC_MODEL}" \
    H6B2_SINGLE_SESSION_BENCH_WORKLOAD="${BENCH_WORKLOAD}" \
    H6B2_SINGLE_SESSION_BENCH_TOTAL_BYTES="${target_bytes}" \
    bash tests/scripts/run_h6b2_10h_window.sh
  run_rc=$?

  build_mechanism_timeseries "${pool_timeseries}" "${mechanism_timeseries}"

  if [[ -r "${decision_file}" ]]; then
    recommendation="$(read_key "${decision_file}" 'H6B2_RECOMMENDATION' "$(read_key "${decision_file}" 'recommendation' 'UNKNOWN')")"
  elif [[ -r "${status_file}" ]]; then
    recommendation="$(read_key "${status_file}" 'FINAL_RECOMMENDATION' 'MISSING_DECISION')"
  else
    recommendation='MISSING_STATUS_AND_DECISION'
  fi

  append_index_row \
    "${profile_label}" \
    "${target_bytes}" \
    "${run_dir}" \
    "${decision_file}" \
    "${tail_latency_timeseries}" \
    "${pool_timeseries}" \
    "${mechanism_timeseries}" \
    "${status_file}" \
    "${run_rc}" \
    "${recommendation}"

  return "${run_rc}"
}

require_cmd bash
require_cmd awk
require_cmd date
require_cmd mkdir

ensure_positive_uint 'TACHYON_POOL_SIZE' "${TACHYON_POOL_SIZE:-}"

LT_SHM_RATIO_PCT="${W5_KE7_LT_SHM_RATIO_PCT:-50}"
GT_SHM_RATIO_PCT="${W5_KE7_GT_SHM_RATIO_PCT:-150}"
LT_SHM_TARGET_BYTES="$(compute_target_bytes 'W5_KE7_LT_SHM_TARGET_BYTES' "${LT_SHM_RATIO_PCT}" "${W5_KE7_LT_SHM_TARGET_BYTES:-}")"
GT_SHM_TARGET_BYTES="$(compute_target_bytes 'W5_KE7_GT_SHM_TARGET_BYTES' "${GT_SHM_RATIO_PCT}" "${W5_KE7_GT_SHM_TARGET_BYTES:-}")"

if (( LT_SHM_TARGET_BYTES >= TACHYON_POOL_SIZE )); then
  echo "[W5KE7] ERROR: W5_KE7_LT_SHM target must stay below TACHYON_POOL_SIZE (${LT_SHM_TARGET_BYTES} >= ${TACHYON_POOL_SIZE})." >&2
  exit 2
fi

if (( GT_SHM_TARGET_BYTES <= TACHYON_POOL_SIZE )); then
  echo "[W5KE7] ERROR: W5_KE7_GT_SHM target must exceed TACHYON_POOL_SIZE (${GT_SHM_TARGET_BYTES} <= ${TACHYON_POOL_SIZE})." >&2
  exit 2
fi

EXEC_MODEL="${H6B2_EXEC_MODEL:-single_session_soak}"
BENCH_WORKLOAD="${H6B2_SINGLE_SESSION_BENCH_WORKLOAD:-mixed}"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
MATRIX_RUN_ID="${W5_KE7_RUN_ID:-w5_ke7_${RUN_TS}_$$_${RANDOM}}"
LOG_ROOT_BASE="${W5_KE7_LOG_ROOT:-/tmp/tachyon_w5_ke7_matrix}"
MATRIX_ROOT="${LOG_ROOT_BASE}/${MATRIX_RUN_ID}"
RUNS_ROOT="${MATRIX_ROOT}/runs"
INDEX_FILE="${W5_KE7_INDEX_FILE:-${MATRIX_ROOT}/matrix_index.tsv}"

mkdir -p "${RUNS_ROOT}" "$(dirname "${INDEX_FILE}")"
write_index_header

log "matrix_run_id=${MATRIX_RUN_ID} pool_size=${TACHYON_POOL_SIZE} lt_shm_target_bytes=${LT_SHM_TARGET_BYTES} gt_shm_target_bytes=${GT_SHM_TARGET_BYTES} exec_model=${EXEC_MODEL} bench_workload=${BENCH_WORKLOAD}"

OVERALL_RC=0

run_profile '<SHM' 'lt_shm' "${LT_SHM_TARGET_BYTES}"
LT_RC=$?
if (( LT_RC != 0 )); then
  OVERALL_RC=1
fi

run_profile '>SHM' 'gt_shm' "${GT_SHM_TARGET_BYTES}"
GT_RC=$?
if (( GT_RC != 0 )); then
  OVERALL_RC=1
fi

log "matrix_root=${MATRIX_ROOT}"
log "index_file=${INDEX_FILE}"

exit "${OVERALL_RC}"
