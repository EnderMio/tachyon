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
PAYLOAD_WRITER_PID=""
RUN_TS="$(date +%Y%m%d_%H%M%S)"
RUN_ID="${RECOVERY_AUTO_RUN_ID:-${RUN_TS}_$$_${RANDOM}}"
TARGET_FILE="${RECOVERY_AUTO_TARGET_FILE:-/tachyon/recovery_auto_${RUN_ID}.dat}"
RECOVERY_AUTO_CLEANUP_S3="${RECOVERY_AUTO_CLEANUP_S3:-0}"
RECOVERY_AUTO_LOCAL_ARTIFACT_CLEANUP="${RECOVERY_AUTO_LOCAL_ARTIFACT_CLEANUP:-1}"
RECOVERY_AUTO_KEEP_LOCAL_ARTIFACTS="${RECOVERY_AUTO_KEEP_LOCAL_ARTIFACTS:-0}"
RECOVERY_AUTO_KILL_PHASE="${RECOVERY_AUTO_KILL_PHASE:-${SCENARIO_KILL_PHASE:-write}}"
RECOVERY_AUTO_DD_COUNT_MB="${RECOVERY_AUTO_DD_COUNT_MB:-500}"
RECOVERY_AUTO_FAULT_MODE="${RECOVERY_AUTO_FAULT_MODE:-${SCENARIO_FAULT_MODE:-none}}"
RECOVERY_AUTO_FAULT_ENDPOINT="${RECOVERY_AUTO_FAULT_ENDPOINT:-}"
RECOVERY_AUTO_FAULT_BUCKET="${RECOVERY_AUTO_FAULT_BUCKET:-}"
RECOVERY_AUTO_FAULT_OBJECT_KEY="${RECOVERY_AUTO_FAULT_OBJECT_KEY:-}"
RECOVERY_AUTO_RUNTIME_NETEM_HOLD_SEC="${RECOVERY_AUTO_RUNTIME_NETEM_HOLD_SEC:-2}"
RECOVERY_AUTO_LOG_ROOT="${RECOVERY_AUTO_LOG_ROOT:-/tmp/tachyon_recovery_auto}"
LOG_DIR="${RECOVERY_AUTO_LOG_ROOT}/${RUN_ID}"
mkdir -p "${LOG_DIR}"
WORKER_LOG="${LOG_DIR}/tachyon_recovery_auto_worker.log"
DD_LOG="${LOG_DIR}/tachyon_recovery_auto_dd.log"
EXPECTED_SOURCE_FILE="${LOG_DIR}/tachyon_recovery_auto_expected.bin"
RECOVERED_OBJECT_FILE="${LOG_DIR}/tachyon_recovery_auto_recovered.bin"
WRITE_PAYLOAD_FIFO="${LOG_DIR}/tachyon_recovery_auto_payload.fifo"
DECISION_FILE="${LOG_DIR}/decision.out"
RESULT_JSON="${LOG_DIR}/result.json"
PHASE_SNAPSHOTS_DIR="${LOG_DIR}/phase_snapshots"
LIFECYCLE_EVENTS_FILE="${LOG_DIR}/lifecycle_events.jsonl"
LIFECYCLE_SUMMARY_FILE="${LOG_DIR}/lifecycle_summary.json"
mkdir -p "${PHASE_SNAPSHOTS_DIR}"
TACHYON_SHM_NAME="tachyon_shm_pool_${RUN_ID}"
export TACHYON_SHM_NAME
SHM_OBJECT_NAME="${TACHYON_SHM_NAME#/}"
SHM_OBJECT_PATH="/dev/shm/${SHM_OBJECT_NAME}"
WAIT_FOR_PID_LAST_RC="NA"
KILL_PHASE_GATE_OK=0
KILL_PHASE_MARKER="not_observed"
KILL_PHASE_TRIGGERED="not_triggered"
KILL_PHASE_LINE="NONE"
WORKER_RESULT="not_started"
WORKER_WAIT_RC="NA"
WORKER_KILL_SIGNAL_SENT=0
WORKER_ERROR_LINE="NONE"
DD_RESULT="not_started"
DD_WAIT_RC="NA"
DD_BARRIER_APPLIED=0
DD_ALIVE_BEFORE_RECOVER=0
DD_ERROR_LINE="NONE"
RECOVER_RESULT="not_started"
RECOVER_RC="NA"
OBJECT_EXISTS_OK=0
CONTENT_LENGTH_EXPECTED="NA"
CONTENT_LENGTH_RECOVERED="NA"
CONTENT_LENGTH_MATCH=0
CONTENT_HASH_EXPECTED="NA"
CONTENT_HASH_RECOVERED="NA"
CONTENT_HASH_MATCH=0
CONTENT_ASSERT_OK=0
RECOVERY_AUTO_LOCK_OBS_FORCED=0
RECOVER_OUTPUT=""
FAULT_ACTIVE=0
FAULT_CLASS="none"
FAULT_STAGE="none"
FAULT_TRIGGERED=0
FAULT_MATCH_OK=0
FAULT_OBSERVED_STAGE="NONE"
FAULT_DETAIL="NONE"
FAULT_TARGET_ENDPOINT="NONE"
FAULT_TARGET_BUCKET="NONE"
FAULT_TARGET_OBJECT_KEY="NONE"
FAULT_CREDENTIALS_OVERRIDE=0
RUNTIME_NETEM_ACTIVE=0
RUNTIME_NETEM_BEHAVIOR="NONE"
RUNTIME_NETEM_DEVICE="NONE"
RUNTIME_NETEM_TARGET_HOST="NONE"
RUNTIME_NETEM_TARGET_IP="NONE"
RUNTIME_NETEM_TARGET_PORT="NONE"
RUNTIME_NETEM_BASE_QDISC="NONE"
SESSION_ID_BEFORE="NA"
SESSION_ID_AFTER_KILL="NA"
SESSION_ID_AFTER_RECOVER="NA"
SESSION_ID_AFTER_RESTART_READY="NA"
PHASE_SNAPSHOTS_JSON="[]"

case "${RECOVERY_AUTO_KILL_PHASE}" in
  write|barrier|close) ;;
  *)
    echo "[Recovery-Auto] ERROR: RECOVERY_AUTO_KILL_PHASE must be 'write', 'barrier', or 'close'." >&2
    exit 1
    ;;
esac

case "${RECOVERY_AUTO_FAULT_MODE}" in
  none)
    ;;
  endpoint_unreachable|bad_endpoint)
    RECOVERY_AUTO_FAULT_MODE='endpoint_unreachable'
    FAULT_ACTIVE=1
    FAULT_CLASS='endpoint'
    FAULT_STAGE='recover'
    RECOVERY_AUTO_FAULT_ENDPOINT="${RECOVERY_AUTO_FAULT_ENDPOINT:-http://127.0.0.1:65535}"
    FAULT_TARGET_ENDPOINT="${RECOVERY_AUTO_FAULT_ENDPOINT}"
    ;;
  bucket_invalid|bad_bucket)
    RECOVERY_AUTO_FAULT_MODE='bucket_invalid'
    FAULT_ACTIVE=1
    FAULT_CLASS='bucket'
    FAULT_STAGE='recover'
    RECOVERY_AUTO_FAULT_BUCKET="${RECOVERY_AUTO_FAULT_BUCKET:-Invalid_Bucket_Name}"
    FAULT_TARGET_BUCKET="${RECOVERY_AUTO_FAULT_BUCKET}"
    ;;
  object_missing|object_unreachable|missing_object)
    RECOVERY_AUTO_FAULT_MODE='object_missing'
    FAULT_ACTIVE=1
    FAULT_CLASS='object'
    FAULT_STAGE='verify'
    RECOVERY_AUTO_FAULT_OBJECT_KEY="${RECOVERY_AUTO_FAULT_OBJECT_KEY:-${TARGET_FILE#/}.missing_probe}"
    FAULT_TARGET_OBJECT_KEY="${RECOVERY_AUTO_FAULT_OBJECT_KEY}"
    ;;
  runtime_netem_blackhole|runtime_network_blackhole|netem_blackhole_runtime)
    RECOVERY_AUTO_FAULT_MODE='runtime_netem_blackhole'
    FAULT_ACTIVE=1
    FAULT_CLASS='network'
    FAULT_STAGE='runtime'
    RUNTIME_NETEM_BEHAVIOR='blackhole'
    RECOVERY_AUTO_FAULT_ENDPOINT="${RECOVERY_AUTO_FAULT_ENDPOINT:-${S3_ENDPOINT:-}}"
    FAULT_TARGET_ENDPOINT="${RECOVERY_AUTO_FAULT_ENDPOINT:-NONE}"
    ;;
  *)
    echo "[Recovery-Auto] ERROR: unsupported RECOVERY_AUTO_FAULT_MODE='${RECOVERY_AUTO_FAULT_MODE}'." >&2
    exit 1
    ;;
esac

if [[ ! "${RECOVERY_AUTO_DD_COUNT_MB}" =~ ^[0-9]+$ ]] || (( RECOVERY_AUTO_DD_COUNT_MB <= 0 )); then
  echo "[Recovery-Auto] ERROR: RECOVERY_AUTO_DD_COUNT_MB must be a positive integer." >&2
  exit 1
fi
if [[ ! "${RECOVERY_AUTO_RUNTIME_NETEM_HOLD_SEC}" =~ ^[0-9]+$ ]] || (( RECOVERY_AUTO_RUNTIME_NETEM_HOLD_SEC <= 0 )); then
  echo "[Recovery-Auto] ERROR: RECOVERY_AUTO_RUNTIME_NETEM_HOLD_SEC must be a positive integer." >&2
  exit 1
fi

if [[ "${RECOVERY_AUTO_KILL_PHASE}" == "barrier" ]]; then
  if [[ "${TACHYON_LOCK_OBS_ENABLE:-}" != "1" ]]; then
    RECOVERY_AUTO_LOCK_OBS_FORCED=1
  fi
  export TACHYON_LOCK_OBS_ENABLE=1
fi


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
echo "__LOG_ROOT=${RECOVERY_AUTO_LOG_ROOT}"
echo "__LOG_DIR=${LOG_DIR}"
echo "__SHM_NAME=${TACHYON_SHM_NAME}"
publish_h6b2_pool_timeseries_shm_name
echo "__TARGET_FILE=${TARGET_FILE}"
echo "__CLEANUP_S3=${RECOVERY_AUTO_CLEANUP_S3}"
echo "__LOCAL_ARTIFACT_CLEANUP_DEFAULT_ON=1"
echo "__DECISION_FILE=${DECISION_FILE}"
echo "__RESULT_JSON=${RESULT_JSON}"
echo "__LIFECYCLE_EVENTS_FILE=${LIFECYCLE_EVENTS_FILE}"
echo "__LIFECYCLE_SUMMARY_FILE=${LIFECYCLE_SUMMARY_FILE}"
echo "__FAULT_MODE=${RECOVERY_AUTO_FAULT_MODE}"
echo "__FAULT_CLASS=${FAULT_CLASS}"
echo "__FAULT_STAGE=${FAULT_STAGE}"
echo "__FAULT_TARGET_ENDPOINT=${FAULT_TARGET_ENDPOINT}"
echo "__FAULT_TARGET_BUCKET=${FAULT_TARGET_BUCKET}"
echo "__FAULT_TARGET_OBJECT_KEY=${FAULT_TARGET_OBJECT_KEY}"
echo "__FAULT_CREDENTIALS_OVERRIDE=${FAULT_CREDENTIALS_OVERRIDE}"
echo "__KILL_PHASE=${RECOVERY_AUTO_KILL_PHASE}"
echo "__LOCK_OBS_FORCED=${RECOVERY_AUTO_LOCK_OBS_FORCED}"

require_env() {
  local name="$1"
  if [[ -z "${!name:-}" ]]; then
    echo "[Recovery-Auto] ERROR: required env var '${name}' is unset. Did you source tachyon.env?" >&2
    exit 1
  fi
}

parse_endpoint_host_port() {
  local endpoint="$1"
  python3 - "${endpoint}" <<'PY'
import sys
from urllib.parse import urlparse

raw = sys.argv[1].strip()
if not raw:
    sys.exit(1)
if "://" not in raw:
    raw = "http://" + raw
parsed = urlparse(raw)
host = parsed.hostname or ""
port = parsed.port
if not host:
    sys.exit(1)
if port is None:
    port = 443 if parsed.scheme == "https" else 80
print(host)
print(port)
PY
}

resolve_loopback_ipv4() {
  local host="$1"
  local port="$2"
  python3 - "${host}" "${port}" <<'PY'
import ipaddress
import socket
import sys

host = sys.argv[1]
port = int(sys.argv[2])

try:
    infos = socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM)
except socket.gaierror:
    sys.exit(1)

if not infos:
    sys.exit(1)

first_ip = infos[0][4][0]
for info in infos:
    ip = info[4][0]
    try:
        if ipaddress.ip_address(ip).is_loopback:
            print(ip)
            sys.exit(0)
    except ValueError:
        continue

print(first_ip)
sys.exit(2)
PY
}

probe_runtime_netem_apply_chain() {
  local device="$1"
  local target_ip="$2"
  local target_port="$3"

  if ! tc qdisc replace dev "${device}" root handle 1: prio bands 3 >/dev/null 2>&1; then
    printf 'qdisc_replace:%s\n' "${device}"
    return 1
  fi
  if ! tc qdisc replace dev "${device}" parent 1:3 handle 30: netem loss 100% >/dev/null 2>&1; then
    tc qdisc del dev "${device}" root >/dev/null 2>&1 || true
    printf 'netem_replace:%s\n' "${device}"
    return 1
  fi
  if ! tc filter add dev "${device}" protocol ip parent 1:0 prio 3 u32 \
      match ip dst "${target_ip}/32" \
      match ip dport "${target_port}" 0xffff \
      flowid 1:3 >/dev/null 2>&1; then
    tc qdisc del dev "${device}" root >/dev/null 2>&1 || true
    printf 'filter_add:%s:%s\n' "${target_ip}" "${target_port}"
    return 1
  fi
  if ! tc qdisc del dev "${device}" root >/dev/null 2>&1; then
    printf 'cleanup:%s\n' "${device}"
    return 1
  fi
  return 0
}

preflight_runtime_netem_fault() {
  local endpoint parsed resolved_ip rc qdisc_state probe_detail
  if ! fault_active_for_stage runtime; then
    return 0
  fi
  if ! command -v tc >/dev/null 2>&1; then
    FAULT_DETAIL='runtime_netem_preflight_failed:tc_not_available'
    return 77
  fi

  endpoint="$(effective_s3_endpoint runtime)"
  if [[ -z "${endpoint}" ]]; then
    FAULT_DETAIL='runtime_netem_preflight_failed:missing_runtime_endpoint'
    return 77
  fi
  parsed="$(parse_endpoint_host_port "${endpoint}" 2>/dev/null)" || {
    FAULT_DETAIL="runtime_netem_preflight_failed:invalid_endpoint:${endpoint}"
    return 77
  }
  RUNTIME_NETEM_TARGET_HOST="$(printf '%s\n' "${parsed}" | sed -n '1p')"
  RUNTIME_NETEM_TARGET_PORT="$(printf '%s\n' "${parsed}" | sed -n '2p')"
  if [[ -z "${RUNTIME_NETEM_TARGET_HOST}" || ! "${RUNTIME_NETEM_TARGET_PORT}" =~ ^[0-9]+$ ]]; then
    FAULT_DETAIL="runtime_netem_preflight_failed:invalid_endpoint:${endpoint}"
    return 77
  fi

  resolved_ip="$(resolve_loopback_ipv4 "${RUNTIME_NETEM_TARGET_HOST}" "${RUNTIME_NETEM_TARGET_PORT}" 2>/dev/null)"
  rc=$?
  case "${rc}" in
    0)
      RUNTIME_NETEM_TARGET_IP="${resolved_ip}"
      RUNTIME_NETEM_DEVICE='lo'
      ;;
    2)
      RUNTIME_NETEM_TARGET_IP="${resolved_ip:-NONE}"
      FAULT_DETAIL='runtime_netem_preflight_failed:requires_loopback_endpoint'
      return 77
      ;;
    *)
      FAULT_DETAIL="runtime_netem_preflight_failed:target_resolution_failed:${RUNTIME_NETEM_TARGET_HOST}:${RUNTIME_NETEM_TARGET_PORT}"
      return 77
      ;;
  esac

  qdisc_state="$(tc qdisc show dev "${RUNTIME_NETEM_DEVICE}" 2>&1 | tr '\n' ';' | sed 's/;*$//')"
  if [[ -z "${qdisc_state}" ]]; then
    FAULT_DETAIL="runtime_netem_preflight_failed:qdisc_query_empty:${RUNTIME_NETEM_DEVICE}"
    return 77
  fi
  RUNTIME_NETEM_BASE_QDISC="${qdisc_state}"
  if [[ "${qdisc_state}" != qdisc\ noqueue\ 0:\ root* ]]; then
    FAULT_DETAIL="runtime_netem_preflight_failed:unsupported_qdisc:${qdisc_state}"
    return 77
  fi
  probe_detail="$(probe_runtime_netem_apply_chain "${RUNTIME_NETEM_DEVICE}" "${RUNTIME_NETEM_TARGET_IP}" "${RUNTIME_NETEM_TARGET_PORT}" 2>/dev/null)"
  rc=$?
  if [[ "${rc}" -ne 0 ]]; then
    FAULT_DETAIL="runtime_netem_preflight_failed:${probe_detail}"
    return 77
  fi

  echo "__RUNTIME_NETEM_DEVICE=${RUNTIME_NETEM_DEVICE}"
  echo "__RUNTIME_NETEM_TARGET_HOST=${RUNTIME_NETEM_TARGET_HOST}"
  echo "__RUNTIME_NETEM_TARGET_IP=${RUNTIME_NETEM_TARGET_IP}"
  echo "__RUNTIME_NETEM_TARGET_PORT=${RUNTIME_NETEM_TARGET_PORT}"
  echo "__RUNTIME_NETEM_BASE_QDISC=${RUNTIME_NETEM_BASE_QDISC}"
  return 0
}

clear_runtime_netem_fault() {
  local clear_rc=0
  if (( RUNTIME_NETEM_ACTIVE == 0 )); then
    return 0
  fi
  if ! tc qdisc del dev "${RUNTIME_NETEM_DEVICE}" root >/dev/null 2>&1; then
    clear_rc=1
  fi
  RUNTIME_NETEM_ACTIVE=0
  echo "__RUNTIME_NETEM_ACTIVE=0"
  return "${clear_rc}"
}

apply_runtime_netem_fault() {
  if ! fault_active_for_stage runtime; then
    return 0
  fi
  if ! tc qdisc replace dev "${RUNTIME_NETEM_DEVICE}" root handle 1: prio bands 3 >/dev/null 2>&1; then
    FAULT_DETAIL="runtime_netem_apply_failed:qdisc_replace:${RUNTIME_NETEM_DEVICE}"
    return 77
  fi
  if ! tc qdisc replace dev "${RUNTIME_NETEM_DEVICE}" parent 1:3 handle 30: netem loss 100% >/dev/null 2>&1; then
    tc qdisc del dev "${RUNTIME_NETEM_DEVICE}" root >/dev/null 2>&1 || true
    FAULT_DETAIL="runtime_netem_apply_failed:netem_replace:${RUNTIME_NETEM_DEVICE}"
    return 77
  fi
  if ! tc filter add dev "${RUNTIME_NETEM_DEVICE}" protocol ip parent 1:0 prio 3 u32 \
      match ip dst "${RUNTIME_NETEM_TARGET_IP}/32" \
      match ip dport "${RUNTIME_NETEM_TARGET_PORT}" 0xffff \
      flowid 1:3 >/dev/null 2>&1; then
    tc qdisc del dev "${RUNTIME_NETEM_DEVICE}" root >/dev/null 2>&1 || true
    FAULT_DETAIL="runtime_netem_apply_failed:filter_add:${RUNTIME_NETEM_TARGET_IP}:${RUNTIME_NETEM_TARGET_PORT}"
    return 77
  fi

  RUNTIME_NETEM_ACTIVE=1
  record_fault_triggered runtime
  echo "__RUNTIME_NETEM_ACTIVE=${RUNTIME_NETEM_ACTIVE}"
  return 0
}

wait_for_runtime_fault_effect() {
  local hold_s="${RECOVERY_AUTO_RUNTIME_NETEM_HOLD_SEC}"
  local worker_error_line
  if ! fault_active_for_stage runtime; then
    return 0
  fi

  sleep "${hold_s}"
  if [[ -n "${DD_PID}" ]] && kill -0 "${DD_PID}" >/dev/null 2>&1; then
    record_fault_observation runtime "runtime_netem_${RUNTIME_NETEM_BEHAVIOR}_held_app_${RECOVERY_AUTO_KILL_PHASE}_gate target=${RUNTIME_NETEM_TARGET_IP}:${RUNTIME_NETEM_TARGET_PORT} hold_s=${hold_s}"
    return 0
  fi

  worker_error_line="$(extract_worker_error_line)"
  if [[ "${worker_error_line}" != "NONE" ]]; then
    record_fault_observation runtime "runtime_netem_${RUNTIME_NETEM_BEHAVIOR}_worker_error=${worker_error_line}"
    return 0
  fi

  FAULT_DETAIL="runtime_netem_${RUNTIME_NETEM_BEHAVIOR}_no_runtime_effect_observed"
  return 1
}

cleanup() {
  local local_artifact_cleanup_executed=0
  local local_artifact_keep_reason="NONE"
  clear_runtime_netem_fault >/dev/null 2>&1 || true
  if [[ -n "${DD_PID}" ]]; then
    kill -9 "${DD_PID}" >/dev/null 2>&1 || true
    set +e
    wait "${DD_PID}" 2>/dev/null
    local dd_cleanup_rc=$?
    set -e
    if [[ "${DD_WAIT_RC}" == "NA" ]]; then
      DD_WAIT_RC="${dd_cleanup_rc}"
    fi
    if [[ "${DD_RESULT}" == "not_started" || "${DD_RESULT}" == "running" ]]; then
      DD_RESULT="cleanup_killed"
    fi
  fi
  if [[ -n "${PAYLOAD_WRITER_PID}" ]]; then
    kill -TERM "${PAYLOAD_WRITER_PID}" >/dev/null 2>&1 || true
    set +e
    wait "${PAYLOAD_WRITER_PID}" 2>/dev/null
    set -e
    PAYLOAD_WRITER_PID=""
  fi
  if [[ -n "${WORKER_PID}" ]]; then
    kill -9 "${WORKER_PID}" >/dev/null 2>&1 || true
    set +e
    wait "${WORKER_PID}" 2>/dev/null
    local worker_cleanup_rc=$?
    set -e
    if [[ "${WORKER_WAIT_RC}" == "NA" ]]; then
      WORKER_WAIT_RC="${worker_cleanup_rc}"
    fi
    if [[ "${WORKER_RESULT}" == "not_started" || "${WORKER_RESULT}" == "running" || "${WORKER_RESULT}" == "ready" ]]; then
      WORKER_RESULT="cleanup_killed"
    fi
  fi
  rm -f "${SHM_OBJECT_PATH}" >/dev/null 2>&1 || true
  rm -f "${WRITE_PAYLOAD_FIFO}" >/dev/null 2>&1 || true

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

extract_worker_error_line() {
  local line=""
  if [[ -f "${WORKER_LOG}" ]]; then
    line="$(grep -E 'ERROR:|Invalid Magic Number|CRITICAL FAILED|Failed to acquire|Failed for ' "${WORKER_LOG}" 2>/dev/null | tail -n1 || true)"
  fi
  if [[ -z "${line}" ]]; then
    line="NONE"
  else
    line="$(printf '%s\n' "${line}" | strip_ansi | tail -n1)"
  fi
  printf '%s\n' "${line}"
}

extract_dd_error_line() {
  local line=""
  if [[ -f "${DD_LOG}" ]]; then
    line="$(grep -E 'dd:|ERROR:|failed|Invalid|phase=before_wait_file_close_ack|phase=after_wait_file_close_ack' "${DD_LOG}" 2>/dev/null | tail -n1 || true)"
  fi
  if [[ -z "${line}" ]]; then
    line="NONE"
  else
    line="$(printf '%s\n' "${line}" | strip_ansi | tail -n1)"
  fi
  printf '%s\n' "${line}"
}

json_escape() {
  local value="$1"
  value="${value//\\/\\\\}"
  value="${value//\"/\\\"}"
  value="${value//$'\n'/\\n}"
  value="${value//$'\r'/\\r}"
  value="${value//$'\t'/\\t}"
  printf '%s' "${value}"
}

json_int_or_null() {
  local value="$1"
  if [[ "${value}" =~ ^-?[0-9]+$ ]]; then
    printf '%s' "${value}"
  else
    printf 'null'
  fi
}

monotonic_ns() {
  python3 - <<'PY'
import time
print(time.monotonic_ns())
PY
}

emit_lifecycle_event() {
  local event_name="$1"
  local phase_name="${2:-NONE}"
  python3 - "${LIFECYCLE_EVENTS_FILE}" "${RUN_ID}" "${event_name}" "${phase_name}" <<'PY'
import json
import pathlib
import sys
import time

path = pathlib.Path(sys.argv[1])
path.parent.mkdir(parents=True, exist_ok=True)
payload = {
    "run_id": sys.argv[2],
    "event": sys.argv[3],
    "phase": sys.argv[4],
    "ts_monotonic_ns": time.monotonic_ns(),
}
with path.open("a", encoding="utf-8") as fh:
    fh.write(json.dumps(payload, ensure_ascii=True) + "\n")
PY
}

write_lifecycle_summary() {
  python3 - "${LIFECYCLE_EVENTS_FILE}" "${LIFECYCLE_SUMMARY_FILE}" \
    "${SESSION_ID_BEFORE}" "${SESSION_ID_AFTER_KILL}" "${SESSION_ID_AFTER_RECOVER}" "${SESSION_ID_AFTER_RESTART_READY}" <<'PY'
import json
import pathlib
import sys

events_path = pathlib.Path(sys.argv[1])
summary_path = pathlib.Path(sys.argv[2])
session_id_before, session_id_after_kill, session_id_after_recover, session_id_after_restart_ready = sys.argv[3:7]

def parse_int(value: str):
    try:
        return int(value)
    except Exception:
        return None

events = []
if events_path.is_file():
    for raw_line in events_path.read_text(encoding="utf-8", errors="replace").splitlines():
        raw_line = raw_line.strip()
        if not raw_line:
            continue
        try:
            events.append(json.loads(raw_line))
        except Exception:
            continue

first_event = {}
for item in events:
    name = str(item.get("event") or "")
    if name and name not in first_event:
        first_event[name] = item

def duration_sec(start_name: str, end_name: str):
    start = first_event.get(start_name)
    end = first_event.get(end_name)
    if not start or not end:
        return None
    start_ns = start.get("ts_monotonic_ns")
    end_ns = end.get("ts_monotonic_ns")
    if not isinstance(start_ns, int) or not isinstance(end_ns, int) or end_ns < start_ns:
        return None
    return round((end_ns - start_ns) / 1_000_000_000.0, 6)

payload = {
    "schema_version": 1,
    "event_count": len(events),
    "session_id_before": parse_int(session_id_before),
    "session_id_after_kill": parse_int(session_id_after_kill),
    "session_id_after_recover": parse_int(session_id_after_recover),
    "session_id_after_restart_ready": parse_int(session_id_after_restart_ready),
    "recover_duration_sec": duration_sec("recover_start", "recover_done"),
    "restart_takeover_wait_sec": duration_sec("restart_wait_owner_start", "restart_takeover_ready"),
    "restart_ready_duration_sec": duration_sec("restart_start", "restart_ready"),
    "verify_duration_sec": duration_sec("verify_start", "verify_done"),
    "total_duration_sec": duration_sec("run_start", "run_end"),
}
summary_path.parent.mkdir(parents=True, exist_ok=True)
summary_path.write_text(json.dumps(payload, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")
PY
}

write_structured_artifacts() {
  local exit_code="$1"
  local final_result="FAIL"

  if [[ "${exit_code}" -eq 0 ]]; then
    final_result="PASS"
  elif [[ "${exit_code}" -eq 77 ]]; then
    final_result="SKIP"
  fi

  PHASE_SNAPSHOTS_JSON="$(build_phase_snapshots_json)"
  WORKER_ERROR_LINE="$(extract_worker_error_line)"
  DD_ERROR_LINE="$(extract_dd_error_line)"
  write_lifecycle_summary

  cat > "${DECISION_FILE}.tmp" <<EOF
RUN_ID=${RUN_ID}
LOG_DIR=${LOG_DIR}
TARGET_FILE=${TARGET_FILE}
PHASE_SNAPSHOTS_DIR=${PHASE_SNAPSHOTS_DIR}
LIFECYCLE_EVENTS_FILE=${LIFECYCLE_EVENTS_FILE}
LIFECYCLE_SUMMARY_FILE=${LIFECYCLE_SUMMARY_FILE}
KILL_PHASE_REQUESTED=${RECOVERY_AUTO_KILL_PHASE}
KILL_PHASE_TRIGGERED=${KILL_PHASE_TRIGGERED}
KILL_PHASE_GATE_OK=${KILL_PHASE_GATE_OK}
KILL_PHASE_MARKER=${KILL_PHASE_MARKER}
KILL_PHASE_LINE=${KILL_PHASE_LINE}
LOCK_OBS_FORCED=${RECOVERY_AUTO_LOCK_OBS_FORCED}
FAULT_MODE=${RECOVERY_AUTO_FAULT_MODE}
FAULT_ACTIVE=${FAULT_ACTIVE}
FAULT_CLASS=${FAULT_CLASS}
FAULT_STAGE=${FAULT_STAGE}
FAULT_TRIGGERED=${FAULT_TRIGGERED}
FAULT_MATCH_OK=${FAULT_MATCH_OK}
FAULT_OBSERVED_STAGE=${FAULT_OBSERVED_STAGE}
FAULT_DETAIL=${FAULT_DETAIL}
FAULT_TARGET_ENDPOINT=${FAULT_TARGET_ENDPOINT}
FAULT_TARGET_BUCKET=${FAULT_TARGET_BUCKET}
FAULT_TARGET_OBJECT_KEY=${FAULT_TARGET_OBJECT_KEY}
FAULT_CREDENTIALS_OVERRIDE=${FAULT_CREDENTIALS_OVERRIDE}
FAULT_RUNTIME_NETEM_BEHAVIOR=${RUNTIME_NETEM_BEHAVIOR}
FAULT_RUNTIME_NETEM_DEVICE=${RUNTIME_NETEM_DEVICE}
FAULT_RUNTIME_NETEM_TARGET_HOST=${RUNTIME_NETEM_TARGET_HOST}
FAULT_RUNTIME_NETEM_TARGET_IP=${RUNTIME_NETEM_TARGET_IP}
FAULT_RUNTIME_NETEM_TARGET_PORT=${RUNTIME_NETEM_TARGET_PORT}
WORKER_RESULT=${WORKER_RESULT}
WORKER_WAIT_RC=${WORKER_WAIT_RC}
WORKER_KILL_SIGNAL_SENT=${WORKER_KILL_SIGNAL_SENT}
WORKER_ERROR=${WORKER_ERROR_LINE}
DD_RESULT=${DD_RESULT}
DD_WAIT_RC=${DD_WAIT_RC}
DD_BARRIER_APPLIED=${DD_BARRIER_APPLIED}
DD_ALIVE_BEFORE_RECOVER=${DD_ALIVE_BEFORE_RECOVER}
DD_ERROR=${DD_ERROR_LINE}
RECOVER_RESULT=${RECOVER_RESULT}
RECOVER_RC=${RECOVER_RC}
SESSION_ID_BEFORE=${SESSION_ID_BEFORE}
SESSION_ID_AFTER_KILL=${SESSION_ID_AFTER_KILL}
SESSION_ID_AFTER_RECOVER=${SESSION_ID_AFTER_RECOVER}
SESSION_ID_AFTER_RESTART_READY=${SESSION_ID_AFTER_RESTART_READY}
OBJECT_EXISTS_OK=${OBJECT_EXISTS_OK}
CONTENT_LENGTH_EXPECTED=${CONTENT_LENGTH_EXPECTED}
CONTENT_LENGTH_RECOVERED=${CONTENT_LENGTH_RECOVERED}
CONTENT_LENGTH_MATCH=${CONTENT_LENGTH_MATCH}
CONTENT_HASH_EXPECTED=${CONTENT_HASH_EXPECTED}
CONTENT_HASH_RECOVERED=${CONTENT_HASH_RECOVERED}
CONTENT_HASH_MATCH=${CONTENT_HASH_MATCH}
CONTENT_ASSERT_OK=${CONTENT_ASSERT_OK}
FINAL_RC=${exit_code}
FINAL_RESULT=${final_result}
EOF
  mv "${DECISION_FILE}.tmp" "${DECISION_FILE}"

  cat > "${RESULT_JSON}.tmp" <<EOF
{
  "run_id": "$(json_escape "${RUN_ID}")",
  "log_dir": "$(json_escape "${LOG_DIR}")",
  "target_file": "$(json_escape "${TARGET_FILE}")",
  "phase_snapshots_dir": "$(json_escape "${PHASE_SNAPSHOTS_DIR}")",
  "lifecycle_events_file": "$(json_escape "${LIFECYCLE_EVENTS_FILE}")",
  "lifecycle_summary_file": "$(json_escape "${LIFECYCLE_SUMMARY_FILE}")",
  "phase_snapshots": ${PHASE_SNAPSHOTS_JSON},
  "kill_phase": {
    "requested": "$(json_escape "${RECOVERY_AUTO_KILL_PHASE}")",
    "triggered": "$(json_escape "${KILL_PHASE_TRIGGERED}")",
    "gate_ok": ${KILL_PHASE_GATE_OK},
    "marker": "$(json_escape "${KILL_PHASE_MARKER}")",
    "line": "$(json_escape "${KILL_PHASE_LINE}")",
    "lock_obs_forced": ${RECOVERY_AUTO_LOCK_OBS_FORCED}
  },
  "fault": {
    "mode": "$(json_escape "${RECOVERY_AUTO_FAULT_MODE}")",
    "active": ${FAULT_ACTIVE},
    "class": "$(json_escape "${FAULT_CLASS}")",
    "stage": "$(json_escape "${FAULT_STAGE}")",
    "triggered": ${FAULT_TRIGGERED},
    "match_ok": ${FAULT_MATCH_OK},
    "observed_stage": "$(json_escape "${FAULT_OBSERVED_STAGE}")",
    "detail": "$(json_escape "${FAULT_DETAIL}")",
    "target_endpoint": "$(json_escape "${FAULT_TARGET_ENDPOINT}")",
    "target_bucket": "$(json_escape "${FAULT_TARGET_BUCKET}")",
    "target_object_key": "$(json_escape "${FAULT_TARGET_OBJECT_KEY}")",
    "credentials_override": ${FAULT_CREDENTIALS_OVERRIDE},
    "runtime_netem_behavior": "$(json_escape "${RUNTIME_NETEM_BEHAVIOR}")",
    "runtime_netem_device": "$(json_escape "${RUNTIME_NETEM_DEVICE}")",
    "runtime_netem_target_host": "$(json_escape "${RUNTIME_NETEM_TARGET_HOST}")",
    "runtime_netem_target_ip": "$(json_escape "${RUNTIME_NETEM_TARGET_IP}")",
    "runtime_netem_target_port": "$(json_escape "${RUNTIME_NETEM_TARGET_PORT}")"
  },
  "worker": {
    "result": "$(json_escape "${WORKER_RESULT}")",
    "wait_rc": $(json_int_or_null "${WORKER_WAIT_RC}"),
    "kill_signal_sent": ${WORKER_KILL_SIGNAL_SENT},
    "error": "$(json_escape "${WORKER_ERROR_LINE}")"
  },
  "dd": {
    "result": "$(json_escape "${DD_RESULT}")",
    "wait_rc": $(json_int_or_null "${DD_WAIT_RC}"),
    "barrier_applied": ${DD_BARRIER_APPLIED},
    "alive_before_recover": ${DD_ALIVE_BEFORE_RECOVER},
    "error": "$(json_escape "${DD_ERROR_LINE}")"
  },
  "recover": {
    "result": "$(json_escape "${RECOVER_RESULT}")",
    "rc": $(json_int_or_null "${RECOVER_RC}"),
    "session_id_before": $(json_int_or_null "${SESSION_ID_BEFORE}"),
    "session_id_after_kill": $(json_int_or_null "${SESSION_ID_AFTER_KILL}"),
    "session_id_after_recover": $(json_int_or_null "${SESSION_ID_AFTER_RECOVER}"),
    "session_id_after_restart_ready": $(json_int_or_null "${SESSION_ID_AFTER_RESTART_READY}")
  },
  "object_verification": {
    "exists_ok": ${OBJECT_EXISTS_OK},
    "length_expected": "$(json_escape "${CONTENT_LENGTH_EXPECTED}")",
    "length_recovered": "$(json_escape "${CONTENT_LENGTH_RECOVERED}")",
    "length_match": ${CONTENT_LENGTH_MATCH},
    "hash_expected": "$(json_escape "${CONTENT_HASH_EXPECTED}")",
    "hash_recovered": "$(json_escape "${CONTENT_HASH_RECOVERED}")",
    "hash_match": ${CONTENT_HASH_MATCH},
    "assert_ok": ${CONTENT_ASSERT_OK}
  },
  "final": {
    "rc": ${exit_code},
    "result": "${final_result}"
  }
}
EOF
  mv "${RESULT_JSON}.tmp" "${RESULT_JSON}"
}

on_exit() {
  local exit_code="$1"
  emit_lifecycle_event "run_end" "final"
  cleanup
  write_structured_artifacts "${exit_code}"
}

trap 'rc=$?; trap - EXIT; on_exit "${rc}"; exit "${rc}"' EXIT
RUN_START_MONOTONIC_NS="$(monotonic_ns)"
emit_lifecycle_event "run_start" "boot"

fault_active_for_stage() {
  local stage="$1"
  [[ "${FAULT_ACTIVE}" == "1" && "${FAULT_STAGE}" == "${stage}" ]]
}

extract_output_excerpt() {
  local text="$1"
  local line=""
  line="$(printf '%s\n' "${text}" | strip_ansi | sed '/^[[:space:]]*$/d' | tail -n1 || true)"
  if [[ -z "${line}" ]]; then
    line="NONE"
  fi
  printf '%s\n' "${line}"
}

effective_s3_endpoint() {
  local stage="$1"
  local endpoint="${S3_ENDPOINT:-http://127.0.0.1:4566}"
  if fault_active_for_stage "${stage}" && [[ -n "${RECOVERY_AUTO_FAULT_ENDPOINT}" ]]; then
    endpoint="${RECOVERY_AUTO_FAULT_ENDPOINT}"
  fi
  if [[ "${endpoint}" != http://* && "${endpoint}" != https://* ]]; then
    endpoint="http://${endpoint}"
  fi
  printf '%s\n' "${endpoint}"
}

effective_s3_bucket() {
  local stage="$1"
  local bucket="${S3_BUCKET:-tachyon-data}"
  if fault_active_for_stage "${stage}" && [[ -n "${RECOVERY_AUTO_FAULT_BUCKET}" ]]; then
    bucket="${RECOVERY_AUTO_FAULT_BUCKET}"
  fi
  printf '%s\n' "${bucket}"
}

effective_s3_access_key() {
  local _stage="${1:-}"
  printf '%s\n' "${S3_ACCESS_KEY}"
}

effective_s3_secret_key() {
  local _stage="${1:-}"
  printf '%s\n' "${S3_SECRET_KEY}"
}

effective_object_key() {
  local stage="$1"
  local object_key="${TARGET_FILE#/}"
  if fault_active_for_stage "${stage}" && [[ -n "${RECOVERY_AUTO_FAULT_OBJECT_KEY}" ]]; then
    object_key="${RECOVERY_AUTO_FAULT_OBJECT_KEY}"
  fi
  printf '%s\n' "${object_key}"
}

record_fault_triggered() {
  local stage="$1"
  if fault_active_for_stage "${stage}"; then
    FAULT_TRIGGERED=1
    echo "__FAULT_TRIGGERED=${FAULT_TRIGGERED}"
  fi
}

record_fault_observation() {
  local stage="$1"
  local detail="$2"
  FAULT_OBSERVED_STAGE="${stage}"
  FAULT_DETAIL="${detail}"
  if fault_active_for_stage "${stage}"; then
    FAULT_MATCH_OK=1
  fi
  echo "__FAULT_OBSERVED_STAGE=${FAULT_OBSERVED_STAGE}"
  echo "__FAULT_DETAIL=${FAULT_DETAIL}"
  echo "__FAULT_MATCH_OK=${FAULT_MATCH_OK}"
}

run_recover_orphans() {
  local endpoint bucket access_key secret_key region output excerpt rc
  endpoint="$(effective_s3_endpoint recover)"
  bucket="$(effective_s3_bucket recover)"
  access_key="$(effective_s3_access_key recover)"
  secret_key="$(effective_s3_secret_key recover)"
  region="${S3_REGION:-us-east-1}"
  record_fault_triggered recover
  set +e
  output="$(
    S3_ENDPOINT="${endpoint}" \
    S3_BUCKET="${bucket}" \
    S3_ACCESS_KEY="${access_key}" \
    S3_SECRET_KEY="${secret_key}" \
    AWS_ACCESS_KEY_ID="${access_key}" \
    AWS_SECRET_ACCESS_KEY="${secret_key}" \
    AWS_DEFAULT_REGION="${region}" \
      "${RECOVER_BIN}" recover-orphans 2>&1
  )"
  rc=$?
  set -e
  RECOVER_OUTPUT="${output}"
  RECOVER_RC="${rc}"
  if [[ "${rc}" -ne 0 ]]; then
    excerpt="$(extract_output_excerpt "${output}")"
    record_fault_observation recover "recover-orphans failed rc=${rc} excerpt=${excerpt}"
    return 1
  fi
  return 0
}

write_deterministic_bytes() {
  local out_path="$1"
  local total_bytes="$2"
  local allow_epipe="${3:-0}"
  python3 - "${out_path}" "${total_bytes}" "${allow_epipe}" <<'PY'
import errno
import pathlib
import sys

out_path = pathlib.Path(sys.argv[1])
total_bytes = int(sys.argv[2])
allow_epipe = sys.argv[3] == "1"
pattern = bytes(((i % 251) + 1) for i in range(1024 * 1024))

remaining = total_bytes
try:
    with out_path.open('wb') as fh:
        while remaining > 0:
            chunk = pattern[:min(len(pattern), remaining)]
            fh.write(chunk)
            remaining -= len(chunk)
except BrokenPipeError:
    if not allow_epipe:
        raise
except OSError as exc:
    if not (allow_epipe and exc.errno == errno.EPIPE):
        raise
PY
}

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

stats_snapshot_json() {
  "${RECOVER_BIN}" stats --json 2>"${LOG_DIR}/tachyon_recover_stats_json.stderr" || true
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

extract_json_field() {
  local json_path="$1"
  local dotted_key="$2"
  python3 - "${json_path}" "${dotted_key}" <<'PY'
import json
import pathlib
import sys

json_path = pathlib.Path(sys.argv[1])
dotted_key = sys.argv[2]
if not json_path.is_file():
    sys.exit(1)
with json_path.open('r', encoding='utf-8') as fh:
    data = json.load(fh)
value = data
for part in dotted_key.split('.'):
    if isinstance(value, dict) and part in value:
        value = value[part]
    else:
        sys.exit(2)
if value is None:
    print("null")
elif isinstance(value, bool):
    print("true" if value else "false")
else:
    print(value)
PY
}

record_phase_snapshot() {
  local phase_name="$1"
  local json_path="${PHASE_SNAPSHOTS_DIR}/${phase_name}.json"
  local json_text
  if ! json_text="$("${RECOVER_BIN}" stats --json 2>"${json_path}.stderr")"; then
    echo "[Recovery-Auto] ERROR: failed to capture phase snapshot '${phase_name}'." >&2
    sed -n '1,80p' "${json_path}.stderr" >&2 || true
    return 1
  fi
  printf '%s\n' "${json_text}" > "${json_path}"

  local session_id
  session_id="$(extract_json_field "${json_path}" "session_id" 2>/dev/null || true)"
  case "${phase_name}" in
    before_kill)
      SESSION_ID_BEFORE="${session_id:-NA}"
      ;;
    after_kill)
      SESSION_ID_AFTER_KILL="${session_id:-NA}"
      ;;
    after_recover)
      SESSION_ID_AFTER_RECOVER="${session_id:-NA}"
      ;;
    after_restart_ready)
      SESSION_ID_AFTER_RESTART_READY="${session_id:-NA}"
      ;;
  esac
  emit_lifecycle_event "${phase_name}_snapshot" "${phase_name}"
}

capture_close_phase_prekill_session_id() {
  local session_id=""
  session_id="$(printf '%s\n' "${KILL_PHASE_LINE}" | sed -n 's/.*session_id=\([0-9][0-9]*\).*/\1/p' | tail -n1)"
  if [[ -n "${session_id}" ]]; then
    SESSION_ID_BEFORE="${session_id}"
  fi
}

build_phase_snapshots_json() {
  python3 - "${PHASE_SNAPSHOTS_DIR}" <<'PY'
import json
import pathlib
import sys

root = pathlib.Path(sys.argv[1])
rows = []
for path in sorted(root.glob("*.json")):
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except Exception:
        continue
    rows.append({
        "phase": path.stem,
        "path": str(path),
        "session_id": data.get("session_id"),
        "system_state": (data.get("system_state") or {}).get("name"),
        "dirty_orphan_files": (data.get("pool") or {}).get("dirty_orphan_files"),
        "tracked_file_count": data.get("tracked_file_count"),
    })
print(json.dumps(rows, ensure_ascii=True))
PY
}

wait_for_owner_takeover_eligibility() {
  local timeout_s="${RECOVERY_AUTO_OWNER_TAKEOVER_WAIT_TIMEOUT_S:-15}"
  local start_ts now elapsed json_path json_text owner_status owner_age_ms takeover_threshold_ms takeover_eligible
  json_path="${PHASE_SNAPSHOTS_DIR}/owner_takeover_wait.json"
  start_ts="$(date +%s)"
  emit_lifecycle_event "restart_wait_owner_start" "restart"
  while true; do
    json_text="$(stats_snapshot_json)"
    if [[ -n "${json_text}" ]]; then
      printf '%s\n' "${json_text}" > "${json_path}"
      owner_status="$(extract_json_field "${json_path}" "owner.status" 2>/dev/null || true)"
      owner_age_ms="$(extract_json_field "${json_path}" "owner.heartbeat_age_ms" 2>/dev/null || true)"
      takeover_threshold_ms="$(extract_json_field "${json_path}" "owner.takeover_threshold_ms" 2>/dev/null || true)"
      takeover_eligible="$(extract_json_field "${json_path}" "owner.takeover_eligible" 2>/dev/null || true)"
      if [[ "${takeover_eligible}" == "true" ]]; then
        echo "[Recovery-Auto] Owner takeover eligible: status=${owner_status:-unknown} age_ms=${owner_age_ms:-NA} threshold_ms=${takeover_threshold_ms:-NA}"
        emit_lifecycle_event "restart_takeover_ready" "restart"
        return 0
      fi
    fi
    now="$(date +%s)"
    elapsed=$((now - start_ts))
    if (( elapsed >= timeout_s )); then
      echo "[Recovery-Auto] ERROR: owner takeover did not become eligible within ${timeout_s}s (status=${owner_status:-unknown}, age_ms=${owner_age_ms:-NA}, threshold_ms=${takeover_threshold_ms:-NA})." >&2
      return 1
    fi
    sleep 0.2
  done
}

restart_worker_and_wait_ready() {
  local restart_log="${PHASE_SNAPSHOTS_DIR}/worker_restart.log"
  local ready_marker="${PHASE_SNAPSHOTS_DIR}/worker_restart.ready"
  echo "[Recovery-Auto] Step 6b: restart worker and wait for READY..."
  if ! wait_for_owner_takeover_eligibility; then
    return 1
  fi
  emit_lifecycle_event "restart_start" "restart"
  WORKER_LOG="${restart_log}"
  rm -f "${ready_marker}"
  "${WORKER_BIN}" >"${WORKER_LOG}" 2>&1 &
  WORKER_PID="$!"
  WORKER_RESULT="running_after_recover"
  WORKER_LOG_READY_MARKER="${ready_marker}"
  (
    while true; do
      if [[ ! -e "${WORKER_LOG}" ]]; then
        sleep 0.1
        continue
      fi
      if grep -q "State transitioned to READY. System fully operational." "${WORKER_LOG}" 2>/dev/null; then
        : > "${ready_marker}"
        exit 0
      fi
      sleep 0.1
    done
  ) &
  if ! wait_for_ready; then
    unset WORKER_LOG_READY_MARKER
    return 1
  fi
  unset WORKER_LOG_READY_MARKER
  emit_lifecycle_event "restart_ready" "restart"
  record_phase_snapshot "after_restart_ready"
  return 0
}

wait_for_ready() {
  local timeout_s=10
  local start_ts now elapsed stats state
  start_ts="$(date +%s)"
  while true; do
    if ! kill -0 "${WORKER_PID}" >/dev/null 2>&1; then
      set +e
      wait "${WORKER_PID}" 2>/dev/null
      WORKER_WAIT_RC=$?
      set -e
      WORKER_PID=""
      WORKER_RESULT="exited_before_ready"
      echo "[Recovery-Auto] ERROR: worker exited before reaching READY." >&2
      tail -n 120 "${WORKER_LOG}" >&2 || true
      return 1
    fi
    if grep -q "Invalid Magic Number" "${WORKER_LOG}" 2>/dev/null; then
      WORKER_RESULT="startup_invalid_magic"
      echo "[Recovery-Auto] ERROR: worker reported invalid magic during startup." >&2
      tail -n 120 "${WORKER_LOG}" >&2 || true
      return 1
    fi
    if [[ -n "${WORKER_LOG_READY_MARKER:-}" && ! -f "${WORKER_LOG_READY_MARKER}" ]]; then
      sleep 0.1
      continue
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
      WORKER_RESULT="ready"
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

extract_write_phase_observation() {
  local json_text="$1"
  python3 - "${TARGET_FILE}" "${json_text}" <<'PY'
import json
import sys

target = sys.argv[1]
raw = sys.argv[2].strip()
if not raw:
    print("invalid_json")
    sys.exit(0)
try:
    payload = json.loads(raw)
except Exception:
    print("invalid_json")
    sys.exit(0)

for row in payload.get("tracked_files") or []:
    if str(row.get("filename") or "") != target:
        continue
    file_size = int(row.get("file_size") or 0)
    sync_req = int(row.get("sync_request_seq") or 0)
    sync_ack = int(row.get("sync_ack_seq") or 0)
    if file_size == 0 and sync_req == 0 and sync_ack == 0:
        print(f"tracked_prewrite|file_size={file_size} sync_req={sync_req} sync_ack={sync_ack}")
    elif file_size > 0 and sync_req == 0:
        print(f"write_active|file_size={file_size} sync_req={sync_req} sync_ack={sync_ack}")
    else:
        print(f"tracked_postwrite|file_size={file_size} sync_req={sync_req} sync_ack={sync_ack}")
    break
else:
    print("not_found")
PY
}

wait_for_write_phase() {
  local timeout_s="${RECOVERY_AUTO_WRITE_GATE_TIMEOUT_S:-20}"
  local start_ts now elapsed json_text observed marker line
  start_ts="$(date +%s)"
  while true; do
    json_text="$(stats_snapshot_json)"
    observed="$(extract_write_phase_observation "${json_text}")"
    if [[ "${observed}" == write_active\|* ]]; then
      marker="${observed%%|*}"
      line="${observed#*|}"
      KILL_PHASE_GATE_OK=1
      KILL_PHASE_MARKER="${marker}"
      KILL_PHASE_LINE="${line}"
      echo "__KILL_PHASE_GATE_OK=${KILL_PHASE_GATE_OK}"
      echo "__KILL_PHASE_MARKER=${KILL_PHASE_MARKER}"
      echo "[Recovery-Auto] Write phase observed: ${KILL_PHASE_LINE}"
      return 0
    fi
    if [[ "${observed}" == tracked_postwrite\|* ]]; then
      KILL_PHASE_MARKER="write_window_missed"
      KILL_PHASE_LINE="${observed#*|}"
      echo "[Recovery-Auto] ERROR: target file reached sync boundary before write-phase kill gate fired (${KILL_PHASE_LINE})." >&2
      return 1
    fi
    if [[ -n "${DD_PID}" ]] && ! kill -0 "${DD_PID}" >/dev/null 2>&1; then
      set +e
      wait "${DD_PID}" 2>/dev/null
      DD_WAIT_RC=$?
      set -e
      DD_PID=""
      DD_RESULT="exited_before_write_phase"
      KILL_PHASE_MARKER="dd_exited_before_write"
      echo "[Recovery-Auto] ERROR: dd exited before write phase was observed." >&2
      return 1
    fi
    if ! kill -0 "${WORKER_PID}" >/dev/null 2>&1; then
      set +e
      wait "${WORKER_PID}" 2>/dev/null
      WORKER_WAIT_RC=$?
      set -e
      WORKER_PID=""
      WORKER_RESULT="exited_before_write_phase"
      KILL_PHASE_MARKER="worker_exited_before_write"
      echo "[Recovery-Auto] ERROR: worker exited before write phase was observed." >&2
      tail -n 120 "${WORKER_LOG}" >&2 || true
      return 1
    fi
    now="$(date +%s)"
    elapsed=$((now - start_ts))
    if (( elapsed >= timeout_s )); then
      KILL_PHASE_MARKER="write_timeout"
      KILL_PHASE_LINE="${observed}"
      echo "[Recovery-Auto] ERROR: write phase not observed within ${timeout_s}s." >&2
      echo "[Recovery-Auto] Last write-phase observation: ${observed}" >&2
      return 1
    fi
    sleep 0.05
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
  set +e
  wait "${pid}" 2>/dev/null
  WAIT_FOR_PID_LAST_RC=$?
  set -e
  return 0
}

extract_barrier_phase_observation() {
  local line=""
  line="$(grep -F "${TARGET_FILE}" "${WORKER_LOG}" 2>/dev/null | grep -E 'phase=fsync_precheck|phase=fsync_ack|\[Upload\]\[FSYNC\] Syncing' | tail -n1 || true)"
  if [[ -z "${line}" ]]; then
    return 1
  fi

  if [[ "${line}" == *"phase=fsync_precheck"* ]]; then
    printf 'fsync_precheck|%s\n' "${line}"
  elif [[ "${line}" == *"phase=fsync_ack"* ]]; then
    printf 'fsync_ack|%s\n' "${line}"
  else
    printf 'fsync_syncing|%s\n' "${line}"
  fi
}

extract_close_phase_observation() {
  local line=""
  line="$(grep -F "${TARGET_FILE}" "${DD_LOG}" 2>/dev/null | grep -F 'phase=before_wait_file_close_ack' | tail -n1 || true)"
  if [[ -n "${line}" ]]; then
    printf 'shim_close_wait_ack|%s\n' "${line}"
    return 0
  fi

  line="$(grep -F "${TARGET_FILE}" "${WORKER_LOG}" 2>/dev/null | grep -F '[Upload][FILE_CLOSE] Syncing' | tail -n1 || true)"
  if [[ -n "${line}" ]]; then
    printf 'file_close_syncing|%s\n' "${line}"
    return 0
  fi

  return 1
}

wait_for_barrier_phase() {
  local timeout_s="${RECOVERY_AUTO_BARRIER_GATE_TIMEOUT_S:-30}"
  local start_ts now elapsed observed marker line
  start_ts="$(date +%s)"
  while true; do
    observed="$(extract_barrier_phase_observation || true)"
    if [[ -n "${observed}" ]]; then
      marker="${observed%%|*}"
      line="${observed#*|}"
      KILL_PHASE_GATE_OK=1
      KILL_PHASE_MARKER="${marker}"
      KILL_PHASE_LINE="${line}"
      echo "__KILL_PHASE_GATE_OK=${KILL_PHASE_GATE_OK}"
      echo "__KILL_PHASE_MARKER=${KILL_PHASE_MARKER}"
      echo "[Recovery-Auto] Barrier phase observed: ${KILL_PHASE_MARKER}"
      return 0
    fi
    if [[ -n "${DD_PID}" ]] && ! kill -0 "${DD_PID}" >/dev/null 2>&1; then
      set +e
      wait "${DD_PID}" 2>/dev/null
      DD_WAIT_RC=$?
      set -e
      DD_PID=""
      DD_RESULT="exited_before_barrier"
      KILL_PHASE_MARKER="dd_exited_before_barrier"
      echo "[Recovery-Auto] ERROR: dd exited before barrier phase was observed." >&2
      return 1
    fi
    if ! kill -0 "${WORKER_PID}" >/dev/null 2>&1; then
      set +e
      wait "${WORKER_PID}" 2>/dev/null
      WORKER_WAIT_RC=$?
      set -e
      WORKER_PID=""
      WORKER_RESULT="exited_before_barrier"
      KILL_PHASE_MARKER="worker_exited_before_barrier"
      echo "[Recovery-Auto] ERROR: worker exited before barrier phase was observed." >&2
      tail -n 120 "${WORKER_LOG}" >&2 || true
      return 1
    fi
    now="$(date +%s)"
    elapsed=$((now - start_ts))
    if (( elapsed >= timeout_s )); then
      KILL_PHASE_MARKER="barrier_timeout"
      echo "[Recovery-Auto] ERROR: barrier phase not observed within ${timeout_s}s." >&2
      tail -n 120 "${WORKER_LOG}" >&2 || true
      return 1
    fi
    sleep 0.1
  done
}

wait_for_close_phase() {
  local timeout_s="${RECOVERY_AUTO_CLOSE_GATE_TIMEOUT_S:-30}"
  local start_ts now elapsed observed marker line
  start_ts="$(date +%s)"
  while true; do
    observed="$(extract_close_phase_observation || true)"
    if [[ -n "${observed}" ]]; then
      marker="${observed%%|*}"
      line="${observed#*|}"
      KILL_PHASE_GATE_OK=1
      KILL_PHASE_MARKER="${marker}"
      KILL_PHASE_LINE="${line}"
      echo "__KILL_PHASE_GATE_OK=${KILL_PHASE_GATE_OK}"
      echo "__KILL_PHASE_MARKER=${KILL_PHASE_MARKER}"
      echo "[Recovery-Auto] Close phase observed: ${KILL_PHASE_MARKER}"
      return 0
    fi
    if [[ -n "${DD_PID}" ]] && ! kill -0 "${DD_PID}" >/dev/null 2>&1; then
      set +e
      wait "${DD_PID}" 2>/dev/null
      DD_WAIT_RC=$?
      set -e
      DD_PID=""
      DD_RESULT="exited_before_close"
      KILL_PHASE_MARKER="dd_exited_before_close"
      echo "[Recovery-Auto] ERROR: dd exited before close phase was observed." >&2
      tail -n 120 "${DD_LOG}" >&2 || true
      return 1
    fi
    if ! kill -0 "${WORKER_PID}" >/dev/null 2>&1; then
      set +e
      wait "${WORKER_PID}" 2>/dev/null
      WORKER_WAIT_RC=$?
      set -e
      WORKER_PID=""
      WORKER_RESULT="exited_before_close"
      KILL_PHASE_MARKER="worker_exited_before_close"
      echo "[Recovery-Auto] ERROR: worker exited before close phase was observed." >&2
      tail -n 120 "${WORKER_LOG}" >&2 || true
      return 1
    fi
    now="$(date +%s)"
    elapsed=$((now - start_ts))
    if (( elapsed >= timeout_s )); then
      KILL_PHASE_MARKER="close_timeout"
      echo "[Recovery-Auto] ERROR: close phase not observed within ${timeout_s}s." >&2
      tail -n 120 "${DD_LOG}" >&2 || true
      tail -n 120 "${WORKER_LOG}" >&2 || true
      return 1
    fi
    sleep 0.1
  done
}

kill_worker_for_phase() {
  local phase="$1"
  if [[ -z "${WORKER_PID}" ]]; then
    WORKER_RESULT="missing_before_kill_${phase}"
    return 1
  fi
  if ! kill -0 "${WORKER_PID}" >/dev/null 2>&1; then
    set +e
    wait "${WORKER_PID}" 2>/dev/null
    WORKER_WAIT_RC=$?
    set -e
    WORKER_PID=""
    WORKER_RESULT="exited_before_kill_${phase}"
    return 1
  fi
  KILL_PHASE_TRIGGERED="${phase}"
  WORKER_KILL_SIGNAL_SENT=1
  kill -9 "${WORKER_PID}" >/dev/null 2>&1 || true
  set +e
  wait "${WORKER_PID}" 2>/dev/null
  WORKER_WAIT_RC=$?
  set -e
  WORKER_PID=""
  WORKER_RESULT="killed_${phase}"
  echo "__KILL_PHASE_TRIGGERED=${KILL_PHASE_TRIGGERED}"
  echo "__WORKER_WAIT_RC=${WORKER_WAIT_RC}"
  sleep 0.5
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
  local bucket object_key endpoint access_key secret_key output excerpt rc
  bucket="$(effective_s3_bucket verify)"
  object_key="$(effective_object_key verify)"
  endpoint="$(effective_s3_endpoint verify)"
  access_key="$(effective_s3_access_key verify)"
  secret_key="$(effective_s3_secret_key verify)"
  record_fault_triggered verify

  if command -v aws >/dev/null 2>&1; then
    set +e
    output="$(AWS_ACCESS_KEY_ID="${access_key}" \
      AWS_SECRET_ACCESS_KEY="${secret_key}" \
      AWS_DEFAULT_REGION="${S3_REGION:-us-east-1}" \
        aws --endpoint-url "${endpoint}" s3api head-object \
          --bucket "${bucket}" \
          --key "${object_key}" 2>&1)"
    rc=$?
    set -e
    if [[ "${rc}" -ne 0 ]]; then
      excerpt="$(extract_output_excerpt "${output}")"
      record_fault_observation verify "head-object failed rc=${rc} excerpt=${excerpt}"
      printf '%s\n' "${output}" >&2
      echo "[Recovery-Auto] ERROR: head-object failed for s3://${bucket}/${object_key} via ${endpoint}." >&2
      return 1
    fi
    OBJECT_EXISTS_OK=1
    echo "[Recovery-Auto] Verified S3 object via awscli: s3://${bucket}/${object_key}"
    return 0
  fi

  if command -v curl >/dev/null 2>&1; then
    set +e
    output="$(curl -fsS -I "${endpoint}/${bucket}/${object_key}" 2>&1)"
    rc=$?
    set -e
    if [[ "${rc}" -ne 0 ]]; then
      excerpt="$(extract_output_excerpt "${output}")"
      record_fault_observation verify "curl-head failed rc=${rc} excerpt=${excerpt}"
      printf '%s\n' "${output}" >&2
      echo "[Recovery-Auto] ERROR: curl HEAD failed for ${endpoint}/${bucket}/${object_key}." >&2
      return 1
    fi
    OBJECT_EXISTS_OK=1
    echo "[Recovery-Auto] Verified S3 object via curl HEAD: ${endpoint}/${bucket}/${object_key}"
    return 0
  fi

  echo "[Recovery-Auto] ERROR: neither awscli nor curl is available for S3 object verification." >&2
  return 1
}

delete_s3_object() {
  local bucket object_key endpoint access_key secret_key output rc
  bucket="$(effective_s3_bucket cleanup)"
  object_key="$(effective_object_key cleanup)"
  endpoint="$(effective_s3_endpoint cleanup)"
  access_key="$(effective_s3_access_key cleanup)"
  secret_key="$(effective_s3_secret_key cleanup)"

  if ! command -v aws >/dev/null 2>&1; then
    echo "[Recovery-Auto] ERROR: RECOVERY_AUTO_CLEANUP_S3=1 requires awscli for authenticated delete-object." >&2
    return 1
  fi

  set +e
  output="$(AWS_ACCESS_KEY_ID="${access_key}" \
    AWS_SECRET_ACCESS_KEY="${secret_key}" \
    AWS_DEFAULT_REGION="${S3_REGION:-us-east-1}" \
      aws --endpoint-url "${endpoint}" s3api delete-object \
        --bucket "${bucket}" \
        --key "${object_key}" 2>&1)"
  rc=$?
  set -e
  if [[ "${rc}" -ne 0 ]]; then
    printf '%s\n' "${output}" >&2
    echo "[Recovery-Auto] ERROR: delete-object failed for s3://${bucket}/${object_key}." >&2
    return 1
  fi

  echo "[Recovery-Auto] Deleted S3 object via awscli: s3://${bucket}/${object_key}"
}

fetch_s3_content_length() {
  local bucket object_key endpoint access_key secret_key content_length output excerpt rc
  bucket="$(effective_s3_bucket verify)"
  object_key="$(effective_object_key verify)"
  endpoint="$(effective_s3_endpoint verify)"
  access_key="$(effective_s3_access_key verify)"
  secret_key="$(effective_s3_secret_key verify)"
  record_fault_triggered verify

  if command -v aws >/dev/null 2>&1; then
    set +e
    output="$(AWS_ACCESS_KEY_ID="${access_key}" \
      AWS_SECRET_ACCESS_KEY="${secret_key}" \
      AWS_DEFAULT_REGION="${S3_REGION:-us-east-1}" \
      aws --endpoint-url "${endpoint}" s3api head-object \
        --bucket "${bucket}" \
        --key "${object_key}" \
        --query ContentLength \
        --output text 2>&1)"
    rc=$?
    set -e
    if [[ "${rc}" -ne 0 ]]; then
      excerpt="$(extract_output_excerpt "${output}")"
      record_fault_observation verify "head-object-content-length failed rc=${rc} excerpt=${excerpt}"
      printf '%s\n' "${output}" >&2
      return 1
    fi
    content_length="${output}"
  elif command -v curl >/dev/null 2>&1; then
    set +e
    output="$(curl -fsS -I "${endpoint}/${bucket}/${object_key}" 2>&1)"
    rc=$?
    set -e
    if [[ "${rc}" -ne 0 ]]; then
      excerpt="$(extract_output_excerpt "${output}")"
      record_fault_observation verify "curl-content-length failed rc=${rc} excerpt=${excerpt}"
      printf '%s\n' "${output}" >&2
      return 1
    fi
    content_length="$(printf '%s\n' "${output}" \
      | tr -d '\r' \
      | awk -F': *' 'tolower($1)=="content-length" {print $2}' \
      | tail -n1)"
  else
    echo "[Recovery-Auto] ERROR: neither awscli nor curl is available for content-length verification." >&2
    return 1
  fi

  if [[ ! "${content_length}" =~ ^[0-9]+$ ]]; then
    record_fault_observation verify "invalid content-length='${content_length}'"
    echo "[Recovery-Auto] ERROR: invalid content-length from object store: '${content_length}'." >&2
    return 1
  fi
  printf '%s\n' "${content_length}"
}

download_s3_object() {
  local dest_path="$1"
  local bucket object_key endpoint access_key secret_key output excerpt rc
  bucket="$(effective_s3_bucket verify)"
  object_key="$(effective_object_key verify)"
  endpoint="$(effective_s3_endpoint verify)"
  access_key="$(effective_s3_access_key verify)"
  secret_key="$(effective_s3_secret_key verify)"
  record_fault_triggered verify

  if command -v aws >/dev/null 2>&1; then
    set +e
    output="$(AWS_ACCESS_KEY_ID="${access_key}" \
      AWS_SECRET_ACCESS_KEY="${secret_key}" \
      AWS_DEFAULT_REGION="${S3_REGION:-us-east-1}" \
        aws --endpoint-url "${endpoint}" s3 cp \
          "s3://${bucket}/${object_key}" \
          "${dest_path}" 2>&1)"
    rc=$?
    set -e
    if [[ "${rc}" -ne 0 ]]; then
      excerpt="$(extract_output_excerpt "${output}")"
      record_fault_observation verify "download failed rc=${rc} excerpt=${excerpt}"
      printf '%s\n' "${output}" >&2
      return 1
    fi
    return 0
  fi

  if command -v curl >/dev/null 2>&1; then
    set +e
    output="$(curl -fsS "${endpoint}/${bucket}/${object_key}" -o "${dest_path}" 2>&1)"
    rc=$?
    set -e
    if [[ "${rc}" -ne 0 ]]; then
      excerpt="$(extract_output_excerpt "${output}")"
      record_fault_observation verify "curl-download failed rc=${rc} excerpt=${excerpt}"
      printf '%s\n' "${output}" >&2
      return 1
    fi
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
    CONTENT_LENGTH_MATCH=0
    CONTENT_HASH_MATCH=0
    CONTENT_ASSERT_OK=0
    echo "__CONTENT_LENGTH_MATCH=0"
    echo "__CONTENT_HASH_MATCH=0"
    echo "__CONTENT_ASSERT_OK=0"
    echo "[Recovery-Auto] ERROR: expected source file missing: ${expected_path}" >&2
    return 1
  fi

  expected_len="$(wc -c < "${expected_path}" | tr -d '[:space:]')"
  recovered_len="$(fetch_s3_content_length)"
  CONTENT_LENGTH_EXPECTED="${expected_len}"
  CONTENT_LENGTH_RECOVERED="${recovered_len}"
  echo "__CONTENT_LENGTH_EXPECTED=${expected_len}"
  echo "__CONTENT_LENGTH_RECOVERED=${recovered_len}"
  if [[ "${expected_len}" != "${recovered_len}" ]]; then
    CONTENT_LENGTH_MATCH=0
    CONTENT_HASH_MATCH=0
    CONTENT_ASSERT_OK=0
    echo "__CONTENT_LENGTH_MATCH=0"
    echo "__CONTENT_HASH_MATCH=0"
    echo "__CONTENT_ASSERT_OK=0"
    echo "[Recovery-Auto] ERROR: recovered object length mismatch (expected=${expected_len}, recovered=${recovered_len})." >&2
    return 1
  fi
  CONTENT_LENGTH_MATCH=1
  echo "__CONTENT_LENGTH_MATCH=1"

  rm -f "${recovered_path}" || true
  download_s3_object "${recovered_path}"
  expected_hash="$(sha256_file "${expected_path}")"
  recovered_hash="$(sha256_file "${recovered_path}")"
  CONTENT_HASH_EXPECTED="${expected_hash}"
  CONTENT_HASH_RECOVERED="${recovered_hash}"
  echo "__CONTENT_HASH_EXPECTED=${expected_hash}"
  echo "__CONTENT_HASH_RECOVERED=${recovered_hash}"
  if [[ "${expected_hash}" != "${recovered_hash}" ]]; then
    CONTENT_HASH_MATCH=0
    CONTENT_ASSERT_OK=0
    echo "__CONTENT_HASH_MATCH=0"
    echo "__CONTENT_ASSERT_OK=0"
    echo "[Recovery-Auto] ERROR: recovered object hash mismatch." >&2
    return 1
  fi

  CONTENT_HASH_MATCH=1
  CONTENT_ASSERT_OK=1
  echo "__CONTENT_HASH_MATCH=1"
  echo "__CONTENT_ASSERT_OK=1"
  echo "__CONTENT_ASSERTION_PASSED=1"
  echo "[Recovery-Auto] 内容一致性校验通过"
}

require_env S3_ENDPOINT
require_env S3_ACCESS_KEY
require_env S3_SECRET_KEY

if [[ "${RECOVERY_AUTO_EXPECTED_FAULT_SMOKE_STUB:-0}" == "1" ]]; then
  if [[ "${FAULT_ACTIVE}" != "1" ]]; then
    echo "[Recovery-Auto] ERROR: RECOVERY_AUTO_EXPECTED_FAULT_SMOKE_STUB=1 requires RECOVERY_AUTO_FAULT_MODE to be active." >&2
    exit 1
  fi
  FAULT_TRIGGERED=1
  FAULT_MATCH_OK=1
  FAULT_OBSERVED_STAGE="${FAULT_STAGE}"
  FAULT_DETAIL="stub_expected_${FAULT_STAGE}_fault"
  if [[ "${FAULT_STAGE}" == "recover" ]]; then
    RECOVER_RESULT="expected_fault"
    RECOVER_RC=1
  else
    RECOVER_RESULT="success"
    RECOVER_RC=0
  fi
  echo "__FAULT_TRIGGERED=${FAULT_TRIGGERED}"
  echo "__FAULT_OBSERVED_STAGE=${FAULT_OBSERVED_STAGE}"
  echo "__FAULT_DETAIL=${FAULT_DETAIL}"
  echo "__FAULT_MATCH_OK=${FAULT_MATCH_OK}"
  echo "__RECOVERY_AUTO_EXPECTED_FAULT_SMOKE_STUB=1"
  echo "[Recovery-Auto] PASS"
  trap - EXIT
  on_exit 0
  exit 0
fi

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

if fault_active_for_stage runtime; then
  if preflight_runtime_netem_fault; then
    :
  else
    rc=$?
    if [[ "${rc}" -eq 77 ]]; then
      echo "__SKIP_EXTERNAL=1"
      echo "__SKIP_STEP=runtime_netem_preflight"
    fi
    exit "${rc}"
  fi
fi

echo "[Recovery-Auto] Step 1: reset SHM..."
rm -f "${SHM_OBJECT_PATH}" || true

echo "[Recovery-Auto] Step 2: launch worker..."
"${WORKER_BIN}" >"${WORKER_LOG}" 2>&1 &
WORKER_PID="$!"
WORKER_RESULT="running"

echo "[Recovery-Auto] Step 3: wait for READY..."
wait_for_ready
emit_lifecycle_event "worker_ready" "boot"

echo "[Recovery-Auto] Step 4: start active write (dd)..."
emit_lifecycle_event "write_start" "write"
rm -f "${DD_LOG}" || true
rm -f "${WRITE_PAYLOAD_FIFO}" || true
mkfifo "${WRITE_PAYLOAD_FIFO}"
dd_args=(if=/dev/zero of="${TARGET_FILE}")
if [[ "${RECOVERY_AUTO_KILL_PHASE}" == "write" ]]; then
  dd_args+=(bs=4K "count=$((RECOVERY_AUTO_DD_COUNT_MB * 256))")
else
  dd_args+=(bs=1M "count=${RECOVERY_AUTO_DD_COUNT_MB}")
fi
dd_args[0]="if=${WRITE_PAYLOAD_FIFO}"
# FIFO reads may return short blocks; keep dd count semantics tied to full blocks.
dd_args+=(iflag=fullblock)
if [[ "${RECOVERY_AUTO_KILL_PHASE}" == "barrier" ]]; then
  dd_args+=(conv=fsync)
fi
dd_env=(LD_PRELOAD="${SHIM_LIB}")
if [[ "${RECOVERY_AUTO_KILL_PHASE}" == "close" || "${FAULT_STAGE}" == "runtime" ]]; then
  dd_env+=(TACHYON_SHIM_CLOSE_TRACE=1)
fi
write_deterministic_bytes "${WRITE_PAYLOAD_FIFO}" "$((RECOVERY_AUTO_DD_COUNT_MB * 1024 * 1024))" 1 >>"${DD_LOG}" 2>&1 &
PAYLOAD_WRITER_PID="$!"
env "${dd_env[@]}" dd "${dd_args[@]}" >"${DD_LOG}" 2>&1 &
DD_PID="$!"
DD_RESULT="running"

echo "[Recovery-Auto] Step 5: wait for requested kill phase then kill worker..."
case "${RECOVERY_AUTO_KILL_PHASE}" in
  write)
    echo "[Recovery-Auto] Step 5b: wait for write phase..."
    wait_for_write_phase
    ;;
  barrier)
    echo "[Recovery-Auto] Step 5b: wait for barrier phase..."
    wait_for_barrier_phase
    ;;
  close)
    echo "[Recovery-Auto] Step 5b: wait for close phase..."
    wait_for_close_phase
    ;;
esac
if fault_active_for_stage runtime; then
  echo "[Recovery-Auto] Step 5c: apply runtime netem fault..."
  emit_lifecycle_event "fault_apply_start" "runtime"
  if apply_runtime_netem_fault; then
    :
  else
    rc=$?
    if [[ "${rc}" -eq 77 ]]; then
      echo "__SKIP_EXTERNAL=1"
      echo "__SKIP_STEP=runtime_netem_apply"
    fi
    exit "${rc}"
  fi
  emit_lifecycle_event "fault_apply_done" "runtime"
  if ! wait_for_runtime_fault_effect; then
    clear_runtime_netem_fault >/dev/null 2>&1 || true
    echo "[Recovery-Auto] ERROR: runtime netem fault did not produce an observable app-side effect." >&2
    exit 1
  fi
fi
if [[ "${RECOVERY_AUTO_KILL_PHASE}" == "close" ]]; then
  capture_close_phase_prekill_session_id
else
  record_phase_snapshot "before_kill"
fi
kill_worker_for_phase "${RECOVERY_AUTO_KILL_PHASE}"
emit_lifecycle_event "kill_done" "${RECOVERY_AUTO_KILL_PHASE}"
clear_runtime_netem_fault >/dev/null 2>&1 || true
record_phase_snapshot "after_kill"

dd_barrier_timeout_s="${RECOVERY_AUTO_DD_BARRIER_TIMEOUT_S:-10}"
emit_lifecycle_event "dd_barrier_start" "barrier"
if [[ -n "${DD_PID}" ]]; then
  if kill -0 "${DD_PID}" >/dev/null 2>&1; then
    kill -TERM "${DD_PID}" >/dev/null 2>&1 || true
    if wait_for_pid_exit_with_timeout "${DD_PID}" "${dd_barrier_timeout_s}"; then
      DD_BARRIER_APPLIED=1
      DD_WAIT_RC="${WAIT_FOR_PID_LAST_RC}"
      if [[ "${DD_RESULT}" == "running" ]]; then
        DD_RESULT="terminated_for_recovery_barrier"
      fi
      DD_PID=""
    else
      DD_ALIVE_BEFORE_RECOVER=1
      DD_RESULT="barrier_timeout"
    fi
  else
    set +e
    wait "${DD_PID}" 2>/dev/null
    DD_WAIT_RC=$?
    set -e
    DD_BARRIER_APPLIED=1
    DD_RESULT="exited_before_barrier_signal"
    DD_PID=""
  fi
else
  DD_BARRIER_APPLIED=1
  if [[ "${DD_RESULT}" == "not_started" ]]; then
    DD_RESULT="not_running"
  fi
fi
emit_lifecycle_event "dd_barrier_done" "barrier"
echo "__DD_BARRIER_APPLIED=${DD_BARRIER_APPLIED}"
echo "__DD_ALIVE_BEFORE_RECOVER=${DD_ALIVE_BEFORE_RECOVER}"
echo "__DD_WAIT_RC=${DD_WAIT_RC}"
if (( DD_ALIVE_BEFORE_RECOVER == 1 )); then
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

RECOVER_RESULT="running"
emit_lifecycle_event "recover_start" "recover"
if run_recover_orphans; then
  recover_call_rc=0
else
  recover_call_rc=$?
fi
emit_lifecycle_event "recover_done" "recover"
recover_output="${RECOVER_OUTPUT}"
printf '%s
' "${recover_output}"
if [[ "${recover_call_rc}" -ne 0 ]]; then
  if fault_active_for_stage recover; then
    RECOVER_RESULT="expected_fault"
    echo "[Recovery-Auto] Expected recover-stage fault observed; skipping object verification."
    echo "[Recovery-Auto] PASS"
    trap - EXIT
    on_exit 0
    exit 0
  fi
  RECOVER_RESULT="failed"
  echo "[Recovery-Auto] ERROR: recover-orphans failed (rc=${RECOVER_RC})." >&2
  exit 1
fi
RECOVER_RESULT="success"
record_phase_snapshot "after_recover"
if fault_active_for_stage recover; then
  FAULT_OBSERVED_STAGE='recover'
  FAULT_DETAIL='recover-orphans unexpectedly succeeded under fault mode'
  FAULT_MATCH_OK=0
  echo "__FAULT_OBSERVED_STAGE=${FAULT_OBSERVED_STAGE}"
  echo "__FAULT_DETAIL=${FAULT_DETAIL}"
  echo "__FAULT_MATCH_OK=${FAULT_MATCH_OK}"
  echo "[Recovery-Auto] ERROR: recover-stage fault mode expected failure, but recover-orphans succeeded." >&2
  exit 1
fi
expected_source_len="$(printf '%s
' "${recover_output}" | sed -n 's/.*expected_size=\([0-9][0-9]*\).*/\1/p' | tail -n1)"
if [[ ! "${expected_source_len}" =~ ^[0-9]+$ ]] || (( expected_source_len <= 0 )); then
  expected_source_len="$(printf '%s
' "${recover_output}" | sed -n 's/.*Recovered orphan file: .* (\([0-9][0-9]*\) bytes).*/\1/p' | tail -n1)"
fi
if [[ ! "${expected_source_len}" =~ ^[0-9]+$ ]] || (( expected_source_len <= 0 )); then
  echo "[Recovery-Auto] ERROR: unable to derive expected source length from recover-orphans output." >&2
  exit 1
fi
write_deterministic_bytes "${EXPECTED_SOURCE_FILE}" "${expected_source_len}"
expected_source_len_actual="$(wc -c < "${EXPECTED_SOURCE_FILE}" | tr -d '[:space:]')"
if [[ "${expected_source_len_actual}" != "${expected_source_len}" ]]; then
  echo "[Recovery-Auto] ERROR: expected source file length mismatch (expected=${expected_source_len}, actual=${expected_source_len_actual})." >&2
  exit 1
fi
echo "__EXPECTED_SOURCE_LENGTH=${expected_source_len_actual}"
emit_lifecycle_event "verify_start" "verify"
if ! verify_s3_object_exists; then
  emit_lifecycle_event "verify_done" "verify"
  if fault_active_for_stage verify; then
    echo "[Recovery-Auto] Expected verify-stage fault observed; skipping content verification."
    echo "[Recovery-Auto] PASS"
    trap - EXIT
    on_exit 0
    exit 0
  fi
  exit 1
fi
if ! verify_recovered_content_matches_expected "${EXPECTED_SOURCE_FILE}" "${RECOVERED_OBJECT_FILE}"; then
  emit_lifecycle_event "verify_done" "verify"
  if fault_active_for_stage verify; then
    echo "[Recovery-Auto] Expected verify-stage fault observed during content verification."
    echo "[Recovery-Auto] PASS"
    trap - EXIT
    on_exit 0
    exit 0
  fi
  exit 1
fi
emit_lifecycle_event "verify_done" "verify"
if fault_active_for_stage verify; then
  FAULT_OBSERVED_STAGE='verify'
  FAULT_DETAIL='verify unexpectedly succeeded under fault mode'
  FAULT_MATCH_OK=0
  echo "__FAULT_OBSERVED_STAGE=${FAULT_OBSERVED_STAGE}"
  echo "__FAULT_DETAIL=${FAULT_DETAIL}"
  echo "__FAULT_MATCH_OK=${FAULT_MATCH_OK}"
  echo "[Recovery-Auto] ERROR: verify-stage fault mode expected failure, but object verification succeeded." >&2
  exit 1
fi
if ! restart_worker_and_wait_ready; then
  echo "[Recovery-Auto] ERROR: worker restart after recover did not reach READY." >&2
  exit 1
fi
if [[ "${RECOVERY_AUTO_CLEANUP_S3}" == "1" ]]; then
  delete_s3_object
fi

echo "__CROSS_SESSION_RW_BOUNDARY_OK=1"
echo "__RECOVERY_AUTO_MARKER_OK=1"
echo "[Recovery-Auto] PASS"
