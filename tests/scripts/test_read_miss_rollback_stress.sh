#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "${ROOT_DIR}"

SINGLE_SCRIPT="${ROOT_DIR}/tests/scripts/test_read_miss_rollback.sh"
if [[ ! -x "${SINGLE_SCRIPT}" ]]; then
  echo "[read_miss_rollback_stress] ERROR: missing executable ${SINGLE_SCRIPT}" >&2
  exit 1
fi

ROUNDS="${READ_MISS_STRESS_ROUNDS:-10}"
SINGLE_TIMEOUT_SEC="${READ_MISS_STRESS_SINGLE_TIMEOUT_SEC:-240}"
READ_MISS_MODE="${READ_MISS_MODE:-gating}"

case "${READ_MISS_MODE}" in
  gating|diagnostic) ;;
  *)
    echo "[read_miss_rollback_stress] ERROR: READ_MISS_MODE must be 'gating' or 'diagnostic'." >&2
    exit 1
    ;;
esac

RUN_TS="$(date +%Y%m%d_%H%M%S)"
RUN_ID="${READ_MISS_STRESS_RUN_ID:-${RUN_TS}_$$_${RANDOM}}"
STRESS_LOG_DIR="/tmp/tachyon_read_miss_stress/${RUN_ID}"
mkdir -p "${STRESS_LOG_DIR}"
echo "__RUN_ID=${RUN_ID}"
echo "__LOG_DIR=${STRESS_LOG_DIR}"

if ! [[ "${ROUNDS}" =~ ^[0-9]+$ ]] || [[ "${ROUNDS}" -le 0 ]]; then
  echo "[read_miss_rollback_stress] ERROR: READ_MISS_STRESS_ROUNDS must be a positive integer." >&2
  exit 1
fi

PASS_COUNT=0
FAIL_COUNT=0
SKIP_COUNT=0

for round in $(seq 1 "${ROUNDS}"); do
  key="tachyon/read_miss_retry_stress_$(date +%s)_${round}_${RANDOM}.dat"
  payload="read_miss_retry_payload_round_${round}"
  round_log="${STRESS_LOG_DIR}/round_${round}.log"

  set +e
  timeout "${SINGLE_TIMEOUT_SEC}" env \
    READ_MISS_MODE="${READ_MISS_MODE}" \
    READ_MISS_KEY="${key}" \
    READ_MISS_PAYLOAD="${payload}" \
    bash "${SINGLE_SCRIPT}" >"${round_log}" 2>&1
  rc=$?
  set -e

  if [[ "${rc}" -eq 0 ]]; then
    PASS_COUNT=$((PASS_COUNT + 1))
    result="PASS"
  elif [[ "${rc}" -eq 77 ]]; then
    SKIP_COUNT=$((SKIP_COUNT + 1))
    result="SKIP"
  else
    FAIL_COUNT=$((FAIL_COUNT + 1))
    result="FAIL"
  fi

  echo "[read_miss_rollback_stress] round=${round}/${ROUNDS} key=${key} rc=${rc} result=${result}"
done

echo "__STRESS_PASS=${PASS_COUNT}"
echo "__STRESS_FAIL=${FAIL_COUNT}"
echo "__STRESS_SKIP=${SKIP_COUNT}"
echo "[read_miss_rollback_stress] summary: pass=${PASS_COUNT} fail=${FAIL_COUNT} skip=${SKIP_COUNT}"

if [[ "${FAIL_COUNT}" -gt 0 ]]; then
  exit 1
fi

if [[ "${PASS_COUNT}" -eq 0 && "${SKIP_COUNT}" -gt 0 ]]; then
  exit 77
fi

exit 0
