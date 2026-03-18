#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
SCRIPT_PATH="${ROOT_DIR}/tests/scripts/run_w5_ke7_matrix.sh"

extract_function() {
  local name="$1"
  awk "/^${name}\(\) \{/,/^}/ { print }" "${SCRIPT_PATH}"
}

resolve_path() {
  printf '%s\n' "$1"
}

ENSURE_OUTPUT_ROOT_CALLS=""
ENSURE_OUTPUT_ROOT_CALLS_FILE="$(mktemp)"
ensure_output_root_not_memory_backed() {
  printf '%s\n' "$1" >> "${ENSURE_OUTPUT_ROOT_CALLS_FILE}"
}

eval "$(extract_function resolve_matrix_root)"
eval "$(extract_function recommendation_is_ready)"
eval "$(extract_function correctness_summary_is_clean)"
eval "$(extract_function profile_contract_is_ready)"

if ! recommendation_is_ready 'READY'; then
  echo '[W5KE7-Test] recommendation READY should be treated as ready.' >&2
  exit 1
fi

if ! profile_contract_is_ready 0 READY 1 COMPLETE 'status=ok;read_verify_mismatches_total=0'; then
  echo '[W5KE7-Test] clean correctness summary should keep profile ready.' >&2
  exit 1
fi

if profile_contract_is_ready 0 READY 1 COMPLETE 'status=mismatch;read_verify_mismatches_total=2'; then
  echo '[W5KE7-Test] mismatch correctness summary must block profile readiness.' >&2
  exit 1
fi

rm -f "${ENSURE_OUTPUT_ROOT_CALLS_FILE}"
ENSURE_OUTPUT_ROOT_CALLS_FILE="$(mktemp)"
matrix_root="$(resolve_matrix_root '/safe/log-root' '/unsafe/override-root' 'run-id')"
if [[ "${matrix_root}" != '/unsafe/override-root' ]]; then
  echo '[W5KE7-Test] override matrix root should be selected when provided.' >&2
  exit 1
fi
if ! grep -Fq '/unsafe/override-root' "${ENSURE_OUTPUT_ROOT_CALLS_FILE}"; then
  echo '[W5KE7-Test] override matrix root must be validated for memory-backed storage.' >&2
  exit 1
fi

rm -f "${ENSURE_OUTPUT_ROOT_CALLS_FILE}"
