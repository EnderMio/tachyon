#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "${ROOT_DIR}"

DEFAULT_SCENARIOS=(
  "kill_write"
  "kill_barrier"
  "kill_close"
  "runtime_netem_blackhole"
  "endpoint_unreachable"
  "bucket_invalid"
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
KILL_WRITE_MIN_DD_COUNT_MB="${KE6_KILL_WRITE_MIN_DD_COUNT_MB:-256}"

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

configure_scenario() {
  local scenario="$1"
  SCENARIO_INJECTOR_MODE=''
  SCENARIO_FAULT_MODE='none'
  SCENARIO_KILL_PHASE='write'
  SCENARIO_DD_COUNT_MB="${DD_COUNT_MB}"

  case "${scenario}" in
    kill_worker|kill_write)
      SCENARIO_INJECTOR_MODE='kill_write'
      SCENARIO_KILL_PHASE='write'
      if [[ "${SCENARIO_DD_COUNT_MB}" =~ ^[0-9]+$ ]] && [[ "${KILL_WRITE_MIN_DD_COUNT_MB}" =~ ^[0-9]+$ ]] && (( SCENARIO_DD_COUNT_MB < KILL_WRITE_MIN_DD_COUNT_MB )); then
        SCENARIO_DD_COUNT_MB="${KILL_WRITE_MIN_DD_COUNT_MB}"
      fi
      ;;
    kill_barrier)
      SCENARIO_INJECTOR_MODE='kill_barrier'
      SCENARIO_KILL_PHASE='barrier'
      ;;
    kill_close)
      SCENARIO_INJECTOR_MODE='kill_close'
      SCENARIO_KILL_PHASE='close'
      ;;
    runtime_netem_blackhole|runtime_network_blackhole|netem_blackhole_runtime)
      SCENARIO_INJECTOR_MODE='runtime_netem_blackhole'
      SCENARIO_FAULT_MODE='runtime_netem_blackhole'
      SCENARIO_KILL_PHASE='close'
      ;;
    endpoint_unreachable|bucket_invalid)
      SCENARIO_INJECTOR_MODE="${scenario}"
      SCENARIO_FAULT_MODE="${scenario}"
      SCENARIO_KILL_PHASE='close'
      ;;
    object_missing)
      SCENARIO_INJECTOR_MODE="${scenario}"
      SCENARIO_FAULT_MODE="${scenario}"
      SCENARIO_KILL_PHASE='close'
      ;;
    *)
      echo "[KE6-Matrix] ERROR: unsupported scenario '${scenario}'." >&2
      return 1
      ;;
  esac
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

printf 'scenario\tkill_phase_requested\tkill_phase_triggered\tkill_phase_gate_ok\tfault_class\tfault_stage\tfault_observed_stage\tinjector_result\tinjector_reason\tinjector_rc\ttest_rc\tfault_match_ok\trecover_result\tfinal_result\tscenario_result\tphase_snapshots_dir\tlifecycle_events_file\tlifecycle_summary_file\tsession_id_before\tsession_id_after_kill\tsession_id_after_recover\tsession_id_after_restart_ready\tdecision_file\tfault_status_file\n' > "${MATRIX_RESULT_TSV}"

pass_count=0
fail_count=0
skip_count=0
scenario_count=0
json_rows=""

for scenario in "${SCENARIOS[@]}"; do
  ((scenario_count += 1))
  configure_scenario "${scenario}"
  scenario_injector_mode="${SCENARIO_INJECTOR_MODE}"
  scenario_fault_mode="${SCENARIO_FAULT_MODE}"
  scenario_kill_phase="${SCENARIO_KILL_PHASE}"
  scenario_dd_count_mb="${SCENARIO_DD_COUNT_MB}"
  scenario_dir="${MATRIX_DIR}/${scenario}"
  scenario_log="${scenario_dir}/recovery_auto.log"
  injector_log="${scenario_dir}/fault_injector.log"
  fault_status_file="${scenario_dir}/fault_injection.status.env"
  mkdir -p "${scenario_dir}"

  set +e
  env \
    SCENARIO_INJECTOR_MODE="${scenario_injector_mode}" \
    SCENARIO_FAULT_MODE="${scenario_fault_mode}" \
    SCENARIO_KILL_PHASE="${scenario_kill_phase}" \
    H6B2_FAULT_INJECT_MODE="${scenario_injector_mode}" \
      bash tests/scripts/h6b2_fault_injector.sh "${scenario_dir}" >"${injector_log}" 2>&1
  injector_rc=$?
  timeout "${SCENARIO_TIMEOUT_SEC}" env \
    SCENARIO_INJECTOR_MODE="${scenario_injector_mode}" \
    SCENARIO_FAULT_MODE="${scenario_fault_mode}" \
    SCENARIO_KILL_PHASE="${scenario_kill_phase}" \
    RECOVERY_AUTO_RUN_ID="ke6_${MATRIX_RUN_ID}_${scenario}" \
    RECOVERY_AUTO_LOG_ROOT="${scenario_dir}" \
    RECOVERY_AUTO_DD_COUNT_MB="${scenario_dd_count_mb}" \
    RECOVERY_AUTO_KEEP_LOCAL_ARTIFACTS=1 \
    RECOVERY_AUTO_LOCAL_ARTIFACT_CLEANUP=0 \
    RECOVERY_AUTO_KILL_PHASE="${scenario_kill_phase}" \
    RECOVERY_AUTO_FAULT_MODE="${scenario_fault_mode}" \
      bash tests/scripts/test_recovery_auto.sh >"${scenario_log}" 2>&1
  test_rc=$?
  set -e

  decision_file="$(read_key "${scenario_log}" '__DECISION_FILE' '')"
  decision_file_ref='MISSING'
  fault_status_file_ref='MISSING'
  skip_external="$(read_key "${scenario_log}" '__SKIP_EXTERNAL' '0')"
  skip_step="$(read_key "${scenario_log}" '__SKIP_STEP' 'NONE')"
  kill_phase_requested="${scenario_kill_phase}"
  kill_phase_triggered="unknown"
  kill_phase_gate_ok="0"
  injector_result="UNKNOWN"
  injector_reason="UNKNOWN"
  injector_netem_supported="0"
  fault_class="unknown"
  fault_stage="unknown"
  fault_observed_stage="NONE"
  fault_match_ok="0"
  recover_result="unknown"
  final_result="UNKNOWN"
  phase_snapshots_dir="MISSING"
  lifecycle_events_file="MISSING"
  lifecycle_summary_file="MISSING"
  session_id_before="NA"
  session_id_after_kill="NA"
  session_id_after_recover="NA"
  session_id_after_restart_ready="NA"

  if [[ -f "${fault_status_file}" ]]; then
    fault_status_file_ref="${fault_status_file}"
    injector_result="$(read_key "${fault_status_file}" 'RESULT' 'UNKNOWN')"
    injector_reason="$(read_key "${fault_status_file}" 'REASON' 'UNKNOWN')"
    injector_netem_supported="$(read_key "${fault_status_file}" 'NETEM_SUPPORTED' '0')"
    fault_class="$(read_key "${fault_status_file}" 'FAULT_CLASS' 'unknown')"
    fault_stage="$(read_key "${fault_status_file}" 'FAULT_STAGE' 'unknown')"
  fi

  if [[ "${injector_result}" == 'UNKNOWN' && "${injector_rc}" -eq 77 ]]; then
    injector_result='SKIPPED'
  fi
  if [[ "${injector_reason}" == 'UNKNOWN' && "${injector_rc}" -eq 77 ]]; then
    injector_reason='injector_exit_77'
  fi

  if [[ -n "${decision_file}" && -f "${decision_file}" ]]; then
    decision_file_ref="${decision_file}"
    decision_fault_class="$(read_key "${decision_file}" 'FAULT_CLASS' 'unknown')"
    decision_fault_stage="$(read_key "${decision_file}" 'FAULT_STAGE' 'unknown')"
    if [[ "${decision_fault_class}" != 'unknown' && "${decision_fault_class}" != 'none' ]]; then
      fault_class="${decision_fault_class}"
    fi
    if [[ "${decision_fault_stage}" != 'unknown' && "${decision_fault_stage}" != 'none' ]]; then
      fault_stage="${decision_fault_stage}"
    fi
    kill_phase_requested="$(read_key "${decision_file}" 'KILL_PHASE_REQUESTED' "${scenario_kill_phase}")"
    kill_phase_triggered="$(read_key "${decision_file}" 'KILL_PHASE_TRIGGERED' 'unknown')"
    kill_phase_gate_ok="$(read_key "${decision_file}" 'KILL_PHASE_GATE_OK' '0')"
    fault_observed_stage="$(read_key "${decision_file}" 'FAULT_OBSERVED_STAGE' 'NONE')"
    fault_match_ok="$(read_key "${decision_file}" 'FAULT_MATCH_OK' '0')"
    recover_result="$(read_key "${decision_file}" 'RECOVER_RESULT' 'unknown')"
    final_result="$(read_key "${decision_file}" 'FINAL_RESULT' 'UNKNOWN')"
    phase_snapshots_dir="$(read_key "${decision_file}" 'PHASE_SNAPSHOTS_DIR' 'MISSING')"
    lifecycle_events_file="$(read_key "${decision_file}" 'LIFECYCLE_EVENTS_FILE' 'MISSING')"
    lifecycle_summary_file="$(read_key "${decision_file}" 'LIFECYCLE_SUMMARY_FILE' 'MISSING')"
    session_id_before="$(read_key "${decision_file}" 'SESSION_ID_BEFORE' 'NA')"
    session_id_after_kill="$(read_key "${decision_file}" 'SESSION_ID_AFTER_KILL' 'NA')"
    session_id_after_recover="$(read_key "${decision_file}" 'SESSION_ID_AFTER_RECOVER' 'NA')"
    session_id_after_restart_ready="$(read_key "${decision_file}" 'SESSION_ID_AFTER_RESTART_READY' 'NA')"
  fi

  if [[ "${final_result}" == 'UNKNOWN' && "${test_rc}" -eq 77 ]]; then
    final_result='SKIP'
  fi
  if [[ "${recover_result}" == 'unknown' && "${final_result}" == 'SKIP' ]]; then
    recover_result='skipped'
  fi

  scenario_result='FAIL'
  if [[ "${injector_rc}" -eq 0 && "${test_rc}" -eq 0 && "${final_result}" == 'PASS' && "${kill_phase_gate_ok}" == '1' && "${kill_phase_triggered}" == "${kill_phase_requested}" ]] && \
     [[ "${scenario_fault_mode}" == 'none' || "${fault_match_ok}" == '1' ]]; then
    scenario_result='PASS'
    ((pass_count += 1))
  elif [[ "${injector_result}" == 'SKIPPED' || "${final_result}" == 'SKIP' || "${injector_rc}" -eq 77 || "${test_rc}" -eq 77 || "${skip_external}" == '1' ]]; then
    scenario_result='SKIP'
    ((skip_count += 1))
  else
    ((fail_count += 1))
  fi

  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' \
    "${scenario}" "${kill_phase_requested}" "${kill_phase_triggered}" "${kill_phase_gate_ok}" \
    "${fault_class}" "${fault_stage}" "${fault_observed_stage}" "${injector_result}" \
    "${injector_reason}" "${injector_rc}" "${test_rc}" "${fault_match_ok}" "${recover_result}" \
    "${final_result}" "${scenario_result}" "${phase_snapshots_dir}" "${lifecycle_events_file}" \
    "${lifecycle_summary_file}" "${session_id_before}" "${session_id_after_kill}" \
    "${session_id_after_recover}" "${session_id_after_restart_ready}" \
    "${decision_file_ref}" "${fault_status_file_ref}" >> "${MATRIX_RESULT_TSV}"

  json_row=$(cat <<EOF_JSON
    {
      "scenario": "$(json_escape "${scenario}")",
      "injector_mode": "$(json_escape "${scenario_injector_mode}")",
      "fault_mode": "$(json_escape "${scenario_fault_mode}")",
      "injector_rc": ${injector_rc},
      "injector_result": "$(json_escape "${injector_result}")",
      "injector_reason": "$(json_escape "${injector_reason}")",
      "injector_netem_supported": ${injector_netem_supported},
      "test_rc": ${test_rc},
      "kill_phase_requested": "$(json_escape "${kill_phase_requested}")",
      "kill_phase_triggered": "$(json_escape "${kill_phase_triggered}")",
      "kill_phase_gate_ok": ${kill_phase_gate_ok},
      "fault_class": "$(json_escape "${fault_class}")",
      "fault_stage": "$(json_escape "${fault_stage}")",
      "fault_observed_stage": "$(json_escape "${fault_observed_stage}")",
      "fault_match_ok": ${fault_match_ok},
      "skip_external": ${skip_external},
      "skip_step": "$(json_escape "${skip_step}")",
      "recover_result": "$(json_escape "${recover_result}")",
      "final_result": "$(json_escape "${final_result}")",
      "scenario_result": "$(json_escape "${scenario_result}")",
      "phase_snapshots_dir": "$(json_escape "${phase_snapshots_dir}")",
      "lifecycle_events_file": "$(json_escape "${lifecycle_events_file}")",
      "lifecycle_summary_file": "$(json_escape "${lifecycle_summary_file}")",
      "session_id_before": "$(json_escape "${session_id_before}")",
      "session_id_after_kill": "$(json_escape "${session_id_after_kill}")",
      "session_id_after_recover": "$(json_escape "${session_id_after_recover}")",
      "session_id_after_restart_ready": "$(json_escape "${session_id_after_restart_ready}")",
      "decision_file": "$(json_escape "${decision_file_ref}")",
      "fault_status_file": "$(json_escape "${fault_status_file_ref}")"
    }
EOF_JSON
)
  if [[ -n "${json_rows}" ]]; then
    json_rows+=$',\n'
  fi
  json_rows+="${json_row}"
done

matrix_result='FAIL'
matrix_rc=1
if (( fail_count == 0 )); then
  if (( pass_count == 0 && skip_count > 0 )); then
    matrix_result='SKIP'
    matrix_rc=77
  else
    matrix_result='PASS'
    matrix_rc=0
  fi
fi

cat > "${MATRIX_DECISION_FILE}" <<EOF_DECISION
MATRIX_RUN_ID=${MATRIX_RUN_ID}
MATRIX_DIR=${MATRIX_DIR}
SCENARIO_COUNT=${scenario_count}
PASS_COUNT=${pass_count}
FAIL_COUNT=${fail_count}
SKIP_COUNT=${skip_count}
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
  "skip_count": ${skip_count},
  "final_result": "${matrix_result}",
  "scenarios": [
${json_rows}
  ]
}
EOF_RESULT_JSON

echo "__MATRIX_FINAL_RESULT=${matrix_result}"
exit "${matrix_rc}"
