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
PAGE_SIZE_BYTES="${V2_SENSITIVITY_PAGE_SIZE_BYTES:-2097152}"
BP_HIGH_PAGES="${V2_SENSITIVITY_BP_HIGH_PAGES:-3}"
BP_LOW_PAGES="${V2_SENSITIVITY_BP_LOW_PAGES:-2}"
BP_WAIT_TIMEOUT_MS="${V2_SENSITIVITY_BP_WAIT_TIMEOUT_MS:-1200}"
RETRY_MAX="${V2_SENSITIVITY_RETRY_MAX:-4}"
RETRY_BACKOFF_BASE_MS="${V2_SENSITIVITY_RETRY_BACKOFF_BASE_MS:-10}"

DECISION_OUT="${PREFIX_BASE}_decision.out"
INVENTORY_OUT="${PREFIX_BASE}_lane_inventory.out"
MATRIX_OUT="${PREFIX_BASE}_lane_matrix.tsv"
METRICS_OUT="${PREFIX_BASE}_metrics_aggregate.out"
SCHEMA_OUT="${PREFIX_BASE}_schema_check.out"
CONTRACT_OUT="${PREFIX_BASE}_contract.env"
MANIFEST_OUT="${PREFIX_BASE}_dimension_manifest.tsv"

require_positive_integer() {
  local key="$1"
  local raw="$2"
  if ! [[ "${raw}" =~ ^[0-9]+$ ]] || (( raw <= 0 )); then
    echo "[V2SENS] ERROR: ${key} must be a positive integer." >&2
    exit 1
  fi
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

require_positive_integer "V2_SENSITIVITY_TARGET_SEC" "${TARGET_SEC}"
require_positive_integer "V2_SENSITIVITY_PAGE_SIZE_BYTES" "${PAGE_SIZE_BYTES}"
require_positive_integer "V2_SENSITIVITY_BP_HIGH_PAGES" "${BP_HIGH_PAGES}"
require_positive_integer "V2_SENSITIVITY_BP_LOW_PAGES" "${BP_LOW_PAGES}"
require_positive_integer "V2_SENSITIVITY_BP_WAIT_TIMEOUT_MS" "${BP_WAIT_TIMEOUT_MS}"
require_positive_integer "V2_SENSITIVITY_RETRY_MAX" "${RETRY_MAX}"
require_positive_integer "V2_SENSITIVITY_RETRY_BACKOFF_BASE_MS" "${RETRY_BACKOFF_BASE_MS}"

if (( BP_HIGH_PAGES <= BP_LOW_PAGES )); then
  echo "[V2SENS] ERROR: V2_SENSITIVITY_BP_HIGH_PAGES must be greater than V2_SENSITIVITY_BP_LOW_PAGES." >&2
  exit 1
fi

cat > "${MANIFEST_OUT}" <<EOF_MANIFEST
lane_id	dimension	variant	target_sec	env_overrides	support_status	validation_mode	behavioral_probe_deferred_to	artifact_prefix
baseline	baseline	default	${TARGET_SEC}	NONE	SUPPORTED	steady_state_soak	NONE	${PREFIX_BASE}_lane_baseline
page_size_sensitivity	page_size	page_size_bytes=${PAGE_SIZE_BYTES}	${TARGET_SEC}	TACHYON_PAGE_SIZE=${PAGE_SIZE_BYTES}	SUPPORTED	steady_state_soak	NONE	${PREFIX_BASE}_lane_page_size_sensitivity
backpressure_sensitivity	backpressure	high_pages=${BP_HIGH_PAGES};low_pages=${BP_LOW_PAGES};wait_timeout_ms=${BP_WAIT_TIMEOUT_MS}	${TARGET_SEC}	TACHYON_BP_HIGH_PAGES=${BP_HIGH_PAGES},TACHYON_BP_LOW_PAGES=${BP_LOW_PAGES},TACHYON_BP_WAIT_TIMEOUT_MS=${BP_WAIT_TIMEOUT_MS}	SUPPORTED	steady_state_soak	NONE	${PREFIX_BASE}_lane_backpressure_sensitivity
retry_sensitivity	retry	retry_max=${RETRY_MAX};backoff_base_ms=${RETRY_BACKOFF_BASE_MS}	${TARGET_SEC}	TACHYON_RECOVER_COMMIT_RETRY_MAX=${RETRY_MAX},TACHYON_RECOVER_COMMIT_BACKOFF_BASE_MS=${RETRY_BACKOFF_BASE_MS}	RUNTIME_SURFACE_ONLY:commit_retry_config_observed_via_stats	runtime_surface_only	H6.b.2.c	${PREFIX_BASE}_lane_retry_sensitivity
EOF_MANIFEST

env \
  H6B2PRE_RUN_ID="${SUITE_RUN_ID}" \
  H6B2PRE_TARGET_SEC="${TARGET_SEC}" \
  H6B2PRE_AUTO_BUILD="${AUTO_BUILD}" \
  H6B2PRE_BUILD_JOBS="${BUILD_JOBS}" \
  H6B2PRE_LOG_ROOT="${LOG_ROOT}" \
  H6B2PRE_REUSE_EXISTING="${REUSE_EXISTING}" \
  H6B2PRE_PREFIX_BASE="${PREFIX_BASE}" \
  H6B2PRE_LANE_SET="v2_ch8" \
  H6B2PRE_PAGE_SIZE_BYTES="${PAGE_SIZE_BYTES}" \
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
V2SENS_CONTRACT_ID=V2_CH8_SENSITIVITY_V1
V2SENS_RUN_ID=${SUITE_RUN_ID}
V2SENS_TARGET_SEC=${TARGET_SEC}
V2SENS_LANE_SET=v2_ch8
V2SENS_DIMENSIONS=baseline,page_size,backpressure,retry
V2SENS_PAGE_SIZE_BYTES=${PAGE_SIZE_BYTES}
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
