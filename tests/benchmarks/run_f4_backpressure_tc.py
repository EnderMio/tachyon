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
    high_pages: int,
    low_pages: int,
    page_size_bytes: int,
) -> Dict[str, Optional[float]]:
    delta_pages = max(0, int(high_pages) - int(low_pages))
    delta_watermark_bytes = delta_pages * int(page_size_bytes)
    t_block_pred_configured = None
    if mu_out_configured_mib_per_s is not None and mu_out_configured_mib_per_s > 0.0:
        t_block_pred_configured = float(delta_watermark_bytes) / (mu_out_configured_mib_per_s * float(MIB_BYTES))
    t_block_pred_observed = None
    if mu_out_observed_mib_per_s is not None and mu_out_observed_mib_per_s > 0.0:
        t_block_pred_observed = float(delta_watermark_bytes) / (mu_out_observed_mib_per_s * float(MIB_BYTES))
    p_block_pred = None
    if mu_out_configured_mib_per_s is not None and lambda_in_mib_per_s > 0.0:
        p_block_pred = max(0.0, 1.0 - (mu_out_configured_mib_per_s / lambda_in_mib_per_s))
    return {
        "delta_watermark_bytes": float(delta_watermark_bytes),
        "t_block_pred_configured": t_block_pred_configured,
        "t_block_pred_observed": t_block_pred_observed,
        "p_block_pred": p_block_pred,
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


def parse_backpressure_wait_metrics(stderr_text: str) -> Dict[str, int]:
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
    }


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


def load_first_measured_row(results_csv: pathlib.Path) -> Dict[str, str]:
    with results_csv.open("r", encoding="utf-8", newline="") as fp:
        reader = csv.DictReader(fp)
        for row in reader:
            if row.get("backend") != DEFAULT_BACKEND:
                continue
            if row.get("workload") != DEFAULT_WORKLOAD:
                continue
            if row.get("sample_kind") == "warmup":
                continue
            return dict(row)
    raise RuntimeError(f"no measured tachyon row found in {results_csv}")


def find_stderr_log(subrun_dir: pathlib.Path) -> pathlib.Path:
    matches = sorted((subrun_dir / "logs").glob(f"{DEFAULT_BACKEND}_{DEFAULT_WORKLOAD}__*.stderr.log"))
    if not matches:
        raise FileNotFoundError(f"no stderr log found under {subrun_dir / 'logs'}")
    return matches[0]


def build_f4_suite_command(
    repo_root: pathlib.Path,
    output_dir: pathlib.Path,
    *,
    width: int = DEFAULT_FITS_WIDTH,
    height: int = DEFAULT_FITS_HEIGHT,
) -> List[str]:
    return [
        sys.executable,
        str(repo_root / "tests/benchmarks/run_fits_real_world_suite.py"),
        "--backends",
        DEFAULT_BACKEND,
        "--workloads",
        DEFAULT_WORKLOAD,
        "--warmup-runs",
        str(DEFAULT_WARMUP_RUNS),
        "--repeat",
        str(DEFAULT_REPEAT),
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
    width: int = DEFAULT_FITS_WIDTH,
    height: int = DEFAULT_FITS_HEIGHT,
) -> subprocess.CompletedProcess[str]:
    cmd = build_f4_suite_command(repo_root=repo_root, output_dir=output_dir, width=width, height=height)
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


def build_result_row(
    *,
    rate_label: str,
    rate_limit_mib_per_s: Optional[float],
    suite_row: Optional[Mapping[str, str]],
    stderr_text: str,
    page_size_bytes: int,
    high_pages: int,
    low_pages: int,
    lambda_in_mib_per_s: float,
    proxy_metrics_path: Optional[pathlib.Path] = None,
) -> Dict[str, Any]:
    wait_metrics = parse_backpressure_wait_metrics(stderr_text)
    proxy_metrics = load_proxy_metrics(proxy_metrics_path)
    logical_write_bytes = None if suite_row is None else optional_int(suite_row.get("logical_write_bytes"))
    upload_bytes = None if suite_row is None else optional_int(suite_row.get("worker_network_upload_bytes") or suite_row.get("upload_bytes"))
    foreground_completion_seconds = None if suite_row is None else optional_float(suite_row.get("foreground_completion_seconds"))
    background_object_store_completion_seconds = (
        None if suite_row is None else optional_float(suite_row.get("background_object_store_completion_seconds"))
    )
    mu_out_observed_mib_per_s = proxy_metrics["mu_out_observed_mib_per_s"]
    if mu_out_observed_mib_per_s is None:
        mu_out_observed_mib_per_s = mib_per_second(
            upload_bytes or logical_write_bytes,
            background_object_store_completion_seconds,
        )
    prediction = predict_backpressure(
        lambda_in_mib_per_s=lambda_in_mib_per_s,
        mu_out_configured_mib_per_s=rate_limit_mib_per_s,
        mu_out_observed_mib_per_s=mu_out_observed_mib_per_s,
        high_pages=high_pages,
        low_pages=low_pages,
        page_size_bytes=page_size_bytes,
    )
    return {
        "timestamp_utc": utc_iso(),
        "rate_label": rate_label,
        "rate_limit_mib_per_s": rate_limit_mib_per_s,
        "foreground_completion_seconds": foreground_completion_seconds,
        "background_object_store_completion_seconds": background_object_store_completion_seconds,
        "backpressure_wait_episode_count": wait_metrics["backpressure_wait_episode_count"],
        "backpressure_wait_ns_total": wait_metrics["backpressure_wait_ns_total"],
        "backpressure_wait_ns_max": wait_metrics["backpressure_wait_ns_max"],
        "logical_write_bytes": logical_write_bytes,
        "upload_bytes": upload_bytes,
        "proxy_upload_bytes": proxy_metrics["proxy_upload_bytes"],
        "proxy_elapsed_seconds": proxy_metrics["proxy_elapsed_seconds"],
        "proxy_throttle_sleep_seconds": proxy_metrics["proxy_throttle_sleep_seconds"],
        "lambda_in_mib_per_s": lambda_in_mib_per_s,
        "mu_out_observed_mib_per_s": mu_out_observed_mib_per_s,
        "page_size_bytes": page_size_bytes,
        "high_pages": high_pages,
        "low_pages": low_pages,
        **prediction,
        "status": "" if suite_row is None else suite_row.get("status", ""),
        "error": "" if suite_row is None else suite_row.get("error", ""),
    }


def write_results_csv(path: pathlib.Path, rows: Sequence[Mapping[str, Any]]) -> None:
    fields = [
        "timestamp_utc",
        "rate_label",
        "rate_limit_mib_per_s",
        "foreground_completion_seconds",
        "background_object_store_completion_seconds",
        "backpressure_wait_episode_count",
        "backpressure_wait_ns_total",
        "backpressure_wait_ns_max",
        "logical_write_bytes",
        "upload_bytes",
        "proxy_upload_bytes",
        "proxy_elapsed_seconds",
        "proxy_throttle_sleep_seconds",
        "lambda_in_mib_per_s",
        "mu_out_observed_mib_per_s",
        "page_size_bytes",
        "high_pages",
        "low_pages",
        "delta_watermark_bytes",
        "t_block_pred_configured",
        "t_block_pred_observed",
        "p_block_pred",
        "status",
        "error",
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fp:
        writer = csv.DictWriter(fp, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({field: row.get(field, "") for field in fields})


def build_aggregate_summary(rows: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    metric_names = (
        "foreground_completion_seconds",
        "background_object_store_completion_seconds",
        "backpressure_wait_episode_count",
        "backpressure_wait_ns_total",
        "backpressure_wait_ns_max",
        "t_block_pred_configured",
        "t_block_pred_observed",
        "p_block_pred",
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
    parser.add_argument(
        "--tachyon-env",
        action="append",
        default=[],
        help="Repeatable KEY=VALUE overrides injected into calibration and shaped Tachyon runs.",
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
    results: List[Dict[str, Any]] = []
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
            calibration_dir = paths.subruns_dir / "calibration"
            calibration_env = apply_raw_env_overrides(os.environ, raw_overrides=args.tachyon_env)
            calibration_proc = run_f4_suite_with_env(
                repo_root,
                calibration_dir,
                env=calibration_env,
                width=int(args.fits_width),
                height=int(args.fits_height),
            )
            (paths.logs_dir / "calibration.stdout.log").write_text(calibration_proc.stdout, encoding="utf-8")
            (paths.logs_dir / "calibration.stderr.log").write_text(calibration_proc.stderr, encoding="utf-8")
            if calibration_proc.returncode != 0:
                raise RuntimeError(
                    f"calibration run failed rc={calibration_proc.returncode}: {calibration_proc.stderr.strip()}"
                )
            suite_row = load_first_measured_row(calibration_dir / "results.csv")
            calibration_stderr = find_stderr_log(calibration_dir).read_text(encoding="utf-8", errors="replace")
            lambda_in_mib_per_s = mib_per_second(
                optional_int(suite_row.get("logical_write_bytes")),
                optional_float(suite_row.get("foreground_completion_seconds")),
            )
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
                stderr_text=calibration_stderr,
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
                    width=int(args.fits_width),
                    height=int(args.fits_height),
                )
                (paths.logs_dir / f"{rate['rate_label']}.stdout.log").write_text(suite_proc.stdout, encoding="utf-8")
                (paths.logs_dir / f"{rate['rate_label']}.stderr.log").write_text(suite_proc.stderr, encoding="utf-8")
                stop_proxy(proxy)
                suite_row = load_first_measured_row(subrun_dir / "results.csv")
                stderr_text = find_stderr_log(subrun_dir).read_text(encoding="utf-8", errors="replace")
                results.append(
                    build_result_row(
                        rate_label=str(rate["rate_label"]),
                        rate_limit_mib_per_s=float(rate["rate_limit_mib_per_s"]),
                        suite_row=suite_row,
                        stderr_text=stderr_text,
                        page_size_bytes=page_size_bytes,
                        high_pages=high_pages,
                        low_pages=low_pages,
                        lambda_in_mib_per_s=lambda_in_mib_per_s,
                        proxy_metrics_path=proxy.metrics_json,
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
                "fits_width": int(args.fits_width),
                "fits_height": int(args.fits_height),
                "plan": rate_plan,
            },
        )
        write_results_csv(paths.results_csv, results)
        write_json(paths.aggregate_summary_json, build_aggregate_summary(results))
        write_json(
            paths.prediction_vs_observation_json,
            {
                "schema_version": 1,
                "run_id": run_id,
                "rows": results,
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
                "rate_plan_json": str(paths.rate_plan_json),
                "tc_state_before_txt": str(paths.tc_state_before_txt),
                "tc_state_after_txt": str(paths.tc_state_after_txt),
                "throttle_backend": "proxy_upload",
                "tachyon_env_overrides": list(args.tachyon_env),
                "fits_width": int(args.fits_width),
                "fits_height": int(args.fits_height),
            },
        )
    finally:
        state_after = "DRY_RUN: proxy throttle does not mutate tc state\n"
        paths.tc_state_after_txt.write_text(state_after, encoding="utf-8")

    print(f"F4 backpressure tc artifacts written to {paths.output_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
