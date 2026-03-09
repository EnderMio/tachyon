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
MODE="${H6B2_FAULT_INJECT_MODE:-kill_worker}"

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

write_fault_status() {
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
UPDATED_UTC=$(date -u '+%Y-%m-%dT%H:%M:%SZ')
EOF_STATUS
  mv "${FAULT_STATUS_FILE}.tmp" "${FAULT_STATUS_FILE}"
}

if [[ "${MODE}" != 'kill_worker' ]]; then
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
fi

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
