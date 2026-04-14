SHELL := /bin/bash

.PHONY: help configure build test hygiene stats

help:
	@printf '%s\n' \
	  'Targets:' \
	  '  make configure  Configure the build directory' \
	  '  make build      Build the project' \
	  '  make test       Run ctest from the build directory' \
	  '  make hygiene    Run lightweight repo hygiene checks' \
	  '  make stats      Print repository statistics'

configure:
	cmake -S . -B build

build: configure
	cmake --build build -j

test: build
	ctest --test-dir build --output-on-failure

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
