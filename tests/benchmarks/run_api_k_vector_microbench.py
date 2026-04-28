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
import shutil
import signal
import subprocess
import time
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence


API_NAMES: Sequence[str] = (
    "open",
    "open64",
    "read",
    "write",
    "lseek",
    "lseek64",
    "close",
    "fsync",
    "fdatasync",
    "unlink",
    "unlinkat",
    "remove",
    "access",
    "fstat",
    "fstat64",
    "stat",
)

DEFAULT_BACKENDS: Sequence[str] = ("native_posix", "shm_only")
DEFAULT_CASES: Sequence[str] = (
    "write",
    "read",
    "lseek",
    "lseek64",
    "fstat",
    "fstat64",
    "fsync",
    "fdatasync",
    "open_only",
    "open64_only",
    "close_only",
    "stat",
    "access",
    "unlink",
    "unlinkat",
    "remove",
    "write_lseek_alternating",
)
SUPPORTED_CASES: Sequence[str] = tuple(list(DEFAULT_CASES) + ["mixed_w2_like"])
DEFAULT_ANALYSIS = "none"
SUPPORTED_ANALYSES: Sequence[str] = ("none", "alternating_write_lseek")
DEFAULT_OUTPUT_ROOT = pathlib.Path("tests/benchmarks/runs")
DEFAULT_DATA_ROOT = pathlib.Path("/var/tmp/tachyon-api-k-vector")
DEFAULT_ITERATIONS = 10000
DEFAULT_QUICK_ITERATIONS = 16
DEFAULT_BYTES_PER_OP = 4096
DEFAULT_ALIGNMENT = 4096
DEFAULT_WARMUP_MODE = "cold"
DEFAULT_TACHYON_MAX_FILES = 32768
SUPPORTED_WARMUP_MODES: Sequence[str] = ("cold", "logical_4k")


@dataclass(frozen=True)
class FitResult:
    api_names: List[str]
    coefficients_us: Dict[str, float]
    residual_sum_squares: float
    solver: str
    rank: int


@dataclass(frozen=True)
class RunPaths:
    output_dir: pathlib.Path
    raw_samples_csv: pathlib.Path
    api_latency_samples_csv: pathlib.Path
    k_vector_csv: pathlib.Path
    fit_summary_json: pathlib.Path
    analysis_json: pathlib.Path
    logs_dir: pathlib.Path
    raw_json_dir: pathlib.Path
    data_root: pathlib.Path


@dataclass(frozen=True)
class BuildArtifacts:
    build_dir: pathlib.Path
    worker_bin: pathlib.Path
    shim_lib: pathlib.Path


def diff_cost_us(total_us: float, baseline_us: float, iterations: int) -> float:
    if iterations <= 0:
        raise ValueError("iterations must be positive")
    return (float(total_us) - float(baseline_us)) / float(iterations)


def _matrix_from_rows(rows: Sequence[Mapping[str, Any]], api_names: Sequence[str]) -> tuple[List[List[float]], List[float]]:
    matrix: List[List[float]] = []
    vector: List[float] = []
    for row in rows:
        counts = row.get("api_counts")
        if not isinstance(counts, Mapping):
            raise ValueError("row missing api_counts mapping")
        matrix.append([float(counts.get(api_name, 0.0) or 0.0) for api_name in api_names])
        vector.append(float(row.get("net_us", 0.0) or 0.0))
    if not matrix:
        raise ValueError("at least one row is required")
    return matrix, vector


def _residual_sum_squares(matrix: Sequence[Sequence[float]], vector: Sequence[float], coeffs: Sequence[float]) -> float:
    total = 0.0
    for row, target in zip(matrix, vector):
        predicted = sum(value * coeff for value, coeff in zip(row, coeffs))
        residual = target - predicted
        total += residual * residual
    return total


def _coordinate_descent_nnls(
    matrix: Sequence[Sequence[float]],
    vector: Sequence[float],
    dimensions: int,
    max_iter: int = 10000,
    tolerance: float = 1e-12,
) -> List[float]:
    coeffs = [0.0] * dimensions
    column_norms = [
        sum(row[index] * row[index] for row in matrix)
        for index in range(dimensions)
    ]
    for _ in range(max_iter):
        max_delta = 0.0
        for index in range(dimensions):
            norm = column_norms[index]
            if norm <= 0.0:
                continue
            residual_dot = 0.0
            for row, target in zip(matrix, vector):
                predicted_without_column = sum(
                    row[col] * coeffs[col]
                    for col in range(dimensions)
                    if col != index
                )
                residual_dot += row[index] * (target - predicted_without_column)
            next_value = max(0.0, residual_dot / norm)
            max_delta = max(max_delta, abs(next_value - coeffs[index]))
            coeffs[index] = next_value
        if max_delta < tolerance:
            break
    return coeffs


def fit_k_vector(rows: Sequence[Mapping[str, Any]], api_names: Sequence[str] = API_NAMES) -> FitResult:
    selected_apis = list(api_names)
    matrix, vector = _matrix_from_rows(rows, selected_apis)
    coeffs: List[float]
    solver: str
    rank = min(len(matrix), len(selected_apis))
    try:
        import scipy.optimize  # type: ignore

        coeff_array, _ = scipy.optimize.nnls(matrix, vector)
        coeffs = [float(value) for value in coeff_array]
        solver = "scipy.optimize.nnls"
    except Exception:
        try:
            import numpy as np  # type: ignore

            coeff_array, _, computed_rank, _ = np.linalg.lstsq(
                np.array(matrix, dtype=float),
                np.array(vector, dtype=float),
                rcond=None,
            )
            coeffs = [max(0.0, float(value)) for value in coeff_array]
            rank = int(computed_rank)
            solver = "numpy.linalg.lstsq_clipped"
        except Exception:
            coeffs = _coordinate_descent_nnls(matrix, vector, len(selected_apis))
            solver = "coordinate_descent_nnls"
    return FitResult(
        api_names=selected_apis,
        coefficients_us={api_name: coeffs[index] for index, api_name in enumerate(selected_apis)},
        residual_sum_squares=_residual_sum_squares(matrix, vector, coeffs),
        solver=solver,
        rank=rank,
    )


def utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def default_run_id() -> str:
    return utc_now().strftime("api-k-vector-%Y%m%dT%H%M%SZ")


def resolve_path(repo_root: pathlib.Path, raw: pathlib.Path) -> pathlib.Path:
    expanded = raw.expanduser()
    if expanded.is_absolute():
        return expanded
    return (repo_root / expanded).resolve()


def sanitize_token(value: str) -> str:
    cleaned = []
    for ch in value:
        if ch.isalnum():
            cleaned.append(ch)
        else:
            cleaned.append("_")
    token = "".join(cleaned).strip("_")
    while "__" in token:
        token = token.replace("__", "_")
    return token or "default"


def build_artifacts_from_bench_bin(bench_bin: pathlib.Path) -> BuildArtifacts:
    build_dir = bench_bin.resolve().parents[1]
    return BuildArtifacts(
        build_dir=build_dir,
        worker_bin=build_dir / "src" / "tachyon_worker",
        shim_lib=build_dir / "src" / "libtachyon_shim.so",
    )


def read_cmake_build_type(build_dir: pathlib.Path) -> str:
    cache_path = build_dir / "CMakeCache.txt"
    if not cache_path.exists():
        return ""
    for line in cache_path.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("CMAKE_BUILD_TYPE:"):
            _key, _sep, value = line.partition("=")
            return value.strip()
    return ""


def build_run_paths(
    repo_root: pathlib.Path,
    output_root: pathlib.Path,
    data_root: pathlib.Path,
    run_id: str,
) -> RunPaths:
    output_base = resolve_path(repo_root, output_root)
    output_dir = output_base / run_id
    return RunPaths(
        output_dir=output_dir,
        raw_samples_csv=output_dir / "raw_samples.csv",
        api_latency_samples_csv=output_dir / "api_latency_samples.csv",
        k_vector_csv=output_dir / "k_vector.csv",
        fit_summary_json=output_dir / "fit_summary.json",
        analysis_json=output_dir / "analysis.json",
        logs_dir=output_dir / "logs",
        raw_json_dir=output_dir / "raw_json",
        data_root=data_root.expanduser() / run_id,
    )


def parse_csv_list(raw: str, supported: Sequence[str], label: str) -> List[str]:
    supported_set = set(supported)
    result: List[str] = []
    seen = set()
    for token in raw.split(","):
        value = token.strip()
        if not value:
            continue
        if value not in supported_set:
            raise argparse.ArgumentTypeError(
                f"Unsupported {label} '{value}'. Expected one of: {', '.join(supported)}"
            )
        if value not in seen:
            seen.add(value)
            result.append(value)
    if not result:
        raise argparse.ArgumentTypeError(f"At least one {label} must be selected")
    return result


def parse_backends(raw: str) -> List[str]:
    return parse_csv_list(raw, DEFAULT_BACKENDS, "backend")


def parse_cases(raw: str) -> List[str]:
    return parse_csv_list(raw, SUPPORTED_CASES, "case")


def parse_analysis(raw: str) -> str:
    values = parse_csv_list(raw, SUPPORTED_ANALYSES, "analysis")
    if len(values) != 1:
        raise argparse.ArgumentTypeError("exactly one analysis mode must be selected")
    return values[0]


def backend_env(
    backend: str,
    run_id: str,
    case_name: str,
    build_dir: pathlib.Path,
    base_env: Optional[Mapping[str, str]] = None,
    tachyon_max_files: Optional[int] = None,
) -> Dict[str, str]:
    if backend not in DEFAULT_BACKENDS:
        raise ValueError(f"unsupported backend: {backend}")
    env = dict(os.environ if base_env is None else base_env)
    if backend == "shm_only":
        env["TACHYON_BUILD_DIR"] = str(build_dir)
        env["TACHYON_PERSISTENCE_MODE"] = "shm_only"
        env["TACHYON_SHM_NAME"] = f"tachyon_api_k_vector_{sanitize_token(run_id)}_{sanitize_token(case_name)}"
        env["TACHYON_MANIFEST_JOURNAL_PATH"] = env.get(
            "TACHYON_MANIFEST_JOURNAL_PATH",
            str(pathlib.Path("/var/tmp") / f"tachyon_manifest_journal_{sanitize_token(env['TACHYON_SHM_NAME'])}.bin"),
        )
        env["TACHYON_PAGE_SIZE"] = env.get("TACHYON_PAGE_SIZE", str(4 * 1024 * 1024))
        env["TACHYON_POOL_SIZE"] = env.get("TACHYON_POOL_SIZE", str(1024 * 1024 * 1024))
        env["TACHYON_MAX_FILES"] = env.get(
            "TACHYON_MAX_FILES",
            str(tachyon_max_files or DEFAULT_TACHYON_MAX_FILES),
        )
        env["TACHYON_PREFIX"] = env.get("TACHYON_PREFIX", "/tachyon/")
        env.pop("LD_PRELOAD", None)
    return env


def shim_command_env(env: Mapping[str, str], shim_lib: pathlib.Path) -> Dict[str, str]:
    command_env = dict(env)
    command_env["LD_PRELOAD"] = str(shim_lib)
    return command_env


def shm_object_path(env: Mapping[str, str]) -> Optional[pathlib.Path]:
    name = env.get("TACHYON_SHM_NAME")
    if not name:
        return None
    return pathlib.Path("/dev/shm") / name.lstrip("/")


def cleanup_shm(env: Mapping[str, str]) -> None:
    path = shm_object_path(env)
    if path is None:
        pass
    else:
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        except OSError:
            pass

    journal_path_raw = env.get("TACHYON_MANIFEST_JOURNAL_PATH")
    if journal_path_raw:
        journal_path = pathlib.Path(journal_path_raw)
        for candidate in (journal_path, pathlib.Path(str(journal_path) + ".payload")):
            try:
                candidate.unlink()
            except FileNotFoundError:
                pass
            except OSError:
                pass


def build_command(
    repo_root: pathlib.Path,
    bench_bin: pathlib.Path,
    backend: str,
    case_name: str,
    data_path: pathlib.Path,
    json_out: pathlib.Path,
    iterations: int,
    bytes_per_op: int,
    alignment: int,
    warmup_mode: str = DEFAULT_WARMUP_MODE,
    sample_out: Optional[pathlib.Path] = None,
) -> List[str]:
    command = [
        str(bench_bin),
        "--case",
        case_name,
        "--path",
        str(data_path),
        "--iterations",
        str(iterations),
        "--bytes-per-op",
        str(bytes_per_op),
        "--alignment",
        str(alignment),
        "--warmup-mode",
        warmup_mode,
        "--json-out",
        str(json_out),
    ]
    if sample_out is not None:
        command.extend(["--samples-out", str(sample_out)])
    if backend == "native_posix":
        return command
    if backend == "shm_only":
        return command
    raise ValueError(f"unsupported backend: {backend}")


def data_path_for_case(paths: RunPaths, backend: str, case_name: str) -> pathlib.Path:
    if backend == "shm_only":
        return pathlib.Path("/tachyon") / f"api_k_vector_{sanitize_token(case_name)}.dat"
    return paths.data_root / backend / f"api_k_vector_{sanitize_token(case_name)}.dat"


def ensure_data_parent(paths: RunPaths, backend: str, data_path: pathlib.Path) -> None:
    if backend == "shm_only" and str(data_path).startswith("/tachyon/"):
        return
    data_path.parent.mkdir(parents=True, exist_ok=True)


def normalize_raw_record(backend: str, raw: Mapping[str, Any]) -> Dict[str, Any]:
    iterations = int(raw["iterations"])
    baseline_us = float(raw["baseline_us"])
    measured_us = float(raw["measured_us"])
    net_us = measured_us - baseline_us
    return {
        "backend": backend,
        "case": str(raw["case"]),
        "iterations": iterations,
        "bytes_per_op": int(raw.get("bytes_per_op", 0) or 0),
        "alignment_bytes": int(raw.get("alignment_bytes", 0) or 0),
        "warmup_mode": str(raw.get("warmup_mode", DEFAULT_WARMUP_MODE) or DEFAULT_WARMUP_MODE),
        "warmup_bytes": int(raw.get("warmup_bytes", 0) or 0),
        "warmup_step_bytes": int(raw.get("warmup_step_bytes", 0) or 0),
        "warmup_us": float(raw.get("warmup_us", 0.0) or 0.0),
        "baseline_us": baseline_us,
        "measured_us": measured_us,
        "net_us": net_us,
        "unit_us": diff_cost_us(measured_us, baseline_us, iterations),
        "api_counts": dict(raw.get("api_counts", {})),
    }


def normalize_latency_sample_rows(
    *,
    backend: str,
    case_name: str,
    run_id: str,
    warmup_mode: str,
    raw_rows: Sequence[Mapping[str, Any]],
) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for row in raw_rows:
        api = str(row.get("api") or "").strip()
        if not api:
            continue
        rows.append(
            {
                "backend": backend,
                "api": api,
                "case": case_name,
                "run_id": run_id,
                "warmup_mode": warmup_mode,
                "sample_index": int(row.get("sample_index", 0) or 0),
                "latency_us": float(row.get("latency_us", 0.0) or 0.0),
            }
        )
    return rows


def read_cpu_governors(cpu_root: pathlib.Path = pathlib.Path("/sys/devices/system/cpu")) -> Dict[str, Any]:
    governors: Dict[str, int] = {}
    for governor_path in sorted(cpu_root.glob("cpu[0-9]*/cpufreq/scaling_governor")):
        try:
            governor = governor_path.read_text(encoding="utf-8").strip()
        except OSError:
            continue
        if not governor:
            continue
        governors[governor] = governors.get(governor, 0) + 1
    non_performance = sorted(name for name in governors if name != "performance")
    warning = ""
    if non_performance:
        warning = "non_performance_governor:" + ",".join(non_performance)
    return {
        "observed": 1 if governors else 0,
        "governors": governors,
        "governor_warning": warning,
    }


def write_raw_samples_csv(path: pathlib.Path, rows: Sequence[Mapping[str, Any]], api_names: Sequence[str] = API_NAMES) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = [
        "backend",
        "case",
        "iterations",
        "bytes_per_op",
        "alignment_bytes",
        "warmup_mode",
        "warmup_bytes",
        "warmup_step_bytes",
        "warmup_us",
        "baseline_us",
        "measured_us",
        "net_us",
        "unit_us",
        *[f"count_{api_name}" for api_name in api_names],
    ]
    with path.open("w", newline="", encoding="utf-8") as fp:
        writer = csv.DictWriter(fp, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            counts = row.get("api_counts", {})
            output = {field: row.get(field, "") for field in fields}
            if isinstance(counts, Mapping):
                for api_name in api_names:
                    output[f"count_{api_name}"] = counts.get(api_name, 0)
            writer.writerow(output)


def read_api_latency_samples_csv(path: pathlib.Path) -> List[Dict[str, str]]:
    if not path.is_file():
        return []
    with path.open("r", newline="", encoding="utf-8") as fp:
        return list(csv.DictReader(fp))


def write_api_latency_samples_csv(path: pathlib.Path, rows: Sequence[Mapping[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = ["backend", "api", "case", "run_id", "warmup_mode", "sample_index", "latency_us"]
    with path.open("w", newline="", encoding="utf-8") as fp:
        writer = csv.DictWriter(fp, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            output = {field: row.get(field, "") for field in fields}
            if output.get("latency_us") not in ("", None):
                output["latency_us"] = f"{float(output['latency_us']):.9f}"
            writer.writerow(output)


def write_k_vector_csv(path: pathlib.Path, backend_results: Mapping[str, FitResult]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fp:
        writer = csv.DictWriter(fp, fieldnames=["backend", "api", "k_us"])
        writer.writeheader()
        for backend, result in sorted(backend_results.items()):
            for api_name in result.api_names:
                writer.writerow(
                    {
                        "backend": backend,
                        "api": api_name,
                        "k_us": f"{result.coefficients_us[api_name]:.9f}",
                    }
                )


def write_fit_summary_json(path: pathlib.Path, summary: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def finite_or_zero(value: float) -> float:
    return value if math.isfinite(value) else 0.0


def load_json(path: pathlib.Path) -> Dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def start_worker(worker_bin: pathlib.Path, env: Mapping[str, str], log_path: pathlib.Path) -> subprocess.Popen[str]:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_fp = log_path.open("w", encoding="utf-8")
    proc = subprocess.Popen(
        [str(worker_bin)],
        cwd=str(worker_bin.parents[1]),
        env=dict(env),
        stdout=log_fp,
        stderr=subprocess.STDOUT,
        text=True,
    )
    setattr(proc, "_tachyon_log_fp", log_fp)
    time.sleep(1.0)
    return proc


def close_worker_log(proc: subprocess.Popen[str]) -> None:
    log_fp = getattr(proc, "_tachyon_log_fp", None)
    if log_fp is not None:
        log_fp.close()


def stop_worker(proc: subprocess.Popen[str]) -> None:
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=10)
    close_worker_log(proc)


def run_case(
    repo_root: pathlib.Path,
    bench_bin: pathlib.Path,
    artifacts: BuildArtifacts,
    paths: RunPaths,
    run_id: str,
    backend: str,
    case_name: str,
    iterations: int,
    bytes_per_op: int,
    alignment: int,
    warmup_mode: str,
    collect_latency_samples: bool = False,
    tachyon_max_files: Optional[int] = None,
) -> Dict[str, Any]:
    case_token = f"{backend}_{case_name}"
    env = backend_env(backend, run_id, case_name, artifacts.build_dir, tachyon_max_files=tachyon_max_files)
    json_out = paths.raw_json_dir / f"{case_token}.json"
    sample_out = paths.raw_json_dir / f"{case_token}.samples.csv" if collect_latency_samples else None
    data_path = data_path_for_case(paths, backend, case_name)
    ensure_data_parent(paths, backend, data_path)
    json_out.parent.mkdir(parents=True, exist_ok=True)
    paths.logs_dir.mkdir(parents=True, exist_ok=True)
    cleanup_shm(env)

    worker_proc: Optional[subprocess.Popen[str]] = None
    if backend == "shm_only":
        worker_proc = start_worker(artifacts.worker_bin, env, paths.logs_dir / f"{case_token}.worker.log")
        if worker_proc.poll() is not None:
            close_worker_log(worker_proc)
            raise RuntimeError(f"worker exited early for {case_token}: {worker_proc.returncode}")

    command = build_command(
        repo_root=repo_root,
        bench_bin=bench_bin,
        backend=backend,
        case_name=case_name,
        data_path=data_path,
        json_out=json_out,
        iterations=iterations,
        bytes_per_op=bytes_per_op,
        alignment=alignment,
        warmup_mode=warmup_mode,
        sample_out=sample_out,
    )
    command_log = paths.logs_dir / f"{case_token}.command.txt"
    stdout_log = paths.logs_dir / f"{case_token}.stdout.log"
    stderr_log = paths.logs_dir / f"{case_token}.stderr.log"
    command_log.write_text(shlex.join(command) + "\n", encoding="utf-8")
    try:
        command_env = shim_command_env(env, artifacts.shim_lib) if backend == "shm_only" else env
        proc = subprocess.run(
            command,
            cwd=str(repo_root),
            env=command_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
        )
        stdout_log.write_text(proc.stdout, encoding="utf-8")
        stderr_log.write_text(proc.stderr, encoding="utf-8")
        if proc.returncode != 0:
            raise RuntimeError(f"{case_token} failed with rc={proc.returncode}; see {stderr_log}")
        row = normalize_raw_record(backend, load_json(json_out))
        if sample_out is not None:
            row["_api_latency_samples"] = normalize_latency_sample_rows(
                backend=backend,
                case_name=case_name,
                run_id=run_id,
                warmup_mode=warmup_mode,
                raw_rows=read_api_latency_samples_csv(sample_out),
            )
        return row
    finally:
        if worker_proc is not None:
            stop_worker(worker_proc)
        cleanup_shm(env)


def group_rows_by_backend(rows: Sequence[Mapping[str, Any]]) -> Dict[str, List[Mapping[str, Any]]]:
    grouped: Dict[str, List[Mapping[str, Any]]] = {}
    for row in rows:
        backend = str(row.get("backend", ""))
        grouped.setdefault(backend, []).append(row)
    return grouped


def _row_for_case(rows: Sequence[Mapping[str, Any]], case_name: str) -> Mapping[str, Any]:
    for row in rows:
        if str(row.get("case", "")) == case_name:
            return row
    raise ValueError(f"missing case row: {case_name}")


def summarize_alternating_write_lseek_analysis(rows: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    grouped = group_rows_by_backend(rows)
    summary: Dict[str, Any] = {
        "schema_version": 1,
        "analysis": "alternating_write_lseek",
        "backends": {},
    }
    for backend, backend_rows in grouped.items():
        write_row = _row_for_case(backend_rows, "write")
        lseek_row = _row_for_case(backend_rows, "lseek")
        alternating_row = _row_for_case(backend_rows, "write_lseek_alternating")
        linear_sum = float(write_row["unit_us"]) + float(lseek_row["unit_us"])
        measured = float(alternating_row["unit_us"])
        nonlinear_penalty = measured - linear_sum
        summary["backends"][backend] = {
            "linear_sum_us_per_pair": linear_sum,
            "measured_us_per_pair": measured,
            "nonlinear_penalty_us_per_pair": nonlinear_penalty,
            "absolute_penalty_us": abs(nonlinear_penalty),
            "penalty_ratio": (measured / linear_sum) if linear_sum != 0.0 else 0.0,
            "pair_iterations": int(alternating_row.get("iterations", 0) or 0),
        }
    return summary


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Measure and fit fd-path POSIX API k-vector coefficients for native_posix and Tachyon shm_only."
    )
    parser.add_argument("--bench-bin", default="build/tests/api_k_vector_microbench")
    parser.add_argument("--backends", type=parse_backends, default=list(DEFAULT_BACKENDS))
    parser.add_argument("--cases", type=parse_cases, default=list(DEFAULT_CASES))
    parser.add_argument("--iterations", type=int, default=DEFAULT_ITERATIONS)
    parser.add_argument("--quick", action="store_true", help="Use a tiny iteration count for smoke validation.")
    parser.add_argument("--bytes-per-op", type=int, default=DEFAULT_BYTES_PER_OP)
    parser.add_argument("--alignment", type=int, default=DEFAULT_ALIGNMENT)
    parser.add_argument("--tachyon-max-files", type=int, default=DEFAULT_TACHYON_MAX_FILES)
    parser.add_argument("--warmup-mode", choices=SUPPORTED_WARMUP_MODES, default=DEFAULT_WARMUP_MODE)
    parser.add_argument("--analysis", type=parse_analysis, default=DEFAULT_ANALYSIS)
    parser.add_argument("--data-root", type=pathlib.Path, default=DEFAULT_DATA_ROOT)
    parser.add_argument("--output-root", type=pathlib.Path, default=DEFAULT_OUTPUT_ROOT)
    parser.add_argument("--output-dir", type=pathlib.Path)
    parser.add_argument("--run-id", default="")
    parser.add_argument(
        "--collect-latency-samples",
        action="store_true",
        help="Collect per-operation latency samples as an auxiliary artifact. Disabled by default because it adds Clock::now() calls to the measured loop.",
    )
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    repo_root = pathlib.Path(__file__).resolve().parents[2]
    run_id = args.run_id or default_run_id()
    iterations = DEFAULT_QUICK_ITERATIONS if args.quick else args.iterations
    if iterations <= 0:
        raise ValueError("iterations must be positive")
    if args.bytes_per_op <= 0 or args.alignment <= 0:
        raise ValueError("bytes-per-op and alignment must be positive")
    if args.tachyon_max_files <= 0:
        raise ValueError("tachyon-max-files must be positive")

    paths = build_run_paths(
        repo_root=repo_root,
        output_root=args.output_root,
        data_root=args.data_root,
        run_id=run_id,
    )
    if args.output_dir is not None:
        output_dir = resolve_path(repo_root, args.output_dir)
        paths = RunPaths(
            output_dir=output_dir,
            raw_samples_csv=output_dir / "raw_samples.csv",
            api_latency_samples_csv=output_dir / "api_latency_samples.csv",
            k_vector_csv=output_dir / "k_vector.csv",
            fit_summary_json=output_dir / "fit_summary.json",
            analysis_json=output_dir / "analysis.json",
            logs_dir=output_dir / "logs",
            raw_json_dir=output_dir / "raw_json",
            data_root=paths.data_root,
        )
    bench_bin = resolve_path(repo_root, pathlib.Path(args.bench_bin))
    if not bench_bin.exists():
        raise FileNotFoundError(f"benchmark binary not found: {bench_bin}")
    artifacts = build_artifacts_from_bench_bin(bench_bin)
    if "shm_only" in args.backends:
        if not artifacts.worker_bin.exists():
            raise FileNotFoundError(f"worker binary not found: {artifacts.worker_bin}")
        if not artifacts.shim_lib.exists():
            raise FileNotFoundError(f"shim library not found: {artifacts.shim_lib}")
    paths.output_dir.mkdir(parents=True, exist_ok=True)
    paths.data_root.mkdir(parents=True, exist_ok=True)

    governor_summary = read_cpu_governors()
    rows: List[Dict[str, Any]] = []
    latency_rows: List[Dict[str, Any]] = []
    for backend in args.backends:
        for case_name in args.cases:
            row = run_case(
                repo_root=repo_root,
                bench_bin=bench_bin,
                artifacts=artifacts,
                paths=paths,
                run_id=run_id,
                backend=backend,
                case_name=case_name,
                iterations=iterations,
                bytes_per_op=args.bytes_per_op,
                alignment=args.alignment,
                warmup_mode=args.warmup_mode,
                tachyon_max_files=args.tachyon_max_files,
                collect_latency_samples=args.collect_latency_samples,
            )
            latency_rows.extend(row.pop("_api_latency_samples", []))
            rows.append(row)

    grouped = group_rows_by_backend(rows)
    fits = {backend: fit_k_vector(backend_rows, API_NAMES) for backend, backend_rows in grouped.items()}
    write_raw_samples_csv(paths.raw_samples_csv, rows, API_NAMES)
    if args.collect_latency_samples:
        write_api_latency_samples_csv(paths.api_latency_samples_csv, latency_rows)
    write_k_vector_csv(paths.k_vector_csv, fits)
    write_fit_summary_json(
        paths.fit_summary_json,
        {
            "schema_version": 1,
            "run_id": run_id,
            "iterations": iterations,
            "build_type": read_cmake_build_type(artifacts.build_dir),
            "bytes_per_op": args.bytes_per_op,
            "alignment_bytes": args.alignment,
            "tachyon_max_files": args.tachyon_max_files,
            "warmup_mode": args.warmup_mode,
            "collect_latency_samples": bool(args.collect_latency_samples),
            "backends": list(args.backends),
            "cases": list(args.cases),
            "api_names": list(API_NAMES),
            "paths": {
                "output_dir": str(paths.output_dir),
                "data_root": str(paths.data_root),
                "raw_samples_csv": str(paths.raw_samples_csv),
                "api_latency_samples_csv": str(paths.api_latency_samples_csv),
                "k_vector_csv": str(paths.k_vector_csv),
                "build_dir": str(artifacts.build_dir),
                "worker_bin": str(artifacts.worker_bin),
                "shim_lib": str(artifacts.shim_lib),
            },
            "cpu_governors": governor_summary,
            "fits": {
                backend: {
                    "solver": result.solver,
                    "rank": result.rank,
                    "rows": len(grouped[backend]),
                    "columns": len(result.api_names),
                    "residual_sum_squares": result.residual_sum_squares,
                    "coefficients_us": result.coefficients_us,
                }
                for backend, result in fits.items()
            },
        },
    )
    if args.analysis == "alternating_write_lseek":
        write_fit_summary_json(
            paths.analysis_json,
            summarize_alternating_write_lseek_analysis(rows),
        )
    print(f"API k-vector artifacts written to {paths.output_dir}")
    if governor_summary.get("governor_warning"):
        print(f"WARNING: {governor_summary['governor_warning']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
