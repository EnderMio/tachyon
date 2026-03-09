#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import datetime as dt
import os
import pathlib
import shlex
import signal
import subprocess
import sys
import time
from dataclasses import dataclass
from typing import Dict, List, Optional


WORKLOADS = ("sequential", "random64k", "mixed")
BACKENDS = ("native_posix", "ramfs_direct", "tachyon")


@dataclass
class ResultRow:
    timestamp_utc: str
    backend: str
    workload: str
    total_bytes: int
    elapsed_seconds: Optional[float]
    transfer_bytes: Optional[int]
    throughput_mib_per_s: Optional[float]
    checksum: Optional[int]
    status: str
    error: str


def run_cmd(
    cmd: List[str],
    cwd: pathlib.Path,
    env: Optional[Dict[str, str]] = None,
    check: bool = False,
) -> subprocess.CompletedProcess:
    proc = subprocess.run(
        cmd,
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
    )
    if check and proc.returncode != 0:
        raise RuntimeError(
            f"Command failed ({proc.returncode}): {' '.join(shlex.quote(c) for c in cmd)}\n"
            f"stdout:\n{proc.stdout}\n"
            f"stderr:\n{proc.stderr}"
        )
    return proc


def cleanup_environment(repo_root: pathlib.Path) -> None:
    run_cmd(["rm", "-f", "/dev/shm/tachyon_shm_pool"], cwd=repo_root)
    run_cmd(["pkill", "-9", "tachyon_worker"], cwd=repo_root)


def start_worker(repo_root: pathlib.Path, log_path: pathlib.Path) -> subprocess.Popen:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_fp = log_path.open("w")
    proc = subprocess.Popen(
        [str(repo_root / "run_worker.sh")],
        cwd=str(repo_root),
        stdout=log_fp,
        stderr=subprocess.STDOUT,
        preexec_fn=os.setsid,
    )
    proc._tachyon_log_fp = log_fp  # type: ignore[attr-defined]
    time.sleep(1.0)
    return proc


def stop_worker(proc: subprocess.Popen) -> None:
    try:
        pgid = os.getpgid(proc.pid)
        os.killpg(pgid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    except OSError:
        pass

    try:
        proc.wait(timeout=2.0)
    except subprocess.TimeoutExpired:
        pass

    log_fp = getattr(proc, "_tachyon_log_fp", None)
    if log_fp is not None:
        try:
            log_fp.close()
        except Exception:
            pass


def parse_result_line(stdout: str) -> Optional[Dict[str, str]]:
    for line in stdout.splitlines():
        line = line.strip()
        if not line.startswith("RESULT "):
            continue
        parts = line.split()
        parsed: Dict[str, str] = {}
        for token in parts[1:]:
            if "=" not in token:
                continue
            key, value = token.split("=", 1)
            parsed[key] = value
        if parsed:
            return parsed
    return None


def workload_path(backend: str, workload: str) -> str:
    if backend == "native_posix":
        return f"/tmp/tachyon_thesis_native_{workload}.dat"
    if backend == "ramfs_direct":
        return f"/dev/shm/tachyon_thesis_ramfs_{workload}.dat"
    return f"/tachyon/tachyon_thesis_{workload}.dat"


def remove_if_exists(path: str) -> None:
    try:
        os.remove(path)
    except FileNotFoundError:
        pass
    except OSError:
        pass


def run_single(
    repo_root: pathlib.Path,
    bench_bin: pathlib.Path,
    backend: str,
    workload: str,
    total_bytes: int,
    seed: int,
) -> ResultRow:
    timestamp = dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    path = workload_path(backend, workload)
    remove_if_exists(path)

    worker_proc: Optional[subprocess.Popen] = None
    worker_log = repo_root / "build" / f"thesis_worker_{backend}_{workload}.log"
    error = ""

    try:
        if backend == "tachyon":
            cleanup_environment(repo_root)
            worker_proc = start_worker(repo_root, worker_log)
            if worker_proc.poll() is not None:
                error = f"worker exited early with code {worker_proc.returncode}"
                return ResultRow(
                    timestamp,
                    backend,
                    workload,
                    total_bytes,
                    None,
                    None,
                    None,
                    None,
                    "failed",
                    error,
                )

            cmd = [
                str(repo_root / "run_shim.sh"),
                str(bench_bin),
                path,
                workload,
                str(total_bytes),
                str(seed),
            ]
        else:
            cmd = [
                str(bench_bin),
                path,
                workload,
                str(total_bytes),
                str(seed),
            ]

        proc = run_cmd(cmd, cwd=repo_root)
        parsed = parse_result_line(proc.stdout)
        if proc.returncode != 0:
            error = (
                f"exit_code={proc.returncode}; stdout={proc.stdout[-400:]}; stderr={proc.stderr[-400:]}"
            )
            return ResultRow(
                timestamp,
                backend,
                workload,
                total_bytes,
                None,
                None,
                None,
                None,
                "failed",
                error,
            )
        if not parsed:
            error = f"missing RESULT line; stdout={proc.stdout[-400:]}"
            return ResultRow(
                timestamp,
                backend,
                workload,
                total_bytes,
                None,
                None,
                None,
                None,
                "failed",
                error,
            )

        return ResultRow(
            timestamp_utc=timestamp,
            backend=backend,
            workload=workload,
            total_bytes=total_bytes,
            elapsed_seconds=float(parsed["elapsed_seconds"]),
            transfer_bytes=int(parsed["transfer_bytes"]),
            throughput_mib_per_s=float(parsed["throughput_mib_per_s"]),
            checksum=int(parsed["checksum"]),
            status="ok",
            error="",
        )
    except Exception as exc:  # pylint: disable=broad-except
        return ResultRow(
            timestamp,
            backend,
            workload,
            total_bytes,
            None,
            None,
            None,
            None,
            "failed",
            str(exc),
        )
    finally:
        if worker_proc is not None:
            stop_worker(worker_proc)


def write_csv(output_path: pathlib.Path, rows: List[ResultRow]) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", newline="") as fp:
        writer = csv.writer(fp)
        writer.writerow(
            [
                "timestamp_utc",
                "backend",
                "workload",
                "total_bytes",
                "elapsed_seconds",
                "transfer_bytes",
                "throughput_mib_per_s",
                "checksum",
                "status",
                "error",
            ]
        )
        for r in rows:
            writer.writerow(
                [
                    r.timestamp_utc,
                    r.backend,
                    r.workload,
                    r.total_bytes,
                    "" if r.elapsed_seconds is None else f"{r.elapsed_seconds:.6f}",
                    "" if r.transfer_bytes is None else str(r.transfer_bytes),
                    "" if r.throughput_mib_per_s is None else f"{r.throughput_mib_per_s:.6f}",
                    "" if r.checksum is None else str(r.checksum),
                    r.status,
                    r.error,
                ]
            )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run thesis final benchmark matrix (sequential/random64k/mixed x native/ramfs/tachyon)."
    )
    parser.add_argument(
        "--total-bytes",
        type=int,
        default=512 * 1024 * 1024,
        help="Logical workload size per run (default: 512MiB).",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=20260226,
        help="Random seed for random/mixed workloads.",
    )
    parser.add_argument(
        "--bench-bin",
        default="build/tests/thesis_io_workload",
        help="Path to thesis workload benchmark binary.",
    )
    parser.add_argument(
        "--output",
        default="tests/benchmarks/thesis_final_results.csv",
        help="CSV output path.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    repo_root = pathlib.Path(__file__).resolve().parents[2]
    bench_bin = (repo_root / args.bench_bin).resolve()
    output_path = (repo_root / args.output).resolve()

    if not bench_bin.exists():
        print(f"Error: benchmark binary not found: {bench_bin}", file=sys.stderr)
        return 1
    if args.total_bytes <= 0:
        print("Error: --total-bytes must be > 0", file=sys.stderr)
        return 1

    rows: List[ResultRow] = []
    for workload in WORKLOADS:
        for backend in BACKENDS:
            print(f"[run] backend={backend} workload={workload} total_bytes={args.total_bytes}")
            row = run_single(
                repo_root=repo_root,
                bench_bin=bench_bin,
                backend=backend,
                workload=workload,
                total_bytes=args.total_bytes,
                seed=args.seed,
            )
            rows.append(row)
            if row.status == "ok":
                print(
                    f"[ok] backend={backend} workload={workload} "
                    f"throughput={row.throughput_mib_per_s:.3f} MiB/s elapsed={row.elapsed_seconds:.3f}s"
                )
            else:
                print(f"[failed] backend={backend} workload={workload} error={row.error}", file=sys.stderr)

    write_csv(output_path, rows)
    print(f"Results written to: {output_path}")

    failed = [r for r in rows if r.status != "ok"]
    return 2 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
