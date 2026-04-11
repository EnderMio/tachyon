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

import longtest_common
import run_lt2_w5_longtest


class LT2RuntimeCapacityWatcherConfigTest(unittest.TestCase):
    def test_resolve_config_uses_capacity_plan_host_reserve_without_env_overrides(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            matrix_root = pathlib.Path(tmp_dir)
            runtime_root = matrix_root / 'runtime-root'
            runtime_root.mkdir()
            capacity_plan = {
                'host_reserve_bytes': 3 * 1024 ** 3,
                'host_snapshot': {
                    'total_bytes': 80 * 1024 ** 3,
                    'free_before_bytes': 40 * 1024 ** 3,
                    'free_before_pct': 0.5,
                },
            }

            config = run_lt2_w5_longtest.resolve_lt2_runtime_capacity_guard_config(
                {},
                matrix_root=matrix_root,
                volume_dir=runtime_root,
                capacity_plan=capacity_plan,
            )

            self.assertEqual(config['threshold_free_bytes'], 3 * 1024 ** 3)
            self.assertEqual(config['threshold_source'], 'capacity_plan')
            self.assertEqual(config['host_reserve_bytes'], 3 * 1024 ** 3)
            self.assertEqual(config['total_bytes'], 80 * 1024 ** 3)
            self.assertEqual(config['poll_interval_sec'], 1.0)
            self.assertEqual(config['consecutive_breach_samples'], 2)

    def test_resolve_config_prefers_env_overrides(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            matrix_root = pathlib.Path(tmp_dir)
            runtime_root = matrix_root / 'runtime-root'
            runtime_root.mkdir()
            capacity_plan = {
                'host_reserve_bytes': 3 * 1024 ** 3,
                'host_snapshot': {
                    'total_bytes': 80 * 1024 ** 3,
                    'free_before_bytes': 40 * 1024 ** 3,
                    'free_before_pct': 0.5,
                },
            }

            config = run_lt2_w5_longtest.resolve_lt2_runtime_capacity_guard_config(
                {
                    'LT2_RUNTIME_GUARD_MIN_FREE_BYTES': '123456789',
                    'LT2_RUNTIME_GUARD_POLL_INTERVAL_SEC': '2.5',
                    'LT2_RUNTIME_GUARD_CONSECUTIVE_BREACH_SAMPLES': '4',
                },
                matrix_root=matrix_root,
                volume_dir=runtime_root,
                capacity_plan=capacity_plan,
            )

            self.assertEqual(config['threshold_free_bytes'], 123456789)
            self.assertEqual(config['threshold_source'], 'env')
            self.assertEqual(config['poll_interval_sec'], 2.5)
            self.assertEqual(config['consecutive_breach_samples'], 4)

    def test_resolve_config_preserves_snapshot_st_dev_for_runtime_watcher(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = pathlib.Path(tmp_dir)
            matrix_root = root / 'matrix'
            runtime_root = root / 'runtime-root'
            matrix_root.mkdir()
            runtime_root.mkdir()
            snapshot = run_lt2_w5_longtest.capture_filesystem_identity(runtime_root)
            capacity_plan = {
                'host_reserve_bytes': 3 * 1024 ** 3,
                'host_snapshots': [
                    dict(
                        snapshot,
                        host_reserve_bytes=3 * 1024 ** 3,
                        admission_required_free_bytes=4 * 1024 ** 3,
                    )
                ],
                'host_snapshot': dict(
                    snapshot,
                    host_reserve_bytes=3 * 1024 ** 3,
                    admission_required_free_bytes=4 * 1024 ** 3,
                ),
            }

            config = run_lt2_w5_longtest.resolve_lt2_runtime_capacity_guard_config(
                {},
                matrix_root=matrix_root,
                volume_dir=runtime_root,
                capacity_plan=capacity_plan,
            )
            watcher = run_lt2_w5_longtest.LT2RuntimeCapacityWatcher(
                matrix_root=matrix_root,
                volume_dir=runtime_root,
                free_bytes_threshold=int(config['threshold_free_bytes']),
                poll_interval_sec=float(config['poll_interval_sec']),
                consecutive_breach_samples=int(config['consecutive_breach_samples']),
                proc=mock.Mock(),
                stderr_fp=io.StringIO(),
                guard_roots=config['root_reports'],
                sample_volume_stats=run_lt2_w5_longtest.stat_path_capacity,
            )

            self.assertEqual(config['root_reports'][0]['st_dev'], runtime_root.stat().st_dev)
            self.assertEqual(watcher.artifact_roots[0]['same_filesystem'], 1)


class LT2RuntimeCapacityWatcherTest(unittest.TestCase):
    def test_watcher_trips_after_consecutive_low_free_space_samples(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            matrix_root = pathlib.Path(tmp_dir)
            stderr_buffer = io.StringIO()
            terminate_calls: list[str] = []
            samples = iter([90, 80])

            watcher = run_lt2_w5_longtest.LT2RuntimeCapacityWatcher(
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

            report = json.loads((matrix_root / 'runtime_capacity_guard.json').read_text(encoding='utf-8'))

            self.assertEqual(first['status'], 'armed')
            self.assertEqual(first['breach_streak'], 1)
            self.assertEqual(second['status'], 'tripped')
            self.assertEqual(second['breach_streak'], 2)
            self.assertEqual(second['last_free_bytes'], 80)
            self.assertEqual(len(terminate_calls), 1)
            self.assertIn('runtime_capacity_breach', terminate_calls[0])
            self.assertEqual(report['status'], 'tripped')
            self.assertEqual(report['threshold_free_bytes'], 100)
            self.assertEqual(report['last_free_bytes'], 80)

    def test_watcher_tracks_breach_streak_per_root(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            matrix_root = pathlib.Path(tmp_dir)
            terminate_calls: list[str] = []
            samples = {
                'root-a': iter([90, 150, 150]),
                'root-b': iter([200, 90, 80]),
            }

            watcher = run_lt2_w5_longtest.LT2RuntimeCapacityWatcher(
                matrix_root=matrix_root,
                volume_dir=None,
                free_bytes_threshold=100,
                poll_interval_sec=0.01,
                consecutive_breach_samples=2,
                proc=mock.Mock(),
                stderr_fp=io.StringIO(),
                guard_roots=[
                    {'volume_dir': 'root-a', 'probe_path': 'root-a', 'threshold_free_bytes': 100},
                    {'volume_dir': 'root-b', 'probe_path': 'root-b', 'threshold_free_bytes': 100},
                ],
                sample_free_bytes=lambda path: next(samples[str(path)]),
                terminate_fn=lambda proc, *, stderr_fp, reason: terminate_calls.append(reason),
            )

            first = watcher.sample_once()
            second = watcher.sample_once()
            third = watcher.sample_once()

            self.assertEqual(first['tripped'], 0)
            self.assertEqual(second['tripped'], 0)
            self.assertEqual(second['breach_streak'], 1)
            self.assertEqual(third['tripped'], 1)
            self.assertIn('root=root-b', third['reason'])
            self.assertEqual(len(terminate_calls), 1)

    def test_watcher_subtracts_same_filesystem_artifact_growth_from_peak_drop(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = pathlib.Path(tmp_dir)
            matrix_root = root / 'artifacts'
            volume_dir = root / 'backend'
            matrix_root.mkdir()
            volume_dir.mkdir()
            st_dev = volume_dir.stat().st_dev
            free_samples = iter([5000, 3500])
            artifact_size_samples = iter([0, 0, 1200])

            watcher = run_lt2_w5_longtest.LT2RuntimeCapacityWatcher(
                matrix_root=matrix_root,
                volume_dir=None,
                free_bytes_threshold=1000,
                poll_interval_sec=0.01,
                consecutive_breach_samples=2,
                proc=mock.Mock(),
                stderr_fp=io.StringIO(),
                guard_roots=[
                    {
                        'volume_dir': str(volume_dir),
                        'probe_path': str(volume_dir),
                        'threshold_free_bytes': 1000,
                        'st_dev': st_dev,
                    }
                ],
                sample_free_bytes=lambda _: next(free_samples),
                sample_tree_bytes=lambda _: next(artifact_size_samples),
                terminate_fn=lambda proc, *, stderr_fp, reason: None,
            )

            first = watcher.sample_once()
            second = watcher.sample_once()

            self.assertEqual(first['aggregate_peak_drop_bytes'], 0)
            self.assertEqual(second['aggregate_peak_drop_bytes'], 1500)
            self.assertEqual(second['artifact_same_fs_growth_bytes'], 1200)
            self.assertEqual(second['artifact_adjusted_peak_drop_bytes'], 300)


class LT2MainRuntimeGuardTest(unittest.TestCase):
    def test_main_blocks_when_runtime_guard_root_missing(self) -> None:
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
                run_id='lt2-runtime-guard-root-missing-test',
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
                    mock.patch.object(run_lt2_w5_longtest, 'resolve_lt2_backend_profile', return_value={
                        'backend_kind': 'generic_s3',
                        'backend_profile_version': 'generic_s3_v1',
                        'cleanup_mode': 'generic_s3',
                        'runtime_dirs': [],
                        'runtime_dir': None,
                    }), \
                    mock.patch.object(run_lt2_w5_longtest, 'write_shim_wait_config', return_value=output_dir / 'shim_wait_config.env'), \
                    mock.patch.object(run_lt2_w5_longtest, 'capture_git_snapshot', return_value={}), \
                    mock.patch.object(run_lt2_w5_longtest, 'resolve_shim_wait_config', return_value={}), \
                    mock.patch.object(run_lt2_w5_longtest, 'make_backend_cleanup_result', side_effect=lambda *a, **k: {'status': 'not_run', 'report_path': str(output_dir / 'backend.json'), 'blocked_reason': '', 'cleanup_verified': 0}), \
                    mock.patch.object(run_lt2_w5_longtest, 'make_shm_janitor_result', side_effect=lambda *a, **k: {'status': 'not_run', 'report_path': str(output_dir / 'shm_janitor.env'), 'returncode': 0, 'stdout_log': '', 'stderr_log': '', 'blocked_reason': ''}), \
                    mock.patch.object(run_lt2_w5_longtest, 'safe_run_backend_cleanup', return_value={'status': 'ok', 'report_path': str(output_dir / 'backend.json'), 'blocked_reason': '', 'cleanup_verified': 1}), \
                    mock.patch.object(run_lt2_w5_longtest, 'safe_run_shm_janitor', return_value={'status': 'ok', 'report_path': str(output_dir / 'shm_janitor.env'), 'returncode': 0, 'stdout_log': '', 'stderr_log': '', 'blocked_reason': ''}), \
                    mock.patch.object(run_lt2_w5_longtest, 'backend_guard_blocks_run', return_value=False), \
                    mock.patch.object(run_lt2_w5_longtest, 'subprocess') as subprocess_mock, \
                    mock.patch.dict('os.environ', {}, clear=True):
                subprocess_mock.Popen.side_effect = AssertionError('subprocess.Popen should not be reached')
                subprocess_mock.TimeoutExpired = run_lt2_w5_longtest.subprocess.TimeoutExpired
                with contextlib.redirect_stdout(io.StringIO()):
                    rc = run_lt2_w5_longtest.main()

            status_env = longtest_common.read_env_file(output_dir / 'status.env')
            decision_env = longtest_common.read_env_file(output_dir / 'decision.out')
            manifest = json.loads((output_dir / 'manifest.json').read_text(encoding='utf-8'))
            guard_report_path = output_dir / 'runtime_capacity_guard.json'
            guard_report = json.loads(guard_report_path.read_text(encoding='utf-8'))

            self.assertEqual(rc, 2)
            self.assertEqual(status_env['LT2_STATUS'], 'BLOCKED_ENV')
            self.assertEqual(status_env['LT2_FAILURE_STAGE'], 'runtime_guard_unavailable')
            self.assertIn('runtime_root_missing', status_env['LT2_FAILURE_REASON'])
            self.assertEqual(status_env['LT2_RUNTIME_GUARD_STATUS'], 'volume_dir_missing')
            self.assertEqual(status_env['LT2_RUNTIME_GUARD_ARMED'], '0')
            self.assertEqual(decision_env['failure_stage'], 'runtime_guard_unavailable')
            self.assertIn('runtime_root_missing', decision_env['failure_reason'])
            self.assertEqual(decision_env['LT2_RUNTIME_GUARD_REPORT'], str(guard_report_path))
            self.assertEqual(manifest['final_status'], 'BLOCKED_ENV')
            self.assertEqual(manifest['failure_stage'], 'runtime_guard_unavailable')
            self.assertEqual(manifest['runtime_guard_status'], 'volume_dir_missing')
            self.assertEqual(guard_report['status'], 'volume_dir_missing')


if __name__ == '__main__':
    unittest.main()
