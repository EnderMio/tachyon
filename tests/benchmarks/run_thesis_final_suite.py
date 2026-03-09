#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import os
import pathlib
import shlex
import signal
import subprocess
import sys
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence


WORKLOADS = ("sequential", "random64k", "mixed")
BACKENDS = ("native_posix", "ramfs_direct", "tachyon")
DEFAULT_OUTPUT_ROOT = pathlib.Path("tests/benchmarks/runs")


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


@dataclass
class RunArtifacts:
    run_id: str
    output_dir: pathlib.Path
    result_csv: pathlib.Path
    manifest_path: pathlib.Path
    decision_path: pathlib.Path
    env_summary_path: pathlib.Path
    logs_dir: pathlib.Path
    legacy_output_csv: Optional[pathlib.Path]


def utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0)


def utc_iso(ts: Optional[dt.datetime] = None) -> str:
    actual = ts or utc_now()
    return actual.isoformat().replace("+00:00", "Z")


def default_run_id(ts: dt.datetime) -> str:
    return f"thesis-suite-{ts.strftime('%Y%m%dT%H%M%SZ')}"


def shell_join(parts: Sequence[str]) -> str:
    return " ".join(shlex.quote(part) for part in parts)


def resolve_path(repo_root: pathlib.Path, raw_path: str) -> pathlib.Path:
    path = pathlib.Path(raw_path).expanduser()
    if not path.is_absolute():
        path = repo_root / path
    return path.resolve()


def build_artifacts(repo_root: pathlib.Path, args: argparse.Namespace, run_id: str) -> RunArtifacts:
    if args.output_dir:
        output_dir = resolve_path(repo_root, args.output_dir)
    else:
        output_dir = (repo_root / DEFAULT_OUTPUT_ROOT / run_id).resolve()

    result_csv = output_dir / "results.csv"
    legacy_output_csv = resolve_path(repo_root, args.output) if args.output else None
    return RunArtifacts(
        run_id=run_id,
        output_dir=output_dir,
        result_csv=result_csv,
        manifest_path=output_dir / "manifest.json",
        decision_path=output_dir / "decision.out",
        env_summary_path=output_dir / "env_summary.json",
        logs_dir=output_dir / "logs",
        legacy_output_csv=legacy_output_csv,
    )


def ensure_run_layout(artifacts: RunArtifacts) -> None:
    artifacts.output_dir.mkdir(parents=True, exist_ok=True)
    artifacts.logs_dir.mkdir(parents=True, exist_ok=True)


def selected_environment() -> Dict[str, Any]:
    include_keys = ["HOME", "PATH", "PYTHONPATH", "PWD", "SHELL", "USER", "VIRTUAL_ENV"]
    summary: Dict[str, Any] = {key: os.environ[key] for key in include_keys if key in os.environ}
    tachyon_env = {key: value for key, value in os.environ.items() if key.startswith("TACHYON_")}
    if tachyon_env:
        summary["tachyon"] = tachyon_env
    return summary


def write_json(path: pathlib.Path, payload: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")


def write_env_summary(
    path: pathlib.Path,
    args: argparse.Namespace,
    repo_root: pathlib.Path,
    artifacts: RunArtifacts,
    mode: str,
) -> None:
    payload = {
        "run_id": artifacts.run_id,
        "mode": mode,
        "argv": sys.argv,
        "cwd": os.getcwd(),
        "repo_root": str(repo_root),
        "python_executable": sys.executable,
        "python_version": sys.version,
        "bench_entry": str(resolve_path(repo_root, args.bench_bin)),
        "legacy_output_csv": None if artifacts.legacy_output_csv is None else str(artifacts.legacy_output_csv),
        "result_csv": str(artifacts.result_csv),
        "output_dir": str(artifacts.output_dir),
        "environment": selected_environment(),
    }
    write_json(path, payload)


def cleanup_environment(repo_root: pathlib.Path) -> None:
    run_cmd(["rm", "-f", "/dev/shm/tachyon_shm_pool"], cwd=repo_root)
    run_cmd(["pkill", "-9", "tachyon_worker"], cwd=repo_root)


def run_cmd(
    cmd: Sequence[str],
    cwd: pathlib.Path,
    env: Optional[Dict[str, str]] = None,
    check: bool = False,
) -> subprocess.CompletedProcess:
    proc = subprocess.run(
        list(cmd),
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
    )
    if check and proc.returncode != 0:
        raise RuntimeError(
            f"Command failed ({proc.returncode}): {shell_join(cmd)}\n"
            f"stdout:\n{proc.stdout}\n"
            f"stderr:\n{proc.stderr}"
        )
    return proc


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


def planned_cases() -> List[Dict[str, str]]:
    return [{"backend": backend, "workload": workload} for workload in WORKLOADS for backend in BACKENDS]


def case_log_stem(backend: str, workload: str) -> str:
    return f"{backend}_{workload}"


def write_case_log(log_path: pathlib.Path, content: str) -> None:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.write_text(content)


def run_single(
    repo_root: pathlib.Path,
    bench_bin: pathlib.Path,
    backend: str,
    workload: str,
    total_bytes: int,
    seed: int,
    logs_dir: pathlib.Path,
) -> ResultRow:
    timestamp = utc_iso()
    path = workload_path(backend, workload)
    remove_if_exists(path)

    worker_proc: Optional[subprocess.Popen] = None
    log_stem = case_log_stem(backend, workload)
    worker_log = logs_dir / f"{log_stem}.worker.log"
    stdout_log = logs_dir / f"{log_stem}.stdout.log"
    stderr_log = logs_dir / f"{log_stem}.stderr.log"
    command_log = logs_dir / f"{log_stem}.command.txt"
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

        write_case_log(command_log, shell_join(cmd) + "\n")
        proc = run_cmd(cmd, cwd=repo_root)
        write_case_log(stdout_log, proc.stdout)
        write_case_log(stderr_log, proc.stderr)

        parsed = parse_result_line(proc.stdout)
        if proc.returncode != 0:
            error = f"exit_code={proc.returncode}; stdout={proc.stdout[-400:]}; stderr={proc.stderr[-400:]}"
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
        write_case_log(stderr_log, f"{exc}\n")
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


def build_dry_run_rows(total_bytes: int) -> List[ResultRow]:
    rows: List[ResultRow] = []
    for case in planned_cases():
        rows.append(
            ResultRow(
                timestamp_utc=utc_iso(),
                backend=case["backend"],
                workload=case["workload"],
                total_bytes=total_bytes,
                elapsed_seconds=None,
                transfer_bytes=None,
                throughput_mib_per_s=None,
                checksum=None,
                status="dry_run",
                error="planned_only",
            )
        )
    return rows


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
        for row in rows:
            writer.writerow(
                [
                    row.timestamp_utc,
                    row.backend,
                    row.workload,
                    row.total_bytes,
                    "" if row.elapsed_seconds is None else f"{row.elapsed_seconds:.6f}",
                    "" if row.transfer_bytes is None else str(row.transfer_bytes),
                    "" if row.throughput_mib_per_s is None else f"{row.throughput_mib_per_s:.6f}",
                    "" if row.checksum is None else str(row.checksum),
                    row.status,
                    row.error,
                ]
            )


def maybe_write_legacy_csv(output_path: Optional[pathlib.Path], rows: List[ResultRow], canonical_csv: pathlib.Path) -> None:
    if output_path is None:
        return
    if output_path.resolve() == canonical_csv.resolve():
        return
    write_csv(output_path, rows)


def write_manifest(
    path: pathlib.Path,
    artifacts: RunArtifacts,
    args: argparse.Namespace,
    bench_bin: pathlib.Path,
    mode: str,
    started_at: str,
    ended_at: str,
    status: str,
    exit_code: int,
    rows: List[ResultRow],
) -> None:
    payload = {
        "run_id": artifacts.run_id,
        "mode": mode,
        "status": status,
        "started_at_utc": started_at,
        "ended_at_utc": ended_at,
        "command_line": shell_join(sys.argv),
        "cwd": os.getcwd(),
        "output_dir": str(artifacts.output_dir),
        "result_csv": str(artifacts.result_csv),
        "legacy_output_csv": None if artifacts.legacy_output_csv is None else str(artifacts.legacy_output_csv),
        "manifest_path": str(path),
        "env_summary_path": str(artifacts.env_summary_path),
        "logs_dir": str(artifacts.logs_dir),
        "total_bytes": args.total_bytes,
        "seed": args.seed,
        "bench_bin": str(bench_bin),
        "bench_bin_exists": bench_bin.exists(),
        "backends": list(BACKENDS),
        "workloads": list(WORKLOADS),
        "planned_cases": planned_cases(),
        "total_cases": len(rows),
        "failed_cases": sum(1 for row in rows if row.status == "failed"),
        "exit_code": exit_code,
    }
    write_json(path, payload)


def write_decision(
    path: pathlib.Path,
    artifacts: RunArtifacts,
    total_cases: int,
    failed_cases: int,
    mode: str,
    status: str,
) -> None:
    lines = [
        f"THESIS_SUITE_RUN_ID={artifacts.run_id}",
        f"THESIS_SUITE_OUTPUT_DIR={artifacts.output_dir}",
        f"THESIS_SUITE_RESULT_CSV={artifacts.result_csv}",
        f"THESIS_SUITE_TOTAL_CASES={total_cases}",
        f"THESIS_SUITE_FAILED_CASES={failed_cases}",
        f"THESIS_SUITE_MODE={mode}",
        f"THESIS_SUITE_STATUS={status}",
    ]
    path.write_text("\n".join(lines) + "\n")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Run thesis final benchmark matrix and emit run-level artifacts "
            "(results.csv, manifest.json, decision.out, env_summary.json, logs/)."
        )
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
        help="Optional legacy CSV copy path in addition to <output-dir>/results.csv.",
    )
    parser.add_argument(
        "--output-dir",
        help="Explicit run artifact directory. Defaults to tests/benchmarks/runs/<run_id>.",
    )
    parser.add_argument(
        "--run-id",
        help="Stable run identifier to record in manifest/decision outputs.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Create the run artifact contract without executing the benchmark binary or tachyon_worker.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    repo_root = pathlib.Path(__file__).resolve().parents[2]

    if args.total_bytes <= 0:
        print("Error: --total-bytes must be > 0", file=sys.stderr)
        return 1

    started_at_dt = utc_now()
    artifacts = build_artifacts(repo_root, args, args.run_id or default_run_id(started_at_dt))
    bench_bin = resolve_path(repo_root, args.bench_bin)
    mode = "DRY_RUN" if args.dry_run else "EXECUTION"

    ensure_run_layout(artifacts)
    write_env_summary(artifacts.env_summary_path, args, repo_root, artifacts, mode)

    rows: List[ResultRow] = []
    status = "FAILED"
    exit_code = 1

    try:
        if args.dry_run:
            rows = build_dry_run_rows(args.total_bytes)
            plan_log = artifacts.logs_dir / "dry_run_plan.log"
            plan_lines = [
                f"run_id={artifacts.run_id}",
                f"mode={mode}",
                f"bench_bin={bench_bin}",
                f"total_bytes={args.total_bytes}",
                f"seed={args.seed}",
            ]
            plan_lines.extend(
                f"planned_case backend={case['backend']} workload={case['workload']}" for case in planned_cases()
            )
            write_case_log(plan_log, "\n".join(plan_lines) + "\n")
            print(f"[dry-run] run_id={artifacts.run_id} output_dir={artifacts.output_dir}")
            status = "DRY_RUN_READY"
            exit_code = 0
        else:
            if not bench_bin.exists():
                print(f"Error: benchmark binary not found: {bench_bin}", file=sys.stderr)
                rows = [
                    ResultRow(
                        timestamp_utc=utc_iso(),
                        backend="<setup>",
                        workload="<setup>",
                        total_bytes=args.total_bytes,
                        elapsed_seconds=None,
                        transfer_bytes=None,
                        throughput_mib_per_s=None,
                        checksum=None,
                        status="failed",
                        error=f"benchmark binary not found: {bench_bin}",
                    )
                ]
                status = "FAILED"
                exit_code = 1
            else:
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
                            logs_dir=artifacts.logs_dir,
                        )
                        rows.append(row)
                        if row.status == "ok":
                            print(
                                f"[ok] backend={backend} workload={workload} "
                                f"throughput={row.throughput_mib_per_s:.3f} MiB/s elapsed={row.elapsed_seconds:.3f}s"
                            )
                        else:
                            print(
                                f"[failed] backend={backend} workload={workload} error={row.error}",
                                file=sys.stderr,
                            )

                failed_rows = [row for row in rows if row.status != "ok"]
                status = "FAILED" if failed_rows else "SUCCESS"
                exit_code = 2 if failed_rows else 0
    finally:
        ended_at = utc_iso()
        write_csv(artifacts.result_csv, rows)
        maybe_write_legacy_csv(artifacts.legacy_output_csv, rows, artifacts.result_csv)
        write_manifest(
            artifacts.manifest_path,
            artifacts,
            args,
            bench_bin,
            mode,
            utc_iso(started_at_dt),
            ended_at,
            status,
            exit_code,
            rows,
        )
        write_decision(
            artifacts.decision_path,
            artifacts,
            total_cases=len(rows),
            failed_cases=sum(1 for row in rows if row.status == "failed"),
            mode=mode,
            status=status,
        )

    print(f"Results written to: {artifacts.result_csv}")
    if artifacts.legacy_output_csv is not None and artifacts.legacy_output_csv != artifacts.result_csv:
        print(f"Legacy CSV copy written to: {artifacts.legacy_output_csv}")
    print(f"Manifest written to: {artifacts.manifest_path}")
    print(f"Decision written to: {artifacts.decision_path}")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
