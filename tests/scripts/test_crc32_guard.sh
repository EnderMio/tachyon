#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "${ROOT_DIR}"

if [[ ! -f "tachyon.env" ]]; then
  echo "[CRC32-Guard] ERROR: tachyon.env not found at project root." >&2
  exit 1
fi

# shellcheck disable=SC1091
source tachyon.env

WORKER_BIN="./build/src/tachyon_worker"
RECOVER_BIN="./build/src/tachyon_recover"
SHIM_LIB="./build/src/libtachyon_shim.so"
DEMO_WRITE_BIN="./build/tests/demo_write_simple"
CRC_TAMPER_BIN="./build/src/tachyon_crc_tamper"

RUN_TS="$(date +%Y%m%d_%H%M%S)"
RUN_ID="${CRC32_GUARD_RUN_ID:-${RUN_TS}_$$_${RANDOM}}"
TACHYON_SHM_NAME="tachyon_shm_pool_crc_${RUN_ID}"
export TACHYON_SHM_NAME
SHM_OBJECT_NAME="${TACHYON_SHM_NAME#/}"
SHM_OBJECT_PATH="/dev/shm/${SHM_OBJECT_NAME}"

publish_h6b2_pool_timeseries_shm_name() {
  local sidecar_path="${H6B2_POOL_TIMESERIES_SHM_NAME_FILE:-}"
  if [[ -z "${sidecar_path}" ]]; then
    return 0
  fi
  cat > "${sidecar_path}.tmp" <<EOF_H6B2_POOL_SHM
TACHYON_SHM_NAME=${TACHYON_SHM_NAME}
EOF_H6B2_POOL_SHM
  mv "${sidecar_path}.tmp" "${sidecar_path}"
}

publish_h6b2_pool_timeseries_shm_name

TARGET_OK_FILE="/tachyon/crc_ok_${RUN_ID}.dat"
TARGET_BAD_FILE="/tachyon/crc_bad_${RUN_ID}.dat"
PAYLOAD_OK="crc-ok-${RUN_ID}"
PAYLOAD_BAD="crc-bad-${RUN_ID}"

LOG_DIR="/tmp/tachyon_crc32_guard/${RUN_ID}"
mkdir -p "${LOG_DIR}"
WORKER_LOG="${LOG_DIR}/worker.log"
RECOVER_LOG="${LOG_DIR}/recover.log"
BAD_WRITE_LOG="${LOG_DIR}/bad_writer.log"

WORKER_PID=""
BAD_WRITER_PID=""

cleanup() {
  if [[ -n "${BAD_WRITER_PID}" ]]; then
    kill -9 "${BAD_WRITER_PID}" >/dev/null 2>&1 || true
    wait "${BAD_WRITER_PID}" 2>/dev/null || true
  fi
  if [[ -n "${WORKER_PID}" ]]; then
    kill -9 "${WORKER_PID}" >/dev/null 2>&1 || true
    wait "${WORKER_PID}" 2>/dev/null || true
  fi
  rm -f "${SHM_OBJECT_PATH}" >/dev/null 2>&1 || true
}
trap cleanup EXIT

require_bin() {
  local path="$1"
  if [[ ! -x "${path}" ]]; then
    echo "[CRC32-Guard] ERROR: missing executable ${path}" >&2
    exit 1
  fi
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

wait_for_ready() {
  local timeout_s=12
  local start_ts now elapsed stats state
  start_ts="$(date +%s)"
  while true; do
    if ! kill -0 "${WORKER_PID}" >/dev/null 2>&1; then
      echo "[CRC32-Guard] ERROR: worker exited before READY." >&2
      tail -n 120 "${WORKER_LOG}" >&2 || true
      return 1
    fi
    if [[ ! -e "${SHM_OBJECT_PATH}" ]]; then
      sleep 0.1
      continue
    fi
    stats="$("${RECOVER_BIN}" stats 2>&1 || true)"
    if printf '%s\n' "${stats}" | grep -q "Invalid Shared Memory Magic"; then
      sleep 0.1
      continue
    fi
    state="$(printf '%s\n' "${stats}" | extract_system_state)"
    if [[ "${state}" == "READY" ]]; then
      return 0
    fi
    now="$(date +%s)"
    elapsed=$((now - start_ts))
    if (( elapsed >= timeout_s )); then
      echo "[CRC32-Guard] ERROR: READY not reached within ${timeout_s}s." >&2
      printf '%s\n' "${stats}" >&2
      return 1
    fi
    sleep 0.2
  done
}

wait_for_worker_crc_ok() {
  local timeout_s=10
  local start_ts now elapsed
  start_ts="$(date +%s)"
  while true; do
    if grep -q "\[Upload\]\[FILE_CLOSE\]\[CRC32\] verified for" "${WORKER_LOG}" 2>/dev/null; then
      return 0
    fi
    if ! kill -0 "${WORKER_PID}" >/dev/null 2>&1; then
      echo "[CRC32-Guard] ERROR: worker exited before CRC32 verification log." >&2
      tail -n 160 "${WORKER_LOG}" >&2 || true
      return 1
    fi
    now="$(date +%s)"
    elapsed=$((now - start_ts))
    if (( elapsed >= timeout_s )); then
      echo "[CRC32-Guard] ERROR: CRC32 verification marker not found in worker log." >&2
      tail -n 160 "${WORKER_LOG}" >&2 || true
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
    stats="$("${RECOVER_BIN}" stats 2>&1 || true)"
    used="$(printf '%s\n' "${stats}" | extract_pool_used)"
    used="${used:-0}"
    if [[ "${used}" =~ ^[0-9]+$ ]] && (( used > 0 )); then
      return 0
    fi
    now="$(date +%s)"
    elapsed=$((now - start_ts))
    if (( elapsed >= timeout_s )); then
      echo "[CRC32-Guard] ERROR: pool usage did not exceed 0 within ${timeout_s}s." >&2
      printf '%s\n' "${stats}" >&2
      return 1
    fi
    sleep 0.2
  done
}

require_bin "${WORKER_BIN}"
require_bin "${RECOVER_BIN}"
require_bin "${SHIM_LIB}"
require_bin "${DEMO_WRITE_BIN}"
require_bin "${CRC_TAMPER_BIN}"

echo "[CRC32-Guard] Step 1: reset SHM."
rm -f "${SHM_OBJECT_PATH}" >/dev/null 2>&1 || true

echo "[CRC32-Guard] Step 2: start worker."
"${WORKER_BIN}" >"${WORKER_LOG}" 2>&1 &
WORKER_PID="$!"

echo "[CRC32-Guard] Step 3: wait worker READY."
wait_for_ready

echo "[CRC32-Guard] Step 4: normal write path (Worker pre-upload CRC32)."
LD_PRELOAD="${SHIM_LIB}" "${DEMO_WRITE_BIN}" "${TARGET_OK_FILE}" "${PAYLOAD_OK}"
wait_for_worker_crc_ok
echo "__CRC_OK"

echo "[CRC32-Guard] Step 5: stop worker, create dirty orphan."
rm -f "${BAD_WRITE_LOG}" >/dev/null 2>&1 || true
LD_PRELOAD="${SHIM_LIB}" dd if=/dev/zero of="${TARGET_BAD_FILE}" bs=1M count=1024 status=none >"${BAD_WRITE_LOG}" 2>&1 &
BAD_WRITER_PID="$!"
wait_for_pool_usage_gt_zero
kill -9 "${WORKER_PID}" >/dev/null 2>&1 || true
wait "${WORKER_PID}" 2>/dev/null || true
WORKER_PID=""
kill -9 "${BAD_WRITER_PID}" >/dev/null 2>&1 || true
wait "${BAD_WRITER_PID}" 2>/dev/null || true
BAD_WRITER_PID=""
sleep 0.3

echo "[CRC32-Guard] Step 6: tamper CRC metadata."
"${CRC_TAMPER_BIN}" flip-meta-crc "${TARGET_BAD_FILE}"

echo "[CRC32-Guard] Step 7: recover-orphans must fail fast on CRC32 mismatch."
set +e
"${RECOVER_BIN}" recover-orphans >"${RECOVER_LOG}" 2>&1
RECOVER_RC=$?
set -e
cat "${RECOVER_LOG}"
echo "__CMD_RC=${RECOVER_RC}"

if [[ "${RECOVER_RC}" -eq 0 ]]; then
  echo "[CRC32-Guard] ERROR: expected recover-orphans failure, got rc=0." >&2
  exit 1
fi
if ! grep -q "\[Recover\]\[RECOVER_ORPHAN_PRECHECK\]\[CRC32\] MISMATCH" "${RECOVER_LOG}"; then
  echo "[CRC32-Guard] ERROR: CRC32 mismatch marker not found in recover output." >&2
  exit 1
fi

echo "__CRC_MISMATCH_DETECTED"
echo "[CRC32-Guard] PASS"
