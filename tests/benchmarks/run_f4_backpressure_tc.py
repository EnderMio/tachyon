#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import math
import os
import pathlib
import re
import shlex
import socket
import statistics
import subprocess
import sys
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Mapping, Optional, Sequence


DEFAULT_OUTPUT_ROOT = pathlib.Path("tests/benchmarks/runs")
DEFAULT_RATE_FACTORS: Sequence[tuple[str, float]] = (
    ("control_above_lambda", 1.2),
    ("near_threshold", 0.9),
    ("moderate", 0.7),
    ("heavy", 0.5),
)
DEFAULT_BACKEND = "tachyon"
DEFAULT_WORKLOAD = "pipeline_transform"
DEFAULT_REPEAT = 1
DEFAULT_WARMUP_RUNS = 0
DEFAULT_FITS_WIDTH = 16384
DEFAULT_FITS_HEIGHT = 8192
DEFAULT_PAGE_SIZE_BYTES = 4 * 1024 * 1024
DEFAULT_DRY_RUN_HIGH_PAGES = 216
DEFAULT_DRY_RUN_LOW_PAGES = 178
DEFAULT_DRY_RUN_LAMBDA_MIB_PER_S = 64.0
DEFAULT_LOCALSTACK_HOST = "127.0.0.1"
DEFAULT_LOCALSTACK_PORT = 4566
TC_ROOT_HANDLE = "1:"
TC_LIMIT_CLASSID = "1:10"
TC_DEFAULT_CLASSID = "1:30"
WAIT_COMPLETE_RE = re.compile(
    r"\[Shim\]\[Backpressure\] event=wait_complete .* duration_ns=(?P<duration_ns>\d+)"
)
WORKER_NOTIFY_OPEN_RE = re.compile(r"\[Worker\]\[Backpressure\] event=notify_open\b")
DOCKER_PROXY_RE = re.compile(
    r"docker-proxy .*?-proto tcp .*?-host-port (?P<host_port>\d+) "
    r".*?-container-ip (?P<container_ip>\d+\.\d+\.\d+\.\d+) "
    r".*?-container-port (?P<container_port>\d+)"
)
MIB_BYTES = 1024 * 1024


@dataclass(frozen=True)
class RunPaths:
    output_dir: pathlib.Path
    results_csv: pathlib.Path
    aggregate_summary_json: pathlib.Path
    prediction_vs_observation_json: pathlib.Path
    rt_closure_episode_residuals_csv: pathlib.Path
    rt_closure_statistics_json: pathlib.Path
    rt_closure_statistics_md: pathlib.Path
    rate_plan_json: pathlib.Path
    tc_state_before_txt: pathlib.Path
    tc_state_after_txt: pathlib.Path
    manifest_json: pathlib.Path
    logs_dir: pathlib.Path
    subruns_dir: pathlib.Path


@dataclass(frozen=True)
class TcTarget:
    dev: str
    dst_ip: str
    dst_port: int


@dataclass(frozen=True)
class ProxyInstance:
    process: subprocess.Popen[str]
    listen_host: str
    listen_port: int
    ready_json: pathlib.Path
    metrics_json: pathlib.Path
    stdout_log: pathlib.Path
    stderr_log: pathlib.Path


def utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def utc_iso(ts: Optional[dt.datetime] = None) -> str:
    actual = ts or utc_now()
    return actual.isoformat().replace("+00:00", "Z")


def default_run_id() -> str:
    return utc_now().strftime("f4-backpressure-tc-%Y%m%dT%H%M%SZ")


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
        prediction_vs_observation_json=output_dir / "prediction_vs_observation.json",
        rt_closure_episode_residuals_csv=output_dir / "rt_closure_episode_residuals.csv",
        rt_closure_statistics_json=output_dir / "rt_closure_statistics.json",
        rt_closure_statistics_md=output_dir / "rt_closure_statistics.md",
        rate_plan_json=output_dir / "rate_plan.json",
        tc_state_before_txt=output_dir / "tc_state_before.txt",
        tc_state_after_txt=output_dir / "tc_state_after.txt",
        manifest_json=output_dir / "manifest.json",
        logs_dir=output_dir / "logs",
        subruns_dir=output_dir / "subruns",
    )


def write_json(path: pathlib.Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def build_rate_plan(lambda_in_mib_per_s: float) -> List[Dict[str, Any]]:
    return [
        {
            "rate_label": label,
            "factor": factor,
            "rate_limit_mib_per_s": round(lambda_in_mib_per_s * factor, 6),
        }
        for label, factor in DEFAULT_RATE_FACTORS
    ]


def predict_backpressure(
    *,
    lambda_in_mib_per_s: float,
    mu_out_configured_mib_per_s: Optional[float],
    mu_out_observed_mib_per_s: Optional[float],
    mu_evict_observed_mib_per_s: Optional[float] = None,
    high_pages: int,
    low_pages: int,
    page_size_bytes: int,
) -> Dict[str, Optional[float]]:
    delta_pages = max(0, int(high_pages) - int(low_pages))
    delta_gate_pages = delta_pages + 1 if int(high_pages) >= int(low_pages) else 0
    delta_watermark_bytes = delta_pages * int(page_size_bytes)
    delta_watermark_gate_bytes = delta_gate_pages * int(page_size_bytes)
    t_block_fluid_pred_configured = None
    t_block_gate_pred_configured = None
    if mu_out_configured_mib_per_s is not None and mu_out_configured_mib_per_s > 0.0:
        t_block_fluid_pred_configured = float(delta_watermark_bytes) / (
            mu_out_configured_mib_per_s * float(MIB_BYTES)
        )
        t_block_gate_pred_configured = float(delta_watermark_gate_bytes) / (
            mu_out_configured_mib_per_s * float(MIB_BYTES)
        )
    t_block_fluid_pred_observed = None
    t_block_gate_pred_observed = None
    if mu_out_observed_mib_per_s is not None and mu_out_observed_mib_per_s > 0.0:
        t_block_fluid_pred_observed = float(delta_watermark_bytes) / (
            mu_out_observed_mib_per_s * float(MIB_BYTES)
        )
        t_block_gate_pred_observed = float(delta_watermark_gate_bytes) / (
            mu_out_observed_mib_per_s * float(MIB_BYTES)
        )
    t_block_fluid_pred_evict_observed = None
    t_block_gate_pred_evict_observed = None
    if mu_evict_observed_mib_per_s is not None and mu_evict_observed_mib_per_s > 0.0:
        t_block_fluid_pred_evict_observed = float(delta_watermark_bytes) / (
            mu_evict_observed_mib_per_s * float(MIB_BYTES)
        )
        t_block_gate_pred_evict_observed = float(delta_watermark_gate_bytes) / (
            mu_evict_observed_mib_per_s * float(MIB_BYTES)
        )
    p_block_pred_configured = None
    if mu_out_configured_mib_per_s is not None and lambda_in_mib_per_s > 0.0:
        p_block_pred_configured = max(0.0, 1.0 - (mu_out_configured_mib_per_s / lambda_in_mib_per_s))
    p_block_pred_observed = None
    if mu_out_observed_mib_per_s is not None and lambda_in_mib_per_s > 0.0:
        p_block_pred_observed = max(0.0, 1.0 - (mu_out_observed_mib_per_s / lambda_in_mib_per_s))
    p_block_pred_evict_observed = None
    if mu_evict_observed_mib_per_s is not None and lambda_in_mib_per_s > 0.0:
        p_block_pred_evict_observed = max(0.0, 1.0 - (mu_evict_observed_mib_per_s / lambda_in_mib_per_s))
    return {
        "delta_watermark_bytes": float(delta_watermark_bytes),
        "delta_watermark_gate_bytes": float(delta_watermark_gate_bytes),
        "t_block_fluid_pred_configured": t_block_fluid_pred_configured,
        "t_block_gate_pred_configured": t_block_gate_pred_configured,
        "t_block_fluid_pred_observed": t_block_fluid_pred_observed,
        "t_block_gate_pred_observed": t_block_gate_pred_observed,
        "t_block_fluid_pred_evict_observed": t_block_fluid_pred_evict_observed,
        "t_block_gate_pred_evict_observed": t_block_gate_pred_evict_observed,
        "p_block_pred_configured": p_block_pred_configured,
        "p_block_pred_observed": p_block_pred_observed,
        "p_block_pred_evict_observed": p_block_pred_evict_observed,
        "t_block_pred_configured": t_block_fluid_pred_configured,
        "t_block_pred_observed": t_block_fluid_pred_observed,
        "p_block_pred": p_block_pred_configured,
    }


def _rate_limit_bits_per_sec(rate_limit_mib_per_s: float) -> int:
    return max(1, int(round(rate_limit_mib_per_s * float(MIB_BYTES) * 8.0)))


def parse_docker_proxy_targets(ps_text: str) -> List[TcTarget]:
    targets: List[TcTarget] = []
    seen = set()
    for line in ps_text.splitlines():
        match = DOCKER_PROXY_RE.search(line)
        if not match:
            continue
        host_port = int(match.group("host_port"))
        container_port = int(match.group("container_port"))
        if host_port != DEFAULT_LOCALSTACK_PORT or container_port != DEFAULT_LOCALSTACK_PORT:
            continue
        target = TcTarget(dev="docker0", dst_ip=match.group("container_ip"), dst_port=container_port)
        key = (target.dev, target.dst_ip, target.dst_port)
        if key in seen:
            continue
        seen.add(key)
        targets.append(target)
    return targets


def discover_tc_targets(repo_root: pathlib.Path) -> List[TcTarget]:
    targets: List[TcTarget] = [TcTarget(dev="lo", dst_ip=DEFAULT_LOCALSTACK_HOST, dst_port=DEFAULT_LOCALSTACK_PORT)]
    ps_result = run_command(["ps", "-ef"], repo_root)
    if ps_result.returncode == 0:
        for target in parse_docker_proxy_targets(ps_result.stdout):
            if target not in targets:
                targets.append(target)
    return targets


def build_tc_apply_commands(rate_limit_mib_per_s: float, targets: Sequence[TcTarget]) -> List[List[str]]:
    rate_bps = _rate_limit_bits_per_sec(rate_limit_mib_per_s)
    commands: List[List[str]] = []
    configured_devs = set()
    for target in targets:
        if target.dev not in configured_devs:
            configured_devs.add(target.dev)
            commands.extend(
                [
                    [
                        "tc",
                        "qdisc",
                        "replace",
                        "dev",
                        target.dev,
                        "root",
                        "handle",
                        TC_ROOT_HANDLE,
                        "htb",
                        "default",
                        "30",
                    ],
                    [
                        "tc",
                        "class",
                        "replace",
                        "dev",
                        target.dev,
                        "parent",
                        TC_ROOT_HANDLE,
                        "classid",
                        TC_LIMIT_CLASSID,
                        "htb",
                        "rate",
                        f"{rate_bps}bit",
                        "ceil",
                        f"{rate_bps}bit",
                        "burst",
                        "131072",
                    ],
                    [
                        "tc",
                        "class",
                        "replace",
                        "dev",
                        target.dev,
                        "parent",
                        TC_ROOT_HANDLE,
                        "classid",
                        TC_DEFAULT_CLASSID,
                        "htb",
                        "rate",
                        "100000000000bit",
                        "ceil",
                        "100000000000bit",
                        "burst",
                        "131072",
                    ],
                ]
            )
        commands.append(
            [
                "tc",
                "filter",
                "replace",
                "dev",
                target.dev,
                "protocol",
                "ip",
                "parent",
                TC_ROOT_HANDLE,
                "prio",
                "1",
                "u32",
                "match",
                "ip",
                "dst",
                f"{target.dst_ip}/32",
                "match",
                "ip",
                "protocol",
                "6",
                "0xff",
                "match",
                "ip",
                "dport",
                str(target.dst_port),
                "0xffff",
                "flowid",
                TC_LIMIT_CLASSID,
            ]
        )
    return commands


def build_tc_cleanup_commands(targets: Sequence[TcTarget]) -> List[List[str]]:
    commands: List[List[str]] = []
    seen = set()
    for target in targets:
        if target.dev in seen:
            continue
        seen.add(target.dev)
        commands.append(["tc", "qdisc", "del", "dev", target.dev, "root", "handle", TC_ROOT_HANDLE])
    return commands


def parse_backpressure_wait_metrics(stderr_text: str) -> Dict[str, float]:
    durations: List[int] = []
    for line in stderr_text.splitlines():
        match = WAIT_COMPLETE_RE.search(line)
        if not match:
            continue
        durations.append(int(match.group("duration_ns")))
    return {
        "backpressure_wait_episode_count": len(durations),
        "backpressure_wait_ns_total": sum(durations),
        "backpressure_wait_ns_max": 0 if not durations else max(durations),
        "backpressure_wait_ns_mean": 0 if not durations else float(sum(durations)) / float(len(durations)),
    }


def parse_wait_complete_durations(stderr_text: str) -> List[int]:
    durations: List[int] = []
    for line in stderr_text.splitlines():
        match = WAIT_COMPLETE_RE.search(line)
        if match:
            durations.append(int(match.group("duration_ns")))
    return durations


def parse_log_key_values(line: str) -> Dict[str, str]:
    parsed: Dict[str, str] = {}
    for token in line.split():
        if "=" not in token:
            continue
        key, value = token.split("=", 1)
        parsed[key] = value.rstrip(",")
    return parsed


def parse_evict_metrics(worker_text: str) -> Dict[str, Any]:
    durations: List[int] = []
    evicted_pages: List[int] = []
    sources: List[str] = []
    total_evicted_bytes = 0
    total_duration_ns = 0
    for line in worker_text.splitlines():
        if not WORKER_NOTIFY_OPEN_RE.search(line):
            continue
        parsed = parse_log_key_values(line)
        duration_ns = optional_int(parsed.get("gate_episode_duration_ns"))
        evicted = optional_int(parsed.get("evicted_pages_during_gate_episode"))
        page_size = optional_int(parsed.get("page_size_bytes")) or DEFAULT_PAGE_SIZE_BYTES
        source = parsed.get("source") or parsed.get("notify_open_source")
        if source and source not in sources:
            sources.append(source)
        if duration_ns is not None:
            durations.append(duration_ns)
            if duration_ns > 0:
                total_duration_ns += duration_ns
        if evicted is not None:
            evicted_pages.append(evicted)
            if duration_ns is not None and duration_ns > 0:
                total_evicted_bytes += evicted * page_size
    mu_evict_observed_mib_per_s = None
    if total_duration_ns > 0:
        mu_evict_observed_mib_per_s = (
            float(total_evicted_bytes) / float(MIB_BYTES) /
            (float(total_duration_ns) / 1_000_000_000.0)
        )
    return {
        "gate_episode_count": len(durations),
        "gate_episode_duration_ns_total": sum(durations),
        "gate_episode_duration_ns_max": 0 if not durations else max(durations),
        "gate_episode_duration_ns_mean": 0 if not durations else float(sum(durations)) / float(len(durations)),
        "evicted_pages_during_gate_episode_total": sum(evicted_pages),
        "evicted_pages_during_gate_episode_max": 0 if not evicted_pages else max(evicted_pages),
        "evicted_pages_during_gate_episode_mean": (
            0 if not evicted_pages else float(sum(evicted_pages)) / float(len(evicted_pages))
        ),
        "mu_evict_observed_mib_per_s": mu_evict_observed_mib_per_s,
        "notify_open_source": ",".join(sources),
    }


def parse_worker_notify_open_events(worker_text: str) -> List[Dict[str, Any]]:
    events: List[Dict[str, Any]] = []
    for line in worker_text.splitlines():
        if not WORKER_NOTIFY_OPEN_RE.search(line):
            continue
        parsed = parse_log_key_values(line)
        duration_ns = optional_int(parsed.get("gate_episode_duration_ns"))
        evicted = optional_int(parsed.get("evicted_pages_during_gate_episode"))
        if duration_ns is None or evicted is None:
            continue
        page_size = optional_int(parsed.get("page_size_bytes")) or DEFAULT_PAGE_SIZE_BYTES
        mu_evict = optional_float(parsed.get("mu_evict_observed_mib_per_s"))
        predicted_ns = duration_ns
        events.append(
            {
                "episode_id": optional_int(parsed.get("episode_id")),
                "source": parsed.get("source") or parsed.get("notify_open_source") or "",
                "used_pages_enter_throttled": optional_int(parsed.get("used_pages_enter_throttled")),
                "used_pages_notify_open": optional_int(parsed.get("used_pages_notify_open")),
                "evicted_pages_during_gate_episode": evicted,
                "page_size_bytes": page_size,
                "gate_episode_duration_ns": duration_ns,
                "mu_evict_observed_mib_per_s": mu_evict,
                "predicted_gate_duration_ns": predicted_ns,
            }
        )
    return events


def summarize_numeric(values: Sequence[float]) -> Optional[Dict[str, float]]:
    if not values:
        return None
    ordered = [float(value) for value in values]
    return {
        "count": float(len(ordered)),
        "min": min(ordered),
        "max": max(ordered),
        "mean": statistics.fmean(ordered),
        "median": statistics.median(ordered),
        "stddev": 0.0 if len(ordered) < 2 else statistics.stdev(ordered),
    }


def run_command(cmd: Sequence[str], cwd: pathlib.Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(list(cmd), cwd=str(cwd), capture_output=True, text=True, check=False)


def snapshot_tc_state(repo_root: pathlib.Path, targets: Sequence[TcTarget]) -> str:
    sections: List[str] = []
    seen = set()
    for target in targets:
        if target.dev in seen:
            continue
        seen.add(target.dev)
        qdisc_cmd = ["tc", "qdisc", "show", "dev", target.dev]
        filter_cmd = ["tc", "filter", "show", "dev", target.dev]
        qdisc = run_command(qdisc_cmd, repo_root)
        filters = run_command(filter_cmd, repo_root)
        sections.append(f"$ {' '.join(qdisc_cmd)}\n{qdisc.stdout}{qdisc.stderr}")
        sections.append(f"$ {' '.join(filter_cmd)}\n{filters.stdout}{filters.stderr}")
    return "\n".join(sections)


def detect_foreign_tc_state(tc_state_text: str) -> bool:
    lines = [line.strip() for line in tc_state_text.splitlines() if line.strip() and not line.startswith("$ ")]
    for line in lines:
        if line.startswith("qdisc noqueue 0: root"):
            continue
        if "handle 1:" in line or "1:10" in line or "1:30" in line:
            continue
        return True
    return False


def optional_float(value: Any) -> Optional[float]:
    if value in (None, ""):
        return None
    return float(value)


def optional_int(value: Any) -> Optional[int]:
    if value in (None, ""):
        return None
    return int(value)


def load_first_measured_row(results_csv: pathlib.Path, *, backend: str = DEFAULT_BACKEND) -> Dict[str, str]:
    with results_csv.open("r", encoding="utf-8", newline="") as fp:
        reader = csv.DictReader(fp)
        for row in reader:
            if row.get("backend") != backend:
                continue
            if row.get("workload") != DEFAULT_WORKLOAD:
                continue
            if row.get("sample_kind") == "warmup":
                continue
            return dict(row)
    raise RuntimeError(f"no measured {backend} row found in {results_csv}")


def _summary_metric(
    metrics: Mapping[str, Any],
    name: str,
    *,
    stat: str = "mean",
) -> str:
    payload = metrics.get(name)
    if not isinstance(payload, Mapping):
        return ""
    value = payload.get(stat)
    if value is None:
        return ""
    if name.endswith("_pages") or name in (
        "logical_write_bytes",
        "worker_network_upload_bytes",
        "upload_bytes",
    ):
        return str(int(round(float(value))))
    return str(float(value))


def load_suite_summary_row(subrun_dir: pathlib.Path, *, backend: str = DEFAULT_BACKEND) -> Dict[str, str]:
    summary_path = subrun_dir / "aggregate_summary.json"
    if not summary_path.is_file():
        return load_first_measured_row(subrun_dir / "results.csv", backend=backend)
    payload = json.loads(summary_path.read_text(encoding="utf-8"))
    for group in payload.get("groups", []):
        if group.get("backend") != backend or group.get("workload") != DEFAULT_WORKLOAD:
            continue
        metrics = group.get("metrics") or {}
        measured_rows = int(group.get("measured_rows") or 0)
        measured_ok_rows = int(group.get("measured_ok_rows") or 0)
        measured_failed_rows = int(group.get("measured_failed_rows") or 0)
        row = {
            "backend": backend,
            "workload": DEFAULT_WORKLOAD,
            "sample_kind": "aggregate",
            "sample_index": "",
            "temperature_label": "aggregate",
            "measured_rows": str(measured_rows),
            "measured_ok_rows": str(measured_ok_rows),
            "measured_failed_rows": str(measured_failed_rows),
            "status": "ok" if measured_failed_rows == 0 else "partial_failed",
            "error": "" if measured_failed_rows == 0 else f"measured_failed_rows={measured_failed_rows}",
            "elapsed_seconds": _summary_metric(metrics, "elapsed_seconds"),
            "write_p95_latency_us": _summary_metric(metrics, "write_p95_latency_us"),
            "write_p99_latency_us": _summary_metric(metrics, "write_p99_latency_us"),
            "foreground_completion_seconds": _summary_metric(metrics, "foreground_completion_seconds"),
            "background_object_store_completion_seconds": _summary_metric(
                metrics,
                "background_object_store_completion_seconds",
            ),
            "backend_drain_after_foreground_seconds": _summary_metric(
                metrics,
                "backend_drain_after_foreground_seconds",
            ),
            "sync_wait_seconds": _summary_metric(metrics, "sync_wait_seconds"),
            "logical_write_bytes": _summary_metric(metrics, "logical_write_bytes"),
            "worker_network_upload_bytes": _summary_metric(metrics, "worker_network_upload_bytes"),
            "upload_bytes": _summary_metric(metrics, "upload_bytes"),
            "backpressure_high_pages": _summary_metric(metrics, "backpressure_high_pages"),
            "backpressure_low_pages": _summary_metric(metrics, "backpressure_low_pages"),
        }
        if not row["logical_write_bytes"]:
            first_row = load_first_measured_row(subrun_dir / "results.csv", backend=backend)
            row["logical_write_bytes"] = first_row.get("logical_write_bytes", "")
        if not row["worker_network_upload_bytes"] and not row["upload_bytes"]:
            first_row = load_first_measured_row(subrun_dir / "results.csv", backend=backend)
            row["worker_network_upload_bytes"] = first_row.get("worker_network_upload_bytes", "")
            row["upload_bytes"] = first_row.get("upload_bytes", "")
        if not row["backpressure_high_pages"] or not row["backpressure_low_pages"]:
            first_row = load_first_measured_row(subrun_dir / "results.csv", backend=backend)
            if not row["backpressure_high_pages"]:
                row["backpressure_high_pages"] = first_row.get("backpressure_high_pages", "")
            if not row["backpressure_low_pages"]:
                row["backpressure_low_pages"] = first_row.get("backpressure_low_pages", "")
        return row
    return load_first_measured_row(subrun_dir / "results.csv", backend=backend)


def find_stderr_log(subrun_dir: pathlib.Path, *, backend: str = DEFAULT_BACKEND) -> pathlib.Path:
    matches = sorted((subrun_dir / "logs").glob(f"{backend}_{DEFAULT_WORKLOAD}__*.stderr.log"))
    if not matches:
        raise FileNotFoundError(f"no stderr log found under {subrun_dir / 'logs'}")
    return matches[0]


def _sample_id_from_log_path(path: pathlib.Path, suffix: str) -> str:
    prefix = f"{DEFAULT_WORKLOAD}__"
    stem = path.name
    if stem.endswith(suffix):
        stem = stem[: -len(suffix)]
    marker = "__"
    if marker in stem:
        return stem.split(marker, 1)[1]
    if stem.startswith(prefix):
        return stem[len(prefix):]
    return stem


def read_stderr_log_text(subrun_dir: pathlib.Path, *, backend: str = DEFAULT_BACKEND) -> str:
    matches = sorted((subrun_dir / "logs").glob(f"{backend}_{DEFAULT_WORKLOAD}__*.stderr.log"))
    if not matches:
        raise FileNotFoundError(f"no stderr log found under {subrun_dir / 'logs'}")
    return "\n".join(path.read_text(encoding="utf-8", errors="replace") for path in matches)


def read_worker_evict_log_text(subrun_dir: pathlib.Path, *, backend: str = DEFAULT_BACKEND) -> str:
    matches = sorted((subrun_dir / "logs").glob(f"{backend}_{DEFAULT_WORKLOAD}__*.worker.log"))
    if not matches:
        return ""
    return "\n".join(path.read_text(encoding="utf-8", errors="replace") for path in matches)


def build_rt_closure_episode_rows(
    *,
    subrun_dir: pathlib.Path,
    rate_label: str,
    rate_limit_mib_per_s: Optional[float],
    lambda_in_mib_per_s: float,
    high_pages: int,
    low_pages: int,
    page_size_bytes: int,
    backend: str = DEFAULT_BACKEND,
) -> List[Dict[str, Any]]:
    stderr_logs = sorted((subrun_dir / "logs").glob(f"{backend}_{DEFAULT_WORKLOAD}__*.stderr.log"))
    rows: List[Dict[str, Any]] = []
    for stderr_log in stderr_logs:
        sample_id = _sample_id_from_log_path(stderr_log, ".stderr.log")
        worker_log = stderr_log.with_name(stderr_log.name.replace(".stderr.log", ".worker.log"))
        if not worker_log.is_file():
            continue
        wait_durations = parse_wait_complete_durations(
            stderr_log.read_text(encoding="utf-8", errors="replace")
        )
        worker_events = parse_worker_notify_open_events(
            worker_log.read_text(encoding="utf-8", errors="replace")
        )
        for index, (wait_duration_ns, worker_event) in enumerate(zip(wait_durations, worker_events), start=1):
            predicted_ns = int(worker_event["predicted_gate_duration_ns"])
            residual_ns = int(wait_duration_ns) - predicted_ns
            rows.append(
                {
                    "rate_label": rate_label,
                    "rate_limit_mib_per_s": rate_limit_mib_per_s,
                    "sample_id": sample_id,
                    "episode_index": index,
                    "episode_id": worker_event.get("episode_id"),
                    "source": worker_event.get("source", ""),
                    "wait_duration_ns": int(wait_duration_ns),
                    "gate_episode_duration_ns": int(worker_event["gate_episode_duration_ns"]),
                    "predicted_gate_duration_ns": predicted_ns,
                    "residual_ns": residual_ns,
                    "residual_ms": float(residual_ns) / 1_000_000.0,
                    "wait_duration_ms": float(wait_duration_ns) / 1_000_000.0,
                    "predicted_gate_duration_ms": float(predicted_ns) / 1_000_000.0,
                    "evicted_pages_during_gate_episode": int(
                        worker_event["evicted_pages_during_gate_episode"]
                    ),
                    "used_pages_enter_throttled": worker_event.get("used_pages_enter_throttled"),
                    "used_pages_notify_open": worker_event.get("used_pages_notify_open"),
                    "page_size_bytes": int(worker_event.get("page_size_bytes") or page_size_bytes),
                    "mu_evict_observed_mib_per_s": worker_event.get("mu_evict_observed_mib_per_s"),
                    "lambda_in_mib_per_s": lambda_in_mib_per_s,
                    "high_pages": int(high_pages),
                    "low_pages": int(low_pages),
                }
            )
    return rows


def build_f4_suite_command(
    repo_root: pathlib.Path,
    output_dir: pathlib.Path,
    *,
    backend: str = DEFAULT_BACKEND,
    width: int = DEFAULT_FITS_WIDTH,
    height: int = DEFAULT_FITS_HEIGHT,
    repeat: int = DEFAULT_REPEAT,
) -> List[str]:
    return [
        sys.executable,
        str(repo_root / "tests/benchmarks/run_fits_real_world_suite.py"),
        "--backends",
        backend,
        "--workloads",
        DEFAULT_WORKLOAD,
        "--warmup-runs",
        str(DEFAULT_WARMUP_RUNS),
        "--repeat",
        str(repeat),
        "--cleanup-targets",
        "--output-dir",
        str(output_dir),
        "--width",
        str(width),
        "--height",
        str(height),
    ]


def run_f4_suite(repo_root: pathlib.Path, output_dir: pathlib.Path) -> subprocess.CompletedProcess[str]:
    return run_f4_suite_with_env(repo_root, output_dir, env=None)


def run_f4_suite_with_env(
    repo_root: pathlib.Path,
    output_dir: pathlib.Path,
    env: Optional[Mapping[str, str]],
    *,
    backend: str = DEFAULT_BACKEND,
    width: int = DEFAULT_FITS_WIDTH,
    height: int = DEFAULT_FITS_HEIGHT,
    repeat: int = DEFAULT_REPEAT,
) -> subprocess.CompletedProcess[str]:
    cmd = build_f4_suite_command(
        repo_root=repo_root,
        output_dir=output_dir,
        backend=backend,
        width=width,
        height=height,
        repeat=repeat,
    )
    return subprocess.run(
        cmd,
        cwd=str(repo_root),
        env=None if env is None else dict(env),
        capture_output=True,
        text=True,
        check=False,
    )


def choose_ephemeral_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def build_proxy_env(base_env: Mapping[str, str], *, listen_host: str, listen_port: int) -> Dict[str, str]:
    env = dict(base_env)
    env["S3_ENDPOINT"] = f"http://{listen_host}:{listen_port}"
    return env


def parse_env_override(raw: str) -> tuple[str, str]:
    if "=" not in raw:
        raise ValueError(f"invalid env override {raw!r}; expected KEY=VALUE")
    key, value = raw.split("=", 1)
    key = key.strip()
    if not key:
        raise ValueError(f"invalid env override {raw!r}; empty key")
    return key, value


def apply_env_overrides(
    base_env: Mapping[str, str],
    *,
    listen_host: str,
    listen_port: int,
    raw_overrides: Optional[Sequence[str]] = None,
) -> Dict[str, str]:
    env = build_proxy_env(base_env, listen_host=listen_host, listen_port=listen_port)
    for raw in raw_overrides or ():
        key, value = parse_env_override(raw)
        env[key] = value
    return env


def apply_raw_env_overrides(
    base_env: Mapping[str, str],
    *,
    raw_overrides: Optional[Sequence[str]] = None,
) -> Dict[str, str]:
    env = dict(base_env)
    for raw in raw_overrides or ():
        key, value = parse_env_override(raw)
        env[key] = value
    return env


def build_baseline_env(
    base_env: Mapping[str, str],
    *,
    full_overrides: Optional[Sequence[str]] = None,
    baseline_overrides: Optional[Sequence[str]] = None,
) -> Dict[str, str]:
    env = apply_raw_env_overrides(base_env, raw_overrides=full_overrides)
    return apply_raw_env_overrides(env, raw_overrides=baseline_overrides)


def build_proxy_command(
    *,
    repo_root: pathlib.Path,
    listen_host: str,
    listen_port: int,
    upstream_host: str,
    upstream_port: int,
    rate_limit_mib_per_s: float,
    ready_json: pathlib.Path,
    metrics_json: pathlib.Path,
) -> List[str]:
    return [
        sys.executable,
        str(repo_root / "tests/benchmarks/s3_throttle_proxy.py"),
        "--listen-host",
        listen_host,
        "--listen-port",
        str(listen_port),
        "--upstream-host",
        upstream_host,
        "--upstream-port",
        str(upstream_port),
        "--rate-mib-per-s",
        str(rate_limit_mib_per_s),
        "--ready-json",
        str(ready_json),
        "--metrics-json",
        str(metrics_json),
    ]


def start_proxy(
    *,
    repo_root: pathlib.Path,
    paths: RunPaths,
    rate_label: str,
    rate_limit_mib_per_s: float,
    upstream_host: str = DEFAULT_LOCALSTACK_HOST,
    upstream_port: int = DEFAULT_LOCALSTACK_PORT,
) -> ProxyInstance:
    listen_host = DEFAULT_LOCALSTACK_HOST
    listen_port = choose_ephemeral_port()
    ready_json = paths.logs_dir / f"{rate_label}.proxy.ready.json"
    metrics_json = paths.logs_dir / f"{rate_label}.proxy.metrics.json"
    stdout_log = paths.logs_dir / f"{rate_label}.proxy.stdout.log"
    stderr_log = paths.logs_dir / f"{rate_label}.proxy.stderr.log"
    command = build_proxy_command(
        repo_root=repo_root,
        listen_host=listen_host,
        listen_port=listen_port,
        upstream_host=upstream_host,
        upstream_port=upstream_port,
        rate_limit_mib_per_s=rate_limit_mib_per_s,
        ready_json=ready_json,
        metrics_json=metrics_json,
    )
    stdout_fp = stdout_log.open("w", encoding="utf-8")
    stderr_fp = stderr_log.open("w", encoding="utf-8")
    proc = subprocess.Popen(
        command,
        cwd=str(repo_root),
        stdout=stdout_fp,
        stderr=stderr_fp,
        text=True,
    )
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        if ready_json.exists():
            payload = json.loads(ready_json.read_text(encoding="utf-8"))
            return ProxyInstance(
                process=proc,
                listen_host=str(payload["listen_host"]),
                listen_port=int(payload["listen_port"]),
                ready_json=ready_json,
                metrics_json=metrics_json,
                stdout_log=stdout_log,
                stderr_log=stderr_log,
            )
        if proc.poll() is not None:
            raise RuntimeError(f"proxy exited early rc={proc.returncode}; stderr_log={stderr_log}")
        time.sleep(0.05)
    proc.terminate()
    proc.wait(timeout=5)
    raise TimeoutError(f"proxy readiness timeout for {rate_label}")


def stop_proxy(instance: ProxyInstance) -> None:
    if instance.process.poll() is None:
        instance.process.terminate()
        try:
            instance.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            instance.process.kill()
            instance.process.wait(timeout=5)


def mib_per_second(byte_count: Optional[int], seconds: Optional[float]) -> Optional[float]:
    if byte_count is None or seconds is None or seconds <= 0.0:
        return None
    return float(byte_count) / float(MIB_BYTES) / seconds


def derive_lambda_in_mib_per_s(row: Mapping[str, str]) -> Optional[float]:
    logical_write_bytes = optional_int(row.get("logical_write_bytes"))
    foreground_seconds = optional_float(row.get("foreground_completion_seconds"))
    result = mib_per_second(logical_write_bytes, foreground_seconds)
    if result is not None and result > 0.0:
        return result
    return mib_per_second(logical_write_bytes, optional_float(row.get("elapsed_seconds")))


def load_proxy_metrics(path: Optional[pathlib.Path]) -> Dict[str, Optional[float]]:
    if path is None or not path.is_file():
        return {
            "proxy_upload_bytes": None,
            "proxy_elapsed_seconds": None,
            "proxy_throttle_sleep_seconds": None,
            "mu_out_observed_mib_per_s": None,
        }
    payload = json.loads(path.read_text(encoding="utf-8"))
    return {
        "proxy_upload_bytes": optional_int(payload.get("client_to_upstream_bytes")),
        "proxy_elapsed_seconds": optional_float(payload.get("elapsed_seconds")),
        "proxy_throttle_sleep_seconds": optional_float(payload.get("throttle_sleep_seconds")),
        "mu_out_observed_mib_per_s": optional_float(payload.get("client_to_upstream_mib_per_s")),
    }


def _delta_us(left: Optional[float], right: Optional[float]) -> Optional[float]:
    if left is None or right is None:
        return None
    return left - right


def _predicted_rt_us(
    *,
    p_block: Optional[float],
    threshold: float,
    t_block_seconds: Optional[float],
) -> Optional[float]:
    if p_block is None or t_block_seconds is None:
        return None
    if p_block < threshold:
        return 0.0
    return t_block_seconds * 1_000_000.0


def _select_prediction_source(prediction: Mapping[str, Optional[float]]) -> str:
    if prediction.get("p_block_pred_evict_observed") is not None:
        return "evict_observed"
    if prediction.get("p_block_pred_observed") is not None:
        return "observed"
    if prediction.get("p_block_pred_configured") is not None:
        return "configured"
    return "none"


def build_result_row(
    *,
    rate_label: str,
    rate_limit_mib_per_s: Optional[float],
    suite_row: Optional[Mapping[str, str]],
    baseline_row: Optional[Mapping[str, str]] = None,
    stderr_text: str,
    page_size_bytes: int,
    high_pages: int,
    low_pages: int,
    lambda_in_mib_per_s: float,
    proxy_metrics_path: Optional[pathlib.Path] = None,
) -> Dict[str, Any]:
    wait_metrics = parse_backpressure_wait_metrics(stderr_text)
    evict_metrics = parse_evict_metrics(stderr_text)
    proxy_metrics = load_proxy_metrics(proxy_metrics_path)
    logical_write_bytes = None if suite_row is None else optional_int(suite_row.get("logical_write_bytes"))
    upload_bytes = None if suite_row is None else optional_int(suite_row.get("worker_network_upload_bytes") or suite_row.get("upload_bytes"))
    write_p95_us = None if suite_row is None else optional_float(suite_row.get("write_p95_latency_us"))
    write_p99_us = None if suite_row is None else optional_float(suite_row.get("write_p99_latency_us"))
    baseline_write_p95_us = None if baseline_row is None else optional_float(baseline_row.get("write_p95_latency_us"))
    baseline_write_p99_us = None if baseline_row is None else optional_float(baseline_row.get("write_p99_latency_us"))
    baseline_foreground_completion_seconds = (
        None if baseline_row is None else optional_float(baseline_row.get("foreground_completion_seconds"))
    )
    foreground_completion_seconds = None if suite_row is None else optional_float(suite_row.get("foreground_completion_seconds"))
    background_object_store_completion_seconds = (
        None if suite_row is None else optional_float(suite_row.get("background_object_store_completion_seconds"))
    )
    backend_drain_after_foreground_seconds = (
        None if suite_row is None else optional_float(suite_row.get("backend_drain_after_foreground_seconds"))
    )
    sync_wait_seconds = None if suite_row is None else optional_float(suite_row.get("sync_wait_seconds"))
    mu_wan_observed_mib_per_s = proxy_metrics["mu_out_observed_mib_per_s"]
    if mu_wan_observed_mib_per_s is None:
        mu_wan_observed_mib_per_s = mib_per_second(
            upload_bytes or logical_write_bytes,
            background_object_store_completion_seconds,
        )
    if mu_wan_observed_mib_per_s is None:
        mu_wan_observed_mib_per_s = rate_limit_mib_per_s
    mu_evict_observed_mib_per_s = evict_metrics["mu_evict_observed_mib_per_s"]
    prediction = predict_backpressure(
        lambda_in_mib_per_s=lambda_in_mib_per_s,
        mu_out_configured_mib_per_s=rate_limit_mib_per_s,
        mu_out_observed_mib_per_s=mu_wan_observed_mib_per_s,
        mu_evict_observed_mib_per_s=mu_evict_observed_mib_per_s,
        high_pages=high_pages,
        low_pages=low_pages,
        page_size_bytes=page_size_bytes,
    )
    high_pool_bytes = int(page_size_bytes) * int(high_pages)
    pool_penetration_ratio = None
    insufficient_pool_penetration = ""
    if logical_write_bytes is not None and high_pool_bytes > 0:
        pool_penetration_ratio = float(logical_write_bytes) / float(high_pool_bytes)
        insufficient_pool_penetration = 1 if logical_write_bytes < (3 * high_pool_bytes) else 0

    reliability_tax_p95_us = _delta_us(write_p95_us, baseline_write_p95_us)
    reliability_tax_p99_us = _delta_us(write_p99_us, baseline_write_p99_us)
    prediction_source = _select_prediction_source(prediction)
    if prediction_source == "evict_observed":
        p_block_for_rt = prediction["p_block_pred_evict_observed"]
        t_block_fluid_for_rt = prediction["t_block_fluid_pred_evict_observed"]
        t_block_gate_for_rt = prediction["t_block_gate_pred_evict_observed"]
    elif prediction_source == "observed":
        p_block_for_rt = prediction["p_block_pred_observed"]
        t_block_fluid_for_rt = prediction["t_block_fluid_pred_observed"]
        t_block_gate_for_rt = prediction["t_block_gate_pred_observed"]
    elif prediction_source == "configured":
        p_block_for_rt = prediction["p_block_pred_configured"]
        t_block_fluid_for_rt = prediction["t_block_fluid_pred_configured"]
        t_block_gate_for_rt = prediction["t_block_gate_pred_configured"]
    else:
        p_block_for_rt = None
        t_block_fluid_for_rt = None
        t_block_gate_for_rt = None
    predicted_rt_p95_fluid_us = _predicted_rt_us(
        p_block=p_block_for_rt,
        threshold=0.05,
        t_block_seconds=t_block_fluid_for_rt,
    )
    predicted_rt_p95_gate_us = _predicted_rt_us(
        p_block=p_block_for_rt,
        threshold=0.05,
        t_block_seconds=t_block_gate_for_rt,
    )
    predicted_rt_p99_fluid_us = _predicted_rt_us(
        p_block=p_block_for_rt,
        threshold=0.01,
        t_block_seconds=t_block_fluid_for_rt,
    )
    predicted_rt_p99_gate_us = _predicted_rt_us(
        p_block=p_block_for_rt,
        threshold=0.01,
        t_block_seconds=t_block_gate_for_rt,
    )
    return {
        "timestamp_utc": utc_iso(),
        "rate_label": rate_label,
        "rate_limit_mib_per_s": rate_limit_mib_per_s,
        "write_p95_us": write_p95_us,
        "write_p99_us": write_p99_us,
        "baseline_write_p95_us": baseline_write_p95_us,
        "baseline_write_p99_us": baseline_write_p99_us,
        "baseline_foreground_completion_seconds": baseline_foreground_completion_seconds,
        "reliability_tax_p95_us": reliability_tax_p95_us,
        "reliability_tax_p99_us": reliability_tax_p99_us,
        "foreground_completion_seconds": foreground_completion_seconds,
        "background_object_store_completion_seconds": background_object_store_completion_seconds,
        "backend_drain_after_foreground_seconds": backend_drain_after_foreground_seconds,
        "sync_wait_seconds": sync_wait_seconds,
        "backpressure_wait_episode_count": wait_metrics["backpressure_wait_episode_count"],
        "backpressure_wait_ns_total": wait_metrics["backpressure_wait_ns_total"],
        "backpressure_wait_ns_max": wait_metrics["backpressure_wait_ns_max"],
        "backpressure_wait_ns_mean": wait_metrics["backpressure_wait_ns_mean"],
        "backpressure_wait_observed_mean_us": (
            None
            if wait_metrics["backpressure_wait_episode_count"] == 0
            else float(wait_metrics["backpressure_wait_ns_mean"]) / 1000.0
        ),
        "gate_episode_count": evict_metrics["gate_episode_count"],
        "gate_episode_duration_ns_total": evict_metrics["gate_episode_duration_ns_total"],
        "gate_episode_duration_ns_max": evict_metrics["gate_episode_duration_ns_max"],
        "gate_episode_duration_ns_mean": evict_metrics["gate_episode_duration_ns_mean"],
        "evicted_pages_during_gate_episode_total": evict_metrics[
            "evicted_pages_during_gate_episode_total"
        ],
        "evicted_pages_during_gate_episode_max": evict_metrics[
            "evicted_pages_during_gate_episode_max"
        ],
        "evicted_pages_during_gate_episode_mean": evict_metrics[
            "evicted_pages_during_gate_episode_mean"
        ],
        "mu_evict_observed_mib_per_s": mu_evict_observed_mib_per_s,
        "notify_open_source": evict_metrics["notify_open_source"],
        "logical_write_bytes": logical_write_bytes,
        "upload_bytes": upload_bytes,
        "proxy_upload_bytes": proxy_metrics["proxy_upload_bytes"],
        "proxy_elapsed_seconds": proxy_metrics["proxy_elapsed_seconds"],
        "proxy_throttle_sleep_seconds": proxy_metrics["proxy_throttle_sleep_seconds"],
        "lambda_in_mib_per_s": lambda_in_mib_per_s,
        "mu_wan_observed_mib_per_s": mu_wan_observed_mib_per_s,
        "mu_out_observed_mib_per_s": mu_wan_observed_mib_per_s,
        "page_size_bytes": page_size_bytes,
        "high_pages": high_pages,
        "low_pages": low_pages,
        "high_pool_bytes": high_pool_bytes,
        "pool_penetration_ratio": pool_penetration_ratio,
        "insufficient_pool_penetration": insufficient_pool_penetration,
        **prediction,
        "predicted_rt_p95_source": prediction_source,
        "predicted_rt_p95_fluid_us": predicted_rt_p95_fluid_us,
        "predicted_rt_p95_gate_us": predicted_rt_p95_gate_us,
        "predicted_rt_p99_source": prediction_source,
        "predicted_rt_p99_fluid_us": predicted_rt_p99_fluid_us,
        "predicted_rt_p99_gate_us": predicted_rt_p99_gate_us,
        "residual_p95_fluid_us": _delta_us(reliability_tax_p95_us, predicted_rt_p95_fluid_us),
        "residual_p95_gate_us": _delta_us(reliability_tax_p95_us, predicted_rt_p95_gate_us),
        "residual_p99_fluid_us": _delta_us(reliability_tax_p99_us, predicted_rt_p99_fluid_us),
        "residual_p99_gate_us": _delta_us(reliability_tax_p99_us, predicted_rt_p99_gate_us),
        "wait_mean_vs_t_block_gate_residual_us": _delta_us(
            (
                None
                if wait_metrics["backpressure_wait_episode_count"] == 0
                else float(wait_metrics["backpressure_wait_ns_mean"]) / 1000.0
            ),
            None if prediction["t_block_gate_pred_evict_observed"] is None
            else prediction["t_block_gate_pred_evict_observed"] * 1_000_000.0,
        ),
        "status": "" if suite_row is None else suite_row.get("status", ""),
        "error": "" if suite_row is None else suite_row.get("error", ""),
    }


def write_results_csv(path: pathlib.Path, rows: Sequence[Mapping[str, Any]]) -> None:
    fields = [
        "timestamp_utc",
        "rate_label",
        "rate_limit_mib_per_s",
        "write_p95_us",
        "write_p99_us",
        "baseline_write_p95_us",
        "baseline_write_p99_us",
        "baseline_foreground_completion_seconds",
        "reliability_tax_p95_us",
        "reliability_tax_p99_us",
        "foreground_completion_seconds",
        "background_object_store_completion_seconds",
        "backend_drain_after_foreground_seconds",
        "sync_wait_seconds",
        "backpressure_wait_episode_count",
        "backpressure_wait_ns_total",
        "backpressure_wait_ns_max",
        "backpressure_wait_ns_mean",
        "backpressure_wait_observed_mean_us",
        "gate_episode_count",
        "gate_episode_duration_ns_total",
        "gate_episode_duration_ns_max",
        "gate_episode_duration_ns_mean",
        "evicted_pages_during_gate_episode_total",
        "evicted_pages_during_gate_episode_max",
        "evicted_pages_during_gate_episode_mean",
        "mu_evict_observed_mib_per_s",
        "notify_open_source",
        "logical_write_bytes",
        "upload_bytes",
        "proxy_upload_bytes",
        "proxy_elapsed_seconds",
        "proxy_throttle_sleep_seconds",
        "lambda_in_mib_per_s",
        "mu_wan_observed_mib_per_s",
        "mu_out_observed_mib_per_s",
        "page_size_bytes",
        "high_pages",
        "low_pages",
        "high_pool_bytes",
        "pool_penetration_ratio",
        "insufficient_pool_penetration",
        "delta_watermark_bytes",
        "delta_watermark_gate_bytes",
        "t_block_fluid_pred_configured",
        "t_block_gate_pred_configured",
        "t_block_fluid_pred_observed",
        "t_block_gate_pred_observed",
        "t_block_fluid_pred_evict_observed",
        "t_block_gate_pred_evict_observed",
        "p_block_pred_configured",
        "p_block_pred_observed",
        "p_block_pred_evict_observed",
        "t_block_pred_configured",
        "t_block_pred_observed",
        "p_block_pred",
        "predicted_rt_p95_source",
        "predicted_rt_p95_fluid_us",
        "predicted_rt_p95_gate_us",
        "predicted_rt_p99_source",
        "predicted_rt_p99_fluid_us",
        "predicted_rt_p99_gate_us",
        "residual_p95_fluid_us",
        "residual_p95_gate_us",
        "residual_p99_fluid_us",
        "residual_p99_gate_us",
        "wait_mean_vs_t_block_gate_residual_us",
        "status",
        "error",
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fp:
        writer = csv.DictWriter(fp, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({field: row.get(field, "") for field in fields})


def write_rt_closure_episode_residuals_csv(path: pathlib.Path, rows: Sequence[Mapping[str, Any]]) -> None:
    fields = [
        "rate_label",
        "rate_limit_mib_per_s",
        "sample_id",
        "episode_index",
        "episode_id",
        "source",
        "wait_duration_ns",
        "gate_episode_duration_ns",
        "predicted_gate_duration_ns",
        "residual_ns",
        "residual_ms",
        "wait_duration_ms",
        "predicted_gate_duration_ms",
        "evicted_pages_during_gate_episode",
        "used_pages_enter_throttled",
        "used_pages_notify_open",
        "page_size_bytes",
        "mu_evict_observed_mib_per_s",
        "lambda_in_mib_per_s",
        "high_pages",
        "low_pages",
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fp:
        writer = csv.DictWriter(fp, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({field: row.get(field, "") for field in fields})


def build_rt_closure_statistics(rows: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    def summarize_rows(selected: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
        residual_ms = [float(row["residual_ms"]) for row in selected if row.get("residual_ms") not in (None, "")]
        wait_ms = [
            float(row["wait_duration_ms"])
            for row in selected
            if row.get("wait_duration_ms") not in (None, "")
        ]
        predicted_ms = [
            float(row["predicted_gate_duration_ms"])
            for row in selected
            if row.get("predicted_gate_duration_ms") not in (None, "")
        ]
        evicted_pages = [
            float(row["evicted_pages_during_gate_episode"])
            for row in selected
            if row.get("evicted_pages_during_gate_episode") not in (None, "")
        ]
        mu_evict = [
            float(row["mu_evict_observed_mib_per_s"])
            for row in selected
            if row.get("mu_evict_observed_mib_per_s") not in (None, "")
        ]
        return {
            "episode_count": len(selected),
            "residual_ms": summarize_numeric(residual_ms),
            "wait_duration_ms": summarize_numeric(wait_ms),
            "predicted_gate_duration_ms": summarize_numeric(predicted_ms),
            "evicted_pages_during_gate_episode": summarize_numeric(evicted_pages),
            "mu_evict_observed_mib_per_s": summarize_numeric(mu_evict),
        }

    by_rate_label: Dict[str, Any] = {}
    for rate_label in sorted({str(row.get("rate_label")) for row in rows}):
        by_rate_label[rate_label] = summarize_rows(
            [row for row in rows if str(row.get("rate_label")) == rate_label]
        )
    return {
        "schema_version": 1,
        "suite": "f4_backpressure_tc",
        "metric": "rt_closure_episode_residual",
        "overall": summarize_rows(rows),
        "by_rate_label": by_rate_label,
    }


def format_optional_ms(summary: Optional[Mapping[str, float]]) -> str:
    if not summary:
        return "N/A"
    return f"{float(summary['mean']):.3f} +/- {float(summary['stddev']):.3f}"


def build_rt_closure_statistics_markdown(
    *,
    run_id: str,
    rows: Sequence[Mapping[str, Any]],
    statistics_payload: Mapping[str, Any],
) -> str:
    lines = [
        "# R_T Closure Episode Statistics",
        "",
        f"- run_id: `{run_id}`",
        f"- episode_rows: {len(rows)}",
        "- residual definition: `shim wait duration - worker predicted gate duration`",
        "",
        "| rate_label | episodes | residual mean +/- stddev ms | wait mean ms | predicted mean ms | evicted pages mean | mu_evict mean MiB/s |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    by_rate = statistics_payload.get("by_rate_label") or {}
    for rate_label in sorted(by_rate):
        item = by_rate[rate_label]
        residual = item.get("residual_ms")
        wait_summary = item.get("wait_duration_ms") or {}
        predicted_summary = item.get("predicted_gate_duration_ms") or {}
        evicted_summary = item.get("evicted_pages_during_gate_episode") or {}
        mu_summary = item.get("mu_evict_observed_mib_per_s") or {}
        lines.append(
            "| `{}` | {} | {} | {} | {} | {} | {} |".format(
                rate_label,
                int(item.get("episode_count") or 0),
                format_optional_ms(residual),
                "N/A" if not wait_summary else f"{float(wait_summary['mean']):.3f}",
                "N/A" if not predicted_summary else f"{float(predicted_summary['mean']):.3f}",
                "N/A" if not evicted_summary else f"{float(evicted_summary['mean']):.3f}",
                "N/A" if not mu_summary else f"{float(mu_summary['mean']):.3f}",
            )
        )
    overall = statistics_payload.get("overall") or {}
    lines.extend(
        [
            "",
            "## Overall",
            "",
            f"- episodes: {int(overall.get('episode_count') or 0)}",
            f"- residual_ms: {format_optional_ms(overall.get('residual_ms'))}",
            "",
        ]
    )
    return "\n".join(lines)


def build_aggregate_summary(rows: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    metric_names = (
        "write_p95_us",
        "write_p99_us",
        "reliability_tax_p95_us",
        "reliability_tax_p99_us",
        "foreground_completion_seconds",
        "background_object_store_completion_seconds",
        "backend_drain_after_foreground_seconds",
        "sync_wait_seconds",
        "backpressure_wait_episode_count",
        "backpressure_wait_ns_total",
        "backpressure_wait_ns_max",
        "backpressure_wait_ns_mean",
        "backpressure_wait_observed_mean_us",
        "gate_episode_count",
        "gate_episode_duration_ns_total",
        "gate_episode_duration_ns_max",
        "gate_episode_duration_ns_mean",
        "evicted_pages_during_gate_episode_total",
        "evicted_pages_during_gate_episode_max",
        "evicted_pages_during_gate_episode_mean",
        "mu_evict_observed_mib_per_s",
        "pool_penetration_ratio",
        "mu_wan_observed_mib_per_s",
        "mu_out_observed_mib_per_s",
        "t_block_fluid_pred_configured",
        "t_block_gate_pred_configured",
        "t_block_fluid_pred_observed",
        "t_block_gate_pred_observed",
        "t_block_fluid_pred_evict_observed",
        "t_block_gate_pred_evict_observed",
        "p_block_pred_configured",
        "p_block_pred_observed",
        "p_block_pred_evict_observed",
        "t_block_pred_configured",
        "t_block_pred_observed",
        "p_block_pred",
        "predicted_rt_p95_fluid_us",
        "predicted_rt_p95_gate_us",
        "predicted_rt_p99_fluid_us",
        "predicted_rt_p99_gate_us",
        "residual_p95_fluid_us",
        "residual_p95_gate_us",
        "residual_p99_fluid_us",
        "residual_p99_gate_us",
        "wait_mean_vs_t_block_gate_residual_us",
    )
    groups: List[Dict[str, Any]] = []
    for row in rows:
        metrics: Dict[str, Any] = {}
        for metric_name in metric_names:
            value = row.get(metric_name)
            if value in (None, ""):
                continue
            metrics[metric_name] = summarize_numeric([float(value)])
        groups.append(
            {
                "rate_label": row.get("rate_label"),
                "rate_limit_mib_per_s": row.get("rate_limit_mib_per_s"),
                "status": row.get("status"),
                "metrics": metrics,
            }
        )
    return {
        "schema_version": 1,
        "suite": "f4_backpressure_tc",
        "group_count": len(groups),
        "groups": groups,
    }


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Validate F4 backpressure and R_T predictions under tc shaping.")
    parser.add_argument("--output-root", type=pathlib.Path, default=DEFAULT_OUTPUT_ROOT)
    parser.add_argument("--output-dir", type=pathlib.Path)
    parser.add_argument("--run-id", default="")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--lambda-in-mib-per-s", type=float, default=DEFAULT_DRY_RUN_LAMBDA_MIB_PER_S)
    parser.add_argument("--page-size-bytes", type=int, default=DEFAULT_PAGE_SIZE_BYTES)
    parser.add_argument("--high-pages", type=int, default=DEFAULT_DRY_RUN_HIGH_PAGES)
    parser.add_argument("--low-pages", type=int, default=DEFAULT_DRY_RUN_LOW_PAGES)
    parser.add_argument("--fits-width", type=int, default=DEFAULT_FITS_WIDTH)
    parser.add_argument("--fits-height", type=int, default=DEFAULT_FITS_HEIGHT)
    parser.add_argument("--repeat", type=int, default=DEFAULT_REPEAT)
    parser.add_argument(
        "--tachyon-env",
        action="append",
        default=[],
        help="Repeatable KEY=VALUE overrides injected into calibration and shaped Tachyon runs.",
    )
    parser.add_argument(
        "--baseline-tachyon-env",
        action="append",
        default=[],
        help=(
            "Repeatable KEY=VALUE overrides injected only into the shm_only baseline after --tachyon-env. "
            "Use this to give the baseline a larger pool while keeping shaped full runs constrained."
        ),
    )
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    repo_root = pathlib.Path(__file__).resolve().parents[2]
    run_id = args.run_id or default_run_id()
    paths = build_run_paths(repo_root=repo_root, output_root=args.output_root, run_id=run_id)
    if args.output_dir is not None:
        output_dir = resolve_path(repo_root, args.output_dir)
        paths = RunPaths(
            output_dir=output_dir,
            results_csv=output_dir / "results.csv",
            aggregate_summary_json=output_dir / "aggregate_summary.json",
            prediction_vs_observation_json=output_dir / "prediction_vs_observation.json",
            rt_closure_episode_residuals_csv=output_dir / "rt_closure_episode_residuals.csv",
            rt_closure_statistics_json=output_dir / "rt_closure_statistics.json",
            rt_closure_statistics_md=output_dir / "rt_closure_statistics.md",
            rate_plan_json=output_dir / "rate_plan.json",
            tc_state_before_txt=output_dir / "tc_state_before.txt",
            tc_state_after_txt=output_dir / "tc_state_after.txt",
            manifest_json=output_dir / "manifest.json",
            logs_dir=output_dir / "logs",
            subruns_dir=output_dir / "subruns",
        )

    paths.output_dir.mkdir(parents=True, exist_ok=True)
    paths.logs_dir.mkdir(parents=True, exist_ok=True)
    paths.subruns_dir.mkdir(parents=True, exist_ok=True)

    state_before = "DRY_RUN: proxy throttle does not mutate tc state\n"
    paths.tc_state_before_txt.write_text(state_before, encoding="utf-8")

    calibration_row: Optional[Dict[str, Any]] = None
    baseline_row: Optional[Dict[str, str]] = None
    baseline_result_row: Optional[Dict[str, Any]] = None
    results: List[Dict[str, Any]] = []
    rt_episode_rows: List[Dict[str, Any]] = []
    rate_plan: List[Dict[str, Any]]
    resolved_lambda_in_mib_per_s = float(args.lambda_in_mib_per_s)
    resolved_high_pages = int(args.high_pages)
    resolved_low_pages = int(args.low_pages)
    resolved_page_size_bytes = int(args.page_size_bytes)

    try:
        if args.dry_run:
            lambda_in_mib_per_s = resolved_lambda_in_mib_per_s
            high_pages = resolved_high_pages
            low_pages = resolved_low_pages
            page_size_bytes = resolved_page_size_bytes
            rate_plan = build_rate_plan(lambda_in_mib_per_s)
            for rate in rate_plan:
                results.append(
                    build_result_row(
                        rate_label=str(rate["rate_label"]),
                        rate_limit_mib_per_s=float(rate["rate_limit_mib_per_s"]),
                        suite_row=None,
                        stderr_text="",
                        page_size_bytes=page_size_bytes,
                        high_pages=high_pages,
                        low_pages=low_pages,
                        lambda_in_mib_per_s=lambda_in_mib_per_s,
                        proxy_metrics_path=None,
                    )
                    | {"status": "dry_run", "error": "planned_only"}
                )
        else:
            baseline_dir = paths.subruns_dir / "baseline_shm_only"
            baseline_env = build_baseline_env(
                os.environ,
                full_overrides=args.tachyon_env,
                baseline_overrides=args.baseline_tachyon_env,
            )
            baseline_proc = run_f4_suite_with_env(
                repo_root,
                baseline_dir,
                env=baseline_env,
                backend="shm_only",
                width=int(args.fits_width),
                height=int(args.fits_height),
                repeat=int(args.repeat),
            )
            (paths.logs_dir / "baseline_shm_only.stdout.log").write_text(baseline_proc.stdout, encoding="utf-8")
            (paths.logs_dir / "baseline_shm_only.stderr.log").write_text(baseline_proc.stderr, encoding="utf-8")
            if baseline_proc.returncode != 0:
                raise RuntimeError(
                    f"shm_only baseline failed rc={baseline_proc.returncode}: {baseline_proc.stderr.strip()}"
                )
            baseline_row = load_suite_summary_row(baseline_dir, backend="shm_only")
            baseline_stderr = read_stderr_log_text(baseline_dir, backend="shm_only")
            baseline_worker_text = read_worker_evict_log_text(baseline_dir, backend="shm_only")
            baseline_lambda_in_mib_per_s = derive_lambda_in_mib_per_s(baseline_row)
            if baseline_lambda_in_mib_per_s is not None and baseline_lambda_in_mib_per_s > 0.0:
                resolved_lambda_in_mib_per_s = baseline_lambda_in_mib_per_s
            baseline_result_row = build_result_row(
                rate_label="baseline_shm_only",
                rate_limit_mib_per_s=None,
                suite_row=baseline_row,
                baseline_row=baseline_row,
                stderr_text=baseline_stderr + "\n" + baseline_worker_text,
                page_size_bytes=int(args.page_size_bytes),
                high_pages=int(args.high_pages),
                low_pages=int(args.low_pages),
                lambda_in_mib_per_s=resolved_lambda_in_mib_per_s,
                proxy_metrics_path=None,
            )
            results.append(baseline_result_row)

            calibration_dir = paths.subruns_dir / "calibration"
            calibration_env = apply_raw_env_overrides(os.environ, raw_overrides=args.tachyon_env)
            calibration_proc = run_f4_suite_with_env(
                repo_root,
                calibration_dir,
                env=calibration_env,
                backend=DEFAULT_BACKEND,
                width=int(args.fits_width),
                height=int(args.fits_height),
                repeat=int(args.repeat),
            )
            (paths.logs_dir / "calibration.stdout.log").write_text(calibration_proc.stdout, encoding="utf-8")
            (paths.logs_dir / "calibration.stderr.log").write_text(calibration_proc.stderr, encoding="utf-8")
            if calibration_proc.returncode != 0:
                raise RuntimeError(
                    f"calibration run failed rc={calibration_proc.returncode}: {calibration_proc.stderr.strip()}"
                )
            suite_row = load_suite_summary_row(calibration_dir, backend=DEFAULT_BACKEND)
            calibration_stderr = read_stderr_log_text(calibration_dir)
            calibration_worker_text = read_worker_evict_log_text(calibration_dir)
            calibration_lambda_in_mib_per_s = derive_lambda_in_mib_per_s(suite_row)
            lambda_in_mib_per_s = baseline_lambda_in_mib_per_s or calibration_lambda_in_mib_per_s
            if lambda_in_mib_per_s is None or lambda_in_mib_per_s <= 0.0:
                raise RuntimeError("failed to derive lambda_in from calibration run")
            resolved_lambda_in_mib_per_s = lambda_in_mib_per_s
            high_pages = int(optional_int(suite_row.get("backpressure_high_pages")) or args.high_pages)
            low_pages = int(optional_int(suite_row.get("backpressure_low_pages")) or args.low_pages)
            page_size_bytes = int(args.page_size_bytes)
            resolved_high_pages = high_pages
            resolved_low_pages = low_pages
            resolved_page_size_bytes = page_size_bytes
            calibration_row = build_result_row(
                rate_label="calibration_unshaped",
                rate_limit_mib_per_s=None,
                suite_row=suite_row,
                baseline_row=baseline_row,
                stderr_text=calibration_stderr + "\n" + calibration_worker_text,
                page_size_bytes=page_size_bytes,
                high_pages=high_pages,
                low_pages=low_pages,
                lambda_in_mib_per_s=lambda_in_mib_per_s,
                proxy_metrics_path=None,
            )
            rate_plan = build_rate_plan(lambda_in_mib_per_s)
            results.append(calibration_row)

            for rate in rate_plan:
                proxy = start_proxy(
                    repo_root=repo_root,
                    paths=paths,
                    rate_label=str(rate["rate_label"]),
                    rate_limit_mib_per_s=float(rate["rate_limit_mib_per_s"]),
                )
                subrun_dir = paths.subruns_dir / str(rate["rate_label"])
                suite_env = apply_env_overrides(
                    os.environ,
                    listen_host=proxy.listen_host,
                    listen_port=proxy.listen_port,
                    raw_overrides=args.tachyon_env,
                )
                suite_proc = run_f4_suite_with_env(
                    repo_root,
                    subrun_dir,
                    env=suite_env,
                    backend=DEFAULT_BACKEND,
                    width=int(args.fits_width),
                    height=int(args.fits_height),
                    repeat=int(args.repeat),
                )
                (paths.logs_dir / f"{rate['rate_label']}.stdout.log").write_text(suite_proc.stdout, encoding="utf-8")
                (paths.logs_dir / f"{rate['rate_label']}.stderr.log").write_text(suite_proc.stderr, encoding="utf-8")
                stop_proxy(proxy)
                suite_row = load_suite_summary_row(subrun_dir, backend=DEFAULT_BACKEND)
                stderr_text = read_stderr_log_text(subrun_dir)
                worker_text = read_worker_evict_log_text(subrun_dir)
                results.append(
                    build_result_row(
                        rate_label=str(rate["rate_label"]),
                        rate_limit_mib_per_s=float(rate["rate_limit_mib_per_s"]),
                        suite_row=suite_row,
                        baseline_row=baseline_row,
                        stderr_text=stderr_text + "\n" + worker_text,
                        page_size_bytes=page_size_bytes,
                        high_pages=high_pages,
                        low_pages=low_pages,
                        lambda_in_mib_per_s=lambda_in_mib_per_s,
                        proxy_metrics_path=proxy.metrics_json,
                    )
                )
                rt_episode_rows.extend(
                    build_rt_closure_episode_rows(
                        subrun_dir=subrun_dir,
                        rate_label=str(rate["rate_label"]),
                        rate_limit_mib_per_s=float(rate["rate_limit_mib_per_s"]),
                        lambda_in_mib_per_s=lambda_in_mib_per_s,
                        high_pages=high_pages,
                        low_pages=low_pages,
                        page_size_bytes=page_size_bytes,
                    )
                )

        write_json(
            paths.rate_plan_json,
            {
                "schema_version": 1,
                "run_id": run_id,
                "dry_run": bool(args.dry_run),
                "throttle_backend": "proxy_upload",
                "lambda_in_mib_per_s": resolved_lambda_in_mib_per_s,
                "page_size_bytes": resolved_page_size_bytes,
                "high_pages": resolved_high_pages,
                "low_pages": resolved_low_pages,
                "tachyon_env_overrides": list(args.tachyon_env),
                "baseline_tachyon_env_overrides": list(args.baseline_tachyon_env),
                "fits_width": int(args.fits_width),
                "fits_height": int(args.fits_height),
                "repeat": int(args.repeat),
                "plan": rate_plan,
            },
        )
        write_results_csv(paths.results_csv, results)
        write_json(paths.aggregate_summary_json, build_aggregate_summary(results))
        rt_statistics = build_rt_closure_statistics(rt_episode_rows)
        write_rt_closure_episode_residuals_csv(paths.rt_closure_episode_residuals_csv, rt_episode_rows)
        write_json(paths.rt_closure_statistics_json, rt_statistics)
        paths.rt_closure_statistics_md.write_text(
            build_rt_closure_statistics_markdown(
                run_id=run_id,
                rows=rt_episode_rows,
                statistics_payload=rt_statistics,
            ),
            encoding="utf-8",
        )
        write_json(
            paths.prediction_vs_observation_json,
            {
                "schema_version": 1,
                "run_id": run_id,
                "rows": results,
                "rt_closure_statistics_json": str(paths.rt_closure_statistics_json),
                "rt_closure_episode_residuals_csv": str(paths.rt_closure_episode_residuals_csv),
            },
        )
        write_json(
            paths.manifest_json,
            {
                "schema_version": 1,
                "suite": "f4_backpressure_tc",
                "run_id": run_id,
                "argv": sys.argv,
                "cwd": os.getcwd(),
                "repo_root": str(repo_root),
                "output_dir": str(paths.output_dir),
                "results_csv": str(paths.results_csv),
                "aggregate_summary_json": str(paths.aggregate_summary_json),
                "prediction_vs_observation_json": str(paths.prediction_vs_observation_json),
                "rt_closure_episode_residuals_csv": str(paths.rt_closure_episode_residuals_csv),
                "rt_closure_statistics_json": str(paths.rt_closure_statistics_json),
                "rt_closure_statistics_md": str(paths.rt_closure_statistics_md),
                "rate_plan_json": str(paths.rate_plan_json),
                "tc_state_before_txt": str(paths.tc_state_before_txt),
                "tc_state_after_txt": str(paths.tc_state_after_txt),
                "throttle_backend": "proxy_upload",
                "tachyon_env_overrides": list(args.tachyon_env),
                "baseline_tachyon_env_overrides": list(args.baseline_tachyon_env),
                "fits_width": int(args.fits_width),
                "fits_height": int(args.fits_height),
                "repeat": int(args.repeat),
            },
        )
    finally:
        state_after = "DRY_RUN: proxy throttle does not mutate tc state\n"
        paths.tc_state_after_txt.write_text(state_after, encoding="utf-8")

    print(f"F4 backpressure tc artifacts written to {paths.output_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
