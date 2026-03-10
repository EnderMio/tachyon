#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "${ROOT_DIR}"

DEFAULT_SCENARIOS=(
  "endpoint_unreachable"
  "bucket_invalid"
  "permission_denied"
  "object_missing"
)

if [[ "${1:-}" == "--list" ]]; then
  printf '%s\n' "${DEFAULT_SCENARIOS[@]}"
  exit 0
fi

RUN_TS="$(date +%Y%m%d_%H%M%S)"
MATRIX_RUN_ID="${KE6_FAULT_MATRIX_RUN_ID:-ke6_fault_${RUN_TS}_$$_${RANDOM}}"
LOG_ROOT="${KE6_FAULT_MATRIX_LOG_ROOT:-/tmp/tachyon_ke6_fault_matrix}"
MATRIX_DIR="${LOG_ROOT}/${MATRIX_RUN_ID}"
MATRIX_DECISION_FILE="${MATRIX_DIR}/decision.out"
MATRIX_RESULT_TSV="${MATRIX_DIR}/result.tsv"
MATRIX_RESULT_JSON="${MATRIX_DIR}/result.json"
SCENARIO_TIMEOUT_SEC="${KE6_FAULT_MATRIX_SCENARIO_TIMEOUT_SEC:-180}"
DD_COUNT_MB="${KE6_FAULT_MATRIX_DD_COUNT_MB:-64}"

mkdir -p "${MATRIX_DIR}"

if [[ -n "${KE6_FAULT_MATRIX_SCENARIOS:-}" ]]; then
  IFS=',' read -r -a SCENARIOS <<< "${KE6_FAULT_MATRIX_SCENARIOS}"
else
  SCENARIOS=("${DEFAULT_SCENARIOS[@]}")
fi

read_key() {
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

json_escape() {
  local value="$1"
  value="${value//\\/\\\\}"
  value="${value//\"/\\\"}"
  value="${value//$'\n'/\\n}"
  value="${value//$'\r'/\\r}"
  value="${value//$'\t'/\\t}"
  printf '%s' "${value}"
}

echo "__MATRIX_RUN_ID=${MATRIX_RUN_ID}"
echo "__MATRIX_DIR=${MATRIX_DIR}"
echo "__MATRIX_DECISION_FILE=${MATRIX_DECISION_FILE}"
echo "__MATRIX_RESULT_TSV=${MATRIX_RESULT_TSV}"
echo "__MATRIX_RESULT_JSON=${MATRIX_RESULT_JSON}"

printf 'scenario\tfault_class\tfault_stage\tfault_observed_stage\ttest_rc\tfault_match_ok\trecover_result\tfinal_result\tscenario_result\tdecision_file\tfault_status_file\n' > "${MATRIX_RESULT_TSV}"

pass_count=0
fail_count=0
scenario_count=0
json_rows=""

for scenario in "${SCENARIOS[@]}"; do
  ((scenario_count += 1))
  scenario_dir="${MATRIX_DIR}/${scenario}"
  scenario_log="${scenario_dir}/recovery_auto.log"
  injector_log="${scenario_dir}/fault_injector.log"
  fault_status_file="${scenario_dir}/fault_injection.status.env"
  mkdir -p "${scenario_dir}"

  set +e
  H6B2_FAULT_INJECT_MODE="${scenario}" bash tests/scripts/h6b2_fault_injector.sh "${scenario_dir}" >"${injector_log}" 2>&1
  injector_rc=$?
  timeout "${SCENARIO_TIMEOUT_SEC}" env \
    RECOVERY_AUTO_RUN_ID="ke6_${MATRIX_RUN_ID}_${scenario}" \
    RECOVERY_AUTO_DD_COUNT_MB="${DD_COUNT_MB}" \
    RECOVERY_AUTO_KEEP_LOCAL_ARTIFACTS=1 \
    RECOVERY_AUTO_LOCAL_ARTIFACT_CLEANUP=0 \
    RECOVERY_AUTO_FAULT_MODE="${scenario}" \
      bash tests/scripts/test_recovery_auto.sh >"${scenario_log}" 2>&1
  test_rc=$?
  set -e

  decision_file="$(awk -F '=' '/^__DECISION_FILE=/{print substr($0, index($0, "=") + 1); exit}' "${scenario_log}" 2>/dev/null || true)"
  fault_class="unknown"
  fault_stage="unknown"
  fault_observed_stage="NONE"
  fault_match_ok="0"
  recover_result="unknown"
  final_result="UNKNOWN"

  if [[ -n "${decision_file}" && -f "${decision_file}" ]]; then
    fault_class="$(read_key "${decision_file}" 'FAULT_CLASS' 'unknown')"
    fault_stage="$(read_key "${decision_file}" 'FAULT_STAGE' 'unknown')"
    fault_observed_stage="$(read_key "${decision_file}" 'FAULT_OBSERVED_STAGE' 'NONE')"
    fault_match_ok="$(read_key "${decision_file}" 'FAULT_MATCH_OK' '0')"
    recover_result="$(read_key "${decision_file}" 'RECOVER_RESULT' 'unknown')"
    final_result="$(read_key "${decision_file}" 'FINAL_RESULT' 'UNKNOWN')"
  fi

  scenario_result='FAIL'
  if [[ "${injector_rc}" -eq 0 && "${test_rc}" -eq 0 && "${fault_match_ok}" == '1' && "${final_result}" == 'PASS' ]]; then
    scenario_result='PASS'
    ((pass_count += 1))
  else
    ((fail_count += 1))
  fi

  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' \
    "${scenario}" "${fault_class}" "${fault_stage}" "${fault_observed_stage}" "${test_rc}" \
    "${fault_match_ok}" "${recover_result}" "${final_result}" "${scenario_result}" \
    "${decision_file:-MISSING}" "${fault_status_file}" >> "${MATRIX_RESULT_TSV}"

  json_row=$(cat <<EOF_JSON
    {
      "scenario": "$(json_escape "${scenario}")",
      "injector_rc": ${injector_rc},
      "test_rc": ${test_rc},
      "fault_class": "$(json_escape "${fault_class}")",
      "fault_stage": "$(json_escape "${fault_stage}")",
      "fault_observed_stage": "$(json_escape "${fault_observed_stage}")",
      "fault_match_ok": ${fault_match_ok},
      "recover_result": "$(json_escape "${recover_result}")",
      "final_result": "$(json_escape "${final_result}")",
      "scenario_result": "$(json_escape "${scenario_result}")",
      "decision_file": "$(json_escape "${decision_file:-MISSING}")",
      "fault_status_file": "$(json_escape "${fault_status_file}")"
    }
EOF_JSON
)
  if [[ -n "${json_rows}" ]]; then
    json_rows+=$',\n'
  fi
  json_rows+="${json_row}"
done

matrix_result='FAIL'
if (( fail_count == 0 )); then
  matrix_result='PASS'
fi

cat > "${MATRIX_DECISION_FILE}" <<EOF_DECISION
MATRIX_RUN_ID=${MATRIX_RUN_ID}
MATRIX_DIR=${MATRIX_DIR}
SCENARIO_COUNT=${scenario_count}
PASS_COUNT=${pass_count}
FAIL_COUNT=${fail_count}
FINAL_RESULT=${matrix_result}
RESULT_TSV=${MATRIX_RESULT_TSV}
RESULT_JSON=${MATRIX_RESULT_JSON}
EOF_DECISION

cat > "${MATRIX_RESULT_JSON}" <<EOF_RESULT_JSON
{
  "matrix_run_id": "$(json_escape "${MATRIX_RUN_ID}")",
  "matrix_dir": "$(json_escape "${MATRIX_DIR}")",
  "scenario_count": ${scenario_count},
  "pass_count": ${pass_count},
  "fail_count": ${fail_count},
  "final_result": "${matrix_result}",
  "scenarios": [
${json_rows}
  ]
}
EOF_RESULT_JSON

echo "__MATRIX_FINAL_RESULT=${matrix_result}"
if [[ "${matrix_result}" == 'PASS' ]]; then
  exit 0
fi
exit 1
