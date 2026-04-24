#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "${ROOT_DIR}"

if [[ ! -f "tachyon.env" ]]; then
  echo "[read_miss_rollback] ERROR: tachyon.env not found at project root." >&2
  exit 1
fi

# shellcheck disable=SC1091
source tachyon.env

READ_MISS_MODE="${READ_MISS_MODE:-gating}"
case "${READ_MISS_MODE}" in
  gating|diagnostic) ;;
  *)
    echo "[read_miss_rollback] ERROR: READ_MISS_MODE must be 'gating' or 'diagnostic'." >&2
    exit 1
    ;;
esac

RUN_TS="$(date +%Y%m%d_%H%M%S)"
RUN_ID="${READ_MISS_RUN_ID:-${RUN_TS}_$$_${RANDOM}}"
TACHYON_SHM_NAME="tachyon_shm_pool_${RUN_ID}"
export TACHYON_SHM_NAME
SHM_OBJECT_NAME="${TACHYON_SHM_NAME#/}"
SHM_OBJECT_PATH="/dev/shm/${SHM_OBJECT_NAME}"
LOG_ROOT="/tmp/tachyon_read_miss_rollback"
LOG_DIR="${LOG_ROOT}/${RUN_ID}"
mkdir -p "${LOG_DIR}"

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

echo "__RUN_ID=${RUN_ID}"
echo "__LOG_DIR=${LOG_DIR}"
echo "__SHM_NAME=${TACHYON_SHM_NAME}"
publish_h6b2_pool_timeseries_shm_name

require_env() {
  local name="$1"
  if [[ -z "${!name:-}" ]]; then
    echo "[read_miss_rollback] ERROR: required env '${name}' is missing." >&2
    exit 1
  fi
}

require_cmd() {
  local name="$1"
  if ! command -v "${name}" >/dev/null 2>&1; then
    echo "[read_miss_rollback] ERROR: command '${name}' not found." >&2
    exit 1
  fi
}

is_external_text() {
  local text
  text="$(printf "%s\n" "$*")"
  if printf "%s\n" "${text}" | grep -Eiq "(InvalidRange|first_read_expected_fail|cmp_payload|assert|assertion)"; then
    return 1
  fi
  printf "%s\n" "${text}" | grep -Eiq \
    "(Service[[:space:]]+Unavailable|Gateway[[:space:]]+Timeout|(^|[^0-9])(503|504)([^0-9]|$)|EndpointConnectionError|Could not connect|Connection refused|Connection reset|Connection timed out|Temporary failure in name resolution|Name or service not known|No route to host|Network is unreachable|TLS handshake timeout|i/o timeout|getaddrinfo|shm_open failed:[[:space:]]*Permission denied|/dev/shm.*Permission denied|Operation not permitted)"
}

is_external_log() {
  local file="$1"
  [[ -f "${file}" ]] || return 1
  is_external_text "$(cat "${file}")"
}

WORKER_LOG="${LOG_DIR}/tachyon_worker_read_miss.log"
TEMP_DIR="${LOG_DIR}"
: > "${WORKER_LOG}"

MAX_RETRIES="${READ_MISS_MAX_RETRIES:-5}"
AWS_TIMEOUT_SEC="${READ_MISS_AWS_TIMEOUT_SEC:-20}"
SHIM_TIMEOUT_SEC="${READ_MISS_SHIM_TIMEOUT_SEC:-15}"
READY_TIMEOUT_SEC="${READ_MISS_READY_TIMEOUT_SEC:-30}"

KEY="${READ_MISS_KEY:-tachyon/read_miss_retry.dat}"
TARGET_PATH="/${KEY}"
KEY_ID="${KEY//\//_}"
RECOVER_BIN="./build/src/tachyon_recover"
PAYLOAD="${READ_MISS_PAYLOAD:-read_miss_retry_payload}"
LEN="${#PAYLOAD}"
READ_OUT="${LOG_DIR}/read_miss_${KEY_ID}.out"
PAYLOAD_FILE="${LOG_DIR}/read_miss_${KEY_ID}.payload"
EMPTY_PAYLOAD_FILE="${LOG_DIR}/read_miss_${KEY_ID}.empty"

AWS_CONFIG_FILE="$(mktemp /tmp/tachyon_aws_config.XXXXXX)"
WORKER_PID=""

cleanup() {
  if [[ -n "${WORKER_PID}" ]]; then
    kill -9 "${WORKER_PID}" >/dev/null 2>&1 || true
    wait "${WORKER_PID}" 2>/dev/null || true
  fi
  rm -f "${SHM_OBJECT_PATH}" >/dev/null 2>&1 || true
  rm -f "${AWS_CONFIG_FILE}"
}
trap cleanup EXIT

print_worker_tail() {
  echo "__WORKER_LOG_TAIL__"
  tail -n 120 "${WORKER_LOG}" 2>/dev/null || true
}

exit_skip_external() {
  local step="$1"
  local log_file="$2"
  echo "__SKIP_EXTERNAL=1"
  echo "__SKIP_STEP=${step}"
  if [[ -f "${log_file}" ]]; then
    tail -n 60 "${log_file}" >&2 || true
  fi
  print_worker_tail
  exit 77
}

exit_fail() {
  local step="$1"
  local log_file="$2"
  echo "[read_miss_rollback] ERROR: step '${step}' failed." >&2
  if [[ -f "${log_file}" ]]; then
    tail -n 60 "${log_file}" >&2 || true
  fi
  print_worker_tail
  exit 1
}

handle_failed_step() {
  local step="$1"
  local log_file="$2"
  if is_external_log "${log_file}" || is_external_log "${WORKER_LOG}"; then
    exit_skip_external "${step}" "${log_file}"
  fi
  exit_fail "${step}" "${log_file}"
}

retry_command_raw() {
  local timeout_sec="$1"
  local attempts="$2"
  local log_file="$3"
  shift 3

  local rc=0
  local attempt
  : > "${log_file}"
  for attempt in $(seq 1 "${attempts}"); do
    set +e
    timeout "${timeout_sec}" "$@" >>"${log_file}" 2>&1
    rc=$?
    set -e
    if [[ "${rc}" -eq 0 ]]; then
      return 0
    fi
    if [[ "${attempt}" -lt "${attempts}" ]]; then
      sleep $((attempt * 2))
    fi
  done

  return "${rc}"
}

retry_command() {
  local step="$1"
  local timeout_sec="$2"
  local attempts="$3"
  local log_file="$4"
  shift 4

  if retry_command_raw "${timeout_sec}" "${attempts}" "${log_file}" "$@"; then
    return 0
  fi
  handle_failed_step "${step}" "${log_file}"
}

wait_worker_ready() {
  local ready=0
  local _i
  for _i in $(seq 1 "${READY_TIMEOUT_SEC}"); do
    if grep -q "State transitioned to READY" "${WORKER_LOG}" 2>/dev/null; then
      ready=1
      break
    fi
    if [[ -n "${WORKER_PID}" ]] && ! kill -0 "${WORKER_PID}" >/dev/null 2>&1; then
      break
    fi
    sleep 1
  done

  if [[ "${ready}" -ne 1 ]]; then
    if is_external_log "${WORKER_LOG}"; then
      exit_skip_external "worker_ready" "${WORKER_LOG}"
    fi
    echo "__WORKER_READY_TIMEOUT=1"
    exit_fail "worker_ready" "${WORKER_LOG}"
  fi
}

wait_cache_reclaim_barrier() {
  local timeout_sec="${READ_MISS_RECLAIM_TIMEOUT_SEC:-30}"
  local poll_sec="${READ_MISS_RECLAIM_POLL_SEC:-0.2}"
  local list_timeout_sec="${READ_MISS_RECOVER_LIST_TIMEOUT_SEC:-10}"
  local log_file="${TEMP_DIR}/cache_reclaim_barrier.log"
  local force_reclaim_attempted=0
  local start_ts now elapsed
  : > "${log_file}"
  start_ts="$(date +%s)"

  while true; do
    local list_out=""
    local rc=0
    local status_line=""
    local file_id=""

    set +e
    list_out="$(timeout "${list_timeout_sec}" "${RECOVER_BIN}" list 2>&1)"
    rc=$?
    set -e

    echo "__BARRIER_POLL_RC=${rc}" >>"${log_file}"

    if [[ "${rc}" -eq 0 ]]; then
      status_line="$(printf "%s\n" "${list_out}" | grep -F "${TARGET_PATH}" | tail -n 1 || true)"
      if [[ -n "${status_line}" ]]; then
        echo "__BARRIER_STATUS=${status_line}" >>"${log_file}"
      else
        echo "__BARRIER_STATUS=NOT_FOUND" >>"${log_file}"
      fi
      if [[ -n "${status_line}" ]] && printf "%s\n" "${status_line}" | grep -Fq "Foreground Complete, Background Complete"; then
        echo "__CACHE_RECLAIM_BARRIER_OK=1"
        return 0
      fi

      if [[ "${force_reclaim_attempted}" -ne 1 ]] && \
         [[ -n "${status_line}" ]] && \
         printf "%s\n" "${status_line}" | grep -Fq "Foreground Pending Local Durable"; then
        file_id="$(printf "%s\n" "${status_line}" | awk '{print $1}')"
        if [[ "${file_id}" =~ ^[0-9]+$ ]]; then
          local recover_orphans_out=""
          local recover_out=""
          local recover_orphans_rc=0
          local recover_rc=0

          set +e
          recover_orphans_out="$(timeout "${list_timeout_sec}" "${RECOVER_BIN}" recover-orphans 2>&1)"
          recover_orphans_rc=$?
          recover_out="$(timeout "${list_timeout_sec}" "${RECOVER_BIN}" recover "${file_id}" 2>&1)"
          recover_rc=$?
          set -e

          echo "__BARRIER_FORCE_RECLAIM_FILE_ID=${file_id}" >>"${log_file}"
          echo "__BARRIER_FORCE_RECLAIM_ORPHANS_RC=${recover_orphans_rc}" >>"${log_file}"
          printf "%s\n" "${recover_orphans_out}" >>"${log_file}"
          echo "__BARRIER_FORCE_RECLAIM_RECOVER_RC=${recover_rc}" >>"${log_file}"
          printf "%s\n" "${recover_out}" >>"${log_file}"
          echo "__BARRIER_FORCE_RECLAIM_DONE=1" >>"${log_file}"

          if [[ "${recover_orphans_rc}" -ne 0 ]] && is_external_text "${recover_orphans_out}"; then
            exit_skip_external "cache_reclaim_force_recover_orphans" "${log_file}"
          fi
          if [[ "${recover_rc}" -ne 0 ]] && is_external_text "${recover_out}"; then
            exit_skip_external "cache_reclaim_force_recover" "${log_file}"
          fi
          force_reclaim_attempted=1
        fi
      fi
    elif is_external_text "${list_out}"; then
      printf "%s\n" "${list_out}" >>"${log_file}"
      exit_skip_external "cache_reclaim_barrier" "${log_file}"
    else
      printf "%s\n" "${list_out}" >>"${log_file}"
    fi

    now="$(date +%s)"
    elapsed=$((now - start_ts))
    if (( elapsed >= timeout_sec )); then
      echo "__CACHE_RECLAIM_BARRIER_TIMEOUT=1"
      exit_fail "cache_reclaim_barrier" "${log_file}"
    fi
    sleep "${poll_sec}"
  done
}

require_env S3_ENDPOINT
require_env S3_BUCKET
require_env S3_ACCESS_KEY
require_env S3_SECRET_KEY
require_env S3_REGION

require_cmd aws
require_cmd timeout
require_cmd grep
require_cmd cmp
require_cmd awk
require_cmd python3

if [[ ! -x "./run_worker.sh" || ! -x "./run_shim.sh" ]]; then
  echo "[read_miss_rollback] ERROR: run_worker.sh or run_shim.sh missing executable bit." >&2
  exit 1
fi
if [[ ! -x "./build/tests/demo_write_simple" ]]; then
  echo "[read_miss_rollback] ERROR: missing ./build/tests/demo_write_simple. Build first." >&2
  exit 1
fi
if [[ ! -x "${RECOVER_BIN}" ]]; then
  echo "[read_miss_rollback] ERROR: missing ${RECOVER_BIN}. Build first." >&2
  exit 1
fi

SHM_PRECHECK_PROBE="/dev/shm/tachyon_read_miss_probe_${RUN_ID}_$$"
if ! ( : > "${SHM_PRECHECK_PROBE}" ) 2>/dev/null; then
  echo "__SKIP_EXTERNAL=1"
  echo "__SKIP_STEP=shm_preflight_rw"
  exit 77
fi
rm -f "${SHM_PRECHECK_PROBE}" >/dev/null 2>&1 || true

export AWS_ACCESS_KEY_ID="${S3_ACCESS_KEY}"
export AWS_SECRET_ACCESS_KEY="${S3_SECRET_KEY}"
export AWS_DEFAULT_REGION="${S3_REGION:-us-east-1}"
export AWS_RETRY_MODE=standard
export AWS_MAX_ATTEMPTS=3
export AWS_PAGER=""
export AWS_CONFIG_FILE

cat > "${AWS_CONFIG_FILE}" <<EOF
[default]
region = ${AWS_DEFAULT_REGION}
s3 =
  addressing_style = path
  signature_version = s3v4
EOF

rm -f "${SHM_OBJECT_PATH}" "${READ_OUT}" "${PAYLOAD_FILE}" "${EMPTY_PAYLOAD_FILE}"
: > "${WORKER_LOG}"

extract_probe_value() {
  local file="$1"
  local key="$2"
  sed -n "s/^${key}=//p" "${file}" | tail -n 1
}

run_consistency_probe() {
  local target_path="$1"
  local read_len="$2"
  local log_file="$3"
  local rc=0

  : > "${log_file}"
  set +e
  timeout "${SHIM_TIMEOUT_SEC}" ./run_shim.sh python3 - "${target_path}" "${read_len}" >"${log_file}" 2>&1 <<'PY'
import ctypes
import errno
import os
import sys

path = sys.argv[1]
read_len = int(sys.argv[2])
libc = ctypes.CDLL(None, use_errno=True)
libc.access.argtypes = [ctypes.c_char_p, ctypes.c_int]
libc.access.restype = ctypes.c_int
libc.stat.argtypes = [ctypes.c_char_p, ctypes.c_void_p]
libc.stat.restype = ctypes.c_int

def errno_name(code: int) -> str:
    return errno.errorcode.get(code, "OK") if code else "OK"

def emit(prefix: str, rc: int, err: int) -> None:
    print(f"{prefix}_RC={rc}")
    print(f"{prefix}_ERRNO={err}")
    print(f"{prefix}_ERRNO_NAME={errno_name(err)}")

path_bytes = path.encode("utf-8")

ctypes.set_errno(0)
access_rc = libc.access(path_bytes, os.F_OK)
access_errno = ctypes.get_errno() if access_rc != 0 else 0
emit("ACCESS", access_rc, access_errno)

stat_buf = ctypes.create_string_buffer(256)
ctypes.set_errno(0)
stat_rc = libc.stat(path_bytes, ctypes.byref(stat_buf))
stat_errno = ctypes.get_errno() if stat_rc != 0 else 0
stat_size = -1
stat_source = "libc_stat"
if stat_rc == 0:
    # glibc x86_64 and aarch64 both place st_size at offset 48.
    stat_size = int.from_bytes(stat_buf.raw[48:56], byteorder=sys.byteorder, signed=True)
emit("STAT", stat_rc, stat_errno)
print(f"STAT_SIZE={stat_size}")
print(f"STAT_SOURCE={stat_source}")

open_rc = -1
open_errno = 0
fd = -1
try:
    fd = os.open(path, os.O_RDONLY)
    open_rc = fd
except OSError as ex:
    open_errno = ex.errno or 1
finally:
    if fd >= 0:
      os.close(fd)
emit("OPEN", open_rc, open_errno)

read_rc = -1
read_errno = 0
read_bytes = -1
fd = -1
try:
    fd = os.open(path, os.O_RDONLY)
except OSError as ex:
    read_errno = ex.errno or 1
else:
    try:
        data = os.read(fd, read_len)
        read_rc = len(data)
        read_bytes = len(data)
    except OSError as ex:
        read_errno = ex.errno or 1
    finally:
        os.close(fd)
emit("READ", read_rc, read_errno)
print(f"READ_BYTES={read_bytes}")
PY
  rc=$?
  set -e

  if [[ "${rc}" -ne 0 ]]; then
    handle_failed_step "consistency_probe" "${log_file}"
  fi
}

BUCKET_PROBE_LOG="${TEMP_DIR}/aws_bucket_probe.log"
: > "${BUCKET_PROBE_LOG}"
BUCKET_PROBE_OK=0
for attempt in $(seq 1 "${MAX_RETRIES}"); do
  set +e
  timeout "${AWS_TIMEOUT_SEC}" aws --endpoint-url "${S3_ENDPOINT}" s3api list-objects-v2 \
    --bucket "${S3_BUCKET}" --max-items 1 >>"${BUCKET_PROBE_LOG}" 2>&1
  rc=$?
  set -e
  if [[ "${rc}" -eq 0 ]]; then
    BUCKET_PROBE_OK=1
    break
  fi
  if [[ "${attempt}" -lt "${MAX_RETRIES}" ]]; then
    sleep $((attempt * 2))
  fi
done
if [[ "${BUCKET_PROBE_OK}" -ne 1 ]]; then
  if is_external_log "${BUCKET_PROBE_LOG}"; then
    echo "__PRECHECK_WARN=1"
  else
    exit_fail "bucket_probe" "${BUCKET_PROBE_LOG}"
  fi
fi

./run_worker.sh >"${WORKER_LOG}" 2>&1 &
WORKER_PID="$!"
wait_worker_ready

retry_command "write" "${SHIM_TIMEOUT_SEC}" "${MAX_RETRIES}" \
  "${TEMP_DIR}/shim_write.log" \
  ./run_shim.sh ./build/tests/demo_write_simple "${TARGET_PATH}" "${PAYLOAD}"
sleep 1
wait_cache_reclaim_barrier

POS_PROBE_LOG="${TEMP_DIR}/semantic_probe_pos.log"
NEG_PROBE_LOG="${TEMP_DIR}/semantic_probe_neg.log"
NEG_KEY="${KEY}.missing_${RUN_ID}"
NEG_PATH="/${NEG_KEY}"
NEG_DELETE_LOG="${TEMP_DIR}/aws_delete_probe_neg.log"

retry_command "delete_negative_probe_key" "${AWS_TIMEOUT_SEC}" "${MAX_RETRIES}" \
  "${NEG_DELETE_LOG}" \
  aws --endpoint-url "${S3_ENDPOINT}" s3api delete-object --bucket "${S3_BUCKET}" --key "${NEG_KEY}"

run_consistency_probe "${TARGET_PATH}" "${LEN}" "${POS_PROBE_LOG}"
run_consistency_probe "${NEG_PATH}" "${LEN}" "${NEG_PROBE_LOG}"

POS_ACCESS_RC="$(extract_probe_value "${POS_PROBE_LOG}" "ACCESS_RC")"
POS_STAT_RC="$(extract_probe_value "${POS_PROBE_LOG}" "STAT_RC")"
POS_STAT_SIZE="$(extract_probe_value "${POS_PROBE_LOG}" "STAT_SIZE")"
POS_OPEN_RC="$(extract_probe_value "${POS_PROBE_LOG}" "OPEN_RC")"
POS_READ_RC="$(extract_probe_value "${POS_PROBE_LOG}" "READ_RC")"

NEG_ACCESS_RC="$(extract_probe_value "${NEG_PROBE_LOG}" "ACCESS_RC")"
NEG_ACCESS_ERRNO_NAME="$(extract_probe_value "${NEG_PROBE_LOG}" "ACCESS_ERRNO_NAME")"
NEG_STAT_RC="$(extract_probe_value "${NEG_PROBE_LOG}" "STAT_RC")"
NEG_STAT_ERRNO_NAME="$(extract_probe_value "${NEG_PROBE_LOG}" "STAT_ERRNO_NAME")"
NEG_OPEN_RC="$(extract_probe_value "${NEG_PROBE_LOG}" "OPEN_RC")"
NEG_OPEN_ERRNO_NAME="$(extract_probe_value "${NEG_PROBE_LOG}" "OPEN_ERRNO_NAME")"
NEG_READ_RC="$(extract_probe_value "${NEG_PROBE_LOG}" "READ_RC")"
NEG_READ_ERRNO_NAME="$(extract_probe_value "${NEG_PROBE_LOG}" "READ_ERRNO_NAME")"

ACCESS_PAIR_OK=0
STAT_PAIR_OK=0
OPEN_PAIR_OK=0
READ_PAIR_OK=0
READ_NEG_ENOENT_OK=0
PRELOAD_BOUNDARY_OK=0

if [[ "${POS_ACCESS_RC}" == "0" && "${NEG_ACCESS_RC}" == "-1" && "${NEG_ACCESS_ERRNO_NAME}" == "ENOENT" ]]; then
  ACCESS_PAIR_OK=1
fi
if [[ "${POS_STAT_RC}" == "0" && "${POS_STAT_SIZE}" =~ ^[0-9]+$ && "${POS_STAT_SIZE}" -gt 0 && \
      "${NEG_STAT_RC}" == "-1" && "${NEG_STAT_ERRNO_NAME}" == "ENOENT" ]]; then
  STAT_PAIR_OK=1
fi
if [[ "${POS_OPEN_RC}" =~ ^-?[0-9]+$ && "${POS_OPEN_RC}" -ge 0 && \
      "${NEG_OPEN_RC}" == "-1" && "${NEG_OPEN_ERRNO_NAME}" == "ENOENT" ]]; then
  OPEN_PAIR_OK=1
fi
if [[ "${POS_READ_RC}" =~ ^-?[0-9]+$ && "${POS_READ_RC}" -gt 0 && "${NEG_READ_RC}" == "-1" ]]; then
  READ_PAIR_OK=1
fi
if [[ "${NEG_READ_ERRNO_NAME}" == "ENOENT" ]]; then
  READ_NEG_ENOENT_OK=1
fi
if [[ "${ACCESS_PAIR_OK}" -eq 1 && "${STAT_PAIR_OK}" -eq 1 && "${OPEN_PAIR_OK}" -eq 1 && \
      "${READ_PAIR_OK}" -eq 1 && "${READ_NEG_ENOENT_OK}" -eq 1 ]]; then
  PRELOAD_BOUNDARY_OK=1
fi

echo "__ACCESS_POS_RC=${POS_ACCESS_RC}"
echo "__ACCESS_NEG_RC=${NEG_ACCESS_RC}"
echo "__ACCESS_NEG_ERRNO=${NEG_ACCESS_ERRNO_NAME}"
echo "__ACCESS_CONSISTENCY_PAIR_OK=${ACCESS_PAIR_OK}"
echo "__STAT_POS_RC=${POS_STAT_RC}"
echo "__STAT_POS_SIZE=${POS_STAT_SIZE}"
echo "__STAT_NEG_RC=${NEG_STAT_RC}"
echo "__STAT_NEG_ERRNO=${NEG_STAT_ERRNO_NAME}"
echo "__STAT_CONSISTENCY_PAIR_OK=${STAT_PAIR_OK}"
echo "__OPEN_POS_RC=${POS_OPEN_RC}"
echo "__OPEN_NEG_RC=${NEG_OPEN_RC}"
echo "__OPEN_NEG_ERRNO=${NEG_OPEN_ERRNO_NAME}"
echo "__OPEN_CONSISTENCY_PAIR_OK=${OPEN_PAIR_OK}"
echo "__READ_POS_RC=${POS_READ_RC}"
echo "__READ_NEG_RC=${NEG_READ_RC}"
echo "__READ_NEG_ERRNO=${NEG_READ_ERRNO_NAME}"
echo "__READ_CONSISTENCY_PAIR_OK=${READ_PAIR_OK}"
echo "__READ_NEG_ENOENT_OK=${READ_NEG_ENOENT_OK}"
echo "__PRELOAD_BUDGET_BOUNDARY_OK=${PRELOAD_BOUNDARY_OK}"

if [[ "${ACCESS_PAIR_OK}" -ne 1 || "${STAT_PAIR_OK}" -ne 1 || "${OPEN_PAIR_OK}" -ne 1 || \
      "${READ_PAIR_OK}" -ne 1 || "${READ_NEG_ENOENT_OK}" -ne 1 ]]; then
  {
    echo "__SEMANTIC_PAIR_ASSERT_FAIL=1"
    cat "${POS_PROBE_LOG}"
    cat "${NEG_PROBE_LOG}"
  } > "${TEMP_DIR}/semantic_pair_assert.log"
  exit_fail "semantic_pair_assert" "${TEMP_DIR}/semantic_pair_assert.log"
fi

MISS_INJECT_METHOD=""
DELETE_LOG="${TEMP_DIR}/aws_delete.log"
EMPTY_PUT_LOG="${TEMP_DIR}/aws_empty_put.log"
if retry_command_raw "${AWS_TIMEOUT_SEC}" "${MAX_RETRIES}" "${DELETE_LOG}" \
  aws --endpoint-url "${S3_ENDPOINT}" s3api delete-object --bucket "${S3_BUCKET}" --key "${KEY}"; then
  MISS_INJECT_METHOD="delete"
else
  if [[ "${READ_MISS_MODE}" == "diagnostic" ]] && \
    { is_external_log "${DELETE_LOG}" || is_external_log "${WORKER_LOG}"; }; then
    : > "${EMPTY_PAYLOAD_FILE}"
    if retry_command_raw "${AWS_TIMEOUT_SEC}" "${MAX_RETRIES}" "${EMPTY_PUT_LOG}" \
      aws --endpoint-url "${S3_ENDPOINT}" s3api put-object --bucket "${S3_BUCKET}" --key "${KEY}" --body "${EMPTY_PAYLOAD_FILE}"; then
      MISS_INJECT_METHOD="empty_put_fallback"
    else
      if is_external_log "${EMPTY_PUT_LOG}" || is_external_log "${WORKER_LOG}"; then
        exit_skip_external "inject_empty_put_fallback" "${EMPTY_PUT_LOG}"
      fi
      exit_fail "inject_empty_put_fallback" "${EMPTY_PUT_LOG}"
    fi
  else
    handle_failed_step "delete_object" "${DELETE_LOG}"
  fi
fi
echo "__MISS_INJECT_METHOD=${MISS_INJECT_METHOD}"

FIRST_READ_LOG="${TEMP_DIR}/shim_first_read.log"
: > "${FIRST_READ_LOG}"
RC1=0
READ_FAILED=0
for attempt in $(seq 1 "${MAX_RETRIES}"); do
  set +e
  timeout "${SHIM_TIMEOUT_SEC}" ./run_shim.sh dd if="${TARGET_PATH}" of="${READ_OUT}" bs=1 count="${LEN}" status=none >>"${FIRST_READ_LOG}" 2>&1
  RC1=$?
  set -e
  if [[ "${RC1}" -ne 0 ]]; then
    READ_FAILED=1
    break
  fi
  if [[ "${attempt}" -lt "${MAX_RETRIES}" ]]; then
    sleep $((attempt * 2))
  fi
done
echo "__RC1=${RC1}"
if [[ "${READ_FAILED}" -ne 1 ]]; then
  exit_fail "first_read_expected_fail" "${FIRST_READ_LOG}"
fi
echo "__FIRST_READ_FAILED=1"

if ! grep -q "S3 GetObject Failed" "${WORKER_LOG}"; then
  handle_failed_step "grep_worker_miss" "${WORKER_LOG}"
fi
MISS_LINE="$(grep "S3 GetObject Failed" "${WORKER_LOG}" | tail -n 1 || true)"
if is_external_text "${MISS_LINE}"; then
  exit_skip_external "first_read_external_getobject" "${WORKER_LOG}"
fi
echo "__GREP_OK=1"

printf "%s" "${PAYLOAD}" >"${PAYLOAD_FILE}"
retry_command "put_object" "${AWS_TIMEOUT_SEC}" "${MAX_RETRIES}" \
  "${TEMP_DIR}/aws_put.log" \
  aws --endpoint-url "${S3_ENDPOINT}" s3api put-object --bucket "${S3_BUCKET}" --key "${KEY}" --body "${PAYLOAD_FILE}"

retry_command "second_read" "${SHIM_TIMEOUT_SEC}" "${MAX_RETRIES}" \
  "${TEMP_DIR}/shim_second_read.log" \
  ./run_shim.sh dd if="${TARGET_PATH}" of="${READ_OUT}" bs=1 count="${LEN}" status=none

if ! printf "%s" "${PAYLOAD}" | cmp -s - "${READ_OUT}"; then
  exit_fail "cmp_payload" "${READ_OUT}"
fi
echo "__CMP_OK=1"

echo "[ReadMiss-Rollback] PASS"
print_worker_tail
