#!/usr/bin/env bash
set -u -o pipefail
set +e

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "${ROOT_DIR}"

if [[ ! -f "tachyon.env" ]]; then
  echo "[V2SENS] ERROR: tachyon.env not found at project root." >&2
  exit 1
fi

RUN_TS="$(date +%Y%m%d_%H%M%S)"
SUITE_RUN_ID="${V2_SENSITIVITY_RUN_ID:-v2sens_${RUN_TS}_$$_${RANDOM}}"
TARGET_SEC="${V2_SENSITIVITY_TARGET_SEC:-3600}"
AUTO_BUILD="${V2_SENSITIVITY_AUTO_BUILD:-0}"
BUILD_JOBS="${V2_SENSITIVITY_BUILD_JOBS:-4}"
LOG_ROOT="${V2_SENSITIVITY_LOG_ROOT:-/tmp/tachyon_v2_sensitivity}"
REUSE_EXISTING="${V2_SENSITIVITY_REUSE_EXISTING:-0}"
PREFIX_BASE="${V2_SENSITIVITY_PREFIX_BASE:-/tmp/v2_sensitivity_suite}"
LEGACY_PAGE_SIZE_BYTES=''
if [[ -n "${V2_SENSITIVITY_PAGE_SIZE_BYTES+x}" ]]; then
  LEGACY_PAGE_SIZE_BYTES="${V2_SENSITIVITY_PAGE_SIZE_BYTES}"
fi
PAGE_SIZE_SWEEP_RAW="${V2_SENSITIVITY_PAGE_SIZE_SWEEP_BYTES:-}"
if [[ -z "${PAGE_SIZE_SWEEP_RAW}" ]]; then
  if [[ -n "${LEGACY_PAGE_SIZE_BYTES}" ]]; then
    PAGE_SIZE_SWEEP_RAW="${LEGACY_PAGE_SIZE_BYTES}"
  else
    PAGE_SIZE_SWEEP_RAW="1048576,2097152"
  fi
fi
PART_SIZE_SWEEP_RAW="${V2_SENSITIVITY_PART_SIZE_SWEEP_BYTES:-12582912,16777216}"
UPLOAD_PARALLELISM_SWEEP_RAW="${V2_SENSITIVITY_UPLOAD_PARALLELISM_SWEEP:-4,16}"
BP_HIGH_PAGES="${V2_SENSITIVITY_BP_HIGH_PAGES:-3}"
BP_LOW_PAGES="${V2_SENSITIVITY_BP_LOW_PAGES:-2}"
BP_WAIT_TIMEOUT_MS="${V2_SENSITIVITY_BP_WAIT_TIMEOUT_MS:-1200}"
RETRY_MAX="${V2_SENSITIVITY_RETRY_MAX:-4}"
RETRY_BACKOFF_BASE_MS="${V2_SENSITIVITY_RETRY_BACKOFF_BASE_MS:-10}"

S3_MULTIPART_MIN_PART_SIZE_BYTES=$((5 * 1024 * 1024))
S3_MULTIPART_PREFERRED_PART_SIZE_BYTES=$((8 * 1024 * 1024))

DECISION_OUT="${PREFIX_BASE}_decision.out"
INVENTORY_OUT="${PREFIX_BASE}_lane_inventory.out"
MATRIX_OUT="${PREFIX_BASE}_lane_matrix.tsv"
METRICS_OUT="${PREFIX_BASE}_metrics_aggregate.out"
SCHEMA_OUT="${PREFIX_BASE}_schema_check.out"
CONTRACT_OUT="${PREFIX_BASE}_contract.env"
MANIFEST_OUT="${PREFIX_BASE}_dimension_manifest.tsv"

PAGE_SIZE_SWEEP_VALUES=()
PART_SIZE_SWEEP_VALUES=()
UPLOAD_PARALLELISM_SWEEP_VALUES=()

require_positive_integer() {
  local key="$1"
  local raw="$2"
  if ! [[ "${raw}" =~ ^[0-9]+$ ]] || (( raw <= 0 )); then
    echo "[V2SENS] ERROR: ${key} must be a positive integer." >&2
    exit 1
  fi
}

append_csv_positive_integers() {
  local raw="$1"
  local dest_name="$2"
  local label="$3"
  local cleaned token
  local -a tokens=()
  local IFS=','

  if [[ -z "${raw//[[:space:],]/}" ]]; then
    echo "[V2SENS] ERROR: ${label} must contain at least one positive integer." >&2
    exit 1
  fi

  read -r -a tokens <<< "${raw}"
  if (( ${#tokens[@]} == 0 )); then
    echo "[V2SENS] ERROR: ${label} must contain at least one positive integer." >&2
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
      echo "[V2SENS] ERROR: ${label} values must be >= ${S3_MULTIPART_MIN_PART_SIZE_BYTES}." >&2
      exit 1
    fi
  done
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

join_by_comma() {
  local joined=''
  local value
  for value in "$@"; do
    if [[ -n "${joined}" ]]; then
      joined+=","
    fi
    joined+="${value}"
  done
  printf '%s\n' "${joined}"
}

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

emit_manifest_lane() {
  local lane_id="$1"
  local dimension="$2"
  local variant="$3"
  local env_overrides="$4"
  local support_status="$5"
  local validation_mode="$6"
  local deferred_probe="$7"
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' \
    "${lane_id}" \
    "${dimension}" \
    "${variant}" \
    "${TARGET_SEC}" \
    "${env_overrides}" \
    "${support_status}" \
    "${validation_mode}" \
    "${deferred_probe}" \
    "${PREFIX_BASE}_lane_${lane_id}"
}

require_positive_integer "V2_SENSITIVITY_TARGET_SEC" "${TARGET_SEC}"
require_positive_integer "V2_SENSITIVITY_BP_HIGH_PAGES" "${BP_HIGH_PAGES}"
require_positive_integer "V2_SENSITIVITY_BP_LOW_PAGES" "${BP_LOW_PAGES}"
require_positive_integer "V2_SENSITIVITY_BP_WAIT_TIMEOUT_MS" "${BP_WAIT_TIMEOUT_MS}"
require_positive_integer "V2_SENSITIVITY_RETRY_MAX" "${RETRY_MAX}"
require_positive_integer "V2_SENSITIVITY_RETRY_BACKOFF_BASE_MS" "${RETRY_BACKOFF_BASE_MS}"

append_csv_positive_integers "${PAGE_SIZE_SWEEP_RAW}" PAGE_SIZE_SWEEP_VALUES "V2_SENSITIVITY_PAGE_SIZE_SWEEP_BYTES"
append_csv_positive_integers "${PART_SIZE_SWEEP_RAW}" PART_SIZE_SWEEP_VALUES "V2_SENSITIVITY_PART_SIZE_SWEEP_BYTES"
append_csv_positive_integers "${UPLOAD_PARALLELISM_SWEEP_RAW}" UPLOAD_PARALLELISM_SWEEP_VALUES "V2_SENSITIVITY_UPLOAD_PARALLELISM_SWEEP"
validate_min_part_size_values "V2_SENSITIVITY_PART_SIZE_SWEEP_BYTES" "${PART_SIZE_SWEEP_VALUES[@]}"

PAGE_SIZE_SWEEP_NORMALIZED="$(join_by_comma "${PAGE_SIZE_SWEEP_VALUES[@]}")"
PART_SIZE_SWEEP_NORMALIZED="$(join_by_comma "${PART_SIZE_SWEEP_VALUES[@]}")"
UPLOAD_PARALLELISM_SWEEP_NORMALIZED="$(join_by_comma "${UPLOAD_PARALLELISM_SWEEP_VALUES[@]}")"

if (( BP_HIGH_PAGES <= BP_LOW_PAGES )); then
  echo "[V2SENS] ERROR: V2_SENSITIVITY_BP_HIGH_PAGES must be greater than V2_SENSITIVITY_BP_LOW_PAGES." >&2
  exit 1
fi

{
  printf 'lane_id\tdimension\tvariant\ttarget_sec\tenv_overrides\tsupport_status\tvalidation_mode\tbehavioral_probe_deferred_to\tartifact_prefix\n'
  emit_manifest_lane "baseline" "baseline" "default" "NONE" "SUPPORTED" "steady_state_soak" "NONE"
  for value in "${PAGE_SIZE_SWEEP_VALUES[@]}"; do
    emit_manifest_lane \
      "page_size_${value}" \
      "page_size" \
      "page_size_bytes=${value};effective_part_size_bytes=$(compute_effective_part_size_bytes "${value}")" \
      "TACHYON_PAGE_SIZE=${value}" \
      "SUPPORTED" \
      "steady_state_soak" \
      "NONE"
  done
  for value in "${PART_SIZE_SWEEP_VALUES[@]}"; do
    emit_manifest_lane \
      "part_size_${value}" \
      "part_size" \
      "multipart_part_size_bytes=${value}" \
      "TACHYON_S3_MULTIPART_PART_SIZE_BYTES=${value}" \
      "SUPPORTED" \
      "steady_state_soak" \
      "NONE"
  done
  for value in "${UPLOAD_PARALLELISM_SWEEP_VALUES[@]}"; do
    emit_manifest_lane \
      "upload_parallelism_${value}" \
      "upload_parallelism" \
      "upload_parallelism=${value}" \
      "TACHYON_UPLOAD_PARALLELISM=${value}" \
      "SUPPORTED" \
      "steady_state_soak" \
      "NONE"
  done
  emit_manifest_lane \
    "backpressure_sensitivity" \
    "backpressure" \
    "high_pages=${BP_HIGH_PAGES};low_pages=${BP_LOW_PAGES};wait_timeout_ms=${BP_WAIT_TIMEOUT_MS}" \
    "TACHYON_BP_HIGH_PAGES=${BP_HIGH_PAGES},TACHYON_BP_LOW_PAGES=${BP_LOW_PAGES},TACHYON_BP_WAIT_TIMEOUT_MS=${BP_WAIT_TIMEOUT_MS}" \
    "SUPPORTED" \
    "steady_state_soak" \
    "NONE"
  emit_manifest_lane \
    "retry_sensitivity" \
    "retry" \
    "retry_max=${RETRY_MAX};backoff_base_ms=${RETRY_BACKOFF_BASE_MS}" \
    "TACHYON_RECOVER_COMMIT_RETRY_MAX=${RETRY_MAX},TACHYON_RECOVER_COMMIT_BACKOFF_BASE_MS=${RETRY_BACKOFF_BASE_MS}" \
    "RUNTIME_SURFACE_ONLY:commit_retry_config_observed_via_stats" \
    "runtime_surface_only" \
    "H6.b.2.c"
} > "${MANIFEST_OUT}"

env \
  H6B2PRE_RUN_ID="${SUITE_RUN_ID}" \
  H6B2PRE_TARGET_SEC="${TARGET_SEC}" \
  H6B2PRE_AUTO_BUILD="${AUTO_BUILD}" \
  H6B2PRE_BUILD_JOBS="${BUILD_JOBS}" \
  H6B2PRE_LOG_ROOT="${LOG_ROOT}" \
  H6B2PRE_REUSE_EXISTING="${REUSE_EXISTING}" \
  H6B2PRE_PREFIX_BASE="${PREFIX_BASE}" \
  H6B2PRE_LANE_SET="v2_ch8" \
  H6B2PRE_PAGE_SIZE_SWEEP_BYTES="${PAGE_SIZE_SWEEP_NORMALIZED}" \
  H6B2PRE_PART_SIZE_SWEEP_BYTES="${PART_SIZE_SWEEP_NORMALIZED}" \
  H6B2PRE_UPLOAD_PARALLELISM_SWEEP="${UPLOAD_PARALLELISM_SWEEP_NORMALIZED}" \
  H6B2PRE_BP_HIGH_PAGES="${BP_HIGH_PAGES}" \
  H6B2PRE_BP_LOW_PAGES="${BP_LOW_PAGES}" \
  H6B2PRE_BP_WAIT_TIMEOUT_MS="${BP_WAIT_TIMEOUT_MS}" \
  H6B2PRE_RETRY_MAX="${RETRY_MAX}" \
  H6B2PRE_RETRY_BACKOFF_BASE_MS="${RETRY_BACKOFF_BASE_MS}" \
  bash tests/scripts/run_h6b2_pre_matrix.sh
runner_rc=$?

recommendation="UNKNOWN"
ready_for_ch8=0
if [[ -r "${DECISION_OUT}" ]]; then
  recommendation="$(read_val "${DECISION_OUT}" "H6B2PRE_RECOMMENDATION" "UNKNOWN")"
  ready_for_ch8="$(read_val "${DECISION_OUT}" "H6B2PRE_READY_FOR_H6B2_A" "0")"
fi

cat > "${CONTRACT_OUT}" <<EOF_CONTRACT
V2SENS_PATCH_APPLIED=1
V2SENS_CONTRACT_ID=V2_CH8_SENSITIVITY_V2
V2SENS_RUN_ID=${SUITE_RUN_ID}
V2SENS_TARGET_SEC=${TARGET_SEC}
V2SENS_LANE_SET=v2_ch8
V2SENS_DIMENSIONS=baseline,page_size,part_size,upload_parallelism,backpressure,retry
V2SENS_PAGE_SIZE_SWEEP_BYTES=${PAGE_SIZE_SWEEP_NORMALIZED}
V2SENS_PART_SIZE_SWEEP_BYTES=${PART_SIZE_SWEEP_NORMALIZED}
V2SENS_UPLOAD_PARALLELISM_SWEEP=${UPLOAD_PARALLELISM_SWEEP_NORMALIZED}
V2SENS_PAGE_SIZE_BYTES=${LEGACY_PAGE_SIZE_BYTES:-N/A}
V2SENS_BP_HIGH_PAGES=${BP_HIGH_PAGES}
V2SENS_BP_LOW_PAGES=${BP_LOW_PAGES}
V2SENS_BP_WAIT_TIMEOUT_MS=${BP_WAIT_TIMEOUT_MS}
V2SENS_RETRY_MAX=${RETRY_MAX}
V2SENS_RETRY_BACKOFF_BASE_MS=${RETRY_BACKOFF_BASE_MS}
V2SENS_DECISION_OUT=${DECISION_OUT}
V2SENS_INVENTORY_OUT=${INVENTORY_OUT}
V2SENS_MATRIX_OUT=${MATRIX_OUT}
V2SENS_METRICS_OUT=${METRICS_OUT}
V2SENS_SCHEMA_OUT=${SCHEMA_OUT}
V2SENS_DIMENSION_MANIFEST_OUT=${MANIFEST_OUT}
V2SENS_RECOMMENDATION=${recommendation}
V2SENS_READY_FOR_CH8=${ready_for_ch8}
V2SENS_RUNNER_RC=${runner_rc}
EOF_CONTRACT

echo "[V2SENS] completed run_id=${SUITE_RUN_ID} recommendation=${recommendation} contract=${CONTRACT_OUT}"
echo "[V2SENS] artifacts manifest=${MANIFEST_OUT} matrix=${MATRIX_OUT} decision=${DECISION_OUT}"

exit "${runner_rc}"
