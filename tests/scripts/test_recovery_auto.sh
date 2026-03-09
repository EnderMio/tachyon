#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "${ROOT_DIR}"

if [[ ! -f "tachyon.env" ]]; then
  echo "[Recovery-Auto] ERROR: tachyon.env not found at project root." >&2
  exit 1
fi

# shellcheck disable=SC1091
source tachyon.env

WORKER_BIN="./build/src/tachyon_worker"
RECOVER_BIN="./build/src/tachyon_recover"
SHIM_LIB="./build/src/libtachyon_shim.so"
DD_PID=""
WORKER_PID=""
RUN_TS="$(date +%Y%m%d_%H%M%S)"
RUN_ID="${RECOVERY_AUTO_RUN_ID:-${RUN_TS}_$$_${RANDOM}}"
TARGET_FILE="${RECOVERY_AUTO_TARGET_FILE:-/tachyon/recovery_auto_${RUN_ID}.dat}"
RECOVERY_AUTO_CLEANUP_S3="${RECOVERY_AUTO_CLEANUP_S3:-0}"
RECOVERY_AUTO_LOCAL_ARTIFACT_CLEANUP="${RECOVERY_AUTO_LOCAL_ARTIFACT_CLEANUP:-1}"
RECOVERY_AUTO_KEEP_LOCAL_ARTIFACTS="${RECOVERY_AUTO_KEEP_LOCAL_ARTIFACTS:-0}"
LOG_DIR="/tmp/tachyon_recovery_auto/${RUN_ID}"
mkdir -p "${LOG_DIR}"
WORKER_LOG="${LOG_DIR}/tachyon_recovery_auto_worker.log"
DD_LOG="${LOG_DIR}/tachyon_recovery_auto_dd.log"
EXPECTED_SOURCE_FILE="${LOG_DIR}/tachyon_recovery_auto_expected.bin"
RECOVERED_OBJECT_FILE="${LOG_DIR}/tachyon_recovery_auto_recovered.bin"
TACHYON_SHM_NAME="tachyon_shm_pool_${RUN_ID}"
export TACHYON_SHM_NAME
SHM_OBJECT_NAME="${TACHYON_SHM_NAME#/}"
SHM_OBJECT_PATH="/dev/shm/${SHM_OBJECT_NAME}"

echo "__RUN_ID=${RUN_ID}"
echo "__LOG_DIR=${LOG_DIR}"
echo "__SHM_NAME=${TACHYON_SHM_NAME}"
echo "__TARGET_FILE=${TARGET_FILE}"
echo "__CLEANUP_S3=${RECOVERY_AUTO_CLEANUP_S3}"
echo "__LOCAL_ARTIFACT_CLEANUP_DEFAULT_ON=1"

require_env() {
  local name="$1"
  if [[ -z "${!name:-}" ]]; then
    echo "[Recovery-Auto] ERROR: required env var '${name}' is unset. Did you source tachyon.env?" >&2
    exit 1
  fi
}

cleanup() {
  local local_artifact_cleanup_executed=0
  local local_artifact_keep_reason="NONE"
  if [[ -n "${DD_PID}" ]]; then
    kill -9 "${DD_PID}" >/dev/null 2>&1 || true
    wait "${DD_PID}" 2>/dev/null || true
  fi
  if [[ -n "${WORKER_PID}" ]]; then
    kill -9 "${WORKER_PID}" >/dev/null 2>&1 || true
    wait "${WORKER_PID}" 2>/dev/null || true
  fi
  rm -f "${SHM_OBJECT_PATH}" >/dev/null 2>&1 || true

  if [[ "${RECOVERY_AUTO_KEEP_LOCAL_ARTIFACTS}" == "1" ]]; then
    local_artifact_keep_reason="RECOVERY_AUTO_KEEP_LOCAL_ARTIFACTS=1"
  elif [[ "${RECOVERY_AUTO_LOCAL_ARTIFACT_CLEANUP}" != "1" ]]; then
    local_artifact_keep_reason="RECOVERY_AUTO_LOCAL_ARTIFACT_CLEANUP=0"
  else
    rm -f "${EXPECTED_SOURCE_FILE}" "${RECOVERED_OBJECT_FILE}" >/dev/null 2>&1 || true
    local_artifact_cleanup_executed=1
  fi

  echo "__LOCAL_ARTIFACT_CLEANUP_EXECUTED=${local_artifact_cleanup_executed}"
  echo "__LOCAL_ARTIFACT_CLEANUP_KEEP_REASON=${local_artifact_keep_reason}"
}
trap cleanup EXIT

require_bin() {
  local path="$1"
  if [[ ! -x "${path}" ]]; then
    echo "[Recovery-Auto] Missing executable: ${path}" >&2
    exit 1
  fi
}

stats_snapshot() {
  "${RECOVER_BIN}" stats 2>&1 || true
}

strip_ansi() {
  awk '{ gsub(/\033\[[0-9;]*[[:alpha:]]/, ""); sub(/\r$/, ""); print }'
}

extract_system_state() {
  strip_ansi | sed -n 's/.*System State:[[:space:]]*\([A-Z_][A-Z_]*\).*/\1/p' | tail -n1
}

extract_pool_used() {
  strip_ansi | sed -n 's/.*Pool Usage:[[:space:]]*\([0-9][0-9]*\)\/.*/\1/p' | tail -n1
}

extract_dirty_orphans() {
  strip_ansi | sed -n 's/.*Dirty Orphan Files:[[:space:]]*\([0-9][0-9]*\).*/\1/p' | tail -n1
}

wait_for_ready() {
  local timeout_s=10
  local start_ts now elapsed stats state
  start_ts="$(date +%s)"
  while true; do
    if ! kill -0 "${WORKER_PID}" >/dev/null 2>&1; then
      echo "[Recovery-Auto] ERROR: worker exited before reaching READY." >&2
      tail -n 120 "${WORKER_LOG}" >&2 || true
      return 1
    fi
    if grep -q "Invalid Magic Number" "${WORKER_LOG}" 2>/dev/null; then
      echo "[Recovery-Auto] ERROR: worker reported invalid magic during startup." >&2
      tail -n 120 "${WORKER_LOG}" >&2 || true
      return 1
    fi
    if [[ ! -e "${SHM_OBJECT_PATH}" ]]; then
      sleep 0.1
      continue
    fi
    stats="$(stats_snapshot)"
    if printf '%s\n' "${stats}" | grep -q "Invalid Shared Memory Magic"; then
      sleep 0.1
      continue
    fi
    state="$(printf '%s\n' "${stats}" | extract_system_state)"
    if [[ "${state}" == "READY" ]]; then
      echo "[Recovery-Auto] READY detected."
      return 0
    fi
    now="$(date +%s)"
    elapsed=$((now - start_ts))
    if (( elapsed >= timeout_s )); then
      echo "[Recovery-Auto] ERROR: READY not reached within ${timeout_s}s." >&2
      echo "[Recovery-Auto] Last stats:" >&2
      printf '%s\n' "${stats}" >&2
      return 1
    fi
    sleep 0.2
  done
}

wait_for_pool_usage_gt_zero() {
  local timeout_s=20
  local start_ts now elapsed stats used
  start_ts="$(date +%s)"
  while true; do
    stats="$(stats_snapshot)"
    used="$(printf '%s\n' "${stats}" | extract_pool_used)"
    used="${used:-0}"
    if [[ "${used}" =~ ^[0-9]+$ ]] && (( used > 0 )); then
      echo "[Recovery-Auto] Detected SHM data usage: used_pages=${used}"
      return 0
    fi
    now="$(date +%s)"
    elapsed=$((now - start_ts))
    if (( elapsed >= timeout_s )); then
      echo "[Recovery-Auto] ERROR: pool usage did not exceed 0 within ${timeout_s}s." >&2
      echo "[Recovery-Auto] Last stats:" >&2
      printf '%s\n' "${stats}" >&2
      return 1
    fi
    sleep 0.2
  done
}

wait_for_pid_exit_with_timeout() {
  local pid="$1"
  local timeout_s="$2"
  local start_ts now elapsed
  start_ts="$(date +%s)"
  while kill -0 "${pid}" >/dev/null 2>&1; do
    now="$(date +%s)"
    elapsed=$((now - start_ts))
    if (( elapsed >= timeout_s )); then
      return 1
    fi
    sleep 0.1
  done
  wait "${pid}" 2>/dev/null || true
  return 0
}

sha256_file() {
  local path="$1"
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum "${path}" | awk '{print $1}'
    return 0
  fi
  if command -v shasum >/dev/null 2>&1; then
    shasum -a 256 "${path}" | awk '{print $1}'
    return 0
  fi
  echo "[Recovery-Auto] ERROR: neither sha256sum nor shasum is available for content hash verification." >&2
  return 1
}

verify_s3_object_exists() {
  local bucket object_key endpoint
  bucket="${S3_BUCKET:-tachyon-data}"
  object_key="${TARGET_FILE#/}"
  endpoint="${S3_ENDPOINT:-http://127.0.0.1:9000}"
  if [[ "${endpoint}" != http://* && "${endpoint}" != https://* ]]; then
    endpoint="http://${endpoint}"
  fi

  if command -v aws >/dev/null 2>&1; then
    AWS_ACCESS_KEY_ID="${S3_ACCESS_KEY}" \
    AWS_SECRET_ACCESS_KEY="${S3_SECRET_KEY}" \
    AWS_DEFAULT_REGION="${S3_REGION:-us-east-1}" \
      aws --endpoint-url "${endpoint}" s3api head-object \
        --bucket "${bucket}" \
        --key "${object_key}" >/dev/null
    echo "[Recovery-Auto] Verified S3 object via awscli: s3://${bucket}/${object_key}"
    return 0
  fi

  if command -v curl >/dev/null 2>&1; then
    curl -fsS -I "${endpoint}/${bucket}/${object_key}" >/dev/null
    echo "[Recovery-Auto] Verified S3 object via curl HEAD: ${endpoint}/${bucket}/${object_key}"
    return 0
  fi

  echo "[Recovery-Auto] ERROR: neither awscli nor curl is available for S3 object verification." >&2
  return 1
}

delete_s3_object() {
  local bucket object_key endpoint
  bucket="${S3_BUCKET:-tachyon-data}"
  object_key="${TARGET_FILE#/}"
  endpoint="${S3_ENDPOINT:-http://127.0.0.1:9000}"
  if [[ "${endpoint}" != http://* && "${endpoint}" != https://* ]]; then
    endpoint="http://${endpoint}"
  fi

  if ! command -v aws >/dev/null 2>&1; then
    echo "[Recovery-Auto] ERROR: RECOVERY_AUTO_CLEANUP_S3=1 requires awscli for authenticated delete-object." >&2
    return 1
  fi

  AWS_ACCESS_KEY_ID="${S3_ACCESS_KEY}" \
  AWS_SECRET_ACCESS_KEY="${S3_SECRET_KEY}" \
  AWS_DEFAULT_REGION="${S3_REGION:-us-east-1}" \
    aws --endpoint-url "${endpoint}" s3api delete-object \
      --bucket "${bucket}" \
      --key "${object_key}" >/dev/null

  echo "[Recovery-Auto] Deleted S3 object via awscli: s3://${bucket}/${object_key}"
}

fetch_s3_content_length() {
  local bucket object_key endpoint content_length
  bucket="${S3_BUCKET:-tachyon-data}"
  object_key="${TARGET_FILE#/}"
  endpoint="${S3_ENDPOINT:-http://127.0.0.1:9000}"
  if [[ "${endpoint}" != http://* && "${endpoint}" != https://* ]]; then
    endpoint="http://${endpoint}"
  fi

  if command -v aws >/dev/null 2>&1; then
    content_length="$(AWS_ACCESS_KEY_ID="${S3_ACCESS_KEY}" \
      AWS_SECRET_ACCESS_KEY="${S3_SECRET_KEY}" \
      AWS_DEFAULT_REGION="${S3_REGION:-us-east-1}" \
      aws --endpoint-url "${endpoint}" s3api head-object \
        --bucket "${bucket}" \
        --key "${object_key}" \
        --query ContentLength \
        --output text 2>/dev/null || true)"
  elif command -v curl >/dev/null 2>&1; then
    content_length="$(curl -fsS -I "${endpoint}/${bucket}/${object_key}" 2>/dev/null \
      | tr -d '\r' \
      | awk -F': *' 'tolower($1)=="content-length" {print $2}' \
      | tail -n1)"
  else
    echo "[Recovery-Auto] ERROR: neither awscli nor curl is available for content-length verification." >&2
    return 1
  fi

  if [[ ! "${content_length}" =~ ^[0-9]+$ ]]; then
    echo "[Recovery-Auto] ERROR: invalid content-length from object store: '${content_length}'." >&2
    return 1
  fi
  printf '%s\n' "${content_length}"
}

download_s3_object() {
  local dest_path="$1"
  local bucket object_key endpoint
  bucket="${S3_BUCKET:-tachyon-data}"
  object_key="${TARGET_FILE#/}"
  endpoint="${S3_ENDPOINT:-http://127.0.0.1:9000}"
  if [[ "${endpoint}" != http://* && "${endpoint}" != https://* ]]; then
    endpoint="http://${endpoint}"
  fi

  if command -v aws >/dev/null 2>&1; then
    AWS_ACCESS_KEY_ID="${S3_ACCESS_KEY}" \
    AWS_SECRET_ACCESS_KEY="${S3_SECRET_KEY}" \
    AWS_DEFAULT_REGION="${S3_REGION:-us-east-1}" \
      aws --endpoint-url "${endpoint}" s3 cp \
        "s3://${bucket}/${object_key}" \
        "${dest_path}" >/dev/null
    return 0
  fi

  if command -v curl >/dev/null 2>&1; then
    curl -fsS "${endpoint}/${bucket}/${object_key}" -o "${dest_path}"
    return 0
  fi

  echo "[Recovery-Auto] ERROR: neither awscli nor curl is available for object download." >&2
  return 1
}

verify_recovered_content_matches_expected() {
  local expected_path="$1"
  local recovered_path="$2"
  local expected_len recovered_len expected_hash recovered_hash
  if [[ ! -f "${expected_path}" ]]; then
    echo "__CONTENT_LENGTH_MATCH=0"
    echo "__CONTENT_HASH_MATCH=0"
    echo "__CONTENT_ASSERT_OK=0"
    echo "[Recovery-Auto] ERROR: expected source file missing: ${expected_path}" >&2
    return 1
  fi

  expected_len="$(wc -c < "${expected_path}" | tr -d '[:space:]')"
  recovered_len="$(fetch_s3_content_length)"
  echo "__CONTENT_LENGTH_EXPECTED=${expected_len}"
  echo "__CONTENT_LENGTH_RECOVERED=${recovered_len}"
  if [[ "${expected_len}" != "${recovered_len}" ]]; then
    echo "__CONTENT_LENGTH_MATCH=0"
    echo "__CONTENT_HASH_MATCH=0"
    echo "__CONTENT_ASSERT_OK=0"
    echo "[Recovery-Auto] ERROR: recovered object length mismatch (expected=${expected_len}, recovered=${recovered_len})." >&2
    return 1
  fi
  echo "__CONTENT_LENGTH_MATCH=1"

  rm -f "${recovered_path}" || true
  download_s3_object "${recovered_path}"
  expected_hash="$(sha256_file "${expected_path}")"
  recovered_hash="$(sha256_file "${recovered_path}")"
  echo "__CONTENT_HASH_EXPECTED=${expected_hash}"
  echo "__CONTENT_HASH_RECOVERED=${recovered_hash}"
  if [[ "${expected_hash}" != "${recovered_hash}" ]]; then
    echo "__CONTENT_HASH_MATCH=0"
    echo "__CONTENT_ASSERT_OK=0"
    echo "[Recovery-Auto] ERROR: recovered object hash mismatch." >&2
    return 1
  fi

  echo "__CONTENT_HASH_MATCH=1"
  echo "__CONTENT_ASSERT_OK=1"
  echo "__CONTENT_ASSERTION_PASSED=1"
  echo "[Recovery-Auto] 内容一致性校验通过"
}

require_env S3_ENDPOINT
require_env S3_ACCESS_KEY
require_env S3_SECRET_KEY

require_bin "${WORKER_BIN}"
require_bin "${RECOVER_BIN}"
require_bin "${SHIM_LIB}"

SHM_PRECHECK_PROBE="/dev/shm/tachyon_recovery_auto_probe_${RUN_ID}_$$"
if ! ( : > "${SHM_PRECHECK_PROBE}" ) 2>/dev/null; then
  echo "__SKIP_EXTERNAL=1"
  echo "__SKIP_STEP=shm_preflight_rw"
  exit 77
fi
rm -f "${SHM_PRECHECK_PROBE}" >/dev/null 2>&1 || true

echo "[Recovery-Auto] Step 1: reset SHM..."
rm -f "${SHM_OBJECT_PATH}" || true

echo "[Recovery-Auto] Step 2: launch worker..."
"${WORKER_BIN}" >"${WORKER_LOG}" 2>&1 &
WORKER_PID="$!"

echo "[Recovery-Auto] Step 3: wait for READY..."
wait_for_ready

echo "[Recovery-Auto] Step 4: start active write (dd)..."
rm -f "${DD_LOG}" || true
LD_PRELOAD="${SHIM_LIB}" dd if=/dev/zero of="${TARGET_FILE}" bs=1M count=500 >"${DD_LOG}" 2>&1 &
DD_PID="$!"

echo "[Recovery-Auto] Step 5: wait for SHM usage then kill worker..."
wait_for_pool_usage_gt_zero
kill -9 "${WORKER_PID}" >/dev/null 2>&1 || true
wait "${WORKER_PID}" 2>/dev/null || true
WORKER_PID=""
sleep 0.5

dd_barrier_applied=0
dd_alive_before_recover=0
dd_barrier_timeout_s="${RECOVERY_AUTO_DD_BARRIER_TIMEOUT_S:-10}"
if [[ -n "${DD_PID}" ]]; then
  kill -TERM "${DD_PID}" >/dev/null 2>&1 || true
  if wait_for_pid_exit_with_timeout "${DD_PID}" "${dd_barrier_timeout_s}"; then
    dd_barrier_applied=1
    DD_PID=""
  else
    dd_alive_before_recover=1
  fi
else
  dd_barrier_applied=1
fi
echo "__DD_BARRIER_APPLIED=${dd_barrier_applied}"
echo "__DD_ALIVE_BEFORE_RECOVER=${dd_alive_before_recover}"
if (( dd_alive_before_recover == 1 )); then
  echo "[Recovery-Auto] ERROR: dd barrier timeout; dd still alive after TERM+wait (timeout=${dd_barrier_timeout_s}s, pid=${DD_PID})." >&2
  ps -o pid=,ppid=,stat=,etime=,cmd= -p "${DD_PID}" >&2 || true
  exit 1
fi

echo "[Recovery-Auto] Step 6: verify dirty orphan, recover, and verify S3..."
stats_after_kill="$(stats_snapshot)"
dirty_orphans="$(printf '%s\n' "${stats_after_kill}" | extract_dirty_orphans)"
dirty_orphans="${dirty_orphans:-0}"
if ! [[ "${dirty_orphans}" =~ ^[0-9]+$ ]] || (( dirty_orphans != 1 )); then
  echo "[Recovery-Auto] ERROR: expected Dirty Orphan Files: 1, got '${dirty_orphans}'." >&2
  printf '%s\n' "${stats_after_kill}" >&2
  exit 1
fi
echo "[Recovery-Auto] Dirty orphan files detected: ${dirty_orphans}"

recover_output="$("${RECOVER_BIN}" recover-orphans 2>&1)"
printf '%s\n' "${recover_output}"
expected_source_len="$(printf '%s\n' "${recover_output}" | sed -n 's/.*expected_size=\([0-9][0-9]*\).*/\1/p' | tail -n1)"
if [[ ! "${expected_source_len}" =~ ^[0-9]+$ ]] || (( expected_source_len <= 0 )); then
  expected_source_len="$(printf '%s\n' "${recover_output}" | sed -n 's/.*Recovered orphan file: .* (\([0-9][0-9]*\) bytes).*/\1/p' | tail -n1)"
fi
if [[ ! "${expected_source_len}" =~ ^[0-9]+$ ]] || (( expected_source_len <= 0 )); then
  echo "[Recovery-Auto] ERROR: unable to derive expected source length from recover-orphans output." >&2
  exit 1
fi
head -c "${expected_source_len}" /dev/zero > "${EXPECTED_SOURCE_FILE}"
expected_source_len_actual="$(wc -c < "${EXPECTED_SOURCE_FILE}" | tr -d '[:space:]')"
if [[ "${expected_source_len_actual}" != "${expected_source_len}" ]]; then
  echo "[Recovery-Auto] ERROR: expected source file length mismatch (expected=${expected_source_len}, actual=${expected_source_len_actual})." >&2
  exit 1
fi
echo "__EXPECTED_SOURCE_LENGTH=${expected_source_len_actual}"
verify_s3_object_exists
verify_recovered_content_matches_expected "${EXPECTED_SOURCE_FILE}" "${RECOVERED_OBJECT_FILE}"
if [[ "${RECOVERY_AUTO_CLEANUP_S3}" == "1" ]]; then
  delete_s3_object
fi

echo "__CROSS_SESSION_RW_BOUNDARY_OK=1"
echo "__RECOVERY_AUTO_MARKER_OK=1"
echo "[Recovery-Auto] PASS"
