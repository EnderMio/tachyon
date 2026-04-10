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
eval "$(extract_function build_profile_shm_janitor_prefixes)"
eval "$(extract_function resolve_post_profile_backend_kind)"
eval "$(extract_function run_post_profile_backend_cleanup)"
eval "$(extract_function execute_profile)"

TEST_TMPDIR="$(mktemp -d)"
CALL_SEQUENCE_FILE="${TEST_TMPDIR}/call-sequence.log"

log() {
  :
}

reset_execute_profile_state() {
  : > "${CALL_SEQUENCE_FILE}"
  TEST_RUN_PROFILE_RC=0
  TEST_RUN_SHM_JANITOR_RC=0
  TEST_PYTHON3_RC=0
  LAST_PROFILE_RECOMMENDATION='READY'
  LAST_PROFILE_DECISION_PRESENT=1
  LAST_PROFILE_EVIDENCE_STATUS='COMPLETE'
  LAST_PROFILE_BENCH_CORRECTNESS_SUMMARY='status=ok;read_verify_mismatches_total=0'
  LAST_RUN_DIR=''
  LAST_PROFILE_LABEL=''
  OVERALL_RC=0
  EXECUTED_PROFILES=0
  SUCCESSFUL_PROFILES=0
  MATRIX_RUN_ID='matrix-run'
  SHM_JANITOR_POST_REPORT_NAME='cleanup_stale_shm_post_profile.env'
  SHM_JANITOR_FRESH_ORPHAN_AGE_SEC=0
}

run_profile() {
  local ws_scope="$1"
  local profile_slug="$2"
  local target_bytes="$3"
  local read_pct="$4"
  local write_pct="$((100 - read_pct))"

  printf 'run_profile %s %s %s %s\n' "${ws_scope}" "${profile_slug}" "${target_bytes}" "${read_pct}" >> "${CALL_SEQUENCE_FILE}"
  LAST_RUN_DIR="${TEST_TMPDIR}/runs/${profile_slug}"
  mkdir -p "${LAST_RUN_DIR}"
  LAST_PROFILE_LABEL="${ws_scope}+read${read_pct}_write${write_pct}"
  return "${TEST_RUN_PROFILE_RC}"
}

run_shm_janitor() {
  local phase="$1"
  local report_file="$2"
  local age_sec="$3"
  shift 3

  printf 'run_shm_janitor %s %s %s\n' "${phase}" "${report_file}" "${age_sec}" >> "${CALL_SEQUENCE_FILE}"
  return "${TEST_RUN_SHM_JANITOR_RC}"
}

python3() {
  printf 'python3' >> "${CALL_SEQUENCE_FILE}"
  local arg
  for arg in "$@"; do
    printf ' %s' "${arg}" >> "${CALL_SEQUENCE_FILE}"
  done
  printf '\n' >> "${CALL_SEQUENCE_FILE}"
  return "${TEST_PYTHON3_RC}"
}

line_number_for() {
  local needle="$1"
  command python3 - <<'PY' "${CALL_SEQUENCE_FILE}" "${needle}"
import pathlib
import sys

path = pathlib.Path(sys.argv[1])
needle = sys.argv[2]
for idx, line in enumerate(path.read_text(encoding='utf-8').splitlines(), start=1):
    if needle in line:
        print(idx)
        break
else:
    raise SystemExit(1)
PY
}

trap 'rm -rf "${TEST_TMPDIR}" "${ENSURE_OUTPUT_ROOT_CALLS_FILE}"' EXIT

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

reset_execute_profile_state
if ! execute_profile '<SHM' 'lt_shm_read30_write70' '123' '30'; then
  echo '[W5KE7-Test] execute_profile should succeed when post-profile janitor and backend cleanup both succeed.' >&2
  exit 1
fi
if ! run_profile_line="$(line_number_for 'run_profile <SHM lt_shm_read30_write70 123 30')"; then
  echo '[W5KE7-Test] expected execute_profile to call run_profile on the success path.' >&2
  exit 1
fi
if ! run_shm_janitor_line="$(line_number_for 'run_shm_janitor post_profile_fresh:<SHM+read30_write70')"; then
  echo '[W5KE7-Test] expected execute_profile to call post-profile SHM janitor on the success path.' >&2
  exit 1
fi
if ! backend_cleanup_line="$(line_number_for 'python3 ')"; then
  echo '[W5KE7-Test] expected execute_profile to call post-profile backend cleanup on the success path.' >&2
  exit 1
fi
if (( run_shm_janitor_line <= run_profile_line )); then
  echo '[W5KE7-Test] post-profile SHM janitor must run after the profile body.' >&2
  exit 1
fi
if (( backend_cleanup_line <= run_shm_janitor_line )); then
  echo '[W5KE7-Test] post-profile backend cleanup must run after the post-profile SHM janitor.' >&2
  exit 1
fi

reset_execute_profile_state
TEST_PYTHON3_RC=9
if execute_profile '<SHM' 'lt_shm_read50_write50' '456' '50' 2>"${TEST_TMPDIR}/expected-cleanup-failure.stderr"; then
  echo '[W5KE7-Test] execute_profile must stop when post-profile backend cleanup fails.' >&2
  exit 1
fi
if (( OVERALL_RC != 1 )); then
  echo '[W5KE7-Test] backend cleanup failure must set OVERALL_RC=1.' >&2
  exit 1
fi

reset_execute_profile_state
LAST_RUN_DIR="${TEST_TMPDIR}/runs/helper-profile"
mkdir -p "${LAST_RUN_DIR}"
LT2_BACKEND_KIND='generic_s3'
if ! run_post_profile_backend_cleanup 'matrix-run_helper-profile'; then
  echo '[W5KE7-Test] post-profile backend cleanup helper should succeed when cleanup_backend_s3.py succeeds.' >&2
  exit 1
fi
expected_cleanup_output_dir="${LAST_RUN_DIR}/backend_cleanup_post_profile"
if ! grep -Fq -- "${ROOT_DIR}/tests/scripts/cleanup_backend_s3.py --output-dir ${expected_cleanup_output_dir} --run-id matrix-run_helper-profile_backend_cleanup_post_profile --required-free-gib 0 --backend-kind generic_s3" "${CALL_SEQUENCE_FILE}"; then
  echo '[W5KE7-Test] post-profile backend cleanup helper must use the profile-local output dir, stable run-id, best-effort free-space floor, and resolved backend kind.' >&2
  exit 1
fi

reset_execute_profile_state
LAST_RUN_DIR="${TEST_TMPDIR}/runs/helper-profile-localstack"
mkdir -p "${LAST_RUN_DIR}"
unset LT2_BACKEND_KIND
LOCALSTACK_VOLUME_DIR="${TEST_TMPDIR}/localstack-volume"
if ! run_post_profile_backend_cleanup 'matrix-run_helper-profile-localstack'; then
  echo '[W5KE7-Test] post-profile backend cleanup helper should infer localstack_s3 from runtime-root hints.' >&2
  exit 1
fi
expected_cleanup_output_dir="${LAST_RUN_DIR}/backend_cleanup_post_profile"
if ! grep -Fq -- "${ROOT_DIR}/tests/scripts/cleanup_backend_s3.py --output-dir ${expected_cleanup_output_dir} --run-id matrix-run_helper-profile-localstack_backend_cleanup_post_profile --required-free-gib 0 --backend-kind localstack_s3" "${CALL_SEQUENCE_FILE}"; then
  echo '[W5KE7-Test] post-profile backend cleanup helper must infer localstack_s3 when LOCALSTACK_VOLUME_DIR is set.' >&2
  exit 1
fi
unset LOCALSTACK_VOLUME_DIR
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
