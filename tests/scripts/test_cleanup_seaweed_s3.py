#!/usr/bin/env python3
from __future__ import annotations

import pathlib
import sys
import tempfile
import unittest
from unittest import mock
from typing import Any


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

    def test_collect_seaweed_collection_volumes_keeps_nonempty_matching_collection(self) -> None:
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
                                    'DeleteCount': 7,
                                    'DeletedByteCount': 8192,
                                    'Size': 16384,
                                },
                                {
                                    'Id': 155,
                                    'Collection': 'xixquant-lake',
                                    'FileCount': 9,
                                    'DeleteCount': 0,
                                    'DeletedByteCount': 0,
                                    'Size': 2048,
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
                return {'locations': [{'url': '192.168.97.6:8080', 'grpcPort': 18080, 'publicUrl': '192.168.97.6:8080'}]}
            if 'dir/lookup?volumeId=429' in url:
                return {'locations': [{'url': '192.168.97.6:8080', 'grpcPort': 18080, 'publicUrl': '192.168.97.6:8080'}]}
            raise AssertionError(f'unexpected url: {url}')

        with mock.patch.object(longtest_common, '_http_get_json', side_effect=fake_http_get_json):
            candidates = longtest_common.collect_seaweed_collection_volumes(
                'http://host.orb.internal:9333',
                'tachyon-data',
            )

        self.assertEqual([candidate['volume_id'] for candidate in candidates], [428, 429])
        self.assertEqual(candidates[1]['file_count'], 3)
        self.assertEqual(candidates[1]['deleted_byte_count'], 8192)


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


class SeaweedCollectionVolumeResetTest(unittest.TestCase):
    def test_maybe_reset_seaweed_collection_volumes_deletes_target_collection_when_bucket_empty(self) -> None:
        repo_root = pathlib.Path('/tmp/tachyon-test-repo')
        volume_dir = pathlib.Path('/tmp/tachyon-seaweed-volume')
        env = {
            'S3_BUCKET': 'tachyon-data',
            'LONGTEST_SEAWEED_MASTER_URL': 'http://host.orb.internal:9333',
            'LONGTEST_SEAWEED_RESET_COLLECTION_VOLUMES': '1',
        }
        candidates = [
            {
                'volume_id': 428,
                'collection': 'tachyon-data',
                'server_url': '192.168.97.6:8080',
                'grpc_port': 18080,
                'file_count': 0,
                'size': 8,
            },
            {
                'volume_id': 429,
                'collection': 'tachyon-data',
                'server_url': '192.168.97.6:8080',
                'grpc_port': 18080,
                'file_count': 3,
                'size': 16384,
            },
        ]

        with mock.patch.object(longtest_common, 'collect_seaweed_collection_volumes', side_effect=[candidates, []]), \
                mock.patch.object(longtest_common, 'delete_seaweed_volume_over_grpc_http', return_value={
                    'ok': 1,
                    'grpc_status': '0',
                    'error': '',
                }) as delete_mock, \
                mock.patch.object(longtest_common, 'stat_path_free_bytes', return_value=80):
            report = longtest_common.maybe_reset_seaweed_collection_volumes(
                repo_root=repo_root,
                env=env,
                floor_bytes=64,
                volume_dir=volume_dir,
                free_before_reset=12,
                object_count_after=0,
                multipart_upload_count_after=0,
            )

        self.assertEqual(report['collection_volume_reset_status'], 'ok')
        self.assertEqual(report['collection_volume_candidate_count'], 2)
        self.assertEqual(report['collection_volume_deleted_count'], 2)
        self.assertEqual(report['collection_volume_remaining_candidate_count'], 0)
        self.assertEqual(report['collection_volume_free_bytes_before'], 12)
        self.assertEqual(report['collection_volume_free_bytes_after'], 80)
        self.assertEqual(delete_mock.call_count, 2)
        self.assertTrue(all(call.kwargs['only_empty'] is False for call in delete_mock.call_args_list))

    def test_maybe_reset_seaweed_collection_volumes_ignores_floor_for_allowlisted_bucket(self) -> None:
        repo_root = pathlib.Path('/tmp/tachyon-test-repo')
        volume_dir = pathlib.Path('/tmp/tachyon-seaweed-volume')
        env = {
            'S3_BUCKET': 'tachyon-data',
            'LONGTEST_SEAWEED_MASTER_URL': 'http://host.orb.internal:9333',
            'LONGTEST_SEAWEED_RESET_COLLECTION_VOLUMES': '1',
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

        with mock.patch.object(longtest_common, 'collect_seaweed_collection_volumes', side_effect=[candidates, []]), \
                mock.patch.object(longtest_common, 'delete_seaweed_volume_over_grpc_http', return_value={
                    'ok': 1,
                    'grpc_status': '0',
                    'error': '',
                }) as delete_mock, \
                mock.patch.object(longtest_common, 'stat_path_free_bytes', return_value=80):
            report = longtest_common.maybe_reset_seaweed_collection_volumes(
                repo_root=repo_root,
                env=env,
                floor_bytes=64,
                volume_dir=volume_dir,
                free_before_reset=80,
                object_count_after=0,
                multipart_upload_count_after=0,
            )

        delete_mock.assert_called_once()
        self.assertEqual(report['collection_volume_reset_status'], 'ok')
        self.assertEqual(report['collection_volume_deleted_count'], 1)

    def test_maybe_reset_seaweed_collection_volumes_ignores_floor_zero_for_allowlisted_bucket(self) -> None:
        repo_root = pathlib.Path('/tmp/tachyon-test-repo')
        volume_dir = pathlib.Path('/tmp/tachyon-seaweed-volume')
        env = {
            'S3_BUCKET': 'tachyon-data',
            'LONGTEST_SEAWEED_MASTER_URL': 'http://host.orb.internal:9333',
            'LONGTEST_SEAWEED_RESET_COLLECTION_VOLUMES': '1',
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

        with mock.patch.object(longtest_common, 'collect_seaweed_collection_volumes', side_effect=[candidates, []]), \
                mock.patch.object(longtest_common, 'delete_seaweed_volume_over_grpc_http', return_value={
                    'ok': 1,
                    'grpc_status': '0',
                    'error': '',
                }) as delete_mock, \
                mock.patch.object(longtest_common, 'stat_path_free_bytes', return_value=80):
            report = longtest_common.maybe_reset_seaweed_collection_volumes(
                repo_root=repo_root,
                env=env,
                floor_bytes=0,
                volume_dir=volume_dir,
                free_before_reset=80,
                object_count_after=0,
                multipart_upload_count_after=0,
            )

        delete_mock.assert_called_once()
        self.assertEqual(report['collection_volume_reset_status'], 'ok')
        self.assertEqual(report['collection_volume_deleted_count'], 1)

    def test_maybe_reset_seaweed_collection_volumes_keeps_floor_brake_for_non_allowlisted_bucket(self) -> None:
        repo_root = pathlib.Path('/tmp/tachyon-test-repo')
        volume_dir = pathlib.Path('/tmp/tachyon-seaweed-volume')
        env = {
            'S3_BUCKET': 'shared-bucket',
            'LONGTEST_SEAWEED_MASTER_URL': 'http://host.orb.internal:9333',
            'LONGTEST_SEAWEED_RESET_COLLECTION_VOLUMES': '1',
        }

        with mock.patch.object(longtest_common, 'collect_seaweed_collection_volumes') as collect_mock:
            report = longtest_common.maybe_reset_seaweed_collection_volumes(
                repo_root=repo_root,
                env=env,
                floor_bytes=64,
                volume_dir=volume_dir,
                free_before_reset=80,
                object_count_after=0,
                multipart_upload_count_after=0,
            )

        collect_mock.assert_not_called()
        self.assertEqual(report['collection_volume_reset_status'], 'not_run')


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


class SeaweedCollectionResetDefaultsTest(unittest.TestCase):
    def test_enable_default_test_collection_reset_sets_flags_for_allowlisted_bucket(self) -> None:
        env = {
            'S3_BUCKET': 'tachyon-data',
        }

        longtest_common.enable_default_test_collection_reset(env)

        self.assertEqual(env['LONGTEST_SEAWEED_RESET_COLLECTION_VOLUMES'], '1')
        self.assertEqual(env['LONGTEST_SEAWEED_RESET_COLLECTION'], 'tachyon-data')

    def test_enable_default_test_collection_reset_skips_non_allowlisted_bucket(self) -> None:
        env = {
            'S3_BUCKET': 'shared-bucket',
        }

        longtest_common.enable_default_test_collection_reset(env)

        self.assertNotIn('LONGTEST_SEAWEED_RESET_COLLECTION_VOLUMES', env)
        self.assertNotIn('LONGTEST_SEAWEED_RESET_COLLECTION', env)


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
                    default_min_free_gib=0,
                )

        vacuum_mock.assert_not_called()
        self.assertEqual(report['guard_status'], 'blocked')
        self.assertEqual(report['blocked_reason'], 'empty_volume_prune_incomplete')
        self.assertEqual(report['empty_volume_prune_status'], 'error')

    def test_run_longtest_s3_capacity_guard_uses_collection_reset_before_vacuum_when_enabled(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            repo_root = pathlib.Path(tmp_dir) / 'repo'
            output_dir = pathlib.Path(tmp_dir) / 'out'
            repo_root.mkdir(parents=True, exist_ok=True)
            env = {
                'S3_ENDPOINT': 'http://host.orb.internal:9000',
                'S3_BUCKET': 'tachyon-data',
                'LONGTEST_SEAWEED_RESET_COLLECTION_VOLUMES': '1',
            }
            collection_reset_report = {
                'collection_volume_reset_status': 'ok',
                'collection_volume_reset_collection': 'tachyon-data',
                'collection_volume_candidate_count': 2,
                'collection_volume_candidate_ids': [428, 429],
                'collection_volume_deleted_count': 2,
                'collection_volume_remaining_candidate_count': 0,
                'collection_volume_remaining_candidate_ids': [],
                'collection_volume_delete_error_count': 0,
                'collection_volume_delete_errors': [],
                'collection_volume_free_bytes_before': 10,
                'collection_volume_free_bytes_after': 90,
                'collection_volume_error_detail': '',
            }

            with mock.patch.object(longtest_common.shutil, 'which', return_value='/usr/bin/aws'), \
                    mock.patch.object(longtest_common, 'detect_seaweed_volume_dir', return_value=repo_root), \
                    mock.patch.object(longtest_common, 'stat_path_free_bytes', side_effect=[10, 10]), \
                    mock.patch.object(longtest_common, 'collect_s3_prefix_inventory', side_effect=[({}, {}, []), ({}, {}, [])]), \
                    mock.patch.object(longtest_common, 'maybe_prune_empty_seaweed_volumes', return_value={
                        'empty_volume_prune_status': 'ok',
                        'empty_volume_collection': 'tachyon-data',
                        'empty_volume_candidate_count': 0,
                        'empty_volume_candidate_ids': [],
                        'empty_volume_remaining_candidate_count': 0,
                        'empty_volume_remaining_candidate_ids': [],
                        'empty_volume_deleted_count': 0,
                        'empty_volume_delete_error_count': 0,
                        'empty_volume_delete_errors': [],
                        'empty_volume_free_bytes_before': 10,
                        'empty_volume_free_bytes_after': 10,
                        'empty_volume_error_detail': '',
                    }), \
                    mock.patch.object(longtest_common, 'maybe_reset_seaweed_collection_volumes', return_value=collection_reset_report), \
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

        vacuum_mock.assert_not_called()
        self.assertEqual(report['guard_status'], 'ok')
        self.assertEqual(report['collection_volume_reset_status'], 'ok')
        self.assertEqual(report['collection_volume_deleted_count'], 2)

    def test_run_longtest_s3_capacity_guard_auto_enables_collection_reset_for_allowlisted_test_bucket(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            repo_root = pathlib.Path(tmp_dir) / 'repo'
            output_dir = pathlib.Path(tmp_dir) / 'out'
            repo_root.mkdir(parents=True, exist_ok=True)
            env = {
                'S3_ENDPOINT': 'http://host.orb.internal:9000',
                'S3_BUCKET': 'tachyon-data',
            }
            captured: dict[str, Any] = {}
            collection_reset_report = {
                'collection_volume_reset_status': 'ok',
                'collection_volume_reset_collection': 'tachyon-data',
                'collection_volume_candidate_count': 2,
                'collection_volume_candidate_ids': [428, 429],
                'collection_volume_deleted_count': 2,
                'collection_volume_remaining_candidate_count': 0,
                'collection_volume_remaining_candidate_ids': [],
                'collection_volume_delete_error_count': 0,
                'collection_volume_delete_errors': [],
                'collection_volume_free_bytes_before': 10,
                'collection_volume_free_bytes_after': 90,
                'collection_volume_error_detail': '',
            }

            def fake_collection_reset(*, env, **kwargs):
                captured['env'] = dict(env)
                return dict(collection_reset_report)

            with mock.patch.object(longtest_common.shutil, 'which', return_value='/usr/bin/aws'), \
                    mock.patch.object(longtest_common, 'detect_seaweed_volume_dir', return_value=repo_root), \
                    mock.patch.object(longtest_common, 'stat_path_free_bytes', side_effect=[10, 10]), \
                    mock.patch.object(longtest_common, 'collect_s3_prefix_inventory', side_effect=[({}, {}, []), ({}, {}, [])]), \
                    mock.patch.object(longtest_common, 'maybe_prune_empty_seaweed_volumes', return_value={
                        'empty_volume_prune_status': 'ok',
                        'empty_volume_collection': 'tachyon-data',
                        'empty_volume_candidate_count': 0,
                        'empty_volume_candidate_ids': [],
                        'empty_volume_remaining_candidate_count': 0,
                        'empty_volume_remaining_candidate_ids': [],
                        'empty_volume_deleted_count': 0,
                        'empty_volume_delete_error_count': 0,
                        'empty_volume_delete_errors': [],
                        'empty_volume_free_bytes_before': 10,
                        'empty_volume_free_bytes_after': 10,
                        'empty_volume_error_detail': '',
                    }), \
                    mock.patch.object(longtest_common, 'maybe_reset_seaweed_collection_volumes', side_effect=fake_collection_reset), \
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

        vacuum_mock.assert_not_called()
        self.assertEqual(captured['env']['LONGTEST_SEAWEED_RESET_COLLECTION_VOLUMES'], '1')
        self.assertEqual(captured['env']['LONGTEST_SEAWEED_RESET_COLLECTION'], 'tachyon-data')
        self.assertEqual(report['guard_status'], 'ok')
        self.assertEqual(report['collection_volume_reset_status'], 'ok')

    def test_run_longtest_s3_capacity_guard_enforces_zero_occupancy_for_allowlisted_bucket_above_floor(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            repo_root = pathlib.Path(tmp_dir) / 'repo'
            output_dir = pathlib.Path(tmp_dir) / 'out'
            repo_root.mkdir(parents=True, exist_ok=True)
            env = {
                'S3_ENDPOINT': 'http://host.orb.internal:9000',
                'S3_BUCKET': 'tachyon-data',
            }
            collection_reset_report = {
                'collection_volume_reset_status': 'error',
                'collection_volume_reset_collection': 'tachyon-data',
                'collection_volume_candidate_count': 1,
                'collection_volume_candidate_ids': [428],
                'collection_volume_delete_attempted_count': 1,
                'collection_volume_deleted_count': 0,
                'collection_volume_remaining_candidate_count': 1,
                'collection_volume_remaining_candidate_ids': [428],
                'collection_volume_delete_error_count': 0,
                'collection_volume_delete_errors': [],
                'collection_volume_free_bytes_before': 50,
                'collection_volume_free_bytes_after': 50,
                'collection_volume_error_detail': '',
            }

            with mock.patch.object(longtest_common.shutil, 'which', return_value='/usr/bin/aws'), \
                    mock.patch.object(longtest_common, 'detect_seaweed_volume_dir', return_value=repo_root), \
                    mock.patch.object(longtest_common, 'stat_path_free_bytes', side_effect=[50, 50]), \
                    mock.patch.object(longtest_common, 'collect_s3_prefix_inventory', side_effect=[({}, {}, []), ({}, {}, [])]), \
                    mock.patch.object(longtest_common, 'maybe_prune_empty_seaweed_volumes') as prune_mock, \
                    mock.patch.object(longtest_common, 'maybe_reset_seaweed_collection_volumes', return_value=collection_reset_report) as reset_mock, \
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
        reset_mock.assert_called_once()
        vacuum_mock.assert_not_called()
        self.assertEqual(report['guard_status'], 'blocked')
        self.assertEqual(report['blocked_reason'], 'collection_volume_reset_incomplete')
        self.assertEqual(report['collection_volume_reset_status'], 'error')

    def test_run_longtest_s3_capacity_guard_keeps_floor_semantics_for_non_allowlisted_bucket_above_floor(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            repo_root = pathlib.Path(tmp_dir) / 'repo'
            output_dir = pathlib.Path(tmp_dir) / 'out'
            repo_root.mkdir(parents=True, exist_ok=True)
            env = {
                'S3_ENDPOINT': 'http://host.orb.internal:9000',
                'S3_BUCKET': 'shared-bucket',
                'LONGTEST_SEAWEED_RESET_COLLECTION_VOLUMES': '1',
            }

            with mock.patch.object(longtest_common.shutil, 'which', return_value='/usr/bin/aws'), \
                    mock.patch.object(longtest_common, 'detect_seaweed_volume_dir', return_value=repo_root), \
                    mock.patch.object(longtest_common, 'stat_path_free_bytes', side_effect=[50, 50]), \
                    mock.patch.object(longtest_common, 'collect_s3_prefix_inventory', side_effect=[({}, {}, []), ({}, {}, [])]), \
                    mock.patch.object(longtest_common, 'maybe_prune_empty_seaweed_volumes') as prune_mock, \
                    mock.patch.object(longtest_common, 'maybe_reset_seaweed_collection_volumes') as reset_mock, \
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
        reset_mock.assert_not_called()
        vacuum_mock.assert_not_called()
        self.assertEqual(report['guard_status'], 'ok')
        self.assertEqual(report['collection_volume_reset_status'], 'not_run')

    def test_run_longtest_s3_capacity_guard_blocks_allowlisted_bucket_when_volume_dir_unknown(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            repo_root = pathlib.Path(tmp_dir) / 'repo'
            output_dir = pathlib.Path(tmp_dir) / 'out'
            repo_root.mkdir(parents=True, exist_ok=True)
            env = {
                'S3_ENDPOINT': 'http://host.orb.internal:9000',
                'S3_BUCKET': 'tachyon-data',
            }
            collection_reset_report = {
                'collection_volume_reset_status': 'error',
                'collection_volume_reset_collection': 'tachyon-data',
                'collection_volume_candidate_count': 1,
                'collection_volume_candidate_ids': [428],
                'collection_volume_delete_attempted_count': 1,
                'collection_volume_deleted_count': 0,
                'collection_volume_remaining_candidate_count': 1,
                'collection_volume_remaining_candidate_ids': [428],
                'collection_volume_delete_error_count': 0,
                'collection_volume_delete_errors': [],
                'collection_volume_free_bytes_before': None,
                'collection_volume_free_bytes_after': None,
                'collection_volume_error_detail': '',
            }

            with mock.patch.object(longtest_common.shutil, 'which', return_value='/usr/bin/aws'), \
                    mock.patch.object(longtest_common, 'detect_seaweed_volume_dir', return_value=None), \
                    mock.patch.object(longtest_common, 'stat_path_free_bytes', return_value=None), \
                    mock.patch.object(longtest_common, 'collect_s3_prefix_inventory', side_effect=[({}, {}, []), ({}, {}, [])]), \
                    mock.patch.object(longtest_common, 'maybe_prune_empty_seaweed_volumes') as prune_mock, \
                    mock.patch.object(longtest_common, 'maybe_reset_seaweed_collection_volumes', return_value=collection_reset_report) as reset_mock, \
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
        reset_mock.assert_called_once()
        vacuum_mock.assert_not_called()
        self.assertEqual(report['guard_status'], 'blocked')
        self.assertEqual(report['blocked_reason'], 'collection_volume_reset_incomplete')
        self.assertEqual(report['collection_volume_reset_status'], 'error')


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

    def test_summarize_action_prefers_collection_reset_follow_up(self) -> None:
        summary = cleanup_seaweed_s3.summarize_action(
            {
                'guard_status': 'blocked',
                'object_count_after': 0,
                'multipart_upload_count_after': 0,
                'collection_volume_reset_status': 'not_run',
                'collection_volume_candidate_count': 3,
                'collection_volume_deleted_count': 0,
                'volume_free_bytes_before': 10,
                'volume_free_bytes_after': 10,
            }
        )

        self.assertEqual(summary['action_required'], 'seaweed_collection_volume_reset_required')

    def test_main_enables_collection_reset_for_tachyon_data_bucket(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = pathlib.Path(tmp_dir)
            output_dir = tmp_path / 'out'
            captured: dict[str, Any] = {}

            def fake_guard(*, env, **kwargs):
                captured['env'] = dict(env)
                return {
                    'guard_status': 'ok',
                    'blocked_reason': '',
                    'object_count_before': 0,
                    'object_count_after': 0,
                    'deleted_object_count': 0,
                    'aborted_multipart_upload_count': 0,
                    'multipart_upload_count_after': 0,
                    'empty_volume_prune_status': 'not_run',
                    'empty_volume_collection': '',
                    'empty_volume_candidate_count': 0,
                    'empty_volume_deleted_count': 0,
                    'empty_volume_remaining_candidate_count': 0,
                    'empty_volume_delete_error_count': 0,
                    'collection_volume_reset_status': 'not_run',
                    'collection_volume_reset_collection': 'tachyon-data',
                    'collection_volume_candidate_count': 0,
                    'collection_volume_deleted_count': 0,
                    'collection_volume_remaining_candidate_count': 0,
                    'collection_volume_delete_error_count': 0,
                    'volume_free_bytes_before': 10,
                    'volume_free_bytes_after': 10,
                }

            with mock.patch.object(cleanup_seaweed_s3, 'repo_root_from_script', return_value=tmp_path), \
                    mock.patch.object(cleanup_seaweed_s3, 'run_longtest_s3_capacity_guard', side_effect=fake_guard), \
                    mock.patch.object(sys, 'argv', ['cleanup_seaweed_s3.py', '--output-dir', str(output_dir), '--run-id', 'reset-run']), \
                    mock.patch.dict('os.environ', {'S3_ENDPOINT': 'http://host.orb.internal:9000', 'S3_BUCKET': 'tachyon-data'}, clear=True):
                rc = cleanup_seaweed_s3.main()

            self.assertEqual(rc, 0)
            self.assertEqual(captured['env']['LONGTEST_SEAWEED_RESET_COLLECTION_VOLUMES'], '1')
            self.assertEqual(captured['env']['LONGTEST_SEAWEED_RESET_COLLECTION'], 'tachyon-data')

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

    def test_main_loads_missing_s3_settings_from_tachyon_env(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            repo_root = pathlib.Path(tmp_dir)
            output_dir = repo_root / 'out'
            (repo_root / 'tachyon.env').write_text(
                '\n'.join([
                    'export S3_ENDPOINT="http://host.orb.internal:9000"',
                    'export S3_BUCKET="tachyon-data"',
                    '',
                ]),
                encoding='utf-8',
            )
            captured: dict[str, Any] = {}

            def fake_guard(*, env, **kwargs):
                captured['env'] = dict(env)
                return {
                    'guard_status': 'ok',
                    'blocked_reason': '',
                    'object_count_before': 0,
                    'deleted_object_count': 0,
                    'aborted_multipart_upload_count': 0,
                    'empty_volume_prune_status': 'not_run',
                    'empty_volume_collection': '',
                    'empty_volume_candidate_count': 0,
                    'empty_volume_deleted_count': 0,
                    'empty_volume_remaining_candidate_count': 0,
                    'empty_volume_delete_error_count': 0,
                    'volume_free_bytes_before': 10,
                    'volume_free_bytes_after': 10,
                }

            with mock.patch.object(cleanup_seaweed_s3, 'repo_root_from_script', return_value=repo_root), \
                    mock.patch.object(cleanup_seaweed_s3, 'run_longtest_s3_capacity_guard', side_effect=fake_guard), \
                    mock.patch.object(sys, 'argv', ['cleanup_seaweed_s3.py', '--output-dir', str(output_dir), '--run-id', 'env-run']), \
                    mock.patch.dict('os.environ', {}, clear=True):
                rc = cleanup_seaweed_s3.main()

            self.assertEqual(rc, 0)
            self.assertEqual(captured['env']['S3_ENDPOINT'], 'http://host.orb.internal:9000')
            self.assertEqual(captured['env']['S3_BUCKET'], 'tachyon-data')


if __name__ == '__main__':
    unittest.main()
