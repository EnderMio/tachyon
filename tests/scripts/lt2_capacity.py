#!/usr/bin/env python3
from __future__ import annotations

import json
import os
import pathlib
import subprocess
import threading
import time
from typing import Any, Dict, List, Optional, Sequence

from longtest_common import (
    detect_backend_runtime_root,
    json_dumps,
    parse_optional_float,
    parse_optional_int,
    stat_path_free_bytes,
    utc_iso,
    write_json,
)

LT2_CAPACITY_MODEL_VERSION = 'lt2_capacity_v1'
LT2_CAPACITY_COMPAT_EPOCH = 1
RUNTIME_CAPACITY_GUARD_REPORT_NAME = 'runtime_capacity_guard.json'
CAPACITY_PLAN_REPORT_NAME = 'capacity_plan.json'
CAPACITY_RUNTIME_TIMESERIES_NAME = 'capacity_runtime.jsonl'
CAPACITY_VERDICT_REPORT_NAME = 'capacity_verdict.json'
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
DEFAULT_TACHYON_BP_MODE = 'auto'
DEFAULT_TACHYON_EVICTION_TARGET_FREE_RATIO_PCT = 35.0


def clamp_int(value: int, lower: int, upper: int) -> int:
    return max(lower, min(upper, int(value)))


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


def normalize_subprocess_stream_text(value: Any) -> str:
    if value is None:
        return ''
    if isinstance(value, bytes):
        return value.decode('utf-8', errors='replace')
    return str(value)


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


def resolve_backpressure_mode(env: Dict[str, str]) -> str:
    mode = str(env.get('TACHYON_BP_MODE') or '').strip().lower()
    return mode if mode in {'auto', 'off'} else DEFAULT_TACHYON_BP_MODE


def resolve_eviction_target_free_ratio_pct(env: Dict[str, str]) -> float:
    ratio_pct = parse_optional_float(env.get('TACHYON_EVICTION_TARGET_FREE_RATIO_PCT'))
    if ratio_pct is None:
        return DEFAULT_TACHYON_EVICTION_TARGET_FREE_RATIO_PCT
    return max(0.0, min(100.0, float(ratio_pct)))


def derive_liveness_floor_open_pages(pool_total_pages: int, target_free_ratio_pct: float) -> Optional[int]:
    if pool_total_pages <= 0:
        return None
    target_free_pages = max(1, int((pool_total_pages * target_free_ratio_pct) / 100.0))
    target_free_pages = min(pool_total_pages, target_free_pages)
    if target_free_pages >= pool_total_pages:
        return 1
    return max(1, pool_total_pages - target_free_pages + 1)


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
    bp_mode = resolve_backpressure_mode(env)
    eviction_target_free_ratio_pct = resolve_eviction_target_free_ratio_pct(env)
    comparable_pressure_pages = derived_backpressure_low_pages
    comparable_pressure_source = 'derived_auto_backpressure_low_pages'
    if bp_mode == 'off':
        comparable_pressure_pages = derive_liveness_floor_open_pages(
            pool_total_pages,
            eviction_target_free_ratio_pct,
        )
        comparable_pressure_source = 'derived_off_liveness_floor'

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
        'bp_mode': bp_mode,
        'eviction_target_free_ratio_pct': eviction_target_free_ratio_pct,
        'comparable_pressure_pages': comparable_pressure_pages,
        'comparable_pressure_pages_source': comparable_pressure_source,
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
            'bp_mode': runtime_knobs['bp_mode'],
            'eviction_target_free_ratio_pct': runtime_knobs['eviction_target_free_ratio_pct'],
            'comparable_pressure_pages': runtime_knobs['comparable_pressure_pages'],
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
        'bp_mode': runtime_knobs['bp_mode'],
        'eviction_target_free_ratio_pct': runtime_knobs['eviction_target_free_ratio_pct'],
        'comparable_pressure_pages': runtime_knobs['comparable_pressure_pages'],
        'comparable_pressure_pages_source': runtime_knobs['comparable_pressure_pages_source'],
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
        self.terminate_fn = terminate_fn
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
            if self.terminate_fn is not None:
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
        float(
            poll_interval_sec
            if poll_interval_sec is not None and poll_interval_sec > 0
            else DEFAULT_LT2_RUNTIME_GUARD_POLL_INTERVAL_SEC
        ),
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
    primary_root = (
        select_primary_host_snapshot(host_snapshots)
        if host_snapshots
        else capture_filesystem_identity(volume_dir)
    )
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
