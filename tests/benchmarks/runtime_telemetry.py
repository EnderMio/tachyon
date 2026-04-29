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
    "remote_closeout_queue_observed",
    "remote_closeout_queue_pending",
    "remote_closeout_queue_inflight",
    "put_object_requests",
    "create_multipart_upload_requests",
    "upload_part_requests",
    "complete_multipart_upload_requests",
    "abort_multipart_upload_requests",
    "range_get_requests",
    "range_get_bytes",
    "event_read_miss_total",
    "backpressure_enter_throttled_total",
    "backpressure_exit_throttled_total",
    "backpressure_wait_wakeup_total",
    "backpressure_wait_timeout_total",
    "backpressure_gate_state",
    "gate_episode_count",
    "gate_episode_duration_ns_total",
    "gate_episode_duration_ns_max",
    "gate_episode_duration_ns_mean",
    "evicted_pages_during_gate_episode_total",
    "evicted_pages_during_gate_episode_max",
    "evicted_pages_during_gate_episode_mean",
    "mu_evict_observed_mib_per_s",
    "notify_open_source",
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
    "local_visible_generation",
    "remote_committed_generation",
    "generation_gap",
    "max_write_epoch",
    "max_committed_epoch",
    "commit_lag",
    "resident_pages",
    "file_pending_remote_commit_pages",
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


def optional_float(value: Any) -> Optional[float]:
    if value in (None, ""):
        return None
    try:
        return float(str(value))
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


def build_recover_env(repo_root: pathlib.Path, env: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    merged = dict(os.environ)
    merged.update(load_sourced_env(repo_root / "tachyon.env"))
    if env:
        merged.update(env)
    return merged


def recover_binary_path(repo_root: pathlib.Path, env: Optional[Dict[str, str]] = None) -> pathlib.Path:
    build_dir_value = None if env is None else env.get("TACHYON_BUILD_DIR")
    if build_dir_value:
        build_dir = pathlib.Path(build_dir_value)
        if not build_dir.is_absolute():
            build_dir = repo_root / build_dir
    else:
        build_dir = repo_root / "build"
    return build_dir / "src/tachyon_recover"


def run_recover_stats_json(
    repo_root: pathlib.Path,
    *,
    env: Optional[Dict[str, str]] = None,
    timeout_sec: float = 5.0,
) -> Dict[str, Any]:
    recover_env = build_recover_env(repo_root, env)
    recover_bin = recover_binary_path(repo_root, recover_env)
    if not recover_bin.is_file():
        raise RuntimeError(f"missing recover binary: {recover_bin}")
    proc = subprocess.run(
        [str(recover_bin), "stats", "--json"],
        cwd=str(repo_root),
        env=recover_env,
        capture_output=True,
        text=True,
        timeout=timeout_sec,
        check=False,
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or f"rc={proc.returncode}").strip()
        raise RuntimeError(f"tachyon_recover stats --json failed: {detail[:240]}")
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"tachyon_recover stats --json decode failed: {exc}") from exc


def find_tracked_file_state(stats_payload: Dict[str, Any], tracked_path: str) -> Optional[Dict[str, Any]]:
    for item in stats_payload.get("tracked_files") or []:
        if str(item.get("filename") or "") == tracked_path:
            return item
    return None


def wait_for_background_object_store_completion(
    repo_root: pathlib.Path,
    *,
    env: Optional[Dict[str, str]],
    tracked_path: str,
    timeout_sec: float = 35.0,
) -> Dict[str, Any]:
    result: Dict[str, Any] = {
        "status": "not_started",
        "tracked_path": tracked_path,
        "slot_id": None,
        "target_generation": None,
        "remote_committed_generation_before": None,
        "remote_committed_generation_after": None,
        "stats_session_id": None,
        "stdout": "",
        "stderr": "",
    }

    stats_payload = run_recover_stats_json(repo_root, env=env)
    result["stats_session_id"] = optional_int(stats_payload.get("session_id"))
    tracked = find_tracked_file_state(stats_payload, tracked_path)
    if tracked is None:
        result["status"] = "tracked_path_not_found"
        return result

    slot_id = optional_int(tracked.get("slot_id"))
    target_generation = optional_int(tracked.get("local_visible_generation"))
    remote_before = optional_int(tracked.get("remote_committed_generation"))
    result["slot_id"] = slot_id
    result["target_generation"] = target_generation
    result["remote_committed_generation_before"] = remote_before

    if slot_id is None:
        result["status"] = "slot_id_missing"
        return result
    if target_generation is None or target_generation <= 0:
        recover_env = build_recover_env(repo_root, env)
        recover_bin = recover_binary_path(repo_root, recover_env)
        recover_proc = subprocess.run(
            [str(recover_bin), "recover", str(slot_id)],
            cwd=str(repo_root),
            env=recover_env,
            capture_output=True,
            text=True,
            timeout=timeout_sec,
            check=False,
        )
        result["stdout"] = recover_proc.stdout
        result["stderr"] = recover_proc.stderr
        if recover_proc.returncode != 0:
            result["status"] = f"recover_failed:{recover_proc.returncode}"
            return result

        refresh_payload = run_recover_stats_json(repo_root, env=env)
        refreshed = find_tracked_file_state(refresh_payload, tracked_path)
        if refreshed is None:
            result["status"] = "tracked_path_missing_after_recover"
            return result
        target_generation = optional_int(refreshed.get("local_visible_generation"))
        remote_before = optional_int(refreshed.get("remote_committed_generation"))
        result["target_generation"] = target_generation
        result["remote_committed_generation_before"] = remote_before
        if target_generation is None or target_generation <= 0:
            result["status"] = "target_generation_missing_after_recover"
            return result

    recover_env = build_recover_env(repo_root, env)
    recover_bin = recover_binary_path(repo_root, recover_env)
    proc = subprocess.run(
        [str(recover_bin), "commit_complete", str(slot_id), str(target_generation)],
        cwd=str(repo_root),
        env=recover_env,
        capture_output=True,
        text=True,
        timeout=timeout_sec,
        check=False,
    )
    result["stdout"] = (result["stdout"] + proc.stdout) if result["stdout"] else proc.stdout
    result["stderr"] = (result["stderr"] + proc.stderr) if result["stderr"] else proc.stderr

    try:
        after_payload = run_recover_stats_json(repo_root, env=env)
        tracked_after = find_tracked_file_state(after_payload, tracked_path)
        if tracked_after is not None:
            result["remote_committed_generation_after"] = optional_int(
                tracked_after.get("remote_committed_generation")
            )
    except RuntimeError as exc:
        if proc.returncode == 0:
            result["status"] = f"post_stats_failed:{exc}"
            return result

    result["status"] = "ok" if proc.returncode == 0 else f"commit_complete_failed:{proc.returncode}"
    return result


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
            "remote_closeout_queue_observed": optional_int(parsed.get("remote_closeout_queue_observed")),
            "remote_closeout_queue_pending": optional_int(parsed.get("remote_closeout_queue_pending")),
            "remote_closeout_queue_inflight": optional_int(parsed.get("remote_closeout_queue_inflight")),
            "put_object_requests": optional_int(parsed.get("put_object_requests")),
            "create_multipart_upload_requests": optional_int(parsed.get("create_multipart_upload_requests")),
            "upload_part_requests": optional_int(parsed.get("upload_part_requests")),
            "complete_multipart_upload_requests": optional_int(parsed.get("complete_multipart_upload_requests")),
            "abort_multipart_upload_requests": optional_int(parsed.get("abort_multipart_upload_requests")),
            "range_get_requests": optional_int(parsed.get("range_get_requests")),
            "range_get_bytes": optional_int(parsed.get("range_get_bytes")),
            "event_read_miss_total": optional_int(parsed.get("event_read_miss_total")),
            "backpressure_enter_throttled_total": optional_int(parsed.get("backpressure_enter_throttled_total")),
            "backpressure_exit_throttled_total": optional_int(parsed.get("backpressure_exit_throttled_total")),
            "backpressure_wait_wakeup_total": optional_int(parsed.get("backpressure_wait_wakeup_total")),
            "backpressure_wait_timeout_total": optional_int(parsed.get("backpressure_wait_timeout_total")),
            "backpressure_gate_state": parsed.get("backpressure_gate_state", ""),
            "gate_episode_count": optional_int(parsed.get("gate_episode_count")),
            "gate_episode_duration_ns_total": optional_int(parsed.get("gate_episode_duration_ns_total")),
            "gate_episode_duration_ns_max": optional_int(parsed.get("gate_episode_duration_ns_max")),
            "gate_episode_duration_ns_mean": optional_int(parsed.get("gate_episode_duration_ns_mean")),
            "evicted_pages_during_gate_episode_total": optional_int(
                parsed.get("evicted_pages_during_gate_episode_total")
            ),
            "evicted_pages_during_gate_episode_max": optional_int(
                parsed.get("evicted_pages_during_gate_episode_max")
            ),
            "evicted_pages_during_gate_episode_mean": optional_float(
                parsed.get("evicted_pages_during_gate_episode_mean")
            ),
            "mu_evict_observed_mib_per_s": optional_float(parsed.get("mu_evict_observed_mib_per_s")),
            "notify_open_source": parsed.get("notify_open_source", ""),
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
        self._pool_csv_path = pool_csv_path
        self._env = build_recover_env(repo_root, env)
        self._recover_bin = recover_binary_path(repo_root, self._env)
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
        try:
            payload = run_recover_stats_json(self._repo_root, env=self._env, timeout_sec=5.0)
        except Exception as exc:
            self._record_error(str(exc))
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
            local_visible_generation = optional_int(item.get("local_visible_generation"))
            remote_committed_generation = optional_int(item.get("remote_committed_generation"))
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
                "local_visible_generation": local_visible_generation,
                "remote_committed_generation": remote_committed_generation,
                "generation_gap": (
                    None
                    if local_visible_generation is None or remote_committed_generation is None
                    else max(0, local_visible_generation - remote_committed_generation)
                ),
                "max_write_epoch": max_write_epoch,
                "max_committed_epoch": max_committed_epoch,
                "commit_lag": (
                    None
                    if max_write_epoch is None or max_committed_epoch is None
                    else max(0, max_write_epoch - max_committed_epoch)
                ),
                "resident_pages": optional_int(item.get("resident_pages")),
                "file_pending_remote_commit_pages": optional_int(item.get("dirty_pages")),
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


def derive_runtime_completion_contract(
    application_events_path: pathlib.Path,
    mechanism_csv_path: pathlib.Path,
) -> Dict[str, Any]:
    contract: Dict[str, Any] = {
        "foreground_completion_seconds": None,
        "foreground_completion_event": "",
        "foreground_completion_observed": 0,
        "background_object_store_completion_seconds": None,
        "background_object_store_completion_source": "",
        "background_completion_checkpoint_reached": 0,
        "backend_drain_completed": 0,
        "backend_drain_completion_seconds": None,
        "background_completion_after_foreground_seconds": None,
        "backend_drain_after_foreground_seconds": None,
        "completion_contract_status": "insufficient_evidence",
    }

    app_base_ts: Optional[int] = None
    app_completion_ts: Optional[int] = None
    app_completion_event = ""
    try:
        app_lines = application_events_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        app_lines = []
    for raw_line in app_lines:
        line = raw_line.strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        ts_monotonic_ns = optional_int(event.get("ts_monotonic_ns"))
        if ts_monotonic_ns is None:
            continue
        if app_base_ts is None:
            app_base_ts = ts_monotonic_ns
        app_completion_ts = ts_monotonic_ns
        event_name = str(event.get("event") or "").strip().lower()
        if event_name == "result":
            app_completion_event = event_name
            break
        if not app_completion_event:
            app_completion_event = event_name or "event"
    if app_base_ts is not None and app_completion_ts is not None:
        contract["foreground_completion_seconds"] = (
            float(app_completion_ts - app_base_ts) / 1_000_000_000.0
        )
        contract["foreground_completion_event"] = app_completion_event or "last_event"
        contract["foreground_completion_observed"] = 1

    mechanism_rows: List[Dict[str, Any]] = []
    try:
        with mechanism_csv_path.open("r", encoding="utf-8", newline="") as fh:
            reader = csv.DictReader(fh)
            for row in reader:
                ts_monotonic_ns = optional_int(row.get("ts_monotonic_ns"))
                ts_since_start_sec = optional_float(row.get("ts_since_start_sec"))
                mechanism_rows.append(
                    {
                        "ts_monotonic_ns": ts_monotonic_ns,
                        "ts_since_start_sec": ts_since_start_sec,
                        "put_object_requests": optional_int(row.get("put_object_requests")),
                        "complete_multipart_upload_requests": optional_int(row.get("complete_multipart_upload_requests")),
                        "upload_part_requests": optional_int(row.get("upload_part_requests")),
                        "mpu_queue_pending": optional_int(row.get("mpu_queue_pending")),
                        "mpu_queue_inflight": optional_int(row.get("mpu_queue_inflight")),
                        "remote_closeout_queue_observed": optional_int(row.get("remote_closeout_queue_observed")),
                        "remote_closeout_queue_pending": optional_int(row.get("remote_closeout_queue_pending")),
                        "remote_closeout_queue_inflight": optional_int(row.get("remote_closeout_queue_inflight")),
                    }
                )
    except OSError:
        mechanism_rows = []

    if not mechanism_rows:
        return contract

    max_put = max((int(row["put_object_requests"] or 0) for row in mechanism_rows), default=0)
    max_complete = max((int(row["complete_multipart_upload_requests"] or 0) for row in mechanism_rows), default=0)
    completion_row: Optional[Dict[str, Any]] = None
    completion_idx = -1
    completion_source = ""
    if max_complete > 0:
        for idx, row in enumerate(mechanism_rows):
            if int(row["complete_multipart_upload_requests"] or 0) >= max_complete:
                completion_row = row
                completion_idx = idx
                completion_source = "complete_multipart_upload"
                break
    elif max_put > 0:
        for idx, row in enumerate(mechanism_rows):
            if int(row["put_object_requests"] or 0) >= max_put:
                completion_row = row
                completion_idx = idx
                completion_source = "put_object"
                break

    completion_seconds: Optional[float] = None
    completion_ts_monotonic_ns: Optional[int] = None
    if completion_row is not None:
        completion_ts_monotonic_ns = optional_int(completion_row.get("ts_monotonic_ns"))
        if app_base_ts is not None and completion_ts_monotonic_ns is not None:
            completion_seconds = float(completion_ts_monotonic_ns - app_base_ts) / 1_000_000_000.0
        else:
            completion_seconds = optional_float(completion_row.get("ts_since_start_sec"))
        contract["background_completion_checkpoint_reached"] = 1
        contract["background_object_store_completion_source"] = completion_source

    contract["background_object_store_completion_seconds"] = completion_seconds

    drain_row: Optional[Dict[str, Any]] = None
    if completion_idx >= 0:
        remote_queue_required = False
        for row in mechanism_rows[completion_idx:]:
            pending = row.get("mpu_queue_pending")
            inflight = row.get("mpu_queue_inflight")
            remote_pending = row.get("remote_closeout_queue_pending")
            remote_inflight = row.get("remote_closeout_queue_inflight")
            if pending is None or inflight is None:
                continue
            remote_observed = int(row.get("remote_closeout_queue_observed") or 0) == 1
            if remote_observed:
                remote_queue_required = True
            elif remote_queue_required:
                continue
            remote_pending_value = int(remote_pending) if remote_observed and remote_pending is not None else 0
            remote_inflight_value = int(remote_inflight) if remote_observed and remote_inflight is not None else 0
            if (
                int(pending) == 0
                and int(inflight) == 0
                and remote_pending_value == 0
                and remote_inflight_value == 0
            ):
                drain_row = row
                break
    if drain_row is not None:
        contract["backend_drain_completed"] = 1
        drain_ts_monotonic_ns = optional_int(drain_row.get("ts_monotonic_ns"))
        if app_base_ts is not None and drain_ts_monotonic_ns is not None:
            contract["backend_drain_completion_seconds"] = (
                float(drain_ts_monotonic_ns - app_base_ts) / 1_000_000_000.0
            )
        else:
            contract["backend_drain_completion_seconds"] = optional_float(drain_row.get("ts_since_start_sec"))

    if app_completion_ts is not None and completion_ts_monotonic_ns is not None:
        contract["background_completion_after_foreground_seconds"] = (
            float(completion_ts_monotonic_ns - app_completion_ts) / 1_000_000_000.0
        )
    if app_completion_ts is not None and drain_row is not None:
        drain_ts = optional_int(drain_row.get("ts_monotonic_ns"))
        if drain_ts is not None:
            contract["backend_drain_after_foreground_seconds"] = (
                float(drain_ts - app_completion_ts) / 1_000_000_000.0
            )

    if (
        int(contract["foreground_completion_observed"] or 0) == 1
        and int(contract["background_completion_checkpoint_reached"] or 0) == 1
        and int(contract["backend_drain_completed"] or 0) == 1
    ):
        contract["completion_contract_status"] = "ok"
    elif int(contract["background_completion_checkpoint_reached"] or 0) == 1:
        contract["completion_contract_status"] = "checkpoint_only"
    else:
        contract["completion_contract_status"] = "insufficient_evidence"
    return contract
