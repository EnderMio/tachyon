#!/usr/bin/env bash
set -u -o pipefail
set +e

SCRIPT_NAME="$(basename "$0")"
SHM_ROOT="/dev/shm"
AGE_SEC=900
DRY_RUN=0
OWNER_AWARE=0
REPORT_PATH=""
PREFIXES=()

SHM_JANITOR_STATUS="ERROR"
SHM_JANITOR_CANDIDATE_COUNT=0
SHM_JANITOR_REMOVED_COUNT=0
SHM_JANITOR_SKIPPED_FRESH_COUNT=0
SHM_JANITOR_SKIPPED_MISMATCH_COUNT=0
SHM_JANITOR_SKIPPED_LIVE_OWNER_COUNT=0
SHM_JANITOR_SKIPPED_UNKNOWN_OWNER_COUNT=0
SHM_JANITOR_OWNERLESS_COUNT=0
SHM_JANITOR_ORPHAN_COUNT=0
SHM_JANITOR_ERROR_COUNT=0
SHM_JANITOR_PREFIXES="NONE"
SHM_JANITOR_AGE_SEC="${AGE_SEC}"
SHM_JANITOR_OWNER_AWARE="${OWNER_AWARE}"
SHM_JANITOR_REASON="UNSET"

usage() {
  cat <<EOF
Usage: ${SCRIPT_NAME} --prefix PREFIX [--prefix PREFIX ...] [--age-sec N] [--report PATH] [--owner-aware] [--dry-run]

Options:
  --prefix PREFIX   Match entries under ${SHM_ROOT} whose basename starts with PREFIX.
                    May be passed multiple times. Leading '/' is ignored.
  --age-sec N       Remove only entries older than N seconds. Default: 900.
  --report PATH     Write an env-style report file.
  --owner-aware     Inspect live owner metadata / pid hints; skip live owners and
                    remove orphan / ownerless entries even when fresh.
  --dry-run         Log cleanup candidates without removing them.
  --help            Show this help message.
EOF
}

log() {
  printf '[shm-janitor] %s\n' "$*" >&2
}

error() {
  log "ERROR: $*"
}

normalize_prefix() {
  local prefix="$1"
  while [[ "${prefix}" == /* ]]; do
    prefix="${prefix#/}"
  done
  printf '%s' "${prefix}"
}

join_prefixes() {
  if ((${#PREFIXES[@]} == 0)); then
    printf 'NONE'
    return 0
  fi

  local joined=""
  local prefix
  for prefix in "${PREFIXES[@]}"; do
    if [[ -n "${joined}" ]]; then
      joined+=","
    fi
    joined+="${prefix}"
  done
  printf '%s' "${joined}"
}

matches_prefix() {
  local entry_name="$1"
  local prefix
  for prefix in "${PREFIXES[@]}"; do
    if [[ "${entry_name}" == "${prefix}"* ]]; then
      return 0
    fi
  done
  return 1
}

reset_owner_inspection() {
  OWNER_INSPECT_SOURCE="disabled"
  OWNER_INSPECT_STATUS="unsupported"
  OWNER_INSPECT_PID="0"
  OWNER_INSPECT_START_TICKS="0"
  OWNER_INSPECT_HEARTBEAT_NS="0"
  OWNER_INSPECT_LIVE_START_TICKS="0"
  OWNER_INSPECT_ERROR=""
}

inspect_entry_owner() {
  local entry_path="$1"
  local entry_name="$2"
  local output=""
  reset_owner_inspection

  if ((OWNER_AWARE != 1)); then
    return 0
  fi

  output="$(python3 - "${entry_path}" "${entry_name}" <<'PY'
import os
import re
import struct
import sys

MAGIC = 0x54414348
OWNER_PID_OFFSET = 100
OWNER_START_OFFSET = 112
OWNER_HEARTBEAT_OFFSET = 120

path = sys.argv[1]
name = sys.argv[2]

source = "none"
status = "unsupported"
pid = 0
start_ticks = 0
heartbeat_ns = 0
live_start_ticks = 0
error = ""


def read_proc_start_time_ticks(proc_pid: int):
    if proc_pid <= 0:
        return None
    try:
        with open(f"/proc/{proc_pid}/stat", "r", encoding="utf-8") as fp:
            line = fp.read().strip()
    except OSError:
        return None
    if not line:
        return None
    rparen = line.rfind(")")
    if rparen < 0 or rparen + 2 >= len(line):
        return None
    tokens = line[rparen + 2 :].split()
    if len(tokens) <= 19:
        return None
    try:
        return int(tokens[19])
    except ValueError:
        return None


def inspect_pid(proc_pid: int, expected_start_ticks=None):
    if proc_pid <= 0:
        return "ownerless", 0
    try:
        os.kill(proc_pid, 0)
    except ProcessLookupError:
        return "dead", 0
    except PermissionError:
        pass
    except OSError:
        return "unknown", 0
    if expected_start_ticks is None:
        return "alive", 0
    if expected_start_ticks <= 0:
        return "unknown", 0
    observed = read_proc_start_time_ticks(proc_pid)
    if observed is None:
        return "unknown", 0
    if observed == expected_start_ticks:
        return "alive", observed
    return "reused_pid", observed


try:
    with open(path, "rb") as fp:
        header = fp.read(128)
except OSError as exc:
    header = b""
    error = f"open:{exc}"

if len(header) >= 124:
    try:
        magic = struct.unpack_from("<I", header, 0)[0]
    except struct.error as exc:
        magic = None
        error = f"struct:{exc}"
    if magic == MAGIC:
        source = "superblock"
        try:
            pid = struct.unpack_from("<I", header, OWNER_PID_OFFSET)[0]
            start_ticks = struct.unpack_from("<Q", header, OWNER_START_OFFSET)[0]
            heartbeat_ns = struct.unpack_from("<Q", header, OWNER_HEARTBEAT_OFFSET)[0]
            status, live_start_ticks = inspect_pid(pid, start_ticks)
            if pid == 0 and status == "ownerless":
                status = "unowned"
        except struct.error as exc:
            source = "error"
            status = "unknown"
            error = f"struct:{exc}"

if source in {"none", "error"}:
    match = re.search(r"_(\d+)$", name)
    if match:
        source = "filename_pid"
        try:
            pid = int(match.group(1))
        except ValueError:
            pid = 0
            source = "error"
            status = "unknown"
            error = "pid_hint_invalid"
        else:
            status, live_start_ticks = inspect_pid(pid, None)
    elif source == "none" and error:
        source = "error"
        status = "unknown"

if source == "none" and not error:
    status = "unsupported"

print(f"OWNER_INSPECT_SOURCE={source}")
print(f"OWNER_INSPECT_STATUS={status}")
print(f"OWNER_INSPECT_PID={pid}")
print(f"OWNER_INSPECT_START_TICKS={start_ticks}")
print(f"OWNER_INSPECT_HEARTBEAT_NS={heartbeat_ns}")
print(f"OWNER_INSPECT_LIVE_START_TICKS={live_start_ticks}")
print(f"OWNER_INSPECT_ERROR={error}")
PY
)"

  while IFS='=' read -r key value; do
    case "${key}" in
      OWNER_INSPECT_SOURCE) OWNER_INSPECT_SOURCE="${value}" ;;
      OWNER_INSPECT_STATUS) OWNER_INSPECT_STATUS="${value}" ;;
      OWNER_INSPECT_PID) OWNER_INSPECT_PID="${value}" ;;
      OWNER_INSPECT_START_TICKS) OWNER_INSPECT_START_TICKS="${value}" ;;
      OWNER_INSPECT_HEARTBEAT_NS) OWNER_INSPECT_HEARTBEAT_NS="${value}" ;;
      OWNER_INSPECT_LIVE_START_TICKS) OWNER_INSPECT_LIVE_START_TICKS="${value}" ;;
      OWNER_INSPECT_ERROR) OWNER_INSPECT_ERROR="${value}" ;;
    esac
  done <<< "${output}"

  return 0
}

write_report() {
  if [[ -z "${REPORT_PATH}" ]]; then
    return 0
  fi

  local report_dir
  local tmp_report
  report_dir="$(dirname -- "${REPORT_PATH}")"
  tmp_report="${REPORT_PATH}.tmp.$$"

  if ! mkdir -p "${report_dir}"; then
    error "failed to create report directory: ${report_dir}"
    return 1
  fi

  cat > "${tmp_report}" <<EOF
SHM_JANITOR_STATUS=${SHM_JANITOR_STATUS}
SHM_JANITOR_CANDIDATE_COUNT=${SHM_JANITOR_CANDIDATE_COUNT}
SHM_JANITOR_REMOVED_COUNT=${SHM_JANITOR_REMOVED_COUNT}
SHM_JANITOR_SKIPPED_FRESH_COUNT=${SHM_JANITOR_SKIPPED_FRESH_COUNT}
SHM_JANITOR_SKIPPED_MISMATCH_COUNT=${SHM_JANITOR_SKIPPED_MISMATCH_COUNT}
SHM_JANITOR_SKIPPED_LIVE_OWNER_COUNT=${SHM_JANITOR_SKIPPED_LIVE_OWNER_COUNT}
SHM_JANITOR_SKIPPED_UNKNOWN_OWNER_COUNT=${SHM_JANITOR_SKIPPED_UNKNOWN_OWNER_COUNT}
SHM_JANITOR_OWNERLESS_COUNT=${SHM_JANITOR_OWNERLESS_COUNT}
SHM_JANITOR_ORPHAN_COUNT=${SHM_JANITOR_ORPHAN_COUNT}
SHM_JANITOR_ERROR_COUNT=${SHM_JANITOR_ERROR_COUNT}
SHM_JANITOR_PREFIXES=${SHM_JANITOR_PREFIXES}
SHM_JANITOR_AGE_SEC=${SHM_JANITOR_AGE_SEC}
SHM_JANITOR_OWNER_AWARE=${SHM_JANITOR_OWNER_AWARE}
SHM_JANITOR_REASON=${SHM_JANITOR_REASON}
EOF

  if ! mv "${tmp_report}" "${REPORT_PATH}"; then
    error "failed to publish report: ${REPORT_PATH}"
    rm -f "${tmp_report}" >/dev/null 2>&1 || true
    return 1
  fi

  return 0
}

finish() {
  local exit_code="$1"
  SHM_JANITOR_PREFIXES="$(join_prefixes)"
  SHM_JANITOR_AGE_SEC="${AGE_SEC}"
  SHM_JANITOR_OWNER_AWARE="${OWNER_AWARE}"

  if ! write_report; then
    SHM_JANITOR_REASON="REPORT_WRITE_FAILED"
    exit_code=1
  fi

  exit "${exit_code}"
}

while (($# > 0)); do
  case "$1" in
    --prefix)
      if (($# < 2)); then
        error "--prefix requires a value"
        usage >&2
        finish 2
      fi
      normalized_prefix="$(normalize_prefix "$2")"
      if [[ -z "${normalized_prefix}" ]]; then
        error "--prefix must not be empty"
        usage >&2
        finish 2
      fi
      PREFIXES+=("${normalized_prefix}")
      shift 2
      ;;
    --age-sec)
      if (($# < 2)); then
        error "--age-sec requires a value"
        usage >&2
        finish 2
      fi
      AGE_SEC="$2"
      if [[ ! "${AGE_SEC}" =~ ^[0-9]+$ ]]; then
        error "--age-sec must be a non-negative integer: ${AGE_SEC}"
        usage >&2
        finish 2
      fi
      shift 2
      ;;
    --report)
      if (($# < 2)); then
        error "--report requires a value"
        usage >&2
        SHM_JANITOR_REASON="INVALID_ARGS"
        finish 2
      fi
      REPORT_PATH="$2"
      if [[ -z "${REPORT_PATH}" ]]; then
        error "--report must not be empty"
        usage >&2
        SHM_JANITOR_REASON="INVALID_ARGS"
        finish 2
      fi
      shift 2
      ;;
    --owner-aware)
      OWNER_AWARE=1
      shift
      ;;
    --dry-run)
      DRY_RUN=1
      shift
      ;;
    --help)
      usage
      exit 0
      ;;
    *)
      error "unknown argument: $1"
      usage >&2
      SHM_JANITOR_REASON="INVALID_ARGS"
      finish 2
      ;;
  esac
done

if ((${#PREFIXES[@]} == 0)); then
  error "at least one --prefix is required"
  usage >&2
  SHM_JANITOR_REASON="INVALID_ARGS"
  finish 2
fi

if [[ ! -d "${SHM_ROOT}" ]]; then
  log "${SHM_ROOT} is unavailable; nothing to clean."
  if ((DRY_RUN == 1)); then
    SHM_JANITOR_STATUS="DRY_RUN"
    SHM_JANITOR_REASON="SHM_ROOT_UNAVAILABLE_DRY_RUN"
  else
    SHM_JANITOR_STATUS="SUCCESS"
    SHM_JANITOR_REASON="SHM_ROOT_UNAVAILABLE"
  fi
  finish 0
fi

if ((OWNER_AWARE == 1)) && ! command -v python3 >/dev/null 2>&1; then
  error "--owner-aware requires python3"
  SHM_JANITOR_REASON="PYTHON3_MISSING"
  finish 1
fi

NOW_EPOCH="$(date +%s)"
if [[ ! "${NOW_EPOCH}" =~ ^[0-9]+$ ]]; then
  error "failed to determine current epoch time"
  SHM_JANITOR_REASON="NOW_EPOCH_UNAVAILABLE"
  finish 1
fi

shopt -s nullglob dotglob
entries=("${SHM_ROOT}"/*)
shopt -u nullglob dotglob

entry_path=""
entry_name=""
entry_mtime=""
entry_age_sec=0
fresh_by_age=0
candidate_reason="stale_age"
remove_ignoring_age=0
reset_owner_inspection

for entry_path in "${entries[@]}"; do
  if [[ ! -e "${entry_path}" && ! -L "${entry_path}" ]]; then
    continue
  fi

  entry_name="${entry_path##*/}"
  if ! matches_prefix "${entry_name}"; then
    SHM_JANITOR_SKIPPED_MISMATCH_COUNT=$((SHM_JANITOR_SKIPPED_MISMATCH_COUNT + 1))
    continue
  fi

  entry_mtime="$(stat -c '%Y' -- "${entry_path}" 2>/dev/null)"
  if [[ ! "${entry_mtime}" =~ ^[0-9]+$ ]]; then
    SHM_JANITOR_ERROR_COUNT=$((SHM_JANITOR_ERROR_COUNT + 1))
    error "failed to read mtime for ${entry_path}"
    continue
  fi

  entry_age_sec=$((NOW_EPOCH - entry_mtime))
  if ((entry_age_sec < 0)); then
    entry_age_sec=0
  fi

  fresh_by_age=0
  if ((entry_age_sec < AGE_SEC)); then
    fresh_by_age=1
  fi
  candidate_reason="stale_age"
  remove_ignoring_age=0
  inspect_entry_owner "${entry_path}" "${entry_name}"

  case "${OWNER_INSPECT_STATUS}" in
    alive)
      SHM_JANITOR_SKIPPED_LIVE_OWNER_COUNT=$((SHM_JANITOR_SKIPPED_LIVE_OWNER_COUNT + 1))
      log "skip live owner entry=${entry_path} age_sec=${entry_age_sec} owner_source=${OWNER_INSPECT_SOURCE} owner_pid=${OWNER_INSPECT_PID}"
      continue
      ;;
    unowned)
      SHM_JANITOR_OWNERLESS_COUNT=$((SHM_JANITOR_OWNERLESS_COUNT + 1))
      remove_ignoring_age=1
      candidate_reason="ownerless"
      ;;
    dead|reused_pid|ownerless)
      if [[ "${OWNER_INSPECT_STATUS}" == 'ownerless' ]]; then
        SHM_JANITOR_OWNERLESS_COUNT=$((SHM_JANITOR_OWNERLESS_COUNT + 1))
        candidate_reason="ownerless"
      else
        SHM_JANITOR_ORPHAN_COUNT=$((SHM_JANITOR_ORPHAN_COUNT + 1))
        candidate_reason="orphan:${OWNER_INSPECT_STATUS}"
      fi
      remove_ignoring_age=1
      ;;
    unknown)
      if ((fresh_by_age == 1)); then
        SHM_JANITOR_SKIPPED_UNKNOWN_OWNER_COUNT=$((SHM_JANITOR_SKIPPED_UNKNOWN_OWNER_COUNT + 1))
      fi
      ;;
  esac

  if ((remove_ignoring_age == 0 && fresh_by_age == 1)); then
    SHM_JANITOR_SKIPPED_FRESH_COUNT=$((SHM_JANITOR_SKIPPED_FRESH_COUNT + 1))
    log "skip fresh entry=${entry_path} age_sec=${entry_age_sec} threshold_sec=${AGE_SEC} owner_status=${OWNER_INSPECT_STATUS} owner_source=${OWNER_INSPECT_SOURCE}"
    continue
  fi

  SHM_JANITOR_CANDIDATE_COUNT=$((SHM_JANITOR_CANDIDATE_COUNT + 1))
  if ((DRY_RUN == 1)); then
    log "dry-run candidate entry=${entry_path} age_sec=${entry_age_sec} reason=${candidate_reason} owner_status=${OWNER_INSPECT_STATUS} owner_source=${OWNER_INSPECT_SOURCE} owner_pid=${OWNER_INSPECT_PID}"
    continue
  fi

  if rm -f -- "${entry_path}"; then
    SHM_JANITOR_REMOVED_COUNT=$((SHM_JANITOR_REMOVED_COUNT + 1))
    log "removed entry=${entry_path} age_sec=${entry_age_sec} reason=${candidate_reason} owner_status=${OWNER_INSPECT_STATUS} owner_source=${OWNER_INSPECT_SOURCE} owner_pid=${OWNER_INSPECT_PID}"
  else
    SHM_JANITOR_ERROR_COUNT=$((SHM_JANITOR_ERROR_COUNT + 1))
    error "failed to remove ${entry_path}"
  fi
done

if ((SHM_JANITOR_ERROR_COUNT > 0)); then
  SHM_JANITOR_STATUS="ERROR"
  SHM_JANITOR_REASON="REMOVE_FAILED"
  log "status=${SHM_JANITOR_STATUS} reason=${SHM_JANITOR_REASON} candidates=${SHM_JANITOR_CANDIDATE_COUNT} removed=${SHM_JANITOR_REMOVED_COUNT} fresh_skips=${SHM_JANITOR_SKIPPED_FRESH_COUNT} mismatch_skips=${SHM_JANITOR_SKIPPED_MISMATCH_COUNT} live_owner_skips=${SHM_JANITOR_SKIPPED_LIVE_OWNER_COUNT} unknown_owner_skips=${SHM_JANITOR_SKIPPED_UNKNOWN_OWNER_COUNT} ownerless=${SHM_JANITOR_OWNERLESS_COUNT} orphan=${SHM_JANITOR_ORPHAN_COUNT} errors=${SHM_JANITOR_ERROR_COUNT}"
  finish 1
fi

if ((DRY_RUN == 1)); then
  SHM_JANITOR_STATUS="DRY_RUN"
  SHM_JANITOR_REASON="DRY_RUN"
else
  SHM_JANITOR_STATUS="SUCCESS"
  SHM_JANITOR_REASON="OK"
fi

log "status=${SHM_JANITOR_STATUS} reason=${SHM_JANITOR_REASON} candidates=${SHM_JANITOR_CANDIDATE_COUNT} removed=${SHM_JANITOR_REMOVED_COUNT} fresh_skips=${SHM_JANITOR_SKIPPED_FRESH_COUNT} mismatch_skips=${SHM_JANITOR_SKIPPED_MISMATCH_COUNT} live_owner_skips=${SHM_JANITOR_SKIPPED_LIVE_OWNER_COUNT} unknown_owner_skips=${SHM_JANITOR_SKIPPED_UNKNOWN_OWNER_COUNT} ownerless=${SHM_JANITOR_OWNERLESS_COUNT} orphan=${SHM_JANITOR_ORPHAN_COUNT} errors=${SHM_JANITOR_ERROR_COUNT}"
finish 0
