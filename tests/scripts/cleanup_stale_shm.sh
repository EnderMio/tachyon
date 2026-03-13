#!/usr/bin/env bash
set -u -o pipefail
set +e

SCRIPT_NAME="$(basename "$0")"
SHM_ROOT="/dev/shm"
AGE_SEC=900
DRY_RUN=0
REPORT_PATH=""
PREFIXES=()

SHM_JANITOR_STATUS="ERROR"
SHM_JANITOR_CANDIDATE_COUNT=0
SHM_JANITOR_REMOVED_COUNT=0
SHM_JANITOR_SKIPPED_FRESH_COUNT=0
SHM_JANITOR_SKIPPED_MISMATCH_COUNT=0
SHM_JANITOR_ERROR_COUNT=0
SHM_JANITOR_PREFIXES="NONE"
SHM_JANITOR_AGE_SEC="${AGE_SEC}"

usage() {
  cat <<EOF
Usage: ${SCRIPT_NAME} --prefix PREFIX [--prefix PREFIX ...] [--age-sec N] [--report PATH] [--dry-run]

Options:
  --prefix PREFIX   Match entries under ${SHM_ROOT} whose basename starts with PREFIX.
                    May be passed multiple times. Leading '/' is ignored.
  --age-sec N       Remove only entries older than N seconds. Default: 900.
  --report PATH     Write an env-style report file.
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
SHM_JANITOR_ERROR_COUNT=${SHM_JANITOR_ERROR_COUNT}
SHM_JANITOR_PREFIXES=${SHM_JANITOR_PREFIXES}
SHM_JANITOR_AGE_SEC=${SHM_JANITOR_AGE_SEC}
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

  if ! write_report; then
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
        finish 2
      fi
      REPORT_PATH="$2"
      if [[ -z "${REPORT_PATH}" ]]; then
        error "--report must not be empty"
        usage >&2
        finish 2
      fi
      shift 2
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
      finish 2
      ;;
  esac
done

if ((${#PREFIXES[@]} == 0)); then
  error "at least one --prefix is required"
  usage >&2
  finish 2
fi

if [[ ! -d "${SHM_ROOT}" ]]; then
  log "${SHM_ROOT} is unavailable; nothing to clean."
  if ((DRY_RUN == 1)); then
    SHM_JANITOR_STATUS="DRY_RUN"
  else
    SHM_JANITOR_STATUS="SUCCESS"
  fi
  finish 0
fi

NOW_EPOCH="$(date +%s)"
if [[ ! "${NOW_EPOCH}" =~ ^[0-9]+$ ]]; then
  error "failed to determine current epoch time"
  finish 1
fi

shopt -s nullglob dotglob
entries=("${SHM_ROOT}"/*)
shopt -u nullglob dotglob

entry_path=""
entry_name=""
entry_mtime=""
entry_age_sec=0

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

  if ((entry_age_sec < AGE_SEC)); then
    SHM_JANITOR_SKIPPED_FRESH_COUNT=$((SHM_JANITOR_SKIPPED_FRESH_COUNT + 1))
    log "skip fresh entry=${entry_path} age_sec=${entry_age_sec} threshold_sec=${AGE_SEC}"
    continue
  fi

  SHM_JANITOR_CANDIDATE_COUNT=$((SHM_JANITOR_CANDIDATE_COUNT + 1))
  if ((DRY_RUN == 1)); then
    log "dry-run candidate entry=${entry_path} age_sec=${entry_age_sec}"
    continue
  fi

  if rm -f -- "${entry_path}"; then
    SHM_JANITOR_REMOVED_COUNT=$((SHM_JANITOR_REMOVED_COUNT + 1))
    log "removed entry=${entry_path} age_sec=${entry_age_sec}"
  else
    SHM_JANITOR_ERROR_COUNT=$((SHM_JANITOR_ERROR_COUNT + 1))
    error "failed to remove ${entry_path}"
  fi
done

if ((SHM_JANITOR_ERROR_COUNT > 0)); then
  SHM_JANITOR_STATUS="ERROR"
  log "status=${SHM_JANITOR_STATUS} candidates=${SHM_JANITOR_CANDIDATE_COUNT} removed=${SHM_JANITOR_REMOVED_COUNT} fresh_skips=${SHM_JANITOR_SKIPPED_FRESH_COUNT} mismatch_skips=${SHM_JANITOR_SKIPPED_MISMATCH_COUNT} errors=${SHM_JANITOR_ERROR_COUNT}"
  finish 1
fi

if ((DRY_RUN == 1)); then
  SHM_JANITOR_STATUS="DRY_RUN"
else
  SHM_JANITOR_STATUS="SUCCESS"
fi

log "status=${SHM_JANITOR_STATUS} candidates=${SHM_JANITOR_CANDIDATE_COUNT} removed=${SHM_JANITOR_REMOVED_COUNT} fresh_skips=${SHM_JANITOR_SKIPPED_FRESH_COUNT} mismatch_skips=${SHM_JANITOR_SKIPPED_MISMATCH_COUNT} errors=${SHM_JANITOR_ERROR_COUNT}"
finish 0
