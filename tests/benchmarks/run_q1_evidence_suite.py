#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import pathlib
import subprocess
import sys
from typing import Any, Dict, List, Optional, Sequence


DEFAULT_OUTPUT_ROOT = pathlib.Path("tests/benchmarks/runs")
DEFAULT_BACKENDS = ("native_posix", "shm_only", "tachyon")
DEFAULT_REPEAT = 1


def utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def default_run_id() -> str:
    return utc_now().strftime("q1-evidence-%Y%m%dT%H%M%SZ")


def shell_join(parts: Sequence[str]) -> str:
    import shlex
    return " ".join(shlex.quote(part) for part in parts)


def resolve_path(repo_root: pathlib.Path, raw: str) -> pathlib.Path:
    path = pathlib.Path(raw).expanduser()
    if not path.is_absolute():
        path = repo_root / path
    return path.resolve()


def parse_backends(raw: str) -> List[str]:
    selected: List[str] = []
    seen = set()
    for token in raw.split(","):
        backend = token.strip()
        if not backend:
            continue
        if backend not in DEFAULT_BACKENDS:
            raise argparse.ArgumentTypeError(
                f"Unsupported backend '{backend}'. Expected one of: {', '.join(DEFAULT_BACKENDS)}"
            )
        if backend not in seen:
            seen.add(backend)
            selected.append(backend)
    if not selected:
        raise argparse.ArgumentTypeError("At least one backend must be selected.")
    return selected


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Run a Q1-focused evidence suite across thesis W2-like/W3 and W4-b update, "
            "then emit a compact summary contract."
        )
    )
    parser.add_argument("--backends", type=parse_backends, default=list(DEFAULT_BACKENDS), help="Comma-separated backend list.")
    parser.add_argument("--repeat", type=int, default=DEFAULT_REPEAT, help="Measured repeat count for thesis cases.")
    parser.add_argument("--output-root", default=str(DEFAULT_OUTPUT_ROOT), help="Artifact root directory.")
    parser.add_argument("--output-dir", help="Explicit run artifact directory.")
    parser.add_argument("--run-id", help="Stable run identifier.")
    parser.add_argument("--thesis-runner", default="tests/benchmarks/run_thesis_final_suite.py", help="Path to thesis runner.")
    parser.add_argument("--w4-runner", default="tests/benchmarks/run_cfitsio_suite.py", help="Path to W4 runner.")
    parser.add_argument("--thesis-bench-bin", default="build-perf-relwithdebinfo/tests/thesis_io_workload", help="Path to thesis benchmark binary.")
    parser.add_argument("--w4-bench-bin", default="build/tests/demo_cfitsio", help="Path to W4 benchmark binary.")
    parser.add_argument("--thesis-total-bytes", type=int, default=512 * 1024 * 1024, help="Logical bytes for thesis runner.")
    parser.add_argument("--dry-run", action="store_true", help="Create artifact contract without executing workloads.")
    return parser.parse_args(argv)


def ensure_dir(path: pathlib.Path) -> None:
    path.mkdir(parents=True, exist_ok=True)


def workload_supported(thesis_runner: pathlib.Path, workload: str) -> bool:
    try:
        text = thesis_runner.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return workload in text


def run_subprocess(cmd: Sequence[str], cwd: pathlib.Path, stdout_log: pathlib.Path, stderr_log: pathlib.Path) -> int:
    proc = subprocess.run(cmd, cwd=str(cwd), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=False)
    stdout_log.write_text(proc.stdout)
    stderr_log.write_text(proc.stderr)
    return proc.returncode


def load_json(path: pathlib.Path) -> Dict[str, Any]:
    return json.loads(path.read_text())


def read_csv_rows(path: pathlib.Path) -> List[Dict[str, str]]:
    with path.open(newline="") as fp:
        return list(csv.DictReader(fp))


def optional_str(value: Any) -> str:
    return "" if value is None else str(value)


def build_gap(row: Dict[str, Any], *, suite: str, backend: str) -> str:
    gaps: List[str] = []
    required = [
        ("syscall_total_calls", row.get("syscall_total_calls")),
        ("syscall_density_per_million_ops", row.get("syscall_density_per_million_ops")),
        ("write_p99_us", row.get("write_p99_us")),
        ("app_system_cpu_seconds", row.get("app_system_cpu_seconds")),
    ]
    if suite == "thesis":
        required.extend([
            ("write_stage_seconds", row.get("write_stage_seconds")),
            ("barrier_stage_seconds", row.get("barrier_stage_seconds")),
            ("close_seconds", row.get("close_seconds")),
        ])
    if suite == "w4":
        required.extend([
            ("write_stage_seconds", row.get("write_stage_seconds")),
            ("barrier_stage_seconds", row.get("barrier_stage_seconds")),
            ("close_seconds", row.get("close_seconds")),
        ])
    for name, value in required:
        if value in (None, ""):
            gaps.append(name)
    if backend == "tachyon":
        if row.get("worker_network_request_calls") in (None, ""):
            gaps.append("worker_network_request_calls")
        if row.get("worker_network_upload_bytes") in (None, ""):
            gaps.append("worker_network_upload_bytes")
        if row.get("app_network_tx_bytes") in (None, ""):
            gaps.append("app_network_tx_bytes")
        if row.get("app_network_rx_bytes") in (None, ""):
            gaps.append("app_network_rx_bytes")
    return "NONE" if not gaps else ",".join(gaps)


def summarize_thesis_rows(rows: Sequence[Dict[str, str]], result_csv: pathlib.Path) -> List[Dict[str, Any]]:
    summaries: List[Dict[str, Any]] = []
    for row in rows:
        summaries.append(
            {
                "suite": "thesis",
                "source_result_csv": str(result_csv),
                "backend": row.get("backend"),
                "workload": row.get("workload"),
                "status": row.get("status"),
                "sample_kind": row.get("sample_kind"),
                "syscall_total_calls": row.get("strace_total_calls"),
                "syscall_density_per_million_ops": row.get("strace_total_calls_per_million_ops"),
                "syscall_write_calls": row.get("strace_write_calls"),
                "syscall_seek_calls": row.get("strace_seek_calls"),
                "syscall_fsync_calls": row.get("strace_fsync_calls"),
                "syscall_network_calls": row.get("strace_network_calls"),
                "write_p99_us": row.get("write_p99_us"),
                "fsync_p99_us": row.get("fsync_p99_us"),
                "close_p99_us": row.get("close_p99_us"),
                "app_system_cpu_seconds": row.get("app_system_cpu_seconds"),
                "app_network_tx_bytes": row.get("app_network_tx_bytes"),
                "app_network_rx_bytes": row.get("app_network_rx_bytes"),
                "worker_system_cpu_seconds": row.get("worker_system_cpu_seconds"),
                "write_stage_seconds": row.get("write_seconds"),
                "barrier_stage_seconds": row.get("barrier_seconds"),
                "close_seconds": row.get("close_seconds"),
                "worker_network_request_calls": row.get("worker_network_request_calls"),
                "worker_network_upload_bytes": row.get("worker_network_upload_bytes"),
            }
        )
    for row in summaries:
        row["q1_evidence_gap"] = build_gap(row, suite="thesis", backend=str(row.get("backend") or ""))
    return summaries


def summarize_w4_rows(rows: Sequence[Dict[str, str]], result_csv: pathlib.Path) -> List[Dict[str, Any]]:
    summaries: List[Dict[str, Any]] = []
    for row in rows:
        summaries.append(
            {
                "suite": "w4",
                "source_result_csv": str(result_csv),
                "backend": row.get("backend"),
                "workload": row.get("workload"),
                "status": row.get("status"),
                "sample_kind": row.get("sample_kind", "measured"),
                "syscall_total_calls": row.get("strace_total_calls"),
                "syscall_density_per_million_ops": row.get("strace_syscalls_per_million_logical_ops") or row.get("strace_total_calls_per_million_ops"),
                "syscall_write_calls": row.get("strace_write_calls"),
                "syscall_seek_calls": row.get("strace_seek_calls"),
                "syscall_fsync_calls": row.get("strace_fsync_calls"),
                "syscall_network_calls": row.get("strace_network_calls"),
                "write_p99_us": row.get("write_p99_us"),
                "fsync_p99_us": row.get("fsync_p99_us"),
                "close_p99_us": row.get("close_p99_us"),
                "app_system_cpu_seconds": row.get("app_system_cpu_seconds"),
                "app_network_tx_bytes": row.get("app_network_tx_bytes"),
                "app_network_rx_bytes": row.get("app_network_rx_bytes"),
                "worker_system_cpu_seconds": row.get("worker_system_cpu_seconds"),
                "write_stage_seconds": row.get("write_stage_seconds"),
                "barrier_stage_seconds": row.get("prepare_seconds") or row.get("flush_seconds"),
                "close_seconds": row.get("close_seconds"),
                "worker_network_request_calls": row.get("worker_network_request_calls"),
                "worker_network_upload_bytes": row.get("worker_network_upload_bytes"),
            }
        )
    for row in summaries:
        row["q1_evidence_gap"] = build_gap(row, suite="w4", backend=str(row.get("backend") or ""))
    return summaries


def write_summary_csv(path: pathlib.Path, rows: Sequence[Dict[str, Any]]) -> None:
    columns = [
        "suite",
        "backend",
        "workload",
        "status",
        "sample_kind",
        "syscall_total_calls",
        "syscall_density_per_million_ops",
        "syscall_write_calls",
        "syscall_seek_calls",
        "syscall_fsync_calls",
        "syscall_network_calls",
        "write_p99_us",
        "fsync_p99_us",
        "close_p99_us",
        "app_system_cpu_seconds",
        "app_network_tx_bytes",
        "app_network_rx_bytes",
        "worker_system_cpu_seconds",
        "write_stage_seconds",
        "barrier_stage_seconds",
        "close_seconds",
        "worker_network_request_calls",
        "worker_network_upload_bytes",
        "q1_evidence_gap",
        "source_result_csv",
    ]
    with path.open("w", newline="") as fp:
        writer = csv.DictWriter(fp, fieldnames=columns)
        writer.writeheader()
        for row in rows:
            writer.writerow({key: optional_str(row.get(key)) for key in columns})


def write_summary_md(path: pathlib.Path, run_id: str, thesis_workload: str, rows: Sequence[Dict[str, Any]], notes: Sequence[str]) -> None:
    lines = [
        "# Q1 定向证据汇总",
        "",
        f"- run_id: `{run_id}`",
        f"- thesis W2-like workload: `{thesis_workload}`",
        f"- rows: `{len(rows)}`",
        "",
        "## 说明",
        "",
    ]
    for note in notes:
        lines.append(f"- {note}")
    lines.extend([
        "",
        "## 行级摘要",
        "",
        "| suite | backend | workload | status | syscall_total | syscall_density/Mops | write_p99_us | app_sys_cpu_s | app_tx_bytes | app_rx_bytes | worker_sys_cpu_s | write_stage_s | barrier_stage_s | worker_net_req | worker_upload_bytes | gap |",
        "|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|",
    ])
    for row in rows:
        lines.append(
            "| {suite} | {backend} | {workload} | {status} | {syscall_total_calls} | {syscall_density_per_million_ops} | {write_p99_us} | {app_system_cpu_seconds} | {app_network_tx_bytes} | {app_network_rx_bytes} | {worker_system_cpu_seconds} | {write_stage_seconds} | {barrier_stage_seconds} | {worker_network_request_calls} | {worker_network_upload_bytes} | {q1_evidence_gap} |".format(
                **{k: optional_str(v) for k, v in row.items()}
            )
        )
    path.write_text("\n".join(lines) + "\n")


def write_decision(path: pathlib.Path, *, run_id: str, run_root: pathlib.Path, status: str, thesis_workload: str) -> None:
    lines = [
        f"Q1_EVIDENCE_RUN_ID={run_id}",
        f"Q1_EVIDENCE_RUN_ROOT={run_root}",
        f"Q1_EVIDENCE_STATUS={status}",
        f"Q1_EVIDENCE_THESIS_W2_WORKLOAD={thesis_workload}",
        f"Q1_EVIDENCE_SUMMARY_CSV={run_root / 'q1_evidence_summary.csv'}",
        f"Q1_EVIDENCE_SUMMARY_MD={run_root / 'q1_evidence_summary.md'}",
    ]
    path.write_text("\n".join(lines) + "\n")


def main() -> int:
    args = parse_args()
    repo_root = pathlib.Path(__file__).resolve().parents[2]
    run_id = args.run_id or default_run_id()
    output_root = resolve_path(repo_root, args.output_root)
    run_root = resolve_path(repo_root, args.output_dir) if args.output_dir else (output_root / run_id)
    ensure_dir(run_root)
    logs_dir = run_root / "logs"
    ensure_dir(logs_dir)
    suite_runs_dir = run_root / "suite_runs"
    ensure_dir(suite_runs_dir)

    thesis_runner = resolve_path(repo_root, args.thesis_runner)
    w4_runner = resolve_path(repo_root, args.w4_runner)
    thesis_bench_bin = resolve_path(repo_root, args.thesis_bench_bin)
    w4_bench_bin = resolve_path(repo_root, args.w4_bench_bin)

    thesis_w2_workload = "w2_small_random_seek" if workload_supported(thesis_runner, "w2_small_random_seek") else "random64k"
    thesis_workloads = [thesis_w2_workload, "w3_cfitsio_trace"]
    thesis_output_dir = suite_runs_dir / "thesis"
    w4_output_dir = suite_runs_dir / "w4"

    thesis_cmd = [
        sys.executable,
        str(thesis_runner),
        "--backends", ",".join(args.backends),
        "--workloads", ",".join(thesis_workloads),
        "--repeat", str(args.repeat),
        "--total-bytes", str(args.thesis_total_bytes),
        "--bench-bin", str(thesis_bench_bin),
        "--output-dir", str(thesis_output_dir),
    ]
    thesis_help = subprocess.run(
        [sys.executable, str(thesis_runner), "--help"],
        capture_output=True,
        text=True,
        check=False,
    ).stdout
    if "--capture-strace-workloads" in thesis_help:
        thesis_cmd.extend(["--capture-strace-workloads", ",".join(thesis_workloads)])
    if "--capture-strace-detail" in thesis_help:
        thesis_cmd.append("--capture-strace-detail")
    else:
        thesis_cmd.append("--capture-strace-summary")
    if args.dry_run:
        thesis_cmd.append("--dry-run")

    w4_cmd = [
        sys.executable,
        str(w4_runner),
        "--backends", ",".join(args.backends),
        "--workloads", "update",
        "--matrix-profile", "single",
        "--bench-bin", str(w4_bench_bin),
        "--output-dir", str(w4_output_dir),
        "--capture-strace-detail",
    ]
    if args.dry_run:
        w4_cmd.append("--dry-run")

    manifest: Dict[str, Any] = {
        "run_id": run_id,
        "run_root": str(run_root),
        "mode": "DRY_RUN" if args.dry_run else "EXECUTION",
        "thesis_w2_workload": thesis_w2_workload,
        "commands": {
            "thesis": shell_join(thesis_cmd),
            "w4": shell_join(w4_cmd),
        },
    }

    thesis_rc = run_subprocess(thesis_cmd, repo_root, logs_dir / "thesis.stdout.log", logs_dir / "thesis.stderr.log")
    w4_rc = run_subprocess(w4_cmd, repo_root, logs_dir / "w4.stdout.log", logs_dir / "w4.stderr.log")
    manifest["exit_codes"] = {"thesis": thesis_rc, "w4": w4_rc}

    all_rows: List[Dict[str, Any]] = []
    thesis_detail_enabled = "--capture-strace-detail" in thesis_help
    notes = [
        "Q1 主证据优先关注 syscall、write p99、CPU system 与阶段耗时；网络分布仅为 G3 补充证据。",
        (
            "thesis/W4 runner 均使用 strace detail 模式采集 app TX/RX bytes；若字段缺失会直接落到 gap。"
            if thesis_detail_enabled else
            "W4 runner 使用 strace detail，thesis runner 回退到 strace summary；若 app TX/RX bytes 缺失会直接落到 gap。"
        ),
    ]
    status = "FAILED"
    if thesis_rc == 0 and w4_rc == 0:
        thesis_rows = summarize_thesis_rows(read_csv_rows(thesis_output_dir / "results.csv"), thesis_output_dir / "results.csv")
        w4_rows = summarize_w4_rows(read_csv_rows(w4_output_dir / "results.csv"), w4_output_dir / "results.csv")
        all_rows.extend(thesis_rows)
        all_rows.extend(w4_rows)
        status = "DRY_RUN_READY" if args.dry_run else "SUCCESS"
    manifest_path = run_root / "manifest.json"
    manifest["status"] = status
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")

    summary_csv = run_root / "q1_evidence_summary.csv"
    summary_md = run_root / "q1_evidence_summary.md"
    write_summary_csv(summary_csv, all_rows)
    write_summary_md(summary_md, run_id, thesis_w2_workload, all_rows, notes)
    write_decision(run_root / "decision.out", run_id=run_id, run_root=run_root, status=status, thesis_workload=thesis_w2_workload)

    print(f"run_id={run_id}")
    print(f"run_root={run_root}")
    print(f"status={status}")
    print(f"thesis_w2_workload={thesis_w2_workload}")
    print(f"summary_csv={summary_csv}")
    print(f"summary_md={summary_md}")
    return 0 if status in ("SUCCESS", "DRY_RUN_READY") else 1


if __name__ == "__main__":
    raise SystemExit(main())
