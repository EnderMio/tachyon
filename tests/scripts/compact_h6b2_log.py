#!/usr/bin/env python3
"""Filter H6B2 logs down to the small evidence set LT2 actually consumes."""

from __future__ import annotations

import argparse
import re
import sys
from typing import Callable


COMMON_FAILURE_RE = re.compile(
    r"(No space left on device|ENOSPC|Permission denied|Too many open files|EMFILE|"
    r"Connection timed out|shm_open failed:|terminate called|Traceback|"
    r"Assertion|assertion|FATAL|fatal:|ERROR|Error:|error:)"
)


def worker_keep(line: str) -> bool:
    return (
        line.startswith("[Config] Pool:")
        or "[Worker][Config]" in line
        or "bench_q3_v1" in line
        or "runtime_mechanism_v1" in line
        or "wait_ms=" in line
        or "[Worker][PressureAuthority]" in line
        or "[Worker][Backpressure]" in line
        or COMMON_FAILURE_RE.search(line) is not None
    )


def bench_keep(line: str) -> bool:
    return (
        line.startswith("RESULT ")
        or line.startswith("PHASE ")
        or "[Shim][Backpressure]" in line
        or "[Shim][ReadMissWait] event=timeout" in line
        or "[Shim][ReadMissWait] event=authority_fail" in line
        or COMMON_FAILURE_RE.search(line) is not None
    )


KEEPERS: dict[str, Callable[[str], bool]] = {
    "worker": worker_keep,
    "bench": bench_keep,
}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=sorted(KEEPERS), required=True)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    keep = KEEPERS[args.mode]
    for raw_line in sys.stdin:
        if keep(raw_line):
            sys.stdout.write(raw_line)
            sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
