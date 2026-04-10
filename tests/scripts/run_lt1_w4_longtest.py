#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import json
import os
import pathlib
import shutil
import signal
import subprocess
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from longtest_common import (
    append_jsonl,
    build_repo_runtime_env,
    default_run_id,
    ensure_dir,
    json_dumps,
    load_csv_rows,
    maybe_float_text,
    maybe_int_text,
    monotonic_sleep,
    numeric_percentile,
    parse_kv_tokens,
    parse_optional_float,
    parse_optional_int,
    parse_result_line,
    process_alive,
    resolve_path,
    run_capture,
    run_longtest_backend_s3_cleanup,
    sample_pid_fd_count,
    sample_pid_rss_kib,
    shell_join,
    start_process,
    stop_process_group,
    tachyon_test_object_prefixes,
    utc_iso,
    write_env_file,
    write_json,
)

DEFAULT_OUTPUT_ROOT = pathlib.Path('/Users/ender/Workspace/.tachyon-validation/longtests')
MIB = 1024 * 1024
GIB = 1024 * 1024 * 1024


@dataclass
class WindowState:
    write_durations: List[float] = field(default_factory=list)
    flush_durations: List[float] = field(default_factory=list)
    close_durations: List[float] = field(default_factory=list)
    hdu_switch_durations: List[float] = field(default_factory=list)
    case_successes: int = 0
    case_failures: int = 0
    max_queue_depth_peak: Optional[int] = None
    max_queue_pending_peak: Optional[int] = None
    max_queue_inflight_peak: Optional[int] = None
    max_dirty_age_proxy_sec: Optional[float] = None
    max_dirty_pages: Optional[int] = None
    max_dirty_orphan_files: Optional[int] = None
    max_pinned_pages: Optional[int] = None
    min_free_pages: Optional[int] = None
    max_rss_kib: Optional[int] = None
    max_fd_count: Optional[int] = None
    sample_count: int = 0


class StreamingWindowWriter:
    def __init__(self, path: pathlib.Path, *, run_start_epoch: float, window_sec: int) -> None:
        self.path = path
        self.run_start_epoch = run_start_epoch
        self.window_sec = window_sec
        self.current_index = 0
        self.current = WindowState()
        self.fp = path.open('w', newline='', encoding='utf-8')
        self.writer = csv.writer(self.fp)
        self.writer.writerow([
            'window_index', 'window_start_utc', 'window_end_utc',
            'write_count', 'write_p50_us', 'write_p95_us', 'write_p99_us',
            'flush_count', 'flush_p50_us', 'flush_p95_us', 'flush_p99_us',
            'close_count', 'close_p50_us', 'close_p95_us', 'close_p99_us',
            'hdu_switch_count', 'hdu_switch_p50_us', 'hdu_switch_p95_us', 'hdu_switch_p99_us',
            'case_successes', 'case_failures',
            'sample_count', 'max_queue_depth_peak', 'max_queue_pending_peak', 'max_queue_inflight_peak',
            'max_dirty_age_proxy_sec', 'max_dirty_pages', 'max_dirty_orphan_files',
            'max_pinned_pages', 'min_free_pages',
            'max_worker_rss_kib', 'max_worker_fd_count',
        ])

    def _window_epoch(self, index: int) -> float:
        return self.run_start_epoch + (index * self.window_sec)

    def _flush_until(self, target_index: int) -> None:
        while self.current_index < target_index:
            start_epoch = self._window_epoch(self.current_index)
            end_epoch = start_epoch + self.window_sec
            cur = self.current
            self.writer.writerow([
                self.current_index,
                utc_iso(start_epoch),
                utc_iso(end_epoch),
                len(cur.write_durations), maybe_float_text(numeric_percentile(cur.write_durations, 0.50), 3), maybe_float_text(numeric_percentile(cur.write_durations, 0.95), 3), maybe_float_text(numeric_percentile(cur.write_durations, 0.99), 3),
                len(cur.flush_durations), maybe_float_text(numeric_percentile(cur.flush_durations, 0.50), 3), maybe_float_text(numeric_percentile(cur.flush_durations, 0.95), 3), maybe_float_text(numeric_percentile(cur.flush_durations, 0.99), 3),
                len(cur.close_durations), maybe_float_text(numeric_percentile(cur.close_durations, 0.50), 3), maybe_float_text(numeric_percentile(cur.close_durations, 0.95), 3), maybe_float_text(numeric_percentile(cur.close_durations, 0.99), 3),
                len(cur.hdu_switch_durations), maybe_float_text(numeric_percentile(cur.hdu_switch_durations, 0.50), 3), maybe_float_text(numeric_percentile(cur.hdu_switch_durations, 0.95), 3), maybe_float_text(numeric_percentile(cur.hdu_switch_durations, 0.99), 3),
                cur.case_successes,
                cur.case_failures,
                cur.sample_count,
                maybe_int_text(cur.max_queue_depth_peak),
                maybe_int_text(cur.max_queue_pending_peak),
                maybe_int_text(cur.max_queue_inflight_peak),
                maybe_float_text(cur.max_dirty_age_proxy_sec, 3),
                maybe_int_text(cur.max_dirty_pages),
                maybe_int_text(cur.max_dirty_orphan_files),
                maybe_int_text(cur.max_pinned_pages),
                maybe_int_text(cur.min_free_pages),
                maybe_int_text(cur.max_rss_kib),
                maybe_int_text(cur.max_fd_count),
            ])
            self.current_index += 1
            self.current = WindowState()
            self.fp.flush()

    def _index_for_epoch(self, epoch: float) -> int:
        delta = max(0.0, epoch - self.run_start_epoch)
        return int(delta // self.window_sec)

    def add_event(self, epoch: float, category: str, duration_us: Optional[float]) -> None:
        if duration_us is None:
            return
        index = self._index_for_epoch(epoch)
        self._flush_until(index)
        target = {
            'write': self.current.write_durations,
            'flush': self.current.flush_durations,
            'close': self.current.close_durations,
            'hdu_switch': self.current.hdu_switch_durations,
        }.get(category)
        if target is not None:
            target.append(float(duration_us))

    def add_case_result(self, epoch: float, *, ok: bool) -> None:
        index = self._index_for_epoch(epoch)
        self._flush_until(index)
        if ok:
            self.current.case_successes += 1
        else:
            self.current.case_failures += 1

    def add_system_sample(self, epoch: float, sample: Dict[str, Any]) -> None:
        index = self._index_for_epoch(epoch)
        self._flush_until(index)
        self.current.sample_count += 1
        for field, attr, reducer in (
            ('recent_queue_depth_peak', 'max_queue_depth_peak', max),
            ('recent_queue_pending_peak', 'max_queue_pending_peak', max),
            ('recent_queue_inflight_peak', 'max_queue_inflight_peak', max),
            ('dirty_age_proxy_sec', 'max_dirty_age_proxy_sec', max),
            ('dirty_pages', 'max_dirty_pages', max),
            ('dirty_orphan_files', 'max_dirty_orphan_files', max),
            ('pinned_pages', 'max_pinned_pages', max),
            ('free_pages', 'min_free_pages', min),
            ('worker_rss_kib', 'max_rss_kib', max),
            ('worker_fd_count', 'max_fd_count', max),
        ):
            value = sample.get(field)
            if value is None:
                continue
            current_value = getattr(self.current, attr)
            setattr(self.current, attr, value if current_value is None else reducer(current_value, value))

    def close(self, end_epoch: float) -> None:
        final_index = self._index_for_epoch(end_epoch)
        self._flush_until(final_index + 1)
        self.fp.close()


class LT1Sampler(threading.Thread):
    def __init__(
        self,
        *,
        repo_root: pathlib.Path,
        build_dir: pathlib.Path,
        run_dir: pathlib.Path,
        shm_name: str,
        worker_log: pathlib.Path,
        runtime_state: Dict[str, Any],
        state_lock: threading.Lock,
        window_writer: StreamingWindowWriter,
        sample_interval_sec: int,
        fd_interval_sec: int,
    ) -> None:
        super().__init__(daemon=True)
        self.repo_root = repo_root
        self.build_dir = build_dir
        self.run_dir = run_dir
        self.shm_name = shm_name
        self.worker_log = worker_log
        self.runtime_state = runtime_state
        self.state_lock = state_lock
        self.window_writer = window_writer
        self.sample_interval_sec = sample_interval_sec
        self.fd_interval_sec = fd_interval_sec
        self.stop_event = threading.Event()
        self.output_path = run_dir / 'system_timeseries.csv'
        self.output_fp = self.output_path.open('w', newline='', encoding='utf-8')
        self.writer = csv.writer(self.output_fp)
        self.writer.writerow([
            'sample_epoch', 'sample_utc', 'worker_pid', 'worker_alive', 'worker_rss_kib', 'worker_fd_count',
            'state', 'ring_has_data', 'total_pages', 'used_pages', 'free_pages', 'dirty_pages',
            'dirty_orphan_files', 'pinned_pages', 'backpressure_gate_state',
            'dirty_age_proxy_sec', 'recent_queue_depth_peak', 'recent_queue_pending_peak', 'recent_queue_inflight_peak',
            'recent_range_get_requests', 'recent_range_get_bytes', 'recent_upload_bytes', 'recent_write_amplification', 'recent_reason_tag',
        ])
        self.last_fd_sample_epoch: float = 0.0
        self.worker_log_offset = 0
        self.dirty_nonzero_since: Optional[float] = None
        self.latest_quiescent_epoch: Optional[float] = None

    def stop(self) -> None:
        self.stop_event.set()

    def _recover_stats(self) -> Dict[str, str]:
        script = (
            f"set +e; cd {json.dumps(str(self.repo_root))}; source tachyon.env >/dev/null 2>&1; "
            f"export TACHYON_SHM_NAME={json.dumps(self.shm_name)}; "
            f"{json.dumps(str(self.build_dir / 'src' / 'tachyon_recover'))} stats"
        )
        proc = run_capture(['bash', '-lc', script], cwd=self.repo_root, timeout=20)
        return parse_kv_tokens(f"{proc.stdout}\n{proc.stderr}")

    def _parse_worker_tail(self) -> Dict[str, Any]:
        result: Dict[str, Any] = {
            'recent_queue_depth_peak': None,
            'recent_queue_pending_peak': None,
            'recent_queue_inflight_peak': None,
            'recent_range_get_requests': None,
            'recent_range_get_bytes': None,
            'recent_upload_bytes': None,
            'recent_write_amplification': None,
            'recent_reason_tag': None,
        }
        try:
            with self.worker_log.open('r', encoding='utf-8', errors='replace') as fp:
                fp.seek(self.worker_log_offset)
                data = fp.read()
                self.worker_log_offset = fp.tell()
        except OSError:
            return result
        for line in data.splitlines():
            if 'bench_q3_v1' not in line:
                continue
            parsed = parse_kv_tokens(line)
            for key, dest in (
                ('mpu_queue_depth_peak', 'recent_queue_depth_peak'),
                ('mpu_queue_pending_peak', 'recent_queue_pending_peak'),
                ('mpu_queue_inflight_peak', 'recent_queue_inflight_peak'),
                ('range_get_requests', 'recent_range_get_requests'),
                ('range_get_bytes', 'recent_range_get_bytes'),
                ('upload_bytes', 'recent_upload_bytes'),
            ):
                value = parse_optional_int(parsed.get(key))
                if value is None:
                    continue
                current = result[dest]
                result[dest] = value if current is None else max(current, value)
            write_amp = parse_optional_float(parsed.get('write_amplification'))
            if write_amp is not None:
                current_amp = result['recent_write_amplification']
                result['recent_write_amplification'] = write_amp if current_amp is None else max(current_amp, write_amp)
            if parsed.get('reason_tag'):
                result['recent_reason_tag'] = parsed['reason_tag']
        return result

    def run(self) -> None:
        while not self.stop_event.is_set():
            sample_epoch = time.time()
            with self.state_lock:
                worker_pid = self.runtime_state.get('worker_pid')
            worker_alive = 1 if process_alive(worker_pid) else 0
            rss_kib = sample_pid_rss_kib(worker_pid)
            fd_count = None
            if sample_epoch - self.last_fd_sample_epoch >= self.fd_interval_sec:
                fd_count = sample_pid_fd_count(worker_pid)
                self.last_fd_sample_epoch = sample_epoch
            stats = self._recover_stats()
            worker_tail = self._parse_worker_tail()
            ring_has_data = parse_optional_int(stats.get('ring_has_data'))
            total_pages = parse_optional_int(stats.get('total_pages'))
            used_pages = parse_optional_int(stats.get('used_pages'))
            free_pages = parse_optional_int(stats.get('free_pages'))
            dirty_pages = parse_optional_int(stats.get('dirty_pages'))
            dirty_orphan_files = parse_optional_int(stats.get('dirty_orphan_files'))
            pinned_pages = parse_optional_int(stats.get('pinned_pages'))
            gate_state = stats.get('backpressure_gate_state') or stats.get('gate_state') or stats.get('state_gate')
            dirty_nonzero = bool(
                (dirty_pages or 0) > 0 or
                (dirty_orphan_files or 0) > 0 or
                (ring_has_data or 0) > 0
            )
            if dirty_nonzero:
                if self.dirty_nonzero_since is None:
                    self.dirty_nonzero_since = sample_epoch
            else:
                self.dirty_nonzero_since = None
                self.latest_quiescent_epoch = sample_epoch
            dirty_age_proxy_sec = 0.0 if self.dirty_nonzero_since is None else max(0.0, sample_epoch - self.dirty_nonzero_since)
            row = {
                'sample_epoch': sample_epoch,
                'sample_utc': utc_iso(sample_epoch),
                'worker_pid': worker_pid,
                'worker_alive': worker_alive,
                'worker_rss_kib': rss_kib,
                'worker_fd_count': fd_count,
                'state': stats.get('state'),
                'ring_has_data': ring_has_data,
                'total_pages': total_pages,
                'used_pages': used_pages,
                'free_pages': free_pages,
                'dirty_pages': dirty_pages,
                'dirty_orphan_files': dirty_orphan_files,
                'pinned_pages': pinned_pages,
                'backpressure_gate_state': gate_state,
                'dirty_age_proxy_sec': dirty_age_proxy_sec,
                **worker_tail,
            }
            self.writer.writerow([
                f'{sample_epoch:.3f}', utc_iso(sample_epoch), '' if worker_pid is None else str(worker_pid), worker_alive,
                maybe_int_text(rss_kib), maybe_int_text(fd_count),
                stats.get('state', ''), maybe_int_text(ring_has_data), maybe_int_text(total_pages),
                maybe_int_text(used_pages), maybe_int_text(free_pages), maybe_int_text(dirty_pages),
                maybe_int_text(dirty_orphan_files), maybe_int_text(pinned_pages), gate_state or '',
                f'{dirty_age_proxy_sec:.3f}',
                maybe_int_text(row['recent_queue_depth_peak']), maybe_int_text(row['recent_queue_pending_peak']), maybe_int_text(row['recent_queue_inflight_peak']),
                maybe_int_text(row['recent_range_get_requests']), maybe_int_text(row['recent_range_get_bytes']), maybe_int_text(row['recent_upload_bytes']), maybe_float_text(row['recent_write_amplification'], 6), row['recent_reason_tag'] or '',
            ])
            self.output_fp.flush()
            self.window_writer.add_system_sample(sample_epoch, row)
            if self.stop_event.wait(self.sample_interval_sec):
                break
        self.output_fp.close()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description='Run LT1: W4-b derived long CFITSIO-like stress test with one injected worker fault.')
    parser.add_argument('--output-root', default=str(DEFAULT_OUTPUT_ROOT), help='Disk-backed root for longtest artifacts.')
    parser.add_argument('--output-dir', help='Explicit run output directory.')
    parser.add_argument('--run-id', help='Stable run identifier.')
    parser.add_argument('--build-dir', help='Explicit build directory; defaults to $TACHYON_BUILD_DIR or <repo>/build.')
    parser.add_argument('--target-sec', type=int, default=2 * 60 * 60, help='Total measured duration in seconds.')
    parser.add_argument('--window-sec', type=int, default=60, help='Window size for aggregated metrics.')
    parser.add_argument('--sample-interval-sec', type=int, default=5, help='System sampler interval.')
    parser.add_argument('--fd-interval-sec', type=int, default=30, help='FD sampler interval.')
    parser.add_argument('--fault-at-sec', type=int, help='Inject the single worker kill at this elapsed second; defaults to one-third of target.')
    parser.add_argument('--fault-mode', default='kill_worker', choices=('kill_worker', 'none'), help='Fault mode.')
    parser.add_argument('--fault-case-lead-sec', type=float, default=1.0, help='Delay after a case starts before killing the worker.')
    parser.add_argument('--case-timeout-sec', type=int, default=120, help='Timeout for one demo_cfitsio update invocation.')
    parser.add_argument('--case-max-retries', type=int, default=3, help='Unexpected failure retry budget per case.')
    parser.add_argument('--image-bytes', type=int, default=256 * MIB, help='Prepared FITS image size.')
    parser.add_argument('--block-bytes', type=int, default=64 * 1024, help='CFITSIO block size.')
    parser.add_argument('--header-update-interval-bytes', type=int, default=16 * MIB, help='Header update interval.')
    parser.add_argument('--flush-interval-ops', type=int, default=100, help='Periodic fits_flush_file interval.')
    parser.add_argument('--update-bytes', type=int, default=4 * 1024, help='Per-update overwrite size.')
    parser.add_argument('--update-count', type=int, default=10_000, help='Update operations per case.')
    parser.add_argument('--reopen-wait-ms', type=int, default=0, help='Delay between close and verify reopen.')
    parser.add_argument('--seed', type=int, default=20260312, help='Base deterministic seed.')
    parser.add_argument('--quiesce-timeout-sec', type=int, default=120, help='Wait for dirty/ring to drain after final case.')
    parser.add_argument('--path-slot-count', type=int, default=16, help='Reuse a bounded number of target paths to avoid unbounded object/file accumulation during long runs.')
    return parser.parse_args()


def repo_root_from_script() -> pathlib.Path:
    return pathlib.Path(__file__).resolve().parents[2]


def resolve_build_dir(repo_root: pathlib.Path, raw: Optional[str]) -> pathlib.Path:
    candidate = raw or os.environ.get('TACHYON_BUILD_DIR') or 'build'
    return resolve_path(repo_root, candidate)


def ensure_required_binaries(build_dir: pathlib.Path) -> None:
    required = [
        build_dir / 'src' / 'tachyon_worker',
        build_dir / 'src' / 'tachyon_recover',
        build_dir / 'src' / 'libtachyon_shim.so',
        build_dir / 'tests' / 'demo_cfitsio',
    ]
    missing = [str(path) for path in required if not path.exists()]
    if missing:
        raise FileNotFoundError(f'missing_build_binaries: {missing}')


def build_runtime_env(repo_root: pathlib.Path, build_dir: pathlib.Path) -> Dict[str, str]:
    env = os.environ.copy()
    try:
        env_lines = (repo_root / 'tachyon.env').read_text(encoding='utf-8', errors='replace').splitlines()
    except OSError:
        env_lines = []
    for raw_line in env_lines:
        line = raw_line.strip()
        if not line or line.startswith('#') or '=' not in line:
            continue
        if line.startswith('export '):
            line = line[len('export '):].strip()
        key, value = line.split('=', 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
            value = value[1:-1]
        if key and (key not in env or not str(env.get(key, '')).strip()):
            env[key] = value
    env['TACHYON_BUILD_DIR'] = str(build_dir)
    return env


def make_run_dir(repo_root: pathlib.Path, args: argparse.Namespace) -> pathlib.Path:
    if args.output_dir:
        return resolve_path(repo_root, args.output_dir)
    root = pathlib.Path(args.output_root).expanduser()
    run_id = args.run_id or default_run_id('lt1-w4-longtest')
    return (root / run_id).resolve()


def build_shm_name(run_id: str) -> str:
    safe = ''.join(ch if ch.isalnum() else '_' for ch in run_id)
    return f'tachyon_lt1_{safe}'[:180]


def remove_shm_stub(shm_name: str) -> None:
    for candidate in (
        pathlib.Path('/dev/shm') / shm_name.lstrip('/'),
        pathlib.Path('/tmp') / shm_name.lstrip('/'),
    ):
        try:
            candidate.unlink()
        except FileNotFoundError:
            pass
        except OSError:
            pass


def collect_recover_stats(repo_root: pathlib.Path, build_dir: pathlib.Path, shm_name: str) -> Dict[str, str]:
    script = (
        f"set +e; cd {json.dumps(str(repo_root))}; source tachyon.env >/dev/null 2>&1; "
        f"export TACHYON_SHM_NAME={json.dumps(shm_name)}; "
        f"{json.dumps(str(build_dir / 'src' / 'tachyon_recover'))} stats"
    )
    proc = run_capture(['bash', '-lc', script], cwd=repo_root, timeout=20)
    return parse_kv_tokens(f"{proc.stdout}\n{proc.stderr}")


def classify_quiesce_stats(stats: Dict[str, str]) -> Dict[str, Any]:
    state = (stats.get('state') or '').strip()
    ring_has_data = parse_optional_int(stats.get('ring_has_data'))
    dirty_pages = parse_optional_int(stats.get('dirty_pages'))
    dirty_orphan_files = parse_optional_int(stats.get('dirty_orphan_files'))
    pinned_pages = parse_optional_int(stats.get('pinned_pages'))
    dirty_present = bool((ring_has_data or 0) > 0 or (dirty_pages or 0) > 0 or (dirty_orphan_files or 0) > 0)
    active_dirty = bool(
        (ring_has_data or 0) > 0 or
        (state not in ('', 'READY') and ((dirty_pages or 0) > 0 or (dirty_orphan_files or 0) > 0))
    )
    if not dirty_present:
        dirty_class = 'QUIESCENT'
        quiesce_blocker = 'none'
    elif active_dirty and (dirty_orphan_files or 0) > 0:
        dirty_class = 'MIXED_ACTIVE_ORPHAN_DIRTY'
        quiesce_blocker = 'active_dirty+dirty_orphan_files'
    elif active_dirty:
        dirty_class = 'ACTIVE_DIRTY'
        quiesce_blocker = 'active_dirty'
    elif (dirty_orphan_files or 0) > 0:
        dirty_class = 'ORPHAN_DIRTY'
        quiesce_blocker = 'dirty_orphan_files'
    else:
        dirty_class = 'RESIDUAL_DIRTY'
        quiesce_blocker = 'dirty_pages'
    return {
        'state': state,
        'ring_has_data': ring_has_data,
        'dirty_pages': dirty_pages,
        'dirty_orphan_files': dirty_orphan_files,
        'pinned_pages': pinned_pages,
        'dirty_class': dirty_class,
        'quiesce_blocker': quiesce_blocker,
        'is_quiescent': dirty_class == 'QUIESCENT',
    }


def observe_quiesce(
    *,
    repo_root: pathlib.Path,
    build_dir: pathlib.Path,
    run_dir: pathlib.Path,
    shm_name: str,
    fault_events_path: pathlib.Path,
    timeout_sec: int,
) -> Dict[str, Any]:
    trace_path = run_dir / 'quiesce_trace.jsonl'
    summary_path = run_dir / 'quiesce_summary.json'
    failure_path = ensure_dir(run_dir / 'failures') / 'quiesce_timeout.json'
    start_epoch = time.time()
    deadline = time.monotonic() + timeout_sec
    sample_count = 0
    last_sample: Optional[Dict[str, Any]] = None
    last_blocker: Optional[str] = None
    max_dirty_orphan_files: Optional[int] = None
    max_dirty_pages: Optional[int] = None
    append_jsonl(fault_events_path, {
        'event': 'quiesce_wait_start',
        'ts_utc': utc_iso(start_epoch),
        'timeout_sec': timeout_sec,
        'trace_path': str(trace_path),
    })
    status = 'timeout'
    while time.monotonic() < deadline:
        sample_epoch = time.time()
        recover_stats = collect_recover_stats(repo_root, build_dir, shm_name)
        view = classify_quiesce_stats(recover_stats)
        sample = {
            'sample_index': sample_count,
            'sample_epoch': round(sample_epoch, 3),
            'sample_utc': utc_iso(sample_epoch),
            'elapsed_sec': round(max(0.0, sample_epoch - start_epoch), 3),
            'state': view['state'],
            'ring_has_data': view['ring_has_data'],
            'dirty_pages': view['dirty_pages'],
            'dirty_orphan_files': view['dirty_orphan_files'],
            'pinned_pages': view['pinned_pages'],
            'dirty_class': view['dirty_class'],
            'quiesce_blocker': view['quiesce_blocker'],
            'recover_stats': recover_stats,
        }
        append_jsonl(trace_path, sample)
        if sample['quiesce_blocker'] != last_blocker:
            append_jsonl(fault_events_path, {
                'event': 'quiesce_observation',
                'ts_utc': sample['sample_utc'],
                'dirty_class': sample['dirty_class'],
                'quiesce_blocker': sample['quiesce_blocker'],
                'ring_has_data': sample['ring_has_data'],
                'dirty_pages': sample['dirty_pages'],
                'dirty_orphan_files': sample['dirty_orphan_files'],
            })
            last_blocker = sample['quiesce_blocker']
        if sample['dirty_orphan_files'] is not None:
            max_dirty_orphan_files = sample['dirty_orphan_files'] if max_dirty_orphan_files is None else max(max_dirty_orphan_files, sample['dirty_orphan_files'])
        if sample['dirty_pages'] is not None:
            max_dirty_pages = sample['dirty_pages'] if max_dirty_pages is None else max(max_dirty_pages, sample['dirty_pages'])
        last_sample = sample
        sample_count += 1
        if view['is_quiescent']:
            status = 'converged'
            break
        time.sleep(1.0)
    end_epoch = time.time()
    summary = {
        'status': status,
        'timeout_sec': timeout_sec,
        'sample_count': sample_count,
        'elapsed_sec': round(max(0.0, end_epoch - start_epoch), 3),
        'last_dirty_class': None if last_sample is None else last_sample.get('dirty_class'),
        'last_quiesce_blocker': None if last_sample is None else last_sample.get('quiesce_blocker'),
        'max_dirty_pages': max_dirty_pages,
        'max_dirty_orphan_files': max_dirty_orphan_files,
        'last_sample': last_sample,
        'trace_path': str(trace_path),
        'failure_artifact_path': str(failure_path) if status != 'converged' else None,
    }
    write_json(summary_path, summary)
    append_jsonl(fault_events_path, {
        'event': 'quiesce_converged' if status == 'converged' else 'quiesce_timeout',
        'ts_utc': utc_iso(end_epoch),
        'elapsed_sec': summary['elapsed_sec'],
        'dirty_class': summary['last_dirty_class'],
        'quiesce_blocker': summary['last_quiesce_blocker'],
        'max_dirty_pages': summary['max_dirty_pages'],
        'max_dirty_orphan_files': summary['max_dirty_orphan_files'],
        'summary_path': str(summary_path),
    })
    if status != 'converged':
        failure_payload = dict(summary)
        failure_payload['system_timeseries_tail'] = load_csv_rows(run_dir / 'system_timeseries.csv')[-8:]
        write_json(failure_path, failure_payload)
    summary['summary_path'] = str(summary_path)
    return summary


def wait_for_worker_ready(
    repo_root: pathlib.Path,
    build_dir: pathlib.Path,
    shm_name: str,
    *,
    worker_log: Optional[pathlib.Path] = None,
    log_offset: int = 0,
    timeout_sec: int = 45,
) -> bool:
    deadline = time.monotonic() + timeout_sec
    ready_streak = 0
    saw_new_ready_log = worker_log is None
    while time.monotonic() < deadline:
        if worker_log is not None:
            try:
                with worker_log.open('r', encoding='utf-8', errors='replace') as fp:
                    fp.seek(log_offset)
                    if 'State transitioned to READY. System fully operational.' in fp.read():
                        saw_new_ready_log = True
            except OSError:
                pass
        stats = collect_recover_stats(repo_root, build_dir, shm_name)
        state = (stats.get('state') or '').strip()
        total_pages = parse_optional_int(stats.get('total_pages'))
        if saw_new_ready_log and state == 'READY' and total_pages is not None:
            ready_streak += 1
            if ready_streak >= 2:
                time.sleep(1.0)
                return True
        else:
            ready_streak = 0
        time.sleep(0.5)
    return False


def make_shim_wrapped_command(repo_root: pathlib.Path,
                              build_dir: pathlib.Path,
                              argv: List[str]) -> List[str]:
    rendered = shell_join(argv)
    script = (
        f"set -e; cd {json.dumps(str(repo_root))}; "
        "source tachyon.env >/dev/null 2>&1; "
        f"export TACHYON_BUILD_DIR={json.dumps(str(build_dir))}; "
        f"export LD_PRELOAD={json.dumps(str(build_dir / 'src' / 'libtachyon_shim.so'))}; "
        f"exec {rendered}"
    )
    return ['bash', '-lc', script]


def start_worker(repo_root: pathlib.Path,
                 build_dir: pathlib.Path,
                 worker_log: pathlib.Path,
                 shm_name: str) -> subprocess.Popen[str]:
    env = os.environ.copy()
    env['TACHYON_SHM_NAME'] = shm_name
    env['TACHYON_BUILD_DIR'] = str(build_dir)
    proc = start_process(
        ['bash', '-lc',
         f"set -e; source tachyon.env >/dev/null 2>&1; "
         f"export TACHYON_BUILD_DIR={json.dumps(str(build_dir))}; "
         f"exec {json.dumps(str(build_dir / 'src' / 'tachyon_worker'))}"],
        cwd=repo_root,
        env=env,
        stdout_path=worker_log,
    )
    return proc


def kill_worker_pid(pid: Optional[int]) -> None:
    if pid is None:
        return
    try:
        os.killpg(os.getpgid(pid), signal.SIGKILL)
    except OSError:
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass




def normalize_subprocess_text(value: Any) -> str:
    if value is None:
        return ''
    if isinstance(value, bytes):
        return value.decode('utf-8', errors='replace')
    return str(value)

def parse_case_event_log(
    event_log: pathlib.Path,
    *,
    case_start_epoch: float,
    window_writer: StreamingWindowWriter,
) -> Dict[str, Any]:
    metrics: Dict[str, List[float]] = {
        'write': [],
        'flush': [],
        'close': [],
        'hdu_switch': [],
    }
    if not event_log.exists():
        return {f'{name}_p99_us': None for name in metrics}
    with event_log.open('r', encoding='utf-8', errors='replace') as fp:
        for line in fp:
            line = line.strip()
            if not line:
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(event, dict):
                continue
            if event.get('phase') != 'update':
                continue
            name = event.get('event')
            if name == 'data_write':
                category = 'write'
            elif name == 'fits_flush_file':
                category = 'flush'
            elif name == 'fits_close_file':
                category = 'close'
            elif name == 'hdu_switch':
                category = 'hdu_switch'
            else:
                continue
            duration_us = parse_optional_float(event.get('duration_us'))
            ts_us = parse_optional_float(event.get('ts_us'))
            if duration_us is not None:
                metrics[category].append(duration_us)
            if ts_us is not None:
                absolute_epoch = case_start_epoch + (ts_us / 1_000_000.0)
                window_writer.add_event(absolute_epoch, category, duration_us)
    return {
        'write_p50_us': numeric_percentile(metrics['write'], 0.50),
        'write_p95_us': numeric_percentile(metrics['write'], 0.95),
        'write_p99_us': numeric_percentile(metrics['write'], 0.99),
        'flush_p50_us': numeric_percentile(metrics['flush'], 0.50),
        'flush_p95_us': numeric_percentile(metrics['flush'], 0.95),
        'flush_p99_us': numeric_percentile(metrics['flush'], 0.99),
        'close_p50_us': numeric_percentile(metrics['close'], 0.50),
        'close_p95_us': numeric_percentile(metrics['close'], 0.95),
        'close_p99_us': numeric_percentile(metrics['close'], 0.99),
        'hdu_switch_p50_us': numeric_percentile(metrics['hdu_switch'], 0.50),
        'hdu_switch_p95_us': numeric_percentile(metrics['hdu_switch'], 0.95),
        'hdu_switch_p99_us': numeric_percentile(metrics['hdu_switch'], 0.99),
        'write_event_count': len(metrics['write']),
        'flush_event_count': len(metrics['flush']),
        'close_event_count': len(metrics['close']),
        'hdu_switch_event_count': len(metrics['hdu_switch']),
    }


def write_cases_header(path: pathlib.Path) -> None:
    with path.open('w', newline='', encoding='utf-8') as fp:
        writer = csv.writer(fp)
        writer.writerow([
            'case_id', 'attempt', 'case_start_utc', 'case_end_utc', 'worker_pid_start', 'worker_restart_count',
            'status', 'error', 'rc', 'elapsed_seconds', 'prepare_seconds', 'write_stage_seconds', 'verify_read_seconds', 'flush_seconds', 'close_seconds',
            'application_write_throughput_mib_per_s', 'write_stage_throughput_mib_per_s', 'logical_write_bytes', 'data_write_ops',
            'header_update_count', 'hdu_switch_count', 'flush_count', 'reopen_ok', 'keyword_ok', 'data_ok',
            'write_p50_us', 'write_p95_us', 'write_p99_us', 'flush_p50_us', 'flush_p95_us', 'flush_p99_us',
            'close_p50_us', 'close_p95_us', 'close_p99_us', 'hdu_switch_p50_us', 'hdu_switch_p95_us', 'hdu_switch_p99_us',
        ])


def append_case_row(path: pathlib.Path, row: Dict[str, Any]) -> None:
    with path.open('a', newline='', encoding='utf-8') as fp:
        writer = csv.writer(fp)
        writer.writerow([
            row.get('case_id'), row.get('attempt'), row.get('case_start_utc'), row.get('case_end_utc'), row.get('worker_pid_start'), row.get('worker_restart_count'),
            row.get('status'), row.get('error'), row.get('rc'),
            maybe_float_text(row.get('elapsed_seconds')), maybe_float_text(row.get('prepare_seconds')), maybe_float_text(row.get('write_stage_seconds')), maybe_float_text(row.get('verify_read_seconds')), maybe_float_text(row.get('flush_seconds')), maybe_float_text(row.get('close_seconds')),
            maybe_float_text(row.get('application_write_throughput_mib_per_s')), maybe_float_text(row.get('write_stage_throughput_mib_per_s')), maybe_int_text(row.get('logical_write_bytes')), maybe_int_text(row.get('data_write_ops')),
            maybe_int_text(row.get('header_update_count')), maybe_int_text(row.get('hdu_switch_count')), maybe_int_text(row.get('flush_count')), maybe_int_text(row.get('reopen_ok')), maybe_int_text(row.get('keyword_ok')), maybe_int_text(row.get('data_ok')),
            maybe_float_text(row.get('write_p50_us'), 3), maybe_float_text(row.get('write_p95_us'), 3), maybe_float_text(row.get('write_p99_us'), 3), maybe_float_text(row.get('flush_p50_us'), 3), maybe_float_text(row.get('flush_p95_us'), 3), maybe_float_text(row.get('flush_p99_us'), 3),
            maybe_float_text(row.get('close_p50_us'), 3), maybe_float_text(row.get('close_p95_us'), 3), maybe_float_text(row.get('close_p99_us'), 3), maybe_float_text(row.get('hdu_switch_p50_us'), 3), maybe_float_text(row.get('hdu_switch_p95_us'), 3), maybe_float_text(row.get('hdu_switch_p99_us'), 3),
        ])


def summarize_window_csv(path: pathlib.Path) -> Dict[str, Any]:
    rows = load_csv_rows(path)
    write_p99 = [parse_optional_float(row.get('write_p99_us')) for row in rows]
    write_p99 = [value for value in write_p99 if value is not None]
    flush_p99 = [parse_optional_float(row.get('flush_p99_us')) for row in rows]
    flush_p99 = [value for value in flush_p99 if value is not None]
    close_p99 = [parse_optional_float(row.get('close_p99_us')) for row in rows]
    close_p99 = [value for value in close_p99 if value is not None]
    def drift(values: List[float]) -> Optional[float]:
        if len(values) < 4:
            return None
        quarter = max(1, len(values) // 4)
        head = [value for value in values[:quarter] if value > 0]
        tail = [value for value in values[-quarter:] if value > 0]
        if not head or not tail:
            return None
        head_avg = sum(head) / len(head)
        tail_avg = sum(tail) / len(tail)
        if head_avg <= 0:
            return None
        return tail_avg / head_avg
    return {
        'window_count': len(rows),
        'write_p99_us_max': max(write_p99) if write_p99 else None,
        'flush_p99_us_max': max(flush_p99) if flush_p99 else None,
        'close_p99_us_max': max(close_p99) if close_p99 else None,
        'write_p99_drift_ratio': drift(write_p99),
        'flush_p99_drift_ratio': drift(flush_p99),
        'close_p99_drift_ratio': drift(close_p99),
    }


def render_report(path: pathlib.Path, payload: Dict[str, Any]) -> None:
    lines = [
        '# LT1 W4-b 高压长测报告',
        '',
        '## 协议',
        f"- run_id: `{payload['run_id']}`",
        f"- output_dir: `{payload['output_dir']}`",
        f"- build_dir: `{payload.get('build_dir')}`",
        f"- target_sec: `{payload['target_sec']}`",
        f"- window_sec: `{payload['window_sec']}`",
        f"- workload: `demo_cfitsio --mode update` derived from W4-b (`image_bytes={payload['image_bytes']}`, `update_bytes={payload['update_bytes']}`, `update_count={payload['update_count']}`, `flush_interval_ops={payload['flush_interval_ops']}`, `path_slot_count={payload['path_slot_count']}`)",
        f"- fault_mode: `{payload['fault_mode']}` at ~`{payload['fault_at_sec']}`s",
        '',
        '## Correctness',
        f"- success_cases: `{payload['success_cases']}` / total_cases: `{payload['total_cases']}`",
        f"- unexpected_failures: `{payload['unexpected_failures']}`",
        f"- all_success_reopen_ok: `{payload['all_success_reopen_ok']}`",
        f"- all_success_keyword_ok: `{payload['all_success_keyword_ok']}`",
        f"- all_success_data_ok: `{payload['all_success_data_ok']}`",
        '',
        '## 故障与恢复',
        f"- fault_injected: `{payload['fault_injected']}`",
        f"- fault_propagated: `{payload['fault_propagated']}`",
        f"- fault_failure_case: `{payload.get('fault_failure_case')}`",
        f"- recovery_seconds_to_next_success: `{payload.get('recovery_seconds_to_next_success')}`",
        f"- worker_restart_count: `{payload['worker_restart_count']}`",
        '',
        '## 稳态 / 时间序列',
        f"- write_p99_us_max: `{payload.get('write_p99_us_max')}`",
        f"- flush_p99_us_max: `{payload.get('flush_p99_us_max')}`",
        f"- close_p99_us_max: `{payload.get('close_p99_us_max')}`",
        f"- write_p99_drift_ratio: `{payload.get('write_p99_drift_ratio')}`",
        f"- max_queue_depth_peak: `{payload.get('max_queue_depth_peak')}`",
        f"- max_dirty_age_proxy_sec: `{payload.get('max_dirty_age_proxy_sec')}`",
        f"- max_dirty_orphan_files: `{payload.get('max_dirty_orphan_files')}`",
        f"- min_free_pages: `{payload.get('min_free_pages')}`",
        f"- max_pinned_pages: `{payload.get('max_pinned_pages')}`",
        f"- max_worker_rss_kib: `{payload.get('max_worker_rss_kib')}`",
        f"- max_worker_fd_count: `{payload.get('max_worker_fd_count')}`",
        '',
        '## Quiesce',
        f"- quiesce_status: `{payload.get('quiesce_status')}`",
        f"- quiesce_elapsed_sec: `{payload.get('quiesce_elapsed_sec')}`",
        f"- quiesce_last_dirty_class: `{payload.get('quiesce_last_dirty_class')}`",
        f"- quiesce_last_blocker: `{payload.get('quiesce_last_blocker')}`",
        f"- quiesce_max_dirty_pages: `{payload.get('quiesce_max_dirty_pages')}`",
        f"- quiesce_max_dirty_orphan_files: `{payload.get('quiesce_max_dirty_orphan_files')}`",
        '',
        '## 结论',
        f"- final_status: `{payload['final_status']}`",
        f"- decision: `{payload['decision']}`",
        '',
        '## 产物',
        '- `cases.csv`',
        '- `window_summary.csv`',
        '- `system_timeseries.csv`',
        '- `fault_events.jsonl`',
        '- `status.env` / `decision.out` / `manifest.json`',
    ]
    path.write_text('\n'.join(lines) + '\n', encoding='utf-8')


def main() -> int:
    args = parse_args()
    repo_root = repo_root_from_script()
    build_dir = resolve_build_dir(repo_root, args.build_dir)
    ensure_required_binaries(build_dir)
    runtime_env = build_runtime_env(repo_root, build_dir)
    run_dir = make_run_dir(repo_root, args)
    run_id = args.run_id or default_run_id('lt1-w4-longtest')
    shm_name = build_shm_name(run_id)
    fault_at_sec = args.fault_at_sec if args.fault_at_sec is not None else max(1, args.target_sec // 3)

    ensure_dir(run_dir)
    failures_dir = ensure_dir(run_dir / 'failures')
    write_cases_header(run_dir / 'cases.csv')
    fault_events = run_dir / 'fault_events.jsonl'
    worker_log = run_dir / 'worker.log'
    window_writer = StreamingWindowWriter(run_dir / 'window_summary.csv', run_start_epoch=time.time(), window_sec=args.window_sec)
    runtime_state: Dict[str, Any] = {'worker_pid': None, 'current_case_running': False, 'current_case_id': None}
    state_lock = threading.Lock()
    worker_control_lock = threading.Lock()

    guard_required_free_bytes = max(args.path_slot_count * args.image_bytes * 2, 24 * GIB)
    guard = run_longtest_backend_s3_cleanup(
        repo_root=repo_root,
        output_dir=run_dir,
        env=runtime_env,
        current_run_tokens=[run_id],
        object_prefixes=tachyon_test_object_prefixes(['tachyon/lt1_']),
        required_free_bytes=guard_required_free_bytes,
        report_name='backend_s3_guard.json',
        backend_kind='generic_s3',
    )
    if guard.get('guard_status') != 'ok':
        payload = {
            'run_id': run_id,
            'output_dir': str(run_dir),
            'build_dir': str(build_dir),
            'target_sec': args.target_sec,
            'window_sec': args.window_sec,
            'image_bytes': args.image_bytes,
            'update_bytes': args.update_bytes,
            'update_count': args.update_count,
            'flush_interval_ops': args.flush_interval_ops,
            'path_slot_count': args.path_slot_count,
            'fault_mode': args.fault_mode,
            'fault_at_sec': fault_at_sec,
            'total_cases': 0,
            'success_cases': 0,
            'unexpected_failures': 0,
            'all_success_reopen_ok': 0,
            'all_success_keyword_ok': 0,
            'all_success_data_ok': 0,
            'fault_injected': 0,
            'fault_propagated': 0,
            'fault_failure_case': None,
            'recovery_seconds_to_next_success': None,
            'worker_restart_count': 0,
            'unexpected_worker_death_count': 0,
            'write_p99_us_max': None,
            'flush_p99_us_max': None,
            'close_p99_us_max': None,
            'write_p99_drift_ratio': None,
            'max_queue_depth_peak': None,
            'max_dirty_age_proxy_sec': None,
            'max_dirty_orphan_files': None,
            'min_free_pages': None,
            'max_pinned_pages': None,
            'max_worker_rss_kib': None,
            'max_worker_fd_count': None,
            'quiesce_status': None,
            'quiesce_elapsed_sec': None,
            'quiesce_last_dirty_class': None,
            'quiesce_last_blocker': None,
            'quiesce_max_dirty_pages': None,
            'quiesce_max_dirty_orphan_files': None,
            'final_status': 'BLOCKED_ENV',
            'decision': 'FAIL',
            'elapsed_wall_seconds': 0.0,
            'backend_guard_status': guard.get('guard_status'),
            'backend_guard_blocked_reason': guard.get('blocked_reason', ''),
            'backend_guard_report': str(run_dir / 'backend_s3_guard.json'),
        }
        write_json(run_dir / 'summary.json', payload)
        write_env_file(run_dir / 'status.env', {
            'LT1_RUN_ID': run_id,
            'LT1_STATUS': payload['final_status'],
            'LT1_DECISION': payload['decision'],
            'LT1_BACKEND_GUARD_STATUS': payload['backend_guard_status'],
            'LT1_BACKEND_GUARD_REASON': payload['backend_guard_blocked_reason'],
            'LT1_BACKEND_GUARD_REPORT': payload['backend_guard_report'],
        })
        write_env_file(run_dir / 'decision.out', {
            'recommendation': payload['decision'],
            'status': payload['final_status'],
            'backend_guard_report': payload['backend_guard_report'],
        })
        render_report(run_dir / 'report.md', payload)
        print(json_dumps(payload))
        return 2

    manifest = {
        'run_id': run_id,
        'kind': 'LT1_W4_LONGTEST',
        'output_dir': str(run_dir),
        'build_dir': str(build_dir),
        'repo_root': str(repo_root),
        'target_sec': args.target_sec,
        'window_sec': args.window_sec,
        'fault_mode': args.fault_mode,
        'fault_at_sec': fault_at_sec,
        'image_bytes': args.image_bytes,
        'block_bytes': args.block_bytes,
        'header_update_interval_bytes': args.header_update_interval_bytes,
        'flush_interval_ops': args.flush_interval_ops,
        'path_slot_count': args.path_slot_count,
        'update_bytes': args.update_bytes,
        'update_count': args.update_count,
        'reopen_wait_ms': args.reopen_wait_ms,
        'shm_name': shm_name,
        'path_slot_count': args.path_slot_count,
    }
    write_json(run_dir / 'manifest.json', manifest)

    remove_shm_stub(shm_name)
    worker_proc: Optional[subprocess.Popen[str]] = None
    sampler: Optional[LT1Sampler] = None
    quiesce_summary: Optional[Dict[str, Any]] = None
    suite_start_epoch = window_writer.run_start_epoch
    suite_start_mono = time.monotonic()
    target_stop_mono = suite_start_mono + args.target_sec
    worker_restart_count = 0
    total_cases = 0
    success_cases = 0
    unexpected_failures = 0
    all_success_reopen_ok = True
    all_success_keyword_ok = True
    all_success_data_ok = True
    fault_injected = False
    fault_propagated = False
    fault_failure_case: Optional[int] = None
    fault_injected_epoch: Optional[float] = None
    recovery_seconds_to_next_success: Optional[float] = None
    unexpected_worker_death = 0
    stop_all = False

    def start_or_restart_worker(reason: str, *, force: bool = True) -> None:
        nonlocal worker_proc, worker_restart_count
        with worker_control_lock:
            if not force and worker_proc is not None and process_alive(worker_proc.pid):
                return
            if worker_proc is not None:
                stop_process_group(worker_proc)
            log_offset = 0
            try:
                log_offset = worker_log.stat().st_size
            except OSError:
                log_offset = 0
            worker_proc = start_worker(repo_root, build_dir, worker_log, shm_name)
            worker_restart_count += 1
            with state_lock:
                runtime_state['worker_pid'] = worker_proc.pid
            append_jsonl(fault_events, {
                'event': 'worker_restart',
                'ts_utc': utc_iso(),
                'reason': reason,
                'worker_pid': worker_proc.pid,
            })
            if not wait_for_worker_ready(repo_root, build_dir, shm_name, worker_log=worker_log, log_offset=log_offset):
                raise RuntimeError('worker_not_ready_after_restart')

    def injector() -> None:
        nonlocal fault_injected, fault_injected_epoch
        if args.fault_mode == 'none':
            return
        monotonic_sleep(suite_start_mono + fault_at_sec)
        deadline = time.monotonic() + 300
        while time.monotonic() < deadline:
            with state_lock:
                active = bool(runtime_state.get('current_case_running'))
                case_id = runtime_state.get('current_case_id')
                worker_pid = runtime_state.get('worker_pid')
            if active and process_alive(worker_pid):
                time.sleep(args.fault_case_lead_sec)
                kill_worker_pid(worker_pid)
                fault_injected = True
                fault_injected_epoch = time.time()
                append_jsonl(fault_events, {
                    'event': 'fault_injected',
                    'ts_utc': utc_iso(fault_injected_epoch),
                    'elapsed_sec': max(0.0, fault_injected_epoch - suite_start_epoch),
                    'worker_pid': worker_pid,
                    'case_id': case_id,
                    'mode': args.fault_mode,
                })
                return
            time.sleep(0.2)
        append_jsonl(fault_events, {
            'event': 'fault_injected_missed',
            'ts_utc': utc_iso(),
            'mode': args.fault_mode,
        })

    def worker_monitor() -> None:
        while True:
            with state_lock:
                active = bool(runtime_state.get('current_case_running'))
                case_id = runtime_state.get('current_case_id')
                attempt = runtime_state.get('current_case_attempt')
                pid = runtime_state.get('worker_pid')
                stop_requested = bool(runtime_state.get('stop_requested'))
            if stop_requested:
                return
            if active and pid is not None and not process_alive(pid):
                append_jsonl(fault_events, {
                    'event': 'worker_missing_during_case',
                    'ts_utc': utc_iso(),
                    'case_id': case_id,
                    'attempt': attempt,
                    'worker_pid': pid,
                    'recover_stats': collect_recover_stats(repo_root, build_dir, shm_name),
                })
                try:
                    start_or_restart_worker('worker_missing_during_active_case', force=False)
                except Exception as exc:  # noqa: BLE001
                    append_jsonl(fault_events, {
                        'event': 'worker_restart_failed_during_case',
                        'ts_utc': utc_iso(),
                        'case_id': case_id,
                        'attempt': attempt,
                        'worker_pid': pid,
                        'detail': repr(exc),
                    })
            time.sleep(0.2)

    try:
        start_or_restart_worker('initial_start')
        sampler = LT1Sampler(
            repo_root=repo_root,
            build_dir=build_dir,
            run_dir=run_dir,
            shm_name=shm_name,
            worker_log=worker_log,
            runtime_state=runtime_state,
            state_lock=state_lock,
            window_writer=window_writer,
            sample_interval_sec=args.sample_interval_sec,
            fd_interval_sec=args.fd_interval_sec,
        )
        sampler.start()
        threading.Thread(target=injector, daemon=True).start()
        threading.Thread(target=worker_monitor, daemon=True).start()

        while time.monotonic() < target_stop_mono and not stop_all:
            total_cases += 1
            case_id = total_cases
            case_ok = False
            for attempt in range(1, args.case_max_retries + 1):
                if worker_proc is None or not process_alive(worker_proc.pid):
                    unexpected_worker_death += 1
                    start_or_restart_worker('worker_missing_before_case')
                case_start_epoch = time.time()
                case_start_utc = utc_iso(case_start_epoch)
                event_log = run_dir / f'.case_{case_id:05d}_attempt_{attempt}.events.jsonl'
                slot_index = (case_id - 1) % max(1, args.path_slot_count)
                if attempt == 1:
                    target_path = f'/tachyon/lt1_{run_id}_slot{slot_index:02d}.fits'
                else:
                    target_path = f'/tachyon/lt1_{run_id}_slot{slot_index:02d}_retry{attempt}.fits'
                env = runtime_env.copy()
                env['TACHYON_SHM_NAME'] = shm_name
                env['TACHYON_BUILD_DIR'] = str(build_dir)
                if attempt == 1 and case_id > max(1, args.path_slot_count):
                    cleanup_cmd = make_shim_wrapped_command(
                        repo_root,
                        build_dir,
                        ['/bin/rm', '-f', target_path],
                    )
                    _ = run_capture(cleanup_cmd, cwd=repo_root, env=env, timeout=15)
                cmd = make_shim_wrapped_command(
                    repo_root,
                    build_dir,
                    [
                    str(build_dir / 'tests' / 'demo_cfitsio'),
                    '--mode', 'update',
                    '--path', target_path,
                    '--image-bytes', str(args.image_bytes),
                    '--block-bytes', str(args.block_bytes),
                    '--header-update-interval-bytes', str(args.header_update_interval_bytes),
                    '--flush-interval-ops', str(args.flush_interval_ops),
                    '--update-bytes', str(args.update_bytes),
                    '--update-count', str(args.update_count),
                    '--seed', str(args.seed + case_id),
                    '--reopen-wait-ms', str(args.reopen_wait_ms),
                    '--event-log', str(event_log),
                    '--overwrite',
                    ],
                )
                with state_lock:
                    runtime_state['current_case_running'] = True
                    runtime_state['current_case_id'] = case_id
                    runtime_state['current_case_attempt'] = attempt
                timed_out = False
                try:
                    proc = run_capture(cmd, cwd=repo_root, env=env, timeout=args.case_timeout_sec)
                except subprocess.TimeoutExpired as exc:
                    timed_out = True
                    proc = subprocess.CompletedProcess(
                        args=cmd,
                        returncode=124,
                        stdout=normalize_subprocess_text(exc.stdout),
                        stderr=(normalize_subprocess_text(exc.stderr) + '\nCASE_TIMEOUT'),
                    )
                with state_lock:
                    runtime_state['current_case_running'] = False
                    runtime_state['current_case_id'] = None
                    runtime_state['current_case_attempt'] = None
                case_end_epoch = time.time()
                parsed = parse_result_line(proc.stdout)
                event_metrics = parse_case_event_log(event_log, case_start_epoch=case_start_epoch, window_writer=window_writer)
                row: Dict[str, Any] = {
                    'case_id': case_id,
                    'attempt': attempt,
                    'case_start_utc': case_start_utc,
                    'case_end_utc': utc_iso(case_end_epoch),
                    'worker_pid_start': worker_proc.pid if worker_proc is not None else None,
                    'worker_restart_count': worker_restart_count,
                    'status': 'failed',
                    'error': '',
                    'rc': proc.returncode,
                    **event_metrics,
                }
                if parsed is not None:
                    for key in (
                        'elapsed_seconds', 'prepare_seconds', 'write_stage_seconds', 'verify_read_seconds', 'flush_seconds', 'close_seconds',
                        'application_write_throughput_mib_per_s', 'write_stage_throughput_mib_per_s',
                    ):
                        row[key] = parse_optional_float(parsed.get(key))
                    for key in (
                        'logical_write_bytes', 'data_write_ops', 'header_update_count', 'hdu_switch_count', 'flush_count', 'reopen_ok', 'keyword_ok', 'data_ok',
                    ):
                        row[key] = parse_optional_int(parsed.get(key))
                else:
                    row['error'] = 'missing_result_line'
                valid_success = (
                    proc.returncode == 0 and parsed is not None and
                    row.get('reopen_ok') == 1 and row.get('keyword_ok') == 1 and row.get('data_ok') == 1
                )
                if valid_success:
                    row['status'] = 'ok'
                    append_case_row(run_dir / 'cases.csv', row)
                    window_writer.add_case_result(case_end_epoch, ok=True)
                    try:
                        event_log.unlink()
                    except OSError:
                        pass
                    success_cases += 1
                    all_success_reopen_ok = all_success_reopen_ok and row.get('reopen_ok') == 1
                    all_success_keyword_ok = all_success_keyword_ok and row.get('keyword_ok') == 1
                    all_success_data_ok = all_success_data_ok and row.get('data_ok') == 1
                    if fault_injected and fault_propagated and recovery_seconds_to_next_success is None and fault_injected_epoch is not None:
                        recovery_seconds_to_next_success = max(0.0, case_end_epoch - fault_injected_epoch)
                    case_ok = True
                    break
                error_excerpt = (proc.stderr.strip() or proc.stdout.strip() or row.get('error') or f'rc={proc.returncode}')
                if timed_out:
                    error_excerpt = f'case_timeout_sec={args.case_timeout_sec}; {error_excerpt}'
                row['error'] = error_excerpt[-500:]
                failure_base = failures_dir / f'case_{case_id:05d}_attempt_{attempt}'
                failure_base.with_suffix('.stdout.log').write_text(proc.stdout or '', encoding='utf-8')
                failure_base.with_suffix('.stderr.log').write_text(proc.stderr or '', encoding='utf-8')
                write_json(
                    failure_base.with_suffix('.recover_stats.json'),
                    {
                        'case_id': case_id,
                        'attempt': attempt,
                        'worker_pid_start': row.get('worker_pid_start'),
                        'worker_alive_after_case': int(process_alive(runtime_state.get('worker_pid'))),
                        'timed_out': int(timed_out),
                        'recover_stats': collect_recover_stats(repo_root, build_dir, shm_name),
                    },
                )
                if event_log.exists():
                    shutil.copy2(event_log, failure_base.with_suffix('.events.jsonl'))
                if fault_injected and not fault_propagated and fault_failure_case is None:
                    fault_propagated = True
                    fault_failure_case = case_id
                append_case_row(run_dir / 'cases.csv', row)
                window_writer.add_case_result(case_end_epoch, ok=False)
                if attempt >= args.case_max_retries:
                    unexpected_failures += 1
                    stop_all = True
                    break
                start_or_restart_worker(f'case_retry_{case_id}_{attempt}')
            if not case_ok and stop_all:
                break

        if sampler is not None:
            quiesce_summary = observe_quiesce(
                repo_root=repo_root,
                build_dir=build_dir,
                run_dir=run_dir,
                shm_name=shm_name,
                fault_events_path=fault_events,
                timeout_sec=args.quiesce_timeout_sec,
            )

    except subprocess.TimeoutExpired as exc:
        unexpected_failures += 1
        append_jsonl(fault_events, {'event': 'fatal_timeout', 'ts_utc': utc_iso(), 'detail': str(exc)})
    except Exception as exc:  # noqa: BLE001
        unexpected_failures += 1
        append_jsonl(fault_events, {'event': 'fatal_exception', 'ts_utc': utc_iso(), 'detail': repr(exc)})
    finally:
        with state_lock:
            runtime_state['stop_requested'] = True
        if sampler is not None:
            sampler.stop()
            sampler.join(timeout=max(5, args.sample_interval_sec + 2))
        if worker_proc is not None:
            stop_process_group(worker_proc)
        remove_shm_stub(shm_name)

    end_epoch = time.time()
    window_writer.close(end_epoch)
    window_summary = summarize_window_csv(run_dir / 'window_summary.csv')
    system_rows = load_csv_rows(run_dir / 'system_timeseries.csv')
    queue_peaks = [parse_optional_int(row.get('recent_queue_depth_peak')) for row in system_rows]
    queue_peaks = [value for value in queue_peaks if value is not None]
    dirty_ages = [parse_optional_float(row.get('dirty_age_proxy_sec')) for row in system_rows]
    dirty_ages = [value for value in dirty_ages if value is not None]
    dirty_orphan_values = [parse_optional_int(row.get('dirty_orphan_files')) for row in system_rows]
    dirty_orphan_values = [value for value in dirty_orphan_values if value is not None]
    free_pages = [parse_optional_int(row.get('free_pages')) for row in system_rows]
    free_pages = [value for value in free_pages if value is not None]
    pinned_pages = [parse_optional_int(row.get('pinned_pages')) for row in system_rows]
    pinned_pages = [value for value in pinned_pages if value is not None]
    rss_values = [parse_optional_int(row.get('worker_rss_kib')) for row in system_rows]
    rss_values = [value for value in rss_values if value is not None]
    fd_values = [parse_optional_int(row.get('worker_fd_count')) for row in system_rows]
    fd_values = [value for value in fd_values if value is not None]

    decision = 'SUCCESS'
    if args.fault_mode != 'none' and not fault_injected:
        decision = 'FAILED_FAULT_NOT_INJECTED'
    elif args.fault_mode != 'none' and not fault_propagated:
        decision = 'FAILED_SILENT_SUCCESS_AFTER_FAULT'
    elif quiesce_summary is not None and quiesce_summary.get('status') != 'converged':
        decision = 'FAILED_QUIESCE_TIMEOUT'
    elif unexpected_failures > 0:
        decision = 'FAILED_UNEXPECTED_FAILURES'
    elif success_cases == 0:
        decision = 'FAILED_NO_SUCCESS_CASES'
    elif not (all_success_reopen_ok and all_success_keyword_ok and all_success_data_ok):
        decision = 'FAILED_CORRECTNESS'

    payload = {
        'run_id': run_id,
        'output_dir': str(run_dir),
        'build_dir': str(build_dir),
        'target_sec': args.target_sec,
        'window_sec': args.window_sec,
        'image_bytes': args.image_bytes,
        'update_bytes': args.update_bytes,
        'update_count': args.update_count,
        'flush_interval_ops': args.flush_interval_ops,
        'path_slot_count': args.path_slot_count,
        'fault_mode': args.fault_mode,
        'fault_at_sec': fault_at_sec,
        'total_cases': total_cases,
        'success_cases': success_cases,
        'unexpected_failures': unexpected_failures,
        'all_success_reopen_ok': int(all_success_reopen_ok),
        'all_success_keyword_ok': int(all_success_keyword_ok),
        'all_success_data_ok': int(all_success_data_ok),
        'fault_injected': int(fault_injected),
        'fault_propagated': int(fault_propagated),
        'fault_failure_case': fault_failure_case,
        'recovery_seconds_to_next_success': None if recovery_seconds_to_next_success is None else round(recovery_seconds_to_next_success, 3),
        'worker_restart_count': worker_restart_count,
        'unexpected_worker_death_count': unexpected_worker_death,
        'write_p99_us_max': window_summary.get('write_p99_us_max'),
        'flush_p99_us_max': window_summary.get('flush_p99_us_max'),
        'close_p99_us_max': window_summary.get('close_p99_us_max'),
        'write_p99_drift_ratio': window_summary.get('write_p99_drift_ratio'),
        'max_queue_depth_peak': max(queue_peaks) if queue_peaks else None,
        'max_dirty_age_proxy_sec': max(dirty_ages) if dirty_ages else None,
        'max_dirty_orphan_files': max(dirty_orphan_values) if dirty_orphan_values else None,
        'min_free_pages': min(free_pages) if free_pages else None,
        'max_pinned_pages': max(pinned_pages) if pinned_pages else None,
        'max_worker_rss_kib': max(rss_values) if rss_values else None,
        'max_worker_fd_count': max(fd_values) if fd_values else None,
        'quiesce_status': None if quiesce_summary is None else quiesce_summary.get('status'),
        'quiesce_elapsed_sec': None if quiesce_summary is None else quiesce_summary.get('elapsed_sec'),
        'quiesce_last_dirty_class': None if quiesce_summary is None else quiesce_summary.get('last_dirty_class'),
        'quiesce_last_blocker': None if quiesce_summary is None else quiesce_summary.get('last_quiesce_blocker'),
        'quiesce_max_dirty_pages': None if quiesce_summary is None else quiesce_summary.get('max_dirty_pages'),
        'quiesce_max_dirty_orphan_files': None if quiesce_summary is None else quiesce_summary.get('max_dirty_orphan_files'),
        'final_status': decision,
        'decision': 'PASS' if decision == 'SUCCESS' else 'FAIL',
        'elapsed_wall_seconds': round(max(0.0, end_epoch - suite_start_epoch), 3),
    }
    write_json(run_dir / 'summary.json', payload)
    write_env_file(run_dir / 'status.env', {
        'LT1_RUN_ID': run_id,
        'LT1_STATUS': payload['final_status'],
        'LT1_DECISION': payload['decision'],
        'LT1_OUTPUT_DIR': run_dir,
        'LT1_TOTAL_CASES': total_cases,
        'LT1_SUCCESS_CASES': success_cases,
        'LT1_UNEXPECTED_FAILURES': unexpected_failures,
        'LT1_FAULT_INJECTED': int(fault_injected),
        'LT1_FAULT_PROPAGATED': int(fault_propagated),
        'LT1_RECOVERY_SECONDS_TO_NEXT_SUCCESS': payload['recovery_seconds_to_next_success'],
        'LT1_MAX_QUEUE_DEPTH_PEAK': payload['max_queue_depth_peak'],
        'LT1_MAX_DIRTY_AGE_PROXY_SEC': payload['max_dirty_age_proxy_sec'],
        'LT1_MAX_DIRTY_ORPHAN_FILES': payload['max_dirty_orphan_files'],
        'LT1_QUIESCE_STATUS': payload['quiesce_status'],
        'LT1_QUIESCE_LAST_BLOCKER': payload['quiesce_last_blocker'],
        'LT1_MAX_WORKER_RSS_KIB': payload['max_worker_rss_kib'],
        'LT1_MAX_WORKER_FD_COUNT': payload['max_worker_fd_count'],
    })
    write_env_file(run_dir / 'decision.out', {
        'recommendation': payload['decision'],
        'status': payload['final_status'],
        'cases_csv': run_dir / 'cases.csv',
        'window_summary_csv': run_dir / 'window_summary.csv',
        'system_timeseries_csv': run_dir / 'system_timeseries.csv',
        'quiesce_summary_json': run_dir / 'quiesce_summary.json',
    })
    render_report(run_dir / 'report.md', payload)
    print(json_dumps(payload))
    return 0 if decision == 'SUCCESS' else 1


if __name__ == '__main__':
    raise SystemExit(main())
