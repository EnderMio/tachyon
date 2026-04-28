SHELL := /bin/bash

.PHONY: help configure build test perf-configure perf-api-k-vector perf-thesis-workload runtime-final runtime-package hygiene stats

help:
	@printf '%s\n' \
	  'Targets:' \
	  '  make configure  Configure the build directory' \
	  '  make build      Build the project' \
	  '  make test       Run ctest from the build directory' \
	  '  make perf-api-k-vector      Build only API k-vector benchmark targets (-j2)' \
	  '  make perf-thesis-workload   Build only thesis benchmark targets (-j2)' \
	  '  make runtime-final          Build only optimized runtime targets (-j2)' \
	  '  make runtime-package        Copy runtime artifacts into dist/tachyon-runtime' \
	  '  make hygiene    Run lightweight repo hygiene checks' \
	  '  make stats      Print repository statistics'

configure:
	cmake -S . -B build

build:
	@printf '%s\n' \
	  'Refusing implicit full build. Use one of:' \
	  '  make runtime-final' \
	  '  make perf-api-k-vector' \
	  '  make perf-thesis-workload'
	@exit 2

test: build
	ctest --test-dir build --output-on-failure

perf-configure:
	cmake --preset perf-relwithdebinfo

perf-api-k-vector: perf-configure
	cmake --build --preset perf-api-k-vector

perf-thesis-workload: perf-configure
	cmake --build --preset perf-thesis-workload

runtime-final: perf-configure
	cmake --build --preset runtime-final

runtime-package: runtime-final
	rm -rf dist/tachyon-runtime
	mkdir -p dist/tachyon-runtime/bin dist/tachyon-runtime/lib
	cp build-perf-relwithdebinfo/src/tachyon_worker dist/tachyon-runtime/bin/
	cp build-perf-relwithdebinfo/src/tachyon_recover dist/tachyon-runtime/bin/
	cp build-perf-relwithdebinfo/src/tachyon_crc_tamper dist/tachyon-runtime/bin/
	cp build-perf-relwithdebinfo/src/libtachyon_shim.so dist/tachyon-runtime/lib/

hygiene:
	while IFS= read -r -d '' file; do \
	  bash -n "$$file"; \
	done < <(find . \
	  \( -path './.git' -o -path './build' -o -path './.deps' -o -path './.tachyon-validation' -o -path './.sisyphus' -o -path './.worktrees' -o -path './tmp' -o -path './.cache' \) -prune \
	  -o -type f -name '*.sh' -print0)
	python3 -m compileall tests tools
	python3 tools/check_markdown_links.py

stats:
	@./tools/repo_stats.sh
