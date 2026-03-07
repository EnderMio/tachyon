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
KEY_MANIFEST="${STRESS_LOG_DIR}/keys_manifest.log"
: > "${KEY_MANIFEST}"

for round in $(seq 1 "${ROUNDS}"); do
  key="tachyon/read_miss_retry_stress_$(date +%s)_${round}_${RANDOM}.dat"
  payload="read_miss_retry_payload_round_${round}"
  round_log="${STRESS_LOG_DIR}/round_${round}.log"
  echo "${key}" >> "${KEY_MANIFEST}"

  set +e
  timeout "${SINGLE_TIMEOUT_SEC}" env \
    READ_MISS_MODE="${READ_MISS_MODE}" \
    READ_MISS_KEY="${key}" \
    READ_MISS_PAYLOAD="${payload}" \
    bash "${SINGLE_SCRIPT}" >"${round_log}" 2>&1
  rc=$?
  set -e

  first_read_ok=0
  grep_ok=0
  cmp_ok=0
  pass_line_ok=0
  pass_line_source="none"
  marker_ok=0
  marker_reason="UNSET"
  result="FAIL"

  if grep -Fq "__FIRST_READ_FAILED=1" "${round_log}"; then
    first_read_ok=1
  fi
  if grep -Fq "__GREP_OK=1" "${round_log}"; then
    grep_ok=1
  fi
  if grep -Fq "__CMP_OK=1" "${round_log}"; then
    cmp_ok=1
  fi
  if grep -Fq "[ReadMiss-Rollback] PASS" "${round_log}"; then
    pass_line_ok=1
    pass_line_source="canonical"
  elif grep -Fq "READ_MISS rollback validation: PASS" "${round_log}"; then
    # Backward-compatible PASS marker while upstream marker wording converges.
    pass_line_ok=1
    pass_line_source="legacy"
  fi

  if [[ "${rc}" -eq 77 ]]; then
    SKIP_COUNT=$((SKIP_COUNT + 1))
    result="SKIP"
    marker_reason="RC77_SKIP"
  elif [[ "${rc}" -eq 0 ]]; then
    missing_markers=()
    if [[ "${first_read_ok}" -ne 1 ]]; then
      missing_markers+=("__FIRST_READ_FAILED=1")
    fi
    if [[ "${grep_ok}" -ne 1 ]]; then
      missing_markers+=("__GREP_OK=1")
    fi
    if [[ "${cmp_ok}" -ne 1 ]]; then
      missing_markers+=("__CMP_OK=1")
    fi
    if [[ "${pass_line_ok}" -ne 1 ]]; then
      missing_markers+=("[ReadMiss-Rollback] PASS")
    fi

    if [[ "${#missing_markers[@]}" -eq 0 ]]; then
      marker_ok=1
      marker_reason="MARKER_COMPLETE"
      PASS_COUNT=$((PASS_COUNT + 1))
      result="PASS"
    else
      FAIL_COUNT=$((FAIL_COUNT + 1))
      marker_reason="MISSING_MARKERS_$(IFS=,; echo "${missing_markers[*]}")"
      result="FAIL"
    fi
  else
    FAIL_COUNT=$((FAIL_COUNT + 1))
    result="FAIL"
    marker_reason="RC_${rc}"
  fi

  echo "__STRESS_ROUND_${round}_RC=${rc}"
  echo "__STRESS_ROUND_${round}_FIRST_READ_FAILED=${first_read_ok}"
  echo "__STRESS_ROUND_${round}_GREP_OK=${grep_ok}"
  echo "__STRESS_ROUND_${round}_CMP_OK=${cmp_ok}"
  echo "__STRESS_ROUND_${round}_PASS_MARKER_OK=${pass_line_ok}"
  echo "__STRESS_ROUND_${round}_PASS_MARKER_SOURCE=${pass_line_source}"
  echo "__STRESS_ROUND_${round}_MARKER_OK=${marker_ok}"
  echo "__STRESS_ROUND_${round}_MARKER_REASON=${marker_reason}"
  echo "__STRESS_ROUND_${round}_RESULT=${result}"
  echo "[read_miss_rollback_stress] round=${round}/${ROUNDS} key=${key} rc=${rc} marker_ok=${marker_ok} result=${result} reason=${marker_reason}"
done

echo "__STRESS_PASS=${PASS_COUNT}"
echo "__STRESS_FAIL=${FAIL_COUNT}"
echo "__STRESS_SKIP=${SKIP_COUNT}"
UNIQUE_KEYS="$(sort -u "${KEY_MANIFEST}" | wc -l | tr -d '[:space:]')"
HIGH_CARDINALITY_KEY_OK=0
if [[ "${UNIQUE_KEYS}" == "${ROUNDS}" && "${FAIL_COUNT}" -eq 0 ]]; then
  HIGH_CARDINALITY_KEY_OK=1
fi
echo "__STRESS_KEY_TOTAL=${ROUNDS}"
echo "__STRESS_KEY_UNIQUE=${UNIQUE_KEYS}"
echo "__HIGH_CARDINALITY_KEY_BOUNDARY_OK=${HIGH_CARDINALITY_KEY_OK}"
echo "[read_miss_rollback_stress] summary: pass=${PASS_COUNT} fail=${FAIL_COUNT} skip=${SKIP_COUNT}"

if [[ "${FAIL_COUNT}" -gt 0 ]]; then
  exit 1
fi

if [[ "${PASS_COUNT}" -eq 0 && "${SKIP_COUNT}" -gt 0 ]]; then
  exit 77
fi

exit 0
