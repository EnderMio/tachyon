#!/usr/bin/env python3
from __future__ import annotations

import argparse
import contextlib
import io
import json
import pathlib
import sys
import tempfile
import unittest
from unittest import mock


SCRIPT_DIR = pathlib.Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import run_lt2_w5_longtest
import longtest_common


class LT2SeaweedCapacityWatcherConfigTest(unittest.TestCase):
    def test_resolve_config_uses_hardened_floor_defaults_without_env_overrides(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            matrix_root = pathlib.Path(tmp_dir)
            volume_dir = matrix_root / 'seaweed-volume'
            volume_dir.mkdir()

            config = run_lt2_w5_longtest.resolve_lt2_runtime_capacity_guard_config(
                {},
                matrix_root=matrix_root,
                volume_dir=volume_dir,
                default_threshold_bytes=8 * 1024 ** 3,
            )

            self.assertEqual(config['threshold_free_bytes'], 48 * 1024 ** 3)
            self.assertEqual(config['poll_interval_sec'], 1.0)
            self.assertEqual(config['consecutive_breach_samples'], 2)

    def test_resolve_config_doubles_large_default_threshold_without_env_overrides(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            matrix_root = pathlib.Path(tmp_dir)
            volume_dir = matrix_root / 'seaweed-volume'
            volume_dir.mkdir()

            config = run_lt2_w5_longtest.resolve_lt2_runtime_capacity_guard_config(
                {},
                matrix_root=matrix_root,
                volume_dir=volume_dir,
                default_threshold_bytes=30 * 1024 ** 3,
            )

            self.assertEqual(config['threshold_free_bytes'], 60 * 1024 ** 3)
            self.assertEqual(config['poll_interval_sec'], 1.0)
            self.assertEqual(config['consecutive_breach_samples'], 2)

    def test_resolve_config_prefers_env_overrides_over_hardened_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            matrix_root = pathlib.Path(tmp_dir)
            volume_dir = matrix_root / 'seaweed-volume'
            volume_dir.mkdir()

            config = run_lt2_w5_longtest.resolve_lt2_runtime_capacity_guard_config(
                {
                    'LT2_SEAWEED_RUNTIME_MIN_FREE_BYTES': '123456789',
                    'LT2_SEAWEED_RUNTIME_POLL_INTERVAL_SEC': '2.5',
                    'LT2_SEAWEED_RUNTIME_CONSECUTIVE_BREACH_SAMPLES': '4',
                },
                matrix_root=matrix_root,
                volume_dir=volume_dir,
                default_threshold_bytes=30 * 1024 ** 3,
            )

            self.assertEqual(config['threshold_free_bytes'], 123456789)
            self.assertEqual(config['poll_interval_sec'], 2.5)
            self.assertEqual(config['consecutive_breach_samples'], 4)


class LT2SeaweedCapacityWatcherTest(unittest.TestCase):
    def test_watcher_trips_after_consecutive_low_free_space_samples(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            matrix_root = pathlib.Path(tmp_dir)
            stderr_buffer = io.StringIO()
            terminate_calls: list[str] = []
            samples = iter([90, 80])

            watcher = run_lt2_w5_longtest.LT2SeaweedCapacityWatcher(
                matrix_root=matrix_root,
                volume_dir=matrix_root,
                free_bytes_threshold=100,
                poll_interval_sec=0.01,
                consecutive_breach_samples=2,
                proc=mock.Mock(),
                stderr_fp=stderr_buffer,
                sample_free_bytes=lambda _: next(samples),
                terminate_fn=lambda proc, *, stderr_fp, reason: terminate_calls.append(reason),
            )

            first = watcher.sample_once()
            second = watcher.sample_once()

            report = json.loads((matrix_root / 'seaweed_runtime_capacity_guard.json').read_text(encoding='utf-8'))

            self.assertEqual(first['status'], 'armed')
            self.assertEqual(first['breach_streak'], 1)
            self.assertEqual(second['status'], 'tripped')
            self.assertEqual(second['breach_streak'], 2)
            self.assertEqual(second['last_free_bytes'], 80)
            self.assertEqual(len(terminate_calls), 1)
            self.assertIn('seaweed_runtime_capacity_breach', terminate_calls[0])
            self.assertEqual(report['status'], 'tripped')
            self.assertEqual(report['threshold_free_bytes'], 100)
            self.assertEqual(report['last_free_bytes'], 80)

    def test_watcher_does_not_trip_on_healthy_samples(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            matrix_root = pathlib.Path(tmp_dir)
            terminate_calls: list[str] = []
            samples = iter([140, 160, 120])

            watcher = run_lt2_w5_longtest.LT2SeaweedCapacityWatcher(
                matrix_root=matrix_root,
                volume_dir=matrix_root,
                free_bytes_threshold=100,
                poll_interval_sec=0.01,
                consecutive_breach_samples=2,
                proc=mock.Mock(),
                stderr_fp=io.StringIO(),
                sample_free_bytes=lambda _: next(samples),
                terminate_fn=lambda proc, *, stderr_fp, reason: terminate_calls.append(reason),
            )

            watcher.sample_once()
            watcher.sample_once()
            last = watcher.sample_once()

            self.assertEqual(last['status'], 'armed')
            self.assertEqual(last['tripped'], 0)
            self.assertEqual(last['breach_streak'], 0)
            self.assertEqual(last['last_free_bytes'], 120)
            self.assertEqual(terminate_calls, [])


class LT2MainCapacityWatcherTest(unittest.TestCase):
    def test_main_blocks_when_runtime_guard_volume_dir_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            repo_root = pathlib.Path(tmp_dir)
            output_dir = repo_root / '.tachyon-validation' / 'lt2-capacity-test'
            output_dir.mkdir(parents=True, exist_ok=True)
            (repo_root / 'tachyon.env').write_text(
                'export TACHYON_POOL_SIZE="1073741824"\n'
                'export TACHYON_BACKEND_BUDGET_BYTES="2147483648"\n',
                encoding='utf-8',
            )
            args = argparse.Namespace(
                output_root=str(output_dir.parent),
                output_dir=str(output_dir),
                run_id='lt2-runtime-guard-volume-dir-missing-test',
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

            with mock.patch.object(run_lt2_w5_longtest, 'parse_args', return_value=args), \
                    mock.patch.object(run_lt2_w5_longtest, 'repo_root_from_script', return_value=repo_root), \
                    mock.patch.object(run_lt2_w5_longtest, 'write_shim_wait_config', return_value=output_dir / 'shim_wait_config.env'), \
                    mock.patch.object(run_lt2_w5_longtest, 'capture_git_snapshot', return_value={}), \
                    mock.patch.object(run_lt2_w5_longtest, 'resolve_shim_wait_config', return_value={}), \
                    mock.patch.object(run_lt2_w5_longtest, 'detect_seaweed_volume_dir', return_value=None), \
                    mock.patch.object(run_lt2_w5_longtest, 'make_seaweed_cleanup_result', side_effect=lambda *a, **k: {'status': 'not_run', 'report_path': str(output_dir / 'seaweed.json'), 'blocked_reason': '', 'cleanup_verified': 0}), \
                    mock.patch.object(run_lt2_w5_longtest, 'make_shm_janitor_result', side_effect=lambda *a, **k: {'status': 'not_run', 'report_path': str(output_dir / 'shm_janitor.env'), 'returncode': 0, 'stdout_log': '', 'stderr_log': '', 'blocked_reason': ''}), \
                    mock.patch.object(run_lt2_w5_longtest, 'safe_run_seaweed_cleanup', return_value={'status': 'ok', 'report_path': str(output_dir / 'seaweed.json'), 'blocked_reason': '', 'cleanup_verified': 1}), \
                    mock.patch.object(run_lt2_w5_longtest, 'safe_run_shm_janitor', return_value={'status': 'ok', 'report_path': str(output_dir / 'shm_janitor.env'), 'returncode': 0, 'stdout_log': '', 'stderr_log': '', 'blocked_reason': ''}), \
                    mock.patch.object(run_lt2_w5_longtest, 'seaweed_guard_blocks_run', return_value=False), \
                    mock.patch.object(run_lt2_w5_longtest, 'subprocess') as subprocess_mock, \
                    mock.patch.dict('os.environ', {}, clear=True):
                subprocess_mock.Popen.side_effect = AssertionError('subprocess.Popen should not be reached')
                subprocess_mock.TimeoutExpired = run_lt2_w5_longtest.subprocess.TimeoutExpired
                with contextlib.redirect_stdout(io.StringIO()):
                    rc = run_lt2_w5_longtest.main()

            status_env = longtest_common.read_env_file(output_dir / 'status.env')
            decision_env = longtest_common.read_env_file(output_dir / 'decision.out')
            manifest = json.loads((output_dir / 'manifest.json').read_text(encoding='utf-8'))
            guard_report_path = output_dir / 'seaweed_runtime_capacity_guard.json'
            guard_report = json.loads(guard_report_path.read_text(encoding='utf-8'))

            self.assertEqual(rc, 2)
            self.assertEqual(status_env['LT2_STATUS'], 'BLOCKED_ENV')
            self.assertEqual(status_env['LT2_FAILURE_STAGE'], 'seaweed_runtime_guard_unavailable')
            self.assertIn('volume_dir_missing', status_env['LT2_FAILURE_REASON'])
            self.assertEqual(status_env['LT2_SEAWEED_RUNTIME_GUARD_STATUS'], 'volume_dir_missing')
            self.assertEqual(status_env['LT2_SEAWEED_RUNTIME_GUARD_ARMED'], '0')
            self.assertEqual(decision_env['failure_stage'], 'seaweed_runtime_guard_unavailable')
            self.assertIn('volume_dir_missing', decision_env['failure_reason'])
            self.assertEqual(decision_env['LT2_SEAWEED_RUNTIME_GUARD_REPORT'], str(guard_report_path))
            self.assertEqual(manifest['final_status'], 'BLOCKED_ENV')
            self.assertEqual(manifest['failure_stage'], 'seaweed_runtime_guard_unavailable')
            self.assertIn('volume_dir_missing', manifest['failure_reason'])
            self.assertEqual(manifest['seaweed_runtime_guard_status'], 'volume_dir_missing')
            self.assertEqual(guard_report['status'], 'volume_dir_missing')
            self.assertEqual(guard_report['armed'], 0)
            self.assertTrue(guard_report['reason'])

    def test_main_surfaces_distinct_failure_stage_and_runtime_guard_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            repo_root = pathlib.Path(tmp_dir)
            output_dir = repo_root / '.tachyon-validation' / 'lt2-capacity-test'
            output_dir.mkdir(parents=True, exist_ok=True)
            (repo_root / 'tachyon.env').write_text(
                'export TACHYON_POOL_SIZE="1073741824"\n'
                'export TACHYON_BACKEND_BUDGET_BYTES="2147483648"\n',
                encoding='utf-8',
            )
            guard_report_path = output_dir / 'seaweed_runtime_capacity_guard.json'
            longtest_common.write_json(guard_report_path, {
                'status': 'tripped',
                'armed': 1,
                'tripped': 1,
                'threshold_free_bytes': 123,
                'last_free_bytes': 45,
                'reason': 'seaweed_runtime_capacity_breach: free_bytes=45 threshold=123',
            })
            args = argparse.Namespace(
                output_root=str(output_dir.parent),
                output_dir=str(output_dir),
                run_id='lt2-runtime-capacity-guard-test',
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

            class FakeSampler:
                def start(self) -> None:
                    return None

                def stop(self) -> None:
                    return None

                def join(self, timeout: int | None = None) -> None:
                    return None

            class FakeWatcher:
                def __init__(self, *args, **kwargs) -> None:
                    self.output_path = guard_report_path

                def start(self) -> None:
                    return None

                def stop(self) -> None:
                    return None

                def join(self, timeout: int | None = None) -> None:
                    return None

                def snapshot(self) -> dict[str, object]:
                    return {
                        'status': 'tripped',
                        'armed': 1,
                        'tripped': 1,
                        'threshold_free_bytes': 123,
                        'poll_interval_sec': 1.0,
                        'consecutive_breach_samples': 2,
                        'breach_streak': 2,
                        'last_free_bytes': 45,
                        'reason': 'seaweed_runtime_capacity_breach: free_bytes=45 threshold=123',
                        'report_path': str(guard_report_path),
                        'volume_dir': str(repo_root / '.seaweed-extra-volume'),
                    }

            class FakePopen:
                def __init__(self, cmd, cwd=None, env=None, stdout=None, stderr=None, text=None, start_new_session=None):
                    self.pid = 4321

                def wait(self, timeout=None):
                    return 1

                def poll(self):
                    return 1

            def fake_load_csv_rows(path, delimiter=','):
                del delimiter
                path = pathlib.Path(path)
                if path.name == 'matrix_summary.tsv':
                    return []
                return []

            with mock.patch.object(run_lt2_w5_longtest, 'parse_args', return_value=args), \
                    mock.patch.object(run_lt2_w5_longtest, 'repo_root_from_script', return_value=repo_root), \
                    mock.patch.object(run_lt2_w5_longtest, 'write_shim_wait_config', return_value=output_dir / 'shim_wait_config.env'), \
                    mock.patch.object(run_lt2_w5_longtest, 'capture_git_snapshot', return_value={}), \
                    mock.patch.object(run_lt2_w5_longtest, 'resolve_shim_wait_config', return_value={}), \
                    mock.patch.object(run_lt2_w5_longtest, 'detect_seaweed_volume_dir', return_value=repo_root / '.seaweed-extra-volume'), \
                    mock.patch.object(run_lt2_w5_longtest, 'make_seaweed_cleanup_result', side_effect=lambda *a, **k: {'status': 'not_run', 'report_path': str(output_dir / 'seaweed.json'), 'blocked_reason': '', 'cleanup_verified': 0}), \
                    mock.patch.object(run_lt2_w5_longtest, 'make_shm_janitor_result', side_effect=lambda *a, **k: {'status': 'not_run', 'report_path': str(output_dir / 'shm_janitor.env'), 'returncode': 0, 'stdout_log': '', 'stderr_log': '', 'blocked_reason': ''}), \
                    mock.patch.object(run_lt2_w5_longtest, 'safe_run_seaweed_cleanup', return_value={'status': 'ok', 'report_path': str(output_dir / 'seaweed.json'), 'blocked_reason': '', 'cleanup_verified': 1}), \
                    mock.patch.object(run_lt2_w5_longtest, 'safe_run_shm_janitor', return_value={'status': 'ok', 'report_path': str(output_dir / 'shm_janitor.env'), 'returncode': 0, 'stdout_log': '', 'stderr_log': '', 'blocked_reason': ''}), \
                    mock.patch.object(run_lt2_w5_longtest, 'seaweed_guard_blocks_run', return_value=False), \
                    mock.patch.object(run_lt2_w5_longtest, 'LT2SystemSampler', return_value=FakeSampler()), \
                    mock.patch.object(run_lt2_w5_longtest, 'LT2SeaweedCapacityWatcher', FakeWatcher), \
                    mock.patch.object(run_lt2_w5_longtest, 'load_csv_rows', side_effect=fake_load_csv_rows), \
                    mock.patch.object(run_lt2_w5_longtest, 'subprocess') as subprocess_mock, \
                    mock.patch.dict('os.environ', {}, clear=True):
                subprocess_mock.Popen = FakePopen
                subprocess_mock.TimeoutExpired = run_lt2_w5_longtest.subprocess.TimeoutExpired
                with contextlib.redirect_stdout(io.StringIO()):
                    rc = run_lt2_w5_longtest.main()

            status_env = longtest_common.read_env_file(output_dir / 'status.env')
            decision_env = longtest_common.read_env_file(output_dir / 'decision.out')
            self.assertEqual(rc, 1)
            self.assertEqual(status_env['LT2_FAILURE_STAGE'], 'seaweed_runtime_capacity_guard')
            self.assertIn('seaweed_runtime_capacity_breach', status_env['LT2_FAILURE_REASON'])
            self.assertEqual(status_env['LT2_SEAWEED_RUNTIME_GUARD_STATUS'], 'tripped')
            self.assertEqual(status_env['LT2_SEAWEED_RUNTIME_GUARD_ARMED'], '1')
            self.assertEqual(status_env['LT2_SEAWEED_RUNTIME_GUARD_TRIPPED'], '1')
            self.assertEqual(status_env['LT2_SEAWEED_RUNTIME_GUARD_LAST_FREE_BYTES'], '45')
            self.assertEqual(decision_env['LT2_SEAWEED_RUNTIME_GUARD_REPORT'], str(guard_report_path))


if __name__ == '__main__':
    unittest.main()
