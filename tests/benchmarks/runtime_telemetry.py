#!/usr/bin/env python3
from __future__ import annotations

import csv
import json
import os
import pathlib
import shlex
import subprocess
import threading
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence


RUNTIME_TELEMETRY_DIRNAME = "runtime_telemetry"
RUNTIME_TELEMETRY_MANIFEST = "runtime_telemetry_manifest.json"
DEFAULT_SAMPLE_INTERVAL_SEC = 0.5
MECHANISM_TIMESERIES_FIELDS = (
    "sample_idx",
    "ts_monotonic_ns",
    "ts_since_start_sec",
    "reason_tag",
    "pool_total_pages",
    "pool_used_pages",
    "pool_free_pages",
    "mpu_queue_pending",
    "mpu_queue_inflight",
    "upload_part_requests",
    "range_get_requests",
    "range_get_bytes",
    "event_read_miss_total",
    "backpressure_enter_throttled_total",
    "backpressure_exit_throttled_total",
    "backpressure_wait_wakeup_total",
    "backpressure_wait_timeout_total",
    "backpressure_gate_state",
)
POOL_TIMESERIES_FIELDS = (
    "sample_idx",
    "ts_monotonic_ns",
    "ts_since_start_sec",
    "tracked_path",
    "session_id",
    "system_state",
    "used_pages",
    "free_pages",
    "dirty_pages",
    "pinned_pages",
    "dirty_orphan_files",
    "backpressure_gate_state",
    "backpressure_high_pages",
    "backpressure_low_pages",
    "pressure_authority_phase",
    "pressure_authority_owner",
    "sync_request_seq",
    "sync_ack_seq",
    "sync_gap",
    "sync_requested_generation",
    "sync_acked_generation",
    "generation_gap",
    "max_write_epoch",
    "max_committed_epoch",
    "commit_lag",
    "resident_pages",
    "file_dirty_pages",
    "file_pinned_pages",
    "dirty_orphan",
)


@dataclass(frozen=True)
class RuntimeTelemetryPaths:
    case_id: str
    root_dir: pathlib.Path
    metadata_json: pathlib.Path
    pool_timeseries_csv: pathlib.Path
    mechanism_timeseries_csv: pathlib.Path
    application_events_jsonl: pathlib.Path
    application_timeseries_csv: pathlib.Path
    lifecycle_events_jsonl: pathlib.Path
    summary_json: pathlib.Path


def build_runtime_telemetry_paths(output_dir: pathlib.Path, case_id: str) -> RuntimeTelemetryPaths:
    root_dir = output_dir / RUNTIME_TELEMETRY_DIRNAME / case_id
    return RuntimeTelemetryPaths(
        case_id=case_id,
        root_dir=root_dir,
        metadata_json=root_dir / "metadata.json",
        pool_timeseries_csv=root_dir / "pool_timeseries.csv",
        mechanism_timeseries_csv=root_dir / "mechanism_timeseries.csv",
        application_events_jsonl=root_dir / "application_events.jsonl",
        application_timeseries_csv=root_dir / "application_timeseries.csv",
        lifecycle_events_jsonl=root_dir / "lifecycle_events.jsonl",
        summary_json=root_dir / "summary.json",
    )


def ensure_runtime_telemetry_dir(paths: RuntimeTelemetryPaths) -> None:
    paths.root_dir.mkdir(parents=True, exist_ok=True)


def write_runtime_telemetry_manifest(path: pathlib.Path, entries: Sequence[Dict[str, Any]]) -> None:
    payload = {"schema_version": 1, "entries": list(entries)}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def write_runtime_telemetry_metadata(path: pathlib.Path, payload: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def telemetry_manifest_entry(
    paths: RuntimeTelemetryPaths,
    *,
    backend: str,
    workload: str,
    sample_kind: str,
    sample_index: Optional[int],
    sample_sequence: Optional[int],
    case_log_stem: str,
) -> Dict[str, Any]:
    return {
        "backend": backend,
        "workload": workload,
        "sample_kind": sample_kind,
        "sample_index": sample_index,
        "sample_sequence": sample_sequence,
        "case_log_stem": case_log_stem,
        "telemetry_dir": str(paths.root_dir),
        "pool_timeseries_csv": str(paths.pool_timeseries_csv),
        "mechanism_timeseries_csv": str(paths.mechanism_timeseries_csv),
        "application_events_jsonl": str(paths.application_events_jsonl),
        "application_timeseries_csv": str(paths.application_timeseries_csv),
    }


def build_application_timeseries_from_events(events_path: pathlib.Path, csv_path: pathlib.Path) -> int:
    try:
        raw_lines = events_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return 0
    rows: List[Dict[str, Any]] = []
    base_ts: Optional[int] = None
    for raw_line in raw_lines:
        raw_line = raw_line.strip()
        if not raw_line:
            continue
        try:
            event = json.loads(raw_line)
        except json.JSONDecodeError:
            continue
        ts_monotonic_ns = optional_int(event.get("ts_monotonic_ns"))
        if ts_monotonic_ns is None:
            continue
        if base_ts is None:
            base_ts = ts_monotonic_ns
        rows.append(
            {
                "sample_idx": len(rows) + 1,
                "ts_monotonic_ns": ts_monotonic_ns,
                "ts_since_start_sec": f"{(ts_monotonic_ns - base_ts) / 1_000_000_000.0:.6f}",
                "event": event.get("event", ""),
                "phase": event.get("phase") or event.get("stage") or "",
                "stage": event.get("stage", ""),
                "target": event.get("target", ""),
                "completed_ops": optional_int(event.get("completed_ops")),
                "write_ops": optional_int(event.get("write_ops")),
                "read_ops": optional_int(event.get("read_ops")),
                "fsync_count": optional_int(event.get("fsync_count")),
                "transfer_bytes": optional_int(event.get("transfer_bytes")),
                "logical_write_bytes": optional_int(event.get("logical_write_bytes")),
                "rows_completed": optional_int(event.get("row")),
                "row_width": optional_int(event.get("count")),
                "write_p95_us": event.get("write_p95_us"),
                "write_p99_us": event.get("write_p99_us"),
                "read_p95_us": event.get("read_p95_us"),
                "read_p99_us": event.get("read_p99_us"),
                "fsync_p95_us": event.get("fsync_p95_us"),
                "fsync_p99_us": event.get("fsync_p99_us"),
                "duration_us": event.get("duration_us"),
                "status": event.get("status", ""),
            }
        )
    if not rows:
        return 0
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    with csv_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(
            fh,
            fieldnames=[
                "sample_idx",
                "ts_monotonic_ns",
                "ts_since_start_sec",
                "event",
                "phase",
                "stage",
                "target",
                "completed_ops",
                "write_ops",
                "read_ops",
                "fsync_count",
                "transfer_bytes",
                "logical_write_bytes",
                "rows_completed",
                "row_width",
                "write_p95_us",
                "write_p99_us",
                "read_p95_us",
                "read_p99_us",
                "fsync_p95_us",
                "fsync_p99_us",
                "duration_us",
                "status",
            ],
        )
        writer.writeheader()
        writer.writerows(rows)
    return len(rows)


def should_capture_runtime_telemetry(backend: str, sample_kind: str) -> bool:
    return backend == "tachyon" and sample_kind == "measured"


def parse_log_key_values(line: str) -> Dict[str, str]:
    parsed: Dict[str, str] = {}
    for token in line.split():
        if "=" not in token:
            continue
        key, value = token.split("=", 1)
        parsed[key] = value.rstrip(",")
    return parsed


def optional_int(value: Any) -> Optional[int]:
    if value in (None, ""):
        return None
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return None


def monotonic_now_ns() -> int:
    return time.monotonic_ns()


def load_sourced_env(env_path: pathlib.Path) -> Dict[str, str]:
    if not env_path.is_file():
        return {}
    command = f"set -a && source {shlex.quote(str(env_path))} >/dev/null 2>&1 && env -0"
    proc = subprocess.run(
        ["bash", "-lc", command],
        capture_output=True,
        text=False,
        check=False,
    )
    if proc.returncode != 0:
        return {}
    parsed: Dict[str, str] = {}
    for entry in proc.stdout.split(b"\0"):
        if not entry or b"=" not in entry:
            continue
        key, value = entry.split(b"=", 1)
        parsed[key.decode("utf-8", errors="ignore")] = value.decode("utf-8", errors="ignore")
    return parsed


class WorkerTelemetryCapture:
    def __init__(self, raw_log_path: pathlib.Path, mechanism_csv_path: pathlib.Path) -> None:
        self._raw_log_path = raw_log_path
        self._mechanism_csv_path = mechanism_csv_path
        self._raw_log_fp = None
        self._mechanism_fp = None
        self._mechanism_writer: Optional[csv.DictWriter] = None
        self._thread: Optional[threading.Thread] = None
        self._stream = None
        self._start_ns: Optional[int] = None
        self._line_count = 0
        self._mechanism_sample_count = 0
        self._errors: List[str] = []

    def start(self, proc: subprocess.Popen) -> None:
        if proc.stdout is None:
            raise RuntimeError("worker telemetry capture requires stdout=PIPE")
        self._raw_log_path.parent.mkdir(parents=True, exist_ok=True)
        self._mechanism_csv_path.parent.mkdir(parents=True, exist_ok=True)
        self._raw_log_fp = self._raw_log_path.open("w", encoding="utf-8")
        self._mechanism_fp = self._mechanism_csv_path.open("w", newline="", encoding="utf-8")
        self._mechanism_writer = csv.DictWriter(self._mechanism_fp, fieldnames=list(MECHANISM_TIMESERIES_FIELDS))
        self._mechanism_writer.writeheader()
        self._mechanism_fp.flush()
        self._stream = proc.stdout
        self._start_ns = monotonic_now_ns()
        self._thread = threading.Thread(target=self._run, name=f"worker-telemetry-{proc.pid}", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        assert self._stream is not None
        for raw_line in self._stream:
            line = raw_line if isinstance(raw_line, str) else raw_line.decode("utf-8", errors="replace")
            self._line_count += 1
            if self._raw_log_fp is not None:
                self._raw_log_fp.write(line)
                self._raw_log_fp.flush()
            if "bench_q3_v1" in line:
                self._append_mechanism_row(line.rstrip("\n"))

    def _append_mechanism_row(self, line: str) -> None:
        if self._mechanism_writer is None or self._start_ns is None:
            return
        now_ns = monotonic_now_ns()
        parsed = parse_log_key_values(line)
        row: Dict[str, Any] = {
            "sample_idx": self._mechanism_sample_count + 1,
            "ts_monotonic_ns": now_ns,
            "ts_since_start_sec": f"{(now_ns - self._start_ns) / 1_000_000_000.0:.6f}",
            "reason_tag": parsed.get("reason_tag", ""),
            "pool_total_pages": optional_int(parsed.get("pool_total_pages")),
            "pool_used_pages": optional_int(parsed.get("pool_used_pages")),
            "pool_free_pages": optional_int(parsed.get("pool_free_pages")),
            "mpu_queue_pending": optional_int(parsed.get("mpu_queue_pending")),
            "mpu_queue_inflight": optional_int(parsed.get("mpu_queue_inflight")),
            "upload_part_requests": optional_int(parsed.get("upload_part_requests")),
            "range_get_requests": optional_int(parsed.get("range_get_requests")),
            "range_get_bytes": optional_int(parsed.get("range_get_bytes")),
            "event_read_miss_total": optional_int(parsed.get("event_read_miss_total")),
            "backpressure_enter_throttled_total": optional_int(parsed.get("backpressure_enter_throttled_total")),
            "backpressure_exit_throttled_total": optional_int(parsed.get("backpressure_exit_throttled_total")),
            "backpressure_wait_wakeup_total": optional_int(parsed.get("backpressure_wait_wakeup_total")),
            "backpressure_wait_timeout_total": optional_int(parsed.get("backpressure_wait_timeout_total")),
            "backpressure_gate_state": parsed.get("backpressure_gate_state", ""),
        }
        self._mechanism_writer.writerow(row)
        assert self._mechanism_fp is not None
        self._mechanism_fp.flush()
        self._mechanism_sample_count += 1

    def stop(self) -> None:
        if self._thread is not None:
            self._thread.join(timeout=5.0)
            self._thread = None
        if self._stream is not None:
            try:
                self._stream.close()
            except Exception:
                pass
            self._stream = None
        if self._raw_log_fp is not None:
            try:
                self._raw_log_fp.close()
            except Exception:
                pass
            self._raw_log_fp = None
        if self._mechanism_fp is not None:
            try:
                self._mechanism_fp.close()
            except Exception:
                pass
            self._mechanism_fp = None

    def summary(self) -> Dict[str, Any]:
        return {
            "worker_log_line_count": self._line_count,
            "mechanism_sample_count": self._mechanism_sample_count,
            "errors": list(self._errors),
        }


class RecoverStatsSampler:
    def __init__(
        self,
        repo_root: pathlib.Path,
        pool_csv_path: pathlib.Path,
        *,
        env: Dict[str, str],
        tracked_paths: Sequence[str],
        sample_interval_sec: float = DEFAULT_SAMPLE_INTERVAL_SEC,
    ) -> None:
        self._repo_root = repo_root
        self._recover_bin = repo_root / "build/src/tachyon_recover"
        self._pool_csv_path = pool_csv_path
        self._env = dict(os.environ)
        self._env.update(load_sourced_env(repo_root / "tachyon.env"))
        self._env.update(env)
        self._tracked_paths = [path for path in tracked_paths if path]
        self._sample_interval_sec = sample_interval_sec
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._pool_fp = None
        self._pool_writer: Optional[csv.DictWriter] = None
        self._start_ns: Optional[int] = None
        self._sample_count = 0
        self._error_count = 0
        self._errors: List[str] = []

    def start(self) -> None:
        self._pool_csv_path.parent.mkdir(parents=True, exist_ok=True)
        self._pool_fp = self._pool_csv_path.open("w", newline="", encoding="utf-8")
        self._pool_writer = csv.DictWriter(self._pool_fp, fieldnames=list(POOL_TIMESERIES_FIELDS))
        self._pool_writer.writeheader()
        self._pool_fp.flush()
        self._start_ns = monotonic_now_ns()
        self._thread = threading.Thread(target=self._run, name="recover-stats-sampler", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=max(2.0, self._sample_interval_sec * 4.0))
            self._thread = None
        if self._pool_fp is not None:
            try:
                self._pool_fp.close()
            except Exception:
                pass
            self._pool_fp = None

    def _run(self) -> None:
        while not self._stop_event.is_set():
            self._sample_once()
            self._stop_event.wait(self._sample_interval_sec)

    def _sample_once(self) -> None:
        if not self._recover_bin.is_file():
            self._record_error(f"missing recover binary: {self._recover_bin}")
            return
        try:
            proc = subprocess.run(
                [str(self._recover_bin), "stats", "--json"],
                cwd=str(self._repo_root),
                env=self._env,
                capture_output=True,
                text=True,
                timeout=5.0,
                check=False,
            )
        except Exception as exc:
            self._record_error(f"stats invocation failed: {exc}")
            return
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or f"rc={proc.returncode}").strip()
            self._record_error(f"stats returned {proc.returncode}: {detail[:240]}")
            return
        try:
            payload = json.loads(proc.stdout)
        except json.JSONDecodeError as exc:
            self._record_error(f"stats json decode failed: {exc}")
            return
        self._append_rows(payload)

    def _append_rows(self, payload: Dict[str, Any]) -> None:
        if self._pool_writer is None or self._start_ns is None:
            return
        now_ns = monotonic_now_ns()
        system_state = ((payload.get("system_state") or {}).get("name") or "")
        pool = payload.get("pool") or {}
        backpressure = payload.get("backpressure") or {}
        pressure_authority = payload.get("pressure_authority") or {}
        tracked_by_name = {
            str(item.get("filename") or ""): item
            for item in (payload.get("tracked_files") or [])
            if item is not None
        }

        if self._tracked_paths:
            tracked_targets = list(self._tracked_paths)
        else:
            tracked_targets = [""]

        for tracked_path in tracked_targets:
            item = tracked_by_name.get(tracked_path) or {}
            sync_request_seq = optional_int(item.get("sync_request_seq"))
            sync_ack_seq = optional_int(item.get("sync_ack_seq"))
            sync_requested_generation = optional_int(item.get("sync_requested_generation"))
            sync_acked_generation = optional_int(item.get("sync_acked_generation"))
            max_write_epoch = optional_int(item.get("max_write_epoch"))
            max_committed_epoch = optional_int(item.get("max_committed_epoch"))
            row: Dict[str, Any] = {
                "sample_idx": self._sample_count + 1,
                "ts_monotonic_ns": now_ns,
                "ts_since_start_sec": f"{(now_ns - self._start_ns) / 1_000_000_000.0:.6f}",
                "tracked_path": tracked_path,
                "session_id": optional_int(payload.get("session_id")),
                "system_state": system_state,
                "used_pages": optional_int(pool.get("used_pages")),
                "free_pages": optional_int(pool.get("free_pages")),
                "dirty_pages": optional_int(pool.get("dirty_pages")),
                "pinned_pages": optional_int(pool.get("pinned_pages")),
                "dirty_orphan_files": optional_int(pool.get("dirty_orphan_files")),
                "backpressure_gate_state": backpressure.get("gate_state", ""),
                "backpressure_high_pages": optional_int(backpressure.get("high_pages")),
                "backpressure_low_pages": optional_int(backpressure.get("low_pages")),
                "pressure_authority_phase": pressure_authority.get("phase", ""),
                "pressure_authority_owner": pressure_authority.get("owner", ""),
                "sync_request_seq": sync_request_seq,
                "sync_ack_seq": sync_ack_seq,
                "sync_gap": (
                    None
                    if sync_request_seq is None or sync_ack_seq is None
                    else max(0, sync_request_seq - sync_ack_seq)
                ),
                "sync_requested_generation": sync_requested_generation,
                "sync_acked_generation": sync_acked_generation,
                "generation_gap": (
                    None
                    if sync_requested_generation is None or sync_acked_generation is None
                    else max(0, sync_requested_generation - sync_acked_generation)
                ),
                "max_write_epoch": max_write_epoch,
                "max_committed_epoch": max_committed_epoch,
                "commit_lag": (
                    None
                    if max_write_epoch is None or max_committed_epoch is None
                    else max(0, max_write_epoch - max_committed_epoch)
                ),
                "resident_pages": optional_int(item.get("resident_pages")),
                "file_dirty_pages": optional_int(item.get("dirty_pages")),
                "file_pinned_pages": optional_int(item.get("pinned_pages")),
                "dirty_orphan": item.get("dirty_orphan"),
            }
            self._pool_writer.writerow(row)
        assert self._pool_fp is not None
        self._pool_fp.flush()
        self._sample_count += 1

    def _record_error(self, message: str) -> None:
        self._error_count += 1
        if len(self._errors) < 8:
            self._errors.append(message)

    def summary(self) -> Dict[str, Any]:
        return {
            "sample_count": self._sample_count,
            "error_count": self._error_count,
            "errors": list(self._errors),
            "tracked_paths": list(self._tracked_paths),
            "sample_interval_sec": self._sample_interval_sec,
        }
