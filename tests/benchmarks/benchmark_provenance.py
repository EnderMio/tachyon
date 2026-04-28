#!/usr/bin/env python3
from __future__ import annotations

import pathlib
from typing import Final


PAPER_BUILD_TYPES: Final[set[str]] = {"Release", "RelWithDebInfo"}
PAPER_BUILD_TYPE_REASON: Final[str] = "build_type must be Release or RelWithDebInfo"


def read_cmake_build_type(build_dir: pathlib.Path) -> str:
    cache_path = build_dir / "CMakeCache.txt"
    if not cache_path.exists():
        return ""
    for line in cache_path.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("CMAKE_BUILD_TYPE:"):
            _key, _sep, value = line.partition("=")
            return value.strip()
    return ""


def paper_build_type_reason(build_type: str) -> str:
    if str(build_type or "").strip() in PAPER_BUILD_TYPES:
        return ""
    return PAPER_BUILD_TYPE_REASON
