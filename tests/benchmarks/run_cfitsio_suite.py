#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import os
import pathlib
import re
import resource
import signal
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence

from run_thesis_final_suite import (
    build_aggregate_summary_payload,
    build_artifacts,
    ensure_run_layout,
    parse_optional_float,
    parse_optional_int,
    parse_result_line,
    parse_strace_summary,
    resolve_path,
    shell_join,
    utc_iso,
    utc_now,
    write_case_log,
    write_decision,
    write_env_summary,
    write_json,
)


WORKLOADS = ("create", "update")
BACKENDS = ("native_posix", "shm_only", "tachyon")
MATRIX_PROFILES = ("single", "w4_create_v2", "w4_update_v2", "w4_smoke", "paper_w4_create_v1", "paper_w4_update_v1")
SUPPORTED_TACHYON_EXPERIMENT_LANES = (
    "baseline",
    "sync_persist",
    "upload_done_ack",
    "frontend_managed_off",
)
DEFAULT_OUTPUT_ROOT = pathlib.Path("tests/benchmarks/runs")
KIB_BYTES = 1024
MIB_BYTES = 1024 * 1024
GIB_BYTES = 1024 * 1024 * 1024

RUSAGE_FIELD_NAMES = (
    "user_cpu_seconds",
    "system_cpu_seconds",
    "maxrss_kib",
    "voluntary_ctx_switches",
    "involuntary_ctx_switches",
)

STRACE_CATEGORY_NAMES = ("open", "read", "write", "seek", "fsync", "close", "network")
STRACE_CATEGORY_FIELD_NAMES = tuple(
    f"strace_{category}_calls" for category in STRACE_CATEGORY_NAMES
)
NETWORK_EVIDENCE_FIELD_NAMES = (
    "worker_network_request_calls",
    "worker_network_upload_bytes",
)
APP_NETWORK_EVIDENCE_FIELD_NAMES = (
    "app_network_tx_calls",
    "app_network_rx_calls",
    "app_network_tx_bytes",
    "app_network_rx_bytes",
)
STRACE_DERIVED_FIELD_NAMES = (
    "strace_capture_source",
    "strace_capture_scope",
    "strace_data_calls",
    "strace_metadata_calls",
    "strace_classified_calls",
    "strace_other_calls",
    "strace_logical_operation_count",
    "strace_syscalls_per_million_logical_ops",
)
WORKER_ARTIFACT_FIELD_NAMES = (
    "flush_trigger_reason",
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
    "file_dirty_pages",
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
    "event_fsync_total",
    "event_close_total",
)


BARRIER_OBJECT_RESULT_FIELDS = (
    "object_head_ok",
    "object_range_get_ok",
    "object_content_length",
    "object_verify_mode",
    "object_verify_error",
    "barrier_semantics_ok",
)
CFITSIO_EVENT_ARTIFACT_FIELD_NAMES = (
    "write_latency_samples",
    "read_latency_samples",
    "fsync_latency_samples",
    "close_latency_samples",
    "hdu_switch_latency_samples",
    "update_seek_distance_samples",
    "flush_interval_samples",
    "write_p50_us",
    "write_p95_us",
    "write_p99_us",
    "read_p50_us",
    "read_p95_us",
    "read_p99_us",
    "fsync_p50_us",
    "fsync_p95_us",
    "fsync_p99_us",
    "close_p50_us",
    "close_p95_us",
    "close_p99_us",
    "hdu_switch_p50_us",
    "hdu_switch_p95_us",
    "hdu_switch_p99_us",
    "write_size_p50_bytes",
    "write_size_p95_bytes",
    "write_size_p99_bytes",
    "update_seek_distance_p50_bytes",
    "update_seek_distance_p95_bytes",
    "update_seek_distance_p99_bytes",
    "flush_interval_ops_p50",
    "flush_interval_ops_p95",
    "flush_interval_ops_p99",
)

WORKER_UPLOAD_REASON_RE = re.compile(r"\[Upload\]\[(?P<reason>[A-Z0-9_]+)\]")
WORKER_SYNCING_BYTES_RE = re.compile(
    r"\[Upload\]\[(?P<reason>[A-Z0-9_]+)\] Syncing .* \((?P<bytes>\d+) bytes\)\.\.\."
)
WORKER_MPU_STATS_RE = re.compile(
    r"\[Upload\]\[(?P<reason>[A-Z0-9_]+)\] MPU Stats .*"
    r"successful_upload_parts=(?P<successful_upload_parts>\d+), "
    r"logical_mib=(?P<logical_mib>[-+]?\d+(?:\.\d+)?), "
    r"physical_mib=(?P<physical_mib>[-+]?\d+(?:\.\d+)?), "
    r"write_amp=(?P<write_amp>[-+]?\d+(?:\.\d+)?)"
)
WORKER_PUTOBJECT_SUCCESS_RE = re.compile(
    r"\[Upload\]\[(?P<reason>[A-Z0-9_]+)\] Success: .* \(PutObject\)"
)
WORKER_PUTOBJECT_FAILURE_RE = re.compile(
    r"\[Upload\]\[(?P<reason>[A-Z0-9_]+)\] Attempt \d+ failed:"
)
WORKER_MPU_SUCCESS_RE = re.compile(
    r"\[Upload\]\[(?P<reason>[A-Z0-9_]+)\] Success: .* \(MPU parts=(?P<parts>\d+)\)"
)
WORKER_RETRY_OBS_RE = re.compile(
    r"obs_v1 component=worker .* retry_idx=(?P<retry_idx>-?\d+) retry_max=(?P<retry_max>-?\d+)"
)
STRACE_DETAIL_LINE_RE = re.compile(
    r"^\s*(?:\[pid\s+\d+\]\s+|\d+\s+)?(?:\d+(?:\.\d+)?\s+)?(?P<syscall>[A-Za-z_][A-Za-z0-9_]*)\("
)
STRACE_DETAIL_COMPLETE_RE = re.compile(
    r"^\s*(?:\[pid\s+(?P<pid_bracket>\d+)\]\s+|(?P<pid_plain>\d+)\s+)?"
    r"(?:\d+(?:\.\d+)?\s+)?"
    r"(?P<syscall>[A-Za-z_][A-Za-z0-9_]*)\((?P<args>.*)\)\s+=\s+"
    r"(?P<result>.+?)(?:\s+<[\d.]+>)?\s*$"
)
STRACE_DETAIL_UNFINISHED_RE = re.compile(
    r"^\s*(?:\[pid\s+(?P<pid_bracket>\d+)\]\s+|(?P<pid_plain>\d+)\s+)?"
    r"(?:\d+(?:\.\d+)?\s+)?"
    r"(?P<syscall>[A-Za-z_][A-Za-z0-9_]*)\((?P<args>.*)<unfinished \.\.\.>\s*$"
)
STRACE_DETAIL_RESUMED_RE = re.compile(
    r"^\s*(?:\[pid\s+(?P<pid_bracket>\d+)\]\s+|(?P<pid_plain>\d+)\s+)?"
    r"(?:\d+(?:\.\d+)?\s+)?<\.\.\. (?P<syscall>[A-Za-z_][A-Za-z0-9_]*) resumed>"
    r"(?P<tail>.*)$"
)
STRACE_DETAIL_ERROR_RE = re.compile(r"=\s*-1(?:\s|$)")
STRACE_DETAIL_RESUMED_RESULT_RE = re.compile(
    r"^(?P<args>.*)\)\s+=\s+(?P<result>.+?)(?:\s+<[\d.]+>)?\s*$"
)
STRACE_DETAIL_RESULT_VALUE_RE = re.compile(r"^\s*(?P<value>-?\d+)")
STRACE_DETAIL_SOCKET_FD_RE = re.compile(
    r"<(?:socket:|TCP:|UDP:|UNIX|NETLINK|PACKET|SCTP|RAW|VSOCK)",
    re.IGNORECASE,
)
STRACE_DETAIL_CATEGORY_SYSCALLS = {
    "open": ("open", "openat", "openat2"),
    "read": ("read", "readv", "pread", "pread64", "preadv", "preadv2"),
    "write": ("write", "writev", "pwrite", "pwrite64", "pwritev", "pwritev2"),
    "seek": ("lseek", "_llseek"),
    "fsync": ("fsync", "fdatasync"),
    "close": ("close", "close_range"),
    "network": (
        "socket",
        "socketpair",
        "connect",
        "accept",
        "accept4",
        "bind",
        "listen",
        "send",
        "sendto",
        "recv",
        "recvfrom",
        "sendmsg",
        "recvmsg",
        "sendmmsg",
        "recvmmsg",
        "poll",
        "ppoll",
        "select",
        "pselect6",
        "epoll_wait",
        "epoll_pwait",
        "epoll_pwait2",
        "shutdown",
        "getsockopt",
        "setsockopt",
        "getsockname",
        "getpeername",
    ),
}
STRACE_DETAIL_SYSCALL_TO_CATEGORY = {
    syscall_name: category
    for category, syscall_names in STRACE_DETAIL_CATEGORY_SYSCALLS.items()
    for syscall_name in syscall_names
}
STRACE_DETAIL_SOCKET_WRITE_SYSCALLS = ("write", "writev", "pwrite", "pwrite64", "pwritev", "pwritev2")
STRACE_DETAIL_SOCKET_READ_SYSCALLS = ("read", "readv", "pread", "pread64", "preadv", "preadv2")
STRACE_DETAIL_NETWORK_TX_SYSCALLS = ("send", "sendto", "sendmsg", "sendmmsg")
STRACE_DETAIL_NETWORK_RX_SYSCALLS = ("recv", "recvfrom", "recvmsg", "recvmmsg")
STRACE_DETAIL_TRACE_SPEC = ",".join(
    (
        "%network",
        "open",
        "openat",
        "openat2",
        "read",
        "readv",
        "pread64",
        "preadv",
        "preadv2",
        "write",
        "writev",
        "pwrite64",
        "pwritev",
        "pwritev2",
        "lseek",
        "_llseek",
        "fsync",
        "fdatasync",
        "close",
        "close_range",
    )
)
AGGREGATE_GROUP_FIELDS = (
    "profile",
    "backend",
    "workload",
    "mode",
    "case_id",
)
AGGREGATE_METRIC_FIELDS = (
    "elapsed_seconds",
    "write_stage_seconds",
    "verify_read_seconds",
    "flush_seconds",
    "close_seconds",
    "app_system_cpu_seconds",
    "worker_system_cpu_seconds",
    "worker_network_request_calls",
    "worker_network_upload_bytes",
    "strace_total_calls",
    "strace_classified_calls",
    "strace_data_calls",
    "strace_metadata_calls",
    "strace_other_calls",
    "strace_syscalls_per_million_logical_ops",
)


@dataclass(frozen=True)
class ProcessRusage:
    user_cpu_seconds: float
    system_cpu_seconds: float
    maxrss_kib: int
    voluntary_ctx_switches: int
    involuntary_ctx_switches: int


@dataclass(frozen=True)
class CaseConfig:
    case_id: str
    profile: str
    backend: str
    workload: str
    tachyon_experiment_lane: str
    target_path: str
    image_bytes: int
    block_bytes: int
    header_update_interval_bytes: int
    flush_interval_ops: int
    update_bytes: int
    update_count: int


@dataclass
class ResultRow:
    timestamp_utc: str
    case_id: str
    profile: str
    backend: str
    workload: str
    mode: str
    target_path: str
    image_bytes: int
    block_bytes: int
    header_update_interval_bytes: int
    flush_interval_ops: int
    update_bytes: int
    update_count: int
    seed: int
    reopen_wait_ms: int
    elapsed_seconds: Optional[float]
    prepare_seconds: Optional[float]
    write_stage_seconds: Optional[float]
    verify_read_seconds: Optional[float]
    flush_seconds: Optional[float]
    close_seconds: Optional[float]
    transfer_bytes: Optional[int]
    logical_write_bytes: Optional[int]
    application_write_throughput_mib_per_s: Optional[float]
    write_stage_throughput_mib_per_s: Optional[float]
    data_write_ops: Optional[int]
    header_update_count: Optional[int]
    flush_count: Optional[int]
    hdu_switch_count: Optional[int]
    verify_sample_count: Optional[int]
    reopen_ok: Optional[int]
    keyword_ok: Optional[int]
    data_ok: Optional[int]
    strace_capture_status: Optional[str]
    strace_total_calls: Optional[int]
    strace_total_errors: Optional[int]
    strace_open_calls: Optional[int]
    strace_read_calls: Optional[int]
    strace_write_calls: Optional[int]
    strace_seek_calls: Optional[int]
    strace_fsync_calls: Optional[int]
    strace_close_calls: Optional[int]
    strace_network_calls: Optional[int]
    status: str
    error: str
    strace_capture_source: Optional[str] = None
    strace_capture_scope: Optional[str] = None
    strace_data_calls: Optional[int] = None
    strace_metadata_calls: Optional[int] = None
    strace_classified_calls: Optional[int] = None
    strace_other_calls: Optional[int] = None
    strace_logical_operation_count: Optional[int] = None
    strace_syscalls_per_million_logical_ops: Optional[float] = None
    app_user_cpu_seconds: Optional[float] = None
    app_system_cpu_seconds: Optional[float] = None
    app_maxrss_kib: Optional[int] = None
    app_voluntary_ctx_switches: Optional[int] = None
    app_involuntary_ctx_switches: Optional[int] = None
    worker_user_cpu_seconds: Optional[float] = None
    worker_system_cpu_seconds: Optional[float] = None
    worker_maxrss_kib: Optional[int] = None
    worker_voluntary_ctx_switches: Optional[int] = None
    worker_involuntary_ctx_switches: Optional[int] = None
    app_network_tx_calls: Optional[int] = None
    app_network_rx_calls: Optional[int] = None
    app_network_tx_bytes: Optional[int] = None
    app_network_rx_bytes: Optional[int] = None
    worker_network_request_calls: Optional[int] = None
    worker_network_upload_bytes: Optional[int] = None
    flush_trigger_reason: Optional[str] = None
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
    file_dirty_pages: Optional[int] = None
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
    event_fsync_total: Optional[int] = None
    event_close_total: Optional[int] = None

    object_head_ok: Optional[int] = None
    object_range_get_ok: Optional[int] = None
    object_content_length: Optional[int] = None
    object_verify_mode: Optional[str] = None
    object_verify_error: Optional[str] = None
    barrier_semantics_ok: Optional[int] = None
    write_latency_samples: Optional[int] = None
    read_latency_samples: Optional[int] = None
    fsync_latency_samples: Optional[int] = None
    close_latency_samples: Optional[int] = None
    hdu_switch_latency_samples: Optional[int] = None
    update_seek_distance_samples: Optional[int] = None
    flush_interval_samples: Optional[int] = None
    write_p50_us: Optional[float] = None
    write_p95_us: Optional[float] = None
    write_p99_us: Optional[float] = None
    read_p50_us: Optional[float] = None
    read_p95_us: Optional[float] = None
    read_p99_us: Optional[float] = None
    fsync_p50_us: Optional[float] = None
    fsync_p95_us: Optional[float] = None
    fsync_p99_us: Optional[float] = None
    close_p50_us: Optional[float] = None
    close_p95_us: Optional[float] = None
    close_p99_us: Optional[float] = None
    hdu_switch_p50_us: Optional[float] = None
    hdu_switch_p95_us: Optional[float] = None
    hdu_switch_p99_us: Optional[float] = None
    write_size_p50_bytes: Optional[float] = None
    write_size_p95_bytes: Optional[float] = None
    write_size_p99_bytes: Optional[float] = None
    update_seek_distance_p50_bytes: Optional[float] = None
    update_seek_distance_p95_bytes: Optional[float] = None
    update_seek_distance_p99_bytes: Optional[float] = None
    flush_interval_ops_p50: Optional[float] = None
    flush_interval_ops_p95: Optional[float] = None
    flush_interval_ops_p99: Optional[float] = None


@dataclass(frozen=True)
class WorkerIsolation:
    shm_name: str
    shm_object_path: str
    env: Dict[str, str]


def default_run_id(ts: dt.datetime) -> str:
    return f"cfitsio-suite-{ts.strftime('%Y%m%dT%H%M%SZ')}"


def parse_backends(raw: str) -> List[str]:
    selected: List[str] = []
    seen = set()
    for token in raw.split(","):
        backend = token.strip()
        if not backend:
            continue
        if backend not in BACKENDS:
            raise argparse.ArgumentTypeError(
                f"Unsupported backend '{backend}'. Expected one of: {', '.join(BACKENDS)}"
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
        if workload not in WORKLOADS:
            raise argparse.ArgumentTypeError(
                f"Unsupported workload '{workload}'. Expected one of: {', '.join(WORKLOADS)}"
            )
        if workload not in seen:
            selected.append(workload)
            seen.add(workload)
    if not selected:
        raise argparse.ArgumentTypeError("At least one workload must be selected.")
    return selected


def parse_tachyon_experiment_lane(raw: str) -> str:
    lane = raw.strip()
    if lane not in SUPPORTED_TACHYON_EXPERIMENT_LANES:
        raise argparse.ArgumentTypeError(
            "Unsupported --tachyon-experiment-lane "
            f"'{raw}'. Expected one of: {', '.join(SUPPORTED_TACHYON_EXPERIMENT_LANES)}"
        )
    return lane


def format_bytes_label(value: int) -> str:
    for unit_bytes, unit_name in ((GIB_BYTES, "gb"), (MIB_BYTES, "mb"), (KIB_BYTES, "kb")):
        if value >= unit_bytes and value % unit_bytes == 0:
            return f"{value // unit_bytes}{unit_name}"
    return f"{value}b"


def case_sync_strategy(workload: str, flush_interval_ops: int) -> str:
    if workload != "create":
        return "n/a"
    return "close_only" if flush_interval_ops == 0 else "periodic_flush"


def build_case_id(
    profile: str,
    workload: str,
    image_bytes: int,
    block_bytes: int,
    header_update_interval_bytes: int,
    flush_interval_ops: int,
    update_bytes: int,
    update_count: int,
) -> str:
    return "_".join(
        [
            profile,
            workload,
            f"i{format_bytes_label(image_bytes)}",
            f"b{format_bytes_label(block_bytes)}",
            f"h{format_bytes_label(header_update_interval_bytes)}",
            f"f{flush_interval_ops}",
            f"u{format_bytes_label(update_bytes)}",
            f"n{update_count}",
        ]
    )


def build_case_config(
    profile: str,
    backend: str,
    workload: str,
    tachyon_experiment_lane: str,
    image_bytes: int,
    block_bytes: int,
    header_update_interval_bytes: int,
    flush_interval_ops: int,
    update_bytes: int,
    update_count: int,
    run_id: str,
    target_root: Optional[str],
) -> CaseConfig:
    case_id = build_case_id(
        profile=profile,
        workload=workload,
        image_bytes=image_bytes,
        block_bytes=block_bytes,
        header_update_interval_bytes=header_update_interval_bytes,
        flush_interval_ops=flush_interval_ops,
        update_bytes=update_bytes,
        update_count=update_count,
    )
    return CaseConfig(
        case_id=case_id,
        profile=profile,
        backend=backend,
        workload=workload,
        tachyon_experiment_lane=tachyon_experiment_lane,
        target_path=workload_target_path(backend, workload, run_id, case_id, target_root),
        image_bytes=image_bytes,
        block_bytes=block_bytes,
        header_update_interval_bytes=header_update_interval_bytes,
        flush_interval_ops=flush_interval_ops,
        update_bytes=update_bytes,
        update_count=update_count,
    )


def build_cases(
    backends: Sequence[str],
    workloads: Sequence[str],
    args: argparse.Namespace,
    run_id: str,
) -> List[CaseConfig]:
    cases: List[CaseConfig] = []
    workload_filter = set(workloads)

    def add_case(
        profile: str,
        workload: str,
        image_bytes: int,
        block_bytes: int,
        header_update_interval_bytes: int,
        flush_interval_ops: int,
        update_bytes: int,
        update_count: int,
    ) -> None:
        if workload not in workload_filter:
            return
        for backend in backends:
            cases.append(
                build_case_config(
                    profile=profile,
                    backend=backend,
                    workload=workload,
                    tachyon_experiment_lane=args.tachyon_experiment_lane,
                    image_bytes=image_bytes,
                    block_bytes=block_bytes,
                    header_update_interval_bytes=header_update_interval_bytes,
                    flush_interval_ops=flush_interval_ops,
                    update_bytes=update_bytes,
                    update_count=update_count,
                    run_id=run_id,
                    target_root=args.target_root,
                )
            )

    if args.matrix_profile == "single":
        for workload in workloads:
            add_case(
                profile="single",
                workload=workload,
                image_bytes=args.image_bytes,
                block_bytes=args.block_bytes,
                header_update_interval_bytes=args.header_update_interval_bytes,
                flush_interval_ops=args.flush_interval_ops,
                update_bytes=args.update_bytes,
                update_count=args.update_count,
            )
        return cases

    if args.matrix_profile == "w4_create_v2":
        for image_bytes in (256 * MIB_BYTES, 1 * GIB_BYTES, 4 * GIB_BYTES):
            for block_bytes in (4 * KIB_BYTES, 64 * KIB_BYTES, 1 * MIB_BYTES):
                for header_update_interval_bytes in (16 * MIB_BYTES, 64 * MIB_BYTES):
                    for sync_strategy in ("close_only", "periodic_flush"):
                        flush_interval_ops = 0
                        if sync_strategy == "periodic_flush":
                            flush_interval_ops = max(1, header_update_interval_bytes // block_bytes)
                        add_case(
                            profile="w4_create_v2",
                            workload="create",
                            image_bytes=image_bytes,
                            block_bytes=block_bytes,
                            header_update_interval_bytes=header_update_interval_bytes,
                            flush_interval_ops=flush_interval_ops,
                            update_bytes=args.update_bytes,
                            update_count=args.update_count,
                        )
        return cases

    if args.matrix_profile == "w4_update_v2":
        for image_bytes in (256 * MIB_BYTES, 1 * GIB_BYTES):
            for update_bytes in (64, 512, 4 * KIB_BYTES, 16 * KIB_BYTES):
                for update_count in (1000, 10000):
                    for flush_interval_ops in (100, 1000, 5000):
                        add_case(
                            profile="w4_update_v2",
                            workload="update",
                            image_bytes=image_bytes,
                            block_bytes=args.block_bytes,
                            header_update_interval_bytes=args.header_update_interval_bytes,
                            flush_interval_ops=flush_interval_ops,
                            update_bytes=update_bytes,
                            update_count=update_count,
                        )
        return cases

    if args.matrix_profile == "w4_smoke":
        add_case(
            profile="w4_smoke",
            workload="create",
            image_bytes=256 * MIB_BYTES,
            block_bytes=64 * KIB_BYTES,
            header_update_interval_bytes=16 * MIB_BYTES,
            flush_interval_ops=max(1, (16 * MIB_BYTES) // (64 * KIB_BYTES)),
            update_bytes=args.update_bytes,
            update_count=args.update_count,
        )
        add_case(
            profile="w4_smoke",
            workload="update",
            image_bytes=256 * MIB_BYTES,
            block_bytes=args.block_bytes,
            header_update_interval_bytes=args.header_update_interval_bytes,
            flush_interval_ops=100,
            update_bytes=4 * KIB_BYTES,
            update_count=1000,
        )
        return cases

    if args.matrix_profile == "paper_w4_create_v1":
        for image_bytes in (256 * MIB_BYTES, 1 * GIB_BYTES):
            for block_bytes in (64 * KIB_BYTES, 1 * MIB_BYTES):
                for header_update_interval_bytes in (16 * MIB_BYTES, 64 * MIB_BYTES):
                    flush_interval_ops = 0
                    add_case(
                        profile="paper_w4_create_v1",
                        workload="create",
                        image_bytes=image_bytes,
                        block_bytes=block_bytes,
                        header_update_interval_bytes=header_update_interval_bytes,
                        flush_interval_ops=flush_interval_ops,
                        update_bytes=args.update_bytes,
                        update_count=args.update_count,
                    )
        return cases

    if args.matrix_profile == "paper_w4_update_v1":
        for image_bytes in (256 * MIB_BYTES, 1 * GIB_BYTES):
            for update_bytes in (512, 4 * KIB_BYTES, 16 * KIB_BYTES):
                for flush_interval_ops in (100, 1000):
                    add_case(
                        profile="paper_w4_update_v1",
                        workload="update",
                        image_bytes=image_bytes,
                        block_bytes=args.block_bytes,
                        header_update_interval_bytes=args.header_update_interval_bytes,
                        flush_interval_ops=flush_interval_ops,
                        update_bytes=update_bytes,
                        update_count=10000,
                    )
        return cases

    raise ValueError(f"Unsupported matrix profile: {args.matrix_profile}")


def planned_cases(cases: Sequence[CaseConfig]) -> List[Dict[str, Any]]:
    return [
        {
            "case_id": case.case_id,
            "profile": case.profile,
            "backend": case.backend,
            "workload": case.workload,
            "tachyon_experiment_lane": case.tachyon_experiment_lane,
            "target_path": case.target_path,
            "image_bytes": case.image_bytes,
            "block_bytes": case.block_bytes,
            "header_update_interval_bytes": case.header_update_interval_bytes,
            "flush_interval_ops": case.flush_interval_ops,
            "update_bytes": case.update_bytes,
            "update_count": case.update_count,
            "sync_strategy": case_sync_strategy(case.workload, case.flush_interval_ops),
        }
        for case in cases
    ]


def default_target_root(backend: str) -> pathlib.Path:
    if backend == "native_posix":
        return pathlib.Path("/tmp")
    if backend in ("shm_only", "tachyon"):
        return pathlib.Path("/tachyon")
    raise ValueError(f"Unsupported backend: {backend}")


def workload_target_path(
    backend: str,
    workload: str,
    run_id: str,
    case_id: str,
    target_root: Optional[str] = None,
) -> str:
    root = pathlib.Path(target_root) if target_root else default_target_root(backend)
    filename = (
        f"tachyon_cfitsio_{sanitize_shm_token(run_id)}_"
        f"{sanitize_shm_token(f'{backend}_{workload}_{case_id}')}.fits"
    )
    return str(root / filename)


def backend_env(run_id: str, case: CaseConfig) -> Optional[Dict[str, str]]:
    isolation = build_worker_isolation(run_id, case)
    if isolation is None:
        return None
    return isolation.env


def case_log_stem(case: CaseConfig) -> str:
    return f"{case.backend}_{case.case_id}"


RETRYABLE_SHM_ONLY_UPDATE_APP_ERROR_MARKERS = (
    "exit_code=-7",
    "exit_code=-9",
)
RETRYABLE_SHM_ONLY_UPDATE_WORKER_ERROR_MARKER = "worker exited early with code -"
RETRYABLE_SHM_ONLY_UPDATE_LOG_MARKERS = (
    "READ_MISS unsupported without persistence",
    "Event READ_MISS pushed to RingBuffer",
)
MAX_SHM_ONLY_UPDATE_ATTEMPTS = 3


def file_contains_markers(path: pathlib.Path, markers: Sequence[str]) -> bool:
    try:
        content = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return any(marker in content for marker in markers)


def required_worker_shm_bytes() -> int:
    raw_value = os.environ.get("TACHYON_POOL_SIZE")
    if raw_value is None:
        return 1024 * 1024 * 1024
    try:
        parsed = int(raw_value)
    except ValueError:
        return 1024 * 1024 * 1024
    return parsed if parsed > 0 else 1024 * 1024 * 1024


def available_dev_shm_bytes() -> Optional[int]:
    try:
        stats = os.statvfs("/dev/shm")
    except OSError:
        return None
    return int(stats.f_bavail * stats.f_frsize)


def archive_case_attempt_logs(logs_dir: pathlib.Path, case: CaseConfig, attempt: int) -> None:
    stem = case_log_stem(case)
    for suffix in (
        "worker.log",
        "stdout.log",
        "stderr.log",
        "command.txt",
        "metrics.json",
        "strace_summary.log",
        "strace_detail.log",
        "events.jsonl",
    ):
        src = logs_dir / f"{stem}.{suffix}"
        if not src.exists():
            continue
        dst = logs_dir / f"{stem}.attempt{attempt}.{suffix}"
        shutil.copy2(src, dst)


def should_retry_shm_only_update_case(logs_dir: pathlib.Path, case: CaseConfig, row: ResultRow) -> bool:
    if row.status == "ok" or case.backend != "shm_only" or case.workload != "update":
        return False
    error = row.error or ""
    if RETRYABLE_SHM_ONLY_UPDATE_WORKER_ERROR_MARKER in error:
        return True
    if not any(marker in error for marker in RETRYABLE_SHM_ONLY_UPDATE_APP_ERROR_MARKERS):
        return False
    stem = case_log_stem(case)
    worker_log = logs_dir / f"{stem}.worker.log"
    stdout_log = logs_dir / f"{stem}.stdout.log"
    stderr_log = logs_dir / f"{stem}.stderr.log"
    return (
        file_contains_markers(worker_log, RETRYABLE_SHM_ONLY_UPDATE_LOG_MARKERS)
        or file_contains_markers(stdout_log, RETRYABLE_SHM_ONLY_UPDATE_LOG_MARKERS)
        or file_contains_markers(stderr_log, RETRYABLE_SHM_ONLY_UPDATE_LOG_MARKERS)
    )


def int_or_default(value: Optional[int], default: int) -> int:
    return default if value is None else value


def remove_if_exists(path: str) -> None:
    try:
        os.remove(path)
    except FileNotFoundError:
        pass
    except OSError:
        pass


def sanitize_shm_token(value: str) -> str:
    sanitized = re.sub(r"[^A-Za-z0-9]+", "_", value).strip("_")
    if not sanitized:
        return "cfitsio"
    return sanitized[:160].rstrip("_") or "cfitsio"


def build_worker_isolation(run_id: str, case: CaseConfig) -> Optional[WorkerIsolation]:
    if case.backend not in ("tachyon", "shm_only"):
        return None

    shm_name = f"tachyon_shm_pool_{sanitize_shm_token(f'{run_id}_{case_log_stem(case)}')}"
    env = os.environ.copy()
    env["TACHYON_SHM_NAME"] = shm_name
    if case.backend == "shm_only":
        env["TACHYON_PERSISTENCE_MODE"] = "shm_only"
    elif case.tachyon_experiment_lane != "baseline":
        if case.tachyon_experiment_lane == "sync_persist":
            env["TACHYON_EXPERIMENT_WRITEBACK_MODE"] = "sync_persist"
        elif case.tachyon_experiment_lane == "upload_done_ack":
            env["TACHYON_EXPERIMENT_CONFIRMATION_MODE"] = "upload_done_ack"
        elif case.tachyon_experiment_lane == "frontend_managed_off":
            env["TACHYON_EXPERIMENT_FRONTEND_MANAGED"] = "off"
            env["TACHYON_EXPERIMENT_FRONTEND_STAGE_ROOT"] = str(
                pathlib.Path("/tmp")
                / "tachyon_frontend_stage"
                / sanitize_shm_token(run_id)
                / sanitize_shm_token(case_log_stem(case))
            )
        else:
            raise ValueError(f"Unsupported tachyon experiment lane: {case.tachyon_experiment_lane}")
    return WorkerIsolation(
        shm_name=shm_name,
        shm_object_path=f"/dev/shm/{shm_name.lstrip('/')}",
        env=env,
    )


def cleanup_worker_isolation(isolation: WorkerIsolation) -> None:
    remove_if_exists(isolation.shm_object_path)
    stage_root = isolation.env.get("TACHYON_EXPERIMENT_FRONTEND_STAGE_ROOT", "").strip()
    if stage_root:
        shutil.rmtree(stage_root, ignore_errors=True)


def start_isolated_worker(
    repo_root: pathlib.Path,
    log_path: pathlib.Path,
    isolation: WorkerIsolation,
) -> subprocess.Popen:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_fp = log_path.open("w")
    proc = subprocess.Popen(
        [str(repo_root / "run_worker.sh")],
        cwd=str(repo_root),
        env=isolation.env,
        stdout=log_fp,
        stderr=subprocess.STDOUT,
        preexec_fn=os.setsid,
    )
    proc._tachyon_log_fp = log_fp  # type: ignore[attr-defined]
    time.sleep(1.0)
    return proc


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
        return {f"{prefix}_{name}": None for name in RUSAGE_FIELD_NAMES}
    return {
        f"{prefix}_user_cpu_seconds": rusage.user_cpu_seconds,
        f"{prefix}_system_cpu_seconds": rusage.system_cpu_seconds,
        f"{prefix}_maxrss_kib": rusage.maxrss_kib,
        f"{prefix}_voluntary_ctx_switches": rusage.voluntary_ctx_switches,
        f"{prefix}_involuntary_ctx_switches": rusage.involuntary_ctx_switches,
    }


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


def strace_category_count(summary: Optional[Dict[str, Any]], category: str) -> Optional[int]:
    if summary is None:
        return None

    candidates: List[Dict[str, Any]] = [summary]
    for key in (
        "syscall_category_counts",
        "syscall_categories",
        "category_counts",
        "categories",
        "classified_counts",
    ):
        nested = summary.get(key)
        if isinstance(nested, dict):
            candidates.append(nested)

    for candidate in candidates:
        for key in (f"strace_{category}_calls", f"{category}_count", category):
            value = candidate.get(key)
            if isinstance(value, dict):
                for nested_key in ("count", "calls", "total_calls"):
                    parsed = optional_int(value.get(nested_key))
                    if parsed is not None:
                        return parsed
                continue
            parsed = optional_int(value)
            if parsed is not None:
                return parsed
    return None


def strace_category_fields(summary: Optional[Dict[str, Any]]) -> Dict[str, Optional[int]]:
    return {
        f"strace_{category}_calls": strace_category_count(summary, category)
        for category in STRACE_CATEGORY_NAMES
    }


def optional_int_sum(values: Sequence[Optional[int]]) -> Optional[int]:
    parsed_values = [value for value in values if value is not None]
    if not parsed_values:
        return None
    return sum(parsed_values)


def enrich_strace_summary(
    summary: Optional[Dict[str, Any]],
    *,
    capture_source: str,
    capture_scope: str,
) -> Optional[Dict[str, Any]]:
    if summary is None:
        return None
    enriched = dict(summary)
    enriched["capture_source"] = capture_source
    enriched["capture_scope"] = capture_scope
    return enriched


def strace_detail_pid(groups: Dict[str, str]) -> str:
    return groups.get("pid_bracket") or groups.get("pid_plain") or "main"


def strace_detail_result_value(raw_result: str) -> Optional[int]:
    match = STRACE_DETAIL_RESULT_VALUE_RE.match(raw_result)
    if match is None:
        return None
    return optional_int(match.group("value"))


def strace_detail_first_arg(args: str) -> str:
    return args.split(",", 1)[0].strip()


def strace_detail_is_socket_fd(first_arg: str) -> bool:
    return bool(first_arg and STRACE_DETAIL_SOCKET_FD_RE.search(first_arg))


def classify_app_network_observation(syscall_name: str, args: str, result_value: Optional[int]) -> Dict[str, int]:
    observation = {field: 0 for field in APP_NETWORK_EVIDENCE_FIELD_NAMES}
    if result_value is None or result_value < 0:
        return observation

    first_arg = strace_detail_first_arg(args)
    if syscall_name in STRACE_DETAIL_NETWORK_TX_SYSCALLS:
        observation["app_network_tx_calls"] = 1
        if syscall_name != "sendmmsg":
            observation["app_network_tx_bytes"] = result_value
        return observation
    if syscall_name in STRACE_DETAIL_NETWORK_RX_SYSCALLS:
        observation["app_network_rx_calls"] = 1
        if syscall_name != "recvmmsg":
            observation["app_network_rx_bytes"] = result_value
        return observation
    if not strace_detail_is_socket_fd(first_arg):
        return observation
    if syscall_name in STRACE_DETAIL_SOCKET_WRITE_SYSCALLS:
        observation["app_network_tx_calls"] = 1
        observation["app_network_tx_bytes"] = result_value
    elif syscall_name in STRACE_DETAIL_SOCKET_READ_SYSCALLS:
        observation["app_network_rx_calls"] = 1
        observation["app_network_rx_bytes"] = result_value
    return observation


def parse_strace_detail_summary(path: pathlib.Path) -> Dict[str, Any]:
    summary: Dict[str, Any] = {
        "status": "missing",
        "path": str(path),
        "total_calls": None,
        "total_errors": None,
        "capture_source": "detail",
        "capture_scope": "q1_traced_syscalls",
    }
    for field in STRACE_CATEGORY_FIELD_NAMES:
        summary[field] = None
    for field in APP_NETWORK_EVIDENCE_FIELD_NAMES:
        summary[field] = None

    if not path.exists():
        return summary

    lines = [line.rstrip("\n") for line in path.read_text(errors="replace").splitlines() if line.strip()]
    if not lines:
        summary["status"] = "ok"
        summary["total_calls"] = 0
        summary["total_errors"] = 0
        for field in STRACE_CATEGORY_FIELD_NAMES:
            summary[field] = 0
        for field in APP_NETWORK_EVIDENCE_FIELD_NAMES:
            summary[field] = 0
        return summary

    syscall_counts: Dict[str, int] = {}
    total_errors = 0
    parsed_calls = 0
    app_network_totals = {field: 0 for field in APP_NETWORK_EVIDENCE_FIELD_NAMES}
    pending_syscalls: Dict[tuple[str, str], str] = {}

    def observe_syscall(syscall_name: str, args: str, raw_result: str, raw_line: str) -> None:
        nonlocal parsed_calls, total_errors
        parsed_calls += 1
        syscall_counts[syscall_name] = syscall_counts.get(syscall_name, 0) + 1
        if STRACE_DETAIL_ERROR_RE.search(raw_line):
            total_errors += 1
        observation = classify_app_network_observation(
            syscall_name,
            args,
            strace_detail_result_value(raw_result),
        )
        for field, value in observation.items():
            app_network_totals[field] += value

    for line in lines:
        complete_match = STRACE_DETAIL_COMPLETE_RE.match(line)
        if complete_match is not None:
            observe_syscall(
                complete_match.group("syscall"),
                complete_match.group("args"),
                complete_match.group("result"),
                line,
            )
            continue

        unfinished_match = STRACE_DETAIL_UNFINISHED_RE.match(line)
        if unfinished_match is not None:
            pending_syscalls[(
                strace_detail_pid(unfinished_match.groupdict(default="")),
                unfinished_match.group("syscall"),
            )] = unfinished_match.group("args")
            continue

        resumed_match = STRACE_DETAIL_RESUMED_RE.match(line)
        if resumed_match is None:
            if STRACE_DETAIL_LINE_RE.match(line) is None:
                continue
            continue

        resumed_tail = STRACE_DETAIL_RESUMED_RESULT_RE.match(resumed_match.group("tail"))
        if resumed_tail is None:
            continue
        syscall_name = resumed_match.group("syscall")
        observe_syscall(
            syscall_name,
            pending_syscalls.pop(
                (
                    strace_detail_pid(resumed_match.groupdict(default="")),
                    syscall_name,
                ),
                resumed_tail.group("args"),
            ),
            resumed_tail.group("result"),
            line,
        )

    summary["status"] = "ok" if parsed_calls > 0 else "unparsed"
    if parsed_calls <= 0:
        return summary

    summary["total_calls"] = parsed_calls
    summary["total_errors"] = total_errors
    category_totals = {field: 0 for field in STRACE_CATEGORY_FIELD_NAMES}
    for syscall_name, count in syscall_counts.items():
        category = STRACE_DETAIL_SYSCALL_TO_CATEGORY.get(syscall_name)
        if category is None:
            continue
        category_totals[f"strace_{category}_calls"] += count
    summary.update(category_totals)
    summary.update(app_network_totals)
    return summary


def derive_logical_operation_count(row: ResultRow) -> Optional[int]:
    if row.data_write_ops is not None and row.data_write_ops > 0:
        return row.data_write_ops
    if row.workload == "update":
        return row.update_count if row.update_count > 0 else None
    if row.workload == "create" and row.block_bytes > 0 and row.image_bytes > 0:
        return (row.image_bytes + row.block_bytes - 1) // row.block_bytes
    return None


def finalize_strace_evidence_row(row: ResultRow) -> ResultRow:
    if row.strace_capture_source == "detail" and row.strace_capture_status == "ok":
        for field in APP_NETWORK_EVIDENCE_FIELD_NAMES:
            if getattr(row, field) is None:
                setattr(row, field, 0)
    if row.strace_data_calls is None:
        row.strace_data_calls = optional_int_sum([row.strace_read_calls, row.strace_write_calls])
    if row.strace_metadata_calls is None:
        row.strace_metadata_calls = optional_int_sum(
            [row.strace_open_calls, row.strace_seek_calls, row.strace_fsync_calls, row.strace_close_calls]
        )
    if row.strace_classified_calls is None:
        row.strace_classified_calls = optional_int_sum(
            [
                row.strace_open_calls,
                row.strace_read_calls,
                row.strace_write_calls,
                row.strace_seek_calls,
                row.strace_fsync_calls,
                row.strace_close_calls,
                row.strace_network_calls,
            ]
        )
    if row.strace_other_calls is None and row.strace_total_calls is not None and row.strace_classified_calls is not None:
        row.strace_other_calls = max(0, row.strace_total_calls - row.strace_classified_calls)
    row.strace_logical_operation_count = derive_logical_operation_count(row)
    if row.strace_total_calls is not None and row.strace_logical_operation_count not in (None, 0):
        row.strace_syscalls_per_million_logical_ops = (
            float(row.strace_total_calls) * 1_000_000.0 / float(row.strace_logical_operation_count)
        )
    else:
        row.strace_syscalls_per_million_logical_ops = None
    return row


def strace_breakdown_summary(row: ResultRow) -> Optional[str]:
    parts: List[str] = []
    for field_name, label in (
        ("strace_open_calls", "open"),
        ("strace_read_calls", "read"),
        ("strace_write_calls", "write"),
        ("strace_seek_calls", "seek"),
        ("strace_fsync_calls", "fsync"),
        ("strace_close_calls", "close"),
        ("strace_network_calls", "network"),
        ("strace_other_calls", "other"),
    ):
        value = getattr(row, field_name)
        if value is None:
            continue
        parts.append(f"{label}={value}")
    return None if not parts else " ".join(parts)


def q1_evidence_row_summary(row: ResultRow) -> Dict[str, Any]:
    return {
        "case_id": row.case_id,
        "profile": row.profile,
        "backend": row.backend,
        "workload": row.workload,
        "mode": row.mode,
        "status": row.status,
        "strace_capture_status": row.strace_capture_status,
        "strace_capture_source": row.strace_capture_source,
        "strace_capture_scope": row.strace_capture_scope,
        "strace_total_calls": row.strace_total_calls,
        "strace_total_errors": row.strace_total_errors,
        "strace_classified_calls": row.strace_classified_calls,
        "strace_data_calls": row.strace_data_calls,
        "strace_metadata_calls": row.strace_metadata_calls,
        "strace_network_calls": row.strace_network_calls,
        "strace_other_calls": row.strace_other_calls,
        "strace_logical_operation_count": row.strace_logical_operation_count,
        "strace_syscalls_per_million_logical_ops": row.strace_syscalls_per_million_logical_ops,
        "strace_breakdown": strace_breakdown_summary(row),
        "elapsed_seconds": row.elapsed_seconds,
        "write_stage_seconds": row.write_stage_seconds,
        "verify_read_seconds": row.verify_read_seconds,
        "flush_seconds": row.flush_seconds,
        "close_seconds": row.close_seconds,
        "app_system_cpu_seconds": row.app_system_cpu_seconds,
        "app_network_tx_calls": row.app_network_tx_calls,
        "app_network_rx_calls": row.app_network_rx_calls,
        "app_network_tx_bytes": row.app_network_tx_bytes,
        "app_network_rx_bytes": row.app_network_rx_bytes,
        "worker_system_cpu_seconds": row.worker_system_cpu_seconds,
        "worker_network_request_calls": row.worker_network_request_calls,
        "worker_network_upload_bytes": row.worker_network_upload_bytes,
    }


def build_q1_evidence_summary(rows: Sequence[ResultRow]) -> Dict[str, Any]:
    return {
        "case_count": len(rows),
        "ok_case_count": sum(1 for row in rows if row.status == "ok"),
        "failed_case_count": sum(1 for row in rows if row.status == "failed"),
        "rows": [q1_evidence_row_summary(row) for row in rows],
    }


def build_aggregate_summary(
    artifacts: Any,
    mode: str,
    status: str,
    rows: Sequence[ResultRow],
) -> Dict[str, Any]:
    payload = build_aggregate_summary_payload(
        suite_name="cfitsio_suite",
        run_id=artifacts.run_id,
        mode=mode,
        status=status,
        warmup_runs=0,
        repeat=1,
        rows=rows,
        group_fields=AGGREGATE_GROUP_FIELDS,
        metric_fields=AGGREGATE_METRIC_FIELDS,
    )
    payload["q1_evidence_summary"] = build_q1_evidence_summary(rows)
    payload["summary_notes"] = {
        "strace_logical_operation_count": (
            "Uses measured data_write_ops when available; falls back to configured update_count for update mode "
            "and ceil(image_bytes/block_bytes) for create mode."
        ),
        "strace_capture_scope": {
            "summary": "all_syscalls",
            "detail": "q1_traced_syscalls",
        },
    }
    return payload


def strace_summary_fields(summary: Optional[Dict[str, Any]]) -> Dict[str, Optional[Any]]:
    if summary is None:
        return {
            "strace_capture_status": None,
            "strace_capture_source": None,
            "strace_capture_scope": None,
            "strace_total_calls": None,
            "strace_total_errors": None,
            "strace_data_calls": None,
            "strace_metadata_calls": None,
            "strace_classified_calls": None,
            "strace_other_calls": None,
            **{field: None for field in APP_NETWORK_EVIDENCE_FIELD_NAMES},
            **strace_category_fields(None),
        }
    category_fields = strace_category_fields(summary)
    total_calls = optional_int(summary.get("total_calls"))
    data_calls = optional_int_sum([category_fields.get("strace_read_calls"), category_fields.get("strace_write_calls")])
    metadata_calls = optional_int_sum(
        [
            category_fields.get("strace_open_calls"),
            category_fields.get("strace_seek_calls"),
            category_fields.get("strace_fsync_calls"),
            category_fields.get("strace_close_calls"),
        ]
    )
    classified_calls = optional_int_sum(list(category_fields.values()))
    return {
        "strace_capture_status": summary.get("status"),
        "strace_capture_source": summary.get("capture_source"),
        "strace_capture_scope": summary.get("capture_scope"),
        "strace_total_calls": total_calls,
        "strace_total_errors": optional_int(summary.get("total_errors")),
        "strace_data_calls": data_calls,
        "strace_metadata_calls": metadata_calls,
        "strace_classified_calls": classified_calls,
        "strace_other_calls": (
            None if total_calls is None or classified_calls is None else max(0, total_calls - classified_calls)
        ),
        **{field: optional_int(summary.get(field)) for field in APP_NETWORK_EVIDENCE_FIELD_NAMES},
        **category_fields,
    }


def default_worker_artifact_metrics(backend: str) -> Dict[str, Optional[Any]]:
    if backend == "native_posix":
        return {field: None for field in WORKER_ARTIFACT_FIELD_NAMES}
    return {
        "flush_trigger_reason": None,
        "object_putobject_calls": 0,
        "object_multipart_create_calls": 0,
        "object_upload_part_calls": 0,
        "object_complete_multipart_calls": 0,
        "object_abort_multipart_calls": 0,
        "logical_dirty_bytes": 0,
        "upload_bytes": 0,
        "write_amplification": 0.0,
        "worker_retry_events": 0,
        "worker_retry_max": 0,
        "pool_total_pages": 0,
        "pool_used_pages": 0,
        "pool_free_pages": 0,
        "file_dirty_pages": 0,
        "file_pinned_pages": 0,
        "mpu_queue_pending": 0,
        "mpu_queue_inflight": 0,
        "mpu_queue_pending_peak": 0,
        "mpu_queue_inflight_peak": 0,
        "backpressure_gate_state": None,
        "backpressure_high_pages": 0,
        "backpressure_low_pages": 0,
        "backpressure_notify_open_total": 0,
        "mpu_queue_depth_samples": 0,
        "mpu_queue_depth_sum": 0,
        "mpu_queue_depth_nonzero_samples": 0,
        "mpu_queue_depth_ge_2_samples": 0,
        "mpu_queue_depth_ge_4_samples": 0,
        "mpu_queue_depth_peak": 0,
        "backpressure_enter_throttled_total": 0,
        "backpressure_exit_throttled_total": 0,
        "backpressure_wait_wakeup_total": 0,
        "backpressure_wait_timeout_total": 0,
        "event_write_total": 0,
        "event_read_miss_total": 0,
        "event_fsync_total": 0,
        "event_close_total": 0,
    }



def default_barrier_object_metrics() -> Dict[str, Optional[Any]]:
    return {field: None for field in BARRIER_OBJECT_RESULT_FIELDS}


def apply_barrier_object_metrics(row: ResultRow, metrics: Dict[str, Optional[Any]]) -> ResultRow:
    for field in BARRIER_OBJECT_RESULT_FIELDS:
        setattr(row, field, metrics.get(field))
    return row


def verify_tachyon_object_barrier(repo_root: pathlib.Path, target_path: str) -> Dict[str, Optional[Any]]:
    metrics = default_barrier_object_metrics()
    if not target_path.startswith('/'):
        metrics['object_verify_mode'] = 'unsupported'
        metrics['object_verify_error'] = f'invalid_target_path:{target_path}'
        return metrics

    env = os.environ.copy()
    probe_path = pathlib.Path('/tmp') / f'tachyon_object_probe_{os.getpid()}_{time.time_ns()}.bin'
    env['TACHYON_VERIFY_OBJECT_KEY'] = target_path.lstrip('/')
    env['TACHYON_VERIFY_TMP'] = str(probe_path)
    env['TACHYON_VERIFY_RANGE_LAST'] = '4095'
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
  headers="$(curl -fsS -I "${endpoint}/${bucket}/${object_key}" 2>/dev/null | tr -d '
' || true)"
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
            if '=' not in line:
                continue
            key, value = line.split('=', 1)
            if key not in metrics:
                continue
            if key in ('object_head_ok', 'object_range_get_ok', 'object_content_length'):
                metrics[key] = optional_int(value)
            else:
                metrics[key] = value or None
        if proc.returncode == 31:
            metrics['object_verify_error'] = 'awscli_or_curl_missing'
            return metrics
        if proc.returncode != 0:
            detail = proc.stderr.strip() or proc.stdout.strip() or f'rc={proc.returncode}'
            metrics['object_verify_error'] = detail[-400:]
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
    if row.backend != 'tachyon':
        return row
    required = (row.object_head_ok, row.object_range_get_ok, row.reopen_ok, row.keyword_ok, row.data_ok)
    if any(value is None for value in required):
        row.barrier_semantics_ok = None
        return row
    row.barrier_semantics_ok = int(
        row.object_head_ok == 1 and
        row.object_range_get_ok == 1 and
        row.reopen_ok == 1 and
        row.keyword_ok == 1 and
        row.data_ok == 1
    )
    return row


def numeric_percentile(values: Sequence[float], q: float) -> Optional[float]:
    if not values:
        return None
    sorted_values = sorted(float(value) for value in values)
    if q <= 0.0:
        return sorted_values[0]
    if q >= 1.0:
        return sorted_values[-1]
    position = (len(sorted_values) - 1) * q
    low = int(position)
    high = min(low + 1, len(sorted_values) - 1)
    if low == high:
        return sorted_values[low]
    fraction = position - low
    return sorted_values[low] * (1.0 - fraction) + sorted_values[high] * fraction


def maybe_float_value(value: Any) -> Optional[float]:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def default_cfitsio_event_artifact_metrics() -> Dict[str, Optional[Any]]:
    return {
        "write_latency_samples": 0,
        "read_latency_samples": 0,
        "fsync_latency_samples": 0,
        "close_latency_samples": 0,
        "hdu_switch_latency_samples": 0,
        "update_seek_distance_samples": 0,
        "flush_interval_samples": 0,
        "write_p50_us": None,
        "write_p95_us": None,
        "write_p99_us": None,
        "read_p50_us": None,
        "read_p95_us": None,
        "read_p99_us": None,
        "fsync_p50_us": None,
        "fsync_p95_us": None,
        "fsync_p99_us": None,
        "close_p50_us": None,
        "close_p95_us": None,
        "close_p99_us": None,
        "hdu_switch_p50_us": None,
        "hdu_switch_p95_us": None,
        "hdu_switch_p99_us": None,
        "write_size_p50_bytes": None,
        "write_size_p95_bytes": None,
        "write_size_p99_bytes": None,
        "update_seek_distance_p50_bytes": None,
        "update_seek_distance_p95_bytes": None,
        "update_seek_distance_p99_bytes": None,
        "flush_interval_ops_p50": None,
        "flush_interval_ops_p95": None,
        "flush_interval_ops_p99": None,
    }


def apply_cfitsio_event_artifact_metrics(row: ResultRow, metrics: Dict[str, Optional[Any]]) -> ResultRow:
    for field in CFITSIO_EVENT_ARTIFACT_FIELD_NAMES:
        setattr(row, field, metrics.get(field))
    return row


def cfitsio_event_artifact_row_values(row: ResultRow) -> List[Any]:
    values: List[Any] = []
    for field in CFITSIO_EVENT_ARTIFACT_FIELD_NAMES:
        value = getattr(row, field)
        if value is None:
            values.append("")
        elif field.endswith("_samples"):
            values.append(str(value))
        else:
            values.append(f"{float(value):.3f}")
    return values


def parse_cfitsio_event_artifact_metrics(
    log_path: pathlib.Path,
    workload: str,
) -> Dict[str, Optional[Any]]:
    metrics = default_cfitsio_event_artifact_metrics()
    try:
        lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return metrics

    events: List[Dict[str, Any]] = []
    for line in lines:
        try:
            parsed = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            events.append(parsed)

    target_phase = "create" if workload == "create" else "update"
    write_latencies: List[float] = []
    read_latencies: List[float] = []
    fsync_latencies: List[float] = []
    close_latencies: List[float] = []
    hdu_switch_latencies: List[float] = []
    write_sizes: List[float] = []
    update_offsets: List[float] = []
    flush_intervals: List[float] = []
    last_flush_data_ops = 0.0

    for event in events:
        event_name = event.get("event")
        phase = event.get("phase")
        if event_name == "data_write" and phase == target_phase:
            latency = maybe_float_value(event.get("duration_us"))
            if latency is not None:
                write_latencies.append(latency)
            length_bytes = maybe_float_value(event.get("length_bytes"))
            if length_bytes is not None:
                write_sizes.append(length_bytes)
            if workload == "update":
                offset_bytes = maybe_float_value(event.get("offset_bytes"))
                if offset_bytes is not None:
                    update_offsets.append(offset_bytes)
        elif event_name == "data_read" and phase == "verify":
            latency = maybe_float_value(event.get("duration_us"))
            if latency is not None:
                read_latencies.append(latency)
        elif event_name == "fits_flush_file" and phase == target_phase:
            latency = maybe_float_value(event.get("duration_us"))
            if latency is not None:
                fsync_latencies.append(latency)
            data_write_ops = maybe_float_value(event.get("data_write_ops"))
            if data_write_ops is not None and data_write_ops >= last_flush_data_ops:
                delta = data_write_ops - last_flush_data_ops
                if delta > 0:
                    flush_intervals.append(delta)
                last_flush_data_ops = data_write_ops
        elif event_name == "fits_close_file" and phase == target_phase:
            latency = maybe_float_value(event.get("duration_us"))
            if latency is not None:
                close_latencies.append(latency)
        elif event_name == "hdu_switch" and phase == target_phase:
            latency = maybe_float_value(event.get("duration_us"))
            if latency is not None:
                hdu_switch_latencies.append(latency)

    update_seek_distances = [
        abs(current - previous)
        for previous, current in zip(update_offsets, update_offsets[1:])
    ]

    metrics["write_latency_samples"] = len(write_latencies)
    metrics["read_latency_samples"] = len(read_latencies)
    metrics["fsync_latency_samples"] = len(fsync_latencies)
    metrics["close_latency_samples"] = len(close_latencies)
    metrics["hdu_switch_latency_samples"] = len(hdu_switch_latencies)
    metrics["update_seek_distance_samples"] = len(update_seek_distances)
    metrics["flush_interval_samples"] = len(flush_intervals)

    metrics["write_p50_us"] = numeric_percentile(write_latencies, 0.50)
    metrics["write_p95_us"] = numeric_percentile(write_latencies, 0.95)
    metrics["write_p99_us"] = numeric_percentile(write_latencies, 0.99)
    metrics["read_p50_us"] = numeric_percentile(read_latencies, 0.50)
    metrics["read_p95_us"] = numeric_percentile(read_latencies, 0.95)
    metrics["read_p99_us"] = numeric_percentile(read_latencies, 0.99)
    metrics["fsync_p50_us"] = numeric_percentile(fsync_latencies, 0.50)
    metrics["fsync_p95_us"] = numeric_percentile(fsync_latencies, 0.95)
    metrics["fsync_p99_us"] = numeric_percentile(fsync_latencies, 0.99)
    metrics["close_p50_us"] = numeric_percentile(close_latencies, 0.50)
    metrics["close_p95_us"] = numeric_percentile(close_latencies, 0.95)
    metrics["close_p99_us"] = numeric_percentile(close_latencies, 0.99)
    metrics["hdu_switch_p50_us"] = numeric_percentile(hdu_switch_latencies, 0.50)
    metrics["hdu_switch_p95_us"] = numeric_percentile(hdu_switch_latencies, 0.95)
    metrics["hdu_switch_p99_us"] = numeric_percentile(hdu_switch_latencies, 0.99)
    metrics["write_size_p50_bytes"] = numeric_percentile(write_sizes, 0.50)
    metrics["write_size_p95_bytes"] = numeric_percentile(write_sizes, 0.95)
    metrics["write_size_p99_bytes"] = numeric_percentile(write_sizes, 0.99)
    metrics["update_seek_distance_p50_bytes"] = numeric_percentile(update_seek_distances, 0.50)
    metrics["update_seek_distance_p95_bytes"] = numeric_percentile(update_seek_distances, 0.95)
    metrics["update_seek_distance_p99_bytes"] = numeric_percentile(update_seek_distances, 0.99)
    metrics["flush_interval_ops_p50"] = numeric_percentile(flush_intervals, 0.50)
    metrics["flush_interval_ops_p95"] = numeric_percentile(flush_intervals, 0.95)
    metrics["flush_interval_ops_p99"] = numeric_percentile(flush_intervals, 0.99)
    return metrics


def apply_worker_artifact_metrics(row: ResultRow, metrics: Dict[str, Optional[Any]]) -> ResultRow:
    for field in WORKER_ARTIFACT_FIELD_NAMES:
        setattr(row, field, metrics.get(field))
    return row


def parse_worker_artifact_metrics(
    log_path: pathlib.Path,
    backend: str,
    logical_dirty_bytes_hint: Optional[int] = None,
) -> Dict[str, Optional[Any]]:
    metrics = default_worker_artifact_metrics(backend)
    if backend == "native_posix":
        return metrics

    try:
        lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return metrics

    bench_q3_lines = [line for line in lines if "bench_q3_v1" in line]
    if bench_q3_lines:
        reasons: List[str] = []
        for line in bench_q3_lines:
            parsed: Dict[str, str] = {}
            for token in line.split():
                if "=" not in token:
                    continue
                key, value = token.split("=", 1)
                parsed[key] = value.rstrip(",")
            reason = parsed.get("reason_tag")
            if reason and reason not in reasons:
                reasons.append(reason)
            metrics["object_putobject_calls"] = int(metrics["object_putobject_calls"] or 0) + int(parsed.get("put_object_requests", "0"))
            metrics["object_multipart_create_calls"] = int(metrics["object_multipart_create_calls"] or 0) + int(parsed.get("create_multipart_upload_requests", "0"))
            metrics["object_upload_part_calls"] = int(metrics["object_upload_part_calls"] or 0) + int(parsed.get("upload_part_requests", "0"))
            metrics["object_complete_multipart_calls"] = int(metrics["object_complete_multipart_calls"] or 0) + int(parsed.get("complete_multipart_upload_requests", "0"))
            metrics["object_abort_multipart_calls"] = int(metrics["object_abort_multipart_calls"] or 0) + int(parsed.get("abort_multipart_upload_requests", "0"))
            metrics["logical_dirty_bytes"] = int(metrics["logical_dirty_bytes"] or 0) + int(parsed.get("logical_dirty_bytes", "0"))
            metrics["upload_bytes"] = int(metrics["upload_bytes"] or 0) + int(parsed.get("upload_bytes", "0"))
            metrics["worker_retry_events"] = int(metrics["worker_retry_events"] or 0) + int(parsed.get("retries_triggered", "0"))
            metrics["worker_retry_max"] = max(int(metrics["worker_retry_max"] or 0), int(parsed.get("retry_max", "0")))
            for field in (
                "pool_total_pages",
                "pool_used_pages",
                "pool_free_pages",
                "mpu_queue_pending",
                "mpu_queue_inflight",
                "backpressure_high_pages",
                "backpressure_low_pages",
            ):
                parsed_value = optional_int(parsed.get(field))
                if parsed_value is not None:
                    metrics[field] = parsed_value
            for field in (
                "file_dirty_pages",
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
                "event_fsync_total",
                "event_close_total",
            ):
                parsed_value = optional_int(parsed.get(field))
                if parsed_value is not None:
                    metrics[field] = max(int(metrics[field] or 0), parsed_value)
            gate_state = parsed.get("backpressure_gate_state")
            if gate_state:
                metrics["backpressure_gate_state"] = gate_state

        logical_dirty_bytes = int(metrics["logical_dirty_bytes"] or 0)
        upload_bytes = int(metrics["upload_bytes"] or 0)
        metrics["flush_trigger_reason"] = ",".join(reasons) if reasons else None
        metrics["write_amplification"] = 0.0 if logical_dirty_bytes <= 0 else upload_bytes / logical_dirty_bytes
        return metrics

    last_reason: Optional[str] = None
    putobject_calls = 0
    create_failures = 0
    upload_part_failures = 0
    complete_failures = 0
    abort_failures = 0
    successful_upload_parts = 0
    saw_mpu_activity = False
    saw_successful_mpu_completion = False
    logical_dirty_bytes: Optional[int] = None
    upload_bytes: Optional[int] = None
    write_amplification: Optional[float] = None

    for line in lines:
        reason_match = WORKER_UPLOAD_REASON_RE.search(line)
        if reason_match is not None:
            last_reason = reason_match.group("reason")
        elif "[SPEAR][Evict] Emergency flush" in line:
            last_reason = "EMERGENCY_FLUSH"

        retry_match = WORKER_RETRY_OBS_RE.search(line)
        if retry_match is not None:
            retry_idx = optional_int(retry_match.group("retry_idx"))
            retry_max = optional_int(retry_match.group("retry_max"))
            if retry_idx is not None and retry_idx > 0:
                metrics["worker_retry_events"] = int(metrics["worker_retry_events"] or 0) + 1
            if retry_max is not None:
                metrics["worker_retry_max"] = max(int(metrics["worker_retry_max"] or 0), retry_max)

        syncing_match = WORKER_SYNCING_BYTES_RE.search(line)
        if syncing_match is not None:
            last_reason = syncing_match.group("reason")
            logical_dirty_bytes = int(syncing_match.group("bytes"))
            continue

        stats_match = WORKER_MPU_STATS_RE.search(line)
        if stats_match is not None:
            last_reason = stats_match.group("reason")
            successful_upload_parts += int(stats_match.group("successful_upload_parts"))
            logical_dirty_bytes = int(round(float(stats_match.group("logical_mib")) * MIB_BYTES))
            upload_bytes = int(round(float(stats_match.group("physical_mib")) * MIB_BYTES))
            write_amplification = float(stats_match.group("write_amp"))
            saw_mpu_activity = True
            saw_successful_mpu_completion = True
            continue

        if WORKER_PUTOBJECT_SUCCESS_RE.search(line) is not None:
            putobject_calls += 1
            continue
        if WORKER_PUTOBJECT_FAILURE_RE.search(line) is not None:
            putobject_calls += 1
            continue
        if "CreateMultipartUpload" in line and ("failed" in line or "blocked" in line):
            create_failures += 1
            saw_mpu_activity = True
            continue
        if "UploadPart" in line and ("failed" in line or "blocked" in line):
            upload_part_failures += 1
            saw_mpu_activity = True
            continue
        mpu_success_match = WORKER_MPU_SUCCESS_RE.search(line)
        if mpu_success_match is not None:
            saw_mpu_activity = True
            saw_successful_mpu_completion = True
            continue
        if "CompleteMultipartUpload" in line and ("failed" in line or "blocked" in line):
            complete_failures += 1
            saw_mpu_activity = True
            continue
        if "AbortMultipartUpload" in line and "failed" in line:
            abort_failures += 1
            saw_mpu_activity = True
            continue

    if last_reason is not None:
        metrics["flush_trigger_reason"] = last_reason

    if putobject_calls > 0:
        metrics["object_putobject_calls"] = putobject_calls

    if saw_mpu_activity:
        metrics["object_multipart_create_calls"] = max(1 if (successful_upload_parts > 0 or complete_failures > 0) else 0, create_failures)
        metrics["object_upload_part_calls"] = successful_upload_parts + upload_part_failures
        metrics["object_complete_multipart_calls"] = (1 if saw_successful_mpu_completion else 0) + complete_failures
        metrics["object_abort_multipart_calls"] = abort_failures

    if logical_dirty_bytes is not None:
        metrics["logical_dirty_bytes"] = logical_dirty_bytes
    elif logical_dirty_bytes_hint is not None:
        metrics["logical_dirty_bytes"] = logical_dirty_bytes_hint

    if upload_bytes is not None:
        metrics["upload_bytes"] = upload_bytes

    if write_amplification is not None:
        metrics["write_amplification"] = write_amplification
    elif metrics.get("logical_dirty_bytes") not in (None, 0) and metrics.get("upload_bytes") is not None:
        metrics["write_amplification"] = float(int(metrics["upload_bytes"] or 0)) / float(int(metrics["logical_dirty_bytes"] or 1))

    return metrics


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


def finalize_network_evidence_row(row: ResultRow) -> ResultRow:
    request_fields = (
        row.object_putobject_calls,
        row.object_multipart_create_calls,
        row.object_upload_part_calls,
        row.object_complete_multipart_calls,
        row.object_abort_multipart_calls,
    )
    if any(value is not None for value in request_fields):
        row.worker_network_request_calls = sum(int(value or 0) for value in request_fields)
    row.worker_network_upload_bytes = row.upload_bytes
    return row


def wait_process_with_rusage(proc: subprocess.Popen) -> tuple[int, Optional[ProcessRusage]]:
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

    returncode = proc.wait()
    return returncode, None


def run_cmd_with_rusage(
    cmd: Sequence[str],
    cwd: pathlib.Path,
    stdout_log: pathlib.Path,
    stderr_log: pathlib.Path,
    env: Optional[Dict[str, str]] = None,
) -> tuple[subprocess.CompletedProcess, Optional[ProcessRusage]]:
    stdout_log.parent.mkdir(parents=True, exist_ok=True)
    stderr_log.parent.mkdir(parents=True, exist_ok=True)
    with stdout_log.open("w") as stdout_fp, stderr_log.open("w") as stderr_fp:
        proc = subprocess.Popen(
            list(cmd),
            cwd=str(cwd),
            env=env,
            stdout=stdout_fp,
            stderr=stderr_fp,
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
        log_fp = getattr(proc, "_tachyon_log_fp", None)
        if log_fp is not None:
            try:
                log_fp.close()
            except Exception:
                pass


def result_columns() -> List[str]:
    columns = [
        "timestamp_utc",
        "case_id",
        "profile",
        "backend",
        "workload",
        "mode",
        "target_path",
        "image_bytes",
        "block_bytes",
        "header_update_interval_bytes",
        "flush_interval_ops",
        "update_bytes",
        "update_count",
        "seed",
        "reopen_wait_ms",
        "elapsed_seconds",
        "prepare_seconds",
        "write_stage_seconds",
        "verify_read_seconds",
        "flush_seconds",
        "close_seconds",
        "transfer_bytes",
        "logical_write_bytes",
        "application_write_throughput_mib_per_s",
        "write_stage_throughput_mib_per_s",
        "data_write_ops",
        "header_update_count",
        "flush_count",
        "hdu_switch_count",
        "verify_sample_count",
        *CFITSIO_EVENT_ARTIFACT_FIELD_NAMES,
        "reopen_ok",
        "keyword_ok",
        "data_ok",
        *BARRIER_OBJECT_RESULT_FIELDS,
        "strace_capture_status",
        "strace_capture_source",
        "strace_capture_scope",
        "strace_total_calls",
        "strace_total_errors",
        *STRACE_CATEGORY_FIELD_NAMES,
        "strace_data_calls",
        "strace_metadata_calls",
        "strace_classified_calls",
        "strace_other_calls",
        "strace_logical_operation_count",
        "strace_syscalls_per_million_logical_ops",
        *APP_NETWORK_EVIDENCE_FIELD_NAMES,
        *NETWORK_EVIDENCE_FIELD_NAMES,
        *WORKER_ARTIFACT_FIELD_NAMES,
        "status",
        "error",
    ]
    for prefix in ("app", "worker"):
        columns.extend(f"{prefix}_{name}" for name in RUSAGE_FIELD_NAMES)
    return columns


def row_to_csv(row: ResultRow) -> List[Any]:
    values = [
        row.timestamp_utc,
        row.case_id,
        row.profile,
        row.backend,
        row.workload,
        row.mode,
        row.target_path,
        row.image_bytes,
        row.block_bytes,
        row.header_update_interval_bytes,
        row.flush_interval_ops,
        row.update_bytes,
        row.update_count,
        row.seed,
        row.reopen_wait_ms,
        "" if row.elapsed_seconds is None else f"{row.elapsed_seconds:.6f}",
        "" if row.prepare_seconds is None else f"{row.prepare_seconds:.6f}",
        "" if row.write_stage_seconds is None else f"{row.write_stage_seconds:.6f}",
        "" if row.verify_read_seconds is None else f"{row.verify_read_seconds:.6f}",
        "" if row.flush_seconds is None else f"{row.flush_seconds:.6f}",
        "" if row.close_seconds is None else f"{row.close_seconds:.6f}",
        "" if row.transfer_bytes is None else str(row.transfer_bytes),
        "" if row.logical_write_bytes is None else str(row.logical_write_bytes),
        ""
        if row.application_write_throughput_mib_per_s is None
        else f"{row.application_write_throughput_mib_per_s:.6f}",
        ""
        if row.write_stage_throughput_mib_per_s is None
        else f"{row.write_stage_throughput_mib_per_s:.6f}",
        "" if row.data_write_ops is None else str(row.data_write_ops),
        "" if row.header_update_count is None else str(row.header_update_count),
        "" if row.flush_count is None else str(row.flush_count),
        "" if row.hdu_switch_count is None else str(row.hdu_switch_count),
        "" if row.verify_sample_count is None else str(row.verify_sample_count),
        *cfitsio_event_artifact_row_values(row),
        "" if row.reopen_ok is None else str(row.reopen_ok),
        "" if row.keyword_ok is None else str(row.keyword_ok),
        "" if row.data_ok is None else str(row.data_ok),
        "" if row.object_head_ok is None else str(row.object_head_ok),
        "" if row.object_range_get_ok is None else str(row.object_range_get_ok),
        "" if row.object_content_length is None else str(row.object_content_length),
        "" if row.object_verify_mode is None else row.object_verify_mode,
        "" if row.object_verify_error is None else row.object_verify_error,
        "" if row.barrier_semantics_ok is None else str(row.barrier_semantics_ok),
        "" if row.strace_capture_status is None else row.strace_capture_status,
        "" if row.strace_capture_source is None else row.strace_capture_source,
        "" if row.strace_capture_scope is None else row.strace_capture_scope,
        "" if row.strace_total_calls is None else str(row.strace_total_calls),
        "" if row.strace_total_errors is None else str(row.strace_total_errors),
        "" if row.strace_open_calls is None else str(row.strace_open_calls),
        "" if row.strace_read_calls is None else str(row.strace_read_calls),
        "" if row.strace_write_calls is None else str(row.strace_write_calls),
        "" if row.strace_seek_calls is None else str(row.strace_seek_calls),
        "" if row.strace_fsync_calls is None else str(row.strace_fsync_calls),
        "" if row.strace_close_calls is None else str(row.strace_close_calls),
        "" if row.strace_network_calls is None else str(row.strace_network_calls),
        "" if row.strace_data_calls is None else str(row.strace_data_calls),
        "" if row.strace_metadata_calls is None else str(row.strace_metadata_calls),
        "" if row.strace_classified_calls is None else str(row.strace_classified_calls),
        "" if row.strace_other_calls is None else str(row.strace_other_calls),
        "" if row.strace_logical_operation_count is None else str(row.strace_logical_operation_count),
        ""
        if row.strace_syscalls_per_million_logical_ops is None
        else f"{row.strace_syscalls_per_million_logical_ops:.6f}",
        "" if row.app_network_tx_calls is None else str(row.app_network_tx_calls),
        "" if row.app_network_rx_calls is None else str(row.app_network_rx_calls),
        "" if row.app_network_tx_bytes is None else str(row.app_network_tx_bytes),
        "" if row.app_network_rx_bytes is None else str(row.app_network_rx_bytes),
        "" if row.worker_network_request_calls is None else str(row.worker_network_request_calls),
        "" if row.worker_network_upload_bytes is None else str(row.worker_network_upload_bytes),
        "" if row.flush_trigger_reason is None else row.flush_trigger_reason,
        "" if row.object_putobject_calls is None else str(row.object_putobject_calls),
        ""
        if row.object_multipart_create_calls is None
        else str(row.object_multipart_create_calls),
        "" if row.object_upload_part_calls is None else str(row.object_upload_part_calls),
        ""
        if row.object_complete_multipart_calls is None
        else str(row.object_complete_multipart_calls),
        ""
        if row.object_abort_multipart_calls is None
        else str(row.object_abort_multipart_calls),
        "" if row.logical_dirty_bytes is None else str(row.logical_dirty_bytes),
        "" if row.upload_bytes is None else str(row.upload_bytes),
        "" if row.write_amplification is None else f"{row.write_amplification:.6f}",
        "" if row.worker_retry_events is None else str(row.worker_retry_events),
        "" if row.worker_retry_max is None else str(row.worker_retry_max),
        "" if row.pool_total_pages is None else str(row.pool_total_pages),
        "" if row.pool_used_pages is None else str(row.pool_used_pages),
        "" if row.pool_free_pages is None else str(row.pool_free_pages),
        "" if row.file_dirty_pages is None else str(row.file_dirty_pages),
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
        "" if row.event_fsync_total is None else str(row.event_fsync_total),
        "" if row.event_close_total is None else str(row.event_close_total),
        row.status,
        row.error,
    ]
    for prefix in ("app", "worker"):
        values.extend(
            [
                ""
                if getattr(row, f"{prefix}_user_cpu_seconds") is None
                else f"{getattr(row, f'{prefix}_user_cpu_seconds'):.6f}",
                ""
                if getattr(row, f"{prefix}_system_cpu_seconds") is None
                else f"{getattr(row, f'{prefix}_system_cpu_seconds'):.6f}",
                "" if getattr(row, f"{prefix}_maxrss_kib") is None else str(getattr(row, f"{prefix}_maxrss_kib")),
                ""
                if getattr(row, f"{prefix}_voluntary_ctx_switches") is None
                else str(getattr(row, f"{prefix}_voluntary_ctx_switches")),
                ""
                if getattr(row, f"{prefix}_involuntary_ctx_switches") is None
                else str(getattr(row, f"{prefix}_involuntary_ctx_switches")),
            ]
        )
    return values


def failed_row(
    timestamp: str,
    backend: str,
    workload: str,
    target_path: str,
    args: argparse.Namespace,
    error: str,
    case: Optional[CaseConfig] = None,
    elapsed_seconds: Optional[float] = None,
    strace_summary: Optional[Dict[str, Any]] = None,
) -> ResultRow:
    row = ResultRow(
        timestamp_utc=timestamp,
        case_id="<setup>" if case is None else case.case_id,
        profile=args.matrix_profile if case is None else case.profile,
        backend=backend,
        workload=workload,
        mode=workload,
        target_path=target_path,
        image_bytes=args.image_bytes if case is None else case.image_bytes,
        block_bytes=args.block_bytes if case is None else case.block_bytes,
        header_update_interval_bytes=(
            args.header_update_interval_bytes if case is None else case.header_update_interval_bytes
        ),
        flush_interval_ops=args.flush_interval_ops if case is None else case.flush_interval_ops,
        update_bytes=args.update_bytes if case is None else case.update_bytes,
        update_count=args.update_count if case is None else case.update_count,
        seed=args.seed,
        reopen_wait_ms=args.reopen_wait_ms,
        elapsed_seconds=elapsed_seconds,
        prepare_seconds=None,
        write_stage_seconds=None,
        verify_read_seconds=None,
        flush_seconds=None,
        close_seconds=None,
        transfer_bytes=None,
        logical_write_bytes=None,
        application_write_throughput_mib_per_s=None,
        write_stage_throughput_mib_per_s=None,
        data_write_ops=None,
        header_update_count=None,
        flush_count=None,
        hdu_switch_count=None,
        verify_sample_count=None,
        reopen_ok=None,
        keyword_ok=None,
        data_ok=None,
        **strace_summary_fields(strace_summary),
        status="failed",
        error=error,
    )
    return finalize_strace_evidence_row(row)


def result_row_from_parsed(
    timestamp: str,
    case: CaseConfig,
    args: argparse.Namespace,
    parsed: Dict[str, str],
    strace_summary: Optional[Dict[str, Any]],
) -> ResultRow:
    row = ResultRow(
        timestamp_utc=timestamp,
        case_id=case.case_id,
        profile=case.profile,
        backend=case.backend,
        workload=case.workload,
        mode=parsed.get("mode") or case.workload,
        target_path=case.target_path,
        image_bytes=int_or_default(parse_optional_int(parsed, "image_bytes"), case.image_bytes),
        block_bytes=int_or_default(parse_optional_int(parsed, "block_bytes"), case.block_bytes),
        header_update_interval_bytes=int_or_default(
            parse_optional_int(parsed, "header_update_interval_bytes"),
            case.header_update_interval_bytes,
        ),
        flush_interval_ops=int_or_default(parse_optional_int(parsed, "flush_interval_ops"), case.flush_interval_ops),
        update_bytes=int_or_default(parse_optional_int(parsed, "update_bytes"), case.update_bytes),
        update_count=int_or_default(parse_optional_int(parsed, "update_count"), case.update_count),
        seed=int_or_default(parse_optional_int(parsed, "seed"), args.seed),
        reopen_wait_ms=int_or_default(parse_optional_int(parsed, "reopen_wait_ms"), args.reopen_wait_ms),
        elapsed_seconds=parse_optional_float(parsed, "elapsed_seconds"),
        prepare_seconds=parse_optional_float(parsed, "prepare_seconds"),
        write_stage_seconds=parse_optional_float(parsed, "write_stage_seconds"),
        verify_read_seconds=parse_optional_float(parsed, "verify_read_seconds"),
        flush_seconds=parse_optional_float(parsed, "flush_seconds"),
        close_seconds=parse_optional_float(parsed, "close_seconds"),
        transfer_bytes=parse_optional_int(parsed, "transfer_bytes"),
        logical_write_bytes=parse_optional_int(parsed, "logical_write_bytes"),
        application_write_throughput_mib_per_s=parse_optional_float(
            parsed,
            "application_write_throughput_mib_per_s",
        ),
        write_stage_throughput_mib_per_s=parse_optional_float(
            parsed,
            "write_stage_throughput_mib_per_s",
        ),
        data_write_ops=parse_optional_int(parsed, "data_write_ops"),
        header_update_count=parse_optional_int(parsed, "header_update_count"),
        flush_count=parse_optional_int(parsed, "flush_count"),
        hdu_switch_count=parse_optional_int(parsed, "hdu_switch_count"),
        verify_sample_count=parse_optional_int(parsed, "verify_sample_count"),
        reopen_ok=parse_optional_int(parsed, "reopen_ok"),
        keyword_ok=parse_optional_int(parsed, "keyword_ok"),
        data_ok=parse_optional_int(parsed, "data_ok"),
        **strace_summary_fields(strace_summary),
        status="ok",
        error="",
    )
    return finalize_strace_evidence_row(row)


def run_single(
    repo_root: pathlib.Path,
    bench_bin: pathlib.Path,
    run_id: str,
    case: CaseConfig,
    args: argparse.Namespace,
    logs_dir: pathlib.Path,
) -> ResultRow:
    timestamp = utc_iso()
    target_path = case.target_path
    remove_if_exists(target_path)

    worker_proc: Optional[subprocess.Popen] = None
    isolation = build_worker_isolation(run_id, case)
    extra_env = backend_env(run_id, case)
    log_stem = case_log_stem(case)
    worker_log = logs_dir / f"{log_stem}.worker.log"
    stdout_log = logs_dir / f"{log_stem}.stdout.log"
    stderr_log = logs_dir / f"{log_stem}.stderr.log"
    command_log = logs_dir / f"{log_stem}.command.txt"
    metrics_log = logs_dir / f"{log_stem}.metrics.json"
    strace_log = logs_dir / f"{log_stem}.strace_summary.log"
    strace_detail_log = logs_dir / f"{log_stem}.strace_detail.log"
    event_log = logs_dir / f"{log_stem}.events.jsonl"
    strace_summary: Optional[Dict[str, Any]] = None
    app_rusage: Optional[ProcessRusage] = None
    worker_rusage: Optional[ProcessRusage] = None
    actual_cmd: Optional[List[str]] = None
    proc: Optional[subprocess.CompletedProcess] = None
    parsed: Optional[Dict[str, str]] = None
    elapsed_wall_seconds: Optional[float] = None
    row: Optional[ResultRow] = None

    try:
        demo_cmd = [
            str(bench_bin),
            "--mode",
            case.workload,
            "--path",
            target_path,
            "--image-bytes",
            str(case.image_bytes),
            "--block-bytes",
            str(case.block_bytes),
            "--header-update-interval-bytes",
            str(case.header_update_interval_bytes),
            "--flush-interval-ops",
            str(case.flush_interval_ops),
            "--update-bytes",
            str(case.update_bytes),
            "--update-count",
            str(case.update_count),
            "--seed",
            str(args.seed),
            "--reopen-wait-ms",
            str(args.reopen_wait_ms),
            "--event-log",
            str(event_log),
            "--overwrite",
        ]
        if case.backend in ("tachyon", "shm_only"):
            if isolation is None or extra_env is None:
                raise RuntimeError(f"missing worker isolation for backend {case.backend}")
            cleanup_worker_isolation(isolation)
            available_shm_bytes = available_dev_shm_bytes()
            required_shm_bytes = required_worker_shm_bytes()
            if available_shm_bytes is not None and available_shm_bytes < required_shm_bytes:
                row = failed_row(
                    timestamp,
                    case.backend,
                    case.workload,
                    target_path,
                    args,
                    f"/dev/shm insufficient: available={available_shm_bytes} required={required_shm_bytes}",
                    case=case,
                )
                return apply_process_rusage(row, app_rusage, worker_rusage)
            worker_proc = start_isolated_worker(repo_root, worker_log, isolation)
            if worker_proc.poll() is not None:
                row = failed_row(
                    timestamp,
                    case.backend,
                    case.workload,
                    target_path,
                    args,
                    f"worker exited early with code {worker_proc.returncode}",
                    case=case,
                )
                return apply_process_rusage(row, app_rusage, worker_rusage)
            cmd = [str(repo_root / "run_shim.sh"), *demo_cmd]
        else:
            cmd = demo_cmd

        actual_cmd = list(cmd)
        if args.capture_strace_detail:
            if shutil.which("strace") is None:
                raise RuntimeError("strace not found in PATH while --capture-strace-detail is enabled")
            actual_cmd = [
                "strace",
                "-f",
                "-ttt",
                "-T",
                "-yy",
                "-o",
                str(strace_detail_log),
                "-e",
                f"trace={STRACE_DETAIL_TRACE_SPEC}",
                "--",
                *actual_cmd,
            ]
        elif args.capture_strace_summary:
            if shutil.which("strace") is None:
                raise RuntimeError("strace not found in PATH while --capture-strace-summary is enabled")
            actual_cmd = ["strace", "-f", "-c", "-o", str(strace_log), "--", *actual_cmd]

        write_case_log(command_log, shell_join(actual_cmd) + "\n")
        started = time.monotonic()
        proc, app_rusage = run_cmd_with_rusage(
            actual_cmd,
            cwd=repo_root,
            env=extra_env,
            stdout_log=stdout_log,
            stderr_log=stderr_log,
        )
        elapsed_wall_seconds = time.monotonic() - started
        if args.capture_strace_summary:
            strace_summary = enrich_strace_summary(
                parse_strace_summary(strace_log),
                capture_source="summary",
                capture_scope="all_syscalls",
            )
        elif args.capture_strace_detail:
            strace_summary = parse_strace_detail_summary(strace_detail_log)

        parsed = parse_result_line(proc.stdout)

        if proc.returncode != 0:
            row = failed_row(
                timestamp,
                case.backend,
                case.workload,
                target_path,
                args,
                f"exit_code={proc.returncode}; stdout={proc.stdout[-400:]}; stderr={proc.stderr[-400:]}",
                case=case,
                elapsed_seconds=elapsed_wall_seconds,
                strace_summary=strace_summary,
            )
            return apply_process_rusage(row, app_rusage, worker_rusage)
        if not parsed:
            row = failed_row(
                timestamp,
                case.backend,
                case.workload,
                target_path,
                args,
                f"missing RESULT line; stdout={proc.stdout[-400:]}",
                case=case,
                elapsed_seconds=elapsed_wall_seconds,
                strace_summary=strace_summary,
            )
            return apply_process_rusage(row, app_rusage, worker_rusage)

        row = result_row_from_parsed(
            timestamp=timestamp,
            case=case,
            args=args,
            parsed=parsed,
            strace_summary=strace_summary,
        )

        if row.elapsed_seconds is None:
            row.elapsed_seconds = elapsed_wall_seconds
        if row.status == "ok" and case.backend == "tachyon":
            barrier_metrics = verify_tachyon_object_barrier(repo_root, target_path)
            apply_barrier_object_metrics(row, barrier_metrics)
            finalize_barrier_semantics(row)
            if row.barrier_semantics_ok == 0:
                detail = row.object_verify_error or 'object barrier verification failed'
                row.status = 'failed'
                row.error = f'barrier_semantics_failed: {detail}'
        return apply_process_rusage(row, app_rusage, worker_rusage)
    except Exception as exc:  # pylint: disable=broad-except
        row = failed_row(
            timestamp,
            case.backend,
            case.workload,
            target_path,
            args,
            str(exc),
            case=case,
            strace_summary=strace_summary,
        )
        return apply_process_rusage(row, app_rusage, worker_rusage)
    finally:
        if worker_proc is not None:
            worker_rusage = stop_worker_with_rusage(worker_proc)
            if row is not None:
                apply_process_rusage(row, app_rusage, worker_rusage)
        if isolation is not None:
            cleanup_worker_isolation(isolation)
        event_artifact_metrics = parse_cfitsio_event_artifact_metrics(event_log, case.workload)
        worker_artifact_metrics = parse_worker_artifact_metrics(
            worker_log,
            case.backend,
            logical_dirty_bytes_hint=(None if row is None else row.logical_write_bytes),
        )
        if row is not None:
            apply_cfitsio_event_artifact_metrics(row, event_artifact_metrics)
            apply_worker_artifact_metrics(row, worker_artifact_metrics)
            finalize_network_evidence_row(row)
            finalize_strace_evidence_row(row)
            finalize_barrier_semantics(row)
        write_json(
            metrics_log,
            {
                "case_id": case.case_id,
                "profile": case.profile,
                "backend": case.backend,
                "workload": case.workload,
                "command": actual_cmd,
                "returncode": None if proc is None else proc.returncode,
                "target_path": target_path,
                "event_log": str(event_log),
                "strace_detail_log": (str(strace_detail_log) if args.capture_strace_detail else None),
                "worker_shm_name": None if isolation is None else isolation.shm_name,
                "worker_shm_object_path": None if isolation is None else isolation.shm_object_path,
                "sync_strategy": case_sync_strategy(case.workload, case.flush_interval_ops),
                "config": {
                    "image_bytes": case.image_bytes,
                    "block_bytes": case.block_bytes,
                    "header_update_interval_bytes": case.header_update_interval_bytes,
                    "flush_interval_ops": case.flush_interval_ops,
                    "update_bytes": case.update_bytes,
                    "update_count": case.update_count,
                    "seed": args.seed,
                    "reopen_wait_ms": args.reopen_wait_ms,
                },
                "elapsed_wall_seconds": elapsed_wall_seconds,
                "parsed_result": parsed,
                "hdu_switch_count": None if parsed is None else parse_optional_int(parsed, "hdu_switch_count"),
                **{field: (None if row is None else getattr(row, field)) for field in CFITSIO_EVENT_ARTIFACT_FIELD_NAMES},
                **worker_artifact_metrics,
                **({field: (None if row is None else getattr(row, field)) for field in BARRIER_OBJECT_RESULT_FIELDS}),
                **strace_summary_fields(strace_summary),
                **{field: (None if row is None else getattr(row, field)) for field in STRACE_DERIVED_FIELD_NAMES},
                "strace_summary": strace_summary,
                **{field: (None if row is None else getattr(row, field)) for field in NETWORK_EVIDENCE_FIELD_NAMES},
                **process_rusage_fields("app", app_rusage),
                **process_rusage_fields("worker", worker_rusage),
            },
        )
        if args.cleanup_targets:
            remove_if_exists(target_path)


def build_dry_run_rows(
    cases: Sequence[CaseConfig],
    args: argparse.Namespace,
) -> List[ResultRow]:
    return [
        finalize_strace_evidence_row(ResultRow(
            timestamp_utc=utc_iso(),
            case_id=case.case_id,
            profile=case.profile,
            backend=case.backend,
            workload=case.workload,
            mode=case.workload,
            target_path=case.target_path,
            image_bytes=case.image_bytes,
            block_bytes=case.block_bytes,
            header_update_interval_bytes=case.header_update_interval_bytes,
            flush_interval_ops=case.flush_interval_ops,
            update_bytes=case.update_bytes,
            update_count=case.update_count,
            seed=args.seed,
            reopen_wait_ms=args.reopen_wait_ms,
            elapsed_seconds=None,
            prepare_seconds=None,
            write_stage_seconds=None,
            verify_read_seconds=None,
            flush_seconds=None,
            close_seconds=None,
            transfer_bytes=None,
            logical_write_bytes=None,
            application_write_throughput_mib_per_s=None,
            write_stage_throughput_mib_per_s=None,
            data_write_ops=None,
            header_update_count=None,
            flush_count=None,
            hdu_switch_count=None,
            verify_sample_count=None,
            reopen_ok=None,
            keyword_ok=None,
            data_ok=None,
            **strace_summary_fields(None),
            status="dry_run",
            error="",
        ))
        for case in cases
    ]


def write_csv(path: pathlib.Path, rows: List[ResultRow]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as fp:
        writer = csv.writer(fp)
        writer.writerow(result_columns())
        for row in rows:
            writer.writerow(row_to_csv(row))


def write_manifest(
    path: pathlib.Path,
    artifacts: Any,
    args: argparse.Namespace,
    bench_bin: pathlib.Path,
    mode: str,
    started_at: str,
    ended_at: str,
    status: str,
    exit_code: int,
    rows: List[ResultRow],
    cases: Sequence[CaseConfig],
    requested_backends: Sequence[str],
    requested_workloads: Sequence[str],
) -> None:
    actual_backends = list(dict.fromkeys(case.backend for case in cases))
    actual_workloads = list(dict.fromkeys(case.workload for case in cases))
    q1_evidence_summary = build_q1_evidence_summary(rows)
    write_json(
        path,
        {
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
            "bench_bin": str(bench_bin),
            "bench_bin_exists": bench_bin.exists(),
            "cfitsio_entry": "tests/integration/demo_cfitsio.cpp",
            "matrix_profile": args.matrix_profile,
            "requested_backends": list(requested_backends),
            "requested_workloads": list(requested_workloads),
            "backends": actual_backends,
            "workloads": actual_workloads,
            "image_bytes": args.image_bytes,
            "block_bytes": args.block_bytes,
            "header_update_interval_bytes": args.header_update_interval_bytes,
            "flush_interval_ops": args.flush_interval_ops,
            "update_bytes": args.update_bytes,
            "update_count": args.update_count,
            "seed": args.seed,
            "reopen_wait_ms": args.reopen_wait_ms,
            "capture_strace_summary": args.capture_strace_summary,
            "capture_strace_detail": args.capture_strace_detail,
            "cleanup_targets": args.cleanup_targets,
            "target_root": args.target_root,
            "result_columns": result_columns(),
            "planned_cases": planned_cases(cases),
            "total_cases": len(rows),
            "failed_cases": sum(1 for row in rows if row.status == "failed"),
            "q1_evidence_summary": q1_evidence_summary,
            "exit_code": exit_code,
        },
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Run W4 CFITSIO workload matrix and emit run-level artifacts "
            "(results.csv, manifest.json, decision.out, env_summary.json, logs/)."
        )
    )
    parser.add_argument(
        "--backends",
        type=parse_backends,
        default=list(BACKENDS),
        help="Comma-separated backend list to run. Defaults to native_posix,shm_only,tachyon.",
    )
    parser.add_argument(
        "--workloads",
        type=parse_workloads,
        default=list(WORKLOADS),
        help="Comma-separated workload list to run. Defaults to create,update.",
    )
    parser.add_argument(
        "--tachyon-experiment-lane",
        type=parse_tachyon_experiment_lane,
        default="baseline",
        help=(
            "Experimental-only Tachyon lane. One of: "
            f"{', '.join(SUPPORTED_TACHYON_EXPERIMENT_LANES)}."
        ),
    )
    parser.add_argument(
        "--matrix-profile",
        choices=MATRIX_PROFILES,
        default="single",
        help=(
            "Case expansion profile. `single` preserves the current behavior; "
            "`w4_create_v2`, `w4_update_v2`, and `w4_smoke` expand predefined parameter matrices."
        ),
    )
    parser.add_argument(
        "--image-bytes",
        type=int,
        default=64 * 1024 * 1024,
        help="Logical image size in bytes for the CFITSIO workload.",
    )
    parser.add_argument(
        "--block-bytes",
        type=int,
        default=64 * 1024,
        help="Chunk size used by the create workload.",
    )
    parser.add_argument(
        "--header-update-interval-bytes",
        type=int,
        default=16 * 1024 * 1024,
        help="How often to update header keywords during logical writes.",
    )
    parser.add_argument(
        "--flush-interval-ops",
        type=int,
        default=0,
        help="Issue one fits_flush_file every N logical write ops; 0 disables periodic flushes.",
    )
    parser.add_argument(
        "--update-bytes",
        type=int,
        default=4 * 1024,
        help="Per-update overwrite size used by the update workload.",
    )
    parser.add_argument(
        "--update-count",
        type=int,
        default=1024,
        help="How many overwrite operations the update workload performs.",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=20260309,
        help="Seed used to generate deterministic payloads and update offsets.",
    )
    parser.add_argument(
        "--reopen-wait-ms",
        type=int,
        default=0,
        help="Delay inserted between close(write) and reopen(read). Defaults to 0 for barrier verification.",
    )
    parser.add_argument(
        "--capture-strace-summary",
        action="store_true",
        help="Capture application-side syscall summary via `strace -f -c` and store it as a sidecar log/metric.",
    )
    parser.add_argument(
        "--capture-strace-detail",
        action="store_true",
        help="Capture raw syscall traces via `strace -f -ttt -T` for W4 syscall-level evidence.",
    )
    parser.add_argument(
        "--bench-bin",
        default="build/tests/demo_cfitsio",
        help="Path to the CFITSIO benchmark binary.",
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
        "--target-root",
        help=(
            "Optional root directory/prefix for generated target FITS files. "
            "When omitted, the suite uses a run-unique default path."
        ),
    )
    parser.add_argument(
        "--cleanup-targets",
        action="store_true",
        help="Delete each case target FITS file after the case finishes.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Create the run artifact contract without executing the benchmark binary or tachyon_worker.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    repo_root = pathlib.Path(__file__).resolve().parents[2]
    if args.target_root:
        args.target_root = str(resolve_path(repo_root, args.target_root))

    if args.capture_strace_summary and args.capture_strace_detail:
        print("Error: --capture-strace-summary and --capture-strace-detail are mutually exclusive", file=sys.stderr)
        return 1

    if args.image_bytes <= 0:
        print("Error: --image-bytes must be > 0", file=sys.stderr)
        return 1
    if args.block_bytes <= 0:
        print("Error: --block-bytes must be > 0", file=sys.stderr)
        return 1
    if args.header_update_interval_bytes < 0:
        print("Error: --header-update-interval-bytes must be >= 0", file=sys.stderr)
        return 1
    if args.flush_interval_ops < 0:
        print("Error: --flush-interval-ops must be >= 0", file=sys.stderr)
        return 1
    if args.update_bytes <= 0:
        print("Error: --update-bytes must be > 0", file=sys.stderr)
        return 1
    if args.update_count <= 0:
        print("Error: --update-count must be > 0", file=sys.stderr)
        return 1
    if args.reopen_wait_ms < 0:
        print("Error: --reopen-wait-ms must be >= 0", file=sys.stderr)
        return 1

    started_at_dt = utc_now()
    run_id = args.run_id or default_run_id(started_at_dt)
    artifacts = build_artifacts(repo_root, args, run_id)
    bench_bin = resolve_path(repo_root, args.bench_bin)
    mode = "DRY_RUN" if args.dry_run else "EXECUTION"
    selected_backends = list(args.backends)
    selected_workloads = list(args.workloads)
    selected_cases = build_cases(selected_backends, selected_workloads, args, artifacts.run_id)

    ensure_run_layout(artifacts)
    write_env_summary(artifacts.env_summary_path, args, repo_root, artifacts, mode)

    rows: List[ResultRow] = []
    status = "FAILED"
    exit_code = 1

    try:
        if not selected_cases:
            print(
                "Error: no planned cases for the selected --matrix-profile/--workloads combination",
                file=sys.stderr,
            )
            status = "FAILED"
            exit_code = 1
        elif args.dry_run:
            rows = build_dry_run_rows(selected_cases, args)
            plan_log = artifacts.logs_dir / "dry_run_plan.log"
            plan_lines = [
                f"run_id={artifacts.run_id}",
                f"mode={mode}",
                f"matrix_profile={args.matrix_profile}",
                f"planned_case_count={len(selected_cases)}",
                f"bench_bin={bench_bin}",
                f"image_bytes={args.image_bytes}",
                f"block_bytes={args.block_bytes}",
                f"header_update_interval_bytes={args.header_update_interval_bytes}",
                f"flush_interval_ops={args.flush_interval_ops}",
                f"update_bytes={args.update_bytes}",
                f"update_count={args.update_count}",
                f"seed={args.seed}",
                f"reopen_wait_ms={args.reopen_wait_ms}",
                f"capture_strace_summary={int(args.capture_strace_summary)}",
                f"capture_strace_detail={int(args.capture_strace_detail)}",
                f"cleanup_targets={int(args.cleanup_targets)}",
            ]
            plan_lines.extend(
                "planned_case "
                f"case_id={case['case_id']} profile={case['profile']} backend={case['backend']} "
                f"workload={case['workload']} image_bytes={case['image_bytes']} block_bytes={case['block_bytes']} "
                f"header_update_interval_bytes={case['header_update_interval_bytes']} "
                f"flush_interval_ops={case['flush_interval_ops']} update_bytes={case['update_bytes']} "
                f"update_count={case['update_count']} sync_strategy={case['sync_strategy']} "
                f"target_path={case['target_path']}"
                for case in planned_cases(selected_cases)
            )
            write_case_log(plan_log, "\n".join(plan_lines) + "\n")
            print(
                f"[dry-run] profile={args.matrix_profile} planned_cases={len(selected_cases)} "
                f"run_id={artifacts.run_id} output_dir={artifacts.output_dir}"
            )
            status = "DRY_RUN_READY"
            exit_code = 0
        else:
            if not bench_bin.exists():
                print(f"Error: benchmark binary not found: {bench_bin}", file=sys.stderr)
                rows = [
                    failed_row(
                        timestamp=utc_iso(),
                        backend="<setup>",
                        workload="<setup>",
                        target_path="<setup>",
                        args=args,
                        error=f"benchmark binary not found: {bench_bin}",
                    )
                ]
                status = "FAILED"
                exit_code = 1
            else:
                for case in selected_cases:
                    print(
                        f"[run] case_id={case.case_id} profile={case.profile} backend={case.backend} "
                        f"workload={case.workload} image_bytes={case.image_bytes} block_bytes={case.block_bytes} "
                        f"update_bytes={case.update_bytes} update_count={case.update_count} "
                        f"flush_interval_ops={case.flush_interval_ops}"
                    )
                    row = run_single(
                        repo_root=repo_root,
                        bench_bin=bench_bin,
                        run_id=artifacts.run_id,
                        case=case,
                        args=args,
                        logs_dir=artifacts.logs_dir,
                    )
                    attempt = 1
                    while attempt < MAX_SHM_ONLY_UPDATE_ATTEMPTS and should_retry_shm_only_update_case(artifacts.logs_dir, case, row):
                        archive_case_attempt_logs(artifacts.logs_dir, case, attempt)
                        print(
                            f"[retry] case_id={case.case_id} backend={case.backend} workload={case.workload} "
                            f"attempt={attempt + 1}/{MAX_SHM_ONLY_UPDATE_ATTEMPTS} reason={row.error}",
                            file=sys.stderr,
                        )
                        attempt += 1
                        row = run_single(
                            repo_root=repo_root,
                            bench_bin=bench_bin,
                            run_id=artifacts.run_id,
                            case=case,
                            args=args,
                            logs_dir=artifacts.logs_dir,
                        )
                    rows.append(row)
                    if row.status == "ok":
                        elapsed_seconds = 0.0 if row.elapsed_seconds is None else row.elapsed_seconds
                        close_seconds = 0.0 if row.close_seconds is None else row.close_seconds
                        print(
                            f"[ok] case_id={case.case_id} backend={case.backend} workload={case.workload} "
                            f"elapsed={elapsed_seconds:.3f}s close={close_seconds:.6f}s flushes={row.flush_count}"
                        )
                    else:
                        print(
                            f"[failed] case_id={case.case_id} backend={case.backend} "
                            f"workload={case.workload} error={row.error}",
                            file=sys.stderr,
                        )

                failed_rows = [row for row in rows if row.status != "ok"]
                status = "FAILED" if failed_rows else "SUCCESS"
                exit_code = 2 if failed_rows else 0
    finally:
        ended_at = utc_iso()
        write_csv(artifacts.result_csv, rows)
        write_json(
            artifacts.aggregate_summary_path,
            build_aggregate_summary(
                artifacts=artifacts,
                mode=mode,
                status=status,
                rows=rows,
            ),
        )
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
            selected_cases,
            selected_backends,
            selected_workloads,
        )
        write_decision(
            artifacts.decision_path,
            artifacts,
            total_cases=len(rows),
            failed_cases=sum(1 for row in rows if row.status == "failed"),
            mode=mode,
            status=status,
            warmup_runs=0,
            repeat=1,
        )

    print(f"Results written to: {artifacts.result_csv}")
    print(f"Aggregate summary written to: {artifacts.aggregate_summary_path}")
    print(f"Manifest written to: {artifacts.manifest_path}")
    print(f"Decision written to: {artifacts.decision_path}")
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
