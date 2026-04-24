#!/usr/bin/env bash
set -u -o pipefail
set +e

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "${ROOT_DIR}"
SHM_JANITOR_SCRIPT="${ROOT_DIR}/tests/scripts/cleanup_stale_shm.sh"
SHM_JANITOR_PRE_REPORT_NAME='cleanup_stale_shm_pre_matrix.env'
SHM_JANITOR_POST_REPORT_NAME='cleanup_stale_shm_post_profile.env'
SHM_JANITOR_PREFIXES=(
  'tachyon_h6b2_single_'
  'tachyon_shm_pool_thesis_suite_'
  'h6b2_single_probe_'
)
SHM_JANITOR_STALE_AGE_SEC=900
SHM_JANITOR_FRESH_ORPHAN_AGE_SEC=0

if [[ ! -f "tachyon.env" ]]; then
  echo "[W5KE7] ERROR: tachyon.env not found at project root." >&2
  exit 1
fi

source tachyon.env

usage() {
  cat <<'EOF'
Usage: bash tests/scripts/run_w5_ke7_matrix.sh [--dry-run] [--help]

Environment overrides:
  W5_KE7_DRY_RUN=1              Plan profiles and write suite artifacts without executing runs.
  W5_KE7_LOG_ROOT=<path>        Safe disk-backed root for matrix outputs.
  W5_KE7_MATRIX_ROOT=<path>     Explicit matrix run root (overrides LOG_ROOT/RUN_ID composition).
  W5_KE7_RUN_ID=<id>            Stable matrix run identifier.
  W5_KE7_INDEX_FILE=<path>      Override matrix_summary.tsv path.
  W5_KE7_BP_MODE=<auto|off>     Pass TACHYON_BP_MODE through to shim runs.
  W5_KE7_LOCK_TIMEOUT_MS_SHIM   Override shim per-file lock timeout for W5/KE7 runs.
  W5_KE7_LOCK_LEASE_MS_SHIM     Override shim per-file lock lease for W5/KE7 runs.
EOF
}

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
import plistlib
import shutil
import subprocess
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

def darwin_reason(candidate: pathlib.Path):
    df_result = subprocess.run(['df', '-P', str(candidate)], capture_output=True, text=True, check=False)
    if df_result.returncode != 0:
        raise RuntimeError(df_result.stderr.strip() or 'df -P failed')
    lines = [line for line in df_result.stdout.splitlines() if line.strip()]
    if len(lines) < 2:
        raise RuntimeError('unexpected df -P output')
    source = lines[1].split()[0]
    source_lower = source.lower()
    if source_lower == 'tmpfs' or source_lower.startswith('ram://'):
        return f'{source} for {candidate}'
    hdiutil = shutil.which('hdiutil')
    if not source.startswith('/dev/disk') or not hdiutil:
        return None
    info_result = subprocess.run([hdiutil, 'info', '-plist'], capture_output=True, check=False)
    if info_result.returncode != 0 or not info_result.stdout:
        return None
    payload = plistlib.loads(info_result.stdout)
    for image in payload.get('images', []):
        image_path = image.get('image-path') or image.get('image-path-name') or image.get('image-alias') or ''
        if isinstance(image_path, bytes):
            image_path = image_path.decode('utf-8', errors='replace')
        if not str(image_path).startswith('ram://'):
            continue
        for entity in image.get('system-entities', []):
            if entity.get('dev-entry') == source:
                return f'ram:// device {source}'
    return None

candidate = nearest_existing(pathlib.Path(sys.argv[1]).expanduser())
try:
    if sys.platform.startswith('linux'):
        reason = linux_reason(candidate)
    elif sys.platform == 'darwin':
        reason = darwin_reason(candidate)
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
      echo "[W5KE7] ERROR: output root must not be on tmpfs or a memory-backed disk (path=${path}; ${reason})" >&2
      exit 2
      ;;
    *)
      echo "[W5KE7] ERROR: failed to inspect output root mount (path=${path}; ${reason:-unknown error})" >&2
      exit 2
      ;;
  esac
}

resolve_matrix_root() {
  local log_root_base="$1"
  local matrix_root_override="$2"
  local matrix_run_id="$3"
  local matrix_root

  if [[ -n "${matrix_root_override}" ]]; then
    matrix_root="$(resolve_path "${matrix_root_override}")"
  else
    matrix_root="${log_root_base}/${matrix_run_id}"
  fi
  ensure_output_root_not_memory_backed "${matrix_root}"
  printf '%s\n' "${matrix_root}"
}

write_matrix_manifest() {
  python3 - "${MANIFEST_FILE}" "${MATRIX_RUN_ID}" "${MATRIX_MODE}" "${PROFILE_SCOPE}" "${MATRIX_ROOT}" "${INDEX_FILE}" "${DECISION_FILE}" "${STATUS_FILE}" <<'PY'
import json
import pathlib
import sys
path = pathlib.Path(sys.argv[1])
payload = {
    'suite': 'w5',
    'run_id': sys.argv[2],
    'mode': sys.argv[3],
    'profile_scope': sys.argv[4],
    'output_dir': sys.argv[5],
    'result_csv': sys.argv[6],
    'decision_path': sys.argv[7],
    'env_summary_path': sys.argv[8],
}
path.write_text(json.dumps(payload, indent=2, sort_keys=True) + '\n')
PY
}

write_matrix_summary_json() {
  local status="$1"
  python3 - "${MATRIX_SUMMARY_JSON}" "${MATRIX_RUN_ID}" "${MATRIX_MODE}" "${PROFILE_SCOPE}" "${status}" "${MATRIX_ROOT}" "${RUNS_ROOT}" "${INDEX_FILE}" "${PLANNED_PROFILES}" "${EXECUTED_PROFILES}" "${SUCCESSFUL_PROFILES}" "${OVERALL_RC}" <<'PY'
import json
import pathlib
import sys
path = pathlib.Path(sys.argv[1])
payload = {
    'suite': 'w5',
    'run_id': sys.argv[2],
    'mode': sys.argv[3],
    'profile_scope': sys.argv[4],
    'status': sys.argv[5],
    'matrix_root': sys.argv[6],
    'runs_root': sys.argv[7],
    'index_file': sys.argv[8],
    'planned_profiles': int(sys.argv[9]),
    'executed_profiles': int(sys.argv[10]),
    'successful_profiles': int(sys.argv[11]),
    'overall_rc': int(sys.argv[12]),
}
path.write_text(json.dumps(payload, indent=2, sort_keys=True) + '\n')
PY
}

write_matrix_status() {
  local status="$1"
  local last_event="$2"
  cat > "${STATUS_FILE}.tmp" <<EOF
W5_KE7_RUN_ID=${MATRIX_RUN_ID}
W5_KE7_MODE=${MATRIX_MODE}
W5_KE7_PROFILE_SCOPE=${PROFILE_SCOPE}
W5_KE7_STATUS=${status}
W5_KE7_MATRIX_ROOT=${MATRIX_ROOT}
W5_KE7_RUNS_ROOT=${RUNS_ROOT}
W5_KE7_INDEX_FILE=${INDEX_FILE}
W5_KE7_MANIFEST_FILE=${MANIFEST_FILE}
W5_KE7_MATRIX_SUMMARY_JSON=${MATRIX_SUMMARY_JSON}
W5_KE7_DECISION_FILE=${DECISION_FILE}
W5_KE7_PLANNED_PROFILES=${PLANNED_PROFILES}
W5_KE7_EXECUTED_PROFILES=${EXECUTED_PROFILES}
W5_KE7_SUCCESSFUL_PROFILES=${SUCCESSFUL_PROFILES}
W5_KE7_OVERALL_RC=${OVERALL_RC}
W5_KE7_ORIGINAL_FAILURE_CLASS=${MATRIX_ORIGINAL_FAILURE_CLASS}
W5_KE7_ORIGINAL_FAILURE_STAGE=${MATRIX_ORIGINAL_FAILURE_STAGE}
W5_KE7_ORIGINAL_FAILURE_SIGNATURE=${MATRIX_ORIGINAL_FAILURE_SIGNATURE}
W5_KE7_ORIGINAL_FAILURE_RC=${MATRIX_ORIGINAL_FAILURE_RC}
W5_KE7_ORIGINAL_FAILURE_SOURCE=${MATRIX_ORIGINAL_FAILURE_SOURCE}
W5_KE7_ORIGINAL_FAILURE_REASON=${MATRIX_ORIGINAL_FAILURE_REASON}
LAST_EVENT=${last_event}
EOF
  mv "${STATUS_FILE}.tmp" "${STATUS_FILE}"
}

write_matrix_decision() {
  local status="$1"
  cat > "${DECISION_FILE}" <<EOF
W5_KE7_RUN_ID=${MATRIX_RUN_ID}
W5_KE7_MODE=${MATRIX_MODE}
W5_KE7_PROFILE_SCOPE=${PROFILE_SCOPE}
W5_KE7_STATUS=${status}
W5_KE7_MATRIX_ROOT=${MATRIX_ROOT}
W5_KE7_RUNS_ROOT=${RUNS_ROOT}
W5_KE7_INDEX_FILE=${INDEX_FILE}
W5_KE7_MANIFEST_FILE=${MANIFEST_FILE}
W5_KE7_MATRIX_SUMMARY_JSON=${MATRIX_SUMMARY_JSON}
W5_KE7_DECISION_FILE=${DECISION_FILE}
W5_KE7_PLANNED_PROFILES=${PLANNED_PROFILES}
W5_KE7_EXECUTED_PROFILES=${EXECUTED_PROFILES}
W5_KE7_SUCCESSFUL_PROFILES=${SUCCESSFUL_PROFILES}
W5_KE7_OVERALL_RC=${OVERALL_RC}
W5_KE7_RECOMMENDATION=$([[ "${status}" == 'SUCCESS' || "${status}" == 'DRY_RUN_READY' ]] && echo READY || echo KEEP_BLOCKED)
original_failure_class=${MATRIX_ORIGINAL_FAILURE_CLASS}
original_failure_stage=${MATRIX_ORIGINAL_FAILURE_STAGE}
original_failure_signature=${MATRIX_ORIGINAL_FAILURE_SIGNATURE}
original_failure_rc=${MATRIX_ORIGINAL_FAILURE_RC}
original_failure_source=${MATRIX_ORIGINAL_FAILURE_SOURCE}
original_failure_reason=${MATRIX_ORIGINAL_FAILURE_REASON}
EOF
}

log() {
  printf '%s %s\n' '[W5KE7]' "$*" >&2
}

recommendation_is_ready() {
  local recommendation="${1:-}"
  case "${recommendation^^}" in
    READY|PASS|COMPLETED)
      return 0
      ;;
    *)
      return 1
      ;;
  esac
}

correctness_summary_is_clean() {
  local summary="${1:-}"
  local token
  local normalized="${summary,,}"

  case "${normalized}" in
    ''|missing_decision|missing_status_and_decision|insufficient_evidence)
      return 1
      ;;
  esac

  if [[ "${normalized}" != *mismatch* ]]; then
    return 0
  fi

  for token in ${normalized//[;,]/ }; do
    if [[ "${token}" == *mismatch* && "${token}" == *=* && "${token}" != *=0 ]]; then
      return 1
    fi
  done
  return 0
}

profile_contract_is_ready() {
  local profile_rc="${1:-1}"
  local recommendation="${2:-}"
  local decision_present="${3:-0}"
  local evidence_status="${4:-UNKNOWN}"
  local correctness_summary="${5:-}"

  if (( profile_rc != 0 )); then
    return 1
  fi
  recommendation_is_ready "${recommendation}" || return 1
  [[ "${decision_present}" == '1' ]] || return 1
  [[ "${evidence_status^^}" == 'COMPLETE' ]] || return 1
  correctness_summary_is_clean "${correctness_summary}" || return 1
  return 0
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
  printf '%s\n' 'profile	ws_scope	read_pct	write_pct	target_bytes	io_size_bytes	hot_region_bytes	bp_high_pages	bp_low_pages	bp_wait_timeout_ms	run_dir	decision_file	tail_latency_timeseries	pool_timeseries	mechanism_timeseries	status_file	run_rc	recommendation	decision_present	decision_evidence_status	mechanism_sample_count	read_miss_max	range_get_requests_max	range_get_bytes_max	range_get_avg_bytes_max	queue_depth_peak_max	pool_min_free_pages	pool_max_dirty_pages	pool_max_pinned_pages	pool_gate_throttled_count	tail_latency_sample_count	tail_latency_drift_summary	mechanism_last_gate_state	target_sec	bench_duration_sec	bench_timeout_sec	prefill_io_size_bytes	prefill_fsync_interval_ops	skip_prefill_final_fsync	bench_seq_read_ops_total	bench_rand_read_ops_total	bench_hot_write_ops_total	bench_cold_write_ops_total	bench_mixed_split_summary	bench_mixed_read_verify_ok_total	bench_mixed_read_verify_samples_total	bench_mixed_read_verify_mismatches_total	bench_mixed_read_verify_sample_stride_max	bench_mixed_read_verify_expected_tag_bytes_max	bench_correctness_summary	mechanism_file_pending_remote_commit_pages_max	mechanism_file_pinned_pages_max	mechanism_queue_depth_samples_max	mechanism_queue_depth_sum_max	mechanism_queue_pending_max	mechanism_queue_inflight_max	mechanism_queue_pending_peak_max	mechanism_queue_inflight_peak_max	mechanism_queue_depth_nonzero_samples_max	mechanism_queue_depth_ge_2_samples_max	mechanism_queue_depth_ge_4_samples_max	mechanism_backpressure_notify_open_total_max	mechanism_backpressure_enter_throttled_total_max	mechanism_backpressure_exit_throttled_total_max	mechanism_backpressure_wait_wakeup_total_max	mechanism_backpressure_wait_timeout_total_max	mechanism_dirty_pinned_summary	mechanism_queue_backpressure_summary	mechanism_consistency_summary	original_failure_class	original_failure_stage	original_failure_signature	original_failure_rc	original_failure_source	original_failure_reason' > "${INDEX_FILE}"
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

run_shm_janitor() {
  local phase="$1"
  local report_file="$2"
  local age_sec="$3"
  shift 3
  local prefix
  local janitor_rc
  local -a janitor_cmd
  local -a janitor_prefixes=("$@")

  if [[ ! -f "${SHM_JANITOR_SCRIPT}" ]]; then
    echo "[W5KE7] ERROR: shm janitor script not found: ${SHM_JANITOR_SCRIPT}" >&2
    return 1
  fi
  if ! is_uint "${age_sec}"; then
    echo "[W5KE7] ERROR: shm janitor age_sec must be a non-negative integer (phase=${phase}; age_sec=${age_sec})." >&2
    return 2
  fi
  if (( ${#janitor_prefixes[@]} == 0 )); then
    echo "[W5KE7] ERROR: shm janitor requires at least one prefix (phase=${phase})." >&2
    return 2
  fi

  mkdir -p "$(dirname "${report_file}")"
  janitor_cmd=(bash "${SHM_JANITOR_SCRIPT}")
  for prefix in "${janitor_prefixes[@]}"; do
    janitor_cmd+=(--prefix "${prefix}")
  done
  janitor_cmd+=(--age-sec "${age_sec}" --report "${report_file}")

  log "shm_janitor phase=${phase} age_sec=${age_sec} report=${report_file}"
  "${janitor_cmd[@]}"
  janitor_rc=$?
  if (( janitor_rc != 0 )); then
    echo "[W5KE7] ERROR: shm janitor failed (phase=${phase}; age_sec=${age_sec}; report=${report_file}; rc=${janitor_rc})." >&2
  fi
  return "${janitor_rc}"
}

build_profile_shm_janitor_prefixes() {
  local run_id="$1"
  printf '%s\n' \
    "tachyon_h6b2_single_${run_id}" \
    "tachyon_shm_pool_${run_id}" \
    "h6b2_probe_${run_id}_" \
    "h6b2_single_probe_${run_id}_" \
    "tachyon_read_miss_probe_${run_id}_"
}

run_post_profile_backend_cleanup() {
  local profile_run_id="$1"
  local cleanup_output_dir="${LAST_RUN_DIR}/backend_cleanup_post_profile"
  local cleanup_run_id="${profile_run_id}_backend_cleanup_post_profile"
  local backend_kind
  local cleanup_rc

  backend_kind="$(resolve_post_profile_backend_kind)"
  mkdir -p "${cleanup_output_dir}"
  log "backend_cleanup phase=post_profile run_id=${cleanup_run_id} output_dir=${cleanup_output_dir} backend_kind=${backend_kind}"
  python3 "${ROOT_DIR}/tests/scripts/cleanup_backend_s3.py" \
    --output-dir "${cleanup_output_dir}" \
    --run-id "${cleanup_run_id}" \
    --required-free-gib 0 \
    --backend-kind "${backend_kind}"
  cleanup_rc=$?
  if (( cleanup_rc != 0 )); then
    echo "[W5KE7] ERROR: post-profile backend cleanup failed (profile_run_id=${profile_run_id}; output_dir=${cleanup_output_dir}; rc=${cleanup_rc})." >&2
  fi
  return "${cleanup_rc}"
}

resolve_post_profile_backend_kind() {
  local explicit_backend_kind="${LT2_BACKEND_KIND:-${LONGTEST_LT2_BACKEND_KIND:-${TACHYON_LT2_BACKEND_KIND:-}}}"
  local runtime_roots="${LT2_RUNTIME_ROOTS:-${LONGTEST_RUNTIME_ROOTS:-${TACHYON_RUNTIME_ROOTS:-}}}"

  if [[ -n "${explicit_backend_kind}" ]]; then
    printf '%s\n' "${explicit_backend_kind}"
    return 0
  fi
  if [[ -n "${LOCALSTACK_VOLUME_DIR:-}" ]]; then
    printf '%s\n' 'localstack_s3'
    return 0
  fi
  if [[ -n "${runtime_roots}" ]]; then
    printf '%s\n' 'generic_s3'
    return 0
  fi
  printf '%s\n' 'generic_s3'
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
  local run_rc recommendation decision_present decision_evidence_status mechanism_sample_count
  local read_miss_max range_get_requests_max range_get_bytes_max range_get_avg_bytes_max queue_depth_peak_max
  local pool_min_free_pages pool_max_dirty_pages pool_max_pinned_pages pool_gate_throttled_count
  local tail_latency_sample_count tail_latency_drift_summary mechanism_last_gate_state
  local bench_seq_read_ops_total bench_rand_read_ops_total bench_hot_write_ops_total bench_cold_write_ops_total
  local bench_mixed_split_summary bench_mixed_read_verify_ok_total bench_mixed_read_verify_samples_total
  local bench_mixed_read_verify_mismatches_total bench_mixed_read_verify_sample_stride_max
  local bench_mixed_read_verify_expected_tag_bytes_max bench_correctness_summary
  local mechanism_file_pending_remote_commit_pages_max mechanism_file_pinned_pages_max
  local mechanism_queue_depth_samples_max mechanism_queue_depth_sum_max
  local mechanism_queue_pending_max mechanism_queue_inflight_max
  local mechanism_queue_pending_peak_max mechanism_queue_inflight_peak_max
  local mechanism_queue_depth_nonzero_samples_max mechanism_queue_depth_ge_2_samples_max mechanism_queue_depth_ge_4_samples_max
  local mechanism_backpressure_notify_open_total_max mechanism_backpressure_enter_throttled_total_max
  local mechanism_backpressure_exit_throttled_total_max mechanism_backpressure_wait_wakeup_total_max mechanism_backpressure_wait_timeout_total_max
  local mechanism_dirty_pinned_summary mechanism_queue_backpressure_summary mechanism_consistency_summary
  local original_failure_class original_failure_stage original_failure_signature
  local original_failure_rc original_failure_source original_failure_reason
  local -a run_env
  local effective_bp_high_pages effective_bp_low_pages
  local effective_bp_high_pages_summary effective_bp_low_pages_summary

  LAST_RUN_DIR="${run_dir}"
  LAST_PROFILE_LABEL="${profile_label}"
  effective_bp_high_pages="${BP_HIGH_PAGES}"
  effective_bp_low_pages="${BP_LOW_PAGES}"
  if [[ "${ws_scope}" == '>SHM' && -z "${BP_MODE}" && -z "${effective_bp_high_pages}" && -z "${effective_bp_low_pages}" ]]; then
    effective_bp_high_pages="${GT_SHM_BP_HIGH_PAGES_DEFAULT}"
    effective_bp_low_pages="${GT_SHM_BP_LOW_PAGES_DEFAULT}"
  fi
  effective_bp_high_pages_summary="${effective_bp_high_pages:-INHERIT}"
  effective_bp_low_pages_summary="${effective_bp_low_pages:-INHERIT}"
  log "profile=${profile_label} target_bytes=${target_bytes} io_size_bytes=${IO_SIZE_BYTES} read_pct=${read_pct} target_sec=${TARGET_SEC} bench_duration_sec=${BENCH_DURATION_SEC} bench_timeout_sec=${BENCH_TIMEOUT_SEC} prefill_io_size_bytes=${PREFILL_IO_SIZE_BYTES} prefill_barrier_bytes=${PREFILL_BARRIER_BYTES} prefill_fsync_interval_ops=${PREFILL_FSYNC_INTERVAL_OPS} skip_prefill_final_fsync=${SKIP_PREFILL_FINAL_FSYNC} bp_mode=${BP_MODE_SUMMARY} bp_high_pages=${effective_bp_high_pages_summary} bp_low_pages=${effective_bp_low_pages_summary} bp_wait_timeout_ms=${BP_WAIT_TIMEOUT_MS_SUMMARY} shim_lock_timeout_ms=${LOCK_TIMEOUT_MS_SHIM} shim_lock_lease_ms=${LOCK_LEASE_MS_SHIM} run_id=${run_id}"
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
    "TACHYON_LOCK_TIMEOUT_MS_SHIM=${LOCK_TIMEOUT_MS_SHIM}"
    "TACHYON_LOCK_LEASE_MS_SHIM=${LOCK_LEASE_MS_SHIM}"
  )
  if [[ -n "${BP_MODE}" ]]; then
    run_env+=("TACHYON_BP_MODE=${BP_MODE}")
  fi
  if [[ -n "${effective_bp_high_pages}" ]]; then
    run_env+=(
      "TACHYON_BP_HIGH_PAGES=${effective_bp_high_pages}"
      "TACHYON_BP_LOW_PAGES=${effective_bp_low_pages}"
    )
  fi
  if [[ -n "${BP_WAIT_TIMEOUT_MS}" ]]; then
    run_env+=("TACHYON_BP_WAIT_TIMEOUT_MS=${BP_WAIT_TIMEOUT_MS}")
  fi
  env "${run_env[@]}" bash tests/scripts/run_h6b2_10h_window.sh
  run_rc=$?

  if [[ -r "${decision_file}" ]]; then
    recommendation="$(read_key "${decision_file}" 'H6B2_RECOMMENDATION' "$(read_key "${decision_file}" 'recommendation' 'UNKNOWN')")"
    decision_present='1'
    decision_evidence_status="$(read_key "${decision_file}" 'H6B2_EVIDENCE_STATUS' 'UNKNOWN')"
    mechanism_sample_count="$(read_key "${decision_file}" 'H6B2_MECHANISM_TIMESERIES_SAMPLE_COUNT' 'NA')"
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
    bench_mixed_read_verify_ok_total="$(read_key "${decision_file}" 'H6B2_BENCH_MIXED_READ_VERIFY_OK_TOTAL' '0')"
    bench_mixed_read_verify_samples_total="$(read_key "${decision_file}" 'H6B2_BENCH_MIXED_READ_VERIFY_SAMPLES_TOTAL' '0')"
    bench_mixed_read_verify_mismatches_total="$(read_key "${decision_file}" 'H6B2_BENCH_MIXED_READ_VERIFY_MISMATCHES_TOTAL' '0')"
    bench_mixed_read_verify_sample_stride_max="$(read_key "${decision_file}" 'H6B2_BENCH_MIXED_READ_VERIFY_SAMPLE_STRIDE_MAX' '0')"
    bench_mixed_read_verify_expected_tag_bytes_max="$(read_key "${decision_file}" 'H6B2_BENCH_MIXED_READ_VERIFY_EXPECTED_TAG_BYTES_MAX' '0')"
    bench_correctness_summary="$(read_key "${decision_file}" 'H6B2_BENCH_CORRECTNESS_SUMMARY' 'NA')"
    mechanism_file_pending_remote_commit_pages_max="$(read_key "${decision_file}" 'H6B2_MECHANISM_TIMESERIES_MAX_FILE_PENDING_REMOTE_COMMIT_PAGES' '0')"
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
    original_failure_class="$(read_key "${decision_file}" 'original_failure_class' "$(read_key "${status_file}" 'ORIGINAL_FAILURE_CLASS' "$(read_key "${decision_file}" 'H6B2_LAST_CLASS' "$(read_key "${status_file}" 'LAST_CLASS' '')")")")"
    original_failure_stage="$(read_key "${decision_file}" 'original_failure_stage' "$(read_key "${status_file}" 'ORIGINAL_FAILURE_STAGE' "$(read_key "${status_file}" 'LAST_CASE' '')")")"
    original_failure_rc="$(read_key "${decision_file}" 'original_failure_rc' "$(read_key "${status_file}" 'ORIGINAL_FAILURE_RC' "$(read_key "${status_file}" 'LAST_RC' "${run_rc}")")")"
    original_failure_source="$(read_key "${decision_file}" 'original_failure_source' "$(read_key "${status_file}" 'ORIGINAL_FAILURE_SOURCE' "$(read_key "${status_file}" 'LAST_LOG' "${status_file}")")")"
    original_failure_reason="$(read_key "${decision_file}" 'original_failure_reason' "$(read_key "${status_file}" 'ORIGINAL_FAILURE_REASON' "$(read_key "${decision_file}" 'failure_reason' "$(read_key "${status_file}" 'WORKER_EXIT_REASON' '')")")")"
  elif [[ -r "${status_file}" ]]; then
    recommendation='MISSING_DECISION'
    decision_present='0'
    decision_evidence_status='MISSING_DECISION'
    mechanism_sample_count='NA'
    read_miss_max='NA'
    range_get_requests_max='NA'
    range_get_bytes_max='NA'
    range_get_avg_bytes_max='NA'
    queue_depth_peak_max='NA'
    pool_min_free_pages='NA'
    pool_max_dirty_pages='NA'
    pool_max_pinned_pages='NA'
    pool_gate_throttled_count='NA'
    tail_latency_sample_count='NA'
    tail_latency_drift_summary='MISSING_DECISION'
    mechanism_last_gate_state='NA'
    bench_seq_read_ops_total='NA'
    bench_rand_read_ops_total='NA'
    bench_hot_write_ops_total='NA'
    bench_cold_write_ops_total='NA'
    bench_mixed_split_summary='NA'
    bench_mixed_read_verify_ok_total='NA'
    bench_mixed_read_verify_samples_total='NA'
    bench_mixed_read_verify_mismatches_total='NA'
    bench_mixed_read_verify_sample_stride_max='NA'
    bench_mixed_read_verify_expected_tag_bytes_max='NA'
    bench_correctness_summary='MISSING_DECISION'
    mechanism_file_pending_remote_commit_pages_max='NA'
    mechanism_file_pinned_pages_max='NA'
    mechanism_queue_depth_samples_max='NA'
    mechanism_queue_depth_sum_max='NA'
    mechanism_queue_pending_max='NA'
    mechanism_queue_inflight_max='NA'
    mechanism_queue_pending_peak_max='NA'
    mechanism_queue_inflight_peak_max='NA'
    mechanism_queue_depth_nonzero_samples_max='NA'
    mechanism_queue_depth_ge_2_samples_max='NA'
    mechanism_queue_depth_ge_4_samples_max='NA'
    mechanism_backpressure_notify_open_total_max='NA'
    mechanism_backpressure_enter_throttled_total_max='NA'
    mechanism_backpressure_exit_throttled_total_max='NA'
    mechanism_backpressure_wait_wakeup_total_max='NA'
    mechanism_backpressure_wait_timeout_total_max='NA'
    mechanism_dirty_pinned_summary='NA'
    mechanism_queue_backpressure_summary='NA'
    mechanism_consistency_summary='MISSING_DECISION'
    original_failure_class="$(read_key "${status_file}" 'ORIGINAL_FAILURE_CLASS' "$(read_key "${status_file}" 'LAST_CLASS' '')")"
    original_failure_stage="$(read_key "${status_file}" 'ORIGINAL_FAILURE_STAGE' "$(read_key "${status_file}" 'LAST_CASE' '')")"
    original_failure_rc="$(read_key "${status_file}" 'ORIGINAL_FAILURE_RC' "$(read_key "${status_file}" 'LAST_RC' "${run_rc}")")"
    original_failure_source="$(read_key "${status_file}" 'ORIGINAL_FAILURE_SOURCE' "$(read_key "${status_file}" 'LAST_LOG' "${status_file}")")"
    original_failure_reason="$(read_key "${status_file}" 'ORIGINAL_FAILURE_REASON' "$(read_key "${status_file}" 'WORKER_EXIT_REASON' '')")"
  else
    recommendation='MISSING_STATUS_AND_DECISION'
    decision_present='0'
    decision_evidence_status='MISSING_STATUS_AND_DECISION'
    mechanism_sample_count='NA'
    read_miss_max='NA'
    range_get_requests_max='NA'
    range_get_bytes_max='NA'
    range_get_avg_bytes_max='NA'
    queue_depth_peak_max='NA'
    pool_min_free_pages='NA'
    pool_max_dirty_pages='NA'
    pool_max_pinned_pages='NA'
    pool_gate_throttled_count='NA'
    tail_latency_sample_count='NA'
    tail_latency_drift_summary='MISSING_STATUS_AND_DECISION'
    mechanism_last_gate_state='NA'
    bench_seq_read_ops_total='NA'
    bench_rand_read_ops_total='NA'
    bench_hot_write_ops_total='NA'
    bench_cold_write_ops_total='NA'
    bench_mixed_split_summary='NA'
    bench_mixed_read_verify_ok_total='NA'
    bench_mixed_read_verify_samples_total='NA'
    bench_mixed_read_verify_mismatches_total='NA'
    bench_mixed_read_verify_sample_stride_max='NA'
    bench_mixed_read_verify_expected_tag_bytes_max='NA'
    bench_correctness_summary='MISSING_STATUS_AND_DECISION'
    mechanism_file_pending_remote_commit_pages_max='NA'
    mechanism_file_pinned_pages_max='NA'
    mechanism_queue_depth_samples_max='NA'
    mechanism_queue_depth_sum_max='NA'
    mechanism_queue_pending_max='NA'
    mechanism_queue_inflight_max='NA'
    mechanism_queue_pending_peak_max='NA'
    mechanism_queue_inflight_peak_max='NA'
    mechanism_queue_depth_nonzero_samples_max='NA'
    mechanism_queue_depth_ge_2_samples_max='NA'
    mechanism_queue_depth_ge_4_samples_max='NA'
    mechanism_backpressure_notify_open_total_max='NA'
    mechanism_backpressure_enter_throttled_total_max='NA'
    mechanism_backpressure_exit_throttled_total_max='NA'
    mechanism_backpressure_wait_wakeup_total_max='NA'
    mechanism_backpressure_wait_timeout_total_max='NA'
    mechanism_dirty_pinned_summary='NA'
    mechanism_queue_backpressure_summary='NA'
    mechanism_consistency_summary='MISSING_STATUS_AND_DECISION'
    original_failure_class=''
    original_failure_stage=''
    original_failure_rc=''
    original_failure_source=''
    original_failure_reason=''
  fi

  original_failure_signature="$(read_key "${decision_file}" 'original_failure_signature' '')"
  if [[ -z "${original_failure_signature}" && ( -n "${original_failure_class}" || -n "${original_failure_stage}" || -n "${original_failure_rc}" || -n "${original_failure_source}" ) ]]; then
    original_failure_signature="class=${original_failure_class};stage=${original_failure_stage};rc=${original_failure_rc};source=${original_failure_source}"
  fi

  LAST_PROFILE_RECOMMENDATION="${recommendation}"
  LAST_PROFILE_DECISION_PRESENT="${decision_present}"
  LAST_PROFILE_EVIDENCE_STATUS="${decision_evidence_status}"
  LAST_PROFILE_BENCH_CORRECTNESS_SUMMARY="${bench_correctness_summary}"
  LAST_PROFILE_ORIGINAL_FAILURE_CLASS="${original_failure_class}"
  LAST_PROFILE_ORIGINAL_FAILURE_STAGE="${original_failure_stage}"
  LAST_PROFILE_ORIGINAL_FAILURE_SIGNATURE="${original_failure_signature}"
  LAST_PROFILE_ORIGINAL_FAILURE_RC="${original_failure_rc}"
  LAST_PROFILE_ORIGINAL_FAILURE_SOURCE="${original_failure_source}"
  LAST_PROFILE_ORIGINAL_FAILURE_REASON="${original_failure_reason}"

  append_index_row \
    "${profile_label}" \
    "${ws_scope}" \
    "${read_pct}" \
    "${write_pct}" \
    "${target_bytes}" \
    "${IO_SIZE_BYTES}" \
    "${MIXED_HOT_REGION_BYTES}" \
    "${effective_bp_high_pages_summary}" \
    "${effective_bp_low_pages_summary}" \
    "${BP_WAIT_TIMEOUT_MS_SUMMARY}" \
    "${run_dir}" \
    "${decision_file}" \
    "${tail_latency_timeseries}" \
    "${pool_timeseries}" \
    "${mechanism_timeseries}" \
    "${status_file}" \
    "${run_rc}" \
    "${recommendation}" \
    "${decision_present}" \
    "${decision_evidence_status}" \
    "${mechanism_sample_count}" \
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
    "${bench_mixed_read_verify_ok_total}" \
    "${bench_mixed_read_verify_samples_total}" \
    "${bench_mixed_read_verify_mismatches_total}" \
    "${bench_mixed_read_verify_sample_stride_max}" \
    "${bench_mixed_read_verify_expected_tag_bytes_max}" \
    "${bench_correctness_summary}" \
    "${mechanism_file_pending_remote_commit_pages_max}" \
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
    "${mechanism_consistency_summary}" \
    "${original_failure_class}" \
    "${original_failure_stage}" \
    "${original_failure_signature}" \
    "${original_failure_rc}" \
    "${original_failure_source}" \
    "${original_failure_reason}"

  return "${run_rc}"
}

execute_profile() {
  local ws_scope="$1"
  local profile_slug="$2"
  local target_bytes="$3"
  local read_pct="$4"
  local profile_run_id="${MATRIX_RUN_ID}_${profile_slug}"
  local profile_rc
  local profile_ready=0
  local janitor_report
  local prefix
  local -a profile_janitor_prefixes=()

  while IFS= read -r prefix; do
    profile_janitor_prefixes+=("${prefix}")
  done < <(build_profile_shm_janitor_prefixes "${profile_run_id}")

  run_profile "${ws_scope}" "${profile_slug}" "${target_bytes}" "${read_pct}"
  profile_rc=$?
  EXECUTED_PROFILES=$((EXECUTED_PROFILES + 1))
  if profile_contract_is_ready \
    "${profile_rc}" \
    "${LAST_PROFILE_RECOMMENDATION:-}" \
    "${LAST_PROFILE_DECISION_PRESENT:-0}" \
    "${LAST_PROFILE_EVIDENCE_STATUS:-UNKNOWN}" \
    "${LAST_PROFILE_BENCH_CORRECTNESS_SUMMARY:-}"; then
    profile_ready=1
    SUCCESSFUL_PROFILES=$((SUCCESSFUL_PROFILES + 1))
  fi
  if (( profile_ready == 0 )); then
    OVERALL_RC=1
    if [[ -z "${MATRIX_ORIGINAL_FAILURE_CLASS}" && -n "${LAST_PROFILE_ORIGINAL_FAILURE_CLASS:-}" ]]; then
      MATRIX_ORIGINAL_FAILURE_CLASS="${LAST_PROFILE_ORIGINAL_FAILURE_CLASS}"
      MATRIX_ORIGINAL_FAILURE_STAGE="${LAST_PROFILE_ORIGINAL_FAILURE_STAGE:-}"
      MATRIX_ORIGINAL_FAILURE_SIGNATURE="${LAST_PROFILE_ORIGINAL_FAILURE_SIGNATURE:-}"
      MATRIX_ORIGINAL_FAILURE_RC="${LAST_PROFILE_ORIGINAL_FAILURE_RC:-}"
      MATRIX_ORIGINAL_FAILURE_SOURCE="${LAST_PROFILE_ORIGINAL_FAILURE_SOURCE:-}"
      MATRIX_ORIGINAL_FAILURE_REASON="${LAST_PROFILE_ORIGINAL_FAILURE_REASON:-}"
    fi
  fi

  janitor_report="${LAST_RUN_DIR}/${SHM_JANITOR_POST_REPORT_NAME}"
  if ! run_shm_janitor \
    "post_profile_fresh:${LAST_PROFILE_LABEL}" \
    "${janitor_report}" \
    "${SHM_JANITOR_FRESH_ORPHAN_AGE_SEC}" \
    "${profile_janitor_prefixes[@]}"; then
    OVERALL_RC=1
    return 1
  fi
  if ! run_post_profile_backend_cleanup "${profile_run_id}"; then
    OVERALL_RC=1
    return 1
  fi

  return 0
}

require_cmd bash
require_cmd awk
require_cmd date
require_cmd mkdir
require_cmd python3

DRY_RUN="${W5_KE7_DRY_RUN:-0}"
while [[ $# -gt 0 ]]; do
  case "$1" in
    --dry-run)
      DRY_RUN=1
      shift
      ;;
    --help|-h)
      usage
      exit 0
      ;;
    *)
      echo "[W5KE7] ERROR: unknown option: $1" >&2
      exit 2
      ;;
  esac
done

if [[ "${DRY_RUN}" != '0' && "${DRY_RUN}" != '1' ]]; then
  echo "[W5KE7] ERROR: W5_KE7_DRY_RUN must be 0 or 1 (got '${DRY_RUN}')." >&2
  exit 2
fi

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
BP_MODE="${W5_KE7_BP_MODE:-}"
POOL_TOTAL_PAGES=0
GT_SHM_BP_HIGH_PAGES_DEFAULT=0
GT_SHM_BP_LOW_PAGES_DEFAULT=0
LOCK_TIMEOUT_MS_SHIM="${W5_KE7_LOCK_TIMEOUT_MS_SHIM:-1000}"
LOCK_LEASE_MS_SHIM="${W5_KE7_LOCK_LEASE_MS_SHIM:-${LOCK_TIMEOUT_MS_SHIM}}"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
MATRIX_RUN_ID="${W5_KE7_RUN_ID:-w5_ke7_${RUN_TS}_$$_${RANDOM}}"
LOG_ROOT_BASE="${W5_KE7_LOG_ROOT:-${ROOT_DIR}/tmp/tachyon_w5_ke7_matrix}"
MATRIX_ROOT_OVERRIDE="${W5_KE7_MATRIX_ROOT:-}"

LOG_ROOT_BASE="$(resolve_path "${LOG_ROOT_BASE}")"
ensure_output_root_not_memory_backed "${LOG_ROOT_BASE}"
MATRIX_ROOT="$(resolve_matrix_root "${LOG_ROOT_BASE}" "${MATRIX_ROOT_OVERRIDE}" "${MATRIX_RUN_ID}")"
RUNS_ROOT="${MATRIX_ROOT}/runs"
INDEX_FILE="${W5_KE7_INDEX_FILE:-${MATRIX_ROOT}/matrix_summary.tsv}"
INDEX_FILE="$(resolve_path "${INDEX_FILE}")"
STATUS_FILE="${MATRIX_ROOT}/status.env"
DECISION_FILE="${MATRIX_ROOT}/decision.out"
MANIFEST_FILE="${MATRIX_ROOT}/manifest.json"
MATRIX_SUMMARY_JSON="${MATRIX_ROOT}/matrix_summary.json"
MATRIX_MODE='EXECUTION'
if (( DRY_RUN == 1 )); then
  MATRIX_MODE='DRY_RUN'
fi

ensure_positive_uint 'W5_KE7_TARGET_SEC' "${TARGET_SEC}"
ensure_positive_uint 'W5_KE7_BENCH_DURATION_SEC' "${BENCH_DURATION_SEC}"
ensure_positive_uint 'TACHYON_PAGE_SIZE' "${TACHYON_PAGE_SIZE:-}"
if (( TACHYON_PAGE_SIZE > TACHYON_POOL_SIZE )); then
  echo "[W5KE7] ERROR: TACHYON_PAGE_SIZE must be <= TACHYON_POOL_SIZE (${TACHYON_PAGE_SIZE} > ${TACHYON_POOL_SIZE})." >&2
  exit 2
fi
POOL_TOTAL_PAGES=$((TACHYON_POOL_SIZE / TACHYON_PAGE_SIZE))
if (( POOL_TOTAL_PAGES <= 1 )); then
  echo "[W5KE7] ERROR: pool must contain at least 2 pages for >SHM backpressure defaults (pool_total_pages=${POOL_TOTAL_PAGES}; pool_size=${TACHYON_POOL_SIZE}; page_size=${TACHYON_PAGE_SIZE})." >&2
  exit 2
fi
GT_SHM_BP_HIGH_PAGES_DEFAULT=$((POOL_TOTAL_PAGES * 85 / 100))
if (( GT_SHM_BP_HIGH_PAGES_DEFAULT <= 1 )); then
  GT_SHM_BP_HIGH_PAGES_DEFAULT=2
fi
if (( GT_SHM_BP_HIGH_PAGES_DEFAULT > POOL_TOTAL_PAGES )); then
  GT_SHM_BP_HIGH_PAGES_DEFAULT="${POOL_TOTAL_PAGES}"
fi
GT_SHM_BP_LOW_PAGES_DEFAULT=$((POOL_TOTAL_PAGES * 70 / 100))
if (( GT_SHM_BP_LOW_PAGES_DEFAULT <= 0 )); then
  GT_SHM_BP_LOW_PAGES_DEFAULT=1
fi
if (( GT_SHM_BP_LOW_PAGES_DEFAULT >= GT_SHM_BP_HIGH_PAGES_DEFAULT )); then
  GT_SHM_BP_LOW_PAGES_DEFAULT=$((GT_SHM_BP_HIGH_PAGES_DEFAULT - 1))
fi
if (( GT_SHM_BP_HIGH_PAGES_DEFAULT <= GT_SHM_BP_LOW_PAGES_DEFAULT )); then
  echo "[W5KE7] ERROR: failed to derive >SHM backpressure defaults (high=${GT_SHM_BP_HIGH_PAGES_DEFAULT}; low=${GT_SHM_BP_LOW_PAGES_DEFAULT}; pool_total_pages=${POOL_TOTAL_PAGES})." >&2
  exit 2
fi
MAX_PROFILE_TARGET_BYTES="${LT_SHM_TARGET_BYTES}"
if (( GT_SHM_TARGET_BYTES > MAX_PROFILE_TARGET_BYTES )); then
  MAX_PROFILE_TARGET_BYTES="${GT_SHM_TARGET_BYTES}"
fi
BENCH_TIMEOUT_PREFILL_FLOOR_BPS=$((16 * 1024 * 1024))
BENCH_TIMEOUT_POSTRUN_GRACE_SEC=180
ESTIMATED_PREFILL_SEC=$(((MAX_PROFILE_TARGET_BYTES + BENCH_TIMEOUT_PREFILL_FLOOR_BPS - 1) / BENCH_TIMEOUT_PREFILL_FLOOR_BPS))
MIN_BENCH_TIMEOUT_SEC=$((BENCH_DURATION_SEC + ESTIMATED_PREFILL_SEC + BENCH_TIMEOUT_POSTRUN_GRACE_SEC))
if (( MIN_BENCH_TIMEOUT_SEC < 180 )); then
  MIN_BENCH_TIMEOUT_SEC=180
fi
BENCH_TIMEOUT_SEC="${W5_KE7_BENCH_TIMEOUT_SEC:-${MIN_BENCH_TIMEOUT_SEC}}"
ensure_positive_uint 'W5_KE7_BENCH_TIMEOUT_SEC' "${BENCH_TIMEOUT_SEC}"
ensure_positive_uint 'W5_KE7_IO_SIZE_BYTES' "${IO_SIZE_BYTES}"
ensure_positive_uint 'W5_KE7_PREFILL_IO_SIZE_BYTES' "${PREFILL_IO_SIZE_BYTES}"
ensure_positive_uint 'W5_KE7_PREFILL_BARRIER_BYTES' "${PREFILL_BARRIER_BYTES}"
ensure_positive_uint 'W5_KE7_LOCK_TIMEOUT_MS_SHIM' "${LOCK_TIMEOUT_MS_SHIM}"
ensure_positive_uint 'W5_KE7_LOCK_LEASE_MS_SHIM' "${LOCK_LEASE_MS_SHIM}"
if (( LOCK_LEASE_MS_SHIM < LOCK_TIMEOUT_MS_SHIM )); then
  echo "[W5KE7] ERROR: W5_KE7_LOCK_LEASE_MS_SHIM must be >= W5_KE7_LOCK_TIMEOUT_MS_SHIM (got lease=${LOCK_LEASE_MS_SHIM}, timeout=${LOCK_TIMEOUT_MS_SHIM})." >&2
  exit 2
fi
if [[ -z "${PREFILL_FSYNC_INTERVAL_OPS}" ]]; then
  PREFILL_FSYNC_INTERVAL_OPS=$(((PREFILL_BARRIER_BYTES + PREFILL_IO_SIZE_BYTES - 1) / PREFILL_IO_SIZE_BYTES))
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
if [[ -n "${BP_MODE}" && "${BP_MODE}" != 'auto' && "${BP_MODE}" != 'off' ]]; then
  echo "[W5KE7] ERROR: W5_KE7_BP_MODE must be one of: auto, off (got '${BP_MODE}')." >&2
  exit 2
fi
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
BP_MODE_SUMMARY="${BP_MODE:-INHERIT}"
PROFILE_SCOPE="${W5_KE7_PROFILE_SCOPE:-all}"
case "${PROFILE_SCOPE}" in
  all|lt_shm|gt_shm)
    ;;
  *)
    echo "[W5KE7] ERROR: unsupported W5_KE7_PROFILE_SCOPE='${PROFILE_SCOPE}' (allowed: all|lt_shm|gt_shm)." >&2
    exit 2
    ;;
esac
read -r -a READ_PCTS <<< "${MIXED_READ_PCTS_RAW//,/ }"
if (( ${#READ_PCTS[@]} == 0 )); then
  echo "[W5KE7] ERROR: W5_KE7_MIXED_READ_PCTS must provide at least one ratio." >&2
  exit 2
fi
for read_pct in "${READ_PCTS[@]}"; do
  ensure_ratio_pct 'W5_KE7_MIXED_READ_PCT' "${read_pct}"
done

profiles_per_ratio=2
if [[ "${PROFILE_SCOPE}" != 'all' ]]; then
  profiles_per_ratio=1
fi
PLANNED_PROFILES=$(( ${#READ_PCTS[@]} * profiles_per_ratio ))
EXECUTED_PROFILES=0
SUCCESSFUL_PROFILES=0
OVERALL_RC=0
MATRIX_ORIGINAL_FAILURE_CLASS=''
MATRIX_ORIGINAL_FAILURE_STAGE=''
MATRIX_ORIGINAL_FAILURE_SIGNATURE=''
MATRIX_ORIGINAL_FAILURE_RC=''
MATRIX_ORIGINAL_FAILURE_SOURCE=''
MATRIX_ORIGINAL_FAILURE_REASON=''

mkdir -p "${MATRIX_ROOT}" "${RUNS_ROOT}" "$(dirname "${INDEX_FILE}")"
write_index_header
write_matrix_manifest

log "matrix_run_id=${MATRIX_RUN_ID} pool_size=${TACHYON_POOL_SIZE} page_size=${TACHYON_PAGE_SIZE} pool_total_pages=${POOL_TOTAL_PAGES} matrix_mode=${MATRIX_MODE} matrix_root=${MATRIX_ROOT} profile_scope=${PROFILE_SCOPE} lt_shm_target_bytes=${LT_SHM_TARGET_BYTES} gt_shm_target_bytes=${GT_SHM_TARGET_BYTES} target_sec=${TARGET_SEC} bench_duration_sec=${BENCH_DURATION_SEC} bench_timeout_sec=${BENCH_TIMEOUT_SEC} prefill_io_size_bytes=${PREFILL_IO_SIZE_BYTES} prefill_barrier_bytes=${PREFILL_BARRIER_BYTES} prefill_fsync_interval_ops=${PREFILL_FSYNC_INTERVAL_OPS} skip_prefill_final_fsync=${SKIP_PREFILL_FINAL_FSYNC} bp_mode=${BP_MODE_SUMMARY} bp_high_pages=${BP_HIGH_PAGES_SUMMARY} bp_low_pages=${BP_LOW_PAGES_SUMMARY} bp_wait_timeout_ms=${BP_WAIT_TIMEOUT_MS_SUMMARY} gt_shm_bp_default_high_pages=${GT_SHM_BP_HIGH_PAGES_DEFAULT} gt_shm_bp_default_low_pages=${GT_SHM_BP_LOW_PAGES_DEFAULT} shim_lock_timeout_ms=${LOCK_TIMEOUT_MS_SHIM} shim_lock_lease_ms=${LOCK_LEASE_MS_SHIM} exec_model=${EXEC_MODEL} bench_workload=${BENCH_WORKLOAD} read_pcts=${READ_PCTS[*]} io_size_bytes=${IO_SIZE_BYTES}"

if (( DRY_RUN == 1 )); then
  MATRIX_STATUS='DRY_RUN_READY'
  write_matrix_summary_json "${MATRIX_STATUS}"
  write_matrix_status "${MATRIX_STATUS}" 'planned_profiles_only'
  write_matrix_decision "${MATRIX_STATUS}"
  log "matrix_root=${MATRIX_ROOT}"
  log "index_file=${INDEX_FILE}"
  log "planned_profiles=${PLANNED_PROFILES}"
  exit 0
fi

if ! run_shm_janitor \
  'pre_matrix' \
  "${MATRIX_ROOT}/${SHM_JANITOR_PRE_REPORT_NAME}" \
  "${SHM_JANITOR_STALE_AGE_SEC}" \
  "${SHM_JANITOR_PREFIXES[@]}"; then
  MATRIX_STATUS='FAILED'
  OVERALL_RC=1
  write_matrix_summary_json "${MATRIX_STATUS}"
  write_matrix_status "${MATRIX_STATUS}" 'pre_matrix_shm_janitor_failed'
  write_matrix_decision "${MATRIX_STATUS}"
  log "matrix_root=${MATRIX_ROOT}"
  log "index_file=${INDEX_FILE}"
  log "planned_profiles=${PLANNED_PROFILES} executed_profiles=${EXECUTED_PROFILES} successful_profiles=${SUCCESSFUL_PROFILES}"
  exit "${OVERALL_RC}"
fi

for read_pct in "${READ_PCTS[@]}"; do
  write_pct=$((100 - read_pct))

  if [[ "${PROFILE_SCOPE}" != 'gt_shm' ]]; then
    if ! execute_profile '<SHM' "lt_shm_read${read_pct}_write${write_pct}" "${LT_SHM_TARGET_BYTES}" "${read_pct}"; then
      break
    fi
  fi

  if [[ "${PROFILE_SCOPE}" != 'lt_shm' ]]; then
    if ! execute_profile '>SHM' "gt_shm_read${read_pct}_write${write_pct}" "${GT_SHM_TARGET_BYTES}" "${read_pct}"; then
      break
    fi
  fi
done

MATRIX_STATUS='FAILED'
if (( OVERALL_RC == 0 )); then
  MATRIX_STATUS='SUCCESS'
fi
write_matrix_summary_json "${MATRIX_STATUS}"
write_matrix_status "${MATRIX_STATUS}" 'execution_complete'
write_matrix_decision "${MATRIX_STATUS}"

log "matrix_root=${MATRIX_ROOT}"
log "index_file=${INDEX_FILE}"
log "planned_profiles=${PLANNED_PROFILES} executed_profiles=${EXECUTED_PROFILES} successful_profiles=${SUCCESSFUL_PROFILES}"

exit "${OVERALL_RC}"
