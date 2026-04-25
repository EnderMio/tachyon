#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "${REPO_ROOT}"

ITERATIONS="${ITERATIONS:-2048}"
BYTES_PER_OP="${BYTES_PER_OP:-4096}"
ALIGNMENT="${ALIGNMENT:-4096}"
FREQ="${FREQ:-999}"
CALL_GRAPH="${CALL_GRAPH:-dwarf}"
RUN_ID="${RUN_ID:-api-lifecycle-perf-$(date +%Y%m%d-%H%M%S)}"
OUT_DIR="${OUT_DIR:-/var/tmp/${RUN_ID}}"
DATA_ROOT="${DATA_ROOT:-/var/tmp/tachyon-api-k-vector/${RUN_ID}}"
BUILD_DIR="${TACHYON_BUILD_DIR:-${REPO_ROOT}/build}"
BENCH_BIN="${BENCH_BIN:-${BUILD_DIR}/tests/api_k_vector_microbench}"

mkdir -p "${OUT_DIR}/logs" "${OUT_DIR}/raw_json" "${DATA_ROOT}"

if [[ ! -x "${BENCH_BIN}" ]]; then
  echo "benchmark binary not executable: ${BENCH_BIN}" >&2
  exit 2
fi
if [[ ! -x "${BUILD_DIR}/src/tachyon_worker" ]]; then
  echo "worker binary not executable: ${BUILD_DIR}/src/tachyon_worker" >&2
  exit 2
fi
if [[ ! -f "${BUILD_DIR}/src/libtachyon_shim.so" ]]; then
  echo "shim library not found: ${BUILD_DIR}/src/libtachyon_shim.so" >&2
  exit 2
fi

export TACHYON_BUILD_DIR="${BUILD_DIR}"
export TACHYON_PERSISTENCE_MODE=shm_only

cleanup_worker() {
  if [[ -n "${WORKER_PID:-}" ]] && kill -0 "${WORKER_PID}" 2>/dev/null; then
    kill "${WORKER_PID}" 2>/dev/null || true
    wait "${WORKER_PID}" 2>/dev/null || true
  fi
  if [[ -n "${TACHYON_SHM_NAME:-}" ]]; then
    rm -f "/dev/shm/${TACHYON_SHM_NAME#/}" 2>/dev/null || true
  fi
}
trap cleanup_worker EXIT

run_case() {
  local case_name="$1"
  local shm_name="tachyon_api_lifecycle_perf_${RUN_ID}_${case_name}"
  shm_name="${shm_name//[^A-Za-z0-9_]/_}"
  export TACHYON_SHM_NAME="${shm_name}"
  rm -f "/dev/shm/${TACHYON_SHM_NAME#/}" 2>/dev/null || true

  local worker_log="${OUT_DIR}/logs/${case_name}.worker.log"
  local stdout_log="${OUT_DIR}/logs/${case_name}.stdout.log"
  local stderr_log="${OUT_DIR}/logs/${case_name}.stderr.log"
  local perf_data="${OUT_DIR}/${case_name}.perf.data"
  local perf_script="${OUT_DIR}/${case_name}.perf.script"
  local perf_report="${OUT_DIR}/${case_name}.perf.report.txt"
  local json_out="${OUT_DIR}/raw_json/${case_name}.json"
  local data_path="/tachyon/api_lifecycle_${case_name}.dat"

  echo "[perf-lifecycle] starting worker for ${case_name}"
  ./run_worker.sh >"${worker_log}" 2>&1 &
  WORKER_PID=$!
  sleep 1
  if ! kill -0 "${WORKER_PID}" 2>/dev/null; then
    echo "worker exited early for ${case_name}; see ${worker_log}" >&2
    exit 3
  fi

  echo "[perf-lifecycle] sudo perf record ${case_name}"
  sudo perf record \
    --call-graph "${CALL_GRAPH}" \
    -F "${FREQ}" \
    -o "${perf_data}" \
    -- ./run_shim.sh "${BENCH_BIN}" \
      --case "${case_name}" \
      --path "${data_path}" \
      --iterations "${ITERATIONS}" \
      --bytes-per-op "${BYTES_PER_OP}" \
      --alignment "${ALIGNMENT}" \
      --json-out "${json_out}" \
      >"${stdout_log}" 2>"${stderr_log}"

  echo "[perf-lifecycle] exporting ${case_name} perf script/report"
  sudo perf script -i "${perf_data}" > "${perf_script}"
  sudo perf report -i "${perf_data}" --stdio --no-children --sort comm,dso,symbol > "${perf_report}"

  kill "${WORKER_PID}" 2>/dev/null || true
  wait "${WORKER_PID}" 2>/dev/null || true
  unset WORKER_PID
  rm -f "/dev/shm/${TACHYON_SHM_NAME#/}" 2>/dev/null || true
}

{
  echo "run_id=${RUN_ID}"
  echo "out_dir=${OUT_DIR}"
  echo "repo_root=${REPO_ROOT}"
  echo "build_dir=${BUILD_DIR}"
  echo "bench_bin=${BENCH_BIN}"
  echo "iterations=${ITERATIONS}"
  echo "bytes_per_op=${BYTES_PER_OP}"
  echo "alignment=${ALIGNMENT}"
  echo "freq=${FREQ}"
  echo "call_graph=${CALL_GRAPH}"
  echo "governors=$(for f in /sys/devices/system/cpu/cpu[0-9]*/cpufreq/scaling_governor; do [[ -r \"$f\" ]] && cat \"$f\"; done | sort | uniq -c | tr '\n' ';')"
  echo "perf_event_paranoid=$(cat /proc/sys/kernel/perf_event_paranoid 2>/dev/null || true)"
  echo "kptr_restrict=$(cat /proc/sys/kernel/kptr_restrict 2>/dev/null || true)"
} | tee "${OUT_DIR}/run.env"

run_case open_only
run_case close_only

echo "[perf-lifecycle] done: ${OUT_DIR}"
