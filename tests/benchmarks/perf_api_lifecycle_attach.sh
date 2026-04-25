#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "${REPO_ROOT}"

OPEN_ITERATIONS="${OPEN_ITERATIONS:-100000}"
CLOSE_ITERATIONS="${CLOSE_ITERATIONS:-768}"
BYTES_PER_OP="${BYTES_PER_OP:-4096}"
ALIGNMENT="${ALIGNMENT:-4096}"
FREQ="${FREQ:-99}"
CALL_GRAPH="${CALL_GRAPH:-fp}"
SAMPLE_SECONDS="${SAMPLE_SECONDS:-5}"
STARTUP_DELAY_SECONDS="${STARTUP_DELAY_SECONDS:-1}"
RUN_ID="${RUN_ID:-api-lifecycle-attach-$(date +%Y%m%d-%H%M%S)}"
OUT_DIR="${OUT_DIR:-/var/tmp/${RUN_ID}}"
BUILD_DIR="${TACHYON_BUILD_DIR:-${REPO_ROOT}/build}"
BENCH_BIN="${BENCH_BIN:-${BUILD_DIR}/tests/api_k_vector_microbench}"

mkdir -p "${OUT_DIR}/logs" "${OUT_DIR}/raw_json"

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

cleanup_case() {
  if [[ -n "${BENCH_PID:-}" ]] && kill -0 "${BENCH_PID}" 2>/dev/null; then
    kill "${BENCH_PID}" 2>/dev/null || true
    wait "${BENCH_PID}" 2>/dev/null || true
  fi
  if [[ -n "${WORKER_PID:-}" ]] && kill -0 "${WORKER_PID}" 2>/dev/null; then
    kill "${WORKER_PID}" 2>/dev/null || true
    wait "${WORKER_PID}" 2>/dev/null || true
  fi
  if [[ -n "${TACHYON_SHM_NAME:-}" ]]; then
    rm -f "/dev/shm/${TACHYON_SHM_NAME#/}" 2>/dev/null || true
  fi
}
trap cleanup_case EXIT

run_case() {
  local case_name="$1"
  local iterations="$2"
  local shm_name="tachyon_api_lifecycle_attach_${RUN_ID}_${case_name}"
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
  local data_path="/tachyon/api_lifecycle_attach_${case_name}.dat"

  echo "[perf-attach] starting worker for ${case_name}"
  ./run_worker.sh >"${worker_log}" 2>&1 &
  WORKER_PID=$!
  sleep 1
  if ! kill -0 "${WORKER_PID}" 2>/dev/null; then
    echo "worker exited early for ${case_name}; see ${worker_log}" >&2
    exit 3
  fi

  echo "[perf-attach] starting benchmark ${case_name}"
  ./run_shim.sh "${BENCH_BIN}" \
    --case "${case_name}" \
    --path "${data_path}" \
    --iterations "${iterations}" \
    --bytes-per-op "${BYTES_PER_OP}" \
    --alignment "${ALIGNMENT}" \
    --json-out "${json_out}" \
    >"${stdout_log}" 2>"${stderr_log}" &
  BENCH_PID=$!

  sleep "${STARTUP_DELAY_SECONDS}"
  if ! kill -0 "${BENCH_PID}" 2>/dev/null; then
    echo "benchmark exited before perf attach for ${case_name}; see ${stderr_log}" >&2
    wait "${BENCH_PID}" || true
    exit 4
  fi

  echo "[perf-attach] sudo perf record -p ${BENCH_PID} ${case_name} for ${SAMPLE_SECONDS}s"
  sudo perf record \
    --call-graph "${CALL_GRAPH}" \
    -F "${FREQ}" \
    -o "${perf_data}" \
    -p "${BENCH_PID}" \
    -- sleep "${SAMPLE_SECONDS}"

  echo "[perf-attach] stopping benchmark ${case_name}"
  kill "${BENCH_PID}" 2>/dev/null || true
  wait "${BENCH_PID}" 2>/dev/null || true
  unset BENCH_PID

  echo "[perf-attach] exporting ${case_name} perf script/report"
  sudo perf script -i "${perf_data}" > "${perf_script}"
  sudo perf report -i "${perf_data}" --stdio --no-children --sort dso,symbol > "${perf_report}"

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
  echo "open_iterations=${OPEN_ITERATIONS}"
  echo "close_iterations=${CLOSE_ITERATIONS}"
  echo "bytes_per_op=${BYTES_PER_OP}"
  echo "alignment=${ALIGNMENT}"
  echo "freq=${FREQ}"
  echo "call_graph=${CALL_GRAPH}"
  echo "sample_seconds=${SAMPLE_SECONDS}"
  echo "startup_delay_seconds=${STARTUP_DELAY_SECONDS}"
  echo "governors=$(for f in /sys/devices/system/cpu/cpu[0-9]*/cpufreq/scaling_governor; do [[ -r \"$f\" ]] && cat \"$f\"; done | sort | uniq -c | tr '\n' ';')"
  echo "perf_event_paranoid=$(cat /proc/sys/kernel/perf_event_paranoid 2>/dev/null || true)"
  echo "kptr_restrict=$(cat /proc/sys/kernel/kptr_restrict 2>/dev/null || true)"
} | tee "${OUT_DIR}/run.env"

run_case open_only "${OPEN_ITERATIONS}"
run_case close_only "${CLOSE_ITERATIONS}"

echo "[perf-attach] done: ${OUT_DIR}"
