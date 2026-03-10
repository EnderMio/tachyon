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

ensure_ratio_pct() {
  local name="$1"
  local value="$2"

  if ! is_uint "${value}" || (( value <= 0 || value >= 100 )); then
    echo "[W5KE7] ERROR: ${name} must be an integer in [1,99] (got '${value}')." >&2
    exit 2
  fi
}

ensure_optional_positive_uint() {
  local name="$1"
  local value="$2"

  if [[ -n "${value}" ]]; then
    ensure_positive_uint "${name}" "${value}"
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

write_index_header() {
  printf '%s\n' 'profile	ws_scope	read_pct	write_pct	target_bytes	io_size_bytes	hot_region_bytes	bp_high_pages	bp_low_pages	bp_wait_timeout_ms	run_dir	decision_file	tail_latency_timeseries	pool_timeseries	mechanism_timeseries	status_file	run_rc	recommendation	read_miss_max	range_get_requests_max	range_get_bytes_max	range_get_avg_bytes_max	queue_depth_peak_max	pool_min_free_pages	pool_max_dirty_pages	pool_max_pinned_pages	pool_gate_throttled_count	tail_latency_sample_count	tail_latency_drift_summary	mechanism_last_gate_state	target_sec	bench_duration_sec	bench_timeout_sec	prefill_io_size_bytes	prefill_fsync_interval_ops	skip_prefill_final_fsync	bench_seq_read_ops_total	bench_rand_read_ops_total	bench_hot_write_ops_total	bench_cold_write_ops_total	bench_mixed_split_summary	mechanism_file_dirty_pages_max	mechanism_file_pinned_pages_max	mechanism_queue_depth_samples_max	mechanism_queue_depth_sum_max	mechanism_queue_pending_max	mechanism_queue_inflight_max	mechanism_queue_pending_peak_max	mechanism_queue_inflight_peak_max	mechanism_queue_depth_nonzero_samples_max	mechanism_queue_depth_ge_2_samples_max	mechanism_queue_depth_ge_4_samples_max	mechanism_backpressure_notify_open_total_max	mechanism_backpressure_enter_throttled_total_max	mechanism_backpressure_exit_throttled_total_max	mechanism_backpressure_wait_wakeup_total_max	mechanism_backpressure_wait_timeout_total_max	mechanism_dirty_pinned_summary	mechanism_queue_backpressure_summary	mechanism_consistency_summary' > "${INDEX_FILE}"
}

append_index_row() {
  local first=1
  local value

  for value in "$@"; do
    if (( first == 1 )); then
      printf '%s' "${value}"
      first=0
    else
      printf '\t%s' "${value}"
    fi
  done >> "${INDEX_FILE}"
  printf '\n' >> "${INDEX_FILE}"
}

run_profile() {
  local ws_scope="$1"
  local profile_slug="$2"
  local target_bytes="$3"
  local read_pct="$4"
  local write_pct="$((100 - read_pct))"
  local profile_label="${ws_scope}+read${read_pct}_write${write_pct}"
  local run_id="${MATRIX_RUN_ID}_${profile_slug}"
  local run_dir="${RUNS_ROOT}/${run_id}"
  local decision_file="${run_dir}/decision.out"
  local status_file="${run_dir}/status.env"
  local tail_latency_timeseries="${run_dir}/tail_latency_timeseries.csv"
  local pool_timeseries="${run_dir}/pool_timeseries.csv"
  local mechanism_timeseries="${run_dir}/mechanism_timeseries.csv"
  local run_rc recommendation
  local read_miss_max range_get_requests_max range_get_bytes_max range_get_avg_bytes_max queue_depth_peak_max
  local pool_min_free_pages pool_max_dirty_pages pool_max_pinned_pages pool_gate_throttled_count
  local tail_latency_sample_count tail_latency_drift_summary mechanism_last_gate_state
  local bench_seq_read_ops_total bench_rand_read_ops_total bench_hot_write_ops_total bench_cold_write_ops_total
  local bench_mixed_split_summary
  local mechanism_file_dirty_pages_max mechanism_file_pinned_pages_max
  local mechanism_queue_depth_samples_max mechanism_queue_depth_sum_max
  local mechanism_queue_pending_max mechanism_queue_inflight_max
  local mechanism_queue_pending_peak_max mechanism_queue_inflight_peak_max
  local mechanism_queue_depth_nonzero_samples_max mechanism_queue_depth_ge_2_samples_max mechanism_queue_depth_ge_4_samples_max
  local mechanism_backpressure_notify_open_total_max mechanism_backpressure_enter_throttled_total_max
  local mechanism_backpressure_exit_throttled_total_max mechanism_backpressure_wait_wakeup_total_max mechanism_backpressure_wait_timeout_total_max
  local mechanism_dirty_pinned_summary mechanism_queue_backpressure_summary mechanism_consistency_summary
  local -a run_env

  log "profile=${profile_label} target_bytes=${target_bytes} io_size_bytes=${IO_SIZE_BYTES} read_pct=${read_pct} target_sec=${TARGET_SEC} bench_duration_sec=${BENCH_DURATION_SEC} bench_timeout_sec=${BENCH_TIMEOUT_SEC} prefill_io_size_bytes=${PREFILL_IO_SIZE_BYTES} prefill_barrier_bytes=${PREFILL_BARRIER_BYTES} prefill_fsync_interval_ops=${PREFILL_FSYNC_INTERVAL_OPS} skip_prefill_final_fsync=${SKIP_PREFILL_FINAL_FSYNC} bp_high_pages=${BP_HIGH_PAGES_SUMMARY} bp_low_pages=${BP_LOW_PAGES_SUMMARY} bp_wait_timeout_ms=${BP_WAIT_TIMEOUT_MS_SUMMARY} run_id=${run_id}"
  run_env=(
    "H6B2_LOG_ROOT=${RUNS_ROOT}"
    "H6B2_RUN_ID=${run_id}"
    "H6B2_TARGET_SEC=${TARGET_SEC}"
    "H6B2_EXEC_MODEL=${EXEC_MODEL}"
    "H6B2_SINGLE_SESSION_BENCH_WORKLOAD=${BENCH_WORKLOAD}"
    "H6B2_SINGLE_SESSION_BENCH_TOTAL_BYTES=${target_bytes}"
    "H6B2_SINGLE_SESSION_BENCH_IO_SIZE_BYTES=${IO_SIZE_BYTES}"
    "H6B2_SINGLE_SESSION_BENCH_PREFILL_IO_SIZE_BYTES=${PREFILL_IO_SIZE_BYTES}"
    "H6B2_SINGLE_SESSION_BENCH_PREFILL_FSYNC_INTERVAL_OPS=${PREFILL_FSYNC_INTERVAL_OPS}"
    "H6B2_SINGLE_SESSION_BENCH_SKIP_PREFILL_FINAL_FSYNC=${SKIP_PREFILL_FINAL_FSYNC}"
    "H6B2_SINGLE_SESSION_BENCH_DURATION_SEC=${BENCH_DURATION_SEC}"
    "H6B2_SINGLE_SESSION_BENCH_TIMEOUT=${BENCH_TIMEOUT_SEC}"
    "H6B2_SINGLE_SESSION_BENCH_MIXED_READ_PCT=${read_pct}"
    "H6B2_SINGLE_SESSION_BENCH_MIXED_SEQ_READ_PCT=${MIXED_SEQ_READ_PCT}"
    "H6B2_SINGLE_SESSION_BENCH_MIXED_HOT_WRITE_PCT=${MIXED_HOT_WRITE_PCT}"
    "H6B2_SINGLE_SESSION_BENCH_MIXED_HOT_REGION_BYTES=${MIXED_HOT_REGION_BYTES}"
  )
  if [[ -n "${BP_HIGH_PAGES}" ]]; then
    run_env+=(
      "TACHYON_BP_HIGH_PAGES=${BP_HIGH_PAGES}"
      "TACHYON_BP_LOW_PAGES=${BP_LOW_PAGES}"
    )
  fi
  if [[ -n "${BP_WAIT_TIMEOUT_MS}" ]]; then
    run_env+=("TACHYON_BP_WAIT_TIMEOUT_MS=${BP_WAIT_TIMEOUT_MS}")
  fi
  env "${run_env[@]}" bash tests/scripts/run_h6b2_10h_window.sh
  run_rc=$?

  if [[ -r "${decision_file}" ]]; then
    recommendation="$(read_key "${decision_file}" 'H6B2_RECOMMENDATION' "$(read_key "${decision_file}" 'recommendation' 'UNKNOWN')")"
    read_miss_max="$(read_key "${decision_file}" 'H6B2_MECHANISM_TIMESERIES_MAX_EVENT_READ_MISS_TOTAL' '0')"
    range_get_requests_max="$(read_key "${decision_file}" 'H6B2_MECHANISM_TIMESERIES_MAX_RANGE_GET_REQUESTS' '0')"
    range_get_bytes_max="$(read_key "${decision_file}" 'H6B2_MECHANISM_TIMESERIES_MAX_RANGE_GET_BYTES' '0')"
    range_get_avg_bytes_max="$(read_key "${decision_file}" 'H6B2_MECHANISM_TIMESERIES_MAX_RANGE_GET_AVG_BYTES' '0')"
    queue_depth_peak_max="$(read_key "${decision_file}" 'H6B2_MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_PEAK' '0')"
    pool_min_free_pages="$(read_key "${decision_file}" 'H6B2_POOL_TIMESERIES_MIN_FREE_PAGES' '0')"
    pool_max_dirty_pages="$(read_key "${decision_file}" 'H6B2_POOL_TIMESERIES_MAX_DIRTY_PAGES' '0')"
    pool_max_pinned_pages="$(read_key "${decision_file}" 'H6B2_POOL_TIMESERIES_MAX_PINNED_PAGES' '0')"
    pool_gate_throttled_count="$(read_key "${decision_file}" 'H6B2_POOL_TIMESERIES_GATE_THROTTLED_COUNT' '0')"
    tail_latency_sample_count="$(read_key "${decision_file}" 'H6B2_TAIL_LATENCY_TIMESERIES_SAMPLE_COUNT' '0')"
    tail_latency_drift_summary="$(read_key "${decision_file}" 'H6B2_TAIL_LATENCY_DRIFT_SUMMARY' 'UNKNOWN')"
    mechanism_last_gate_state="$(read_key "${decision_file}" 'H6B2_MECHANISM_TIMESERIES_LAST_GATE_STATE' 'NA')"
    bench_seq_read_ops_total="$(read_key "${decision_file}" 'H6B2_BENCH_SEQ_READ_OPS_TOTAL' '0')"
    bench_rand_read_ops_total="$(read_key "${decision_file}" 'H6B2_BENCH_RAND_READ_OPS_TOTAL' '0')"
    bench_hot_write_ops_total="$(read_key "${decision_file}" 'H6B2_BENCH_HOT_WRITE_OPS_TOTAL' '0')"
    bench_cold_write_ops_total="$(read_key "${decision_file}" 'H6B2_BENCH_COLD_WRITE_OPS_TOTAL' '0')"
    bench_mixed_split_summary="$(read_key "${decision_file}" 'H6B2_BENCH_MIXED_SPLIT_SUMMARY' 'NA')"
    mechanism_file_dirty_pages_max="$(read_key "${decision_file}" 'H6B2_MECHANISM_TIMESERIES_MAX_FILE_DIRTY_PAGES' '0')"
    mechanism_file_pinned_pages_max="$(read_key "${decision_file}" 'H6B2_MECHANISM_TIMESERIES_MAX_FILE_PINNED_PAGES' '0')"
    mechanism_queue_depth_samples_max="$(read_key "${decision_file}" 'H6B2_MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_SAMPLES' '0')"
    mechanism_queue_depth_sum_max="$(read_key "${decision_file}" 'H6B2_MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_SUM' '0')"
    mechanism_queue_pending_max="$(read_key "${decision_file}" 'H6B2_MECHANISM_TIMESERIES_MAX_MPU_QUEUE_PENDING' '0')"
    mechanism_queue_inflight_max="$(read_key "${decision_file}" 'H6B2_MECHANISM_TIMESERIES_MAX_MPU_QUEUE_INFLIGHT' '0')"
    mechanism_queue_pending_peak_max="$(read_key "${decision_file}" 'H6B2_MECHANISM_TIMESERIES_MAX_MPU_QUEUE_PENDING_PEAK' '0')"
    mechanism_queue_inflight_peak_max="$(read_key "${decision_file}" 'H6B2_MECHANISM_TIMESERIES_MAX_MPU_QUEUE_INFLIGHT_PEAK' '0')"
    mechanism_queue_depth_nonzero_samples_max="$(read_key "${decision_file}" 'H6B2_MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_NONZERO_SAMPLES' '0')"
    mechanism_queue_depth_ge_2_samples_max="$(read_key "${decision_file}" 'H6B2_MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_GE_2_SAMPLES' '0')"
    mechanism_queue_depth_ge_4_samples_max="$(read_key "${decision_file}" 'H6B2_MECHANISM_TIMESERIES_MAX_MPU_QUEUE_DEPTH_GE_4_SAMPLES' '0')"
    mechanism_backpressure_notify_open_total_max="$(read_key "${decision_file}" 'H6B2_MECHANISM_TIMESERIES_MAX_BACKPRESSURE_NOTIFY_OPEN_TOTAL' '0')"
    mechanism_backpressure_enter_throttled_total_max="$(read_key "${decision_file}" 'H6B2_MECHANISM_TIMESERIES_MAX_BACKPRESSURE_ENTER_THROTTLED_TOTAL' '0')"
    mechanism_backpressure_exit_throttled_total_max="$(read_key "${decision_file}" 'H6B2_MECHANISM_TIMESERIES_MAX_BACKPRESSURE_EXIT_THROTTLED_TOTAL' '0')"
    mechanism_backpressure_wait_wakeup_total_max="$(read_key "${decision_file}" 'H6B2_MECHANISM_TIMESERIES_MAX_BACKPRESSURE_WAIT_WAKEUP_TOTAL' '0')"
    mechanism_backpressure_wait_timeout_total_max="$(read_key "${decision_file}" 'H6B2_MECHANISM_TIMESERIES_MAX_BACKPRESSURE_WAIT_TIMEOUT_TOTAL' '0')"
    mechanism_dirty_pinned_summary="$(read_key "${decision_file}" 'H6B2_MECHANISM_DIRTY_PINNED_SUMMARY' 'NA')"
    mechanism_queue_backpressure_summary="$(read_key "${decision_file}" 'H6B2_MECHANISM_QUEUE_BACKPRESSURE_SUMMARY' 'NA')"
    mechanism_consistency_summary="$(read_key "${decision_file}" 'H6B2_MECHANISM_CONSISTENCY_SUMMARY' 'NA')"
  elif [[ -r "${status_file}" ]]; then
    recommendation="$(read_key "${status_file}" 'FINAL_RECOMMENDATION' 'MISSING_DECISION')"
    read_miss_max='0'
    range_get_requests_max='0'
    range_get_bytes_max='0'
    range_get_avg_bytes_max='0'
    queue_depth_peak_max='0'
    pool_min_free_pages='0'
    pool_max_dirty_pages='0'
    pool_max_pinned_pages='0'
    pool_gate_throttled_count='0'
    tail_latency_sample_count='0'
    tail_latency_drift_summary='MISSING_DECISION'
    mechanism_last_gate_state='NA'
    bench_seq_read_ops_total='0'
    bench_rand_read_ops_total='0'
    bench_hot_write_ops_total='0'
    bench_cold_write_ops_total='0'
    bench_mixed_split_summary='NA'
    mechanism_file_dirty_pages_max='0'
    mechanism_file_pinned_pages_max='0'
    mechanism_queue_depth_samples_max='0'
    mechanism_queue_depth_sum_max='0'
    mechanism_queue_pending_max='0'
    mechanism_queue_inflight_max='0'
    mechanism_queue_pending_peak_max='0'
    mechanism_queue_inflight_peak_max='0'
    mechanism_queue_depth_nonzero_samples_max='0'
    mechanism_queue_depth_ge_2_samples_max='0'
    mechanism_queue_depth_ge_4_samples_max='0'
    mechanism_backpressure_notify_open_total_max='0'
    mechanism_backpressure_enter_throttled_total_max='0'
    mechanism_backpressure_exit_throttled_total_max='0'
    mechanism_backpressure_wait_wakeup_total_max='0'
    mechanism_backpressure_wait_timeout_total_max='0'
    mechanism_dirty_pinned_summary='NA'
    mechanism_queue_backpressure_summary='NA'
    mechanism_consistency_summary='MISSING_DECISION'
  else
    recommendation='MISSING_STATUS_AND_DECISION'
    read_miss_max='0'
    range_get_requests_max='0'
    range_get_bytes_max='0'
    range_get_avg_bytes_max='0'
    queue_depth_peak_max='0'
    pool_min_free_pages='0'
    pool_max_dirty_pages='0'
    pool_max_pinned_pages='0'
    pool_gate_throttled_count='0'
    tail_latency_sample_count='0'
    tail_latency_drift_summary='MISSING_STATUS_AND_DECISION'
    mechanism_last_gate_state='NA'
    bench_seq_read_ops_total='0'
    bench_rand_read_ops_total='0'
    bench_hot_write_ops_total='0'
    bench_cold_write_ops_total='0'
    bench_mixed_split_summary='NA'
    mechanism_file_dirty_pages_max='0'
    mechanism_file_pinned_pages_max='0'
    mechanism_queue_depth_samples_max='0'
    mechanism_queue_depth_sum_max='0'
    mechanism_queue_pending_max='0'
    mechanism_queue_inflight_max='0'
    mechanism_queue_pending_peak_max='0'
    mechanism_queue_inflight_peak_max='0'
    mechanism_queue_depth_nonzero_samples_max='0'
    mechanism_queue_depth_ge_2_samples_max='0'
    mechanism_queue_depth_ge_4_samples_max='0'
    mechanism_backpressure_notify_open_total_max='0'
    mechanism_backpressure_enter_throttled_total_max='0'
    mechanism_backpressure_exit_throttled_total_max='0'
    mechanism_backpressure_wait_wakeup_total_max='0'
    mechanism_backpressure_wait_timeout_total_max='0'
    mechanism_dirty_pinned_summary='NA'
    mechanism_queue_backpressure_summary='NA'
    mechanism_consistency_summary='MISSING_STATUS_AND_DECISION'
  fi

  append_index_row \
    "${profile_label}" \
    "${ws_scope}" \
    "${read_pct}" \
    "${write_pct}" \
    "${target_bytes}" \
    "${IO_SIZE_BYTES}" \
    "${MIXED_HOT_REGION_BYTES}" \
    "${BP_HIGH_PAGES_SUMMARY}" \
    "${BP_LOW_PAGES_SUMMARY}" \
    "${BP_WAIT_TIMEOUT_MS_SUMMARY}" \
    "${run_dir}" \
    "${decision_file}" \
    "${tail_latency_timeseries}" \
    "${pool_timeseries}" \
    "${mechanism_timeseries}" \
    "${status_file}" \
    "${run_rc}" \
    "${recommendation}" \
    "${read_miss_max}" \
    "${range_get_requests_max}" \
    "${range_get_bytes_max}" \
    "${range_get_avg_bytes_max}" \
    "${queue_depth_peak_max}" \
    "${pool_min_free_pages}" \
    "${pool_max_dirty_pages}" \
    "${pool_max_pinned_pages}" \
    "${pool_gate_throttled_count}" \
    "${tail_latency_sample_count}" \
    "${tail_latency_drift_summary}" \
    "${mechanism_last_gate_state}" \
    "${TARGET_SEC}" \
    "${BENCH_DURATION_SEC}" \
    "${BENCH_TIMEOUT_SEC}" \
    "${PREFILL_IO_SIZE_BYTES}" \
    "${PREFILL_FSYNC_INTERVAL_OPS}" \
    "${SKIP_PREFILL_FINAL_FSYNC}" \
    "${bench_seq_read_ops_total}" \
    "${bench_rand_read_ops_total}" \
    "${bench_hot_write_ops_total}" \
    "${bench_cold_write_ops_total}" \
    "${bench_mixed_split_summary}" \
    "${mechanism_file_dirty_pages_max}" \
    "${mechanism_file_pinned_pages_max}" \
    "${mechanism_queue_depth_samples_max}" \
    "${mechanism_queue_depth_sum_max}" \
    "${mechanism_queue_pending_max}" \
    "${mechanism_queue_inflight_max}" \
    "${mechanism_queue_pending_peak_max}" \
    "${mechanism_queue_inflight_peak_max}" \
    "${mechanism_queue_depth_nonzero_samples_max}" \
    "${mechanism_queue_depth_ge_2_samples_max}" \
    "${mechanism_queue_depth_ge_4_samples_max}" \
    "${mechanism_backpressure_notify_open_total_max}" \
    "${mechanism_backpressure_enter_throttled_total_max}" \
    "${mechanism_backpressure_exit_throttled_total_max}" \
    "${mechanism_backpressure_wait_wakeup_total_max}" \
    "${mechanism_backpressure_wait_timeout_total_max}" \
    "${mechanism_dirty_pinned_summary}" \
    "${mechanism_queue_backpressure_summary}" \
    "${mechanism_consistency_summary}"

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
TARGET_SEC="${W5_KE7_TARGET_SEC:-${H6B2_TARGET_SEC:-12}}"
BENCH_DURATION_SEC="${W5_KE7_BENCH_DURATION_SEC:-${TARGET_SEC}}"
BENCH_WORKLOAD="${H6B2_SINGLE_SESSION_BENCH_WORKLOAD:-mixed}"
MIXED_READ_PCTS_RAW="${W5_KE7_MIXED_READ_PCTS:-30 50}"
IO_SIZE_BYTES="${W5_KE7_IO_SIZE_BYTES:-65536}"
MIXED_SEQ_READ_PCT="${W5_KE7_MIXED_SEQ_READ_PCT:-50}"
MIXED_HOT_WRITE_PCT="${W5_KE7_MIXED_HOT_WRITE_PCT:-80}"
MIXED_HOT_REGION_BYTES="${W5_KE7_MIXED_HOT_REGION_BYTES:-1048576}"
PREFILL_IO_SIZE_BYTES="${W5_KE7_PREFILL_IO_SIZE_BYTES:-1048576}"
PREFILL_BARRIER_BYTES="${W5_KE7_PREFILL_BARRIER_BYTES:-536870912}"
PREFILL_FSYNC_INTERVAL_OPS="${W5_KE7_PREFILL_FSYNC_INTERVAL_OPS:-}"
SKIP_PREFILL_FINAL_FSYNC="${W5_KE7_SKIP_PREFILL_FINAL_FSYNC:-0}"
BP_HIGH_PAGES="${W5_KE7_BP_HIGH_PAGES:-}"
BP_LOW_PAGES="${W5_KE7_BP_LOW_PAGES:-}"
BP_WAIT_TIMEOUT_MS="${W5_KE7_BP_WAIT_TIMEOUT_MS:-}"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
MATRIX_RUN_ID="${W5_KE7_RUN_ID:-w5_ke7_${RUN_TS}_$$_${RANDOM}}"
LOG_ROOT_BASE="${W5_KE7_LOG_ROOT:-/tmp/tachyon_w5_ke7_matrix}"
MATRIX_ROOT="${LOG_ROOT_BASE}/${MATRIX_RUN_ID}"
RUNS_ROOT="${MATRIX_ROOT}/runs"
INDEX_FILE="${W5_KE7_INDEX_FILE:-${MATRIX_ROOT}/matrix_summary.tsv}"

ensure_positive_uint 'W5_KE7_TARGET_SEC' "${TARGET_SEC}"
ensure_positive_uint 'W5_KE7_BENCH_DURATION_SEC' "${BENCH_DURATION_SEC}"
MIN_BENCH_TIMEOUT_SEC=$((BENCH_DURATION_SEC + 60))
if (( MIN_BENCH_TIMEOUT_SEC < 120 )); then
  MIN_BENCH_TIMEOUT_SEC=120
fi
BENCH_TIMEOUT_SEC="${W5_KE7_BENCH_TIMEOUT_SEC:-${MIN_BENCH_TIMEOUT_SEC}}"
ensure_positive_uint 'W5_KE7_BENCH_TIMEOUT_SEC' "${BENCH_TIMEOUT_SEC}"
ensure_positive_uint 'W5_KE7_IO_SIZE_BYTES' "${IO_SIZE_BYTES}"
ensure_positive_uint 'W5_KE7_PREFILL_IO_SIZE_BYTES' "${PREFILL_IO_SIZE_BYTES}"
ensure_positive_uint 'W5_KE7_PREFILL_BARRIER_BYTES' "${PREFILL_BARRIER_BYTES}"
if [[ -z "${PREFILL_FSYNC_INTERVAL_OPS}" ]]; then
  PREFILL_FSYNC_INTERVAL_OPS=$(((PREFILL_BARRIER_BYTES + IO_SIZE_BYTES - 1) / IO_SIZE_BYTES))
fi
if ! is_uint "${PREFILL_FSYNC_INTERVAL_OPS}" || (( PREFILL_FSYNC_INTERVAL_OPS <= 0 )); then
  echo "[W5KE7] ERROR: W5_KE7_PREFILL_FSYNC_INTERVAL_OPS must be a positive integer after resolution (got '${PREFILL_FSYNC_INTERVAL_OPS}')." >&2
  exit 2
fi
if [[ "${SKIP_PREFILL_FINAL_FSYNC}" != '0' && "${SKIP_PREFILL_FINAL_FSYNC}" != '1' ]]; then
  echo "[W5KE7] ERROR: W5_KE7_SKIP_PREFILL_FINAL_FSYNC must be 0 or 1 (got '${SKIP_PREFILL_FINAL_FSYNC}')." >&2
  exit 2
fi
ensure_positive_uint 'W5_KE7_MIXED_HOT_REGION_BYTES' "${MIXED_HOT_REGION_BYTES}"
ensure_ratio_pct 'W5_KE7_MIXED_SEQ_READ_PCT' "${MIXED_SEQ_READ_PCT}"
ensure_ratio_pct 'W5_KE7_MIXED_HOT_WRITE_PCT' "${MIXED_HOT_WRITE_PCT}"
ensure_optional_positive_uint 'W5_KE7_BP_HIGH_PAGES' "${BP_HIGH_PAGES}"
ensure_optional_positive_uint 'W5_KE7_BP_LOW_PAGES' "${BP_LOW_PAGES}"
ensure_optional_positive_uint 'W5_KE7_BP_WAIT_TIMEOUT_MS' "${BP_WAIT_TIMEOUT_MS}"

if [[ -n "${BP_HIGH_PAGES}" || -n "${BP_LOW_PAGES}" ]]; then
  if [[ -z "${BP_HIGH_PAGES}" || -z "${BP_LOW_PAGES}" ]]; then
    echo "[W5KE7] ERROR: W5_KE7_BP_HIGH_PAGES and W5_KE7_BP_LOW_PAGES must be set together." >&2
    exit 2
  fi
  if (( BP_LOW_PAGES > BP_HIGH_PAGES )); then
    echo "[W5KE7] ERROR: W5_KE7_BP_LOW_PAGES must be <= W5_KE7_BP_HIGH_PAGES (${BP_LOW_PAGES} > ${BP_HIGH_PAGES})." >&2
    exit 2
  fi
fi

BP_HIGH_PAGES_SUMMARY="${BP_HIGH_PAGES:-INHERIT}"
BP_LOW_PAGES_SUMMARY="${BP_LOW_PAGES:-INHERIT}"
BP_WAIT_TIMEOUT_MS_SUMMARY="${BP_WAIT_TIMEOUT_MS:-INHERIT}"

read -r -a READ_PCTS <<< "${MIXED_READ_PCTS_RAW//,/ }"
if (( ${#READ_PCTS[@]} == 0 )); then
  echo "[W5KE7] ERROR: W5_KE7_MIXED_READ_PCTS must provide at least one ratio." >&2
  exit 2
fi

mkdir -p "${RUNS_ROOT}" "$(dirname "${INDEX_FILE}")"
write_index_header

log "matrix_run_id=${MATRIX_RUN_ID} pool_size=${TACHYON_POOL_SIZE} lt_shm_target_bytes=${LT_SHM_TARGET_BYTES} gt_shm_target_bytes=${GT_SHM_TARGET_BYTES} target_sec=${TARGET_SEC} bench_duration_sec=${BENCH_DURATION_SEC} bench_timeout_sec=${BENCH_TIMEOUT_SEC} prefill_io_size_bytes=${PREFILL_IO_SIZE_BYTES} prefill_barrier_bytes=${PREFILL_BARRIER_BYTES} prefill_fsync_interval_ops=${PREFILL_FSYNC_INTERVAL_OPS} skip_prefill_final_fsync=${SKIP_PREFILL_FINAL_FSYNC} bp_high_pages=${BP_HIGH_PAGES_SUMMARY} bp_low_pages=${BP_LOW_PAGES_SUMMARY} bp_wait_timeout_ms=${BP_WAIT_TIMEOUT_MS_SUMMARY} exec_model=${EXEC_MODEL} bench_workload=${BENCH_WORKLOAD} read_pcts=${READ_PCTS[*]} io_size_bytes=${IO_SIZE_BYTES}"

OVERALL_RC=0
for read_pct in "${READ_PCTS[@]}"; do
  ensure_ratio_pct 'W5_KE7_MIXED_READ_PCT' "${read_pct}"
  write_pct=$((100 - read_pct))

  run_profile '<SHM' "lt_shm_read${read_pct}_write${write_pct}" "${LT_SHM_TARGET_BYTES}" "${read_pct}"
  profile_rc=$?
  if (( profile_rc != 0 )); then
    OVERALL_RC=1
  fi

  run_profile '>SHM' "gt_shm_read${read_pct}_write${write_pct}" "${GT_SHM_TARGET_BYTES}" "${read_pct}"
  profile_rc=$?
  if (( profile_rc != 0 )); then
    OVERALL_RC=1
  fi
done

log "matrix_root=${MATRIX_ROOT}"
log "index_file=${INDEX_FILE}"

exit "${OVERALL_RC}"
