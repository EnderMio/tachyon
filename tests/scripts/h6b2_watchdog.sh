#!/usr/bin/env bash
set -u -o pipefail
set +e

RUN_DIR="${1:-${H6B2_RUN_DIR:-}}"
if [[ -z "${RUN_DIR}" ]]; then
  echo '[H6B2-WATCHDOG] ERROR: run_dir argument is required.' >&2
  exit 2
fi

TRACE_LOG="${RUN_DIR}/trace.log"
STDOUT_LOG="${RUN_DIR}/stdout.log"
STDERR_LOG="${RUN_DIR}/stderr.log"
HEARTBEAT_LOG="${RUN_DIR}/heartbeat.log"
STATUS_FILE="${RUN_DIR}/status.env"
PID_FILE="${RUN_DIR}/runner.pid"
WORKER_PID_FILE="${RUN_DIR}/worker.pid"
WATCHDOG_TRACE_LOG="${RUN_DIR}/watchdog.log"
WATCHDOG_ALERT_LOG="${RUN_DIR}/watchdog_alert.log"
WATCHDOG_STATUS_FILE="${RUN_DIR}/watchdog.status.env"
FAULT_INJECTION_STATUS_FILE="${RUN_DIR}/fault_injection.status.env"
POLL_SEC="${H6B2_WATCHDOG_INTERVAL_SEC:-5}"
STALE_SEC="${H6B2_WATCHDOG_STALE_SEC:-20}"

log() {
  local msg="$1"
  local ts
  ts="$(date '+%Y-%m-%d %H:%M:%S %Z')"
  printf '[%s] %s\n' "${ts}" "${msg}" >> "${WATCHDOG_TRACE_LOG}"
}

status_value() {
  local key="$1"
  local fallback="$2"
  local value
  value="$(awk -F '=' -v k="${key}" '$1 == k { print substr($0, index($0, "=") + 1); exit }' "${STATUS_FILE}" 2>/dev/null)"
  if [[ -z "${value}" ]]; then
    value="${fallback}"
  fi
  printf '%s\n' "${value}"
}

file_value() {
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

file_size() {
  local file="$1"
  if [[ ! -f "${file}" ]]; then
    printf '0\n'
    return 0
  fi
  wc -c < "${file}" | tr -d ' '
}

heartbeat_age_sec() {
  local last_line epoch now
  last_line="$(tail -n 1 "${HEARTBEAT_LOG}" 2>/dev/null || true)"
  epoch="$(printf '%s\n' "${last_line}" | awk '{for(i=1;i<=NF;i++){split($i,a,"="); if(a[1]=="epoch"){print a[2]; exit}}}')"
  if [[ -z "${epoch}" ]] || ! [[ "${epoch}" =~ ^[0-9]+$ ]]; then
    printf '%s\n' '-1'
    return 0
  fi
  now="$(date +%s)"
  printf '%s\n' "$((now - epoch))"
}

write_watchdog_status() {
  local state="$1"
  local detail="$2"
  local heartbeat_age="$3"
  local pid_alive="$4"
  local log_growth="$5"
  local stdout_bytes="$6"
  local stderr_bytes="$7"
  local trace_bytes="$8"
  local runner_state="$9"
  local last_event="${10}"

  cat > "${WATCHDOG_STATUS_FILE}.tmp" <<EOF_STATUS
RUN_DIR=${RUN_DIR}
WATCHDOG_STATE=${state}
WATCHDOG_DETAIL=${detail}
WATCHDOG_HEARTBEAT_AGE_SEC=${heartbeat_age}
WATCHDOG_PID_ALIVE=${pid_alive}
WATCHDOG_LOG_GROWTH=${log_growth}
WATCHDOG_STDOUT_BYTES=${stdout_bytes}
WATCHDOG_STDERR_BYTES=${stderr_bytes}
WATCHDOG_TRACE_BYTES=${trace_bytes}
RUNNER_STATE=${runner_state}
RUNNER_LAST_EVENT=${last_event}
WATCHDOG_LAST_ALERT=${last_alert}
WORKER_PID_FILE=${WORKER_PID_FILE}
WORKER_PID=${worker_pid}
WORKER_PID_ALIVE=${worker_pid_alive}
FAULT_INJECTION_STATUS_FILE=${FAULT_INJECTION_STATUS_FILE}
FAULT_INJECTION_RESULT=${fault_result}
EOF_STATUS
  mv "${WATCHDOG_STATUS_FILE}.tmp" "${WATCHDOG_STATUS_FILE}"
}

prev_stdout=0
prev_stderr=0
prev_trace=0
last_state='INIT'
last_alert=''
worker_pid=''
worker_pid_alive=0
fault_result='NONE'

mkdir -p "${RUN_DIR}"
: >> "${WATCHDOG_TRACE_LOG}"
: >> "${WATCHDOG_ALERT_LOG}"
log "watchdog start run_dir=${RUN_DIR} poll_sec=${POLL_SEC} stale_sec=${STALE_SEC}"

while true; do
  runner_state="$(status_value STATE UNKNOWN)"
  last_event="$(status_value LAST_EVENT unknown)"
  sink_ok="$(status_value SINK_PREFLIGHT_OK 0)"
  sink_reason="$(status_value SINK_PREFLIGHT_REASON UNKNOWN)"
  exec_model="$(status_value EXEC_MODEL UNKNOWN)"
  runner_pid="$(cat "${PID_FILE}" 2>/dev/null || true)"
  pid_alive=0
  if [[ -n "${runner_pid}" ]] && [[ "${runner_pid}" =~ ^[0-9]+$ ]] && kill -0 "${runner_pid}" >/dev/null 2>&1; then
    pid_alive=1
  fi
  worker_pid="$(cat "${WORKER_PID_FILE}" 2>/dev/null || true)"
  worker_pid_alive=0
  if [[ -n "${worker_pid}" ]] && [[ "${worker_pid}" =~ ^[0-9]+$ ]] && kill -0 "${worker_pid}" >/dev/null 2>&1; then
    worker_pid_alive=1
  fi
  fault_result="$(file_value "${FAULT_INJECTION_STATUS_FILE}" 'RESULT' 'NONE')"

  stdout_bytes="$(file_size "${STDOUT_LOG}")"
  stderr_bytes="$(file_size "${STDERR_LOG}")"
  trace_bytes="$(file_size "${TRACE_LOG}")"
  log_growth=0
  if (( stdout_bytes > prev_stdout || stderr_bytes > prev_stderr || trace_bytes > prev_trace )); then
    log_growth=1
  fi

  heartbeat_age="$(heartbeat_age_sec)"
  state='WAIT_HEARTBEAT'
  detail='waiting_for_first_heartbeat'
  alert=''

  if [[ ! -f "${STATUS_FILE}" || ! -f "${HEARTBEAT_LOG}" || ! -f "${STDOUT_LOG}" || ! -f "${STDERR_LOG}" || ! -f "${TRACE_LOG}" ]]; then
    state='ALERT_SINK'
    detail='required_artifact_missing'
    alert='required_artifact_missing'
  elif [[ "${sink_ok}" != '1' ]]; then
    state='ALERT_SINK'
    detail="sink_preflight_failed:${sink_reason}"
    alert="sink_preflight_failed:${sink_reason}"
  elif [[ "${exec_model}" == 'single_session_soak' ]] && [[ "${runner_state}" == 'RUNNING' ]] && (( pid_alive == 1 )) && [[ -n "${worker_pid}" ]] && (( worker_pid_alive == 0 )); then
    state='ALERT_WORKER_EXIT'
    if [[ "${fault_result}" == 'KILLED' ]]; then
      detail="fault_injected_worker_exit:${worker_pid}"
      alert="fault_injected_worker_exit:${worker_pid}"
    else
      detail="worker_pid_exited:${worker_pid}"
      alert="worker_pid_exited:${worker_pid}"
    fi
  elif (( pid_alive == 1 )) && (( heartbeat_age >= 0 )) && (( heartbeat_age <= STALE_SEC )); then
    if (( log_growth == 1 )); then
      state='HEALTHY_RUNNING'
      detail='heartbeat_fresh_and_log_growth'
    else
      state='HEALTHY_IDLE'
      detail='heartbeat_fresh_waiting_for_log_growth'
    fi
  elif (( pid_alive == 1 )) && (( heartbeat_age > STALE_SEC )); then
    state='ALERT_HEARTBEAT_STALE'
    detail="heartbeat_age=${heartbeat_age}s"
    alert="heartbeat_stale:${heartbeat_age}s"
  elif [[ "${runner_state}" == 'COMPLETED' ]]; then
    state='COMPLETED'
    detail="runner_completed:${last_event}"
  elif [[ "${runner_state}" == 'ABORTED' ]]; then
    state='ABORTED'
    detail="runner_aborted:${last_event}"
  elif (( pid_alive == 0 )) && [[ -n "${runner_pid}" ]]; then
    state='ALERT_PID_EXIT'
    detail="runner_pid_exited:${runner_pid}"
    alert="runner_pid_exited:${runner_pid}"
  fi

  if [[ "${state}" != "${last_state}" ]]; then
    log "state=${state} detail=${detail} pid_alive=${pid_alive} heartbeat_age=${heartbeat_age} log_growth=${log_growth} runner_state=${runner_state}"
    last_state="${state}"
  fi
  if [[ -n "${alert}" ]] && [[ "${alert}" != "${last_alert}" ]]; then
    printf '[%s] %s\n' "$(date '+%Y-%m-%d %H:%M:%S %Z')" "${alert}" >> "${WATCHDOG_ALERT_LOG}"
    last_alert="${alert}"
  fi

  write_watchdog_status "${state}" "${detail}" "${heartbeat_age}" "${pid_alive}" "${log_growth}" \
    "${stdout_bytes}" "${stderr_bytes}" "${trace_bytes}" "${runner_state}" "${last_event}"

  prev_stdout="${stdout_bytes}"
  prev_stderr="${stderr_bytes}"
  prev_trace="${trace_bytes}"

  if [[ "${state}" == 'COMPLETED' || "${state}" == 'ABORTED' ]]; then
    exit 0
  fi

  sleep "${POLL_SEC}"
done
