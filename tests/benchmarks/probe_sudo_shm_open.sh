#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "${REPO_ROOT}"

RUN_ID="${RUN_ID:-tachyon-sudo-shm-probe-$(date +%Y%m%d-%H%M%S)}"
OUT_DIR="${OUT_DIR:-/var/tmp/${RUN_ID}}"
BUILD_DIR="${BUILD_DIR:-${REPO_ROOT}/build-perf-relwithdebinfo}"
BENCH_BIN="${BENCH_BIN:-${BUILD_DIR}/tests/api_k_vector_microbench}"
WORKER_BIN="${WORKER_BIN:-${BUILD_DIR}/src/tachyon_worker}"
SHIM_LIB="${SHIM_LIB:-${BUILD_DIR}/src/libtachyon_shim.so}"
SUDO="${SUDO:-sudo}"
SHM_NAME="${SHM_NAME:-tachyon_sudo_probe_${RUN_ID//[^A-Za-z0-9_]/_}}"

mkdir -p "${OUT_DIR}"

run_privileged() {
  if [[ -n "${SUDO}" ]]; then
    "${SUDO}" "$@"
  else
    "$@"
  fi
}

cleanup() {
  if [[ -n "${WORKER_PID:-}" ]] && kill -0 "${WORKER_PID}" 2>/dev/null; then
    kill "${WORKER_PID}" 2>/dev/null || true
    wait "${WORKER_PID}" 2>/dev/null || true
  fi
  rm -f "/dev/shm/${SHM_NAME#/}" 2>/dev/null || true
}
trap cleanup EXIT

rm -f "/dev/shm/${SHM_NAME#/}" 2>/dev/null || true

env \
  "TACHYON_BUILD_DIR=${BUILD_DIR}" \
  "TACHYON_PERSISTENCE_MODE=shm_only" \
  "TACHYON_SHM_NAME=${SHM_NAME}" \
  "TACHYON_PAGE_SIZE=${TACHYON_PAGE_SIZE:-$((4 * 1024 * 1024))}" \
  "TACHYON_POOL_SIZE=${TACHYON_POOL_SIZE:-$((1024 * 1024 * 1024))}" \
  "TACHYON_MAX_FILES=${TACHYON_MAX_FILES:-1024}" \
  "TACHYON_PREFIX=${TACHYON_PREFIX:-/tachyon/}" \
  "${WORKER_BIN}" >"${OUT_DIR}/worker.log" 2>&1 &
WORKER_PID=$!

sleep 1
if ! kill -0 "${WORKER_PID}" 2>/dev/null; then
  echo "[probe] worker exited early" >&2
  exit 3
fi

chmod 0666 "/dev/shm/${SHM_NAME#/}"
stat -c '[probe] shm owner=%U group=%G mode=%a size=%s path=%n' "/dev/shm/${SHM_NAME#/}" | tee "${OUT_DIR}/shm.stat"

echo "[probe] sudo direct benchmark"
run_privileged strace -f -s 300 -e trace=execve,openat,openat2 \
  -o "${OUT_DIR}/direct.strace.log" \
  env \
    "TACHYON_BUILD_DIR=${BUILD_DIR}" \
    "TACHYON_PERSISTENCE_MODE=shm_only" \
    "TACHYON_SHM_NAME=${SHM_NAME}" \
    "TACHYON_PAGE_SIZE=${TACHYON_PAGE_SIZE:-$((4 * 1024 * 1024))}" \
    "TACHYON_POOL_SIZE=${TACHYON_POOL_SIZE:-$((1024 * 1024 * 1024))}" \
    "TACHYON_MAX_FILES=${TACHYON_MAX_FILES:-1024}" \
    "TACHYON_PREFIX=${TACHYON_PREFIX:-/tachyon/}" \
    "LD_PRELOAD=${SHIM_LIB}" \
    "${BENCH_BIN}" \
      --case write \
      --path /tachyon/sudo_direct_probe.dat \
      --iterations 1 \
      --bytes-per-op 4096 \
      --alignment 4096 \
      --json-out "${OUT_DIR}/direct.json" \
  >"${OUT_DIR}/direct.stdout.log" 2>"${OUT_DIR}/direct.stderr.log"

echo "[probe] sudo perf benchmark"
run_privileged perf stat \
  -x, \
  -r 1 \
  -e cycles,instructions,context-switches,page-faults \
  -o "${OUT_DIR}/perf_stat.csv" \
  -- strace -f -s 300 -e trace=execve,openat,openat2 \
    -o "${OUT_DIR}/perf_child.strace.log" \
    env \
      "TACHYON_BUILD_DIR=${BUILD_DIR}" \
      "TACHYON_PERSISTENCE_MODE=shm_only" \
      "TACHYON_SHM_NAME=${SHM_NAME}" \
      "TACHYON_PAGE_SIZE=${TACHYON_PAGE_SIZE:-$((4 * 1024 * 1024))}" \
      "TACHYON_POOL_SIZE=${TACHYON_POOL_SIZE:-$((1024 * 1024 * 1024))}" \
      "TACHYON_MAX_FILES=${TACHYON_MAX_FILES:-1024}" \
      "TACHYON_PREFIX=${TACHYON_PREFIX:-/tachyon/}" \
      "LD_PRELOAD=${SHIM_LIB}" \
      "${BENCH_BIN}" \
        --case write \
        --path /tachyon/sudo_perf_probe.dat \
        --iterations 1 \
        --bytes-per-op 4096 \
        --alignment 4096 \
        --json-out "${OUT_DIR}/perf.json" \
  >"${OUT_DIR}/perf.stdout.log" 2>"${OUT_DIR}/perf.stderr.log"

echo "[probe] done: ${OUT_DIR}"
