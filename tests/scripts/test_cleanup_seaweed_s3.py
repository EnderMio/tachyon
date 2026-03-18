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

import longtest_common
import cleanup_seaweed_s3


class SeaweedVolumeDeleteFrameTest(unittest.TestCase):
    def test_build_volume_delete_frame_encodes_only_empty_request(self) -> None:
        frame = longtest_common.build_seaweed_volume_delete_frame(428, only_empty=True)
        self.assertEqual(frame, bytes.fromhex('000000000508ac031001'))


class SeaweedVolumeDeleteTransportTest(unittest.TestCase):
    def test_detect_seaweed_volume_delete_curl_args_falls_back_to_http2(self) -> None:
        help_output = """
Usage: curl [options...] <url>
     --http2      Use HTTP/2
"""
        completed = mock.Mock(returncode=0, stdout=help_output, stderr='')

        with mock.patch.object(longtest_common.shutil, 'which', return_value='/usr/bin/curl'), \
                mock.patch.object(longtest_common.subprocess, 'run', return_value=completed):
            self.assertEqual(longtest_common.detect_seaweed_volume_delete_curl_args(), ['--http2'])


class SeaweedEmptyVolumeCollectionTest(unittest.TestCase):
    def test_collect_empty_seaweed_volumes_filters_nonempty_and_other_collections(self) -> None:
        volume_status_payload = {
            'Volumes': {
                'DataCenters': {
                    'DefaultDataCenter': {
                        'DefaultRack': {
                            '192.168.97.6:8080': [
                                {
                                    'Id': 428,
                                    'Collection': 'tachyon-data',
                                    'FileCount': 0,
                                    'DeleteCount': 0,
                                    'DeletedByteCount': 0,
                                    'Size': 8,
                                },
                                {
                                    'Id': 429,
                                    'Collection': 'tachyon-data',
                                    'FileCount': 3,
                                    'DeleteCount': 0,
                                    'DeletedByteCount': 0,
                                    'Size': 1024,
                                },
                                {
                                    'Id': 155,
                                    'Collection': 'xixquant-lake',
                                    'FileCount': 0,
                                    'DeleteCount': 0,
                                    'DeletedByteCount': 0,
                                    'Size': 8,
                                },
                            ]
                        }
                    }
                }
            }
        }

        def fake_http_get_json(url: str, *, timeout: int = 10):
            del timeout
            if url.endswith('/vol/status?pretty=y'):
                return volume_status_payload
            if 'dir/lookup?volumeId=428' in url:
                return {
                    'locations': [
                        {
                            'url': '192.168.97.5:8080',
                            'grpcPort': 17070,
                            'publicUrl': '192.168.97.5:8080',
                        },
                        {
                            'url': 'seaweed-volume-2.internal:8080',
                            'grpcPort': 18080,
                            'publicUrl': '192.168.97.6:8080',
                        }
                    ]
                }
            raise AssertionError(f'unexpected url: {url}')

        with mock.patch.object(longtest_common, '_http_get_json', side_effect=fake_http_get_json):
            candidates = longtest_common.collect_empty_seaweed_volumes(
                'http://host.orb.internal:9333',
                'tachyon-data',
            )

        self.assertEqual([candidate['volume_id'] for candidate in candidates], [428])
        self.assertEqual(candidates[0]['server_url'], '192.168.97.6:8080')
        self.assertEqual(candidates[0]['grpc_port'], 18080)


class SeaweedEmptyVolumePruneTest(unittest.TestCase):
    def test_maybe_prune_empty_seaweed_volumes_deletes_candidates_and_updates_free_bytes(self) -> None:
        repo_root = pathlib.Path('/tmp/tachyon-test-repo')
        volume_dir = pathlib.Path('/tmp/tachyon-seaweed-volume')
        env = {
            'S3_BUCKET': 'tachyon-data',
            'LONGTEST_SEAWEED_MASTER_URL': 'http://host.orb.internal:9333',
        }
        candidates = [
            {
                'volume_id': 428,
                'collection': 'tachyon-data',
                'server_url': '192.168.97.6:8080',
                'grpc_port': 18080,
                'file_count': 0,
                'size': 8,
            }
        ]

        with mock.patch.object(longtest_common, 'collect_empty_seaweed_volumes', side_effect=[candidates, []]), \
                mock.patch.object(longtest_common, 'delete_empty_seaweed_volume_over_grpc_http', return_value={
                    'ok': 1,
                    'grpc_status': '0',
                    'error': '',
                }), \
                mock.patch.object(longtest_common, 'stat_path_free_bytes', return_value=31):
            report = longtest_common.maybe_prune_empty_seaweed_volumes(
                repo_root=repo_root,
                env=env,
                floor_bytes=40,
                volume_dir=volume_dir,
                free_before_prune=30,
            )

        self.assertEqual(report['empty_volume_prune_status'], 'ok')
        self.assertEqual(report['empty_volume_candidate_count'], 1)
        self.assertEqual(report['empty_volume_deleted_count'], 1)
        self.assertEqual(report['empty_volume_remaining_candidate_count'], 0)
        self.assertEqual(report['empty_volume_free_bytes_before'], 30)
        self.assertEqual(report['empty_volume_free_bytes_after'], 31)


class SeaweedVolumeDirDetectionTest(unittest.TestCase):
    def test_detect_seaweed_volume_dir_finds_workspace_volume_from_worktree_repo_root(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            workspace_root = pathlib.Path(tmp_dir)
            repo_root = workspace_root / 'Tachyon' / '.worktrees' / 'fix-lt2-prethrottle'
            repo_root.mkdir(parents=True, exist_ok=True)
            expected_volume_dir = workspace_root / '.seaweed-extra-volume'
            expected_volume_dir.mkdir(parents=True, exist_ok=True)

            detected = longtest_common.detect_seaweed_volume_dir(repo_root, env={})

        self.assertEqual(detected, expected_volume_dir)


class SeaweedGuardStatusTest(unittest.TestCase):
    def test_run_longtest_s3_capacity_guard_reports_empty_volume_fields_even_when_prune_not_needed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            repo_root = pathlib.Path(tmp_dir) / 'repo'
            output_dir = pathlib.Path(tmp_dir) / 'out'
            repo_root.mkdir(parents=True, exist_ok=True)
            env = {
                'S3_ENDPOINT': 'http://host.orb.internal:9000',
                'S3_BUCKET': 'tachyon-data',
            }

            with mock.patch.object(longtest_common.shutil, 'which', return_value='/usr/bin/aws'), \
                    mock.patch.object(longtest_common, 'detect_seaweed_volume_dir', return_value=repo_root), \
                    mock.patch.object(longtest_common, 'stat_path_free_bytes', side_effect=[50, 50]), \
                    mock.patch.object(longtest_common, 'collect_s3_prefix_inventory', side_effect=[({}, {}, []), ({}, {}, [])]), \
                    mock.patch.object(longtest_common, 'maybe_prune_empty_seaweed_volumes') as prune_mock, \
                    mock.patch.object(longtest_common, 'maybe_vacuum_seaweed_volumes') as vacuum_mock:
                report = longtest_common.run_longtest_s3_capacity_guard(
                    repo_root=repo_root,
                    output_dir=output_dir,
                    env=env,
                    current_run_tokens=[],
                    object_prefixes=['tachyon/manual_'],
                    required_free_bytes=20,
                    default_min_free_gib=0,
                )

        prune_mock.assert_not_called()
        vacuum_mock.assert_not_called()
        self.assertEqual(report['guard_status'], 'ok')
        self.assertEqual(report['empty_volume_prune_status'], 'not_run')
        self.assertEqual(report['empty_volume_remaining_candidate_count'], 0)
        self.assertEqual(report['empty_volume_remaining_candidate_ids'], [])

    def test_run_longtest_s3_capacity_guard_blocks_when_empty_volume_prune_is_incomplete(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            repo_root = pathlib.Path(tmp_dir) / 'repo'
            output_dir = pathlib.Path(tmp_dir) / 'out'
            repo_root.mkdir(parents=True, exist_ok=True)
            env = {
                'S3_ENDPOINT': 'http://host.orb.internal:9000',
                'S3_BUCKET': 'tachyon-data',
            }
            prune_report = {
                'empty_volume_prune_status': 'error',
                'empty_volume_master_url': 'http://host.orb.internal:9333',
                'empty_volume_collection': 'tachyon-data',
                'empty_volume_candidate_count': 1,
                'empty_volume_candidate_ids': [428],
                'empty_volume_remaining_candidate_count': 1,
                'empty_volume_remaining_candidate_ids': [428],
                'empty_volume_delete_attempted_count': 1,
                'empty_volume_deleted_count': 1,
                'empty_volume_delete_error_count': 1,
                'empty_volume_delete_errors': [{'volume_id': 428, 'error': 'grpc_status_5'}],
                'empty_volume_error_detail': '',
                'empty_volume_free_bytes_before': 10,
                'empty_volume_free_bytes_after': 50 * longtest_common.LONGTEST_GIB,
            }

            with mock.patch.object(longtest_common.shutil, 'which', return_value='/usr/bin/aws'), \
                    mock.patch.object(longtest_common, 'detect_seaweed_volume_dir', return_value=repo_root), \
                    mock.patch.object(longtest_common, 'stat_path_free_bytes', side_effect=[10, 10]), \
                    mock.patch.object(longtest_common, 'collect_s3_prefix_inventory', side_effect=[({}, {}, []), ({}, {}, [])]), \
                    mock.patch.object(longtest_common, 'maybe_prune_empty_seaweed_volumes', return_value=prune_report), \
                    mock.patch.object(longtest_common, 'maybe_vacuum_seaweed_volumes') as vacuum_mock:
                report = longtest_common.run_longtest_s3_capacity_guard(
                    repo_root=repo_root,
                    output_dir=output_dir,
                    env=env,
                    current_run_tokens=[],
                    object_prefixes=['tachyon/manual_'],
                    required_free_bytes=20,
                )

        vacuum_mock.assert_not_called()
        self.assertEqual(report['guard_status'], 'blocked')
        self.assertEqual(report['blocked_reason'], 'empty_volume_prune_incomplete')
        self.assertEqual(report['empty_volume_prune_status'], 'error')


class CleanupSeaweedS3ReportingTest(unittest.TestCase):
    def test_summarize_action_prefers_empty_volume_follow_up(self) -> None:
        summary = cleanup_seaweed_s3.summarize_action(
            {
                'guard_status': 'blocked',
                'empty_volume_prune_status': 'error',
                'empty_volume_candidate_count': 2,
                'empty_volume_deleted_count': 1,
                'empty_volume_delete_error_count': 1,
                'volume_free_bytes_before': 10,
                'volume_free_bytes_after': 15,
            }
        )

        self.assertEqual(summary['action_required'], 'seaweed_empty_volume_prune_investigation_required')
        self.assertEqual(summary['volume_free_bytes_reclaimed'], 5)

    def test_main_exports_documented_empty_volume_fields(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = pathlib.Path(tmp_dir)
            output_dir = tmp_path / 'out'
            report = {
                'guard_status': 'blocked',
                'blocked_reason': 'empty_volume_prune_incomplete',
                'object_count_before': 5,
                'deleted_object_count': 5,
                'aborted_multipart_upload_count': 2,
                'empty_volume_prune_status': 'error',
                'empty_volume_collection': 'tachyon-data',
                'empty_volume_candidate_count': 3,
                'empty_volume_deleted_count': 1,
                'empty_volume_remaining_candidate_count': 2,
                'empty_volume_delete_error_count': 1,
                'volume_free_bytes_before': 10,
                'volume_free_bytes_after': 20,
            }

            with mock.patch.object(cleanup_seaweed_s3, 'repo_root_from_script', return_value=tmp_path), \
                    mock.patch.object(cleanup_seaweed_s3, 'run_longtest_s3_capacity_guard', return_value=dict(report)), \
                    mock.patch.object(sys, 'argv', ['cleanup_seaweed_s3.py', '--output-dir', str(output_dir), '--run-id', 'run-1']):
                rc = cleanup_seaweed_s3.main()

            self.assertEqual(rc, 1)
            status_env = longtest_common.read_env_file(output_dir / 'status.env')
            self.assertEqual(status_env['SEAWEED_CLEANUP_EMPTY_VOLUME_PRUNE_STATUS'], 'error')
            self.assertEqual(status_env['SEAWEED_CLEANUP_EMPTY_VOLUME_COLLECTION'], 'tachyon-data')
            self.assertEqual(status_env['SEAWEED_CLEANUP_EMPTY_VOLUME_CANDIDATE_COUNT'], '3')
            self.assertEqual(status_env['SEAWEED_CLEANUP_EMPTY_VOLUME_DELETED_COUNT'], '1')
            self.assertEqual(status_env['SEAWEED_CLEANUP_EMPTY_VOLUME_REMAINING_COUNT'], '2')
            self.assertEqual(status_env['SEAWEED_CLEANUP_EMPTY_VOLUME_DELETE_ERROR_COUNT'], '1')

    def test_main_treats_disabled_guard_as_success(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = pathlib.Path(tmp_dir)
            output_dir = tmp_path / 'out'
            report = {
                'guard_status': 'disabled',
                'blocked_reason': 'disabled_by_env',
                'object_count_before': 0,
                'deleted_object_count': 0,
                'aborted_multipart_upload_count': 0,
                'empty_volume_prune_status': 'disabled',
                'empty_volume_collection': '',
                'empty_volume_candidate_count': 0,
                'empty_volume_deleted_count': 0,
                'empty_volume_remaining_candidate_count': 0,
                'empty_volume_delete_error_count': 0,
                'volume_free_bytes_before': 10,
                'volume_free_bytes_after': 10,
            }

            with mock.patch.object(cleanup_seaweed_s3, 'repo_root_from_script', return_value=tmp_path), \
                    mock.patch.object(cleanup_seaweed_s3, 'run_longtest_s3_capacity_guard', return_value=dict(report)), \
                    mock.patch.object(sys, 'argv', ['cleanup_seaweed_s3.py', '--output-dir', str(output_dir), '--run-id', 'run-disabled']):
                rc = cleanup_seaweed_s3.main()

            self.assertEqual(rc, 0)
            status_env = longtest_common.read_env_file(output_dir / 'status.env')
            self.assertEqual(status_env['SEAWEED_CLEANUP_STATUS'], 'SUCCESS')
            self.assertEqual(status_env['SEAWEED_CLEANUP_DECISION'], 'PASS')


if __name__ == '__main__':
    unittest.main()
