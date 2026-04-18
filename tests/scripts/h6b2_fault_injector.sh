#!/usr/bin/env bash
set -u -o pipefail
set +e

RUN_DIR="${1:-${H6B2_RUN_DIR:-}}"
if [[ -z "${RUN_DIR}" ]]; then
  echo '[H6B2-FAULT] ERROR: run_dir argument is required.' >&2
  exit 2
fi

WORKER_PID_FILE="${RUN_DIR}/worker.pid"
HEARTBEAT_LOG="${RUN_DIR}/heartbeat.log"
STATUS_FILE="${RUN_DIR}/status.env"
WATCHDOG_STATUS_FILE="${RUN_DIR}/watchdog.status.env"
FAULT_STATUS_FILE="${RUN_DIR}/fault_injection.status.env"
TIMEOUT_SEC="${H6B2_FAULT_INJECT_TIMEOUT_SEC:-120}"
POLL_SEC="${H6B2_FAULT_INJECT_POLL_SEC:-1}"
MODE="${H6B2_FAULT_INJECT_MODE:-${SCENARIO_INJECTOR_MODE:-kill_worker}}"
FAULT_CLASS='none'
FAULT_STAGE='none'
FAULT_HINT='NONE'
FAULT_TARGET_ENDPOINT='NONE'
FAULT_TARGET_BUCKET='NONE'
FAULT_TARGET_OBJECT_KEY='NONE'
FAULT_CREDENTIALS_OVERRIDE=0
NETEM_BEHAVIOR='NONE'
NETEM_TARGET_HOST='NONE'
NETEM_TARGET_IP='NONE'
NETEM_TARGET_PORT='NONE'
NETEM_DEVICE='NONE'
NETEM_SUPPORTED=0

read_kv_file() {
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

preflight_runtime_netem() {
  local endpoint parsed host port resolved_ip rc qdisc_state probe_detail

  FAULT_CLASS='network'
  FAULT_STAGE='runtime'
  FAULT_HINT='tc_netem_runtime_blackhole'
  NETEM_BEHAVIOR='blackhole'
  FAULT_TARGET_ENDPOINT="${H6B2_FAULT_ENDPOINT:-${S3_ENDPOINT:-http://127.0.0.1:4566}}"
  endpoint="${FAULT_TARGET_ENDPOINT}"

  if ! command -v tc >/dev/null 2>&1; then
    reason='tc_not_available'
    return 77
  fi

  parsed="$(parse_endpoint_host_port "${endpoint}" 2>/dev/null)" || {
    reason="invalid_fault_endpoint:${endpoint}"
    return 77
  }
  NETEM_TARGET_HOST="$(printf '%s\n' "${parsed}" | sed -n '1p')"
  NETEM_TARGET_PORT="$(printf '%s\n' "${parsed}" | sed -n '2p')"
  if [[ -z "${NETEM_TARGET_HOST}" || ! "${NETEM_TARGET_PORT}" =~ ^[0-9]+$ ]]; then
    reason="invalid_fault_endpoint:${endpoint}"
    return 77
  fi

  resolved_ip="$(resolve_loopback_ipv4 "${NETEM_TARGET_HOST}" "${NETEM_TARGET_PORT}" 2>/dev/null)"
  rc=$?
  case "${rc}" in
    0)
      NETEM_TARGET_IP="${resolved_ip}"
      NETEM_DEVICE='lo'
      NETEM_SUPPORTED=1
      reason='runtime_netem_ready_for_recovery_auto'
      return 0
      ;;
    2)
      NETEM_TARGET_IP="${resolved_ip:-NONE}"
      reason='runtime_netem_requires_loopback_s3_endpoint'
      return 77
      ;;
    *)
      reason="runtime_netem_target_resolution_failed:${NETEM_TARGET_HOST}:${NETEM_TARGET_PORT}"
      return 77
      ;;
  esac

  qdisc_state="$(tc qdisc show dev "${NETEM_DEVICE}" 2>&1 | tr '\n' ';' | sed 's/;*$//')"
  if [[ -z "${qdisc_state}" ]]; then
    reason="runtime_netem_qdisc_query_empty:${NETEM_DEVICE}"
    return 77
  fi
  if [[ "${qdisc_state}" != qdisc\ noqueue\ 0:\ root* ]]; then
    reason="runtime_netem_unsupported_qdisc:${qdisc_state}"
    return 77
  fi
  probe_detail="$(probe_runtime_netem_apply_chain "${NETEM_DEVICE}" "${NETEM_TARGET_IP}" "${NETEM_TARGET_PORT}" 2>/dev/null)"
  rc=$?
  if [[ "${rc}" -ne 0 ]]; then
    reason="runtime_netem_probe_failed:${probe_detail}"
    return 77
  fi
}

write_fault_status() {
  mkdir -p "${RUN_DIR}"
  cat > "${FAULT_STATUS_FILE}.tmp" <<EOF_STATUS
RUN_DIR=${RUN_DIR}
MODE=${MODE}
REQUESTED=1
TRIGGERED=${triggered}
PHASE=${phase}
RESULT=${result}
REASON=${reason}
TARGET_PID=${worker_pid}
TARGET_PID_ALIVE=${worker_alive}
STATUS_LAST_EVENT_SEEN=${last_event}
WATCHDOG_STATE_SEEN=${watchdog_state}
HEARTBEAT_LINE_COUNT=${heartbeat_line_count}
FAULT_CLASS=${FAULT_CLASS}
FAULT_STAGE=${FAULT_STAGE}
FAULT_HINT=${FAULT_HINT}
FAULT_TARGET_ENDPOINT=${FAULT_TARGET_ENDPOINT}
FAULT_TARGET_BUCKET=${FAULT_TARGET_BUCKET}
FAULT_TARGET_OBJECT_KEY=${FAULT_TARGET_OBJECT_KEY}
FAULT_CREDENTIALS_OVERRIDE=${FAULT_CREDENTIALS_OVERRIDE}
NETEM_BEHAVIOR=${NETEM_BEHAVIOR}
NETEM_TARGET_HOST=${NETEM_TARGET_HOST}
NETEM_TARGET_IP=${NETEM_TARGET_IP}
NETEM_TARGET_PORT=${NETEM_TARGET_PORT}
NETEM_DEVICE=${NETEM_DEVICE}
NETEM_SUPPORTED=${NETEM_SUPPORTED}
UPDATED_UTC=$(date -u '+%Y-%m-%dT%H:%M:%SZ')
EOF_STATUS
  mv "${FAULT_STATUS_FILE}.tmp" "${FAULT_STATUS_FILE}"
}

case "${MODE}" in
  kill_worker)
    ;;
  kill_write|kill_barrier|kill_close)
    triggered=1
    phase='CONFIGURED'
    result='CONFIGURED'
    reason='recovery_auto_kill_phase_scenario'
    worker_pid=''
    worker_alive=0
    last_event='not_applicable'
    watchdog_state='NOT_APPLICABLE'
    heartbeat_line_count=0
    FAULT_CLASS='process'
    FAULT_STAGE='runtime'
    FAULT_HINT="recovery_auto_${MODE}"
    write_fault_status
    echo "[H6B2-FAULT] configured mode=${MODE} hint=${FAULT_HINT}"
    exit 0
    ;;
  endpoint_unreachable|bad_endpoint)
    triggered=1
    phase='CONFIGURED'
    result='CONFIGURED'
    reason='recovery_auto_fault_mode_requires_endpoint_override'
    worker_pid=''
    worker_alive=0
    last_event='not_applicable'
    watchdog_state='NOT_APPLICABLE'
    heartbeat_line_count=0
    FAULT_CLASS='endpoint'
    FAULT_STAGE='recover'
    FAULT_HINT='override_s3_endpoint_for_recover'
    FAULT_TARGET_ENDPOINT="${H6B2_FAULT_ENDPOINT:-http://127.0.0.1:65535}"
    write_fault_status
    echo "[H6B2-FAULT] configured mode=${MODE} endpoint=${FAULT_TARGET_ENDPOINT}"
    exit 0
    ;;
  bucket_invalid|bad_bucket)
    triggered=1
    phase='CONFIGURED'
    result='CONFIGURED'
    reason='recovery_auto_fault_mode_requires_bucket_override'
    worker_pid=''
    worker_alive=0
    last_event='not_applicable'
    watchdog_state='NOT_APPLICABLE'
    heartbeat_line_count=0
    FAULT_CLASS='bucket'
    FAULT_STAGE='recover'
    FAULT_HINT='override_s3_bucket_for_recover'
    FAULT_TARGET_BUCKET="${H6B2_FAULT_BUCKET:-Invalid_Bucket_Name}"
    write_fault_status
    echo "[H6B2-FAULT] configured mode=${MODE} bucket=${FAULT_TARGET_BUCKET}"
    exit 0
    ;;
  object_missing|object_unreachable|missing_object)
    triggered=1
    phase='CONFIGURED'
    result='CONFIGURED'
    reason='recovery_auto_fault_mode_requires_object_key_override'
    worker_pid=''
    worker_alive=0
    last_event='not_applicable'
    watchdog_state='NOT_APPLICABLE'
    heartbeat_line_count=0
    FAULT_CLASS='object'
    FAULT_STAGE='verify'
    FAULT_HINT='override_object_key_for_verify'
    FAULT_TARGET_OBJECT_KEY="${H6B2_FAULT_OBJECT_KEY:-fault_probe_missing_object}"
    write_fault_status
    echo "[H6B2-FAULT] configured mode=${MODE} object_key=${FAULT_TARGET_OBJECT_KEY}"
    exit 0
    ;;
  runtime_netem_blackhole|runtime_network_blackhole|netem_blackhole_runtime)
    triggered=0
    worker_pid=''
    worker_alive=0
    last_event='not_applicable'
    watchdog_state='NOT_APPLICABLE'
    heartbeat_line_count=0
    preflight_runtime_netem
    rc=$?
    if [[ "${rc}" -eq 0 ]]; then
      phase='READY'
      result='READY'
      write_fault_status
      echo "[H6B2-FAULT] runtime netem ready endpoint=${FAULT_TARGET_ENDPOINT} device=${NETEM_DEVICE} target=${NETEM_TARGET_IP}:${NETEM_TARGET_PORT}"
      exit 0
    fi
    phase='UNSUPPORTED'
    result='SKIPPED'
    write_fault_status
    echo "[H6B2-FAULT] runtime netem skipped reason=${reason}" >&2
    exit "${rc}"
    ;;
  *)
  triggered=0
  phase='FAILED'
  result='FAILED'
  reason="unsupported_mode:${MODE}"
  worker_pid=''
  worker_alive=0
  last_event='unknown'
  watchdog_state='UNKNOWN'
  heartbeat_line_count=0
  write_fault_status
  echo "[H6B2-FAULT] unsupported mode: ${MODE}" >&2
  exit 2
    ;;
esac

start_epoch="$(date +%s)"
triggered=0
phase='WAITING'
result='ARMED'
reason='waiting_for_heartbeat_watchdog_and_post_round_success'
worker_pid=''
worker_alive=0
last_event='unknown'
watchdog_state='UNKNOWN'
heartbeat_line_count=0
write_fault_status

while true; do
  worker_pid="$(cat "${WORKER_PID_FILE}" 2>/dev/null || true)"
  heartbeat_line_count="$(wc -l < "${HEARTBEAT_LOG}" 2>/dev/null | tr -d ' ' || echo 0)"
  last_event="$(read_kv_file "${STATUS_FILE}" 'LAST_EVENT' 'unknown')"
  runner_state="$(read_kv_file "${STATUS_FILE}" 'STATE' 'UNKNOWN')"
  watchdog_state="$(read_kv_file "${WATCHDOG_STATUS_FILE}" 'WATCHDOG_STATE' 'UNKNOWN')"
  worker_alive=0
  if [[ -n "${worker_pid}" ]] && [[ "${worker_pid}" =~ ^[0-9]+$ ]] && kill -0 "${worker_pid}" >/dev/null 2>&1; then
    worker_alive=1
  fi

  if [[ "${runner_state}" == 'RUNNING' ]] && (( heartbeat_line_count > 0 )) && \
     [[ "${watchdog_state}" =~ ^HEALTHY_ ]] && \
     [[ "${last_event}" == *'single_session:done:ok=1' ]] && \
     (( worker_alive == 1 )); then
    phase='TRIGGERING'
    result='TRIGGERING'
    reason='conditions_met_killing_worker'
    write_fault_status
    if kill -9 "${worker_pid}" >/dev/null 2>&1; then
      triggered=1
      phase='TRIGGERED'
      result='KILLED'
      reason='worker_killed_after_post_round_healthy_state'
      worker_alive=0
      write_fault_status
      echo "[H6B2-FAULT] killed worker pid=${worker_pid} after last_event=${last_event} watchdog_state=${watchdog_state}"
      exit 0
    fi

    phase='FAILED'
    result='FAILED'
    reason='kill_signal_failed'
    write_fault_status
    echo "[H6B2-FAULT] failed to kill worker pid=${worker_pid}" >&2
    exit 1
  fi

  now_epoch="$(date +%s)"
  if (( now_epoch - start_epoch >= TIMEOUT_SEC )); then
    phase='TIMEOUT'
    result='TIMEOUT'
    reason='arm_conditions_not_met_before_timeout'
    write_fault_status
    echo "[H6B2-FAULT] timeout waiting for injection gate (last_event=${last_event} watchdog_state=${watchdog_state})" >&2
    exit 1
  fi

  write_fault_status
  sleep "${POLL_SEC}"
done
