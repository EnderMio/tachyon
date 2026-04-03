#!/usr/bin/env python3
from __future__ import annotations

import pathlib
import json
import os
import subprocess
import sys
import tempfile
import textwrap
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

    def test_build_runtime_env_resolves_shell_arithmetic_literals(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            repo_root = pathlib.Path(tmp_dir)
            (repo_root / 'tachyon.env').write_text(
                '\n'.join([
                    'export TACHYON_PAGE_SIZE=$((4 * 1024 * 1024))      # 4MB',
                    'export TACHYON_POOL_SIZE=$((1024 * 1024 * 1024))   # 1GB',
                    '',
                ]),
                encoding='utf-8',
            )

            with mock.patch.dict('os.environ', {}, clear=True):
                env = run_lt2_w5_longtest.build_runtime_env(repo_root)

        self.assertEqual(env.get('TACHYON_PAGE_SIZE'), '4194304')
        self.assertEqual(env.get('TACHYON_POOL_SIZE'), '1073741824')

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
                    'export TACHYON_BACKEND_BUDGET_BYTES="2147483648"',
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
                        'mechanism_consistency_summary': 'ok',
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

    def test_main_blocks_env_when_gt_shm_target_exceeds_effective_backend_budget(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            repo_root = pathlib.Path(tmp_dir)
            output_dir = repo_root / '.tachyon-validation' / 'lt2-budget-mismatch-preflight'
            output_dir.mkdir(parents=True, exist_ok=True)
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
                run_id='lt2-budget-mismatch-preflight',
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
                    mock.patch.object(run_lt2_w5_longtest, 'detect_seaweed_volume_dir', return_value=repo_root / 'seaweed-data'), \
                    mock.patch.object(run_lt2_w5_longtest, 'write_shim_wait_config', return_value=output_dir / 'shim_wait_config.env'), \
                    mock.patch.object(run_lt2_w5_longtest, 'capture_git_snapshot', return_value={}), \
                    mock.patch.object(run_lt2_w5_longtest, 'resolve_shim_wait_config', return_value={}), \
                    mock.patch.object(run_lt2_w5_longtest, 'make_seaweed_cleanup_result', side_effect=lambda *a, **k: {'status': 'not_run', 'report_path': str(output_dir / 'seaweed.json'), 'blocked_reason': '', 'cleanup_verified': 0}), \
                    mock.patch.object(run_lt2_w5_longtest, 'make_shm_janitor_result', side_effect=lambda *a, **k: {'status': 'not_run', 'report_path': str(output_dir / 'shm_janitor.env'), 'returncode': 0, 'stdout_log': '', 'stderr_log': '', 'blocked_reason': ''}), \
                    mock.patch.object(run_lt2_w5_longtest, 'safe_run_seaweed_cleanup', return_value={'status': 'ok', 'report_path': str(output_dir / 'seaweed.json'), 'blocked_reason': '', 'cleanup_verified': 1}), \
                    mock.patch.object(run_lt2_w5_longtest, 'safe_run_shm_janitor', return_value={'status': 'ok', 'report_path': str(output_dir / 'shm_janitor.env'), 'returncode': 0, 'stdout_log': '', 'stderr_log': '', 'blocked_reason': ''}), \
                    mock.patch.object(run_lt2_w5_longtest, 'seaweed_guard_blocks_run', return_value=False), \
                    mock.patch.object(run_lt2_w5_longtest, 'subprocess') as subprocess_mock, \
                    mock.patch.dict('os.environ', {}, clear=True):
                subprocess_mock.Popen.side_effect = AssertionError('subprocess.Popen should not run for budget mismatch preflight')
                subprocess_mock.TimeoutExpired = run_lt2_w5_longtest.subprocess.TimeoutExpired
                with contextlib.redirect_stdout(io.StringIO()):
                    rc = run_lt2_w5_longtest.main()

            status_env = run_lt2_w5_longtest.read_env_file(output_dir / 'status.env')
            decision_env = run_lt2_w5_longtest.read_env_file(output_dir / 'decision.out')
            manifest = json.loads((output_dir / 'manifest.json').read_text(encoding='utf-8'))

        self.assertEqual(rc, 2)
        self.assertEqual(status_env['LT2_STATUS'], 'BLOCKED_ENV')
        self.assertEqual(status_env['LT2_FAILURE_STAGE'], 'backend_budget_target_mismatch')
        self.assertIn('target_bytes', status_env['LT2_FAILURE_REASON'])
        self.assertIn('effective_backend_budget_bytes', status_env['LT2_FAILURE_REASON'])
        self.assertEqual(decision_env['status'], 'BLOCKED_ENV')
        self.assertEqual(decision_env['failure_stage'], 'backend_budget_target_mismatch')
        self.assertIn('target_bytes', decision_env['failure_reason'])
        self.assertEqual(manifest['final_status'], 'BLOCKED_ENV')
        self.assertEqual(manifest['failure_stage'], 'backend_budget_target_mismatch')

    def test_profile_ready_requires_decision_and_complete_evidence(self) -> None:
        ready_row = {
            'run_rc': 0,
            'recommendation': 'READY',
            'decision_present': 1,
            'decision_evidence_status': 'COMPLETE',
            'mechanism_sample_count': 1,
            'bench_correctness_summary': 'status=ok;read_verify_mismatches_total=0',
            'mechanism_consistency_summary': 'ok',
        }
        self.assertTrue(run_lt2_w5_longtest.profile_ready(ready_row))

        missing_decision_row = dict(ready_row, decision_present=0)
        self.assertFalse(run_lt2_w5_longtest.profile_ready(missing_decision_row))

        missing_evidence_row = dict(ready_row, decision_evidence_status='MISSING')
        self.assertFalse(run_lt2_w5_longtest.profile_ready(missing_evidence_row))

        insufficient_correctness_row = dict(ready_row, bench_correctness_summary='insufficient_evidence')
        self.assertFalse(run_lt2_w5_longtest.profile_ready(insufficient_correctness_row))

    def test_profile_ready_requires_manifest_truth_consistency(self) -> None:
        ready_row = {
            'run_rc': 0,
            'recommendation': 'READY',
            'decision_present': 1,
            'decision_evidence_status': 'COMPLETE',
            'mechanism_sample_count': 1,
            'bench_correctness_summary': 'status=ok;read_verify_mismatches_total=0',
            'mechanism_consistency_summary': 'ok',
        }
        self.assertTrue(run_lt2_w5_longtest.profile_ready(ready_row))

        publish_regression_row = dict(ready_row, mechanism_consistency_summary='publish_generation_gap')
        self.assertFalse(run_lt2_w5_longtest.profile_ready(publish_regression_row))

        missing_manifest_truth_row = dict(ready_row, mechanism_consistency_summary='NA')
        self.assertFalse(run_lt2_w5_longtest.profile_ready(missing_manifest_truth_row))

    def test_summarize_manifest_truth_distinguishes_incomplete_evidence_from_regression(self) -> None:
        incomplete_status, incomplete_summary = run_lt2_w5_longtest.summarize_manifest_truth([
            {
                'profile': 'gt_shm+read50_write50',
                'decision_present': 1,
                'decision_evidence_status': 'MISSING',
                'mechanism_sample_count': 0,
                'mechanism_consistency_summary': 'NA',
            }
        ])
        self.assertEqual(incomplete_status, 'incomplete_evidence')
        self.assertIn('decision_evidence_status=MISSING', incomplete_summary)

        regression_status, regression_summary = run_lt2_w5_longtest.summarize_manifest_truth([
            {
                'profile': 'gt_shm+read50_write50',
                'decision_present': 1,
                'decision_evidence_status': 'COMPLETE',
                'mechanism_sample_count': 3,
                'mechanism_consistency_summary': 'publish_generation_gap',
            }
        ])
        self.assertEqual(regression_status, 'regressed')
        self.assertIn('publish_generation_gap', regression_summary)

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
                    'export TACHYON_BACKEND_BUDGET_BYTES="2147483648"',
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
                        'mechanism_consistency_summary': 'ok',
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

    def test_main_reports_manifest_truth_regression_without_blocked_env(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            repo_root = pathlib.Path(tmp_dir)
            output_dir = repo_root / '.tachyon-validation' / 'lt2-manifest-truth-test'
            run_dir = output_dir / 'runs' / 'lt2-manifest-truth-test_gt_shm_read50_write50'
            (repo_root / 'tachyon.env').write_text(
                '\n'.join([
                    'export TACHYON_POOL_SIZE="1073741824"',
                    'export TACHYON_BACKEND_BUDGET_BYTES="2147483648"',
                    '',
                ]),
                encoding='utf-8',
            )
            args = argparse.Namespace(
                output_root=str(output_dir.parent),
                output_dir=str(output_dir),
                run_id='lt2-manifest-truth-test',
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
                    self.pid = 4321

                def wait(self, timeout=None):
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
                        'mechanism_consistency_summary': 'publish_generation_gap',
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
                stack.enter_context(mock.patch.dict('os.environ', {}, clear=True))
                subprocess_mock.Popen = FakePopen
                subprocess_mock.TimeoutExpired = run_lt2_w5_longtest.subprocess.TimeoutExpired
                with contextlib.redirect_stdout(io.StringIO()):
                    rc = run_lt2_w5_longtest.main()

            status_env = run_lt2_w5_longtest.read_env_file(output_dir / 'status.env')
            decision_env = run_lt2_w5_longtest.read_env_file(output_dir / 'decision.out')
            manifest = json.loads((output_dir / 'manifest.json').read_text(encoding='utf-8'))

        self.assertEqual(rc, 1)
        self.assertEqual(status_env['LT2_STATUS'], 'FAILED')
        self.assertEqual(status_env['LT2_FAILURE_STAGE'], 'manifest_truth_regression')
        self.assertEqual(status_env['LT2_MANIFEST_TRUTH_STATUS'], 'regressed')
        self.assertIn('publish_generation_gap', status_env['LT2_MANIFEST_TRUTH_SUMMARY'])
        self.assertEqual(decision_env['status'], 'FAILED')
        self.assertEqual(decision_env['failure_stage'], 'manifest_truth_regression')
        self.assertEqual(decision_env['manifest_truth_status'], 'regressed')
        self.assertEqual(manifest['final_status'], 'FAILED')
        self.assertEqual(manifest['failure_stage'], 'manifest_truth_regression')
        self.assertEqual(manifest['manifest_truth_status'], 'regressed')
        self.assertIn('publish_generation_gap', manifest['manifest_truth_summary'])

    def test_main_reports_incomplete_manifest_truth_evidence_without_regression_stage(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            repo_root = pathlib.Path(tmp_dir)
            output_dir = repo_root / '.tachyon-validation' / 'lt2-manifest-truth-incomplete-test'
            run_dir = output_dir / 'runs' / 'lt2-manifest-truth-incomplete-test_gt_shm_read50_write50'
            (repo_root / 'tachyon.env').write_text(
                '\n'.join([
                    'export TACHYON_POOL_SIZE="1073741824"',
                    'export TACHYON_BACKEND_BUDGET_BYTES="2147483648"',
                    '',
                ]),
                encoding='utf-8',
            )
            args = argparse.Namespace(
                output_root=str(output_dir.parent),
                output_dir=str(output_dir),
                run_id='lt2-manifest-truth-incomplete-test',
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
                    self.pid = 4321

                def wait(self, timeout=None):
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
                        'decision_evidence_status': 'MISSING',
                        'mechanism_sample_count': '0',
                        'bench_correctness_summary': 'status=ok;read_verify_mismatches_total=0',
                        'mechanism_consistency_summary': 'NA',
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
                stack.enter_context(mock.patch.dict('os.environ', {}, clear=True))
                subprocess_mock.Popen = FakePopen
                subprocess_mock.TimeoutExpired = run_lt2_w5_longtest.subprocess.TimeoutExpired
                with contextlib.redirect_stdout(io.StringIO()):
                    rc = run_lt2_w5_longtest.main()

            status_env = run_lt2_w5_longtest.read_env_file(output_dir / 'status.env')
            decision_env = run_lt2_w5_longtest.read_env_file(output_dir / 'decision.out')
            manifest = json.loads((output_dir / 'manifest.json').read_text(encoding='utf-8'))

        self.assertEqual(rc, 1)
        self.assertEqual(status_env['LT2_STATUS'], 'FAILED')
        self.assertEqual(status_env['LT2_FAILURE_STAGE'], 'manifest_truth_evidence_incomplete')
        self.assertEqual(status_env['LT2_MANIFEST_TRUTH_STATUS'], 'incomplete_evidence')
        self.assertIn('decision_evidence_status=MISSING', status_env['LT2_MANIFEST_TRUTH_SUMMARY'])
        self.assertEqual(decision_env['status'], 'FAILED')
        self.assertEqual(decision_env['failure_stage'], 'manifest_truth_evidence_incomplete')
        self.assertEqual(decision_env['manifest_truth_status'], 'incomplete_evidence')
        self.assertEqual(manifest['final_status'], 'FAILED')
        self.assertEqual(manifest['failure_stage'], 'manifest_truth_evidence_incomplete')
        self.assertEqual(manifest['manifest_truth_status'], 'incomplete_evidence')
        self.assertIn('decision_evidence_status=MISSING', manifest['manifest_truth_summary'])

    def test_historical_gate_requires_manifest_truth_status_ok(self) -> None:
        historical_gate_source = SCRIPT_DIR / 'run_lt2_historical_gate.sh'

        with tempfile.TemporaryDirectory() as tmp_dir:
            repo_root = pathlib.Path(tmp_dir)
            scripts_dir = repo_root / 'tests' / 'scripts'
            scripts_dir.mkdir(parents=True, exist_ok=True)
            wrapper_path = scripts_dir / 'run_lt2_historical_gate.sh'
            wrapper_path.write_text(historical_gate_source.read_text(encoding='utf-8'), encoding='utf-8')
            wrapper_path.chmod(0o755)
            fake_runner_path = scripts_dir / 'run_lt2_w5_longtest.py'
            fake_runner_path.write_text(textwrap.dedent('''\
#!/usr/bin/env python3
import argparse
import os
import pathlib

parser = argparse.ArgumentParser()
parser.add_argument('--output-dir', required=True)
parser.add_argument('--run-id', required=True)
parser.add_argument('--profile-target-sec')
parser.add_argument('--sample-interval-sec')
parser.add_argument('--fd-interval-sec')
parser.add_argument('--mixed-read-pcts')
parser.add_argument('--profile-scope')
parser.add_argument('--lt-shm-ratio-pct')
parser.add_argument('--gt-shm-ratio-pct')
args = parser.parse_args()

output_dir = pathlib.Path(args.output_dir)
output_dir.mkdir(parents=True, exist_ok=True)
decision_out = output_dir / 'decision.out'
manifest_truth_status = os.environ.get('FAKE_MANIFEST_TRUTH_STATUS', 'ok')
decision_status = os.environ.get('FAKE_DECISION_STATUS', 'FAILED')
failure_stage = os.environ.get('FAKE_FAILURE_STAGE', '')
lines = [
    f'manifest_truth_status={manifest_truth_status}',
    f'status={decision_status}',
]
if failure_stage:
    lines.append(f'failure_stage={failure_stage}')
decision_out.write_text('\\n'.join(lines) + '\\n', encoding='utf-8')
(output_dir / 'matrix_runner.stdout.log').write_text('round=1 result=PASS\\n', encoding='utf-8')
bench_dir = output_dir / 'runs' / f'{args.run_id}_gt_shm_read50_write50'
bench_dir.mkdir(parents=True, exist_ok=True)
(bench_dir / 'round_1_single_session_bench.log').write_text('termination_reason=duration_limit\\n', encoding='utf-8')
'''), encoding='utf-8')
            fake_runner_path.chmod(0o755)

            output_dir = repo_root / '.tachyon-validation' / 'historical-gate-contract'
            command = [
                'bash',
                str(wrapper_path),
                '--output-dir',
                str(output_dir),
                '--run-id-prefix',
                'historical-gate-contract',
                '--repeat',
                '1',
                '--profile-target-sec',
                '1',
                '--sample-interval-sec',
                '1',
                '--fd-interval-sec',
                '1',
            ]

            ok_run = subprocess.run(
                command,
                cwd=repo_root,
                env={**dict(os.environ), 'FAKE_MANIFEST_TRUTH_STATUS': 'ok'},
                capture_output=True,
                text=True,
                check=False,
            )
            ok_env = run_lt2_w5_longtest.read_env_file(output_dir / 'historical_gate.env')
            ok_summary = (output_dir / 'historical_gate_summary.tsv').read_text(encoding='utf-8')

            self.assertEqual(ok_run.returncode, 0, msg=ok_run.stderr)
            self.assertEqual(ok_env['PASS_COUNT'], '1')
            self.assertEqual(ok_env['ALL_PASS'], '1')
            self.assertIn('\t1\t', ok_summary)

            blocked_run = subprocess.run(
                command,
                cwd=repo_root,
                env={**dict(os.environ), 'FAKE_MANIFEST_TRUTH_STATUS': 'incomplete_evidence'},
                capture_output=True,
                text=True,
                check=False,
            )
            blocked_env = run_lt2_w5_longtest.read_env_file(output_dir / 'historical_gate.env')
            blocked_summary = (output_dir / 'historical_gate_summary.tsv').read_text(encoding='utf-8')

            self.assertEqual(blocked_run.returncode, 1, msg=blocked_run.stderr)
            self.assertEqual(blocked_env['PASS_COUNT'], '0')
            self.assertEqual(blocked_env['ALL_PASS'], '0')
            self.assertIn('\t0\t', blocked_summary)

            blocked_env_run = subprocess.run(
                command,
                cwd=repo_root,
                env={
                    **dict(os.environ),
                    'FAKE_MANIFEST_TRUTH_STATUS': 'incomplete_evidence',
                    'FAKE_DECISION_STATUS': 'BLOCKED_ENV',
                    'FAKE_FAILURE_STAGE': 'backend_budget_target_mismatch',
                },
                capture_output=True,
                text=True,
                check=False,
            )
            blocked_env_summary = run_lt2_w5_longtest.read_env_file(output_dir / 'historical_gate.env')

            self.assertEqual(blocked_env_run.returncode, 2, msg=blocked_env_run.stderr)
            self.assertEqual(blocked_env_summary['PASS_COUNT'], '0')
            self.assertEqual(blocked_env_summary['ALL_PASS'], '0')
            self.assertEqual(blocked_env_summary['BLOCKED_COUNT'], '1')
            self.assertEqual(blocked_env_summary['HISTORICAL_GATE_STATUS'], 'BLOCKED_ENV')


if __name__ == '__main__':
    unittest.main()
