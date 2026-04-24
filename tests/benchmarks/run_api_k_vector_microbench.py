#!/usr/bin/env python3
from __future__ import annotations

import csv
import json
import math
import pathlib
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Mapping, Sequence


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


@dataclass(frozen=True)
class FitResult:
    api_names: List[str]
    coefficients_us: Dict[str, float]
    residual_sum_squares: float
    solver: str
    rank: int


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
        "baseline_us": baseline_us,
        "measured_us": measured_us,
        "net_us": net_us,
        "unit_us": diff_cost_us(measured_us, baseline_us, iterations),
        "api_counts": dict(raw.get("api_counts", {})),
    }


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


if __name__ == "__main__":
    raise SystemExit("runner CLI is implemented in the orchestration task")
