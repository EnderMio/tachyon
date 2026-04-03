#!/usr/bin/env python3
from __future__ import annotations

import argparse
import ast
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

from longtest_common import (
    default_run_id,
    detect_seaweed_volume_dir,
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
    run_longtest_s3_capacity_guard,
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
SHIM_WAIT_CONFIG_REPORT_NAME = 'shim_wait_config.env'
GIT_COMMIT_REPORT_NAME = 'git_commit.txt'
GIT_STATUS_SHORT_REPORT_NAME = 'git_status_short.txt'
SEAWEED_CLEANUP_PRE_REPORT_NAME = 'seaweed_s3_cleanup_pre.json'
SEAWEED_CLEANUP_POST_REPORT_NAME = 'seaweed_s3_cleanup_post.json'
SEAWEED_RUNTIME_CAPACITY_REPORT_NAME = 'seaweed_runtime_capacity_guard.json'
SHM_JANITOR_PREFIXES = (
    'tachyon_h6b2_single_',
    'tachyon_shm_pool_',
    'h6b2_probe_',
    'h6b2_single_probe_',
    'tachyon_read_miss_probe_',
)
SEAWEED_GUARD_NON_BLOCKING_STATUSES = {'ok', 'disabled'}
SHM_JANITOR_OWNER_AWARE = True
DEFAULT_LT2_SEAWEED_RUNTIME_MIN_FREE_BYTES_FLOOR = 48 * 1024 ** 3
DEFAULT_LT2_SEAWEED_RUNTIME_POLL_INTERVAL_SEC = 1.0
DEFAULT_LT2_SEAWEED_RUNTIME_CONSECUTIVE_BREACH_SAMPLES = 2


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


class LT2SeaweedCapacityWatcher(threading.Thread):
    def __init__(
        self,
        *,
        matrix_root: pathlib.Path,
        volume_dir: Optional[pathlib.Path],
        free_bytes_threshold: int,
        poll_interval_sec: float,
        consecutive_breach_samples: int,
        proc: Any,
        stderr_fp: Any,
        sample_free_bytes: Any = stat_path_free_bytes,
        terminate_fn: Optional[Any] = None,
    ) -> None:
        super().__init__(daemon=True)
        self.matrix_root = matrix_root
        self.volume_dir = volume_dir
        self.free_bytes_threshold = max(1, int(free_bytes_threshold))
        self.poll_interval_sec = max(0.1, float(poll_interval_sec))
        self.consecutive_breach_samples = max(1, int(consecutive_breach_samples))
        self.proc = proc
        self.stderr_fp = stderr_fp
        self.sample_free_bytes = sample_free_bytes
        self.terminate_fn = terminate_process_group if terminate_fn is None else terminate_fn
        self.stop_event = threading.Event()
        self.output_path = matrix_root / SEAWEED_RUNTIME_CAPACITY_REPORT_NAME
        self._lock = threading.Lock()
        self._terminate_requested = False
        self._report: Dict[str, Any] = {
            'status': 'armed' if volume_dir is not None else 'volume_dir_missing',
            'armed': 1 if volume_dir is not None else 0,
            'tripped': 0,
            'volume_dir': '' if volume_dir is None else str(volume_dir),
            'threshold_free_bytes': self.free_bytes_threshold,
            'poll_interval_sec': self.poll_interval_sec,
            'consecutive_breach_samples': self.consecutive_breach_samples,
            'sample_count': 0,
            'breach_streak': 0,
            'last_free_bytes': None,
            'last_sample_epoch': None,
            'last_sample_utc': '',
            'reason': '',
            'report_path': str(self.output_path),
        }
        self._write_report()

    def stop(self) -> None:
        self.stop_event.set()

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            return dict(self._report)

    def _update_report(self, **fields: Any) -> Dict[str, Any]:
        with self._lock:
            self._report.update(fields)
            snapshot = dict(self._report)
        self._write_report(snapshot)
        return snapshot

    def _write_report(self, report: Optional[Dict[str, Any]] = None) -> None:
        write_json(self.output_path, self.snapshot() if report is None else report)

    def sample_once(self) -> Dict[str, Any]:
        sample_epoch = time.time()
        free_bytes = self.sample_free_bytes(self.volume_dir)
        breach_streak = 0
        tripped = 0
        status = 'armed' if self.volume_dir is not None else 'volume_dir_missing'
        reason = ''
        previous = self.snapshot()
        if self.volume_dir is not None:
            breach_streak = int(previous.get('breach_streak') or 0)
            if free_bytes is not None and free_bytes < self.free_bytes_threshold:
                breach_streak += 1
            else:
                breach_streak = 0
            if breach_streak >= self.consecutive_breach_samples:
                tripped = 1
                status = 'tripped'
                reason = (
                    'seaweed_runtime_capacity_breach:'
                    f' free_bytes={free_bytes} threshold={self.free_bytes_threshold}'
                    f' consecutive_samples={breach_streak}'
                )
        report = self._update_report(
            status=status,
            tripped=tripped,
            sample_count=int(previous.get('sample_count') or 0) + 1,
            breach_streak=breach_streak,
            last_free_bytes=free_bytes,
            last_sample_epoch=round(sample_epoch, 3),
            last_sample_utc=utc_iso(sample_epoch),
            reason=reason,
        )
        if tripped and not self._terminate_requested:
            self._terminate_requested = True
            self.stderr_fp.write(reason + '\n')
            self.stderr_fp.flush()
            self.terminate_fn(self.proc, stderr_fp=self.stderr_fp, reason=reason)
        return report

    def run(self) -> None:
        if self.volume_dir is None:
            return
        while not self.stop_event.is_set():
            if self.proc is not None and self.proc.poll() is not None:
                break
            report = self.sample_once()
            if int(report.get('tripped') or 0) != 0:
                break
            if self.stop_event.wait(self.poll_interval_sec):
                break
        report = self.snapshot()
        if report.get('status') == 'armed':
            self._update_report(status='stopped')


def resolve_lt2_runtime_capacity_guard_config(
    env: Dict[str, str],
    *,
    matrix_root: pathlib.Path,
    volume_dir: Optional[pathlib.Path],
    default_threshold_bytes: int,
) -> Dict[str, Any]:
    threshold = parse_optional_int(
        env.get('LT2_SEAWEED_RUNTIME_MIN_FREE_BYTES')
        or env.get('LONGTEST_SEAWEED_RUNTIME_MIN_FREE_BYTES')
        or env.get('TACHYON_SEAWEED_RUNTIME_MIN_FREE_BYTES')
    )
    poll_interval_sec = parse_optional_float(
        env.get('LT2_SEAWEED_RUNTIME_POLL_INTERVAL_SEC')
        or env.get('LONGTEST_SEAWEED_RUNTIME_POLL_INTERVAL_SEC')
        or env.get('TACHYON_SEAWEED_RUNTIME_POLL_INTERVAL_SEC')
    )
    consecutive_breach_samples = parse_optional_int(
        env.get('LT2_SEAWEED_RUNTIME_CONSECUTIVE_BREACH_SAMPLES')
        or env.get('LONGTEST_SEAWEED_RUNTIME_CONSECUTIVE_BREACH_SAMPLES')
        or env.get('TACHYON_SEAWEED_RUNTIME_CONSECUTIVE_BREACH_SAMPLES')
    )
    hardened_default_threshold = max(default_threshold_bytes * 2, DEFAULT_LT2_SEAWEED_RUNTIME_MIN_FREE_BYTES_FLOOR)
    effective_threshold = max(
        1,
        int(threshold if threshold is not None and threshold > 0 else hardened_default_threshold),
    )
    effective_poll_interval_sec = max(
        0.1,
        float(poll_interval_sec if poll_interval_sec is not None and poll_interval_sec > 0 else DEFAULT_LT2_SEAWEED_RUNTIME_POLL_INTERVAL_SEC),
    )
    effective_consecutive_samples = max(
        1,
        int(
            consecutive_breach_samples
            if consecutive_breach_samples is not None and consecutive_breach_samples > 0
            else DEFAULT_LT2_SEAWEED_RUNTIME_CONSECUTIVE_BREACH_SAMPLES
        ),
    )
    status = 'armed' if volume_dir is not None else 'volume_dir_missing'
    reason = ''
    if volume_dir is None:
        reason = 'seaweed_runtime_guard_unavailable: volume_dir_missing (Seaweed volume dir could not be detected)'
    return {
        'status': status,
        'armed': 1 if volume_dir is not None else 0,
        'tripped': 0,
        'report_path': str(matrix_root / SEAWEED_RUNTIME_CAPACITY_REPORT_NAME),
        'volume_dir': '' if volume_dir is None else str(volume_dir),
        'threshold_free_bytes': effective_threshold,
        'poll_interval_sec': effective_poll_interval_sec,
        'consecutive_breach_samples': effective_consecutive_samples,
        'breach_streak': 0,
        'last_free_bytes': None,
        'last_sample_epoch': None,
        'last_sample_utc': '',
        'reason': reason,
    }


def normalize_subprocess_stream_text(value: Any) -> str:
    if value is None:
        return ''
    if isinstance(value, bytes):
        return value.decode('utf-8', errors='replace')
    return str(value)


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
    parser.add_argument('--bp-wait-timeout-ms', type=int, default=30000, help='Backpressure wait timeout used for the long steady-state matrix.')
    return parser.parse_args()


def repo_root_from_script() -> pathlib.Path:
    return pathlib.Path(__file__).resolve().parents[2]


def make_run_dir(repo_root: pathlib.Path, args: argparse.Namespace, run_id: str) -> pathlib.Path:
    if args.output_dir:
        return resolve_path(repo_root, args.output_dir)
    root = pathlib.Path(args.output_root).expanduser()
    return (root / run_id).resolve()


def trim_unquoted_inline_comment(value: str) -> str:
    hash_index = value.find('#')
    if hash_index <= 0:
        return value.strip()
    prefix = value[:hash_index]
    if not prefix or not prefix[-1].isspace():
        return value.strip()
    return prefix.strip()


def eval_shell_arithmetic_literal(value: str) -> Optional[str]:
    text = value.strip()
    if not (text.startswith('$((') and text.endswith('))')):
        return None
    expr_text = text[3:-2].strip()
    if not expr_text:
        return None

    allowed_bin_ops = {
        ast.Add: lambda a, b: a + b,
        ast.Sub: lambda a, b: a - b,
        ast.Mult: lambda a, b: a * b,
        ast.Div: lambda a, b: a // b,
        ast.FloorDiv: lambda a, b: a // b,
        ast.Mod: lambda a, b: a % b,
        ast.LShift: lambda a, b: a << b,
        ast.RShift: lambda a, b: a >> b,
        ast.BitOr: lambda a, b: a | b,
        ast.BitAnd: lambda a, b: a & b,
        ast.BitXor: lambda a, b: a ^ b,
    }
    allowed_unary_ops = {
        ast.UAdd: lambda a: +a,
        ast.USub: lambda a: -a,
    }

    def eval_node(node: ast.AST) -> int:
        if isinstance(node, ast.Expression):
            return eval_node(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, int):
            return int(node.value)
        if isinstance(node, ast.UnaryOp):
            op_fn = allowed_unary_ops.get(type(node.op))
            if op_fn is None:
                raise ValueError('unsupported_unary_operator')
            return op_fn(eval_node(node.operand))
        if isinstance(node, ast.BinOp):
            op_fn = allowed_bin_ops.get(type(node.op))
            if op_fn is None:
                raise ValueError('unsupported_binary_operator')
            return op_fn(eval_node(node.left), eval_node(node.right))
        raise ValueError('unsupported_expression')

    try:
        parsed = ast.parse(expr_text, mode='eval')
        resolved = eval_node(parsed)
    except Exception:
        return None
    return str(int(resolved))


def build_runtime_env(repo_root: pathlib.Path) -> Dict[str, str]:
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
        value = trim_unquoted_inline_comment(value)
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
            value = value[1:-1]
        else:
            arithmetic_value = eval_shell_arithmetic_literal(value)
            if arithmetic_value is not None:
                value = arithmetic_value
        if key and (key not in env or not str(env.get(key, '')).strip()):
            env[key] = value
    return env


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


def derive_shm_janitor_age_sec(profile_target_sec: int, mixed_read_pcts: str, profile_scope: str) -> int:
    estimated_total_sec = max(1, profile_target_sec) * estimate_profile_count(mixed_read_pcts, profile_scope)
    return max(12 * 60 * 60, estimated_total_sec + 60 * 60)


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


def profile_has_decision(row: Dict[str, Any]) -> bool:
    return str(row.get('decision_present') or '').strip() == '1'


def profile_evidence_complete(row: Dict[str, Any]) -> bool:
    evidence_status = str(row.get('decision_evidence_status') or '').strip().upper()
    return bool(evidence_status) and evidence_status == 'COMPLETE'


def recommendation_ready(row: Dict[str, Any]) -> bool:
    if not profile_has_decision(row) or not profile_evidence_complete(row):
        return False
    recommendation = str(row.get('recommendation') or '').strip().upper()
    return recommendation in {'COMPLETED', 'READY', 'PASS'}


def correctness_clean(row: Dict[str, Any]) -> bool:
    if not profile_has_decision(row) or not profile_evidence_complete(row):
        return False
    summary = (row.get('bench_correctness_summary') or '').lower()
    if summary in {'missing_decision', 'missing_status_and_decision', 'insufficient_evidence'}:
        return False
    if 'mismatch' not in summary:
        return True
    for token in summary.replace(';', ' ').replace(',', ' ').split():
        if 'mismatch' in token and '=' in token:
            if not token.endswith('=0'):
                return False
    return True


def manifest_truth_clean(row: Dict[str, Any]) -> bool:
    status, _ = classify_manifest_truth_row(row)
    return status == 'ok'


def classify_manifest_truth_row(row: Dict[str, Any]) -> tuple[str, str]:
    profile = str(row.get('profile') or 'unknown_profile')
    evidence_status = str(row.get('decision_evidence_status') or '').strip().upper() or 'MISSING'
    summary = str(row.get('mechanism_consistency_summary') or '').strip() or 'missing'
    summary_lower = summary.lower()
    sample_count = parse_optional_int(row.get('mechanism_sample_count'))
    sample_text = 'NA' if sample_count is None else str(sample_count)
    if not profile_has_decision(row):
        return 'incomplete_evidence', (
            f'{profile}:incomplete_evidence(decision_present=0,decision_evidence_status={evidence_status},'
            f'samples={sample_text},summary={summary})'
        )
    if evidence_status != 'COMPLETE' or sample_count is None or sample_count <= 0:
        return 'incomplete_evidence', (
            f'{profile}:incomplete_evidence(decision_evidence_status={evidence_status},'
            f'samples={sample_text},summary={summary})'
        )
    if summary_lower in {'missing', 'na', 'n/a', 'unknown', 'missing_decision', 'missing_status_and_decision', 'insufficient_evidence'}:
        return 'incomplete_evidence', (
            f'{profile}:incomplete_evidence(decision_evidence_status={evidence_status},'
            f'samples={sample_text},summary={summary})'
        )
    if summary_lower == 'ok':
        return 'ok', 'ok'
    return 'regressed', f'{profile}:{summary}'


def summarize_manifest_truth(profile_rows: Sequence[Dict[str, Any]]) -> tuple[str, str]:
    if not profile_rows:
        return 'unknown', 'no_profiles'
    regressions: List[str] = []
    incomplete: List[str] = []
    for row in profile_rows:
        status, summary = classify_manifest_truth_row(row)
        if status == 'regressed':
            regressions.append(summary)
        elif status == 'incomplete_evidence':
            incomplete.append(summary)
    if regressions:
        return 'regressed', ';'.join(regressions)
    if incomplete:
        return 'incomplete_evidence', ';'.join(incomplete)
    return 'ok', 'ok'


def profile_ready(row: Dict[str, Any]) -> bool:
    rc = row.get('run_rc')
    return rc is not None and int(rc) == 0 and recommendation_ready(row) and correctness_clean(row) and manifest_truth_clean(row)


def parse_timeout_ms(raw: Any) -> Optional[int]:
    parsed = parse_optional_int(raw)
    if parsed is None or parsed < 0:
        return None
    return parsed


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


def resolve_shim_wait_config(env: Dict[str, str]) -> Dict[str, Any]:
    sync_wait_timeout_ms, sync_wait_timeout_source = resolve_effective_timeout_ms(
        env,
        'TACHYON_SHIM_SYNC_WAIT_TIMEOUT_MS',
        default_timeout_ms=DEFAULT_SHIM_SYNC_WAIT_TIMEOUT_MS,
        default_source='lt2_default',
        export_default=True,
    )
    read_miss_timeout_ms, read_miss_timeout_source = resolve_effective_timeout_ms(
        env,
        'TACHYON_SHIM_READ_MISS_TIMEOUT_MS',
        default_timeout_ms=DEFAULT_SHIM_READ_MISS_TIMEOUT_MS,
        default_source='shim_default',
        export_default=False,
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


def make_seaweed_cleanup_result(matrix_root: pathlib.Path, phase: str, *, status: str) -> Dict[str, Any]:
    report_name = SEAWEED_CLEANUP_PRE_REPORT_NAME if phase == 'pre' else SEAWEED_CLEANUP_POST_REPORT_NAME
    return {
        'phase': phase,
        'status': status,
        'blocked_reason': '',
        'cleanup_verified': 0,
        'report_path': str(matrix_root / report_name),
        'guard': {},
    }


def run_seaweed_cleanup(
    *,
    repo_root: pathlib.Path,
    matrix_root: pathlib.Path,
    env: Dict[str, str],
    phase: str,
    object_prefixes: List[str],
    required_free_bytes: int,
    current_run_tokens: List[str],
) -> Dict[str, Any]:
    result = make_seaweed_cleanup_result(matrix_root, phase, status='pending')
    report_name = pathlib.Path(result['report_path']).name
    guard = run_longtest_s3_capacity_guard(
        repo_root=repo_root,
        output_dir=matrix_root,
        env=env,
        current_run_tokens=current_run_tokens,
        object_prefixes=object_prefixes,
        required_free_bytes=required_free_bytes,
        report_name=report_name,
    )
    result.update({
        'status': str(guard.get('guard_status') or '').strip().lower() or 'error',
        'blocked_reason': str(guard.get('blocked_reason') or ''),
        'cleanup_verified': 1 if int(guard.get('cleanup_verified') or 0) != 0 else 0,
        'guard': guard,
    })
    return result


def safe_run_seaweed_cleanup(
    *,
    repo_root: pathlib.Path,
    matrix_root: pathlib.Path,
    env: Dict[str, str],
    phase: str,
    object_prefixes: List[str],
    required_free_bytes: int,
    current_run_tokens: List[str],
) -> Dict[str, Any]:
    try:
        return run_seaweed_cleanup(
            repo_root=repo_root,
            matrix_root=matrix_root,
            env=env,
            phase=phase,
            object_prefixes=object_prefixes,
            required_free_bytes=required_free_bytes,
            current_run_tokens=current_run_tokens,
        )
    except Exception as exc:
        result = make_seaweed_cleanup_result(matrix_root, phase, status='exception')
        traceback_path = pathlib.Path(result['report_path']).with_suffix('.traceback.log')
        traceback_path.write_text(traceback.format_exc(), encoding='utf-8')
        result.update({
            'blocked_reason': f'seaweed_cleanup_exception:{type(exc).__name__}:{exc}',
        })
        return result


def make_seaweed_guard_payload(pre_cleanup: Dict[str, Any]) -> Dict[str, Any]:
    return {
        'seaweed_guard_status': pre_cleanup.get('status'),
        'seaweed_guard_blocked_reason': pre_cleanup.get('blocked_reason', ''),
        'seaweed_guard_report': pre_cleanup.get('report_path', ''),
    }


def seaweed_guard_blocks_run(pre_cleanup: Dict[str, Any]) -> bool:
    status = str(pre_cleanup.get('status') or '').strip().lower()
    return status not in SEAWEED_GUARD_NON_BLOCKING_STATUSES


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


def apply_shm_janitor_payload(
    payload: Dict[str, Any],
    *,
    age_sec: int,
    prefixes: Sequence[str],
    pre_result: Dict[str, Any],
    post_result: Dict[str, Any],
) -> None:
    payload.update({
        'shm_janitor_age_sec': age_sec,
        'shm_janitor_prefixes': list(prefixes),
        'shm_janitor_pre_status': pre_result.get('status'),
        'shm_janitor_pre_report': pre_result.get('report_path'),
        'shm_janitor_pre_stdout_log': pre_result.get('stdout_log'),
        'shm_janitor_pre_stderr_log': pre_result.get('stderr_log'),
        'shm_janitor_pre_returncode': pre_result.get('returncode'),
        'shm_janitor_pre_blocked_reason': pre_result.get('blocked_reason', ''),
        'shm_janitor_post_status': post_result.get('status'),
        'shm_janitor_post_report': post_result.get('report_path'),
        'shm_janitor_post_stdout_log': post_result.get('stdout_log'),
        'shm_janitor_post_stderr_log': post_result.get('stderr_log'),
        'shm_janitor_post_returncode': post_result.get('returncode'),
        'shm_janitor_post_blocked_reason': post_result.get('blocked_reason', ''),
    })


def append_shm_janitor_env(mapping: Dict[str, Any], payload: Dict[str, Any], prefix: str) -> None:
    mapping.update({
        f'{prefix}_SHM_JANITOR_AGE_SEC': payload.get('shm_janitor_age_sec'),
        f'{prefix}_SHM_JANITOR_PREFIXES': ','.join(payload.get('shm_janitor_prefixes', [])),
        f'{prefix}_SHM_JANITOR_PRE_STATUS': payload.get('shm_janitor_pre_status'),
        f'{prefix}_SHM_JANITOR_PRE_REPORT': payload.get('shm_janitor_pre_report'),
        f'{prefix}_SHM_JANITOR_PRE_REASON': payload.get('shm_janitor_pre_blocked_reason'),
        f'{prefix}_SHM_JANITOR_POST_STATUS': payload.get('shm_janitor_post_status'),
        f'{prefix}_SHM_JANITOR_POST_REPORT': payload.get('shm_janitor_post_report'),
        f'{prefix}_SHM_JANITOR_POST_REASON': payload.get('shm_janitor_post_blocked_reason'),
    })


def make_base_payload(
    *,
    run_id: str,
    output_dir: pathlib.Path,
    profile_target_sec: int,
    mixed_read_pcts: str,
    profile_scope: str,
    bp_mode: str,
    bp_wait_timeout_ms: int,
) -> Dict[str, Any]:
    return {
        'run_id': run_id,
        'output_dir': str(output_dir),
        'profile_target_sec': profile_target_sec,
        'mixed_read_pcts': mixed_read_pcts,
        'profile_scope': profile_scope,
        'bp_mode': bp_mode,
        'bp_wait_timeout_ms': bp_wait_timeout_ms,
        'shim_sync_wait_timeout_ms': None,
        'shim_sync_wait_timeout_source': '',
        'shim_read_miss_timeout_ms': None,
        'shim_read_miss_timeout_source': '',
        'shim_wait_timeouts_match': 0,
        'shim_wait_timeout_warning': '',
        'shim_wait_config_report': '',
        'matrix_rc': None,
        'profile_count': 0,
        'successful_profiles': 0,
        'all_profile_rc_zero': 0,
        'all_profile_recommendations_ready': 0,
        'all_correctness_clean': 0,
        'all_manifest_truth_clean': 0,
        'manifest_truth_status': 'unknown',
        'manifest_truth_summary': 'not_evaluated',
        'max_read_miss_total': None,
        'max_range_get_requests': None,
        'max_queue_depth_peak': None,
        'min_free_pages': None,
        'max_dirty_pages': None,
        'max_pinned_pages': None,
        'max_oldest_dirty_age_proxy_sec': None,
        'max_worker_rss_kib': None,
        'max_worker_fd_count': None,
        'seaweed_runtime_guard_status': None,
        'seaweed_runtime_guard_armed': 0,
        'seaweed_runtime_guard_tripped': 0,
        'seaweed_runtime_guard_report': '',
        'seaweed_runtime_guard_volume_dir': '',
        'seaweed_runtime_guard_threshold_free_bytes': None,
        'seaweed_runtime_guard_poll_interval_sec': None,
        'seaweed_runtime_guard_consecutive_breach_samples': None,
        'seaweed_runtime_guard_breach_streak': 0,
        'seaweed_runtime_guard_last_free_bytes': None,
        'seaweed_runtime_guard_last_sample_epoch': None,
        'seaweed_runtime_guard_last_sample_utc': '',
        'seaweed_runtime_guard_reason': '',
        'effective_backend_budget_bytes': None,
        'effective_backend_budget_source': '',
        'gt_shm_target_bytes': None,
        'gt_shm_ratio_pct': None,
        'pool_size_bytes': None,
    }


def apply_git_snapshot_payload(payload: Dict[str, Any], git_snapshot: Dict[str, Any]) -> None:
    payload.update(git_snapshot)


def apply_seaweed_cleanup_payload(
    payload: Dict[str, Any],
    *,
    object_prefixes: List[str],
    required_free_bytes: int,
    pre_result: Dict[str, Any],
    post_result: Dict[str, Any],
) -> None:
    payload.update({
        'seaweed_object_prefixes': list(object_prefixes),
        'seaweed_required_free_bytes': required_free_bytes,
        'seaweed_pre_cleanup_status': pre_result.get('status'),
        'seaweed_pre_cleanup_report': pre_result.get('report_path'),
        'seaweed_pre_cleanup_blocked_reason': pre_result.get('blocked_reason', ''),
        'seaweed_pre_cleanup_cleanup_verified': pre_result.get('cleanup_verified'),
        'seaweed_post_cleanup_status': post_result.get('status'),
        'seaweed_post_cleanup_report': post_result.get('report_path'),
        'seaweed_post_cleanup_blocked_reason': post_result.get('blocked_reason', ''),
        'seaweed_post_cleanup_cleanup_verified': post_result.get('cleanup_verified'),
    })
    payload.update(make_seaweed_guard_payload(pre_result))


def apply_lt2_runtime_capacity_guard_payload(payload: Dict[str, Any], guard_report: Dict[str, Any]) -> None:
    payload.update({
        'seaweed_runtime_guard_status': guard_report.get('status'),
        'seaweed_runtime_guard_armed': guard_report.get('armed'),
        'seaweed_runtime_guard_tripped': guard_report.get('tripped'),
        'seaweed_runtime_guard_report': guard_report.get('report_path'),
        'seaweed_runtime_guard_volume_dir': guard_report.get('volume_dir'),
        'seaweed_runtime_guard_threshold_free_bytes': guard_report.get('threshold_free_bytes'),
        'seaweed_runtime_guard_poll_interval_sec': guard_report.get('poll_interval_sec'),
        'seaweed_runtime_guard_consecutive_breach_samples': guard_report.get('consecutive_breach_samples'),
        'seaweed_runtime_guard_breach_streak': guard_report.get('breach_streak'),
        'seaweed_runtime_guard_last_free_bytes': guard_report.get('last_free_bytes'),
        'seaweed_runtime_guard_last_sample_epoch': guard_report.get('last_sample_epoch'),
        'seaweed_runtime_guard_last_sample_utc': guard_report.get('last_sample_utc'),
        'seaweed_runtime_guard_reason': guard_report.get('reason', ''),
    })


def append_git_snapshot_env(mapping: Dict[str, Any], payload: Dict[str, Any], prefix: str) -> None:
    mapping.update({
        f'{prefix}_GIT_COMMIT': payload.get('git_commit'),
        f'{prefix}_GIT_COMMIT_SOURCE': payload.get('git_commit_source'),
        f'{prefix}_GIT_COMMIT_REPORT': payload.get('git_commit_report'),
        f'{prefix}_GIT_STATUS_SHORT_REPORT': payload.get('git_status_short_report'),
        f'{prefix}_GIT_STATUS_SHORT_NONEMPTY': payload.get('git_status_short_nonempty'),
    })


def append_seaweed_cleanup_env(mapping: Dict[str, Any], payload: Dict[str, Any], prefix: str) -> None:
    mapping.update({
        f'{prefix}_SEAWEED_OBJECT_PREFIXES': ','.join(payload.get('seaweed_object_prefixes', [])),
        f'{prefix}_SEAWEED_REQUIRED_FREE_BYTES': payload.get('seaweed_required_free_bytes'),
        f'{prefix}_SEAWEED_GUARD_STATUS': payload.get('seaweed_guard_status'),
        f'{prefix}_SEAWEED_GUARD_REASON': payload.get('seaweed_guard_blocked_reason', ''),
        f'{prefix}_SEAWEED_GUARD_REPORT': payload.get('seaweed_guard_report', ''),
        f'{prefix}_SEAWEED_PRE_CLEANUP_STATUS': payload.get('seaweed_pre_cleanup_status'),
        f'{prefix}_SEAWEED_PRE_CLEANUP_REPORT': payload.get('seaweed_pre_cleanup_report'),
        f'{prefix}_SEAWEED_PRE_CLEANUP_REASON': payload.get('seaweed_pre_cleanup_blocked_reason', ''),
        f'{prefix}_SEAWEED_PRE_CLEANUP_VERIFIED': payload.get('seaweed_pre_cleanup_cleanup_verified'),
        f'{prefix}_SEAWEED_POST_CLEANUP_STATUS': payload.get('seaweed_post_cleanup_status'),
        f'{prefix}_SEAWEED_POST_CLEANUP_REPORT': payload.get('seaweed_post_cleanup_report'),
        f'{prefix}_SEAWEED_POST_CLEANUP_REASON': payload.get('seaweed_post_cleanup_blocked_reason', ''),
        f'{prefix}_SEAWEED_POST_CLEANUP_VERIFIED': payload.get('seaweed_post_cleanup_cleanup_verified'),
    })


def append_lt2_runtime_capacity_guard_env(mapping: Dict[str, Any], payload: Dict[str, Any], prefix: str) -> None:
    mapping.update({
        f'{prefix}_SEAWEED_RUNTIME_GUARD_STATUS': payload.get('seaweed_runtime_guard_status'),
        f'{prefix}_SEAWEED_RUNTIME_GUARD_ARMED': payload.get('seaweed_runtime_guard_armed'),
        f'{prefix}_SEAWEED_RUNTIME_GUARD_TRIPPED': payload.get('seaweed_runtime_guard_tripped'),
        f'{prefix}_SEAWEED_RUNTIME_GUARD_REPORT': payload.get('seaweed_runtime_guard_report'),
        f'{prefix}_SEAWEED_RUNTIME_GUARD_VOLUME_DIR': payload.get('seaweed_runtime_guard_volume_dir'),
        f'{prefix}_SEAWEED_RUNTIME_GUARD_THRESHOLD_FREE_BYTES': payload.get('seaweed_runtime_guard_threshold_free_bytes'),
        f'{prefix}_SEAWEED_RUNTIME_GUARD_POLL_INTERVAL_SEC': payload.get('seaweed_runtime_guard_poll_interval_sec'),
        f'{prefix}_SEAWEED_RUNTIME_GUARD_CONSECUTIVE_BREACH_SAMPLES': payload.get('seaweed_runtime_guard_consecutive_breach_samples'),
        f'{prefix}_SEAWEED_RUNTIME_GUARD_BREACH_STREAK': payload.get('seaweed_runtime_guard_breach_streak'),
        f'{prefix}_SEAWEED_RUNTIME_GUARD_LAST_FREE_BYTES': payload.get('seaweed_runtime_guard_last_free_bytes'),
        f'{prefix}_SEAWEED_RUNTIME_GUARD_LAST_SAMPLE_EPOCH': payload.get('seaweed_runtime_guard_last_sample_epoch'),
        f'{prefix}_SEAWEED_RUNTIME_GUARD_LAST_SAMPLE_UTC': payload.get('seaweed_runtime_guard_last_sample_utc'),
        f'{prefix}_SEAWEED_RUNTIME_GUARD_REASON': payload.get('seaweed_runtime_guard_reason', ''),
    })


def write_lt2_outputs(
    *,
    matrix_root: pathlib.Path,
    payload: Dict[str, Any],
    profile_rows: List[Dict[str, Any]],
    include_matrix_artifacts: bool,
) -> None:
    write_json(matrix_root / 'summary.json', payload)

    status_payload = {
        'LT2_RUN_ID': payload['run_id'],
        'LT2_STATUS': payload['final_status'],
        'LT2_DECISION': payload['decision'],
        'LT2_PROFILE_SCOPE': payload.get('profile_scope'),
        'LT2_BP_MODE': payload.get('bp_mode'),
        'LT2_SHIM_SYNC_WAIT_TIMEOUT_MS': payload.get('shim_sync_wait_timeout_ms'),
        'LT2_SHIM_SYNC_WAIT_TIMEOUT_SOURCE': payload.get('shim_sync_wait_timeout_source'),
        'LT2_SHIM_READ_MISS_TIMEOUT_MS': payload.get('shim_read_miss_timeout_ms'),
        'LT2_SHIM_READ_MISS_TIMEOUT_SOURCE': payload.get('shim_read_miss_timeout_source'),
        'LT2_SHIM_WAIT_TIMEOUTS_MATCH': payload.get('shim_wait_timeouts_match'),
        'LT2_SHIM_WAIT_TIMEOUT_WARNING': payload.get('shim_wait_timeout_warning'),
        'LT2_SHIM_WAIT_CONFIG_REPORT': payload.get('shim_wait_config_report'),
    }
    if include_matrix_artifacts or payload.get('matrix_rc') is not None:
        status_payload.update({
            'LT2_MATRIX_RC': payload.get('matrix_rc'),
            'LT2_PROFILE_COUNT': payload.get('profile_count'),
            'LT2_SUCCESSFUL_PROFILES': payload.get('successful_profiles'),
            'LT2_MANIFEST_TRUTH_STATUS': payload.get('manifest_truth_status'),
            'LT2_MANIFEST_TRUTH_SUMMARY': payload.get('manifest_truth_summary'),
            'LT2_MAX_READ_MISS_TOTAL': payload.get('max_read_miss_total'),
            'LT2_MAX_RANGE_GET_REQUESTS': payload.get('max_range_get_requests'),
            'LT2_MAX_QUEUE_DEPTH_PEAK': payload.get('max_queue_depth_peak'),
            'LT2_MAX_OLDEST_DIRTY_AGE_PROXY_SEC': payload.get('max_oldest_dirty_age_proxy_sec'),
            'LT2_MAX_WORKER_RSS_KIB': payload.get('max_worker_rss_kib'),
            'LT2_MAX_WORKER_FD_COUNT': payload.get('max_worker_fd_count'),
        })
    if payload.get('seaweed_guard_status') is not None:
        status_payload.update({
            'LT2_SEAWEED_GUARD_STATUS': payload.get('seaweed_guard_status'),
            'LT2_SEAWEED_GUARD_REASON': payload.get('seaweed_guard_blocked_reason', ''),
            'LT2_SEAWEED_GUARD_REPORT': payload.get('seaweed_guard_report', ''),
        })
    append_git_snapshot_env(status_payload, payload, 'LT2')
    append_seaweed_cleanup_env(status_payload, payload, 'LT2')
    append_lt2_runtime_capacity_guard_env(status_payload, payload, 'LT2')
    if payload.get('failure_stage'):
        status_payload.update({
            'LT2_FAILURE_STAGE': payload.get('failure_stage'),
            'LT2_FAILURE_REASON': payload.get('failure_reason', ''),
            'LT2_FAILURE_TRACEBACK_LOG': payload.get('failure_traceback_log', ''),
        })
    if payload.get('effective_backend_budget_bytes') is not None:
        status_payload.update({
            'LT2_EFFECTIVE_BACKEND_BUDGET_BYTES': payload.get('effective_backend_budget_bytes'),
            'LT2_EFFECTIVE_BACKEND_BUDGET_SOURCE': payload.get('effective_backend_budget_source', ''),
            'LT2_GT_SHM_TARGET_BYTES': payload.get('gt_shm_target_bytes'),
            'LT2_GT_SHM_RATIO_PCT': payload.get('gt_shm_ratio_pct'),
            'LT2_POOL_SIZE_BYTES': payload.get('pool_size_bytes'),
        })
    if payload.get('matrix_timeout_sec') is not None:
        status_payload['LT2_MATRIX_TIMEOUT_SEC'] = payload.get('matrix_timeout_sec')
    append_shm_janitor_env(status_payload, payload, 'LT2')
    write_env_file(matrix_root / 'status.env', status_payload)

    decision_payload = {
        'recommendation': payload['decision'],
        'status': payload['final_status'],
        'profile_scope': payload.get('profile_scope'),
        'bp_mode': payload.get('bp_mode'),
        'shim_sync_wait_timeout_ms': payload.get('shim_sync_wait_timeout_ms'),
        'shim_sync_wait_timeout_source': payload.get('shim_sync_wait_timeout_source'),
        'shim_read_miss_timeout_ms': payload.get('shim_read_miss_timeout_ms'),
        'shim_read_miss_timeout_source': payload.get('shim_read_miss_timeout_source'),
        'shim_wait_timeouts_match': payload.get('shim_wait_timeouts_match'),
        'shim_wait_timeout_warning': payload.get('shim_wait_timeout_warning'),
        'shim_wait_config_report': payload.get('shim_wait_config_report'),
    }
    if include_matrix_artifacts:
        decision_payload.update({
            'matrix_summary_tsv': matrix_root / 'matrix_summary.tsv',
            'stability_summary_csv': matrix_root / 'stability_summary.csv',
            'system_timeseries_csv': matrix_root / 'system_timeseries.csv',
            'manifest_truth_status': payload.get('manifest_truth_status'),
            'manifest_truth_summary': payload.get('manifest_truth_summary'),
        })
    if payload.get('seaweed_guard_report'):
        decision_payload['seaweed_guard_report'] = payload.get('seaweed_guard_report')
    append_git_snapshot_env(decision_payload, payload, 'LT2')
    append_seaweed_cleanup_env(decision_payload, payload, 'LT2')
    append_lt2_runtime_capacity_guard_env(decision_payload, payload, 'LT2')
    if payload.get('failure_stage'):
        decision_payload.update({
            'failure_stage': payload.get('failure_stage'),
            'failure_reason': payload.get('failure_reason', ''),
            'failure_traceback_log': payload.get('failure_traceback_log', ''),
        })
    if payload.get('effective_backend_budget_bytes') is not None:
        decision_payload.update({
            'effective_backend_budget_bytes': payload.get('effective_backend_budget_bytes'),
            'effective_backend_budget_source': payload.get('effective_backend_budget_source', ''),
            'gt_shm_target_bytes': payload.get('gt_shm_target_bytes'),
            'gt_shm_ratio_pct': payload.get('gt_shm_ratio_pct'),
            'pool_size_bytes': payload.get('pool_size_bytes'),
        })
    if payload.get('matrix_timeout_sec') is not None:
        decision_payload['matrix_timeout_sec'] = payload.get('matrix_timeout_sec')
    append_shm_janitor_env(decision_payload, payload, 'LT2')
    write_env_file(matrix_root / 'decision.out', decision_payload)

    render_report(matrix_root / 'report.md', payload, profile_rows)


def render_report(path: pathlib.Path, payload: Dict[str, Any], profile_rows: List[Dict[str, Any]]) -> None:
    lines = [
        '# LT2 W5 稳态混合读写长测报告',
        '',
        '## 协议',
        f"- run_id: `{payload['run_id']}`",
        f"- output_dir: `{payload['output_dir']}`",
        f"- profile_target_sec: `{payload['profile_target_sec']}`",
        f"- total_profiles: `{payload['profile_count']}`",
        f"- mixed_read_pcts: `{payload['mixed_read_pcts']}`",
        f"- profile_scope: `{payload.get('profile_scope', 'all')}`",
        f"- bp_mode: `{payload['bp_mode']}`",
        f"- bp_wait_timeout_ms: `{payload['bp_wait_timeout_ms']}`",
        '',
        '## Git snapshot',
        f"- git_commit: `{payload.get('git_commit', 'UNKNOWN')}`",
        f"- git_commit_report: `{payload.get('git_commit_report', '')}`",
        f"- git_status_short_nonempty: `{payload.get('git_status_short_nonempty', 0)}`",
        f"- git_status_short_report: `{payload.get('git_status_short_report', '')}`",
        '',
        '## Shim wait config',
        f"- sync_wait_timeout_ms: `{payload.get('shim_sync_wait_timeout_ms')}` source=`{payload.get('shim_sync_wait_timeout_source')}`",
        f"- read_miss_timeout_ms: `{payload.get('shim_read_miss_timeout_ms')}` source=`{payload.get('shim_read_miss_timeout_source')}`",
        f"- wait_timeouts_match: `{payload.get('shim_wait_timeouts_match')}`",
        f"- warning: `{payload.get('shim_wait_timeout_warning') or 'none'}`",
        f"- report: `{payload.get('shim_wait_config_report', '')}`",
        '',
        '## Seaweed object cleanup',
        f"- object_prefixes: `{','.join(payload.get('seaweed_object_prefixes', []))}`",
        f"- required_free_bytes: `{payload.get('seaweed_required_free_bytes')}`",
        f"- guard_status: `{payload.get('seaweed_guard_status', 'not_run')}`",
        f"- guard_reason: `{payload.get('seaweed_guard_blocked_reason', '') or 'none'}`",
        f"- guard_report: `{payload.get('seaweed_guard_report', '')}`",
        f"- pre_cleanup_status: `{payload.get('seaweed_pre_cleanup_status', 'not_run')}` verified=`{payload.get('seaweed_pre_cleanup_cleanup_verified', 0)}`",
        f"- pre_cleanup_report: `{payload.get('seaweed_pre_cleanup_report', '')}`",
        f"- post_cleanup_status: `{payload.get('seaweed_post_cleanup_status', 'not_run')}` verified=`{payload.get('seaweed_post_cleanup_cleanup_verified', 0)}`",
        f"- post_cleanup_report: `{payload.get('seaweed_post_cleanup_report', '')}`",
        '',
        '## Seaweed runtime capacity guard',
        f"- status: `{payload.get('seaweed_runtime_guard_status', 'not_run')}` armed=`{payload.get('seaweed_runtime_guard_armed', 0)}` tripped=`{payload.get('seaweed_runtime_guard_tripped', 0)}`",
        f"- volume_dir: `{payload.get('seaweed_runtime_guard_volume_dir', '')}`",
        f"- threshold_free_bytes: `{payload.get('seaweed_runtime_guard_threshold_free_bytes')}` poll_interval_sec=`{payload.get('seaweed_runtime_guard_poll_interval_sec')}` consecutive_breach_samples=`{payload.get('seaweed_runtime_guard_consecutive_breach_samples')}`",
        f"- last_free_bytes: `{payload.get('seaweed_runtime_guard_last_free_bytes')}` breach_streak=`{payload.get('seaweed_runtime_guard_breach_streak')}` sample_utc=`{payload.get('seaweed_runtime_guard_last_sample_utc', '')}`",
        f"- reason: `{payload.get('seaweed_runtime_guard_reason', '') or 'none'}`",
        f"- report: `{payload.get('seaweed_runtime_guard_report', '')}`",
        '',
        '## /dev/shm janitor',
        f"- age_sec: `{payload.get('shm_janitor_age_sec')}`",
        f"- prefixes: `{','.join(payload.get('shm_janitor_prefixes', []))}`",
        f"- pre_status: `{payload.get('shm_janitor_pre_status', 'not_run')}`",
        f"- pre_report: `{payload.get('shm_janitor_pre_report', '')}`",
        f"- post_status: `{payload.get('shm_janitor_post_status', 'not_run')}`",
        f"- post_report: `{payload.get('shm_janitor_post_report', '')}`",
        '',
        '## Correctness',
        f"- matrix_rc: `{payload['matrix_rc']}`",
        f"- successful_profiles: `{payload['successful_profiles']}` / `{payload['profile_count']}`",
        f"- all_profile_rc_zero: `{payload['all_profile_rc_zero']}`",
        f"- all_profile_recommendations_ready: `{payload['all_profile_recommendations_ready']}`",
        f"- all_correctness_clean: `{payload['all_correctness_clean']}`",
        f"- manifest_truth_status: `{payload.get('manifest_truth_status', 'unknown')}`",
        f"- manifest_truth_summary: `{payload.get('manifest_truth_summary', 'unknown')}`",
        '',
        '## 稳态',
        f"- max_read_miss_total: `{payload.get('max_read_miss_total')}`",
        f"- max_range_get_requests: `{payload.get('max_range_get_requests')}`",
        f"- max_queue_depth_peak: `{payload.get('max_queue_depth_peak')}`",
        f"- min_free_pages: `{payload.get('min_free_pages')}`",
        f"- max_dirty_pages: `{payload.get('max_dirty_pages')}`",
        f"- max_pinned_pages: `{payload.get('max_pinned_pages')}`",
        f"- max_oldest_dirty_age_proxy_sec: `{payload.get('max_oldest_dirty_age_proxy_sec')}`",
        f"- max_worker_rss_kib: `{payload.get('max_worker_rss_kib')}`",
        f"- max_worker_fd_count: `{payload.get('max_worker_fd_count')}`",
        '',
        '## Profile 明细',
    ]
    for row in profile_rows:
        lines.append(
            f"- `{row['profile']}`: ws_scope=`{row['ws_scope']}` run_rc=`{row['run_rc']}` recommendation=`{row['recommendation']}` read_miss_max=`{row['read_miss_max']}` range_get_requests_max=`{row['range_get_requests_max']}` queue_depth_peak_max=`{row['queue_depth_peak_max']}` oldest_dirty_age_proxy_sec_max=`{row['oldest_dirty_age_proxy_sec_max']}` rss_max_kib=`{row['worker_rss_kib_max']}` fd_max=`{row['worker_fd_count_max']}` correctness=`{row['bench_correctness_summary']}` mechanism_consistency=`{row.get('mechanism_consistency_summary', '')}`"
        )
    lines.extend([
        '',
        '## 结论',
        f"- final_status: `{payload['final_status']}`",
        f"- decision: `{payload['decision']}`",
        '',
        '## 产物',
        '- `matrix_summary.tsv` / `matrix_summary.json` / `status.env` / `decision.out` / `shim_wait_config.env`',
        '- `system_timeseries.csv`',
        '- `runs/*/pool_timeseries.csv` / `mechanism_timeseries.csv` / `tail_latency_timeseries.csv`',
        '- `runs/*/derived_stability_timeseries.csv`',
        '- `stability_summary.csv`',
        '- `shm_janitor_*.env` / `shm_janitor_*.stdout.log` / `shm_janitor_*.stderr.log`',
    ])
    path.write_text('\n'.join(lines) + '\n', encoding='utf-8')


def main() -> int:
    args = parse_args()
    repo_root = repo_root_from_script()
    run_id = args.run_id or default_run_id('lt2-w5-longtest')
    matrix_root = make_run_dir(repo_root, args, run_id)
    ensure_dir(matrix_root)

    env = build_runtime_env(repo_root)
    shim_wait_config = resolve_shim_wait_config(env)
    shim_wait_config_report = write_shim_wait_config(matrix_root, shim_wait_config)
    git_snapshot = capture_git_snapshot(repo_root, matrix_root, env)

    pool_size_bytes = parse_optional_int(env.get('TACHYON_POOL_SIZE')) or 0
    effective_backend_budget_bytes, effective_backend_budget_source = resolve_effective_backend_budget_bytes(env, pool_size_bytes)
    gt_shm_budget_mismatch = evaluate_gt_shm_budget_target_mismatch(
        pool_size_bytes=pool_size_bytes,
        gt_shm_ratio_pct=args.gt_shm_ratio_pct,
        profile_scope=args.profile_scope,
        effective_backend_budget_bytes=effective_backend_budget_bytes,
    )
    estimated_active_bytes = 0
    if pool_size_bytes > 0:
        if args.profile_scope in {'all', 'lt_shm'}:
            estimated_active_bytes += (pool_size_bytes * max(1, args.lt_shm_ratio_pct)) // 100
        if args.profile_scope in {'all', 'gt_shm'}:
            estimated_active_bytes += (pool_size_bytes * max(1, args.gt_shm_ratio_pct)) // 100
    object_prefixes = tachyon_test_object_prefixes(['tachyon/lt1_', 'tachyon/h6b2_single_bench_'])
    required_free_bytes = max(estimated_active_bytes * 4, 24 * 1024 * 1024 * 1024)
    seaweed_volume_dir = detect_seaweed_volume_dir(repo_root, env)
    runtime_capacity_guard = resolve_lt2_runtime_capacity_guard_config(
        env,
        matrix_root=matrix_root,
        volume_dir=seaweed_volume_dir,
        default_threshold_bytes=required_free_bytes,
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
        'bp_wait_timeout_ms': args.bp_wait_timeout_ms,
        'seaweed_object_prefixes': object_prefixes,
        'seaweed_required_free_bytes': required_free_bytes,
        'seaweed_runtime_guard_status': runtime_capacity_guard.get('status'),
        'seaweed_runtime_guard_report': runtime_capacity_guard.get('report_path'),
        'seaweed_runtime_guard_volume_dir': runtime_capacity_guard.get('volume_dir'),
        'seaweed_runtime_guard_threshold_free_bytes': runtime_capacity_guard.get('threshold_free_bytes'),
    }
    shm_janitor_prefixes = list(SHM_JANITOR_PREFIXES)
    shm_janitor_age_sec = derive_shm_janitor_age_sec(
        args.profile_target_sec,
        args.mixed_read_pcts,
        args.profile_scope,
    )
    shm_janitor_pre = make_shm_janitor_result(matrix_root, 'pre', status='not_run')
    shm_janitor_post = make_shm_janitor_result(matrix_root, 'post', status='not_run')
    seaweed_pre_cleanup = make_seaweed_cleanup_result(matrix_root, 'pre', status='not_run')
    seaweed_post_cleanup = make_seaweed_cleanup_result(matrix_root, 'post', status='not_run')
    manifest.update(shim_wait_config)
    manifest['shim_wait_config_report'] = str(shim_wait_config_report)
    manifest.update(git_snapshot)
    write_json(matrix_root / 'manifest.json', manifest)

    seaweed_pre_cleanup = safe_run_seaweed_cleanup(
        repo_root=repo_root,
        env=env,
        matrix_root=matrix_root,
        phase='pre',
        object_prefixes=object_prefixes,
        required_free_bytes=required_free_bytes,
        current_run_tokens=[],
    )
    manifest.update({
        'seaweed_pre_cleanup_status': seaweed_pre_cleanup.get('status'),
        'seaweed_pre_cleanup_report': seaweed_pre_cleanup.get('report_path'),
        'seaweed_pre_cleanup_blocked_reason': seaweed_pre_cleanup.get('blocked_reason', ''),
        'seaweed_pre_cleanup_cleanup_verified': seaweed_pre_cleanup.get('cleanup_verified'),
    })
    write_json(matrix_root / 'manifest.json', manifest)
    seaweed_guard_payload = make_seaweed_guard_payload(seaweed_pre_cleanup)
    base_payload = make_base_payload(
        run_id=run_id,
        output_dir=matrix_root,
        profile_target_sec=args.profile_target_sec,
        mixed_read_pcts=args.mixed_read_pcts,
        profile_scope=args.profile_scope,
        bp_mode=args.bp_mode,
        bp_wait_timeout_ms=args.bp_wait_timeout_ms,
    )
    base_payload.update(shim_wait_config)
    base_payload['shim_wait_config_report'] = str(shim_wait_config_report)
    base_payload['effective_backend_budget_bytes'] = effective_backend_budget_bytes
    base_payload['effective_backend_budget_source'] = effective_backend_budget_source
    if gt_shm_budget_mismatch is not None:
        base_payload['gt_shm_target_bytes'] = gt_shm_budget_mismatch['gt_shm_target_bytes']
        base_payload['gt_shm_ratio_pct'] = gt_shm_budget_mismatch['gt_shm_ratio_pct']
        base_payload['pool_size_bytes'] = gt_shm_budget_mismatch['pool_size_bytes']
    else:
        base_payload['gt_shm_ratio_pct'] = args.gt_shm_ratio_pct
        base_payload['pool_size_bytes'] = pool_size_bytes
    apply_git_snapshot_payload(base_payload, git_snapshot)
    apply_lt2_runtime_capacity_guard_payload(base_payload, runtime_capacity_guard)
    if seaweed_guard_blocks_run(seaweed_pre_cleanup):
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
        apply_seaweed_cleanup_payload(
            payload,
            object_prefixes=object_prefixes,
            required_free_bytes=required_free_bytes,
            pre_result=seaweed_pre_cleanup,
            post_result=seaweed_post_cleanup,
        )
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
            'seaweed_guard_status': payload.get('seaweed_guard_status'),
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
            'failure_stage': 'seaweed_runtime_guard_unavailable',
            'failure_reason': str(
                runtime_capacity_guard.get('reason')
                or 'seaweed_runtime_guard_unavailable: volume_dir_missing'
            ),
        })
        apply_seaweed_cleanup_payload(
            payload,
            object_prefixes=object_prefixes,
            required_free_bytes=required_free_bytes,
            pre_result=seaweed_pre_cleanup,
            post_result=seaweed_post_cleanup,
        )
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
            'seaweed_guard_status': payload.get('seaweed_guard_status'),
            'seaweed_runtime_guard_status': payload.get('seaweed_runtime_guard_status'),
            'seaweed_runtime_guard_report': payload.get('seaweed_runtime_guard_report'),
            'seaweed_runtime_guard_armed': payload.get('seaweed_runtime_guard_armed'),
            'seaweed_runtime_guard_reason': payload.get('seaweed_runtime_guard_reason'),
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
        apply_seaweed_cleanup_payload(
            payload,
            object_prefixes=object_prefixes,
            required_free_bytes=required_free_bytes,
            pre_result=seaweed_pre_cleanup,
            post_result=seaweed_post_cleanup,
        )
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
            'seaweed_guard_status': payload.get('seaweed_guard_status'),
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
        'W5_KE7_BP_WAIT_TIMEOUT_MS': str(args.bp_wait_timeout_ms),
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
        apply_seaweed_cleanup_payload(
            payload,
            object_prefixes=object_prefixes,
            required_free_bytes=required_free_bytes,
            pre_result=seaweed_pre_cleanup,
            post_result=seaweed_post_cleanup,
        )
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
            'seaweed_guard_status': payload.get('seaweed_guard_status'),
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
    sampler: Optional[LT2SystemSampler] = None
    runtime_capacity_watcher: Optional[LT2SeaweedCapacityWatcher] = None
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
                    runtime_capacity_watcher = LT2SeaweedCapacityWatcher(
                        matrix_root=matrix_root,
                        volume_dir=seaweed_volume_dir,
                        free_bytes_threshold=int(runtime_capacity_guard['threshold_free_bytes']),
                        poll_interval_sec=float(runtime_capacity_guard['poll_interval_sec']),
                        consecutive_breach_samples=int(runtime_capacity_guard['consecutive_breach_samples']),
                        proc=matrix_proc,
                        stderr_fp=err_fp,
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
                            failure_stage = 'seaweed_runtime_capacity_guard'
                            failure_reason = str(runtime_capacity_report.get('reason') or '')
        except Exception as exc:
            failure_stage = failure_stage or 'matrix_exception'
            failure_reason = failure_reason or f'run_w5_ke7_matrix.sh raised {type(exc).__name__}: {exc}'
            failure_traceback_path.write_text(traceback.format_exc(), encoding='utf-8')
            with stderr_log.open('a', encoding='utf-8') as err_fp:
                err_fp.write(failure_reason + '\n')

        profile_rows_input = load_csv_rows(matrix_root / 'matrix_summary.tsv', delimiter='\t')
        stability_summary_path = matrix_root / 'stability_summary.csv'
        with stability_summary_path.open('w', newline='', encoding='utf-8') as fp:
            writer = csv.writer(fp)
            writer.writerow([
                'profile', 'ws_scope', 'run_dir', 'run_rc', 'recommendation', 'bench_correctness_summary',
                'mechanism_consistency_summary',
                'decision_present', 'decision_evidence_status', 'mechanism_sample_count',
                'read_miss_max', 'range_get_requests_max', 'range_get_bytes_max', 'queue_depth_peak_max',
                'pool_min_free_pages', 'pool_max_dirty_pages', 'pool_max_pinned_pages',
                'oldest_dirty_age_proxy_sec_max', 'oldest_dirty_age_proxy_sec_last', 'dirty_active_span_count', 'final_quiesced',
                'worker_rss_kib_max', 'worker_rss_kib_last', 'worker_fd_count_max', 'worker_fd_count_last',
            ])
            for row in profile_rows_input:
                run_dir = pathlib.Path(row['run_dir'])
                derived = derive_oldest_dirty_age(run_dir / 'pool_timeseries.csv', run_dir / 'derived_stability_timeseries.csv')
                external = summarize_external_samples(matrix_root / 'system_timeseries.csv', run_dir.name)
                summary_row = {
                    'profile': row.get('profile', run_dir.name),
                    'ws_scope': row.get('ws_scope', ''),
                    'run_dir': str(run_dir),
                    'run_rc': parse_optional_int(row.get('run_rc')),
                    'recommendation': row.get('recommendation', ''),
                    'bench_correctness_summary': row.get('bench_correctness_summary', ''),
                    'mechanism_consistency_summary': row.get('mechanism_consistency_summary', ''),
                    'decision_present': parse_optional_int(row.get('decision_present')),
                    'decision_evidence_status': row.get('decision_evidence_status', ''),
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
                }
                profile_rows.append(summary_row)
                writer.writerow([
                    summary_row['profile'], summary_row['ws_scope'], summary_row['run_dir'], maybe_int_text(summary_row['run_rc']), summary_row['recommendation'], summary_row['bench_correctness_summary'], summary_row['mechanism_consistency_summary'],
                    maybe_int_text(summary_row['decision_present']), summary_row['decision_evidence_status'], maybe_int_text(summary_row['mechanism_sample_count']),
                    maybe_int_text(summary_row['read_miss_max']), maybe_int_text(summary_row['range_get_requests_max']), maybe_int_text(summary_row['range_get_bytes_max']), maybe_int_text(summary_row['queue_depth_peak_max']),
                    maybe_int_text(summary_row['pool_min_free_pages']), maybe_int_text(summary_row['pool_max_dirty_pages']), maybe_int_text(summary_row['pool_max_pinned_pages']),
                    maybe_float_text(summary_row['oldest_dirty_age_proxy_sec_max'], 3), maybe_float_text(summary_row['oldest_dirty_age_proxy_sec_last'], 3), maybe_int_text(summary_row['dirty_active_span_count']), maybe_int_text(summary_row['final_quiesced']),
                    maybe_int_text(summary_row['worker_rss_kib_max']), maybe_int_text(summary_row['worker_rss_kib_last']), maybe_int_text(summary_row['worker_fd_count_max']), maybe_int_text(summary_row['worker_fd_count_last']),
                ])

        all_profile_rc_zero = all(rc_is_zero(row) for row in profile_rows)
        all_profile_recommendations_ready = all(recommendation_ready(row) for row in profile_rows)
        all_correctness_clean = all(correctness_clean(row) for row in profile_rows)
        min_free_pages_candidates = [
            int(value)
            for value in (row.get('pool_min_free_pages') for row in profile_rows)
            if value is not None
        ]
        payload = dict(base_payload)
        payload.update({
            'matrix_rc': matrix_rc,
            'profile_count': len(profile_rows),
            'successful_profiles': sum(1 for row in profile_rows if profile_ready(row)),
            'all_profile_rc_zero': int(all_profile_rc_zero),
            'all_profile_recommendations_ready': int(all_profile_recommendations_ready),
            'all_correctness_clean': int(all_correctness_clean),
            'max_read_miss_total': max((row.get('read_miss_max') or 0) for row in profile_rows) if profile_rows else None,
            'max_range_get_requests': max((row.get('range_get_requests_max') or 0) for row in profile_rows) if profile_rows else None,
            'max_queue_depth_peak': max((row.get('queue_depth_peak_max') or 0) for row in profile_rows) if profile_rows else None,
            'min_free_pages': min(min_free_pages_candidates) if min_free_pages_candidates else None,
            'max_dirty_pages': max((row.get('pool_max_dirty_pages') or 0) for row in profile_rows) if profile_rows else None,
            'max_pinned_pages': max((row.get('pool_max_pinned_pages') or 0) for row in profile_rows) if profile_rows else None,
            'max_oldest_dirty_age_proxy_sec': max((row.get('oldest_dirty_age_proxy_sec_max') or 0.0) for row in profile_rows) if profile_rows else None,
            'max_worker_rss_kib': max((row.get('worker_rss_kib_max') or 0) for row in profile_rows) if profile_rows else None,
            'max_worker_fd_count': max((row.get('worker_fd_count_max') or 0) for row in profile_rows) if profile_rows else None,
        })
        manifest_truth_status, manifest_truth_summary = summarize_manifest_truth(profile_rows)
        payload['manifest_truth_status'] = manifest_truth_status
        payload['manifest_truth_summary'] = manifest_truth_summary
        payload['all_manifest_truth_clean'] = int(manifest_truth_status == 'ok')
        if not failure_stage and matrix_rc == 0 and manifest_truth_status == 'regressed':
            failure_stage = 'manifest_truth_regression'
            failure_reason = manifest_truth_summary
        elif not failure_stage and matrix_rc == 0 and manifest_truth_status == 'incomplete_evidence':
            failure_stage = 'manifest_truth_evidence_incomplete'
            failure_reason = manifest_truth_summary
        payload['final_status'] = 'SUCCESS' if (matrix_rc == 0 and not failure_stage and all(profile_ready(row) for row in profile_rows)) else 'FAILED'
        payload['decision'] = 'PASS' if payload['final_status'] == 'SUCCESS' else 'FAIL'
    except Exception as exc:
        if not failure_stage:
            failure_stage = 'matrix_pipeline_exception'
            failure_reason = f'LT2 matrix pipeline raised {type(exc).__name__}: {exc}'
        failure_traceback_path.write_text(traceback.format_exc(), encoding='utf-8')
        payload = dict(base_payload)
        payload.update({
            'matrix_rc': matrix_rc,
            'profile_count': len(profile_rows),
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
    finally:
        if sampler is not None:
            sampler.stop()
            sampler.join(timeout=max(10, args.sample_interval_sec + 2))
        if runtime_capacity_watcher is not None and runtime_capacity_report == runtime_capacity_guard:
            runtime_capacity_report = runtime_capacity_watcher.snapshot()
        seaweed_post_cleanup = safe_run_seaweed_cleanup(
            repo_root=repo_root,
            matrix_root=matrix_root,
            env=env,
            phase='post',
            object_prefixes=object_prefixes,
            required_free_bytes=required_free_bytes,
            current_run_tokens=[],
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
    apply_shm_janitor_payload(
        payload,
        age_sec=shm_janitor_age_sec,
        prefixes=shm_janitor_prefixes,
        pre_result=shm_janitor_pre,
        post_result=shm_janitor_post,
    )
    apply_seaweed_cleanup_payload(
        payload,
        object_prefixes=object_prefixes,
        required_free_bytes=required_free_bytes,
        pre_result=seaweed_pre_cleanup,
        post_result=seaweed_post_cleanup,
    )
    manifest.update({
        'final_status': payload['final_status'],
        'decision': payload['decision'],
        'failure_stage': payload.get('failure_stage'),
        'failure_reason': payload.get('failure_reason', ''),
        'matrix_rc': payload.get('matrix_rc'),
        'profile_count': payload.get('profile_count'),
        'successful_profiles': payload.get('successful_profiles'),
        'manifest_truth_status': payload.get('manifest_truth_status'),
        'manifest_truth_summary': payload.get('manifest_truth_summary'),
        'seaweed_guard_status': payload.get('seaweed_guard_status'),
        'seaweed_guard_report': payload.get('seaweed_guard_report'),
        'seaweed_runtime_guard_status': payload.get('seaweed_runtime_guard_status'),
        'seaweed_runtime_guard_report': payload.get('seaweed_runtime_guard_report'),
        'seaweed_runtime_guard_armed': payload.get('seaweed_runtime_guard_armed'),
        'seaweed_runtime_guard_reason': payload.get('seaweed_runtime_guard_reason', ''),
        'seaweed_post_cleanup_status': seaweed_post_cleanup.get('status'),
        'seaweed_post_cleanup_report': seaweed_post_cleanup.get('report_path'),
        'seaweed_post_cleanup_blocked_reason': seaweed_post_cleanup.get('blocked_reason', ''),
        'seaweed_post_cleanup_cleanup_verified': seaweed_post_cleanup.get('cleanup_verified'),
    })
    write_json(matrix_root / 'manifest.json', manifest)
    write_lt2_outputs(matrix_root=matrix_root, payload=payload, profile_rows=profile_rows, include_matrix_artifacts=True)
    print(json_dumps(payload))
    return 0 if payload['final_status'] == 'SUCCESS' else 1


if __name__ == '__main__':
    raise SystemExit(main())
