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


class LT2BackendProfileTest(unittest.TestCase):
    def test_resolve_lt2_backend_profile_uses_localstack_runtime_root(self) -> None:
        repo_root = pathlib.Path('/tmp/tachyon-repo')
        env = {
            'LT2_BACKEND_KIND': 'localstack_s3',
            'LOCALSTACK_VOLUME_DIR': '/tmp/localstack-volume',
        }

        profile = run_lt2_w5_longtest.resolve_lt2_backend_profile(repo_root, env)

        self.assertEqual(profile['backend_kind'], 'localstack_s3')
        self.assertEqual(profile['cleanup_mode'], 'generic_s3')
        self.assertEqual(profile['runtime_dirs'], [pathlib.Path('/tmp/localstack-volume')])

    def test_resolve_lt2_backend_profile_defaults_to_localstack_s3(self) -> None:
        repo_root = pathlib.Path('/tmp/tachyon-repo')
        expected_runtime_root = (repo_root / '.localstack-volume').resolve()

        profile = run_lt2_w5_longtest.resolve_lt2_backend_profile(repo_root, {})

        self.assertEqual(profile['backend_kind'], 'localstack_s3')
        self.assertEqual(profile['backend_profile_version'], 'localstack_s3_v1')
        self.assertEqual(profile['cleanup_mode'], 'generic_s3')
        self.assertEqual(profile['runtime_dirs'], [expected_runtime_root])


class LT2OutputContractTest(unittest.TestCase):
    def test_write_lt2_outputs_emits_backend_neutral_keys(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            matrix_root = pathlib.Path(tmp_dir)
            payload = {
                'run_id': 'lt2-output-contract-test',
                'final_status': 'SUCCESS',
                'decision': 'PASS',
                'backend_kind': 'localstack_s3',
                'backend_profile_version': 'localstack_s3_v1',
                'backend_cleanup_mode': 'generic_s3',
                'backend_runtime_dirs': ['/tmp/localstack-volume'],
                'backend_object_prefixes': ['tachyon-longtest/'],
                'backend_required_free_bytes': 1024,
                'backend_guard_status': 'ok',
                'backend_guard_blocked_reason': '',
                'backend_guard_report': '/tmp/backend-pre.json',
                'backend_pre_cleanup_status': 'ok',
                'backend_pre_cleanup_report': '/tmp/backend-pre.json',
                'backend_pre_cleanup_blocked_reason': '',
                'backend_pre_cleanup_cleanup_verified': 1,
                'backend_post_cleanup_status': 'ok',
                'backend_post_cleanup_report': '/tmp/backend-post.json',
                'backend_post_cleanup_blocked_reason': '',
                'backend_post_cleanup_cleanup_verified': 1,
                'runtime_guard_status': 'armed',
                'runtime_guard_armed': 1,
                'runtime_guard_tripped': 0,
                'runtime_guard_report': '/tmp/runtime-guard.json',
                'runtime_guard_samples_path': '/tmp/runtime-guard.jsonl',
                'runtime_guard_volume_dir': '/tmp/localstack-volume',
                'runtime_guard_volume_dirs': '/tmp/localstack-volume',
                'runtime_guard_root_count': 1,
                'runtime_guard_threshold_free_bytes': 2048,
                'runtime_guard_threshold_source': 'policy',
                'runtime_guard_host_reserve_bytes': 4096,
                'runtime_guard_total_bytes': 8192,
                'runtime_guard_poll_interval_sec': 1.0,
                'runtime_guard_consecutive_breach_samples': 2,
                'runtime_guard_breach_streak': 0,
                'runtime_guard_last_free_bytes': 4096,
                'runtime_guard_last_free_pct': 50.0,
                'runtime_guard_min_free_bytes': 3072,
                'runtime_guard_min_free_pct': 37.5,
                'runtime_guard_peak_drop_bytes': 1024,
                'runtime_guard_aggregate_free_bytes': 4096,
                'runtime_guard_aggregate_total_bytes': 8192,
                'runtime_guard_aggregate_free_pct': 50.0,
                'runtime_guard_runtime_safe': 1,
                'runtime_guard_last_sample_epoch': 1,
                'runtime_guard_last_sample_utc': '2026-04-09T00:00:00Z',
                'runtime_guard_reason': '',
                'capacity_model_version': 'lt2_capacity_v1',
                'capacity_compat_epoch': 1,
                'capacity_plan_report': str(matrix_root / 'capacity_plan.json'),
                'capacity_runtime_report': str(matrix_root / 'capacity_runtime.json'),
                'capacity_runtime_samples_report': str(matrix_root / 'capacity_runtime.jsonl'),
                'capacity_verdict_report': str(matrix_root / 'capacity_verdict.json'),
                'capacity_admission_ok': 1,
                'capacity_runtime_safe': 1,
                'capacity_comparable_run_ok': 1,
                'capacity_comparable_run_status': 'ok',
                'capacity_blocking_stage': '',
                'capacity_blocking_reason': '',
            }

            with mock.patch.object(run_lt2_w5_longtest, 'render_report'):
                run_lt2_w5_longtest.write_lt2_outputs(
                    matrix_root=matrix_root,
                    payload=payload,
                    profile_rows=[],
                    include_matrix_artifacts=False,
                )

            status_env = run_lt2_w5_longtest.read_env_file(matrix_root / 'status.env')
            decision_env = run_lt2_w5_longtest.read_env_file(matrix_root / 'decision.out')

        self.assertEqual(status_env['LT2_BACKEND_KIND'], 'localstack_s3')
        self.assertEqual(status_env['LT2_BACKEND_PROFILE_VERSION'], 'localstack_s3_v1')
        self.assertEqual(status_env['LT2_BACKEND_GUARD_STATUS'], 'ok')
        self.assertEqual(status_env['LT2_BACKEND_PRE_CLEANUP_STATUS'], 'ok')
        self.assertEqual(status_env['LT2_RUNTIME_GUARD_STATUS'], 'armed')
        self.assertEqual(decision_env['LT2_BACKEND_KIND'], 'localstack_s3')
        self.assertEqual(decision_env['LT2_BACKEND_GUARD_STATUS'], 'ok')
        self.assertEqual(decision_env['LT2_RUNTIME_GUARD_STATUS'], 'armed')
        self.assertNotIn('LT2_BACKEND_GUARD_STATUS_LEGACY', status_env)


class LT2RuntimeEnvTest(unittest.TestCase):
    def test_build_runtime_env_loads_missing_s3_settings_from_tachyon_env(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            repo_root = pathlib.Path(tmp_dir)
            (repo_root / 'tachyon.env').write_text(
                '\n'.join([
                    'export S3_ENDPOINT="http://127.0.0.1:4566"',
                    'export S3_BUCKET="tachyon-data"',
                    'export S3_REGION="us-east-1"',
                    '',
                ]),
                encoding='utf-8',
            )

            with mock.patch.dict('os.environ', {}, clear=True):
                env = run_lt2_w5_longtest.build_runtime_env(repo_root)

        self.assertEqual(env.get('S3_ENDPOINT'), 'http://127.0.0.1:4566')
        self.assertEqual(env.get('S3_BUCKET'), 'tachyon-data')
        self.assertEqual(env.get('S3_REGION'), 'us-east-1')

    def test_build_runtime_env_resolves_shell_arithmetic_literals(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            repo_root = pathlib.Path(tmp_dir)
            (repo_root / 'tachyon.env').write_text(
                '\n'.join([
                    'export TACHYON_PAGE_SIZE=$((4 * 1024 * 1024))',
                    'export TACHYON_POOL_SIZE=$((1024 * 1024 * 1024))',
                    '',
                ]),
                encoding='utf-8',
            )

            with mock.patch.dict('os.environ', {}, clear=True):
                env = run_lt2_w5_longtest.build_runtime_env(repo_root)

        self.assertEqual(env.get('TACHYON_PAGE_SIZE'), '4194304')
        self.assertEqual(env.get('TACHYON_POOL_SIZE'), '1073741824')


class LT2ShimWaitConfigTest(unittest.TestCase):
    def test_resolve_shim_wait_config_aligns_read_miss_with_sync_wait_by_default(self) -> None:
        env: dict[str, str] = {}

        config = run_lt2_w5_longtest.resolve_shim_wait_config(
            env,
            default_sync_wait_timeout_ms=30000,
            default_sync_wait_source='bp_wait_timeout_cli',
        )

        self.assertEqual(config['shim_sync_wait_timeout_ms'], 30000)
        self.assertEqual(config['shim_read_miss_timeout_ms'], 30000)
        self.assertEqual(config['shim_sync_wait_timeout_source'], 'bp_wait_timeout_cli')
        self.assertEqual(config['shim_read_miss_timeout_source'], 'bp_wait_timeout_cli')
        self.assertEqual(config['shim_wait_timeouts_match'], 1)
        self.assertEqual(config['shim_wait_timeout_warning'], '')
        self.assertEqual(env['TACHYON_SHIM_SYNC_WAIT_TIMEOUT_MS'], '30000')
        self.assertEqual(env['TACHYON_SHIM_READ_MISS_TIMEOUT_MS'], '30000')


class LT2PressureLivenessTest(unittest.TestCase):
    def make_pressure_row(self, **overrides: object) -> dict[str, object]:
        row: dict[str, object] = {
            'profile': 'gt_shm_read50_write50',
            'ws_scope': '>SHM',
            'decision_present': '1',
            'decision_evidence_status': 'COMPLETE',
            'decision_evidence_missing_items': 'NONE',
            'mechanism_sample_count': '41',
            'pool_gate_throttled_count': '50',
            'mechanism_last_gate_state': 'THROTTLED',
            'mechanism_backpressure_enter_throttled_total_max': '41',
            'mechanism_backpressure_exit_throttled_total_max': '40',
            'mechanism_backpressure_wait_wakeup_total_max': '40',
            'mechanism_backpressure_wait_timeout_total_max': '0',
            'mechanism_queue_pending_max': '133',
            'mechanism_queue_inflight_max': '10',
            'pressure_authority_terminal_open_after_sample': '0',
        }
        row.update(overrides)
        return row

    def test_classify_pressure_liveness_accepts_authority_open_after_stale_throttled_sample(self) -> None:
        row = self.make_pressure_row(
            pressure_authority_terminal_open_after_sample='1',
        )

        status, summary, terminal_outcome, metrics = run_lt2_w5_longtest.classify_pressure_liveness_row(row)

        self.assertEqual(status, 'ok')
        self.assertEqual(summary, 'ok')
        self.assertEqual(terminal_outcome, 'OPEN')
        self.assertEqual(metrics['mechanism_backpressure_enter_throttled_total_max'], 41)
        self.assertEqual(metrics['mechanism_backpressure_exit_throttled_total_max'], 40)

    def test_classify_pressure_liveness_keeps_unbounded_when_no_authority_open_override(self) -> None:
        row = self.make_pressure_row()

        status, summary, terminal_outcome, _ = run_lt2_w5_longtest.classify_pressure_liveness_row(row)

        self.assertEqual(status, 'regressed')
        self.assertIn('unbounded_throttled_without_terminal_outcome', summary)
        self.assertEqual(terminal_outcome, 'UNBOUNDED')

    def test_scan_pressure_authority_terminal_open_after_sample_detects_tail_open(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            run_dir = pathlib.Path(tmp_dir)
            worker_log = run_dir / 'single_session_worker.log'
            worker_log.write_text(
                '\n'.join([
                    'bench_q3_v1 result=success backpressure_gate_state=THROTTLED backpressure_enter_throttled_total=41 backpressure_exit_throttled_total=40',
                    '[Worker][PressureAuthority] event=terminal_open source=adaptive_emergency_finalize owner=WORKER phase=TERMINAL terminal_outcome=OPEN episode_id=28',
                    '[Worker][Backpressure] event=notify_open source=adaptive_emergency_finalize used_pages=74 high_pages=216 low_pages=178 wakeup_seq=41 notify_open_total=28 gate_state=OPEN',
                    '',
                ]),
                encoding='utf-8',
            )

            observed = run_lt2_w5_longtest.scan_pressure_authority_terminal_open_after_sample(run_dir)

        self.assertEqual(observed, 1)

    def test_scan_pressure_authority_terminal_open_after_sample_rejects_reentered_throttle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            run_dir = pathlib.Path(tmp_dir)
            worker_log = run_dir / 'single_session_worker.log'
            worker_log.write_text(
                '\n'.join([
                    'bench_q3_v1 result=success backpressure_gate_state=THROTTLED backpressure_enter_throttled_total=41 backpressure_exit_throttled_total=40',
                    '[Worker][PressureAuthority] event=terminal_open source=adaptive_emergency_finalize owner=WORKER phase=TERMINAL terminal_outcome=OPEN episode_id=28',
                    '[Worker][Backpressure] event=notify_open source=adaptive_emergency_finalize used_pages=74 high_pages=216 low_pages=178 wakeup_seq=41 notify_open_total=28 gate_state=OPEN',
                    '[Worker][PressureAuthority] event=enter_throttled source=transport_enter owner=WORKER phase=THROTTLED episode_id=29 lease_deadline_ns=1',
                    '',
                ]),
                encoding='utf-8',
            )

            observed = run_lt2_w5_longtest.scan_pressure_authority_terminal_open_after_sample(run_dir)

        self.assertEqual(observed, 0)


class LT2ProfileAggregationContractTest(unittest.TestCase):
    def test_observed_profile_count_ignores_latest_symlink(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            matrix_root = pathlib.Path(tmp_dir)
            runs_root = matrix_root / 'runs'
            run_dir = runs_root / 'lt2_acceptance_live_r1_gt_shm_read50_write50'
            run_dir.mkdir(parents=True, exist_ok=True)
            (runs_root / 'latest').symlink_to(run_dir, target_is_directory=True)

            observed = run_lt2_w5_longtest.observed_profile_count(
                matrix_root=matrix_root,
                profile_rows=[],
                profile_rows_input=[],
            )

        self.assertEqual(observed, 1)

    def test_profile_ready_rejects_conflicting_bench_failure_provenance(self) -> None:
        row = {
            'profile': '>SHM+read50_write50',
            'ws_scope': '>SHM',
            'run_rc': 0,
            'recommendation': 'COMPLETED',
            'decision_present': '1',
            'decision_evidence_status': 'COMPLETE',
            'decision_evidence_missing_items': 'NONE',
            'mechanism_sample_count': '7',
            'bench_correctness_summary': (
                'status=insufficient_evidence;read_verify_ok_total=0;'
                'read_verify_samples_total=0;read_verify_mismatches_total=0'
            ),
            'mechanism_consistency_summary': 'ok',
            'original_failure_class': 'CASE_FAIL',
            'original_failure_stage': 'single_session_bench',
            'original_failure_signature': 'class=CASE_FAIL;stage=single_session_bench;rc=124;source=/tmp/bench.log',
            'original_failure_rc': '124',
            'original_failure_source': '/tmp/bench.log',
            'original_failure_reason': 'timeout',
        }

        self.assertTrue(run_lt2_w5_longtest.has_conflicting_bench_failure_provenance(row))
        self.assertFalse(run_lt2_w5_longtest.recommendation_ready(row))
        self.assertFalse(run_lt2_w5_longtest.profile_ready(row))

        conflicts = run_lt2_w5_longtest.list_concrete_bench_failure_profiles([row])

        self.assertEqual(conflicts, ['>SHM+read50_write50:single_session_bench_case_fail(rc=124)'])


class LT2CapacityComparableRunTest(unittest.TestCase):
    def test_evaluate_capacity_comparable_run_prefers_artifact_adjusted_peak_drop(self) -> None:
        payload = {
            'capacity_admission_ok': 1,
            'runtime_guard_tripped': 0,
            'runtime_guard_status': 'stopped',
            'runtime_guard_peak_drop_bytes': 1500,
            'runtime_guard_artifact_adjusted_peak_drop_bytes': 300,
            'pool_size_bytes': 1024,
            'min_free_pages': 32,
            'max_queue_depth_peak': 20,
            'profile_count': 1,
            'pressure_liveness_status': 'ok',
            'pressure_terminal_outcome': 'OPEN',
            'pressure_gate_throttled_count_max': 8,
            'pressure_backpressure_enter_throttled_total_max': 8,
            'pressure_queue_pending_max': 12,
            'pressure_queue_inflight_max': 4,
            'pressure_backpressure_wait_wakeup_total_max': 3,
            'pressure_backpressure_wait_timeout_total_max': 0,
        }
        capacity_plan = {
            'selected_target_bytes': 1536,
            'pool_total_pages': 256,
            'upload_parallelism': 10,
            'planned_peak_extra_bytes': 512,
            'backpressure_low_pages': 100,
        }

        verdict = run_lt2_w5_longtest.evaluate_capacity_comparable_run(
            payload,
            capacity_plan=capacity_plan,
        )

        self.assertEqual(verdict['capacity_comparable_run_ok'], 1)
        self.assertEqual(verdict['capacity_comparable_run_status'], 'ok')
        self.assertEqual(verdict['normalized_metrics_summary']['peak_drop_bytes'], 300)
        self.assertAlmostEqual(verdict['normalized_metrics_summary']['free_drop_vs_plan'], 300 / 512)


class LT2RuntimeGuardContractTest(unittest.TestCase):
    def test_backend_guard_disabled_does_not_block_run(self) -> None:
        self.assertFalse(
            run_lt2_w5_longtest.backend_guard_blocks_run(
                {'status': 'disabled'}
            )
        )

    def test_ensure_backend_ready_uses_localstack_helper_for_localstack_profile(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            repo_root = pathlib.Path(tmp_dir)
            matrix_root = repo_root / '.tachyon-validation' / 'lt2-backend-ready-helper-test'
            matrix_root.mkdir(parents=True, exist_ok=True)
            runtime_root = repo_root / '.localstack-volume'
            backend_profile = {
                'backend_kind': 'localstack_s3',
                'backend_profile_version': 'localstack_s3_v1',
                'runtime_dirs': [runtime_root],
                'runtime_dir': runtime_root,
                'endpoint': 'http://127.0.0.1:4566',
                'bucket': 'tachyon-data',
            }
            report_path = matrix_root / 'backend_ready.json'
            report_path.write_text(
                json.dumps({
                    'status': 'ok',
                    'blocked_reason': '',
                    'report_path': str(report_path),
                }) + '\n',
                encoding='utf-8',
            )
            seen: dict[str, object] = {}

            def fake_run_capture(cmd, *, cwd, env, timeout=None):
                seen['cmd'] = list(cmd)
                seen['cwd'] = cwd
                seen['S3_ENDPOINT'] = env.get('S3_ENDPOINT')
                return mock.Mock(returncode=0, stdout='', stderr='')

            result = None
            with mock.patch.object(run_lt2_w5_longtest, 'run_capture', side_effect=fake_run_capture):
                result = run_lt2_w5_longtest.ensure_backend_ready(
                    repo_root=repo_root,
                    matrix_root=matrix_root,
                    env={
                        'S3_ENDPOINT': 'http://127.0.0.1:4566',
                        'S3_BUCKET': 'tachyon-data',
                        'S3_REGION': 'us-east-1',
                        'S3_ACCESS_KEY': 'test',
                        'S3_SECRET_KEY': 'test',
                    },
                    backend_profile=backend_profile,
                    run_id='lt2-backend-ready-helper-test',
                )

        self.assertEqual(result['status'], 'ok')
        self.assertEqual(seen.get('cwd'), repo_root)
        self.assertEqual(seen.get('S3_ENDPOINT'), 'http://127.0.0.1:4566')
        self.assertIn('ensure_localstack_s3.py', ' '.join(str(part) for part in (seen.get('cmd') or [])))

    def test_main_passes_merged_runtime_env_to_backend_cleanup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            repo_root = pathlib.Path(tmp_dir)
            output_dir = repo_root / '.tachyon-validation' / 'lt2-env-wiring-test'
            runtime_root = repo_root / '.s3-runtime'
            runtime_root.mkdir(parents=True, exist_ok=True)
            (repo_root / 'tachyon.env').write_text(
                '\n'.join([
                    'export S3_ENDPOINT="http://127.0.0.1:4566"',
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

            def fake_safe_run_backend_cleanup(*, env, **kwargs):
                seen['S3_ENDPOINT'] = env.get('S3_ENDPOINT', '')
                seen['S3_BUCKET'] = env.get('S3_BUCKET', '')
                return {
                    'status': 'error',
                    'blocked_reason': 'synthetic_stop',
                    'cleanup_verified': 0,
                    'report_path': str(output_dir / 'backend_s3_cleanup_pre.json'),
                }

            with mock.patch.object(run_lt2_w5_longtest, 'parse_args', return_value=args), \
                    mock.patch.object(run_lt2_w5_longtest, 'repo_root_from_script', return_value=repo_root), \
                    mock.patch.object(run_lt2_w5_longtest, 'resolve_lt2_backend_profile', return_value={
                        'backend_kind': 'generic_s3',
                        'backend_profile_version': 'generic_s3_v1',
                        'cleanup_mode': 'generic_s3',
                        'runtime_dirs': [runtime_root],
                        'runtime_dir': runtime_root,
                    }), \
                    mock.patch.object(run_lt2_w5_longtest, 'write_shim_wait_config', return_value=output_dir / 'shim_wait_config.env'), \
                    mock.patch.object(run_lt2_w5_longtest, 'capture_git_snapshot', return_value={}), \
                    mock.patch.object(run_lt2_w5_longtest, 'resolve_shim_wait_config', return_value={}), \
                    mock.patch.object(run_lt2_w5_longtest, 'make_backend_cleanup_result', side_effect=lambda *a, **k: {'status': 'not_run', 'report_path': ''}), \
                    mock.patch.object(run_lt2_w5_longtest, 'make_shm_janitor_result', side_effect=lambda *a, **k: {'status': 'not_run', 'report_path': ''}), \
                    mock.patch.object(run_lt2_w5_longtest, 'safe_run_backend_cleanup', side_effect=fake_safe_run_backend_cleanup), \
                    mock.patch.object(run_lt2_w5_longtest, 'safe_run_shm_janitor', return_value={'status': 'ok', 'report_path': str(output_dir / 'shm_janitor_post.env'), 'returncode': 0}), \
                    mock.patch.object(run_lt2_w5_longtest, 'write_json'), \
                    mock.patch.object(run_lt2_w5_longtest, 'write_lt2_outputs'), \
                    mock.patch.dict('os.environ', {}, clear=True):
                stdout = io.StringIO()
                with contextlib.redirect_stdout(stdout):
                    rc = run_lt2_w5_longtest.main()

        self.assertEqual(rc, 2)
        self.assertEqual(seen.get('S3_ENDPOINT'), 'http://127.0.0.1:4566')
        self.assertEqual(seen.get('S3_BUCKET'), 'tachyon-data')

    def test_main_invokes_backend_ready_helper_for_localstack_profile(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            repo_root = pathlib.Path(tmp_dir)
            output_dir = repo_root / '.tachyon-validation' / 'lt2-backend-ready-test'
            runtime_root = repo_root / '.localstack-volume'
            runtime_root.mkdir(parents=True, exist_ok=True)
            (repo_root / 'tachyon.env').write_text(
                '\n'.join([
                    'export S3_ENDPOINT="http://127.0.0.1:4566"',
                    'export S3_BUCKET="tachyon-data"',
                    'export TACHYON_POOL_SIZE="1073741824"',
                    '',
                ]),
                encoding='utf-8',
            )
            args = argparse.Namespace(
                output_root=str(output_dir.parent),
                output_dir=str(output_dir),
                run_id='lt2-backend-ready-test',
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

            def fake_ensure_backend_ready(*, backend_profile, env, **kwargs):
                seen['backend_kind'] = str(backend_profile.get('backend_kind') or '')
                seen['runtime_dir'] = str(backend_profile.get('runtime_dir') or '')
                seen['S3_ENDPOINT'] = str(env.get('S3_ENDPOINT') or '')
                return {
                    'status': 'ok',
                    'report_path': str(output_dir / 'backend_ready.json'),
                    'blocked_reason': '',
                }

            with mock.patch.object(run_lt2_w5_longtest, 'parse_args', return_value=args), \
                    mock.patch.object(run_lt2_w5_longtest, 'repo_root_from_script', return_value=repo_root), \
                    mock.patch.object(run_lt2_w5_longtest, 'resolve_lt2_backend_profile', return_value={
                        'backend_kind': 'localstack_s3',
                        'backend_profile_version': 'localstack_s3_v1',
                        'cleanup_mode': 'generic_s3',
                        'runtime_dirs': [runtime_root],
                        'runtime_dir': runtime_root,
                    }), \
                    mock.patch.object(run_lt2_w5_longtest, 'write_shim_wait_config', return_value=output_dir / 'shim_wait_config.env'), \
                    mock.patch.object(run_lt2_w5_longtest, 'capture_git_snapshot', return_value={}), \
                    mock.patch.object(run_lt2_w5_longtest, 'resolve_shim_wait_config', return_value={}), \
                    mock.patch.object(run_lt2_w5_longtest, 'ensure_backend_ready', side_effect=fake_ensure_backend_ready), \
                    mock.patch.object(run_lt2_w5_longtest, 'make_backend_cleanup_result', side_effect=lambda *a, **k: {'status': 'not_run', 'report_path': ''}), \
                    mock.patch.object(run_lt2_w5_longtest, 'make_shm_janitor_result', side_effect=lambda *a, **k: {'status': 'not_run', 'report_path': ''}), \
                    mock.patch.object(run_lt2_w5_longtest, 'safe_run_backend_cleanup', return_value={'status': 'blocked', 'report_path': str(output_dir / 'backend_s3_cleanup_pre.json'), 'blocked_reason': 'synthetic_stop', 'cleanup_verified': 0}), \
                    mock.patch.object(run_lt2_w5_longtest, 'safe_run_shm_janitor', return_value={'status': 'ok', 'report_path': str(output_dir / 'shm_janitor_post.env'), 'returncode': 0}), \
                    mock.patch.object(run_lt2_w5_longtest, 'backend_guard_blocks_run', return_value=True), \
                    mock.patch.object(run_lt2_w5_longtest, 'write_lt2_outputs'), \
                    mock.patch.dict('os.environ', {}, clear=True):
                with contextlib.redirect_stdout(io.StringIO()):
                    rc = run_lt2_w5_longtest.main()

        self.assertEqual(rc, 2)
        self.assertEqual(seen.get('backend_kind'), 'localstack_s3')
        self.assertEqual(seen.get('runtime_dir'), str(runtime_root))
        self.assertEqual(seen.get('S3_ENDPOINT'), 'http://127.0.0.1:4566')


if __name__ == '__main__':
    unittest.main()
