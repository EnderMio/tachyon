#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "${REPO_ROOT}"

RUN_ID="${RUN_ID:-api-write-perf-$(date +%Y%m%d-%H%M%S)}"
OUT_DIR="${OUT_DIR:-/var/tmp/${RUN_ID}}"
DATA_ROOT="${DATA_ROOT:-/var/tmp/tachyon-api-write-perf/${RUN_ID}}"
BUILD_DIR="${BUILD_DIR:-${REPO_ROOT}/build-perf-relwithdebinfo}"
BUILD_JOBS="${BUILD_JOBS:-2}"
AUTO_BUILD="${AUTO_BUILD:-1}"
DEFAULT_AWSSDK_PREFIX=""
if [[ -f "${REPO_ROOT}/.deps/aws-sdk-install/lib/cmake/AWSSDK/AWSSDKConfig.cmake" ]]; then
  DEFAULT_AWSSDK_PREFIX="${REPO_ROOT}/.deps/aws-sdk-install"
elif [[ -f "${REPO_ROOT}/../../.deps/aws-sdk-install/lib/cmake/AWSSDK/AWSSDKConfig.cmake" ]]; then
  DEFAULT_AWSSDK_PREFIX="$(cd "${REPO_ROOT}/../../.deps/aws-sdk-install" && pwd)"
fi
AWSSDK_PREFIX="${AWSSDK_PREFIX:-${DEFAULT_AWSSDK_PREFIX}}"

STAT_ITERATIONS="${STAT_ITERATIONS:-10000}"
RECORD_ITERATIONS="${RECORD_ITERATIONS:-120000}"
BYTES_PER_OP="${BYTES_PER_OP:-4096}"
ALIGNMENT="${ALIGNMENT:-4096}"
WARMUP_MODE="${WARMUP_MODE:-cold}"
EXTERNAL_PREWARM="${EXTERNAL_PREWARM:-0}"
ATTACH_AFTER_PREWARM="${ATTACH_AFTER_PREWARM:-0}"
PAUSE_TIMEOUT_MS="${PAUSE_TIMEOUT_MS:-300000}"
PERF_ATTACH_SETTLE_SECONDS="${PERF_ATTACH_SETTLE_SECONDS:-1.0}"
STAT_REPEATS="${STAT_REPEATS:-5}"
FREQ="${FREQ:-999}"
CALL_GRAPH="${CALL_GRAPH:-fp}"
PERF_BIN="${PERF_BIN:-perf}"
SUDO="${SUDO:-sudo}"
PERF_EVENTS="${PERF_EVENTS:-cycles,instructions,branches,branch-misses,cache-references,cache-misses,L1-dcache-loads,L1-dcache-load-misses,L1-dcache-stores,dTLB-loads,dTLB-load-misses,context-switches,cpu-migrations,page-faults}"

BENCH_BIN="${BENCH_BIN:-${BUILD_DIR}/tests/api_k_vector_microbench}"
WORKER_BIN="${WORKER_BIN:-${BUILD_DIR}/src/tachyon_worker}"
SHIM_LIB="${SHIM_LIB:-${BUILD_DIR}/src/libtachyon_shim.so}"

mkdir -p "${OUT_DIR}/logs" "${OUT_DIR}/raw_json" "${OUT_DIR}/perf" "${OUT_DIR}/flamegraphs" "${OUT_DIR}/coord" "${DATA_ROOT}"

shm_env_prefix() {
  printf 'TACHYON_BUILD_DIR=%s\n' "${BUILD_DIR}"
  printf 'TACHYON_PERSISTENCE_MODE=shm_only\n'
  printf 'TACHYON_SHM_NAME=%s\n' "${TACHYON_SHM_NAME}"
  printf 'TACHYON_PAGE_SIZE=%s\n' "${TACHYON_PAGE_SIZE:-$((4 * 1024 * 1024))}"
  printf 'TACHYON_POOL_SIZE=%s\n' "${TACHYON_POOL_SIZE:-$((1024 * 1024 * 1024))}"
  printf 'TACHYON_MAX_FILES=%s\n' "${TACHYON_MAX_FILES:-1024}"
  printf 'TACHYON_PREFIX=%s\n' "${TACHYON_PREFIX:-/tachyon/}"
}

run_privileged() {
  if [[ -n "${SUDO}" ]]; then
    "${SUDO}" "$@"
  else
    "$@"
  fi
}

require_json_output() {
  local json_path="$1"
  local tag="$2"
  if [[ ! -s "${json_path}" ]]; then
    echo "[write-perf] ERROR: ${tag} did not produce JSON output: ${json_path}" >&2
    exit 4
  fi
}

validate_modes() {
  if [[ "${EXTERNAL_PREWARM}" == "1" && "${ATTACH_AFTER_PREWARM}" == "1" ]]; then
    echo "[write-perf] ERROR: EXTERNAL_PREWARM=1 and ATTACH_AFTER_PREWARM=1 are mutually exclusive" >&2
    exit 5
  fi
  if [[ "${ATTACH_AFTER_PREWARM}" == "1" && "${WARMUP_MODE}" == "cold" ]]; then
    echo "[write-perf] ERROR: ATTACH_AFTER_PREWARM=1 requires WARMUP_MODE != cold" >&2
    exit 5
  fi
}

measurement_warmup_mode() {
  if [[ "${EXTERNAL_PREWARM}" == "1" ]]; then
    printf 'cold\n'
  else
    printf '%s\n' "${WARMUP_MODE}"
  fi
}

measurement_file_mode() {
  if [[ "${EXTERNAL_PREWARM}" == "1" ]]; then
    printf 'reuse\n'
  else
    printf 'create\n'
  fi
}

find_flamegraph_tool() {
  local env_name="$1"
  local tool_name="$2"
  local env_value="${!env_name:-}"
  if [[ -n "${env_value}" && -x "${env_value}" ]]; then
    printf '%s\n' "${env_value}"
    return 0
  fi
  if command -v "${tool_name}" >/dev/null 2>&1; then
    command -v "${tool_name}"
    return 0
  fi
  find /usr /opt "${HOME}" -maxdepth 5 -name "${tool_name}" -type f -perm -111 2>/dev/null | head -1
}

build_if_needed() {
  if [[ "${AUTO_BUILD}" != "1" ]]; then
    return
  fi

  if [[ ! -x "${BENCH_BIN}" || ! -x "${WORKER_BIN}" || ! -f "${SHIM_LIB}" ]]; then
    local cmake_args=(
      -S .
      -B "${BUILD_DIR}"
      -DCMAKE_BUILD_TYPE=RelWithDebInfo \
      -DCMAKE_EXPORT_COMPILE_COMMANDS=ON \
      -DCMAKE_CXX_FLAGS_RELWITHDEBINFO="-O2 -g -fno-omit-frame-pointer -DNDEBUG" \
      -DCMAKE_C_FLAGS_RELWITHDEBINFO="-O2 -g -fno-omit-frame-pointer -DNDEBUG"
    )
    if [[ -n "${AWSSDK_PREFIX}" ]]; then
      cmake_args+=(
        -DCMAKE_PREFIX_PATH="${AWSSDK_PREFIX}"
        -DAWSSDK_DIR="${AWSSDK_PREFIX}/lib/cmake/AWSSDK"
      )
    fi
    cmake "${cmake_args[@]}"
    cmake --build "${BUILD_DIR}" --target tachyon_worker tachyon_shim api_k_vector_microbench -j "${BUILD_JOBS}"
  fi
}

require_binaries() {
  if [[ ! -x "${BENCH_BIN}" ]]; then
    echo "benchmark binary not executable: ${BENCH_BIN}" >&2
    exit 2
  fi
  if [[ ! -x "${WORKER_BIN}" ]]; then
    echo "worker binary not executable: ${WORKER_BIN}" >&2
    exit 2
  fi
  if [[ ! -f "${SHIM_LIB}" ]]; then
    echo "shim library not found: ${SHIM_LIB}" >&2
    exit 2
  fi
}

write_run_metadata() {
  {
    echo "run_id=${RUN_ID}"
    echo "out_dir=${OUT_DIR}"
    echo "repo_root=${REPO_ROOT}"
    echo "data_root=${DATA_ROOT}"
    echo "build_dir=${BUILD_DIR}"
    echo "awssdk_prefix=${AWSSDK_PREFIX}"
    echo "bench_bin=${BENCH_BIN}"
    echo "worker_bin=${WORKER_BIN}"
    echo "shim_lib=${SHIM_LIB}"
    echo "stat_iterations=${STAT_ITERATIONS}"
    echo "record_iterations=${RECORD_ITERATIONS}"
    echo "bytes_per_op=${BYTES_PER_OP}"
    echo "alignment=${ALIGNMENT}"
    echo "warmup_mode=${WARMUP_MODE}"
    echo "external_prewarm=${EXTERNAL_PREWARM}"
    echo "attach_after_prewarm=${ATTACH_AFTER_PREWARM}"
    echo "pause_timeout_ms=${PAUSE_TIMEOUT_MS}"
    echo "perf_attach_settle_seconds=${PERF_ATTACH_SETTLE_SECONDS}"
    echo "measurement_warmup_mode=$(measurement_warmup_mode)"
    echo "measurement_file_mode=$(measurement_file_mode)"
    echo "stat_repeats=${STAT_REPEATS}"
    echo "freq=${FREQ}"
    echo "call_graph=${CALL_GRAPH}"
    echo "perf_events=${PERF_EVENTS}"
    echo "perf_event_paranoid=$(cat /proc/sys/kernel/perf_event_paranoid 2>/dev/null || true)"
    echo "kptr_restrict=$(cat /proc/sys/kernel/kptr_restrict 2>/dev/null || true)"
    echo "governors=$(for f in /sys/devices/system/cpu/cpu[0-9]*/cpufreq/scaling_governor; do [[ -r \"$f\" ]] && cat \"$f\"; done | sort | uniq -c | tr '\n' ';')"
    grep '^CMAKE_BUILD_TYPE:' "${BUILD_DIR}/CMakeCache.txt" 2>/dev/null || true
    grep '^CMAKE_CXX_FLAGS_RELWITHDEBINFO:' "${BUILD_DIR}/CMakeCache.txt" 2>/dev/null || true
  } | tee "${OUT_DIR}/run.env"

  if [[ -f "${BUILD_DIR}/compile_commands.json" ]]; then
    python3 - "${BUILD_DIR}/compile_commands.json" "${OUT_DIR}/compile_commands.selected.txt" <<'PY'
import json
import sys
from pathlib import Path

compile_commands = Path(sys.argv[1])
out = Path(sys.argv[2])
selected = []
for row in json.loads(compile_commands.read_text(encoding="utf-8")):
    file = row.get("file", "")
    if file.endswith("src/shim/shim.cpp") or file.endswith("tests/benchmarks/api_k_vector_microbench.cpp"):
        selected.append(f"FILE {file}\n{row.get('command', '')}\n")
out.write_text("\n".join(selected), encoding="utf-8")
PY
  fi

  {
    nm -C "${SHIM_LIB}" | grep -E ' shim_fwrite$| try_get_page_for_cursor$| merge_page_local_durable_dirty_range$| shim_push_ring_event_bounded$| acquire_per_file_write_guard$' || true
  } > "${OUT_DIR}/shim_symbols.txt"
}

cleanup_case() {
  if [[ -n "${WORKER_PID:-}" ]] && kill -0 "${WORKER_PID}" 2>/dev/null; then
    kill "${WORKER_PID}" 2>/dev/null || true
    wait "${WORKER_PID}" 2>/dev/null || true
  fi
  if [[ -n "${TACHYON_SHM_NAME:-}" ]]; then
    rm -f "/dev/shm/${TACHYON_SHM_NAME#/}" 2>/dev/null || true
  fi
}
trap cleanup_case EXIT

run_native_command() {
  local iterations="$1"
  local json_out="$2"
  local data_path="$3"
  local measure_warmup_mode
  local measure_file_mode
  measure_warmup_mode="$(measurement_warmup_mode)"
  measure_file_mode="$(measurement_file_mode)"
  mkdir -p "$(dirname "${data_path}")"
  "${BENCH_BIN}" \
    --case write \
    --path "${data_path}" \
    --iterations "${iterations}" \
    --bytes-per-op "${BYTES_PER_OP}" \
    --alignment "${ALIGNMENT}" \
    --warmup-mode "${measure_warmup_mode}" \
    --file-mode "${measure_file_mode}" \
    --json-out "${json_out}"
}

run_prewarm_native() {
  local tag="$1"
  local iterations="$2"
  local data_path="$3"
  local json_out="${OUT_DIR}/raw_json/${tag}.prewarm.json"
  if [[ "${EXTERNAL_PREWARM}" != "1" ]]; then
    return
  fi
  if [[ "${WARMUP_MODE}" == "cold" ]]; then
    echo "[write-perf] ERROR: EXTERNAL_PREWARM=1 requires WARMUP_MODE != cold" >&2
    exit 5
  fi
  mkdir -p "$(dirname "${data_path}")"
  "${BENCH_BIN}" \
    --case write \
    --path "${data_path}" \
    --iterations "${iterations}" \
    --bytes-per-op "${BYTES_PER_OP}" \
    --alignment "${ALIGNMENT}" \
    --warmup-mode "${WARMUP_MODE}" \
    --file-mode create \
    --prewarm-only \
    --json-out "${json_out}" \
    >"${OUT_DIR}/logs/${tag}.prewarm.stdout.log" 2>"${OUT_DIR}/logs/${tag}.prewarm.stderr.log"
  require_json_output "${json_out}" "${tag}.prewarm"
}

start_shm_worker() {
  local tag="$1"
  local shm_name="tachyon_api_write_perf_${RUN_ID}_${tag}"
  shm_name="${shm_name//[^A-Za-z0-9_]/_}"
  export TACHYON_BUILD_DIR="${BUILD_DIR}"
  export TACHYON_PERSISTENCE_MODE=shm_only
  export TACHYON_SHM_NAME="${shm_name}"
  rm -f "/dev/shm/${TACHYON_SHM_NAME#/}" 2>/dev/null || true

  {
    echo "[write-perf] worker_env_begin"
    shm_env_prefix
    echo "[write-perf] worker_env_end"
    exec env \
      "TACHYON_BUILD_DIR=${BUILD_DIR}" \
      "TACHYON_PERSISTENCE_MODE=shm_only" \
      "TACHYON_SHM_NAME=${TACHYON_SHM_NAME}" \
      "TACHYON_PAGE_SIZE=${TACHYON_PAGE_SIZE:-$((4 * 1024 * 1024))}" \
      "TACHYON_POOL_SIZE=${TACHYON_POOL_SIZE:-$((1024 * 1024 * 1024))}" \
      "TACHYON_MAX_FILES=${TACHYON_MAX_FILES:-1024}" \
      "TACHYON_PREFIX=${TACHYON_PREFIX:-/tachyon/}" \
      "${WORKER_BIN}"
  } >"${OUT_DIR}/logs/${tag}.worker.log" 2>&1 &
  WORKER_PID=$!
  sleep 1
  if ! kill -0 "${WORKER_PID}" 2>/dev/null; then
    echo "worker exited early for ${tag}; see ${OUT_DIR}/logs/${tag}.worker.log" >&2
    exit 3
  fi
  local shm_path="/dev/shm/${TACHYON_SHM_NAME#/}"
  if [[ ! -e "${shm_path}" ]]; then
    echo "shared memory object missing for ${tag}: ${shm_path}" >&2
    exit 3
  fi
  chmod 0666 "${shm_path}"
  stat -c "[write-perf] shm_object owner=%U group=%G mode=%a size=%s path=%n" "${shm_path}" \
    >>"${OUT_DIR}/logs/${tag}.worker.log"
}

run_shm_command() {
  local iterations="$1"
  local json_out="$2"
  local data_path="${3:-/tachyon/api_write_perf.dat}"
  local measure_warmup_mode
  local measure_file_mode
  measure_warmup_mode="$(measurement_warmup_mode)"
  measure_file_mode="$(measurement_file_mode)"
  env \
    "TACHYON_BUILD_DIR=${BUILD_DIR}" \
    "TACHYON_PERSISTENCE_MODE=shm_only" \
    "TACHYON_SHM_NAME=${TACHYON_SHM_NAME}" \
    "TACHYON_PAGE_SIZE=${TACHYON_PAGE_SIZE:-$((4 * 1024 * 1024))}" \
    "TACHYON_POOL_SIZE=${TACHYON_POOL_SIZE:-$((1024 * 1024 * 1024))}" \
    "TACHYON_MAX_FILES=${TACHYON_MAX_FILES:-1024}" \
    "TACHYON_PREFIX=${TACHYON_PREFIX:-/tachyon/}" \
    "LD_PRELOAD=${SHIM_LIB}" \
    "${BENCH_BIN}" \
    --case write \
    --path "${data_path}" \
    --iterations "${iterations}" \
    --bytes-per-op "${BYTES_PER_OP}" \
    --alignment "${ALIGNMENT}" \
    --warmup-mode "${measure_warmup_mode}" \
    --file-mode "${measure_file_mode}" \
    --json-out "${json_out}"
}

run_prewarm_shm() {
  local tag="$1"
  local iterations="$2"
  local data_path="$3"
  local json_out="${OUT_DIR}/raw_json/${tag}.prewarm.json"
  if [[ "${EXTERNAL_PREWARM}" != "1" ]]; then
    return
  fi
  if [[ "${WARMUP_MODE}" == "cold" ]]; then
    echo "[write-perf] ERROR: EXTERNAL_PREWARM=1 requires WARMUP_MODE != cold" >&2
    exit 5
  fi
  env \
    "TACHYON_BUILD_DIR=${BUILD_DIR}" \
    "TACHYON_PERSISTENCE_MODE=shm_only" \
    "TACHYON_SHM_NAME=${TACHYON_SHM_NAME}" \
    "TACHYON_PAGE_SIZE=${TACHYON_PAGE_SIZE:-$((4 * 1024 * 1024))}" \
    "TACHYON_POOL_SIZE=${TACHYON_POOL_SIZE:-$((1024 * 1024 * 1024))}" \
    "TACHYON_MAX_FILES=${TACHYON_MAX_FILES:-1024}" \
    "TACHYON_PREFIX=${TACHYON_PREFIX:-/tachyon/}" \
    "LD_PRELOAD=${SHIM_LIB}" \
    "${BENCH_BIN}" \
    --case write \
    --path "${data_path}" \
    --iterations "${iterations}" \
    --bytes-per-op "${BYTES_PER_OP}" \
    --alignment "${ALIGNMENT}" \
    --warmup-mode "${WARMUP_MODE}" \
    --file-mode create \
    --prewarm-only \
    --json-out "${json_out}" \
    >"${OUT_DIR}/logs/${tag}.prewarm.stdout.log" 2>"${OUT_DIR}/logs/${tag}.prewarm.stderr.log"
  require_json_output "${json_out}" "${tag}.prewarm"
}

ATTACH_BENCH_PID=""

wait_for_ready_pid() {
  local tag="$1"
  local ready_file="$2"
  local launched_pid="$3"
  local deadline=$((SECONDS + (PAUSE_TIMEOUT_MS + 999) / 1000))

  while [[ ! -s "${ready_file}" ]]; do
    if ! kill -0 "${launched_pid}" 2>/dev/null; then
      wait "${launched_pid}" 2>/dev/null || true
      echo "[write-perf] ERROR: ${tag} benchmark exited before ready file: ${ready_file}" >&2
      exit 6
    fi
    if (( SECONDS >= deadline )); then
      kill "${launched_pid}" 2>/dev/null || true
      wait "${launched_pid}" 2>/dev/null || true
      echo "[write-perf] ERROR: timed out waiting for ${tag} ready file: ${ready_file}" >&2
      exit 6
    fi
    sleep 0.05
  done

  local bench_pid
  bench_pid="$(sed -n 's/^pid=//p' "${ready_file}" | head -1)"
  if [[ ! "${bench_pid}" =~ ^[0-9]+$ ]]; then
    kill "${launched_pid}" 2>/dev/null || true
    wait "${launched_pid}" 2>/dev/null || true
    echo "[write-perf] ERROR: invalid ${tag} ready pid in ${ready_file}" >&2
    exit 6
  fi
  printf '%s\n' "${bench_pid}"
}

launch_paused_native_benchmark() {
  local tag="$1"
  local iterations="$2"
  local data_path="$3"
  local json_out="$4"
  local ready_file="$5"
  local resume_file="$6"

  mkdir -p "$(dirname "${data_path}")"
  "${BENCH_BIN}" \
    --case write \
    --path "${data_path}" \
    --iterations "${iterations}" \
    --bytes-per-op "${BYTES_PER_OP}" \
    --alignment "${ALIGNMENT}" \
    --warmup-mode "${WARMUP_MODE}" \
    --file-mode create \
    --ready-file "${ready_file}" \
    --resume-file "${resume_file}" \
    --pause-timeout-ms "${PAUSE_TIMEOUT_MS}" \
    --json-out "${json_out}" \
    >"${OUT_DIR}/logs/${tag}.stdout.log" 2>"${OUT_DIR}/logs/${tag}.stderr.log" &
  ATTACH_BENCH_PID=$!
}

launch_paused_shm_benchmark() {
  local tag="$1"
  local iterations="$2"
  local data_path="$3"
  local json_out="$4"
  local ready_file="$5"
  local resume_file="$6"

  env \
    "TACHYON_BUILD_DIR=${BUILD_DIR}" \
    "TACHYON_PERSISTENCE_MODE=shm_only" \
    "TACHYON_SHM_NAME=${TACHYON_SHM_NAME}" \
    "TACHYON_PAGE_SIZE=${TACHYON_PAGE_SIZE:-$((4 * 1024 * 1024))}" \
    "TACHYON_POOL_SIZE=${TACHYON_POOL_SIZE:-$((1024 * 1024 * 1024))}" \
    "TACHYON_MAX_FILES=${TACHYON_MAX_FILES:-1024}" \
    "TACHYON_PREFIX=${TACHYON_PREFIX:-/tachyon/}" \
    "LD_PRELOAD=${SHIM_LIB}" \
    "${BENCH_BIN}" \
    --case write \
    --path "${data_path}" \
    --iterations "${iterations}" \
    --bytes-per-op "${BYTES_PER_OP}" \
    --alignment "${ALIGNMENT}" \
    --warmup-mode "${WARMUP_MODE}" \
    --file-mode create \
    --ready-file "${ready_file}" \
    --resume-file "${resume_file}" \
    --pause-timeout-ms "${PAUSE_TIMEOUT_MS}" \
    --json-out "${json_out}" \
    >"${OUT_DIR}/logs/${tag}.stdout.log" 2>"${OUT_DIR}/logs/${tag}.stderr.log" &
  ATTACH_BENCH_PID=$!
}

run_perf_record_attach() {
  local backend="$1"
  local tag="$2"
  local data_path="$3"
  local json_out="${OUT_DIR}/raw_json/${tag}.json"
  local ready_file="${OUT_DIR}/coord/${tag}.ready"
  local resume_file="${OUT_DIR}/coord/${tag}.resume"

  rm -f "${ready_file}" "${resume_file}"
  if [[ "${backend}" == "native" ]]; then
    launch_paused_native_benchmark "${tag}" "${RECORD_ITERATIONS}" "${data_path}" "${json_out}" "${ready_file}" "${resume_file}"
  elif [[ "${backend}" == "shm" ]]; then
    launch_paused_shm_benchmark "${tag}" "${RECORD_ITERATIONS}" "${data_path}" "${json_out}" "${ready_file}" "${resume_file}"
  else
    echo "[write-perf] ERROR: unsupported attach backend: ${backend}" >&2
    exit 6
  fi

  local launched_pid="${ATTACH_BENCH_PID}"
  local bench_pid
  bench_pid="$(wait_for_ready_pid "${tag}" "${ready_file}" "${launched_pid}")"
  kill -STOP "${bench_pid}"

  run_privileged "${PERF_BIN}" record \
    --call-graph "${CALL_GRAPH}" \
    -F "${FREQ}" \
    -o "${OUT_DIR}/perf/${tag}.perf.data" \
    -p "${bench_pid}" \
    >"${OUT_DIR}/logs/${tag}.perf.stdout.log" 2>"${OUT_DIR}/logs/${tag}.perf.stderr.log" &
  local perf_pid=$!

  sleep "${PERF_ATTACH_SETTLE_SECONDS}"
  if ! kill -0 "${perf_pid}" 2>/dev/null; then
    wait "${perf_pid}" 2>/dev/null || true
    kill -CONT "${bench_pid}" 2>/dev/null || true
    kill "${launched_pid}" 2>/dev/null || true
    wait "${launched_pid}" 2>/dev/null || true
    echo "[write-perf] ERROR: ${tag} perf record exited before benchmark resumed" >&2
    exit 6
  fi

  touch "${resume_file}"
  kill -CONT "${bench_pid}"

  local bench_rc=0
  wait "${launched_pid}" || bench_rc=$?

  for _ in {1..100}; do
    if ! kill -0 "${perf_pid}" 2>/dev/null; then
      break
    fi
    sleep 0.05
  done
  if kill -0 "${perf_pid}" 2>/dev/null; then
    kill -INT "${perf_pid}" 2>/dev/null || true
  fi

  local perf_rc=0
  wait "${perf_pid}" || perf_rc=$?

  if (( bench_rc != 0 )); then
    echo "[write-perf] ERROR: ${tag} benchmark exited with rc=${bench_rc}" >&2
    exit "${bench_rc}"
  fi
  if (( perf_rc != 0 )); then
    echo "[write-perf] ERROR: ${tag} perf record exited with rc=${perf_rc}" >&2
    exit "${perf_rc}"
  fi
  require_json_output "${json_out}" "${tag}"
  export_perf_reports "${tag}"
}

run_perf_stat_native() {
  local tag="native_write_stat"
  local data_path="${DATA_ROOT}/native/write_stat.dat"
  local measure_warmup_mode
  local measure_file_mode
  measure_warmup_mode="$(measurement_warmup_mode)"
  measure_file_mode="$(measurement_file_mode)"
  mkdir -p "${DATA_ROOT}/native"
  run_prewarm_native "${tag}" "${STAT_ITERATIONS}" "${data_path}"
  run_privileged "${PERF_BIN}" stat \
    -x, \
    -r "${STAT_REPEATS}" \
    -e "${PERF_EVENTS}" \
    -o "${OUT_DIR}/perf/${tag}.perf_stat.csv" \
    -- "${BENCH_BIN}" \
      --case write \
      --path "${data_path}" \
      --iterations "${STAT_ITERATIONS}" \
      --bytes-per-op "${BYTES_PER_OP}" \
      --alignment "${ALIGNMENT}" \
      --warmup-mode "${measure_warmup_mode}" \
      --file-mode "${measure_file_mode}" \
      --json-out "${OUT_DIR}/raw_json/${tag}.json" \
    >"${OUT_DIR}/logs/${tag}.stdout.log" 2>"${OUT_DIR}/logs/${tag}.stderr.log"
  require_json_output "${OUT_DIR}/raw_json/${tag}.json" "${tag}"
}

run_perf_stat_shm() {
  local tag="shm_only_write_stat"
  local data_path="/tachyon/api_write_perf_stat.dat"
  local measure_warmup_mode
  local measure_file_mode
  measure_warmup_mode="$(measurement_warmup_mode)"
  measure_file_mode="$(measurement_file_mode)"
  start_shm_worker "${tag}"
  run_prewarm_shm "${tag}" "${STAT_ITERATIONS}" "${data_path}"
  run_privileged env \
    "TACHYON_BUILD_DIR=${BUILD_DIR}" \
    "TACHYON_PERSISTENCE_MODE=shm_only" \
    "TACHYON_SHM_NAME=${TACHYON_SHM_NAME}" \
    "TACHYON_PAGE_SIZE=${TACHYON_PAGE_SIZE:-$((4 * 1024 * 1024))}" \
    "TACHYON_POOL_SIZE=${TACHYON_POOL_SIZE:-$((1024 * 1024 * 1024))}" \
    "TACHYON_MAX_FILES=${TACHYON_MAX_FILES:-1024}" \
    "TACHYON_PREFIX=${TACHYON_PREFIX:-/tachyon/}" \
    "${PERF_BIN}" stat \
    -x, \
    -r "${STAT_REPEATS}" \
    -e "${PERF_EVENTS}" \
    -o "${OUT_DIR}/perf/${tag}.perf_stat.csv" \
    -- env \
      "LD_PRELOAD=${SHIM_LIB}" \
      "TACHYON_BUILD_DIR=${BUILD_DIR}" \
      "TACHYON_PERSISTENCE_MODE=shm_only" \
      "TACHYON_SHM_NAME=${TACHYON_SHM_NAME}" \
      "TACHYON_PAGE_SIZE=${TACHYON_PAGE_SIZE:-$((4 * 1024 * 1024))}" \
      "TACHYON_POOL_SIZE=${TACHYON_POOL_SIZE:-$((1024 * 1024 * 1024))}" \
      "TACHYON_MAX_FILES=${TACHYON_MAX_FILES:-1024}" \
      "TACHYON_PREFIX=${TACHYON_PREFIX:-/tachyon/}" \
      "${BENCH_BIN}" \
      --case write \
      --path "${data_path}" \
      --iterations "${STAT_ITERATIONS}" \
      --bytes-per-op "${BYTES_PER_OP}" \
      --alignment "${ALIGNMENT}" \
      --warmup-mode "${measure_warmup_mode}" \
      --file-mode "${measure_file_mode}" \
      --json-out "${OUT_DIR}/raw_json/${tag}.json" \
    >"${OUT_DIR}/logs/${tag}.stdout.log" 2>"${OUT_DIR}/logs/${tag}.stderr.log"
  require_json_output "${OUT_DIR}/raw_json/${tag}.json" "${tag}"
  cleanup_case
}

run_perf_record_native() {
  local tag="native_write_record"
  local data_path="${DATA_ROOT}/native/write_record.dat"
  local measure_warmup_mode
  local measure_file_mode
  if [[ "${ATTACH_AFTER_PREWARM}" == "1" ]]; then
    mkdir -p "${DATA_ROOT}/native"
    run_perf_record_attach "native" "${tag}" "${data_path}"
    return
  fi
  measure_warmup_mode="$(measurement_warmup_mode)"
  measure_file_mode="$(measurement_file_mode)"
  mkdir -p "${DATA_ROOT}/native"
  run_prewarm_native "${tag}" "${RECORD_ITERATIONS}" "${data_path}"
  run_privileged "${PERF_BIN}" record \
    --call-graph "${CALL_GRAPH}" \
    -F "${FREQ}" \
    -o "${OUT_DIR}/perf/${tag}.perf.data" \
    -- "${BENCH_BIN}" \
      --case write \
      --path "${data_path}" \
      --iterations "${RECORD_ITERATIONS}" \
      --bytes-per-op "${BYTES_PER_OP}" \
      --alignment "${ALIGNMENT}" \
      --warmup-mode "${measure_warmup_mode}" \
      --file-mode "${measure_file_mode}" \
      --json-out "${OUT_DIR}/raw_json/${tag}.json" \
    >"${OUT_DIR}/logs/${tag}.stdout.log" 2>"${OUT_DIR}/logs/${tag}.stderr.log"
  require_json_output "${OUT_DIR}/raw_json/${tag}.json" "${tag}"
  export_perf_reports "${tag}"
}

run_perf_record_shm() {
  local tag="shm_only_write_record"
  local data_path="/tachyon/api_write_perf_record.dat"
  local measure_warmup_mode
  local measure_file_mode
  if [[ "${ATTACH_AFTER_PREWARM}" == "1" ]]; then
    start_shm_worker "${tag}"
    run_perf_record_attach "shm" "${tag}" "${data_path}"
    cleanup_case
    return
  fi
  measure_warmup_mode="$(measurement_warmup_mode)"
  measure_file_mode="$(measurement_file_mode)"
  start_shm_worker "${tag}"
  run_prewarm_shm "${tag}" "${RECORD_ITERATIONS}" "${data_path}"
  run_privileged env \
    "TACHYON_BUILD_DIR=${BUILD_DIR}" \
    "TACHYON_PERSISTENCE_MODE=shm_only" \
    "TACHYON_SHM_NAME=${TACHYON_SHM_NAME}" \
    "TACHYON_PAGE_SIZE=${TACHYON_PAGE_SIZE:-$((4 * 1024 * 1024))}" \
    "TACHYON_POOL_SIZE=${TACHYON_POOL_SIZE:-$((1024 * 1024 * 1024))}" \
    "TACHYON_MAX_FILES=${TACHYON_MAX_FILES:-1024}" \
    "TACHYON_PREFIX=${TACHYON_PREFIX:-/tachyon/}" \
    "${PERF_BIN}" record \
    --call-graph "${CALL_GRAPH}" \
    -F "${FREQ}" \
    -o "${OUT_DIR}/perf/${tag}.perf.data" \
    -- env \
      "LD_PRELOAD=${SHIM_LIB}" \
      "TACHYON_BUILD_DIR=${BUILD_DIR}" \
      "TACHYON_PERSISTENCE_MODE=shm_only" \
      "TACHYON_SHM_NAME=${TACHYON_SHM_NAME}" \
      "TACHYON_PAGE_SIZE=${TACHYON_PAGE_SIZE:-$((4 * 1024 * 1024))}" \
      "TACHYON_POOL_SIZE=${TACHYON_POOL_SIZE:-$((1024 * 1024 * 1024))}" \
      "TACHYON_MAX_FILES=${TACHYON_MAX_FILES:-1024}" \
      "TACHYON_PREFIX=${TACHYON_PREFIX:-/tachyon/}" \
      "${BENCH_BIN}" \
      --case write \
      --path "${data_path}" \
      --iterations "${RECORD_ITERATIONS}" \
      --bytes-per-op "${BYTES_PER_OP}" \
      --alignment "${ALIGNMENT}" \
      --warmup-mode "${measure_warmup_mode}" \
      --file-mode "${measure_file_mode}" \
      --json-out "${OUT_DIR}/raw_json/${tag}.json" \
    >"${OUT_DIR}/logs/${tag}.stdout.log" 2>"${OUT_DIR}/logs/${tag}.stderr.log"
  require_json_output "${OUT_DIR}/raw_json/${tag}.json" "${tag}"
  cleanup_case
  export_perf_reports "${tag}"
}

export_perf_reports() {
  local tag="$1"
  local perf_data="${OUT_DIR}/perf/${tag}.perf.data"
  run_privileged "${PERF_BIN}" script -i "${perf_data}" > "${OUT_DIR}/perf/${tag}.perf.script"
  run_privileged "${PERF_BIN}" report -i "${perf_data}" --stdio --children --sort dso,symbol > "${OUT_DIR}/perf/${tag}.perf.report.children.txt"
  run_privileged "${PERF_BIN}" report -i "${perf_data}" --stdio --no-children --sort dso,symbol > "${OUT_DIR}/perf/${tag}.perf.report.self.txt"
  run_privileged "${PERF_BIN}" annotate -i "${perf_data}" --stdio --symbol=shim_fwrite > "${OUT_DIR}/perf/${tag}.annotate.shim_fwrite.txt" 2>&1 || true

  local stackcollapse
  local flamegraph
  stackcollapse="$(find_flamegraph_tool STACKCOLLAPSE_PERF stackcollapse-perf.pl || true)"
  flamegraph="$(find_flamegraph_tool FLAMEGRAPH flamegraph.pl || true)"
  if [[ -n "${stackcollapse}" && -n "${flamegraph}" ]]; then
    "${stackcollapse}" "${OUT_DIR}/perf/${tag}.perf.script" > "${OUT_DIR}/flamegraphs/${tag}.folded"
    "${flamegraph}" "${OUT_DIR}/flamegraphs/${tag}.folded" > "${OUT_DIR}/flamegraphs/${tag}.svg"
  else
    {
      echo "FlameGraph perl tools not found."
      echo "Set STACKCOLLAPSE_PERF=/path/stackcollapse-perf.pl and FLAMEGRAPH=/path/flamegraph.pl to generate SVG."
    } > "${OUT_DIR}/flamegraphs/${tag}.flamegraph_skipped.txt"
  fi
}

summarize_json() {
  python3 - "${OUT_DIR}" <<'PY'
import json
import sys
from pathlib import Path

out = Path(sys.argv[1])
for path in sorted((out / "raw_json").glob("*.json")):
    data = json.loads(path.read_text(encoding="utf-8"))
    iterations = int(data["iterations"])
    if data.get("prewarm_only"):
        print(
            f"{path.stem}: prewarm_only=1 iterations={iterations} "
            f"warmup_mode={data.get('warmup_mode', 'cold')} "
            f"warmup_us={float(data.get('warmup_us', 0.0) or 0.0):.3f}"
        )
        continue
    unit_us = (float(data["measured_us"]) - float(data["baseline_us"])) / iterations
    warmup_mode = data.get("warmup_mode", "cold")
    warmup_us = float(data.get("warmup_us", 0.0) or 0.0)
    file_mode = data.get("file_mode", "create")
    print(f"{path.stem}: unit_us={unit_us:.6f} iterations={iterations} warmup_mode={warmup_mode} file_mode={file_mode} warmup_us={warmup_us:.3f} measured_us={float(data['measured_us']):.3f}")
PY
}

validate_modes
build_if_needed
require_binaries
write_run_metadata

echo "[write-perf] perf stat native write"
run_perf_stat_native
echo "[write-perf] perf stat shm_only write"
run_perf_stat_shm
echo "[write-perf] perf record native write"
run_perf_record_native
echo "[write-perf] perf record shm_only write"
run_perf_record_shm
summarize_json | tee "${OUT_DIR}/summary.txt"

echo "[write-perf] done: ${OUT_DIR}"
