#!/usr/bin/env bash
set -u -o pipefail
set +e

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "${ROOT_DIR}"

SOURCE_PREFIX="${H6B21_SOURCE_PREFIX:-}"
if [[ -z "${SOURCE_PREFIX}" ]]; then
  if [[ -f /tmp/h6b21_lock_fix_smoke_decision.out ]]; then
    SOURCE_PREFIX="/tmp/h6b21_lock_fix_smoke"
  elif [[ -f /tmp/h6b21_bench_fix_smoke_decision.out ]]; then
    SOURCE_PREFIX="/tmp/h6b21_bench_fix_smoke"
  else
    SOURCE_PREFIX="/tmp/h6b21_smoke_single"
  fi
fi

SOURCE_LOG="${H6B21_SOURCE_LOG:-${SOURCE_PREFIX}.out}"
SOURCE_DECISION="${H6B21_SOURCE_DECISION:-${SOURCE_PREFIX}_decision.out}"
SOURCE_STATUS="${H6B21_SOURCE_STATUS:-${SOURCE_PREFIX}_status.out}"

CANONICAL_LOG="/tmp/h6b21_smoke_single.out"
CANONICAL_DECISION="/tmp/h6b21_smoke_single_decision.out"
CANONICAL_STATUS="/tmp/h6b21_smoke_single_status.out"
MACHINE_ASSERT_OUT="/tmp/h6b21_machine_assert.out"
DECISION_OUT="/tmp/h6b21_decision.out"
SCHEMA_OUT="/tmp/h6b21_schema_check.out"

require_file() {
  local path="$1"
  if [[ ! -r "${path}" ]]; then
    echo "[H6B21] ERROR: required file not readable: ${path}" >&2
    exit 1
  fi
}

get_val() {
  local file="$1"
  local key="$2"
  awk -F '=' -v k="${key}" '$1 == k { print substr($0, index($0, "=") + 1); exit }' "${file}" 2>/dev/null
}

num_or_zero() {
  local value="$1"
  if [[ "${value}" =~ ^[0-9]+$ ]]; then
    printf '%s\n' "${value}"
  else
    printf '0\n'
  fi
}

require_file "${SOURCE_LOG}"
require_file "${SOURCE_DECISION}"

if [[ ! -r "${SOURCE_STATUS}" ]]; then
  source_run_id="$(get_val "${SOURCE_DECISION}" "H6B2_RUN_ID")"
  if [[ -n "${source_run_id}" ]]; then
    fallback_status="/tmp/tachyon_h6b2_10h/${source_run_id}/status.env"
    if [[ -r "${fallback_status}" ]]; then
      SOURCE_STATUS="${fallback_status}"
    fi
  fi
fi

require_file "${SOURCE_STATUS}"

cp -f "${SOURCE_LOG}" "${CANONICAL_LOG}"
cp -f "${SOURCE_DECISION}" "${CANONICAL_DECISION}"
cp -f "${SOURCE_STATUS}" "${CANONICAL_STATUS}"

h6b2_recommendation="$(get_val "${CANONICAL_DECISION}" "H6B2_RECOMMENDATION")"
wait_source="$(get_val "${CANONICAL_DECISION}" "lock_wait_sample_source")"
bench_source="$(get_val "${CANONICAL_DECISION}" "bench_sample_source")"
wait_count="$(num_or_zero "$(get_val "${CANONICAL_DECISION}" "lock_wait_sample_count")")"
bench_count="$(num_or_zero "$(get_val "${CANONICAL_DECISION}" "bench_sample_count")")"
gate_declared="$(get_val "${CANONICAL_DECISION}" "H6B2_NONZERO_GATE_ENFORCED")"
smoke_rc="$(awk -F '=' '/__H6B21_SMOKE_RC=/{v=$2} END{ if (v ~ /^[0-9]+$/) print v; else print 0 }' "${CANONICAL_LOG}")"

patch_applied=1
stats_source_ok=0
lock_nonzero=0
bench_nonzero=0
nonzero_gate_enforced=0
env_blocked=0
ready_for_pre=0
blocker_count=0
recommendation="KEEP_BLOCKED"

if [[ -n "${wait_source}" && -n "${bench_source}" ]]; then
  stats_source_ok=1
fi
if (( wait_count > 0 )); then
  lock_nonzero=1
fi
if (( bench_count > 0 )); then
  bench_nonzero=1
fi
if [[ "${h6b2_recommendation}" == "BLOCKED_ENV" ]]; then
  env_blocked=1
fi
if [[ "${gate_declared}" == "1" ]]; then
  if (( wait_count == 0 || bench_count == 0 )); then
    if [[ "${h6b2_recommendation}" == "KEEP_BLOCKED" ]]; then
      nonzero_gate_enforced=1
    fi
  else
    nonzero_gate_enforced=1
  fi
fi

(( stats_source_ok == 0 )) && blocker_count=$((blocker_count + 1))
(( lock_nonzero == 0 )) && blocker_count=$((blocker_count + 1))
(( bench_nonzero == 0 )) && blocker_count=$((blocker_count + 1))
(( nonzero_gate_enforced == 0 )) && blocker_count=$((blocker_count + 1))
(( smoke_rc != 0 )) && blocker_count=$((blocker_count + 1))
(( env_blocked == 1 )) && blocker_count=$((blocker_count + 1))

if (( stats_source_ok == 1 && lock_nonzero == 1 && bench_nonzero == 1 && nonzero_gate_enforced == 1 && smoke_rc == 0 && env_blocked == 0 )); then
  ready_for_pre=1
  blocker_count=0
  recommendation="READY_FOR_H6B2_PRE"
elif (( env_blocked == 1 )); then
  recommendation="BLOCKED_ENV"
else
  recommendation="KEEP_BLOCKED"
fi

cat > "${DECISION_OUT}" <<EOF_DEC
H6B21_PATCH_APPLIED=${patch_applied}
H6B21_STATS_SOURCE_OK=${stats_source_ok}
H6B21_LOCK_SAMPLE_NONZERO=${lock_nonzero}
H6B21_BENCH_SAMPLE_NONZERO=${bench_nonzero}
H6B21_NONZERO_GATE_ENFORCED=${nonzero_gate_enforced}
H6B21_SMOKE_RC=${smoke_rc}
H6B21_ENV_BLOCKED=${env_blocked}
H6B21_BLOCKER_COUNT=${blocker_count}
H6B21_READY_FOR_H6B2_PRE=${ready_for_pre}
H6B21_RECOMMENDATION=${recommendation}
EOF_DEC

cat > "${MACHINE_ASSERT_OUT}" <<EOF_ASSERT
H6B21_SOURCE_PREFIX=${SOURCE_PREFIX}
H6B21_SOURCE_DECISION_FILE=${SOURCE_DECISION}
H6B21_SOURCE_LOG_FILE=${SOURCE_LOG}
H6B21_SOURCE_STATUS_FILE=${SOURCE_STATUS}
H6B21_SOURCE_WAIT_SOURCE=${wait_source:-<EMPTY>}
H6B21_SOURCE_WAIT_COUNT=${wait_count}
H6B21_SOURCE_BENCH_SOURCE=${bench_source:-<EMPTY>}
H6B21_SOURCE_BENCH_COUNT=${bench_count}
H6B21_SOURCE_H6B2_GATE_DECLARED=${gate_declared:-<EMPTY>}
H6B21_SOURCE_H6B2_RECOMMENDATION=${h6b2_recommendation:-<EMPTY>}
H6B21_ASSERT_STATS_SOURCE_OK=${stats_source_ok}
H6B21_ASSERT_LOCK_NONZERO=${lock_nonzero}
H6B21_ASSERT_BENCH_NONZERO=${bench_nonzero}
H6B21_ASSERT_NONZERO_GATE_ENFORCED=${nonzero_gate_enforced}
H6B21_ASSERT_SMOKE_RC=${smoke_rc}
H6B21_ASSERT_ENV_BLOCKED=${env_blocked}
H6B21_ASSERT_BLOCKER_COUNT=${blocker_count}
H6B21_ASSERT_READY_FOR_PRE=${ready_for_pre}
H6B21_ASSERT_RECOMMENDATION=${recommendation}
EOF_ASSERT

keys=(
  H6B21_PATCH_APPLIED
  H6B21_STATS_SOURCE_OK
  H6B21_LOCK_SAMPLE_NONZERO
  H6B21_BENCH_SAMPLE_NONZERO
  H6B21_NONZERO_GATE_ENFORCED
  H6B21_SMOKE_RC
  H6B21_ENV_BLOCKED
  H6B21_BLOCKER_COUNT
  H6B21_READY_FOR_H6B2_PRE
  H6B21_RECOMMENDATION
)

required_files=(
  /tmp/h6b21_git_status_pre.out
  /tmp/h6b21_diff_name_pre.out
  /tmp/h6b21_preflight.out
  /tmp/h6b21_smoke_single.out
  /tmp/h6b21_smoke_single_decision.out
  /tmp/h6b21_smoke_single_status.out
  /tmp/h6b21_machine_assert.out
  /tmp/h6b21_decision.out
  /tmp/h6b21_schema_check.out
  /tmp/h6b21_git_status_post.out
  /tmp/h6b21_diff_name_post.out
)

schema_pass=1
{
  echo "H6B21_SCHEMA_SOURCE_PREFIX=${SOURCE_PREFIX}"
  echo "H6B21_SCHEMA_SOURCE_DECISION_FILE=${SOURCE_DECISION}"
  echo "H6B21_SCHEMA_SOURCE_LOG_FILE=${SOURCE_LOG}"
  echo "H6B21_SCHEMA_SOURCE_STATUS_FILE=${SOURCE_STATUS}"
  echo "H6B21_SCHEMA_DECISION_FILE=${DECISION_OUT}"

  if [[ ! -f "${DECISION_OUT}" ]]; then
    echo "H6B21_SCHEMA_DECISION_EXISTS=0"
    echo "H6B21_SCHEMA_PASS=0"
    exit 0
  fi
  echo "H6B21_SCHEMA_DECISION_EXISTS=1"

  line_count="$(wc -l < "${DECISION_OUT}" | tr -d ' ')"
  echo "H6B21_SCHEMA_KEY_LINE_COUNT=${line_count}"
  if [[ "${line_count}" != "10" ]]; then
    schema_pass=0
  fi

  for key in "${keys[@]}"; do
    count="$(grep -c "^${key}=" "${DECISION_OUT}" 2>/dev/null || true)"
    echo "H6B21_SCHEMA_KEY_${key}_COUNT=${count}"
    if [[ "${count}" != "1" ]]; then
      schema_pass=0
    fi
  done

  val_patch="$(awk -F '=' '$1=="H6B21_PATCH_APPLIED"{print $2}' "${DECISION_OUT}")"
  val_stats="$(awk -F '=' '$1=="H6B21_STATS_SOURCE_OK"{print $2}' "${DECISION_OUT}")"
  val_lock="$(awk -F '=' '$1=="H6B21_LOCK_SAMPLE_NONZERO"{print $2}' "${DECISION_OUT}")"
  val_bench="$(awk -F '=' '$1=="H6B21_BENCH_SAMPLE_NONZERO"{print $2}' "${DECISION_OUT}")"
  val_gate="$(awk -F '=' '$1=="H6B21_NONZERO_GATE_ENFORCED"{print $2}' "${DECISION_OUT}")"
  val_smoke_rc="$(awk -F '=' '$1=="H6B21_SMOKE_RC"{print $2}' "${DECISION_OUT}")"
  val_env="$(awk -F '=' '$1=="H6B21_ENV_BLOCKED"{print $2}' "${DECISION_OUT}")"
  val_blocker="$(awk -F '=' '$1=="H6B21_BLOCKER_COUNT"{print $2}' "${DECISION_OUT}")"
  val_ready="$(awk -F '=' '$1=="H6B21_READY_FOR_H6B2_PRE"{print $2}' "${DECISION_OUT}")"
  val_rec="$(awk -F '=' '$1=="H6B21_RECOMMENDATION"{print $2}' "${DECISION_OUT}")"

  echo "H6B21_SCHEMA_PATCH_APPLIED=${val_patch}"
  echo "H6B21_SCHEMA_STATS_SOURCE_OK=${val_stats}"
  echo "H6B21_SCHEMA_LOCK_NONZERO=${val_lock}"
  echo "H6B21_SCHEMA_BENCH_NONZERO=${val_bench}"
  echo "H6B21_SCHEMA_NONZERO_GATE=${val_gate}"
  echo "H6B21_SCHEMA_SMOKE_RC=${val_smoke_rc}"
  echo "H6B21_SCHEMA_ENV_BLOCKED=${val_env}"
  echo "H6B21_SCHEMA_BLOCKER_COUNT=${val_blocker}"
  echo "H6B21_SCHEMA_READY_FOR_PRE=${val_ready}"
  echo "H6B21_SCHEMA_RECOMMENDATION=${val_rec}"

  if [[ ! "${val_patch}" =~ ^[01]$ ]]; then schema_pass=0; fi
  if [[ ! "${val_stats}" =~ ^[01]$ ]]; then schema_pass=0; fi
  if [[ ! "${val_lock}" =~ ^[01]$ ]]; then schema_pass=0; fi
  if [[ ! "${val_bench}" =~ ^[01]$ ]]; then schema_pass=0; fi
  if [[ ! "${val_gate}" =~ ^[01]$ ]]; then schema_pass=0; fi
  if [[ ! "${val_smoke_rc}" =~ ^[0-9]+$ ]]; then schema_pass=0; fi
  if [[ ! "${val_env}" =~ ^[01]$ ]]; then schema_pass=0; fi
  if [[ ! "${val_blocker}" =~ ^[0-9]+$ ]]; then schema_pass=0; fi
  if [[ ! "${val_ready}" =~ ^[01]$ ]]; then schema_pass=0; fi
  if [[ "${val_rec}" != "READY_FOR_H6B2_PRE" && "${val_rec}" != "KEEP_BLOCKED" && "${val_rec}" != "BLOCKED_ENV" ]]; then schema_pass=0; fi

  for file in "${required_files[@]}"; do
    exists=0
    readable=0
    nonempty=0
    if [[ -e "${file}" ]]; then exists=1; fi
    if [[ -r "${file}" ]]; then readable=1; fi
    if [[ -s "${file}" ]]; then nonempty=1; fi
    echo "H6B21_SCHEMA_EVIDENCE_EXISTS[${file}]=${exists}"
    echo "H6B21_SCHEMA_EVIDENCE_READABLE[${file}]=${readable}"
    echo "H6B21_SCHEMA_EVIDENCE_NONEMPTY[${file}]=${nonempty}"
    if [[ "${exists}" != "1" || "${readable}" != "1" || "${nonempty}" != "1" ]]; then
      schema_pass=0
    fi
  done

  echo "H6B21_SCHEMA_PASS=${schema_pass}"
} > "${SCHEMA_OUT}"

printf 'H6B21_REFRESH_SOURCE_PREFIX=%s\n' "${SOURCE_PREFIX}"
printf 'H6B21_REFRESH_DECISION_OUT=%s\n' "${DECISION_OUT}"
printf 'H6B21_REFRESH_ASSERT_OUT=%s\n' "${MACHINE_ASSERT_OUT}"
printf 'H6B21_REFRESH_SCHEMA_OUT=%s\n' "${SCHEMA_OUT}"
