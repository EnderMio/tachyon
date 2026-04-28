#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import math
import os
import pathlib
import shlex
import statistics
import subprocess
import sys
from dataclasses import dataclass
from typing import Any, Dict, List, Mapping, Optional, Sequence

import run_api_k_vector_microbench as kbench
from run_thesis_final_suite import W2_SMALL_RANDOM_SEEK_WORKLOAD, workload_path


DEFAULT_WORKLOAD = W2_SMALL_RANDOM_SEEK_WORKLOAD
DEFAULT_BACKENDS: Sequence[str] = ("native_posix", "shm_only")
DEFAULT_OUTPUT_ROOT = pathlib.Path("tests/benchmarks/runs")
DEFAULT_REPEAT = 5
DEFAULT_TOTAL_BYTES = 512 * 1024 * 1024
DEFAULT_SEED = 20260226
DEFAULT_FSYNC_INTERVAL_OPS = 1_000_000_000
DEFAULT_SKIP_FINAL_FSYNC = True
DEFAULT_PERF_EVENTS: Sequence[str] = (
    "context-switches",
    "branches",
    "branch-misses",
    "L1-dcache-loads",
    "L1-dcache-load-misses",
    "LLC-load-misses",
    "cycles",
    "instructions",
    "page-faults",
)
SUPPORTED_NORMALIZATIONS: Sequence[str] = ("per_run", "per_write_op", "per_mib_written")
MIB_BYTES = 1024 * 1024
ANALYSIS_METRIC_ALIASES: Mapping[str, str] = {
    "context-switches": "context_switches",
    "branch-misses": "branch_misses",
    "L1-dcache-load-misses": "l1d_load_misses",
}


@dataclass(frozen=True)
class RunPaths:
    output_dir: pathlib.Path
    results_csv: pathlib.Path
    aggregate_summary_json: pathlib.Path
    analysis_json: pathlib.Path
    manifest_json: pathlib.Path
    logs_dir: pathlib.Path
    perf_raw_dir: pathlib.Path


def utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def utc_iso(ts: Optional[dt.datetime] = None) -> str:
    actual = ts or utc_now()
    return actual.isoformat().replace("+00:00", "Z")


def default_run_id() -> str:
    return utc_now().strftime("w2-perf-stat-%Y%m%dT%H%M%SZ")


def resolve_path(repo_root: pathlib.Path, raw: pathlib.Path) -> pathlib.Path:
    expanded = raw.expanduser()
    if expanded.is_absolute():
        return expanded
    return (repo_root / expanded).resolve()


def shell_join(parts: Sequence[str]) -> str:
    return " ".join(shlex.quote(part) for part in parts)


def build_run_paths(repo_root: pathlib.Path, output_root: pathlib.Path, run_id: str) -> RunPaths:
    output_dir = resolve_path(repo_root, output_root) / run_id
    return RunPaths(
        output_dir=output_dir,
        results_csv=output_dir / "results.csv",
        aggregate_summary_json=output_dir / "aggregate_summary.json",
        analysis_json=output_dir / "analysis.json",
        manifest_json=output_dir / "manifest.json",
        logs_dir=output_dir / "logs",
        perf_raw_dir=output_dir / "perf_raw",
    )


def parse_csv_list(raw: str, supported: Sequence[str], label: str) -> List[str]:
    supported_set = set(supported)
    values: List[str] = []
    seen = set()
    for token in raw.split(","):
        candidate = token.strip()
        if not candidate:
            continue
        if candidate not in supported_set:
            raise argparse.ArgumentTypeError(
                f"Unsupported {label} '{candidate}'. Expected one of: {', '.join(supported)}"
            )
        if candidate not in seen:
            seen.add(candidate)
            values.append(candidate)
    if not values:
        raise argparse.ArgumentTypeError(f"At least one {label} must be selected")
    return values


def parse_backends(raw: str) -> List[str]:
    return parse_csv_list(raw, DEFAULT_BACKENDS, "backend")


def parse_normalizations(raw: str) -> List[str]:
    return parse_csv_list(raw, SUPPORTED_NORMALIZATIONS, "normalization")


def build_perf_command(
    perf_output_path: pathlib.Path,
    app_command: Sequence[str],
    events: Sequence[str] = DEFAULT_PERF_EVENTS,
) -> List[str]:
    return [
        "perf",
        "stat",
        "--no-big-num",
        "-x,",
        "--output",
        str(perf_output_path),
        "-e",
        ",".join(events),
        "--",
        *app_command,
    ]


def canonicalize_perf_event_name(raw_event: str, expected_events: Sequence[str]) -> Optional[str]:
    event = raw_event.strip()
    expected = set(expected_events)
    if event in expected:
        return event
    if "/" not in event:
        return None
    fields = [field for field in event.split("/") if field]
    if len(fields) < 2:
        return None
    candidate = "/".join(fields[1:])
    if candidate in expected:
        return candidate
    return None


def parse_perf_metrics(perf_text: str, expected_events: Sequence[str] = DEFAULT_PERF_EVENTS) -> Dict[str, float]:
    metrics: Dict[str, float] = {}
    for line in perf_text.splitlines():
        if not line:
            continue
        parts = [part.strip() for part in line.split(",")]
        if len(parts) < 3:
            continue
        raw_value = parts[0]
        event = canonicalize_perf_event_name(parts[2], expected_events)
        if event is None:
            continue
        if raw_value in ("<not counted>", "<not supported>", "<scaled>"):
            continue
        try:
            value = float(raw_value.replace(" ", ""))
        except ValueError:
            continue
        metrics[event] = metrics.get(event, 0.0) + value
    return metrics


def parse_result_line(stdout: str) -> Optional[Dict[str, str]]:
    for line in stdout.splitlines():
        line = line.strip()
        if not line.startswith("RESULT "):
            continue
        parsed: Dict[str, str] = {}
        for token in line.split()[1:]:
            if "=" not in token:
                continue
            key, value = token.split("=", 1)
            parsed[key] = value
        if parsed:
            return parsed
    return None


def optional_int(parsed: Mapping[str, str], key: str) -> Optional[int]:
    value = parsed.get(key)
    if value in (None, ""):
        return None
    return int(value)


def optional_float(parsed: Mapping[str, str], key: str) -> Optional[float]:
    value = parsed.get(key)
    if value in (None, ""):
        return None
    return float(value)


def remove_if_exists(path: pathlib.Path) -> None:
    try:
        path.unlink()
    except FileNotFoundError:
        pass
    except OSError:
        pass


def excerpt_nonempty_lines(text: str, limit: int = 3) -> str:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return " | ".join(lines[:limit])


def normalize_metric_value(value: float, normalization: str, row: Mapping[str, Any]) -> Optional[float]:
    if normalization == "per_run":
        return float(value)
    if normalization == "per_write_op":
        write_ops = int(row.get("write_ops", 0) or 0)
        if write_ops <= 0:
            return None
        return float(value) / float(write_ops)
    if normalization == "per_mib_written":
        total_bytes = int(row.get("total_bytes", 0) or 0)
        if total_bytes <= 0:
            return None
        return float(value) / (float(total_bytes) / float(MIB_BYTES))
    raise ValueError(f"unsupported normalization: {normalization}")


def percentile_value(values: Sequence[float], percentile: float) -> float:
    if not values:
        raise ValueError("percentile_value requires at least one sample")
    if len(values) == 1:
        return float(values[0])
    ordered = sorted(float(value) for value in values)
    bounded = min(100.0, max(0.0, percentile))
    rank = (bounded / 100.0) * float(len(ordered) - 1)
    lower_index = int(math.floor(rank))
    upper_index = int(math.ceil(rank))
    lower_value = ordered[lower_index]
    upper_value = ordered[upper_index]
    if lower_index == upper_index:
        return lower_value
    alpha = rank - float(lower_index)
    return lower_value + (upper_value - lower_value) * alpha


def summarize_values(values: Sequence[float]) -> Optional[Dict[str, Any]]:
    if not values:
        return None
    ordered = [float(value) for value in values]
    return {
        "count": len(ordered),
        "min": min(ordered),
        "max": max(ordered),
        "mean": statistics.fmean(ordered),
        "median": statistics.median(ordered),
        "stddev": 0.0 if len(ordered) < 2 else statistics.stdev(ordered),
        "p95": None if len(ordered) < 2 else percentile_value(ordered, 95.0),
    }


def build_aggregate_summary(
    rows: Sequence[Mapping[str, Any]],
    run_id: str,
    repeat: int,
    backends: Sequence[str],
    normalizations: Sequence[str],
) -> Dict[str, Any]:
    groups: List[Dict[str, Any]] = []
    for backend in backends:
        backend_rows = [row for row in rows if row.get("backend") == backend]
        measured_ok_rows = [row for row in backend_rows if row.get("status") == "ok"]
        for normalization in normalizations:
            metrics: Dict[str, Any] = {}
            for event in DEFAULT_PERF_EVENTS:
                normalized_values = []
                for row in measured_ok_rows:
                    raw_value = row.get(event)
                    if raw_value is None:
                        continue
                    normalized = normalize_metric_value(float(raw_value), normalization, row)
                    if normalized is None:
                        continue
                    normalized_values.append(normalized)
                summary = summarize_values(normalized_values)
                if summary is not None:
                    metrics[event] = summary
            groups.append(
                {
                    "backend": backend,
                    "normalization": normalization,
                    "measured_rows": len(backend_rows),
                    "measured_ok_rows": len(measured_ok_rows),
                    "measured_failed_rows": len(backend_rows) - len(measured_ok_rows),
                    "metrics": metrics,
                }
            )
    return {
        "schema_version": 1,
        "suite": "w2_perf_stat",
        "run_id": run_id,
        "workload": DEFAULT_WORKLOAD,
        "repeat": repeat,
        "total_bytes": DEFAULT_TOTAL_BYTES,
        "seed": DEFAULT_SEED,
        "fsync_interval_ops": DEFAULT_FSYNC_INTERVAL_OPS,
        "skip_final_fsync": DEFAULT_SKIP_FINAL_FSYNC,
        "groups": groups,
    }


def _aggregate_group(
    aggregate_summary: Mapping[str, Any],
    backend: str,
    normalization: str,
) -> Mapping[str, Any]:
    for group in aggregate_summary.get("groups", []):
        if group.get("backend") == backend and group.get("normalization", "per_run") == normalization:
            return group
    raise ValueError(f"missing aggregate group backend={backend} normalization={normalization}")


def _metric_mean(group: Mapping[str, Any], event: str) -> Optional[float]:
    metrics = group.get("metrics", {})
    event_summary = metrics.get(event)
    if not isinstance(event_summary, Mapping):
        return None
    mean_value = event_summary.get("mean")
    if mean_value is None:
        return None
    return float(mean_value)


def build_analysis(aggregate_summary: Mapping[str, Any], normalization: str) -> Dict[str, Any]:
    native_group = _aggregate_group(aggregate_summary, "native_posix", normalization)
    shm_group = _aggregate_group(aggregate_summary, "shm_only", normalization)
    payload: Dict[str, Any] = {
        "schema_version": 1,
        "analysis": "w2_perf_stat_delta",
        "normalization": normalization,
    }
    for event, alias in ANALYSIS_METRIC_ALIASES.items():
        native_mean = _metric_mean(native_group, event)
        shm_mean = _metric_mean(shm_group, event)
        payload[f"native_{alias}"] = native_mean
        payload[f"shm_only_{alias}"] = shm_mean
        payload[f"delta_{alias}"] = None if native_mean is None or shm_mean is None else native_mean - shm_mean
        payload[f"ratio_{alias}"] = None if shm_mean in (None, 0.0) or native_mean is None else native_mean / shm_mean
    return payload


def write_json(path: pathlib.Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def write_results_csv(path: pathlib.Path, rows: Sequence[Mapping[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = [
        "timestamp_utc",
        "backend",
        "repeat_index",
        "workload",
        "total_bytes",
        "seed",
        "fsync_interval_ops",
        "skip_final_fsync",
        "status",
        "error",
        "elapsed_seconds",
        "write_ops",
        "read_ops",
        "op_count",
        *DEFAULT_PERF_EVENTS,
        "perf_raw_path",
        "stdout_log",
        "stderr_log",
        "command_log",
        "worker_log",
    ]
    with path.open("w", newline="", encoding="utf-8") as fp:
        writer = csv.DictWriter(fp, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({field: row.get(field, "") for field in fields})


def build_app_command(bench_bin: pathlib.Path, backend: str) -> List[str]:
    command = [
        str(bench_bin),
        workload_path(backend, DEFAULT_WORKLOAD),
        DEFAULT_WORKLOAD,
        str(DEFAULT_TOTAL_BYTES),
        str(DEFAULT_SEED),
        "--fsync-interval-ops",
        str(DEFAULT_FSYNC_INTERVAL_OPS),
    ]
    if DEFAULT_SKIP_FINAL_FSYNC:
        command.append("--skip-final-fsync")
    return command


def run_sample(
    repo_root: pathlib.Path,
    bench_bin: pathlib.Path,
    artifacts: kbench.BuildArtifacts,
    paths: RunPaths,
    run_id: str,
    backend: str,
    repeat_index: int,
) -> Dict[str, Any]:
    token = f"{backend}_run{repeat_index:02d}"
    data_path = pathlib.Path(workload_path(backend, DEFAULT_WORKLOAD))
    if backend == "native_posix":
        data_path.parent.mkdir(parents=True, exist_ok=True)
    remove_if_exists(data_path)

    perf_output_path = paths.perf_raw_dir / f"{token}.perf.csv"
    stdout_log = paths.logs_dir / f"{token}.stdout.log"
    stderr_log = paths.logs_dir / f"{token}.stderr.log"
    command_log = paths.logs_dir / f"{token}.command.txt"
    worker_log = paths.logs_dir / f"{token}.worker.log"

    env: Optional[Dict[str, str]] = None
    worker_proc: Optional[subprocess.Popen[str]] = None
    try:
        if backend == "shm_only":
            env = kbench.backend_env(backend, run_id, token, artifacts.build_dir)
            kbench.cleanup_shm(env)
            worker_proc = kbench.start_worker(artifacts.worker_bin, env, worker_log)
            if worker_proc.poll() is not None:
                raise RuntimeError(f"worker exited early for {token} with rc={worker_proc.returncode}")
            env = kbench.shim_command_env(env, artifacts.shim_lib)

        app_command = build_app_command(bench_bin, backend)
        perf_command = build_perf_command(perf_output_path=perf_output_path, app_command=app_command)
        command_log.write_text(shell_join(perf_command) + "\n", encoding="utf-8")
        proc = subprocess.run(
            perf_command,
            cwd=str(repo_root),
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        stdout_log.write_text(proc.stdout, encoding="utf-8")
        stderr_log.write_text(proc.stderr, encoding="utf-8")

        parsed = parse_result_line(proc.stdout) if proc.returncode == 0 else None
        metrics = parse_perf_metrics(perf_output_path.read_text(encoding="utf-8", errors="replace")) if perf_output_path.exists() else {}
        row: Dict[str, Any] = {
            "timestamp_utc": utc_iso(),
            "backend": backend,
            "repeat_index": repeat_index,
            "workload": DEFAULT_WORKLOAD,
            "total_bytes": DEFAULT_TOTAL_BYTES,
            "seed": DEFAULT_SEED,
            "fsync_interval_ops": DEFAULT_FSYNC_INTERVAL_OPS,
            "skip_final_fsync": int(DEFAULT_SKIP_FINAL_FSYNC),
            "status": "ok",
            "error": "",
            "elapsed_seconds": None,
            "write_ops": None,
            "read_ops": None,
            "op_count": None,
            "perf_raw_path": str(perf_output_path),
            "stdout_log": str(stdout_log),
            "stderr_log": str(stderr_log),
            "command_log": str(command_log),
            "worker_log": "" if backend != "shm_only" else str(worker_log),
        }
        for event in DEFAULT_PERF_EVENTS:
            row[event] = metrics.get(event)

        if proc.returncode != 0:
            row["status"] = "failed"
            stderr_excerpt = excerpt_nonempty_lines(proc.stderr)
            row["error"] = f"exit_code={proc.returncode}; stderr_excerpt={stderr_excerpt}"
            return row
        if parsed is None:
            row["status"] = "failed"
            stdout_excerpt = excerpt_nonempty_lines(proc.stdout)
            row["error"] = f"missing RESULT line; stdout_excerpt={stdout_excerpt}"
            return row

        row["elapsed_seconds"] = optional_float(parsed, "elapsed_seconds")
        row["write_ops"] = optional_int(parsed, "write_ops")
        row["read_ops"] = optional_int(parsed, "read_ops")
        row["op_count"] = optional_int(parsed, "op_count")
        return row
    finally:
        if worker_proc is not None:
            kbench.stop_worker(worker_proc)
        if backend == "shm_only" and env is not None:
            kbench.cleanup_shm(env)


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run W2 end-to-end perf stat validation for native_posix vs shm_only.")
    parser.add_argument("--bench-bin", default="build-perf-relwithdebinfo/tests/thesis_io_workload")
    parser.add_argument("--backends", type=parse_backends, default=list(DEFAULT_BACKENDS))
    parser.add_argument("--repeat", type=int, default=DEFAULT_REPEAT)
    parser.add_argument("--normalizations", type=parse_normalizations, default=list(SUPPORTED_NORMALIZATIONS))
    parser.add_argument("--output-root", type=pathlib.Path, default=DEFAULT_OUTPUT_ROOT)
    parser.add_argument("--output-dir", type=pathlib.Path)
    parser.add_argument("--run-id", default="")
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    if args.repeat <= 0:
        raise ValueError("repeat must be positive")

    repo_root = pathlib.Path(__file__).resolve().parents[2]
    run_id = args.run_id or default_run_id()
    paths = build_run_paths(repo_root=repo_root, output_root=args.output_root, run_id=run_id)
    if args.output_dir is not None:
        output_dir = resolve_path(repo_root, args.output_dir)
        paths = RunPaths(
            output_dir=output_dir,
            results_csv=output_dir / "results.csv",
            aggregate_summary_json=output_dir / "aggregate_summary.json",
            analysis_json=output_dir / "analysis.json",
            manifest_json=output_dir / "manifest.json",
            logs_dir=output_dir / "logs",
            perf_raw_dir=output_dir / "perf_raw",
        )

    bench_bin = resolve_path(repo_root, pathlib.Path(args.bench_bin))
    if not bench_bin.exists():
        raise FileNotFoundError(f"benchmark binary not found: {bench_bin}")

    artifacts = kbench.build_artifacts_from_bench_bin(bench_bin)
    if "shm_only" in args.backends:
        if not artifacts.worker_bin.exists():
            raise FileNotFoundError(f"worker binary not found: {artifacts.worker_bin}")
        if not artifacts.shim_lib.exists():
            raise FileNotFoundError(f"shim library not found: {artifacts.shim_lib}")

    paths.output_dir.mkdir(parents=True, exist_ok=True)
    paths.logs_dir.mkdir(parents=True, exist_ok=True)
    paths.perf_raw_dir.mkdir(parents=True, exist_ok=True)

    rows: List[Dict[str, Any]] = []
    for backend in args.backends:
        for repeat_index in range(1, args.repeat + 1):
            rows.append(
                run_sample(
                    repo_root=repo_root,
                    bench_bin=bench_bin,
                    artifacts=artifacts,
                    paths=paths,
                    run_id=run_id,
                    backend=backend,
                    repeat_index=repeat_index,
                )
            )

    aggregate_summary = build_aggregate_summary(
        rows=rows,
        run_id=run_id,
        repeat=args.repeat,
        backends=args.backends,
        normalizations=args.normalizations,
    )
    analysis_payload = {
        "schema_version": 1,
        "suite": "w2_perf_stat",
        "run_id": run_id,
        "analyses": {
            normalization: build_analysis(aggregate_summary, normalization)
            for normalization in args.normalizations
        },
    }
    manifest = {
        "schema_version": 1,
        "suite": "w2_perf_stat",
        "run_id": run_id,
        "argv": sys.argv,
        "cwd": os.getcwd(),
        "repo_root": str(repo_root),
        "bench_bin": str(bench_bin),
        "output_dir": str(paths.output_dir),
        "results_csv": str(paths.results_csv),
        "aggregate_summary_json": str(paths.aggregate_summary_json),
        "analysis_json": str(paths.analysis_json),
        "perf_raw_dir": str(paths.perf_raw_dir),
        "logs_dir": str(paths.logs_dir),
    }

    write_results_csv(paths.results_csv, rows)
    write_json(paths.aggregate_summary_json, aggregate_summary)
    write_json(paths.analysis_json, analysis_payload)
    write_json(paths.manifest_json, manifest)
    print(f"W2 perf stat artifacts written to {paths.output_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
