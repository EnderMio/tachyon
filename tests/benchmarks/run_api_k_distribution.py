#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import json
import math
import pathlib
import shutil
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence

import run_api_k_vector_microbench as kbench


DEFAULT_BATCH_SIZES: Sequence[int] = (1000, 5000, 10000)
DEFAULT_REPEATS = 30
DEFAULT_TACHYON_MAX_FILES = 32768
DEFAULT_CASES: Sequence[str] = (
    "write",
    "read",
    "lseek",
    "fstat",
    "open_only",
    "close_only",
    "unlink",
)
DEFAULT_OUTPUT_ROOT = pathlib.Path("tests/benchmarks/runs")


@dataclass(frozen=True)
class CaseFit:
    case: str
    slope_us_per_op: float
    intercept_us: float
    r2: float


def fit_line_us_per_op(rows: Sequence[Mapping[str, Any]]) -> CaseFit:
    if len(rows) < 2:
        raise ValueError("at least two batch rows are required")
    xs = [float(row["iterations"]) for row in rows]
    ys = [float(row["net_us"]) for row in rows]
    n = float(len(xs))
    mean_x = sum(xs) / n
    mean_y = sum(ys) / n
    ss_xx = sum((x - mean_x) ** 2 for x in xs)
    if ss_xx <= 0.0:
        raise ValueError("batch sizes must not all be equal")
    ss_xy = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
    slope = ss_xy / ss_xx
    intercept = mean_y - slope * mean_x
    ss_tot = sum((y - mean_y) ** 2 for y in ys)
    ss_res = sum((y - (intercept + slope * x)) ** 2 for x, y in zip(xs, ys))
    r2 = 1.0 if ss_tot <= 0.0 else max(0.0, 1.0 - ss_res / ss_tot)
    return CaseFit(str(rows[0].get("case", "")), max(0.0, slope), intercept, r2)


def _subtract(value: float, *parts: float) -> float:
    return max(0.0, value - sum(parts))


def derive_api_k_rows(
    *,
    backend: str,
    repeat_id: int,
    case_fits: Mapping[str, CaseFit],
    case_counts: Mapping[str, Mapping[str, Any]],
    batch_sizes: Sequence[int],
    run_id: str,
    warmup_mode: str,
    bytes_per_op: int,
    alignment: int,
) -> List[Dict[str, Any]]:
    fit_rows: List[Dict[str, Any]] = []
    contributing_cases: Dict[str, List[str]] = {api_name: [] for api_name in kbench.API_NAMES}
    case_r2_values: Dict[str, List[float]] = {api_name: [] for api_name in kbench.API_NAMES}
    for case_name, case_fit in case_fits.items():
        counts = case_counts.get(case_name)
        if not isinstance(counts, Mapping):
            raise ValueError(f"missing case counts: {case_name}")
        normalized_counts = {api_name: float(counts.get(api_name, 0.0) or 0.0) for api_name in kbench.API_NAMES}
        if not any(value != 0.0 for value in normalized_counts.values()):
            continue
        for api_name, value in normalized_counts.items():
            if value != 0.0:
                contributing_cases[api_name].append(case_name)
                case_r2_values[api_name].append(case_fit.r2)
        fit_rows.append(
            {
                "case": case_name,
                "net_us": case_fit.slope_us_per_op,
                "api_counts": normalized_counts,
            }
        )
    if not fit_rows:
        return []
    fit_result = kbench.fit_k_vector(fit_rows, kbench.API_NAMES)
    rows: List[Dict[str, Any]] = []
    for api, k_us in fit_result.coefficients_us.items():
        if api not in contributing_cases or not contributing_cases[api]:
            continue
        r2_values = case_r2_values.get(api, [])
        r2 = min(r2_values) if r2_values else 0.0
        rows.append(
            {
                "backend": backend,
                "api": api,
                "repeat_id": repeat_id,
                "k_us": f"{k_us:.9f}",
                "source_cases": "per_repeat_nnls",
                "contributing_cases": ",".join(sorted(set(contributing_cases[api]))),
                "estimator": "per_repeat_nnls",
                "solver": fit_result.solver,
                "fit_rank": fit_result.rank,
                "fit_residual_sum_squares": f"{fit_result.residual_sum_squares:.9f}",
                "batch_sizes": ",".join(str(size) for size in batch_sizes),
                "r2": f"{r2:.9f}",
                "run_id": run_id,
                "warmup_mode": warmup_mode,
                "bytes_per_op": bytes_per_op,
                "alignment_bytes": alignment,
            }
        )
    return rows


def parse_int_list(raw: str) -> List[int]:
    values = [int(token.strip()) for token in raw.split(",") if token.strip()]
    if not values:
        raise argparse.ArgumentTypeError("at least one integer is required")
    if any(value <= 0 for value in values):
        raise argparse.ArgumentTypeError("batch sizes must be positive")
    return values


def write_csv(path: pathlib.Path, rows: Sequence[Mapping[str, Any]], fields: Sequence[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fp:
        writer = csv.DictWriter(fp, fieldnames=list(fields), lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({field: row.get(field, "") for field in fields})


def run_distribution(args: argparse.Namespace) -> pathlib.Path:
    repo_root = pathlib.Path(__file__).resolve().parents[2]
    run_id = args.run_id or kbench.default_run_id().replace("api-k-vector", "api-k-distribution")
    output_dir = kbench.resolve_path(repo_root, args.output_root) / run_id
    output_dir.mkdir(parents=True, exist_ok=True)
    bench_bin = kbench.resolve_path(repo_root, pathlib.Path(args.bench_bin))
    if not bench_bin.exists():
        raise FileNotFoundError(f"benchmark binary not found: {bench_bin}")
    artifacts = kbench.build_artifacts_from_bench_bin(bench_bin)
    if "shm_only" in args.backends:
        if not artifacts.worker_bin.exists():
            raise FileNotFoundError(f"worker binary not found: {artifacts.worker_bin}")
        if not artifacts.shim_lib.exists():
            raise FileNotFoundError(f"shim library not found: {artifacts.shim_lib}")

    all_raw_rows: List[Dict[str, Any]] = []
    all_case_fit_rows: List[Dict[str, Any]] = []
    all_k_rows: List[Dict[str, Any]] = []
    governor_summary = kbench.read_cpu_governors()

    for backend in args.backends:
        for repeat_id in range(1, args.repeats + 1):
            case_rows: Dict[str, List[Dict[str, Any]]] = {case_name: [] for case_name in args.cases}
            case_counts: Dict[str, Dict[str, Any]] = {}
            for batch_size in args.batch_sizes:
                batch_paths = kbench.build_run_paths(
                    repo_root=repo_root,
                    output_root=output_dir / "batch_runs",
                    data_root=args.data_root,
                    run_id=f"{run_id}_{backend}_r{repeat_id:03d}_n{batch_size}",
                )
                batch_paths.output_dir.mkdir(parents=True, exist_ok=True)
                batch_paths.data_root.mkdir(parents=True, exist_ok=True)
                for case_name in args.cases:
                    row = kbench.run_case(
                        repo_root=repo_root,
                        bench_bin=bench_bin,
                        artifacts=artifacts,
                        paths=batch_paths,
                        run_id=f"{run_id}_{backend}_r{repeat_id:03d}_n{batch_size}",
                        backend=backend,
                        case_name=case_name,
                        iterations=batch_size,
                        bytes_per_op=args.bytes_per_op,
                        alignment=args.alignment,
                        warmup_mode=args.warmup_mode,
                        collect_latency_samples=False,
                        tachyon_max_files=args.tachyon_max_files,
                    )
                    row["repeat_id"] = repeat_id
                    row["batch_size"] = batch_size
                    all_raw_rows.append(row)
                    case_rows[case_name].append(row)
                    if case_name not in case_counts:
                        api_counts = row.get("api_counts", {})
                        if isinstance(api_counts, Mapping):
                            iterations = float(row.get("iterations", 0.0) or 0.0)
                            if iterations <= 0.0:
                                raise ValueError(f"invalid iterations for case counts: {case_name}")
                            case_counts[case_name] = {
                                api_name: float(api_counts.get(api_name, 0.0) or 0.0) / iterations
                                for api_name in kbench.API_NAMES
                            }
                if not args.keep_batch_runs:
                    shutil.rmtree(batch_paths.output_dir, ignore_errors=True)
                    shutil.rmtree(batch_paths.data_root, ignore_errors=True)

            case_fits: Dict[str, CaseFit] = {}
            for case_name, rows in case_rows.items():
                case_fit = fit_line_us_per_op(rows)
                case_fits[case_name] = case_fit
                all_case_fit_rows.append(
                    {
                        "backend": backend,
                        "case": case_name,
                        "repeat_id": repeat_id,
                        "slope_us_per_op": f"{case_fit.slope_us_per_op:.9f}",
                        "intercept_us": f"{case_fit.intercept_us:.9f}",
                        "r2": f"{case_fit.r2:.9f}",
                        "batch_sizes": ",".join(str(size) for size in args.batch_sizes),
                        "run_id": run_id,
                        "warmup_mode": args.warmup_mode,
                        "bytes_per_op": args.bytes_per_op,
                        "alignment_bytes": args.alignment,
                    }
                )
            all_k_rows.extend(
                derive_api_k_rows(
                    backend=backend,
                    repeat_id=repeat_id,
                    case_fits=case_fits,
                    case_counts=case_counts,
                    batch_sizes=args.batch_sizes,
                    run_id=run_id,
                    warmup_mode=args.warmup_mode,
                    bytes_per_op=args.bytes_per_op,
                    alignment=args.alignment,
                )
            )

    write_csv(
        output_dir / "batch_raw_samples.csv",
        all_raw_rows,
        [
            "backend",
            "case",
            "repeat_id",
            "batch_size",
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
        ],
    )
    write_csv(
        output_dir / "case_fit_distribution.csv",
        all_case_fit_rows,
        [
            "backend",
            "case",
            "repeat_id",
            "slope_us_per_op",
            "intercept_us",
            "r2",
            "batch_sizes",
            "run_id",
            "warmup_mode",
            "bytes_per_op",
            "alignment_bytes",
        ],
    )
    write_csv(
        output_dir / "k_distribution.csv",
        all_k_rows,
        [
            "backend",
            "api",
            "repeat_id",
            "k_us",
            "source_cases",
            "contributing_cases",
            "estimator",
            "solver",
            "fit_rank",
            "fit_residual_sum_squares",
            "batch_sizes",
            "r2",
            "run_id",
            "warmup_mode",
            "bytes_per_op",
            "alignment_bytes",
        ],
    )
    (output_dir / "fit_summary.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "run_id": run_id,
                "distribution_method": "batch_linear_fit",
                "k_estimator": "per_repeat_nnls",
                "repeats": args.repeats,
                "build_type": kbench.read_cmake_build_type(artifacts.build_dir),
                "batch_sizes": list(args.batch_sizes),
                "backends": list(args.backends),
                "cases": list(args.cases),
                "bytes_per_op": args.bytes_per_op,
                "alignment_bytes": args.alignment,
                "tachyon_max_files": args.tachyon_max_files,
                "warmup_mode": args.warmup_mode,
                "collect_latency_samples": False,
                "cpu_governors": governor_summary,
            },
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )
    return output_dir


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build batch-fitted k distribution data without per-call timing.")
    parser.add_argument("--bench-bin", default="build-perf-relwithdebinfo/tests/api_k_vector_microbench")
    parser.add_argument("--backends", type=kbench.parse_backends, default=list(kbench.DEFAULT_BACKENDS))
    parser.add_argument("--cases", type=kbench.parse_cases, default=list(DEFAULT_CASES))
    parser.add_argument("--batch-sizes", type=parse_int_list, default=list(DEFAULT_BATCH_SIZES))
    parser.add_argument("--repeats", type=int, default=DEFAULT_REPEATS)
    parser.add_argument("--quick", action="store_true", help="Use two repeats and small batch sizes for smoke validation.")
    parser.add_argument("--bytes-per-op", type=int, default=kbench.DEFAULT_BYTES_PER_OP)
    parser.add_argument("--alignment", type=int, default=kbench.DEFAULT_ALIGNMENT)
    parser.add_argument("--tachyon-max-files", type=int, default=DEFAULT_TACHYON_MAX_FILES)
    parser.add_argument("--warmup-mode", choices=kbench.SUPPORTED_WARMUP_MODES, default="logical_4k")
    parser.add_argument("--data-root", type=pathlib.Path, default=pathlib.Path("/var/tmp/tachyon-api-k-distribution"))
    parser.add_argument("--output-root", type=pathlib.Path, default=DEFAULT_OUTPUT_ROOT)
    parser.add_argument("--run-id", default="")
    parser.add_argument("--keep-batch-runs", action="store_true")
    args = parser.parse_args(argv)
    if args.quick:
        args.repeats = min(args.repeats, 2)
        args.batch_sizes = [16, 64, 256]
    if args.repeats <= 0:
        raise ValueError("repeats must be positive")
    if args.tachyon_max_files <= 0:
        raise ValueError("tachyon max files must be positive")
    return args


def main(argv: Optional[Sequence[str]] = None) -> int:
    output_dir = run_distribution(parse_args(argv))
    print(f"API k-distribution artifacts written to {output_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
