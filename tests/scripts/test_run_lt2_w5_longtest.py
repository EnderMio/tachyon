#!/usr/bin/env python3
from __future__ import annotations

import pathlib
import sys
import tempfile
import unittest
from unittest import mock
import argparse
import contextlib
import io
from typing import Any


SCRIPT_DIR = pathlib.Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import run_lt2_w5_longtest


class LT2RuntimeEnvTest(unittest.TestCase):
    def test_build_runtime_env_loads_missing_s3_settings_from_tachyon_env(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            repo_root = pathlib.Path(tmp_dir)
            (repo_root / 'tachyon.env').write_text(
                '\n'.join([
                    'export S3_ENDPOINT="http://host.orb.internal:9000"',
                    'export S3_BUCKET="tachyon-data"',
                    'export S3_REGION="us-east-1"',
                    '',
                ]),
                encoding='utf-8',
            )

            with mock.patch.dict('os.environ', {}, clear=True):
                env = run_lt2_w5_longtest.build_runtime_env(repo_root)

        self.assertEqual(env.get('S3_ENDPOINT'), 'http://host.orb.internal:9000')
        self.assertEqual(env.get('S3_BUCKET'), 'tachyon-data')
        self.assertEqual(env.get('S3_REGION'), 'us-east-1')

    def test_main_passes_merged_runtime_env_to_seaweed_cleanup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            repo_root = pathlib.Path(tmp_dir)
            output_dir = repo_root / '.tachyon-validation' / 'lt2-test'
            (repo_root / 'tachyon.env').write_text(
                '\n'.join([
                    'export S3_ENDPOINT="http://host.orb.internal:9000"',
                    'export S3_BUCKET="tachyon-data"',
                    'export TACHYON_POOL_SIZE="1073741824"',
                    '',
                ]),
                encoding='utf-8',
            )
            args = argparse.Namespace(
                output_root=str(output_dir.parent),
                output_dir=str(output_dir),
                run_id='lt2-env-wiring-test',
                profile_target_sec=1,
                sample_interval_sec=1,
                fd_interval_sec=1,
                mixed_read_pcts='50',
                lt_shm_ratio_pct=50,
                gt_shm_ratio_pct=150,
                profile_scope='gt_shm',
                bp_mode='auto',
                bp_wait_timeout_ms=30000,
            )
            seen: dict[str, str] = {}

            def fake_safe_run_seaweed_cleanup(*, env, **kwargs):
                seen['S3_ENDPOINT'] = env.get('S3_ENDPOINT', '')
                seen['S3_BUCKET'] = env.get('S3_BUCKET', '')
                return {
                    'status': 'error',
                    'guard_status': 'error',
                    'blocked_reason': 'synthetic_stop',
                    'cleanup_verified': 0,
                    'report_path': str(output_dir / 'seaweed_s3_cleanup_pre.json'),
                }

            with mock.patch.object(run_lt2_w5_longtest, 'parse_args', return_value=args), \
                    mock.patch.object(run_lt2_w5_longtest, 'repo_root_from_script', return_value=repo_root), \
                    mock.patch.object(run_lt2_w5_longtest, 'detect_seaweed_volume_dir', return_value=repo_root / 'seaweed-data'), \
                    mock.patch.object(run_lt2_w5_longtest, 'write_shim_wait_config', return_value=output_dir / 'shim_wait_config.env'), \
                    mock.patch.object(run_lt2_w5_longtest, 'capture_git_snapshot', return_value={}), \
                    mock.patch.object(run_lt2_w5_longtest, 'resolve_shim_wait_config', return_value={}), \
                    mock.patch.object(run_lt2_w5_longtest, 'make_seaweed_cleanup_result', side_effect=lambda *a, **k: {'status': 'not_run', 'report_path': ''}), \
                    mock.patch.object(run_lt2_w5_longtest, 'make_shm_janitor_result', side_effect=lambda *a, **k: {'status': 'not_run', 'report_path': ''}), \
                    mock.patch.object(run_lt2_w5_longtest, 'safe_run_seaweed_cleanup', side_effect=fake_safe_run_seaweed_cleanup), \
                    mock.patch.object(run_lt2_w5_longtest, 'safe_run_shm_janitor', return_value={'status': 'ok', 'report_path': str(output_dir / 'shm_janitor_post.env'), 'returncode': 0}), \
                    mock.patch.object(run_lt2_w5_longtest, 'seaweed_guard_blocks_run', return_value=True), \
                    mock.patch.object(run_lt2_w5_longtest, 'write_json'), \
                    mock.patch.object(run_lt2_w5_longtest, 'write_lt2_outputs'), \
                    mock.patch.dict('os.environ', {}, clear=True):
                stdout = io.StringIO()
                with contextlib.redirect_stdout(stdout):
                    rc = run_lt2_w5_longtest.main()

        self.assertEqual(rc, 2)
        self.assertEqual(seen.get('S3_ENDPOINT'), 'http://host.orb.internal:9000')
        self.assertEqual(seen.get('S3_BUCKET'), 'tachyon-data')

    def test_main_propagates_profile_scope_to_matrix_runner(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            repo_root = pathlib.Path(tmp_dir)
            output_dir = repo_root / '.tachyon-validation' / 'lt2-test'
            run_dir = output_dir / 'runs' / 'lt2-env-wiring-test_gt_shm_read50_write50'
            (repo_root / 'tachyon.env').write_text(
                '\n'.join([
                    'export TACHYON_POOL_SIZE="1073741824"',
                    '',
                ]),
                encoding='utf-8',
            )
            args = argparse.Namespace(
                output_root=str(output_dir.parent),
                output_dir=str(output_dir),
                run_id='lt2-env-wiring-test',
                profile_target_sec=1,
                sample_interval_sec=1,
                fd_interval_sec=1,
                mixed_read_pcts='50',
                lt_shm_ratio_pct=50,
                gt_shm_ratio_pct=150,
                profile_scope='gt_shm',
                bp_mode='auto',
                bp_wait_timeout_ms=30000,
            )
            captured: dict[str, Any] = {}
            runtime_guard = {
                'status': 'armed',
                'armed': 1,
                'tripped': 0,
                'report_path': str(output_dir / 'seaweed_runtime_capacity_guard.json'),
                'volume_dir': str(repo_root / 'seaweed-data'),
                'threshold_free_bytes': 1,
                'poll_interval_sec': 1.0,
                'consecutive_breach_samples': 2,
                'breach_streak': 0,
                'last_free_bytes': None,
                'last_sample_epoch': None,
                'last_sample_utc': '',
                'reason': '',
            }

            class FakeSampler:
                def start(self) -> None:
                    return None

                def stop(self) -> None:
                    return None

                def join(self, timeout: int | None = None) -> None:
                    return None

            class FakePopen:
                def __init__(self, cmd, cwd=None, env=None, stdout=None, stderr=None, text=None, start_new_session=None):
                    captured['cmd'] = cmd
                    captured['cwd'] = cwd
                    captured['env'] = dict(env or {})
                    captured['start_new_session'] = start_new_session

                def wait(self, timeout=None):
                    captured['timeout'] = timeout
                    return 0

                def poll(self):
                    return 0

            class FakeWatcher:
                def start(self) -> None:
                    return None

                def stop(self) -> None:
                    return None

                def join(self, timeout: int | None = None) -> None:
                    return None

                def snapshot(self) -> dict[str, Any]:
                    return dict(runtime_guard)

            def fake_load_csv_rows(path, delimiter=','):
                path = pathlib.Path(path)
                if path.name == 'matrix_summary.tsv':
                    return [{
                        'profile': 'gt_shm+read50_write50',
                        'ws_scope': '>SHM',
                        'run_dir': str(run_dir),
                        'run_rc': '0',
                        'recommendation': 'READY',
                        'decision_present': '1',
                        'decision_evidence_status': 'COMPLETE',
                        'mechanism_sample_count': '3',
                        'bench_correctness_summary': 'status=ok;read_verify_mismatches_total=0',
                        'read_miss_max': '0',
                        'range_get_requests_max': '0',
                        'range_get_bytes_max': '0',
                        'queue_depth_peak_max': '0',
                        'pool_min_free_pages': '1',
                        'pool_max_dirty_pages': '0',
                        'pool_max_pinned_pages': '0',
                    }]
                return []

            def fake_write_lt2_outputs(*, payload, **kwargs):
                captured['payload'] = dict(payload)

            with contextlib.ExitStack() as stack:
                stack.enter_context(mock.patch.object(run_lt2_w5_longtest, 'parse_args', return_value=args))
                stack.enter_context(mock.patch.object(run_lt2_w5_longtest, 'repo_root_from_script', return_value=repo_root))
                stack.enter_context(mock.patch.object(run_lt2_w5_longtest, 'detect_seaweed_volume_dir', return_value=repo_root / 'seaweed-data'))
                stack.enter_context(mock.patch.object(run_lt2_w5_longtest, 'write_shim_wait_config', return_value=output_dir / 'shim_wait_config.env'))
                stack.enter_context(mock.patch.object(run_lt2_w5_longtest, 'capture_git_snapshot', return_value={}))
                stack.enter_context(mock.patch.object(run_lt2_w5_longtest, 'resolve_shim_wait_config', return_value={}))
                stack.enter_context(mock.patch.object(run_lt2_w5_longtest, 'resolve_lt2_runtime_capacity_guard_config', return_value=dict(runtime_guard)))
                stack.enter_context(mock.patch.object(run_lt2_w5_longtest, 'make_seaweed_cleanup_result', side_effect=lambda *a, **k: {'status': 'not_run', 'report_path': ''}))
                stack.enter_context(mock.patch.object(run_lt2_w5_longtest, 'make_shm_janitor_result', side_effect=lambda *a, **k: {'status': 'not_run', 'report_path': '', 'returncode': 0}))
                stack.enter_context(mock.patch.object(run_lt2_w5_longtest, 'safe_run_seaweed_cleanup', return_value={'status': 'ok', 'report_path': str(output_dir / 'seaweed.json'), 'blocked_reason': '', 'cleanup_verified': 1}))
                stack.enter_context(mock.patch.object(run_lt2_w5_longtest, 'safe_run_shm_janitor', return_value={'status': 'ok', 'report_path': str(output_dir / 'shm_janitor.env'), 'returncode': 0, 'stdout_log': '', 'stderr_log': '', 'blocked_reason': ''}))
                stack.enter_context(mock.patch.object(run_lt2_w5_longtest, 'seaweed_guard_blocks_run', return_value=False))
                stack.enter_context(mock.patch.object(run_lt2_w5_longtest, 'LT2SystemSampler', return_value=FakeSampler()))
                stack.enter_context(mock.patch.object(run_lt2_w5_longtest, 'LT2SeaweedCapacityWatcher', return_value=FakeWatcher()))
                subprocess_mock = stack.enter_context(mock.patch.object(run_lt2_w5_longtest, 'subprocess'))
                stack.enter_context(mock.patch.object(run_lt2_w5_longtest, 'load_csv_rows', side_effect=fake_load_csv_rows))
                stack.enter_context(mock.patch.object(run_lt2_w5_longtest, 'derive_oldest_dirty_age', return_value={
                    'oldest_dirty_age_proxy_sec_max': 0.0,
                    'oldest_dirty_age_proxy_sec_last': 0.0,
                    'dirty_active_span_count': 0,
                    'final_quiesced': 1,
                }))
                stack.enter_context(mock.patch.object(run_lt2_w5_longtest, 'summarize_external_samples', return_value={
                    'worker_rss_kib_max': 0,
                    'worker_rss_kib_last': 0,
                    'worker_fd_count_max': 0,
                    'worker_fd_count_last': 0,
                }))
                stack.enter_context(mock.patch.object(run_lt2_w5_longtest, 'write_json'))
                stack.enter_context(mock.patch.object(run_lt2_w5_longtest, 'write_lt2_outputs', side_effect=fake_write_lt2_outputs))
                stack.enter_context(mock.patch.dict('os.environ', {}, clear=True))
                subprocess_mock.Popen = FakePopen
                subprocess_mock.TimeoutExpired = run_lt2_w5_longtest.subprocess.TimeoutExpired
                with contextlib.redirect_stdout(io.StringIO()):
                    rc = run_lt2_w5_longtest.main()

        self.assertEqual(rc, 0)
        self.assertEqual(captured['env']['W5_KE7_PROFILE_SCOPE'], 'gt_shm')
        self.assertEqual(captured['payload']['profile_scope'], 'gt_shm')
        self.assertEqual(captured['payload']['profile_count'], 1)
        self.assertEqual(captured['payload']['final_status'], 'SUCCESS')

    def test_profile_ready_requires_decision_and_complete_evidence(self) -> None:
        ready_row = {
            'run_rc': 0,
            'recommendation': 'READY',
            'decision_present': 1,
            'decision_evidence_status': 'COMPLETE',
            'bench_correctness_summary': 'status=ok;read_verify_mismatches_total=0',
        }
        self.assertTrue(run_lt2_w5_longtest.profile_ready(ready_row))

        missing_decision_row = dict(ready_row, decision_present=0)
        self.assertFalse(run_lt2_w5_longtest.profile_ready(missing_decision_row))

        missing_evidence_row = dict(ready_row, decision_evidence_status='MISSING')
        self.assertFalse(run_lt2_w5_longtest.profile_ready(missing_evidence_row))

        insufficient_correctness_row = dict(ready_row, bench_correctness_summary='insufficient_evidence')
        self.assertFalse(run_lt2_w5_longtest.profile_ready(insufficient_correctness_row))

    def test_disabled_seaweed_guard_does_not_block_run(self) -> None:
        self.assertFalse(
            run_lt2_w5_longtest.seaweed_guard_blocks_run(
                {'status': 'disabled', 'blocked_reason': 'disabled_by_env'}
            )
        )

    def test_main_starts_seaweed_cleanup_monitor_with_run_token(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            repo_root = pathlib.Path(tmp_dir)
            output_dir = repo_root / '.tachyon-validation' / 'lt2-test'
            run_dir = output_dir / 'runs' / 'lt2-env-wiring-test_gt_shm_read50_write50'
            (repo_root / 'tachyon.env').write_text(
                '\n'.join([
                    'export S3_ENDPOINT="http://host.orb.internal:9000"',
                    'export S3_BUCKET="tachyon-data"',
                    'export TACHYON_POOL_SIZE="1073741824"',
                    '',
                ]),
                encoding='utf-8',
            )
            args = argparse.Namespace(
                output_root=str(output_dir.parent),
                output_dir=str(output_dir),
                run_id='lt2-env-wiring-test',
                profile_target_sec=1,
                sample_interval_sec=1,
                fd_interval_sec=1,
                mixed_read_pcts='50',
                lt_shm_ratio_pct=50,
                gt_shm_ratio_pct=150,
                profile_scope='gt_shm',
                bp_mode='auto',
                bp_wait_timeout_ms=30000,
            )
            captured: dict[str, Any] = {}
            runtime_guard = {
                'status': 'armed',
                'armed': 1,
                'tripped': 0,
                'report_path': str(output_dir / 'seaweed_runtime_capacity_guard.json'),
                'volume_dir': str(repo_root / 'seaweed-data'),
                'threshold_free_bytes': 1,
                'poll_interval_sec': 1.0,
                'consecutive_breach_samples': 2,
                'breach_streak': 0,
                'last_free_bytes': None,
                'last_sample_epoch': None,
                'last_sample_utc': '',
                'reason': '',
            }

            class FakeSampler:
                def start(self) -> None:
                    return None

                def stop(self) -> None:
                    return None

                def join(self, timeout: int | None = None) -> None:
                    return None

            class FakePopen:
                def __init__(self, cmd, cwd=None, env=None, stdout=None, stderr=None, text=None, start_new_session=None):
                    captured['cmd'] = cmd
                    captured['cwd'] = cwd
                    captured['env'] = dict(env or {})
                    captured['start_new_session'] = start_new_session
                    self.pid = 4321

                def wait(self, timeout=None):
                    captured['timeout'] = timeout
                    return 0

                def poll(self):
                    return 0

            fake_watcher = mock.Mock()
            fake_watcher.snapshot.return_value = dict(runtime_guard)

            def fake_load_csv_rows(path, delimiter=','):
                path = pathlib.Path(path)
                if path.name == 'matrix_summary.tsv':
                    return [{
                        'profile': 'gt_shm+read50_write50',
                        'ws_scope': '>SHM',
                        'run_dir': str(run_dir),
                        'run_rc': '0',
                        'recommendation': 'READY',
                        'decision_present': '1',
                        'decision_evidence_status': 'COMPLETE',
                        'mechanism_sample_count': '3',
                        'bench_correctness_summary': 'status=ok;read_verify_mismatches_total=0',
                        'read_miss_max': '0',
                        'range_get_requests_max': '0',
                        'range_get_bytes_max': '0',
                        'queue_depth_peak_max': '0',
                        'pool_min_free_pages': '1',
                        'pool_max_dirty_pages': '0',
                        'pool_max_pinned_pages': '0',
                    }]
                return []

            with contextlib.ExitStack() as stack:
                stack.enter_context(mock.patch.object(run_lt2_w5_longtest, 'parse_args', return_value=args))
                stack.enter_context(mock.patch.object(run_lt2_w5_longtest, 'repo_root_from_script', return_value=repo_root))
                stack.enter_context(mock.patch.object(run_lt2_w5_longtest, 'detect_seaweed_volume_dir', return_value=repo_root / 'seaweed-data'))
                stack.enter_context(mock.patch.object(run_lt2_w5_longtest, 'write_shim_wait_config', return_value=output_dir / 'shim_wait_config.env'))
                stack.enter_context(mock.patch.object(run_lt2_w5_longtest, 'capture_git_snapshot', return_value={}))
                stack.enter_context(mock.patch.object(run_lt2_w5_longtest, 'resolve_shim_wait_config', return_value={}))
                stack.enter_context(mock.patch.object(run_lt2_w5_longtest, 'resolve_lt2_runtime_capacity_guard_config', return_value=dict(runtime_guard)))
                stack.enter_context(mock.patch.object(run_lt2_w5_longtest, 'make_seaweed_cleanup_result', side_effect=lambda *a, **k: {'status': 'not_run', 'report_path': ''}))
                stack.enter_context(mock.patch.object(run_lt2_w5_longtest, 'make_shm_janitor_result', side_effect=lambda *a, **k: {'status': 'not_run', 'report_path': '', 'returncode': 0}))
                stack.enter_context(mock.patch.object(run_lt2_w5_longtest, 'safe_run_seaweed_cleanup', return_value={'status': 'ok', 'report_path': str(output_dir / 'seaweed.json'), 'blocked_reason': '', 'cleanup_verified': 1}))
                stack.enter_context(mock.patch.object(run_lt2_w5_longtest, 'safe_run_shm_janitor', return_value={'status': 'ok', 'report_path': str(output_dir / 'shm_janitor.env'), 'returncode': 0, 'stdout_log': '', 'stderr_log': '', 'blocked_reason': ''}))
                stack.enter_context(mock.patch.object(run_lt2_w5_longtest, 'seaweed_guard_blocks_run', return_value=False))
                stack.enter_context(mock.patch.object(run_lt2_w5_longtest, 'LT2SystemSampler', return_value=FakeSampler()))
                stack.enter_context(mock.patch.object(run_lt2_w5_longtest, 'LT2SeaweedCapacityWatcher', return_value=fake_watcher))
                subprocess_mock = stack.enter_context(mock.patch.object(run_lt2_w5_longtest, 'subprocess'))
                stack.enter_context(mock.patch.object(run_lt2_w5_longtest, 'load_csv_rows', side_effect=fake_load_csv_rows))
                stack.enter_context(mock.patch.object(run_lt2_w5_longtest, 'derive_oldest_dirty_age', return_value={
                    'oldest_dirty_age_proxy_sec_max': 0.0,
                    'oldest_dirty_age_proxy_sec_last': 0.0,
                    'dirty_active_span_count': 0,
                    'final_quiesced': 1,
                }))
                stack.enter_context(mock.patch.object(run_lt2_w5_longtest, 'summarize_external_samples', return_value={
                    'worker_rss_kib_max': 0,
                    'worker_rss_kib_last': 0,
                    'worker_fd_count_max': 0,
                    'worker_fd_count_last': 0,
                }))
                stack.enter_context(mock.patch.object(run_lt2_w5_longtest, 'write_json'))
                stack.enter_context(mock.patch.object(run_lt2_w5_longtest, 'write_lt2_outputs'))
                stack.enter_context(mock.patch.dict('os.environ', {}, clear=True))
                subprocess_mock.Popen = FakePopen
                subprocess_mock.TimeoutExpired = run_lt2_w5_longtest.subprocess.TimeoutExpired
                with contextlib.redirect_stdout(io.StringIO()):
                    rc = run_lt2_w5_longtest.main()

            self.assertEqual(rc, 0)
            fake_watcher.start.assert_called_once()
            fake_watcher.stop.assert_called_once()
            fake_watcher.join.assert_called_once()


if __name__ == '__main__':
    unittest.main()
