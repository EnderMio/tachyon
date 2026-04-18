#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import json
import pathlib
import re
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Sequence


REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
DEFAULT_OUTPUT_DIR = REPO_ROOT / "tests/benchmarks/runs/paper_x8_joint_sweep_v1"
DEFAULT_WORKING_SET_MIB = "8,16,24,32"
DEFAULT_FSYNC_INTERVAL_OPS = "0,1,8,32"
REQUIRED_POINT_SUCCESS_KEYS: Sequence[str] = (
    "result_csv",
    "aggregate_summary_json",
    "decision_out",
    "manifest_json",
)
POINT_LABEL_PATTERN = re.compile(r"^ws(?P<working_set_mib>\d+)m_f(?P<fsync_interval_ops>\d+)$")


@dataclass(frozen=True)
class SweepPoint:
    working_set_mib: int
    fsync_interval_ops: int

    @property
    def total_bytes(self) -> int:
        return self.working_set_mib * 1024 * 1024

    @property
    def label(self) -> str:
        return f"ws{self.working_set_mib:03d}m_f{self.fsync_interval_ops:02d}"


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_int_list(raw: str, *, field: str, positive_only: bool = False) -> List[int]:
    values: List[int] = []
    for chunk in str(raw).split(","):
        token = chunk.strip()
        if not token:
            continue
        value = int(token)
        if positive_only and value <= 0:
            raise ValueError(f"{field} must contain positive integers (got {value})")
        if value < 0:
            raise ValueError(f"{field} must contain non-negative integers (got {value})")
        values.append(value)
    if not values:
        raise ValueError(f"{field} must not be empty")
    return values


def write_json(path: pathlib.Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def write_csv(path: pathlib.Path, fieldnames: Sequence[str], rows: Iterable[Dict[str, object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fp:
        writer = csv.DictWriter(fp, fieldnames=list(fieldnames))
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def read_csv_rows(path: pathlib.Path) -> List[Dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as fp:
        return list(csv.DictReader(fp))


def read_env_key(path: pathlib.Path, key: str) -> str:
    if not path.is_file():
        return ""
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith(f"{key}="):
            return line.split("=", 1)[1].strip()
    return ""


def read_json_payload(path: pathlib.Path) -> Optional[Dict[str, Any]]:
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def fingerprint_value(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, list):
        return ",".join(str(item).strip() for item in value)
    return str(value).strip()


def measured_ok_rows(result_csv: pathlib.Path) -> List[Dict[str, str]]:
    rows: List[Dict[str, str]] = []
    for row in read_csv_rows(result_csv):
        if row.get("backend") != "tachyon":
            continue
        if row.get("workload") != "sequential":
            continue
        if row.get("sample_kind") != "measured":
            continue
        if row.get("status") != "ok":
            continue
        rows.append(row)
    return rows


def mean(values: Sequence[float]) -> float:
    return sum(values) / float(len(values))


def summarize_result_rows(rows: Sequence[Dict[str, str]]) -> Dict[str, float]:
    throughput = [float(row["throughput_mib_per_s"]) for row in rows]
    elapsed = [float(row["elapsed_seconds"]) for row in rows]
    sync_wait = [float(row.get("barrier_seconds") or 0.0) + float(row.get("close_seconds") or 0.0) for row in rows]
    write_p99 = [float(row.get("write_p99_us") or 0.0) for row in rows]
    read_p99 = [float(row.get("read_p99_us") or 0.0) for row in rows]
    write_avg = [
        (float(row.get("write_seconds") or 0.0) * 1_000_000.0 / max(1.0, float(row.get("write_ops") or 0.0)))
        for row in rows
    ]
    read_ops_values = [float(row.get("read_ops") or 0.0) for row in rows]
    read_avg = []
    for row, read_ops in zip(rows, read_ops_values):
        if read_ops <= 0:
            read_avg.append(0.0)
        else:
            read_avg.append(float(row.get("read_seconds") or 0.0) * 1_000_000.0 / read_ops)
    return {
        "throughput_mib_per_s": mean(throughput),
        "elapsed_seconds": mean(elapsed),
        "sync_wait_seconds": mean(sync_wait),
        "p99_us": mean([max(wp99, rp99) for wp99, rp99 in zip(write_p99, read_p99)]),
        "avg_latency_us": mean([max(wavg, ravg) for wavg, ravg in zip(write_avg, read_avg)]),
        "measured_rows": float(len(rows)),
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run X8 working-set × sync-frequency joint sweep.")
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR), help="Sweep output root.")
    parser.add_argument("--working-set-mib", default=DEFAULT_WORKING_SET_MIB, help="Comma-separated working set sizes in MiB.")
    parser.add_argument("--fsync-interval-ops", default=DEFAULT_FSYNC_INTERVAL_OPS, help="Comma-separated fsync intervals in ops.")
    parser.add_argument("--repeat", type=int, default=3, help="Measured repeats per cell.")
    parser.add_argument("--warmup-runs", type=int, default=0, help="Warmup runs per cell.")
    parser.add_argument("--skip-existing", action="store_true", help="Skip cells with successful existing outputs.")
    parser.add_argument("--fail-fast", action="store_true", help="Stop after the first failed cell.")
    return parser.parse_args()


def build_points(args: argparse.Namespace) -> List[SweepPoint]:
    working_set_mib = parse_int_list(args.working_set_mib, field="working_set_mib", positive_only=True)
    fsync_ops = parse_int_list(args.fsync_interval_ops, field="fsync_interval_ops", positive_only=False)
    return [SweepPoint(ws, fsync) for ws in working_set_mib for fsync in fsync_ops]


def parse_point_label(label: str) -> Optional[SweepPoint]:
    match = POINT_LABEL_PATTERN.match(str(label).strip())
    if not match:
        return None
    return SweepPoint(int(match.group("working_set_mib")), int(match.group("fsync_interval_ops")))


def load_existing_plan_labels(plan_csv: pathlib.Path) -> List[str]:
    rows = read_csv_rows(plan_csv)
    if not rows:
        raise RuntimeError(f"existing plan is empty: {plan_csv}")
    labels: List[str] = []
    for line_no, row in enumerate(rows, start=2):
        label = str(row.get("label") or "").strip()
        if not label:
            ws_raw = str(row.get("working_set_mib") or "").strip()
            fsync_raw = str(row.get("fsync_interval_ops") or "").strip()
            if not ws_raw or not fsync_raw:
                raise RuntimeError(
                    f"existing plan row malformed (missing label and coords): {plan_csv}:{line_no}"
                )
            label = SweepPoint(int(ws_raw), int(fsync_raw)).label
        point = parse_point_label(label)
        if point is None:
            raise RuntimeError(f"existing plan row has invalid point label: {plan_csv}:{line_no} label={label}")
        labels.append(point.label)
    if len(set(labels)) != len(labels):
        raise RuntimeError(f"existing plan has duplicate point labels: {plan_csv}")
    return labels


def discover_existing_success_point_fingerprints(output_dir: pathlib.Path) -> Dict[str, Dict[str, str]]:
    runs_dir = output_dir / "runs"
    if not runs_dir.is_dir():
        return {}
    fingerprints: Dict[str, Dict[str, str]] = {}
    for run_dir in sorted(runs_dir.glob("ws*m_f*")):
        if not run_dir.is_dir():
            continue
        label = run_dir.name
        point = parse_point_label(label)
        if point is None:
            continue
        paths = point_run_paths(output_dir, point)
        if any(not paths[key].is_file() for key in REQUIRED_POINT_SUCCESS_KEYS):
            continue
        if read_env_key(paths["decision_out"], "THESIS_SUITE_STATUS") != "SUCCESS":
            continue
        manifest = read_json_payload(paths["manifest_json"])
        if manifest is None:
            continue
        run_id = fingerprint_value(manifest.get("run_id"))
        if run_id and not run_id.endswith(f"_{label}"):
            continue
        if not measured_ok_rows(paths["result_csv"]):
            continue
        fingerprints[label] = {
            "repeat": fingerprint_value(manifest.get("repeat")),
            "warmup_runs": fingerprint_value(manifest.get("warmup_runs")),
        }
    return fingerprints


def discover_existing_point_labels(output_dir: pathlib.Path) -> List[str]:
    runs_dir = output_dir / "runs"
    if not runs_dir.is_dir():
        return []
    labels: List[str] = []
    for run_dir in sorted(runs_dir.glob("ws*m_f*")):
        if not run_dir.is_dir():
            continue
        point = parse_point_label(run_dir.name)
        if point is None:
            continue
        labels.append(point.label)
    return labels


def enforce_existing_output_contract(output_dir: pathlib.Path, points: Sequence[SweepPoint], args: argparse.Namespace) -> None:
    requested_labels = [point.label for point in points]
    requested_label_set = set(requested_labels)
    if len(requested_labels) != len(requested_label_set):
        raise RuntimeError("requested point set contains duplicates")

    plan_csv = output_dir / "plan.csv"
    existing_plan_labels: List[str] = load_existing_plan_labels(plan_csv) if plan_csv.is_file() else []
    existing_point_labels = discover_existing_point_labels(output_dir)
    existing_success_fingerprints = discover_existing_success_point_fingerprints(output_dir)
    authoritative_set = set(existing_plan_labels).union(existing_point_labels)
    if existing_plan_labels and authoritative_set != requested_label_set:
        raise RuntimeError(
            "existing output dir point set mismatch; refusing to rewrite canonical root summaries. "
            f"output_dir={output_dir} existing_point_count={len(authoritative_set)} requested_point_count={len(requested_label_set)} "
            f"existing_labels={','.join(sorted(authoritative_set))} requested_labels={','.join(requested_labels)}"
        )
    if not existing_plan_labels and authoritative_set and not authoritative_set.issubset(requested_label_set):
        raise RuntimeError(
            "existing output dir includes point dirs outside requested point set; refusing to rewrite canonical root summaries. "
            f"output_dir={output_dir} existing_point_count={len(authoritative_set)} requested_point_count={len(requested_label_set)} "
            f"existing_labels={','.join(sorted(authoritative_set))} requested_labels={','.join(requested_labels)}"
        )

    requested_repeat = fingerprint_value(args.repeat)
    requested_warmup = fingerprint_value(args.warmup_runs)
    for label, fingerprint in sorted(existing_success_fingerprints.items()):
        existing_repeat = fingerprint.get("repeat", "")
        existing_warmup = fingerprint.get("warmup_runs", "")
        if existing_repeat and existing_repeat != requested_repeat:
            raise RuntimeError(
                f"existing point fingerprint mismatch (repeat): output_dir={output_dir} label={label} "
                f"existing_repeat={existing_repeat} requested_repeat={requested_repeat}"
            )
        if existing_warmup and existing_warmup != requested_warmup:
            raise RuntimeError(
                f"existing point fingerprint mismatch (warmup_runs): output_dir={output_dir} label={label} "
                f"existing_warmup_runs={existing_warmup} requested_warmup_runs={requested_warmup}"
            )


def point_run_paths(output_dir: pathlib.Path, point: SweepPoint) -> Dict[str, pathlib.Path]:
    run_dir = output_dir / "runs" / point.label
    return {
        "run_dir": run_dir,
        "result_csv": run_dir / "results.csv",
        "aggregate_summary_json": run_dir / "aggregate_summary.json",
        "decision_out": run_dir / "decision.out",
        "manifest_json": run_dir / "manifest.json",
        "stdout_log": output_dir / "logs" / f"{point.label}.stdout.log",
        "stderr_log": output_dir / "logs" / f"{point.label}.stderr.log",
    }


def expected_point_fingerprint(point: SweepPoint, args: argparse.Namespace, output_dir: pathlib.Path) -> Dict[str, str]:
    planned_samples = args.warmup_runs + args.repeat
    return {
        "run_id": f"{output_dir.name}_{point.label}",
        "status": "SUCCESS",
        "total_bytes": fingerprint_value(point.total_bytes),
        "fsync_interval_ops_requested": fingerprint_value(point.fsync_interval_ops),
        "fsync_interval_ops_effective": fingerprint_value(point.fsync_interval_ops),
        "warmup_runs": fingerprint_value(args.warmup_runs),
        "repeat": fingerprint_value(args.repeat),
        "backends": "tachyon",
        "workloads": "sequential",
        "planned_samples_per_case": fingerprint_value(planned_samples),
        "planned_sample_count": fingerprint_value(planned_samples),
    }


def actual_point_fingerprint(paths: Dict[str, pathlib.Path]) -> Optional[Dict[str, str]]:
    manifest = read_json_payload(paths["manifest_json"])
    if manifest is None:
        return None
    return {
        "run_id": fingerprint_value(manifest.get("run_id")),
        "status": fingerprint_value(manifest.get("status")),
        "total_bytes": fingerprint_value(manifest.get("total_bytes")),
        "fsync_interval_ops_requested": fingerprint_value(manifest.get("fsync_interval_ops_requested")),
        "fsync_interval_ops_effective": fingerprint_value(manifest.get("fsync_interval_ops_effective")),
        "warmup_runs": fingerprint_value(manifest.get("warmup_runs")),
        "repeat": fingerprint_value(manifest.get("repeat")),
        "backends": fingerprint_value(manifest.get("backends")),
        "workloads": fingerprint_value(manifest.get("workloads")),
        "planned_samples_per_case": fingerprint_value(manifest.get("planned_samples_per_case")),
        "planned_sample_count": fingerprint_value(manifest.get("planned_sample_count")),
    }


def fingerprint_mismatches(expected: Dict[str, str], actual: Dict[str, str]) -> List[str]:
    mismatches: List[str] = []
    for key, expected_value in expected.items():
        actual_value = actual.get(key, "")
        if actual_value != expected_value:
            mismatches.append(f"{key}: expected={expected_value} actual={actual_value}")
    return mismatches


def existing_point_is_success(paths: Dict[str, pathlib.Path], point: SweepPoint, args: argparse.Namespace, output_dir: pathlib.Path) -> bool:
    present_keys = [key for key in REQUIRED_POINT_SUCCESS_KEYS if paths[key].exists()]
    if not present_keys:
        return False
    actual = actual_point_fingerprint(paths)
    if actual is None:
        return False
    mismatches = fingerprint_mismatches(expected_point_fingerprint(point, args, output_dir), actual)
    if mismatches:
        return False
    if any(not paths[key].is_file() for key in REQUIRED_POINT_SUCCESS_KEYS):
        return False
    if read_env_key(paths["decision_out"], "THESIS_SUITE_STATUS") != "SUCCESS":
        return False
    rows = measured_ok_rows(paths["result_csv"])
    if len(rows) != args.repeat:
        return False
    return True


def run_point(point: SweepPoint, args: argparse.Namespace, output_dir: pathlib.Path) -> Dict[str, object]:
    paths = point_run_paths(output_dir, point)
    paths["stdout_log"].parent.mkdir(parents=True, exist_ok=True)

    if args.skip_existing and existing_point_is_success(paths, point, args, output_dir):
        rows = measured_ok_rows(paths["result_csv"])
        summary = summarize_result_rows(rows) if rows else {}
        return {
            "working_set_mib": point.working_set_mib,
            "total_bytes": point.total_bytes,
            "fsync_interval_ops": point.fsync_interval_ops,
            "status": "SUCCESS" if summary else "FAILED",
            "run_rc": 0 if summary else 1,
            "skipped_existing": 1,
            "throughput_mib_per_s": summary.get("throughput_mib_per_s", ""),
            "sync_wait_seconds": summary.get("sync_wait_seconds", ""),
            "avg_latency_us": summary.get("avg_latency_us", ""),
            "p99_us": summary.get("p99_us", ""),
            "elapsed_seconds": summary.get("elapsed_seconds", ""),
            "measured_rows": int(summary.get("measured_rows", 0.0)) if summary else 0,
            "run_dir": str(paths["run_dir"]),
            "result_csv": str(paths["result_csv"]),
            "aggregate_summary_json": str(paths["aggregate_summary_json"]),
            "decision_out": str(paths["decision_out"]),
            "manifest_json": str(paths["manifest_json"]),
            "stdout_log": str(paths["stdout_log"]),
            "stderr_log": str(paths["stderr_log"]),
        }

    cmd = [
        sys.executable,
        str(REPO_ROOT / "tests/benchmarks/run_thesis_final_suite.py"),
        "--backends",
        "tachyon",
        "--workloads",
        "sequential",
        "--total-bytes",
        str(point.total_bytes),
        "--fsync-interval-ops",
        str(point.fsync_interval_ops),
        "--warmup-runs",
        str(args.warmup_runs),
        "--repeat",
        str(args.repeat),
        "--cleanup-targets",
        "--output-dir",
        str(paths["run_dir"]),
        "--run-id",
        f"{output_dir.name}_{point.label}",
    ]
    with paths["stdout_log"].open("w", encoding="utf-8") as stdout_fp, paths["stderr_log"].open("w", encoding="utf-8") as stderr_fp:
        proc = subprocess.run(cmd, cwd=REPO_ROOT, stdout=stdout_fp, stderr=stderr_fp)

    rows = measured_ok_rows(paths["result_csv"]) if paths["result_csv"].is_file() else []
    summary = summarize_result_rows(rows) if rows else {}
    status = "SUCCESS" if proc.returncode == 0 and summary else "FAILED"
    return {
        "working_set_mib": point.working_set_mib,
        "total_bytes": point.total_bytes,
        "fsync_interval_ops": point.fsync_interval_ops,
        "status": status,
        "run_rc": proc.returncode,
        "skipped_existing": 0,
        "throughput_mib_per_s": summary.get("throughput_mib_per_s", ""),
        "sync_wait_seconds": summary.get("sync_wait_seconds", ""),
        "avg_latency_us": summary.get("avg_latency_us", ""),
        "p99_us": summary.get("p99_us", ""),
        "elapsed_seconds": summary.get("elapsed_seconds", ""),
        "measured_rows": int(summary.get("measured_rows", 0.0)) if summary else 0,
        "run_dir": str(paths["run_dir"]),
        "result_csv": str(paths["result_csv"]),
        "aggregate_summary_json": str(paths["aggregate_summary_json"]),
        "decision_out": str(paths["decision_out"]),
        "manifest_json": str(paths["manifest_json"]),
        "stdout_log": str(paths["stdout_log"]),
        "stderr_log": str(paths["stderr_log"]),
    }


def main() -> int:
    args = parse_args()
    output_dir = pathlib.Path(args.output_dir).expanduser()
    if not output_dir.is_absolute():
        output_dir = (REPO_ROOT / output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    points = build_points(args)
    enforce_existing_output_contract(output_dir, points, args)
    plan_rows = [
        {
            "working_set_mib": point.working_set_mib,
            "total_bytes": point.total_bytes,
            "fsync_interval_ops": point.fsync_interval_ops,
            "label": point.label,
            "run_dir": str(point_run_paths(output_dir, point)["run_dir"]),
        }
        for point in points
    ]
    write_csv(output_dir / "plan.csv", ("working_set_mib", "total_bytes", "fsync_interval_ops", "label", "run_dir"), plan_rows)

    started_at = utc_now()
    summary_rows: List[Dict[str, object]] = []
    failed = False
    for point in points:
        print(f"[x8] START ws={point.working_set_mib}MiB fsync_interval_ops={point.fsync_interval_ops}", flush=True)
        row = run_point(point, args, output_dir)
        summary_rows.append(row)
        print(
            f"[x8] DONE ws={point.working_set_mib}MiB fsync_interval_ops={point.fsync_interval_ops} "
            f"status={row['status']} throughput={row['throughput_mib_per_s']} sync_wait={row['sync_wait_seconds']}",
            flush=True,
        )
        if row["status"] != "SUCCESS":
            failed = True
            if args.fail_fast:
                break

    fieldnames = (
        "working_set_mib",
        "total_bytes",
        "fsync_interval_ops",
        "status",
        "run_rc",
        "skipped_existing",
        "throughput_mib_per_s",
        "sync_wait_seconds",
        "avg_latency_us",
        "p99_us",
        "elapsed_seconds",
        "measured_rows",
        "run_dir",
        "result_csv",
        "aggregate_summary_json",
        "decision_out",
        "manifest_json",
        "stdout_log",
        "stderr_log",
    )
    write_csv(output_dir / "sweep_summary.csv", fieldnames, summary_rows)

    ended_at = utc_now()
    successful_rows = [row for row in summary_rows if row["status"] == "SUCCESS"]
    payload = {
        "run_id": output_dir.name,
        "started_at_utc": started_at,
        "ended_at_utc": ended_at,
        "status": "SUCCESS" if not failed and len(successful_rows) == len(points) else "FAILED",
        "point_count": len(points),
        "successful_point_count": len(successful_rows),
        "working_set_mib": parse_int_list(args.working_set_mib, field="working_set_mib", positive_only=True),
        "fsync_interval_ops": parse_int_list(args.fsync_interval_ops, field="fsync_interval_ops", positive_only=False),
        "repeat": args.repeat,
        "warmup_runs": args.warmup_runs,
        "summary_csv": str(output_dir / "sweep_summary.csv"),
        "plan_csv": str(output_dir / "plan.csv"),
    }
    write_json(output_dir / "sweep_summary.json", payload)

    decision_lines = [
        f"X8_JOINT_SWEEP_STATUS={payload['status']}",
        f"X8_JOINT_SWEEP_OUTPUT_DIR={output_dir}",
        f"X8_JOINT_SWEEP_SUMMARY_CSV={output_dir / 'sweep_summary.csv'}",
        f"X8_JOINT_SWEEP_SUMMARY_JSON={output_dir / 'sweep_summary.json'}",
        f"X8_JOINT_SWEEP_POINT_COUNT={payload['point_count']}",
        f"X8_JOINT_SWEEP_SUCCESSFUL_POINT_COUNT={payload['successful_point_count']}",
        f"X8_JOINT_SWEEP_REPEAT={args.repeat}",
        f"X8_JOINT_SWEEP_WARMUP_RUNS={args.warmup_runs}",
    ]
    (output_dir / "decision.out").write_text("\n".join(decision_lines) + "\n", encoding="utf-8")
    return 0 if payload["status"] == "SUCCESS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
