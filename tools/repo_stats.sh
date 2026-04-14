#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

if ! command -v cloc >/dev/null 2>&1; then
  echo "cloc not found in PATH" >&2
  exit 127
fi

cd "${ROOT_DIR}"

exec cloc \
  src \
  tests \
  CMakeLists.txt \
  run_cfitsio_test.sh \
  run_recover.sh \
  run_shim.sh \
  run_worker.sh \
  tachyon.env.example \
  README.md \
  AGENTS.md \
  CONTRIBUTING.md \
  CODE_OF_CONDUCT.md \
  SECURITY.md \
  docs/README.md \
  docs/project \
  "$@"
