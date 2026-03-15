#!/usr/bin/env bash
set -u -o pipefail
set +e

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "${ROOT_DIR}"

if [[ -f "${ROOT_DIR}/tachyon.env" ]]; then
  set -a
  # shellcheck disable=SC1091
  source "${ROOT_DIR}/tachyon.env" >/dev/null 2>&1 || fail "failed to source tachyon.env"
  set +a
fi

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
  --warmup-runs <n>          Warmup count shared by thesis/real-world; wrapper suites remain single-shot.
  --warmup <n>               Alias for --warmup-runs.
  --repeat <n>               Measured repeat count shared by thesis/real-world; wrapper suites remain single-shot.
  --dry-run                  Use each suite's dry-run mode.
  --suites <csv>             Subset of suites: thesis,w4,real_world,w5,ke6,lt2_gate,v2_sensitivity,q1_evidence,longtest.
  --w4-matrix-profile <id>   W4 matrix profile: single,w4_create_v2,w4_update_v2,w4_smoke.
  --help                     Show this message.

Output layout:
  <output-root>/<run-id>/
    protocol_summary.json
    protocol_summary.txt
    protocol_network_baseline.json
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

run_network_baseline_probe() {
  local phase="$1"
  local output_json="$2"
  local stdout_log="$3"
  local stderr_log="$4"
  local rc

  log "network_baseline phase=${phase} artifact=${output_json}"
  python3 - \
    "${phase}" \
    "${output_json}" \
    "${stdout_log}" \
    "${stderr_log}" \
    "${RUN_ID}" \
    "${MODE}" \
    "${SELECTED_SUITES_CSV}" > "${stdout_log}" 2> "${stderr_log}" <<'PY'
import json
import os
import pathlib
import socket
import statistics
import sys
import time
from urllib.parse import urlsplit


OBJECT_STORAGE_SUITES = {"thesis", "w4", "real_world", "w5", "ke6", "lt2_gate", "v2_sensitivity", "q1_evidence", "longtest"}
PROBE_ATTEMPTS = 4
CONNECT_TIMEOUT_SECONDS = 1.0
INTER_ATTEMPT_DELAY_SECONDS = 0.1


def utc_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def round_maybe(value):
    if value is None:
        return None
    return round(float(value), 3)


def write_json(path_text: str, payload) -> None:
    path = pathlib.Path(path_text)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")


def normalize_endpoint(raw: str):
    candidate = raw.strip()
    if not candidate:
        return None, None, None, None

    normalized = candidate if "://" in candidate else f"http://{candidate}"
    parsed = urlsplit(normalized)
    host = parsed.hostname
    if parsed.port is not None:
        port = parsed.port
    elif parsed.scheme == "https":
        port = 443
    else:
        port = 80
    return candidate, normalized, host, port


phase = sys.argv[1]
output_json = sys.argv[2]
stdout_log = sys.argv[3]
stderr_log = sys.argv[4]
run_id = sys.argv[5]
mode = sys.argv[6]
requested_suites = [token for token in sys.argv[7].split(",") if token]
applicable_suites = [suite for suite in requested_suites if suite in OBJECT_STORAGE_SUITES]

endpoint_raw = os.environ.get("S3_ENDPOINT", "")
endpoint_input, normalized_endpoint, host, port = normalize_endpoint(endpoint_raw)

payload = {
    "artifact_version": 1,
    "phase": phase,
    "run_id": run_id,
    "mode": mode,
    "requested_suites": requested_suites,
    "applicable": bool(applicable_suites),
    "applicable_suites": applicable_suites,
    "probe_kind": "tcp_connect",
    "probe_config": {
        "attempts": PROBE_ATTEMPTS,
        "connect_timeout_seconds": CONNECT_TIMEOUT_SECONDS,
        "inter_attempt_delay_seconds": INTER_ATTEMPT_DELAY_SECONDS,
    },
    "target": {
        "source": "S3_ENDPOINT",
        "endpoint": endpoint_input,
        "normalized_endpoint": normalized_endpoint,
        "host": host,
        "port": port,
    },
    "logs": {
        "stdout": stdout_log,
        "stderr": stderr_log,
    },
    "dns_resolution": {
        "supported": False,
        "resolved_addresses": [],
        "error": None,
    },
    "metrics": {
        "attempt_count": 0,
        "success_count": 0,
        "failure_count": 0,
        "loss_supported": False,
        "loss_pct": None,
        "rtt_supported": False,
        "rtt_min_ms": None,
        "rtt_avg_ms": None,
        "rtt_max_ms": None,
        "rtt_stddev_ms": None,
    },
    "attempts": [],
    "status": "unsupported",
    "unsupported_reason": None,
    "started_at_utc": utc_now(),
    "ended_at_utc": None,
}

print(
    f"[network_baseline] phase={phase} requested_suites={','.join(requested_suites) or 'none'} "
    f"applicable_suites={','.join(applicable_suites) or 'none'}"
)

try:
    if not applicable_suites:
        payload["status"] = "not_applicable"
        payload["unsupported_reason"] = "suites_without_object_storage"
    elif not endpoint_raw.strip():
        payload["status"] = "unsupported"
        payload["unsupported_reason"] = "missing_s3_endpoint"
        print(f"[network_baseline] phase={phase} status=unsupported reason=missing_s3_endpoint")
    elif not host:
        payload["status"] = "unsupported"
        payload["unsupported_reason"] = "missing_target_host"
        print(f"[network_baseline] phase={phase} status=unsupported reason=missing_target_host")
    else:
        try:
            resolved = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except OSError as exc:
            payload["status"] = "unsupported"
            payload["unsupported_reason"] = "dns_resolution_failed"
            payload["dns_resolution"]["error"] = f"{type(exc).__name__}: {exc}"
            print(
                f"[network_baseline] phase={phase} status=unsupported reason=dns_resolution_failed "
                f"detail={type(exc).__name__}:{exc}",
                file=sys.stderr,
            )
        else:
            addresses = sorted({entry[4][0] for entry in resolved if entry[4]})
            payload["dns_resolution"].update(
                {
                    "supported": True,
                    "resolved_addresses": addresses,
                }
            )

            rtts = []
            attempt_results = []
            success_count = 0
            failure_count = 0

            for attempt_index in range(1, PROBE_ATTEMPTS + 1):
                started = time.perf_counter()
                try:
                    with socket.create_connection((host, port), timeout=CONNECT_TIMEOUT_SECONDS) as sock:
                        peer = sock.getpeername()
                    elapsed_ms = round_maybe((time.perf_counter() - started) * 1000.0)
                    success_count += 1
                    rtts.append(elapsed_ms)
                    peer_host = peer[0] if isinstance(peer, tuple) and peer else str(peer)
                    attempt_results.append(
                        {
                            "sequence": attempt_index,
                            "status": "ok",
                            "rtt_ms": elapsed_ms,
                            "peer": peer_host,
                            "error": None,
                        }
                    )
                    print(
                        f"[network_baseline] phase={phase} attempt={attempt_index}/{PROBE_ATTEMPTS} "
                        f"status=ok host={host} port={port} rtt_ms={elapsed_ms:.3f}"
                    )
                except OSError as exc:
                    failure_count += 1
                    attempt_results.append(
                        {
                            "sequence": attempt_index,
                            "status": "error",
                            "rtt_ms": None,
                            "peer": None,
                            "error": f"{type(exc).__name__}: {exc}",
                        }
                    )
                    print(
                        f"[network_baseline] phase={phase} attempt={attempt_index}/{PROBE_ATTEMPTS} "
                        f"status=error host={host} port={port} error={type(exc).__name__}:{exc}",
                        file=sys.stderr,
                    )

                if attempt_index < PROBE_ATTEMPTS:
                    time.sleep(INTER_ATTEMPT_DELAY_SECONDS)

            metrics = {
                "attempt_count": PROBE_ATTEMPTS,
                "success_count": success_count,
                "failure_count": failure_count,
                "loss_supported": True,
                "loss_pct": round_maybe((failure_count / PROBE_ATTEMPTS) * 100.0),
                "rtt_supported": success_count > 0,
                "rtt_min_ms": round_maybe(min(rtts)) if rtts else None,
                "rtt_avg_ms": round_maybe(sum(rtts) / len(rtts)) if rtts else None,
                "rtt_max_ms": round_maybe(max(rtts)) if rtts else None,
                "rtt_stddev_ms": round_maybe(statistics.pstdev(rtts)) if len(rtts) > 1 else 0.0 if rtts else None,
            }
            payload["metrics"] = metrics
            payload["attempts"] = attempt_results

            if success_count == PROBE_ATTEMPTS:
                payload["status"] = "measured"
            elif success_count > 0:
                payload["status"] = "degraded"
            else:
                payload["status"] = "partial"
                payload["unsupported_reason"] = "rtt_unsupported_no_successful_connects"

            print(
                f"[network_baseline] phase={phase} status={payload['status']} host={host} port={port} "
                f"loss_pct={metrics['loss_pct']} rtt_avg_ms={metrics['rtt_avg_ms']}"
            )
except Exception as exc:
    payload["status"] = "unsupported"
    payload["unsupported_reason"] = "unexpected_probe_error"
    payload["error"] = f"{type(exc).__name__}: {exc}"
    print(
        f"[network_baseline] phase={phase} status=unsupported reason=unexpected_probe_error "
        f"detail={type(exc).__name__}:{exc}",
        file=sys.stderr,
    )
finally:
    payload["ended_at_utc"] = utc_now()
    write_json(output_json, payload)
PY
  rc=$?

  if (( rc != 0 )); then
    fail "failed to capture network baseline phase=${phase} (rc=${rc})"
  fi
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

write_protocol_adapter_artifacts() {
  local suite="$1"
  local output_dir="$2"
  local aggregate_summary_path="$3"
  local manifest_path="$4"
  local decision_path="$5"
  local env_summary_path="$6"
  local result_path="$7"
  local protocol_adapter="$8"
  local suite_mode="$9"
  local suite_status="${10}"
  local suite_run_id="${11}"
  local upstream_decision_path="${12}"
  local upstream_result_path="${13}"
  local stdout_log="${14}"
  local stderr_log="${15}"
  local command_log="${16}"
  local extra_ref_name="${17:-}"
  local extra_ref_path="${18:-}"

  mkdir -p "${output_dir}"
  mkdir -p "$(dirname "${aggregate_summary_path}")" "$(dirname "${manifest_path}")" "$(dirname "${decision_path}")" "$(dirname "${env_summary_path}")" "$(dirname "${result_path}")"

  if [[ ! -e "${result_path}" ]]; then
    printf 'suite\tstatus\tmode\n%s\t%s\t%s\n' "${suite}" "${suite_status}" "${suite_mode}" > "${result_path}"
  fi

  python3 - \
    "${suite}" \
    "${output_dir}" \
    "${aggregate_summary_path}" \
    "${manifest_path}" \
    "${decision_path}" \
    "${env_summary_path}" \
    "${result_path}" \
    "${protocol_adapter}" \
    "${suite_mode}" \
    "${suite_status}" \
    "${suite_run_id}" \
    "${upstream_decision_path}" \
    "${upstream_result_path}" \
    "${stdout_log}" \
    "${stderr_log}" \
    "${command_log}" \
    "${extra_ref_name}" \
    "${extra_ref_path}" <<'PY'
import json
import pathlib
import sys
import time

(
    suite,
    output_dir,
    aggregate_summary_path,
    manifest_path,
    decision_path,
    env_summary_path,
    result_path,
    protocol_adapter,
    suite_mode,
    suite_status,
    suite_run_id,
    upstream_decision_path,
    upstream_result_path,
    stdout_log,
    stderr_log,
    command_log,
    extra_ref_name,
    extra_ref_path,
) = sys.argv[1:19]


def utc_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def normalize_optional(value: str):
    return value if value else None


upstream_artifacts = {
    "decision": normalize_optional(upstream_decision_path),
    "result": normalize_optional(upstream_result_path),
}
if extra_ref_name and extra_ref_path:
    upstream_artifacts[extra_ref_name] = extra_ref_path

payload = {
    "adapter_version": 1,
    "suite": suite,
    "run_id": suite_run_id,
    "mode": suite_mode,
    "status": suite_status,
    "output_dir": output_dir,
    "protocol_adapter": protocol_adapter,
    "generated_at_utc": utc_now(),
    "artifacts": {
        "aggregate_summary": aggregate_summary_path,
        "manifest": manifest_path,
        "decision": decision_path,
        "env_summary": env_summary_path,
        "result": result_path,
        "stdout_log": stdout_log,
        "stderr_log": stderr_log,
        "command_log": command_log,
    },
    "upstream_artifacts": upstream_artifacts,
}

aggregate_path = pathlib.Path(aggregate_summary_path)
manifest_json_path = pathlib.Path(manifest_path)
decision_env_path = pathlib.Path(decision_path)
env_summary_json_path = pathlib.Path(env_summary_path)

for path in (aggregate_path, manifest_json_path, decision_env_path, env_summary_json_path):
    path.parent.mkdir(parents=True, exist_ok=True)

aggregate_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
manifest_json_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
env_summary_json_path.write_text(
    json.dumps(
        {
            "suite": suite,
            "run_id": suite_run_id,
            "mode": suite_mode,
            "status": suite_status,
            "protocol_adapter": protocol_adapter,
            "logs": payload["artifacts"],
            "upstream_artifacts": upstream_artifacts,
        },
        indent=2,
        sort_keys=True,
    )
    + "\n"
)
decision_env_path.write_text(
    "\n".join(
        [
            f"SUITE={suite}",
            f"RUN_ID={suite_run_id}",
            f"MODE={suite_mode}",
            f"STATUS={suite_status}",
            f"PROTOCOL_ADAPTER={protocol_adapter}",
            f"OUTPUT_DIR={output_dir}",
            f"RESULT_PATH={result_path}",
            f"UPSTREAM_DECISION={upstream_decision_path or 'N/A'}",
            f"UPSTREAM_RESULT={upstream_result_path or 'N/A'}",
            f"{extra_ref_name.upper()}={extra_ref_path}" if extra_ref_name and extra_ref_path else "EXTRA_REF=N/A",
        ]
    )
    + "\n"
)
PY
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

  if [[ "${1:-}" == "__VIRTUAL__" ]]; then
    shift
    command_line="$1"
    printf '%s\n' "${command_line}" > "${command_log}"
    printf '%s\n' "[V2PROTOCOL] dry-run virtual invocation" > "${stdout_log}"
    : > "${stderr_log}"
    rc=0
  else
    command_line="$(shell_join "$@")"
    printf '%s\n' "${command_line}" > "${command_log}"

    log "suite=${suite} label=${label:-native} output_dir=${output_dir}"
    "$@" > "${stdout_log}" 2> "${stderr_log}"
    rc=$?
  fi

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

  RUN_INVOCATION_LAST_RC="${rc}"
  RUN_INVOCATION_LAST_STDOUT_LOG="${stdout_log}"
  RUN_INVOCATION_LAST_STDERR_LOG="${stderr_log}"
  RUN_INVOCATION_LAST_COMMAND_LOG="${command_log}"
}

RUN_ID=''
OUTPUT_ROOT='tests/benchmarks/runs/v2_protocol'
WARMUP_RUNS=0
REPEAT=5
DRY_RUN=0
SUITES='thesis,w4,real_world,w5,ke6,lt2_gate,v2_sensitivity,q1_evidence,longtest'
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
KE6_RUNNER='tests/scripts/test_ke6_fault_matrix.sh'
V2_SENSITIVITY_RUNNER='tests/scripts/run_v2_sensitivity_suite.sh'
LT2_GATE_RUNNER='tests/scripts/run_lt2_historical_gate.sh'
Q1_EVIDENCE_RUNNER='tests/benchmarks/run_q1_evidence_suite.py'
LONGTEST_RUNNER='tests/scripts/run_longtest_suite.py'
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
NETWORK_BASELINE_PRE_JSON="${RUN_ROOT}/network_baseline_pre.json"
NETWORK_BASELINE_POST_JSON="${RUN_ROOT}/network_baseline_post.json"
NETWORK_BASELINE_JSON="${RUN_ROOT}/protocol_network_baseline.json"
STARTED_AT_UTC="$(utc_now)"
MODE='EXECUTION'
OVERALL_EXIT_CODE=0
RUN_INVOCATION_LAST_RC=0
RUN_INVOCATION_LAST_STDOUT_LOG=''
RUN_INVOCATION_LAST_STDERR_LOG=''
RUN_INVOCATION_LAST_COMMAND_LOG=''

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
    thesis|w4|real_world|w5|ke6|lt2_gate|v2_sensitivity|q1_evidence|longtest)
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

run_network_baseline_probe \
  'pre' \
  "${NETWORK_BASELINE_PRE_JSON}" \
  "${PROTOCOL_LOGS_DIR}/network_baseline_pre.stdout.log" \
  "${PROTOCOL_LOGS_DIR}/network_baseline_pre.stderr.log"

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
    ke6)
      ke6_root="${SUITE_RUNS_DIR}/ke6"
      ke6_output_dir="${ke6_root}/${RUN_ID}"
      mkdir -p "${ke6_output_dir}"
      ke6_manifest_path="${ke6_output_dir}/manifest.json"
      ke6_adapter_decision_path="${ke6_output_dir}/protocol_adapter_decision.out"
      ke6_env_summary_path="${ke6_output_dir}/env_summary.json"
      ke6_result_path="${ke6_output_dir}/result.tsv"
      ke6_aggregate_summary_path="${ke6_output_dir}/aggregate_summary.json"
      ke6_upstream_decision_path="${ke6_output_dir}/decision.out"
      ke6_upstream_result_json_path="${ke6_output_dir}/result.json"
      ke6_cmd=(
        env
        "KE6_FAULT_MATRIX_RUN_ID=${RUN_ID}"
        "KE6_FAULT_MATRIX_LOG_ROOT=${ke6_root}"
        bash "${KE6_RUNNER}"
      )
      if (( DRY_RUN == 1 )); then
        run_invocation \
          'ke6' \
          'fault_matrix' \
          'suite' \
          '0' \
          '0' \
          'steady' \
          'wrapper_matrix_runner' \
          "${ke6_output_dir}" \
          "${ke6_aggregate_summary_path}" \
          "${ke6_manifest_path}" \
          "${ke6_adapter_decision_path}" \
          "${ke6_env_summary_path}" \
          "${ke6_result_path}" \
          "__VIRTUAL__" \
          "$(shell_join "${ke6_cmd[@]}")"
      else
        run_invocation \
          'ke6' \
          'fault_matrix' \
          'suite' \
          '0' \
          '0' \
          'steady' \
          'wrapper_matrix_runner' \
          "${ke6_output_dir}" \
          "${ke6_aggregate_summary_path}" \
          "${ke6_manifest_path}" \
          "${ke6_adapter_decision_path}" \
          "${ke6_env_summary_path}" \
          "${ke6_result_path}" \
          "${ke6_cmd[@]}"
      fi
      if (( DRY_RUN == 1 )); then
        ke6_suite_status='DRY_RUN_READY'
      elif (( RUN_INVOCATION_LAST_RC == 0 )); then
        ke6_suite_status='SUCCESS'
      elif (( RUN_INVOCATION_LAST_RC == 77 )); then
        ke6_suite_status='SKIPPED_ENV'
      else
        ke6_suite_status='FAILED'
      fi
      write_protocol_adapter_artifacts \
        'ke6' \
        "${ke6_output_dir}" \
        "${ke6_aggregate_summary_path}" \
        "${ke6_manifest_path}" \
        "${ke6_adapter_decision_path}" \
        "${ke6_env_summary_path}" \
        "${ke6_result_path}" \
        'wrapper_matrix_runner' \
        "${MODE}" \
        "${ke6_suite_status}" \
        "${RUN_ID}" \
        "${ke6_upstream_decision_path}" \
        "${ke6_result_path}" \
        "${RUN_INVOCATION_LAST_STDOUT_LOG}" \
        "${RUN_INVOCATION_LAST_STDERR_LOG}" \
        "${RUN_INVOCATION_LAST_COMMAND_LOG}" \
        'upstream_result_json' \
        "${ke6_upstream_result_json_path}"
      ;;
    lt2_gate)
      lt2_gate_output_dir="${SUITE_RUNS_DIR}/lt2_gate/${RUN_ID}"
      mkdir -p "${lt2_gate_output_dir}"
      lt2_gate_adapter_manifest_path="${lt2_gate_output_dir}/protocol_adapter_manifest.json"
      lt2_gate_adapter_decision_path="${lt2_gate_output_dir}/protocol_adapter_decision.out"
      lt2_gate_adapter_env_summary_path="${lt2_gate_output_dir}/protocol_adapter_env_summary.json"
      lt2_gate_adapter_aggregate_summary_path="${lt2_gate_output_dir}/protocol_adapter_aggregate_summary.json"
      lt2_gate_adapter_result_path="${lt2_gate_output_dir}/protocol_adapter_result.tsv"
      lt2_gate_upstream_decision_path="${lt2_gate_output_dir}/decision.out"
      lt2_gate_upstream_summary_path="${lt2_gate_output_dir}/summary.json"
      lt2_gate_upstream_report_path="${lt2_gate_output_dir}/report.md"
      lt2_gate_cmd=(
        bash "${LT2_GATE_RUNNER}"
        --output-dir "${lt2_gate_output_dir}"
        --run-id-prefix "${RUN_ID}"
        --repeat 1
      )
      if (( DRY_RUN == 1 )); then
        run_invocation \
          'lt2_gate' \
          'lt2_governance' \
          'suite' \
          '0' \
          '0' \
          'steady' \
          'wrapper_nested_suite' \
          "${lt2_gate_output_dir}" \
          "${lt2_gate_adapter_aggregate_summary_path}" \
          "${lt2_gate_adapter_manifest_path}" \
          "${lt2_gate_adapter_decision_path}" \
          "${lt2_gate_adapter_env_summary_path}" \
          "${lt2_gate_adapter_result_path}" \
          "__VIRTUAL__" \
          "$(shell_join "${lt2_gate_cmd[@]}")"
      else
        run_invocation \
          'lt2_gate' \
          'lt2_governance' \
          'suite' \
          '0' \
          '0' \
          'steady' \
          'wrapper_nested_suite' \
          "${lt2_gate_output_dir}" \
          "${lt2_gate_adapter_aggregate_summary_path}" \
          "${lt2_gate_adapter_manifest_path}" \
          "${lt2_gate_adapter_decision_path}" \
          "${lt2_gate_adapter_env_summary_path}" \
          "${lt2_gate_adapter_result_path}" \
          "${lt2_gate_cmd[@]}"
      fi
      if (( DRY_RUN == 1 )); then
        lt2_gate_suite_status='DRY_RUN_READY'
      elif (( RUN_INVOCATION_LAST_RC == 0 )); then
        lt2_gate_suite_status='SUCCESS'
      elif (( RUN_INVOCATION_LAST_RC == 2 )); then
        lt2_gate_suite_status='BLOCKED_ENV'
      elif (( RUN_INVOCATION_LAST_RC == 77 )); then
        lt2_gate_suite_status='SKIPPED_ENV'
      else
        lt2_gate_suite_status='FAILED'
      fi
      write_protocol_adapter_artifacts \
        'lt2_gate' \
        "${lt2_gate_output_dir}" \
        "${lt2_gate_adapter_aggregate_summary_path}" \
        "${lt2_gate_adapter_manifest_path}" \
        "${lt2_gate_adapter_decision_path}" \
        "${lt2_gate_adapter_env_summary_path}" \
        "${lt2_gate_adapter_result_path}" \
        'wrapper_nested_suite' \
        "${MODE}" \
        "${lt2_gate_suite_status}" \
        "${RUN_ID}" \
        "${lt2_gate_upstream_decision_path}" \
        "${lt2_gate_upstream_summary_path}" \
        "${RUN_INVOCATION_LAST_STDOUT_LOG}" \
        "${RUN_INVOCATION_LAST_STDERR_LOG}" \
        "${RUN_INVOCATION_LAST_COMMAND_LOG}" \
        'upstream_report' \
        "${lt2_gate_upstream_report_path}"
      ;;
    v2_sensitivity)
      v2_sensitivity_output_dir="${SUITE_RUNS_DIR}/v2_sensitivity/${RUN_ID}"
      v2_sensitivity_prefix="${v2_sensitivity_output_dir}/v2_sensitivity"
      mkdir -p "${v2_sensitivity_output_dir}"
      v2_sensitivity_manifest_path="${v2_sensitivity_output_dir}/manifest.json"
      v2_sensitivity_adapter_decision_path="${v2_sensitivity_output_dir}/decision.out"
      v2_sensitivity_env_summary_path="${v2_sensitivity_output_dir}/env_summary.json"
      v2_sensitivity_result_path="${v2_sensitivity_prefix}_lane_matrix.tsv"
      v2_sensitivity_aggregate_summary_path="${v2_sensitivity_output_dir}/aggregate_summary.json"
      v2_sensitivity_upstream_decision_path="${v2_sensitivity_prefix}_decision.out"
      v2_sensitivity_contract_path="${v2_sensitivity_prefix}_contract.env"
      v2_sensitivity_cmd=(
        env
        "V2_SENSITIVITY_RUN_ID=${RUN_ID}"
        "V2_SENSITIVITY_LOG_ROOT=${v2_sensitivity_output_dir}/logs"
        "V2_SENSITIVITY_PREFIX_BASE=${v2_sensitivity_prefix}"
        bash "${V2_SENSITIVITY_RUNNER}"
      )
      if (( DRY_RUN == 1 )); then
        run_invocation \
          'v2_sensitivity' \
          'ch8_matrix' \
          'suite' \
          '0' \
          '0' \
          'steady' \
          'wrapper_matrix_runner' \
          "${v2_sensitivity_output_dir}" \
          "${v2_sensitivity_aggregate_summary_path}" \
          "${v2_sensitivity_manifest_path}" \
          "${v2_sensitivity_adapter_decision_path}" \
          "${v2_sensitivity_env_summary_path}" \
          "${v2_sensitivity_result_path}" \
          "__VIRTUAL__" \
          "$(shell_join "${v2_sensitivity_cmd[@]}")"
      else
        run_invocation \
          'v2_sensitivity' \
          'ch8_matrix' \
          'suite' \
          '0' \
          '0' \
          'steady' \
          'wrapper_matrix_runner' \
          "${v2_sensitivity_output_dir}" \
          "${v2_sensitivity_aggregate_summary_path}" \
          "${v2_sensitivity_manifest_path}" \
          "${v2_sensitivity_adapter_decision_path}" \
          "${v2_sensitivity_env_summary_path}" \
          "${v2_sensitivity_result_path}" \
          "${v2_sensitivity_cmd[@]}"
      fi
      if (( DRY_RUN == 1 )); then
        v2_sensitivity_suite_status='DRY_RUN_READY'
      elif (( RUN_INVOCATION_LAST_RC == 0 )); then
        v2_sensitivity_suite_status='SUCCESS'
      elif (( RUN_INVOCATION_LAST_RC == 77 )); then
        v2_sensitivity_suite_status='SKIPPED_ENV'
      else
        v2_sensitivity_suite_status='FAILED'
      fi
      write_protocol_adapter_artifacts \
        'v2_sensitivity' \
        "${v2_sensitivity_output_dir}" \
        "${v2_sensitivity_aggregate_summary_path}" \
        "${v2_sensitivity_manifest_path}" \
        "${v2_sensitivity_adapter_decision_path}" \
        "${v2_sensitivity_env_summary_path}" \
        "${v2_sensitivity_result_path}" \
        'wrapper_matrix_runner' \
        "${MODE}" \
        "${v2_sensitivity_suite_status}" \
        "${RUN_ID}" \
        "${v2_sensitivity_upstream_decision_path}" \
        "${v2_sensitivity_result_path}" \
        "${RUN_INVOCATION_LAST_STDOUT_LOG}" \
        "${RUN_INVOCATION_LAST_STDERR_LOG}" \
        "${RUN_INVOCATION_LAST_COMMAND_LOG}" \
        'suite_contract' \
        "${v2_sensitivity_contract_path}"
      ;;
    q1_evidence)
      q1_evidence_output_dir="${SUITE_RUNS_DIR}/q1_evidence/${RUN_ID}"
      mkdir -p "${q1_evidence_output_dir}"
      q1_evidence_adapter_manifest_path="${q1_evidence_output_dir}/protocol_adapter_manifest.json"
      q1_evidence_adapter_decision_path="${q1_evidence_output_dir}/protocol_adapter_decision.out"
      q1_evidence_adapter_env_summary_path="${q1_evidence_output_dir}/protocol_adapter_env_summary.json"
      q1_evidence_adapter_aggregate_summary_path="${q1_evidence_output_dir}/protocol_adapter_aggregate_summary.json"
      q1_evidence_upstream_manifest_path="${q1_evidence_output_dir}/manifest.json"
      q1_evidence_upstream_decision_path="${q1_evidence_output_dir}/decision.out"
      q1_evidence_summary_csv_path="${q1_evidence_output_dir}/q1_evidence_summary.csv"
      q1_evidence_summary_md_path="${q1_evidence_output_dir}/q1_evidence_summary.md"
      q1_evidence_cmd=(
        python3 "${Q1_EVIDENCE_RUNNER}"
        --output-dir "${q1_evidence_output_dir}"
        --run-id "${RUN_ID}"
        --repeat "${REPEAT}"
      )
      if (( DRY_RUN == 1 )); then
        q1_evidence_cmd+=(--dry-run)
      fi
      run_invocation \
        'q1_evidence' \
        'q1_bundle' \
        'suite' \
        '0' \
        '0' \
        'steady' \
        'wrapper_nested_suite' \
        "${q1_evidence_output_dir}" \
        "${q1_evidence_adapter_aggregate_summary_path}" \
        "${q1_evidence_adapter_manifest_path}" \
        "${q1_evidence_adapter_decision_path}" \
        "${q1_evidence_adapter_env_summary_path}" \
        "${q1_evidence_summary_csv_path}" \
        "${q1_evidence_cmd[@]}"
      if (( DRY_RUN == 1 )); then
        q1_evidence_suite_status='DRY_RUN_READY'
      elif (( RUN_INVOCATION_LAST_RC == 0 )); then
        q1_evidence_suite_status='SUCCESS'
      elif (( RUN_INVOCATION_LAST_RC == 77 )); then
        q1_evidence_suite_status='SKIPPED_ENV'
      else
        q1_evidence_suite_status='FAILED'
      fi
      write_protocol_adapter_artifacts \
        'q1_evidence' \
        "${q1_evidence_output_dir}" \
        "${q1_evidence_adapter_aggregate_summary_path}" \
        "${q1_evidence_adapter_manifest_path}" \
        "${q1_evidence_adapter_decision_path}" \
        "${q1_evidence_adapter_env_summary_path}" \
        "${q1_evidence_summary_csv_path}" \
        'wrapper_nested_suite' \
        "${MODE}" \
        "${q1_evidence_suite_status}" \
        "${RUN_ID}" \
        "${q1_evidence_upstream_decision_path}" \
        "${q1_evidence_summary_csv_path}" \
        "${RUN_INVOCATION_LAST_STDOUT_LOG}" \
        "${RUN_INVOCATION_LAST_STDERR_LOG}" \
        "${RUN_INVOCATION_LAST_COMMAND_LOG}" \
        'upstream_summary_md' \
        "${q1_evidence_summary_md_path}"
      ;;
    longtest)
    longtest_output_dir="${SUITE_RUNS_DIR}/longtest/${RUN_ID}"
      mkdir -p "${longtest_output_dir}"
      longtest_adapter_manifest_path="${longtest_output_dir}/protocol_adapter_manifest.json"
      longtest_adapter_decision_path="${longtest_output_dir}/protocol_adapter_decision.out"
      longtest_adapter_env_summary_path="${longtest_output_dir}/protocol_adapter_env_summary.json"
      longtest_adapter_aggregate_summary_path="${longtest_output_dir}/protocol_adapter_aggregate_summary.json"
      longtest_adapter_result_path="${longtest_output_dir}/protocol_adapter_result.tsv"
      longtest_upstream_manifest_path="${longtest_output_dir}/manifest.json"
      longtest_upstream_decision_path="${longtest_output_dir}/decision.out"
      longtest_upstream_summary_path="${longtest_output_dir}/summary.json"
      longtest_upstream_report_path="${longtest_output_dir}/report.md"
      longtest_cmd=(
        python3 "${LONGTEST_RUNNER}"
        --output-dir "${longtest_output_dir}"
        --run-id "${RUN_ID}"
      )
      if (( DRY_RUN == 1 )); then
        run_invocation \
          'longtest' \
          'lt_bundle' \
          'suite' \
          '0' \
          '0' \
          'steady' \
          'wrapper_nested_suite' \
          "${longtest_output_dir}" \
          "${longtest_adapter_aggregate_summary_path}" \
          "${longtest_adapter_manifest_path}" \
          "${longtest_adapter_decision_path}" \
          "${longtest_adapter_env_summary_path}" \
          "${longtest_adapter_result_path}" \
          "__VIRTUAL__" \
          "$(shell_join "${longtest_cmd[@]}")"
      else
        run_invocation \
          'longtest' \
          'lt_bundle' \
          'suite' \
          '0' \
          '0' \
          'steady' \
          'wrapper_nested_suite' \
          "${longtest_output_dir}" \
          "${longtest_adapter_aggregate_summary_path}" \
          "${longtest_adapter_manifest_path}" \
          "${longtest_adapter_decision_path}" \
          "${longtest_adapter_env_summary_path}" \
          "${longtest_adapter_result_path}" \
          "${longtest_cmd[@]}"
      fi
      if (( DRY_RUN == 1 )); then
        longtest_suite_status='DRY_RUN_READY'
      elif (( RUN_INVOCATION_LAST_RC == 0 )); then
        longtest_suite_status='SUCCESS'
      elif (( RUN_INVOCATION_LAST_RC == 77 )); then
        longtest_suite_status='SKIPPED_ENV'
      else
        longtest_suite_status='FAILED'
      fi
      write_protocol_adapter_artifacts \
        'longtest' \
        "${longtest_output_dir}" \
        "${longtest_adapter_aggregate_summary_path}" \
        "${longtest_adapter_manifest_path}" \
        "${longtest_adapter_decision_path}" \
        "${longtest_adapter_env_summary_path}" \
        "${longtest_adapter_result_path}" \
        'wrapper_nested_suite' \
        "${MODE}" \
        "${longtest_suite_status}" \
        "${RUN_ID}" \
        "${longtest_upstream_decision_path}" \
        "${longtest_upstream_summary_path}" \
        "${RUN_INVOCATION_LAST_STDOUT_LOG}" \
        "${RUN_INVOCATION_LAST_STDERR_LOG}" \
        "${RUN_INVOCATION_LAST_COMMAND_LOG}" \
        'upstream_report' \
        "${longtest_upstream_report_path}"
      ;;
  esac
done

run_network_baseline_probe \
  'post' \
  "${NETWORK_BASELINE_POST_JSON}" \
  "${PROTOCOL_LOGS_DIR}/network_baseline_post.stdout.log" \
  "${PROTOCOL_LOGS_DIR}/network_baseline_post.stderr.log"

ENDED_AT_UTC="$(utc_now)"

python3 - \
  "${INVOCATIONS_TSV}" \
  "${SUMMARY_JSON}" \
  "${SUMMARY_TXT}" \
  "${DECISION_OUT}" \
  "${NETWORK_BASELINE_PRE_JSON}" \
  "${NETWORK_BASELINE_POST_JSON}" \
  "${NETWORK_BASELINE_JSON}" \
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


def round_maybe(value):
    if value is None:
        return None
    return round(float(value), 3)


def format_metric(value):
    if value is None:
        return 'unsupported'
    return f'{float(value):.3f}'


def env_metric(value):
    if value is None:
        return 'UNSUPPORTED'
    return f'{float(value):.3f}'


def normalize_probe_payload(probe, phase: str):
    if probe is not None:
        return probe

    return {
        'artifact_version': 1,
        'phase': phase,
        'status': 'unsupported',
        'unsupported_reason': 'missing_phase_artifact',
        'requested_suites': requested_suites,
        'applicable': False,
        'applicable_suites': [],
        'probe_kind': 'tcp_connect',
        'probe_config': {},
        'target': {
            'source': 'S3_ENDPOINT',
            'endpoint': None,
            'normalized_endpoint': None,
            'host': None,
            'port': None,
        },
        'logs': {
            'stdout': None,
            'stderr': None,
        },
        'dns_resolution': {
            'supported': False,
            'resolved_addresses': [],
            'error': None,
        },
        'metrics': {
            'attempt_count': 0,
            'success_count': 0,
            'failure_count': 0,
            'loss_supported': False,
            'loss_pct': None,
            'rtt_supported': False,
            'rtt_min_ms': None,
            'rtt_avg_ms': None,
            'rtt_max_ms': None,
            'rtt_stddev_ms': None,
        },
        'attempts': [],
        'started_at_utc': None,
        'ended_at_utc': None,
    }


def build_network_baseline(pre_probe, post_probe):
    pre_payload = normalize_probe_payload(pre_probe, 'pre')
    post_payload = normalize_probe_payload(post_probe, 'post')
    applicable_suites = sorted(
        set(pre_payload.get('applicable_suites', []))
        | set(post_payload.get('applicable_suites', []))
    )

    target = {}
    for candidate in (pre_payload.get('target') or {}, post_payload.get('target') or {}):
        if any(candidate.get(key) is not None for key in ('endpoint', 'normalized_endpoint', 'host', 'port')):
            target = candidate
            break

    pre_metrics = pre_payload.get('metrics', {})
    post_metrics = post_payload.get('metrics', {})

    return {
        'artifact_version': 1,
        'requested_suites': requested_suites,
        'applicable': bool(applicable_suites),
        'applicable_suites': applicable_suites,
        'probe_kind': pre_payload.get('probe_kind') or post_payload.get('probe_kind') or 'tcp_connect',
        'probe_target': {
            'source': target.get('source'),
            'endpoint': target.get('endpoint'),
            'normalized_endpoint': target.get('normalized_endpoint'),
            'host': target.get('host'),
            'port': target.get('port'),
        },
        'pre': pre_payload,
        'post': post_payload,
        'delta': {
            'loss_pct_delta': (
                round_maybe(post_metrics.get('loss_pct') - pre_metrics.get('loss_pct'))
                if pre_metrics.get('loss_pct') is not None and post_metrics.get('loss_pct') is not None
                else None
            ),
            'rtt_avg_ms_delta': (
                round_maybe(post_metrics.get('rtt_avg_ms') - pre_metrics.get('rtt_avg_ms'))
                if pre_metrics.get('rtt_avg_ms') is not None and post_metrics.get('rtt_avg_ms') is not None
                else None
            ),
        },
        'metrics_support': {
            'pre_loss_supported': bool(pre_metrics.get('loss_supported')),
            'pre_rtt_supported': bool(pre_metrics.get('rtt_supported')),
            'post_loss_supported': bool(post_metrics.get('loss_supported')),
            'post_rtt_supported': bool(post_metrics.get('rtt_supported')),
        },
    }


def format_probe_phase_summary(probe):
    metrics = probe.get('metrics', {})
    reason = probe.get('unsupported_reason') or 'none'
    return (
        f"{probe.get('phase')}={probe.get('status')} "
        f"loss_pct={format_metric(metrics.get('loss_pct'))} "
        f"rtt_avg_ms={format_metric(metrics.get('rtt_avg_ms'))} "
        f"reason={reason}"
    )


invocations_path = pathlib.Path(sys.argv[1])
summary_json_path = pathlib.Path(sys.argv[2])
summary_txt_path = pathlib.Path(sys.argv[3])
decision_out_path = pathlib.Path(sys.argv[4])
network_baseline_pre_json_path = pathlib.Path(sys.argv[5])
network_baseline_post_json_path = pathlib.Path(sys.argv[6])
network_baseline_json_path = pathlib.Path(sys.argv[7])
protocol_run_id = sys.argv[8]
output_root = sys.argv[9]
run_root = pathlib.Path(sys.argv[10])
mode = sys.argv[11]
warmup_runs = int(sys.argv[12])
repeat = int(sys.argv[13])
started_at = sys.argv[14]
ended_at = sys.argv[15]
overall_exit_code = int(sys.argv[16])
w4_matrix_profile = sys.argv[17]
requested_suites = [token.strip() for token in sys.argv[18].split(',') if token.strip()]
dry_run = mode == 'DRY_RUN'

network_baseline = build_network_baseline(
    load_json(str(network_baseline_pre_json_path)),
    load_json(str(network_baseline_post_json_path)),
)
network_baseline_json_path.write_text(json.dumps(network_baseline, indent=2, sort_keys=True) + '\n')

repeat_credibility_hint = {
    'name': 'repeat_recommendation',
    'blocking': False,
    'actual_repeat': repeat,
    'recommended_min_repeat': 5,
    'status': 'recommended_floor_met' if repeat >= 5 else 'recommended_floor_unmet',
    'message': (
        'repeat>=5 recommendation satisfied'
        if repeat >= 5
        else 'repeat>=5 recommended for higher confidence; informational only'
    ),
}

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
    expected_aggregate = suite in {'thesis', 'real_world', 'w5', 'ke6', 'lt2_gate', 'v2_sensitivity', 'q1_evidence', 'longtest'}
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
    if native_protocol:
        protocol_adapter = 'runner_native_protocol'
    elif suite in {'w5', 'ke6', 'v2_sensitivity'}:
        protocol_adapter = 'wrapper_matrix_runner'
    elif suite in {'lt2_gate', 'q1_evidence', 'longtest'}:
        protocol_adapter = 'wrapper_nested_suite'
    else:
        protocol_adapter = 'wrapper_sample_loop'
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
    'artifacts': {
        'decision_out': str(decision_out_path),
        'invocations_tsv': str(invocations_path),
        'protocol_network_baseline_json': str(network_baseline_json_path),
        'summary_json': str(summary_json_path),
        'summary_txt': str(summary_txt_path),
    },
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
    'credibility_hints': [repeat_credibility_hint],
    'network_baseline': network_baseline,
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
    (
        '[network_baseline] '
        f"applicable={int(network_baseline['applicable'])} "
        f"target={(network_baseline['probe_target'].get('host') or 'UNSET')}:{network_baseline['probe_target'].get('port') or 'UNSET'} "
        f"artifact={network_baseline_json_path} "
        f"{format_probe_phase_summary(network_baseline['pre'])} "
        f"{format_probe_phase_summary(network_baseline['post'])}"
    ),
    (
        '[hint] '
        f"name={repeat_credibility_hint['name']} "
        f"status={repeat_credibility_hint['status']} "
        f"blocking={int(repeat_credibility_hint['blocking'])} "
        f"actual_repeat={repeat} recommended_min_repeat={repeat_credibility_hint['recommended_min_repeat']}"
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
    f'V2_PROTOCOL_NETWORK_BASELINE_JSON={network_baseline_json_path}',
    f'V2_PROTOCOL_WARMUP_RUNS={warmup_runs}',
    f'V2_PROTOCOL_REPEAT={repeat}',
    f'V2_PROTOCOL_REPEAT_CREDIBILITY_HINT={repeat_credibility_hint["status"]}',
    f'V2_PROTOCOL_REQUESTED_SUITES={",".join(requested_suites)}',
    f'V2_PROTOCOL_W4_MATRIX_PROFILE={w4_matrix_profile}',
    f'V2_PROTOCOL_NETWORK_BASELINE_APPLICABLE={int(network_baseline["applicable"])}',
    f'V2_PROTOCOL_NETWORK_BASELINE_APPLICABLE_SUITES={",".join(network_baseline["applicable_suites"]) or "NONE"}',
    f'V2_PROTOCOL_NETWORK_BASELINE_TARGET_HOST={network_baseline["probe_target"].get("host") or "UNSET"}',
    f'V2_PROTOCOL_NETWORK_BASELINE_TARGET_PORT={network_baseline["probe_target"].get("port") or "UNSET"}',
    f'V2_PROTOCOL_NETWORK_BASELINE_PRE_STATUS={network_baseline["pre"].get("status")}',
    f'V2_PROTOCOL_NETWORK_BASELINE_PRE_LOSS_PCT={env_metric(network_baseline["pre"].get("metrics", {}).get("loss_pct"))}',
    f'V2_PROTOCOL_NETWORK_BASELINE_PRE_RTT_AVG_MS={env_metric(network_baseline["pre"].get("metrics", {}).get("rtt_avg_ms"))}',
    f'V2_PROTOCOL_NETWORK_BASELINE_PRE_REASON={network_baseline["pre"].get("unsupported_reason") or "NONE"}',
    f'V2_PROTOCOL_NETWORK_BASELINE_POST_STATUS={network_baseline["post"].get("status")}',
    f'V2_PROTOCOL_NETWORK_BASELINE_POST_LOSS_PCT={env_metric(network_baseline["post"].get("metrics", {}).get("loss_pct"))}',
    f'V2_PROTOCOL_NETWORK_BASELINE_POST_RTT_AVG_MS={env_metric(network_baseline["post"].get("metrics", {}).get("rtt_avg_ms"))}',
    f'V2_PROTOCOL_NETWORK_BASELINE_POST_REASON={network_baseline["post"].get("unsupported_reason") or "NONE"}',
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
