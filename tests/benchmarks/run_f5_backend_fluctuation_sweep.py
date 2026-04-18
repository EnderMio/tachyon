#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import json
import os
import pathlib
import shlex
import socket
import subprocess
import sys
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple


REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
DEFAULT_OUTPUT_ROOT = REPO_ROOT / ".tachyon-validation" / "experiments"
DEFAULT_REPEAT = 3
DEFAULT_TOTAL_BYTES = 512 * 1024 * 1024
DEFAULT_PROFILE_TIMEOUT_SEC = 900
DEFAULT_ENDPOINT = "http://127.0.0.1:4566"
DEFAULT_DEVICE = "lo"


@dataclass(frozen=True)
class FluctuationProfile:
    label: str
    delay_ms: float
    jitter_ms: float


DEFAULT_PROFILES: Sequence[FluctuationProfile] = (
    FluctuationProfile("bf0", 0.0, 0.0),
    FluctuationProfile("bf5j1", 5.0, 1.0),
    FluctuationProfile("bf15j5", 15.0, 5.0),
    FluctuationProfile("bf40j15", 40.0, 15.0),
)


def utc_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Run the F5 backend fluctuation sweep by applying tc/netem delay+jitter "
            "profiles to the local S3 endpoint and collecting thesis benchmark artifacts."
        )
    )
    parser.add_argument("--run-id", default=f"paper_f5_backend_fluctuation_{time.strftime('%Y%m%d_%H%M%S')}")
    parser.add_argument("--output-root", type=pathlib.Path, default=DEFAULT_OUTPUT_ROOT)
    parser.add_argument("--repeat", type=int, default=DEFAULT_REPEAT)
    parser.add_argument("--total-bytes", type=int, default=DEFAULT_TOTAL_BYTES)
    parser.add_argument("--profile-timeout-sec", type=int, default=DEFAULT_PROFILE_TIMEOUT_SEC)
    parser.add_argument("--endpoint", default=os.environ.get("S3_ENDPOINT", DEFAULT_ENDPOINT))
    parser.add_argument("--device", default=DEFAULT_DEVICE)
    parser.add_argument("--dry-run", action="store_true")
    return parser.parse_args()


def tc_run(args: Sequence[str], *, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["tc", *args],
        cwd=str(REPO_ROOT),
        text=True,
        capture_output=True,
        check=check,
    )


def qdisc_state(device: str) -> str:
    proc = tc_run(["qdisc", "show", "dev", device], check=False)
    return (proc.stdout or proc.stderr).strip()


def clear_root_qdisc(device: str) -> None:
    tc_run(["qdisc", "del", "dev", device, "root"], check=False)


def ensure_noqueue_root(device: str) -> None:
    state = qdisc_state(device)
    if not state.startswith("qdisc noqueue 0: root"):
        raise RuntimeError(f"unexpected base qdisc on {device}: {state}")


def parse_endpoint_host_port(endpoint: str) -> Tuple[str, int]:
    from urllib.parse import urlparse

    raw = endpoint.strip()
    if "://" not in raw:
        raw = "http://" + raw
    parsed = urlparse(raw)
    host = parsed.hostname or ""
    if not host:
        raise RuntimeError(f"invalid endpoint: {endpoint}")
    port = parsed.port
    if port is None:
        port = 443 if parsed.scheme == "https" else 80
    return host, port


def resolve_loopback_ipv4(host: str, port: int) -> str:
    infos = socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM)
    if not infos:
        raise RuntimeError(f"failed to resolve endpoint host: {host}:{port}")
    for info in infos:
        ip = info[4][0]
        if ip.startswith("127."):
            return ip
    raise RuntimeError(f"endpoint is not loopback IPv4: {host}:{port}")


def apply_profile(device: str, target_ip: str, target_port: int, profile: FluctuationProfile) -> None:
    clear_root_qdisc(device)
    if profile.delay_ms <= 0.0 and profile.jitter_ms <= 0.0:
        ensure_noqueue_root(device)
        return

    tc_run(["qdisc", "replace", "dev", device, "root", "handle", "1:", "prio", "bands", "3"])
    netem_args = [
        "qdisc",
        "replace",
        "dev",
        device,
        "parent",
        "1:3",
        "handle",
        "30:",
        "netem",
        "delay",
        f"{profile.delay_ms:g}ms",
    ]
    if profile.jitter_ms > 0.0:
        netem_args.append(f"{profile.jitter_ms:g}ms")
    tc_run(netem_args)
    tc_run(
        [
            "filter",
            "add",
            "dev",
            device,
            "protocol",
            "ip",
            "parent",
            "1:0",
            "prio",
            "3",
            "u32",
            "match",
            "ip",
            "dst",
            f"{target_ip}/32",
            "match",
            "ip",
            "dport",
            str(target_port),
            "0xffff",
            "flowid",
            "1:3",
        ]
    )
    tc_run(
        [
            "filter",
            "add",
            "dev",
            device,
            "protocol",
            "ip",
            "parent",
            "1:0",
            "prio",
            "3",
            "u32",
            "match",
            "ip",
            "src",
            f"{target_ip}/32",
            "match",
            "ip",
            "sport",
            str(target_port),
            "0xffff",
            "flowid",
            "1:3",
        ]
    )


def read_csv_rows(path: pathlib.Path) -> List[Dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def optional_float(value: Any) -> Optional[float]:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def derive_thesis_rows(result_csv: pathlib.Path) -> List[Dict[str, str]]:
    rows = read_csv_rows(result_csv)
    derived: List[Dict[str, str]] = []
    for row in rows:
        item = dict(row)
        write_seconds = optional_float(row.get("write_seconds"))
        write_ops = optional_float(row.get("write_ops"))
        read_seconds = optional_float(row.get("read_seconds"))
        read_ops = optional_float(row.get("read_ops"))
        barrier_seconds = optional_float(row.get("barrier_seconds")) or 0.0
        close_seconds = optional_float(row.get("close_seconds")) or 0.0
        item["write_avg_latency_us"] = "" if not write_seconds or not write_ops else f"{(write_seconds / write_ops) * 1_000_000.0:.6f}"
        item["read_avg_latency_us"] = "" if not read_seconds or not read_ops else f"{(read_seconds / read_ops) * 1_000_000.0:.6f}"
        item["sync_wait_seconds"] = f"{(barrier_seconds + close_seconds):.6f}"
        derived.append(item)
    return derived


def mean_metric(rows: Sequence[Dict[str, str]], field: str) -> Optional[float]:
    values = [optional_float(row.get(field)) for row in rows]
    filtered = [value for value in values if value is not None]
    if not filtered:
        return None
    return sum(filtered) / float(len(filtered))


def max_mean(rows: Sequence[Dict[str, str]], fields: Sequence[str]) -> Optional[float]:
    values = [mean_metric(rows, field) for field in fields]
    filtered = [value for value in values if value is not None]
    if not filtered:
        return None
    return max(filtered)


def read_env_key(path: pathlib.Path, key: str) -> str:
    if not path.is_file():
        return ""
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith(f"{key}="):
            return line.split("=", 1)[1]
    return ""


def summarize_run(run_dir: pathlib.Path) -> Dict[str, Any]:
    result_csv = run_dir / "results.csv"
    aggregate_path = run_dir / "aggregate_summary.json"
    decision_path = run_dir / "decision.out"
    manifest_path = run_dir / "manifest.json"
    if not result_csv.is_file() or not aggregate_path.is_file() or not decision_path.is_file() or not manifest_path.is_file():
        raise RuntimeError(f"incomplete run artifacts: {run_dir}")
    rows = [
        row
        for row in derive_thesis_rows(result_csv)
        if row.get("backend") == "tachyon" and row.get("workload") == "sequential" and row.get("status") == "ok"
    ]
    if not rows:
        raise RuntimeError(f"missing tachyon sequential success rows: {run_dir}")
    return {
        "throughput_mib_per_s": mean_metric(rows, "throughput_mib_per_s"),
        "elapsed_seconds": mean_metric(rows, "elapsed_seconds"),
        "avg_latency_us": max_mean(rows, ("write_avg_latency_us", "read_avg_latency_us")),
        "p95_us": max_mean(rows, ("write_p95_us", "read_p95_us")),
        "p99_us": max_mean(rows, ("write_p99_us", "read_p99_us")),
        "sync_wait_seconds": mean_metric(rows, "sync_wait_seconds"),
        "run_dir": str(run_dir),
        "result_csv": str(result_csv),
        "aggregate_summary_json": str(aggregate_path),
        "decision_out": str(decision_path),
        "manifest_json": str(manifest_path),
        "suite_status": read_env_key(decision_path, "THESIS_SUITE_STATUS"),
        "failed_cases": read_env_key(decision_path, "THESIS_SUITE_FAILED_CASES"),
    }


def write_csv(path: pathlib.Path, header: Sequence[str], rows: Sequence[Sequence[Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(list(header))
        for row in rows:
            writer.writerow(list(row))


def run_profile(
    profile: FluctuationProfile,
    *,
    run_root: pathlib.Path,
    endpoint: str,
    device: str,
    target_ip: str,
    target_port: int,
    repeat: int,
    total_bytes: int,
    profile_timeout_sec: int,
    dry_run: bool,
) -> Dict[str, Any]:
    profile_dir = run_root / profile.label
    profile_dir.mkdir(parents=True, exist_ok=True)
    runner_stdout = profile_dir / "runner.stdout.log"
    runner_stderr = profile_dir / "runner.stderr.log"
    run_id = f"{run_root.name}_{profile.label}"
    run_dir = profile_dir / "thesis_run"

    ensure_noqueue_root(device)
    apply_profile(device, target_ip, target_port, profile)
    try:
        if dry_run:
            command = (
                "source ./tachyon.env >/dev/null 2>&1 && "
                f"python3 tests/benchmarks/run_thesis_final_suite.py --backends tachyon "
                f"--workloads sequential --repeat {repeat} --total-bytes {total_bytes} "
                f"--cleanup-targets --run-id {shlex.quote(run_id)} "
                f"--output-dir {shlex.quote(str(run_dir))} --dry-run"
            )
            rc = 0
            stdout = command + "\n"
            stderr = ""
        else:
            command = (
                "source ./tachyon.env >/dev/null 2>&1 && "
                f"python3 tests/benchmarks/run_thesis_final_suite.py --backends tachyon "
                f"--workloads sequential --repeat {repeat} --total-bytes {total_bytes} "
                f"--cleanup-targets --run-id {shlex.quote(run_id)} "
                f"--output-dir {shlex.quote(str(run_dir))}"
            )
            proc = subprocess.run(
                ["bash", "-lc", command],
                cwd=str(REPO_ROOT),
                text=True,
                capture_output=True,
                timeout=profile_timeout_sec,
            )
            rc = proc.returncode
            stdout = proc.stdout
            stderr = proc.stderr
        runner_stdout.write_text(stdout, encoding="utf-8")
        runner_stderr.write_text(stderr, encoding="utf-8")
        if rc != 0:
            raise RuntimeError(f"profile {profile.label} failed rc={rc}")
        summary = summarize_run(run_dir) if not dry_run else {
            "throughput_mib_per_s": None,
            "elapsed_seconds": None,
            "avg_latency_us": None,
            "p95_us": None,
            "p99_us": None,
            "sync_wait_seconds": None,
            "run_dir": str(run_dir),
            "result_csv": str(run_dir / "results.csv"),
            "aggregate_summary_json": str(run_dir / "aggregate_summary.json"),
            "decision_out": str(run_dir / "decision.out"),
            "manifest_json": str(run_dir / "manifest.json"),
            "suite_status": "DRY_RUN",
            "failed_cases": "0",
        }
        summary.update(
            {
                "label": profile.label,
                "delay_ms": profile.delay_ms,
                "jitter_ms": profile.jitter_ms,
                "runner_stdout": str(runner_stdout),
                "runner_stderr": str(runner_stderr),
            }
        )
        return summary
    finally:
        clear_root_qdisc(device)
        ensure_noqueue_root(device)


def main() -> int:
    args = parse_args()
    if args.repeat <= 0:
        raise SystemExit("--repeat must be > 0")
    if args.total_bytes <= 0:
        raise SystemExit("--total-bytes must be > 0")
    if args.profile_timeout_sec <= 0:
        raise SystemExit("--profile-timeout-sec must be > 0")

    run_root = args.output_root / args.run_id
    run_root.mkdir(parents=True, exist_ok=True)
    host, port = parse_endpoint_host_port(args.endpoint)
    target_ip = resolve_loopback_ipv4(host, port)

    manifest = {
        "run_id": args.run_id,
        "generated_at_utc": utc_now(),
        "endpoint": args.endpoint,
        "target_host": host,
        "target_ip": target_ip,
        "target_port": port,
        "device": args.device,
        "repeat": args.repeat,
        "total_bytes": args.total_bytes,
        "profile_timeout_sec": args.profile_timeout_sec,
        "profiles": [
            {
                "label": profile.label,
                "delay_ms": profile.delay_ms,
                "jitter_ms": profile.jitter_ms,
            }
            for profile in DEFAULT_PROFILES
        ],
        "dry_run": bool(args.dry_run),
    }
    (run_root / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    rows: List[Dict[str, Any]] = []
    status = "SUCCESS"
    failure_reason = "NONE"
    for profile in DEFAULT_PROFILES:
        try:
            row = run_profile(
                profile,
                run_root=run_root,
                endpoint=args.endpoint,
                device=args.device,
                target_ip=target_ip,
                target_port=port,
                repeat=args.repeat,
                total_bytes=args.total_bytes,
                profile_timeout_sec=args.profile_timeout_sec,
                dry_run=args.dry_run,
            )
            rows.append(row)
        except Exception as exc:  # noqa: BLE001
            status = "FAILED"
            failure_reason = f"{profile.label}:{exc}"
            break

    write_csv(
        run_root / "sweep_summary.csv",
        (
            "label",
            "delay_ms",
            "jitter_ms",
            "throughput_mib_per_s",
            "elapsed_seconds",
            "avg_latency_us",
            "p95_us",
            "p99_us",
            "sync_wait_seconds",
            "suite_status",
            "failed_cases",
            "run_dir",
            "result_csv",
            "aggregate_summary_json",
            "decision_out",
            "manifest_json",
            "runner_stdout",
            "runner_stderr",
        ),
        [
            (
                row.get("label", ""),
                row.get("delay_ms", ""),
                row.get("jitter_ms", ""),
                row.get("throughput_mib_per_s", ""),
                row.get("elapsed_seconds", ""),
                row.get("avg_latency_us", ""),
                row.get("p95_us", ""),
                row.get("p99_us", ""),
                row.get("sync_wait_seconds", ""),
                row.get("suite_status", ""),
                row.get("failed_cases", ""),
                row.get("run_dir", ""),
                row.get("result_csv", ""),
                row.get("aggregate_summary_json", ""),
                row.get("decision_out", ""),
                row.get("manifest_json", ""),
                row.get("runner_stdout", ""),
                row.get("runner_stderr", ""),
            )
            for row in rows
        ],
    )
    (run_root / "sweep_summary.json").write_text(
        json.dumps(
            {
                "run_id": args.run_id,
                "generated_at_utc": utc_now(),
                "status": status,
                "failure_reason": failure_reason,
                "row_count": len(rows),
                "rows": rows,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    (run_root / "decision.out").write_text(
        "\n".join(
            [
                f"F5_BACKEND_FLUCTUATION_RUN_ID={args.run_id}",
                f"F5_BACKEND_FLUCTUATION_OUTPUT_DIR={run_root}",
                f"F5_BACKEND_FLUCTUATION_STATUS={status}",
                f"F5_BACKEND_FLUCTUATION_FAILURE_REASON={failure_reason}",
                f"F5_BACKEND_FLUCTUATION_PROFILE_COUNT={len(DEFAULT_PROFILES)}",
                f"F5_BACKEND_FLUCTUATION_COMPLETED_COUNT={len(rows)}",
                f"F5_BACKEND_FLUCTUATION_SUMMARY_CSV={run_root / 'sweep_summary.csv'}",
                f"F5_BACKEND_FLUCTUATION_SUMMARY_JSON={run_root / 'sweep_summary.json'}",
                f"F5_BACKEND_FLUCTUATION_MANIFEST_JSON={run_root / 'manifest.json'}",
                "",
            ]
        ),
        encoding="utf-8",
    )
    if status != "SUCCESS":
        print(f"[F5-Fluctuation] FAILED: {failure_reason}", file=sys.stderr)
        return 1
    print(f"[F5-Fluctuation] SUCCESS run_root={run_root}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
