#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import json
import math
import os
import pathlib
import re
import resource
import shlex
import shutil
import signal
import statistics
import subprocess
import sys
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

import benchmark_provenance

from runtime_telemetry import (
    RecoverStatsSampler,
    RuntimeTelemetryPaths,
    WorkerTelemetryCapture,
    build_application_timeseries_from_events,
    build_runtime_telemetry_paths,
    derive_runtime_completion_contract,
    wait_for_background_object_store_completion,
    should_capture_runtime_telemetry,
    telemetry_manifest_entry,
    write_runtime_telemetry_manifest,
    write_runtime_telemetry_metadata,
)


W2_SMALL_RANDOM_SEEK_WORKLOAD = "w2_small_random_seek"
W3_CFITSIO_TRACE_WORKLOAD = "w3_cfitsio_trace"
SUPPORTED_WORKLOADS = ("sequential", "random64k", W2_SMALL_RANDOM_SEEK_WORKLOAD, "mixed", W3_CFITSIO_TRACE_WORKLOAD)
DEFAULT_WORKLOADS = ("sequential", "random64k", "mixed", W3_CFITSIO_TRACE_WORKLOAD)
SUPPORTED_BACKENDS = ("native_posix", "ramfs_direct", "shm_only", "tachyon")
DEFAULT_BACKENDS = ("native_posix", "shm_only", "tachyon")
DEFAULT_OUTPUT_ROOT = pathlib.Path("tests/benchmarks/runs")
DEFAULT_W3_TRACE_PATH = pathlib.Path("tests/benchmarks/w3_cfitsio_trace_smoke.txt")
DEFAULT_W3_GOLDEN_PATH = pathlib.Path("tests/benchmarks/w3_cfitsio_trace_golden.bin")
DEFAULT_LOCAL_DISK_ROOT = pathlib.Path("/var/tmp")
BENCH_BLOCK_SIZE_BYTES = 64 * 1024
MIB_BYTES = 1024 * 1024
DEFAULT_TACHYON_SHM_NAME = "tachyon_shm_pool"
MAX_TACHYON_SHM_NAME_LEN = 255
DEFAULT_WARMUP_RUNS = 0
DEFAULT_REPEAT = 1
STRACE_CATEGORY_SYSCALLS = {
    "strace_open_calls": ("open", "openat", "openat2"),
    "strace_read_calls": ("read", "pread", "pread64", "preadv", "preadv2"),
    "strace_write_calls": ("write", "pwrite", "pwrite64", "pwritev", "pwritev2"),
    "strace_seek_calls": ("lseek", "_llseek"),
    "strace_fsync_calls": ("fsync", "fdatasync"),
    "strace_close_calls": ("close", "close_range"),
    "strace_network_calls": (
        "socket", "socketpair", "connect", "accept", "accept4",
        "bind", "listen", "send", "sendto", "sendmsg", "sendmmsg",
        "recv", "recvfrom", "recvmsg", "recvmmsg",
        "poll", "ppoll", "select", "pselect6", "epoll_wait", "epoll_pwait", "epoll_pwait2",
        "shutdown", "getsockopt", "setsockopt", "getsockname", "getpeername",
    ),
    "strace_network_socket_calls": ("socket", "socketpair"),
    "strace_network_connect_calls": ("connect",),
    "strace_network_accept_calls": ("accept", "accept4"),
    "strace_network_send_calls": ("send", "sendto", "sendmsg", "sendmmsg"),
    "strace_network_recv_calls": ("recv", "recvfrom", "recvmsg", "recvmmsg"),
    "strace_network_poll_calls": ("poll", "ppoll", "select", "pselect6", "epoll_wait", "epoll_pwait", "epoll_pwait2"),
    "strace_network_control_calls": ("bind", "listen", "shutdown", "getsockopt", "setsockopt", "getsockname", "getpeername"),
}
STRACE_CATEGORY_FIELDS = tuple(STRACE_CATEGORY_SYSCALLS.keys())
STRACE_PRIMARY_SUMMARY_FIELDS = (
    "strace_open_calls",
    "strace_read_calls",
    "strace_write_calls",
    "strace_seek_calls",
    "strace_fsync_calls",
    "strace_close_calls",
    "strace_network_calls",
)
STRACE_AGGREGATE_SUMMARY_FIELDS = (
    "strace_total_calls",
    "strace_total_calls_per_million_ops",
    *STRACE_CATEGORY_FIELDS,
)
STRACE_CONSOLE_SUMMARY_FIELDS = (
    "strace_total_calls",
    "strace_total_calls_per_million_ops",
    *STRACE_PRIMARY_SUMMARY_FIELDS,
)
STRACE_DETAIL_LINE_RE = re.compile(
    r"^\s*(?:\[pid\s+\d+\]\s+|\d+\s+)?(?:\d+(?:\.\d+)?\s+)?(?P<syscall>[A-Za-z_][A-Za-z0-9_]*)\("
)
STRACE_DETAIL_ERROR_RE = re.compile(r"=\s*-1(?:\s|$)")
STRACE_DETAIL_RETURN_VALUE_RE = re.compile(r"=\s*(?P<value>-?\d+)(?:\s|$)")
STRACE_DETAIL_TX_SYSCALLS = ("send", "sendto", "sendmsg", "sendmmsg")
STRACE_DETAIL_RX_SYSCALLS = ("recv", "recvfrom", "recvmsg", "recvmmsg")
STRACE_DETAIL_TRACE_SYSCALLS = tuple(
    dict.fromkeys(
        syscall
        for syscall_names in STRACE_CATEGORY_SYSCALLS.values()
        for syscall in syscall_names
        if syscall not in {"pread", "pwrite"}
    )
)
STRACE_RESULT_FIELDS = (
    "strace_capture_status",
    "strace_total_calls",
    "strace_total_errors",
) + STRACE_CATEGORY_FIELDS
TRACE_REPLAY_RESULT_FIELDS = (
    "trace_replay_status",
    "trace_path",
    "golden_path",
    "trace_ops_total",
    "trace_ops_replayed",
    "trace_bytes_replayed",
    "golden_bytes",
    "trace_consistency_ok",
    "golden_verify_ok",
)
RUSAGE_RESULT_FIELDS = (
    "app_user_cpu_seconds",
    "app_system_cpu_seconds",
    "app_maxrss_kib",
    "app_voluntary_ctx_switches",
    "app_involuntary_ctx_switches",
    "worker_user_cpu_seconds",
    "worker_system_cpu_seconds",
    "worker_maxrss_kib",
    "worker_voluntary_ctx_switches",
    "worker_involuntary_ctx_switches",
)
NETWORK_EVIDENCE_RESULT_FIELDS = (
    "app_network_tx_bytes",
    "app_network_rx_bytes",
    "worker_network_request_calls",
    "worker_network_upload_bytes",
    "worker_network_upload_request_calls",
    "worker_network_download_request_calls",
    "worker_network_download_bytes",
)
WORKER_NETWORK_UPLOAD_REQUEST_FIELDS = (
    "object_putobject_calls",
    "object_multipart_create_calls",
    "object_upload_part_calls",
    "object_complete_multipart_calls",
    "object_abort_multipart_calls",
)
TRACE_REPLAY_STRING_FIELDS = ("trace_replay_status", "trace_path", "golden_path")
TRACE_REPLAY_NUMERIC_FIELDS = tuple(
    field for field in TRACE_REPLAY_RESULT_FIELDS if field not in TRACE_REPLAY_STRING_FIELDS
)
BARRIER_OBJECT_RESULT_FIELDS = (
    "object_head_ok",
    "object_range_get_ok",
    "object_content_length",
    "object_verify_mode",
    "object_verify_error",
    "barrier_semantics_ok",
)
WORKER_LOG_RESULT_FIELDS = (
    "background_trigger_reason",
    "object_putobject_calls",
    "object_multipart_create_calls",
    "object_upload_part_calls",
    "object_complete_multipart_calls",
    "object_abort_multipart_calls",
    "logical_dirty_bytes",
    "upload_bytes",
    "write_amplification",
    "worker_retry_events",
    "worker_retry_max",
    "pool_total_pages",
    "pool_used_pages",
    "pool_free_pages",
    "file_pending_remote_commit_pages",
    "file_pinned_pages",
    "mpu_queue_pending",
    "mpu_queue_inflight",
    "mpu_queue_pending_peak",
    "mpu_queue_inflight_peak",
    "backpressure_gate_state",
    "backpressure_high_pages",
    "backpressure_low_pages",
    "backpressure_notify_open_total",
    "mpu_queue_depth_samples",
    "mpu_queue_depth_sum",
    "mpu_queue_depth_nonzero_samples",
    "mpu_queue_depth_ge_2_samples",
    "mpu_queue_depth_ge_4_samples",
    "mpu_queue_depth_peak",
    "backpressure_enter_throttled_total",
    "backpressure_exit_throttled_total",
    "backpressure_wait_wakeup_total",
    "backpressure_wait_timeout_total",
    "event_write_total",
    "event_read_miss_total",
    "range_get_requests",
    "range_get_bytes",
    "range_get_avg_bytes",
    "event_fsync_total",
    "event_close_total",
)
WORKER_LOG_NUMERIC_FIELDS = tuple(
    field for field in WORKER_LOG_RESULT_FIELDS if field not in ("background_trigger_reason", "backpressure_gate_state")
)
WORKER_LOG_FLOAT_PATTERN = r"-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?"
WORKER_LOG_SYNCING_RE = re.compile(
    r"^\[Upload\]\[(?P<reason>[A-Z_]+)\] Syncing .+ \((?P<bytes>\d+) bytes\)\.\.\.$"
)
WORKER_LOG_PUTOBJECT_SUCCESS_RE = re.compile(
    r"^\[Upload\]\[(?P<reason>[A-Z_]+)\] Success: .+ \(PutObject\)$"
)
WORKER_LOG_PUTOBJECT_FAILURE_RE = re.compile(
    r"^\[Upload\]\[(?P<reason>[A-Z_]+)\] Attempt \d+ failed: "
)
WORKER_LOG_PUTOBJECT_BLOCKED_RE = re.compile(
    r"^\[Upload\]\[(?P<reason>[A-Z_]+)\] PutObject blocked\b"
)
WORKER_LOG_MPU_STATS_RE = re.compile(
    rf"^\[Upload\]\[(?P<reason>[A-Z_]+)\] MPU Stats for .+: "
    rf"logical_parts=(?P<logical_parts>\d+), "
    rf"successful_upload_parts=(?P<successful_upload_parts>\d+), "
    rf"logical_mib=(?P<logical_mib>{WORKER_LOG_FLOAT_PATTERN}), "
    rf"physical_mib=(?P<physical_mib>{WORKER_LOG_FLOAT_PATTERN}), "
    rf"write_amp=(?P<write_amp>{WORKER_LOG_FLOAT_PATTERN})$"
)
WORKER_LOG_MPU_SUCCESS_RE = re.compile(
    r"^\[Upload\]\[(?P<reason>[A-Z_]+)\] Success: .+ \(MPU parts=(?P<parts>\d+)\)$"
)
WORKER_LOG_CREATE_MPU_ERROR_RE = re.compile(
    r"^\[Upload\]\[(?P<reason>[A-Z_]+)\] CreateMultipartUpload (?:failed|blocked)\b"
)
WORKER_LOG_UPLOAD_PART_ERROR_RE = re.compile(
    r"^\[Upload\]\[(?P<reason>[A-Z_]+)\] UploadPart (?:failed|blocked)\b"
)
WORKER_LOG_COMPLETE_MPU_ERROR_RE = re.compile(
    r"^\[Upload\]\[(?P<reason>[A-Z_]+)\] CompleteMultipartUpload (?:failed|blocked)\b"
)
WORKER_LOG_ABORT_MPU_ERROR_RE = re.compile(
    r"^\[Upload\]\[(?P<reason>[A-Z_]+)\] AbortMultipartUpload failed\b"
)


@dataclass
class ResultRow:
    timestamp_utc: str
    backend: str
    workload: str
    total_bytes: int
    fsync_interval_ops: Optional[int]
    elapsed_seconds: Optional[float]
    transfer_bytes: Optional[int]
    throughput_mib_per_s: Optional[float]
    checksum: Optional[int]
    write_ops: Optional[int]
    read_ops: Optional[int]
    op_count: Optional[int]
    fsync_count: Optional[int]
    write_seconds: Optional[float]
    read_seconds: Optional[float]
    barrier_seconds: Optional[float]
    close_seconds: Optional[float]
    write_p50_us: Optional[float]
    write_p95_us: Optional[float]
    write_p99_us: Optional[float]
    read_p50_us: Optional[float]
    read_p95_us: Optional[float]
    read_p99_us: Optional[float]
    fsync_p50_us: Optional[float]
    fsync_p95_us: Optional[float]
    fsync_p99_us: Optional[float]
    status: str
    error: str
    fsync_interval_bytes: Optional[int] = None
    final_fsync_enabled: Optional[int] = None
    logical_write_bytes: Optional[int] = None
    application_write_throughput_mib_per_s: Optional[float] = None
    write_stage_throughput_mib_per_s: Optional[float] = None
    strace_total_calls: Optional[int] = None
    strace_total_calls_per_million_ops: Optional[float] = None
    strace_total_errors: Optional[int] = None
    strace_capture_status: Optional[str] = None
    strace_open_calls: Optional[int] = None
    strace_read_calls: Optional[int] = None
    strace_write_calls: Optional[int] = None
    strace_seek_calls: Optional[int] = None
    strace_fsync_calls: Optional[int] = None
    strace_close_calls: Optional[int] = None
    strace_network_calls: Optional[int] = None
    strace_network_socket_calls: Optional[int] = None
    strace_network_connect_calls: Optional[int] = None
    strace_network_accept_calls: Optional[int] = None
    strace_network_send_calls: Optional[int] = None
    strace_network_recv_calls: Optional[int] = None
    strace_network_poll_calls: Optional[int] = None
    strace_network_control_calls: Optional[int] = None
    app_user_cpu_seconds: Optional[float] = None
    app_system_cpu_seconds: Optional[float] = None
    app_maxrss_kib: Optional[int] = None
    app_voluntary_ctx_switches: Optional[int] = None
    app_involuntary_ctx_switches: Optional[int] = None
    app_network_tx_bytes: Optional[int] = None
    app_network_rx_bytes: Optional[int] = None
    worker_user_cpu_seconds: Optional[float] = None
    worker_system_cpu_seconds: Optional[float] = None
    worker_maxrss_kib: Optional[int] = None
    worker_voluntary_ctx_switches: Optional[int] = None
    worker_involuntary_ctx_switches: Optional[int] = None
    worker_network_request_calls: Optional[int] = None
    worker_network_upload_bytes: Optional[int] = None
    worker_network_upload_request_calls: Optional[int] = None
    worker_network_download_request_calls: Optional[int] = None
    worker_network_download_bytes: Optional[int] = None
    trace_replay_status: Optional[str] = None
    trace_path: Optional[str] = None
    golden_path: Optional[str] = None
    trace_ops_total: Optional[int] = None
    trace_ops_replayed: Optional[int] = None
    trace_bytes_replayed: Optional[int] = None
    golden_bytes: Optional[int] = None
    trace_consistency_ok: Optional[int] = None
    golden_verify_ok: Optional[int] = None
    background_trigger_reason: Optional[str] = None
    object_putobject_calls: Optional[int] = None
    object_multipart_create_calls: Optional[int] = None
    object_upload_part_calls: Optional[int] = None
    object_complete_multipart_calls: Optional[int] = None
    object_abort_multipart_calls: Optional[int] = None
    logical_dirty_bytes: Optional[int] = None
    upload_bytes: Optional[int] = None
    write_amplification: Optional[float] = None
    worker_retry_events: Optional[int] = None
    worker_retry_max: Optional[int] = None
    pool_total_pages: Optional[int] = None
    pool_used_pages: Optional[int] = None
    pool_free_pages: Optional[int] = None
    file_pending_remote_commit_pages: Optional[int] = None
    file_pinned_pages: Optional[int] = None
    mpu_queue_pending: Optional[int] = None
    mpu_queue_inflight: Optional[int] = None
    mpu_queue_pending_peak: Optional[int] = None
    mpu_queue_inflight_peak: Optional[int] = None
    backpressure_gate_state: Optional[str] = None
    backpressure_high_pages: Optional[int] = None
    backpressure_low_pages: Optional[int] = None
    backpressure_notify_open_total: Optional[int] = None
    mpu_queue_depth_samples: Optional[int] = None
    mpu_queue_depth_sum: Optional[int] = None
    mpu_queue_depth_nonzero_samples: Optional[int] = None
    mpu_queue_depth_ge_2_samples: Optional[int] = None
    mpu_queue_depth_ge_4_samples: Optional[int] = None
    mpu_queue_depth_peak: Optional[int] = None
    backpressure_enter_throttled_total: Optional[int] = None
    backpressure_exit_throttled_total: Optional[int] = None
    backpressure_wait_wakeup_total: Optional[int] = None
    backpressure_wait_timeout_total: Optional[int] = None
    event_write_total: Optional[int] = None
    event_read_miss_total: Optional[int] = None
    range_get_requests: Optional[int] = None
    range_get_bytes: Optional[int] = None
    range_get_avg_bytes: Optional[float] = None
    event_fsync_total: Optional[int] = None
    event_close_total: Optional[int] = None
    object_head_ok: Optional[int] = None
    object_range_get_ok: Optional[int] = None
    object_content_length: Optional[int] = None
    object_verify_mode: Optional[str] = None
    object_verify_error: Optional[str] = None
    barrier_semantics_ok: Optional[int] = None
    foreground_completion_seconds: Optional[float] = None
    foreground_completion_event: Optional[str] = None
    background_object_store_completion_seconds: Optional[float] = None
    background_object_store_completion_source: Optional[str] = None
    background_completion_after_foreground_seconds: Optional[float] = None
    backend_drain_completion_seconds: Optional[float] = None
    backend_drain_after_foreground_seconds: Optional[float] = None
    completion_contract_status: Optional[str] = None
    sample_kind: str = "measured"
    sample_index: Optional[int] = None
    sample_sequence: Optional[int] = None
    temperature_label: Optional[str] = None


@dataclass
class RunArtifacts:
    run_id: str
    output_dir: pathlib.Path
    result_csv: pathlib.Path
    aggregate_summary_path: pathlib.Path
    manifest_path: pathlib.Path
    decision_path: pathlib.Path
    env_summary_path: pathlib.Path
    logs_dir: pathlib.Path
    runtime_telemetry_manifest_path: pathlib.Path


@dataclass(frozen=True)
class ProtocolSample:
    sample_kind: str
    sample_index: int
    sample_sequence: int
    temperature_label: str

    @property
    def label(self) -> str:
        return f"{self.sample_kind}{self.sample_index:02d}_{self.temperature_label}"


def utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0)


def utc_iso(ts: Optional[dt.datetime] = None) -> str:
    actual = ts or utc_now()
    return actual.isoformat().replace("+00:00", "Z")


def default_run_id(ts: dt.datetime) -> str:
    return f"thesis-suite-{ts.strftime('%Y%m%dT%H%M%SZ')}"


def shell_join(parts: Sequence[str]) -> str:
    return " ".join(shlex.quote(part) for part in parts)


def resolve_path(repo_root: pathlib.Path, raw_path: str) -> pathlib.Path:
    path = pathlib.Path(raw_path).expanduser()
    if not path.is_absolute():
        path = repo_root / path
    return path.resolve()


def build_artifacts(repo_root: pathlib.Path, args: argparse.Namespace, run_id: str) -> RunArtifacts:
    if args.output_dir:
        output_dir = resolve_path(repo_root, args.output_dir)
    else:
        output_dir = (repo_root / DEFAULT_OUTPUT_ROOT / run_id).resolve()

    result_csv = output_dir / "results.csv"
    return RunArtifacts(
        run_id=run_id,
        output_dir=output_dir,
        result_csv=result_csv,
        aggregate_summary_path=output_dir / "aggregate_summary.json",
        manifest_path=output_dir / "manifest.json",
        decision_path=output_dir / "decision.out",
        env_summary_path=output_dir / "env_summary.json",
        logs_dir=output_dir / "logs",
        runtime_telemetry_manifest_path=output_dir / "runtime_telemetry_manifest.json",
    )


def ensure_run_layout(artifacts: RunArtifacts) -> None:
    artifacts.output_dir.mkdir(parents=True, exist_ok=True)
    artifacts.logs_dir.mkdir(parents=True, exist_ok=True)


def build_protocol_samples(
    warmup_runs: int,
    repeat: int,
    drop_caches_before_sample: bool = False,
) -> List[ProtocolSample]:
    if warmup_runs < 0:
        raise ValueError("warmup_runs must be >= 0")
    if repeat <= 0:
        raise ValueError("repeat must be > 0")

    samples: List[ProtocolSample] = []
    total_runs = warmup_runs + repeat
    for zero_based_sequence in range(total_runs):
        sample_sequence = zero_based_sequence + 1
        if zero_based_sequence < warmup_runs:
            sample_kind = "warmup"
            sample_index = zero_based_sequence + 1
        else:
            sample_kind = "measured"
            sample_index = zero_based_sequence - warmup_runs + 1
        samples.append(
            ProtocolSample(
                sample_kind=sample_kind,
                sample_index=sample_index,
                sample_sequence=sample_sequence,
                temperature_label="cold" if drop_caches_before_sample or zero_based_sequence == 0 else "hot",
            )
        )
    return samples


def apply_protocol_sample(row: Any, sample: Optional[ProtocolSample]) -> None:
    if sample is None:
        return
    row.sample_kind = sample.sample_kind
    row.sample_index = sample.sample_index
    row.sample_sequence = sample.sample_sequence
    row.temperature_label = sample.temperature_label


def percentile_value(samples: Sequence[float], percentile: float) -> float:
    if not samples:
        raise ValueError("percentile_value requires at least one sample")
    if len(samples) == 1:
        return float(samples[0])
    sorted_samples = sorted(float(sample) for sample in samples)
    bounded_percentile = min(100.0, max(0.0, percentile))
    rank = (bounded_percentile / 100.0) * float(len(sorted_samples) - 1)
    lower_index = int(math.floor(rank))
    upper_index = int(math.ceil(rank))
    lower_value = sorted_samples[lower_index]
    upper_value = sorted_samples[upper_index]
    if lower_index == upper_index:
        return lower_value
    blend = rank - float(lower_index)
    return lower_value + (upper_value - lower_value) * blend


def summarize_numeric_samples(samples: Sequence[float]) -> Optional[Dict[str, Any]]:
    if not samples:
        return None
    values = [float(sample) for sample in samples]
    p25 = percentile_value(values, 25.0)
    p75 = percentile_value(values, 75.0)
    stddev = 0.0 if len(values) < 2 else statistics.stdev(values)
    ci95_half_width = 0.0 if len(values) < 2 else (1.96 * stddev / math.sqrt(len(values)))
    mean_value = statistics.fmean(values)
    return {
        "count": len(values),
        "min": min(values),
        "max": max(values),
        "median": statistics.median(values),
        "mean": mean_value,
        "p95": percentile_value(values, 95.0),
        "p99": percentile_value(values, 99.0),
        "stddev": stddev,
        "ci95_half_width": ci95_half_width,
        "ci95_lower": mean_value - ci95_half_width,
        "ci95_upper": mean_value + ci95_half_width,
        "iqr": p75 - p25,
    }


def build_aggregate_summary_payload(
    *,
    suite_name: str,
    run_id: str,
    mode: str,
    status: str,
    warmup_runs: int,
    repeat: int,
    rows: Sequence[Any],
    group_fields: Sequence[str],
    metric_fields: Sequence[str],
) -> Dict[str, Any]:
    grouped_rows: Dict[Tuple[Any, ...], List[Any]] = {}
    for row in rows:
        key = tuple(getattr(row, field, None) for field in group_fields)
        grouped_rows.setdefault(key, []).append(row)

    groups: List[Dict[str, Any]] = []
    for key, group in sorted(
        grouped_rows.items(),
        key=lambda item: tuple("" if value is None else str(value) for value in item[0]),
    ):
        first_row = group[0]
        warmup_group = [row for row in group if getattr(row, "sample_kind", "measured") == "warmup"]
        measured_group = [row for row in group if getattr(row, "sample_kind", "measured") != "warmup"]
        measured_ok_group = [row for row in measured_group if getattr(row, "status", None) == "ok"]
        metrics: Dict[str, Any] = {}
        for field in metric_fields:
            values = []
            for row in measured_ok_group:
                value = getattr(row, field, None)
                if isinstance(value, bool) or value is None:
                    continue
                if isinstance(value, (int, float)):
                    values.append(float(value))
            field_summary = summarize_numeric_samples(values)
            if field_summary is not None:
                metrics[field] = field_summary

        groups.append(
            {
                **{field: getattr(first_row, field, None) for field in group_fields},
                "warmup_rows": len(warmup_group),
                "measured_rows": len(measured_group),
                "measured_ok_rows": len(measured_ok_group),
                "measured_failed_rows": sum(1 for row in measured_group if getattr(row, "status", None) != "ok"),
                "cold_rows": sum(1 for row in group if getattr(row, "temperature_label", None) == "cold"),
                "hot_rows": sum(1 for row in group if getattr(row, "temperature_label", None) == "hot"),
                "metrics": metrics,
            }
        )

    return {
        "suite": suite_name,
        "run_id": run_id,
        "mode": mode,
        "status": status,
        "protocol": {
            "warmup_runs": warmup_runs,
            "repeat": repeat,
            "summary_scope": "measured_ok_rows",
            "temperature_labels": {
                "cold": "sample_sequence == 1",
                "hot": "sample_sequence > 1",
            },
        },
        "group_count": len(groups),
        "groups": groups,
    }


def format_aggregate_summary_lines(
    payload: Dict[str, Any],
    *,
    label_fields: Sequence[str],
    preferred_metrics: Sequence[str],
) -> List[str]:
    lines: List[str] = []
    for group in payload.get("groups", []):
        label = " ".join(
            f"{field}={group[field]}" for field in label_fields if group.get(field) not in (None, "")
        )
        summary_parts = [
            f"warmup={group.get('warmup_rows', 0)}",
            f"measured={group.get('measured_rows', 0)}",
            f"measured_ok={group.get('measured_ok_rows', 0)}",
            f"cold={group.get('cold_rows', 0)}",
            f"hot={group.get('hot_rows', 0)}",
        ]
        metrics = group.get("metrics", {})
        for metric_name in preferred_metrics:
            metric_summary = metrics.get(metric_name)
            if not metric_summary:
                continue
            summary_parts.append(
                (
                    f"{metric_name}[n={metric_summary['count']} median={metric_summary['median']:.6f} "
                    f"mean={metric_summary['mean']:.6f} p95={metric_summary['p95']:.6f} "
                    f"p99={metric_summary['p99']:.6f} stddev={metric_summary['stddev']:.6f} "
                    f"ci95={metric_summary['ci95_half_width']:.6f}]"
                )
            )
        lines.append(f"[summary] {label} {' '.join(summary_parts)}".rstrip())
    return lines


def selected_environment() -> Dict[str, Any]:
    include_keys = ["HOME", "PATH", "PYTHONPATH", "PWD", "SHELL", "USER", "VIRTUAL_ENV"]
    summary: Dict[str, Any] = {key: os.environ[key] for key in include_keys if key in os.environ}
    tachyon_env = {key: value for key, value in os.environ.items() if key.startswith("TACHYON_")}
    if tachyon_env:
        summary["tachyon"] = tachyon_env
    return summary


def repo_git_commit(repo_root: pathlib.Path) -> Optional[str]:
    try:
        completed = subprocess.run(["git", "rev-parse", "HEAD"], cwd=str(repo_root), check=True, capture_output=True, text=True)
    except Exception:
        return None
    return completed.stdout.strip() or None


def build_config_hash_payload(args: argparse.Namespace, mode: str, environment: Dict[str, Any], trace_replay: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    excluded = {"output", "output_dir", "run_id"}
    arg_payload = {key: value for key, value in vars(args).items() if key not in excluded}
    return {
        "mode": mode,
        "args": arg_payload,
        "environment": environment,
        "trace_replay": trace_replay,
    }


def stable_config_hash(payload: Dict[str, Any]) -> str:
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def write_json(path: pathlib.Path, payload: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")


def write_env_summary(
    path: pathlib.Path,
    args: argparse.Namespace,
    repo_root: pathlib.Path,
    artifacts: RunArtifacts,
    mode: str,
) -> None:
    trace_path, golden_path = resolve_trace_replay_inputs(repo_root, args, W3_CFITSIO_TRACE_WORKLOAD)
    trace_replay = (
        None
        if W3_CFITSIO_TRACE_WORKLOAD not in args.workloads
        else {
            "workload": W3_CFITSIO_TRACE_WORKLOAD,
            "trace_path": None if trace_path is None else str(trace_path),
            "golden_path": None if golden_path is None else str(golden_path),
        }
    )
    environment = selected_environment()
    config_hash_payload = build_config_hash_payload(args, mode, environment, trace_replay)
    payload = {
        "run_id": artifacts.run_id,
        "mode": mode,
        "argv": sys.argv,
        "cwd": os.getcwd(),
        "repo_root": str(repo_root),
        "git_commit": repo_git_commit(repo_root),
        "config_hash": stable_config_hash(config_hash_payload),
        "config_hash_payload_version": 1,
        "python_executable": sys.executable,
        "python_version": sys.version,
        "bench_entry": str(resolve_path(repo_root, args.bench_bin)),
        "bench_build_type": benchmark_provenance.read_cmake_build_type(resolve_path(repo_root, args.bench_bin).parents[1]),
        "result_csv": str(artifacts.result_csv),
        "output_dir": str(artifacts.output_dir),
        "trace_replay": trace_replay,
        "environment": environment,
    }
    write_json(path, payload)


def normalize_shm_name(shm_name: str) -> str:
    normalized = shm_name.strip().lstrip("/")
    if normalized:
        return normalized
    return DEFAULT_TACHYON_SHM_NAME


def sanitize_scope_token(raw: str) -> str:
    sanitized = "".join(char if char.isalnum() else "_" for char in normalize_shm_name(raw))
    sanitized = sanitized.strip("_")
    if sanitized:
        return sanitized
    return "scope"


def truncate_with_hash(value: str, max_length: int) -> str:
    if len(value) <= max_length:
        return value
    digest = hashlib.sha1(value.encode("utf-8")).hexdigest()[:12]
    keep = max(1, max_length - len(digest) - 1)
    return f"{value[:keep].rstrip('_')}_{digest}"


def build_scoped_shm_name(
    run_id: Optional[str] = None,
    case_id: Optional[str] = None,
    prefix: str = DEFAULT_TACHYON_SHM_NAME,
    unique_suffix: Optional[str] = None,
) -> str:
    parts = [sanitize_scope_token(prefix)]
    scope_parts = [
        sanitize_scope_token(token)
        for token in (run_id, case_id, unique_suffix)
        if token not in (None, "")
    ]
    if not scope_parts:
        return parts[0]
    parts.extend(scope_parts)
    return truncate_with_hash("_".join(parts), MAX_TACHYON_SHM_NAME_LEN)


def shm_segment_path(shm_name: str) -> pathlib.Path:
    return pathlib.Path("/dev/shm") / normalize_shm_name(shm_name)


def manifest_journal_path_for_shm_name(shm_name: str) -> pathlib.Path:
    return pathlib.Path("/var/tmp") / f"tachyon_manifest_journal_{sanitize_scope_token(shm_name)}.bin"


def local_wal_path_for_shm_name(shm_name: str) -> pathlib.Path:
    return pathlib.Path("/var/tmp") / f"tachyon_local_wal_{sanitize_scope_token(shm_name)}.bin"


def cleanup_manifest_journal(repo_root: pathlib.Path, journal_path: Optional[str]) -> None:
    if not journal_path:
        return
    path = pathlib.Path(journal_path)
    run_cmd(["rm", "-f", str(path), f"{path}.payload"], cwd=repo_root)


def cleanup_local_wal(repo_root: pathlib.Path, wal_path: Optional[str]) -> None:
    if not wal_path:
        return
    run_cmd(["rm", "-f", str(pathlib.Path(wal_path))], cwd=repo_root)


def cleanup_shm_segment(repo_root: pathlib.Path, shm_name: str) -> None:
    run_cmd(["rm", "-f", str(shm_segment_path(shm_name))], cwd=repo_root)


def read_process_environment(pid: int) -> Dict[str, str]:
    environ_path = pathlib.Path("/proc") / str(pid) / "environ"
    try:
        raw = environ_path.read_bytes()
    except OSError:
        return {}

    parsed: Dict[str, str] = {}
    for entry in raw.split(b"\0"):
        if not entry or b"=" not in entry:
            continue
        key, value = entry.split(b"=", 1)
        parsed[key.decode("utf-8", errors="ignore")] = value.decode("utf-8", errors="ignore")
    return parsed


def find_worker_pids(worker_name: str = "tachyon_worker", shm_name: Optional[str] = None) -> List[int]:
    proc_root = pathlib.Path("/proc")
    if not proc_root.exists():
        return []

    normalized_shm_name = None if shm_name is None else normalize_shm_name(shm_name)
    matched_pids: List[int] = []
    for entry in proc_root.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            comm = (entry / "comm").read_text().strip()
        except OSError:
            continue
        if comm != worker_name:
            continue
        if normalized_shm_name is None:
            matched_pids.append(int(entry.name))
            continue

        proc_env = read_process_environment(int(entry.name))
        candidate = proc_env.get("TACHYON_SHM_NAME", DEFAULT_TACHYON_SHM_NAME)
        if normalize_shm_name(candidate) == normalized_shm_name:
            matched_pids.append(int(entry.name))
    return matched_pids


def stop_workers_by_shm_name(worker_name: str = "tachyon_worker", shm_name: Optional[str] = None) -> None:
    seen_pgids = set()
    for pid in find_worker_pids(worker_name=worker_name, shm_name=shm_name):
        try:
            pgid = os.getpgid(pid)
        except ProcessLookupError:
            continue
        except OSError:
            continue
        if pgid in seen_pgids:
            continue
        seen_pgids.add(pgid)
        try:
            os.killpg(pgid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        except OSError:
            pass


def resolve_worker_shm_name(
    env: Optional[Dict[str, str]] = None,
    shm_name: Optional[str] = None,
    run_id: Optional[str] = None,
    case_id: Optional[str] = None,
    unique_suffix: Optional[str] = None,
) -> Optional[str]:
    if shm_name:
        return normalize_shm_name(shm_name)
    if env is not None and env.get("TACHYON_SHM_NAME"):
        return normalize_shm_name(env["TACHYON_SHM_NAME"])
    if any(token not in (None, "") for token in (run_id, case_id, unique_suffix)):
        return build_scoped_shm_name(
            run_id=run_id,
            case_id=case_id,
            unique_suffix=unique_suffix,
        )
    return None


def cleanup_environment(
    repo_root: pathlib.Path,
    env: Optional[Dict[str, str]] = None,
    shm_name: Optional[str] = None,
    worker_name: str = "tachyon_worker",
) -> None:
    resolved_shm_name = resolve_worker_shm_name(env=env, shm_name=shm_name)
    if resolved_shm_name is None:
        resolved_shm_name = normalize_shm_name(os.environ.get("TACHYON_SHM_NAME", DEFAULT_TACHYON_SHM_NAME))
    stop_workers_by_shm_name(worker_name=worker_name, shm_name=resolved_shm_name)
    cleanup_shm_segment(repo_root, resolved_shm_name)
    if env is not None:
        cleanup_manifest_journal(repo_root, env.get("TACHYON_MANIFEST_JOURNAL_PATH"))
        cleanup_local_wal(repo_root, env.get("TACHYON_LOCAL_WAL_PATH"))


def run_cmd(
    cmd: Sequence[str],
    cwd: pathlib.Path,
    env: Optional[Dict[str, str]] = None,
    check: bool = False,
) -> subprocess.CompletedProcess:
    proc = subprocess.run(
        list(cmd),
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
    )
    if check and proc.returncode != 0:
        raise RuntimeError(
            f"Command failed ({proc.returncode}): {shell_join(cmd)}\n"
            f"stdout:\n{proc.stdout}\n"
            f"stderr:\n{proc.stderr}"
        )
    return proc


def drop_kernel_caches(repo_root: pathlib.Path) -> None:
    sync_proc = subprocess.run(
        ["sync"],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
    )
    if sync_proc.returncode != 0:
        raise RuntimeError(
            f"Command failed ({sync_proc.returncode}): sync\n"
            f"stdout:\n{sync_proc.stdout}\n"
            f"stderr:\n{sync_proc.stderr}"
        )
    drop_proc = subprocess.run(
        ["sudo", "-n", "tee", "/proc/sys/vm/drop_caches"],
        cwd=str(repo_root),
        input="3\n",
        capture_output=True,
        text=True,
    )
    if drop_proc.returncode != 0:
        raise RuntimeError(
            "Command failed "
            f"({drop_proc.returncode}): sudo -n tee /proc/sys/vm/drop_caches\n"
            f"stdout:\n{drop_proc.stdout}\n"
            f"stderr:\n{drop_proc.stderr}"
        )


def start_worker(
    repo_root: pathlib.Path,
    log_path: pathlib.Path,
    env: Optional[Dict[str, str]] = None,
    shm_name: Optional[str] = None,
    worker_capture: Optional[WorkerTelemetryCapture] = None,
) -> subprocess.Popen:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    worker_env = None if env is None else dict(env)
    resolved_shm_name = resolve_worker_shm_name(env=worker_env, shm_name=shm_name)
    if resolved_shm_name is not None:
        if worker_env is None:
            worker_env = os.environ.copy()
        worker_env["TACHYON_SHM_NAME"] = resolved_shm_name

    if worker_capture is None:
        log_fp = log_path.open("w")
        proc = subprocess.Popen(
            [str(repo_root / "run_worker.sh")],
            cwd=str(repo_root),
            env=worker_env,
            stdout=log_fp,
            stderr=subprocess.STDOUT,
            preexec_fn=os.setsid,
            text=True,
        )
        proc._tachyon_log_fp = log_fp  # type: ignore[attr-defined]
    else:
        proc = subprocess.Popen(
            [str(repo_root / "run_worker.sh")],
            cwd=str(repo_root),
            env=worker_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            preexec_fn=os.setsid,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
        proc._tachyon_log_fp = None  # type: ignore[attr-defined]
        worker_capture.start(proc)
    proc._tachyon_worker_capture = worker_capture  # type: ignore[attr-defined]
    proc._tachyon_shm_name = resolved_shm_name  # type: ignore[attr-defined]
    time.sleep(1.0)
    return proc


def close_worker_capture(proc: subprocess.Popen) -> None:
    worker_capture = getattr(proc, "_tachyon_worker_capture", None)
    if worker_capture is not None:
        try:
            worker_capture.stop()
        except Exception:
            pass


def close_worker_log(proc: subprocess.Popen) -> None:
    close_worker_capture(proc)
    log_fp = getattr(proc, "_tachyon_log_fp", None)
    if log_fp is not None:
        try:
            log_fp.close()
        except Exception:
            pass


def stop_worker(proc: subprocess.Popen) -> None:
    try:
        pgid = os.getpgid(proc.pid)
        os.killpg(pgid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    except OSError:
        pass

    try:
        proc.wait(timeout=2.0)
    except subprocess.TimeoutExpired:
        pass

    close_worker_log(proc)


@dataclass
class ProcessRusage:
    user_cpu_seconds: float
    system_cpu_seconds: float
    maxrss_kib: int
    voluntary_ctx_switches: int
    involuntary_ctx_switches: int


def _maxrss_kib(raw_maxrss: int) -> int:
    if sys.platform == "darwin":
        return int((raw_maxrss + 1023) // 1024)
    return int(raw_maxrss)


def process_rusage_from_struct(rusage: resource.struct_rusage) -> ProcessRusage:
    return ProcessRusage(
        user_cpu_seconds=float(rusage.ru_utime),
        system_cpu_seconds=float(rusage.ru_stime),
        maxrss_kib=_maxrss_kib(int(rusage.ru_maxrss)),
        voluntary_ctx_switches=int(rusage.ru_nvcsw),
        involuntary_ctx_switches=int(rusage.ru_nivcsw),
    )


def process_rusage_fields(prefix: str, rusage: Optional[ProcessRusage]) -> Dict[str, Optional[Any]]:
    if rusage is None:
        return {
            f"{prefix}_user_cpu_seconds": None,
            f"{prefix}_system_cpu_seconds": None,
            f"{prefix}_maxrss_kib": None,
            f"{prefix}_voluntary_ctx_switches": None,
            f"{prefix}_involuntary_ctx_switches": None,
        }
    return {
        f"{prefix}_user_cpu_seconds": rusage.user_cpu_seconds,
        f"{prefix}_system_cpu_seconds": rusage.system_cpu_seconds,
        f"{prefix}_maxrss_kib": rusage.maxrss_kib,
        f"{prefix}_voluntary_ctx_switches": rusage.voluntary_ctx_switches,
        f"{prefix}_involuntary_ctx_switches": rusage.involuntary_ctx_switches,
    }


def apply_process_rusage(
    row: ResultRow,
    app_rusage: Optional[ProcessRusage],
    worker_rusage: Optional[ProcessRusage],
) -> ResultRow:
    for key, value in process_rusage_fields("app", app_rusage).items():
        setattr(row, key, value)
    for key, value in process_rusage_fields("worker", worker_rusage).items():
        setattr(row, key, value)
    return row


def apply_derived_syscall_density(row: ResultRow) -> ResultRow:
    if row.strace_total_calls is None or row.op_count is None or row.op_count <= 0:
        row.strace_total_calls_per_million_ops = None
        return row
    row.strace_total_calls_per_million_ops = float(row.strace_total_calls) * 1_000_000.0 / float(row.op_count)
    return row


def finalize_network_evidence_row(row: ResultRow) -> ResultRow:
    upload_request_fields = tuple(getattr(row, field) for field in WORKER_NETWORK_UPLOAD_REQUEST_FIELDS)
    download_request_calls = row.range_get_requests
    if any(value is not None for value in (*upload_request_fields, download_request_calls)):
        row.worker_network_upload_request_calls = sum(int(value or 0) for value in upload_request_fields)
        row.worker_network_download_request_calls = int(download_request_calls or 0)
        row.worker_network_request_calls = (
            row.worker_network_upload_request_calls + row.worker_network_download_request_calls
        )
    row.worker_network_upload_bytes = row.upload_bytes
    row.worker_network_download_bytes = row.range_get_bytes
    return row


def wait_process_with_rusage(proc: subprocess.Popen) -> Tuple[int, Optional[ProcessRusage]]:
    if hasattr(os, "wait4"):
        while True:
            try:
                _, status, rusage = os.wait4(proc.pid, 0)
                returncode = os.waitstatus_to_exitcode(status)
                proc.returncode = returncode
                return returncode, process_rusage_from_struct(rusage)
            except InterruptedError:
                continue
            except ChildProcessError:
                break
    return proc.wait(), None


def run_cmd_with_rusage(
    cmd: Sequence[str],
    cwd: pathlib.Path,
    stdout_log: pathlib.Path,
    stderr_log: pathlib.Path,
    env: Optional[Dict[str, str]] = None,
) -> Tuple[subprocess.CompletedProcess, Optional[ProcessRusage]]:
    stdout_log.parent.mkdir(parents=True, exist_ok=True)
    stderr_log.parent.mkdir(parents=True, exist_ok=True)
    with stdout_log.open("w") as stdout_fp, stderr_log.open("w") as stderr_fp:
        proc = subprocess.Popen(
            list(cmd),
            cwd=str(cwd),
            env=env,
            stdout=stdout_fp,
            stderr=stderr_fp,
            text=True,
        )
        returncode, rusage = wait_process_with_rusage(proc)
    return (
        subprocess.CompletedProcess(
            args=list(cmd),
            returncode=returncode,
            stdout=stdout_log.read_text(encoding="utf-8", errors="replace"),
            stderr=stderr_log.read_text(encoding="utf-8", errors="replace"),
        ),
        rusage,
    )


def stop_worker_with_rusage(proc: subprocess.Popen) -> Optional[ProcessRusage]:
    try:
        pgid = os.getpgid(proc.pid)
        os.killpg(pgid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    except OSError:
        pass

    try:
        _, rusage = wait_process_with_rusage(proc)
        return rusage
    finally:
        close_worker_log(proc)


def parse_result_line(stdout: str) -> Optional[Dict[str, str]]:
    for line in stdout.splitlines():
        line = line.strip()
        if not line.startswith("RESULT "):
            continue
        parts = line.split()
        parsed: Dict[str, str] = {}
        for token in parts[1:]:
            if "=" not in token:
                continue
            key, value = token.split("=", 1)
            parsed[key] = value
        if parsed:
            return parsed
    return None


def parse_optional_int(parsed: Dict[str, str], key: str) -> Optional[int]:
    value = parsed.get(key)
    if value in (None, ""):
        return None
    return int(value)


def optional_int(value: Any) -> Optional[int]:
    if value in (None, ""):
        return None
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if value.is_integer() else None
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return None


def parse_optional_float(parsed: Dict[str, str], key: str) -> Optional[float]:
    value = parsed.get(key)
    if value in (None, ""):
        return None
    return float(value)


def parse_optional_str(parsed: Dict[str, str], key: str) -> Optional[str]:
    value = parsed.get(key)
    if value in (None, ""):
        return None
    return value


def resolve_trace_replay_inputs(
    repo_root: pathlib.Path,
    args: argparse.Namespace,
    workload: str,
) -> Tuple[Optional[pathlib.Path], Optional[pathlib.Path]]:
    if workload != W3_CFITSIO_TRACE_WORKLOAD:
        return None, None
    trace_path_arg = getattr(args, "trace_path", None)
    golden_path_arg = getattr(args, "golden_path", None)
    trace_path = resolve_path(repo_root, trace_path_arg) if trace_path_arg else (repo_root / DEFAULT_W3_TRACE_PATH).resolve()
    golden_path = (
        resolve_path(repo_root, golden_path_arg)
        if golden_path_arg
        else (repo_root / DEFAULT_W3_GOLDEN_PATH).resolve()
    )
    return trace_path, golden_path


def default_trace_replay_values() -> Dict[str, Any]:
    return {field: None for field in TRACE_REPLAY_RESULT_FIELDS}


def configured_trace_replay_values(
    workload: str,
    trace_path: Optional[pathlib.Path],
    golden_path: Optional[pathlib.Path],
    *,
    trace_replay_status: Optional[str] = None,
) -> Dict[str, Any]:
    values = default_trace_replay_values()
    if workload != W3_CFITSIO_TRACE_WORKLOAD:
        return values
    values["trace_path"] = None if trace_path is None else str(trace_path)
    values["golden_path"] = None if golden_path is None else str(golden_path)
    if trace_replay_status is not None:
        values["trace_replay_status"] = trace_replay_status
    return values


def trace_replay_result_values(parsed: Optional[Dict[str, str]], workload: str) -> Dict[str, Any]:
    values = default_trace_replay_values()
    if parsed is None:
        return values

    trace_status = parse_optional_str(parsed, "trace_replay_status")
    if workload != W3_CFITSIO_TRACE_WORKLOAD and trace_status in (None, "disabled"):
        return values

    for field in TRACE_REPLAY_STRING_FIELDS:
        values[field] = parse_optional_str(parsed, field)
    for field in TRACE_REPLAY_NUMERIC_FIELDS:
        values[field] = parse_optional_int(parsed, field)
    return values


def merged_trace_replay_values(
    workload: str,
    trace_path: Optional[pathlib.Path],
    golden_path: Optional[pathlib.Path],
    *,
    parsed: Optional[Dict[str, str]] = None,
    trace_replay_status: Optional[str] = None,
) -> Dict[str, Any]:
    values = configured_trace_replay_values(
        workload,
        trace_path,
        golden_path,
        trace_replay_status=trace_replay_status,
    )
    for key, value in trace_replay_result_values(parsed, workload).items():
        if value is not None:
            values[key] = value
    return values


def finalize_trace_replay_row(row: ResultRow) -> ResultRow:
    if row.workload != W3_CFITSIO_TRACE_WORKLOAD or row.status != "ok":
        return row
    if row.trace_replay_status == "ok" and row.trace_consistency_ok == 1 and row.golden_verify_ok == 1:
        return row
    detail = row.trace_replay_status or "trace_replay_contract_failed"
    row.status = "failed"
    row.error = f"trace_replay_failed: {detail}"
    return row


def worker_log_result_values(worker_log_summary: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    values: Dict[str, Any] = {field: None for field in WORKER_LOG_RESULT_FIELDS}
    if worker_log_summary is None:
        return values
    for field in WORKER_LOG_RESULT_FIELDS:
        values[field] = worker_log_summary.get(field)
    return values


def parse_log_key_values(line: str) -> Dict[str, str]:
    parsed: Dict[str, str] = {}
    for token in line.split():
        if "=" not in token:
            continue
        key, value = token.split("=", 1)
        parsed[key] = value.rstrip(",")
    return parsed


def mib_to_bytes(value: str) -> int:
    return int(round(float(value) * MIB_BYTES))


def parse_worker_log_summary(path: pathlib.Path) -> Dict[str, Any]:
    summary: Dict[str, Any] = {
        "status": "missing",
        "path": str(path),
    }
    for field in WORKER_LOG_RESULT_FIELDS:
        summary[field] = None

    if not path.exists():
        return summary

    lines = [line.rstrip("\n") for line in path.read_text(errors="replace").splitlines() if line.strip()]
    if not lines:
        summary["status"] = "unparsed"
        return summary

    bench_q3_lines = [line for line in lines if "bench_q3_v1" in line]
    if bench_q3_lines:
        reasons: List[str] = []
        summary["object_putobject_calls"] = 0
        summary["object_multipart_create_calls"] = 0
        summary["object_upload_part_calls"] = 0
        summary["object_complete_multipart_calls"] = 0
        summary["object_abort_multipart_calls"] = 0
        summary["logical_dirty_bytes"] = 0
        summary["upload_bytes"] = 0
        summary["write_amplification"] = None
        summary["worker_retry_events"] = 0
        summary["worker_retry_max"] = 0
        summary["pool_total_pages"] = 0
        summary["pool_used_pages"] = 0
        summary["pool_free_pages"] = 0
        summary["file_pending_remote_commit_pages"] = 0
        summary["file_pinned_pages"] = 0
        summary["mpu_queue_pending"] = 0
        summary["mpu_queue_inflight"] = 0
        summary["mpu_queue_pending_peak"] = 0
        summary["mpu_queue_inflight_peak"] = 0
        summary["backpressure_gate_state"] = None
        summary["backpressure_high_pages"] = 0
        summary["backpressure_low_pages"] = 0
        summary["backpressure_notify_open_total"] = 0
        summary["mpu_queue_depth_samples"] = 0
        summary["mpu_queue_depth_sum"] = 0
        summary["mpu_queue_depth_nonzero_samples"] = 0
        summary["mpu_queue_depth_ge_2_samples"] = 0
        summary["mpu_queue_depth_ge_4_samples"] = 0
        summary["mpu_queue_depth_peak"] = 0
        summary["backpressure_enter_throttled_total"] = 0
        summary["backpressure_exit_throttled_total"] = 0
        summary["backpressure_wait_wakeup_total"] = 0
        summary["backpressure_wait_timeout_total"] = 0
        summary["event_write_total"] = 0
        summary["event_read_miss_total"] = 0
        summary["range_get_requests"] = 0
        summary["range_get_bytes"] = 0
        summary["range_get_avg_bytes"] = 0.0
        summary["event_fsync_total"] = 0
        summary["event_close_total"] = 0

        for line in bench_q3_lines:
            kv = parse_log_key_values(line)
            reason = kv.get("reason_tag")
            if reason and reason not in reasons:
                reasons.append(reason)
            summary["object_putobject_calls"] += int(kv.get("put_object_requests", "0"))
            summary["object_multipart_create_calls"] += int(kv.get("create_multipart_upload_requests", "0"))
            summary["object_upload_part_calls"] += int(kv.get("upload_part_requests", "0"))
            summary["object_complete_multipart_calls"] += int(kv.get("complete_multipart_upload_requests", "0"))
            summary["object_abort_multipart_calls"] += int(kv.get("abort_multipart_upload_requests", "0"))
            summary["logical_dirty_bytes"] += int(kv.get("logical_dirty_bytes", "0"))
            summary["upload_bytes"] += int(kv.get("upload_bytes", "0"))
            summary["worker_retry_events"] += int(kv.get("retries_triggered", "0"))
            summary["worker_retry_max"] = max(int(summary["worker_retry_max"] or 0), int(kv.get("retry_max", "0")))
            for field in (
                "pool_total_pages",
                "pool_used_pages",
                "pool_free_pages",
                "mpu_queue_pending",
                "mpu_queue_inflight",
                "backpressure_high_pages",
                "backpressure_low_pages",
            ):
                raw = kv.get(field)
                if raw not in (None, ""):
                    summary[field] = int(raw)
            for field in (
                "file_pending_remote_commit_pages",
                "file_pinned_pages",
                "mpu_queue_pending_peak",
                "mpu_queue_inflight_peak",
                "backpressure_notify_open_total",
                "mpu_queue_depth_samples",
                "mpu_queue_depth_sum",
                "mpu_queue_depth_nonzero_samples",
                "mpu_queue_depth_ge_2_samples",
                "mpu_queue_depth_ge_4_samples",
                "mpu_queue_depth_peak",
                "backpressure_enter_throttled_total",
                "backpressure_exit_throttled_total",
                "backpressure_wait_wakeup_total",
                "backpressure_wait_timeout_total",
                "event_write_total",
                "event_read_miss_total",
                "range_get_requests",
                "range_get_bytes",
                "event_fsync_total",
                "event_close_total",
            ):
                raw = kv.get(field)
                if raw not in (None, ""):
                    summary[field] = max(int(summary[field] or 0), int(raw))
            gate_state = kv.get("backpressure_gate_state")
            if gate_state:
                summary["backpressure_gate_state"] = gate_state

        logical_dirty_bytes_total = int(summary["logical_dirty_bytes"] or 0)
        upload_bytes_total = int(summary["upload_bytes"] or 0)
        range_get_requests_total = int(summary["range_get_requests"] or 0)
        range_get_bytes_total = int(summary["range_get_bytes"] or 0)
        summary["write_amplification"] = 0.0 if logical_dirty_bytes_total <= 0 else upload_bytes_total / logical_dirty_bytes_total
        summary["range_get_avg_bytes"] = (
            0.0 if range_get_requests_total <= 0 else range_get_bytes_total / range_get_requests_total
        )
        summary["background_trigger_reason"] = ",".join(reasons) if reasons else None
        summary["status"] = "ok"
        return summary

    background_reasons: List[str] = []
    object_putobject_calls = 0
    object_multipart_create_calls = 0
    object_upload_part_calls = 0
    object_complete_multipart_calls = 0
    object_abort_multipart_calls = 0
    logical_dirty_bytes_total = 0
    upload_bytes_total = 0
    logical_dirty_bytes_seen = False
    upload_bytes_seen = False
    worker_retry_events = 0
    worker_retry_max: Optional[int] = None
    pending_putobject_bytes: Dict[str, List[int]] = {}
    pending_complete_successes = 0
    observed = False

    for line in lines:
        sync_match = WORKER_LOG_SYNCING_RE.match(line)
        if sync_match:
            observed = True
            reason = sync_match.group("reason")
            if reason not in background_reasons:
                background_reasons.append(reason)
            pending_putobject_bytes.setdefault(reason, []).append(int(sync_match.group("bytes")))
            continue

        putobject_success = WORKER_LOG_PUTOBJECT_SUCCESS_RE.match(line)
        if putobject_success:
            observed = True
            reason = putobject_success.group("reason")
            if reason not in background_reasons:
                background_reasons.append(reason)
            object_putobject_calls += 1
            pending_sizes = pending_putobject_bytes.get(reason)
            if pending_sizes:
                object_bytes = pending_sizes.pop(0)
                logical_dirty_bytes_total += object_bytes
                upload_bytes_total += object_bytes
                logical_dirty_bytes_seen = True
                upload_bytes_seen = True
            continue

        putobject_failure = WORKER_LOG_PUTOBJECT_FAILURE_RE.match(line)
        if putobject_failure:
            observed = True
            reason = putobject_failure.group("reason")
            if reason not in background_reasons:
                background_reasons.append(reason)
            object_putobject_calls += 1
            continue

        putobject_blocked = WORKER_LOG_PUTOBJECT_BLOCKED_RE.match(line)
        if putobject_blocked:
            observed = True
            reason = putobject_blocked.group("reason")
            if reason not in background_reasons:
                background_reasons.append(reason)
            object_putobject_calls += 1
            continue

        mpu_stats = WORKER_LOG_MPU_STATS_RE.match(line)
        if mpu_stats:
            observed = True
            reason = mpu_stats.group("reason")
            if reason not in background_reasons:
                background_reasons.append(reason)
            object_multipart_create_calls += 1
            object_upload_part_calls += int(mpu_stats.group("successful_upload_parts"))
            logical_dirty_bytes_total += mib_to_bytes(mpu_stats.group("logical_mib"))
            upload_bytes_total += mib_to_bytes(mpu_stats.group("physical_mib"))
            logical_dirty_bytes_seen = True
            upload_bytes_seen = True
            pending_complete_successes += 1
            continue

        mpu_success = WORKER_LOG_MPU_SUCCESS_RE.match(line)
        if mpu_success:
            observed = True
            reason = mpu_success.group("reason")
            if reason not in background_reasons:
                background_reasons.append(reason)
            if pending_complete_successes > 0:
                pending_complete_successes -= 1
            else:
                object_multipart_create_calls += 1
                object_upload_part_calls += int(mpu_success.group("parts"))
            object_complete_multipart_calls += 1
            continue

        create_error = WORKER_LOG_CREATE_MPU_ERROR_RE.match(line)
        if create_error:
            observed = True
            reason = create_error.group("reason")
            if reason not in background_reasons:
                background_reasons.append(reason)
            object_multipart_create_calls += 1
            continue

        upload_part_error = WORKER_LOG_UPLOAD_PART_ERROR_RE.match(line)
        if upload_part_error:
            observed = True
            reason = upload_part_error.group("reason")
            if reason not in background_reasons:
                background_reasons.append(reason)
            object_upload_part_calls += 1
            continue

        complete_error = WORKER_LOG_COMPLETE_MPU_ERROR_RE.match(line)
        if complete_error:
            observed = True
            reason = complete_error.group("reason")
            if reason not in background_reasons:
                background_reasons.append(reason)
            object_multipart_create_calls += 1
            object_complete_multipart_calls += 1
            continue

        abort_error = WORKER_LOG_ABORT_MPU_ERROR_RE.match(line)
        if abort_error:
            observed = True
            reason = abort_error.group("reason")
            if reason not in background_reasons:
                background_reasons.append(reason)
            object_abort_multipart_calls += 1
            continue

        if "obs_v1" not in line or "component=worker" not in line:
            continue

        kv = parse_log_key_values(line)
        if kv.get("component") != "worker":
            continue

        retry_idx_value = kv.get("retry_idx")
        retry_max_value = kv.get("retry_max")
        if retry_idx_value in (None, "") or retry_max_value in (None, ""):
            continue
        try:
            retry_idx = int(retry_idx_value)
            retry_max_candidate = int(retry_max_value)
        except ValueError:
            continue

        observed = True
        if retry_idx > 0:
            worker_retry_events += 1
        if worker_retry_max is None or retry_max_candidate > worker_retry_max:
            worker_retry_max = retry_max_candidate

    object_complete_multipart_calls += pending_complete_successes
    summary["status"] = "ok" if observed else "unparsed"
    if not observed:
        return summary

    summary["background_trigger_reason"] = ",".join(background_reasons) if background_reasons else None
    summary["object_putobject_calls"] = object_putobject_calls
    summary["object_multipart_create_calls"] = object_multipart_create_calls
    summary["object_upload_part_calls"] = object_upload_part_calls
    summary["object_complete_multipart_calls"] = object_complete_multipart_calls
    summary["object_abort_multipart_calls"] = object_abort_multipart_calls
    if logical_dirty_bytes_seen:
        summary["logical_dirty_bytes"] = logical_dirty_bytes_total
    if upload_bytes_seen:
        summary["upload_bytes"] = upload_bytes_total
    if logical_dirty_bytes_total > 0 and upload_bytes_seen:
        summary["write_amplification"] = upload_bytes_total / logical_dirty_bytes_total
    summary["worker_retry_events"] = worker_retry_events
    summary["worker_retry_max"] = worker_retry_max
    return summary

def strace_result_values(strace_summary: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    values: Dict[str, Any] = {
        "strace_capture_status": None,
        "strace_total_calls": None,
        "strace_total_errors": None,
        "app_network_tx_bytes": None,
        "app_network_rx_bytes": None,
    }
    for field in STRACE_CATEGORY_FIELDS:
        values[field] = None
    if strace_summary is None:
        return values

    values["strace_capture_status"] = strace_summary.get("status")
    values["strace_total_calls"] = strace_summary.get("total_calls")
    values["strace_total_errors"] = strace_summary.get("total_errors")
    values["app_network_tx_bytes"] = strace_summary.get("app_network_tx_bytes")
    values["app_network_rx_bytes"] = strace_summary.get("app_network_rx_bytes")
    for field in STRACE_CATEGORY_FIELDS:
        values[field] = strace_summary.get(field)
    return values


def parse_strace_summary(path: pathlib.Path) -> Dict[str, Any]:
    summary: Dict[str, Any] = {
        "status": "missing",
        "path": str(path),
        "total_calls": None,
        "total_errors": None,
    }
    for field in STRACE_CATEGORY_FIELDS:
        summary[field] = None

    if not path.exists():
        return summary

    lines = [line.rstrip("\n") for line in path.read_text(errors="replace").splitlines() if line.strip()]
    total_calls: Optional[int] = None
    total_errors: Optional[int] = None
    syscall_counts: Dict[str, int] = {}
    syscall_errors: Dict[str, int] = {}
    for line in lines:
        parts = line.split()
        if not parts:
            continue

        if parts[-1] == "total":
            numeric_fields = parts[:-1]
            if len(numeric_fields) >= 4:
                try:
                    total_calls = int(numeric_fields[3])
                except ValueError:
                    total_calls = None
            if len(numeric_fields) >= 5:
                try:
                    total_errors = int(numeric_fields[4])
                except ValueError:
                    total_errors = None
            continue

        numeric_fields = parts[:-1]
        if len(numeric_fields) < 4:
            continue

        syscall_name = parts[-1]
        try:
            call_count = int(numeric_fields[3])
        except ValueError:
            continue

        error_count = 0
        if len(numeric_fields) >= 5:
            try:
                error_count = int(numeric_fields[4])
            except ValueError:
                error_count = 0

        syscall_counts[syscall_name] = syscall_counts.get(syscall_name, 0) + call_count
        syscall_errors[syscall_name] = syscall_errors.get(syscall_name, 0) + error_count

    if total_calls is None and syscall_counts:
        total_calls = sum(syscall_counts.values())
    if total_errors is None and syscall_errors:
        total_errors = sum(syscall_errors.values())

    summary["status"] = "ok" if total_calls is not None else "unparsed"
    summary["total_calls"] = total_calls
    summary["total_errors"] = total_errors
    if syscall_counts:
        for field, syscall_names in STRACE_CATEGORY_SYSCALLS.items():
            summary[field] = sum(syscall_counts.get(syscall_name, 0) for syscall_name in syscall_names)
    elif total_calls is not None:
        for field in STRACE_CATEGORY_FIELDS:
            summary[field] = 0
    return summary


def parse_strace_detail_summary(path: pathlib.Path) -> Dict[str, Any]:
    summary: Dict[str, Any] = {
        "status": "missing",
        "path": str(path),
        "total_calls": None,
        "total_errors": None,
        "app_network_tx_bytes": None,
        "app_network_rx_bytes": None,
    }
    for field in STRACE_CATEGORY_FIELDS:
        summary[field] = None

    if not path.exists():
        return summary

    lines = [line.rstrip("\n") for line in path.read_text(errors="replace").splitlines() if line.strip()]
    if not lines:
        summary["status"] = "ok"
        summary["total_calls"] = 0
        summary["total_errors"] = 0
        summary["app_network_tx_bytes"] = 0
        summary["app_network_rx_bytes"] = 0
        for field in STRACE_CATEGORY_FIELDS:
            summary[field] = 0
        return summary

    syscall_counts: Dict[str, int] = {}
    total_errors = 0
    parsed_calls = 0
    tx_bytes = 0
    rx_bytes = 0
    for line in lines:
        match = STRACE_DETAIL_LINE_RE.match(line)
        if match is None:
            continue
        syscall_name = match.group("syscall")
        parsed_calls += 1
        syscall_counts[syscall_name] = syscall_counts.get(syscall_name, 0) + 1
        if STRACE_DETAIL_ERROR_RE.search(line):
            total_errors += 1
        value_match = STRACE_DETAIL_RETURN_VALUE_RE.search(line)
        if value_match is None:
            continue
        try:
            returned_value = int(value_match.group("value"))
        except ValueError:
            continue
        if returned_value <= 0:
            continue
        if syscall_name in STRACE_DETAIL_TX_SYSCALLS:
            tx_bytes += returned_value
        elif syscall_name in STRACE_DETAIL_RX_SYSCALLS:
            rx_bytes += returned_value

    summary["status"] = "ok" if parsed_calls > 0 else "unparsed"
    if parsed_calls <= 0:
        return summary

    summary["total_calls"] = parsed_calls
    summary["total_errors"] = total_errors
    summary["app_network_tx_bytes"] = tx_bytes
    summary["app_network_rx_bytes"] = rx_bytes
    for field, syscall_names in STRACE_CATEGORY_SYSCALLS.items():
        summary[field] = sum(syscall_counts.get(syscall_name, 0) for syscall_name in syscall_names)
    return summary


def null_result_metric_fields() -> Dict[str, Any]:
    return {
        "elapsed_seconds": None,
        "transfer_bytes": None,
        "throughput_mib_per_s": None,
        "checksum": None,
        "write_ops": None,
        "read_ops": None,
        "op_count": None,
        "fsync_count": None,
        "write_seconds": None,
        "read_seconds": None,
        "barrier_seconds": None,
        "close_seconds": None,
        "write_p50_us": None,
        "write_p95_us": None,
        "write_p99_us": None,
        "read_p50_us": None,
        "read_p95_us": None,
        "read_p99_us": None,
        "fsync_p50_us": None,
        "fsync_p95_us": None,
        "fsync_p99_us": None,
    }


def default_barrier_object_metrics() -> Dict[str, Optional[Any]]:
    return {field: None for field in BARRIER_OBJECT_RESULT_FIELDS}


def apply_barrier_object_metrics(row: ResultRow, metrics: Dict[str, Optional[Any]]) -> ResultRow:
    for field in BARRIER_OBJECT_RESULT_FIELDS:
        setattr(row, field, metrics.get(field))
    return row


def verify_tachyon_object_barrier(repo_root: pathlib.Path, target_path: str) -> Dict[str, Optional[Any]]:
    metrics = default_barrier_object_metrics()
    if not target_path.startswith("/"):
        metrics["object_verify_mode"] = "unsupported"
        metrics["object_verify_error"] = f"invalid_target_path:{target_path}"
        return metrics

    env = os.environ.copy()
    probe_path = DEFAULT_LOCAL_DISK_ROOT / f"tachyon_object_probe_{os.getpid()}_{time.time_ns()}.bin"
    env["TACHYON_VERIFY_OBJECT_KEY"] = target_path.lstrip("/")
    env["TACHYON_VERIFY_TMP"] = str(probe_path)
    env["TACHYON_VERIFY_RANGE_LAST"] = "4095"
    script = r'''source tachyon.env >/dev/null 2>&1 || exit 91
endpoint="${S3_ENDPOINT:-http://127.0.0.1:4566}"
bucket="${S3_BUCKET:-tachyon-data}"
object_key="${TACHYON_VERIFY_OBJECT_KEY}"
probe_tmp="${TACHYON_VERIFY_TMP}"
range_last="${TACHYON_VERIFY_RANGE_LAST}"
if [[ "${endpoint}" != http://* && "${endpoint}" != https://* ]]; then
  endpoint="http://${endpoint}"
fi
if command -v aws >/dev/null 2>&1; then
  content_length="$(AWS_ACCESS_KEY_ID="${S3_ACCESS_KEY}" AWS_SECRET_ACCESS_KEY="${S3_SECRET_KEY}" AWS_DEFAULT_REGION="${S3_REGION:-us-east-1}" aws --endpoint-url "${endpoint}" s3api head-object --bucket "${bucket}" --key "${object_key}" --query ContentLength --output text 2>/dev/null || true)"
  if [[ "${content_length}" =~ ^[0-9]+$ ]]; then
    echo "object_head_ok=1"
    echo "object_content_length=${content_length}"
  else
    echo "object_head_ok=0"
    echo "object_verify_mode=aws"
    exit 11
  fi
  if AWS_ACCESS_KEY_ID="${S3_ACCESS_KEY}" AWS_SECRET_ACCESS_KEY="${S3_SECRET_KEY}" AWS_DEFAULT_REGION="${S3_REGION:-us-east-1}" aws --endpoint-url "${endpoint}" s3api get-object --bucket "${bucket}" --key "${object_key}" --range "bytes=0-${range_last}" "${probe_tmp}" >/dev/null 2>&1; then
    echo "object_range_get_ok=1"
  else
    echo "object_range_get_ok=0"
    echo "object_verify_mode=aws"
    exit 12
  fi
  echo "object_verify_mode=aws"
  exit 0
fi
if command -v curl >/dev/null 2>&1; then
  headers="$(curl -fsS -I "${endpoint}/${bucket}/${object_key}" 2>/dev/null | tr -d '\r' || true)"
  content_length="$(printf '%s\n' "${headers}" | awk -F': *' 'tolower($1)=="content-length" {print $2}' | tail -n1)"
  if [[ "${content_length}" =~ ^[0-9]+$ ]]; then
    echo "object_head_ok=1"
    echo "object_content_length=${content_length}"
  else
    echo "object_head_ok=0"
    echo "object_verify_mode=curl"
    exit 21
  fi
  if curl -fsS -H "Range: bytes=0-${range_last}" "${endpoint}/${bucket}/${object_key}" -o "${probe_tmp}" >/dev/null 2>&1; then
    echo "object_range_get_ok=1"
  else
    echo "object_range_get_ok=0"
    echo "object_verify_mode=curl"
    exit 22
  fi
  echo "object_verify_mode=curl"
  exit 0
fi
echo "object_verify_mode=unavailable"
exit 31
'''
    proc = subprocess.run(["bash", "-lc", script], cwd=str(repo_root), env=env, capture_output=True, text=True)
    try:
        for line in proc.stdout.splitlines():
            if "=" not in line:
                continue
            key, value = line.split("=", 1)
            if key not in metrics:
                continue
            if key in ("object_head_ok", "object_range_get_ok", "object_content_length"):
                metrics[key] = optional_int(value)
            else:
                metrics[key] = value or None
        if proc.returncode == 31:
            metrics["object_verify_error"] = "awscli_or_curl_missing"
            return metrics
        if proc.returncode != 0:
            detail = proc.stderr.strip() or proc.stdout.strip() or f"rc={proc.returncode}"
            metrics["object_verify_error"] = detail[-400:]
            return metrics
        return metrics
    finally:
        try:
            probe_path.unlink()
        except FileNotFoundError:
            pass
        except OSError:
            pass


def finalize_barrier_semantics(row: ResultRow) -> ResultRow:
    if row.backend != "tachyon":
        return row
    required = (row.object_head_ok, row.object_range_get_ok)
    if any(value is None for value in required):
        row.barrier_semantics_ok = None
        return row
    row.barrier_semantics_ok = int(row.object_head_ok == 1 and row.object_range_get_ok == 1)
    return row


def effective_fsync_interval_ops(args: argparse.Namespace) -> int:
    if args.fsync_interval_ops > 0 and args.fsync_interval_bytes > 0:
        raise ValueError("--fsync-interval-ops and --fsync-interval-bytes are mutually exclusive")
    if args.fsync_interval_bytes <= 0:
        return args.fsync_interval_ops
    return max(1, (args.fsync_interval_bytes + BENCH_BLOCK_SIZE_BYTES - 1) // BENCH_BLOCK_SIZE_BYTES)


def workload_path(backend: str, workload: str) -> str:
    if backend == "native_posix":
        return str(DEFAULT_LOCAL_DISK_ROOT / f"tachyon_thesis_native_{workload}.dat")
    if backend == "ramfs_direct":
        return f"/dev/shm/tachyon_thesis_ramfs_{workload}.dat"
    if backend == "shm_only":
        return f"/tachyon/tachyon_thesis_shm_only_{workload}.dat"
    if backend == "tachyon":
        return f"/tachyon/tachyon_thesis_{workload}.dat"
    raise ValueError(f"Unsupported backend: {backend}")


def remove_if_exists(path: str) -> None:
    try:
        os.remove(path)
    except FileNotFoundError:
        pass
    except OSError:
        pass


def parse_backends(raw: str) -> List[str]:
    selected: List[str] = []
    seen = set()
    for token in raw.split(","):
        backend = token.strip()
        if not backend:
            continue
        if backend not in SUPPORTED_BACKENDS:
            raise argparse.ArgumentTypeError(
                f"Unsupported backend '{backend}'. Expected one of: {', '.join(SUPPORTED_BACKENDS)}"
            )
        if backend not in seen:
            selected.append(backend)
            seen.add(backend)
    if not selected:
        raise argparse.ArgumentTypeError("At least one backend must be selected.")
    return selected


def parse_workloads(raw: str) -> List[str]:
    selected: List[str] = []
    seen = set()
    for token in raw.split(","):
        workload = token.strip()
        if not workload:
            continue
        if workload not in SUPPORTED_WORKLOADS:
            raise argparse.ArgumentTypeError(
                f"Unsupported workload '{workload}'. Expected one of: {', '.join(SUPPORTED_WORKLOADS)}"
            )
        if workload not in seen:
            selected.append(workload)
            seen.add(workload)
    if not selected:
        raise argparse.ArgumentTypeError("At least one workload must be selected.")
    return selected


def parse_optional_workloads_for_strace(raw: str) -> List[str]:
    raw = raw.strip()
    if not raw:
        return []
    return parse_workloads(raw)


def planned_cases(
    backends: Sequence[str],
    workloads: Sequence[str],
) -> List[Dict[str, str]]:
    return [
        {
            "backend": backend,
            "workload": workload,
        }
        for workload in workloads
        for backend in backends
    ]


def resolve_capture_strace_workloads(args: argparse.Namespace, workloads: Sequence[str]) -> Tuple[str, ...]:
    selected_workloads = tuple(workloads)
    requested_workloads = tuple(args.capture_strace_workloads)
    if requested_workloads:
        selected_set = set(selected_workloads)
        invalid_workloads = [workload for workload in requested_workloads if workload not in selected_set]
        if invalid_workloads:
            raise ValueError(
                "--strace-workloads/--capture-strace-workloads must be a subset of --workloads; "
                f"got {', '.join(invalid_workloads)} outside {', '.join(selected_workloads)}"
            )
        return tuple(workload for workload in selected_workloads if workload in requested_workloads)
    if args.capture_strace_summary or args.capture_strace_detail:
        return selected_workloads
    return ()


def should_capture_strace_for_workload(workload: str, capture_strace_workloads: Sequence[str]) -> bool:
    return workload in capture_strace_workloads


def backend_env(
    backend: str,
    run_id: Optional[str] = None,
    case_id: Optional[str] = None,
    shm_name: Optional[str] = None,
    unique_suffix: Optional[str] = None,
    build_dir: Optional[pathlib.Path] = None,
    base_env: Optional[Dict[str, str]] = None,
) -> Optional[Dict[str, str]]:
    env: Optional[Dict[str, str]] = None
    if backend == "shm_only":
        env = dict(os.environ if base_env is None else base_env)
        env["TACHYON_PERSISTENCE_MODE"] = "shm_only"

    resolved_shm_name = resolve_worker_shm_name(
        env=env if env is not None else base_env,
        shm_name=shm_name,
        run_id=run_id,
        case_id=case_id,
        unique_suffix=unique_suffix,
    )
    if backend in ("tachyon", "shm_only") and resolved_shm_name is not None:
        if env is None:
            env = dict(os.environ if base_env is None else base_env)
        env["TACHYON_SHM_NAME"] = resolved_shm_name
        env["TACHYON_MANIFEST_JOURNAL_PATH"] = env.get(
            "TACHYON_MANIFEST_JOURNAL_PATH",
            str(manifest_journal_path_for_shm_name(resolved_shm_name)),
        )
        env["TACHYON_LOCAL_WAL_PATH"] = env.get(
            "TACHYON_LOCAL_WAL_PATH",
            str(local_wal_path_for_shm_name(resolved_shm_name)),
        )
        if build_dir is not None:
            env["TACHYON_BUILD_DIR"] = str(build_dir)
    return env


def case_log_stem(
    backend: str,
    workload: str,
    sample: Optional[ProtocolSample] = None,
) -> str:
    stem = f"{backend}_{workload}"
    if sample is None:
        return stem
    return f"{stem}__{sample.label}"


def write_case_log(log_path: pathlib.Path, content: str) -> None:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.write_text(content)


def run_single(
    repo_root: pathlib.Path,
    bench_bin: pathlib.Path,
    output_dir: pathlib.Path,
    run_id: str,
    backend: str,
    workload: str,
    total_bytes: int,
    seed: int,
    fsync_interval_ops: int,
    skip_final_fsync: bool,
    capture_strace_summary: bool,
    capture_strace_detail: bool,
    cleanup_targets: bool,
    logs_dir: pathlib.Path,
    trace_path: Optional[pathlib.Path] = None,
    golden_path: Optional[pathlib.Path] = None,
    sample: Optional[ProtocolSample] = None,
) -> ResultRow:
    timestamp = utc_iso()
    path = workload_path(backend, workload)
    remove_if_exists(path)

    worker_proc: Optional[subprocess.Popen] = None
    log_stem = case_log_stem(
        backend,
        workload,
        sample,
    )
    worker_log = logs_dir / f"{log_stem}.worker.log"
    stdout_log = logs_dir / f"{log_stem}.stdout.log"
    stderr_log = logs_dir / f"{log_stem}.stderr.log"
    command_log = logs_dir / f"{log_stem}.command.txt"
    metrics_log = logs_dir / f"{log_stem}.metrics.json"
    strace_log = logs_dir / f"{log_stem}.strace_summary.log"
    strace_detail_log = logs_dir / f"{log_stem}.strace_detail.log"
    error = ""
    extra_env = backend_env(
        backend,
        run_id=run_id,
        case_id=log_stem,
        unique_suffix=str(os.getpid()),
        build_dir=bench_bin.parents[1],
    )
    worker_shm_name = None if extra_env is None else extra_env.get("TACHYON_SHM_NAME")
    sample_kind = "measured" if sample is None else sample.sample_kind
    telemetry_paths: Optional[RuntimeTelemetryPaths] = None
    worker_capture: Optional[WorkerTelemetryCapture] = None
    recover_sampler: Optional[RecoverStatsSampler] = None
    strace_summary: Optional[Dict[str, Any]] = None
    worker_log_summary: Optional[Dict[str, Any]] = None
    background_wait_result: Optional[Dict[str, Any]] = None
    parsed: Optional[Dict[str, str]] = None
    app_rusage: Optional[ProcessRusage] = None
    worker_rusage: Optional[ProcessRusage] = None
    row: Optional[ResultRow] = None
    trace_config_values = merged_trace_replay_values(workload, trace_path, golden_path)

    try:
        if backend in ("tachyon", "shm_only"):
            if should_capture_runtime_telemetry(backend, sample_kind):
                telemetry_paths = build_runtime_telemetry_paths(output_dir, log_stem)
                worker_capture = WorkerTelemetryCapture(worker_log, telemetry_paths.mechanism_timeseries_csv)
            cleanup_environment(repo_root, env=extra_env, shm_name=worker_shm_name)
            worker_proc = start_worker(
                repo_root,
                worker_log,
                env=extra_env,
                shm_name=worker_shm_name,
                worker_capture=worker_capture,
            )
            if worker_proc.poll() is not None:
                error = f"worker exited early with code {worker_proc.returncode}"
                return ResultRow(
                    timestamp_utc=timestamp,
                    backend=backend,
                    workload=workload,
                    total_bytes=total_bytes,
                    fsync_interval_ops=fsync_interval_ops,
                    **null_result_metric_fields(),
                    **trace_config_values,
                    status="failed",
                    error=error,
                )
            if telemetry_paths is not None and extra_env is not None:
                write_runtime_telemetry_metadata(
                    telemetry_paths.metadata_json,
                    {
                        "schema_version": 1,
                        "run_id": run_id,
                        "backend": backend,
                        "workload": workload,
                        "sample_kind": sample_kind,
                        "sample_label": None if sample is None else sample.label,
                        "case_log_stem": log_stem,
                        "tracked_paths": [path],
                        "worker_log": str(worker_log),
                        "pool_timeseries_csv": str(telemetry_paths.pool_timeseries_csv),
                        "mechanism_timeseries_csv": str(telemetry_paths.mechanism_timeseries_csv),
                    },
                )
                recover_sampler = RecoverStatsSampler(
                    repo_root,
                    telemetry_paths.pool_timeseries_csv,
                    env=extra_env,
                    tracked_paths=[path],
                )
                recover_sampler.start()

            cmd = [
                str(repo_root / "run_shim.sh"),
                str(bench_bin),
                path,
                workload,
                str(total_bytes),
                str(seed),
            ]
        else:
            cmd = [
                str(bench_bin),
                path,
                workload,
                str(total_bytes),
                str(seed),
            ]

        if fsync_interval_ops > 0:
            cmd.extend(["--fsync-interval-ops", str(fsync_interval_ops)])
        if skip_final_fsync:
            cmd.append("--skip-final-fsync")
        if workload == W3_CFITSIO_TRACE_WORKLOAD:
            if trace_path is None or golden_path is None:
                raise RuntimeError("w3_cfitsio_trace requires resolved trace/golden inputs")
            cmd.extend(["--trace-path", str(trace_path), "--golden-path", str(golden_path)])
        if telemetry_paths is not None:
            cmd.extend(
                [
                    "--telemetry-events-path",
                    str(telemetry_paths.application_events_jsonl),
                    "--telemetry-window-ops",
                    "256",
                ]
            )

        actual_cmd = list(cmd)
        if capture_strace_summary or capture_strace_detail:
            if shutil.which("strace") is None:
                raise RuntimeError("strace not found in PATH while syscall capture is enabled")
        if capture_strace_summary:
            actual_cmd = [
                "strace",
                "-f",
                "-c",
                "-o",
                str(strace_log),
                "--",
                *actual_cmd,
            ]
        elif capture_strace_detail:
            actual_cmd = [
                "strace",
                "-f",
                "-ttt",
                "-T",
                "-e",
                f"trace={','.join(STRACE_DETAIL_TRACE_SYSCALLS)}",
                "-o",
                str(strace_detail_log),
                "--",
                *actual_cmd,
            ]

        write_case_log(command_log, shell_join(actual_cmd) + "\n")
        proc, app_rusage = run_cmd_with_rusage(
            actual_cmd,
            cwd=repo_root,
            stdout_log=stdout_log,
            stderr_log=stderr_log,
            env=extra_env,
        )
        if capture_strace_summary:
            strace_summary = parse_strace_summary(strace_log)
        elif capture_strace_detail:
            strace_summary = parse_strace_detail_summary(strace_detail_log)

        parsed = parse_result_line(proc.stdout)
        if proc.returncode != 0:
            error = f"exit_code={proc.returncode}; stdout={proc.stdout[-400:]}; stderr={proc.stderr[-400:]}"
            row = ResultRow(
                timestamp_utc=timestamp,
                backend=backend,
                workload=workload,
                total_bytes=total_bytes,
                fsync_interval_ops=fsync_interval_ops,
                **null_result_metric_fields(),
                fsync_interval_bytes=(fsync_interval_ops * BENCH_BLOCK_SIZE_BYTES if fsync_interval_ops > 0 else None),
                final_fsync_enabled=0 if skip_final_fsync else 1,
                **merged_trace_replay_values(workload, trace_path, golden_path, parsed=parsed),
                **worker_log_result_values(worker_log_summary),
                **strace_result_values(strace_summary),
                status="failed",
                error=error,
            )
        elif not parsed:
            error = f"missing RESULT line; stdout={proc.stdout[-400:]}"
            row = ResultRow(
                timestamp_utc=timestamp,
                backend=backend,
                workload=workload,
                total_bytes=total_bytes,
                fsync_interval_ops=fsync_interval_ops,
                **null_result_metric_fields(),
                fsync_interval_bytes=(fsync_interval_ops * BENCH_BLOCK_SIZE_BYTES if fsync_interval_ops > 0 else None),
                final_fsync_enabled=0 if skip_final_fsync else 1,
                **trace_config_values,
                **worker_log_result_values(worker_log_summary),
                **strace_result_values(strace_summary),
                status="failed",
                error=error,
            )
        else:
            row = ResultRow(
                timestamp_utc=timestamp,
                backend=backend,
                workload=workload,
                total_bytes=total_bytes,
                fsync_interval_ops=parse_optional_int(parsed, "fsync_interval_ops"),
                elapsed_seconds=float(parsed["elapsed_seconds"]),
                transfer_bytes=int(parsed["transfer_bytes"]),
                throughput_mib_per_s=float(parsed["throughput_mib_per_s"]),
                checksum=int(parsed["checksum"]),
                write_ops=parse_optional_int(parsed, "write_ops"),
                read_ops=parse_optional_int(parsed, "read_ops"),
                op_count=parse_optional_int(parsed, "op_count"),
                fsync_count=parse_optional_int(parsed, "fsync_count"),
                write_seconds=(
                    parse_optional_float(parsed, "write_stage_seconds")
                    if parse_optional_float(parsed, "write_stage_seconds") is not None
                    else parse_optional_float(parsed, "write_seconds")
                ),
                read_seconds=(
                    parse_optional_float(parsed, "read_stage_seconds")
                    if parse_optional_float(parsed, "read_stage_seconds") is not None
                    else parse_optional_float(parsed, "read_seconds")
                ),
                barrier_seconds=parse_optional_float(parsed, "barrier_seconds"),
                close_seconds=parse_optional_float(parsed, "close_seconds"),
                write_p50_us=parse_optional_float(parsed, "write_p50_us"),
                write_p95_us=parse_optional_float(parsed, "write_p95_us"),
                write_p99_us=parse_optional_float(parsed, "write_p99_us"),
                read_p50_us=parse_optional_float(parsed, "read_p50_us"),
                read_p95_us=parse_optional_float(parsed, "read_p95_us"),
                read_p99_us=parse_optional_float(parsed, "read_p99_us"),
                fsync_p50_us=parse_optional_float(parsed, "fsync_p50_us"),
                fsync_p95_us=parse_optional_float(parsed, "fsync_p95_us"),
                fsync_p99_us=parse_optional_float(parsed, "fsync_p99_us"),
                status="ok",
                error="",
                fsync_interval_bytes=(
                    parse_optional_int(parsed, "fsync_interval_ops") * BENCH_BLOCK_SIZE_BYTES
                    if parse_optional_int(parsed, "fsync_interval_ops") is not None
                    else None
                ),
                final_fsync_enabled=parse_optional_int(parsed, "final_fsync_enabled"),
                logical_write_bytes=parse_optional_int(parsed, "logical_write_bytes"),
                **worker_log_result_values(worker_log_summary),
                application_write_throughput_mib_per_s=parse_optional_float(
                    parsed,
                    "application_write_throughput_mib_per_s",
                ),
                write_stage_throughput_mib_per_s=parse_optional_float(
                    parsed,
                    "write_stage_throughput_mib_per_s",
                ),
                **merged_trace_replay_values(workload, trace_path, golden_path, parsed=parsed),
                **strace_result_values(strace_summary),
            )

        apply_protocol_sample(row, sample)
        finalize_trace_replay_row(row)

        if row.status == "ok" and backend == "tachyon" and worker_proc is not None:
            try:
                background_wait_result = wait_for_background_object_store_completion(
                    repo_root,
                    env=extra_env,
                    tracked_path=path,
                )
            except Exception as exc:  # pylint: disable=broad-except
                background_wait_result = {
                    "status": f"error:{exc}",
                    "tracked_path": path,
                }
        if recover_sampler is not None:
            recover_sampler.stop()
        if worker_proc is not None:
            worker_rusage = stop_worker_with_rusage(worker_proc)
            worker_proc = None
        if backend in ("tachyon", "shm_only"):
            worker_log_summary = parse_worker_log_summary(worker_log)
        apply_process_rusage(row, app_rusage, worker_rusage)
        apply_derived_syscall_density(row)
        finalize_network_evidence_row(row)

        if row.status == "ok" and backend == "tachyon":
            barrier_metrics = verify_tachyon_object_barrier(repo_root, path)
            apply_barrier_object_metrics(row, barrier_metrics)
            finalize_barrier_semantics(row)
            if row.barrier_semantics_ok == 0:
                detail = row.object_verify_error or "object barrier verification failed"
                row.status = "failed"
                row.error = f"barrier_semantics_failed: {detail}"

        write_json(
            metrics_log,
            {
                "backend": backend,
                "workload": workload,
                "shm_name": worker_shm_name,
                "total_bytes": total_bytes,
                "fsync_interval_ops": fsync_interval_ops,
                "skip_final_fsync": skip_final_fsync,
                "sample_kind": row.sample_kind,
                "sample_index": row.sample_index,
                "sample_sequence": row.sample_sequence,
                "temperature_label": row.temperature_label,
                "parsed_result": parsed,
                "worker_log_summary": worker_log_summary,
                "background_wait_result": background_wait_result,
                "strace_summary": strace_summary,
                **merged_trace_replay_values(workload, trace_path, golden_path, parsed=parsed),
                **worker_log_result_values(worker_log_summary),
                **strace_result_values(strace_summary),
                **process_rusage_fields("app", app_rusage),
                **process_rusage_fields("worker", worker_rusage),
                **{field: getattr(row, field) for field in NETWORK_EVIDENCE_RESULT_FIELDS},
                **{field: getattr(row, field) for field in TRACE_REPLAY_RESULT_FIELDS},
                **{field: getattr(row, field) for field in BARRIER_OBJECT_RESULT_FIELDS},
            },
        )
        if telemetry_paths is not None:
            application_timeseries_count = build_application_timeseries_from_events(
                telemetry_paths.application_events_jsonl,
                telemetry_paths.application_timeseries_csv,
            )
            completion_contract = derive_runtime_completion_contract(
                telemetry_paths.application_events_jsonl,
                telemetry_paths.mechanism_timeseries_csv,
            )
            write_runtime_telemetry_metadata(
                telemetry_paths.summary_json,
                {
                    "schema_version": 1,
                    "run_id": run_id,
                    "backend": backend,
                    "workload": workload,
                    "sample_kind": row.sample_kind,
                    "sample_index": row.sample_index,
                    "sample_sequence": row.sample_sequence,
                    "status": row.status,
                    "error": row.error,
                    "application_timeseries_sample_count": application_timeseries_count,
                    "worker_capture": None if worker_capture is None else worker_capture.summary(),
                    "recover_stats_sampler": None if recover_sampler is None else recover_sampler.summary(),
                    "completion_contract": completion_contract,
                },
            )
            metrics_payload = json.loads(metrics_log.read_text(encoding="utf-8"))
            metrics_payload["runtime_completion_contract"] = completion_contract
            write_json(metrics_log, metrics_payload)
            row.foreground_completion_seconds = completion_contract.get("foreground_completion_seconds")
            row.foreground_completion_event = completion_contract.get("foreground_completion_event")
            row.background_object_store_completion_seconds = completion_contract.get(
                "background_object_store_completion_seconds"
            )
            row.background_object_store_completion_source = completion_contract.get(
                "background_object_store_completion_source"
            )
            row.background_completion_after_foreground_seconds = completion_contract.get(
                "background_completion_after_foreground_seconds"
            )
            row.backend_drain_completion_seconds = completion_contract.get(
                "backend_drain_completion_seconds"
            )
            row.backend_drain_after_foreground_seconds = completion_contract.get(
                "backend_drain_after_foreground_seconds"
            )
            row.completion_contract_status = completion_contract.get("completion_contract_status")
        return row
    except Exception as exc:  # pylint: disable=broad-except
        write_case_log(stderr_log, f"{exc}\n")
        return ResultRow(
            timestamp_utc=timestamp,
            backend=backend,
            workload=workload,
            total_bytes=total_bytes,
            fsync_interval_ops=fsync_interval_ops,
            **null_result_metric_fields(),
            fsync_interval_bytes=(fsync_interval_ops * BENCH_BLOCK_SIZE_BYTES if fsync_interval_ops > 0 else None),
            final_fsync_enabled=0 if skip_final_fsync else 1,
            **trace_config_values,
            **worker_log_result_values(worker_log_summary),
            **strace_result_values(strace_summary),
            status="failed",
            error=str(exc),
        )
    finally:
        if recover_sampler is not None:
            recover_sampler.stop()
        if worker_proc is not None:
            stop_worker(worker_proc)
        if backend in ("tachyon", "shm_only"):
            cleanup_environment(repo_root, env=extra_env, shm_name=worker_shm_name)
        if cleanup_targets:
            remove_if_exists(path)


def build_dry_run_rows(
    total_bytes: int,
    fsync_interval_ops: int,
    backends: Sequence[str],
    workloads: Sequence[str],
    protocol_samples: Sequence[ProtocolSample],
    trace_inputs_by_workload: Dict[str, Tuple[Optional[pathlib.Path], Optional[pathlib.Path]]],
) -> List[ResultRow]:
    rows: List[ResultRow] = []
    for case in planned_cases(backends, workloads):
        trace_path, golden_path = trace_inputs_by_workload.get(case["workload"], (None, None))
        for sample in protocol_samples:
            row = ResultRow(
                timestamp_utc=utc_iso(),
                backend=case["backend"],
                workload=case["workload"],
                total_bytes=total_bytes,
                fsync_interval_ops=fsync_interval_ops,
                elapsed_seconds=None,
                transfer_bytes=None,
                throughput_mib_per_s=None,
                checksum=None,
                write_ops=None,
                read_ops=None,
                op_count=None,
                fsync_count=None,
                write_seconds=None,
                read_seconds=None,
                barrier_seconds=None,
                close_seconds=None,
                write_p50_us=None,
                write_p95_us=None,
                write_p99_us=None,
                read_p50_us=None,
                read_p95_us=None,
                read_p99_us=None,
                fsync_p50_us=None,
                fsync_p95_us=None,
                fsync_p99_us=None,
                **merged_trace_replay_values(
                    case["workload"],
                    trace_path,
                    golden_path,
                    trace_replay_status="planned" if case["workload"] == W3_CFITSIO_TRACE_WORKLOAD else None,
                ),
                status="dry_run",
                error="planned_only",
            )
            apply_protocol_sample(row, sample)
            rows.append(row)
    return rows


def result_columns() -> List[str]:
    return [
        "timestamp_utc",
        "backend",
        "workload",
        "total_bytes",
        "fsync_interval_ops",
        "fsync_interval_bytes",
        "elapsed_seconds",
        "transfer_bytes",
        "logical_write_bytes",
        *WORKER_LOG_RESULT_FIELDS,
        "throughput_mib_per_s",
        "application_write_throughput_mib_per_s",
        "write_stage_throughput_mib_per_s",
        "checksum",
        "write_ops",
        "read_ops",
        "op_count",
        "fsync_count",
        "final_fsync_enabled",
        "strace_capture_status",
        "strace_total_calls",
        "strace_total_calls_per_million_ops",
        "strace_total_errors",
        *STRACE_CATEGORY_FIELDS,
        *RUSAGE_RESULT_FIELDS,
        *NETWORK_EVIDENCE_RESULT_FIELDS,
        *TRACE_REPLAY_RESULT_FIELDS,
        "write_seconds",
        "read_seconds",
        "barrier_seconds",
        "close_seconds",
        "write_p50_us",
        "write_p95_us",
        "write_p99_us",
        "read_p50_us",
        "read_p95_us",
        "read_p99_us",
        "fsync_p50_us",
        "fsync_p95_us",
        "fsync_p99_us",
        *BARRIER_OBJECT_RESULT_FIELDS,
        "foreground_completion_seconds",
        "foreground_completion_event",
        "background_object_store_completion_seconds",
        "background_object_store_completion_source",
        "background_completion_after_foreground_seconds",
        "backend_drain_completion_seconds",
        "backend_drain_after_foreground_seconds",
        "completion_contract_status",
        "status",
        "error",
        "sample_kind",
        "sample_index",
        "sample_sequence",
        "temperature_label",
    ]


def row_to_csv(row: ResultRow) -> List[Any]:
    return [
        row.timestamp_utc,
        row.backend,
        row.workload,
        row.total_bytes,
        "" if row.fsync_interval_ops is None else str(row.fsync_interval_ops),
        "" if row.fsync_interval_bytes is None else str(row.fsync_interval_bytes),
        "" if row.elapsed_seconds is None else f"{row.elapsed_seconds:.6f}",
        "" if row.transfer_bytes is None else str(row.transfer_bytes),
        "" if row.logical_write_bytes is None else str(row.logical_write_bytes),
        "" if row.background_trigger_reason is None else row.background_trigger_reason,
        "" if row.object_putobject_calls is None else str(row.object_putobject_calls),
        "" if row.object_multipart_create_calls is None else str(row.object_multipart_create_calls),
        "" if row.object_upload_part_calls is None else str(row.object_upload_part_calls),
        "" if row.object_complete_multipart_calls is None else str(row.object_complete_multipart_calls),
        "" if row.object_abort_multipart_calls is None else str(row.object_abort_multipart_calls),
        "" if row.logical_dirty_bytes is None else str(row.logical_dirty_bytes),
        "" if row.upload_bytes is None else str(row.upload_bytes),
        "" if row.write_amplification is None else f"{row.write_amplification:.6f}",
        "" if row.worker_retry_events is None else str(row.worker_retry_events),
        "" if row.worker_retry_max is None else str(row.worker_retry_max),
        "" if row.pool_total_pages is None else str(row.pool_total_pages),
        "" if row.pool_used_pages is None else str(row.pool_used_pages),
        "" if row.pool_free_pages is None else str(row.pool_free_pages),
        "" if row.file_pending_remote_commit_pages is None else str(row.file_pending_remote_commit_pages),
        "" if row.file_pinned_pages is None else str(row.file_pinned_pages),
        "" if row.mpu_queue_pending is None else str(row.mpu_queue_pending),
        "" if row.mpu_queue_inflight is None else str(row.mpu_queue_inflight),
        "" if row.mpu_queue_pending_peak is None else str(row.mpu_queue_pending_peak),
        "" if row.mpu_queue_inflight_peak is None else str(row.mpu_queue_inflight_peak),
        "" if row.backpressure_gate_state is None else row.backpressure_gate_state,
        "" if row.backpressure_high_pages is None else str(row.backpressure_high_pages),
        "" if row.backpressure_low_pages is None else str(row.backpressure_low_pages),
        "" if row.backpressure_notify_open_total is None else str(row.backpressure_notify_open_total),
        "" if row.mpu_queue_depth_samples is None else str(row.mpu_queue_depth_samples),
        "" if row.mpu_queue_depth_sum is None else str(row.mpu_queue_depth_sum),
        "" if row.mpu_queue_depth_nonzero_samples is None else str(row.mpu_queue_depth_nonzero_samples),
        "" if row.mpu_queue_depth_ge_2_samples is None else str(row.mpu_queue_depth_ge_2_samples),
        "" if row.mpu_queue_depth_ge_4_samples is None else str(row.mpu_queue_depth_ge_4_samples),
        "" if row.mpu_queue_depth_peak is None else str(row.mpu_queue_depth_peak),
        "" if row.backpressure_enter_throttled_total is None else str(row.backpressure_enter_throttled_total),
        "" if row.backpressure_exit_throttled_total is None else str(row.backpressure_exit_throttled_total),
        "" if row.backpressure_wait_wakeup_total is None else str(row.backpressure_wait_wakeup_total),
        "" if row.backpressure_wait_timeout_total is None else str(row.backpressure_wait_timeout_total),
        "" if row.event_write_total is None else str(row.event_write_total),
        "" if row.event_read_miss_total is None else str(row.event_read_miss_total),
        "" if row.range_get_requests is None else str(row.range_get_requests),
        "" if row.range_get_bytes is None else str(row.range_get_bytes),
        "" if row.range_get_avg_bytes is None else f"{row.range_get_avg_bytes:.6f}",
        "" if row.event_fsync_total is None else str(row.event_fsync_total),
        "" if row.event_close_total is None else str(row.event_close_total),
        "" if row.throughput_mib_per_s is None else f"{row.throughput_mib_per_s:.6f}",
        ""
        if row.application_write_throughput_mib_per_s is None
        else f"{row.application_write_throughput_mib_per_s:.6f}",
        ""
        if row.write_stage_throughput_mib_per_s is None
        else f"{row.write_stage_throughput_mib_per_s:.6f}",
        "" if row.checksum is None else str(row.checksum),
        "" if row.write_ops is None else str(row.write_ops),
        "" if row.read_ops is None else str(row.read_ops),
        "" if row.op_count is None else str(row.op_count),
        "" if row.fsync_count is None else str(row.fsync_count),
        "" if row.final_fsync_enabled is None else str(row.final_fsync_enabled),
        "" if row.strace_capture_status is None else row.strace_capture_status,
        "" if row.strace_total_calls is None else str(row.strace_total_calls),
        "" if row.strace_total_calls_per_million_ops is None else f"{row.strace_total_calls_per_million_ops:.6f}",
        "" if row.strace_total_errors is None else str(row.strace_total_errors),
        "" if row.strace_open_calls is None else str(row.strace_open_calls),
        "" if row.strace_read_calls is None else str(row.strace_read_calls),
        "" if row.strace_write_calls is None else str(row.strace_write_calls),
        "" if row.strace_seek_calls is None else str(row.strace_seek_calls),
        "" if row.strace_fsync_calls is None else str(row.strace_fsync_calls),
        "" if row.strace_close_calls is None else str(row.strace_close_calls),
        "" if row.strace_network_calls is None else str(row.strace_network_calls),
        "" if row.strace_network_socket_calls is None else str(row.strace_network_socket_calls),
        "" if row.strace_network_connect_calls is None else str(row.strace_network_connect_calls),
        "" if row.strace_network_accept_calls is None else str(row.strace_network_accept_calls),
        "" if row.strace_network_send_calls is None else str(row.strace_network_send_calls),
        "" if row.strace_network_recv_calls is None else str(row.strace_network_recv_calls),
        "" if row.strace_network_poll_calls is None else str(row.strace_network_poll_calls),
        "" if row.strace_network_control_calls is None else str(row.strace_network_control_calls),
        "" if row.app_user_cpu_seconds is None else f"{row.app_user_cpu_seconds:.6f}",
        "" if row.app_system_cpu_seconds is None else f"{row.app_system_cpu_seconds:.6f}",
        "" if row.app_maxrss_kib is None else str(row.app_maxrss_kib),
        "" if row.app_voluntary_ctx_switches is None else str(row.app_voluntary_ctx_switches),
        "" if row.app_involuntary_ctx_switches is None else str(row.app_involuntary_ctx_switches),
        "" if row.worker_user_cpu_seconds is None else f"{row.worker_user_cpu_seconds:.6f}",
        "" if row.worker_system_cpu_seconds is None else f"{row.worker_system_cpu_seconds:.6f}",
        "" if row.worker_maxrss_kib is None else str(row.worker_maxrss_kib),
        "" if row.worker_voluntary_ctx_switches is None else str(row.worker_voluntary_ctx_switches),
        "" if row.worker_involuntary_ctx_switches is None else str(row.worker_involuntary_ctx_switches),
        "" if row.app_network_tx_bytes is None else str(row.app_network_tx_bytes),
        "" if row.app_network_rx_bytes is None else str(row.app_network_rx_bytes),
        "" if row.worker_network_request_calls is None else str(row.worker_network_request_calls),
        "" if row.worker_network_upload_bytes is None else str(row.worker_network_upload_bytes),
        "" if row.worker_network_upload_request_calls is None else str(row.worker_network_upload_request_calls),
        "" if row.worker_network_download_request_calls is None else str(row.worker_network_download_request_calls),
        "" if row.worker_network_download_bytes is None else str(row.worker_network_download_bytes),
        "" if row.trace_replay_status is None else row.trace_replay_status,
        "" if row.trace_path is None else row.trace_path,
        "" if row.golden_path is None else row.golden_path,
        "" if row.trace_ops_total is None else str(row.trace_ops_total),
        "" if row.trace_ops_replayed is None else str(row.trace_ops_replayed),
        "" if row.trace_bytes_replayed is None else str(row.trace_bytes_replayed),
        "" if row.golden_bytes is None else str(row.golden_bytes),
        "" if row.trace_consistency_ok is None else str(row.trace_consistency_ok),
        "" if row.golden_verify_ok is None else str(row.golden_verify_ok),
        "" if row.write_seconds is None else f"{row.write_seconds:.6f}",
        "" if row.read_seconds is None else f"{row.read_seconds:.6f}",
        "" if row.barrier_seconds is None else f"{row.barrier_seconds:.6f}",
        "" if row.close_seconds is None else f"{row.close_seconds:.6f}",
        "" if row.write_p50_us is None else f"{row.write_p50_us:.3f}",
        "" if row.write_p95_us is None else f"{row.write_p95_us:.3f}",
        "" if row.write_p99_us is None else f"{row.write_p99_us:.3f}",
        "" if row.read_p50_us is None else f"{row.read_p50_us:.3f}",
        "" if row.read_p95_us is None else f"{row.read_p95_us:.3f}",
        "" if row.read_p99_us is None else f"{row.read_p99_us:.3f}",
        "" if row.fsync_p50_us is None else f"{row.fsync_p50_us:.3f}",
        "" if row.fsync_p95_us is None else f"{row.fsync_p95_us:.3f}",
        "" if row.fsync_p99_us is None else f"{row.fsync_p99_us:.3f}",
        "" if row.object_head_ok is None else str(row.object_head_ok),
        "" if row.object_range_get_ok is None else str(row.object_range_get_ok),
        "" if row.object_content_length is None else str(row.object_content_length),
        "" if row.object_verify_mode is None else row.object_verify_mode,
        "" if row.object_verify_error is None else row.object_verify_error,
        "" if row.barrier_semantics_ok is None else str(row.barrier_semantics_ok),
        ""
        if row.foreground_completion_seconds is None
        else f"{row.foreground_completion_seconds:.6f}",
        "" if row.foreground_completion_event is None else row.foreground_completion_event,
        ""
        if row.background_object_store_completion_seconds is None
        else f"{row.background_object_store_completion_seconds:.6f}",
        ""
        if row.background_object_store_completion_source is None
        else row.background_object_store_completion_source,
        ""
        if row.background_completion_after_foreground_seconds is None
        else f"{row.background_completion_after_foreground_seconds:.6f}",
        ""
        if row.backend_drain_completion_seconds is None
        else f"{row.backend_drain_completion_seconds:.6f}",
        ""
        if row.backend_drain_after_foreground_seconds is None
        else f"{row.backend_drain_after_foreground_seconds:.6f}",
        "" if row.completion_contract_status is None else row.completion_contract_status,
        row.status,
        row.error,
        row.sample_kind,
        "" if row.sample_index is None else str(row.sample_index),
        "" if row.sample_sequence is None else str(row.sample_sequence),
        "" if row.temperature_label is None else row.temperature_label,
    ]


def write_csv(output_path: pathlib.Path, rows: List[ResultRow]) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", newline="") as fp:
        writer = csv.writer(fp)
        writer.writerow(result_columns())
        for row in rows:
            writer.writerow(row_to_csv(row))


def write_manifest(
    path: pathlib.Path,
    artifacts: RunArtifacts,
    args: argparse.Namespace,
    bench_bin: pathlib.Path,
    mode: str,
    started_at: str,
    ended_at: str,
    status: str,
    exit_code: int,
    rows: List[ResultRow],
    backends: Sequence[str],
    workloads: Sequence[str],
) -> None:
    resolved_fsync_interval_ops = effective_fsync_interval_ops(args)
    trace_path, golden_path = resolve_trace_replay_inputs(repo_root=pathlib.Path(__file__).resolve().parents[2], args=args, workload=W3_CFITSIO_TRACE_WORKLOAD)
    payload = {
        "run_id": artifacts.run_id,
        "mode": mode,
        "status": status,
        "started_at_utc": started_at,
        "ended_at_utc": ended_at,
        "command_line": shell_join(sys.argv),
        "cwd": os.getcwd(),
        "output_dir": str(artifacts.output_dir),
        "result_csv": str(artifacts.result_csv),
        "aggregate_summary_path": str(artifacts.aggregate_summary_path),
        "manifest_path": str(path),
        "env_summary_path": str(artifacts.env_summary_path),
        "logs_dir": str(artifacts.logs_dir),
        "total_bytes": args.total_bytes,
        "fsync_interval_ops_requested": args.fsync_interval_ops,
        "fsync_interval_ops_effective": resolved_fsync_interval_ops,
        "fsync_interval_bytes": args.fsync_interval_bytes,
        "skip_final_fsync": args.skip_final_fsync,
        "capture_strace_summary": args.capture_strace_summary,
        "capture_strace_detail": args.capture_strace_detail,
        "capture_strace_workloads": list(resolve_capture_strace_workloads(args, workloads)),
        "trace_replay": (
            None
            if W3_CFITSIO_TRACE_WORKLOAD not in workloads
            else {
                "workload": W3_CFITSIO_TRACE_WORKLOAD,
                "trace_path": None if trace_path is None else str(trace_path),
                "golden_path": None if golden_path is None else str(golden_path),
            }
        ),
        "seed": args.seed,
        "warmup_runs": args.warmup_runs,
        "repeat": args.repeat,
        "drop_caches_before_sample": args.drop_caches_before_sample,
        "bench_bin": str(bench_bin),
        "bench_bin_exists": bench_bin.exists(),
        "bench_build_type": benchmark_provenance.read_cmake_build_type(bench_bin.parents[1]),
        "backends": list(backends),
        "workloads": list(workloads),
        "result_columns": result_columns(),
        "planned_cases": planned_cases(backends, workloads),
        "planned_samples_per_case": args.warmup_runs + args.repeat,
        "planned_sample_count": len(planned_cases(backends, workloads))
        * (args.warmup_runs + args.repeat),
        "total_cases": len(rows),
        "failed_cases": sum(1 for row in rows if row.status == "failed"),
        "exit_code": exit_code,
    }
    write_json(path, payload)


def write_decision(
    path: pathlib.Path,
    artifacts: RunArtifacts,
    total_cases: int,
    failed_cases: int,
    mode: str,
    status: str,
    warmup_runs: int,
    repeat: int,
    drop_caches_before_sample: bool,
) -> None:
    lines = [
        f"THESIS_SUITE_RUN_ID={artifacts.run_id}",
        f"THESIS_SUITE_OUTPUT_DIR={artifacts.output_dir}",
        f"THESIS_SUITE_RESULT_CSV={artifacts.result_csv}",
        f"THESIS_SUITE_AGGREGATE_SUMMARY={artifacts.aggregate_summary_path}",
        f"THESIS_SUITE_TOTAL_CASES={total_cases}",
        f"THESIS_SUITE_FAILED_CASES={failed_cases}",
        f"THESIS_SUITE_WARMUP_RUNS={warmup_runs}",
        f"THESIS_SUITE_REPEAT={repeat}",
        f"THESIS_SUITE_DROP_CACHES_BEFORE_SAMPLE={int(drop_caches_before_sample)}",
        f"THESIS_SUITE_MODE={mode}",
        f"THESIS_SUITE_STATUS={status}",
    ]
    path.write_text("\n".join(lines) + "\n")


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Run thesis final benchmark matrix and emit run-level artifacts "
            "(results.csv, manifest.json, decision.out, env_summary.json, logs/)."
        )
    )
    parser.add_argument(
        "--backends",
        type=parse_backends,
        default=list(DEFAULT_BACKENDS),
        help="Comma-separated backend list to run. Defaults to all thesis backends.",
    )
    parser.add_argument(
        "--workloads",
        type=parse_workloads,
        default=list(DEFAULT_WORKLOADS),
        help="Comma-separated workload list to run. Defaults to the stable thesis workload set.",
    )
    parser.add_argument(
        "--total-bytes",
        type=int,
        default=512 * 1024 * 1024,
        help="Logical workload size per run (default: 512MiB).",
    )
    parser.add_argument(
        "--fsync-interval-ops",
        type=int,
        default=0,
        help="Issue one fsync every N logical ops when the benchmark binary supports it; 0 disables periodic barriers.",
    )
    parser.add_argument(
        "--fsync-interval-bytes",
        type=int,
        default=0,
        help="v2-friendly barrier interval in bytes; converted to ops using the benchmark block size.",
    )
    parser.add_argument(
        "--skip-final-fsync",
        action="store_true",
        help="Skip the benchmark's final fsync so the run ends on close-only semantics.",
    )
    parser.add_argument(
        "--warmup-runs",
        type=int,
        default=DEFAULT_WARMUP_RUNS,
        help="Warmup iterations per case. Warmup rows are labeled but excluded from aggregate statistics.",
    )
    parser.add_argument(
        "--repeat",
        "--repeats",
        dest="repeat",
        type=int,
        default=DEFAULT_REPEAT,
        help="Measured repetitions per case used for aggregate summary statistics.",
    )
    parser.add_argument(
        "--capture-strace-summary",
        action="store_true",
        help="Capture application-side syscall summary via `strace -f -c` and store it as a sidecar log/metric.",
    )
    parser.add_argument(
        "--capture-strace-detail",
        action="store_true",
        help="Capture raw syscall traces via `strace -f -ttt -T` and derive app TX/RX bytes from send/recv syscalls.",
    )
    parser.add_argument(
        "--strace-workloads",
        "--capture-strace-workloads",
        type=parse_optional_workloads_for_strace,
        dest="capture_strace_workloads",
        default=[],
        help=(
            "Comma-separated workload subset that should capture syscall summary via strace. "
            "When omitted, --capture-strace-summary still captures every selected workload."
        ),
    )
    parser.add_argument(
        "--cleanup-targets",
        action="store_true",
        help="Delete each case target file after the case completes to avoid accumulating files in /var/tmp or /dev/shm.",
    )
    parser.add_argument(
        "--drop-caches-before-sample",
        action="store_true",
        help=(
            "Run sync and non-interactive `sudo -n tee /proc/sys/vm/drop_caches` before every sample. "
            "The suite fails immediately if kernel cache dropping is unavailable."
        ),
    )
    parser.add_argument(
        "--trace-path",
        help=(
            "Optional W3 trace replay input path. When omitted and `w3_cfitsio_trace` is selected, "
            "the suite uses the bundled smoke trace."
        ),
    )
    parser.add_argument(
        "--golden-path",
        help=(
            "Optional W3 golden output path. When omitted and `w3_cfitsio_trace` is selected, "
            "the suite uses the bundled smoke golden file."
        ),
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=20260226,
        help="Random seed for random/mixed workloads.",
    )
    parser.add_argument(
        "--bench-bin",
        default="build-perf-relwithdebinfo/tests/thesis_io_workload",
        help="Path to thesis workload benchmark binary.",
    )
    parser.add_argument(
        "--output-dir",
        help="Explicit run artifact directory. Defaults to tests/benchmarks/runs/<run_id>.",
    )
    parser.add_argument(
        "--run-id",
        help="Stable run identifier to record in manifest/decision outputs.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Create the run artifact contract without executing the benchmark binary or tachyon_worker.",
    )
    return parser.parse_args(argv)


def main() -> int:
    args = parse_args()
    repo_root = pathlib.Path(__file__).resolve().parents[2]

    if args.capture_strace_summary and args.capture_strace_detail:
        print("Error: --capture-strace-summary and --capture-strace-detail are mutually exclusive", file=sys.stderr)
        return 1

    if args.total_bytes <= 0:
        print("Error: --total-bytes must be > 0", file=sys.stderr)
        return 1
    if args.warmup_runs < 0:
        print("Error: --warmup-runs must be >= 0", file=sys.stderr)
        return 1
    if args.repeat <= 0:
        print("Error: --repeat must be > 0", file=sys.stderr)
        return 1
    try:
        resolved_fsync_interval_ops = effective_fsync_interval_ops(args)
        protocol_samples = build_protocol_samples(
            args.warmup_runs,
            args.repeat,
            drop_caches_before_sample=args.drop_caches_before_sample,
        )
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    started_at_dt = utc_now()
    artifacts = build_artifacts(repo_root, args, args.run_id or default_run_id(started_at_dt))
    bench_bin = resolve_path(repo_root, args.bench_bin)
    mode = "DRY_RUN" if args.dry_run else "EXECUTION"
    selected_backends = list(args.backends)
    selected_workloads = list(args.workloads)
    try:
        selected_strace_workloads = resolve_capture_strace_workloads(args, selected_workloads)
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    trace_inputs_by_workload = {
        workload: resolve_trace_replay_inputs(repo_root, args, workload) for workload in selected_workloads
    }

    ensure_run_layout(artifacts)
    write_env_summary(artifacts.env_summary_path, args, repo_root, artifacts, mode)

    rows: List[ResultRow] = []
    runtime_telemetry_entries: List[Dict[str, Any]] = []
    aggregate_summary: Dict[str, Any] = {}
    status = "FAILED"
    exit_code = 1

    try:
        if args.dry_run:
            rows = build_dry_run_rows(
                args.total_bytes,
                resolved_fsync_interval_ops,
                selected_backends,
                selected_workloads,
                protocol_samples,
                trace_inputs_by_workload,
            )
            plan_log = artifacts.logs_dir / "dry_run_plan.log"
            plan_lines = [
                f"run_id={artifacts.run_id}",
                f"mode={mode}",
                f"bench_bin={bench_bin}",
                f"warmup_runs={args.warmup_runs}",
                f"repeat={args.repeat}",
                f"total_bytes={args.total_bytes}",
                f"fsync_interval_ops={resolved_fsync_interval_ops}",
                f"fsync_interval_bytes={args.fsync_interval_bytes}",
                f"skip_final_fsync={int(args.skip_final_fsync)}",
                f"capture_strace_summary={int(args.capture_strace_summary)}",
                f"capture_strace_detail={int(args.capture_strace_detail)}",
                f"drop_caches_before_sample={int(args.drop_caches_before_sample)}",
                (
                    "capture_strace_workloads="
                    f"{','.join(selected_strace_workloads) if selected_strace_workloads else 'NONE'}"
                ),
                f"seed={args.seed}",
            ]
            plan_lines.extend(
                (
                    (
                        f"planned_case backend={case['backend']} workload={case['workload']} "
                        f"trace_path={trace_inputs_by_workload[case['workload']][0] or 'N/A'} "
                        f"golden_path={trace_inputs_by_workload[case['workload']][1] or 'N/A'} "
                    )
                    if case["workload"] == W3_CFITSIO_TRACE_WORKLOAD
                    else (
                        f"planned_case backend={case['backend']} workload={case['workload']} "
                    )
                )
                + (
                    f"sample_kind={sample.sample_kind} sample_index={sample.sample_index} "
                    f"sample_sequence={sample.sample_sequence} temperature_label={sample.temperature_label}"
                )
                for case in planned_cases(selected_backends, selected_workloads)
                for sample in protocol_samples
            )
            write_case_log(plan_log, "\n".join(plan_lines) + "\n")
            print(f"[dry-run] run_id={artifacts.run_id} output_dir={artifacts.output_dir}")
            status = "DRY_RUN_READY"
            exit_code = 0
        else:
            if not bench_bin.exists():
                print(f"Error: benchmark binary not found: {bench_bin}", file=sys.stderr)
                rows = [
                    ResultRow(
                        timestamp_utc=utc_iso(),
                        backend="<setup>",
                        workload="<setup>",
                        total_bytes=args.total_bytes,
                        fsync_interval_ops=None,
                        **null_result_metric_fields(),
                        status="failed",
                        error=f"benchmark binary not found: {bench_bin}",
                    )
                ]
                status = "FAILED"
                exit_code = 1
            else:
                for workload in selected_workloads:
                    for backend in selected_backends:
                        trace_path, golden_path = trace_inputs_by_workload[workload]
                        for sample in protocol_samples:
                            print(
                                f"[run] backend={backend} workload={workload} total_bytes={args.total_bytes} "
                                f"sample={sample.label}"
                            )
                            if args.drop_caches_before_sample:
                                drop_kernel_caches(repo_root)
                            row = run_single(
                                repo_root=repo_root,
                                bench_bin=bench_bin,
                                output_dir=artifacts.output_dir,
                                run_id=artifacts.run_id,
                                backend=backend,
                                workload=workload,
                                total_bytes=args.total_bytes,
                                seed=args.seed,
                                fsync_interval_ops=resolved_fsync_interval_ops,
                                skip_final_fsync=args.skip_final_fsync,
                                capture_strace_summary=(
                                    args.capture_strace_summary
                                    and should_capture_strace_for_workload(workload, selected_strace_workloads)
                                ),
                                capture_strace_detail=(
                                    args.capture_strace_detail
                                    and should_capture_strace_for_workload(workload, selected_strace_workloads)
                                ),
                                cleanup_targets=args.cleanup_targets,
                                logs_dir=artifacts.logs_dir,
                                trace_path=trace_path,
                                golden_path=golden_path,
                                sample=sample,
                            )
                            apply_protocol_sample(row, sample)
                            rows.append(row)
                            if should_capture_runtime_telemetry(backend, sample.sample_kind):
                                runtime_paths = build_runtime_telemetry_paths(artifacts.output_dir, case_log_stem(
                                    backend,
                                    workload,
                                    sample,
                                ))
                                runtime_telemetry_entries.append(
                                    telemetry_manifest_entry(
                                        runtime_paths,
                                        backend=backend,
                                        workload=workload,
                                        sample_kind=sample.sample_kind,
                                        sample_index=sample.sample_index,
                                        sample_sequence=sample.sample_sequence,
                                        case_log_stem=case_log_stem(
                                            backend,
                                            workload,
                                            sample,
                                        ),
                                    )
                                )
                            if row.status == "ok":
                                print(
                                    f"[ok] backend={backend} workload={workload} sample={sample.label} "
                                    f"throughput={row.throughput_mib_per_s:.3f} MiB/s elapsed={row.elapsed_seconds:.3f}s"
                                )
                            else:
                                print(
                                    f"[failed] backend={backend} workload={workload} sample={sample.label} error={row.error}",
                                    file=sys.stderr,
                                )

                failed_rows = [row for row in rows if row.status != "ok"]
                status = "FAILED" if failed_rows else "SUCCESS"
                exit_code = 2 if failed_rows else 0
    finally:
        ended_at = utc_iso()
        write_csv(artifacts.result_csv, rows)
        aggregate_summary = build_aggregate_summary_payload(
            suite_name="thesis_final_suite",
            run_id=artifacts.run_id,
            mode=mode,
            status=status,
            warmup_runs=args.warmup_runs,
            repeat=args.repeat,
            rows=rows,
            group_fields=(
                "backend",
                "workload",
                "total_bytes",
                "fsync_interval_ops",
                "fsync_interval_bytes",
                "final_fsync_enabled",
            ),
            metric_fields=(
                "elapsed_seconds",
                "throughput_mib_per_s",
                *RUSAGE_RESULT_FIELDS,
                *STRACE_AGGREGATE_SUMMARY_FIELDS,
                "write_seconds",
                "read_seconds",
                "barrier_seconds",
                "close_seconds",
                "foreground_completion_seconds",
                "background_object_store_completion_seconds",
                "background_completion_after_foreground_seconds",
                "backend_drain_completion_seconds",
                "backend_drain_after_foreground_seconds",
            ),
        )
        write_json(artifacts.aggregate_summary_path, aggregate_summary)
        write_manifest(
            artifacts.manifest_path,
            artifacts,
            args,
            bench_bin,
            mode,
            utc_iso(started_at_dt),
            ended_at,
            status,
            exit_code,
            rows,
            selected_backends,
            selected_workloads,
        )
        write_runtime_telemetry_manifest(artifacts.runtime_telemetry_manifest_path, runtime_telemetry_entries)
        write_decision(
            artifacts.decision_path,
            artifacts,
            total_cases=len(rows),
            failed_cases=sum(1 for row in rows if row.status == "failed"),
            mode=mode,
            status=status,
            warmup_runs=args.warmup_runs,
            repeat=args.repeat,
            drop_caches_before_sample=args.drop_caches_before_sample,
        )

    print(f"Results written to: {artifacts.result_csv}")
    print(f"Aggregate summary written to: {artifacts.aggregate_summary_path}")
    print(f"Manifest written to: {artifacts.manifest_path}")
    print(f"Runtime telemetry manifest written to: {artifacts.runtime_telemetry_manifest_path}")
    print(f"Decision written to: {artifacts.decision_path}")
    for line in format_aggregate_summary_lines(
        aggregate_summary,
        label_fields=("backend", "workload"),
        preferred_metrics=("elapsed_seconds", "throughput_mib_per_s", *STRACE_CONSOLE_SUMMARY_FIELDS),
    ):
        print(line)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
