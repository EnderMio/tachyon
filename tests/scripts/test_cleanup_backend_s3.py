#!/usr/bin/env python3
from __future__ import annotations

import pathlib
import sys
import tempfile
import unittest
from unittest import mock


SCRIPT_DIR = pathlib.Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import cleanup_backend_s3
import longtest_common


class CleanupBackendS3MainTest(unittest.TestCase):
    def test_main_writes_generic_status_keys(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            repo_root = pathlib.Path(tmp_dir)
            output_dir = repo_root / '.tachyon-validation' / 'maintenance' / 'backend-cleanup'
            output_dir.mkdir(parents=True, exist_ok=True)
            report = {
                'backend_kind': 'localstack_s3',
                'guard_status': 'ok',
                'blocked_reason': '',
                'object_count_before': 2,
                'deleted_object_count': 2,
                'aborted_multipart_upload_count': 1,
                'volume_free_bytes_before': 10,
                'volume_free_bytes_after': 20,
                'cleanup_verified': 1,
            }

            with mock.patch.object(cleanup_backend_s3, 'repo_root_from_script', return_value=repo_root), \
                    mock.patch.object(cleanup_backend_s3, 'run_longtest_backend_s3_cleanup', return_value=dict(report)), \
                    mock.patch.object(sys, 'argv', ['cleanup_backend_s3.py', '--output-dir', str(output_dir), '--run-id', 'backend-run']):
                rc = cleanup_backend_s3.main()

            status_env = longtest_common.read_env_file(output_dir / 'status.env')
            decision_env = longtest_common.read_env_file(output_dir / 'decision.out')

        self.assertEqual(rc, 0)
        self.assertEqual(status_env['BACKEND_S3_CLEANUP_STATUS'], 'SUCCESS')
        self.assertEqual(status_env['BACKEND_S3_CLEANUP_BACKEND_KIND'], 'localstack_s3')
        self.assertEqual(status_env['BACKEND_S3_CLEANUP_GUARD_STATUS'], 'ok')
        self.assertEqual(status_env['BACKEND_S3_CLEANUP_CLEANUP_VERIFIED'], '1')
        self.assertEqual(status_env['BACKEND_S3_CLEANUP_DELETED_OBJECT_COUNT'], '2')
        self.assertEqual(decision_env['status'], 'SUCCESS')
        self.assertEqual(decision_env['recommendation'], 'PASS')
        self.assertEqual(decision_env['backend_kind'], 'localstack_s3')


class BackendS3CleanupGuardTest(unittest.TestCase):
    def test_run_longtest_backend_s3_cleanup_blocks_when_objects_remain_after_cleanup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            repo_root = pathlib.Path(tmp_dir)
            output_dir = repo_root / '.tachyon-validation' / 'maintenance' / 'backend-cleanup'
            runtime_root = repo_root / 'localstack-volume'
            runtime_root.mkdir(parents=True, exist_ok=True)
            env = {
                'S3_ENDPOINT': 'http://127.0.0.1:4566',
                'S3_BUCKET': 'tachyon-data',
                'LT2_RUNTIME_ROOTS': str(runtime_root),
            }
            initial_inventory = ({
                'lt2/stale.bin': {'Key': 'lt2/stale.bin', 'Size': 64},
            }, {}, [{'prefix': 'lt2/', 'object_count': 1, 'multipart_upload_count': 0}])
            remaining_inventory = ({
                'lt2/stale.bin': {'Key': 'lt2/stale.bin', 'Size': 64},
            }, {}, [{'prefix': 'lt2/', 'object_count': 1, 'multipart_upload_count': 0}])

            with mock.patch.object(longtest_common.shutil, 'which', return_value='/usr/bin/aws'), \
                    mock.patch.object(longtest_common, 'collect_s3_prefix_inventory', side_effect=[initial_inventory, remaining_inventory]), \
                    mock.patch.object(longtest_common, 'delete_s3_objects', return_value=0), \
                    mock.patch.object(longtest_common, 'abort_s3_multipart_uploads', return_value=0), \
                    mock.patch.object(longtest_common, 'stat_path_free_bytes', side_effect=[10_000, 10_000]):
                report = longtest_common.run_longtest_backend_s3_cleanup(
                    repo_root=repo_root,
                    output_dir=output_dir,
                    env=env,
                    current_run_tokens=[],
                    object_prefixes=['lt2/'],
                    required_free_bytes=1,
                    default_min_free_gib=0,
                    backend_kind='localstack_s3',
                )

        self.assertEqual(report['cleanup_verified'], 0)
        self.assertEqual(report['guard_status'], 'blocked')
        self.assertEqual(report['blocked_reason'], 'objects_or_uploads_remaining_after_cleanup')


if __name__ == '__main__':
    raise SystemExit(unittest.main())
