#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import json
import os
import pathlib
import signal
import threading
import time
import subprocess
import traceback
from typing import Any, Dict, List, Optional, Sequence

import lt2_capacity
import lt2_outputs
import lt2_verdicts
from longtest_common import (
    build_repo_runtime_env,
    default_run_id,
    detect_backend_runtime_root,
    ensure_dir,
    json_dumps,
    load_csv_rows,
    maybe_float_text,
    maybe_int_text,
    parse_optional_float,
    parse_optional_int,
    process_alive,
    read_env_file,
    resolve_path,
    run_capture,
    run_longtest_backend_s3_cleanup,
    sample_pid_fd_count,
    sample_pid_rss_kib,
    stat_path_free_bytes,
    tachyon_test_object_prefixes,
    utc_iso,
    write_env_file,
    write_json,
)

DEFAULT_OUTPUT_ROOT = pathlib.Path('/Users/ender/Workspace/.tachyon-validation/longtests')
DEFAULT_SHIM_READ_MISS_TIMEOUT_MS = 5_000
DEFAULT_SHIM_SYNC_WAIT_TIMEOUT_MS = 30_000
AUTO_BP_WAIT_TIMEOUT_MS = 0
DEFAULT_LT2_BLOCKING_WAIT_TIMEOUT_BASE_MS = 15_000
DEFAULT_LT2_BLOCKING_WAIT_TIMEOUT_PER_UPLOAD_WAVE_MS = 4_000
DEFAULT_LT2_BLOCKING_WAIT_TIMEOUT_MAX_MS = 180_000
SHIM_WAIT_CONFIG_REPORT_NAME = 'shim_wait_config.env'
GIT_COMMIT_REPORT_NAME = 'git_commit.txt'
GIT_STATUS_SHORT_REPORT_NAME = 'git_status_short.txt'
BACKEND_CLEANUP_PRE_REPORT_NAME = 'backend_s3_cleanup_pre.json'
BACKEND_CLEANUP_POST_REPORT_NAME = 'backend_s3_cleanup_post.json'
BACKEND_READY_REPORT_NAME = 'backend_ready.json'
RUNTIME_CAPACITY_GUARD_REPORT_NAME = 'runtime_capacity_guard.json'
CAPACITY_PLAN_REPORT_NAME = 'capacity_plan.json'
CAPACITY_RUNTIME_TIMESERIES_NAME = 'capacity_runtime.jsonl'
CAPACITY_VERDICT_REPORT_NAME = 'capacity_verdict.json'
SHM_JANITOR_PREFIXES = (
    'tachyon_h6b2_single_',
    'tachyon_shm_pool_',
    'h6b2_probe_',
    'h6b2_single_probe_',
    'tachyon_read_miss_probe_',
)
BACKEND_GUARD_NON_BLOCKING_STATUSES = {'ok', 'disabled'}
SHM_JANITOR_OWNER_AWARE = True
LT2_CAPACITY_MODEL_VERSION = 'lt2_capacity_v1'
LT2_CAPACITY_COMPAT_EPOCH = 1
DEFAULT_LT2_CAPACITY_RESERVE_RATIO_PCT = 15.0
DEFAULT_LT2_CAPACITY_MIN_ABS_RESERVE_BYTES = 2 * 1024 ** 3
DEFAULT_LT2_CAPACITY_MAX_ABS_RESERVE_BYTES = 16 * 1024 ** 3
DEFAULT_LT2_CAPACITY_MAX_STAGED_PARTS = 4
DEFAULT_LT2_CAPACITY_BACKEND_ALLOCATION_QUANTUM_BYTES = 1 * 1024 ** 3
DEFAULT_LT2_RUNTIME_GUARD_POLL_INTERVAL_SEC = 1.0
DEFAULT_LT2_RUNTIME_GUARD_CONSECUTIVE_BREACH_SAMPLES = 2
DEFAULT_LT2_BACKGROUND_TASK_MIN_THREADS = 10
DEFAULT_LT2_BACKGROUND_TASK_MAX_THREADS = 16
LT2_S3_MULTIPART_MIN_PART_SIZE_BYTES = 5 * 1024 ** 2
LT2_S3_MULTIPART_PREFERRED_PART_SIZE_BYTES = 8 * 1024 ** 2
DEFAULT_LOCALSTACK_ENDPOINT = 'http://127.0.0.1:4566'
DEFAULT_LOCALSTACK_VOLUME_DIR_NAME = '.localstack-volume'
DEFAULT_LOCALSTACK_ACCESS_KEY = 'test'
DEFAULT_LOCALSTACK_SECRET_KEY = 'test'

LT2_CAPACITY_MODEL_VERSION = lt2_capacity.LT2_CAPACITY_MODEL_VERSION
LT2_CAPACITY_COMPAT_EPOCH = lt2_capacity.LT2_CAPACITY_COMPAT_EPOCH
DEFAULT_LOCALSTACK_ENDPOINT = lt2_capacity.DEFAULT_LOCALSTACK_ENDPOINT
DEFAULT_LOCALSTACK_VOLUME_DIR_NAME = lt2_capacity.DEFAULT_LOCALSTACK_VOLUME_DIR_NAME
resolve_lt2_backend_profile = lt2_capacity.resolve_lt2_backend_profile
capture_filesystem_identity = lt2_capacity.capture_filesystem_identity
stat_path_capacity = lt2_capacity.stat_path_capacity
sample_capacity_free_bytes_by_root = lt2_capacity.sample_capacity_free_bytes_by_root
build_capacity_plan = lt2_capacity.build_capacity_plan
update_capacity_plan_free_before_bytes = lt2_capacity.update_capacity_plan_free_before_bytes
LT2RuntimeCapacityWatcher = lt2_capacity.LT2RuntimeCapacityWatcher
resolve_lt2_runtime_capacity_guard_config = lt2_capacity.resolve_lt2_runtime_capacity_guard_config
clamp_int = lt2_capacity.clamp_int
make_base_payload = lt2_outputs.make_base_payload
apply_shm_janitor_payload = lt2_outputs.apply_shm_janitor_payload
apply_git_snapshot_payload = lt2_outputs.apply_git_snapshot_payload
apply_backend_cleanup_payload = lt2_outputs.apply_backend_cleanup_payload
apply_lt2_runtime_capacity_guard_payload = lt2_outputs.apply_lt2_runtime_capacity_guard_payload
apply_capacity_plan_payload = lt2_outputs.apply_capacity_plan_payload
observed_profile_count = lt2_outputs.observed_profile_count
render_report = lt2_outputs.render_report
profile_has_decision = lt2_verdicts.profile_has_decision
profile_evidence_complete = lt2_verdicts.profile_evidence_complete
evidence_missing_items_set = lt2_verdicts.evidence_missing_items_set
scan_pressure_authority_event_counts = lt2_verdicts.scan_pressure_authority_event_counts
scan_pressure_authority_terminal_open_after_sample = lt2_verdicts.scan_pressure_authority_terminal_open_after_sample
has_conflicting_bench_failure_provenance = lt2_verdicts.has_conflicting_bench_failure_provenance
list_concrete_bench_failure_profiles = lt2_verdicts.list_concrete_bench_failure_profiles
pressure_evidence_override_applicable = lt2_verdicts.pressure_evidence_override_applicable
recommendation_ready = lt2_verdicts.recommendation_ready
correctness_clean = lt2_verdicts.correctness_clean
manifest_truth_clean = lt2_verdicts.manifest_truth_clean
classify_manifest_truth_row = lt2_verdicts.classify_manifest_truth_row
summarize_manifest_truth = lt2_verdicts.summarize_manifest_truth
pressure_row_metrics = lt2_verdicts.pressure_row_metrics
classify_pressure_liveness_row = lt2_verdicts.classify_pressure_liveness_row
evaluate_pressure_liveness = lt2_verdicts.evaluate_pressure_liveness
summarize_pressure_liveness = lt2_verdicts.summarize_pressure_liveness
profile_ready = lt2_verdicts.profile_ready
evaluate_capacity_comparable_run = lt2_verdicts.evaluate_capacity_comparable_run
extract_original_failure_metadata = lt2_verdicts.extract_original_failure_metadata


def ceil_div_int(numerator: int, denominator: int) -> int:
    if denominator <= 0:
        return 0
    return (max(0, int(numerator)) + int(denominator) - 1) // int(denominator)


def update_capacity_admission_payload(
    payload: Dict[str, Any],
    *,
    capacity_plan: Dict[str, Any],
    free_before_bytes: Optional[int],
    free_before_bytes_by_root: Optional[Dict[str, Optional[int]]] = None,
) -> None:
    lt2_outputs.update_capacity_admission_payload(
        payload,
        capacity_plan=capacity_plan,
        free_before_bytes=free_before_bytes,
        free_before_bytes_by_root=free_before_bytes_by_root,
        update_capacity_plan_free_before_bytes_fn=update_capacity_plan_free_before_bytes,
    )


def write_lt2_outputs(
    *,
    matrix_root: pathlib.Path,
    payload: Dict[str, Any],
    profile_rows: List[Dict[str, Any]],
    include_matrix_artifacts: bool,
) -> None:
    lt2_outputs.write_lt2_outputs(
        matrix_root=matrix_root,
        payload=payload,
        profile_rows=profile_rows,
        include_matrix_artifacts=include_matrix_artifacts,
        render_report_fn=render_report,
    )


class LT2SystemSampler(threading.Thread):
    def __init__(
        self,
        *,
        matrix_root: pathlib.Path,
        sample_interval_sec: int,
        fd_interval_sec: int,
    ) -> None:
        super().__init__(daemon=True)
        self.matrix_root = matrix_root
        self.sample_interval_sec = sample_interval_sec
        self.fd_interval_sec = fd_interval_sec
        self.stop_event = threading.Event()
        self.output_path = matrix_root / 'system_timeseries.csv'
        self.fp = self.output_path.open('w', newline='', encoding='utf-8')
        self.writer = csv.writer(self.fp)
        self.writer.writerow([
            'sample_epoch', 'sample_utc', 'run_dir', 'worker_pid', 'worker_alive', 'worker_rss_kib', 'worker_fd_count'
        ])
        self.last_fd_by_pid: Dict[int, float] = {}

    def stop(self) -> None:
        self.stop_event.set()

    def run(self) -> None:
        while not self.stop_event.is_set():
            sample_epoch = time.time()
            runs_root = self.matrix_root / 'runs'
            if runs_root.exists():
                for worker_pid_file in sorted(runs_root.glob('*/worker.pid')):
                    run_dir = worker_pid_file.parent
                    worker_pid = None
                    try:
                        worker_pid = int(worker_pid_file.read_text(encoding='utf-8').strip())
                    except (OSError, ValueError):
                        worker_pid = None
                    alive = 1 if process_alive(worker_pid) else 0
                    rss_kib = sample_pid_rss_kib(worker_pid)
                    fd_count = None
                    if worker_pid is not None:
                        last_fd_ts = self.last_fd_by_pid.get(worker_pid, 0.0)
                        if sample_epoch - last_fd_ts >= self.fd_interval_sec:
                            fd_count = sample_pid_fd_count(worker_pid)
                            self.last_fd_by_pid[worker_pid] = sample_epoch
                    self.writer.writerow([
                        f'{sample_epoch:.3f}', utc_iso(sample_epoch), run_dir.name,
                        '' if worker_pid is None else str(worker_pid), alive,
                        maybe_int_text(rss_kib), maybe_int_text(fd_count),
                    ])
                self.fp.flush()
            if self.stop_event.wait(self.sample_interval_sec):
                break
        self.fp.close()


def normalize_subprocess_stream_text(value: Any) -> str:
    if value is None:
        return ''
    if isinstance(value, bytes):
        return value.decode('utf-8', errors='replace')
    return str(value)


def make_backend_ready_result(
    matrix_root: pathlib.Path,
    *,
    backend_profile: Dict[str, Any],
    status: str,
) -> Dict[str, Any]:
    return {
        'status': status,
        'blocked_reason': '',
        'report_path': str(matrix_root / BACKEND_READY_REPORT_NAME),
        'backend_kind': str(backend_profile.get('backend_kind') or ''),
        'backend_profile_version': str(backend_profile.get('backend_profile_version') or ''),
    }


def ensure_backend_ready(
    *,
    repo_root: pathlib.Path,
    matrix_root: pathlib.Path,
    env: Dict[str, str],
    backend_profile: Dict[str, Any],
    run_id: str,
) -> Dict[str, Any]:
    backend_kind = str(backend_profile.get('backend_kind') or '').strip().lower()
    result = make_backend_ready_result(matrix_root, backend_profile=backend_profile, status='ok')
    report_path = pathlib.Path(result['report_path'])
    if backend_kind != 'localstack_s3':
        payload = dict(result)
        payload['detail'] = 'backend_ready_not_required'
        write_json(report_path, payload)
        return payload

    helper = repo_root / 'tests' / 'scripts' / 'ensure_localstack_s3.py'
    helper_env = dict(env)
    helper_env.setdefault('S3_ENDPOINT', str(backend_profile.get('endpoint') or DEFAULT_LOCALSTACK_ENDPOINT))
    helper_env.setdefault('S3_BUCKET', str(backend_profile.get('bucket') or 'tachyon-data'))
    helper_env.setdefault('S3_REGION', 'us-east-1')
    helper_env.setdefault('S3_ACCESS_KEY', DEFAULT_LOCALSTACK_ACCESS_KEY)
    helper_env.setdefault('S3_SECRET_KEY', DEFAULT_LOCALSTACK_SECRET_KEY)
    runtime_dir = backend_profile.get('runtime_dir')
    if runtime_dir is not None:
        helper_env.setdefault('LOCALSTACK_VOLUME_DIR', str(runtime_dir))

    cmd = [
        'python3',
        str(helper),
        '--output-dir', str(matrix_root),
        '--run-id', f'{run_id}_backend_ready',
        '--report-name', report_path.name,
    ]
    proc = run_capture(cmd, cwd=repo_root, env=helper_env, timeout=300)
    stdout_text = normalize_subprocess_stream_text(proc.stdout).strip()
    stderr_text = normalize_subprocess_stream_text(proc.stderr).strip()

    payload = dict(result)
    payload['stdout'] = stdout_text
    payload['stderr'] = stderr_text
    payload['returncode'] = int(proc.returncode)
    if proc.returncode != 0:
        payload['status'] = 'blocked'
        payload['blocked_reason'] = f'backend_ready_failed:rc={proc.returncode}'
        write_json(report_path, payload)
        return payload
    try:
        helper_payload = json.loads(report_path.read_text(encoding='utf-8'))
    except (OSError, ValueError, json.JSONDecodeError):
        helper_payload = {}
    payload.update(helper_payload if isinstance(helper_payload, dict) else {})
    payload.setdefault('status', 'ok')
    payload.setdefault('blocked_reason', '')
    payload.setdefault('report_path', str(report_path))
    if str(payload.get('status') or '').strip().lower() not in {'ok', 'disabled'}:
        payload['status'] = 'blocked'
        payload['blocked_reason'] = str(payload.get('blocked_reason') or 'backend_ready_not_ok')
        write_json(report_path, payload)
        return payload
    write_json(report_path, payload)
    return payload


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description='Run LT2: W5-derived mixed read/write steady-state longtest across <SHM and >SHM.')
    parser.add_argument('--output-root', default=str(DEFAULT_OUTPUT_ROOT), help='Disk-backed root for longtest artifacts.')
    parser.add_argument('--output-dir', help='Explicit output directory.')
    parser.add_argument('--run-id', help='Stable run identifier.')
    parser.add_argument('--profile-target-sec', type=int, default=4 * 60 * 60, help='Per-profile target seconds; with two profiles this yields 8h total by default.')
    parser.add_argument('--sample-interval-sec', type=int, default=15, help='External RSS sampler interval.')
    parser.add_argument('--fd-interval-sec', type=int, default=60, help='External FD sampler interval.')
    parser.add_argument('--mixed-read-pcts', default='50', help='Space/comma separated mixed read percentages. Default keeps one ratio and two profiles total.')
    parser.add_argument('--lt-shm-ratio-pct', type=int, default=50, help='<SHM working-set ratio relative to pool size.')
    parser.add_argument('--gt-shm-ratio-pct', type=int, default=150, help='>SHM working-set ratio relative to pool size.')
    parser.add_argument('--profile-scope', choices=('all', 'lt_shm', 'gt_shm'), default='all', help='Restrict execution to all profiles, only <SHM, or only >SHM.')
    parser.add_argument('--bp-mode', choices=('auto', 'off'), default='auto', help='Shim backpressure mode passed through to LT2 matrix runs.')
    parser.add_argument(
        '--bp-wait-timeout-ms',
        type=int,
        default=AUTO_BP_WAIT_TIMEOUT_MS,
        help='Backpressure wait timeout used for the long steady-state matrix. Use 0 to derive a geometry-scaled default.',
    )
    return parser.parse_args()


def repo_root_from_script() -> pathlib.Path:
    return pathlib.Path(__file__).resolve().parents[2]


def make_run_dir(repo_root: pathlib.Path, args: argparse.Namespace, run_id: str) -> pathlib.Path:
    if args.output_dir:
        return resolve_path(repo_root, args.output_dir)
    root = pathlib.Path(args.output_root).expanduser()
    return (root / run_id).resolve()


def build_runtime_env(repo_root: pathlib.Path) -> Dict[str, str]:
    return build_repo_runtime_env(repo_root)


def estimate_profile_count(mixed_read_pcts: str, profile_scope: str) -> int:
    tokens: List[str] = []
    for chunk in mixed_read_pcts.split(','):
        for token in chunk.split():
            normalized = token.strip()
            if normalized:
                tokens.append(normalized)
    profile_multiplier = 2 if profile_scope == 'all' else 1
    return max(1, len(tokens)) * profile_multiplier


def derive_oldest_dirty_age(pool_csv: pathlib.Path, out_csv: pathlib.Path) -> Dict[str, Any]:
    rows = load_csv_rows(pool_csv)
    current_dirty_since: Optional[float] = None
    max_age = 0.0
    spans = 0
    last_age = 0.0
    final_quiesced = 1
    with out_csv.open('w', newline='', encoding='utf-8') as fp:
        writer = csv.writer(fp)
        writer.writerow([
            'sample_epoch', 'sample_utc', 'state', 'ring_has_data', 'used_pages', 'free_pages', 'dirty_pages', 'pinned_pages',
            'backpressure_gate_state', 'oldest_dirty_age_proxy_sec'
        ])
        for row in rows:
            sample_epoch = parse_optional_float(row.get('sample_epoch'))
            ring_has_data = parse_optional_int(row.get('ring_has_data')) or 0
            dirty_pages = parse_optional_int(row.get('dirty_pages')) or 0
            used_pages = parse_optional_int(row.get('used_pages'))
            free_pages = parse_optional_int(row.get('free_pages'))
            pinned_pages = parse_optional_int(row.get('pinned_pages'))
            if sample_epoch is None:
                continue
            active = (dirty_pages > 0) or (ring_has_data > 0)
            if active:
                if current_dirty_since is None:
                    current_dirty_since = sample_epoch
                    spans += 1
                age = max(0.0, sample_epoch - current_dirty_since)
            else:
                current_dirty_since = None
                age = 0.0
            max_age = max(max_age, age)
            last_age = age
            final_quiesced = 0 if active else 1
            writer.writerow([
                f'{sample_epoch:.3f}', row.get('sample_utc', ''), row.get('state', ''), ring_has_data,
                maybe_int_text(used_pages), maybe_int_text(free_pages), dirty_pages, maybe_int_text(pinned_pages),
                row.get('backpressure_gate_state', ''), f'{age:.3f}',
            ])
    return {
        'pool_sample_count': len(rows),
        'oldest_dirty_age_proxy_sec_max': round(max_age, 3),
        'oldest_dirty_age_proxy_sec_last': round(last_age, 3),
        'dirty_active_span_count': spans,
        'final_quiesced': final_quiesced,
    }


def summarize_external_samples(system_csv: pathlib.Path, run_dir_name: str) -> Dict[str, Any]:
    rows = [row for row in load_csv_rows(system_csv) if row.get('run_dir') == run_dir_name]
    rss_values = [parse_optional_int(row.get('worker_rss_kib')) for row in rows]
    rss_values = [value for value in rss_values if value is not None]
    fd_values = [parse_optional_int(row.get('worker_fd_count')) for row in rows]
    fd_values = [value for value in fd_values if value is not None]
    return {
        'external_sample_count': len(rows),
        'worker_rss_kib_max': max(rss_values) if rss_values else None,
        'worker_rss_kib_last': rss_values[-1] if rss_values else None,
        'worker_fd_count_max': max(fd_values) if fd_values else None,
        'worker_fd_count_last': fd_values[-1] if fd_values else None,
    }


def parse_kv_tokens_from_line(line: str) -> Dict[str, str]:
    parsed: Dict[str, str] = {}
    for token in line.strip().split():
        if '=' not in token:
            continue
        key, value = token.split('=', 1)
        parsed[key.strip()] = value.strip().rstrip(',')
    return parsed


def derive_foreground_completion_from_observed_artifacts(
    *,
    run_dir: pathlib.Path,
    decision_env: Dict[str, str],
) -> tuple[Optional[float], str]:
    bench_candidates: List[pathlib.Path] = []
    decision_bench_samples = decision_env.get('H6B2_BENCH_SAMPLES_FILE')
    if decision_bench_samples:
        bench_candidates.append(pathlib.Path(decision_bench_samples))
    bench_candidates.append(run_dir / 'bench_samples.log')

    seen_paths: set[str] = set()
    for bench_path in bench_candidates:
        key = str(bench_path)
        if key in seen_paths:
            continue
        seen_paths.add(key)
        try:
            lines = bench_path.read_text(encoding='utf-8', errors='replace').splitlines()
        except OSError:
            continue
        for raw in reversed(lines):
            line = raw.strip()
            if not line or not line.startswith('bench_v1 '):
                continue
            elapsed_sec = parse_optional_float(parse_kv_tokens_from_line(line).get('elapsed_seconds'))
            if elapsed_sec is not None:
                return elapsed_sec, 'bench_samples.log:elapsed_seconds'

    bench_log = run_dir / 'single_session_bench.log'
    try:
        bench_log_lines = bench_log.read_text(encoding='utf-8', errors='replace').splitlines()
    except OSError:
        bench_log_lines = []
    for raw in reversed(bench_log_lines):
        line = raw.strip()
        if not line.startswith('RESULT '):
            continue
        elapsed_sec = parse_optional_float(parse_kv_tokens_from_line(line[len('RESULT '):]).get('elapsed_seconds'))
        if elapsed_sec is not None:
            return elapsed_sec, 'single_session_bench.log:elapsed_seconds'
    return None, ''


def load_mechanism_completion_rows(mechanism_csv: pathlib.Path) -> List[Dict[str, Any]]:
    raw_rows = load_csv_rows(mechanism_csv)
    parsed_rows: List[Dict[str, Any]] = []
    first_epoch: Optional[float] = None
    for row in raw_rows:
        rel_sec = parse_optional_float(row.get('ts_since_start_sec'))
        sample_epoch = parse_optional_float(row.get('sample_epoch'))
        if rel_sec is None:
            if sample_epoch is None:
                continue
            if first_epoch is None:
                first_epoch = sample_epoch
            rel_sec = max(0.0, sample_epoch - first_epoch)
        parsed_rows.append({
            'rel_sec': rel_sec,
            'put_object_requests': parse_optional_int(row.get('put_object_requests')),
            'complete_multipart_upload_requests': parse_optional_int(row.get('complete_multipart_upload_requests')),
            'upload_part_requests': parse_optional_int(row.get('upload_part_requests')),
            'mpu_queue_pending': parse_optional_int(row.get('mpu_queue_pending')),
            'mpu_queue_inflight': parse_optional_int(row.get('mpu_queue_inflight')),
            'remote_closeout_queue_observed': parse_optional_int(row.get('remote_closeout_queue_observed')),
            'remote_closeout_queue_pending': parse_optional_int(row.get('remote_closeout_queue_pending')),
            'remote_closeout_queue_inflight': parse_optional_int(row.get('remote_closeout_queue_inflight')),
        })
    return parsed_rows


def parse_mechanism_object_store_completion(rows: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    max_put_object_requests = max((int(row.get('put_object_requests') or 0) for row in rows), default=0)
    max_complete_multipart_upload_requests = max(
        (int(row.get('complete_multipart_upload_requests') or 0) for row in rows),
        default=0,
    )
    completion_row: Optional[Dict[str, Any]] = None
    completion_source = ''
    if max_complete_multipart_upload_requests > 0:
        for row in rows:
            if int(row.get('complete_multipart_upload_requests') or 0) >= max_complete_multipart_upload_requests:
                completion_row = row
                completion_source = 'mechanism_timeseries.csv:complete_multipart_upload'
                break
    elif max_put_object_requests > 0:
        for row in rows:
            if int(row.get('put_object_requests') or 0) >= max_put_object_requests:
                completion_row = row
                completion_source = 'mechanism_timeseries.csv:put_object'
                break
    completion_sec = None if completion_row is None else parse_optional_float(completion_row.get('rel_sec'))
    return {
        'background_object_store_completion_time_sec': completion_sec,
        'background_object_store_completion_source': completion_source,
        'background_object_store_completion_observed': int(completion_sec is not None),
        'background_completion_checkpoint_reached': int(completion_sec is not None),
    }


def parse_mechanism_drain_completion(
    rows: Sequence[Dict[str, Any]],
    *,
    foreground_completion_sec: Optional[float],
) -> Dict[str, Any]:
    max_upload_part_requests = 0
    max_queue_pending = 0
    max_queue_inflight = 0
    max_remote_queue_pending = 0
    max_remote_queue_inflight = 0
    last_queue_pending: Optional[int] = None
    last_queue_inflight: Optional[int] = None
    first_zero_after_foreground_sec: Optional[float] = None
    first_zero_any_sec: Optional[float] = None
    remote_queue_required = False
    for row in rows:
        rel_sec = parse_optional_float(row.get('rel_sec'))
        queue_pending = parse_optional_int(row.get('mpu_queue_pending'))
        queue_inflight = parse_optional_int(row.get('mpu_queue_inflight'))
        remote_queue_observed = parse_optional_int(row.get('remote_closeout_queue_observed')) == 1
        remote_queue_pending = parse_optional_int(row.get('remote_closeout_queue_pending'))
        remote_queue_inflight = parse_optional_int(row.get('remote_closeout_queue_inflight'))
        upload_part_requests = parse_optional_int(row.get('upload_part_requests'))
        if rel_sec is None:
            continue
        if queue_pending is not None:
            max_queue_pending = max(max_queue_pending, queue_pending)
            last_queue_pending = queue_pending
        if queue_inflight is not None:
            max_queue_inflight = max(max_queue_inflight, queue_inflight)
            last_queue_inflight = queue_inflight
        if remote_queue_pending is not None:
            max_remote_queue_pending = max(max_remote_queue_pending, remote_queue_pending)
        if remote_queue_inflight is not None:
            max_remote_queue_inflight = max(max_remote_queue_inflight, remote_queue_inflight)
        if upload_part_requests is not None:
            max_upload_part_requests = max(max_upload_part_requests, upload_part_requests)
        if queue_pending is None or queue_inflight is None:
            continue
        if remote_queue_observed:
            remote_queue_required = True
        elif remote_queue_required:
            continue
        remote_queue_pending_value = remote_queue_pending if remote_queue_observed and remote_queue_pending is not None else 0
        remote_queue_inflight_value = remote_queue_inflight if remote_queue_observed and remote_queue_inflight is not None else 0
        if (
            queue_pending == 0
            and queue_inflight == 0
            and remote_queue_pending_value == 0
            and remote_queue_inflight_value == 0
        ):
            if first_zero_any_sec is None:
                first_zero_any_sec = rel_sec
            if foreground_completion_sec is not None and rel_sec >= foreground_completion_sec and first_zero_after_foreground_sec is None:
                first_zero_after_foreground_sec = rel_sec

    drain_completion_sec = first_zero_after_foreground_sec
    if foreground_completion_sec is None:
        drain_completion_sec = first_zero_any_sec

    return {
        'backend_drain_activity_observed': int(
            max_upload_part_requests > 0
            or max_queue_pending > 0
            or max_queue_inflight > 0
            or max_remote_queue_pending > 0
            or max_remote_queue_inflight > 0
        ),
        'backend_drain_completed': int(drain_completion_sec is not None),
        'backend_drain_completion_time_sec': drain_completion_sec,
        'backend_drain_last_queue_pending': last_queue_pending,
        'backend_drain_last_queue_inflight': last_queue_inflight,
    }


def derive_profile_completion_metrics(
    *,
    run_dir: pathlib.Path,
    matrix_row: Dict[str, Any],
    decision_env: Dict[str, str],
) -> Dict[str, Any]:
    del matrix_row
    foreground_completion_sec, foreground_source = derive_foreground_completion_from_observed_artifacts(
        run_dir=run_dir,
        decision_env=decision_env,
    )

    mechanism_path = pathlib.Path(decision_env.get('H6B2_MECHANISM_TIMESERIES_FILE') or run_dir / 'mechanism_timeseries.csv')
    mechanism_rows = load_mechanism_completion_rows(mechanism_path)
    object_store_completion = parse_mechanism_object_store_completion(mechanism_rows)
    drain_metrics = parse_mechanism_drain_completion(
        mechanism_rows,
        foreground_completion_sec=foreground_completion_sec,
    )
    background_completion_sec = parse_optional_float(
        object_store_completion.get('background_object_store_completion_time_sec')
    )
    background_source = str(object_store_completion.get('background_object_store_completion_source') or '')

    background_completion_after_foreground_sec: Optional[float] = None
    if foreground_completion_sec is not None and background_completion_sec is not None:
        background_completion_after_foreground_sec = max(0.0, background_completion_sec - foreground_completion_sec)

    backend_drain_after_foreground_sec: Optional[float] = None
    if foreground_completion_sec is not None and drain_metrics.get('backend_drain_completion_time_sec') is not None:
        backend_drain_after_foreground_sec = max(
            0.0,
            float(drain_metrics['backend_drain_completion_time_sec']) - foreground_completion_sec,
        )

    checkpoint_value = int(object_store_completion.get('background_completion_checkpoint_reached') or 0)
    drain_value = int(drain_metrics.get('backend_drain_completed') or 0)
    if checkpoint_value == 1 and drain_value == 1:
        contract_status = 'ok'
    elif checkpoint_value == 1:
        contract_status = 'checkpoint_only'
    else:
        contract_status = 'insufficient_evidence'

    return {
        'foreground_completion_time_sec': foreground_completion_sec,
        'foreground_completion_source': foreground_source,
        'background_object_store_completion_time_sec': background_completion_sec,
        'background_object_store_completion_source': background_source,
        'background_object_store_completion_after_foreground_time_sec': background_completion_after_foreground_sec,
        'background_object_store_completion_observed': int(
            object_store_completion.get('background_object_store_completion_observed') or 0
        ),
        'background_completion_checkpoint_reached': checkpoint_value,
        'backend_drain_completed': drain_value,
        'backend_drain_completion_time_sec': drain_metrics.get('backend_drain_completion_time_sec'),
        'backend_drain_after_foreground_time_sec': backend_drain_after_foreground_sec,
        'backend_drain_activity_observed': drain_metrics.get('backend_drain_activity_observed'),
        'backend_drain_last_queue_pending': drain_metrics.get('backend_drain_last_queue_pending'),
        'backend_drain_last_queue_inflight': drain_metrics.get('backend_drain_last_queue_inflight'),
        'background_completion_contract_status': contract_status,
    }


def derive_shm_janitor_age_sec(profile_target_sec: int, mixed_read_pcts: str, profile_scope: str) -> int:
    estimated_total_sec = max(1, profile_target_sec) * estimate_profile_count(mixed_read_pcts, profile_scope)
    return max(12 * 60 * 60, estimated_total_sec + 60 * 60)


def max_present_float(values: Sequence[Optional[float]]) -> Optional[float]:
    present = [float(value) for value in values if value is not None]
    if not present:
        return None
    return max(present)


def summarize_unique_nonempty(values: Sequence[Any]) -> str:
    seen: List[str] = []
    for value in values:
        text = str(value or '').strip()
        if not text or text in seen:
            continue
        seen.append(text)
    return ';'.join(seen)


def resolve_effective_backend_budget_bytes(env: Dict[str, str], pool_size_bytes: int) -> tuple[Optional[int], str]:
    configured = parse_optional_int(env.get('TACHYON_BACKEND_BUDGET_BYTES'))
    if configured is not None and configured > 0:
        return configured, 'env'
    if pool_size_bytes > 0:
        return pool_size_bytes, 'derived_pool_size'
    return None, 'unknown'


def evaluate_gt_shm_budget_target_mismatch(
    *,
    pool_size_bytes: int,
    gt_shm_ratio_pct: int,
    profile_scope: str,
    effective_backend_budget_bytes: Optional[int],
) -> Optional[Dict[str, int]]:
    if profile_scope not in {'all', 'gt_shm'}:
        return None
    if pool_size_bytes <= 0 or effective_backend_budget_bytes is None or effective_backend_budget_bytes <= 0:
        return None
    gt_target_bytes = (pool_size_bytes * max(1, gt_shm_ratio_pct)) // 100
    if gt_target_bytes <= effective_backend_budget_bytes:
        return None
    return {
        'pool_size_bytes': pool_size_bytes,
        'gt_shm_ratio_pct': gt_shm_ratio_pct,
        'gt_shm_target_bytes': gt_target_bytes,
        'effective_backend_budget_bytes': effective_backend_budget_bytes,
    }


def parse_timeout_ms(raw: Any) -> Optional[int]:
    parsed = parse_optional_int(raw)
    if parsed is None or parsed < 0:
        return None
    return parsed


def derive_capacity_scaled_blocking_wait_timeout_ms(
    capacity_plan: Dict[str, Any],
    *,
    profile_target_sec: int,
) -> int:
    part_size = parse_optional_int(capacity_plan.get('multipart_part_size_bytes')) or 0
    upload_parallelism = max(1, parse_optional_int(capacity_plan.get('upload_parallelism')) or 0)
    selected_target_bytes = parse_optional_int(capacity_plan.get('selected_target_bytes')) or 0
    published_budget_bytes = parse_optional_int(capacity_plan.get('published_budget_bytes')) or 0
    transient_stage_window_bytes = parse_optional_int(capacity_plan.get('transient_stage_window_bytes')) or 0
    concurrency_window_bytes = part_size * upload_parallelism
    upper_bound_ms = clamp_int(
        profile_target_sec * 1000 if profile_target_sec > 0 else DEFAULT_LT2_BLOCKING_WAIT_TIMEOUT_MAX_MS,
        DEFAULT_SHIM_SYNC_WAIT_TIMEOUT_MS,
        DEFAULT_LT2_BLOCKING_WAIT_TIMEOUT_MAX_MS,
    )
    if concurrency_window_bytes <= 0:
        return DEFAULT_SHIM_SYNC_WAIT_TIMEOUT_MS

    upload_drain_bytes = max(selected_target_bytes, published_budget_bytes) + transient_stage_window_bytes
    upload_waves = max(1, ceil_div_int(upload_drain_bytes, concurrency_window_bytes))
    derived_timeout_ms = (
        DEFAULT_LT2_BLOCKING_WAIT_TIMEOUT_BASE_MS +
        upload_waves * DEFAULT_LT2_BLOCKING_WAIT_TIMEOUT_PER_UPLOAD_WAVE_MS
    )
    return clamp_int(
        derived_timeout_ms,
        DEFAULT_SHIM_SYNC_WAIT_TIMEOUT_MS,
        upper_bound_ms,
    )


def resolve_lt2_bp_wait_timeout_ms(
    requested_timeout_ms: Any,
    *,
    capacity_plan: Dict[str, Any],
    profile_target_sec: int,
) -> tuple[int, str]:
    requested = parse_timeout_ms(requested_timeout_ms)
    if requested is not None and requested > 0:
        return requested, 'cli'
    return (
        derive_capacity_scaled_blocking_wait_timeout_ms(
            capacity_plan,
            profile_target_sec=profile_target_sec,
        ),
        'capacity_derived',
    )


def resolve_effective_timeout_ms(
    env: Dict[str, str],
    env_name: str,
    *,
    default_timeout_ms: int,
    default_source: str,
    export_default: bool,
) -> tuple[int, str]:
    raw = env.get(env_name)
    parsed = parse_timeout_ms(raw)
    if parsed is not None:
        return parsed, 'env'
    source = default_source
    if raw is not None and str(raw).strip():
        source = f'{default_source}_invalid_env'
    if export_default:
        env[env_name] = str(default_timeout_ms)
    return default_timeout_ms, source


def make_shim_wait_timeout_warning(
    *,
    sync_wait_timeout_ms: int,
    sync_wait_timeout_source: str,
    read_miss_timeout_ms: int,
    read_miss_timeout_source: str,
) -> str:
    if sync_wait_timeout_ms == read_miss_timeout_ms:
        return ''
    return (
        f'sync_wait_timeout_ms={sync_wait_timeout_ms} ({sync_wait_timeout_source}) '
        f'!= read_miss_timeout_ms={read_miss_timeout_ms} ({read_miss_timeout_source}); '
        'READ_MISS does not inherit the LT2 sync wait unless '
        'TACHYON_SHIM_READ_MISS_TIMEOUT_MS is set explicitly.'
    )


def resolve_shim_wait_config(
    env: Dict[str, str],
    *,
    default_sync_wait_timeout_ms: int = DEFAULT_SHIM_SYNC_WAIT_TIMEOUT_MS,
    default_sync_wait_source: str = 'lt2_default',
) -> Dict[str, Any]:
    sync_wait_timeout_ms, sync_wait_timeout_source = resolve_effective_timeout_ms(
        env,
        'TACHYON_SHIM_SYNC_WAIT_TIMEOUT_MS',
        default_timeout_ms=default_sync_wait_timeout_ms,
        default_source=default_sync_wait_source,
        export_default=True,
    )
    read_miss_timeout_ms, read_miss_timeout_source = resolve_effective_timeout_ms(
        env,
        'TACHYON_SHIM_READ_MISS_TIMEOUT_MS',
        default_timeout_ms=sync_wait_timeout_ms,
        default_source=sync_wait_timeout_source,
        export_default=True,
    )
    wait_timeouts_match = 1 if sync_wait_timeout_ms == read_miss_timeout_ms else 0

    return {
        'shim_sync_wait_timeout_ms': sync_wait_timeout_ms,
        'shim_sync_wait_timeout_source': sync_wait_timeout_source,
        'shim_read_miss_timeout_ms': read_miss_timeout_ms,
        'shim_read_miss_timeout_source': read_miss_timeout_source,
        'shim_wait_timeouts_match': wait_timeouts_match,
        'shim_wait_timeout_warning': make_shim_wait_timeout_warning(
            sync_wait_timeout_ms=sync_wait_timeout_ms,
            sync_wait_timeout_source=sync_wait_timeout_source,
            read_miss_timeout_ms=read_miss_timeout_ms,
            read_miss_timeout_source=read_miss_timeout_source,
        ),
    }


def write_shim_wait_config(matrix_root: pathlib.Path, config: Dict[str, Any]) -> pathlib.Path:
    path = matrix_root / SHIM_WAIT_CONFIG_REPORT_NAME
    write_env_file(path, {
        'TACHYON_SHIM_SYNC_WAIT_TIMEOUT_MS': config.get('shim_sync_wait_timeout_ms'),
        'TACHYON_SHIM_SYNC_WAIT_TIMEOUT_SOURCE': config.get('shim_sync_wait_timeout_source'),
        'TACHYON_SHIM_READ_MISS_TIMEOUT_MS': config.get('shim_read_miss_timeout_ms'),
        'TACHYON_SHIM_READ_MISS_TIMEOUT_SOURCE': config.get('shim_read_miss_timeout_source'),
        'TACHYON_SHIM_WAIT_TIMEOUTS_MATCH': config.get('shim_wait_timeouts_match'),
        'TACHYON_SHIM_WAIT_TIMEOUT_WARNING': config.get('shim_wait_timeout_warning'),
    })
    return path


def capture_git_snapshot(repo_root: pathlib.Path, matrix_root: pathlib.Path, env: Dict[str, str]) -> Dict[str, Any]:
    commit_path = matrix_root / GIT_COMMIT_REPORT_NAME
    status_path = matrix_root / GIT_STATUS_SHORT_REPORT_NAME
    commit = 'UNKNOWN'
    status_short = ''
    commit_source = 'git_error'
    status_source = 'git_error'
    try:
        commit_proc = run_capture(['git', 'rev-parse', 'HEAD'], cwd=repo_root, env=env, timeout=30)
        if commit_proc.returncode == 0:
            parsed = (commit_proc.stdout or '').strip()
            if parsed:
                commit = parsed
                commit_source = 'git'
    except Exception:
        commit = 'UNKNOWN'
    try:
        status_proc = run_capture(['git', 'status', '--short'], cwd=repo_root, env=env, timeout=30)
        if status_proc.returncode == 0:
            status_short = (status_proc.stdout or '').strip()
            status_source = 'git'
    except Exception:
        status_short = ''
    commit_path.write_text(commit + '\n', encoding='utf-8')
    status_payload = status_short + '\n' if status_short else ''
    status_path.write_text(status_payload, encoding='utf-8')
    return {
        'git_commit': commit,
        'git_commit_source': commit_source,
        'git_status_short': status_short,
        'git_status_short_source': status_source,
        'git_commit_report': str(commit_path),
        'git_status_short_report': str(status_path),
        'git_status_short_nonempty': 1 if status_short else 0,
    }


def make_backend_cleanup_result(
    matrix_root: pathlib.Path,
    phase: str,
    *,
    status: str,
    backend_profile: Dict[str, Any],
) -> Dict[str, Any]:
    report_name = BACKEND_CLEANUP_PRE_REPORT_NAME if phase == 'pre' else BACKEND_CLEANUP_POST_REPORT_NAME
    result = {
        'phase': phase,
        'status': status,
        'blocked_reason': '',
        'cleanup_verified': 0,
        'report_path': str(matrix_root / report_name),
        'guard': {},
    }
    result['backend_kind'] = backend_profile.get('backend_kind', '')
    result['backend_profile_version'] = backend_profile.get('backend_profile_version', '')
    return result


def run_backend_cleanup(
    *,
    repo_root: pathlib.Path,
    matrix_root: pathlib.Path,
    env: Dict[str, str],
    phase: str,
    object_prefixes: List[str],
    required_free_bytes: int,
    current_run_tokens: List[str],
    backend_profile: Dict[str, Any],
) -> Dict[str, Any]:
    result = make_backend_cleanup_result(matrix_root, phase, status='pending', backend_profile=backend_profile)
    report_name = pathlib.Path(result['report_path']).name
    guard = run_longtest_backend_s3_cleanup(
        repo_root=repo_root,
        output_dir=matrix_root,
        env=env,
        current_run_tokens=current_run_tokens,
        object_prefixes=object_prefixes,
        required_free_bytes=required_free_bytes,
        report_name=report_name,
        backend_kind=str(backend_profile.get('backend_kind') or 'generic_s3'),
    )
    result.update({
        'status': str(guard.get('guard_status') or '').strip().lower() or 'error',
        'blocked_reason': str(guard.get('blocked_reason') or ''),
        'cleanup_verified': 1 if int(guard.get('cleanup_verified') or 0) != 0 else 0,
        'guard': guard,
    })
    return result


def safe_run_backend_cleanup(
    *,
    repo_root: pathlib.Path,
    matrix_root: pathlib.Path,
    env: Dict[str, str],
    phase: str,
    object_prefixes: List[str],
    required_free_bytes: int,
    current_run_tokens: List[str],
    backend_profile: Dict[str, Any],
) -> Dict[str, Any]:
    try:
        return run_backend_cleanup(
            repo_root=repo_root,
            matrix_root=matrix_root,
            env=env,
            phase=phase,
            object_prefixes=object_prefixes,
            required_free_bytes=required_free_bytes,
            current_run_tokens=current_run_tokens,
            backend_profile=backend_profile,
        )
    except Exception as exc:
        result = make_backend_cleanup_result(matrix_root, phase, status='exception', backend_profile=backend_profile)
        traceback_path = pathlib.Path(result['report_path']).with_suffix('.traceback.log')
        traceback_path.write_text(traceback.format_exc(), encoding='utf-8')
        result.update({
            'blocked_reason': f'backend_cleanup_exception:{type(exc).__name__}:{exc}',
        })
        return result


def make_backend_guard_payload(pre_cleanup: Dict[str, Any]) -> Dict[str, Any]:
    status = pre_cleanup.get('status')
    blocked_reason = pre_cleanup.get('blocked_reason', '')
    report_path = pre_cleanup.get('report_path', '')
    return {
        'backend_guard_status': status,
        'backend_guard_blocked_reason': blocked_reason,
        'backend_guard_report': report_path,
    }


def backend_guard_blocks_run(pre_cleanup: Dict[str, Any]) -> bool:
    status = str(pre_cleanup.get('status') or '').strip().lower()
    return status not in BACKEND_GUARD_NON_BLOCKING_STATUSES


def terminate_process_group(proc: Any, *, stderr_fp: Any, reason: str, term_timeout_sec: int = 15) -> None:
    if proc is None or proc.poll() is not None:
        return
    try:
        pgid = os.getpgid(proc.pid)
    except ProcessLookupError:
        return
    except OSError as exc:
        stderr_fp.write(f'LT2 failed to inspect matrix process group pid={proc.pid}: {exc}\n')
        stderr_fp.flush()
        return

    stderr_fp.write(f'LT2 terminating matrix process group pgid={pgid} pid={proc.pid} reason={reason}\n')
    stderr_fp.flush()
    for sig, wait_timeout_sec in ((signal.SIGTERM, term_timeout_sec), (signal.SIGKILL, 5)):
        try:
            os.killpg(pgid, sig)
        except ProcessLookupError:
            return
        except OSError as exc:
            stderr_fp.write(f'LT2 failed to signal matrix process group pgid={pgid} signal={sig.name}: {exc}\n')
            stderr_fp.flush()
            return
        try:
            proc.wait(timeout=wait_timeout_sec)
            return
        except subprocess.TimeoutExpired:
            stderr_fp.write(
                f'LT2 matrix process group pgid={pgid} still alive after {sig.name} wait_timeout_sec={wait_timeout_sec}\n'
            )
            stderr_fp.flush()


def make_shm_janitor_result(matrix_root: pathlib.Path, phase: str, *, status: str) -> Dict[str, Any]:
    return {
        'phase': phase,
        'status': status,
        'returncode': None,
        'blocked_reason': '',
        'report_path': str(matrix_root / f'shm_janitor_{phase}.env'),
        'stdout_log': str(matrix_root / f'shm_janitor_{phase}.stdout.log'),
        'stderr_log': str(matrix_root / f'shm_janitor_{phase}.stderr.log'),
    }


def run_shm_janitor(
    *,
    repo_root: pathlib.Path,
    matrix_root: pathlib.Path,
    env: Dict[str, str],
    phase: str,
    prefixes: Sequence[str],
    age_sec: int,
    owner_aware: bool,
) -> Dict[str, Any]:
    result = make_shm_janitor_result(matrix_root, phase, status='pending')
    report_path = pathlib.Path(result['report_path'])
    stdout_log = pathlib.Path(result['stdout_log'])
    stderr_log = pathlib.Path(result['stderr_log'])
    janitor_script = repo_root / 'tests' / 'scripts' / 'cleanup_stale_shm.sh'
    if not janitor_script.is_file():
        reason = f'janitor_script_missing:{janitor_script}'
        stdout_log.write_text('', encoding='utf-8')
        stderr_log.write_text(reason + '\n', encoding='utf-8')
        result.update({
            'status': 'missing_script',
            'returncode': 127,
            'blocked_reason': reason,
        })
        return result

    cmd = ['bash', str(janitor_script)]
    for prefix in prefixes:
        cmd.extend(['--prefix', prefix])
    if owner_aware:
        cmd.append('--owner-aware')
    cmd.extend(['--age-sec', str(age_sec), '--report', str(report_path)])

    timeout_sec = max(300, min(1800, age_sec))
    try:
        proc = run_capture(cmd, cwd=repo_root, env=env, timeout=timeout_sec)
        stdout_log.write_text(proc.stdout or '', encoding='utf-8')
        stderr_log.write_text(proc.stderr or '', encoding='utf-8')
        report_data = read_env_file(report_path)
        blocked_reason = (
            report_data.get('SHM_JANITOR_REASON')
            or report_data.get('JANITOR_REASON')
            or report_data.get('BLOCKED_REASON')
            or (proc.stderr.strip().splitlines()[-1] if proc.stderr.strip() else '')
            or f'janitor_rc={proc.returncode}'
        )
        result.update({
            'status': 'ok' if proc.returncode == 0 else 'failed',
            'returncode': proc.returncode,
            'blocked_reason': '' if proc.returncode == 0 else blocked_reason,
        })
        return result
    except subprocess.TimeoutExpired as exc:
        stdout_log.write_text(normalize_subprocess_stream_text(exc.stdout), encoding='utf-8')
        stderr_lines: List[str] = []
        stderr_text = normalize_subprocess_stream_text(exc.stderr)
        if stderr_text:
            stderr_lines.append(stderr_text.rstrip('\n'))
        stderr_lines.append(f'cleanup_stale_shm.sh timed out after {timeout_sec}s')
        stderr_log.write_text('\n'.join(stderr_lines) + '\n', encoding='utf-8')
        result.update({
            'status': 'timeout',
            'returncode': 124,
            'blocked_reason': f'janitor_timeout:{timeout_sec}s',
        })
        return result


def safe_run_shm_janitor(
    *,
    repo_root: pathlib.Path,
    matrix_root: pathlib.Path,
    env: Dict[str, str],
    phase: str,
    prefixes: Sequence[str],
    age_sec: int,
    owner_aware: bool,
) -> Dict[str, Any]:
    try:
        return run_shm_janitor(
            repo_root=repo_root,
            matrix_root=matrix_root,
            env=env,
            phase=phase,
            prefixes=prefixes,
            age_sec=age_sec,
            owner_aware=owner_aware,
        )
    except Exception as exc:
        result = make_shm_janitor_result(matrix_root, phase, status='exception')
        stdout_log = pathlib.Path(result['stdout_log'])
        stderr_log = pathlib.Path(result['stderr_log'])
        stdout_log.write_text('', encoding='utf-8')
        stderr_log.write_text(traceback.format_exc(), encoding='utf-8')
        result.update({
            'returncode': 70,
            'blocked_reason': f'janitor_exception:{type(exc).__name__}:{exc}',
        })
        return result


def main() -> int:
    args = parse_args()
    repo_root = repo_root_from_script()
    run_id = args.run_id or default_run_id('lt2-w5-longtest')
    matrix_root = make_run_dir(repo_root, args, run_id)
    ensure_dir(matrix_root)

    env = build_runtime_env(repo_root)
    env['TACHYON_BP_MODE'] = args.bp_mode
    git_snapshot = capture_git_snapshot(repo_root, matrix_root, env)
    backend_profile = resolve_lt2_backend_profile(repo_root, env)
    if str(backend_profile.get('backend_kind') or '').strip().lower() == 'localstack_s3':
        env.setdefault('S3_ENDPOINT', str(backend_profile.get('endpoint') or DEFAULT_LOCALSTACK_ENDPOINT))
        env.setdefault('S3_BUCKET', str(backend_profile.get('bucket') or 'tachyon-data'))
        env.setdefault('S3_REGION', 'us-east-1')
        env.setdefault('S3_ACCESS_KEY', DEFAULT_LOCALSTACK_ACCESS_KEY)
        env.setdefault('S3_SECRET_KEY', DEFAULT_LOCALSTACK_SECRET_KEY)
        runtime_dir = backend_profile.get('runtime_dir')
        if runtime_dir is not None:
            env.setdefault('LOCALSTACK_VOLUME_DIR', str(runtime_dir))

    pool_size_bytes = parse_optional_int(env.get('TACHYON_POOL_SIZE')) or 0
    page_size_bytes = parse_optional_int(env.get('TACHYON_PAGE_SIZE')) or 0
    effective_backend_budget_bytes, effective_backend_budget_source = resolve_effective_backend_budget_bytes(env, pool_size_bytes)
    gt_shm_budget_mismatch = evaluate_gt_shm_budget_target_mismatch(
        pool_size_bytes=pool_size_bytes,
        gt_shm_ratio_pct=args.gt_shm_ratio_pct,
        profile_scope=args.profile_scope,
        effective_backend_budget_bytes=effective_backend_budget_bytes,
    )
    object_prefixes = tachyon_test_object_prefixes(['tachyon/lt1_', 'tachyon/h6b2_single_bench_'])
    backend_runtime_dirs = [pathlib.Path(path) for path in (backend_profile.get('runtime_dirs') or [])]
    backend_runtime_dir = backend_profile.get('runtime_dir')
    capacity_plan = build_capacity_plan(
        matrix_root=matrix_root,
        env=env,
        volume_dir=backend_runtime_dir,
        volume_dirs=backend_runtime_dirs,
        profile_target_sec=args.profile_target_sec,
        mixed_read_pcts=args.mixed_read_pcts,
        profile_scope=args.profile_scope,
        lt_shm_ratio_pct=args.lt_shm_ratio_pct,
        gt_shm_ratio_pct=args.gt_shm_ratio_pct,
        pool_size_bytes=pool_size_bytes,
        page_size_bytes=page_size_bytes,
        effective_backend_budget_bytes=effective_backend_budget_bytes,
        bucket_name=str(env.get('S3_BUCKET', '') or ''),
    )
    bp_wait_timeout_ms, bp_wait_timeout_source = resolve_lt2_bp_wait_timeout_ms(
        args.bp_wait_timeout_ms,
        capacity_plan=capacity_plan,
        profile_target_sec=args.profile_target_sec,
    )
    shim_wait_default_source = (
        'bp_wait_timeout_cli'
        if bp_wait_timeout_source == 'cli'
        else 'capacity_derived'
    )
    shim_wait_config = resolve_shim_wait_config(
        env,
        default_sync_wait_timeout_ms=bp_wait_timeout_ms,
        default_sync_wait_source=shim_wait_default_source,
    )
    shim_wait_config_report = write_shim_wait_config(matrix_root, shim_wait_config)
    required_free_bytes = int(capacity_plan['admission_required_free_bytes'])
    pathlib.Path(capacity_plan['runtime_samples_path']).write_text('', encoding='utf-8')
    runtime_capacity_guard = resolve_lt2_runtime_capacity_guard_config(
        env,
        matrix_root=matrix_root,
        volume_dir=backend_runtime_dir,
        capacity_plan=capacity_plan,
    )
    write_json(pathlib.Path(runtime_capacity_guard['report_path']), runtime_capacity_guard)

    manifest = {
        'run_id': run_id,
        'kind': 'LT2_W5_LONGTEST',
        'output_dir': str(matrix_root),
        'repo_root': str(repo_root),
        'profile_target_sec': args.profile_target_sec,
        'mixed_read_pcts': args.mixed_read_pcts,
        'profile_scope': args.profile_scope,
        'lt_shm_ratio_pct': args.lt_shm_ratio_pct,
        'gt_shm_ratio_pct': args.gt_shm_ratio_pct,
        'bp_mode': args.bp_mode,
        'bp_wait_timeout_ms': bp_wait_timeout_ms,
        'bp_wait_timeout_source': bp_wait_timeout_source,
        'backend_kind': backend_profile.get('backend_kind'),
        'backend_profile_version': backend_profile.get('backend_profile_version'),
        'backend_cleanup_mode': backend_profile.get('cleanup_mode'),
        'backend_runtime_dirs': [str(path) for path in backend_runtime_dirs],
        'backend_object_prefixes': object_prefixes,
        'backend_required_free_bytes': required_free_bytes,
        'capacity_plan_report': capacity_plan.get('report_path'),
        'capacity_runtime_report': capacity_plan.get('runtime_report_path'),
        'capacity_runtime_samples_report': capacity_plan.get('runtime_samples_path'),
        'capacity_verdict_report': capacity_plan.get('verdict_report_path'),
        'capacity_model_version': capacity_plan.get('capacity_model_version'),
        'runtime_guard_status': runtime_capacity_guard.get('status'),
        'runtime_guard_report': runtime_capacity_guard.get('report_path'),
        'runtime_guard_volume_dir': runtime_capacity_guard.get('volume_dir'),
        'runtime_guard_volume_dirs': runtime_capacity_guard.get('volume_dirs'),
        'runtime_guard_threshold_free_bytes': runtime_capacity_guard.get('threshold_free_bytes'),
    }
    shm_janitor_prefixes = list(SHM_JANITOR_PREFIXES)
    shm_janitor_age_sec = derive_shm_janitor_age_sec(
        args.profile_target_sec,
        args.mixed_read_pcts,
        args.profile_scope,
    )
    shm_janitor_pre = make_shm_janitor_result(matrix_root, 'pre', status='not_run')
    shm_janitor_post = make_shm_janitor_result(matrix_root, 'post', status='not_run')
    backend_pre_cleanup = make_backend_cleanup_result(matrix_root, 'pre', status='not_run', backend_profile=backend_profile)
    backend_post_cleanup = make_backend_cleanup_result(matrix_root, 'post', status='not_run', backend_profile=backend_profile)
    manifest.update(shim_wait_config)
    manifest['shim_wait_config_report'] = str(shim_wait_config_report)
    manifest.update(git_snapshot)

    backend_ready = ensure_backend_ready(
        repo_root=repo_root,
        matrix_root=matrix_root,
        env=env,
        backend_profile=backend_profile,
        run_id=run_id,
    )
    manifest.update({
        'backend_ready_status': backend_ready.get('status'),
        'backend_ready_report': backend_ready.get('report_path'),
        'backend_ready_blocked_reason': backend_ready.get('blocked_reason', ''),
    })
    write_json(matrix_root / 'manifest.json', manifest)

    if str(backend_ready.get('status') or '').strip().lower() not in {'ok', 'disabled'}:
        payload = make_base_payload(
            run_id=run_id,
            output_dir=matrix_root,
            profile_target_sec=args.profile_target_sec,
            mixed_read_pcts=args.mixed_read_pcts,
            profile_scope=args.profile_scope,
            bp_mode=args.bp_mode,
            bp_wait_timeout_ms=bp_wait_timeout_ms,
            bp_wait_timeout_source=bp_wait_timeout_source,
        )
        payload.update(shim_wait_config)
        payload['shim_wait_config_report'] = str(shim_wait_config_report)
        payload.update({
            'final_status': 'BLOCKED_ENV',
            'decision': 'FAIL',
            'failure_stage': 'backend_ready',
            'failure_reason': str(backend_ready.get('blocked_reason') or 'backend_ready_failed'),
        })
        apply_git_snapshot_payload(payload, git_snapshot)
        apply_capacity_plan_payload(payload, capacity_plan)
        apply_lt2_runtime_capacity_guard_payload(payload, runtime_capacity_guard)
        apply_backend_cleanup_payload(
            payload,
            backend_profile=backend_profile,
            object_prefixes=object_prefixes,
            required_free_bytes=required_free_bytes,
            pre_result=make_backend_cleanup_result(matrix_root, 'pre', status='not_run', backend_profile=backend_profile),
            post_result=make_backend_cleanup_result(matrix_root, 'post', status='not_run', backend_profile=backend_profile),
        )
        manifest.update({
            'final_status': payload['final_status'],
            'decision': payload['decision'],
            'failure_stage': payload['failure_stage'],
            'failure_reason': payload['failure_reason'],
        })
        write_json(matrix_root / 'manifest.json', manifest)
        write_lt2_outputs(matrix_root=matrix_root, payload=payload, profile_rows=[], include_matrix_artifacts=False)
        print(json_dumps(payload))
        return 2

    backend_pre_cleanup = safe_run_backend_cleanup(
        repo_root=repo_root,
        env=env,
        matrix_root=matrix_root,
        phase='pre',
        object_prefixes=object_prefixes,
        required_free_bytes=required_free_bytes,
        current_run_tokens=[],
        backend_profile=backend_profile,
    )
    manifest.update({
        'backend_pre_cleanup_status': backend_pre_cleanup.get('status'),
        'backend_pre_cleanup_report': backend_pre_cleanup.get('report_path'),
        'backend_pre_cleanup_blocked_reason': backend_pre_cleanup.get('blocked_reason', ''),
        'backend_pre_cleanup_cleanup_verified': backend_pre_cleanup.get('cleanup_verified'),
    })
    update_capacity_plan_free_before_bytes(
        capacity_plan,
        backend_pre_cleanup.get('volume_free_bytes_after'),
        free_before_bytes_by_root=sample_capacity_free_bytes_by_root(backend_runtime_dirs),
    )
    write_json(pathlib.Path(capacity_plan['report_path']), capacity_plan)
    write_json(matrix_root / 'manifest.json', manifest)
    base_payload = make_base_payload(
        run_id=run_id,
        output_dir=matrix_root,
        profile_target_sec=args.profile_target_sec,
        mixed_read_pcts=args.mixed_read_pcts,
        profile_scope=args.profile_scope,
        bp_mode=args.bp_mode,
        bp_wait_timeout_ms=bp_wait_timeout_ms,
        bp_wait_timeout_source=bp_wait_timeout_source,
    )
    base_payload.update(shim_wait_config)
    base_payload['shim_wait_config_report'] = str(shim_wait_config_report)
    base_payload['effective_backend_budget_bytes'] = effective_backend_budget_bytes
    base_payload['effective_backend_budget_source'] = effective_backend_budget_source
    base_payload['page_size_bytes'] = page_size_bytes
    if gt_shm_budget_mismatch is not None:
        base_payload['gt_shm_target_bytes'] = gt_shm_budget_mismatch['gt_shm_target_bytes']
        base_payload['gt_shm_ratio_pct'] = gt_shm_budget_mismatch['gt_shm_ratio_pct']
        base_payload['pool_size_bytes'] = gt_shm_budget_mismatch['pool_size_bytes']
    else:
        base_payload['gt_shm_ratio_pct'] = args.gt_shm_ratio_pct
        base_payload['pool_size_bytes'] = pool_size_bytes
    apply_git_snapshot_payload(base_payload, git_snapshot)
    apply_capacity_plan_payload(base_payload, capacity_plan)
    apply_lt2_runtime_capacity_guard_payload(base_payload, runtime_capacity_guard)
    update_capacity_admission_payload(
        base_payload,
        capacity_plan=capacity_plan,
        free_before_bytes=backend_pre_cleanup.get('volume_free_bytes_after'),
        free_before_bytes_by_root=sample_capacity_free_bytes_by_root(backend_runtime_dirs),
    )
    apply_backend_cleanup_payload(
        base_payload,
        backend_profile=backend_profile,
        object_prefixes=object_prefixes,
        required_free_bytes=required_free_bytes,
        pre_result=backend_pre_cleanup,
        post_result=backend_post_cleanup,
    )
    if backend_guard_blocks_run(backend_pre_cleanup):
        shm_janitor_post = safe_run_shm_janitor(
            repo_root=repo_root,
            matrix_root=matrix_root,
            env=env,
            phase='post',
            prefixes=shm_janitor_prefixes,
            age_sec=shm_janitor_age_sec,
            owner_aware=SHM_JANITOR_OWNER_AWARE,
        )
        payload = dict(base_payload)
        payload.update({
            'final_status': 'BLOCKED_ENV',
            'decision': 'FAIL',
        })
        if not payload.get('failure_stage'):
            payload['failure_stage'] = 'capacity_admission'
            payload['failure_reason'] = payload.get('capacity_blocking_reason') or backend_pre_cleanup.get('blocked_reason', '')
        apply_shm_janitor_payload(
            payload,
            age_sec=shm_janitor_age_sec,
            prefixes=shm_janitor_prefixes,
            pre_result=shm_janitor_pre,
            post_result=shm_janitor_post,
        )
        manifest.update({
            'final_status': payload['final_status'],
            'decision': payload['decision'],
            'backend_guard_status': payload.get('backend_guard_status'),
        })
        write_json(matrix_root / 'manifest.json', manifest)
        write_lt2_outputs(matrix_root=matrix_root, payload=payload, profile_rows=[], include_matrix_artifacts=False)
        print(json_dumps(payload))
        return 2

    if runtime_capacity_guard.get('status') == 'volume_dir_missing':
        shm_janitor_post = safe_run_shm_janitor(
            repo_root=repo_root,
            matrix_root=matrix_root,
            env=env,
            phase='post',
            prefixes=shm_janitor_prefixes,
            age_sec=shm_janitor_age_sec,
            owner_aware=SHM_JANITOR_OWNER_AWARE,
        )
        payload = dict(base_payload)
        payload.update({
            'final_status': 'BLOCKED_ENV',
            'decision': 'FAIL',
            'failure_stage': 'runtime_guard_unavailable',
            'failure_reason': str(
                runtime_capacity_guard.get('reason')
                or 'runtime_guard_unavailable: runtime_root_missing'
            ),
        })
        apply_shm_janitor_payload(
            payload,
            age_sec=shm_janitor_age_sec,
            prefixes=shm_janitor_prefixes,
            pre_result=shm_janitor_pre,
            post_result=shm_janitor_post,
        )
        manifest.update({
            'final_status': payload['final_status'],
            'decision': payload['decision'],
            'backend_guard_status': payload.get('backend_guard_status'),
            'failure_stage': payload['failure_stage'],
            'failure_reason': payload['failure_reason'],
            'runtime_guard_status': payload.get('runtime_guard_status'),
            'runtime_guard_report': payload.get('runtime_guard_report'),
            'runtime_guard_armed': payload.get('runtime_guard_armed'),
            'runtime_guard_reason': payload.get('runtime_guard_reason'),
        })
        write_json(matrix_root / 'manifest.json', manifest)
        write_lt2_outputs(matrix_root=matrix_root, payload=payload, profile_rows=[], include_matrix_artifacts=False)
        print(json_dumps(payload))
        return 2

    if gt_shm_budget_mismatch is not None:
        shm_janitor_post = safe_run_shm_janitor(
            repo_root=repo_root,
            matrix_root=matrix_root,
            env=env,
            phase='post',
            prefixes=shm_janitor_prefixes,
            age_sec=shm_janitor_age_sec,
            owner_aware=SHM_JANITOR_OWNER_AWARE,
        )
        payload = dict(base_payload)
        payload.update({
            'final_status': 'BLOCKED_ENV',
            'decision': 'FAIL',
            'failure_stage': 'backend_budget_target_mismatch',
            'failure_reason': (
                'gt_shm_target_bytes='
                f"{gt_shm_budget_mismatch['gt_shm_target_bytes']}"
                ' exceeds effective_backend_budget_bytes='
                f"{gt_shm_budget_mismatch['effective_backend_budget_bytes']}"
                f" (source={effective_backend_budget_source}; gt_shm_ratio_pct={gt_shm_budget_mismatch['gt_shm_ratio_pct']};"
                f" pool_size_bytes={gt_shm_budget_mismatch['pool_size_bytes']})"
            ),
        })
        apply_shm_janitor_payload(
            payload,
            age_sec=shm_janitor_age_sec,
            prefixes=shm_janitor_prefixes,
            pre_result=shm_janitor_pre,
            post_result=shm_janitor_post,
        )
        manifest.update({
            'final_status': payload['final_status'],
            'decision': payload['decision'],
            'failure_stage': payload['failure_stage'],
            'failure_reason': payload['failure_reason'],
            'backend_guard_status': payload.get('backend_guard_status'),
            'effective_backend_budget_bytes': payload.get('effective_backend_budget_bytes'),
            'effective_backend_budget_source': payload.get('effective_backend_budget_source'),
            'gt_shm_target_bytes': payload.get('gt_shm_target_bytes'),
            'gt_shm_ratio_pct': payload.get('gt_shm_ratio_pct'),
            'pool_size_bytes': payload.get('pool_size_bytes'),
        })
        write_json(matrix_root / 'manifest.json', manifest)
        write_lt2_outputs(matrix_root=matrix_root, payload=payload, profile_rows=[], include_matrix_artifacts=False)
        print(json_dumps(payload))
        return 2

    env.update({
        'W5_KE7_RUN_ID': run_id,
        'W5_KE7_MATRIX_ROOT': str(matrix_root),
        'W5_KE7_LOG_ROOT': str(matrix_root.parent),
        'W5_KE7_TARGET_SEC': str(args.profile_target_sec),
        'W5_KE7_BENCH_DURATION_SEC': str(args.profile_target_sec),
        'W5_KE7_MIXED_READ_PCTS': args.mixed_read_pcts,
        'W5_KE7_PROFILE_SCOPE': args.profile_scope,
        'W5_KE7_LT_SHM_RATIO_PCT': str(args.lt_shm_ratio_pct),
        'W5_KE7_GT_SHM_RATIO_PCT': str(args.gt_shm_ratio_pct),
        'W5_KE7_BP_MODE': args.bp_mode,
        'W5_KE7_BP_WAIT_TIMEOUT_MS': str(bp_wait_timeout_ms),
        'H6B2_EXEC_MODEL': 'single_session_soak',
        'H6B2_SINGLE_SESSION_BENCH_WORKLOAD': 'mixed',
    })
    shm_janitor_pre = safe_run_shm_janitor(
        repo_root=repo_root,
        matrix_root=matrix_root,
        env=env,
        phase='pre',
        prefixes=shm_janitor_prefixes,
        age_sec=shm_janitor_age_sec,
        owner_aware=SHM_JANITOR_OWNER_AWARE,
    )
    if shm_janitor_pre.get('returncode') != 0:
        shm_janitor_post = safe_run_shm_janitor(
            repo_root=repo_root,
            matrix_root=matrix_root,
            env=env,
            phase='post',
            prefixes=shm_janitor_prefixes,
            age_sec=shm_janitor_age_sec,
            owner_aware=SHM_JANITOR_OWNER_AWARE,
        )
        payload = dict(base_payload)
        payload.update({
            'final_status': 'BLOCKED_ENV',
            'decision': 'FAIL',
        })
        apply_shm_janitor_payload(
            payload,
            age_sec=shm_janitor_age_sec,
            prefixes=shm_janitor_prefixes,
            pre_result=shm_janitor_pre,
            post_result=shm_janitor_post,
        )
        manifest.update({
            'final_status': payload['final_status'],
            'decision': payload['decision'],
            'backend_guard_status': payload.get('backend_guard_status'),
        })
        write_json(matrix_root / 'manifest.json', manifest)
        write_lt2_outputs(matrix_root=matrix_root, payload=payload, profile_rows=[], include_matrix_artifacts=False)
        print(json_dumps(payload))
        return 2

    def rc_is_zero(row: Dict[str, Any]) -> bool:
        rc = row.get('run_rc')
        return rc is not None and int(rc) == 0

    cmd = ['bash', str(repo_root / 'tests' / 'scripts' / 'run_w5_ke7_matrix.sh')]
    stdout_log = matrix_root / 'matrix_runner.stdout.log'
    stderr_log = matrix_root / 'matrix_runner.stderr.log'
    failure_traceback_path = matrix_root / 'failure_traceback.log'
    failure_stage = ''
    failure_reason = ''
    matrix_timeout_sec = (args.profile_target_sec * 4) + 3600
    matrix_rc: Optional[int] = None
    profile_rows: List[Dict[str, Any]] = []
    profile_rows_input: List[Dict[str, Any]] = []
    sampler: Optional[LT2SystemSampler] = None
    runtime_capacity_watcher: Optional[LT2RuntimeCapacityWatcher] = None
    runtime_capacity_report = dict(runtime_capacity_guard)
    try:
        sampler = LT2SystemSampler(matrix_root=matrix_root, sample_interval_sec=args.sample_interval_sec, fd_interval_sec=args.fd_interval_sec)
        sampler.start()
        try:
            with stdout_log.open('w', encoding='utf-8') as out_fp, stderr_log.open('w', encoding='utf-8') as err_fp:
                matrix_proc: Optional[subprocess.Popen[str]] = None
                try:
                    matrix_proc = subprocess.Popen(
                        cmd,
                        cwd=str(repo_root),
                        env=env,
                        stdout=out_fp,
                        stderr=err_fp,
                        text=True,
                        start_new_session=True,
                    )
                    runtime_capacity_watcher = LT2RuntimeCapacityWatcher(
                        matrix_root=matrix_root,
                        volume_dir=backend_runtime_dir,
                        free_bytes_threshold=int(runtime_capacity_guard['threshold_free_bytes']),
                        poll_interval_sec=float(runtime_capacity_guard['poll_interval_sec']),
                        consecutive_breach_samples=int(runtime_capacity_guard['consecutive_breach_samples']),
                        proc=matrix_proc,
                        stderr_fp=err_fp,
                        threshold_source=str(runtime_capacity_guard.get('threshold_source') or ''),
                        guard_roots=runtime_capacity_guard.get('root_reports'),
                        sample_volume_stats=stat_path_capacity,
                    )
                    if int(runtime_capacity_guard.get('armed') or 0) != 0:
                        runtime_capacity_watcher.start()
                    matrix_rc = matrix_proc.wait(timeout=matrix_timeout_sec)
                except subprocess.TimeoutExpired:
                    matrix_rc = 124
                    failure_stage = 'matrix_timeout'
                    failure_reason = f'run_w5_ke7_matrix.sh timed out after {matrix_timeout_sec}s'
                    err_fp.write(failure_reason + '\n')
                    err_fp.flush()
                    terminate_process_group(matrix_proc, stderr_fp=err_fp, reason=failure_reason)
                except Exception as exc:
                    terminate_process_group(
                        matrix_proc,
                        stderr_fp=err_fp,
                        reason=f'run_w5_ke7_matrix.sh raised {type(exc).__name__}: {exc}',
                    )
                    raise
                finally:
                    if runtime_capacity_watcher is not None:
                        runtime_capacity_watcher.stop()
                        runtime_capacity_watcher.join(
                            timeout=max(5, int(float(runtime_capacity_guard['poll_interval_sec'])) + 2)
                        )
                        runtime_capacity_report = runtime_capacity_watcher.snapshot()
                        if int(runtime_capacity_report.get('tripped') or 0) != 0:
                            failure_stage = 'runtime_capacity_guard'
                            failure_reason = str(runtime_capacity_report.get('reason') or '')
        except Exception as exc:
            failure_stage = failure_stage or 'matrix_exception'
            failure_reason = failure_reason or f'run_w5_ke7_matrix.sh raised {type(exc).__name__}: {exc}'
            failure_traceback_path.write_text(traceback.format_exc(), encoding='utf-8')
            with stderr_log.open('a', encoding='utf-8') as err_fp:
                err_fp.write(failure_reason + '\n')

        profile_rows_input = load_csv_rows(matrix_root / 'matrix_summary.tsv', delimiter='\t')
        matrix_status_env = read_env_file(matrix_root / 'status.env')
        matrix_decision_env = read_env_file(matrix_root / 'decision.out')
        stability_summary_path = matrix_root / 'stability_summary.csv'
        with stability_summary_path.open('w', newline='', encoding='utf-8') as fp:
            writer = csv.writer(fp)
            writer.writerow([
                'profile', 'ws_scope', 'run_dir', 'run_rc', 'recommendation', 'bench_correctness_summary',
                'mechanism_consistency_summary',
                'pressure_authority_enter_throttled_events', 'pressure_authority_terminal_open_events',
                'pressure_authority_terminal_explicit_fail_events',
                'pool_gate_throttled_count', 'mechanism_last_gate_state',
                'mechanism_queue_pending_max', 'mechanism_queue_inflight_max',
                'mechanism_backpressure_enter_throttled_total_max',
                'mechanism_backpressure_exit_throttled_total_max',
                'mechanism_backpressure_wait_wakeup_total_max',
                'mechanism_backpressure_wait_timeout_total_max',
                'original_failure_class', 'original_failure_stage', 'original_failure_signature',
                'original_failure_rc', 'original_failure_source', 'original_failure_reason',
                'decision_present', 'decision_evidence_status', 'mechanism_sample_count',
                'read_miss_max', 'range_get_requests_max', 'range_get_bytes_max', 'queue_depth_peak_max',
                'pool_min_free_pages', 'pool_max_dirty_pages', 'pool_max_pinned_pages',
                'oldest_dirty_age_proxy_sec_max', 'oldest_dirty_age_proxy_sec_last', 'dirty_active_span_count', 'final_quiesced',
                'worker_rss_kib_max', 'worker_rss_kib_last', 'worker_fd_count_max', 'worker_fd_count_last',
                'foreground_completion_time_sec', 'background_object_store_completion_time_sec',
                'background_object_store_completion_after_foreground_time_sec',
                'background_object_store_completion_observed', 'background_completion_checkpoint_reached',
                'backend_drain_completed', 'backend_drain_completion_time_sec', 'backend_drain_after_foreground_time_sec',
                'background_completion_contract_status',
            ])
            for row in profile_rows_input:
                run_dir = pathlib.Path(row['run_dir'])
                profile_decision_env = read_env_file(run_dir / 'decision.out')
                authority_counts = scan_pressure_authority_event_counts(run_dir)
                derived = derive_oldest_dirty_age(run_dir / 'pool_timeseries.csv', run_dir / 'derived_stability_timeseries.csv')
                external = summarize_external_samples(matrix_root / 'system_timeseries.csv', run_dir.name)
                completion = derive_profile_completion_metrics(
                    run_dir=run_dir,
                    matrix_row=row,
                    decision_env=profile_decision_env,
                )
                summary_row = {
                    'profile': row.get('profile', run_dir.name),
                    'ws_scope': row.get('ws_scope', ''),
                    'run_dir': str(run_dir),
                    'run_rc': parse_optional_int(row.get('run_rc')),
                    'recommendation': row.get('recommendation', ''),
                    'bench_correctness_summary': row.get('bench_correctness_summary', ''),
                    'mechanism_consistency_summary': row.get('mechanism_consistency_summary', ''),
                    'pool_gate_throttled_count': parse_optional_int(row.get('pool_gate_throttled_count')),
                    'mechanism_last_gate_state': row.get('mechanism_last_gate_state', ''),
                    'mechanism_queue_pending_max': parse_optional_int(row.get('mechanism_queue_pending_max')),
                    'mechanism_queue_inflight_max': parse_optional_int(row.get('mechanism_queue_inflight_max')),
                    'mechanism_backpressure_enter_throttled_total_max': parse_optional_int(row.get('mechanism_backpressure_enter_throttled_total_max')),
                    'mechanism_backpressure_exit_throttled_total_max': parse_optional_int(row.get('mechanism_backpressure_exit_throttled_total_max')),
                    'mechanism_backpressure_wait_wakeup_total_max': parse_optional_int(row.get('mechanism_backpressure_wait_wakeup_total_max')),
                    'mechanism_backpressure_wait_timeout_total_max': parse_optional_int(row.get('mechanism_backpressure_wait_timeout_total_max')),
                    'original_failure_class': row.get('original_failure_class', ''),
                    'original_failure_stage': row.get('original_failure_stage', ''),
                    'original_failure_signature': row.get('original_failure_signature', ''),
                    'original_failure_rc': row.get('original_failure_rc', ''),
                    'original_failure_source': row.get('original_failure_source', ''),
                    'original_failure_reason': row.get('original_failure_reason', ''),
                    'decision_present': parse_optional_int(row.get('decision_present')),
                    'decision_evidence_status': row.get('decision_evidence_status', ''),
                    'decision_evidence_missing_items': profile_decision_env.get(
                        'H6B2_EVIDENCE_MISSING_ITEMS',
                        profile_decision_env.get('evidence_missing_items', ''),
                    ),
                    'pressure_authority_enter_throttled_events': authority_counts['pressure_authority_enter_throttled_events'],
                    'pressure_authority_terminal_open_events': authority_counts['pressure_authority_terminal_open_events'],
                    'pressure_authority_terminal_explicit_fail_events': authority_counts[
                        'pressure_authority_terminal_explicit_fail_events'
                    ],
                    'pressure_authority_terminal_open_after_sample': scan_pressure_authority_terminal_open_after_sample(run_dir),
                    'mechanism_sample_count': parse_optional_int(row.get('mechanism_sample_count')),
                    'read_miss_max': parse_optional_int(row.get('read_miss_max')),
                    'range_get_requests_max': parse_optional_int(row.get('range_get_requests_max')),
                    'range_get_bytes_max': parse_optional_int(row.get('range_get_bytes_max')),
                    'queue_depth_peak_max': parse_optional_int(row.get('queue_depth_peak_max')),
                    'pool_min_free_pages': parse_optional_int(row.get('pool_min_free_pages')),
                    'pool_max_dirty_pages': parse_optional_int(row.get('pool_max_dirty_pages')),
                    'pool_max_pinned_pages': parse_optional_int(row.get('pool_max_pinned_pages')),
                    **derived,
                    **external,
                    **completion,
                }
                profile_rows.append(summary_row)
                writer.writerow([
                    summary_row['profile'], summary_row['ws_scope'], summary_row['run_dir'], maybe_int_text(summary_row['run_rc']), summary_row['recommendation'], summary_row['bench_correctness_summary'], summary_row['mechanism_consistency_summary'],
                    maybe_int_text(summary_row['pressure_authority_enter_throttled_events']),
                    maybe_int_text(summary_row['pressure_authority_terminal_open_events']),
                    maybe_int_text(summary_row['pressure_authority_terminal_explicit_fail_events']),
                    maybe_int_text(summary_row['pool_gate_throttled_count']), summary_row['mechanism_last_gate_state'],
                    maybe_int_text(summary_row['mechanism_queue_pending_max']), maybe_int_text(summary_row['mechanism_queue_inflight_max']),
                    maybe_int_text(summary_row['mechanism_backpressure_enter_throttled_total_max']),
                    maybe_int_text(summary_row['mechanism_backpressure_exit_throttled_total_max']),
                    maybe_int_text(summary_row['mechanism_backpressure_wait_wakeup_total_max']),
                    maybe_int_text(summary_row['mechanism_backpressure_wait_timeout_total_max']),
                    summary_row['original_failure_class'], summary_row['original_failure_stage'], summary_row['original_failure_signature'],
                    summary_row['original_failure_rc'], summary_row['original_failure_source'], summary_row['original_failure_reason'],
                    maybe_int_text(summary_row['decision_present']), summary_row['decision_evidence_status'], maybe_int_text(summary_row['mechanism_sample_count']),
                    maybe_int_text(summary_row['read_miss_max']), maybe_int_text(summary_row['range_get_requests_max']), maybe_int_text(summary_row['range_get_bytes_max']), maybe_int_text(summary_row['queue_depth_peak_max']),
                    maybe_int_text(summary_row['pool_min_free_pages']), maybe_int_text(summary_row['pool_max_dirty_pages']), maybe_int_text(summary_row['pool_max_pinned_pages']),
                    maybe_float_text(summary_row['oldest_dirty_age_proxy_sec_max'], 3), maybe_float_text(summary_row['oldest_dirty_age_proxy_sec_last'], 3), maybe_int_text(summary_row['dirty_active_span_count']), maybe_int_text(summary_row['final_quiesced']),
                    maybe_int_text(summary_row['worker_rss_kib_max']), maybe_int_text(summary_row['worker_rss_kib_last']), maybe_int_text(summary_row['worker_fd_count_max']), maybe_int_text(summary_row['worker_fd_count_last']),
                    maybe_float_text(summary_row['foreground_completion_time_sec'], 3),
                    maybe_float_text(summary_row['background_object_store_completion_time_sec'], 3),
                    maybe_float_text(summary_row['background_object_store_completion_after_foreground_time_sec'], 3),
                    maybe_int_text(summary_row['background_object_store_completion_observed']),
                    maybe_int_text(summary_row['background_completion_checkpoint_reached']),
                    maybe_int_text(summary_row['backend_drain_completed']),
                    maybe_float_text(summary_row['backend_drain_completion_time_sec'], 3),
                    maybe_float_text(summary_row['backend_drain_after_foreground_time_sec'], 3),
                    summary_row['background_completion_contract_status'],
                ])

        all_profile_rc_zero = all(rc_is_zero(row) for row in profile_rows)
        all_profile_recommendations_ready = all(recommendation_ready(row) for row in profile_rows)
        all_correctness_clean = all(correctness_clean(row) for row in profile_rows)
        effective_profile_count = observed_profile_count(
            matrix_root=matrix_root,
            profile_rows=profile_rows,
            profile_rows_input=profile_rows_input,
        )
        min_free_pages_candidates = [
            int(value)
            for value in (row.get('pool_min_free_pages') for row in profile_rows)
            if value is not None
        ]
        payload = dict(base_payload)
        payload.update({
            'matrix_rc': matrix_rc,
            'profile_count': effective_profile_count,
            'successful_profiles': sum(1 for row in profile_rows if profile_ready(row)),
            'all_profile_rc_zero': int(all_profile_rc_zero),
            'all_profile_recommendations_ready': int(all_profile_recommendations_ready),
            'all_correctness_clean': int(all_correctness_clean),
            'foreground_completion_time_sec_max': max_present_float(
                [row.get('foreground_completion_time_sec') for row in profile_rows]
            ),
            'foreground_completion_source_summary': summarize_unique_nonempty(
                [row.get('foreground_completion_source') for row in profile_rows]
            ),
            'background_object_store_completion_time_sec_max': max_present_float(
                [row.get('background_object_store_completion_time_sec') for row in profile_rows]
            ),
            'background_object_store_completion_source_summary': summarize_unique_nonempty(
                [row.get('background_object_store_completion_source') for row in profile_rows]
            ),
            'background_object_store_completion_after_foreground_time_sec_max': max_present_float(
                [row.get('background_object_store_completion_after_foreground_time_sec') for row in profile_rows]
            ),
            'background_object_store_completion_observed_all': int(
                profile_rows and all(int(row.get('background_object_store_completion_observed') or 0) == 1 for row in profile_rows)
            ),
            'background_completion_checkpoint_all_reached': int(
                profile_rows and all(int(row.get('background_completion_checkpoint_reached') or 0) == 1 for row in profile_rows)
            ),
            'background_completion_contract_status_summary': summarize_unique_nonempty(
                [row.get('background_completion_contract_status') for row in profile_rows]
            ),
            'backend_drain_completed_all': int(
                profile_rows and all(int(row.get('backend_drain_completed') or 0) == 1 for row in profile_rows)
            ),
            'backend_drain_activity_observed_all': int(
                profile_rows and all(int(row.get('backend_drain_activity_observed') or 0) == 1 for row in profile_rows)
            ),
            'backend_drain_completion_time_sec_max': max_present_float(
                [row.get('backend_drain_completion_time_sec') for row in profile_rows]
            ),
            'backend_drain_after_foreground_time_sec_max': max_present_float(
                [row.get('backend_drain_after_foreground_time_sec') for row in profile_rows]
            ),
            'backend_drain_last_queue_pending_max': max(
                (row.get('backend_drain_last_queue_pending') or 0) for row in profile_rows
            ) if profile_rows else None,
            'backend_drain_last_queue_inflight_max': max(
                (row.get('backend_drain_last_queue_inflight') or 0) for row in profile_rows
            ) if profile_rows else None,
            'max_read_miss_total': max((row.get('read_miss_max') or 0) for row in profile_rows) if profile_rows else None,
            'max_range_get_requests': max((row.get('range_get_requests_max') or 0) for row in profile_rows) if profile_rows else None,
            'max_queue_depth_peak': max((row.get('queue_depth_peak_max') or 0) for row in profile_rows) if profile_rows else None,
            'min_free_pages': min(min_free_pages_candidates) if min_free_pages_candidates else None,
            'max_dirty_pages': max((row.get('pool_max_dirty_pages') or 0) for row in profile_rows) if profile_rows else None,
            'max_pinned_pages': max((row.get('pool_max_pinned_pages') or 0) for row in profile_rows) if profile_rows else None,
            'max_oldest_dirty_age_proxy_sec': max((row.get('oldest_dirty_age_proxy_sec_max') or 0.0) for row in profile_rows) if profile_rows else None,
            'max_worker_rss_kib': max((row.get('worker_rss_kib_max') or 0) for row in profile_rows) if profile_rows else None,
            'max_worker_fd_count': max((row.get('worker_fd_count_max') or 0) for row in profile_rows) if profile_rows else None,
            'pressure_authority_enter_throttled_events_max': max(
                (row.get('pressure_authority_enter_throttled_events') or 0) for row in profile_rows
            ) if profile_rows else None,
            'pressure_authority_terminal_open_events_max': max(
                (row.get('pressure_authority_terminal_open_events') or 0) for row in profile_rows
            ) if profile_rows else None,
            'pressure_authority_terminal_explicit_fail_events_max': max(
                (row.get('pressure_authority_terminal_explicit_fail_events') or 0) for row in profile_rows
            ) if profile_rows else None,
        })
        manifest_truth_status, manifest_truth_summary = summarize_manifest_truth(profile_rows)
        payload['manifest_truth_status'] = manifest_truth_status
        payload['manifest_truth_summary'] = manifest_truth_summary
        payload['all_manifest_truth_clean'] = int(manifest_truth_status == 'ok')
        payload.update(extract_original_failure_metadata(matrix_decision_env, matrix_status_env))
        pressure_liveness = evaluate_pressure_liveness(profile_rows)
        pressure_metrics = pressure_liveness['metrics']
        payload['pressure_liveness_status'] = pressure_liveness['status']
        payload['pressure_liveness_summary'] = pressure_liveness['summary']
        payload['pressure_terminal_outcome'] = pressure_liveness['terminal_outcome']
        payload['pressure_gate_throttled_count_max'] = pressure_metrics.get('pool_gate_throttled_count')
        payload['pressure_backpressure_enter_throttled_total_max'] = pressure_metrics.get('mechanism_backpressure_enter_throttled_total_max')
        payload['pressure_backpressure_exit_throttled_total_max'] = pressure_metrics.get('mechanism_backpressure_exit_throttled_total_max')
        payload['pressure_backpressure_wait_wakeup_total_max'] = pressure_metrics.get('mechanism_backpressure_wait_wakeup_total_max')
        payload['pressure_backpressure_wait_timeout_total_max'] = pressure_metrics.get('mechanism_backpressure_wait_timeout_total_max')
        payload['pressure_queue_pending_max'] = pressure_metrics.get('mechanism_queue_pending_max')
        payload['pressure_queue_inflight_max'] = pressure_metrics.get('mechanism_queue_inflight_max')
        if not failure_stage and effective_profile_count > 0 and not profile_rows:
            failure_stage = 'profile_aggregation_contract_failure'
            failure_reason = (
                f'profile_count=0 despite {effective_profile_count} observed profile rows/artifacts'
            )
        if not failure_stage and matrix_rc == 0 and manifest_truth_status == 'regressed':
            failure_stage = 'manifest_truth_regression'
            failure_reason = manifest_truth_summary
        elif not failure_stage and matrix_rc == 0 and manifest_truth_status == 'incomplete_evidence':
            failure_stage = 'manifest_truth_evidence_incomplete'
            failure_reason = manifest_truth_summary
        if not failure_stage and matrix_rc == 0 and manifest_truth_status == 'ok':
            if pressure_liveness['status'] == 'regressed':
                failure_stage = 'pressure_liveness_regression'
                failure_reason = str(pressure_liveness['summary'])
            elif pressure_liveness['status'] == 'incomplete_evidence':
                failure_stage = 'pressure_liveness_evidence_incomplete'
                failure_reason = str(pressure_liveness['summary'])
        conflicting_bench_profiles = list_concrete_bench_failure_profiles(profile_rows)
        if not failure_stage and conflicting_bench_profiles:
            failure_stage = 'bench_failure_provenance_present'
            failure_reason = ';'.join(conflicting_bench_profiles)
        if not failure_stage and str(pressure_liveness['terminal_outcome']) == 'EXPLICIT_FAIL':
            failure_stage = 'pressure_terminal_explicit_fail'
            failure_reason = 'pressure_terminal_outcome=EXPLICIT_FAIL'
        payload['final_status'] = 'SUCCESS' if (matrix_rc == 0 and not failure_stage and all(profile_ready(row) for row in profile_rows)) else 'FAILED'
        payload['decision'] = 'PASS' if payload['final_status'] == 'SUCCESS' else 'FAIL'
    except Exception as exc:
        if not failure_stage:
            failure_stage = 'matrix_pipeline_exception'
            failure_reason = f'LT2 matrix pipeline raised {type(exc).__name__}: {exc}'
        failure_traceback_path.write_text(traceback.format_exc(), encoding='utf-8')
        effective_profile_count = observed_profile_count(
            matrix_root=matrix_root,
            profile_rows=profile_rows,
            profile_rows_input=profile_rows_input,
        )
        payload = dict(base_payload)
        payload.update({
            'matrix_rc': matrix_rc,
            'profile_count': effective_profile_count,
            'successful_profiles': sum(1 for row in profile_rows if profile_ready(row)),
            'all_profile_rc_zero': int(all(rc_is_zero(row) for row in profile_rows)),
            'all_profile_recommendations_ready': int(all(recommendation_ready(row) for row in profile_rows)),
            'all_correctness_clean': int(all(correctness_clean(row) for row in profile_rows)),
            'manifest_truth_status': summarize_manifest_truth(profile_rows)[0],
            'manifest_truth_summary': summarize_manifest_truth(profile_rows)[1],
            'all_manifest_truth_clean': int(summarize_manifest_truth(profile_rows)[0] == 'ok'),
            'final_status': 'FAILED',
            'decision': 'FAIL',
        })
        payload.update(extract_original_failure_metadata(
            read_env_file(matrix_root / 'decision.out'),
            read_env_file(matrix_root / 'status.env'),
        ))
    finally:
        if sampler is not None:
            sampler.stop()
            sampler.join(timeout=max(10, args.sample_interval_sec + 2))
        if runtime_capacity_watcher is not None and runtime_capacity_report == runtime_capacity_guard:
            runtime_capacity_report = runtime_capacity_watcher.snapshot()
        backend_post_cleanup = safe_run_backend_cleanup(
            repo_root=repo_root,
            matrix_root=matrix_root,
            env=env,
            phase='post',
            object_prefixes=object_prefixes,
            required_free_bytes=required_free_bytes,
            current_run_tokens=[],
            backend_profile=backend_profile,
        )
        shm_janitor_post = safe_run_shm_janitor(
            repo_root=repo_root,
            matrix_root=matrix_root,
            env=env,
            phase='post',
            prefixes=shm_janitor_prefixes,
            age_sec=shm_janitor_age_sec,
            owner_aware=SHM_JANITOR_OWNER_AWARE,
        )

    if failure_stage:
        payload['failure_stage'] = failure_stage
        payload['failure_reason'] = failure_reason
        if failure_traceback_path.exists():
            payload['failure_traceback_log'] = str(failure_traceback_path)
        if failure_stage == 'matrix_timeout':
            payload['matrix_timeout_sec'] = matrix_timeout_sec
    apply_lt2_runtime_capacity_guard_payload(payload, runtime_capacity_report)
    capacity_verdict = evaluate_capacity_comparable_run(payload, capacity_plan=capacity_plan)
    payload.update(capacity_verdict)
    payload['capacity_raw_metrics_summary'] = capacity_verdict.get('raw_metrics_summary', {})
    payload['capacity_normalized_metrics_summary'] = capacity_verdict.get('normalized_metrics_summary', {})
    if payload.get('capacity_comparable_run_ok') != 1 and payload.get('final_status') == 'SUCCESS':
        payload['final_status'] = 'FAILED'
        payload['decision'] = 'FAIL'
        if not payload.get('failure_stage'):
            payload['failure_stage'] = 'capacity_comparable_run'
            payload['failure_reason'] = payload.get('capacity_blocking_reason', '')
    apply_shm_janitor_payload(
        payload,
        age_sec=shm_janitor_age_sec,
        prefixes=shm_janitor_prefixes,
        pre_result=shm_janitor_pre,
        post_result=shm_janitor_post,
    )
    apply_backend_cleanup_payload(
        payload,
        backend_profile=backend_profile,
        object_prefixes=object_prefixes,
        required_free_bytes=required_free_bytes,
        pre_result=backend_pre_cleanup,
        post_result=backend_post_cleanup,
    )
    manifest.update({
        'final_status': payload['final_status'],
        'decision': payload['decision'],
        'backend_kind': payload.get('backend_kind'),
        'backend_profile_version': payload.get('backend_profile_version'),
        'backend_cleanup_mode': payload.get('backend_cleanup_mode'),
        'backend_runtime_dirs': payload.get('backend_runtime_dirs'),
        'backend_guard_status': payload.get('backend_guard_status'),
        'failure_stage': payload.get('failure_stage'),
        'failure_reason': payload.get('failure_reason', ''),
        'original_failure_class': payload.get('original_failure_class', ''),
        'original_failure_stage': payload.get('original_failure_stage', ''),
        'original_failure_signature': payload.get('original_failure_signature', ''),
        'original_failure_rc': payload.get('original_failure_rc', ''),
        'original_failure_source': payload.get('original_failure_source', ''),
        'original_failure_reason': payload.get('original_failure_reason', ''),
        'matrix_rc': payload.get('matrix_rc'),
        'profile_count': payload.get('profile_count'),
        'successful_profiles': payload.get('successful_profiles'),
        'foreground_completion_time_sec_max': payload.get('foreground_completion_time_sec_max'),
        'background_object_store_completion_time_sec_max': payload.get('background_object_store_completion_time_sec_max'),
        'background_object_store_completion_after_foreground_time_sec_max': payload.get(
            'background_object_store_completion_after_foreground_time_sec_max'
        ),
        'background_object_store_completion_observed_all': payload.get('background_object_store_completion_observed_all'),
        'background_completion_checkpoint_all_reached': payload.get('background_completion_checkpoint_all_reached'),
        'backend_drain_completed_all': payload.get('backend_drain_completed_all'),
        'backend_drain_completion_time_sec_max': payload.get('backend_drain_completion_time_sec_max'),
        'backend_drain_after_foreground_time_sec_max': payload.get('backend_drain_after_foreground_time_sec_max'),
        'manifest_truth_status': payload.get('manifest_truth_status'),
        'manifest_truth_summary': payload.get('manifest_truth_summary'),
        'capacity_plan_report': payload.get('capacity_plan_report'),
        'capacity_verdict_report': payload.get('capacity_verdict_report'),
        'capacity_admission_ok': payload.get('capacity_admission_ok'),
        'capacity_runtime_safe': payload.get('capacity_runtime_safe'),
        'capacity_comparable_run_ok': payload.get('capacity_comparable_run_ok'),
        'capacity_comparable_run_status': payload.get('capacity_comparable_run_status'),
        'capacity_blocking_stage': payload.get('capacity_blocking_stage', ''),
        'capacity_blocking_reason': payload.get('capacity_blocking_reason', ''),
        'runtime_guard_status': payload.get('runtime_guard_status'),
        'runtime_guard_report': payload.get('runtime_guard_report'),
        'runtime_guard_armed': payload.get('runtime_guard_armed'),
        'runtime_guard_reason': payload.get('runtime_guard_reason', ''),
        'backend_post_cleanup_status': backend_post_cleanup.get('status'),
        'backend_post_cleanup_report': backend_post_cleanup.get('report_path'),
        'backend_post_cleanup_blocked_reason': backend_post_cleanup.get('blocked_reason', ''),
        'backend_post_cleanup_cleanup_verified': backend_post_cleanup.get('cleanup_verified'),
    })
    write_json(matrix_root / 'manifest.json', manifest)
    write_lt2_outputs(matrix_root=matrix_root, payload=payload, profile_rows=profile_rows, include_matrix_artifacts=True)
    print(json_dumps(payload))
    return 0 if payload['final_status'] == 'SUCCESS' else 1


if __name__ == '__main__':
    raise SystemExit(main())
