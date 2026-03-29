#!/usr/bin/env python3
from __future__ import annotations

import argparse
import os
import pathlib
from typing import Any, Dict, List, Optional

from longtest_common import (
    default_run_id,
    enable_default_test_collection_reset,
    ensure_dir,
    json_dumps,
    run_longtest_s3_capacity_guard,
    tachyon_test_object_prefixes,
    write_env_file,
    write_json,
)

DEFAULT_OUTPUT_ROOT = pathlib.Path('/Users/ender/Workspace/.tachyon-validation/maintenance')
GIB = 1024 ** 3


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description='Clean stale Tachyon objects, multipart uploads, and low-risk empty Seaweed volumes.'
    )
    parser.add_argument('--output-root', default=str(DEFAULT_OUTPUT_ROOT), help='Root directory for cleanup reports.')
    parser.add_argument('--output-dir', help='Explicit output directory.')
    parser.add_argument('--run-id', help='Stable cleanup run identifier.')
    parser.add_argument(
        '--prefix',
        action='append',
        dest='prefixes',
        default=[],
        help='Object-key prefix to inspect. May be repeated. Defaults to LT1/LT2 longtest prefixes.',
    )
    parser.add_argument(
        '--keep-token',
        action='append',
        dest='keep_tokens',
        default=[],
        help='Keep any object/multipart upload whose key contains this token. May be repeated.',
    )
    parser.add_argument(
        '--required-free-gib',
        type=float,
        default=24.0,
        help='Required free GiB after cleanup. Use 0 for best-effort cleanup without a free-space floor.',
    )
    return parser.parse_args()


def repo_root_from_script() -> pathlib.Path:
    return pathlib.Path(__file__).resolve().parents[2]


def make_output_dir(repo_root: pathlib.Path, args: argparse.Namespace) -> pathlib.Path:
    if args.output_dir:
        return pathlib.Path(args.output_dir).expanduser().resolve()
    root = pathlib.Path(args.output_root).expanduser()
    run_id = args.run_id or default_run_id('cleanup-seaweed-s3')
    return (root / run_id).resolve()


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
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
            value = value[1:-1]
        if key and (key not in env or not str(env.get(key, '')).strip()):
            env[key] = value
    return env


def enable_test_collection_reset(env: Dict[str, str]) -> None:
    enable_default_test_collection_reset(env)


def summarize_action(report: Dict[str, Any]) -> Dict[str, Any]:
    free_before = report.get('volume_free_bytes_before')
    free_after = report.get('volume_free_bytes_after')
    reclaimed_bytes: Optional[int] = None
    if isinstance(free_before, int) and isinstance(free_after, int):
        reclaimed_bytes = free_after - free_before

    deleted_object_count = int(report.get('deleted_object_count') or 0)
    aborted_upload_count = int(report.get('aborted_multipart_upload_count') or 0)
    empty_volume_candidate_count = int(report.get('empty_volume_candidate_count') or 0)
    empty_volume_deleted_count = int(report.get('empty_volume_deleted_count') or 0)
    empty_volume_delete_error_count = int(report.get('empty_volume_delete_error_count') or 0)
    empty_volume_prune_status = str(report.get('empty_volume_prune_status') or '').strip().lower()
    collection_volume_candidate_count = int(report.get('collection_volume_candidate_count') or 0)
    collection_volume_deleted_count = int(report.get('collection_volume_deleted_count') or 0)
    collection_volume_delete_error_count = int(report.get('collection_volume_delete_error_count') or 0)
    collection_volume_reset_status = str(report.get('collection_volume_reset_status') or '').strip().lower()
    object_count_after = int(report.get('object_count_after') or 0)
    multipart_upload_count_after = int(report.get('multipart_upload_count_after') or 0)
    guard_status = str(report.get('guard_status') or '').strip().lower()
    blocked_reason = str(report.get('blocked_reason') or '').strip().lower()

    action_required = 'none'
    action_reason = ''
    if guard_status == 'error' and blocked_reason == 'aws_guard_failed':
        action_required = 'restore_s3_endpoint_connectivity'
        action_reason = 'cleanup failed before object enumeration because the S3/Seaweed endpoint was unreachable'
    elif guard_status == 'blocked' and collection_volume_reset_status == 'error' and collection_volume_candidate_count > 0:
        action_required = 'seaweed_collection_volume_reset_investigation_required'
        action_reason = 'target collection volume reset hit an execution error before enough space was reclaimed'
    elif (
        guard_status == 'blocked'
        and object_count_after == 0
        and multipart_upload_count_after == 0
        and collection_volume_candidate_count > 0
        and collection_volume_deleted_count == 0
        and collection_volume_delete_error_count == 0
    ):
        action_required = 'seaweed_collection_volume_reset_required'
        action_reason = 'target collection is already empty at the object layer, but its Seaweed volumes still need direct reset to reclaim disk'
    elif guard_status == 'blocked' and empty_volume_prune_status == 'error' and empty_volume_candidate_count > 0:
        action_required = 'seaweed_empty_volume_prune_investigation_required'
        action_reason = 'empty Seaweed volume pruning hit an execution error before enough space was reclaimed'
    elif guard_status == 'blocked' and empty_volume_candidate_count > 0 and empty_volume_deleted_count == 0:
        action_required = 'seaweed_empty_volume_prune_required'
        action_reason = 'empty Seaweed volumes remain allocated and must be pruned to reclaim preallocated dat files'
    elif guard_status == 'blocked' and reclaimed_bytes is not None and reclaimed_bytes <= 0 and (
        deleted_object_count > 0 or aborted_upload_count > 0
    ):
        action_required = 'seaweed_volume_compaction_required'
        action_reason = 'object cleanup succeeded logically, but volume free bytes did not increase'
    elif guard_status == 'blocked':
        action_required = 'additional_capacity_required'
        action_reason = 'cleanup completed, but free bytes are still below the required floor'

    return {
        'volume_free_bytes_reclaimed': reclaimed_bytes,
        'action_required': action_required,
        'action_reason': action_reason,
    }


def main() -> int:
    args = parse_args()
    repo_root = repo_root_from_script()
    output_dir = make_output_dir(repo_root, args)
    run_id = args.run_id or output_dir.name
    ensure_dir(output_dir)
    env = build_runtime_env(repo_root)
    enable_test_collection_reset(env)

    prefixes = tachyon_test_object_prefixes(args.prefixes)
    keep_tokens = [token for token in args.keep_tokens if token]
    required_free_bytes = max(0, int(args.required_free_gib * GIB))

    report = run_longtest_s3_capacity_guard(
        repo_root=repo_root,
        output_dir=output_dir,
        env=env,
        current_run_tokens=keep_tokens,
        object_prefixes=prefixes,
        required_free_bytes=required_free_bytes,
        default_min_free_gib=0,
        report_name='seaweed_s3_cleanup.json',
    )
    report.update(
        {
            'run_id': run_id,
            'output_dir': str(output_dir),
            'required_free_gib': args.required_free_gib,
            'keep_tokens': keep_tokens,
        }
    )
    report.update(summarize_action(report))
    write_json(output_dir / 'seaweed_s3_cleanup.json', report)

    guard_status = str(report.get('guard_status') or '').strip().lower()
    final_status = 'SUCCESS' if guard_status in {'ok', 'disabled'} else 'BLOCKED_ENV'
    decision = 'PASS' if final_status == 'SUCCESS' else 'FAIL'

    write_env_file(
        output_dir / 'status.env',
        {
            'SEAWEED_CLEANUP_RUN_ID': run_id,
            'SEAWEED_CLEANUP_STATUS': final_status,
            'SEAWEED_CLEANUP_DECISION': decision,
            'SEAWEED_CLEANUP_REPORT': output_dir / 'seaweed_s3_cleanup.json',
            'SEAWEED_CLEANUP_GUARD_STATUS': report.get('guard_status'),
            'SEAWEED_CLEANUP_BLOCKED_REASON': report.get('blocked_reason', ''),
            'SEAWEED_CLEANUP_ACTION_REQUIRED': report.get('action_required', 'none'),
            'SEAWEED_CLEANUP_ACTION_REASON': report.get('action_reason', ''),
            'SEAWEED_CLEANUP_OBJECT_COUNT_BEFORE': report.get('object_count_before'),
            'SEAWEED_CLEANUP_DELETED_OBJECT_COUNT': report.get('deleted_object_count'),
            'SEAWEED_CLEANUP_ABORTED_MULTIPART_UPLOAD_COUNT': report.get('aborted_multipart_upload_count'),
            'SEAWEED_CLEANUP_EMPTY_VOLUME_PRUNE_STATUS': report.get('empty_volume_prune_status'),
            'SEAWEED_CLEANUP_EMPTY_VOLUME_COLLECTION': report.get('empty_volume_collection'),
            'SEAWEED_CLEANUP_EMPTY_VOLUME_CANDIDATE_COUNT': report.get('empty_volume_candidate_count'),
            'SEAWEED_CLEANUP_EMPTY_VOLUME_DELETED_COUNT': report.get('empty_volume_deleted_count'),
            'SEAWEED_CLEANUP_EMPTY_VOLUME_REMAINING_COUNT': report.get('empty_volume_remaining_candidate_count'),
            'SEAWEED_CLEANUP_EMPTY_VOLUME_DELETE_ERROR_COUNT': report.get('empty_volume_delete_error_count'),
            'SEAWEED_CLEANUP_COLLECTION_VOLUME_RESET_STATUS': report.get('collection_volume_reset_status'),
            'SEAWEED_CLEANUP_COLLECTION_VOLUME_RESET_COLLECTION': report.get('collection_volume_reset_collection'),
            'SEAWEED_CLEANUP_COLLECTION_VOLUME_CANDIDATE_COUNT': report.get('collection_volume_candidate_count'),
            'SEAWEED_CLEANUP_COLLECTION_VOLUME_DELETED_COUNT': report.get('collection_volume_deleted_count'),
            'SEAWEED_CLEANUP_COLLECTION_VOLUME_REMAINING_COUNT': report.get('collection_volume_remaining_candidate_count'),
            'SEAWEED_CLEANUP_COLLECTION_VOLUME_DELETE_ERROR_COUNT': report.get('collection_volume_delete_error_count'),
            'SEAWEED_CLEANUP_VOLUME_FREE_BYTES_BEFORE': report.get('volume_free_bytes_before'),
            'SEAWEED_CLEANUP_VOLUME_FREE_BYTES_AFTER': report.get('volume_free_bytes_after'),
            'SEAWEED_CLEANUP_VOLUME_FREE_BYTES_RECLAIMED': report.get('volume_free_bytes_reclaimed'),
        },
    )
    write_env_file(
        output_dir / 'decision.out',
        {
            'recommendation': decision,
            'status': final_status,
            'cleanup_report': output_dir / 'seaweed_s3_cleanup.json',
            'action_required': report.get('action_required', 'none'),
            'action_reason': report.get('action_reason', ''),
        },
    )

    print(json_dumps(report))
    return 0 if final_status == 'SUCCESS' else 1


if __name__ == '__main__':
    raise SystemExit(main())
