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
import threading
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

from runtime_telemetry import (
    RecoverStatsSampler,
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
from run_thesis_final_suite import (
    DEFAULT_REPEAT,
    DEFAULT_WARMUP_RUNS,
    ProtocolSample,
    apply_protocol_sample,
    build_artifacts,
    build_aggregate_summary_payload,
    build_protocol_samples,
    ensure_run_layout,
    format_aggregate_summary_lines,
    parse_optional_float,
    parse_optional_int,
    parse_result_line,
    parse_strace_summary,
    resolve_path,
    shell_join,
    start_worker,
    utc_iso,
    utc_now,
    write_case_log,
    write_env_summary,
    write_json,
)


WORKLOADS = ("pipeline_transform",)
BACKENDS = ("native_posix", "shm_only", "tachyon")
MIB_BYTES = 1024 * 1024
DEFAULT_IMAGE_WIDTH = 16384
DEFAULT_IMAGE_HEIGHT = 8192
DEFAULT_FLUSH_INTERVAL_ROWS = 0
DEFAULT_LOCAL_DISK_ROOT = pathlib.Path("/var/tmp")
WORKER_ARTIFACT_FIELD_NAMES = (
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


@dataclass
class CasePaths:
    baseline_source_path: str
    target_source_path: str
    target_transformed_path: str

    @property
    def source_path(self) -> str:
        return self.baseline_source_path

    @property
    def transformed_path(self) -> str:
        return self.target_transformed_path


@dataclass(frozen=True)
class CaseIsolation:
    shm_name: str
    shm_object_path: str
    env: Dict[str, str]


@dataclass
class ResultRow:
    timestamp_utc: str
    backend: str
    workload: str
    mode: str
    baseline_source_path: str
    target_source_path: str
    target_transformed_path: str
    width: Optional[int]
    height: Optional[int]
    flush_interval_rows: Optional[int]
    result_parser: str
    elapsed_seconds: Optional[float]
    write_seconds: Optional[float]
    read_transform_seconds: Optional[float]
    source_read_seconds: Optional[float]
    transform_compute_seconds: Optional[float]
    transform_write_seconds: Optional[float]
    verify_seconds: Optional[float]
    flush_seconds: Optional[float]
    close_seconds: Optional[float]
    source_create_close_seconds: Optional[float]
    source_read_close_seconds: Optional[float]
    transform_close_seconds: Optional[float]
    verify_close_seconds: Optional[float]
    source_write_ops: Optional[int]
    source_read_ops: Optional[int]
    transform_write_ops: Optional[int]
    verify_read_ops: Optional[int]
    source_write_avg_us: Optional[float]
    source_write_p50_us: Optional[float]
    source_write_p95_us: Optional[float]
    source_write_p99_us: Optional[float]
    source_read_avg_us: Optional[float]
    source_read_p50_us: Optional[float]
    source_read_p95_us: Optional[float]
    source_read_p99_us: Optional[float]
    transform_write_avg_us: Optional[float]
    transform_write_p50_us: Optional[float]
    transform_write_p95_us: Optional[float]
    transform_write_p99_us: Optional[float]
    verify_read_avg_us: Optional[float]
    verify_read_p50_us: Optional[float]
    verify_read_p95_us: Optional[float]
    verify_read_p99_us: Optional[float]
    write_avg_latency_us: Optional[float]
    write_p50_latency_us: Optional[float]
    write_p95_latency_us: Optional[float]
    write_p99_latency_us: Optional[float]
    read_avg_latency_us: Optional[float]
    read_p50_latency_us: Optional[float]
    read_p95_latency_us: Optional[float]
    read_p99_latency_us: Optional[float]
    sync_wait_seconds: Optional[float]
    image_bytes: Optional[int]
    transfer_bytes: Optional[int]
    logical_write_bytes: Optional[int]
    throughput_mib_per_s: Optional[float]
    image_mib: Optional[float]
    checksum: Optional[int]
    verify_checksum: Optional[int]
    flush_count: Optional[int]
    source_reopen_ok: Optional[int]
    transformed_reopen_ok: Optional[int]
    data_ok: Optional[int]
    relative_speedup: Optional[float]
    app_user_cpu_seconds: Optional[float]
    app_system_cpu_seconds: Optional[float]
    app_maxrss_kib: Optional[int]
    app_voluntary_ctx_switches: Optional[int]
    app_involuntary_ctx_switches: Optional[int]
    worker_user_cpu_seconds: Optional[float]
    worker_system_cpu_seconds: Optional[float]
    worker_maxrss_kib: Optional[int]
    worker_voluntary_ctx_switches: Optional[int]
    worker_involuntary_ctx_switches: Optional[int]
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
    object_head_ok: Optional[int] = None
    object_range_get_ok: Optional[int] = None
    object_content_length: Optional[int] = None
    object_verify_mode: Optional[str] = None
    object_verify_error: Optional[str] = None
    barrier_semantics_ok: Optional[int] = None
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
    event_fsync_total: Optional[int] = None
    event_close_total: Optional[int] = None
    worker_network_request_calls: Optional[int] = None
    worker_network_upload_bytes: Optional[int] = None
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


def default_run_id(ts: dt.datetime) -> str:
    return f"fits-real-world-suite-{ts.strftime('%Y%m%dT%H%M%SZ')}"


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


def default_target_root(backend: str) -> pathlib.Path:
    if backend == "native_posix":
        return DEFAULT_LOCAL_DISK_ROOT
    if backend in ("shm_only", "tachyon"):
        return pathlib.Path("/tachyon")
    raise ValueError(f"Unsupported backend: {backend}")


def case_paths(
    backend: str,
    workload: str,
    run_id: str,
    target_root: Optional[str] = None,
    baseline_source_root: Optional[str] = None,
) -> CasePaths:
    isolation_token = sanitize_isolation_token(f"{run_id}_{workload}_{backend}")
    source_root = pathlib.Path(baseline_source_root) if baseline_source_root else DEFAULT_LOCAL_DISK_ROOT
    baseline_source_path = str(source_root / f"fits_real_world_{isolation_token}_baseline.fits")
    root = pathlib.Path(target_root) if target_root else default_target_root(backend)
    target_name = f"fits_real_world_{sanitize_isolation_token(run_id)}_{workload}_{backend}.fits"
    target_source_path = str(root / target_name)
    return CasePaths(
        baseline_source_path=baseline_source_path,
        target_source_path=target_source_path,
        target_transformed_path=f"{target_source_path}.xform.fits",
    )


def sanitize_isolation_token(value: str) -> str:
    token = re.sub(r"[^A-Za-z0-9]+", "_", value).strip("_")
    return token or "default"


def build_case_shm_name(run_id: str, backend: str, workload: str) -> str:
    run_token = sanitize_isolation_token(run_id)
    case_token = sanitize_isolation_token(case_label(backend, workload))
    return f"tachyon_shm_pool_{run_token}_{case_token}"


def build_case_manifest_journal_path(shm_name: str) -> str:
    return str(pathlib.Path("/var/tmp") / f"tachyon_manifest_journal_{sanitize_isolation_token(shm_name)}.bin")


def build_case_isolation(
    run_id: str,
    backend: str,
    workload: str,
) -> Optional[CaseIsolation]:
    if backend not in ("shm_only", "tachyon"):
        return None
    env = os.environ.copy()
    env["TACHYON_PERSISTENCE_MODE"] = "shm_only"
    if backend != "shm_only":
        env.pop("TACHYON_PERSISTENCE_MODE", None)
    shm_name = build_case_shm_name(run_id, backend, workload)
    env["TACHYON_SHM_NAME"] = shm_name
    env["TACHYON_MANIFEST_JOURNAL_PATH"] = env.get(
        "TACHYON_MANIFEST_JOURNAL_PATH",
        build_case_manifest_journal_path(shm_name),
    )
    return CaseIsolation(
        shm_name=shm_name,
        shm_object_path=f"/dev/shm/{shm_name.lstrip('/')}",
        env=env,
    )


def cleanup_case_isolation(repo_root: pathlib.Path, isolation: Optional[CaseIsolation]) -> None:
    if isolation is None:
        return
    subprocess.run(
        ["rm", "-f", isolation.shm_object_path],
        cwd=str(repo_root),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    journal_path = isolation.env.get("TACHYON_MANIFEST_JOURNAL_PATH")
    if journal_path:
        subprocess.run(
            ["rm", "-f", journal_path, f"{journal_path}.payload"],
            cwd=str(repo_root),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )

def start_isolated_worker(
    repo_root: pathlib.Path,
    log_path: pathlib.Path,
    isolation: Optional[CaseIsolation],
    worker_capture: Optional[WorkerTelemetryCapture] = None,
) -> subprocess.Popen:
    env = None if isolation is None else isolation.env
    return start_worker(repo_root, log_path, env=env, worker_capture=worker_capture)


def planned_cases(
    backends: Sequence[str],
    workloads: Sequence[str],
    run_id: str,
    target_root: Optional[str],
    baseline_source_root: Optional[str],
) -> List[Dict[str, str]]:
    cases: List[Dict[str, str]] = []
    for workload in workloads:
        for backend in backends:
            paths = case_paths(backend, workload, run_id, target_root, baseline_source_root)
            cases.append(
                {
                    "backend": backend,
                    "workload": workload,
                    "label": case_label(backend, workload),
                    "baseline_source_path": paths.baseline_source_path,
                    "target_source_path": paths.target_source_path,
                    "target_transformed_path": paths.target_transformed_path,
                    "source_path": paths.source_path,
                    "transformed_path": paths.transformed_path,
                }
            )
    return cases


def case_log_stem(
    backend: str,
    workload: str,
    sample: Optional[ProtocolSample] = None,
) -> str:
    stem = f"{backend}_{workload}"
    if sample is None:
        return stem
    return f"{stem}__{sample.label}"


def case_label(backend: str, workload: str) -> str:
    return case_log_stem(backend, workload)


def remove_if_exists(path: str) -> None:
    try:
        os.remove(path)
    except FileNotFoundError:
        pass
    except OSError:
        pass


def is_tachyon_intercept_path(path: str) -> bool:
    prefix = os.environ.get("TACHYON_PREFIX", "/tachyon/")
    return bool(path) and path.startswith(prefix)


def ensure_local_parent_dir(path: str) -> None:
    if not path or is_tachyon_intercept_path(path):
        return
    pathlib.Path(path).parent.mkdir(parents=True, exist_ok=True)


def cleanup_case_targets(paths: CasePaths) -> None:
    remove_if_exists(paths.baseline_source_path)
    remove_if_exists(paths.target_source_path)
    remove_if_exists(paths.target_transformed_path)


def normalize_maxrss_kib(value: int) -> int:
    if sys.platform == "darwin":
        return int(value / 1024)
    return int(value)


def rusage_to_metrics(rusage: Optional[resource.struct_rusage]) -> Optional[Dict[str, Any]]:
    if rusage is None:
        return None
    return {
        "user_cpu_seconds": round(float(rusage.ru_utime), 6),
        "system_cpu_seconds": round(float(rusage.ru_stime), 6),
        "maxrss_kib": normalize_maxrss_kib(int(rusage.ru_maxrss)),
        "voluntary_ctx_switches": int(rusage.ru_nvcsw),
        "involuntary_ctx_switches": int(rusage.ru_nivcsw),
    }


def wait_status_to_returncode(status: int) -> int:
    if os.WIFSIGNALED(status):
        return -os.WTERMSIG(status)
    if os.WIFEXITED(status):
        return os.WEXITSTATUS(status)
    return 1


def drain_pipe(stream: Any, chunks: List[bytes]) -> None:
    try:
        while True:
            chunk = stream.read(65536)
            if not chunk:
                return
            chunks.append(chunk)
    finally:
        stream.close()


def run_cmd_with_rusage(
    cmd: Sequence[str],
    cwd: pathlib.Path,
    env: Optional[Dict[str, str]] = None,
) -> Tuple[subprocess.CompletedProcess, Optional[Dict[str, Any]]]:
    proc = subprocess.Popen(
        list(cmd),
        cwd=str(cwd),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    assert proc.stdout is not None
    assert proc.stderr is not None

    stdout_chunks: List[bytes] = []
    stderr_chunks: List[bytes] = []
    stdout_thread = threading.Thread(target=drain_pipe, args=(proc.stdout, stdout_chunks))
    stderr_thread = threading.Thread(target=drain_pipe, args=(proc.stderr, stderr_chunks))
    stdout_thread.start()
    stderr_thread.start()

    _, status, rusage = os.wait4(proc.pid, 0)
    stdout_thread.join()
    stderr_thread.join()

    returncode = wait_status_to_returncode(status)
    proc.returncode = returncode
    stdout = b"".join(stdout_chunks).decode("utf-8", errors="replace")
    stderr = b"".join(stderr_chunks).decode("utf-8", errors="replace")
    return subprocess.CompletedProcess(list(cmd), returncode, stdout, stderr), rusage_to_metrics(rusage)


def close_worker_log(proc: subprocess.Popen) -> None:
    log_fp = getattr(proc, "_tachyon_log_fp", None)
    if log_fp is not None:
        try:
            log_fp.close()
        except Exception:
            pass


def stop_worker_with_rusage(proc: subprocess.Popen) -> Optional[Dict[str, Any]]:
    if proc.returncode is None:
        try:
            pgid = os.getpgid(proc.pid)
            os.killpg(pgid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        except OSError:
            pass

        try:
            _, status, rusage = os.wait4(proc.pid, 0)
            proc.returncode = wait_status_to_returncode(status)
            close_worker_log(proc)
            return rusage_to_metrics(rusage)
        except ChildProcessError:
            pass

    close_worker_log(proc)
    return None


def apply_rusage_to_row(
    row: ResultRow,
    app_rusage: Optional[Dict[str, Any]],
    worker_rusage: Optional[Dict[str, Any]],
) -> None:
    row.app_user_cpu_seconds = None if app_rusage is None else app_rusage.get("user_cpu_seconds")
    row.app_system_cpu_seconds = None if app_rusage is None else app_rusage.get("system_cpu_seconds")
    row.app_maxrss_kib = None if app_rusage is None else app_rusage.get("maxrss_kib")
    row.app_voluntary_ctx_switches = None if app_rusage is None else app_rusage.get("voluntary_ctx_switches")
    row.app_involuntary_ctx_switches = None if app_rusage is None else app_rusage.get("involuntary_ctx_switches")
    row.worker_user_cpu_seconds = None if worker_rusage is None else worker_rusage.get("user_cpu_seconds")
    row.worker_system_cpu_seconds = None if worker_rusage is None else worker_rusage.get("system_cpu_seconds")
    row.worker_maxrss_kib = None if worker_rusage is None else worker_rusage.get("maxrss_kib")
    row.worker_voluntary_ctx_switches = None if worker_rusage is None else worker_rusage.get("voluntary_ctx_switches")
    row.worker_involuntary_ctx_switches = None if worker_rusage is None else worker_rusage.get("involuntary_ctx_switches")


def finalize_network_evidence_row(row: ResultRow) -> None:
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


def maybe_int(value: Any) -> Optional[int]:
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def strace_category_calls(strace_summary: Optional[Dict[str, Any]], category: str) -> Optional[int]:
    if not isinstance(strace_summary, dict):
        return None

    containers: List[Dict[str, Any]] = [strace_summary]
    for key in (
        "syscall_category_counts",
        "syscall_categories",
        "syscall_classification_counts",
        "syscall_class_counts",
        "classified_syscall_counts",
        "category_counts",
        "categories",
        "classes",
    ):
        nested = strace_summary.get(key)
        if isinstance(nested, dict):
            containers.append(nested)

    candidate_keys = (
        f"strace_{category}_calls",
        f"{category}_calls",
        f"strace_{category}_count",
        f"{category}_count",
        category,
    )
    for container in containers:
        for key in candidate_keys:
            if key not in container:
                continue
            raw_value = container.get(key)
            if isinstance(raw_value, dict):
                for nested_key in ("calls", "count", "total"):
                    parsed = maybe_int(raw_value.get(nested_key))
                    if parsed is not None:
                        return parsed
                continue
            parsed = maybe_int(raw_value)
            if parsed is not None:
                return parsed
    return None


def strace_row_fields(strace_summary: Optional[Dict[str, Any]]) -> Dict[str, Optional[Any]]:
    return {
        "strace_capture_status": None if strace_summary is None else strace_summary.get("status"),
        "strace_total_calls": None if strace_summary is None else maybe_int(strace_summary.get("total_calls")),
        "strace_total_errors": None if strace_summary is None else maybe_int(strace_summary.get("total_errors")),
        "strace_open_calls": strace_category_calls(strace_summary, "open"),
        "strace_read_calls": strace_category_calls(strace_summary, "read"),
        "strace_write_calls": strace_category_calls(strace_summary, "write"),
        "strace_seek_calls": strace_category_calls(strace_summary, "seek"),
        "strace_fsync_calls": strace_category_calls(strace_summary, "fsync"),
        "strace_close_calls": strace_category_calls(strace_summary, "close"),
        "strace_network_calls": strace_category_calls(strace_summary, "network"),
    }


def default_worker_artifact_metrics(backend: str) -> Dict[str, Optional[Any]]:
    if backend == "native_posix":
        return {field: None for field in WORKER_ARTIFACT_FIELD_NAMES}
    return {
        "background_trigger_reason": None,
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
        "file_pending_remote_commit_pages": 0,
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
                metrics[key] = maybe_int(value)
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
    required = (
        row.object_head_ok,
        row.object_range_get_ok,
        row.source_reopen_ok,
        row.transformed_reopen_ok,
        row.data_ok,
    )
    if any(value is None for value in required):
        row.barrier_semantics_ok = None
        return row
    row.barrier_semantics_ok = int(
        row.object_head_ok == 1
        and row.object_range_get_ok == 1
        and row.source_reopen_ok == 1
        and row.transformed_reopen_ok == 1
        and row.data_ok == 1
    )
    return row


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
            for metric_key, parsed_key in (
                ("object_putobject_calls", "put_object_requests"),
                ("object_multipart_create_calls", "create_multipart_upload_requests"),
                ("object_upload_part_calls", "upload_part_requests"),
                ("object_complete_multipart_calls", "complete_multipart_upload_requests"),
                ("object_abort_multipart_calls", "abort_multipart_upload_requests"),
                ("logical_dirty_bytes", "logical_dirty_bytes"),
                ("upload_bytes", "upload_bytes"),
                ("worker_retry_events", "retries_triggered"),
            ):
                parsed_value = maybe_int(parsed.get(parsed_key))
                if parsed_value is not None:
                    metrics[metric_key] = int(metrics[metric_key] or 0) + parsed_value
            retry_max = maybe_int(parsed.get("retry_max"))
            if retry_max is not None:
                metrics["worker_retry_max"] = max(int(metrics["worker_retry_max"] or 0), retry_max)
            for field in (
                "pool_total_pages",
                "pool_used_pages",
                "pool_free_pages",
                "mpu_queue_pending",
                "mpu_queue_inflight",
                "backpressure_high_pages",
                "backpressure_low_pages",
            ):
                parsed_value = maybe_int(parsed.get(field))
                if parsed_value is not None:
                    metrics[field] = parsed_value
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
                "event_fsync_total",
                "event_close_total",
            ):
                parsed_value = maybe_int(parsed.get(field))
                if parsed_value is not None:
                    metrics[field] = max(int(metrics[field] or 0), parsed_value)
            gate_state = parsed.get("backpressure_gate_state")
            if gate_state:
                metrics["backpressure_gate_state"] = gate_state

        logical_dirty_bytes = int(metrics["logical_dirty_bytes"] or 0)
        upload_bytes = int(metrics["upload_bytes"] or 0)
        metrics["background_trigger_reason"] = ",".join(reasons) if reasons else None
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
        elif "[SPEAR][Evict] Emergency local-durable stage" in line:
            last_reason = "EMERGENCY_LOCAL_DURABLE_STAGE"

        retry_match = WORKER_RETRY_OBS_RE.search(line)
        if retry_match is not None:
            retry_idx = maybe_int(retry_match.group("retry_idx"))
            retry_max = maybe_int(retry_match.group("retry_max"))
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
        metrics["background_trigger_reason"] = last_reason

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


def result_columns() -> List[str]:
    return [
        "timestamp_utc",
        "backend",
        "workload",
        "mode",
        "baseline_source_path",
        "target_source_path",
        "target_transformed_path",
        "width",
        "height",
        "flush_interval_rows",
        "result_parser",
        "elapsed_seconds",
        "write_seconds",
        "read_transform_seconds",
        "source_read_seconds",
        "transform_compute_seconds",
        "transform_write_seconds",
        "verify_seconds",
        "flush_seconds",
        "close_seconds",
        "source_create_close_seconds",
        "source_read_close_seconds",
        "transform_close_seconds",
        "verify_close_seconds",
        "source_write_ops",
        "source_read_ops",
        "transform_write_ops",
        "verify_read_ops",
        "source_write_avg_us",
        "source_write_p50_us",
        "source_write_p95_us",
        "source_write_p99_us",
        "source_read_avg_us",
        "source_read_p50_us",
        "source_read_p95_us",
        "source_read_p99_us",
        "transform_write_avg_us",
        "transform_write_p50_us",
        "transform_write_p95_us",
        "transform_write_p99_us",
        "verify_read_avg_us",
        "verify_read_p50_us",
        "verify_read_p95_us",
        "verify_read_p99_us",
        "write_avg_latency_us",
        "write_p50_latency_us",
        "write_p95_latency_us",
        "write_p99_latency_us",
        "read_avg_latency_us",
        "read_p50_latency_us",
        "read_p95_latency_us",
        "read_p99_latency_us",
        "sync_wait_seconds",
        "image_bytes",
        "transfer_bytes",
        "logical_write_bytes",
        "throughput_mib_per_s",
        "image_mib",
        "checksum",
        "verify_checksum",
        "flush_count",
        "source_reopen_ok",
        "transformed_reopen_ok",
        "data_ok",
        *BARRIER_OBJECT_RESULT_FIELDS,
        "relative_speedup",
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
        "strace_capture_status",
        "strace_total_calls",
        "strace_total_errors",
        "strace_open_calls",
        "strace_read_calls",
        "strace_write_calls",
        "strace_seek_calls",
        "strace_fsync_calls",
        "strace_close_calls",
        "strace_network_calls",
        "worker_network_request_calls",
        "worker_network_upload_bytes",
        "foreground_completion_seconds",
        "foreground_completion_event",
        "background_object_store_completion_seconds",
        "background_object_store_completion_source",
        "background_completion_after_foreground_seconds",
        "backend_drain_completion_seconds",
        "backend_drain_after_foreground_seconds",
        "completion_contract_status",
        *WORKER_ARTIFACT_FIELD_NAMES,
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
        row.mode,
        row.baseline_source_path,
        row.target_source_path,
        row.target_transformed_path,
        "" if row.width is None else str(row.width),
        "" if row.height is None else str(row.height),
        "" if row.flush_interval_rows is None else str(row.flush_interval_rows),
        row.result_parser,
        "" if row.elapsed_seconds is None else f"{row.elapsed_seconds:.6f}",
        "" if row.write_seconds is None else f"{row.write_seconds:.6f}",
        "" if row.read_transform_seconds is None else f"{row.read_transform_seconds:.6f}",
        "" if row.source_read_seconds is None else f"{row.source_read_seconds:.6f}",
        "" if row.transform_compute_seconds is None else f"{row.transform_compute_seconds:.6f}",
        "" if row.transform_write_seconds is None else f"{row.transform_write_seconds:.6f}",
        "" if row.verify_seconds is None else f"{row.verify_seconds:.6f}",
        "" if row.flush_seconds is None else f"{row.flush_seconds:.6f}",
        "" if row.close_seconds is None else f"{row.close_seconds:.6f}",
        "" if row.source_create_close_seconds is None else f"{row.source_create_close_seconds:.6f}",
        "" if row.source_read_close_seconds is None else f"{row.source_read_close_seconds:.6f}",
        "" if row.transform_close_seconds is None else f"{row.transform_close_seconds:.6f}",
        "" if row.verify_close_seconds is None else f"{row.verify_close_seconds:.6f}",
        "" if row.source_write_ops is None else str(row.source_write_ops),
        "" if row.source_read_ops is None else str(row.source_read_ops),
        "" if row.transform_write_ops is None else str(row.transform_write_ops),
        "" if row.verify_read_ops is None else str(row.verify_read_ops),
        "" if row.source_write_avg_us is None else f"{row.source_write_avg_us:.3f}",
        "" if row.source_write_p50_us is None else f"{row.source_write_p50_us:.3f}",
        "" if row.source_write_p95_us is None else f"{row.source_write_p95_us:.3f}",
        "" if row.source_write_p99_us is None else f"{row.source_write_p99_us:.3f}",
        "" if row.source_read_avg_us is None else f"{row.source_read_avg_us:.3f}",
        "" if row.source_read_p50_us is None else f"{row.source_read_p50_us:.3f}",
        "" if row.source_read_p95_us is None else f"{row.source_read_p95_us:.3f}",
        "" if row.source_read_p99_us is None else f"{row.source_read_p99_us:.3f}",
        "" if row.transform_write_avg_us is None else f"{row.transform_write_avg_us:.3f}",
        "" if row.transform_write_p50_us is None else f"{row.transform_write_p50_us:.3f}",
        "" if row.transform_write_p95_us is None else f"{row.transform_write_p95_us:.3f}",
        "" if row.transform_write_p99_us is None else f"{row.transform_write_p99_us:.3f}",
        "" if row.verify_read_avg_us is None else f"{row.verify_read_avg_us:.3f}",
        "" if row.verify_read_p50_us is None else f"{row.verify_read_p50_us:.3f}",
        "" if row.verify_read_p95_us is None else f"{row.verify_read_p95_us:.3f}",
        "" if row.verify_read_p99_us is None else f"{row.verify_read_p99_us:.3f}",
        "" if row.write_avg_latency_us is None else f"{row.write_avg_latency_us:.3f}",
        "" if row.write_p50_latency_us is None else f"{row.write_p50_latency_us:.3f}",
        "" if row.write_p95_latency_us is None else f"{row.write_p95_latency_us:.3f}",
        "" if row.write_p99_latency_us is None else f"{row.write_p99_latency_us:.3f}",
        "" if row.read_avg_latency_us is None else f"{row.read_avg_latency_us:.3f}",
        "" if row.read_p50_latency_us is None else f"{row.read_p50_latency_us:.3f}",
        "" if row.read_p95_latency_us is None else f"{row.read_p95_latency_us:.3f}",
        "" if row.read_p99_latency_us is None else f"{row.read_p99_latency_us:.3f}",
        "" if row.sync_wait_seconds is None else f"{row.sync_wait_seconds:.6f}",
        "" if row.image_bytes is None else str(row.image_bytes),
        "" if row.transfer_bytes is None else str(row.transfer_bytes),
        "" if row.logical_write_bytes is None else str(row.logical_write_bytes),
        "" if row.throughput_mib_per_s is None else f"{row.throughput_mib_per_s:.6f}",
        "" if row.image_mib is None else f"{row.image_mib:.6f}",
        "" if row.checksum is None else str(row.checksum),
        "" if row.verify_checksum is None else str(row.verify_checksum),
        "" if row.flush_count is None else str(row.flush_count),
        "" if row.source_reopen_ok is None else str(row.source_reopen_ok),
        "" if row.transformed_reopen_ok is None else str(row.transformed_reopen_ok),
        "" if row.data_ok is None else str(row.data_ok),
        "" if row.object_head_ok is None else str(row.object_head_ok),
        "" if row.object_range_get_ok is None else str(row.object_range_get_ok),
        "" if row.object_content_length is None else str(row.object_content_length),
        "" if row.object_verify_mode is None else row.object_verify_mode,
        "" if row.object_verify_error is None else row.object_verify_error,
        "" if row.barrier_semantics_ok is None else str(row.barrier_semantics_ok),
        "" if row.relative_speedup is None else f"{row.relative_speedup:.6f}",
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
        "" if row.strace_capture_status is None else row.strace_capture_status,
        "" if row.strace_total_calls is None else str(row.strace_total_calls),
        "" if row.strace_total_errors is None else str(row.strace_total_errors),
        "" if row.strace_open_calls is None else str(row.strace_open_calls),
        "" if row.strace_read_calls is None else str(row.strace_read_calls),
        "" if row.strace_write_calls is None else str(row.strace_write_calls),
        "" if row.strace_seek_calls is None else str(row.strace_seek_calls),
        "" if row.strace_fsync_calls is None else str(row.strace_fsync_calls),
        "" if row.strace_close_calls is None else str(row.strace_close_calls),
        "" if row.strace_network_calls is None else str(row.strace_network_calls),
        "" if row.worker_network_request_calls is None else str(row.worker_network_request_calls),
        "" if row.worker_network_upload_bytes is None else str(row.worker_network_upload_bytes),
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
        "" if row.background_trigger_reason is None else row.background_trigger_reason,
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
        "" if row.event_fsync_total is None else str(row.event_fsync_total),
        "" if row.event_close_total is None else str(row.event_close_total),
        row.status,
        row.error,
        row.sample_kind,
        "" if row.sample_index is None else str(row.sample_index),
        "" if row.sample_sequence is None else str(row.sample_sequence),
        "" if row.temperature_label is None else row.temperature_label,
    ]


def first_present_int(parsed: Dict[str, str], *keys: str) -> Optional[int]:
    for key in keys:
        value = parse_optional_int(parsed, key)
        if value is not None:
            return value
    return None


def first_present_float(parsed: Dict[str, str], *keys: str) -> Optional[float]:
    for key in keys:
        value = parse_optional_float(parsed, key)
        if value is not None:
            return value
    return None


def first_present_str(parsed: Dict[str, str], *keys: str) -> Optional[str]:
    for key in keys:
        value = parsed.get(key)
        if value not in (None, ""):
            return value
    return None


def result_matches_case(parsed: Dict[str, str], backend: str, workload: str, label: str) -> bool:
    parsed_backend = first_present_str(parsed, "backend")
    parsed_workload = first_present_str(parsed, "workload", "mode")
    parsed_label = first_present_str(parsed, "label")
    backend_ok = parsed_backend in (None, backend)
    workload_ok = parsed_workload in (None, workload)
    label_ok = parsed_label in (None, label)
    return backend_ok and workload_ok and label_ok


def parse_result_line_for_case(stdout: str, backend: str, workload: str) -> Optional[Dict[str, str]]:
    label = case_label(backend, workload)
    first_match = parse_result_line(stdout)
    if first_match and result_matches_case(first_match, backend, workload, label):
        return first_match

    for line in stdout.splitlines():
        line = line.strip()
        if not line.startswith("RESULT "):
            continue
        parsed: Dict[str, str] = {}
        for token in line.split()[1:]:
            if "=" not in token:
                continue
            key, value = token.split("=", 1)
            parsed[key] = value
        if parsed and result_matches_case(parsed, backend, workload, label):
            return parsed

    return first_match


def bench_command(
    repo_root: pathlib.Path,
    bench_bin: pathlib.Path,
    backend: str,
    workload: str,
    paths: CasePaths,
    width: int,
    height: int,
    flush_interval_rows: int,
    event_log: pathlib.Path,
) -> List[str]:
    cmd = [
        str(bench_bin),
        "--single-case",
        "--label",
        case_label(backend, workload),
        "--source-path",
        paths.source_path,
        "--transformed-path",
        paths.transformed_path,
        "--width",
        str(width),
        "--height",
        str(height),
        "--flush-interval-rows",
        str(flush_interval_rows),
        "--event-log",
        str(event_log),
    ]
    if backend in ("tachyon", "shm_only"):
        return [str(repo_root / "run_shim.sh"), *cmd]
    return cmd


def actual_command(
    repo_root: pathlib.Path,
    bench_bin: pathlib.Path,
    backend: str,
    workload: str,
    paths: CasePaths,
    width: int,
    height: int,
    flush_interval_rows: int,
    capture_strace_summary: bool,
    capture_strace_detail: bool,
    strace_log: pathlib.Path,
    strace_detail_log: pathlib.Path,
    event_log: pathlib.Path,
) -> List[str]:
    cmd = bench_command(repo_root, bench_bin, backend, workload, paths, width, height, flush_interval_rows, event_log)
    if capture_strace_detail:
        if shutil.which("strace") is None:
            raise RuntimeError("strace not found in PATH while --capture-strace-detail is enabled")
        return [
            "strace",
            "-f",
            "-ttt",
            "-T",
            "-yy",
            "-o",
            str(strace_detail_log),
            "-e",
            "trace=open,openat,read,pread64,write,pwrite64,lseek,fsync,fdatasync,close",
            "--",
            *cmd,
        ]
    if not capture_strace_summary:
        return cmd
    if shutil.which("strace") is None:
        raise RuntimeError("strace not found in PATH while --capture-strace-summary is enabled")
    return ["strace", "-f", "-c", "-o", str(strace_log), "--", *cmd]


def failed_row(
    timestamp: str,
    backend: str,
    workload: str,
    paths: CasePaths,
    error: str,
    width: Optional[int] = None,
    height: Optional[int] = None,
    flush_interval_rows: Optional[int] = None,
    result_parser: str = "none",
    elapsed_seconds: Optional[float] = None,
    strace_summary: Optional[Dict[str, Any]] = None,
) -> ResultRow:
    return ResultRow(
        timestamp_utc=timestamp,
        backend=backend,
        workload=workload,
        mode=workload,
        baseline_source_path=paths.baseline_source_path,
        target_source_path=paths.target_source_path,
        target_transformed_path=paths.target_transformed_path,
        width=width,
        height=height,
        flush_interval_rows=flush_interval_rows,
        result_parser=result_parser,
        elapsed_seconds=elapsed_seconds,
        write_seconds=None,
        read_transform_seconds=None,
        source_read_seconds=None,
        transform_compute_seconds=None,
        transform_write_seconds=None,
        verify_seconds=None,
        flush_seconds=None,
        close_seconds=None,
        source_create_close_seconds=None,
        source_read_close_seconds=None,
        transform_close_seconds=None,
        verify_close_seconds=None,
        source_write_ops=None,
        source_read_ops=None,
        transform_write_ops=None,
        verify_read_ops=None,
        source_write_avg_us=None,
        source_write_p50_us=None,
        source_write_p95_us=None,
        source_write_p99_us=None,
        source_read_avg_us=None,
        source_read_p50_us=None,
        source_read_p95_us=None,
        source_read_p99_us=None,
        transform_write_avg_us=None,
        transform_write_p50_us=None,
        transform_write_p95_us=None,
        transform_write_p99_us=None,
        verify_read_avg_us=None,
        verify_read_p50_us=None,
        verify_read_p95_us=None,
        verify_read_p99_us=None,
        write_avg_latency_us=None,
        write_p50_latency_us=None,
        write_p95_latency_us=None,
        write_p99_latency_us=None,
        read_avg_latency_us=None,
        read_p50_latency_us=None,
        read_p95_latency_us=None,
        read_p99_latency_us=None,
        sync_wait_seconds=None,
        image_bytes=None,
        transfer_bytes=None,
        logical_write_bytes=None,
        throughput_mib_per_s=None,
        image_mib=None,
        checksum=None,
        verify_checksum=None,
        flush_count=None,
        source_reopen_ok=None,
        transformed_reopen_ok=None,
        data_ok=None,
        relative_speedup=None,
        app_user_cpu_seconds=None,
        app_system_cpu_seconds=None,
        app_maxrss_kib=None,
        app_voluntary_ctx_switches=None,
        app_involuntary_ctx_switches=None,
        worker_user_cpu_seconds=None,
        worker_system_cpu_seconds=None,
        worker_maxrss_kib=None,
        worker_voluntary_ctx_switches=None,
        worker_involuntary_ctx_switches=None,
        **strace_row_fields(strace_summary),
        status="failed",
        error=error,
    )


def result_row_from_parsed(
    timestamp: str,
    backend: str,
    workload: str,
    paths: CasePaths,
    parsed: Dict[str, str],
    width: int,
    height: int,
    flush_interval_rows: int,
    result_parser: str,
    strace_summary: Optional[Dict[str, Any]],
) -> ResultRow:
    image_bytes = first_present_int(parsed, "image_bytes")
    logical_write_bytes = first_present_int(parsed, "logical_write_bytes")
    if logical_write_bytes is None:
        logical_write_bytes = image_bytes
    image_mib = first_present_float(parsed, "image_mib")
    if image_mib is None and image_bytes is not None:
        image_mib = image_bytes / float(MIB_BYTES)

    transfer_bytes = first_present_int(parsed, "transfer_bytes", "pipeline_bytes")
    if transfer_bytes is None and image_bytes is not None and workload == "pipeline_transform":
        transfer_bytes = image_bytes * 3

    elapsed_seconds = first_present_float(parsed, "elapsed_seconds", "total_seconds")
    throughput_mib_per_s = first_present_float(
        parsed,
        "throughput_mib_per_s",
        "pipeline_throughput_mib_per_s",
    )
    if throughput_mib_per_s is None and transfer_bytes is not None and elapsed_seconds not in (None, 0.0):
        throughput_mib_per_s = (transfer_bytes / float(MIB_BYTES)) / elapsed_seconds

    source_write_avg_us = first_present_float(parsed, "source_write_avg_us")
    source_write_p50_us = first_present_float(parsed, "source_write_p50_us")
    source_write_p95_us = first_present_float(parsed, "source_write_p95_us")
    source_write_p99_us = first_present_float(parsed, "source_write_p99_us")
    transform_write_avg_us = first_present_float(parsed, "transform_write_avg_us")
    transform_write_p50_us = first_present_float(parsed, "transform_write_p50_us")
    transform_write_p95_us = first_present_float(parsed, "transform_write_p95_us")
    transform_write_p99_us = first_present_float(parsed, "transform_write_p99_us")
    source_read_avg_us = first_present_float(parsed, "source_read_avg_us")
    source_read_p50_us = first_present_float(parsed, "source_read_p50_us")
    source_read_p95_us = first_present_float(parsed, "source_read_p95_us")
    source_read_p99_us = first_present_float(parsed, "source_read_p99_us")
    verify_read_avg_us = first_present_float(parsed, "verify_read_avg_us")
    verify_read_p50_us = first_present_float(parsed, "verify_read_p50_us")
    verify_read_p95_us = first_present_float(parsed, "verify_read_p95_us")
    verify_read_p99_us = first_present_float(parsed, "verify_read_p99_us")

    read_latency_candidates = [
        value for value in (source_read_avg_us, verify_read_avg_us) if value is not None
    ]
    # The source FITS write prepares the input image for the pipeline.  The
    # primary write latency column measures the target/output write path.
    write_avg_latency_us = transform_write_avg_us if transform_write_avg_us is not None else source_write_avg_us
    write_p50_latency_us = transform_write_p50_us if transform_write_p50_us is not None else source_write_p50_us
    write_p95_latency_us = transform_write_p95_us if transform_write_p95_us is not None else source_write_p95_us
    write_p99_latency_us = transform_write_p99_us if transform_write_p99_us is not None else source_write_p99_us
    read_avg_latency_us = (
        (sum(read_latency_candidates) / len(read_latency_candidates))
        if read_latency_candidates
        else None
    )
    read_p50_latency_us = max(
        [value for value in (source_read_p50_us, verify_read_p50_us) if value is not None],
        default=None,
    )
    read_p95_latency_us = max(
        [value for value in (source_read_p95_us, verify_read_p95_us) if value is not None],
        default=None,
    )
    read_p99_latency_us = max(
        [value for value in (source_read_p99_us, verify_read_p99_us) if value is not None],
        default=None,
    )
    source_read_seconds = first_present_float(parsed, "source_read_seconds")
    transform_compute_seconds = first_present_float(parsed, "transform_compute_seconds")
    transform_write_seconds = first_present_float(parsed, "transform_write_seconds")
    flush_seconds = first_present_float(parsed, "flush_seconds")
    close_seconds = first_present_float(parsed, "close_seconds")
    source_create_close_seconds = first_present_float(parsed, "source_create_close_seconds")
    source_read_close_seconds = first_present_float(parsed, "source_read_close_seconds")
    transform_close_seconds = first_present_float(parsed, "transform_close_seconds")
    verify_close_seconds = first_present_float(parsed, "verify_close_seconds")
    sync_wait_seconds = None
    if flush_seconds is not None or close_seconds is not None:
        sync_wait_seconds = float(flush_seconds or 0.0) + float(close_seconds or 0.0)

    return ResultRow(
        timestamp_utc=timestamp,
        backend=backend,
        workload=workload,
        mode=first_present_str(parsed, "mode", "workload") or workload,
        baseline_source_path=paths.baseline_source_path,
        target_source_path=paths.target_source_path,
        target_transformed_path=paths.target_transformed_path,
        width=first_present_int(parsed, "width") or width,
        height=first_present_int(parsed, "height") or height,
        flush_interval_rows=first_present_int(parsed, "flush_interval_rows") or flush_interval_rows,
        result_parser=result_parser,
        elapsed_seconds=elapsed_seconds,
        write_seconds=first_present_float(parsed, "write_seconds", "write_stage_seconds"),
        read_transform_seconds=first_present_float(parsed, "read_transform_seconds", "read_stage_seconds"),
        source_read_seconds=source_read_seconds,
        transform_compute_seconds=transform_compute_seconds,
        transform_write_seconds=transform_write_seconds,
        verify_seconds=first_present_float(parsed, "verify_seconds"),
        flush_seconds=flush_seconds,
        close_seconds=close_seconds,
        source_create_close_seconds=source_create_close_seconds,
        source_read_close_seconds=source_read_close_seconds,
        transform_close_seconds=transform_close_seconds,
        verify_close_seconds=verify_close_seconds,
        source_write_ops=first_present_int(parsed, "source_write_ops"),
        source_read_ops=first_present_int(parsed, "source_read_ops"),
        transform_write_ops=first_present_int(parsed, "transform_write_ops"),
        verify_read_ops=first_present_int(parsed, "verify_read_ops"),
        source_write_avg_us=source_write_avg_us,
        source_write_p50_us=source_write_p50_us,
        source_write_p95_us=source_write_p95_us,
        source_write_p99_us=source_write_p99_us,
        source_read_avg_us=source_read_avg_us,
        source_read_p50_us=source_read_p50_us,
        source_read_p95_us=source_read_p95_us,
        source_read_p99_us=source_read_p99_us,
        transform_write_avg_us=transform_write_avg_us,
        transform_write_p50_us=transform_write_p50_us,
        transform_write_p95_us=transform_write_p95_us,
        transform_write_p99_us=transform_write_p99_us,
        verify_read_avg_us=verify_read_avg_us,
        verify_read_p50_us=verify_read_p50_us,
        verify_read_p95_us=verify_read_p95_us,
        verify_read_p99_us=verify_read_p99_us,
        write_avg_latency_us=write_avg_latency_us,
        write_p50_latency_us=write_p50_latency_us,
        write_p95_latency_us=write_p95_latency_us,
        write_p99_latency_us=write_p99_latency_us,
        read_avg_latency_us=read_avg_latency_us,
        read_p50_latency_us=read_p50_latency_us,
        read_p95_latency_us=read_p95_latency_us,
        read_p99_latency_us=read_p99_latency_us,
        sync_wait_seconds=sync_wait_seconds,
        image_bytes=image_bytes,
        transfer_bytes=transfer_bytes,
        logical_write_bytes=logical_write_bytes,
        throughput_mib_per_s=throughput_mib_per_s,
        image_mib=image_mib,
        checksum=first_present_int(parsed, "checksum", "transform_checksum"),
        verify_checksum=first_present_int(parsed, "verify_checksum"),
        flush_count=first_present_int(parsed, "flush_count"),
        source_reopen_ok=first_present_int(parsed, "source_reopen_ok"),
        transformed_reopen_ok=first_present_int(parsed, "transformed_reopen_ok"),
        data_ok=first_present_int(parsed, "data_ok"),
        relative_speedup=first_present_float(parsed, "relative_speedup", "speedup"),
        app_user_cpu_seconds=None,
        app_system_cpu_seconds=None,
        app_maxrss_kib=None,
        app_voluntary_ctx_switches=None,
        app_involuntary_ctx_switches=None,
        worker_user_cpu_seconds=None,
        worker_system_cpu_seconds=None,
        worker_maxrss_kib=None,
        worker_voluntary_ctx_switches=None,
        worker_involuntary_ctx_switches=None,
        **strace_row_fields(strace_summary),
        status="ok",
        error="",
    )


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
    backends: Sequence[str],
    workloads: Sequence[str],
) -> None:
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
            "decision_path": str(artifacts.decision_path),
            "env_summary_path": str(artifacts.env_summary_path),
            "logs_dir": str(artifacts.logs_dir),
            "bench_bin": str(bench_bin),
            "bench_bin_exists": bench_bin.exists(),
            "bench_entry": "tests/benchmarks/fits_real_world_bench.cpp",
            "capture_strace_summary": args.capture_strace_summary,
            "capture_strace_detail": args.capture_strace_detail,
            "cleanup_targets": args.cleanup_targets,
            "target_root": args.target_root,
            "baseline_source_root": args.baseline_source_root,
            "dry_run": args.dry_run,
            "warmup_runs": args.warmup_runs,
            "repeat": args.repeat,
            "width": args.width,
            "height": args.height,
            "flush_interval_rows": args.flush_interval_rows,
            "backends": list(backends),
            "workloads": list(workloads),
            "result_columns": result_columns(),
            "planned_cases": planned_cases(
                backends,
                workloads,
                artifacts.run_id,
                args.target_root,
                args.baseline_source_root,
            ),
            "planned_samples_per_case": args.warmup_runs + args.repeat,
            "planned_sample_count": len(
                planned_cases(
                    backends,
                    workloads,
                    artifacts.run_id,
                    args.target_root,
                    args.baseline_source_root,
                )
            )
            * (args.warmup_runs + args.repeat),
            "result_parser_contract": {
                "preferred": "RESULT key=value ...",
            },
            "total_cases": len(rows),
            "failed_cases": sum(1 for row in rows if row.status == "failed"),
            "exit_code": exit_code,
        },
    )


def write_decision(
    path: pathlib.Path,
    artifacts: Any,
    total_cases: int,
    failed_cases: int,
    mode: str,
    status: str,
    warmup_runs: int,
    repeat: int,
) -> None:
    lines = [
        f"FITS_REAL_WORLD_SUITE_RUN_ID={artifacts.run_id}",
        f"FITS_REAL_WORLD_SUITE_OUTPUT_DIR={artifacts.output_dir}",
        f"FITS_REAL_WORLD_SUITE_RESULT_CSV={artifacts.result_csv}",
        f"FITS_REAL_WORLD_SUITE_AGGREGATE_SUMMARY={artifacts.aggregate_summary_path}",
        f"FITS_REAL_WORLD_SUITE_TOTAL_CASES={total_cases}",
        f"FITS_REAL_WORLD_SUITE_FAILED_CASES={failed_cases}",
        f"FITS_REAL_WORLD_SUITE_WARMUP_RUNS={warmup_runs}",
        f"FITS_REAL_WORLD_SUITE_REPEAT={repeat}",
        f"FITS_REAL_WORLD_SUITE_MODE={mode}",
        f"FITS_REAL_WORLD_SUITE_STATUS={status}",
    ]
    path.write_text("\n".join(lines) + "\n")


def run_single(
    repo_root: pathlib.Path,
    bench_bin: pathlib.Path,
    output_dir: pathlib.Path,
    run_id: str,
    backend: str,
    workload: str,
    width: int,
    height: int,
    flush_interval_rows: int,
    capture_strace_summary: bool,
    capture_strace_detail: bool,
    logs_dir: pathlib.Path,
    target_root: Optional[str],
    baseline_source_root: Optional[str],
    cleanup_targets: bool = False,
    sample: Optional[ProtocolSample] = None,
) -> ResultRow:
    timestamp = utc_iso()
    paths = case_paths(backend, workload, run_id, target_root, baseline_source_root)
    ensure_local_parent_dir(paths.baseline_source_path)
    ensure_local_parent_dir(paths.target_source_path)
    ensure_local_parent_dir(paths.target_transformed_path)
    remove_if_exists(paths.baseline_source_path)
    remove_if_exists(paths.target_source_path)
    remove_if_exists(paths.transformed_path)

    worker_proc: Optional[subprocess.Popen] = None
    app_rusage: Optional[Dict[str, Any]] = None
    worker_rusage: Optional[Dict[str, Any]] = None
    isolation = build_case_isolation(run_id, backend, workload)
    extra_env = None if isolation is None else isolation.env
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
    event_log = logs_dir / f"{log_stem}.events.jsonl"
    strace_summary: Optional[Dict[str, Any]] = None
    sample_kind = "measured" if sample is None else sample.sample_kind
    telemetry_paths = None
    worker_capture: Optional[WorkerTelemetryCapture] = None
    recover_sampler: Optional[RecoverStatsSampler] = None
    actual_cmd: Optional[List[str]] = None
    elapsed_wall_seconds: Optional[float] = None
    proc: Optional[subprocess.CompletedProcess] = None
    parsed: Optional[Dict[str, str]] = None
    background_wait_result: Optional[Dict[str, Any]] = None
    result_parser = "none"
    row: Optional[ResultRow] = None

    try:
        if backend in ("tachyon", "shm_only"):
            if should_capture_runtime_telemetry(backend, sample_kind):
                telemetry_paths = build_runtime_telemetry_paths(output_dir, log_stem)
                worker_capture = WorkerTelemetryCapture(worker_log, telemetry_paths.mechanism_timeseries_csv)
            cleanup_case_isolation(repo_root, isolation)
            worker_proc = start_isolated_worker(repo_root, worker_log, isolation, worker_capture=worker_capture)
            if worker_proc.poll() is not None:
                row = failed_row(
                    timestamp,
                    backend,
                    workload,
                    paths,
                    f"worker exited early with code {worker_proc.returncode}",
                    width=width,
                    height=height,
                    flush_interval_rows=flush_interval_rows,
                )
            elif telemetry_paths is not None and extra_env is not None:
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
                        "tracked_paths": [paths.source_path, paths.transformed_path],
                        "worker_log": str(worker_log),
                        "pool_timeseries_csv": str(telemetry_paths.pool_timeseries_csv),
                        "mechanism_timeseries_csv": str(telemetry_paths.mechanism_timeseries_csv),
                    },
                )
                recover_sampler = RecoverStatsSampler(
                    repo_root,
                    telemetry_paths.pool_timeseries_csv,
                    env=extra_env,
                    tracked_paths=[paths.source_path, paths.transformed_path],
                )
                recover_sampler.start()
        if row is None:
            actual_cmd = actual_command(
                repo_root=repo_root,
                bench_bin=bench_bin,
                backend=backend,
                workload=workload,
                paths=paths,
                width=width,
                height=height,
                flush_interval_rows=flush_interval_rows,
                capture_strace_summary=capture_strace_summary,
                capture_strace_detail=capture_strace_detail,
                strace_log=strace_log,
                strace_detail_log=strace_detail_log,
                event_log=event_log,
            )
            write_case_log(command_log, shell_join(actual_cmd) + "\n")

            started = time.monotonic()
            proc, app_rusage = run_cmd_with_rusage(actual_cmd, cwd=repo_root, env=extra_env)
            elapsed_wall_seconds = time.monotonic() - started
            write_case_log(stdout_log, proc.stdout)
            write_case_log(stderr_log, proc.stderr)

            if capture_strace_summary:
                strace_summary = parse_strace_summary(strace_log)

            parsed = parse_result_line_for_case(proc.stdout, backend, workload)
            if parsed is not None:
                result_parser = "result_line"

            if proc.returncode != 0:
                row = failed_row(
                    timestamp,
                    backend,
                    workload,
                    paths,
                    f"exit_code={proc.returncode}; stdout={proc.stdout[-400:]}; stderr={proc.stderr[-400:]}",
                    width=width,
                    height=height,
                    flush_interval_rows=flush_interval_rows,
                    result_parser=result_parser,
                    elapsed_seconds=elapsed_wall_seconds,
                    strace_summary=strace_summary,
                )
            elif parsed is None:
                row = failed_row(
                    timestamp,
                    backend,
                    workload,
                    paths,
                    f"missing RESULT line; stdout={proc.stdout[-400:]}",
                    width=width,
                    height=height,
                    flush_interval_rows=flush_interval_rows,
                    elapsed_seconds=elapsed_wall_seconds,
                    strace_summary=strace_summary,
                )
            else:
                row = result_row_from_parsed(
                    timestamp=timestamp,
                    backend=backend,
                    workload=workload,
                    paths=paths,
                    parsed=parsed,
                    width=width,
                    height=height,
                    flush_interval_rows=flush_interval_rows,
                    result_parser=result_parser,
                    strace_summary=strace_summary,
                )
                if row.elapsed_seconds is None:
                    row.elapsed_seconds = elapsed_wall_seconds
                if row.status == "ok" and backend == "tachyon" and worker_proc is not None:
                    try:
                        background_wait_result = wait_for_background_object_store_completion(
                            repo_root,
                            env=extra_env,
                            tracked_path=paths.transformed_path,
                        )
                    except Exception as exc:  # pylint: disable=broad-except
                        background_wait_result = {
                            "status": f"error:{exc}",
                            "tracked_path": paths.transformed_path,
                        }
                if row.status == "ok" and backend == "tachyon":
                    barrier_metrics = verify_tachyon_object_barrier(repo_root, paths.transformed_path)
                    apply_barrier_object_metrics(row, barrier_metrics)
                    finalize_barrier_semantics(row)
                    if row.barrier_semantics_ok == 0:
                        detail = row.object_verify_error or "object barrier verification failed"
                        row.status = "failed"
                        row.error = f"barrier_semantics_failed: {detail}"
    except Exception as exc:  # pylint: disable=broad-except
        write_case_log(stderr_log, f"{exc}\n")
        if row is None:
            row = failed_row(
                timestamp,
                backend,
                workload,
                paths,
                str(exc),
                width=width,
                height=height,
                flush_interval_rows=flush_interval_rows,
                strace_summary=strace_summary,
            )
    finally:
        if recover_sampler is not None:
            recover_sampler.stop()
        if worker_proc is not None:
            worker_rusage = stop_worker_with_rusage(worker_proc)
        cleanup_case_isolation(repo_root, isolation)
        if row is None:
            row = failed_row(
                timestamp,
                backend,
                workload,
                paths,
                "case completed without producing a row",
                width=width,
                height=height,
                flush_interval_rows=flush_interval_rows,
                result_parser=result_parser,
                elapsed_seconds=elapsed_wall_seconds,
                strace_summary=strace_summary,
            )
        apply_rusage_to_row(row, app_rusage, worker_rusage)
        apply_protocol_sample(row, sample)
        worker_artifact_metrics = parse_worker_artifact_metrics(
            worker_log,
            backend,
            logical_dirty_bytes_hint=row.logical_write_bytes,
        )
        apply_worker_artifact_metrics(row, worker_artifact_metrics)
        finalize_network_evidence_row(row)
        finalize_barrier_semantics(row)
        if telemetry_paths is not None:
            application_timeseries_count = 0
            try:
                if event_log.is_file():
                    telemetry_paths.application_events_jsonl.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(event_log, telemetry_paths.application_events_jsonl)
                    application_timeseries_count = build_application_timeseries_from_events(
                        telemetry_paths.application_events_jsonl,
                        telemetry_paths.application_timeseries_csv,
                    )
            except OSError as exc:
                write_case_log(stderr_log, f"failed to copy runtime application events: {exc}\n")
        try:
            write_json(
                metrics_log,
                {
                    "run_id": run_id,
                    "backend": backend,
                    "workload": workload,
                    "command": actual_cmd,
                    "returncode": None if proc is None else proc.returncode,
                    "width": width,
                    "height": height,
                    "flush_interval_rows": flush_interval_rows,
                    "sample_kind": row.sample_kind,
                    "sample_index": row.sample_index,
                    "sample_sequence": row.sample_sequence,
                    "temperature_label": row.temperature_label,
                    "baseline_source_path": paths.baseline_source_path,
                    "target_source_path": paths.target_source_path,
                    "target_transformed_path": paths.target_transformed_path,
                    "event_log": str(event_log),
                    "strace_detail_log": (str(strace_detail_log) if capture_strace_detail else None),
                    "shm_name": None if isolation is None else isolation.shm_name,
                    "shm_object_path": None if isolation is None else isolation.shm_object_path,
                    "result_parser": result_parser,
                    "parsed_result": parsed,
                    "background_wait_result": background_wait_result,
                    "elapsed_seconds": row.elapsed_seconds,
                    "status": row.status,
                    "error": row.error,
                    "app_rusage": app_rusage,
                    "worker_rusage": worker_rusage,
                    **worker_artifact_metrics,
                    **{field: getattr(row, field) for field in BARRIER_OBJECT_RESULT_FIELDS},
                    "strace_capture_status": row.strace_capture_status,
                    "strace_total_calls": row.strace_total_calls,
                    "strace_total_errors": row.strace_total_errors,
                    "strace_open_calls": row.strace_open_calls,
                    "strace_read_calls": row.strace_read_calls,
                    "strace_write_calls": row.strace_write_calls,
                    "strace_seek_calls": row.strace_seek_calls,
                    "strace_fsync_calls": row.strace_fsync_calls,
                    "strace_close_calls": row.strace_close_calls,
                    "strace_summary": strace_summary,
                },
            )
        except Exception as exc:  # pylint: disable=broad-except
            write_case_log(stderr_log, f"failed to write metrics.json: {exc}\n")
        if telemetry_paths is not None:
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
                    "application_events_jsonl": str(telemetry_paths.application_events_jsonl),
                    "completion_contract": completion_contract,
                },
            )
            try:
                metrics_payload = json.loads(metrics_log.read_text(encoding="utf-8"))
                metrics_payload["runtime_completion_contract"] = completion_contract
                write_json(metrics_log, metrics_payload)
            except Exception as exc:  # pylint: disable=broad-except
                write_case_log(stderr_log, f"failed to merge runtime completion contract into metrics.json: {exc}\n")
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
        if cleanup_targets:
            cleanup_case_targets(paths)
    return row


def build_dry_run_rows(
    backends: Sequence[str],
    workloads: Sequence[str],
    width: int,
    height: int,
    flush_interval_rows: int,
    run_id: str,
    target_root: Optional[str],
    baseline_source_root: Optional[str],
    protocol_samples: Sequence[ProtocolSample],
) -> List[ResultRow]:
    rows: List[ResultRow] = []
    for case in planned_cases(backends, workloads, run_id, target_root, baseline_source_root):
        for sample in protocol_samples:
            row = ResultRow(
                timestamp_utc=utc_iso(),
                backend=case["backend"],
                workload=case["workload"],
                mode=case["workload"],
                baseline_source_path=case["baseline_source_path"],
                target_source_path=case["target_source_path"],
                target_transformed_path=case["target_transformed_path"],
                width=width,
                height=height,
                flush_interval_rows=flush_interval_rows,
                result_parser="dry_run",
                elapsed_seconds=None,
                write_seconds=None,
                read_transform_seconds=None,
                source_read_seconds=None,
                transform_compute_seconds=None,
                transform_write_seconds=None,
                verify_seconds=None,
                flush_seconds=None,
                close_seconds=None,
                source_create_close_seconds=None,
                source_read_close_seconds=None,
                transform_close_seconds=None,
                verify_close_seconds=None,
                source_write_ops=None,
                source_read_ops=None,
                transform_write_ops=None,
                verify_read_ops=None,
                source_write_avg_us=None,
                source_write_p50_us=None,
                source_write_p95_us=None,
                source_write_p99_us=None,
                source_read_avg_us=None,
                source_read_p50_us=None,
                source_read_p95_us=None,
                source_read_p99_us=None,
                transform_write_avg_us=None,
                transform_write_p50_us=None,
                transform_write_p95_us=None,
                transform_write_p99_us=None,
                verify_read_avg_us=None,
                verify_read_p50_us=None,
                verify_read_p95_us=None,
                verify_read_p99_us=None,
                write_avg_latency_us=None,
                write_p50_latency_us=None,
                write_p95_latency_us=None,
                write_p99_latency_us=None,
                read_avg_latency_us=None,
                read_p50_latency_us=None,
                read_p95_latency_us=None,
                read_p99_latency_us=None,
                sync_wait_seconds=None,
                image_bytes=None,
                transfer_bytes=None,
                logical_write_bytes=None,
                throughput_mib_per_s=None,
                image_mib=None,
                checksum=None,
                verify_checksum=None,
                flush_count=None,
                source_reopen_ok=None,
                transformed_reopen_ok=None,
                data_ok=None,
                relative_speedup=None,
                app_user_cpu_seconds=None,
                app_system_cpu_seconds=None,
                app_maxrss_kib=None,
                app_voluntary_ctx_switches=None,
                app_involuntary_ctx_switches=None,
                worker_user_cpu_seconds=None,
                worker_system_cpu_seconds=None,
                worker_maxrss_kib=None,
                worker_voluntary_ctx_switches=None,
                worker_involuntary_ctx_switches=None,
                **strace_row_fields(None),
                status="dry_run",
                error="planned_only",
            )
            apply_protocol_sample(row, sample)
            rows.append(row)
    return rows


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Run FITS real-world benchmark matrix and emit run-level artifacts "
            "(results.csv, manifest.json, decision.out, env_summary.json, logs/)."
        )
    )
    parser.add_argument(
        "--backends",
        type=parse_backends,
        default=list(BACKENDS),
        help="Comma-separated backend list to run. Defaults to all supported backends.",
    )
    parser.add_argument(
        "--workloads",
        type=parse_workloads,
        default=list(WORKLOADS),
        help="Comma-separated workload list to run. Initial runner only supports pipeline_transform.",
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
        help="Capture raw syscall traces via `strace -f -ttt -T` for W4 syscall-level evidence.",
    )
    parser.add_argument(
        "--bench-bin",
        default="build/tests/fits_real_world_bench",
        help="Path to the FITS real-world benchmark binary.",
    )
    parser.add_argument(
        "--width",
        type=int,
        default=DEFAULT_IMAGE_WIDTH,
        help=f"Image width in pixels. Defaults to {DEFAULT_IMAGE_WIDTH}.",
    )
    parser.add_argument(
        "--height",
        type=int,
        default=DEFAULT_IMAGE_HEIGHT,
        help=f"Image height in pixels. Defaults to {DEFAULT_IMAGE_HEIGHT}.",
    )
    parser.add_argument(
        "--flush-interval-rows",
        type=int,
        default=DEFAULT_FLUSH_INTERVAL_ROWS,
        help=f"Flush every N written rows. Defaults to {DEFAULT_FLUSH_INTERVAL_ROWS}.",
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
        "--baseline-source-root",
        help=(
            "Optional local disk root for the generated input/source FITS file. "
            "When omitted, the suite uses /var/tmp rather than tmpfs-backed /tmp."
        ),
    )
    parser.add_argument(
        "--cleanup-targets",
        action="store_true",
        help=(
            "Delete baseline/source/transformed FITS targets after each case finishes "
            "to avoid accumulating large protocol artifacts."
        ),
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Create the run artifact contract without executing the benchmark binary or tachyon_worker.",
    )
    args = parser.parse_args()
    if args.width <= 0:
        parser.error("--width must be > 0")
    if args.height <= 0:
        parser.error("--height must be > 0")
    if args.flush_interval_rows < 0:
        parser.error("--flush-interval-rows must be >= 0")
    if args.warmup_runs < 0:
        parser.error("--warmup-runs must be >= 0")
    if args.repeat <= 0:
        parser.error("--repeat must be > 0")
    return args


def main() -> int:
    args = parse_args()
    repo_root = pathlib.Path(__file__).resolve().parents[2]
    if args.target_root:
        args.target_root = str(resolve_path(repo_root, args.target_root))
    if args.baseline_source_root:
        args.baseline_source_root = str(resolve_path(repo_root, args.baseline_source_root))
    if args.capture_strace_summary and args.capture_strace_detail:
        print("Error: --capture-strace-summary and --capture-strace-detail are mutually exclusive", file=sys.stderr)
        return 1
    try:
        protocol_samples = build_protocol_samples(args.warmup_runs, args.repeat)
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    started_at_dt = utc_now()
    run_id = args.run_id or default_run_id(started_at_dt)
    artifacts = build_artifacts(repo_root, args, run_id)
    bench_bin = resolve_path(repo_root, args.bench_bin)
    mode = "DRY_RUN" if args.dry_run else "EXECUTION"
    selected_backends = list(args.backends)
    selected_workloads = list(args.workloads)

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
                selected_backends,
                selected_workloads,
                args.width,
                args.height,
                args.flush_interval_rows,
                artifacts.run_id,
                args.target_root,
                args.baseline_source_root,
                protocol_samples,
            )
            plan_log = artifacts.logs_dir / "dry_run_plan.log"
            plan_lines = [
                f"run_id={artifacts.run_id}",
                f"mode={mode}",
                f"bench_bin={bench_bin}",
                f"warmup_runs={args.warmup_runs}",
                f"repeat={args.repeat}",
                f"capture_strace_summary={int(args.capture_strace_summary)}",
                f"cleanup_targets={int(args.cleanup_targets)}",
                f"baseline_source_root={args.baseline_source_root or DEFAULT_LOCAL_DISK_ROOT}",
                f"width={args.width}",
                f"height={args.height}",
                f"flush_interval_rows={args.flush_interval_rows}",
            ]
            for case in planned_cases(
                selected_backends,
                selected_workloads,
                artifacts.run_id,
                args.target_root,
                args.baseline_source_root,
            ):
                for sample in protocol_samples:
                    isolation = build_case_isolation(
                        artifacts.run_id,
                        case["backend"],
                        case["workload"],
                    )
                    log_stem = case_log_stem(
                        case["backend"],
                        case["workload"],
                        sample,
                    )
                    command = bench_command(
                        repo_root,
                        bench_bin,
                        case["backend"],
                        case["workload"],
                        CasePaths(
                            baseline_source_path=case["baseline_source_path"],
                            target_source_path=case["target_source_path"],
                            target_transformed_path=case["target_transformed_path"],
                        ),
                        args.width,
                        args.height,
                        args.flush_interval_rows,
                        artifacts.logs_dir / f"{log_stem}.events.jsonl",
                    )
                    if args.capture_strace_summary:
                        command = [
                            "strace",
                            "-f",
                            "-c",
                            "-o",
                            str(artifacts.logs_dir / f"{log_stem}.strace_summary.log"),
                            "--",
                            *command,
                        ]
                    plan_lines.append(
                        "planned_case "
                        f"backend={case['backend']} workload={case['workload']} "
                        f"label={case['label']} sample_kind={sample.sample_kind} sample_index={sample.sample_index} "
                        f"sample_sequence={sample.sample_sequence} temperature_label={sample.temperature_label} "
                        f"baseline_source_path={case['baseline_source_path']} "
                        f"target_source_path={case['target_source_path']} "
                        f"target_transformed_path={case['target_transformed_path']} "
                        f"width={args.width} height={args.height} flush_interval_rows={args.flush_interval_rows}"
                    )
                    if isolation is not None:
                        plan_lines.append(
                            "planned_isolation "
                            f"backend={case['backend']} workload={case['workload']} sample={sample.label} "
                            f"shm_name={isolation.shm_name} shm_object_path={isolation.shm_object_path}"
                        )
                    plan_lines.append(f"planned_command {shell_join(command)}")
            write_case_log(plan_log, "\n".join(plan_lines) + "\n")
            print(f"[dry-run] run_id={artifacts.run_id} output_dir={artifacts.output_dir}")
            status = "DRY_RUN_READY"
            exit_code = 0
        else:
            if not bench_bin.exists():
                print(f"Error: benchmark binary not found: {bench_bin}", file=sys.stderr)
                setup_paths = CasePaths("", "", "")
                rows = [
                    failed_row(
                        timestamp=utc_iso(),
                        backend="<setup>",
                        workload="<setup>",
                        paths=setup_paths,
                        error=f"benchmark binary not found: {bench_bin}",
                        width=args.width,
                        height=args.height,
                        flush_interval_rows=args.flush_interval_rows,
                    )
                ]
                status = "FAILED"
                exit_code = 1
            else:
                for workload in selected_workloads:
                    for backend in selected_backends:
                        for sample in protocol_samples:
                            print(
                                f"[run] backend={backend} "
                                f"workload={workload} sample={sample.label}"
                            )
                            row = run_single(
                                repo_root=repo_root,
                                bench_bin=bench_bin,
                                output_dir=artifacts.output_dir,
                                run_id=artifacts.run_id,
                                backend=backend,
                                workload=workload,
                                width=args.width,
                                height=args.height,
                                flush_interval_rows=args.flush_interval_rows,
                                capture_strace_summary=args.capture_strace_summary,
                                capture_strace_detail=args.capture_strace_detail,
                                logs_dir=artifacts.logs_dir,
                                target_root=args.target_root,
                                baseline_source_root=args.baseline_source_root,
                                cleanup_targets=args.cleanup_targets,
                                sample=sample,
                            )
                            apply_protocol_sample(row, sample)
                            rows.append(row)
                            if should_capture_runtime_telemetry(backend, sample.sample_kind):
                                stem = case_log_stem(
                                    backend,
                                    workload,
                                    sample,
                                )
                                runtime_paths = build_runtime_telemetry_paths(artifacts.output_dir, stem)
                                runtime_telemetry_entries.append(
                                    telemetry_manifest_entry(
                                        runtime_paths,
                                        backend=backend,
                                        workload=workload,
                                        sample_kind=sample.sample_kind,
                                        sample_index=sample.sample_index,
                                        sample_sequence=sample.sample_sequence,
                                        case_log_stem=stem,
                                    )
                                )
                            if row.status == "ok":
                                throughput_text = "n/a"
                                if row.throughput_mib_per_s is not None:
                                    throughput_text = f"{row.throughput_mib_per_s:.3f} MiB/s"
                                elapsed_text = "n/a"
                                if row.elapsed_seconds is not None:
                                    elapsed_text = f"{row.elapsed_seconds:.3f}s"
                                print(
                                    f"[ok] backend={backend} workload={workload} sample={sample.label} "
                                    f"throughput={throughput_text} elapsed={elapsed_text}"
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
            suite_name="fits_real_world_suite",
            run_id=artifacts.run_id,
            mode=mode,
            status=status,
            warmup_runs=args.warmup_runs,
            repeat=args.repeat,
            rows=rows,
            group_fields=(
                "backend",
                "workload",
                "mode",
                "width",
                "height",
                "flush_interval_rows",
            ),
            metric_fields=(
                "elapsed_seconds",
                "throughput_mib_per_s",
                "write_seconds",
                "read_transform_seconds",
                "verify_seconds",
                "flush_seconds",
                "close_seconds",
                "write_avg_latency_us",
                "write_p50_latency_us",
                "write_p95_latency_us",
                "write_p99_latency_us",
                "read_avg_latency_us",
                "read_p50_latency_us",
                "read_p95_latency_us",
                "read_p99_latency_us",
                "sync_wait_seconds",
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
        )

    print(f"Results written to: {artifacts.result_csv}")
    print(f"Aggregate summary written to: {artifacts.aggregate_summary_path}")
    print(f"Manifest written to: {artifacts.manifest_path}")
    print(f"Runtime telemetry manifest written to: {artifacts.runtime_telemetry_manifest_path}")
    print(f"Decision written to: {artifacts.decision_path}")
    for line in format_aggregate_summary_lines(
        aggregate_summary,
        label_fields=("backend", "workload"),
        preferred_metrics=("elapsed_seconds", "throughput_mib_per_s"),
    ):
        print(line)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
