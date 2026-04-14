#!/bin/bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "${ROOT_DIR}"

if [ -f "tachyon.env" ]; then
    source tachyon.env
else
    echo "Error: 'tachyon.env' not found. Create it from 'tachyon.env.example' and run from project root."
    exit 1
fi

TEST_BIN="${TACHYON_BUILD_DIR}/tests/demo_cfitsio"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
RUN_ID="${CFITSIO_RUN_ID:-${RUN_TS}_$$_${RANDOM}}"
LOG_DIR="/tmp/tachyon_cfitsio/${RUN_ID}"
WORKER_LOG="${LOG_DIR}/tachyon_worker_cfitsio.log"
TACHYON_SHM_NAME="tachyon_shm_pool_${RUN_ID}"
SHM_OBJECT_NAME="${TACHYON_SHM_NAME#/}"
SHM_OBJECT_PATH="/dev/shm/${SHM_OBJECT_NAME}"
WORKER_PID=""

mkdir -p "${LOG_DIR}"
export TACHYON_SHM_NAME

echo "__RUN_ID=${RUN_ID}"
echo "__SHM_NAME=${TACHYON_SHM_NAME}"
echo "__LOG_DIR=${LOG_DIR}"
echo "__WORKER_LOG=${WORKER_LOG}"

echo "[CFITSIO-Test] Cleaning environment..."
rm -f "${SHM_OBJECT_PATH}" || true

echo "[CFITSIO-Test] Starting worker..."
./run_worker.sh >"${WORKER_LOG}" 2>&1 &
WORKER_PID=$!

cleanup() {
    if [[ -n "${WORKER_PID}" ]]; then
        kill -9 "${WORKER_PID}" >/dev/null 2>&1 || true
        wait "${WORKER_PID}" 2>/dev/null || true
    fi
    rm -f "${SHM_OBJECT_PATH}" >/dev/null 2>&1 || true
}
trap cleanup EXIT

sleep 1

if [ ! -x "${TEST_BIN}" ]; then
    echo "Error: test binary not found: ${TEST_BIN}"
    echo "Build first: cmake -S . -B build && cmake --build build -j"
    exit 1
fi

echo "[CFITSIO-Test] Running demo_cfitsio under Shim..."
set +e
./run_shim.sh "${TEST_BIN}"
TEST_RC=$?
set -e

if [ ${TEST_RC} -ne 0 ]; then
    echo "[CFITSIO-Test] FAILED with code ${TEST_RC}"
    echo "[CFITSIO-Test] Worker log tail:"
    tail -n 200 "${WORKER_LOG}" || true
    exit ${TEST_RC}
fi

echo "[CFITSIO-Test] PASS"
