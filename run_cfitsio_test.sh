#!/bin/bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "${ROOT_DIR}"

if [ -f "tachyon.env" ]; then
    source tachyon.env
else
    echo "Error: 'tachyon.env' not found. Please run from project root."
    exit 1
fi

TEST_BIN="${TACHYON_BUILD_DIR}/tests/demo_cfitsio"
WORKER_LOG="/tmp/tachyon_worker_cfitsio.log"

echo "[CFITSIO-Test] Cleaning environment..."
rm -f /dev/shm/tachyon_shm_pool || true
pkill -9 tachyon_worker >/dev/null 2>&1 || true

echo "[CFITSIO-Test] Starting worker..."
./run_worker.sh >"${WORKER_LOG}" 2>&1 &
WORKER_PID=$!

cleanup() {
    kill -9 "${WORKER_PID}" >/dev/null 2>&1 || true
    wait "${WORKER_PID}" 2>/dev/null || true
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
