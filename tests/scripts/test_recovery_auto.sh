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
WORKER_LOG="/tmp/tachyon_recovery_auto_worker.log"
DD_LOG="/tmp/tachyon_recovery_auto_dd.log"
TARGET_FILE="/tachyon/recovery_auto.dat"
DD_PID=""
WORKER_PID=""

require_env() {
  local name="$1"
  if [[ -z "${!name:-}" ]]; then
    echo "[Recovery-Auto] ERROR: required env var '${name}' is unset. Did you source tachyon.env?" >&2
    exit 1
  fi
}

cleanup() {
  if [[ -n "${DD_PID}" ]]; then
    kill -9 "${DD_PID}" >/dev/null 2>&1 || true
  fi
  pkill -9 tachyon_worker >/dev/null 2>&1 || true
  if [[ -n "${WORKER_PID}" ]]; then
    wait "${WORKER_PID}" 2>/dev/null || true
  fi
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
    if [[ ! -e /dev/shm/tachyon_shm_pool ]]; then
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

require_env S3_ENDPOINT
require_env S3_ACCESS_KEY
require_env S3_SECRET_KEY

require_bin "${WORKER_BIN}"
require_bin "${RECOVER_BIN}"
require_bin "${SHIM_LIB}"

echo "[Recovery-Auto] Step 1: reset SHM and worker..."
rm -f /dev/shm/tachyon_shm_pool || true
pkill -9 tachyon_worker >/dev/null 2>&1 || true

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
pkill -9 tachyon_worker >/dev/null 2>&1 || true
sleep 0.5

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

"${RECOVER_BIN}" recover-orphans
verify_s3_object_exists

echo "[Recovery-Auto] PASS"
