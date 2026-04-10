#!/usr/bin/env python3
from __future__ import annotations

import argparse
import pathlib
from typing import Any, Dict, List, Optional

from longtest_common import (
    build_repo_runtime_env,
    default_run_id,
    ensure_dir,
    json_dumps,
    run_longtest_backend_s3_cleanup,
    tachyon_test_object_prefixes,
    write_env_file,
    write_json,
)

DEFAULT_OUTPUT_ROOT = pathlib.Path('/Users/ender/Workspace/.tachyon-validation/maintenance')
GIB = 1024 ** 3


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description='Clean stale Tachyon objects and multipart uploads from the configured local S3 backend.'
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
    parser.add_argument(
        '--backend-kind',
        default='generic_s3',
        help='Backend profile kind for the active local S3 runtime.',
    )
    return parser.parse_args()


def repo_root_from_script() -> pathlib.Path:
    return pathlib.Path(__file__).resolve().parents[2]


def make_output_dir(repo_root: pathlib.Path, args: argparse.Namespace) -> pathlib.Path:
    if args.output_dir:
        return pathlib.Path(args.output_dir).expanduser().resolve()
    root = pathlib.Path(args.output_root).expanduser()
    run_id = args.run_id or default_run_id('cleanup-backend-s3')
    return (root / run_id).resolve()


def build_runtime_env(repo_root: pathlib.Path) -> Dict[str, str]:
    return build_repo_runtime_env(repo_root)


def summarize_action(report: Dict[str, Any]) -> Dict[str, Any]:
    free_before = report.get('volume_free_bytes_before')
    free_after = report.get('volume_free_bytes_after')
    reclaimed_bytes: Optional[int] = None
    if isinstance(free_before, int) and isinstance(free_after, int):
        reclaimed_bytes = free_after - free_before

    guard_status = str(report.get('guard_status') or '').strip().lower()
    blocked_reason = str(report.get('blocked_reason') or '').strip().lower()

    action_required = 'none'
    action_reason = ''
    if guard_status == 'error' and blocked_reason == 'aws_guard_failed':
        action_required = 'restore_s3_endpoint_connectivity'
        action_reason = 'cleanup failed before object enumeration because the configured S3 endpoint was unreachable'
    elif guard_status == 'blocked' and blocked_reason == 'objects_or_uploads_remaining_after_cleanup':
        action_required = 'investigate_stale_backend_objects'
        action_reason = 'cleanup left stale objects or multipart uploads behind, so LT2 must not reuse this backend state'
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

    prefixes = tachyon_test_object_prefixes(args.prefixes)
    keep_tokens = [token for token in args.keep_tokens if token]
    required_free_bytes = max(0, int(args.required_free_gib * GIB))

    report = run_longtest_backend_s3_cleanup(
        repo_root=repo_root,
        output_dir=output_dir,
        env=env,
        current_run_tokens=keep_tokens,
        object_prefixes=prefixes,
        required_free_bytes=required_free_bytes,
        default_min_free_gib=0,
        report_name='backend_s3_cleanup.json',
        backend_kind=args.backend_kind,
    )
    backend_kind = str(report.get('backend_kind') or args.backend_kind or 'generic_s3').strip().lower() or 'generic_s3'
    backend_profile_version = str(report.get('backend_profile_version') or f'{backend_kind}_v1')
    cleanup_verified = 1 if int(report.get('cleanup_verified') or 0) != 0 else 0
    report.update(
        {
            'backend_kind': backend_kind,
            'backend_profile_version': backend_profile_version,
            'run_id': run_id,
            'output_dir': str(output_dir),
            'required_free_gib': args.required_free_gib,
            'keep_tokens': keep_tokens,
            'cleanup_verified': cleanup_verified,
        }
    )
    report.update(summarize_action(report))
    write_json(output_dir / 'backend_s3_cleanup.json', report)

    guard_status = str(report.get('guard_status') or '').strip().lower()
    final_status = 'SUCCESS' if guard_status in {'ok', 'disabled'} else 'BLOCKED_ENV'
    decision = 'PASS' if final_status == 'SUCCESS' else 'FAIL'

    write_env_file(
        output_dir / 'status.env',
        {
            'BACKEND_S3_CLEANUP_RUN_ID': run_id,
            'BACKEND_S3_CLEANUP_STATUS': final_status,
            'BACKEND_S3_CLEANUP_DECISION': decision,
            'BACKEND_S3_CLEANUP_BACKEND_KIND': backend_kind,
            'BACKEND_S3_CLEANUP_BACKEND_PROFILE_VERSION': backend_profile_version,
            'BACKEND_S3_CLEANUP_REPORT': output_dir / 'backend_s3_cleanup.json',
            'BACKEND_S3_CLEANUP_GUARD_STATUS': report.get('guard_status'),
            'BACKEND_S3_CLEANUP_BLOCKED_REASON': report.get('blocked_reason', ''),
            'BACKEND_S3_CLEANUP_CLEANUP_VERIFIED': cleanup_verified,
            'BACKEND_S3_CLEANUP_ACTION_REQUIRED': report.get('action_required', 'none'),
            'BACKEND_S3_CLEANUP_ACTION_REASON': report.get('action_reason', ''),
            'BACKEND_S3_CLEANUP_OBJECT_COUNT_BEFORE': report.get('object_count_before'),
            'BACKEND_S3_CLEANUP_DELETED_OBJECT_COUNT': report.get('deleted_object_count'),
            'BACKEND_S3_CLEANUP_ABORTED_MULTIPART_UPLOAD_COUNT': report.get('aborted_multipart_upload_count'),
            'BACKEND_S3_CLEANUP_RUNTIME_ROOT': report.get('runtime_root', ''),
            'BACKEND_S3_CLEANUP_VOLUME_FREE_BYTES_BEFORE': report.get('volume_free_bytes_before'),
            'BACKEND_S3_CLEANUP_VOLUME_FREE_BYTES_AFTER': report.get('volume_free_bytes_after'),
            'BACKEND_S3_CLEANUP_VOLUME_FREE_BYTES_RECLAIMED': report.get('volume_free_bytes_reclaimed'),
        },
    )
    write_env_file(
        output_dir / 'decision.out',
        {
            'recommendation': decision,
            'status': final_status,
            'backend_kind': backend_kind,
            'backend_profile_version': backend_profile_version,
            'guard_status': report.get('guard_status'),
            'blocked_reason': report.get('blocked_reason', ''),
            'cleanup_verified': cleanup_verified,
            'cleanup_report': output_dir / 'backend_s3_cleanup.json',
            'action_required': report.get('action_required', 'none'),
            'action_reason': report.get('action_reason', ''),
        },
    )

    print(json_dumps(report))
    return 0 if final_status == 'SUCCESS' else 1


if __name__ == '__main__':
    raise SystemExit(main())
