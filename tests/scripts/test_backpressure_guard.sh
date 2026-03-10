#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "${ROOT_DIR}"

if [[ ! -f "tachyon.env" ]]; then
  echo "[BP-Guard] ERROR: tachyon.env not found at project root." >&2
  exit 1
fi

# shellcheck disable=SC1091
source tachyon.env

require_cmd() {
  local name="$1"
  if ! command -v "${name}" >/dev/null 2>&1; then
    echo "[BP-Guard] ERROR: command '${name}' not found." >&2
    exit 1
  fi
}

require_bin() {
  local path="$1"
  if [[ ! -x "${path}" ]]; then
    echo "[BP-Guard] ERROR: missing executable ${path}" >&2
    exit 1
  fi
}

wait_worker_ready() {
  local log_file="$1"
  local pid="$2"
  local timeout_s="${3:-45}"
  local i
  for i in $(seq 1 "${timeout_s}"); do
    if grep -q "State transitioned to READY" "${log_file}" 2>/dev/null; then
      return 0
    fi
    if ! kill -0 "${pid}" >/dev/null 2>&1; then
      return 1
    fi
    sleep 1
  done
  return 1
}

wait_log_pattern() {
  local log_file="$1"
  local pattern="$2"
  local timeout_s="${3:-20}"
  local i
  for i in $(seq 1 "${timeout_s}"); do
    if rg -q "${pattern}" "${log_file}" 2>/dev/null; then
      return 0
    fi
    if [[ -n "${HOLD_PID}" ]] && ! kill -0 "${HOLD_PID}" >/dev/null 2>&1; then
      break
    fi
    sleep 1
  done
  return 1
}

require_cmd timeout
require_cmd rg
require_cmd grep
require_bin "./run_worker.sh"
require_bin "./run_shim.sh"
require_bin "./build/tests/demo_large_file"
require_bin "./build/tests/demo_write_simple"
require_bin "./build/src/tachyon_recover"

RUN_TS="$(date +%Y%m%d_%H%M%S)"
RUN_ID="${BP_GUARD_RUN_ID:-${RUN_TS}_$$_${RANDOM}}"
RUN_ROOT="/tmp/tachyon_backpressure_guard/${RUN_ID}"
mkdir -p "${RUN_ROOT}"

ENV_LOG="${RUN_ROOT}/env.log"
WORKER_LOG="${RUN_ROOT}/worker.log"
HOLD_LOG="${RUN_ROOT}/hold.log"
WRITE_LOG="${RUN_ROOT}/write.log"
WRITE_RAW_LOG="${RUN_ROOT}/write.raw.log"
STATS_LOG="${RUN_ROOT}/stats.log"
MARKERS_LOG="${RUN_ROOT}/markers.log"
CMD_ERRORS_LOG="${RUN_ROOT}/cmd_errors.log"

: > "${ENV_LOG}"
: > "${WORKER_LOG}"
: > "${HOLD_LOG}"
: > "${WRITE_LOG}"
: > "${WRITE_RAW_LOG}"
: > "${STATS_LOG}"
: > "${MARKERS_LOG}"
: > "${CMD_ERRORS_LOG}"

BP_HIGH="${BP_GUARD_HIGH_PAGES:-3}"
BP_LOW="${BP_GUARD_LOW_PAGES:-2}"
BP_WAIT_TIMEOUT_MS="${BP_GUARD_WAIT_TIMEOUT_MS:-1200}"
if (( BP_HIGH <= BP_LOW || BP_LOW <= 0 )); then
  echo "[BP-Guard] ERROR: require high_pages > low_pages > 0, got high=${BP_HIGH}, low=${BP_LOW}" >&2
  exit 1
fi

export TACHYON_BP_HIGH_PAGES="${BP_HIGH}"
export TACHYON_BP_LOW_PAGES="${BP_LOW}"
export TACHYON_BP_WAIT_TIMEOUT_MS="${BP_WAIT_TIMEOUT_MS}"
export TACHYON_SHM_NAME="tachyon_shm_pool_bp_guard_${RUN_ID}"
SHM_OBJECT_PATH="/dev/shm/${TACHYON_SHM_NAME#/}"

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

WORKER_PID=""
HOLD_PID=""
WORKER_READY=0
WRITE_RC=99
HOLD_RC=99
STATS_RC=99
BP_TRIGGER_OK=0
BP_RELEASE_OK=0
BP_TIMEOUT_OK=0
BP_CONTEXT_ASSERT_OK=0
BP_CMD_ERROR=0
BP_CMD_RC=1

finalize() {
  set +e
  trap - EXIT
  if [[ -n "${HOLD_PID}" ]]; then
    kill -9 "${HOLD_PID}" >/dev/null 2>&1 || true
    wait "${HOLD_PID}" 2>/dev/null || true
  fi
  if [[ -n "${WORKER_PID}" ]]; then
    kill -9 "${WORKER_PID}" >/dev/null 2>&1 || true
    wait "${WORKER_PID}" 2>/dev/null || true
  fi
  rm -f "${SHM_OBJECT_PATH}" >/dev/null 2>&1 || true

  echo "__BP_TRIGGER_OK=${BP_TRIGGER_OK}"
  echo "__BP_RELEASE_OK=${BP_RELEASE_OK}"
  echo "__BP_TIMEOUT_OK=${BP_TIMEOUT_OK}"
  echo "__BP_CONTEXT_ASSERT_OK=${BP_CONTEXT_ASSERT_OK}"
  echo "__BP_WORKER_READY=${WORKER_READY}"
  echo "__BP_WRITE_RC=${WRITE_RC}"
  echo "__BP_HOLD_RC=${HOLD_RC}"
  echo "__BP_STATS_RC=${STATS_RC}"
  echo "__BP_CMD_ERROR=${BP_CMD_ERROR}"
  echo "__BP_CMD_RC=${BP_CMD_RC}"
  echo "__BP_RUN_ROOT=${RUN_ROOT}"
  echo "__BP_LOG_WORKER=${WORKER_LOG}"
  echo "__BP_LOG_HOLD=${HOLD_LOG}"
  echo "__BP_LOG_WRITE=${WRITE_LOG}"
  echo "__BP_LOG_STATS=${STATS_LOG}"

  if [[ "${BP_CMD_RC}" -eq 0 ]]; then
    exit 0
  fi
  exit 1
}
trap finalize EXIT

{
  echo "__BP_ENV_PAGE_SIZE=${TACHYON_PAGE_SIZE:-}"
  echo "__BP_ENV_POOL_SIZE=${TACHYON_POOL_SIZE:-}"
  echo "__BP_ENV_MAX_FILES=${TACHYON_MAX_FILES:-}"
  echo "__BP_ENV_PREFIX=${TACHYON_PREFIX:-}"
  echo "__BP_ENV_BUILD_DIR=${TACHYON_BUILD_DIR:-}"
  echo "__BP_ENV_SHM_NAME=${TACHYON_SHM_NAME}"
  echo "__BP_ENV_HIGH_PAGES=${TACHYON_BP_HIGH_PAGES}"
  echo "__BP_ENV_LOW_PAGES=${TACHYON_BP_LOW_PAGES}"
  echo "__BP_ENV_WAIT_TIMEOUT_MS=${TACHYON_BP_WAIT_TIMEOUT_MS}"
} > "${ENV_LOG}"

SHM_PROBE="/dev/shm/tachyon_bp_probe_${RUN_ID}"
if echo "probe" > "${SHM_PROBE}" 2>/dev/null; then
  echo "__BP_SHM_REACHABLE=1" | tee -a "${ENV_LOG}" >/dev/null
  rm -f "${SHM_PROBE}" >/dev/null 2>&1 || true
else
  echo "__BP_SHM_REACHABLE=0" | tee -a "${ENV_LOG}" >/dev/null
  echo "[BP-Guard] ERROR: /dev/shm is not writable." >&2
  exit 1
fi

rm -f "${SHM_OBJECT_PATH}" >/dev/null 2>&1 || true

./run_worker.sh > "${WORKER_LOG}" 2>&1 &
WORKER_PID="$!"
if wait_worker_ready "${WORKER_LOG}" "${WORKER_PID}" 45; then
  WORKER_READY=1
else
  echo "[BP-Guard] ERROR: worker did not reach READY." >&2
  tail -n 120 "${WORKER_LOG}" >&2 || true
  exit 1
fi

HOLD_TARGET="/tachyon/bp_guard_hold_${RUN_ID}.dat"
WRITE_TARGET="/tachyon/bp_guard_write_${RUN_ID}.dat"
REQUEST_TAG="bp_guard_req_${RUN_ID}"
WRITE_PAYLOAD="bp-guard-${RUN_ID};request_tag=${REQUEST_TAG}"
WRITE_CONTEXT_PREFIX="run_id=${RUN_ID} write_target=${WRITE_TARGET} request_tag=${REQUEST_TAG}"

set +e
timeout 25 ./run_shim.sh ./build/tests/demo_large_file "${HOLD_TARGET}" > "${HOLD_LOG}" 2>&1 &
HOLD_PID="$!"
set -e

if ! wait_log_pattern "${HOLD_LOG}" "event=enter_throttled" 20; then
  echo "[BP-Guard] ERROR: did not observe event=enter_throttled before trigger write." >&2
  tail -n 120 "${HOLD_LOG}" >&2 || true
  exit 1
fi

{
  echo "### snapshot_during_pressure"
  set +e
  ./build/src/tachyon_recover stats
  STATS_PRESSURE_RC=$?
  set -e
  echo "__STATS_PRESSURE_RC=${STATS_PRESSURE_RC}"
} >> "${STATS_LOG}" 2>&1

set +e
timeout 20 ./run_shim.sh ./build/tests/demo_write_simple "${WRITE_TARGET}" "${WRITE_PAYLOAD}" > "${WRITE_RAW_LOG}" 2>&1
WRITE_RC=$?
set -e
echo "__BP_CONTEXT_BEGIN ${WRITE_CONTEXT_PREFIX}" >> "${WRITE_LOG}"
while IFS= read -r line; do
  echo "__BP_CONTEXT_LINE ${WRITE_CONTEXT_PREFIX} ${line}" >> "${WRITE_LOG}"
done < "${WRITE_RAW_LOG}"
echo "__BP_CONTEXT_END ${WRITE_CONTEXT_PREFIX} write_rc=${WRITE_RC}" >> "${WRITE_LOG}"
echo "__WRITE_RC=${WRITE_RC}" >> "${WRITE_LOG}"

set +e
wait "${HOLD_PID}"
HOLD_RC=$?
set -e
HOLD_PID=""
echo "__HOLD_RC=${HOLD_RC}" >> "${HOLD_LOG}"

sleep 3

{
  echo "### snapshot_after_round"
  set +e
  ./build/src/tachyon_recover stats
  STATS_RC=$?
  set -e
  echo "__STATS_RC=${STATS_RC}"
} > "${STATS_LOG}" 2>&1

rg -n "event=notify_open|event=enter_throttled|event=exit_throttled|event=timeout|event=wakeup|\\[Stats\\]\\[Backpressure\\]|__WRITE_RC|__HOLD_RC|__STATS_RC|__BP_CONTEXT_(BEGIN|LINE|END)|__BP_CONTEXT_ASSERT_(PASS|FAIL|RESULT)" \
  "${HOLD_LOG}" "${WRITE_LOG}" "${WORKER_LOG}" "${STATS_LOG}" > "${MARKERS_LOG}" || true

rg -n "Bad file descriptor|SyntaxError|No such file" \
  "${HOLD_LOG}" "${WRITE_LOG}" "${WORKER_LOG}" "${STATS_LOG}" > "${CMD_ERRORS_LOG}" || true

if rg -q "event=enter_throttled" "${HOLD_LOG}" 2>/dev/null; then
  BP_TRIGGER_OK=1
fi

CONTEXT_TRIPLET_LOG="${RUN_ROOT}/context_triplet.log"
rg -F "__BP_CONTEXT_LINE ${WRITE_CONTEXT_PREFIX} " "${WRITE_LOG}" > "${CONTEXT_TRIPLET_LOG}" || true

if rg -q "event=exit_throttled|event=wakeup|event=notify_open" "${CONTEXT_TRIPLET_LOG}" 2>/dev/null; then
  BP_RELEASE_OK=1
fi

if rg -q "event=timeout" "${CONTEXT_TRIPLET_LOG}" 2>/dev/null; then
  BP_TIMEOUT_OK=1
fi

if [[ "${BP_RELEASE_OK}" -eq 1 || "${BP_TIMEOUT_OK}" -eq 1 ]]; then
  BP_CONTEXT_ASSERT_OK=1
  echo "__BP_CONTEXT_ASSERT_RESULT=上下文强绑定断言通过 ${WRITE_CONTEXT_PREFIX} release=${BP_RELEASE_OK} timeout=${BP_TIMEOUT_OK}" \
    | tee -a "${WRITE_LOG}" >/dev/null
  echo "__BP_CONTEXT_ASSERT_PASS=1 ${WRITE_CONTEXT_PREFIX} release=${BP_RELEASE_OK} timeout=${BP_TIMEOUT_OK}" \
    | tee -a "${WRITE_LOG}" >/dev/null
else
  echo "__BP_CONTEXT_ASSERT_RESULT=上下文强绑定断言失败 ${WRITE_CONTEXT_PREFIX} release=${BP_RELEASE_OK} timeout=${BP_TIMEOUT_OK}" \
    | tee -a "${WRITE_LOG}" >&2
  echo "__BP_CONTEXT_ASSERT_FAIL=1 ${WRITE_CONTEXT_PREFIX} release=${BP_RELEASE_OK} timeout=${BP_TIMEOUT_OK}" \
    | tee -a "${WRITE_LOG}" >&2
  exit 1
fi

if [[ -s "${CMD_ERRORS_LOG}" ]]; then
  BP_CMD_ERROR=1
fi

if [[ "${WORKER_READY}" -eq 1 && "${WRITE_RC}" -eq 0 && "${STATS_RC}" -eq 0 && \
      "${BP_TRIGGER_OK}" -eq 1 && "${BP_CONTEXT_ASSERT_OK}" -eq 1 && \
      ( "${BP_RELEASE_OK}" -eq 1 || "${BP_TIMEOUT_OK}" -eq 1 ) && \
      "${BP_CMD_ERROR}" -eq 0 ]]; then
  BP_CMD_RC=0
fi
