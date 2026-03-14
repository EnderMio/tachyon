#!/usr/bin/env bash
set -u -o pipefail
set +e

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "${ROOT_DIR}"

if [[ ! -f "tachyon.env" ]]; then
  echo "[H6B2PRE] ERROR: tachyon.env not found at project root." >&2
  exit 1
fi

# shellcheck disable=SC1091
source tachyon.env

RUN_TS="$(date +%Y%m%d_%H%M%S)"
MATRIX_RUN_ID="${H6B2PRE_RUN_ID:-h6b2pre_${RUN_TS}_$$_${RANDOM}}"
TARGET_SEC="${H6B2PRE_TARGET_SEC:-3600}"
AUTO_BUILD="${H6B2PRE_AUTO_BUILD:-0}"
BUILD_JOBS="${H6B2PRE_BUILD_JOBS:-4}"
LOG_ROOT="${H6B2PRE_LOG_ROOT:-/tmp/tachyon_h6b2_10h}"
REUSE_EXISTING="${H6B2PRE_REUSE_EXISTING:-0}"
LANE_SET="${H6B2PRE_LANE_SET:-h6b2_pre_default}"

LOCK_TIMEOUT_MS_WORKER="${H6B2PRE_LOCK_TIMEOUT_MS_WORKER:-750}"
LOCK_LEASE_MS_WORKER="${H6B2PRE_LOCK_LEASE_MS_WORKER:-1500}"
LOCK_TIMEOUT_MS_RECOVER="${H6B2PRE_LOCK_TIMEOUT_MS_RECOVER:-750}"
LOCK_LEASE_MS_RECOVER="${H6B2PRE_LOCK_LEASE_MS_RECOVER:-1500}"
LOCK_TIMEOUT_MS_SHIM="${H6B2PRE_LOCK_TIMEOUT_MS_SHIM:-375}"
LOCK_LEASE_MS_SHIM="${H6B2PRE_LOCK_LEASE_MS_SHIM:-750}"

LEGACY_PAGE_SIZE_SENSITIVITY_BYTES=''
if [[ -n "${H6B2PRE_PAGE_SIZE_BYTES+x}" ]]; then
  LEGACY_PAGE_SIZE_SENSITIVITY_BYTES="${H6B2PRE_PAGE_SIZE_BYTES}"
fi
PAGE_SIZE_SWEEP_RAW="${H6B2PRE_PAGE_SIZE_SWEEP_BYTES:-}"
if [[ -z "${PAGE_SIZE_SWEEP_RAW}" ]]; then
  if [[ -n "${LEGACY_PAGE_SIZE_SENSITIVITY_BYTES}" ]]; then
    PAGE_SIZE_SWEEP_RAW="${LEGACY_PAGE_SIZE_SENSITIVITY_BYTES}"
  else
    PAGE_SIZE_SWEEP_RAW="1048576,2097152"
  fi
fi
PART_SIZE_SWEEP_RAW="${H6B2PRE_PART_SIZE_SWEEP_BYTES:-12582912,16777216}"
UPLOAD_PARALLELISM_SWEEP_RAW="${H6B2PRE_UPLOAD_PARALLELISM_SWEEP:-4,16}"
BP_HIGH_PAGES="${H6B2PRE_BP_HIGH_PAGES:-3}"
BP_LOW_PAGES="${H6B2PRE_BP_LOW_PAGES:-2}"
BP_WAIT_TIMEOUT_MS="${H6B2PRE_BP_WAIT_TIMEOUT_MS:-1200}"
RETRY_MAX="${H6B2PRE_RETRY_MAX:-4}"
RETRY_BACKOFF_BASE_MS="${H6B2PRE_RETRY_BACKOFF_BASE_MS:-10}"

DEFAULT_PAGE_SIZE_BYTES="${TACHYON_PAGE_SIZE:-4194304}"
DEFAULT_PART_SIZE_BYTES_RAW="${TACHYON_S3_MULTIPART_PART_SIZE_BYTES:-}"
DEFAULT_UPLOAD_PARALLELISM_RAW="${TACHYON_UPLOAD_PARALLELISM:-}"
DEFAULT_BACKGROUND_FLUSH_MIN_THREADS="${TACHYON_BACKGROUND_FLUSH_MIN_THREADS:-10}"
DEFAULT_BACKGROUND_FLUSH_MAX_THREADS="${TACHYON_BACKGROUND_FLUSH_MAX_THREADS:-16}"
S3_MULTIPART_MIN_PART_SIZE_BYTES=$((5 * 1024 * 1024))
S3_MULTIPART_PREFERRED_PART_SIZE_BYTES=$((8 * 1024 * 1024))
RUNTIME_KNOB_HELPER="tests/scripts/collect_h6b2_runtime_knobs.py"
HOST_HARDWARE_THREADS=0
DEFAULT_PART_SIZE_BYTES=0
DEFAULT_UPLOAD_PARALLELISM=0

PREFIX_BASE="${H6B2PRE_PREFIX_BASE:-/tmp/h6b2pre}"
GIT_STATUS_PRE_OUT="${PREFIX_BASE}_git_status_pre.out"
DIFF_NAME_PRE_OUT="${PREFIX_BASE}_diff_name_pre.out"
PREFLIGHT_OUT="${PREFIX_BASE}_preflight.out"
LANE_INVENTORY_OUT="${PREFIX_BASE}_lane_inventory.out"
LANE_PLAN_OUT="${PREFIX_BASE}_lane_plan.csv"
LANE_MATRIX_OUT="${PREFIX_BASE}_lane_matrix.tsv"
METRICS_AGG_OUT="${PREFIX_BASE}_metrics_aggregate.out"
MACHINE_ASSERT_OUT="${PREFIX_BASE}_machine_assert.out"
DECISION_KEYS_OUT="${PREFIX_BASE}_decision_keys.allowlist"
DECISION_OUT="${PREFIX_BASE}_decision.out"
SCHEMA_CHECK_OUT="${PREFIX_BASE}_schema_check.out"
GIT_STATUS_POST_OUT="${PREFIX_BASE}_git_status_post.out"
DIFF_NAME_POST_OUT="${PREFIX_BASE}_diff_name_post.out"

LANE_IDS=()
PAGE_SIZE_SWEEP_VALUES=()
PART_SIZE_SWEEP_VALUES=()
UPLOAD_PARALLELISM_SWEEP_VALUES=()

LANE_TARGETS=()
LANE_RUN_IDS=()
LANE_SHM_NAMES=()
LANE_WINDOW_OUTS=()
LANE_DECISION_OUTS=()
LANE_METRICS_OUTS=()
LANE_STATUS_OUTS=()
LANE_RUNTIME_KNOB_EVIDENCE_OUTS=()
LANE_RUN_DIRS=()
LANE_PIDS=()
LANE_RCS=()
LANE_PASS_FLAGS=()
LANE_ENV_BLOCK_FLAGS=()
LANE_BLOCKER_COUNTS=()
LANE_RECOMMENDATIONS=()
LANE_LOCK_COUNTS=()
LANE_BENCH_COUNTS=()
LANE_TIMEOUT_COUNTS=()
LANE_RETRY_RUNTIME_OKS=()
LANE_RETRY_RUNTIME_MARKER_COUNTS=()
LANE_RETRY_RUNTIME_SOURCES=()
LANE_RETRY_RUNTIME_RETRY_MAXS=()
LANE_RETRY_RUNTIME_BACKOFF_BASE_MSS=()
LANE_RUNTIME_KNOB_REQUIRED_FLAGS=()
LANE_RUNTIME_KNOB_EVIDENCE_OKS=()
LANE_RUNTIME_KNOB_EVIDENCE_SOURCES=()
LANE_RUNTIME_KNOB_MARKER_COUNTS=()
LANE_RUNTIME_KNOB_DECISIONS=()
LANE_EXPECTED_PAGE_SIZE_BYTES=()
LANE_EXPECTED_PART_SIZE_BYTES=()
LANE_EXPECTED_UPLOAD_PARALLELISMS=()
LANE_EFFECTIVE_PAGE_SIZE_BYTES=()
LANE_EFFECTIVE_PAGE_SIZE_SOURCES=()
LANE_EFFECTIVE_PAGE_SIZE_MARKER_COUNTS=()
LANE_EFFECTIVE_PART_SIZE_BYTES=()
LANE_EFFECTIVE_PART_SIZE_SOURCES=()
LANE_EFFECTIVE_PART_SIZE_MARKER_COUNTS=()
LANE_EFFECTIVE_UPLOAD_PARALLELISMS=()
LANE_EFFECTIVE_UPLOAD_PARALLELISM_SOURCES=()
LANE_EFFECTIVE_UPLOAD_PARALLELISM_MARKER_COUNTS=()
LANE_RUNTIME_KNOB_OKS=()

PREFLIGHT_ENV_BLOCKED=0
PREFLIGHT_BLOCKER_COUNT=0
PREFLIGHT_S3_REACHABLE=0
PREFLIGHT_SHM_OK=0
PREFLIGHT_TMP_BUDGET_OK=1

require_cmd() {
  local name="$1"
  if ! command -v "${name}" >/dev/null 2>&1; then
    echo "[H6B2PRE] ERROR: command not found: ${name}" >&2
    exit 1
  fi
}

require_cmd bash
require_cmd awk
require_cmd cut
require_cmd df
require_cmd git
require_cmd grep
require_cmd python3
require_cmd sed
require_cmd sort
require_cmd timeout
require_cmd wc

if [[ ! -r "${RUNTIME_KNOB_HELPER}" ]]; then
  echo "[H6B2PRE] ERROR: runtime knob helper not readable: ${RUNTIME_KNOB_HELPER}" >&2
  exit 1
fi

if ! [[ "${TARGET_SEC}" =~ ^[0-9]+$ ]] || (( TARGET_SEC <= 0 )); then
  echo "[H6B2PRE] ERROR: H6B2PRE_TARGET_SEC must be a positive integer." >&2
  exit 1
fi

require_positive_integer() {
  local key="$1"
  local raw="$2"
  if ! [[ "${raw}" =~ ^[0-9]+$ ]] || (( raw <= 0 )); then
    echo "[H6B2PRE] ERROR: ${key} must be a positive integer." >&2
    exit 1
  fi
}

require_positive_integer "H6B2PRE_LOCK_TIMEOUT_MS_WORKER" "${LOCK_TIMEOUT_MS_WORKER}"
require_positive_integer "H6B2PRE_LOCK_LEASE_MS_WORKER" "${LOCK_LEASE_MS_WORKER}"
require_positive_integer "H6B2PRE_LOCK_TIMEOUT_MS_RECOVER" "${LOCK_TIMEOUT_MS_RECOVER}"
require_positive_integer "H6B2PRE_LOCK_LEASE_MS_RECOVER" "${LOCK_LEASE_MS_RECOVER}"
require_positive_integer "H6B2PRE_LOCK_TIMEOUT_MS_SHIM" "${LOCK_TIMEOUT_MS_SHIM}"
require_positive_integer "H6B2PRE_LOCK_LEASE_MS_SHIM" "${LOCK_LEASE_MS_SHIM}"
require_positive_integer "TACHYON_PAGE_SIZE" "${DEFAULT_PAGE_SIZE_BYTES}"
if [[ -n "${DEFAULT_PART_SIZE_BYTES_RAW}" ]]; then
  require_positive_integer "TACHYON_S3_MULTIPART_PART_SIZE_BYTES" "${DEFAULT_PART_SIZE_BYTES_RAW}"
  if (( DEFAULT_PART_SIZE_BYTES_RAW < S3_MULTIPART_MIN_PART_SIZE_BYTES )); then
    echo "[H6B2PRE] ERROR: TACHYON_S3_MULTIPART_PART_SIZE_BYTES must be >= ${S3_MULTIPART_MIN_PART_SIZE_BYTES}." >&2
    exit 1
  fi
fi
if [[ -n "${DEFAULT_UPLOAD_PARALLELISM_RAW}" ]]; then
  require_positive_integer "TACHYON_UPLOAD_PARALLELISM" "${DEFAULT_UPLOAD_PARALLELISM_RAW}"
fi
require_positive_integer "TACHYON_BACKGROUND_FLUSH_MIN_THREADS" "${DEFAULT_BACKGROUND_FLUSH_MIN_THREADS}"
require_positive_integer "TACHYON_BACKGROUND_FLUSH_MAX_THREADS" "${DEFAULT_BACKGROUND_FLUSH_MAX_THREADS}"
require_positive_integer "H6B2PRE_BP_HIGH_PAGES" "${BP_HIGH_PAGES}"
require_positive_integer "H6B2PRE_BP_LOW_PAGES" "${BP_LOW_PAGES}"
require_positive_integer "H6B2PRE_BP_WAIT_TIMEOUT_MS" "${BP_WAIT_TIMEOUT_MS}"
require_positive_integer "H6B2PRE_RETRY_MAX" "${RETRY_MAX}"
require_positive_integer "H6B2PRE_RETRY_BACKOFF_BASE_MS" "${RETRY_BACKOFF_BASE_MS}"

if (( BP_HIGH_PAGES <= BP_LOW_PAGES )); then
  echo "[H6B2PRE] ERROR: H6B2PRE_BP_HIGH_PAGES must be greater than H6B2PRE_BP_LOW_PAGES." >&2
  exit 1
fi
if (( DEFAULT_BACKGROUND_FLUSH_MAX_THREADS < DEFAULT_BACKGROUND_FLUSH_MIN_THREADS )); then
  echo "[H6B2PRE] ERROR: TACHYON_BACKGROUND_FLUSH_MAX_THREADS must be >= TACHYON_BACKGROUND_FLUSH_MIN_THREADS." >&2
  exit 1
fi

append_csv_positive_integers() {
  local raw="$1"
  local dest_name="$2"
  local label="$3"
  local cleaned token
  local -a tokens=()
  local IFS=','

  if [[ -z "${raw//[[:space:],]/}" ]]; then
    echo "[H6B2PRE] ERROR: ${label} must contain at least one positive integer." >&2
    exit 1
  fi

  read -r -a tokens <<< "${raw}"
  if (( ${#tokens[@]} == 0 )); then
    echo "[H6B2PRE] ERROR: ${label} must contain at least one positive integer." >&2
    exit 1
  fi

  for token in "${tokens[@]}"; do
    cleaned="$(printf '%s' "${token}" | tr -d '[:space:]')"
    require_positive_integer "${label}" "${cleaned}"
    eval "${dest_name}+=(\"${cleaned}\")"
  done
}

validate_min_part_size_values() {
  local label="$1"
  shift
  local value
  for value in "$@"; do
    if (( value < S3_MULTIPART_MIN_PART_SIZE_BYTES )); then
      echo "[H6B2PRE] ERROR: ${label} values must be >= ${S3_MULTIPART_MIN_PART_SIZE_BYTES}." >&2
      exit 1
    fi
  done
}

detect_hardware_threads() {
  local value
  value="$(getconf _NPROCESSORS_ONLN 2>/dev/null || nproc 2>/dev/null || sysctl -n hw.logicalcpu 2>/dev/null || echo 0)"
  if [[ "${value}" =~ ^[0-9]+$ ]]; then
    printf '%s\n' "${value}"
  else
    printf '0\n'
  fi
}

compute_effective_part_size_bytes() {
  local page_size="$1"
  local part_size aligned_preferred
  require_positive_integer "page_size" "${page_size}"
  part_size="${page_size}"
  if (( part_size < S3_MULTIPART_MIN_PART_SIZE_BYTES )); then
    part_size="${S3_MULTIPART_MIN_PART_SIZE_BYTES}"
  fi
  if (( part_size < S3_MULTIPART_PREFERRED_PART_SIZE_BYTES )); then
    aligned_preferred=$(( ((S3_MULTIPART_PREFERRED_PART_SIZE_BYTES + page_size - 1) / page_size) * page_size ))
    if (( aligned_preferred > part_size )); then
      part_size="${aligned_preferred}"
    fi
  fi
  if (( part_size < S3_MULTIPART_MIN_PART_SIZE_BYTES )); then
    part_size="${S3_MULTIPART_MIN_PART_SIZE_BYTES}"
  fi
  printf '%s\n' "${part_size}"
}

compute_default_upload_parallelism() {
  local hardware_threads="$1"
  local min_threads="$2"
  local max_threads="$3"
  local derived
  require_positive_integer "background_flush_min_threads" "${min_threads}"
  require_positive_integer "background_flush_max_threads" "${max_threads}"
  if (( hardware_threads > 0 )); then
    derived=$(( hardware_threads / 2 ))
  else
    derived="${min_threads}"
  fi
  if (( derived < min_threads )); then
    derived="${min_threads}"
  fi
  if (( derived > max_threads )); then
    derived="${max_threads}"
  fi
  printf '%s\n' "${derived}"
}

baseline_part_size_bytes() {
  local page_size="$1"
  if [[ -n "${DEFAULT_PART_SIZE_BYTES_RAW}" ]]; then
    printf '%s\n' "${DEFAULT_PART_SIZE_BYTES_RAW}"
  else
    compute_effective_part_size_bytes "${page_size}"
  fi
}

baseline_upload_parallelism() {
  if [[ -n "${DEFAULT_UPLOAD_PARALLELISM_RAW}" ]]; then
    printf '%s\n' "${DEFAULT_UPLOAD_PARALLELISM_RAW}"
  else
    compute_default_upload_parallelism "${HOST_HARDWARE_THREADS}" "${DEFAULT_BACKGROUND_FLUSH_MIN_THREADS}" "${DEFAULT_BACKGROUND_FLUSH_MAX_THREADS}"
  fi
}

append_csv_positive_integers "${PAGE_SIZE_SWEEP_RAW}" PAGE_SIZE_SWEEP_VALUES "H6B2PRE_PAGE_SIZE_SWEEP_BYTES"
append_csv_positive_integers "${PART_SIZE_SWEEP_RAW}" PART_SIZE_SWEEP_VALUES "H6B2PRE_PART_SIZE_SWEEP_BYTES"
append_csv_positive_integers "${UPLOAD_PARALLELISM_SWEEP_RAW}" UPLOAD_PARALLELISM_SWEEP_VALUES "H6B2PRE_UPLOAD_PARALLELISM_SWEEP"
validate_min_part_size_values "H6B2PRE_PART_SIZE_SWEEP_BYTES" "${PART_SIZE_SWEEP_VALUES[@]}"

HOST_HARDWARE_THREADS="$(detect_hardware_threads)"
DEFAULT_PART_SIZE_BYTES="$(baseline_part_size_bytes "${DEFAULT_PAGE_SIZE_BYTES}")"
DEFAULT_UPLOAD_PARALLELISM="$(baseline_upload_parallelism)"

lane_expected_page_size_bytes() {
  local lane_id="$1"
  case "${lane_id}" in
    page_size_*)
      printf '%s\n' "${lane_id#page_size_}"
      ;;
    *)
      printf '%s\n' "${DEFAULT_PAGE_SIZE_BYTES}"
      ;;
  esac
}

lane_expected_part_size_bytes() {
  local lane_id="$1"
  case "${lane_id}" in
    part_size_*)
      printf '%s\n' "${lane_id#part_size_}"
      ;;
    *)
      if [[ -n "${DEFAULT_PART_SIZE_BYTES_RAW}" ]]; then
        printf '%s\n' "${DEFAULT_PART_SIZE_BYTES_RAW}"
      else
        compute_effective_part_size_bytes "$(lane_expected_page_size_bytes "${lane_id}")"
      fi
      ;;
  esac
}

lane_expected_upload_parallelism() {
  local lane_id="$1"
  case "${lane_id}" in
    upload_parallelism_*)
      printf '%s\n' "${lane_id#upload_parallelism_}"
      ;;
    *)
      printf '%s\n' "${DEFAULT_UPLOAD_PARALLELISM}"
      ;;
  esac
}

lane_expected_part_size_source() {
  local lane_id="$1"
  case "${lane_id}" in
    part_size_*)
      printf '%s\n' "env"
      ;;
    *)
      if [[ -n "${DEFAULT_PART_SIZE_BYTES_RAW}" ]]; then
        printf '%s\n' "env"
      else
        printf '%s\n' "derived"
      fi
      ;;
  esac
}

lane_expected_upload_parallelism_source() {
  local lane_id="$1"
  case "${lane_id}" in
    upload_parallelism_*)
      printf '%s\n' "env"
      ;;
    *)
      if [[ -n "${DEFAULT_UPLOAD_PARALLELISM_RAW}" ]]; then
        printf '%s\n' "env"
      else
        printf '%s\n' "derived"
      fi
      ;;
  esac
}

lane_requires_runtime_knob_check() {
  local lane_id="$1"
  case "${lane_id}" in
    baseline|page_size_*|part_size_*|upload_parallelism_*)
      printf '1\n'
      ;;
    *)
      printf '0\n'
      ;;
  esac
}

set_lane_ids() {
  local value
  case "${LANE_SET}" in
    h6b2_pre_default)
      LANE_IDS=(
        "baseline"
        "lock_sensitivity"
        "backpressure_sensitivity"
        "retry_sensitivity"
      )
      ;;
    v2_ch8)
      LANE_IDS=("baseline")
      for value in "${PAGE_SIZE_SWEEP_VALUES[@]}"; do
        LANE_IDS+=("page_size_${value}")
      done
      for value in "${PART_SIZE_SWEEP_VALUES[@]}"; do
        LANE_IDS+=("part_size_${value}")
      done
      for value in "${UPLOAD_PARALLELISM_SWEEP_VALUES[@]}"; do
        LANE_IDS+=("upload_parallelism_${value}")
      done
      LANE_IDS+=(
        "backpressure_sensitivity"
        "retry_sensitivity"
      )
      ;;
    *)
      echo "[H6B2PRE] ERROR: unsupported H6B2PRE_LANE_SET=${LANE_SET}" >&2
      exit 1
      ;;
  esac
}

set_lane_ids

read_val() {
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

num_or_zero() {
  local raw="$1"
  if [[ "${raw}" =~ ^[0-9]+$ ]]; then
    printf '%s\n' "${raw}"
  else
    printf '0\n'
  fi
}

lane_overrides() {
  local lane_id="$1"
  case "${lane_id}" in
    baseline)
      printf '%s\n' "NONE"
      ;;
    lock_sensitivity)
      printf '%s\n' "TACHYON_LOCK_TIMEOUT_MS_WORKER=${LOCK_TIMEOUT_MS_WORKER},TACHYON_LOCK_LEASE_MS_WORKER=${LOCK_LEASE_MS_WORKER},TACHYON_LOCK_TIMEOUT_MS_RECOVER=${LOCK_TIMEOUT_MS_RECOVER},TACHYON_LOCK_LEASE_MS_RECOVER=${LOCK_LEASE_MS_RECOVER},TACHYON_LOCK_TIMEOUT_MS_SHIM=${LOCK_TIMEOUT_MS_SHIM},TACHYON_LOCK_LEASE_MS_SHIM=${LOCK_LEASE_MS_SHIM}"
      ;;
    page_size_*)
      printf '%s\n' "TACHYON_PAGE_SIZE=${lane_id#page_size_}"
      ;;
    part_size_*)
      printf '%s\n' "TACHYON_S3_MULTIPART_PART_SIZE_BYTES=${lane_id#part_size_}"
      ;;
    upload_parallelism_*)
      printf '%s\n' "TACHYON_UPLOAD_PARALLELISM=${lane_id#upload_parallelism_}"
      ;;
    backpressure_sensitivity)
      printf '%s\n' "TACHYON_BP_HIGH_PAGES=${BP_HIGH_PAGES},TACHYON_BP_LOW_PAGES=${BP_LOW_PAGES},TACHYON_BP_WAIT_TIMEOUT_MS=${BP_WAIT_TIMEOUT_MS}"
      ;;
    retry_sensitivity)
      printf '%s\n' "TACHYON_RECOVER_COMMIT_RETRY_MAX=${RETRY_MAX},TACHYON_RECOVER_COMMIT_BACKOFF_BASE_MS=${RETRY_BACKOFF_BASE_MS}"
      ;;
    *)
      printf '%s\n' "NONE"
      ;;
  esac
}

lane_dimension() {
  local lane_id="$1"
  case "${lane_id}" in
    baseline)
      printf '%s\n' "baseline"
      ;;
    lock_sensitivity)
      printf '%s\n' "lock"
      ;;
    page_size_*)
      printf '%s\n' "page_size"
      ;;
    part_size_*)
      printf '%s\n' "part_size"
      ;;
    upload_parallelism_*)
      printf '%s\n' "upload_parallelism"
      ;;
    backpressure_sensitivity)
      printf '%s\n' "backpressure"
      ;;
    retry_sensitivity)
      printf '%s\n' "retry"
      ;;
    *)
      printf '%s\n' "unknown"
      ;;
  esac
}

lane_variant() {
  local lane_id="$1"
  local value
  case "${lane_id}" in
    baseline)
      printf '%s\n' "default"
      ;;
    lock_sensitivity)
      printf '%s\n' "worker_timeout_ms=${LOCK_TIMEOUT_MS_WORKER};worker_lease_ms=${LOCK_LEASE_MS_WORKER};recover_timeout_ms=${LOCK_TIMEOUT_MS_RECOVER};recover_lease_ms=${LOCK_LEASE_MS_RECOVER};shim_timeout_ms=${LOCK_TIMEOUT_MS_SHIM};shim_lease_ms=${LOCK_LEASE_MS_SHIM}"
      ;;
    page_size_*)
      value="${lane_id#page_size_}"
      printf '%s\n' "page_size_bytes=${value};effective_part_size_bytes=$(compute_effective_part_size_bytes "${value}")"
      ;;
    part_size_*)
      value="${lane_id#part_size_}"
      printf '%s\n' "multipart_part_size_bytes=${value};page_size_bytes=${DEFAULT_PAGE_SIZE_BYTES}"
      ;;
    upload_parallelism_*)
      value="${lane_id#upload_parallelism_}"
      printf '%s\n' "upload_parallelism=${value}"
      ;;
    backpressure_sensitivity)
      printf '%s\n' "high_pages=${BP_HIGH_PAGES};low_pages=${BP_LOW_PAGES};wait_timeout_ms=${BP_WAIT_TIMEOUT_MS}"
      ;;
    retry_sensitivity)
      printf '%s\n' "retry_max=${RETRY_MAX};backoff_base_ms=${RETRY_BACKOFF_BASE_MS}"
      ;;
    *)
      printf '%s\n' "unknown"
      ;;
  esac
}

lane_purpose() {
  local lane_id="$1"
  case "${lane_id}" in
    baseline)
      printf '%s\n' "control_default_single_session_soak"
      ;;
    lock_sensitivity)
      printf '%s\n' "exercise_lock_timeout_and_lease_env_surface"
      ;;
    page_size_*)
      printf '%s\n' "sweep_page_size_with_runtime_page_and_part_evidence"
      ;;
    part_size_*)
      printf '%s\n' "sweep_multipart_part_size_with_runtime_config_evidence"
      ;;
    upload_parallelism_*)
      printf '%s\n' "sweep_worker_upload_parallelism_via_runtime_config_env"
      ;;
    backpressure_sensitivity)
      printf '%s\n' "exercise_shim_backpressure_env_surface"
      ;;
    retry_sensitivity)
      printf '%s\n' "verify_commit_retry_runtime_surface_without_fault_injection"
      ;;
    *)
      printf '%s\n' "unknown"
      ;;
  esac
}

lane_support_note() {
  local lane_id="$1"
  case "${lane_id}" in
    retry_sensitivity)
      printf '%s\n' "RUNTIME_SURFACE_ONLY:commit_retry_config_observed_via_stats"
      ;;
    *)
      printf '%s\n' "SUPPORTED"
      ;;
  esac
}

lane_validation_mode() {
  local lane_id="$1"
  case "${lane_id}" in
    retry_sensitivity)
      printf '%s\n' "runtime_surface_only"
      ;;
    *)
      printf '%s\n' "steady_state_soak"
      ;;
  esac
}

lane_behavioral_probe_deferred_to() {
  local lane_id="$1"
  case "${lane_id}" in
    retry_sensitivity)
      printf '%s\n' "H6.b.2.c"
      ;;
    *)
      printf '%s\n' "NONE"
      ;;
  esac
}

lane_retry_expected_max() {
  local lane_id="$1"
  case "${lane_id}" in
    retry_sensitivity)
      printf '%s\n' "${RETRY_MAX}"
      ;;
    *)
      printf '%s\n' "0"
      ;;
  esac
}

lane_retry_expected_backoff_base_ms() {
  local lane_id="$1"
  case "${lane_id}" in
    retry_sensitivity)
      printf '%s\n' "${RETRY_BACKOFF_BASE_MS}"
      ;;
    *)
      printf '%s\n' "0"
      ;;
  esac
}

record_pre_snapshots() {
  git status --short > "${GIT_STATUS_PRE_OUT}"
  git diff --name-only > "${DIFF_NAME_PRE_OUT}"
}

record_post_snapshots() {
  git status --short > "${GIT_STATUS_POST_OUT}"
  git diff --name-only > "${DIFF_NAME_POST_OUT}"
}

write_preflight() {
  local endpoint hostport host port tmp_avail_kb cpu_parallelism
  endpoint="${S3_ENDPOINT:-}"
  hostport="${endpoint#http://}"
  hostport="${hostport#https://}"
  hostport="${hostport%%/*}"
  host="${hostport%%:*}"
  port="${hostport##*:}"
  if [[ -n "${hostport}" && "${port}" == "${hostport}" ]]; then
    port=80
  fi

  PREFLIGHT_SHM_OK=0
  PREFLIGHT_S3_REACHABLE=0
  PREFLIGHT_TMP_BUDGET_OK=1
  tmp_avail_kb="$(df -Pk /tmp | awk 'NR==2{print $4}')"
  if ! [[ "${tmp_avail_kb}" =~ ^[0-9]+$ ]]; then
    tmp_avail_kb=0
  fi
  if (( tmp_avail_kb < 1048576 )); then
    PREFLIGHT_TMP_BUDGET_OK=0
  fi

  cpu_parallelism="$(getconf _NPROCESSORS_ONLN 2>/dev/null || nproc 2>/dev/null || sysctl -n hw.logicalcpu 2>/dev/null || echo unknown)"

  {
    echo "timestamp=$(date -u '+%Y-%m-%dT%H:%M:%SZ')"
    echo "matrix_run_id=${MATRIX_RUN_ID}"
    echo "cwd=${ROOT_DIR}"
    echo "TACHYON_LOCK_OBS_ENABLE=1"
    echo "TACHYON_LOCK_OBS_ENABLE_SOURCE=run_h6b2_10h_window.sh_export"
    echo "TACHYON_LOCK_OBS_ENABLE_PRESET=${TACHYON_LOCK_OBS_ENABLE:-<UNSET>}"
    echo "S3_ENDPOINT=${S3_ENDPOINT:-<UNSET>}"
    echo "S3_BUCKET=${S3_BUCKET:-<UNSET>}"
    echo "S3_REGION=${S3_REGION:-<UNSET>}"

    probe="/dev/shm/h6b2pre_probe_${MATRIX_RUN_ID}"
    if : > "${probe}" 2>/dev/null; then
      PREFLIGHT_SHM_OK=1
      echo "SHM_RW_PROBE_OK=1"
      rm -f "${probe}" 2>/dev/null || true
    else
      PREFLIGHT_SHM_OK=0
      rc=$?
      echo "SHM_RW_PROBE_OK=0"
      echo "SHM_RW_PROBE_RC=${rc}"
    fi

    echo "--- df -h /tmp ---"
    df -h /tmp
    echo "TMP_BUDGET_OK=${PREFLIGHT_TMP_BUDGET_OK}"
    echo "TMP_AVAIL_KB=${tmp_avail_kb}"
    echo "--- cpu parallelism ---"
    echo "CPU_PARALLELISM=${cpu_parallelism}"
    echo "--- object storage reachability ---"
    if [[ -z "${endpoint}" || -z "${host}" ]]; then
      PREFLIGHT_S3_REACHABLE=0
      echo "S3_REACHABLE=0"
      echo "S3_REACHABILITY_REASON=missing_endpoint"
    elif timeout 3 bash -lc "cat < /dev/null > /dev/tcp/${host}/${port}" 2>/dev/null; then
      PREFLIGHT_S3_REACHABLE=1
      echo "S3_REACHABLE=1"
      echo "S3_REACHABILITY_REASON=tcp_connect_ok"
      echo "S3_REACHABILITY_HOST=${host}"
      echo "S3_REACHABILITY_PORT=${port}"
    else
      PREFLIGHT_S3_REACHABLE=0
      rc=$?
      echo "S3_REACHABLE=0"
      echo "S3_REACHABILITY_REASON=tcp_connect_fail_rc=${rc}"
      echo "S3_REACHABILITY_HOST=${host}"
      echo "S3_REACHABILITY_PORT=${port}"
    fi

    echo "--- script executability ---"
    for script in tests/scripts/run_h6b2_pre_matrix.sh tests/scripts/run_h6b2_10h_window.sh run_shim.sh; do
      if [[ -x "${script}" ]]; then
        echo "SCRIPT_EXECUTABLE path=${script} ok=1"
      else
        echo "SCRIPT_EXECUTABLE path=${script} ok=0"
      fi
    done

    echo "--- binary executability ---"
    for bin in build/src/tachyon_worker build/src/tachyon_recover build/src/libtachyon_shim.so build/tests/thesis_io_workload; do
      if [[ -e "${bin}" ]]; then
        if [[ -x "${bin}" || "${bin}" == *.so ]]; then
          echo "ARTIFACT_PRESENT path=${bin} ok=1"
        else
          echo "ARTIFACT_PRESENT path=${bin} ok=0 reason=not_executable"
        fi
      else
        echo "ARTIFACT_PRESENT path=${bin} ok=0 reason=missing"
      fi
    done
  } > "${PREFLIGHT_OUT}"

  PREFLIGHT_ENV_BLOCKED=0
  PREFLIGHT_BLOCKER_COUNT=0
  if (( PREFLIGHT_SHM_OK == 0 )); then
    PREFLIGHT_ENV_BLOCKED=1
    PREFLIGHT_BLOCKER_COUNT=$((PREFLIGHT_BLOCKER_COUNT + 1))
  fi
  if (( PREFLIGHT_S3_REACHABLE == 0 )); then
    PREFLIGHT_ENV_BLOCKED=1
    PREFLIGHT_BLOCKER_COUNT=$((PREFLIGHT_BLOCKER_COUNT + 1))
  fi
  if (( PREFLIGHT_TMP_BUDGET_OK == 0 )); then
    PREFLIGHT_ENV_BLOCKED=1
    PREFLIGHT_BLOCKER_COUNT=$((PREFLIGHT_BLOCKER_COUNT + 1))
  fi
}

write_lane_plan() {
  {
    echo "lane_id,target_sec"
    for lane_id in "${LANE_IDS[@]}"; do
      echo "${lane_id},${TARGET_SEC}"
    done
  } > "${LANE_PLAN_OUT}"
}

prepare_lane_metadata() {
  local idx lane_id run_id shm_name prefix runtime_knob_required
  local expected_page_size expected_part_size expected_upload_parallelism
  : > "${LANE_INVENTORY_OUT}"
  echo "matrix_run_id=${MATRIX_RUN_ID}" >> "${LANE_INVENTORY_OUT}"
  echo "lane_set=${LANE_SET}" >> "${LANE_INVENTORY_OUT}"
  echo "default_target_sec=${TARGET_SEC}" >> "${LANE_INVENTORY_OUT}"
  echo "exec_model=single_session_soak" >> "${LANE_INVENTORY_OUT}"
  for idx in "${!LANE_IDS[@]}"; do
    lane_id="${LANE_IDS[$idx]}"
    run_id="${MATRIX_RUN_ID}_${lane_id}"
    shm_name="tachyon_${run_id}"
    prefix="${PREFIX_BASE}_lane_${lane_id}"
    LANE_TARGETS[$idx]="${TARGET_SEC}"
    LANE_RUN_IDS[$idx]="${run_id}"
    LANE_SHM_NAMES[$idx]="${shm_name}"
    LANE_WINDOW_OUTS[$idx]="${prefix}_window.out"
    LANE_DECISION_OUTS[$idx]="${prefix}_decision.out"
    LANE_METRICS_OUTS[$idx]="${prefix}_metrics.out"
    LANE_STATUS_OUTS[$idx]="${prefix}_status.out"
    LANE_RUNTIME_KNOB_EVIDENCE_OUTS[$idx]="${prefix}_runtime_knobs.out"
    LANE_RUN_DIRS[$idx]="${LOG_ROOT}/${run_id}"
    LANE_PIDS[$idx]=""
    LANE_RCS[$idx]="NA"
    LANE_PASS_FLAGS[$idx]=0
    LANE_ENV_BLOCK_FLAGS[$idx]=0
    LANE_BLOCKER_COUNTS[$idx]=0
    LANE_RECOMMENDATIONS[$idx]="PENDING"
    LANE_LOCK_COUNTS[$idx]=0
    LANE_BENCH_COUNTS[$idx]=0
    LANE_TIMEOUT_COUNTS[$idx]=0
    LANE_RETRY_RUNTIME_OKS[$idx]="N/A"
    LANE_RETRY_RUNTIME_MARKER_COUNTS[$idx]=0
    LANE_RETRY_RUNTIME_SOURCES[$idx]="N/A"
    LANE_RETRY_RUNTIME_RETRY_MAXS[$idx]="N/A"
    LANE_RETRY_RUNTIME_BACKOFF_BASE_MSS[$idx]="N/A"
    runtime_knob_required="$(lane_requires_runtime_knob_check "${lane_id}")"
    expected_page_size="$(lane_expected_page_size_bytes "${lane_id}")"
    expected_part_size="$(lane_expected_part_size_bytes "${lane_id}")"
    expected_upload_parallelism="$(lane_expected_upload_parallelism "${lane_id}")"
    LANE_RUNTIME_KNOB_REQUIRED_FLAGS[$idx]="${runtime_knob_required}"
    if [[ "${runtime_knob_required}" == "1" ]]; then
      LANE_RUNTIME_KNOB_EVIDENCE_OKS[$idx]=0
      LANE_RUNTIME_KNOB_DECISIONS[$idx]="PENDING"
      LANE_RUNTIME_KNOB_OKS[$idx]=0
    else
      LANE_RUNTIME_KNOB_EVIDENCE_OKS[$idx]="N/A"
      LANE_RUNTIME_KNOB_DECISIONS[$idx]="SKIPPED_NOT_REQUIRED"
      LANE_RUNTIME_KNOB_OKS[$idx]="N/A"
    fi
    LANE_RUNTIME_KNOB_EVIDENCE_SOURCES[$idx]="N/A"
    LANE_RUNTIME_KNOB_MARKER_COUNTS[$idx]=0
    LANE_EXPECTED_PAGE_SIZE_BYTES[$idx]="${expected_page_size}"
    LANE_EXPECTED_PART_SIZE_BYTES[$idx]="${expected_part_size}"
    LANE_EXPECTED_UPLOAD_PARALLELISMS[$idx]="${expected_upload_parallelism}"
    LANE_EFFECTIVE_PAGE_SIZE_BYTES[$idx]="N/A"
    LANE_EFFECTIVE_PAGE_SIZE_SOURCES[$idx]="N/A"
    LANE_EFFECTIVE_PAGE_SIZE_MARKER_COUNTS[$idx]=0
    LANE_EFFECTIVE_PART_SIZE_BYTES[$idx]="N/A"
    LANE_EFFECTIVE_PART_SIZE_SOURCES[$idx]="N/A"
    LANE_EFFECTIVE_PART_SIZE_MARKER_COUNTS[$idx]=0
    LANE_EFFECTIVE_UPLOAD_PARALLELISMS[$idx]="N/A"
    LANE_EFFECTIVE_UPLOAD_PARALLELISM_SOURCES[$idx]="N/A"
    LANE_EFFECTIVE_UPLOAD_PARALLELISM_MARKER_COUNTS[$idx]=0

    {
      echo "lane_id=${lane_id}"
      echo "run_id=${run_id}"
      echo "shm_name=${shm_name}"
      echo "target_sec=${TARGET_SEC}"
      echo "dimension=$(lane_dimension "${lane_id}")"
      echo "variant=$(lane_variant "${lane_id}")"
      echo "env_overrides=$(lane_overrides "${lane_id}")"
      echo "sensitivity_purpose=$(lane_purpose "${lane_id}")"
      echo "support_status=$(lane_support_note "${lane_id}")"
      echo "validation_mode=$(lane_validation_mode "${lane_id}")"
      echo "behavioral_probe_deferred_to=$(lane_behavioral_probe_deferred_to "${lane_id}")"
      echo "retry_expected_max=$(lane_retry_expected_max "${lane_id}")"
      echo "retry_expected_backoff_base_ms=$(lane_retry_expected_backoff_base_ms "${lane_id}")"
      echo "runtime_knob_required=${runtime_knob_required}"
      echo "expected_page_size_bytes=${expected_page_size}"
      echo "expected_part_size_bytes=${expected_part_size}"
      echo "expected_part_size_source=$(lane_expected_part_size_source "${lane_id}")"
      echo "expected_upload_parallelism=${expected_upload_parallelism}"
      echo "expected_upload_parallelism_source=$(lane_expected_upload_parallelism_source "${lane_id}")"
      echo "artifact_prefix=${prefix}"
      echo
    } >> "${LANE_INVENTORY_OUT}"
  done
}

launch_lane() {
  local idx="$1"
  local lane_id run_id shm_name window_out overrides
  lane_id="${LANE_IDS[$idx]}"
  run_id="${LANE_RUN_IDS[$idx]}"
  shm_name="${LANE_SHM_NAMES[$idx]}"
  window_out="${LANE_WINDOW_OUTS[$idx]}"
  overrides="$(lane_overrides "${lane_id}")"

  rm -f "${window_out}" "${LANE_DECISION_OUTS[$idx]}" "${LANE_METRICS_OUTS[$idx]}" "${LANE_STATUS_OUTS[$idx]}" "${LANE_RUNTIME_KNOB_EVIDENCE_OUTS[$idx]}"
  if [[ "${overrides}" == "NONE" ]]; then
    env \
      H6B2_RUN_ID="${run_id}" \
      H6B2_TARGET_SEC="${LANE_TARGETS[$idx]}" \
      H6B2_AUTO_BUILD="${AUTO_BUILD}" \
      H6B2_BUILD_JOBS="${BUILD_JOBS}" \
      H6B2_EXEC_MODEL="single_session_soak" \
      H6B2_LOG_ROOT="${LOG_ROOT}" \
      H6B2_SINGLE_SESSION_SHM_NAME="${shm_name}" \
      bash tests/scripts/run_h6b2_10h_window.sh > "${window_out}" 2>&1 &
  else
    env \
      H6B2_RUN_ID="${run_id}" \
      H6B2_TARGET_SEC="${LANE_TARGETS[$idx]}" \
      H6B2_AUTO_BUILD="${AUTO_BUILD}" \
      H6B2_BUILD_JOBS="${BUILD_JOBS}" \
      H6B2_EXEC_MODEL="single_session_soak" \
      H6B2_LOG_ROOT="${LOG_ROOT}" \
      H6B2_SINGLE_SESSION_SHM_NAME="${shm_name}" \
      $(printf '%s' "${overrides}" | tr ',' ' ') \
      bash tests/scripts/run_h6b2_10h_window.sh > "${window_out}" 2>&1 &
  fi
  LANE_PIDS[$idx]="$!"
}

write_placeholder_lane_artifacts() {
  local idx="$1"
  local lane_id reason runtime_knob_required runtime_knob_evidence_ok runtime_knob_decision runtime_knob_ok
  lane_id="${LANE_IDS[$idx]}"
  reason="$2"
  runtime_knob_required="${LANE_RUNTIME_KNOB_REQUIRED_FLAGS[$idx]}"
  if [[ "${runtime_knob_required}" == "1" ]]; then
    runtime_knob_evidence_ok=0
    runtime_knob_decision="BLOCKED_ENV"
    runtime_knob_ok=0
  else
    runtime_knob_evidence_ok="N/A"
    runtime_knob_decision="SKIPPED_NOT_REQUIRED"
    runtime_knob_ok="N/A"
  fi
  cat > "${LANE_DECISION_OUTS[$idx]}" <<EOF_DECISION
lane=${lane_id}
run_id=${LANE_RUN_IDS[$idx]}
rc=77
lock_wait_sample_count=0
bench_sample_count=0
lock_timeout_or_fail_count=0
recommendation=BLOCKED_ENV
blocker_reason=${reason}
EOF_DECISION
  cat > "${LANE_STATUS_OUTS[$idx]}" <<EOF_STATUS
lane=${lane_id}
state=SKIPPED_PREFLIGHT_BLOCKED_ENV
reason=${reason}
EOF_STATUS
  cat > "${LANE_METRICS_OUTS[$idx]}" <<EOF_METRICS
lane=${lane_id}
run_id=${LANE_RUN_IDS[$idx]}
run_dir=${LANE_RUN_DIRS[$idx]}
target_sec=${LANE_TARGETS[$idx]}
dimension=$(lane_dimension "${lane_id}")
variant=$(lane_variant "${lane_id}")
env_overrides=$(lane_overrides "${lane_id}")
rc=77
lock_sample_count=0
bench_sample_count=0
timeout_or_fail_count=0
recommendation=BLOCKED_ENV
support_status=$(lane_support_note "${lane_id}")
validation_mode=$(lane_validation_mode "${lane_id}")
behavioral_probe_deferred_to=$(lane_behavioral_probe_deferred_to "${lane_id}")
retry_runtime_ok=$([[ "${lane_id}" == "retry_sensitivity" ]] && echo 0 || echo N/A)
retry_runtime_marker_count=0
retry_runtime_source=N/A
retry_runtime_retry_max=N/A
retry_runtime_backoff_base_ms=N/A
runtime_knob_required=${runtime_knob_required}
runtime_knob_evidence_ok=${runtime_knob_evidence_ok}
runtime_knob_evidence_source=N/A
runtime_knob_evidence_marker_count=0
runtime_knob_decision=${runtime_knob_decision}
runtime_knob_ok=${runtime_knob_ok}
expected_page_size_bytes=${LANE_EXPECTED_PAGE_SIZE_BYTES[$idx]}
expected_part_size_bytes=${LANE_EXPECTED_PART_SIZE_BYTES[$idx]}
expected_upload_parallelism=${LANE_EXPECTED_UPLOAD_PARALLELISMS[$idx]}
effective_page_size_bytes=N/A
effective_page_size_source=N/A
effective_page_size_marker_count=0
effective_part_size_bytes=N/A
effective_part_size_source=N/A
effective_part_size_marker_count=0
effective_upload_parallelism=N/A
effective_upload_parallelism_source=N/A
effective_upload_parallelism_marker_count=0
EOF_METRICS
  cat > "${LANE_RUNTIME_KNOB_EVIDENCE_OUTS[$idx]}" <<EOF_RUNTIME
lane=${lane_id}
run_id=${LANE_RUN_IDS[$idx]}
runtime_knob_required=${runtime_knob_required}
runtime_knob_evidence_ok=${runtime_knob_evidence_ok}
runtime_knob_evidence_source=N/A
runtime_knob_evidence_marker_count=0
runtime_knob_decision=${runtime_knob_decision}
runtime_knob_ok=${runtime_knob_ok}
expected_page_size_bytes=${LANE_EXPECTED_PAGE_SIZE_BYTES[$idx]}
expected_part_size_bytes=${LANE_EXPECTED_PART_SIZE_BYTES[$idx]}
expected_upload_parallelism=${LANE_EXPECTED_UPLOAD_PARALLELISMS[$idx]}
effective_page_size_bytes=N/A
effective_page_size_source=N/A
effective_page_size_marker_count=0
effective_part_size_bytes=N/A
effective_part_size_source=N/A
effective_part_size_marker_count=0
effective_upload_parallelism=N/A
effective_upload_parallelism_source=N/A
effective_upload_parallelism_marker_count=0
EOF_RUNTIME
  cat > "${LANE_WINDOW_OUTS[$idx]}" <<EOF_WINDOW
[H6B2PRE] lane=${lane_id} skipped due to preflight BLOCKED_ENV reason=${reason}
EOF_WINDOW
  LANE_RCS[$idx]=77
  LANE_PASS_FLAGS[$idx]=0
  LANE_ENV_BLOCK_FLAGS[$idx]=1
  LANE_BLOCKER_COUNTS[$idx]=1
  LANE_RECOMMENDATIONS[$idx]="BLOCKED_ENV"
  LANE_LOCK_COUNTS[$idx]=0
  LANE_BENCH_COUNTS[$idx]=0
  LANE_TIMEOUT_COUNTS[$idx]=0
  if [[ "${lane_id}" == "retry_sensitivity" ]]; then
    LANE_RETRY_RUNTIME_OKS[$idx]=0
  else
    LANE_RETRY_RUNTIME_OKS[$idx]="N/A"
  fi
  LANE_RETRY_RUNTIME_MARKER_COUNTS[$idx]=0
  LANE_RETRY_RUNTIME_SOURCES[$idx]="N/A"
  LANE_RETRY_RUNTIME_RETRY_MAXS[$idx]="N/A"
  LANE_RETRY_RUNTIME_BACKOFF_BASE_MSS[$idx]="N/A"
  LANE_RUNTIME_KNOB_EVIDENCE_OKS[$idx]="${runtime_knob_evidence_ok}"
  LANE_RUNTIME_KNOB_EVIDENCE_SOURCES[$idx]="N/A"
  LANE_RUNTIME_KNOB_MARKER_COUNTS[$idx]=0
  LANE_RUNTIME_KNOB_DECISIONS[$idx]="${runtime_knob_decision}"
  LANE_RUNTIME_KNOB_OKS[$idx]="${runtime_knob_ok}"
}

collect_lane_result() {
  local idx="$1"
  local lane_id decision_file status_file run_dir rc rec lock_count bench_count timeout_count blocker_count support_note validation_mode
  local lane_dimension_value lane_variant_value lane_env_overrides
  local window_ok final_success nonzero_gate_hit common_lane_ok runtime_knob_gate_ok
  local retry_runtime_ok retry_marker_count retry_runtime_source retry_runtime_retry_max retry_runtime_backoff_base_ms
  local expected_retry_max expected_backoff_base_ms runtime_line
  local runtime_knob_required runtime_knob_evidence_ok runtime_knob_evidence_source runtime_knob_marker_count runtime_knob_decision runtime_knob_ok
  local expected_page_size expected_part_size expected_upload_parallelism
  local effective_page_size effective_page_size_source effective_page_size_marker_count
  local effective_part_size effective_part_size_source effective_part_size_marker_count
  local effective_upload_parallelism effective_upload_parallelism_source effective_upload_parallelism_marker_count
  local runtime_knob_helper_out worker_log shm_path
  local -a health_logs runtime_knob_mismatches

  lane_id="${LANE_IDS[$idx]}"
  run_dir="${LANE_RUN_DIRS[$idx]}"
  decision_file="${run_dir}/decision.out"
  status_file="${run_dir}/status.env"
  rc="${LANE_RCS[$idx]}"
  support_note="$(lane_support_note "${lane_id}")"
  validation_mode="$(lane_validation_mode "${lane_id}")"
  lane_dimension_value="$(lane_dimension "${lane_id}")"
  lane_variant_value="$(lane_variant "${lane_id}")"
  lane_env_overrides="$(lane_overrides "${lane_id}")"
  retry_runtime_ok="N/A"
  retry_marker_count=0
  retry_runtime_source="N/A"
  retry_runtime_retry_max="N/A"
  retry_runtime_backoff_base_ms="N/A"
  runtime_knob_required="${LANE_RUNTIME_KNOB_REQUIRED_FLAGS[$idx]}"
  runtime_knob_evidence_ok="N/A"
  runtime_knob_evidence_source="N/A"
  runtime_knob_marker_count=0
  runtime_knob_decision="SKIPPED_NOT_REQUIRED"
  runtime_knob_ok="N/A"
  expected_page_size="${LANE_EXPECTED_PAGE_SIZE_BYTES[$idx]}"
  expected_part_size="${LANE_EXPECTED_PART_SIZE_BYTES[$idx]}"
  expected_upload_parallelism="${LANE_EXPECTED_UPLOAD_PARALLELISMS[$idx]}"
  effective_page_size="N/A"
  effective_page_size_source="N/A"
  effective_page_size_marker_count=0
  effective_part_size="N/A"
  effective_part_size_source="N/A"
  effective_part_size_marker_count=0
  effective_upload_parallelism="N/A"
  effective_upload_parallelism_source="N/A"
  effective_upload_parallelism_marker_count=0

  if [[ -r "${run_dir}/trace.log" ]]; then
    cp "${run_dir}/trace.log" "${LANE_WINDOW_OUTS[$idx]}"
  elif [[ ! -r "${LANE_WINDOW_OUTS[$idx]}" ]]; then
    cat > "${LANE_WINDOW_OUTS[$idx]}" <<EOF_WINDOW
[H6B2PRE] lane=${lane_id} window artifact missing for run_dir=${run_dir}
EOF_WINDOW
  fi

  if [[ -r "${decision_file}" ]]; then
    cp "${decision_file}" "${LANE_DECISION_OUTS[$idx]}"
  else
    cat > "${LANE_DECISION_OUTS[$idx]}" <<EOF_DECISION
lane=${lane_id}
run_id=${LANE_RUN_IDS[$idx]}
rc=${rc}
recommendation=MISSING_DECISION
EOF_DECISION
  fi

  if [[ -r "${status_file}" ]]; then
    cp "${status_file}" "${LANE_STATUS_OUTS[$idx]}"
  else
    cat > "${LANE_STATUS_OUTS[$idx]}" <<EOF_STATUS
lane=${lane_id}
state=MISSING_STATUS
rc=${rc}
EOF_STATUS
  fi

  rec="$(read_val "${LANE_DECISION_OUTS[$idx]}" "H6B2_RECOMMENDATION" "$(read_val "${LANE_DECISION_OUTS[$idx]}" "recommendation" "UNKNOWN")")"
  lock_count="$(num_or_zero "$(read_val "${LANE_DECISION_OUTS[$idx]}" "lock_wait_sample_count" "$(read_val "${LANE_DECISION_OUTS[$idx]}" "H6B2_LOCK_WAIT_SAMPLE_COUNT" "0")")")"
  bench_count="$(num_or_zero "$(read_val "${LANE_DECISION_OUTS[$idx]}" "bench_sample_count" "$(read_val "${LANE_DECISION_OUTS[$idx]}" "H6B2_BENCH_SAMPLE_COUNT" "0")")")"
  timeout_count="$(num_or_zero "$(read_val "${LANE_DECISION_OUTS[$idx]}" "lock_timeout_or_fail_count" "$(read_val "${LANE_DECISION_OUTS[$idx]}" "H6B2_LOCK_TIMEOUT_OR_FAIL_COUNT" "0")")")"
  window_ok="$(num_or_zero "$(read_val "${LANE_DECISION_OUTS[$idx]}" "H6B2_WINDOW_OK" "0")")"
  final_success="$(num_or_zero "$(read_val "${LANE_DECISION_OUTS[$idx]}" "H6B2_FINAL_SUCCESS_ROUND" "0")")"
  nonzero_gate_hit="$(num_or_zero "$(read_val "${LANE_DECISION_OUTS[$idx]}" "H6B2_NONZERO_GATE_HIT" "0")")"

  if [[ "${runtime_knob_required}" == "1" ]]; then
    runtime_knob_evidence_ok=0
    runtime_knob_decision="BLOCKED_MISSING_EVIDENCE"
    runtime_knob_ok=0
    worker_log="${run_dir}/single_session_worker.log"
    shm_path="/dev/shm/${LANE_SHM_NAMES[$idx]}"
    runtime_knob_helper_out="${LANE_RUNTIME_KNOB_EVIDENCE_OUTS[$idx]}.tmp"
    rm -f "${runtime_knob_helper_out}"
    if python3 "${RUNTIME_KNOB_HELPER}" --worker-log "${worker_log}" --shm-path "${shm_path}" > "${runtime_knob_helper_out}" 2>/dev/null; then
      runtime_knob_evidence_ok="$(read_val "${runtime_knob_helper_out}" "runtime_knob_evidence_ok" "0")"
      runtime_knob_evidence_source="$(read_val "${runtime_knob_helper_out}" "runtime_knob_evidence_source" "N/A")"
      runtime_knob_marker_count="$(num_or_zero "$(read_val "${runtime_knob_helper_out}" "runtime_knob_evidence_marker_count" "0")")"
      effective_page_size="$(read_val "${runtime_knob_helper_out}" "effective_page_size_bytes" "N/A")"
      effective_page_size_source="$(read_val "${runtime_knob_helper_out}" "effective_page_size_source" "N/A")"
      effective_page_size_marker_count="$(num_or_zero "$(read_val "${runtime_knob_helper_out}" "effective_page_size_marker_count" "0")")"
      effective_part_size="$(read_val "${runtime_knob_helper_out}" "effective_part_size_bytes" "N/A")"
      effective_part_size_source="$(read_val "${runtime_knob_helper_out}" "effective_part_size_source" "N/A")"
      effective_part_size_marker_count="$(num_or_zero "$(read_val "${runtime_knob_helper_out}" "effective_part_size_marker_count" "0")")"
      effective_upload_parallelism="$(read_val "${runtime_knob_helper_out}" "effective_upload_parallelism" "N/A")"
      effective_upload_parallelism_source="$(read_val "${runtime_knob_helper_out}" "effective_upload_parallelism_source" "N/A")"
      effective_upload_parallelism_marker_count="$(num_or_zero "$(read_val "${runtime_knob_helper_out}" "effective_upload_parallelism_marker_count" "0")")"
    fi
    rm -f "${runtime_knob_helper_out}"

    runtime_knob_mismatches=()
    if [[ "${effective_page_size}" != "${expected_page_size}" ]]; then
      runtime_knob_mismatches+=("page_size")
    fi
    if [[ "${effective_part_size}" != "${expected_part_size}" ]]; then
      runtime_knob_mismatches+=("part_size")
    fi
    if [[ "${effective_upload_parallelism}" != "${expected_upload_parallelism}" ]]; then
      runtime_knob_mismatches+=("upload_parallelism")
    fi

    if [[ "${runtime_knob_evidence_ok}" == "1" ]] && (( ${#runtime_knob_mismatches[@]} == 0 )); then
      runtime_knob_ok=1
      runtime_knob_decision="PASS"
    elif [[ "${runtime_knob_evidence_ok}" != "1" ]]; then
      runtime_knob_ok=0
      runtime_knob_decision="BLOCKED_MISSING_EVIDENCE"
    else
      runtime_knob_ok=0
      runtime_knob_decision="BLOCKED_MISMATCH:$(printf '%s' "${runtime_knob_mismatches[*]}" | tr ' ' ',')"
    fi
  fi

  cat > "${LANE_RUNTIME_KNOB_EVIDENCE_OUTS[$idx]}" <<EOF_RUNTIME
lane=${lane_id}
run_id=${LANE_RUN_IDS[$idx]}
runtime_knob_required=${runtime_knob_required}
runtime_knob_evidence_ok=${runtime_knob_evidence_ok}
runtime_knob_evidence_source=${runtime_knob_evidence_source}
runtime_knob_evidence_marker_count=${runtime_knob_marker_count}
runtime_knob_decision=${runtime_knob_decision}
runtime_knob_ok=${runtime_knob_ok}
expected_page_size_bytes=${expected_page_size}
expected_part_size_bytes=${expected_part_size}
expected_upload_parallelism=${expected_upload_parallelism}
effective_page_size_bytes=${effective_page_size}
effective_page_size_source=${effective_page_size_source}
effective_page_size_marker_count=${effective_page_size_marker_count}
effective_part_size_bytes=${effective_part_size}
effective_part_size_source=${effective_part_size_source}
effective_part_size_marker_count=${effective_part_size_marker_count}
effective_upload_parallelism=${effective_upload_parallelism}
effective_upload_parallelism_source=${effective_upload_parallelism_source}
effective_upload_parallelism_marker_count=${effective_upload_parallelism_marker_count}
EOF_RUNTIME

  if [[ "${lane_id}" == "retry_sensitivity" ]]; then
    retry_runtime_ok=0
    expected_retry_max="$(lane_retry_expected_max "${lane_id}")"
    expected_backoff_base_ms="$(lane_retry_expected_backoff_base_ms "${lane_id}")"
    shopt -s nullglob
    health_logs=("${run_dir}"/round_*_single_session_health.log)
    shopt -u nullglob
    if (( ${#health_logs[@]} > 0 )); then
      retry_marker_count="$(grep -h '\[Recover\]\[CommitRetry\] component=recover' "${health_logs[@]}" 2>/dev/null | wc -l | tr -d ' ')"
      runtime_line="$(grep -h '\[Recover\]\[CommitRetry\] component=recover' "${health_logs[@]}" 2>/dev/null | tail -n1 || true)"
      if [[ -n "${runtime_line}" ]]; then
        retry_runtime_source="$(printf '%s\n' "${runtime_line}" | awk '{for(i=1;i<=NF;i++){split($i,a,"="); if(a[1]=="source"){print a[2]; exit}}}')"
        retry_runtime_retry_max="$(printf '%s\n' "${runtime_line}" | awk '{for(i=1;i<=NF;i++){split($i,a,"="); if(a[1]=="retry_max"){print a[2]; exit}}}')"
        retry_runtime_backoff_base_ms="$(printf '%s\n' "${runtime_line}" | awk '{for(i=1;i<=NF;i++){split($i,a,"="); if(a[1]=="backoff_base_ms"){print a[2]; exit}}}')"
      fi
    fi
    if ! [[ "${retry_marker_count}" =~ ^[0-9]+$ ]]; then
      retry_marker_count=0
    fi
    if (( retry_marker_count > 0 )) && [[ "${retry_runtime_source}" == "env" ]] && [[ "${retry_runtime_retry_max}" == "${expected_retry_max}" ]] && [[ "${retry_runtime_backoff_base_ms}" == "${expected_backoff_base_ms}" ]]; then
      retry_runtime_ok=1
    fi
  fi

  blocker_count=0
  if [[ "${rec}" == "BLOCKED_ENV" ]] || [[ "${rc}" == "77" ]]; then
    LANE_ENV_BLOCK_FLAGS[$idx]=1
    blocker_count=$((blocker_count + 1))
  else
    LANE_ENV_BLOCK_FLAGS[$idx]=0
  fi
  if [[ "${rec}" != "COMPLETED" ]]; then
    blocker_count=$((blocker_count + 1))
  fi
  if (( window_ok == 0 || final_success == 0 || lock_count == 0 || bench_count == 0 || nonzero_gate_hit != 0 )); then
    blocker_count=$((blocker_count + 1))
  fi
  if [[ "${runtime_knob_required}" == "1" ]] && [[ "${runtime_knob_ok}" != "1" ]]; then
    blocker_count=$((blocker_count + 1))
  fi
  if [[ "${lane_id}" == "retry_sensitivity" ]] && (( retry_runtime_ok != 1 )); then
    blocker_count=$((blocker_count + 1))
  fi

  common_lane_ok=0
  if [[ "${rec}" == "COMPLETED" ]] && [[ "${rc}" == "0" ]] && (( window_ok == 1 )) && (( final_success == 1 )) && (( lock_count > 0 )) && (( bench_count > 0 )) && (( nonzero_gate_hit == 0 )); then
    common_lane_ok=1
  fi
  runtime_knob_gate_ok=1
  if [[ "${runtime_knob_required}" == "1" ]] && [[ "${runtime_knob_ok}" != "1" ]]; then
    runtime_knob_gate_ok=0
  fi

  if [[ "${lane_id}" == "retry_sensitivity" ]]; then
    if (( common_lane_ok == 1 )) && (( runtime_knob_gate_ok == 1 )) && (( retry_runtime_ok == 1 )); then
      LANE_PASS_FLAGS[$idx]=1
    else
      LANE_PASS_FLAGS[$idx]=0
    fi
  else
    if (( common_lane_ok == 1 )) && (( runtime_knob_gate_ok == 1 )); then
      LANE_PASS_FLAGS[$idx]=1
    else
      LANE_PASS_FLAGS[$idx]=0
    fi
  fi

  LANE_BLOCKER_COUNTS[$idx]="${blocker_count}"
  LANE_RECOMMENDATIONS[$idx]="${rec}"
  LANE_LOCK_COUNTS[$idx]="${lock_count}"
  LANE_BENCH_COUNTS[$idx]="${bench_count}"
  LANE_TIMEOUT_COUNTS[$idx]="${timeout_count}"
  LANE_RETRY_RUNTIME_OKS[$idx]="${retry_runtime_ok}"
  LANE_RETRY_RUNTIME_MARKER_COUNTS[$idx]="${retry_marker_count}"
  LANE_RETRY_RUNTIME_SOURCES[$idx]="${retry_runtime_source}"
  LANE_RETRY_RUNTIME_RETRY_MAXS[$idx]="${retry_runtime_retry_max}"
  LANE_RETRY_RUNTIME_BACKOFF_BASE_MSS[$idx]="${retry_runtime_backoff_base_ms}"
  LANE_RUNTIME_KNOB_EVIDENCE_OKS[$idx]="${runtime_knob_evidence_ok}"
  LANE_RUNTIME_KNOB_EVIDENCE_SOURCES[$idx]="${runtime_knob_evidence_source}"
  LANE_RUNTIME_KNOB_MARKER_COUNTS[$idx]="${runtime_knob_marker_count}"
  LANE_RUNTIME_KNOB_DECISIONS[$idx]="${runtime_knob_decision}"
  LANE_EFFECTIVE_PAGE_SIZE_BYTES[$idx]="${effective_page_size}"
  LANE_EFFECTIVE_PAGE_SIZE_SOURCES[$idx]="${effective_page_size_source}"
  LANE_EFFECTIVE_PAGE_SIZE_MARKER_COUNTS[$idx]="${effective_page_size_marker_count}"
  LANE_EFFECTIVE_PART_SIZE_BYTES[$idx]="${effective_part_size}"
  LANE_EFFECTIVE_PART_SIZE_SOURCES[$idx]="${effective_part_size_source}"
  LANE_EFFECTIVE_PART_SIZE_MARKER_COUNTS[$idx]="${effective_part_size_marker_count}"
  LANE_EFFECTIVE_UPLOAD_PARALLELISMS[$idx]="${effective_upload_parallelism}"
  LANE_EFFECTIVE_UPLOAD_PARALLELISM_SOURCES[$idx]="${effective_upload_parallelism_source}"
  LANE_EFFECTIVE_UPLOAD_PARALLELISM_MARKER_COUNTS[$idx]="${effective_upload_parallelism_marker_count}"
  LANE_RUNTIME_KNOB_OKS[$idx]="${runtime_knob_ok}"

  cat > "${LANE_METRICS_OUTS[$idx]}" <<EOF_METRICS
lane=${lane_id}
run_id=${LANE_RUN_IDS[$idx]}
run_dir=${run_dir}
target_sec=${LANE_TARGETS[$idx]}
dimension=${lane_dimension_value}
variant=${lane_variant_value}
env_overrides=${lane_env_overrides}
rc=${rc}
lock_sample_count=${lock_count}
bench_sample_count=${bench_count}
timeout_or_fail_count=${timeout_count}
window_ok=${window_ok}
final_success_round=${final_success}
nonzero_gate_hit=${nonzero_gate_hit}
recommendation=${rec}
support_status=${support_note}
validation_mode=${validation_mode}
behavioral_probe_deferred_to=$(lane_behavioral_probe_deferred_to "${lane_id}")
retry_runtime_ok=${retry_runtime_ok}
retry_runtime_marker_count=${retry_marker_count}
retry_runtime_source=${retry_runtime_source}
retry_runtime_retry_max=${retry_runtime_retry_max}
retry_runtime_backoff_base_ms=${retry_runtime_backoff_base_ms}
runtime_knob_required=${runtime_knob_required}
runtime_knob_evidence_ok=${runtime_knob_evidence_ok}
runtime_knob_evidence_source=${runtime_knob_evidence_source}
runtime_knob_evidence_marker_count=${runtime_knob_marker_count}
runtime_knob_decision=${runtime_knob_decision}
runtime_knob_ok=${runtime_knob_ok}
expected_page_size_bytes=${expected_page_size}
expected_part_size_bytes=${expected_part_size}
expected_upload_parallelism=${expected_upload_parallelism}
effective_page_size_bytes=${effective_page_size}
effective_page_size_source=${effective_page_size_source}
effective_page_size_marker_count=${effective_page_size_marker_count}
effective_part_size_bytes=${effective_part_size}
effective_part_size_source=${effective_part_size_source}
effective_part_size_marker_count=${effective_part_size_marker_count}
effective_upload_parallelism=${effective_upload_parallelism}
effective_upload_parallelism_source=${effective_upload_parallelism_source}
effective_upload_parallelism_marker_count=${effective_upload_parallelism_marker_count}
lane_pass=${LANE_PASS_FLAGS[$idx]}
lane_blocker_count=${blocker_count}
artifact_prefix=${PREFIX_BASE}_lane_${lane_id}
EOF_METRICS
}

write_lane_matrix() {
  local idx lane_id
  {
    printf 'lane\tlane_set\tdimension\tvariant\ttarget_sec\trc\tlock_sample_count\tbench_sample_count\ttimeout_or_fail_count\trecommendation\tsupport_status\tvalidation_mode\tbehavioral_probe_deferred_to\tartifact_prefix\tenv_overrides\n'
    for idx in "${!LANE_IDS[@]}"; do
      lane_id="${LANE_IDS[$idx]}"
      printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' \
        "${lane_id}" \
        "${LANE_SET}" \
        "$(lane_dimension "${lane_id}")" \
        "$(lane_variant "${lane_id}")" \
        "${LANE_TARGETS[$idx]}" \
        "${LANE_RCS[$idx]}" \
        "${LANE_LOCK_COUNTS[$idx]}" \
        "${LANE_BENCH_COUNTS[$idx]}" \
        "${LANE_TIMEOUT_COUNTS[$idx]}" \
        "${LANE_RECOMMENDATIONS[$idx]}" \
        "$(lane_support_note "${lane_id}")" \
        "$(lane_validation_mode "${lane_id}")" \
        "$(lane_behavioral_probe_deferred_to "${lane_id}")" \
        "${PREFIX_BASE}_lane_${lane_id}" \
        "$(lane_overrides "${lane_id}")"
    done
  } > "${LANE_MATRIX_OUT}"
}

write_metrics_aggregate() {
  local idx pass_count env_blocked_count blocker_total lane_count baseline_ok sensitivity_ok artifacts_ok
  lane_count="${#LANE_IDS[@]}"
  pass_count=0
  env_blocked_count=0
  blocker_total="${PREFLIGHT_BLOCKER_COUNT}"
  baseline_ok=0
  sensitivity_ok=1
  artifacts_ok=1

  for idx in "${!LANE_IDS[@]}"; do
    pass_count=$((pass_count + LANE_PASS_FLAGS[$idx]))
    env_blocked_count=$((env_blocked_count + LANE_ENV_BLOCK_FLAGS[$idx]))
    blocker_total=$((blocker_total + LANE_BLOCKER_COUNTS[$idx]))
    if [[ "${LANE_IDS[$idx]}" == "baseline" ]] && (( LANE_PASS_FLAGS[$idx] == 1 )); then
      baseline_ok=1
    fi
    if [[ "${LANE_IDS[$idx]}" != "baseline" ]] && (( LANE_PASS_FLAGS[$idx] == 0 )); then
      sensitivity_ok=0
    fi
    for path in "${LANE_WINDOW_OUTS[$idx]}" "${LANE_DECISION_OUTS[$idx]}" "${LANE_METRICS_OUTS[$idx]}" "${LANE_STATUS_OUTS[$idx]}"; do
      if [[ ! -r "${path}" ]]; then
        artifacts_ok=0
      fi
    done
  done

  {
    echo "matrix_run_id=${MATRIX_RUN_ID}"
    echo "lane_set=${LANE_SET}"
    echo "lane_count=${lane_count}"
    echo "pass_count=${pass_count}"
    echo "env_blocked_count=${env_blocked_count}"
    echo "preflight_env_blocked=${PREFLIGHT_ENV_BLOCKED}"
    echo "preflight_blocker_count=${PREFLIGHT_BLOCKER_COUNT}"
    echo "baseline_ok=${baseline_ok}"
    echo "sensitivity_ok=${sensitivity_ok}"
    echo "artifacts_ok=${artifacts_ok}"
    echo "blocker_count=${blocker_total}"
    for idx in "${!LANE_IDS[@]}"; do
      echo "lane.${LANE_IDS[$idx]}.run_id=${LANE_RUN_IDS[$idx]}"
      echo "lane.${LANE_IDS[$idx]}.dimension=$(lane_dimension "${LANE_IDS[$idx]}")"
      echo "lane.${LANE_IDS[$idx]}.variant=$(lane_variant "${LANE_IDS[$idx]}")"
      echo "lane.${LANE_IDS[$idx]}.env_overrides=$(lane_overrides "${LANE_IDS[$idx]}")"
      echo "lane.${LANE_IDS[$idx]}.rc=${LANE_RCS[$idx]}"
      echo "lane.${LANE_IDS[$idx]}.recommendation=${LANE_RECOMMENDATIONS[$idx]}"
      echo "lane.${LANE_IDS[$idx]}.lock_sample_count=${LANE_LOCK_COUNTS[$idx]}"
      echo "lane.${LANE_IDS[$idx]}.bench_sample_count=${LANE_BENCH_COUNTS[$idx]}"
      echo "lane.${LANE_IDS[$idx]}.timeout_or_fail_count=${LANE_TIMEOUT_COUNTS[$idx]}"
      echo "lane.${LANE_IDS[$idx]}.lane_pass=${LANE_PASS_FLAGS[$idx]}"
      echo "lane.${LANE_IDS[$idx]}.lane_blocker_count=${LANE_BLOCKER_COUNTS[$idx]}"
      echo "lane.${LANE_IDS[$idx]}.support_status=$(lane_support_note "${LANE_IDS[$idx]}")"
      echo "lane.${LANE_IDS[$idx]}.validation_mode=$(lane_validation_mode "${LANE_IDS[$idx]}")"
      echo "lane.${LANE_IDS[$idx]}.behavioral_probe_deferred_to=$(lane_behavioral_probe_deferred_to "${LANE_IDS[$idx]}")"
      echo "lane.${LANE_IDS[$idx]}.retry_runtime_ok=${LANE_RETRY_RUNTIME_OKS[$idx]}"
      echo "lane.${LANE_IDS[$idx]}.retry_runtime_marker_count=${LANE_RETRY_RUNTIME_MARKER_COUNTS[$idx]}"
      echo "lane.${LANE_IDS[$idx]}.retry_runtime_source=${LANE_RETRY_RUNTIME_SOURCES[$idx]}"
      echo "lane.${LANE_IDS[$idx]}.retry_runtime_retry_max=${LANE_RETRY_RUNTIME_RETRY_MAXS[$idx]}"
      echo "lane.${LANE_IDS[$idx]}.retry_runtime_backoff_base_ms=${LANE_RETRY_RUNTIME_BACKOFF_BASE_MSS[$idx]}"
    done
  } > "${METRICS_AGG_OUT}"
}

emit_assert() {
  local name="$1"
  local actual="$2"
  local expected="$3"
  local pass=0
  if [[ "${actual}" == "${expected}" ]]; then
    pass=1
  fi
  printf 'ASSERT name=%s expected=%s actual=%s pass=%s\n' "${name}" "${expected}" "${actual}" "${pass}" >> "${MACHINE_ASSERT_OUT}"
}

write_machine_assert() {
  local lane_count pass_count baseline_ok sensitivity_ok artifacts_ok blocker_count env_blocked recommendation ready retry_runtime_ok
  lane_count="$(read_val "${METRICS_AGG_OUT}" "lane_count" "0")"
  pass_count="$(read_val "${METRICS_AGG_OUT}" "pass_count" "0")"
  baseline_ok="$(read_val "${METRICS_AGG_OUT}" "baseline_ok" "0")"
  sensitivity_ok="$(read_val "${METRICS_AGG_OUT}" "sensitivity_ok" "0")"
  artifacts_ok="$(read_val "${METRICS_AGG_OUT}" "artifacts_ok" "0")"
  blocker_count="$(read_val "${METRICS_AGG_OUT}" "blocker_count" "0")"
  env_blocked="$(read_val "${DECISION_OUT}" "H6B2PRE_ENV_BLOCKED" "0")"
  recommendation="$(read_val "${DECISION_OUT}" "H6B2PRE_RECOMMENDATION" "UNKNOWN")"
  ready="$(read_val "${DECISION_OUT}" "H6B2PRE_READY_FOR_H6B2_A" "0")"
  retry_runtime_ok="$(read_val "${METRICS_AGG_OUT}" "lane.retry_sensitivity.retry_runtime_ok" "0")"

  : > "${MACHINE_ASSERT_OUT}"
  emit_assert "lane_count_min_4" "$([[ "${lane_count}" =~ ^[0-9]+$ && ${lane_count} -ge 4 ]] && echo 1 || echo 0)" "1"
  emit_assert "baseline_ok" "${baseline_ok}" "1"
  emit_assert "artifacts_ok" "${artifacts_ok}" "1"
  emit_assert "ready_requires_no_blockers" "$(if [[ "${ready}" == "1" ]]; then [[ "${blocker_count}" == "0" ]] && echo 1 || echo 0; else echo 1; fi)" "1"
  emit_assert "blocked_env_priority" "$(if [[ "${env_blocked}" == "1" ]]; then [[ "${recommendation}" == "BLOCKED_ENV" ]] && echo 1 || echo 0; else echo 1; fi)" "1"
  emit_assert "sensitivity_ok_when_ready" "$(if [[ "${ready}" == "1" ]]; then [[ "${sensitivity_ok}" == "1" ]] && echo 1 || echo 0; else echo 1; fi)" "1"
  emit_assert "pass_count_when_ready" "$(if [[ "${ready}" == "1" ]]; then [[ "${pass_count}" == "${lane_count}" ]] && echo 1 || echo 0; else echo 1; fi)" "1"
  emit_assert "retry_runtime_ok_when_ready" "$(if [[ "${ready}" == "1" ]]; then [[ "${retry_runtime_ok}" == "1" ]] && echo 1 || echo 0; else echo 1; fi)" "1"
}

write_decision_keys() {
  cat > "${DECISION_KEYS_OUT}" <<'EOF_KEYS'
H6B2PRE_PATCH_APPLIED
H6B2PRE_BASELINE_OK
H6B2PRE_LANE_COUNT
H6B2PRE_PASS_COUNT
H6B2PRE_SENSITIVITY_OK
H6B2PRE_ARTIFACTS_OK
H6B2PRE_ENV_BLOCKED
H6B2PRE_BLOCKER_COUNT
H6B2PRE_READY_FOR_H6B2_A
H6B2PRE_RECOMMENDATION
EOF_KEYS
}

write_decision() {
  local lane_count pass_count baseline_ok sensitivity_ok artifacts_ok blocker_count env_blocked ready recommendation idx
  lane_count="${#LANE_IDS[@]}"
  pass_count=0
  baseline_ok=0
  sensitivity_ok=1
  artifacts_ok=1
  blocker_count="${PREFLIGHT_BLOCKER_COUNT}"
  env_blocked="${PREFLIGHT_ENV_BLOCKED}"

  for idx in "${!LANE_IDS[@]}"; do
    pass_count=$((pass_count + LANE_PASS_FLAGS[$idx]))
    blocker_count=$((blocker_count + LANE_BLOCKER_COUNTS[$idx]))
    if [[ "${LANE_IDS[$idx]}" == "baseline" ]] && (( LANE_PASS_FLAGS[$idx] == 1 )); then
      baseline_ok=1
    fi
    if [[ "${LANE_IDS[$idx]}" != "baseline" ]] && (( LANE_PASS_FLAGS[$idx] == 0 )); then
      sensitivity_ok=0
    fi
    if (( LANE_ENV_BLOCK_FLAGS[$idx] == 1 )); then
      env_blocked=1
    fi
    for path in "${LANE_WINDOW_OUTS[$idx]}" "${LANE_DECISION_OUTS[$idx]}" "${LANE_METRICS_OUTS[$idx]}" "${LANE_STATUS_OUTS[$idx]}"; do
      if [[ ! -r "${path}" ]]; then
        artifacts_ok=0
      fi
    done
  done

  ready=0
  if (( baseline_ok == 1 )) && (( lane_count >= 4 )) && (( pass_count == lane_count )) && (( sensitivity_ok == 1 )) && (( artifacts_ok == 1 )) && (( env_blocked == 0 )) && (( blocker_count == 0 )); then
    ready=1
  fi

  if (( env_blocked == 1 )); then
    recommendation="BLOCKED_ENV"
  elif (( ready == 1 )); then
    recommendation="READY_FOR_H6B2_A"
  else
    recommendation="KEEP_BLOCKED"
  fi

  cat > "${DECISION_OUT}" <<EOF_DECISION
H6B2PRE_PATCH_APPLIED=1
H6B2PRE_BASELINE_OK=${baseline_ok}
H6B2PRE_LANE_COUNT=${lane_count}
H6B2PRE_PASS_COUNT=${pass_count}
H6B2PRE_SENSITIVITY_OK=${sensitivity_ok}
H6B2PRE_ARTIFACTS_OK=${artifacts_ok}
H6B2PRE_ENV_BLOCKED=${env_blocked}
H6B2PRE_BLOCKER_COUNT=${blocker_count}
H6B2PRE_READY_FOR_H6B2_A=${ready}
H6B2PRE_RECOMMENDATION=${recommendation}
EOF_DECISION
}

write_schema_check() {
  local decision_line_count allow_line_count unique_count key_count match_ok evidence_ok
  decision_line_count="$(wc -l < "${DECISION_OUT}" | tr -d ' ')"
  allow_line_count="$(wc -l < "${DECISION_KEYS_OUT}" | tr -d ' ')"
  unique_count="$(cut -d= -f1 "${DECISION_OUT}" | sort | uniq | wc -l | tr -d ' ')"
  key_count="$(cut -d= -f1 "${DECISION_OUT}" | sort | paste -sd ',' -)"
  match_ok=0
  evidence_ok=1
  if diff -u <(sort "${DECISION_KEYS_OUT}") <(cut -d= -f1 "${DECISION_OUT}" | sort) >/dev/null 2>&1; then
    match_ok=1
  fi
  for path in \
    "${GIT_STATUS_PRE_OUT}" \
    "${DIFF_NAME_PRE_OUT}" \
    "${PREFLIGHT_OUT}" \
    "${LANE_INVENTORY_OUT}" \
    "${LANE_PLAN_OUT}" \
    "${LANE_MATRIX_OUT}" \
    "${METRICS_AGG_OUT}" \
    "${MACHINE_ASSERT_OUT}" \
    "${DECISION_KEYS_OUT}" \
    "${DECISION_OUT}" \
    "${GIT_STATUS_POST_OUT}" \
    "${DIFF_NAME_POST_OUT}"; do
    if [[ ! -r "${path}" ]]; then
      evidence_ok=0
    fi
  done
  for idx in "${!LANE_IDS[@]}"; do
    for path in "${LANE_WINDOW_OUTS[$idx]}" "${LANE_DECISION_OUTS[$idx]}" "${LANE_METRICS_OUTS[$idx]}" "${LANE_STATUS_OUTS[$idx]}"; do
      if [[ ! -r "${path}" ]]; then
        evidence_ok=0
      fi
    done
  done

  {
    echo "DECISION_LINE_COUNT=${decision_line_count}"
    echo "ALLOWLIST_LINE_COUNT=${allow_line_count}"
    echo "DECISION_UNIQUE_KEY_COUNT=${unique_count}"
    echo "DECISION_KEY_SET=${key_count}"
    echo "ALLOWLIST_MATCH=${match_ok}"
    echo "EVIDENCE_READABLE=${evidence_ok}"
    echo "SCHEMA_PASS=$([[ "${decision_line_count}" == "10" && "${allow_line_count}" == "10" && "${unique_count}" == "10" && "${match_ok}" == "1" && "${evidence_ok}" == "1" ]] && echo 1 || echo 0)"
  } > "${SCHEMA_CHECK_OUT}"
}

record_pre_snapshots
write_preflight
write_lane_plan
prepare_lane_metadata

if (( PREFLIGHT_ENV_BLOCKED == 1 )); then
  reason_parts=()
  if (( PREFLIGHT_SHM_OK == 0 )); then
    reason_parts+=("shm_not_writable")
  fi
  if (( PREFLIGHT_S3_REACHABLE == 0 )); then
    reason_parts+=("object_store_unreachable")
  fi
  if (( PREFLIGHT_TMP_BUDGET_OK == 0 )); then
    reason_parts+=("tmp_budget_insufficient")
  fi
  preflight_reason="$(printf '%s' "${reason_parts[*]}" | tr ' ' ',')"
  for idx in "${!LANE_IDS[@]}"; do
    write_placeholder_lane_artifacts "${idx}" "${preflight_reason}"
  done
else
  if [[ "${REUSE_EXISTING}" == "1" ]]; then
    for idx in "${!LANE_IDS[@]}"; do
      if [[ -r "${LANE_RUN_DIRS[$idx]}/decision.out" ]]; then
        LANE_RCS[$idx]=0
      else
        LANE_RCS[$idx]=1
      fi
      collect_lane_result "${idx}"
    done
  else
    for idx in "${!LANE_IDS[@]}"; do
      launch_lane "${idx}"
    done
    for idx in "${!LANE_IDS[@]}"; do
      if wait "${LANE_PIDS[$idx]}"; then
        LANE_RCS[$idx]=0
      else
        LANE_RCS[$idx]=$?
      fi
      collect_lane_result "${idx}"
    done
  fi
fi

write_lane_matrix
write_metrics_aggregate
write_decision_keys
write_decision
write_machine_assert
record_post_snapshots
write_schema_check

echo "[H6B2PRE] completed matrix_run_id=${MATRIX_RUN_ID} lane_set=${LANE_SET} decision=$(read_val "${DECISION_OUT}" "H6B2PRE_RECOMMENDATION" "UNKNOWN")"
echo "[H6B2PRE] artifacts decision=${DECISION_OUT} matrix=${LANE_MATRIX_OUT} schema=${SCHEMA_CHECK_OUT}"

exit 0
