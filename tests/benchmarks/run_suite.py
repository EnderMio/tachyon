#!/usr/bin/env python3
"""
Tachyon benchmark suite:
- Runs demo_large_file repeatedly to reach a 10 GiB total transfer.
- Collects per-iteration latency and throughput.
- Uses `perf stat` to collect cycles and context-switches.
- Optional noisy-neighbor mode with background CPU and I/O stressors.
"""

from __future__ import annotations

import argparse
import csv
import math
import multiprocessing as mp
import os
import pathlib
import random
import shutil
import signal
import subprocess
import sys
import time
from dataclasses import dataclass
from typing import Dict, List, Sequence, Tuple


DEMO_FILE_SIZE_BYTES = 10 * 1024 * 1024  # demo_large_file.cpp writes 10 MiB per run
DEFAULT_TOTAL_BYTES = 10 * 1024 * 1024 * 1024  # 10 GiB
NOISY_IO_WORKERS = 4
NOISY_CPU_WORKERS = 4


@dataclass
class ModeResult:
    mode: str
    iterations: int
    total_bytes: int
    total_seconds: float
    throughput_mib_s: float
    latency_p50_ms: float
    latency_p95_ms: float
    latency_p99_ms: float
    cycles_total: float
    cycles_per_byte: float
    context_switches_total: float


def percentile(values: Sequence[float], q: float) -> float:
    if not values:
        return float("nan")
    if q <= 0.0:
        return float(values[0])
    if q >= 1.0:
        return float(values[-1])
    pos = (len(values) - 1) * q
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return float(values[lo])
    frac = pos - lo
    return float(values[lo] * (1.0 - frac) + values[hi] * frac)


def parse_perf_metrics(perf_text: str) -> Dict[str, float]:
    metrics: Dict[str, float] = {}
    for line in perf_text.splitlines():
        if not line:
            continue
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 3:
            continue
        value_raw = parts[0]
        event = parts[2]
        if event not in ("cycles", "context-switches"):
            continue
        if value_raw in ("<not counted>", "<not supported>"):
            continue
        value_clean = value_raw.replace(" ", "")
        try:
            metrics[event] = float(value_clean)
        except ValueError:
            continue
    return metrics


def io_stressor(worker_id: int, stop_event: mp.Event) -> None:
    path = f"/tmp/tachyon_noise_io_{os.getpid()}_{worker_id}.bin"
    file_size = 256 * 1024 * 1024
    chunk_size = 1024 * 1024
    buf = os.urandom(chunk_size)
    rng = random.Random(0xABCDEF + worker_id)
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_TRUNC, 0o644)
    try:
        os.ftruncate(fd, file_size)
        ops = 0
        while not stop_event.is_set():
            offset = rng.randrange(0, file_size - chunk_size + 1, 4096)
            os.lseek(fd, offset, os.SEEK_SET)
            os.write(fd, buf)
            read_len = 64 * 1024
            roff = rng.randrange(0, file_size - read_len + 1, 4096)
            os.lseek(fd, roff, os.SEEK_SET)
            os.read(fd, read_len)
            ops += 1
            if ops % 32 == 0:
                os.fsync(fd)
    finally:
        try:
            os.close(fd)
        except OSError:
            pass
        try:
            os.remove(path)
        except OSError:
            pass


def cpu_stressor(worker_id: int, stop_event: mp.Event) -> None:
    _ = worker_id
    x = 0.0
    while not stop_event.is_set():
        for i in range(1, 50000):
            x += math.sqrt(i % 9973)
    # Prevent optimization/elision
    if x < 0:
        print(x)


def start_noisy_neighbors() -> Tuple[mp.Event, List[mp.Process]]:
    stop_event = mp.Event()
    processes: List[mp.Process] = []
    for i in range(NOISY_IO_WORKERS):
        p = mp.Process(target=io_stressor, args=(i, stop_event), daemon=True)
        p.start()
        processes.append(p)
    for i in range(NOISY_CPU_WORKERS):
        p = mp.Process(target=cpu_stressor, args=(i, stop_event), daemon=True)
        p.start()
        processes.append(p)
    return stop_event, processes


def stop_noisy_neighbors(stop_event: mp.Event, processes: List[mp.Process]) -> None:
    stop_event.set()
    for p in processes:
        p.join(timeout=2.0)
    for p in processes:
        if p.is_alive():
            p.terminate()
    for p in processes:
        p.join(timeout=1.0)


def run_cmd(cmd: Sequence[str], cwd: pathlib.Path, check: bool = True) -> subprocess.CompletedProcess:
    proc = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True)
    if check and proc.returncode != 0:
        raise RuntimeError(
            f"Command failed: {' '.join(cmd)}\nstdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
        )
    return proc


def cleanup_environment(repo_root: pathlib.Path) -> None:
    run_cmd(["rm", "-f", "/dev/shm/tachyon_shm_pool"], cwd=repo_root, check=False)
    run_cmd(["pkill", "-9", "tachyon_worker"], cwd=repo_root, check=False)


def start_worker(repo_root: pathlib.Path, worker_log: pathlib.Path) -> subprocess.Popen:
    log_fp = worker_log.open("w")
    proc = subprocess.Popen(
        [str(repo_root / "run_worker.sh")],
        cwd=str(repo_root),
        stdout=log_fp,
        stderr=subprocess.STDOUT,
        preexec_fn=os.setsid,
    )
    # Attach handle so caller can close later.
    proc._tachyon_log_fp = log_fp  # type: ignore[attr-defined]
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


def run_single_iteration(
    repo_root: pathlib.Path,
    shim_script: pathlib.Path,
    demo_bin: pathlib.Path,
    mode_name: str,
    iter_idx: int,
) -> Tuple[float, float, float]:
    filename = f"/tachyon/bench_large_{mode_name}_{iter_idx:05d}.dat"
    cmd = [
        "perf",
        "stat",
        "-x,",
        "-e",
        "cycles,context-switches",
        "--",
        str(shim_script),
        str(demo_bin),
        filename,
    ]
    t0 = time.perf_counter()
    proc = subprocess.run(cmd, cwd=str(repo_root), capture_output=True, text=True)
    elapsed = time.perf_counter() - t0
    if proc.returncode != 0:
        raise RuntimeError(
            "Iteration failed\n"
            f"cmd: {' '.join(cmd)}\n"
            f"stdout:\n{proc.stdout}\n"
            f"stderr:\n{proc.stderr}"
        )
    metrics = parse_perf_metrics(proc.stderr)
    cycles = metrics.get("cycles", 0.0)
    context_switches = metrics.get("context-switches", 0.0)
    return elapsed, cycles, context_switches


def run_mode(
    repo_root: pathlib.Path,
    demo_bin: pathlib.Path,
    mode_name: str,
    iterations: int,
    noisy: bool,
) -> ModeResult:
    shim_script = repo_root / "run_shim.sh"
    worker_log = repo_root / f"build/bench_worker_{mode_name}.log"

    cleanup_environment(repo_root)
    worker_proc = start_worker(repo_root, worker_log)
    time.sleep(1.0)

    stop_event = None
    stressors: List[mp.Process] = []
    if noisy:
        stop_event, stressors = start_noisy_neighbors()

    latencies: List[float] = []
    cycles_total = 0.0
    context_switches_total = 0.0
    total_bytes = iterations * DEMO_FILE_SIZE_BYTES

    try:
        for i in range(iterations):
            elapsed, cycles, context_switches = run_single_iteration(
                repo_root=repo_root,
                shim_script=shim_script,
                demo_bin=demo_bin,
                mode_name=mode_name,
                iter_idx=i,
            )
            latencies.append(elapsed)
            cycles_total += cycles
            context_switches_total += context_switches
            if (i + 1) % 32 == 0 or (i + 1) == iterations:
                print(f"[{mode_name}] progress: {i + 1}/{iterations}")
    finally:
        if stop_event is not None:
            stop_noisy_neighbors(stop_event, stressors)
        stop_worker(worker_proc)

    latencies_sorted = sorted(latencies)
    total_seconds = sum(latencies)
    throughput_mib_s = (total_bytes / (1024.0 * 1024.0)) / total_seconds if total_seconds > 0 else float("nan")

    return ModeResult(
        mode=mode_name,
        iterations=iterations,
        total_bytes=total_bytes,
        total_seconds=total_seconds,
        throughput_mib_s=throughput_mib_s,
        latency_p50_ms=percentile(latencies_sorted, 0.50) * 1000.0,
        latency_p95_ms=percentile(latencies_sorted, 0.95) * 1000.0,
        latency_p99_ms=percentile(latencies_sorted, 0.99) * 1000.0,
        cycles_total=cycles_total,
        cycles_per_byte=(cycles_total / total_bytes) if total_bytes > 0 else float("nan"),
        context_switches_total=context_switches_total,
    )


def write_csv(path: pathlib.Path, rows: Sequence[ModeResult]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as fp:
        writer = csv.writer(fp)
        writer.writerow(
            [
                "mode",
                "iterations",
                "total_bytes",
                "total_seconds",
                "throughput_mib_per_s",
                "latency_p50_ms",
                "latency_p95_ms",
                "latency_p99_ms",
                "cycles_total",
                "cycles_per_byte",
                "context_switches_total",
            ]
        )
        for r in rows:
            writer.writerow(
                [
                    r.mode,
                    r.iterations,
                    r.total_bytes,
                    f"{r.total_seconds:.6f}",
                    f"{r.throughput_mib_s:.6f}",
                    f"{r.latency_p50_ms:.6f}",
                    f"{r.latency_p95_ms:.6f}",
                    f"{r.latency_p99_ms:.6f}",
                    f"{r.cycles_total:.0f}",
                    f"{r.cycles_per_byte:.8f}",
                    f"{r.context_switches_total:.0f}",
                ]
            )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run Tachyon baseline/noisy benchmark suite.")
    parser.add_argument(
        "--mode",
        choices=["baseline", "noisy", "both"],
        default="baseline",
        help="Benchmark mode to run.",
    )
    parser.add_argument(
        "--total-bytes",
        type=int,
        default=DEFAULT_TOTAL_BYTES,
        help="Total bytes to transfer using repeated demo_large_file runs (default: 10GiB).",
    )
    parser.add_argument(
        "--output",
        default="tests/benchmarks/results_suite.csv",
        help="CSV output path.",
    )
    parser.add_argument(
        "--demo-bin",
        default="build/tests/demo_large_file",
        help="Path to demo_large_file binary.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    repo_root = pathlib.Path(__file__).resolve().parents[2]
    demo_bin = (repo_root / args.demo_bin).resolve()
    output_csv = (repo_root / args.output).resolve()

    if shutil.which("perf") is None:
        print("Error: perf not found in PATH.", file=sys.stderr)
        return 1

    if not demo_bin.exists():
        print(f"Error: demo binary not found: {demo_bin}", file=sys.stderr)
        return 1

    if args.total_bytes <= 0:
        print("Error: --total-bytes must be > 0", file=sys.stderr)
        return 1

    iterations = (args.total_bytes + DEMO_FILE_SIZE_BYTES - 1) // DEMO_FILE_SIZE_BYTES
    if iterations <= 0:
        print("Error: computed iterations is invalid.", file=sys.stderr)
        return 1

    print(f"Repo root: {repo_root}")
    print(f"Demo bin : {demo_bin}")
    print(f"Target   : {args.total_bytes} bytes ({iterations} iterations x {DEMO_FILE_SIZE_BYTES} bytes)")

    rows: List[ModeResult] = []
    if args.mode in ("baseline", "both"):
        print("[baseline] starting...")
        rows.append(run_mode(repo_root, demo_bin, "baseline", iterations, noisy=False))
    if args.mode in ("noisy", "both"):
        print("[noisy] starting...")
        rows.append(run_mode(repo_root, demo_bin, "noisy", iterations, noisy=True))

    write_csv(output_csv, rows)
    print(f"Results written to: {output_csv}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
