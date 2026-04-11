#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import json
import os
import pathlib
import re
import signal
import threading
import time
import subprocess
import traceback
from typing import Any, Dict, List, Optional, Sequence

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
DEFAULT_LT2_BACKGROUND_FLUSH_MIN_THREADS = 10
DEFAULT_LT2_BACKGROUND_FLUSH_MAX_THREADS = 16
LT2_S3_MULTIPART_MIN_PART_SIZE_BYTES = 5 * 1024 ** 2
LT2_S3_MULTIPART_PREFERRED_PART_SIZE_BYTES = 8 * 1024 ** 2
DEFAULT_LOCALSTACK_ENDPOINT = 'http://127.0.0.1:4566'
DEFAULT_LOCALSTACK_VOLUME_DIR_NAME = '.localstack-volume'
DEFAULT_LOCALSTACK_ACCESS_KEY = 'test'
DEFAULT_LOCALSTACK_SECRET_KEY = 'test'
PRESSURE_TERMINAL_OPEN_RE = re.compile(r'\bterminal_outcome=OPEN\b')
PRESSURE_NOTIFY_OPEN_RE = re.compile(r'\bevent=notify_open\b.*\bgate_state=OPEN\b')
PRESSURE_ENTER_THROTTLED_RE = re.compile(r'\bevent=enter_throttled\b')


def clamp_int(value: int, lower: int, upper: int) -> int:
    return max(lower, min(upper, int(value)))


def ceil_div_int(numerator: int, denominator: int) -> int:
    if denominator <= 0:
        return 0
    return (max(0, int(numerator)) + int(denominator) - 1) // int(denominator)


def parse_volume_dir_list(raw: str) -> List[pathlib.Path]:
    if not raw:
        return []
    normalized = raw.replace(',', os.pathsep).replace('\n', os.pathsep)
    candidates: List[pathlib.Path] = []
    for chunk in normalized.split(os.pathsep):
        token = chunk.strip()
        if token:
            candidates.append(pathlib.Path(token).expanduser())
    return candidates


def dedupe_volume_dirs(volume_dirs: Sequence[pathlib.Path]) -> List[pathlib.Path]:
    deduped: List[pathlib.Path] = []
    seen: set[str] = set()
    for candidate in volume_dirs:
        try:
            resolved = candidate.resolve()
        except OSError:
            resolved = candidate
        key = str(resolved)
        if key in seen:
            continue
        seen.add(key)
        deduped.append(resolved)
    return deduped


def detect_backend_runtime_dirs(
    repo_root: pathlib.Path,
    env: Dict[str, str],
    *,
    backend_kind: str,
) -> List[pathlib.Path]:
    explicit_candidates: List[pathlib.Path] = []
    for key in (
        'LT2_RUNTIME_ROOTS',
        'LONGTEST_RUNTIME_ROOTS',
        'TACHYON_RUNTIME_ROOTS',
    ):
        explicit_candidates.extend(parse_volume_dir_list(str(env.get(key, '') or '').strip()))
    normalized_backend_kind = str(backend_kind or '').strip().lower() or 'generic_s3'
    if normalized_backend_kind == 'localstack_s3':
        explicit_candidates.extend(parse_volume_dir_list(str(env.get('LOCALSTACK_VOLUME_DIR', '') or '').strip()))
    if explicit_candidates:
        return dedupe_volume_dirs(explicit_candidates)
    detected_root = detect_backend_runtime_root(repo_root, env)
    return dedupe_volume_dirs([detected_root]) if detected_root is not None else []


def resolve_lt2_backend_profile(repo_root: pathlib.Path, env: Dict[str, str]) -> Dict[str, Any]:
    configured_kind = str(
        env.get('LT2_BACKEND_KIND')
        or env.get('LONGTEST_BACKEND_KIND')
        or env.get('TACHYON_LT2_BACKEND_KIND')
        or ''
    ).strip().lower()
    backend_kind = configured_kind if configured_kind else 'localstack_s3'
    runtime_dirs = detect_backend_runtime_dirs(repo_root, env, backend_kind=backend_kind)
    if backend_kind == 'localstack_s3' and not runtime_dirs:
        configured_runtime_root = str(env.get('LOCALSTACK_VOLUME_DIR', '') or '').strip()
        runtime_root = (
            pathlib.Path(configured_runtime_root).expanduser()
            if configured_runtime_root
            else (repo_root / DEFAULT_LOCALSTACK_VOLUME_DIR_NAME)
        )
        try:
            runtime_root = runtime_root.resolve()
        except OSError:
            pass
        runtime_dirs = [runtime_root]
    endpoint = str(env.get('S3_ENDPOINT', '') or '').strip()
    if backend_kind == 'localstack_s3' and not endpoint:
        endpoint = DEFAULT_LOCALSTACK_ENDPOINT
    bucket = str(env.get('S3_BUCKET', '') or '').strip()
    if backend_kind == 'localstack_s3' and not bucket:
        bucket = 'tachyon-data'
    return {
        'backend_kind': backend_kind,
        'backend_profile_version': f'{backend_kind}_v1',
        'cleanup_mode': 'generic_s3',
        'runtime_dirs': runtime_dirs,
        'runtime_dir': runtime_dirs[0] if runtime_dirs else None,
        'endpoint': endpoint,
        'bucket': bucket,
    }


def resolve_capacity_probe_path(path: Optional[pathlib.Path]) -> Optional[pathlib.Path]:
    if path is None:
        return None
    try:
        resolved = path.resolve()
    except OSError:
        resolved = path
    existing_nonroot_seen = False
    for candidate in (resolved, *resolved.parents):
        try:
            exists = candidate.exists()
        except OSError:
            exists = False
        if not exists:
            continue
        if str(candidate) not in {str(candidate.anchor), '/'}:
            existing_nonroot_seen = True
        try:
            os.statvfs(str(candidate))
            return candidate
        except OSError:
            continue
    if existing_nonroot_seen:
        return resolved.parent if resolved.parent != resolved else resolved
    return None


def stat_path_capacity(path: Optional[pathlib.Path]) -> Dict[str, Any]:
    if path is None:
        return {
            'free_bytes': None,
            'total_bytes': None,
            'free_pct': None,
            'st_dev': None,
            'volume_dir_realpath': '',
            'volume_probe_path': '',
        }
    try:
        resolved = path.resolve()
    except OSError:
        resolved = path
    probe_path = resolve_capacity_probe_path(resolved)
    if probe_path is None:
        return {
            'free_bytes': None,
            'total_bytes': None,
            'free_pct': None,
            'st_dev': None,
            'volume_dir_realpath': str(resolved),
            'volume_probe_path': '',
        }
    try:
        stats = os.statvfs(str(probe_path))
        stat_result = os.stat(str(probe_path))
    except OSError:
        return {
            'free_bytes': None,
            'total_bytes': None,
            'free_pct': None,
            'st_dev': None,
            'volume_dir_realpath': str(resolved),
            'volume_probe_path': str(probe_path),
        }
    free_bytes = int(stats.f_bavail * stats.f_frsize)
    total_bytes = int(stats.f_blocks * stats.f_frsize)
    free_pct = None
    if total_bytes > 0:
        free_pct = free_bytes / total_bytes
    return {
        'free_bytes': free_bytes,
        'total_bytes': total_bytes,
        'free_pct': free_pct,
        'st_dev': int(stat_result.st_dev),
        'volume_dir_realpath': str(resolved),
        'volume_probe_path': str(probe_path),
    }


def stat_tree_size_bytes(path: Optional[pathlib.Path]) -> int:
    if path is None:
        return 0
    try:
        root = path.resolve()
    except OSError:
        root = path
    if not root.exists():
        return 0

    total_bytes = 0
    stack = [root]
    while stack:
        current = stack.pop()
        try:
            if current.is_symlink():
                continue
            if current.is_file():
                total_bytes += current.stat(follow_symlinks=False).st_size
                continue
            if not current.is_dir():
                continue
            with os.scandir(current) as entries:
                for entry in entries:
                    try:
                        if entry.is_symlink():
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(pathlib.Path(entry.path))
                        elif entry.is_file(follow_symlinks=False):
                            total_bytes += entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
        except OSError:
            continue
    return total_bytes


def capture_filesystem_identity(path: Optional[pathlib.Path]) -> Dict[str, Any]:
    capacity = stat_path_capacity(path)
    mountpoint = ''
    fs_type = ''
    probe_path = capacity.get('volume_probe_path', '')
    if probe_path:
        try:
            df_proc = subprocess.run(
                ['df', '-T', probe_path],
                check=False,
                capture_output=True,
                text=True,
            )
            stdout_text = normalize_subprocess_stream_text(getattr(df_proc, 'stdout', ''))
            lines = [line.strip() for line in stdout_text.splitlines() if line.strip()]
            if len(lines) >= 2:
                columns = lines[-1].split()
                if len(columns) >= 7:
                    fs_type = columns[1]
                    mountpoint = columns[-1]
        except OSError:
            pass
    return {
        'volume_dir_realpath': capacity.get('volume_dir_realpath', ''),
        'volume_probe_path': probe_path,
        'st_dev': capacity.get('st_dev'),
        'fs_type': fs_type,
        'mountpoint': mountpoint,
        'total_bytes': capacity.get('total_bytes'),
        'free_before_bytes': capacity.get('free_bytes'),
        'free_before_pct': capacity.get('free_pct'),
    }


def capture_filesystem_identities(volume_dirs: Sequence[pathlib.Path]) -> List[Dict[str, Any]]:
    snapshots: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for volume_dir in volume_dirs:
        snapshot = capture_filesystem_identity(volume_dir)
        st_dev = snapshot.get('st_dev')
        dedupe_key = f"st_dev:{st_dev}" if st_dev is not None else (
            snapshot.get('volume_probe_path')
            or snapshot.get('volume_dir_realpath')
            or ''
        )
        if dedupe_key and dedupe_key in seen:
            continue
        if dedupe_key:
            seen.add(dedupe_key)
        snapshots.append(snapshot)
    return snapshots


def select_primary_host_snapshot(host_snapshots: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    if not host_snapshots:
        return capture_filesystem_identity(None)

    def sort_key(snapshot: Dict[str, Any]) -> tuple[float, int, str]:
        free_before = parse_optional_int(snapshot.get('free_before_bytes'))
        admission_required = parse_optional_int(snapshot.get('admission_required_free_bytes')) or 0
        if free_before is None:
            margin = float('inf')
        else:
            margin = float(free_before - admission_required)
        return (
            margin,
            -admission_required,
            str(snapshot.get('volume_dir_realpath') or snapshot.get('volume_probe_path') or ''),
        )

    return dict(min(host_snapshots, key=sort_key))


def sample_capacity_free_bytes_by_root(volume_dirs: Sequence[pathlib.Path]) -> Dict[str, Optional[int]]:
    samples: Dict[str, Optional[int]] = {}
    for volume_dir in volume_dirs:
        snapshot = stat_path_capacity(volume_dir)
        key = str(snapshot.get('volume_dir_realpath') or volume_dir)
        samples[key] = parse_optional_int(snapshot.get('free_bytes'))
    return samples


def derive_profile_target_sec_bucket(profile_target_sec: int) -> str:
    if profile_target_sec <= 600:
        return 'smoke'
    if profile_target_sec <= 3600:
        return 'gate'
    return 'long'


def derive_default_upload_parallelism(hardware_threads: int, min_threads: int, max_threads: int) -> int:
    baseline = min_threads if hardware_threads <= 0 else hardware_threads // 2
    return clamp_int(baseline, min_threads, max_threads)


def derive_default_multipart_part_size_bytes(page_size_bytes: int) -> int:
    part_size = max(LT2_S3_MULTIPART_MIN_PART_SIZE_BYTES, int(page_size_bytes))
    if part_size < LT2_S3_MULTIPART_PREFERRED_PART_SIZE_BYTES and page_size_bytes > 0:
        aligned_preferred = (
            (LT2_S3_MULTIPART_PREFERRED_PART_SIZE_BYTES + page_size_bytes - 1) // page_size_bytes
        ) * page_size_bytes
        part_size = max(part_size, aligned_preferred)
    return max(part_size, LT2_S3_MULTIPART_MIN_PART_SIZE_BYTES)


def resolve_capacity_runtime_knobs(
    env: Dict[str, str],
    *,
    pool_size_bytes: int,
    page_size_bytes: int,
) -> Dict[str, Any]:
    hardware_threads = os.cpu_count() or 0
    derived_upload_parallelism = derive_default_upload_parallelism(
        hardware_threads,
        DEFAULT_LT2_BACKGROUND_FLUSH_MIN_THREADS,
        DEFAULT_LT2_BACKGROUND_FLUSH_MAX_THREADS,
    )
    upload_parallelism = parse_optional_int(env.get('TACHYON_UPLOAD_PARALLELISM'))
    if upload_parallelism is None or upload_parallelism <= 0:
        upload_parallelism = derived_upload_parallelism
        upload_parallelism_source = 'derived'
    else:
        upload_parallelism_source = 'env'

    derived_multipart_part_size_bytes = derive_default_multipart_part_size_bytes(page_size_bytes)
    multipart_part_size_bytes = parse_optional_int(env.get('TACHYON_S3_MULTIPART_PART_SIZE_BYTES'))
    if multipart_part_size_bytes is None or multipart_part_size_bytes <= 0:
        multipart_part_size_bytes = derived_multipart_part_size_bytes
        multipart_part_size_source = 'derived'
    else:
        multipart_part_size_source = 'env'

    max_staged_parts = parse_optional_int(
        env.get('LT2_CAPACITY_MAX_STAGED_PARTS')
        or env.get('LONGTEST_CAPACITY_MAX_STAGED_PARTS')
    )
    if max_staged_parts is None or max_staged_parts <= 0:
        max_staged_parts = DEFAULT_LT2_CAPACITY_MAX_STAGED_PARTS
        max_staged_parts_source = 'default'
    else:
        max_staged_parts_source = 'env'

    pool_total_pages = 0
    if page_size_bytes > 0 and pool_size_bytes >= page_size_bytes:
        pool_total_pages = pool_size_bytes // page_size_bytes

    derived_backpressure_high_pages = None
    derived_backpressure_low_pages = None
    if pool_total_pages > 1:
        derived_backpressure_high_pages = max(2, (pool_total_pages * 85) // 100)
        derived_backpressure_high_pages = min(derived_backpressure_high_pages, pool_total_pages)
        derived_backpressure_low_pages = max(1, (pool_total_pages * 70) // 100)
        if derived_backpressure_low_pages >= derived_backpressure_high_pages:
            derived_backpressure_low_pages = max(1, derived_backpressure_high_pages - 1)

    backpressure_high_pages = parse_optional_int(env.get('W5_KE7_BP_HIGH_PAGES'))
    backpressure_low_pages = parse_optional_int(env.get('W5_KE7_BP_LOW_PAGES'))
    if backpressure_high_pages is None or backpressure_high_pages <= 0:
        backpressure_high_pages = derived_backpressure_high_pages
        backpressure_high_pages_source = 'derived'
    else:
        backpressure_high_pages_source = 'env'
    if backpressure_low_pages is None or backpressure_low_pages <= 0:
        backpressure_low_pages = derived_backpressure_low_pages
        backpressure_low_pages_source = 'derived'
    else:
        backpressure_low_pages_source = 'env'

    return {
        'hardware_threads': hardware_threads,
        'pool_total_pages': pool_total_pages,
        'upload_parallelism': upload_parallelism,
        'upload_parallelism_source': upload_parallelism_source,
        'multipart_part_size_bytes': multipart_part_size_bytes,
        'multipart_part_size_source': multipart_part_size_source,
        'max_staged_parts': max_staged_parts,
        'max_staged_parts_source': max_staged_parts_source,
        'backpressure_high_pages': backpressure_high_pages,
        'backpressure_high_pages_source': backpressure_high_pages_source,
        'backpressure_low_pages': backpressure_low_pages,
        'backpressure_low_pages_source': backpressure_low_pages_source,
    }


def resolve_capacity_policy_tuning(env: Dict[str, str]) -> Dict[str, Any]:
    reserve_ratio_pct = parse_optional_float(
        env.get('LT2_CAPACITY_RESERVE_RATIO_PCT')
        or env.get('LONGTEST_CAPACITY_RESERVE_RATIO_PCT')
    )
    if reserve_ratio_pct is None or reserve_ratio_pct <= 0:
        reserve_ratio_pct = DEFAULT_LT2_CAPACITY_RESERVE_RATIO_PCT
        reserve_ratio_source = 'default'
    else:
        reserve_ratio_source = 'env'

    min_abs_reserve_bytes = parse_optional_int(
        env.get('LT2_CAPACITY_MIN_ABS_RESERVE_BYTES')
        or env.get('LONGTEST_CAPACITY_MIN_ABS_RESERVE_BYTES')
    )
    if min_abs_reserve_bytes is None or min_abs_reserve_bytes <= 0:
        min_abs_reserve_bytes = DEFAULT_LT2_CAPACITY_MIN_ABS_RESERVE_BYTES
        min_abs_reserve_source = 'default'
    else:
        min_abs_reserve_source = 'env'

    max_abs_reserve_bytes = parse_optional_int(
        env.get('LT2_CAPACITY_MAX_ABS_RESERVE_BYTES')
        or env.get('LONGTEST_CAPACITY_MAX_ABS_RESERVE_BYTES')
    )
    if max_abs_reserve_bytes is None or max_abs_reserve_bytes <= 0:
        max_abs_reserve_bytes = DEFAULT_LT2_CAPACITY_MAX_ABS_RESERVE_BYTES
        max_abs_reserve_source = 'default'
    else:
        max_abs_reserve_source = 'env'

    backend_allocation_quantum_bytes = parse_optional_int(
        env.get('LT2_CAPACITY_BACKEND_ALLOCATION_QUANTUM_BYTES')
        or env.get('LONGTEST_CAPACITY_BACKEND_ALLOCATION_QUANTUM_BYTES')
    )
    if backend_allocation_quantum_bytes is None or backend_allocation_quantum_bytes <= 0:
        backend_allocation_quantum_bytes = DEFAULT_LT2_CAPACITY_BACKEND_ALLOCATION_QUANTUM_BYTES
        backend_allocation_quantum_source = 'default'
    else:
        backend_allocation_quantum_source = 'env'

    return {
        'reserve_ratio_pct': float(reserve_ratio_pct),
        'reserve_ratio_source': reserve_ratio_source,
        'min_abs_reserve_bytes': int(min_abs_reserve_bytes),
        'min_abs_reserve_source': min_abs_reserve_source,
        'max_abs_reserve_bytes': int(max_abs_reserve_bytes),
        'max_abs_reserve_source': max_abs_reserve_source,
        'backend_allocation_quantum_bytes': int(backend_allocation_quantum_bytes),
        'backend_allocation_quantum_source': backend_allocation_quantum_source,
    }


def compute_selected_target_bytes(
    *,
    pool_size_bytes: int,
    lt_shm_ratio_pct: int,
    gt_shm_ratio_pct: int,
    profile_scope: str,
) -> int:
    candidates: List[int] = []
    if pool_size_bytes > 0 and profile_scope in {'all', 'lt_shm'}:
        candidates.append((pool_size_bytes * max(1, lt_shm_ratio_pct)) // 100)
    if pool_size_bytes > 0 and profile_scope in {'all', 'gt_shm'}:
        candidates.append((pool_size_bytes * max(1, gt_shm_ratio_pct)) // 100)
    return max(candidates) if candidates else 0


def build_capacity_plan(
    *,
    matrix_root: pathlib.Path,
    env: Dict[str, str],
    volume_dir: Optional[pathlib.Path],
    profile_target_sec: int,
    mixed_read_pcts: str,
    profile_scope: str,
    lt_shm_ratio_pct: int,
    gt_shm_ratio_pct: int,
    pool_size_bytes: int,
    page_size_bytes: int,
    effective_backend_budget_bytes: Optional[int],
    bucket_name: str,
    volume_dirs: Optional[Sequence[pathlib.Path]] = None,
) -> Dict[str, Any]:
    runtime_knobs = resolve_capacity_runtime_knobs(
        env,
        pool_size_bytes=pool_size_bytes,
        page_size_bytes=page_size_bytes,
    )
    policy = resolve_capacity_policy_tuning(env)
    effective_volume_dirs = dedupe_volume_dirs(
        list(volume_dirs) if volume_dirs is not None else ([volume_dir] if volume_dir is not None else [])
    )
    host_snapshots = capture_filesystem_identities(effective_volume_dirs)
    if not host_snapshots:
        host_snapshots = [capture_filesystem_identity(None)]
    selected_target_bytes = compute_selected_target_bytes(
        pool_size_bytes=pool_size_bytes,
        lt_shm_ratio_pct=lt_shm_ratio_pct,
        gt_shm_ratio_pct=gt_shm_ratio_pct,
        profile_scope=profile_scope,
    )
    published_budget_bytes = 0
    if effective_backend_budget_bytes is not None and effective_backend_budget_bytes > 0:
        published_budget_bytes = int(effective_backend_budget_bytes)
    else:
        published_budget_bytes = int(selected_target_bytes)
    transient_stage_window_bytes = (
        int(runtime_knobs['multipart_part_size_bytes'])
        * int(runtime_knobs['upload_parallelism'])
        * int(runtime_knobs['max_staged_parts'])
    )
    planned_peak_extra_bytes = (
        published_budget_bytes
        + transient_stage_window_bytes
        + int(policy['backend_allocation_quantum_bytes'])
    )
    host_reserve_bytes = 0
    admission_required_free_bytes = planned_peak_extra_bytes
    enriched_host_snapshots: List[Dict[str, Any]] = []
    for snapshot in host_snapshots:
        total_bytes = parse_optional_int(snapshot.get('total_bytes')) or 0
        reserve_candidate_bytes = int(total_bytes * (float(policy['reserve_ratio_pct']) / 100.0))
        snapshot_host_reserve_bytes = clamp_int(
            reserve_candidate_bytes if reserve_candidate_bytes > 0 else int(policy['min_abs_reserve_bytes']),
            int(policy['min_abs_reserve_bytes']),
            int(policy['max_abs_reserve_bytes']),
        )
        snapshot_admission_required_free_bytes = planned_peak_extra_bytes + snapshot_host_reserve_bytes
        enriched_snapshot = dict(snapshot)
        enriched_snapshot.update({
            'host_reserve_bytes': snapshot_host_reserve_bytes,
            'admission_required_free_bytes': snapshot_admission_required_free_bytes,
            'backend_volume_size_limit_mb': None,
        })
        enriched_host_snapshots.append(enriched_snapshot)
        host_reserve_bytes = max(host_reserve_bytes, snapshot_host_reserve_bytes)
        admission_required_free_bytes = max(
            admission_required_free_bytes,
            snapshot_admission_required_free_bytes,
        )
    primary_host_snapshot = select_primary_host_snapshot(enriched_host_snapshots)
    profile_target_sec_bucket = derive_profile_target_sec_bucket(profile_target_sec)
    bucket_reset_policy = 'allowlisted_collection_reset' if bucket_name == 'tachyon-data' else 'floor_only'
    return {
        'capacity_model_version': LT2_CAPACITY_MODEL_VERSION,
        'capacity_compat_epoch': LT2_CAPACITY_COMPAT_EPOCH,
        'report_path': str(matrix_root / CAPACITY_PLAN_REPORT_NAME),
        'runtime_report_path': str(matrix_root / RUNTIME_CAPACITY_GUARD_REPORT_NAME),
        'runtime_samples_path': str(matrix_root / CAPACITY_RUNTIME_TIMESERIES_NAME),
        'verdict_report_path': str(matrix_root / CAPACITY_VERDICT_REPORT_NAME),
        'plan_fingerprint': {
            'capacity_model_version': LT2_CAPACITY_MODEL_VERSION,
            'capacity_compat_epoch': LT2_CAPACITY_COMPAT_EPOCH,
            'profile_scope': profile_scope,
            'mixed_read_pcts': mixed_read_pcts,
            'profile_target_sec_bucket': profile_target_sec_bucket,
            'pool_size_bytes': pool_size_bytes,
            'page_size_bytes': page_size_bytes,
            'lt_shm_ratio_pct': lt_shm_ratio_pct,
            'gt_shm_ratio_pct': gt_shm_ratio_pct,
            'effective_backend_budget_bytes': effective_backend_budget_bytes,
            'multipart_part_size_bytes': runtime_knobs['multipart_part_size_bytes'],
            'upload_parallelism': runtime_knobs['upload_parallelism'],
            'max_staged_parts': runtime_knobs['max_staged_parts'],
            'backpressure_high_pages': runtime_knobs['backpressure_high_pages'],
            'backpressure_low_pages': runtime_knobs['backpressure_low_pages'],
            'backend_allocation_quantum_bytes': policy['backend_allocation_quantum_bytes'],
            'bucket_name': bucket_name,
            'bucket_reset_policy': bucket_reset_policy,
        },
        'host_snapshot': primary_host_snapshot,
        'host_snapshots': enriched_host_snapshots,
        'host_snapshot_count': len(enriched_host_snapshots),
        'profile_target_sec_bucket': profile_target_sec_bucket,
        'selected_target_bytes': selected_target_bytes,
        'published_budget_bytes': published_budget_bytes,
        'transient_stage_window_bytes': transient_stage_window_bytes,
        'backend_allocation_quantum_bytes': int(policy['backend_allocation_quantum_bytes']),
        'planned_peak_extra_bytes': planned_peak_extra_bytes,
        'reserve_ratio_pct': float(policy['reserve_ratio_pct']),
        'reserve_ratio_source': policy['reserve_ratio_source'],
        'min_abs_reserve_bytes': int(policy['min_abs_reserve_bytes']),
        'min_abs_reserve_source': policy['min_abs_reserve_source'],
        'max_abs_reserve_bytes': int(policy['max_abs_reserve_bytes']),
        'max_abs_reserve_source': policy['max_abs_reserve_source'],
        'host_reserve_bytes': host_reserve_bytes,
        'admission_required_free_bytes': admission_required_free_bytes,
        'upload_parallelism': runtime_knobs['upload_parallelism'],
        'upload_parallelism_source': runtime_knobs['upload_parallelism_source'],
        'multipart_part_size_bytes': runtime_knobs['multipart_part_size_bytes'],
        'multipart_part_size_source': runtime_knobs['multipart_part_size_source'],
        'max_staged_parts': runtime_knobs['max_staged_parts'],
        'max_staged_parts_source': runtime_knobs['max_staged_parts_source'],
        'pool_total_pages': runtime_knobs['pool_total_pages'],
        'backpressure_high_pages': runtime_knobs['backpressure_high_pages'],
        'backpressure_high_pages_source': runtime_knobs['backpressure_high_pages_source'],
        'backpressure_low_pages': runtime_knobs['backpressure_low_pages'],
        'backpressure_low_pages_source': runtime_knobs['backpressure_low_pages_source'],
        'volume_dirs': [
            snapshot.get('volume_dir_realpath') or snapshot.get('volume_probe_path') or ''
            for snapshot in enriched_host_snapshots
        ],
        'bucket_name': bucket_name,
        'bucket_reset_policy': bucket_reset_policy,
    }


def update_capacity_plan_free_before_bytes(
    capacity_plan: Dict[str, Any],
    free_before_bytes: Optional[int],
    *,
    free_before_bytes_by_root: Optional[Dict[str, Optional[int]]] = None,
) -> None:
    host_snapshots = [dict(snapshot) for snapshot in (capacity_plan.get('host_snapshots') or [])]
    if not host_snapshots:
        host_snapshots = [dict(capacity_plan.get('host_snapshot') or {})]
    for snapshot in host_snapshots:
        total_bytes = parse_optional_int(snapshot.get('total_bytes')) or 0
        key = str(snapshot.get('volume_dir_realpath') or snapshot.get('volume_probe_path') or '')
        snapshot_free_before_bytes = free_before_bytes
        if free_before_bytes_by_root is not None and key:
            if key in free_before_bytes_by_root:
                snapshot_free_before_bytes = free_before_bytes_by_root.get(key)
        elif free_before_bytes_by_root is not None and len(host_snapshots) > 1:
            snapshot_free_before_bytes = snapshot.get('free_before_bytes')
        snapshot['free_before_bytes'] = snapshot_free_before_bytes
        snapshot['free_before_pct'] = (
            (float(snapshot_free_before_bytes) / float(total_bytes))
            if snapshot_free_before_bytes is not None and total_bytes > 0
            else None
        )
    capacity_plan['host_snapshots'] = host_snapshots
    capacity_plan['host_snapshot_count'] = len(host_snapshots)
    capacity_plan['host_snapshot'] = select_primary_host_snapshot(host_snapshots)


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


class LT2RuntimeCapacityWatcher(threading.Thread):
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
        threshold_source: str = '',
        guard_roots: Optional[Sequence[Dict[str, Any]]] = None,
        artifact_paths: Optional[Sequence[pathlib.Path]] = None,
        sample_free_bytes: Any = stat_path_free_bytes,
        sample_tree_bytes: Optional[Any] = None,
        sample_volume_stats: Optional[Any] = None,
        terminate_fn: Optional[Any] = None,
    ) -> None:
        super().__init__(daemon=True)
        self.matrix_root = matrix_root
        self.free_bytes_threshold = max(1, int(free_bytes_threshold))
        self.poll_interval_sec = max(0.1, float(poll_interval_sec))
        self.consecutive_breach_samples = max(1, int(consecutive_breach_samples))
        self.threshold_source = str(threshold_source or '')
        self.proc = proc
        self.stderr_fp = stderr_fp
        self.sample_free_bytes = sample_free_bytes
        self.sample_tree_bytes = stat_tree_size_bytes if sample_tree_bytes is None else sample_tree_bytes
        self.sample_volume_stats = sample_volume_stats
        self.terminate_fn = terminate_process_group if terminate_fn is None else terminate_fn
        self.stop_event = threading.Event()
        self.output_path = matrix_root / RUNTIME_CAPACITY_GUARD_REPORT_NAME
        self.runtime_samples_path = matrix_root / CAPACITY_RUNTIME_TIMESERIES_NAME
        self._lock = threading.Lock()
        self._terminate_requested = False
        self.runtime_samples_path.write_text('', encoding='utf-8')
        self.guard_roots = self._normalize_guard_roots(
            guard_roots=guard_roots,
            volume_dir=volume_dir,
            free_bytes_threshold=self.free_bytes_threshold,
        )
        self.artifact_roots = self._normalize_artifact_roots(artifact_paths=artifact_paths)
        primary_root = self._select_primary_root(self.guard_roots)
        aggregate_snapshot = self._summarize_roots(self.guard_roots)
        artifact_snapshot = self._summarize_artifact_roots(self.artifact_roots)
        adjusted_initial_free_bytes = aggregate_snapshot.get('aggregate_free_bytes')
        if adjusted_initial_free_bytes is not None:
            adjusted_initial_free_bytes += artifact_snapshot.get('same_fs_growth_bytes', 0)
        self._report: Dict[str, Any] = {
            'status': 'armed' if self.guard_roots else 'volume_dir_missing',
            'armed': 1 if self.guard_roots else 0,
            'tripped': 0,
            'volume_dir': primary_root.get('volume_dir', ''),
            'volume_dirs': [root.get('volume_dir', '') for root in self.guard_roots],
            'root_count': len(self.guard_roots),
            'root_reports': [dict(root) for root in self.guard_roots],
            'threshold_free_bytes': primary_root.get('threshold_free_bytes'),
            'threshold_source': self.threshold_source,
            'poll_interval_sec': self.poll_interval_sec,
            'consecutive_breach_samples': self.consecutive_breach_samples,
            'sample_count': 0,
            'breach_streak': 0,
            'last_free_bytes': primary_root.get('last_free_bytes'),
            'last_free_pct': primary_root.get('last_free_pct'),
            'total_bytes': primary_root.get('total_bytes'),
            'min_free_bytes': primary_root.get('min_free_bytes'),
            'min_free_pct': primary_root.get('min_free_pct'),
            'initial_free_bytes': primary_root.get('initial_free_bytes'),
            'peak_drop_bytes': 0,
            'aggregate_free_bytes': aggregate_snapshot.get('aggregate_free_bytes'),
            'aggregate_total_bytes': aggregate_snapshot.get('aggregate_total_bytes'),
            'aggregate_free_pct': aggregate_snapshot.get('aggregate_free_pct'),
            'aggregate_peak_drop_bytes': aggregate_snapshot.get('aggregate_peak_drop_bytes'),
            'artifact_root_reports': [dict(root) for root in self.artifact_roots],
            'artifact_same_fs_growth_bytes': artifact_snapshot.get('same_fs_growth_bytes'),
            'artifact_same_fs_peak_growth_bytes': artifact_snapshot.get('same_fs_peak_growth_bytes'),
            'artifact_adjusted_initial_free_bytes': adjusted_initial_free_bytes,
            'artifact_adjusted_last_free_bytes': adjusted_initial_free_bytes,
            'artifact_adjusted_min_free_bytes': adjusted_initial_free_bytes,
            'artifact_adjusted_peak_drop_bytes': 0,
            'tripped_root_paths': [],
            'runtime_safe': 1 if self.guard_roots else 0,
            'last_sample_epoch': None,
            'last_sample_utc': '',
            'reason': '',
            'samples_path': str(self.runtime_samples_path),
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

    def _normalize_guard_roots(
        self,
        *,
        guard_roots: Optional[Sequence[Dict[str, Any]]],
        volume_dir: Optional[pathlib.Path],
        free_bytes_threshold: int,
    ) -> List[Dict[str, Any]]:
        roots: List[Dict[str, Any]] = []
        if guard_roots is not None:
            for raw_root in guard_roots:
                root = dict(raw_root)
                volume_dir_text = str(root.get('volume_dir') or '')
                probe_path_text = str(root.get('probe_path') or volume_dir_text)
                root['volume_dir'] = volume_dir_text
                root['probe_path'] = probe_path_text
                root['threshold_free_bytes'] = max(
                    1,
                    int(parse_optional_int(root.get('threshold_free_bytes')) or free_bytes_threshold),
                )
                root['st_dev'] = parse_optional_int(root.get('st_dev'))
                root['host_reserve_bytes'] = parse_optional_int(root.get('host_reserve_bytes'))
                root['last_free_bytes'] = parse_optional_int(root.get('last_free_bytes'))
                root['last_free_pct'] = parse_optional_float(root.get('last_free_pct'))
                root['total_bytes'] = parse_optional_int(root.get('total_bytes'))
                root['min_free_bytes'] = parse_optional_int(root.get('min_free_bytes'))
                root['min_free_pct'] = parse_optional_float(root.get('min_free_pct'))
                root['initial_free_bytes'] = parse_optional_int(root.get('initial_free_bytes'))
                root['peak_drop_bytes'] = parse_optional_int(root.get('peak_drop_bytes')) or 0
                root['breach_streak'] = int(root.get('breach_streak') or 0)
                roots.append(root)
        elif volume_dir is not None:
            probe_path = resolve_capacity_probe_path(volume_dir) or volume_dir
            roots.append({
                'volume_dir': str(volume_dir),
                'probe_path': str(probe_path),
                'threshold_free_bytes': free_bytes_threshold,
                'st_dev': parse_optional_int(stat_path_capacity(probe_path).get('st_dev')),
                'host_reserve_bytes': free_bytes_threshold,
                'last_free_bytes': None,
                'last_free_pct': None,
                'total_bytes': None,
                'min_free_bytes': None,
                'min_free_pct': None,
                'initial_free_bytes': None,
                'peak_drop_bytes': 0,
                'breach_streak': 0,
            })
        if self.sample_volume_stats is not None:
            for root in roots:
                stats = self._read_root_stats(root)
                root['last_free_bytes'] = stats.get('free_bytes')
                root['last_free_pct'] = stats.get('free_pct')
                root['total_bytes'] = stats.get('total_bytes')
                root['min_free_bytes'] = stats.get('free_bytes')
                root['min_free_pct'] = stats.get('free_pct')
                root['initial_free_bytes'] = stats.get('free_bytes')
        return roots

    def _normalize_artifact_roots(
        self,
        *,
        artifact_paths: Optional[Sequence[pathlib.Path]],
    ) -> List[Dict[str, Any]]:
        candidates = list(artifact_paths) if artifact_paths is not None else [self.matrix_root]
        guard_st_devs = {
            int(st_dev)
            for st_dev in (
                parse_optional_int(root.get('st_dev'))
                for root in self.guard_roots
            )
            if st_dev is not None
        }
        roots: List[Dict[str, Any]] = []
        for candidate in candidates:
            capacity = stat_path_capacity(candidate)
            st_dev = parse_optional_int(capacity.get('st_dev'))
            same_filesystem = 1 if st_dev is not None and st_dev in guard_st_devs else 0
            initial_bytes = self.sample_tree_bytes(candidate) if same_filesystem else 0
            roots.append({
                'path': str(candidate),
                'st_dev': st_dev,
                'same_filesystem': same_filesystem,
                'initial_bytes': initial_bytes,
                'last_bytes': initial_bytes,
                'growth_bytes': 0,
                'peak_growth_bytes': 0,
            })
        return roots

    def _read_root_stats(self, root: Dict[str, Any]) -> Dict[str, Any]:
        probe_path = pathlib.Path(str(root.get('probe_path') or root.get('volume_dir') or ''))
        if self.sample_volume_stats is not None:
            snapshot = self.sample_volume_stats(probe_path)
            if isinstance(snapshot, dict):
                return {
                    'free_bytes': snapshot.get('free_bytes'),
                    'total_bytes': snapshot.get('total_bytes'),
                    'free_pct': snapshot.get('free_pct'),
                }
        free_bytes = self.sample_free_bytes(probe_path)
        return {
            'free_bytes': free_bytes,
            'total_bytes': None,
            'free_pct': None,
        }

    def _select_primary_root(self, roots: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
        if not roots:
            return {
                'volume_dir': '',
                'threshold_free_bytes': None,
                'host_reserve_bytes': None,
                'last_free_bytes': None,
                'last_free_pct': None,
                'min_free_bytes': None,
                'min_free_pct': None,
                'initial_free_bytes': None,
                'total_bytes': None,
            }

        def sort_key(root: Dict[str, Any]) -> tuple[float, str]:
            last_free_bytes = parse_optional_int(root.get('last_free_bytes'))
            threshold_free_bytes = parse_optional_int(root.get('threshold_free_bytes')) or 0
            if last_free_bytes is None:
                margin = float('inf')
            else:
                margin = float(last_free_bytes - threshold_free_bytes)
            return (margin, str(root.get('volume_dir') or ''))

        return dict(min(roots, key=sort_key))

    def _summarize_roots(self, roots: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
        aggregate_free_bytes = 0
        aggregate_total_bytes = 0
        aggregate_peak_drop_bytes = 0
        any_free = False
        any_total = False
        for root in roots:
            free_bytes = parse_optional_int(root.get('last_free_bytes'))
            total_bytes = parse_optional_int(root.get('total_bytes'))
            peak_drop_bytes = parse_optional_int(root.get('peak_drop_bytes')) or 0
            if free_bytes is not None:
                aggregate_free_bytes += free_bytes
                any_free = True
            if total_bytes is not None:
                aggregate_total_bytes += total_bytes
                any_total = True
            aggregate_peak_drop_bytes += peak_drop_bytes
        aggregate_free_pct = None
        if any_free and any_total and aggregate_total_bytes > 0:
            aggregate_free_pct = aggregate_free_bytes / aggregate_total_bytes
        return {
            'aggregate_free_bytes': aggregate_free_bytes if any_free else None,
            'aggregate_total_bytes': aggregate_total_bytes if any_total else None,
            'aggregate_free_pct': aggregate_free_pct,
            'aggregate_peak_drop_bytes': aggregate_peak_drop_bytes,
        }

    def _summarize_artifact_roots(self, roots: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
        same_fs_growth_bytes = 0
        same_fs_peak_growth_bytes = 0
        for root in roots:
            if int(root.get('same_filesystem') or 0) != 1:
                continue
            same_fs_growth_bytes += int(parse_optional_int(root.get('growth_bytes')) or 0)
            same_fs_peak_growth_bytes += int(parse_optional_int(root.get('peak_growth_bytes')) or 0)
        return {
            'same_fs_growth_bytes': same_fs_growth_bytes,
            'same_fs_peak_growth_bytes': same_fs_peak_growth_bytes,
        }

    def _sample_artifact_roots(self, previous_roots: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
        sampled: List[Dict[str, Any]] = []
        for previous_root in previous_roots:
            current_root = dict(previous_root)
            if int(current_root.get('same_filesystem') or 0) == 1:
                current_bytes = int(self.sample_tree_bytes(pathlib.Path(str(current_root.get('path') or self.matrix_root))))
                initial_bytes = int(parse_optional_int(current_root.get('initial_bytes')) or 0)
                growth_bytes = max(0, current_bytes - initial_bytes)
                peak_growth_bytes = max(
                    int(parse_optional_int(current_root.get('peak_growth_bytes')) or 0),
                    growth_bytes,
                )
                current_root.update({
                    'last_bytes': current_bytes,
                    'growth_bytes': growth_bytes,
                    'peak_growth_bytes': peak_growth_bytes,
                })
            sampled.append(current_root)
        return sampled

    def _append_runtime_sample(self, sample: Dict[str, Any]) -> None:
        with self.runtime_samples_path.open('a', encoding='utf-8') as fp:
            fp.write(json_dumps(sample) + '\n')

    def sample_once(self) -> Dict[str, Any]:
        sample_epoch = time.time()
        tripped = 0
        status = 'armed' if self.guard_roots else 'volume_dir_missing'
        reason = ''
        previous = self.snapshot()
        previous_roots = {
            str(root.get('volume_dir') or ''): dict(root)
            for root in (previous.get('root_reports') or [])
        }
        previous_artifact_roots = [
            dict(root)
            for root in (previous.get('artifact_root_reports') or self.artifact_roots)
        ]
        root_reports: List[Dict[str, Any]] = []
        tripped_root_paths: List[str] = []
        for root in self.guard_roots:
            current_root = dict(root)
            previous_root = previous_roots.get(str(current_root.get('volume_dir') or ''), {})
            stats = self._read_root_stats(current_root)
            free_bytes = parse_optional_int(stats.get('free_bytes'))
            total_bytes = parse_optional_int(stats.get('total_bytes'))
            free_pct = parse_optional_float(stats.get('free_pct'))
            breach_streak = int(previous_root.get('breach_streak') or 0)
            threshold_free_bytes = parse_optional_int(current_root.get('threshold_free_bytes')) or self.free_bytes_threshold
            if free_bytes is not None and free_bytes < threshold_free_bytes:
                breach_streak += 1
            else:
                breach_streak = 0
            initial_free_bytes = parse_optional_int(previous_root.get('initial_free_bytes'))
            if initial_free_bytes is None and free_bytes is not None:
                initial_free_bytes = free_bytes
            min_free_bytes = parse_optional_int(previous_root.get('min_free_bytes'))
            if free_bytes is not None:
                if min_free_bytes is None or free_bytes < min_free_bytes:
                    min_free_bytes = free_bytes
            min_free_pct = parse_optional_float(previous_root.get('min_free_pct'))
            if free_pct is not None:
                if min_free_pct is None or float(free_pct) < float(min_free_pct):
                    min_free_pct = float(free_pct)
            peak_drop_bytes = parse_optional_int(previous_root.get('peak_drop_bytes')) or 0
            if initial_free_bytes is not None and min_free_bytes is not None:
                peak_drop_bytes = max(
                    peak_drop_bytes,
                    max(0, int(initial_free_bytes) - int(min_free_bytes)),
                )
            root_tripped = 1 if breach_streak >= self.consecutive_breach_samples else 0
            if root_tripped:
                tripped = 1
                tripped_root_paths.append(str(current_root.get('volume_dir') or ''))
            current_root.update({
                'last_free_bytes': free_bytes,
                'last_free_pct': free_pct,
                'total_bytes': total_bytes if total_bytes is not None else previous_root.get('total_bytes'),
                'min_free_bytes': min_free_bytes,
                'min_free_pct': min_free_pct,
                'initial_free_bytes': initial_free_bytes,
                'peak_drop_bytes': peak_drop_bytes,
                'breach_streak': breach_streak,
                'tripped': root_tripped,
            })
            root_reports.append(current_root)
        primary_root = self._select_primary_root(root_reports)
        aggregate_snapshot = self._summarize_roots(root_reports)
        artifact_root_reports = self._sample_artifact_roots(previous_artifact_roots)
        artifact_snapshot = self._summarize_artifact_roots(artifact_root_reports)
        adjusted_free_bytes = aggregate_snapshot.get('aggregate_free_bytes')
        if adjusted_free_bytes is not None:
            adjusted_free_bytes = int(adjusted_free_bytes) + int(artifact_snapshot.get('same_fs_growth_bytes') or 0)
        adjusted_initial_free_bytes = parse_optional_int(previous.get('artifact_adjusted_initial_free_bytes'))
        if adjusted_initial_free_bytes is None and adjusted_free_bytes is not None:
            adjusted_initial_free_bytes = adjusted_free_bytes
        adjusted_min_free_bytes = parse_optional_int(previous.get('artifact_adjusted_min_free_bytes'))
        if adjusted_free_bytes is not None:
            if adjusted_min_free_bytes is None or adjusted_free_bytes < adjusted_min_free_bytes:
                adjusted_min_free_bytes = adjusted_free_bytes
        adjusted_peak_drop_bytes = parse_optional_int(previous.get('artifact_adjusted_peak_drop_bytes')) or 0
        if adjusted_initial_free_bytes is not None and adjusted_min_free_bytes is not None:
            adjusted_peak_drop_bytes = max(
                adjusted_peak_drop_bytes,
                max(0, int(adjusted_initial_free_bytes) - int(adjusted_min_free_bytes)),
            )
        breach_streak = max((int(root.get('breach_streak') or 0) for root in root_reports), default=0)
        if tripped:
            status = 'tripped'
            reason = (
                'runtime_capacity_breach:'
                f" root={primary_root.get('volume_dir', '')}"
                f" free_bytes={primary_root.get('last_free_bytes')}"
                f" threshold={primary_root.get('threshold_free_bytes')}"
                f' consecutive_samples={breach_streak}'
            )
        sample_record = {
            'sample_epoch': round(sample_epoch, 3),
            'sample_utc': utc_iso(sample_epoch),
            'free_bytes': aggregate_snapshot.get('aggregate_free_bytes'),
            'total_bytes': aggregate_snapshot.get('aggregate_total_bytes'),
            'free_pct': aggregate_snapshot.get('aggregate_free_pct'),
            'artifact_same_fs_growth_bytes': artifact_snapshot.get('same_fs_growth_bytes'),
            'artifact_same_fs_peak_growth_bytes': artifact_snapshot.get('same_fs_peak_growth_bytes'),
            'artifact_adjusted_free_bytes': adjusted_free_bytes,
            'artifact_adjusted_peak_drop_bytes': adjusted_peak_drop_bytes,
            'host_reserve_bytes': sum(
                int(parse_optional_int(root.get('threshold_free_bytes')) or 0)
                for root in root_reports
            ),
            'breach': 1 if tripped_root_paths else 0,
            'breach_streak': breach_streak,
            'bottleneck_volume_dir': primary_root.get('volume_dir'),
            'bottleneck_free_bytes': primary_root.get('last_free_bytes'),
            'bottleneck_threshold_free_bytes': primary_root.get('threshold_free_bytes'),
            'tripped_root_paths': tripped_root_paths,
            'roots': [
                {
                    'volume_dir': root.get('volume_dir'),
                    'probe_path': root.get('probe_path'),
                    'threshold_free_bytes': root.get('threshold_free_bytes'),
                    'free_bytes': root.get('last_free_bytes'),
                    'total_bytes': root.get('total_bytes'),
                    'free_pct': root.get('last_free_pct'),
                    'breach': root.get('tripped'),
                    'breach_streak': root.get('breach_streak'),
                }
                for root in root_reports
            ],
        }
        self._append_runtime_sample(sample_record)
        report = self._update_report(
            status=status,
            tripped=tripped,
            sample_count=int(previous.get('sample_count') or 0) + 1,
            breach_streak=breach_streak,
            volume_dir=primary_root.get('volume_dir', ''),
            volume_dirs=[root.get('volume_dir', '') for root in root_reports],
            root_count=len(root_reports),
            root_reports=root_reports,
            artifact_root_reports=artifact_root_reports,
            artifact_same_fs_growth_bytes=artifact_snapshot.get('same_fs_growth_bytes'),
            artifact_same_fs_peak_growth_bytes=artifact_snapshot.get('same_fs_peak_growth_bytes'),
            artifact_adjusted_initial_free_bytes=adjusted_initial_free_bytes,
            artifact_adjusted_last_free_bytes=adjusted_free_bytes,
            artifact_adjusted_min_free_bytes=adjusted_min_free_bytes,
            artifact_adjusted_peak_drop_bytes=adjusted_peak_drop_bytes,
            threshold_free_bytes=primary_root.get('threshold_free_bytes'),
            host_reserve_bytes=primary_root.get('host_reserve_bytes'),
            last_free_bytes=primary_root.get('last_free_bytes'),
            last_free_pct=primary_root.get('last_free_pct'),
            total_bytes=primary_root.get('total_bytes'),
            min_free_bytes=primary_root.get('min_free_bytes'),
            min_free_pct=primary_root.get('min_free_pct'),
            initial_free_bytes=primary_root.get('initial_free_bytes'),
            peak_drop_bytes=aggregate_snapshot.get('aggregate_peak_drop_bytes'),
            aggregate_free_bytes=aggregate_snapshot.get('aggregate_free_bytes'),
            aggregate_total_bytes=aggregate_snapshot.get('aggregate_total_bytes'),
            aggregate_free_pct=aggregate_snapshot.get('aggregate_free_pct'),
            aggregate_peak_drop_bytes=aggregate_snapshot.get('aggregate_peak_drop_bytes'),
            tripped_root_paths=tripped_root_paths,
            runtime_safe=0 if tripped else 1,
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
        if not self.guard_roots:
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
    capacity_plan: Dict[str, Any],
) -> Dict[str, Any]:
    threshold = parse_optional_int(
        env.get('LT2_RUNTIME_GUARD_MIN_FREE_BYTES')
        or env.get('LONGTEST_RUNTIME_GUARD_MIN_FREE_BYTES')
        or env.get('TACHYON_RUNTIME_GUARD_MIN_FREE_BYTES')
    )
    poll_interval_sec = parse_optional_float(
        env.get('LT2_RUNTIME_GUARD_POLL_INTERVAL_SEC')
        or env.get('LONGTEST_RUNTIME_GUARD_POLL_INTERVAL_SEC')
        or env.get('TACHYON_RUNTIME_GUARD_POLL_INTERVAL_SEC')
    )
    consecutive_breach_samples = parse_optional_int(
        env.get('LT2_RUNTIME_GUARD_CONSECUTIVE_BREACH_SAMPLES')
        or env.get('LONGTEST_RUNTIME_GUARD_CONSECUTIVE_BREACH_SAMPLES')
        or env.get('TACHYON_RUNTIME_GUARD_CONSECUTIVE_BREACH_SAMPLES')
    )
    host_reserve_bytes = int(capacity_plan.get('host_reserve_bytes') or 0)
    threshold_source = 'capacity_plan'
    effective_threshold = max(
        1,
        int(threshold if threshold is not None and threshold > 0 else host_reserve_bytes),
    )
    if threshold is not None and threshold > 0:
        threshold_source = 'env'
    effective_poll_interval_sec = max(
        0.1,
        float(poll_interval_sec if poll_interval_sec is not None and poll_interval_sec > 0 else DEFAULT_LT2_RUNTIME_GUARD_POLL_INTERVAL_SEC),
    )
    effective_consecutive_samples = max(
        1,
        int(
            consecutive_breach_samples
            if consecutive_breach_samples is not None and consecutive_breach_samples > 0
            else DEFAULT_LT2_RUNTIME_GUARD_CONSECUTIVE_BREACH_SAMPLES
        ),
    )
    host_snapshots = [dict(snapshot) for snapshot in (capacity_plan.get('host_snapshots') or [])]
    if not host_snapshots and volume_dir is not None:
        host_snapshots = [dict(capacity_plan.get('host_snapshot') or {})]
    guard_roots: List[Dict[str, Any]] = []
    for snapshot in host_snapshots:
        volume_dir_realpath = str(snapshot.get('volume_dir_realpath') or '')
        probe_path = str(snapshot.get('volume_probe_path') or volume_dir_realpath)
        if not volume_dir_realpath and volume_dir is not None:
            volume_dir_realpath = str(volume_dir)
        if not volume_dir_realpath:
            continue
        root_threshold = (
            effective_threshold
            if threshold is not None and threshold > 0
            else int(parse_optional_int(snapshot.get('host_reserve_bytes')) or host_reserve_bytes)
        )
        guard_roots.append({
            'volume_dir': volume_dir_realpath,
            'probe_path': probe_path,
            'threshold_free_bytes': max(1, root_threshold),
            'st_dev': parse_optional_int(snapshot.get('st_dev')),
            'host_reserve_bytes': parse_optional_int(snapshot.get('host_reserve_bytes')) or host_reserve_bytes,
            'total_bytes': snapshot.get('total_bytes'),
            'last_free_bytes': snapshot.get('free_before_bytes'),
            'last_free_pct': snapshot.get('free_before_pct'),
            'min_free_bytes': snapshot.get('free_before_bytes'),
            'min_free_pct': snapshot.get('free_before_pct'),
            'initial_free_bytes': snapshot.get('free_before_bytes'),
            'peak_drop_bytes': 0,
            'breach_streak': 0,
        })
    primary_root = select_primary_host_snapshot(host_snapshots) if host_snapshots else capture_filesystem_identity(volume_dir)
    primary_guard_root = next(
        (
            root for root in guard_roots
            if str(root.get('volume_dir') or '') == str(primary_root.get('volume_dir_realpath') or '')
        ),
        guard_roots[0] if guard_roots else {},
    )
    status = 'armed' if guard_roots else 'volume_dir_missing'
    reason = ''
    if not guard_roots:
        reason = 'runtime_guard_unavailable: runtime_root_missing'
    aggregate_free_bytes = None
    aggregate_total_bytes = None
    if guard_roots:
        free_values = [parse_optional_int(root.get('last_free_bytes')) for root in guard_roots]
        total_values = [parse_optional_int(root.get('total_bytes')) for root in guard_roots]
        if any(value is not None for value in free_values):
            aggregate_free_bytes = sum(int(value or 0) for value in free_values)
        if any(value is not None for value in total_values):
            aggregate_total_bytes = sum(int(value or 0) for value in total_values)
    aggregate_free_pct = None
    if aggregate_free_bytes is not None and aggregate_total_bytes not in (None, 0):
        aggregate_free_pct = aggregate_free_bytes / aggregate_total_bytes
    return {
        'status': status,
        'armed': 1 if guard_roots else 0,
        'tripped': 0,
        'report_path': str(matrix_root / RUNTIME_CAPACITY_GUARD_REPORT_NAME),
        'samples_path': str(matrix_root / CAPACITY_RUNTIME_TIMESERIES_NAME),
        'volume_dir': str(primary_root.get('volume_dir_realpath') or ''),
        'volume_dirs': [root.get('volume_dir', '') for root in guard_roots],
        'root_count': len(guard_roots),
        'root_reports': guard_roots,
        'threshold_free_bytes': primary_guard_root.get('threshold_free_bytes'),
        'threshold_source': threshold_source,
        'host_reserve_bytes': host_reserve_bytes,
        'total_bytes': primary_root.get('total_bytes'),
        'poll_interval_sec': effective_poll_interval_sec,
        'consecutive_breach_samples': effective_consecutive_samples,
        'breach_streak': 0,
        'last_free_bytes': primary_root.get('free_before_bytes'),
        'last_free_pct': primary_root.get('free_before_pct'),
        'min_free_bytes': primary_root.get('free_before_bytes'),
        'min_free_pct': primary_root.get('free_before_pct'),
        'initial_free_bytes': primary_root.get('free_before_bytes'),
        'peak_drop_bytes': 0,
        'aggregate_free_bytes': aggregate_free_bytes,
        'aggregate_total_bytes': aggregate_total_bytes,
        'aggregate_free_pct': aggregate_free_pct,
        'aggregate_peak_drop_bytes': 0,
        'tripped_root_paths': [],
        'runtime_safe': 1 if guard_roots else 0,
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


def evidence_missing_items_set(row: Dict[str, Any]) -> set[str]:
    raw = str(row.get('decision_evidence_missing_items') or '').strip()
    if not raw:
        return set()
    return {
        token.strip().lower()
        for token in raw.split(',')
        if token.strip()
    }


def scan_pressure_authority_terminal_open_after_sample(run_dir: pathlib.Path) -> int:
    worker_log = run_dir / 'single_session_worker.log'
    if not worker_log.is_file():
        return 0

    try:
        lines = worker_log.read_text(encoding='utf-8', errors='replace').splitlines()
    except OSError:
        return 0

    last_bench_idx = -1
    for idx, line in enumerate(lines):
        if 'bench_q3_v1' in line:
            last_bench_idx = idx
    if last_bench_idx < 0:
        return 0

    saw_terminal_open = False
    saw_notify_open = False
    for line in lines[last_bench_idx + 1:]:
        if PRESSURE_ENTER_THROTTLED_RE.search(line):
            return 0
        if PRESSURE_TERMINAL_OPEN_RE.search(line):
            saw_terminal_open = True
        if PRESSURE_NOTIFY_OPEN_RE.search(line):
            saw_notify_open = True
    return 1 if saw_terminal_open and saw_notify_open else 0


def has_conflicting_bench_failure_provenance(row: Dict[str, Any]) -> bool:
    failure_class = str(row.get('original_failure_class') or '').strip().upper()
    failure_stage = str(row.get('original_failure_stage') or '').strip().lower()
    failure_rc = parse_optional_int(row.get('original_failure_rc'))
    if failure_class != 'CASE_FAIL':
        return False
    if failure_stage != 'single_session_bench':
        return False
    if failure_rc is None or failure_rc == 0:
        return False
    return True


def list_concrete_bench_failure_profiles(profile_rows: Sequence[Dict[str, Any]]) -> List[str]:
    conflicts: List[str] = []
    for row in profile_rows:
        if not has_conflicting_bench_failure_provenance(row):
            continue
        profile = str(row.get('profile') or 'unknown_profile')
        failure_rc = str(row.get('original_failure_rc') or 'NA')
        conflicts.append(f'{profile}:single_session_bench_case_fail(rc={failure_rc})')
    return conflicts


def pressure_evidence_override_applicable(row: Dict[str, Any]) -> bool:
    if str(row.get('ws_scope') or '').strip() != '>SHM':
        return False
    if not profile_has_decision(row):
        return False
    if has_conflicting_bench_failure_provenance(row):
        return False
    sample_count = parse_optional_int(row.get('mechanism_sample_count'))
    if sample_count is None or sample_count <= 0:
        return False

    evidence_status = str(row.get('decision_evidence_status') or '').strip().upper()
    if evidence_status == 'COMPLETE':
        return False

    missing_items = evidence_missing_items_set(row)
    if not missing_items or not missing_items.issubset({'bench', 'tail_latency'}):
        return False

    metrics = pressure_row_metrics(row)
    for key in PRESSURE_REQUIRED_NUMERIC_KEYS:
        value = metrics.get(key)
        if value is None or value < 0:
            return False

    gate_state = str(row.get('mechanism_last_gate_state') or '').strip().upper()
    if not gate_state or gate_state in {'NA', 'UNKNOWN'}:
        return False

    gate_throttled_count = int(metrics['pool_gate_throttled_count'] or 0)
    enter_total = int(metrics['mechanism_backpressure_enter_throttled_total_max'] or 0)
    exit_total = int(metrics['mechanism_backpressure_exit_throttled_total_max'] or 0)
    wait_wakeup_total = int(metrics['mechanism_backpressure_wait_wakeup_total_max'] or 0)
    wait_timeout_total = int(metrics['mechanism_backpressure_wait_timeout_total_max'] or 0)
    queue_pending_max = int(metrics['mechanism_queue_pending_max'] or 0)
    queue_inflight_max = int(metrics['mechanism_queue_inflight_max'] or 0)
    metadata_present = any(
        str(row.get(field) or '').strip()
        for field in (
            'original_failure_class',
            'original_failure_stage',
            'original_failure_signature',
        )
    )

    throttled_seen = gate_throttled_count > 0 or enter_total > 0
    if not throttled_seen:
        return False
    if gate_throttled_count > 0 and enter_total == 0:
        return False
    if enter_total > 0 and gate_throttled_count == 0:
        return False

    queue_or_wait_signal = (
        queue_pending_max > 0
        or queue_inflight_max > 0
        or wait_wakeup_total > 0
        or wait_timeout_total > 0
    )
    if not queue_or_wait_signal:
        return False

    if wait_timeout_total > 0:
        return metadata_present

    if metadata_present and exit_total == 0 and gate_state == 'THROTTLED':
        return True

    return exit_total > 0 and gate_state == 'OPEN'


def recommendation_ready(row: Dict[str, Any]) -> bool:
    if has_conflicting_bench_failure_provenance(row):
        return False
    evidence_ready = profile_evidence_complete(row) or pressure_evidence_override_applicable(row)
    if not profile_has_decision(row) or not evidence_ready:
        return False
    recommendation = str(row.get('recommendation') or '').strip().upper()
    return recommendation in {'COMPLETED', 'READY', 'PASS'}


def correctness_clean(row: Dict[str, Any]) -> bool:
    evidence_ready = profile_evidence_complete(row) or pressure_evidence_override_applicable(row)
    if not profile_has_decision(row) or not evidence_ready:
        return False
    summary = (row.get('bench_correctness_summary') or '').lower()
    if summary in {'missing_decision', 'missing_status_and_decision', 'insufficient_evidence'}:
        if summary == 'insufficient_evidence' and pressure_evidence_override_applicable(row):
            return True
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
    evidence_ready = evidence_status == 'COMPLETE' or pressure_evidence_override_applicable(row)
    if not evidence_ready or sample_count is None or sample_count <= 0:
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


PRESSURE_REQUIRED_NUMERIC_KEYS = (
    'pool_gate_throttled_count',
    'mechanism_backpressure_enter_throttled_total_max',
    'mechanism_backpressure_exit_throttled_total_max',
    'mechanism_backpressure_wait_wakeup_total_max',
    'mechanism_backpressure_wait_timeout_total_max',
    'mechanism_queue_pending_max',
    'mechanism_queue_inflight_max',
)


def pressure_row_metrics(row: Dict[str, Any]) -> Dict[str, Optional[int]]:
    return {
        key: parse_optional_int(row.get(key))
        for key in PRESSURE_REQUIRED_NUMERIC_KEYS
    }


def classify_pressure_liveness_row(row: Dict[str, Any]) -> tuple[str, str, str, Dict[str, Optional[int]]]:
    profile = str(row.get('profile') or 'unknown_profile')
    ws_scope = str(row.get('ws_scope') or '')
    metrics = pressure_row_metrics(row)
    gate_state = str(row.get('mechanism_last_gate_state') or '').strip().upper()

    if not profile_has_decision(row):
        return 'incomplete_evidence', f'{profile}:pressure_evidence_incomplete(decision_present=0)', 'UNKNOWN', metrics
    evidence_ready = profile_evidence_complete(row) or pressure_evidence_override_applicable(row)
    if not evidence_ready:
        evidence_status = str(row.get('decision_evidence_status') or '').strip().upper() or 'MISSING'
        return 'incomplete_evidence', (
            f'{profile}:pressure_evidence_incomplete(decision_evidence_status={evidence_status})'
        ), 'UNKNOWN', metrics

    missing: List[str] = []
    for key in PRESSURE_REQUIRED_NUMERIC_KEYS:
        value = metrics.get(key)
        if value is None or value < 0:
            missing.append(f'{key}={row.get(key, "")}')
    if not gate_state or gate_state in {'NA', 'UNKNOWN'}:
        missing.append(f'mechanism_last_gate_state={gate_state or "MISSING"}')
    if missing:
        return 'incomplete_evidence', f'{profile}:pressure_evidence_incomplete({";".join(missing)})', 'UNKNOWN', metrics

    gate_throttled_count = int(metrics['pool_gate_throttled_count'] or 0)
    enter_total = int(metrics['mechanism_backpressure_enter_throttled_total_max'] or 0)
    exit_total = int(metrics['mechanism_backpressure_exit_throttled_total_max'] or 0)
    wait_wakeup_total = int(metrics['mechanism_backpressure_wait_wakeup_total_max'] or 0)
    wait_timeout_total = int(metrics['mechanism_backpressure_wait_timeout_total_max'] or 0)
    queue_pending_max = int(metrics['mechanism_queue_pending_max'] or 0)
    queue_inflight_max = int(metrics['mechanism_queue_inflight_max'] or 0)
    authority_terminal_open_after_sample = parse_optional_int(row.get('pressure_authority_terminal_open_after_sample')) == 1
    original_failure = extract_original_failure_metadata(row)
    metadata_present = any(
        original_failure.get(field, '').strip()
        for field in (
            'original_failure_class',
            'original_failure_stage',
            'original_failure_signature',
        )
    )

    if exit_total > enter_total:
        return 'regressed', (
            f'{profile}:backpressure_exit_gt_enter(exit_total={exit_total};enter_total={enter_total})'
        ), 'UNBOUNDED', metrics

    throttled_seen = gate_throttled_count > 0 or enter_total > 0
    queue_signal_seen = queue_pending_max > 0 or queue_inflight_max > 0
    wait_timeout_seen = wait_timeout_total > 0

    if gate_throttled_count > 0 and enter_total == 0:
        return 'regressed', (
            f'{profile}:throttled_samples_without_enter_counter('
            f'pool_gate_throttled_count={gate_throttled_count};enter_total={enter_total})'
        ), 'UNBOUNDED', metrics
    if enter_total > 0 and gate_throttled_count == 0:
        return 'regressed', (
            f'{profile}:enter_counter_without_throttled_samples('
            f'pool_gate_throttled_count={gate_throttled_count};enter_total={enter_total})'
        ), 'UNBOUNDED', metrics

    if ws_scope == '>SHM' and not throttled_seen:
        return 'regressed', f'{profile}:no_throttled_pressure_signal(ws_scope=>SHM)', 'UNBOUNDED', metrics

    if throttled_seen and not queue_signal_seen and not wait_timeout_seen and wait_wakeup_total <= 0:
        return 'regressed', (
            f'{profile}:throttled_without_queue_or_wait_signal('
            f'queue_pending_max={queue_pending_max};queue_inflight_max={queue_inflight_max};'
            f'wait_wakeup_total={wait_wakeup_total};wait_timeout_total={wait_timeout_total})'
        ), 'UNBOUNDED', metrics

    if wait_timeout_seen:
        if not metadata_present:
            return 'regressed', (
                f'{profile}:missing_original_failure_metadata_for_wait_timeout('
                f'wait_timeout_total={wait_timeout_total})'
            ), 'EXPLICIT_FAIL', metrics
        return 'ok', 'ok', 'EXPLICIT_FAIL', metrics

    if throttled_seen:
        if exit_total <= 0 and gate_state == 'THROTTLED' and metadata_present:
            return 'ok', 'ok', 'EXPLICIT_FAIL', metrics
        if gate_state == 'THROTTLED' and authority_terminal_open_after_sample:
            return 'ok', 'ok', 'OPEN', metrics
        if exit_total <= 0 or gate_state == 'THROTTLED':
            return 'regressed', (
                f'{profile}:unbounded_throttled_without_terminal_outcome('
                f'enter_total={enter_total};exit_total={exit_total};last_gate_state={gate_state})'
            ), 'UNBOUNDED', metrics
        if gate_state != 'OPEN':
            return 'regressed', (
                f'{profile}:unexpected_terminal_gate_state(last_gate_state={gate_state})'
            ), 'UNBOUNDED', metrics
        return 'ok', 'ok', 'OPEN', metrics

    if gate_state == 'OPEN':
        return 'ok', 'ok', 'OPEN', metrics
    return 'regressed', f'{profile}:unexpected_terminal_gate_state(last_gate_state={gate_state})', 'UNBOUNDED', metrics


def evaluate_pressure_liveness(profile_rows: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    aggregate_metrics: Dict[str, Optional[int]] = {
        key: None
        for key in PRESSURE_REQUIRED_NUMERIC_KEYS
    }
    if not profile_rows:
        return {
            'status': 'unknown',
            'summary': 'no_profiles',
            'terminal_outcome': 'UNKNOWN',
            'metrics': aggregate_metrics,
        }

    regressions: List[str] = []
    incomplete: List[str] = []
    terminals: List[str] = []
    for row in profile_rows:
        status, summary, terminal_outcome, row_metrics = classify_pressure_liveness_row(row)
        for key, value in row_metrics.items():
            if value is None:
                continue
            previous = aggregate_metrics.get(key)
            if previous is None or value > previous:
                aggregate_metrics[key] = value
        if terminal_outcome:
            terminals.append(terminal_outcome)
        if status == 'regressed':
            regressions.append(summary)
        elif status == 'incomplete_evidence':
            incomplete.append(summary)

    terminal_outcome = 'UNKNOWN'
    if 'UNBOUNDED' in terminals:
        terminal_outcome = 'UNBOUNDED'
    elif 'EXPLICIT_FAIL' in terminals:
        terminal_outcome = 'EXPLICIT_FAIL'
    elif 'OPEN' in terminals:
        terminal_outcome = 'OPEN'
    elif 'NO_PRESSURE' in terminals:
        terminal_outcome = 'NO_PRESSURE'

    if regressions:
        return {
            'status': 'regressed',
            'summary': ';'.join(regressions),
            'terminal_outcome': terminal_outcome,
            'metrics': aggregate_metrics,
        }
    if incomplete:
        return {
            'status': 'incomplete_evidence',
            'summary': ';'.join(incomplete),
            'terminal_outcome': terminal_outcome,
            'metrics': aggregate_metrics,
        }
    return {
        'status': 'ok',
        'summary': 'ok',
        'terminal_outcome': terminal_outcome,
        'metrics': aggregate_metrics,
    }


def summarize_pressure_liveness(profile_rows: Sequence[Dict[str, Any]]) -> tuple[str, str]:
    aggregate = evaluate_pressure_liveness(profile_rows)
    return str(aggregate['status']), str(aggregate['summary'])


def profile_ready(row: Dict[str, Any]) -> bool:
    rc = row.get('run_rc')
    return rc is not None and int(rc) == 0 and recommendation_ready(row) and correctness_clean(row) and manifest_truth_clean(row)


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
    bp_wait_timeout_source: str,
) -> Dict[str, Any]:
    return {
        'run_id': run_id,
        'output_dir': str(output_dir),
        'profile_target_sec': profile_target_sec,
        'mixed_read_pcts': mixed_read_pcts,
        'profile_scope': profile_scope,
        'bp_mode': bp_mode,
        'bp_wait_timeout_ms': bp_wait_timeout_ms,
        'bp_wait_timeout_source': bp_wait_timeout_source,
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
        'pressure_liveness_status': 'unknown',
        'pressure_liveness_summary': 'not_evaluated',
        'pressure_terminal_outcome': 'UNKNOWN',
        'pressure_gate_throttled_count_max': None,
        'pressure_backpressure_enter_throttled_total_max': None,
        'pressure_backpressure_exit_throttled_total_max': None,
        'pressure_backpressure_wait_wakeup_total_max': None,
        'pressure_backpressure_wait_timeout_total_max': None,
        'pressure_queue_pending_max': None,
        'pressure_queue_inflight_max': None,
        'max_read_miss_total': None,
        'max_range_get_requests': None,
        'max_queue_depth_peak': None,
        'min_free_pages': None,
        'max_dirty_pages': None,
        'max_pinned_pages': None,
        'max_oldest_dirty_age_proxy_sec': None,
        'max_worker_rss_kib': None,
        'max_worker_fd_count': None,
        'runtime_guard_status': None,
        'runtime_guard_armed': 0,
        'runtime_guard_tripped': 0,
        'runtime_guard_report': '',
        'runtime_guard_samples_path': '',
        'runtime_guard_volume_dir': '',
        'runtime_guard_volume_dirs': '',
        'runtime_guard_root_count': 0,
        'runtime_guard_threshold_free_bytes': None,
        'runtime_guard_threshold_source': '',
        'runtime_guard_host_reserve_bytes': None,
        'runtime_guard_total_bytes': None,
        'runtime_guard_poll_interval_sec': None,
        'runtime_guard_consecutive_breach_samples': None,
        'runtime_guard_breach_streak': 0,
        'runtime_guard_last_free_bytes': None,
        'runtime_guard_last_free_pct': None,
        'runtime_guard_min_free_bytes': None,
        'runtime_guard_min_free_pct': None,
        'runtime_guard_peak_drop_bytes': None,
        'runtime_guard_artifact_same_fs_growth_bytes': None,
        'runtime_guard_artifact_same_fs_peak_growth_bytes': None,
        'runtime_guard_artifact_adjusted_peak_drop_bytes': None,
        'runtime_guard_aggregate_free_bytes': None,
        'runtime_guard_aggregate_total_bytes': None,
        'runtime_guard_aggregate_free_pct': None,
        'runtime_guard_runtime_safe': 0,
        'runtime_guard_last_sample_epoch': None,
        'runtime_guard_last_sample_utc': '',
        'runtime_guard_reason': '',
        'effective_backend_budget_bytes': None,
        'effective_backend_budget_source': '',
        'gt_shm_target_bytes': None,
        'gt_shm_ratio_pct': None,
        'pool_size_bytes': None,
        'page_size_bytes': None,
        'capacity_model_version': LT2_CAPACITY_MODEL_VERSION,
        'capacity_compat_epoch': LT2_CAPACITY_COMPAT_EPOCH,
        'capacity_plan_report': '',
        'capacity_runtime_report': '',
        'capacity_runtime_samples_report': '',
        'capacity_verdict_report': '',
        'capacity_admission_ok': 0,
        'capacity_runtime_safe': 0,
        'capacity_comparable_run_ok': 0,
        'capacity_comparable_run_status': 'insufficient_evidence',
        'capacity_blocking_stage': '',
        'capacity_blocking_reason': '',
        'capacity_selected_target_bytes': None,
        'capacity_published_budget_bytes': None,
        'capacity_transient_stage_window_bytes': None,
        'capacity_backend_allocation_quantum_bytes': None,
        'capacity_planned_peak_extra_bytes': None,
        'capacity_host_reserve_bytes': None,
        'capacity_admission_required_free_bytes': None,
        'capacity_reserve_ratio_pct': None,
        'capacity_host_snapshot_count': None,
    }


def apply_git_snapshot_payload(payload: Dict[str, Any], git_snapshot: Dict[str, Any]) -> None:
    payload.update(git_snapshot)


def apply_backend_cleanup_payload(
    payload: Dict[str, Any],
    *,
    backend_profile: Dict[str, Any],
    object_prefixes: List[str],
    required_free_bytes: int,
    pre_result: Dict[str, Any],
    post_result: Dict[str, Any],
) -> None:
    payload.update({
        'backend_kind': backend_profile.get('backend_kind'),
        'backend_profile_version': backend_profile.get('backend_profile_version'),
        'backend_cleanup_mode': backend_profile.get('cleanup_mode'),
        'backend_runtime_dirs': [
            str(path)
            for path in (backend_profile.get('runtime_dirs') or [])
        ],
        'backend_object_prefixes': list(object_prefixes),
        'backend_required_free_bytes': required_free_bytes,
        'backend_pre_cleanup_status': pre_result.get('status'),
        'backend_pre_cleanup_report': pre_result.get('report_path'),
        'backend_pre_cleanup_blocked_reason': pre_result.get('blocked_reason', ''),
        'backend_pre_cleanup_cleanup_verified': pre_result.get('cleanup_verified'),
        'backend_post_cleanup_status': post_result.get('status'),
        'backend_post_cleanup_report': post_result.get('report_path'),
        'backend_post_cleanup_blocked_reason': post_result.get('blocked_reason', ''),
        'backend_post_cleanup_cleanup_verified': post_result.get('cleanup_verified'),
    })
    payload.update(make_backend_guard_payload(pre_result))


def apply_lt2_runtime_capacity_guard_payload(payload: Dict[str, Any], guard_report: Dict[str, Any]) -> None:
    payload.update({
        'runtime_guard_status': guard_report.get('status'),
        'runtime_guard_armed': guard_report.get('armed'),
        'runtime_guard_tripped': guard_report.get('tripped'),
        'runtime_guard_report': guard_report.get('report_path'),
        'runtime_guard_samples_path': guard_report.get('samples_path'),
        'runtime_guard_volume_dir': guard_report.get('volume_dir'),
        'runtime_guard_volume_dirs': ','.join(guard_report.get('volume_dirs') or []),
        'runtime_guard_root_count': guard_report.get('root_count'),
        'runtime_guard_threshold_free_bytes': guard_report.get('threshold_free_bytes'),
        'runtime_guard_threshold_source': guard_report.get('threshold_source'),
        'runtime_guard_host_reserve_bytes': guard_report.get('host_reserve_bytes'),
        'runtime_guard_total_bytes': guard_report.get('total_bytes'),
        'runtime_guard_poll_interval_sec': guard_report.get('poll_interval_sec'),
        'runtime_guard_consecutive_breach_samples': guard_report.get('consecutive_breach_samples'),
        'runtime_guard_breach_streak': guard_report.get('breach_streak'),
        'runtime_guard_last_free_bytes': guard_report.get('last_free_bytes'),
        'runtime_guard_last_free_pct': guard_report.get('last_free_pct'),
        'runtime_guard_min_free_bytes': guard_report.get('min_free_bytes'),
        'runtime_guard_min_free_pct': guard_report.get('min_free_pct'),
        'runtime_guard_peak_drop_bytes': guard_report.get('aggregate_peak_drop_bytes', guard_report.get('peak_drop_bytes')),
        'runtime_guard_artifact_same_fs_growth_bytes': guard_report.get('artifact_same_fs_growth_bytes'),
        'runtime_guard_artifact_same_fs_peak_growth_bytes': guard_report.get('artifact_same_fs_peak_growth_bytes'),
        'runtime_guard_artifact_adjusted_peak_drop_bytes': guard_report.get('artifact_adjusted_peak_drop_bytes'),
        'runtime_guard_aggregate_free_bytes': guard_report.get('aggregate_free_bytes'),
        'runtime_guard_aggregate_total_bytes': guard_report.get('aggregate_total_bytes'),
        'runtime_guard_aggregate_free_pct': guard_report.get('aggregate_free_pct'),
        'runtime_guard_runtime_safe': guard_report.get('runtime_safe'),
        'runtime_guard_last_sample_epoch': guard_report.get('last_sample_epoch'),
        'runtime_guard_last_sample_utc': guard_report.get('last_sample_utc'),
        'runtime_guard_reason': guard_report.get('reason', ''),
    })


def apply_capacity_plan_payload(payload: Dict[str, Any], capacity_plan: Dict[str, Any]) -> None:
    payload.update({
        'capacity_model_version': capacity_plan.get('capacity_model_version'),
        'capacity_compat_epoch': capacity_plan.get('capacity_compat_epoch'),
        'capacity_plan_report': capacity_plan.get('report_path'),
        'capacity_runtime_report': capacity_plan.get('runtime_report_path'),
        'capacity_runtime_samples_report': capacity_plan.get('runtime_samples_path'),
        'capacity_verdict_report': capacity_plan.get('verdict_report_path'),
        'capacity_selected_target_bytes': capacity_plan.get('selected_target_bytes'),
        'capacity_published_budget_bytes': capacity_plan.get('published_budget_bytes'),
        'capacity_transient_stage_window_bytes': capacity_plan.get('transient_stage_window_bytes'),
        'capacity_backend_allocation_quantum_bytes': capacity_plan.get('backend_allocation_quantum_bytes'),
        'capacity_planned_peak_extra_bytes': capacity_plan.get('planned_peak_extra_bytes'),
        'capacity_host_reserve_bytes': capacity_plan.get('host_reserve_bytes'),
        'capacity_admission_required_free_bytes': capacity_plan.get('admission_required_free_bytes'),
        'capacity_reserve_ratio_pct': capacity_plan.get('reserve_ratio_pct'),
        'capacity_host_snapshot_count': capacity_plan.get('host_snapshot_count'),
        'page_size_bytes': capacity_plan.get('plan_fingerprint', {}).get('page_size_bytes'),
    })


def update_capacity_admission_payload(
    payload: Dict[str, Any],
    *,
    capacity_plan: Dict[str, Any],
    free_before_bytes: Optional[int],
    free_before_bytes_by_root: Optional[Dict[str, Optional[int]]] = None,
) -> None:
    if free_before_bytes is None:
        free_before_bytes = parse_optional_int(
            (capacity_plan.get('host_snapshot') or {}).get('free_before_bytes')
        )
    update_capacity_plan_free_before_bytes(
        capacity_plan,
        free_before_bytes,
        free_before_bytes_by_root=free_before_bytes_by_root,
    )
    required_free_bytes = parse_optional_int(capacity_plan.get('admission_required_free_bytes')) or 0
    failing_roots: List[str] = []
    for snapshot in (capacity_plan.get('host_snapshots') or []):
        snapshot_free_before = parse_optional_int(snapshot.get('free_before_bytes'))
        snapshot_required = parse_optional_int(snapshot.get('admission_required_free_bytes')) or 0
        if snapshot_free_before is None:
            continue
        if snapshot_free_before < snapshot_required:
            failing_roots.append(
                f"{snapshot.get('volume_dir_realpath') or snapshot.get('volume_probe_path') or 'unknown'}:"
                f'{snapshot_free_before}<{snapshot_required}'
            )
    admission_ok = 0 if failing_roots else (1 if free_before_bytes is None else int(free_before_bytes >= required_free_bytes))
    payload['capacity_admission_ok'] = admission_ok
    if admission_ok != 1:
        payload['capacity_blocking_stage'] = payload.get('capacity_blocking_stage') or 'capacity_admission'
        if failing_roots:
            payload['capacity_blocking_reason'] = payload.get('capacity_blocking_reason') or (
                'root_free_below_required:' + ';'.join(failing_roots)
            )
        else:
            payload['capacity_blocking_reason'] = payload.get('capacity_blocking_reason') or (
                f'free_before_bytes={free_before_bytes} admission_required_free_bytes={required_free_bytes}'
            )


def evaluate_capacity_comparable_run(
    payload: Dict[str, Any],
    *,
    capacity_plan: Dict[str, Any],
) -> Dict[str, Any]:
    selected_target_bytes = parse_optional_int(capacity_plan.get('selected_target_bytes')) or 0
    pool_size_bytes = parse_optional_int(payload.get('pool_size_bytes')) or 0
    pool_total_pages = parse_optional_int(capacity_plan.get('pool_total_pages')) or 0
    min_free_pages = parse_optional_int(payload.get('min_free_pages'))
    used_pages_peak = None
    used_pages_ratio = None
    if pool_total_pages > 0 and min_free_pages is not None:
        used_pages_peak = max(0, pool_total_pages - min_free_pages)
        used_pages_ratio = used_pages_peak / pool_total_pages
    queue_depth_peak = parse_optional_int(payload.get('max_queue_depth_peak')) or 0
    upload_parallelism = parse_optional_int(capacity_plan.get('upload_parallelism')) or 0
    queue_depth_vs_parallelism = None
    if upload_parallelism > 0:
        queue_depth_vs_parallelism = queue_depth_peak / upload_parallelism
    raw_peak_drop_bytes = parse_optional_int(payload.get('runtime_guard_peak_drop_bytes')) or 0
    artifact_adjusted_peak_drop_bytes = parse_optional_int(payload.get('runtime_guard_artifact_adjusted_peak_drop_bytes'))
    artifact_same_fs_growth_bytes = parse_optional_int(payload.get('runtime_guard_artifact_same_fs_growth_bytes'))
    peak_drop_bytes = (
        artifact_adjusted_peak_drop_bytes
        if artifact_adjusted_peak_drop_bytes is not None
        else raw_peak_drop_bytes
    )
    planned_peak_extra_bytes = parse_optional_int(capacity_plan.get('planned_peak_extra_bytes')) or 0
    free_drop_vs_plan = None
    if planned_peak_extra_bytes > 0:
        free_drop_vs_plan = peak_drop_bytes / planned_peak_extra_bytes
    backpressure_low_pages = parse_optional_int(capacity_plan.get('backpressure_low_pages'))
    throttle_signal = any(
        (parse_optional_int(payload.get(key)) or 0) > 0
        for key in (
            'pressure_gate_throttled_count_max',
            'pressure_backpressure_enter_throttled_total_max',
        )
    )
    queue_signal = any(
        (parse_optional_int(payload.get(key)) or 0) > 0
        for key in (
            'pressure_queue_pending_max',
            'pressure_queue_inflight_max',
            'pressure_backpressure_wait_wakeup_total_max',
            'pressure_backpressure_wait_timeout_total_max',
        )
    )
    raw_metrics_summary = {
        'pressure_liveness_status': payload.get('pressure_liveness_status'),
        'pressure_terminal_outcome': payload.get('pressure_terminal_outcome'),
        'pressure_gate_throttled_count_max': payload.get('pressure_gate_throttled_count_max'),
        'pressure_queue_pending_max': payload.get('pressure_queue_pending_max'),
        'pressure_queue_inflight_max': payload.get('pressure_queue_inflight_max'),
    }
    normalized_metrics_summary = {
        'used_pages_peak': used_pages_peak,
        'used_pages_ratio': used_pages_ratio,
        'queue_depth_vs_parallelism': queue_depth_vs_parallelism,
        'peak_drop_bytes': peak_drop_bytes,
        'raw_peak_drop_bytes': raw_peak_drop_bytes,
        'artifact_same_fs_growth_bytes': artifact_same_fs_growth_bytes,
        'free_drop_vs_plan': free_drop_vs_plan,
    }

    if payload.get('capacity_admission_ok') != 1:
        return {
            'capacity_runtime_safe': 0,
            'capacity_comparable_run_ok': 0,
            'capacity_comparable_run_status': 'insufficient_evidence',
            'capacity_blocking_stage': payload.get('capacity_blocking_stage') or 'capacity_admission',
            'capacity_blocking_reason': payload.get('capacity_blocking_reason') or 'admission_not_satisfied',
            'raw_metrics_summary': raw_metrics_summary,
            'normalized_metrics_summary': normalized_metrics_summary,
        }

    runtime_safe = 1 if int(payload.get('runtime_guard_tripped') or 0) == 0 else 0
    if payload.get('runtime_guard_status') == 'volume_dir_missing':
        runtime_safe = 0
    if runtime_safe != 1:
        return {
            'capacity_runtime_safe': 0,
            'capacity_comparable_run_ok': 0,
            'capacity_comparable_run_status': 'host_limited',
            'capacity_blocking_stage': 'runtime_capacity_guard',
            'capacity_blocking_reason': payload.get('runtime_guard_reason', ''),
            'raw_metrics_summary': raw_metrics_summary,
            'normalized_metrics_summary': normalized_metrics_summary,
        }

    if parse_optional_int(payload.get('profile_count')) in {None, 0}:
        return {
            'capacity_runtime_safe': 1,
            'capacity_comparable_run_ok': 0,
            'capacity_comparable_run_status': 'insufficient_evidence',
            'capacity_blocking_stage': 'comparable_run',
            'capacity_blocking_reason': 'profile_count=0',
            'raw_metrics_summary': raw_metrics_summary,
            'normalized_metrics_summary': normalized_metrics_summary,
        }

    if payload.get('pressure_liveness_status') != 'ok':
        return {
            'capacity_runtime_safe': 1,
            'capacity_comparable_run_ok': 0,
            'capacity_comparable_run_status': 'insufficient_evidence',
            'capacity_blocking_stage': 'comparable_run',
            'capacity_blocking_reason': f"pressure_liveness_status={payload.get('pressure_liveness_status')}",
            'raw_metrics_summary': raw_metrics_summary,
            'normalized_metrics_summary': normalized_metrics_summary,
        }

    if free_drop_vs_plan is not None and free_drop_vs_plan > 1.5:
        return {
            'capacity_runtime_safe': 1,
            'capacity_comparable_run_ok': 0,
            'capacity_comparable_run_status': 'over_stressed',
            'capacity_blocking_stage': 'comparable_run',
            'capacity_blocking_reason': f'free_drop_vs_plan={free_drop_vs_plan:.3f}',
            'raw_metrics_summary': raw_metrics_summary,
            'normalized_metrics_summary': normalized_metrics_summary,
        }

    expects_gt_pressure = selected_target_bytes > pool_size_bytes if pool_size_bytes > 0 else False
    if expects_gt_pressure:
        if not throttle_signal or not queue_signal:
            return {
                'capacity_runtime_safe': 1,
                'capacity_comparable_run_ok': 0,
                'capacity_comparable_run_status': 'under_stressed',
                'capacity_blocking_stage': 'comparable_run',
                'capacity_blocking_reason': 'missing_gt_pressure_signals',
                'raw_metrics_summary': raw_metrics_summary,
                'normalized_metrics_summary': normalized_metrics_summary,
            }
        if backpressure_low_pages is not None and used_pages_peak is not None and used_pages_peak < backpressure_low_pages:
            return {
                'capacity_runtime_safe': 1,
                'capacity_comparable_run_ok': 0,
                'capacity_comparable_run_status': 'under_stressed',
                'capacity_blocking_stage': 'comparable_run',
                'capacity_blocking_reason': (
                    f'used_pages_peak={used_pages_peak} backpressure_low_pages={backpressure_low_pages}'
                ),
                'raw_metrics_summary': raw_metrics_summary,
                'normalized_metrics_summary': normalized_metrics_summary,
            }
    elif used_pages_ratio is not None and used_pages_ratio < 0.25 and queue_depth_peak <= 0:
        return {
            'capacity_runtime_safe': 1,
            'capacity_comparable_run_ok': 0,
            'capacity_comparable_run_status': 'under_stressed',
            'capacity_blocking_stage': 'comparable_run',
            'capacity_blocking_reason': f'used_pages_ratio={used_pages_ratio:.3f}',
            'raw_metrics_summary': raw_metrics_summary,
            'normalized_metrics_summary': normalized_metrics_summary,
        }

    return {
        'capacity_runtime_safe': 1,
        'capacity_comparable_run_ok': 1,
        'capacity_comparable_run_status': 'ok',
        'capacity_blocking_stage': '',
        'capacity_blocking_reason': '',
        'raw_metrics_summary': raw_metrics_summary,
        'normalized_metrics_summary': normalized_metrics_summary,
    }


def first_nonempty(*values: Any) -> str:
    for value in values:
        if value is None:
            continue
        text = str(value).strip()
        if text:
            return text
    return ''


def extract_original_failure_metadata(*mappings: Dict[str, str]) -> Dict[str, str]:
    original_failure_class = first_nonempty(*[
        mapping.get('original_failure_class', '')
        or mapping.get('W5_KE7_ORIGINAL_FAILURE_CLASS', '')
        or mapping.get('H6B2_ORIGINAL_FAILURE_CLASS', '')
        or mapping.get('H6B2_LAST_CLASS', '')
        or mapping.get('LAST_CLASS', '')
        for mapping in mappings
    ])
    original_failure_stage = first_nonempty(*[
        mapping.get('original_failure_stage', '')
        or mapping.get('W5_KE7_ORIGINAL_FAILURE_STAGE', '')
        or mapping.get('H6B2_ORIGINAL_FAILURE_STAGE', '')
        or mapping.get('H6B2_LAST_CASE', '')
        or mapping.get('LAST_CASE', '')
        for mapping in mappings
    ])
    original_failure_rc = first_nonempty(*[
        mapping.get('original_failure_rc', '')
        or mapping.get('W5_KE7_ORIGINAL_FAILURE_RC', '')
        or mapping.get('H6B2_ORIGINAL_FAILURE_RC', '')
        or mapping.get('LAST_RC', '')
        for mapping in mappings
    ])
    original_failure_source = first_nonempty(*[
        mapping.get('original_failure_source', '')
        or mapping.get('W5_KE7_ORIGINAL_FAILURE_SOURCE', '')
        or mapping.get('H6B2_ORIGINAL_FAILURE_SOURCE', '')
        or mapping.get('LAST_LOG', '')
        for mapping in mappings
    ])
    original_failure_reason = first_nonempty(*[
        mapping.get('original_failure_reason', '')
        or mapping.get('W5_KE7_ORIGINAL_FAILURE_REASON', '')
        or mapping.get('H6B2_ORIGINAL_FAILURE_REASON', '')
        or mapping.get('failure_reason', '')
        or mapping.get('WORKER_EXIT_REASON', '')
        for mapping in mappings
    ])
    original_failure_signature = first_nonempty(*[
        mapping.get('original_failure_signature', '')
        or mapping.get('W5_KE7_ORIGINAL_FAILURE_SIGNATURE', '')
        or mapping.get('H6B2_ORIGINAL_FAILURE_SIGNATURE', '')
        for mapping in mappings
    ])
    if not original_failure_signature and any((original_failure_class, original_failure_stage, original_failure_rc, original_failure_source)):
        original_failure_signature = (
            f'class={original_failure_class};stage={original_failure_stage};'
            f'rc={original_failure_rc};source={original_failure_source}'
        )
    return {
        'original_failure_class': original_failure_class,
        'original_failure_stage': original_failure_stage,
        'original_failure_signature': original_failure_signature,
        'original_failure_rc': original_failure_rc,
        'original_failure_source': original_failure_source,
        'original_failure_reason': original_failure_reason,
    }


def observed_profile_count(
    *,
    matrix_root: pathlib.Path,
    profile_rows: Sequence[Dict[str, Any]],
    profile_rows_input: Sequence[Dict[str, Any]],
) -> int:
    observed = max(len(profile_rows), len(profile_rows_input))
    runs_root = matrix_root / 'runs'
    try:
        # `runs/latest` is a convenience symlink to the newest real run dir.
        # Count only materialized directories so summary/profile_count matches
        # the executed profile set instead of counting the alias twice.
        run_dirs = sum(
            1
            for child in runs_root.iterdir()
            if child.is_dir() and not child.is_symlink()
        )
    except OSError:
        run_dirs = 0
    return max(observed, run_dirs)


def append_git_snapshot_env(mapping: Dict[str, Any], payload: Dict[str, Any], prefix: str) -> None:
    mapping.update({
        f'{prefix}_GIT_COMMIT': payload.get('git_commit'),
        f'{prefix}_GIT_COMMIT_SOURCE': payload.get('git_commit_source'),
        f'{prefix}_GIT_COMMIT_REPORT': payload.get('git_commit_report'),
        f'{prefix}_GIT_STATUS_SHORT_REPORT': payload.get('git_status_short_report'),
        f'{prefix}_GIT_STATUS_SHORT_NONEMPTY': payload.get('git_status_short_nonempty'),
    })


def append_backend_cleanup_env(mapping: Dict[str, Any], payload: Dict[str, Any], prefix: str) -> None:
    mapping.update({
        f'{prefix}_BACKEND_KIND': payload.get('backend_kind'),
        f'{prefix}_BACKEND_PROFILE_VERSION': payload.get('backend_profile_version'),
        f'{prefix}_BACKEND_CLEANUP_MODE': payload.get('backend_cleanup_mode'),
        f'{prefix}_BACKEND_RUNTIME_DIRS': ','.join(payload.get('backend_runtime_dirs', [])),
        f'{prefix}_BACKEND_OBJECT_PREFIXES': ','.join(payload.get('backend_object_prefixes', [])),
        f'{prefix}_BACKEND_REQUIRED_FREE_BYTES': payload.get('backend_required_free_bytes'),
        f'{prefix}_BACKEND_GUARD_STATUS': payload.get('backend_guard_status'),
        f'{prefix}_BACKEND_GUARD_REASON': payload.get('backend_guard_blocked_reason', ''),
        f'{prefix}_BACKEND_GUARD_REPORT': payload.get('backend_guard_report', ''),
        f'{prefix}_BACKEND_PRE_CLEANUP_STATUS': payload.get('backend_pre_cleanup_status'),
        f'{prefix}_BACKEND_PRE_CLEANUP_REPORT': payload.get('backend_pre_cleanup_report'),
        f'{prefix}_BACKEND_PRE_CLEANUP_REASON': payload.get('backend_pre_cleanup_blocked_reason', ''),
        f'{prefix}_BACKEND_PRE_CLEANUP_VERIFIED': payload.get('backend_pre_cleanup_cleanup_verified'),
        f'{prefix}_BACKEND_POST_CLEANUP_STATUS': payload.get('backend_post_cleanup_status'),
        f'{prefix}_BACKEND_POST_CLEANUP_REPORT': payload.get('backend_post_cleanup_report'),
        f'{prefix}_BACKEND_POST_CLEANUP_REASON': payload.get('backend_post_cleanup_blocked_reason', ''),
        f'{prefix}_BACKEND_POST_CLEANUP_VERIFIED': payload.get('backend_post_cleanup_cleanup_verified'),
    })


def append_lt2_runtime_capacity_guard_env(mapping: Dict[str, Any], payload: Dict[str, Any], prefix: str) -> None:
    append_runtime_guard_env(mapping, payload, prefix)


def append_runtime_guard_env(mapping: Dict[str, Any], payload: Dict[str, Any], prefix: str) -> None:
    mapping.update({
        f'{prefix}_RUNTIME_GUARD_STATUS': payload.get('runtime_guard_status'),
        f'{prefix}_RUNTIME_GUARD_ARMED': payload.get('runtime_guard_armed'),
        f'{prefix}_RUNTIME_GUARD_TRIPPED': payload.get('runtime_guard_tripped'),
        f'{prefix}_RUNTIME_GUARD_REPORT': payload.get('runtime_guard_report'),
        f'{prefix}_RUNTIME_GUARD_SAMPLES_REPORT': payload.get('runtime_guard_samples_path'),
        f'{prefix}_RUNTIME_GUARD_VOLUME_DIR': payload.get('runtime_guard_volume_dir'),
        f'{prefix}_RUNTIME_GUARD_VOLUME_DIRS': payload.get('runtime_guard_volume_dirs'),
        f'{prefix}_RUNTIME_GUARD_ROOT_COUNT': payload.get('runtime_guard_root_count'),
        f'{prefix}_RUNTIME_GUARD_THRESHOLD_FREE_BYTES': payload.get('runtime_guard_threshold_free_bytes'),
        f'{prefix}_RUNTIME_GUARD_THRESHOLD_SOURCE': payload.get('runtime_guard_threshold_source'),
        f'{prefix}_RUNTIME_GUARD_HOST_RESERVE_BYTES': payload.get('runtime_guard_host_reserve_bytes'),
        f'{prefix}_RUNTIME_GUARD_TOTAL_BYTES': payload.get('runtime_guard_total_bytes'),
        f'{prefix}_RUNTIME_GUARD_POLL_INTERVAL_SEC': payload.get('runtime_guard_poll_interval_sec'),
        f'{prefix}_RUNTIME_GUARD_CONSECUTIVE_BREACH_SAMPLES': payload.get('runtime_guard_consecutive_breach_samples'),
        f'{prefix}_RUNTIME_GUARD_BREACH_STREAK': payload.get('runtime_guard_breach_streak'),
        f'{prefix}_RUNTIME_GUARD_LAST_FREE_BYTES': payload.get('runtime_guard_last_free_bytes'),
        f'{prefix}_RUNTIME_GUARD_LAST_FREE_PCT': payload.get('runtime_guard_last_free_pct'),
        f'{prefix}_RUNTIME_GUARD_MIN_FREE_BYTES': payload.get('runtime_guard_min_free_bytes'),
        f'{prefix}_RUNTIME_GUARD_MIN_FREE_PCT': payload.get('runtime_guard_min_free_pct'),
        f'{prefix}_RUNTIME_GUARD_PEAK_DROP_BYTES': payload.get('runtime_guard_peak_drop_bytes'),
        f'{prefix}_RUNTIME_GUARD_ARTIFACT_SAME_FS_GROWTH_BYTES': payload.get('runtime_guard_artifact_same_fs_growth_bytes'),
        f'{prefix}_RUNTIME_GUARD_ARTIFACT_SAME_FS_PEAK_GROWTH_BYTES': payload.get('runtime_guard_artifact_same_fs_peak_growth_bytes'),
        f'{prefix}_RUNTIME_GUARD_ARTIFACT_ADJUSTED_PEAK_DROP_BYTES': payload.get('runtime_guard_artifact_adjusted_peak_drop_bytes'),
        f'{prefix}_RUNTIME_GUARD_AGGREGATE_FREE_BYTES': payload.get('runtime_guard_aggregate_free_bytes'),
        f'{prefix}_RUNTIME_GUARD_AGGREGATE_TOTAL_BYTES': payload.get('runtime_guard_aggregate_total_bytes'),
        f'{prefix}_RUNTIME_GUARD_AGGREGATE_FREE_PCT': payload.get('runtime_guard_aggregate_free_pct'),
        f'{prefix}_RUNTIME_GUARD_RUNTIME_SAFE': payload.get('runtime_guard_runtime_safe'),
        f'{prefix}_RUNTIME_GUARD_LAST_SAMPLE_EPOCH': payload.get('runtime_guard_last_sample_epoch'),
        f'{prefix}_RUNTIME_GUARD_LAST_SAMPLE_UTC': payload.get('runtime_guard_last_sample_utc'),
        f'{prefix}_RUNTIME_GUARD_REASON': payload.get('runtime_guard_reason', ''),
    })


def append_capacity_env(mapping: Dict[str, Any], payload: Dict[str, Any], prefix: str) -> None:
    mapping.update({
        f'{prefix}_CAPACITY_MODEL_VERSION': payload.get('capacity_model_version'),
        f'{prefix}_CAPACITY_COMPAT_EPOCH': payload.get('capacity_compat_epoch'),
        f'{prefix}_CAPACITY_PLAN_REPORT': payload.get('capacity_plan_report'),
        f'{prefix}_CAPACITY_RUNTIME_REPORT': payload.get('capacity_runtime_report'),
        f'{prefix}_CAPACITY_RUNTIME_SAMPLES_REPORT': payload.get('capacity_runtime_samples_report'),
        f'{prefix}_CAPACITY_VERDICT_REPORT': payload.get('capacity_verdict_report'),
        f'{prefix}_CAPACITY_ADMISSION_OK': payload.get('capacity_admission_ok'),
        f'{prefix}_CAPACITY_RUNTIME_SAFE': payload.get('capacity_runtime_safe'),
        f'{prefix}_CAPACITY_COMPARABLE_RUN_OK': payload.get('capacity_comparable_run_ok'),
        f'{prefix}_CAPACITY_COMPARABLE_RUN_STATUS': payload.get('capacity_comparable_run_status'),
        f'{prefix}_CAPACITY_BLOCKING_STAGE': payload.get('capacity_blocking_stage', ''),
        f'{prefix}_CAPACITY_BLOCKING_REASON': payload.get('capacity_blocking_reason', ''),
        f'{prefix}_CAPACITY_SELECTED_TARGET_BYTES': payload.get('capacity_selected_target_bytes'),
        f'{prefix}_CAPACITY_PUBLISHED_BUDGET_BYTES': payload.get('capacity_published_budget_bytes'),
        f'{prefix}_CAPACITY_TRANSIENT_STAGE_WINDOW_BYTES': payload.get('capacity_transient_stage_window_bytes'),
        f'{prefix}_CAPACITY_BACKEND_ALLOCATION_QUANTUM_BYTES': payload.get('capacity_backend_allocation_quantum_bytes'),
        f'{prefix}_CAPACITY_PLANNED_PEAK_EXTRA_BYTES': payload.get('capacity_planned_peak_extra_bytes'),
        f'{prefix}_CAPACITY_HOST_RESERVE_BYTES': payload.get('capacity_host_reserve_bytes'),
        f'{prefix}_CAPACITY_ADMISSION_REQUIRED_FREE_BYTES': payload.get('capacity_admission_required_free_bytes'),
        f'{prefix}_CAPACITY_RESERVE_RATIO_PCT': payload.get('capacity_reserve_ratio_pct'),
        f'{prefix}_CAPACITY_HOST_SNAPSHOT_COUNT': payload.get('capacity_host_snapshot_count'),
    })


def write_lt2_outputs(
    *,
    matrix_root: pathlib.Path,
    payload: Dict[str, Any],
    profile_rows: List[Dict[str, Any]],
    include_matrix_artifacts: bool,
) -> None:
    write_json(matrix_root / 'summary.json', payload)
    write_json(
        matrix_root / CAPACITY_VERDICT_REPORT_NAME,
        {
            'capacity_model_version': payload.get('capacity_model_version'),
            'capacity_compat_epoch': payload.get('capacity_compat_epoch'),
            'admission_ok': payload.get('capacity_admission_ok'),
            'runtime_safe': payload.get('capacity_runtime_safe'),
            'comparable_run_ok': payload.get('capacity_comparable_run_ok'),
            'comparable_run_status': payload.get('capacity_comparable_run_status'),
            'blocking_stage': payload.get('capacity_blocking_stage', ''),
            'blocking_reason': payload.get('capacity_blocking_reason', ''),
            'raw_metrics_summary': payload.get('capacity_raw_metrics_summary', payload.get('raw_metrics_summary', {})),
            'normalized_metrics_summary': payload.get('capacity_normalized_metrics_summary', payload.get('normalized_metrics_summary', {})),
        },
    )

    status_payload = {
        'LT2_RUN_ID': payload['run_id'],
        'LT2_STATUS': payload['final_status'],
        'LT2_DECISION': payload['decision'],
        'LT2_PROFILE_SCOPE': payload.get('profile_scope'),
        'LT2_BP_MODE': payload.get('bp_mode'),
        'LT2_BP_WAIT_TIMEOUT_MS': payload.get('bp_wait_timeout_ms'),
        'LT2_BP_WAIT_TIMEOUT_SOURCE': payload.get('bp_wait_timeout_source'),
        'LT2_SHIM_SYNC_WAIT_TIMEOUT_MS': payload.get('shim_sync_wait_timeout_ms'),
        'LT2_SHIM_SYNC_WAIT_TIMEOUT_SOURCE': payload.get('shim_sync_wait_timeout_source'),
        'LT2_SHIM_READ_MISS_TIMEOUT_MS': payload.get('shim_read_miss_timeout_ms'),
        'LT2_SHIM_READ_MISS_TIMEOUT_SOURCE': payload.get('shim_read_miss_timeout_source'),
        'LT2_SHIM_WAIT_TIMEOUTS_MATCH': payload.get('shim_wait_timeouts_match'),
        'LT2_SHIM_WAIT_TIMEOUT_WARNING': payload.get('shim_wait_timeout_warning'),
        'LT2_SHIM_WAIT_CONFIG_REPORT': payload.get('shim_wait_config_report'),
        'LT2_PRESSURE_LIVENESS_STATUS': payload.get('pressure_liveness_status'),
        'LT2_PRESSURE_LIVENESS_SUMMARY': payload.get('pressure_liveness_summary'),
        'LT2_PRESSURE_TERMINAL_OUTCOME': payload.get('pressure_terminal_outcome'),
        'LT2_PRESSURE_GATE_THROTTLED_COUNT_MAX': payload.get('pressure_gate_throttled_count_max'),
        'LT2_PRESSURE_BACKPRESSURE_ENTER_THROTTLED_TOTAL_MAX': payload.get('pressure_backpressure_enter_throttled_total_max'),
        'LT2_PRESSURE_BACKPRESSURE_EXIT_THROTTLED_TOTAL_MAX': payload.get('pressure_backpressure_exit_throttled_total_max'),
        'LT2_PRESSURE_BACKPRESSURE_WAIT_WAKEUP_TOTAL_MAX': payload.get('pressure_backpressure_wait_wakeup_total_max'),
        'LT2_PRESSURE_BACKPRESSURE_WAIT_TIMEOUT_TOTAL_MAX': payload.get('pressure_backpressure_wait_timeout_total_max'),
        'LT2_PRESSURE_QUEUE_PENDING_MAX': payload.get('pressure_queue_pending_max'),
        'LT2_PRESSURE_QUEUE_INFLIGHT_MAX': payload.get('pressure_queue_inflight_max'),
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
    append_git_snapshot_env(status_payload, payload, 'LT2')
    append_backend_cleanup_env(status_payload, payload, 'LT2')
    append_runtime_guard_env(status_payload, payload, 'LT2')
    append_lt2_runtime_capacity_guard_env(status_payload, payload, 'LT2')
    append_capacity_env(status_payload, payload, 'LT2')
    if payload.get('failure_stage'):
        status_payload.update({
            'LT2_FAILURE_STAGE': payload.get('failure_stage'),
            'LT2_FAILURE_REASON': payload.get('failure_reason', ''),
            'LT2_FAILURE_TRACEBACK_LOG': payload.get('failure_traceback_log', ''),
        })
    if payload.get('original_failure_class'):
        status_payload.update({
            'LT2_ORIGINAL_FAILURE_CLASS': payload.get('original_failure_class'),
            'LT2_ORIGINAL_FAILURE_STAGE': payload.get('original_failure_stage', ''),
            'LT2_ORIGINAL_FAILURE_SIGNATURE': payload.get('original_failure_signature', ''),
            'LT2_ORIGINAL_FAILURE_RC': payload.get('original_failure_rc', ''),
            'LT2_ORIGINAL_FAILURE_SOURCE': payload.get('original_failure_source', ''),
            'LT2_ORIGINAL_FAILURE_REASON': payload.get('original_failure_reason', ''),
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
        'bp_wait_timeout_ms': payload.get('bp_wait_timeout_ms'),
        'bp_wait_timeout_source': payload.get('bp_wait_timeout_source'),
        'shim_sync_wait_timeout_ms': payload.get('shim_sync_wait_timeout_ms'),
        'shim_sync_wait_timeout_source': payload.get('shim_sync_wait_timeout_source'),
        'shim_read_miss_timeout_ms': payload.get('shim_read_miss_timeout_ms'),
        'shim_read_miss_timeout_source': payload.get('shim_read_miss_timeout_source'),
        'shim_wait_timeouts_match': payload.get('shim_wait_timeouts_match'),
        'shim_wait_timeout_warning': payload.get('shim_wait_timeout_warning'),
        'shim_wait_config_report': payload.get('shim_wait_config_report'),
        'pressure_liveness_status': payload.get('pressure_liveness_status'),
        'pressure_liveness_summary': payload.get('pressure_liveness_summary'),
        'pressure_terminal_outcome': payload.get('pressure_terminal_outcome'),
        'pressure_gate_throttled_count_max': payload.get('pressure_gate_throttled_count_max'),
        'pressure_backpressure_enter_throttled_total_max': payload.get('pressure_backpressure_enter_throttled_total_max'),
        'pressure_backpressure_exit_throttled_total_max': payload.get('pressure_backpressure_exit_throttled_total_max'),
        'pressure_backpressure_wait_wakeup_total_max': payload.get('pressure_backpressure_wait_wakeup_total_max'),
        'pressure_backpressure_wait_timeout_total_max': payload.get('pressure_backpressure_wait_timeout_total_max'),
        'pressure_queue_pending_max': payload.get('pressure_queue_pending_max'),
        'pressure_queue_inflight_max': payload.get('pressure_queue_inflight_max'),
    }
    if include_matrix_artifacts:
        decision_payload.update({
            'matrix_summary_tsv': matrix_root / 'matrix_summary.tsv',
            'stability_summary_csv': matrix_root / 'stability_summary.csv',
            'system_timeseries_csv': matrix_root / 'system_timeseries.csv',
            'manifest_truth_status': payload.get('manifest_truth_status'),
            'manifest_truth_summary': payload.get('manifest_truth_summary'),
        })
    append_git_snapshot_env(decision_payload, payload, 'LT2')
    append_backend_cleanup_env(decision_payload, payload, 'LT2')
    append_runtime_guard_env(decision_payload, payload, 'LT2')
    append_lt2_runtime_capacity_guard_env(decision_payload, payload, 'LT2')
    append_capacity_env(decision_payload, payload, 'LT2')
    decision_payload.update({
        'capacity_model_version': payload.get('capacity_model_version'),
        'capacity_plan_report': payload.get('capacity_plan_report'),
        'capacity_verdict_report': payload.get('capacity_verdict_report'),
        'capacity_admission_ok': payload.get('capacity_admission_ok'),
        'capacity_runtime_safe': payload.get('capacity_runtime_safe'),
        'capacity_comparable_run_ok': payload.get('capacity_comparable_run_ok'),
        'capacity_comparable_run_status': payload.get('capacity_comparable_run_status'),
        'capacity_blocking_stage': payload.get('capacity_blocking_stage', ''),
        'capacity_blocking_reason': payload.get('capacity_blocking_reason', ''),
    })
    if payload.get('failure_stage'):
        decision_payload.update({
            'failure_stage': payload.get('failure_stage'),
            'failure_reason': payload.get('failure_reason', ''),
            'failure_traceback_log': payload.get('failure_traceback_log', ''),
        })
    if payload.get('original_failure_class'):
        decision_payload.update({
            'original_failure_class': payload.get('original_failure_class'),
            'original_failure_stage': payload.get('original_failure_stage', ''),
            'original_failure_signature': payload.get('original_failure_signature', ''),
            'original_failure_rc': payload.get('original_failure_rc', ''),
            'original_failure_source': payload.get('original_failure_source', ''),
            'original_failure_reason': payload.get('original_failure_reason', ''),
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
        f"- bp_wait_timeout_ms: `{payload['bp_wait_timeout_ms']}` source=`{payload.get('bp_wait_timeout_source', '')}`",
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
        '## Backend object cleanup',
        f"- backend_kind: `{payload.get('backend_kind', '')}` profile_version=`{payload.get('backend_profile_version', '')}` cleanup_mode=`{payload.get('backend_cleanup_mode', '')}`",
        f"- object_prefixes: `{','.join(payload.get('backend_object_prefixes', []))}`",
        f"- required_free_bytes: `{payload.get('backend_required_free_bytes')}`",
        f"- guard_status: `{payload.get('backend_guard_status', 'not_run')}`",
        f"- guard_reason: `{payload.get('backend_guard_blocked_reason', '') or 'none'}`",
        f"- guard_report: `{payload.get('backend_guard_report', '')}`",
        f"- pre_cleanup_status: `{payload.get('backend_pre_cleanup_status', 'not_run')}` verified=`{payload.get('backend_pre_cleanup_cleanup_verified', 0)}`",
        f"- pre_cleanup_report: `{payload.get('backend_pre_cleanup_report', '')}`",
        f"- post_cleanup_status: `{payload.get('backend_post_cleanup_status', 'not_run')}` verified=`{payload.get('backend_post_cleanup_cleanup_verified', 0)}`",
        f"- post_cleanup_report: `{payload.get('backend_post_cleanup_report', '')}`",
        '',
        '## Runtime capacity guard',
        f"- status: `{payload.get('runtime_guard_status', 'not_run')}` armed=`{payload.get('runtime_guard_armed', 0)}` tripped=`{payload.get('runtime_guard_tripped', 0)}`",
        f"- volume_dir: `{payload.get('runtime_guard_volume_dir', '')}`",
        f"- threshold_free_bytes: `{payload.get('runtime_guard_threshold_free_bytes')}` source=`{payload.get('runtime_guard_threshold_source', '')}` poll_interval_sec=`{payload.get('runtime_guard_poll_interval_sec')}` consecutive_breach_samples=`{payload.get('runtime_guard_consecutive_breach_samples')}`",
        f"- last_free_bytes: `{payload.get('runtime_guard_last_free_bytes')}` last_free_pct=`{payload.get('runtime_guard_last_free_pct')}` breach_streak=`{payload.get('runtime_guard_breach_streak')}` sample_utc=`{payload.get('runtime_guard_last_sample_utc', '')}`",
        f"- min_free_bytes: `{payload.get('runtime_guard_min_free_bytes')}` min_free_pct=`{payload.get('runtime_guard_min_free_pct')}` peak_drop_bytes=`{payload.get('runtime_guard_peak_drop_bytes')}` artifact_same_fs_growth_bytes=`{payload.get('runtime_guard_artifact_same_fs_growth_bytes')}` artifact_adjusted_peak_drop_bytes=`{payload.get('runtime_guard_artifact_adjusted_peak_drop_bytes')}` runtime_safe=`{payload.get('runtime_guard_runtime_safe')}`",
        f"- reason: `{payload.get('runtime_guard_reason', '') or 'none'}`",
        f"- report: `{payload.get('runtime_guard_report', '')}`",
        '',
        '## Capacity policy',
        f"- capacity_model_version: `{payload.get('capacity_model_version')}` compat_epoch=`{payload.get('capacity_compat_epoch')}`",
        f"- selected_target_bytes: `{payload.get('capacity_selected_target_bytes')}` published_budget_bytes=`{payload.get('capacity_published_budget_bytes')}`",
        f"- transient_stage_window_bytes: `{payload.get('capacity_transient_stage_window_bytes')}` backend_allocation_quantum_bytes=`{payload.get('capacity_backend_allocation_quantum_bytes')}`",
        f"- planned_peak_extra_bytes: `{payload.get('capacity_planned_peak_extra_bytes')}` host_reserve_bytes=`{payload.get('capacity_host_reserve_bytes')}` reserve_ratio_pct=`{payload.get('capacity_reserve_ratio_pct')}`",
        f"- admission_required_free_bytes: `{payload.get('capacity_admission_required_free_bytes')}`",
        f"- admission_ok: `{payload.get('capacity_admission_ok')}` runtime_safe=`{payload.get('capacity_runtime_safe')}` comparable_run_ok=`{payload.get('capacity_comparable_run_ok')}` status=`{payload.get('capacity_comparable_run_status')}`",
        f"- blocking_stage: `{payload.get('capacity_blocking_stage', '') or 'none'}` blocking_reason=`{payload.get('capacity_blocking_reason', '') or 'none'}`",
        f"- plan_report: `{payload.get('capacity_plan_report', '')}` verdict_report=`{payload.get('capacity_verdict_report', '')}` samples_report=`{payload.get('capacity_runtime_samples_report', '')}`",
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
        '## Pressure liveness',
        f"- pressure_liveness_status: `{payload.get('pressure_liveness_status', 'unknown')}`",
        f"- pressure_liveness_summary: `{payload.get('pressure_liveness_summary', 'unknown')}`",
        f"- pressure_terminal_outcome: `{payload.get('pressure_terminal_outcome', 'UNKNOWN')}`",
        f"- pressure_gate_throttled_count_max: `{payload.get('pressure_gate_throttled_count_max')}`",
        f"- pressure_backpressure_enter_throttled_total_max: `{payload.get('pressure_backpressure_enter_throttled_total_max')}`",
        f"- pressure_backpressure_exit_throttled_total_max: `{payload.get('pressure_backpressure_exit_throttled_total_max')}`",
        f"- pressure_backpressure_wait_wakeup_total_max: `{payload.get('pressure_backpressure_wait_wakeup_total_max')}`",
        f"- pressure_backpressure_wait_timeout_total_max: `{payload.get('pressure_backpressure_wait_timeout_total_max')}`",
        f"- pressure_queue_pending_max: `{payload.get('pressure_queue_pending_max')}`",
        f"- pressure_queue_inflight_max: `{payload.get('pressure_queue_inflight_max')}`",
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
            ])
            for row in profile_rows_input:
                run_dir = pathlib.Path(row['run_dir'])
                profile_decision_env = read_env_file(run_dir / 'decision.out')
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
                }
                profile_rows.append(summary_row)
                writer.writerow([
                    summary_row['profile'], summary_row['ws_scope'], summary_row['run_dir'], maybe_int_text(summary_row['run_rc']), summary_row['recommendation'], summary_row['bench_correctness_summary'], summary_row['mechanism_consistency_summary'],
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
