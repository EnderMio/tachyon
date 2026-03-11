#!/usr/bin/env bash
set -u -o pipefail
set +e

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "${ROOT_DIR}"

log() {
  printf '%s %s\n' '[V2PROTOCOL]' "$*" >&2
}

fail() {
  log "ERROR: $*"
  exit 1
}

usage() {
  cat <<'EOF'
Usage: bash tests/scripts/run_v2_protocol_suite.sh [options]

Options:
  --run-id <id>              Stable protocol run identifier.
  --output-root <path>       Root directory for unified protocol outputs; tmpfs/RAM disks are rejected.
  --warmup-runs <n>          Warmup count shared by thesis/real-world; W4 is wrapped externally.
  --warmup <n>               Alias for --warmup-runs.
  --repeat <n>               Measured repeat count shared by thesis/real-world; W4 is wrapped externally.
  --dry-run                  Use each suite's dry-run mode.
  --suites <csv>             Subset of suites: thesis,w4,real_world,w5.
  --w4-matrix-profile <id>   W4 matrix profile: single,w4_create_v2,w4_update_v2,w4_smoke.
  --help                     Show this message.

Output layout:
  <output-root>/<run-id>/
    protocol_summary.json
    protocol_summary.txt
    decision.out
    logs/
    suite_runs/
    targets/
EOF
}

require_cmd() {
  local name="$1"
  if ! command -v "${name}" >/dev/null 2>&1; then
    fail "command not found: ${name}"
  fi
}

is_uint() {
  [[ "$1" =~ ^[0-9]+$ ]]
}

ensure_nonnegative_uint() {
  local name="$1"
  local value="$2"
  if ! is_uint "${value}"; then
    fail "${name} must be a non-negative integer (got '${value}')"
  fi
}

ensure_positive_uint() {
  local name="$1"
  local value="$2"
  if ! is_uint "${value}" || (( value <= 0 )); then
    fail "${name} must be a positive integer (got '${value}')"
  fi
}

shell_join() {
  local joined=""
  local quoted
  local part
  for part in "$@"; do
    printf -v quoted '%q' "${part}"
    if [[ -n "${joined}" ]]; then
      joined+=" "
    fi
    joined+="${quoted}"
  done
  printf '%s\n' "${joined}"
}

resolve_path() {
  python3 - "$ROOT_DIR" "$1" <<'PY'
import pathlib
import sys

root = pathlib.Path(sys.argv[1])
raw = pathlib.Path(sys.argv[2]).expanduser()
path = raw if raw.is_absolute() else root / raw
print(path.resolve())
PY
}

ensure_output_root_not_memory_backed() {
  local path="$1"
  local reason=''
  local rc=0

  reason="$(python3 - "${path}" <<'PY'
import os
import pathlib
import plistlib
import shutil
import subprocess
import sys


def decode_mount_field(value: str) -> str:
    return (
        value.replace('\\040', ' ')
        .replace('\\011', '\t')
        .replace('\\012', '\n')
        .replace('\\134', '\\')
    )


def nearest_existing(path: pathlib.Path) -> pathlib.Path:
    candidate = path
    while not candidate.exists():
        parent = candidate.parent
        if parent == candidate:
            break
        candidate = parent
    return candidate


def linux_reason(candidate: pathlib.Path):
    target = os.path.realpath(str(candidate))
    best_mount = None
    best_fstype = None
    with open('/proc/self/mountinfo', encoding='utf-8') as fp:
        for line in fp:
            left, right = line.rstrip('\n').split(' - ', 1)
            fields = left.split()
            mount_point = decode_mount_field(fields[4])
            fstype = right.split()[0]
            normalized_mount = mount_point.rstrip('/') or '/'
            if target == mount_point or target.startswith(normalized_mount + '/'):
                if best_mount is None or len(mount_point) > len(best_mount):
                    best_mount = mount_point
                    best_fstype = fstype
    if best_fstype in {'tmpfs', 'ramfs'}:
        return f'{best_fstype} mount {best_mount}'
    return None


def darwin_reason(candidate: pathlib.Path):
    df_result = subprocess.run(
        ['df', '-P', str(candidate)],
        capture_output=True,
        text=True,
        check=False,
    )
    if df_result.returncode != 0:
        raise RuntimeError(df_result.stderr.strip() or 'df -P failed')

    lines = [line for line in df_result.stdout.splitlines() if line.strip()]
    if len(lines) < 2:
        raise RuntimeError('unexpected df -P output')

    source = lines[1].split()[0]
    source_lower = source.lower()
    if source_lower == 'tmpfs' or source_lower.startswith('ram://'):
        return f'{source} for {candidate}'

    hdiutil = shutil.which('hdiutil')
    if not source.startswith('/dev/disk') or not hdiutil:
        return None

    info_result = subprocess.run([hdiutil, 'info', '-plist'], capture_output=True, check=False)
    if info_result.returncode != 0 or not info_result.stdout:
        return None

    payload = plistlib.loads(info_result.stdout)
    for image in payload.get('images', []):
        image_path = image.get('image-path') or image.get('image-path-name') or image.get('image-alias') or ''
        if isinstance(image_path, bytes):
            image_path = image_path.decode('utf-8', errors='replace')
        if not str(image_path).startswith('ram://'):
            continue
        for entity in image.get('system-entities', []):
            if entity.get('dev-entry') == source:
                return f'ram:// device {source}'
    return None


candidate = nearest_existing(pathlib.Path(sys.argv[1]).expanduser())

try:
    if sys.platform.startswith('linux'):
        reason = linux_reason(candidate)
    elif sys.platform == 'darwin':
        reason = darwin_reason(candidate)
    else:
        reason = None
except Exception as exc:
    print(f'ERROR:{exc}')
    sys.exit(2)

if reason is not None:
    print(reason)
    sys.exit(1)
PY
)" || rc=$?

  case "${rc}" in
    0)
      ;;
    1)
      fail "--output-root must not be on tmpfs or a memory-backed disk (path=${path}; ${reason})"
      ;;
    *)
      fail "failed to inspect --output-root mount (path=${path}; ${reason:-unknown error})"
      ;;
  esac
}

runner_supports_flag() {
  local runner="$1"
  local flag="$2"
  python3 "${runner}" --help 2>/dev/null | grep -Fq -- "${flag}"
}

require_runner_flag() {
  local runner="$1"
  local flag="$2"
  if ! runner_supports_flag "${runner}" "${flag}"; then
    fail "runner does not support required flag ${flag}: ${runner}"
  fi
}

utc_now() {
  date -u +%Y-%m-%dT%H:%M:%SZ
}

default_run_id() {
  date -u +v2-protocol-%Y%m%dT%H%M%SZ
}

build_sample_metadata() {
  local warmup_runs="$1"
  local repeat="$2"
  local seq="$3"
  local sample_kind
  local sample_index
  local temperature_label
  local label

  if (( seq <= warmup_runs )); then
    sample_kind='warmup'
    sample_index="${seq}"
  else
    sample_kind='measured'
    sample_index="$((seq - warmup_runs))"
  fi

  if (( seq == 1 )); then
    temperature_label='cold'
  else
    temperature_label='hot'
  fi

  printf -v label '%s%02d_%s' "${sample_kind}" "${sample_index}" "${temperature_label}"
  printf '%s\t%s\t%s\t%s\n' "${sample_kind}" "${sample_index}" "${seq}" "${label}"
}

record_invocation() {
  local suite="$1"
  local label="$2"
  local sample_kind="$3"
  local sample_index="$4"
  local sample_sequence="$5"
  local temperature_label="$6"
  local adapter="$7"
  local output_dir="$8"
  local aggregate_summary_path="$9"
  shift 9
  local manifest_path="$1"
  local decision_path="$2"
  local env_summary_path="$3"
  local result_csv="$4"
  local stdout_log="$5"
  local stderr_log="$6"
  local command_log="$7"
  local exit_code="$8"

  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' \
    "${suite}" \
    "${label}" \
    "${sample_kind}" \
    "${sample_index}" \
    "${sample_sequence}" \
    "${temperature_label}" \
    "${adapter}" \
    "${output_dir}" \
    "${aggregate_summary_path}" \
    "${manifest_path}" \
    "${decision_path}" \
    "${env_summary_path}" \
    "${result_csv}" \
    "${stdout_log}" \
    "${stderr_log}" \
    "${command_log}" \
    "${exit_code}" >> "${INVOCATIONS_TSV}"
}

run_invocation() {
  local suite="$1"
  local label="$2"
  local sample_kind="$3"
  local sample_index="$4"
  local sample_sequence="$5"
  local temperature_label="$6"
  local adapter="$7"
  local output_dir="$8"
  local aggregate_summary_path="$9"
  shift 9

  local manifest_path="$1"
  local decision_path="$2"
  local env_summary_path="$3"
  local result_csv="$4"
  shift 4

  local log_stem="${suite}"
  if [[ -n "${label}" ]]; then
    log_stem+="__${label}"
  fi

  local stdout_log="${PROTOCOL_LOGS_DIR}/${log_stem}.stdout.log"
  local stderr_log="${PROTOCOL_LOGS_DIR}/${log_stem}.stderr.log"
  local command_log="${PROTOCOL_LOGS_DIR}/${log_stem}.command.txt"
  local command_line
  local rc

  command_line="$(shell_join "$@")"
  printf '%s\n' "${command_line}" > "${command_log}"

  log "suite=${suite} label=${label:-native} output_dir=${output_dir}"
  "$@" > "${stdout_log}" 2> "${stderr_log}"
  rc=$?

  if (( rc == 0 )); then
    log "suite=${suite} label=${label:-native} rc=0"
  else
    log "suite=${suite} label=${label:-native} rc=${rc} stderr_log=${stderr_log}"
    OVERALL_EXIT_CODE=1
  fi

  record_invocation \
    "${suite}" \
    "${label}" \
    "${sample_kind}" \
    "${sample_index}" \
    "${sample_sequence}" \
    "${temperature_label}" \
    "${adapter}" \
    "${output_dir}" \
    "${aggregate_summary_path}" \
    "${manifest_path}" \
    "${decision_path}" \
    "${env_summary_path}" \
    "${result_csv}" \
    "${stdout_log}" \
    "${stderr_log}" \
    "${command_log}" \
    "${rc}"
}

RUN_ID=''
OUTPUT_ROOT='tests/benchmarks/runs/v2_protocol'
WARMUP_RUNS=0
REPEAT=1
DRY_RUN=0
SUITES='thesis,w4,real_world,w5'
W4_MATRIX_PROFILE='single'

while [[ $# -gt 0 ]]; do
  case "$1" in
    --run-id)
      [[ $# -ge 2 ]] || fail "missing value for --run-id"
      RUN_ID="$2"
      shift 2
      ;;
    --output-root)
      [[ $# -ge 2 ]] || fail "missing value for --output-root"
      OUTPUT_ROOT="$2"
      shift 2
      ;;
    --warmup-runs|--warmup)
      [[ $# -ge 2 ]] || fail "missing value for --warmup-runs"
      WARMUP_RUNS="$2"
      shift 2
      ;;
    --repeat|--repeats)
      [[ $# -ge 2 ]] || fail "missing value for --repeat"
      REPEAT="$2"
      shift 2
      ;;
    --dry-run)
      DRY_RUN=1
      shift
      ;;
    --suites)
      [[ $# -ge 2 ]] || fail "missing value for --suites"
      SUITES="$2"
      shift 2
      ;;
    --w4-matrix-profile)
      [[ $# -ge 2 ]] || fail "missing value for --w4-matrix-profile"
      W4_MATRIX_PROFILE="$2"
      shift 2
      ;;
    --help|-h)
      usage
      exit 0
      ;;
    *)
      fail "unknown option: $1"
      ;;
  esac
done

require_cmd bash
require_cmd python3

ensure_nonnegative_uint 'warmup-runs' "${WARMUP_RUNS}"
ensure_positive_uint 'repeat' "${REPEAT}"

case "${W4_MATRIX_PROFILE}" in
  single|w4_create_v2|w4_update_v2|w4_smoke)
    ;;
  *)
    fail "unsupported --w4-matrix-profile '${W4_MATRIX_PROFILE}'"
    ;;
esac

if [[ -z "${RUN_ID}" ]]; then
  RUN_ID="$(default_run_id)"
fi

THESIS_RUNNER='tests/benchmarks/run_thesis_final_suite.py'
W4_RUNNER='tests/benchmarks/run_cfitsio_suite.py'
REAL_WORLD_RUNNER='tests/benchmarks/run_fits_real_world_suite.py'
W5_RUNNER='tests/scripts/run_w5_ke7_matrix.sh'
CLEANUP_TARGETS_FLAG='--cleanup-targets'

OUTPUT_ROOT="$(resolve_path "${OUTPUT_ROOT}")"
ensure_output_root_not_memory_backed "${OUTPUT_ROOT}"
RUN_ROOT="${OUTPUT_ROOT}/${RUN_ID}"
PROTOCOL_LOGS_DIR="${RUN_ROOT}/logs"
SUITE_RUNS_DIR="${RUN_ROOT}/suite_runs"
TARGETS_DIR="${RUN_ROOT}/targets"
INVOCATIONS_TSV="${RUN_ROOT}/protocol_invocations.tsv"
SUMMARY_JSON="${RUN_ROOT}/protocol_summary.json"
SUMMARY_TXT="${RUN_ROOT}/protocol_summary.txt"
DECISION_OUT="${RUN_ROOT}/decision.out"
STARTED_AT_UTC="$(utc_now)"
MODE='EXECUTION'
OVERALL_EXIT_CODE=0

if (( DRY_RUN == 1 )); then
  MODE='DRY_RUN'
fi

if [[ -e "${RUN_ROOT}" && -n "$(find "${RUN_ROOT}" -mindepth 1 -maxdepth 1 -print -quit 2>/dev/null)" ]]; then
  fail "run root already exists and is not empty: ${RUN_ROOT}"
fi

mkdir -p "${PROTOCOL_LOGS_DIR}" "${SUITE_RUNS_DIR}" "${TARGETS_DIR}"
printf '%s\n' 'suite	label	sample_kind	sample_index	sample_sequence	temperature_label	adapter	output_dir	aggregate_summary_path	manifest_path	decision_path	env_summary_path	result_csv	stdout_log	stderr_log	command_log	exit_code' > "${INVOCATIONS_TSV}"

IFS=',' read -r -a REQUESTED_SUITES <<< "${SUITES}"
SELECTED_SUITES=()
for raw_suite in "${REQUESTED_SUITES[@]}"; do
  suite_seen=0
  suite="${raw_suite//[[:space:]]/}"
  [[ -n "${suite}" ]] || continue
  case "${suite}" in
    thesis|w4|real_world|w5)
      for selected_suite in "${SELECTED_SUITES[@]}"; do
        if [[ "${selected_suite}" == "${suite}" ]]; then
          suite_seen=1
          break
        fi
      done
      if (( suite_seen == 0 )); then
        SELECTED_SUITES+=("${suite}")
      fi
      ;;
    *)
      fail "unsupported suite '${suite}'"
      ;;
  esac
done

if (( ${#SELECTED_SUITES[@]} == 0 )); then
  fail 'at least one suite must be selected'
fi

SELECTED_SUITES_CSV="$(IFS=,; printf '%s' "${SELECTED_SUITES[*]}")"

for suite in "${SELECTED_SUITES[@]}"; do
  case "${suite}" in
    thesis)
      require_runner_flag "${THESIS_RUNNER}" "${CLEANUP_TARGETS_FLAG}"
      thesis_output_dir="${SUITE_RUNS_DIR}/thesis"
      mkdir -p "${thesis_output_dir}"
      thesis_cmd=(
        python3
        "${THESIS_RUNNER}"
        --run-id "${RUN_ID}"
        --output-dir "${thesis_output_dir}"
        --output "${thesis_output_dir}/legacy_results.csv"
        --warmup-runs "${WARMUP_RUNS}"
        --repeat "${REPEAT}"
        "${CLEANUP_TARGETS_FLAG}"
      )
      if (( DRY_RUN == 1 )); then
        thesis_cmd+=(--dry-run)
      fi
      run_invocation \
        'thesis' \
        '' \
        'suite' \
        '0' \
        '0' \
        'suite' \
        'runner_native_protocol' \
        "${thesis_output_dir}" \
        "${thesis_output_dir}/aggregate_summary.json" \
        "${thesis_output_dir}/manifest.json" \
        "${thesis_output_dir}/decision.out" \
        "${thesis_output_dir}/env_summary.json" \
        "${thesis_output_dir}/results.csv" \
        "${thesis_cmd[@]}"
      ;;
    w4)
      require_runner_flag "${W4_RUNNER}" "${CLEANUP_TARGETS_FLAG}"
      total_w4_samples=$((WARMUP_RUNS + REPEAT))
      sample_seq=1
      while (( sample_seq <= total_w4_samples )); do
        sample_meta="$(build_sample_metadata "${WARMUP_RUNS}" "${REPEAT}" "${sample_seq}")"
        IFS=$'\t' read -r sample_kind sample_index sample_sequence sample_label <<< "${sample_meta}"
        w4_output_dir="${SUITE_RUNS_DIR}/w4/${sample_label}"
        w4_target_root="${TARGETS_DIR}/w4/${sample_label}"
        mkdir -p "${w4_output_dir}" "${w4_target_root}"
        w4_cmd=(
          python3
          "${W4_RUNNER}"
          --run-id "${RUN_ID}"
          --output-dir "${w4_output_dir}"
          --matrix-profile "${W4_MATRIX_PROFILE}"
          --target-root "${w4_target_root}"
          "${CLEANUP_TARGETS_FLAG}"
        )
        if (( DRY_RUN == 1 )); then
          w4_cmd+=(--dry-run)
        fi
        run_invocation \
          'w4' \
          "${sample_label}" \
          "${sample_kind}" \
          "${sample_index}" \
          "${sample_sequence}" \
          "$([[ "${sample_label}" == *_cold ]] && printf 'cold' || printf 'hot')" \
          'wrapper_sample_loop' \
          "${w4_output_dir}" \
          '' \
          "${w4_output_dir}/manifest.json" \
          "${w4_output_dir}/decision.out" \
          "${w4_output_dir}/env_summary.json" \
          "${w4_output_dir}/results.csv" \
          "${w4_cmd[@]}"
        sample_seq=$((sample_seq + 1))
      done
      ;;
    real_world)
      require_runner_flag "${REAL_WORLD_RUNNER}" "${CLEANUP_TARGETS_FLAG}"
      real_world_output_dir="${SUITE_RUNS_DIR}/real_world"
      real_world_target_root="${TARGETS_DIR}/real_world"
      mkdir -p "${real_world_output_dir}" "${real_world_target_root}"
      real_world_cmd=(
        python3
        "${REAL_WORLD_RUNNER}"
        --run-id "${RUN_ID}"
        --output-dir "${real_world_output_dir}"
        --target-root "${real_world_target_root}"
        --warmup-runs "${WARMUP_RUNS}"
        --repeat "${REPEAT}"
        "${CLEANUP_TARGETS_FLAG}"
      )
      if (( DRY_RUN == 1 )); then
        real_world_cmd+=(--dry-run)
      fi
      run_invocation \
        'real_world' \
        '' \
        'suite' \
        '0' \
        '0' \
        'suite' \
        'runner_native_protocol' \
        "${real_world_output_dir}" \
        "${real_world_output_dir}/aggregate_summary.json" \
        "${real_world_output_dir}/manifest.json" \
        "${real_world_output_dir}/decision.out" \
        "${real_world_output_dir}/env_summary.json" \
        "${real_world_output_dir}/results.csv" \
        "${real_world_cmd[@]}"
      ;;
    w5)
      w5_output_dir="${SUITE_RUNS_DIR}/w5"
      mkdir -p "${w5_output_dir}"
      w5_cmd=(
        env
        "W5_KE7_RUN_ID=${RUN_ID}"
        "W5_KE7_MATRIX_ROOT=${w5_output_dir}"
        "W5_KE7_INDEX_FILE=${w5_output_dir}/matrix_summary.tsv"
      )
      if (( DRY_RUN == 1 )); then
        w5_cmd+=("W5_KE7_DRY_RUN=1")
      fi
      w5_cmd+=(bash "${W5_RUNNER}")
      run_invocation \
        'w5' \
        'matrix' \
        'suite' \
        '0' \
        '0' \
        'steady' \
        'wrapper_matrix_runner' \
        "${w5_output_dir}" \
        "${w5_output_dir}/matrix_summary.json" \
        "${w5_output_dir}/manifest.json" \
        "${w5_output_dir}/decision.out" \
        "${w5_output_dir}/status.env" \
        "${w5_output_dir}/matrix_summary.tsv" \
        "${w5_cmd[@]}"
      ;;
  esac
done

ENDED_AT_UTC="$(utc_now)"

python3 - \
  "${INVOCATIONS_TSV}" \
  "${SUMMARY_JSON}" \
  "${SUMMARY_TXT}" \
  "${DECISION_OUT}" \
  "${RUN_ID}" \
  "${OUTPUT_ROOT}" \
  "${RUN_ROOT}" \
  "${MODE}" \
  "${WARMUP_RUNS}" \
  "${REPEAT}" \
  "${STARTED_AT_UTC}" \
  "${ENDED_AT_UTC}" \
  "${OVERALL_EXIT_CODE}" \
  "${W4_MATRIX_PROFILE}" \
  "${SELECTED_SUITES_CSV}" <<'PY'
import csv
import json
import pathlib
import sys
from collections import defaultdict


def load_json(path_text: str):
    path = pathlib.Path(path_text)
    if not path.exists():
        return None
    return json.loads(path.read_text())


invocations_path = pathlib.Path(sys.argv[1])
summary_json_path = pathlib.Path(sys.argv[2])
summary_txt_path = pathlib.Path(sys.argv[3])
decision_out_path = pathlib.Path(sys.argv[4])
protocol_run_id = sys.argv[5]
output_root = sys.argv[6]
run_root = pathlib.Path(sys.argv[7])
mode = sys.argv[8]
warmup_runs = int(sys.argv[9])
repeat = int(sys.argv[10])
started_at = sys.argv[11]
ended_at = sys.argv[12]
overall_exit_code = int(sys.argv[13])
w4_matrix_profile = sys.argv[14]
requested_suites = [token.strip() for token in sys.argv[15].split(',') if token.strip()]
dry_run = mode == 'DRY_RUN'

rows = []
with invocations_path.open(newline='') as fp:
    reader = csv.DictReader(fp, delimiter='\t')
    rows.extend(reader)

expected_mode = 'DRY_RUN' if mode == 'DRY_RUN' else 'EXECUTION'
suite_rollups = []
all_artifacts_present = True
all_run_ids_match = True
all_modes_match = True
all_output_dirs_match = True
all_exit_codes_zero = overall_exit_code == 0
w4_sample_count_ok = True

grouped = defaultdict(list)
for row in rows:
    grouped[row['suite']].append(row)

for suite in requested_suites:
    invocations = grouped.get(suite, [])
    suite_entries = []
    suite_exit_codes_ok = True
    suite_artifacts_ok = True
    suite_run_ids_ok = True
    suite_modes_ok = True
    suite_output_dirs_ok = True

    expected_invocation_count = 1
    expected_aggregate = suite in {'thesis', 'real_world', 'w5'}
    if suite == 'w4':
        expected_invocation_count = warmup_runs + repeat
        w4_sample_count_ok = len(invocations) == expected_invocation_count

    for row in invocations:
        manifest = load_json(row['manifest_path'])
        aggregate_exists = True
        if row['aggregate_summary_path']:
            aggregate_exists = pathlib.Path(row['aggregate_summary_path']).exists()
        artifacts_exist = {
            'result_csv': pathlib.Path(row['result_csv']).exists(),
            'manifest': pathlib.Path(row['manifest_path']).exists(),
            'decision': pathlib.Path(row['decision_path']).exists(),
            'env_summary': pathlib.Path(row['env_summary_path']).exists(),
            'aggregate_summary': aggregate_exists,
            'stdout_log': pathlib.Path(row['stdout_log']).exists(),
            'stderr_log': pathlib.Path(row['stderr_log']).exists(),
            'command_log': pathlib.Path(row['command_log']).exists(),
        }

        if not expected_aggregate:
            artifacts_exist['aggregate_summary'] = True

        invocation_exit_ok = int(row['exit_code']) == 0
        manifest_run_id_ok = manifest is not None and manifest.get('run_id') == protocol_run_id
        manifest_mode_ok = manifest is not None and manifest.get('mode') == expected_mode
        manifest_output_dir_ok = manifest is not None and manifest.get('output_dir') == row['output_dir']

        suite_exit_codes_ok = suite_exit_codes_ok and invocation_exit_ok
        suite_artifacts_ok = suite_artifacts_ok and all(artifacts_exist.values())
        suite_run_ids_ok = suite_run_ids_ok and manifest_run_id_ok
        suite_modes_ok = suite_modes_ok and manifest_mode_ok
        suite_output_dirs_ok = suite_output_dirs_ok and manifest_output_dir_ok

        suite_entries.append(
            {
                'label': row['label'],
                'sample_kind': row['sample_kind'],
                'sample_index': int(row['sample_index']),
                'sample_sequence': int(row['sample_sequence']),
                'temperature_label': row['temperature_label'],
                'adapter': row['adapter'],
                'exit_code': int(row['exit_code']),
                'output_dir': row['output_dir'],
                'result_csv': row['result_csv'],
                'aggregate_summary_path': row['aggregate_summary_path'] or None,
                'manifest_path': row['manifest_path'],
                'decision_path': row['decision_path'],
                'env_summary_path': row['env_summary_path'],
                'stdout_log': row['stdout_log'],
                'stderr_log': row['stderr_log'],
                'command_log': row['command_log'],
                'manifest': manifest,
                'credibility_checks': {
                    'exit_code_zero': invocation_exit_ok,
                    'required_artifacts_present': all(artifacts_exist.values()),
                    'manifest_run_id_matches': manifest_run_id_ok,
                    'manifest_mode_matches': manifest_mode_ok,
                    'manifest_output_dir_matches': manifest_output_dir_ok,
                },
            }
        )

    all_artifacts_present = all_artifacts_present and suite_artifacts_ok
    all_run_ids_match = all_run_ids_match and suite_run_ids_ok
    all_modes_match = all_modes_match and suite_modes_ok
    all_output_dirs_match = all_output_dirs_match and suite_output_dirs_ok
    all_exit_codes_zero = all_exit_codes_zero and suite_exit_codes_ok

    native_protocol = suite in {'thesis', 'real_world'}
    protocol_adapter = 'runner_native_protocol' if native_protocol else ('wrapper_matrix_runner' if suite == 'w5' else 'wrapper_sample_loop')
    suite_rollups.append(
        {
            'suite': suite,
            'expected_invocation_count': expected_invocation_count,
            'actual_invocation_count': len(invocations),
            'native_protocol_support': native_protocol,
            'protocol_adapter': protocol_adapter,
            'protocol_contract': {
                'run_id': protocol_run_id,
                'output_root': output_root,
                'run_root': str(run_root),
                'dry_run': dry_run,
                'warmup_runs': warmup_runs,
                'repeat': repeat,
            },
            'warmup_runs': warmup_runs if native_protocol else 0,
            'repeat': repeat if native_protocol else 1,
            'effective_suite_contract': {
                'warmup_runs': warmup_runs if native_protocol else 0,
                'repeat': repeat if native_protocol else 1,
                'dry_run': dry_run,
            },
            'w4_matrix_profile': w4_matrix_profile if suite == 'w4' else None,
            'credibility_checks': {
                'all_exit_codes_zero': suite_exit_codes_ok,
                'all_required_artifacts_present': suite_artifacts_ok,
                'all_manifest_run_ids_match': suite_run_ids_ok,
                'all_manifest_modes_match': suite_modes_ok,
                'all_manifest_output_dirs_match': suite_output_dirs_ok,
                'expected_invocation_count_match': len(invocations) == expected_invocation_count,
            },
            'invocations': suite_entries,
        }
    )

credibility_ok = all(
    [
        all_exit_codes_zero,
        all_artifacts_present,
        all_run_ids_match,
        all_modes_match,
        all_output_dirs_match,
        w4_sample_count_ok,
    ]
)

status = 'FAILED'
if credibility_ok and all_exit_codes_zero:
    status = 'DRY_RUN_READY' if mode == 'DRY_RUN' else 'SUCCESS'

payload = {
    'protocol': {
        'name': 'v2_protocol_suite',
        'run_id': protocol_run_id,
        'mode': mode,
        'warmup_runs': warmup_runs,
        'repeat': repeat,
        'requested_suites': requested_suites,
        'output_root': output_root,
        'run_root': str(run_root),
        'started_at_utc': started_at,
        'ended_at_utc': ended_at,
        'w4_matrix_profile': w4_matrix_profile,
    },
    'status': status,
    'overall_exit_code': overall_exit_code if overall_exit_code != 0 else 0,
    'credibility_checks': {
        'all_exit_codes_zero': all_exit_codes_zero,
        'all_required_artifacts_present': all_artifacts_present,
        'all_manifest_run_ids_match': all_run_ids_match,
        'all_manifest_modes_match': all_modes_match,
        'all_manifest_output_dirs_match': all_output_dirs_match,
        'w4_expected_sample_count_match': w4_sample_count_ok,
        'credibility_ok': credibility_ok,
    },
    'suite_rollups': suite_rollups,
}

summary_json_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + '\n')

lines = [
    f"[protocol] run_id={protocol_run_id} mode={mode} status={status} warmup_runs={warmup_runs} repeat={repeat}",
    (
        '[credibility] '
        f"exit_codes_zero={int(all_exit_codes_zero)} "
        f"artifacts_present={int(all_artifacts_present)} "
        f"run_ids_match={int(all_run_ids_match)} "
        f"modes_match={int(all_modes_match)} "
        f"output_dirs_match={int(all_output_dirs_match)} "
        f"w4_sample_count_match={int(w4_sample_count_ok)}"
    ),
]

for suite_rollup in suite_rollups:
    checks = suite_rollup['credibility_checks']
    lines.append(
        (
            f"[suite] suite={suite_rollup['suite']} "
            f"invocations={suite_rollup['actual_invocation_count']}/{suite_rollup['expected_invocation_count']} "
            f"adapter={suite_rollup['protocol_adapter']} "
            f"exit_codes_zero={int(checks['all_exit_codes_zero'])} "
            f"artifacts_present={int(checks['all_required_artifacts_present'])} "
            f"run_ids_match={int(checks['all_manifest_run_ids_match'])} "
            f"modes_match={int(checks['all_manifest_modes_match'])}"
        )
    )
    for invocation in suite_rollup['invocations']:
        lines.append(
            (
                f"[invocation] suite={suite_rollup['suite']} "
                f"label={invocation['label'] or 'native'} "
                f"exit_code={invocation['exit_code']} "
                f"output_dir={invocation['output_dir']}"
            )
        )

summary_txt_path.write_text('\n'.join(lines) + '\n')

decision_lines = [
    f'V2_PROTOCOL_RUN_ID={protocol_run_id}',
    f'V2_PROTOCOL_MODE={mode}',
    f'V2_PROTOCOL_STATUS={status}',
    f'V2_PROTOCOL_OUTPUT_ROOT={output_root}',
    f'V2_PROTOCOL_RUN_ROOT={run_root}',
    f'V2_PROTOCOL_SUMMARY_JSON={summary_json_path}',
    f'V2_PROTOCOL_SUMMARY_TXT={summary_txt_path}',
    f'V2_PROTOCOL_WARMUP_RUNS={warmup_runs}',
    f'V2_PROTOCOL_REPEAT={repeat}',
    f'V2_PROTOCOL_REQUESTED_SUITES={",".join(requested_suites)}',
    f'V2_PROTOCOL_W4_MATRIX_PROFILE={w4_matrix_profile}',
    f'V2_PROTOCOL_ALL_EXIT_CODES_ZERO={int(all_exit_codes_zero)}',
    f'V2_PROTOCOL_ALL_REQUIRED_ARTIFACTS_PRESENT={int(all_artifacts_present)}',
    f'V2_PROTOCOL_ALL_MANIFEST_RUN_IDS_MATCH={int(all_run_ids_match)}',
    f'V2_PROTOCOL_ALL_MANIFEST_MODES_MATCH={int(all_modes_match)}',
    f'V2_PROTOCOL_ALL_MANIFEST_OUTPUT_DIRS_MATCH={int(all_output_dirs_match)}',
    f'V2_PROTOCOL_W4_EXPECTED_SAMPLE_COUNT_MATCH={int(w4_sample_count_ok)}',
    f'V2_PROTOCOL_CREDIBILITY_OK={int(credibility_ok)}',
]
decision_out_path.write_text('\n'.join(decision_lines) + '\n')
PY

summary_rc=$?
if (( summary_rc != 0 )); then
  fail "failed to build protocol summary (rc=${summary_rc})"
fi

cat "${SUMMARY_TXT}"
log "summary_json=${SUMMARY_JSON}"
log "decision_out=${DECISION_OUT}"

exit "${OVERALL_EXIT_CODE}"
