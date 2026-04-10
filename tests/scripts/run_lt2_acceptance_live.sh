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
  printf '%s %s\n' '[LT2_ACCEPT]' "$*" >&2
}

fail() {
  log "ERROR: $*"
  exit 1
}

usage() {
  cat <<'EOF'
Usage: bash tests/scripts/run_lt2_acceptance_live.sh [options]

Options:
  --output-dir <path>          Exact output directory for the LT2 acceptance live run.
  --output-root <path>         Root directory used when --output-dir is omitted.
  --run-id <id>                Stable run identifier.
  --profile-target-sec <sec>   Per-profile target seconds. Default: 7200.
  --sample-interval-sec <sec>  External sample interval passed to the LT2 runner. Default: 15.
  --fd-interval-sec <sec>      External FD sample interval passed to the LT2 runner. Default: 60.
  --help                       Show this message.

Acceptance lane pinned by this wrapper:
  >SHM mixed read50/write50
  profile_scope=gt_shm
  gt_shm_ratio_pct=150
  bp_wait_timeout_ms=30000
EOF
}

is_uint() {
  [[ "$1" =~ ^[0-9]+$ ]]
}

RUNNER="tests/scripts/run_lt2_w5_longtest.py"
OUTPUT_DIR=''
OUTPUT_ROOT="${ROOT_DIR}/.tachyon-validation/longtests/lt2_acceptance_live"
RUN_ID='lt2_acceptance_live'
PROFILE_TARGET_SEC=7200
SAMPLE_INTERVAL_SEC=15
FD_INTERVAL_SEC=60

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
    --run-id)
      [[ $# -ge 2 ]] || fail "--run-id requires a value"
      RUN_ID="$2"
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

for value_name in PROFILE_TARGET_SEC SAMPLE_INTERVAL_SEC FD_INTERVAL_SEC; do
  value="${!value_name}"
  if ! is_uint "${value}" || (( value <= 0 )); then
    fail "${value_name} must be a positive integer (got '${value}')"
  fi
done

if [[ -n "${OUTPUT_DIR}" ]]; then
  run_dir="${OUTPUT_DIR}"
else
  run_dir="${OUTPUT_ROOT}/${RUN_ID}"
fi

mkdir -p "${run_dir}"
log "run_id=${RUN_ID} output_dir=${run_dir} profile_target_sec=${PROFILE_TARGET_SEC}"

exec python3 "${RUNNER}" \
  --output-dir "${run_dir}" \
  --run-id "${RUN_ID}" \
  --profile-target-sec "${PROFILE_TARGET_SEC}" \
  --sample-interval-sec "${SAMPLE_INTERVAL_SEC}" \
  --fd-interval-sec "${FD_INTERVAL_SEC}" \
  --profile-scope 'gt_shm' \
  --mixed-read-pcts '50' \
  --gt-shm-ratio-pct '150' \
  --bp-wait-timeout-ms '30000'
