#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import datetime as dt
import importlib.util
import json
import pathlib
import shlex
import subprocess
import sys
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence


DEFAULT_OUTPUT_ROOT = pathlib.Path("tests/benchmarks/runs")
DEFAULT_BACKENDS = ("native_posix", "shm_only", "tachyon")
SUPPORTED_BACKENDS = frozenset(DEFAULT_BACKENDS)
THESIS_W2_PRIMARY = "w2_small_random_seek"
THESIS_W2_FALLBACK = "random64k"
THESIS_W3_WORKLOAD = "w3_cfitsio_trace"
CFITSIO_W4B_WORKLOAD = "update"
SUMMARY_COLUMNS = [
    "source_suite",
    "source_run_id",
    "backend",
    "workload",
    "status",
    "elapsed_seconds",
    "syscall_total",
    "syscall_density_per_second",
    "write_p99_us",
    "app_system_cpu_seconds",
    "worker_system_cpu_seconds",
    "stage_prepare_seconds",
    "stage_write_seconds",
    "stage_read_seconds",
    "stage_verify_read_seconds",
    "stage_barrier_seconds",
    "stage_flush_seconds",
    "stage_close_seconds",
    "worker_network_request_calls",
    "worker_network_bytes_total",
    "worker_network_upload_bytes",
    "worker_network_download_bytes",
    "q1_evidence_gap",
]


@dataclass(frozen=True)
class ChildRunPlan:
    suite_name: str
    runner_path: pathlib.Path
    run_id: str
    output_dir: pathlib.Path
    command: List[str]


@dataclass
class ChildRunResult:
    suite_name: str
    run_id: str
    output_dir: pathlib.Path
    command: List[str]
    returncode: int
    stdout_path: pathlib.Path
    stderr_path: pathlib.Path
    manifest_path: pathlib.Path
    decision_path: pathlib.Path
    result_csv: Optional[pathlib.Path]
    manifest: Optional[Dict[str, Any]]
    status: str


def utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def utc_iso(value: Optional[dt.datetime] = None) -> str:
    actual = value or utc_now()
    return actual.astimezone(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def default_run_id(started_at: dt.datetime) -> str:
    return f"q1_evidence_{started_at.astimezone(dt.timezone.utc):%Y%m%dT%H%M%SZ}"


def resolve_path(repo_root: pathlib.Path, raw: str) -> pathlib.Path:
    path = pathlib.Path(raw)
    if path.is_absolute():
        return path
    return repo_root / path


def parse_backends(raw: str) -> List[str]:
    selected: List[str] = []
    seen = set()
    for token in raw.split(","):
        backend = token.strip()
        if not backend:
            continue
        if backend not in SUPPORTED_BACKENDS:
            raise argparse.ArgumentTypeError(
                f"Unsupported backend '{backend}'. Expected one of: {', '.join(DEFAULT_BACKENDS)}"
            )
        if backend not in seen:
            selected.append(backend)
            seen.add(backend)
    if not selected:
        raise argparse.ArgumentTypeError("At least one backend must be selected.")
    return selected


def load_module(module_name: str, module_path: pathlib.Path) -> Any:
    spec = importlib.util.spec_from_file_location(module_name, module_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"unable to load module from {module_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


def detect_thesis_w2_workload(thesis_runner_path: pathlib.Path) -> Dict[str, Any]:
    detection: Dict[str, Any] = {
        "selected_workload": THESIS_W2_FALLBACK,
        "reason": "fallback_to_random64k",
        "available_workloads": None,
        "detection_error": None,
    }
    try:
        module = load_module("q1_detect_run_thesis_final_suite", thesis_runner_path)
        workloads = list(getattr(module, "WORKLOADS", ()) or ())
        detection["available_workloads"] = workloads
        if THESIS_W2_PRIMARY in workloads:
            detection["selected_workload"] = THESIS_W2_PRIMARY
            detection["reason"] = "primary_available"
        elif THESIS_W2_FALLBACK in workloads:
            detection["selected_workload"] = THESIS_W2_FALLBACK
            detection["reason"] = "fallback_to_random64k"
        elif workloads:
            detection["reason"] = "workload_missing_assumed_fallback"
    except Exception as exc:
        detection["detection_error"] = str(exc)
        source_text = thesis_runner_path.read_text(encoding="utf-8", errors="replace")
        if THESIS_W2_PRIMARY in source_text:
            detection["selected_workload"] = THESIS_W2_PRIMARY
            detection["reason"] = "primary_detected_from_source"
        elif THESIS_W2_FALLBACK in source_text:
            detection["selected_workload"] = THESIS_W2_FALLBACK
            detection["reason"] = "fallback_detected_from_source"
    return detection


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Run the Q1 evidence subset across thesis W2/W3 and CFITSIO W4-b, "
            "then emit a top-level evidence summary."
        )
    )
    parser.add_argument(
        "--backends",
        type=parse_backends,
        default=list(DEFAULT_BACKENDS),
        help="Comma-separated backend list shared by thesis and CFITSIO runners.",
    )
    parser.add_argument(
        "--output-dir",
        help="Explicit top-level artifact directory. Defaults to tests/benchmarks/runs/<run_id>.",
    )
    parser.add_argument(
        "--run-id",
        help="Stable run identifier for the top-level Q1 evidence suite.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Create the full artifact contract without executing child benchmark binaries.",
    )
    return parser.parse_args()


def run_child(plan: ChildRunPlan, repo_root: pathlib.Path, log_dir: pathlib.Path) -> ChildRunResult:
    log_dir.mkdir(parents=True, exist_ok=True)
    stdout_path = log_dir / f"{plan.suite_name}.stdout.log"
    stderr_path = log_dir / f"{plan.suite_name}.stderr.log"
    proc = subprocess.run(
        plan.command,
        cwd=str(repo_root),
        capture_output=True,
        text=True,
    )
    stdout_path.write_text(proc.stdout, encoding="utf-8")
    stderr_path.write_text(proc.stderr, encoding="utf-8")

    manifest_path = plan.output_dir / "manifest.json"
    decision_path = plan.output_dir / "decision.out"
    manifest = load_json(manifest_path)
    result_csv = None
    status = "FAILED"
    if manifest is not None:
        raw_result_csv = manifest.get("result_csv")
        if isinstance(raw_result_csv, str) and raw_result_csv:
            result_csv = pathlib.Path(raw_result_csv)
        status = str(manifest.get("status") or status)
    if proc.returncode == 0 and manifest is None:
        status = "UNKNOWN_SUCCESS"
    return ChildRunResult(
        suite_name=plan.suite_name,
        run_id=plan.run_id,
        output_dir=plan.output_dir,
        command=plan.command,
        returncode=proc.returncode,
        stdout_path=stdout_path,
        stderr_path=stderr_path,
        manifest_path=manifest_path,
        decision_path=decision_path,
        result_csv=result_csv,
        manifest=manifest,
        status=status,
    )


def load_json(path: pathlib.Path) -> Optional[Dict[str, Any]]:
    if not path.exists():
        return None
    with path.open("r", encoding="utf-8") as handle:
        data = json.load(handle)
    if isinstance(data, dict):
        return data
    return None


def load_csv_rows(path: pathlib.Path) -> List[Dict[str, str]]:
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        return [dict(row) for row in reader]


def parse_optional_int(row: Dict[str, str], *keys: str) -> Optional[int]:
    for key in keys:
        raw = (row.get(key) or "").strip()
        if not raw:
            continue
        try:
            return int(raw)
        except ValueError:
            continue
    return None


def parse_optional_float(row: Dict[str, str], *keys: str) -> Optional[float]:
    for key in keys:
        raw = (row.get(key) or "").strip()
        if not raw:
            continue
        try:
            return float(raw)
        except ValueError:
            continue
    return None


def sum_optional_ints(*values: Optional[int]) -> Optional[int]:
    present = [value for value in values if value is not None]
    if not present:
        return None
    return sum(present)


def build_gap_text(status: str, fields: Dict[str, Optional[Any]]) -> str:
    missing = [name for name, value in fields.items() if value is None]
    parts: List[str] = []
    normalized_status = (status or "").strip().lower()
    if normalized_status and normalized_status != "ok":
        parts.append(f"status={normalized_status}")
    if missing:
        parts.append("missing=" + ",".join(missing))
    return "NONE" if not parts else "; ".join(parts)


def normalize_summary_row(child: ChildRunResult, row: Dict[str, str]) -> Optional[Dict[str, Any]]:
    backend = (row.get("backend") or "").strip()
    workload = (row.get("workload") or "").strip()
    if not backend or backend.startswith("<") or not workload or workload.startswith("<"):
        return None

    status = (row.get("status") or "").strip()
    elapsed_seconds = parse_optional_float(row, "elapsed_seconds")
    syscall_total = parse_optional_int(row, "strace_total_calls")
    syscall_density = None
    if elapsed_seconds is not None and elapsed_seconds > 0 and syscall_total is not None:
        syscall_density = syscall_total / elapsed_seconds

    write_p99_us = parse_optional_float(row, "write_p99_us")
    app_system_cpu_seconds = parse_optional_float(row, "app_system_cpu_seconds")
    worker_system_cpu_seconds = parse_optional_float(row, "worker_system_cpu_seconds")
    stage_prepare_seconds = parse_optional_float(row, "prepare_seconds")
    stage_write_seconds = parse_optional_float(row, "write_stage_seconds", "write_seconds")
    stage_read_seconds = parse_optional_float(row, "read_seconds")
    stage_verify_read_seconds = parse_optional_float(row, "verify_read_seconds")
    stage_barrier_seconds = parse_optional_float(row, "barrier_seconds")
    stage_flush_seconds = parse_optional_float(row, "flush_seconds")
    stage_close_seconds = parse_optional_float(row, "close_seconds")
    worker_network_request_calls = parse_optional_int(row, "worker_network_request_calls")
    worker_network_upload_bytes = parse_optional_int(row, "worker_network_upload_bytes")
    worker_network_download_bytes = parse_optional_int(row, "worker_network_download_bytes")
    worker_network_bytes_total = sum_optional_ints(worker_network_upload_bytes, worker_network_download_bytes)

    gap = build_gap_text(
        status,
        {
            "syscall_total": syscall_total,
            "syscall_density_per_second": syscall_density,
            "write_p99_us": write_p99_us,
            "app_system_cpu_seconds": app_system_cpu_seconds,
            "worker_system_cpu_seconds": worker_system_cpu_seconds,
            "stage_prepare_seconds": stage_prepare_seconds,
            "stage_write_seconds": stage_write_seconds,
            "stage_read_seconds": stage_read_seconds,
            "stage_verify_read_seconds": stage_verify_read_seconds,
            "stage_barrier_seconds": stage_barrier_seconds,
            "stage_flush_seconds": stage_flush_seconds,
            "stage_close_seconds": stage_close_seconds,
            "worker_network_request_calls": worker_network_request_calls,
            "worker_network_bytes_total": worker_network_bytes_total,
        },
    )

    return {
        "source_suite": child.suite_name,
        "source_run_id": child.run_id,
        "backend": backend,
        "workload": workload,
        "status": status,
        "elapsed_seconds": elapsed_seconds,
        "syscall_total": syscall_total,
        "syscall_density_per_second": syscall_density,
        "write_p99_us": write_p99_us,
        "app_system_cpu_seconds": app_system_cpu_seconds,
        "worker_system_cpu_seconds": worker_system_cpu_seconds,
        "stage_prepare_seconds": stage_prepare_seconds,
        "stage_write_seconds": stage_write_seconds,
        "stage_read_seconds": stage_read_seconds,
        "stage_verify_read_seconds": stage_verify_read_seconds,
        "stage_barrier_seconds": stage_barrier_seconds,
        "stage_flush_seconds": stage_flush_seconds,
        "stage_close_seconds": stage_close_seconds,
        "worker_network_request_calls": worker_network_request_calls,
        "worker_network_bytes_total": worker_network_bytes_total,
        "worker_network_upload_bytes": worker_network_upload_bytes,
        "worker_network_download_bytes": worker_network_download_bytes,
        "q1_evidence_gap": gap,
    }


def format_cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float):
        return f"{value:.6f}"
    return str(value)


def write_summary_csv(path: pathlib.Path, rows: Sequence[Dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=SUMMARY_COLUMNS)
        writer.writeheader()
        for row in rows:
            writer.writerow({column: format_cell(row.get(column)) for column in SUMMARY_COLUMNS})


def write_summary_md(
    path: pathlib.Path,
    run_id: str,
    mode: str,
    backends: Sequence[str],
    w2_detection: Dict[str, Any],
    rows: Sequence[Dict[str, Any]],
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "# Q1 Evidence Summary",
        "",
        f"- run_id: `{run_id}`",
        f"- mode: `{mode}`",
        f"- backends: `{','.join(backends)}`",
        f"- thesis_w2_workload: `{w2_detection.get('selected_workload')}` ({w2_detection.get('reason')})",
        "",
    ]
    if not rows:
        lines.append("No summary rows were generated.")
    else:
        lines.append("| " + " | ".join(SUMMARY_COLUMNS) + " |")
        lines.append("| " + " | ".join(["---"] * len(SUMMARY_COLUMNS)) + " |")
        for row in rows:
            lines.append("| " + " | ".join(escape_markdown_cell(format_cell(row.get(column))) for column in SUMMARY_COLUMNS) + " |")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def escape_markdown_cell(value: str) -> str:
    return value.replace("|", "\\|")


def write_manifest(
    path: pathlib.Path,
    run_id: str,
    mode: str,
    status: str,
    started_at: str,
    ended_at: str,
    output_dir: pathlib.Path,
    decision_path: pathlib.Path,
    summary_csv: pathlib.Path,
    summary_md: pathlib.Path,
    backends: Sequence[str],
    w2_detection: Dict[str, Any],
    child_results: Sequence[ChildRunResult],
    summary_rows: Sequence[Dict[str, Any]],
) -> None:
    payload = {
        "run_id": run_id,
        "mode": mode,
        "status": status,
        "started_at_utc": started_at,
        "ended_at_utc": ended_at,
        "command_line": shlex.join(sys.argv),
        "cwd": str(pathlib.Path.cwd()),
        "output_dir": str(output_dir),
        "decision_path": str(decision_path),
        "q1_evidence_summary_csv": str(summary_csv),
        "q1_evidence_summary_md": str(summary_md),
        "backends": list(backends),
        "w2_detection": w2_detection,
        "workloads": {
            "thesis": [w2_detection.get("selected_workload"), THESIS_W3_WORKLOAD],
            "cfitsio": [CFITSIO_W4B_WORKLOAD],
        },
        "summary_columns": list(SUMMARY_COLUMNS),
        "summary_row_count": len(summary_rows),
        "child_runs": [
            {
                "suite_name": child.suite_name,
                "run_id": child.run_id,
                "output_dir": str(child.output_dir),
                "command": child.command,
                "returncode": child.returncode,
                "stdout_path": str(child.stdout_path),
                "stderr_path": str(child.stderr_path),
                "manifest_path": str(child.manifest_path),
                "decision_path": str(child.decision_path),
                "result_csv": None if child.result_csv is None else str(child.result_csv),
                "status": child.status,
            }
            for child in child_results
        ],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2, sort_keys=True)
        handle.write("\n")


def write_decision(
    path: pathlib.Path,
    run_id: str,
    mode: str,
    status: str,
    output_dir: pathlib.Path,
    summary_csv: pathlib.Path,
    summary_md: pathlib.Path,
    child_results: Sequence[ChildRunResult],
    summary_rows: Sequence[Dict[str, Any]],
) -> None:
    lines = [
        f"Q1_EVIDENCE_RUN_ID={run_id}",
        f"Q1_EVIDENCE_MODE={mode}",
        f"Q1_EVIDENCE_STATUS={status}",
        f"Q1_EVIDENCE_OUTPUT_DIR={output_dir}",
        f"Q1_EVIDENCE_SUMMARY_CSV={summary_csv}",
        f"Q1_EVIDENCE_SUMMARY_MD={summary_md}",
        f"Q1_EVIDENCE_SUMMARY_ROWS={len(summary_rows)}",
    ]
    for child in child_results:
        prefix = child.suite_name.upper()
        lines.extend(
            [
                f"Q1_EVIDENCE_{prefix}_STATUS={child.status}",
                f"Q1_EVIDENCE_{prefix}_OUTPUT_DIR={child.output_dir}",
                f"Q1_EVIDENCE_{prefix}_MANIFEST={child.manifest_path}",
                f"Q1_EVIDENCE_{prefix}_DECISION={child.decision_path}",
            ]
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def build_child_plans(
    repo_root: pathlib.Path,
    output_dir: pathlib.Path,
    run_id: str,
    backends: Sequence[str],
    dry_run: bool,
    w2_detection: Dict[str, Any],
) -> List[ChildRunPlan]:
    thesis_runner = repo_root / "tests/benchmarks/run_thesis_final_suite.py"
    cfitsio_runner = repo_root / "tests/benchmarks/run_cfitsio_suite.py"
    thesis_output_dir = output_dir / "thesis"
    cfitsio_output_dir = output_dir / "cfitsio"

    thesis_command = [
        sys.executable,
        str(thesis_runner),
        "--backends",
        ",".join(backends),
        "--workloads",
        ",".join([str(w2_detection["selected_workload"]), THESIS_W3_WORKLOAD]),
        "--output-dir",
        str(thesis_output_dir),
        "--run-id",
        f"{run_id}-thesis",
        "--capture-strace-summary",
    ]
    if dry_run:
        thesis_command.append("--dry-run")

    cfitsio_command = [
        sys.executable,
        str(cfitsio_runner),
        "--backends",
        ",".join(backends),
        "--workloads",
        CFITSIO_W4B_WORKLOAD,
        "--output-dir",
        str(cfitsio_output_dir),
        "--run-id",
        f"{run_id}-cfitsio",
        "--capture-strace-summary",
    ]
    if dry_run:
        cfitsio_command.append("--dry-run")

    return [
        ChildRunPlan(
            suite_name="thesis",
            runner_path=thesis_runner,
            run_id=f"{run_id}-thesis",
            output_dir=thesis_output_dir,
            command=thesis_command,
        ),
        ChildRunPlan(
            suite_name="cfitsio",
            runner_path=cfitsio_runner,
            run_id=f"{run_id}-cfitsio",
            output_dir=cfitsio_output_dir,
            command=cfitsio_command,
        ),
    ]


def collect_summary_rows(child_results: Sequence[ChildRunResult]) -> List[Dict[str, Any]]:
    summary_rows: List[Dict[str, Any]] = []
    for child in child_results:
        if child.result_csv is None:
            continue
        for row in load_csv_rows(child.result_csv):
            normalized = normalize_summary_row(child, row)
            if normalized is not None:
                summary_rows.append(normalized)
    summary_rows.sort(key=lambda item: (str(item["source_suite"]), str(item["backend"]), str(item["workload"])))
    return summary_rows


def main() -> int:
    args = parse_args()
    repo_root = pathlib.Path(__file__).resolve().parents[2]
    started_at_dt = utc_now()
    started_at = utc_iso(started_at_dt)
    run_id = args.run_id or default_run_id(started_at_dt)
    output_dir = resolve_path(repo_root, args.output_dir) if args.output_dir else repo_root / DEFAULT_OUTPUT_ROOT / run_id
    output_dir.mkdir(parents=True, exist_ok=True)
    log_dir = output_dir / "logs"
    summary_csv = output_dir / "q1_evidence_summary.csv"
    summary_md = output_dir / "q1_evidence_summary.md"
    manifest_path = output_dir / "manifest.json"
    decision_path = output_dir / "decision.out"
    mode = "DRY_RUN" if args.dry_run else "EXECUTION"
    w2_detection = detect_thesis_w2_workload(repo_root / "tests/benchmarks/run_thesis_final_suite.py")
    child_plans = build_child_plans(
        repo_root=repo_root,
        output_dir=output_dir,
        run_id=run_id,
        backends=args.backends,
        dry_run=args.dry_run,
        w2_detection=w2_detection,
    )

    child_results: List[ChildRunResult] = []
    summary_rows: List[Dict[str, Any]] = []
    status = "FAILED"
    exit_code = 1

    try:
        for plan in child_plans:
            child_results.append(run_child(plan, repo_root, log_dir))
        summary_rows = collect_summary_rows(child_results)
        write_summary_csv(summary_csv, summary_rows)
        write_summary_md(summary_md, run_id, mode, args.backends, w2_detection, summary_rows)

        failures = [child for child in child_results if child.returncode != 0]
        if failures:
            status = "FAILED"
            exit_code = failures[0].returncode or 1
        else:
            status = "DRY_RUN_READY" if args.dry_run else "SUCCESS"
            exit_code = 0
        return exit_code
    finally:
        ended_at = utc_iso()
        if not summary_csv.exists():
            write_summary_csv(summary_csv, summary_rows)
        if not summary_md.exists():
            write_summary_md(summary_md, run_id, mode, args.backends, w2_detection, summary_rows)
        write_manifest(
            manifest_path,
            run_id=run_id,
            mode=mode,
            status=status,
            started_at=started_at,
            ended_at=ended_at,
            output_dir=output_dir,
            decision_path=decision_path,
            summary_csv=summary_csv,
            summary_md=summary_md,
            backends=args.backends,
            w2_detection=w2_detection,
            child_results=child_results,
            summary_rows=summary_rows,
        )
        write_decision(
            decision_path,
            run_id=run_id,
            mode=mode,
            status=status,
            output_dir=output_dir,
            summary_csv=summary_csv,
            summary_md=summary_md,
            child_results=child_results,
            summary_rows=summary_rows,
        )


if __name__ == "__main__":
    raise SystemExit(main())
