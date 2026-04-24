#!/usr/bin/env python3
from __future__ import annotations

import pathlib
from typing import Any, Dict, List, Optional, Sequence

from longtest_common import parse_optional_int, write_env_file, write_json

CAPACITY_VERDICT_REPORT_NAME = 'capacity_verdict.json'
LT2_CAPACITY_MODEL_VERSION = 'lt2_capacity_v1'
LT2_CAPACITY_COMPAT_EPOCH = 1


def make_backend_guard_payload(pre_cleanup: Dict[str, Any]) -> Dict[str, Any]:
    status = pre_cleanup.get('status')
    blocked_reason = pre_cleanup.get('blocked_reason', '')
    report_path = pre_cleanup.get('report_path', '')
    return {
        'backend_guard_status': status,
        'backend_guard_blocked_reason': blocked_reason,
        'backend_guard_report': report_path,
    }


def apply_shm_janitor_payload(
    payload: Dict[str, Any],
    *,
    age_sec: int,
    prefixes: Sequence[str],
    pre_result: Dict[str, Any],
    post_result: Dict[str, Any],
) -> None:
    payload.update({
        'shm_janitor_age_sec': age_sec,
        'shm_janitor_prefixes': list(prefixes),
        'shm_janitor_pre_status': pre_result.get('status'),
        'shm_janitor_pre_report': pre_result.get('report_path'),
        'shm_janitor_pre_stdout_log': pre_result.get('stdout_log'),
        'shm_janitor_pre_stderr_log': pre_result.get('stderr_log'),
        'shm_janitor_pre_returncode': pre_result.get('returncode'),
        'shm_janitor_pre_blocked_reason': pre_result.get('blocked_reason', ''),
        'shm_janitor_post_status': post_result.get('status'),
        'shm_janitor_post_report': post_result.get('report_path'),
        'shm_janitor_post_stdout_log': post_result.get('stdout_log'),
        'shm_janitor_post_stderr_log': post_result.get('stderr_log'),
        'shm_janitor_post_returncode': post_result.get('returncode'),
        'shm_janitor_post_blocked_reason': post_result.get('blocked_reason', ''),
    })


def append_shm_janitor_env(mapping: Dict[str, Any], payload: Dict[str, Any], prefix: str) -> None:
    mapping.update({
        f'{prefix}_SHM_JANITOR_AGE_SEC': payload.get('shm_janitor_age_sec'),
        f'{prefix}_SHM_JANITOR_PREFIXES': ','.join(payload.get('shm_janitor_prefixes', [])),
        f'{prefix}_SHM_JANITOR_PRE_STATUS': payload.get('shm_janitor_pre_status'),
        f'{prefix}_SHM_JANITOR_PRE_REPORT': payload.get('shm_janitor_pre_report'),
        f'{prefix}_SHM_JANITOR_PRE_REASON': payload.get('shm_janitor_pre_blocked_reason'),
        f'{prefix}_SHM_JANITOR_POST_STATUS': payload.get('shm_janitor_post_status'),
        f'{prefix}_SHM_JANITOR_POST_REPORT': payload.get('shm_janitor_post_report'),
        f'{prefix}_SHM_JANITOR_POST_REASON': payload.get('shm_janitor_post_blocked_reason'),
    })


def make_base_payload(
    *,
    run_id: str,
    output_dir: pathlib.Path,
    profile_target_sec: int,
    mixed_read_pcts: str,
    profile_scope: str,
    bp_mode: str,
    bp_wait_timeout_ms: int,
    bp_wait_timeout_source: str,
) -> Dict[str, Any]:
    return {
        'run_id': run_id,
        'output_dir': str(output_dir),
        'profile_target_sec': profile_target_sec,
        'mixed_read_pcts': mixed_read_pcts,
        'profile_scope': profile_scope,
        'bp_mode': bp_mode,
        'bp_wait_timeout_ms': bp_wait_timeout_ms,
        'bp_wait_timeout_source': bp_wait_timeout_source,
        'shim_sync_wait_timeout_ms': None,
        'shim_sync_wait_timeout_source': '',
        'shim_read_miss_timeout_ms': None,
        'shim_read_miss_timeout_source': '',
        'shim_wait_timeouts_match': 0,
        'shim_wait_timeout_warning': '',
        'shim_wait_config_report': '',
        'matrix_rc': None,
        'profile_count': 0,
        'successful_profiles': 0,
        'all_profile_rc_zero': 0,
        'all_profile_recommendations_ready': 0,
        'all_correctness_clean': 0,
        'all_manifest_truth_clean': 0,
        'foreground_completion_time_sec_max': None,
        'foreground_completion_source_summary': '',
        'background_object_store_completion_time_sec_max': None,
        'background_object_store_completion_source_summary': '',
        'background_object_store_completion_after_foreground_time_sec_max': None,
        'background_object_store_completion_observed_all': 0,
        'background_completion_checkpoint_all_reached': 0,
        'background_completion_contract_status_summary': '',
        'backend_drain_completed_all': 0,
        'backend_drain_activity_observed_all': 0,
        'backend_drain_completion_time_sec_max': None,
        'backend_drain_after_foreground_time_sec_max': None,
        'backend_drain_last_queue_pending_max': None,
        'backend_drain_last_queue_inflight_max': None,
        'manifest_truth_status': 'unknown',
        'manifest_truth_summary': 'not_evaluated',
        'pressure_liveness_status': 'unknown',
        'pressure_liveness_summary': 'not_evaluated',
        'pressure_terminal_outcome': 'UNKNOWN',
        'pressure_authority_enter_throttled_events_max': None,
        'pressure_authority_terminal_open_events_max': None,
        'pressure_authority_terminal_explicit_fail_events_max': None,
        'pressure_gate_throttled_count_max': None,
        'pressure_backpressure_enter_throttled_total_max': None,
        'pressure_backpressure_exit_throttled_total_max': None,
        'pressure_backpressure_wait_wakeup_total_max': None,
        'pressure_backpressure_wait_timeout_total_max': None,
        'pressure_queue_pending_max': None,
        'pressure_queue_inflight_max': None,
        'max_read_miss_total': None,
        'max_range_get_requests': None,
        'max_queue_depth_peak': None,
        'min_free_pages': None,
        'max_dirty_pages': None,
        'max_pinned_pages': None,
        'max_oldest_dirty_age_proxy_sec': None,
        'max_worker_rss_kib': None,
        'max_worker_fd_count': None,
        'runtime_guard_status': None,
        'runtime_guard_armed': 0,
        'runtime_guard_tripped': 0,
        'runtime_guard_report': '',
        'runtime_guard_samples_path': '',
        'runtime_guard_volume_dir': '',
        'runtime_guard_volume_dirs': '',
        'runtime_guard_root_count': 0,
        'runtime_guard_threshold_free_bytes': None,
        'runtime_guard_threshold_source': '',
        'runtime_guard_host_reserve_bytes': None,
        'runtime_guard_total_bytes': None,
        'runtime_guard_poll_interval_sec': None,
        'runtime_guard_consecutive_breach_samples': None,
        'runtime_guard_breach_streak': 0,
        'runtime_guard_last_free_bytes': None,
        'runtime_guard_last_free_pct': None,
        'runtime_guard_min_free_bytes': None,
        'runtime_guard_min_free_pct': None,
        'runtime_guard_peak_drop_bytes': None,
        'runtime_guard_artifact_same_fs_growth_bytes': None,
        'runtime_guard_artifact_same_fs_peak_growth_bytes': None,
        'runtime_guard_artifact_adjusted_peak_drop_bytes': None,
        'runtime_guard_aggregate_free_bytes': None,
        'runtime_guard_aggregate_total_bytes': None,
        'runtime_guard_aggregate_free_pct': None,
        'runtime_guard_runtime_safe': 0,
        'runtime_guard_last_sample_epoch': None,
        'runtime_guard_last_sample_utc': '',
        'runtime_guard_reason': '',
        'effective_backend_budget_bytes': None,
        'effective_backend_budget_source': '',
        'gt_shm_target_bytes': None,
        'gt_shm_ratio_pct': None,
        'pool_size_bytes': None,
        'page_size_bytes': None,
        'capacity_model_version': LT2_CAPACITY_MODEL_VERSION,
        'capacity_compat_epoch': LT2_CAPACITY_COMPAT_EPOCH,
        'capacity_plan_report': '',
        'capacity_runtime_report': '',
        'capacity_runtime_samples_report': '',
        'capacity_verdict_report': '',
        'capacity_admission_ok': 0,
        'capacity_runtime_safe': 0,
        'capacity_comparable_run_ok': 0,
        'capacity_comparable_run_status': 'insufficient_evidence',
        'capacity_blocking_stage': '',
        'capacity_blocking_reason': '',
        'capacity_selected_target_bytes': None,
        'capacity_published_budget_bytes': None,
        'capacity_transient_stage_window_bytes': None,
        'capacity_backend_allocation_quantum_bytes': None,
        'capacity_planned_peak_extra_bytes': None,
        'capacity_host_reserve_bytes': None,
        'capacity_admission_required_free_bytes': None,
        'capacity_reserve_ratio_pct': None,
        'capacity_host_snapshot_count': None,
    }


def apply_git_snapshot_payload(payload: Dict[str, Any], git_snapshot: Dict[str, Any]) -> None:
    payload.update(git_snapshot)


def apply_backend_cleanup_payload(
    payload: Dict[str, Any],
    *,
    backend_profile: Dict[str, Any],
    object_prefixes: List[str],
    required_free_bytes: int,
    pre_result: Dict[str, Any],
    post_result: Dict[str, Any],
) -> None:
    payload.update({
        'backend_kind': backend_profile.get('backend_kind'),
        'backend_profile_version': backend_profile.get('backend_profile_version'),
        'backend_cleanup_mode': backend_profile.get('cleanup_mode'),
        'backend_runtime_dirs': [
            str(path)
            for path in (backend_profile.get('runtime_dirs') or [])
        ],
        'backend_object_prefixes': list(object_prefixes),
        'backend_required_free_bytes': required_free_bytes,
        'backend_pre_cleanup_status': pre_result.get('status'),
        'backend_pre_cleanup_report': pre_result.get('report_path'),
        'backend_pre_cleanup_blocked_reason': pre_result.get('blocked_reason', ''),
        'backend_pre_cleanup_cleanup_verified': pre_result.get('cleanup_verified'),
        'backend_post_cleanup_status': post_result.get('status'),
        'backend_post_cleanup_report': post_result.get('report_path'),
        'backend_post_cleanup_blocked_reason': post_result.get('blocked_reason', ''),
        'backend_post_cleanup_cleanup_verified': post_result.get('cleanup_verified'),
    })
    payload.update(make_backend_guard_payload(pre_result))


def apply_lt2_runtime_capacity_guard_payload(payload: Dict[str, Any], guard_report: Dict[str, Any]) -> None:
    payload.update({
        'runtime_guard_status': guard_report.get('status'),
        'runtime_guard_armed': guard_report.get('armed'),
        'runtime_guard_tripped': guard_report.get('tripped'),
        'runtime_guard_report': guard_report.get('report_path'),
        'runtime_guard_samples_path': guard_report.get('samples_path'),
        'runtime_guard_volume_dir': guard_report.get('volume_dir'),
        'runtime_guard_volume_dirs': ','.join(guard_report.get('volume_dirs') or []),
        'runtime_guard_root_count': guard_report.get('root_count'),
        'runtime_guard_threshold_free_bytes': guard_report.get('threshold_free_bytes'),
        'runtime_guard_threshold_source': guard_report.get('threshold_source'),
        'runtime_guard_host_reserve_bytes': guard_report.get('host_reserve_bytes'),
        'runtime_guard_total_bytes': guard_report.get('total_bytes'),
        'runtime_guard_poll_interval_sec': guard_report.get('poll_interval_sec'),
        'runtime_guard_consecutive_breach_samples': guard_report.get('consecutive_breach_samples'),
        'runtime_guard_breach_streak': guard_report.get('breach_streak'),
        'runtime_guard_last_free_bytes': guard_report.get('last_free_bytes'),
        'runtime_guard_last_free_pct': guard_report.get('last_free_pct'),
        'runtime_guard_min_free_bytes': guard_report.get('min_free_bytes'),
        'runtime_guard_min_free_pct': guard_report.get('min_free_pct'),
        'runtime_guard_peak_drop_bytes': guard_report.get('aggregate_peak_drop_bytes', guard_report.get('peak_drop_bytes')),
        'runtime_guard_artifact_same_fs_growth_bytes': guard_report.get('artifact_same_fs_growth_bytes'),
        'runtime_guard_artifact_same_fs_peak_growth_bytes': guard_report.get('artifact_same_fs_peak_growth_bytes'),
        'runtime_guard_artifact_adjusted_peak_drop_bytes': guard_report.get('artifact_adjusted_peak_drop_bytes'),
        'runtime_guard_aggregate_free_bytes': guard_report.get('aggregate_free_bytes'),
        'runtime_guard_aggregate_total_bytes': guard_report.get('aggregate_total_bytes'),
        'runtime_guard_aggregate_free_pct': guard_report.get('aggregate_free_pct'),
        'runtime_guard_runtime_safe': guard_report.get('runtime_safe'),
        'runtime_guard_last_sample_epoch': guard_report.get('last_sample_epoch'),
        'runtime_guard_last_sample_utc': guard_report.get('last_sample_utc'),
        'runtime_guard_reason': guard_report.get('reason', ''),
    })


def apply_capacity_plan_payload(payload: Dict[str, Any], capacity_plan: Dict[str, Any]) -> None:
    payload.update({
        'capacity_model_version': capacity_plan.get('capacity_model_version'),
        'capacity_compat_epoch': capacity_plan.get('capacity_compat_epoch'),
        'capacity_plan_report': capacity_plan.get('report_path'),
        'capacity_runtime_report': capacity_plan.get('runtime_report_path'),
        'capacity_runtime_samples_report': capacity_plan.get('runtime_samples_path'),
        'capacity_verdict_report': capacity_plan.get('verdict_report_path'),
        'capacity_selected_target_bytes': capacity_plan.get('selected_target_bytes'),
        'capacity_published_budget_bytes': capacity_plan.get('published_budget_bytes'),
        'capacity_transient_stage_window_bytes': capacity_plan.get('transient_stage_window_bytes'),
        'capacity_backend_allocation_quantum_bytes': capacity_plan.get('backend_allocation_quantum_bytes'),
        'capacity_planned_peak_extra_bytes': capacity_plan.get('planned_peak_extra_bytes'),
        'capacity_host_reserve_bytes': capacity_plan.get('host_reserve_bytes'),
        'capacity_admission_required_free_bytes': capacity_plan.get('admission_required_free_bytes'),
        'capacity_reserve_ratio_pct': capacity_plan.get('reserve_ratio_pct'),
        'capacity_host_snapshot_count': capacity_plan.get('host_snapshot_count'),
        'page_size_bytes': capacity_plan.get('plan_fingerprint', {}).get('page_size_bytes'),
    })


def update_capacity_admission_payload(
    payload: Dict[str, Any],
    *,
    capacity_plan: Dict[str, Any],
    free_before_bytes: Optional[int],
    free_before_bytes_by_root: Optional[Dict[str, Optional[int]]] = None,
    update_capacity_plan_free_before_bytes_fn: Any,
) -> None:
    if free_before_bytes is None:
        free_before_bytes = parse_optional_int(
            (capacity_plan.get('host_snapshot') or {}).get('free_before_bytes')
        )
    update_capacity_plan_free_before_bytes_fn(
        capacity_plan,
        free_before_bytes,
        free_before_bytes_by_root=free_before_bytes_by_root,
    )
    required_free_bytes = parse_optional_int(capacity_plan.get('admission_required_free_bytes')) or 0
    failing_roots: List[str] = []
    for snapshot in (capacity_plan.get('host_snapshots') or []):
        snapshot_free_before = parse_optional_int(snapshot.get('free_before_bytes'))
        snapshot_required = parse_optional_int(snapshot.get('admission_required_free_bytes')) or 0
        if snapshot_free_before is None:
            continue
        if snapshot_free_before < snapshot_required:
            failing_roots.append(
                f"{snapshot.get('volume_dir_realpath') or snapshot.get('volume_probe_path') or 'unknown'}:"
                f'{snapshot_free_before}<{snapshot_required}'
            )
    admission_ok = 0 if failing_roots else (1 if free_before_bytes is None else int(free_before_bytes >= required_free_bytes))
    payload['capacity_admission_ok'] = admission_ok
    if admission_ok != 1:
        payload['capacity_blocking_stage'] = payload.get('capacity_blocking_stage') or 'capacity_admission'
        if failing_roots:
            payload['capacity_blocking_reason'] = payload.get('capacity_blocking_reason') or (
                'root_free_below_required:' + ';'.join(failing_roots)
            )
        else:
            payload['capacity_blocking_reason'] = payload.get('capacity_blocking_reason') or (
                f'free_before_bytes={free_before_bytes} admission_required_free_bytes={required_free_bytes}'
            )


def observed_profile_count(
    *,
    matrix_root: pathlib.Path,
    profile_rows: Sequence[Dict[str, Any]],
    profile_rows_input: Sequence[Dict[str, Any]],
) -> int:
    observed = max(len(profile_rows), len(profile_rows_input))
    runs_root = matrix_root / 'runs'
    try:
        run_dirs = sum(
            1
            for child in runs_root.iterdir()
            if child.is_dir() and not child.is_symlink()
        )
    except OSError:
        run_dirs = 0
    return max(observed, run_dirs)


def append_git_snapshot_env(mapping: Dict[str, Any], payload: Dict[str, Any], prefix: str) -> None:
    mapping.update({
        f'{prefix}_GIT_COMMIT': payload.get('git_commit'),
        f'{prefix}_GIT_COMMIT_SOURCE': payload.get('git_commit_source'),
        f'{prefix}_GIT_COMMIT_REPORT': payload.get('git_commit_report'),
        f'{prefix}_GIT_STATUS_SHORT_REPORT': payload.get('git_status_short_report'),
        f'{prefix}_GIT_STATUS_SHORT_NONEMPTY': payload.get('git_status_short_nonempty'),
    })


def append_backend_cleanup_env(mapping: Dict[str, Any], payload: Dict[str, Any], prefix: str) -> None:
    mapping.update({
        f'{prefix}_BACKEND_KIND': payload.get('backend_kind'),
        f'{prefix}_BACKEND_PROFILE_VERSION': payload.get('backend_profile_version'),
        f'{prefix}_BACKEND_CLEANUP_MODE': payload.get('backend_cleanup_mode'),
        f'{prefix}_BACKEND_RUNTIME_DIRS': ','.join(payload.get('backend_runtime_dirs', [])),
        f'{prefix}_BACKEND_OBJECT_PREFIXES': ','.join(payload.get('backend_object_prefixes', [])),
        f'{prefix}_BACKEND_REQUIRED_FREE_BYTES': payload.get('backend_required_free_bytes'),
        f'{prefix}_BACKEND_GUARD_STATUS': payload.get('backend_guard_status'),
        f'{prefix}_BACKEND_GUARD_REASON': payload.get('backend_guard_blocked_reason', ''),
        f'{prefix}_BACKEND_GUARD_REPORT': payload.get('backend_guard_report', ''),
        f'{prefix}_BACKEND_PRE_CLEANUP_STATUS': payload.get('backend_pre_cleanup_status'),
        f'{prefix}_BACKEND_PRE_CLEANUP_REPORT': payload.get('backend_pre_cleanup_report'),
        f'{prefix}_BACKEND_PRE_CLEANUP_REASON': payload.get('backend_pre_cleanup_blocked_reason', ''),
        f'{prefix}_BACKEND_PRE_CLEANUP_VERIFIED': payload.get('backend_pre_cleanup_cleanup_verified'),
        f'{prefix}_BACKEND_POST_CLEANUP_STATUS': payload.get('backend_post_cleanup_status'),
        f'{prefix}_BACKEND_POST_CLEANUP_REPORT': payload.get('backend_post_cleanup_report'),
        f'{prefix}_BACKEND_POST_CLEANUP_REASON': payload.get('backend_post_cleanup_blocked_reason', ''),
        f'{prefix}_BACKEND_POST_CLEANUP_VERIFIED': payload.get('backend_post_cleanup_cleanup_verified'),
    })


def append_lt2_runtime_capacity_guard_env(mapping: Dict[str, Any], payload: Dict[str, Any], prefix: str) -> None:
    append_runtime_guard_env(mapping, payload, prefix)


def append_runtime_guard_env(mapping: Dict[str, Any], payload: Dict[str, Any], prefix: str) -> None:
    mapping.update({
        f'{prefix}_RUNTIME_GUARD_STATUS': payload.get('runtime_guard_status'),
        f'{prefix}_RUNTIME_GUARD_ARMED': payload.get('runtime_guard_armed'),
        f'{prefix}_RUNTIME_GUARD_TRIPPED': payload.get('runtime_guard_tripped'),
        f'{prefix}_RUNTIME_GUARD_REPORT': payload.get('runtime_guard_report'),
        f'{prefix}_RUNTIME_GUARD_SAMPLES_REPORT': payload.get('runtime_guard_samples_path'),
        f'{prefix}_RUNTIME_GUARD_VOLUME_DIR': payload.get('runtime_guard_volume_dir'),
        f'{prefix}_RUNTIME_GUARD_VOLUME_DIRS': payload.get('runtime_guard_volume_dirs'),
        f'{prefix}_RUNTIME_GUARD_ROOT_COUNT': payload.get('runtime_guard_root_count'),
        f'{prefix}_RUNTIME_GUARD_THRESHOLD_FREE_BYTES': payload.get('runtime_guard_threshold_free_bytes'),
        f'{prefix}_RUNTIME_GUARD_THRESHOLD_SOURCE': payload.get('runtime_guard_threshold_source'),
        f'{prefix}_RUNTIME_GUARD_HOST_RESERVE_BYTES': payload.get('runtime_guard_host_reserve_bytes'),
        f'{prefix}_RUNTIME_GUARD_TOTAL_BYTES': payload.get('runtime_guard_total_bytes'),
        f'{prefix}_RUNTIME_GUARD_POLL_INTERVAL_SEC': payload.get('runtime_guard_poll_interval_sec'),
        f'{prefix}_RUNTIME_GUARD_CONSECUTIVE_BREACH_SAMPLES': payload.get('runtime_guard_consecutive_breach_samples'),
        f'{prefix}_RUNTIME_GUARD_BREACH_STREAK': payload.get('runtime_guard_breach_streak'),
        f'{prefix}_RUNTIME_GUARD_LAST_FREE_BYTES': payload.get('runtime_guard_last_free_bytes'),
        f'{prefix}_RUNTIME_GUARD_LAST_FREE_PCT': payload.get('runtime_guard_last_free_pct'),
        f'{prefix}_RUNTIME_GUARD_MIN_FREE_BYTES': payload.get('runtime_guard_min_free_bytes'),
        f'{prefix}_RUNTIME_GUARD_MIN_FREE_PCT': payload.get('runtime_guard_min_free_pct'),
        f'{prefix}_RUNTIME_GUARD_PEAK_DROP_BYTES': payload.get('runtime_guard_peak_drop_bytes'),
        f'{prefix}_RUNTIME_GUARD_ARTIFACT_SAME_FS_GROWTH_BYTES': payload.get('runtime_guard_artifact_same_fs_growth_bytes'),
        f'{prefix}_RUNTIME_GUARD_ARTIFACT_SAME_FS_PEAK_GROWTH_BYTES': payload.get('runtime_guard_artifact_same_fs_peak_growth_bytes'),
        f'{prefix}_RUNTIME_GUARD_ARTIFACT_ADJUSTED_PEAK_DROP_BYTES': payload.get('runtime_guard_artifact_adjusted_peak_drop_bytes'),
        f'{prefix}_RUNTIME_GUARD_AGGREGATE_FREE_BYTES': payload.get('runtime_guard_aggregate_free_bytes'),
        f'{prefix}_RUNTIME_GUARD_AGGREGATE_TOTAL_BYTES': payload.get('runtime_guard_aggregate_total_bytes'),
        f'{prefix}_RUNTIME_GUARD_AGGREGATE_FREE_PCT': payload.get('runtime_guard_aggregate_free_pct'),
        f'{prefix}_RUNTIME_GUARD_RUNTIME_SAFE': payload.get('runtime_guard_runtime_safe'),
        f'{prefix}_RUNTIME_GUARD_LAST_SAMPLE_EPOCH': payload.get('runtime_guard_last_sample_epoch'),
        f'{prefix}_RUNTIME_GUARD_LAST_SAMPLE_UTC': payload.get('runtime_guard_last_sample_utc'),
        f'{prefix}_RUNTIME_GUARD_REASON': payload.get('runtime_guard_reason', ''),
    })


def append_capacity_env(mapping: Dict[str, Any], payload: Dict[str, Any], prefix: str) -> None:
    mapping.update({
        f'{prefix}_CAPACITY_MODEL_VERSION': payload.get('capacity_model_version'),
        f'{prefix}_CAPACITY_COMPAT_EPOCH': payload.get('capacity_compat_epoch'),
        f'{prefix}_CAPACITY_PLAN_REPORT': payload.get('capacity_plan_report'),
        f'{prefix}_CAPACITY_RUNTIME_REPORT': payload.get('capacity_runtime_report'),
        f'{prefix}_CAPACITY_RUNTIME_SAMPLES_REPORT': payload.get('capacity_runtime_samples_report'),
        f'{prefix}_CAPACITY_VERDICT_REPORT': payload.get('capacity_verdict_report'),
        f'{prefix}_CAPACITY_ADMISSION_OK': payload.get('capacity_admission_ok'),
        f'{prefix}_CAPACITY_RUNTIME_SAFE': payload.get('capacity_runtime_safe'),
        f'{prefix}_CAPACITY_COMPARABLE_RUN_OK': payload.get('capacity_comparable_run_ok'),
        f'{prefix}_CAPACITY_COMPARABLE_RUN_STATUS': payload.get('capacity_comparable_run_status'),
        f'{prefix}_CAPACITY_BLOCKING_STAGE': payload.get('capacity_blocking_stage', ''),
        f'{prefix}_CAPACITY_BLOCKING_REASON': payload.get('capacity_blocking_reason', ''),
        f'{prefix}_CAPACITY_SELECTED_TARGET_BYTES': payload.get('capacity_selected_target_bytes'),
        f'{prefix}_CAPACITY_PUBLISHED_BUDGET_BYTES': payload.get('capacity_published_budget_bytes'),
        f'{prefix}_CAPACITY_TRANSIENT_STAGE_WINDOW_BYTES': payload.get('capacity_transient_stage_window_bytes'),
        f'{prefix}_CAPACITY_BACKEND_ALLOCATION_QUANTUM_BYTES': payload.get('capacity_backend_allocation_quantum_bytes'),
        f'{prefix}_CAPACITY_PLANNED_PEAK_EXTRA_BYTES': payload.get('capacity_planned_peak_extra_bytes'),
        f'{prefix}_CAPACITY_HOST_RESERVE_BYTES': payload.get('capacity_host_reserve_bytes'),
        f'{prefix}_CAPACITY_ADMISSION_REQUIRED_FREE_BYTES': payload.get('capacity_admission_required_free_bytes'),
        f'{prefix}_CAPACITY_RESERVE_RATIO_PCT': payload.get('capacity_reserve_ratio_pct'),
        f'{prefix}_CAPACITY_HOST_SNAPSHOT_COUNT': payload.get('capacity_host_snapshot_count'),
    })


def write_lt2_outputs(
    *,
    matrix_root: pathlib.Path,
    payload: Dict[str, Any],
    profile_rows: List[Dict[str, Any]],
    include_matrix_artifacts: bool,
    render_report_fn: Any,
) -> None:
    write_json(matrix_root / 'summary.json', payload)
    write_json(
        matrix_root / CAPACITY_VERDICT_REPORT_NAME,
        {
            'capacity_model_version': payload.get('capacity_model_version'),
            'capacity_compat_epoch': payload.get('capacity_compat_epoch'),
            'admission_ok': payload.get('capacity_admission_ok'),
            'runtime_safe': payload.get('capacity_runtime_safe'),
            'comparable_run_ok': payload.get('capacity_comparable_run_ok'),
            'comparable_run_status': payload.get('capacity_comparable_run_status'),
            'blocking_stage': payload.get('capacity_blocking_stage', ''),
            'blocking_reason': payload.get('capacity_blocking_reason', ''),
            'raw_metrics_summary': payload.get('capacity_raw_metrics_summary', payload.get('raw_metrics_summary', {})),
            'normalized_metrics_summary': payload.get('capacity_normalized_metrics_summary', payload.get('normalized_metrics_summary', {})),
        },
    )

    status_payload = {
        'LT2_RUN_ID': payload['run_id'],
        'LT2_STATUS': payload['final_status'],
        'LT2_DECISION': payload['decision'],
        'LT2_PROFILE_SCOPE': payload.get('profile_scope'),
        'LT2_BP_MODE': payload.get('bp_mode'),
        'LT2_BP_WAIT_TIMEOUT_MS': payload.get('bp_wait_timeout_ms'),
        'LT2_BP_WAIT_TIMEOUT_SOURCE': payload.get('bp_wait_timeout_source'),
        'LT2_SHIM_SYNC_WAIT_TIMEOUT_MS': payload.get('shim_sync_wait_timeout_ms'),
        'LT2_SHIM_SYNC_WAIT_TIMEOUT_SOURCE': payload.get('shim_sync_wait_timeout_source'),
        'LT2_SHIM_READ_MISS_TIMEOUT_MS': payload.get('shim_read_miss_timeout_ms'),
        'LT2_SHIM_READ_MISS_TIMEOUT_SOURCE': payload.get('shim_read_miss_timeout_source'),
        'LT2_SHIM_WAIT_TIMEOUTS_MATCH': payload.get('shim_wait_timeouts_match'),
        'LT2_SHIM_WAIT_TIMEOUT_WARNING': payload.get('shim_wait_timeout_warning'),
        'LT2_SHIM_WAIT_CONFIG_REPORT': payload.get('shim_wait_config_report'),
        'LT2_PRESSURE_LIVENESS_STATUS': payload.get('pressure_liveness_status'),
        'LT2_PRESSURE_LIVENESS_SUMMARY': payload.get('pressure_liveness_summary'),
        'LT2_PRESSURE_TERMINAL_OUTCOME': payload.get('pressure_terminal_outcome'),
        'LT2_PRESSURE_AUTHORITY_ENTER_THROTTLED_EVENTS_MAX': payload.get('pressure_authority_enter_throttled_events_max'),
        'LT2_PRESSURE_AUTHORITY_TERMINAL_OPEN_EVENTS_MAX': payload.get('pressure_authority_terminal_open_events_max'),
        'LT2_PRESSURE_AUTHORITY_TERMINAL_EXPLICIT_FAIL_EVENTS_MAX': payload.get(
            'pressure_authority_terminal_explicit_fail_events_max'
        ),
        'LT2_PRESSURE_GATE_THROTTLED_COUNT_MAX': payload.get('pressure_gate_throttled_count_max'),
        'LT2_PRESSURE_BACKPRESSURE_ENTER_THROTTLED_TOTAL_MAX': payload.get('pressure_backpressure_enter_throttled_total_max'),
        'LT2_PRESSURE_BACKPRESSURE_EXIT_THROTTLED_TOTAL_MAX': payload.get('pressure_backpressure_exit_throttled_total_max'),
        'LT2_PRESSURE_BACKPRESSURE_WAIT_WAKEUP_TOTAL_MAX': payload.get('pressure_backpressure_wait_wakeup_total_max'),
        'LT2_PRESSURE_BACKPRESSURE_WAIT_TIMEOUT_TOTAL_MAX': payload.get('pressure_backpressure_wait_timeout_total_max'),
        'LT2_PRESSURE_QUEUE_PENDING_MAX': payload.get('pressure_queue_pending_max'),
        'LT2_PRESSURE_QUEUE_INFLIGHT_MAX': payload.get('pressure_queue_inflight_max'),
        'LT2_FOREGROUND_COMPLETION_TIME_SEC_MAX': payload.get('foreground_completion_time_sec_max'),
        'LT2_FOREGROUND_COMPLETION_SOURCE_SUMMARY': payload.get('foreground_completion_source_summary'),
        'LT2_BACKGROUND_OBJECT_STORE_COMPLETION_TIME_SEC_MAX': payload.get('background_object_store_completion_time_sec_max'),
        'LT2_BACKGROUND_OBJECT_STORE_COMPLETION_SOURCE_SUMMARY': payload.get(
            'background_object_store_completion_source_summary'
        ),
        'LT2_BACKGROUND_OBJECT_STORE_COMPLETION_AFTER_FOREGROUND_TIME_SEC_MAX': payload.get(
            'background_object_store_completion_after_foreground_time_sec_max'
        ),
        'LT2_BACKGROUND_OBJECT_STORE_COMPLETION_OBSERVED_ALL': payload.get(
            'background_object_store_completion_observed_all'
        ),
        'LT2_BACKGROUND_COMPLETION_CHECKPOINT_ALL_REACHED': payload.get(
            'background_completion_checkpoint_all_reached'
        ),
        'LT2_BACKGROUND_COMPLETION_CONTRACT_STATUS_SUMMARY': payload.get(
            'background_completion_contract_status_summary'
        ),
        'LT2_BACKEND_DRAIN_COMPLETED_ALL': payload.get('backend_drain_completed_all'),
        'LT2_BACKEND_DRAIN_ACTIVITY_OBSERVED_ALL': payload.get('backend_drain_activity_observed_all'),
        'LT2_BACKEND_DRAIN_COMPLETION_TIME_SEC_MAX': payload.get('backend_drain_completion_time_sec_max'),
        'LT2_BACKEND_DRAIN_AFTER_FOREGROUND_TIME_SEC_MAX': payload.get(
            'backend_drain_after_foreground_time_sec_max'
        ),
        'LT2_BACKEND_DRAIN_LAST_QUEUE_PENDING_MAX': payload.get('backend_drain_last_queue_pending_max'),
        'LT2_BACKEND_DRAIN_LAST_QUEUE_INFLIGHT_MAX': payload.get('backend_drain_last_queue_inflight_max'),
    }
    if include_matrix_artifacts or payload.get('matrix_rc') is not None:
        status_payload.update({
            'LT2_MATRIX_RC': payload.get('matrix_rc'),
            'LT2_PROFILE_COUNT': payload.get('profile_count'),
            'LT2_SUCCESSFUL_PROFILES': payload.get('successful_profiles'),
            'LT2_MANIFEST_TRUTH_STATUS': payload.get('manifest_truth_status'),
            'LT2_MANIFEST_TRUTH_SUMMARY': payload.get('manifest_truth_summary'),
            'LT2_MAX_READ_MISS_TOTAL': payload.get('max_read_miss_total'),
            'LT2_MAX_RANGE_GET_REQUESTS': payload.get('max_range_get_requests'),
            'LT2_MAX_QUEUE_DEPTH_PEAK': payload.get('max_queue_depth_peak'),
            'LT2_MAX_OLDEST_DIRTY_AGE_PROXY_SEC': payload.get('max_oldest_dirty_age_proxy_sec'),
            'LT2_MAX_WORKER_RSS_KIB': payload.get('max_worker_rss_kib'),
            'LT2_MAX_WORKER_FD_COUNT': payload.get('max_worker_fd_count'),
        })
    append_git_snapshot_env(status_payload, payload, 'LT2')
    append_backend_cleanup_env(status_payload, payload, 'LT2')
    append_runtime_guard_env(status_payload, payload, 'LT2')
    append_lt2_runtime_capacity_guard_env(status_payload, payload, 'LT2')
    append_capacity_env(status_payload, payload, 'LT2')
    if payload.get('failure_stage'):
        status_payload.update({
            'LT2_FAILURE_STAGE': payload.get('failure_stage'),
            'LT2_FAILURE_REASON': payload.get('failure_reason', ''),
            'LT2_FAILURE_TRACEBACK_LOG': payload.get('failure_traceback_log', ''),
        })
    if payload.get('original_failure_class'):
        status_payload.update({
            'LT2_ORIGINAL_FAILURE_CLASS': payload.get('original_failure_class'),
            'LT2_ORIGINAL_FAILURE_STAGE': payload.get('original_failure_stage', ''),
            'LT2_ORIGINAL_FAILURE_SIGNATURE': payload.get('original_failure_signature', ''),
            'LT2_ORIGINAL_FAILURE_RC': payload.get('original_failure_rc', ''),
            'LT2_ORIGINAL_FAILURE_SOURCE': payload.get('original_failure_source', ''),
            'LT2_ORIGINAL_FAILURE_REASON': payload.get('original_failure_reason', ''),
        })
    if payload.get('effective_backend_budget_bytes') is not None:
        status_payload.update({
            'LT2_EFFECTIVE_BACKEND_BUDGET_BYTES': payload.get('effective_backend_budget_bytes'),
            'LT2_EFFECTIVE_BACKEND_BUDGET_SOURCE': payload.get('effective_backend_budget_source', ''),
            'LT2_GT_SHM_TARGET_BYTES': payload.get('gt_shm_target_bytes'),
            'LT2_GT_SHM_RATIO_PCT': payload.get('gt_shm_ratio_pct'),
            'LT2_POOL_SIZE_BYTES': payload.get('pool_size_bytes'),
        })
    if payload.get('matrix_timeout_sec') is not None:
        status_payload['LT2_MATRIX_TIMEOUT_SEC'] = payload.get('matrix_timeout_sec')
    append_shm_janitor_env(status_payload, payload, 'LT2')
    write_env_file(matrix_root / 'status.env', status_payload)

    decision_payload = {
        'recommendation': payload['decision'],
        'status': payload['final_status'],
        'profile_scope': payload.get('profile_scope'),
        'bp_mode': payload.get('bp_mode'),
        'bp_wait_timeout_ms': payload.get('bp_wait_timeout_ms'),
        'bp_wait_timeout_source': payload.get('bp_wait_timeout_source'),
        'shim_sync_wait_timeout_ms': payload.get('shim_sync_wait_timeout_ms'),
        'shim_sync_wait_timeout_source': payload.get('shim_sync_wait_timeout_source'),
        'shim_read_miss_timeout_ms': payload.get('shim_read_miss_timeout_ms'),
        'shim_read_miss_timeout_source': payload.get('shim_read_miss_timeout_source'),
        'shim_wait_timeouts_match': payload.get('shim_wait_timeouts_match'),
        'shim_wait_timeout_warning': payload.get('shim_wait_timeout_warning'),
        'shim_wait_config_report': payload.get('shim_wait_config_report'),
        'pressure_liveness_status': payload.get('pressure_liveness_status'),
        'pressure_liveness_summary': payload.get('pressure_liveness_summary'),
        'pressure_terminal_outcome': payload.get('pressure_terminal_outcome'),
        'pressure_authority_enter_throttled_events_max': payload.get('pressure_authority_enter_throttled_events_max'),
        'pressure_authority_terminal_open_events_max': payload.get('pressure_authority_terminal_open_events_max'),
        'pressure_authority_terminal_explicit_fail_events_max': payload.get(
            'pressure_authority_terminal_explicit_fail_events_max'
        ),
        'pressure_gate_throttled_count_max': payload.get('pressure_gate_throttled_count_max'),
        'pressure_backpressure_enter_throttled_total_max': payload.get('pressure_backpressure_enter_throttled_total_max'),
        'pressure_backpressure_exit_throttled_total_max': payload.get('pressure_backpressure_exit_throttled_total_max'),
        'pressure_backpressure_wait_wakeup_total_max': payload.get('pressure_backpressure_wait_wakeup_total_max'),
        'pressure_backpressure_wait_timeout_total_max': payload.get('pressure_backpressure_wait_timeout_total_max'),
        'pressure_queue_pending_max': payload.get('pressure_queue_pending_max'),
        'pressure_queue_inflight_max': payload.get('pressure_queue_inflight_max'),
        'foreground_completion_time_sec_max': payload.get('foreground_completion_time_sec_max'),
        'foreground_completion_source_summary': payload.get('foreground_completion_source_summary'),
        'background_object_store_completion_time_sec_max': payload.get('background_object_store_completion_time_sec_max'),
        'background_object_store_completion_source_summary': payload.get(
            'background_object_store_completion_source_summary'
        ),
        'background_object_store_completion_after_foreground_time_sec_max': payload.get(
            'background_object_store_completion_after_foreground_time_sec_max'
        ),
        'background_object_store_completion_observed_all': payload.get('background_object_store_completion_observed_all'),
        'background_completion_checkpoint_all_reached': payload.get('background_completion_checkpoint_all_reached'),
        'background_completion_contract_status_summary': payload.get(
            'background_completion_contract_status_summary'
        ),
        'backend_drain_completed_all': payload.get('backend_drain_completed_all'),
        'backend_drain_activity_observed_all': payload.get('backend_drain_activity_observed_all'),
        'backend_drain_completion_time_sec_max': payload.get('backend_drain_completion_time_sec_max'),
        'backend_drain_after_foreground_time_sec_max': payload.get('backend_drain_after_foreground_time_sec_max'),
        'backend_drain_last_queue_pending_max': payload.get('backend_drain_last_queue_pending_max'),
        'backend_drain_last_queue_inflight_max': payload.get('backend_drain_last_queue_inflight_max'),
    }
    if include_matrix_artifacts:
        decision_payload.update({
            'matrix_summary_tsv': matrix_root / 'matrix_summary.tsv',
            'stability_summary_csv': matrix_root / 'stability_summary.csv',
            'system_timeseries_csv': matrix_root / 'system_timeseries.csv',
            'manifest_truth_status': payload.get('manifest_truth_status'),
            'manifest_truth_summary': payload.get('manifest_truth_summary'),
        })
    append_git_snapshot_env(decision_payload, payload, 'LT2')
    append_backend_cleanup_env(decision_payload, payload, 'LT2')
    append_runtime_guard_env(decision_payload, payload, 'LT2')
    append_lt2_runtime_capacity_guard_env(decision_payload, payload, 'LT2')
    append_capacity_env(decision_payload, payload, 'LT2')
    decision_payload.update({
        'LT2_FOREGROUND_COMPLETION_SOURCE_SUMMARY': payload.get('foreground_completion_source_summary'),
        'LT2_BACKGROUND_OBJECT_STORE_COMPLETION_SOURCE_SUMMARY': payload.get(
            'background_object_store_completion_source_summary'
        ),
        'LT2_BACKGROUND_COMPLETION_CONTRACT_STATUS_SUMMARY': payload.get(
            'background_completion_contract_status_summary'
        ),
        'LT2_BACKEND_DRAIN_ACTIVITY_OBSERVED_ALL': payload.get('backend_drain_activity_observed_all'),
        'LT2_BACKEND_DRAIN_LAST_QUEUE_PENDING_MAX': payload.get('backend_drain_last_queue_pending_max'),
        'LT2_BACKEND_DRAIN_LAST_QUEUE_INFLIGHT_MAX': payload.get('backend_drain_last_queue_inflight_max'),
    })
    decision_payload.update({
        'capacity_model_version': payload.get('capacity_model_version'),
        'capacity_plan_report': payload.get('capacity_plan_report'),
        'capacity_verdict_report': payload.get('capacity_verdict_report'),
        'capacity_admission_ok': payload.get('capacity_admission_ok'),
        'capacity_runtime_safe': payload.get('capacity_runtime_safe'),
        'capacity_comparable_run_ok': payload.get('capacity_comparable_run_ok'),
        'capacity_comparable_run_status': payload.get('capacity_comparable_run_status'),
        'capacity_blocking_stage': payload.get('capacity_blocking_stage', ''),
        'capacity_blocking_reason': payload.get('capacity_blocking_reason', ''),
    })
    if payload.get('failure_stage'):
        decision_payload.update({
            'failure_stage': payload.get('failure_stage'),
            'failure_reason': payload.get('failure_reason', ''),
            'failure_traceback_log': payload.get('failure_traceback_log', ''),
        })
    if payload.get('original_failure_class'):
        decision_payload.update({
            'original_failure_class': payload.get('original_failure_class'),
            'original_failure_stage': payload.get('original_failure_stage', ''),
            'original_failure_signature': payload.get('original_failure_signature', ''),
            'original_failure_rc': payload.get('original_failure_rc', ''),
            'original_failure_source': payload.get('original_failure_source', ''),
            'original_failure_reason': payload.get('original_failure_reason', ''),
        })
    if payload.get('effective_backend_budget_bytes') is not None:
        decision_payload.update({
            'effective_backend_budget_bytes': payload.get('effective_backend_budget_bytes'),
            'effective_backend_budget_source': payload.get('effective_backend_budget_source', ''),
            'gt_shm_target_bytes': payload.get('gt_shm_target_bytes'),
            'gt_shm_ratio_pct': payload.get('gt_shm_ratio_pct'),
            'pool_size_bytes': payload.get('pool_size_bytes'),
        })
    if payload.get('matrix_timeout_sec') is not None:
        decision_payload['matrix_timeout_sec'] = payload.get('matrix_timeout_sec')
    append_shm_janitor_env(decision_payload, payload, 'LT2')
    write_env_file(matrix_root / 'decision.out', decision_payload)

    render_report_fn(matrix_root / 'report.md', payload, profile_rows)


def render_report(path: pathlib.Path, payload: Dict[str, Any], profile_rows: List[Dict[str, Any]]) -> None:
    lines = [
        '# LT2 W5 稳态混合读写长测报告',
        '',
        '## 协议',
        f"- run_id: `{payload['run_id']}`",
        f"- output_dir: `{payload['output_dir']}`",
        f"- profile_target_sec: `{payload['profile_target_sec']}`",
        f"- total_profiles: `{payload['profile_count']}`",
        f"- mixed_read_pcts: `{payload['mixed_read_pcts']}`",
        f"- profile_scope: `{payload.get('profile_scope', 'all')}`",
        f"- bp_mode: `{payload['bp_mode']}`",
        f"- bp_wait_timeout_ms: `{payload['bp_wait_timeout_ms']}` source=`{payload.get('bp_wait_timeout_source', '')}`",
        '',
        '## Git snapshot',
        f"- git_commit: `{payload.get('git_commit', 'UNKNOWN')}`",
        f"- git_commit_report: `{payload.get('git_commit_report', '')}`",
        f"- git_status_short_nonempty: `{payload.get('git_status_short_nonempty', 0)}`",
        f"- git_status_short_report: `{payload.get('git_status_short_report', '')}`",
        '',
        '## Shim wait config',
        f"- sync_wait_timeout_ms: `{payload.get('shim_sync_wait_timeout_ms')}` source=`{payload.get('shim_sync_wait_timeout_source')}`",
        f"- read_miss_timeout_ms: `{payload.get('shim_read_miss_timeout_ms')}` source=`{payload.get('shim_read_miss_timeout_source')}`",
        f"- wait_timeouts_match: `{payload.get('shim_wait_timeouts_match')}`",
        f"- warning: `{payload.get('shim_wait_timeout_warning') or 'none'}`",
        f"- report: `{payload.get('shim_wait_config_report', '')}`",
        '',
        '## Backend object cleanup',
        f"- backend_kind: `{payload.get('backend_kind', '')}` profile_version=`{payload.get('backend_profile_version', '')}` cleanup_mode=`{payload.get('backend_cleanup_mode', '')}`",
        f"- object_prefixes: `{','.join(payload.get('backend_object_prefixes', []))}`",
        f"- required_free_bytes: `{payload.get('backend_required_free_bytes')}`",
        f"- guard_status: `{payload.get('backend_guard_status', 'not_run')}`",
        f"- guard_reason: `{payload.get('backend_guard_blocked_reason', '') or 'none'}`",
        f"- guard_report: `{payload.get('backend_guard_report', '')}`",
        f"- pre_cleanup_status: `{payload.get('backend_pre_cleanup_status', 'not_run')}` verified=`{payload.get('backend_pre_cleanup_cleanup_verified', 0)}`",
        f"- pre_cleanup_report: `{payload.get('backend_pre_cleanup_report', '')}`",
        f"- post_cleanup_status: `{payload.get('backend_post_cleanup_status', 'not_run')}` verified=`{payload.get('backend_post_cleanup_cleanup_verified', 0)}`",
        f"- post_cleanup_report: `{payload.get('backend_post_cleanup_report', '')}`",
        '',
        '## Runtime capacity guard',
        f"- status: `{payload.get('runtime_guard_status', 'not_run')}` armed=`{payload.get('runtime_guard_armed', 0)}` tripped=`{payload.get('runtime_guard_tripped', 0)}`",
        f"- volume_dir: `{payload.get('runtime_guard_volume_dir', '')}`",
        f"- threshold_free_bytes: `{payload.get('runtime_guard_threshold_free_bytes')}` source=`{payload.get('runtime_guard_threshold_source', '')}` poll_interval_sec=`{payload.get('runtime_guard_poll_interval_sec')}` consecutive_breach_samples=`{payload.get('runtime_guard_consecutive_breach_samples')}`",
        f"- last_free_bytes: `{payload.get('runtime_guard_last_free_bytes')}` last_free_pct=`{payload.get('runtime_guard_last_free_pct')}` breach_streak=`{payload.get('runtime_guard_breach_streak')}` sample_utc=`{payload.get('runtime_guard_last_sample_utc', '')}`",
        f"- min_free_bytes: `{payload.get('runtime_guard_min_free_bytes')}` min_free_pct=`{payload.get('runtime_guard_min_free_pct')}` peak_drop_bytes=`{payload.get('runtime_guard_peak_drop_bytes')}` artifact_same_fs_growth_bytes=`{payload.get('runtime_guard_artifact_same_fs_growth_bytes')}` artifact_adjusted_peak_drop_bytes=`{payload.get('runtime_guard_artifact_adjusted_peak_drop_bytes')}` runtime_safe=`{payload.get('runtime_guard_runtime_safe')}`",
        f"- reason: `{payload.get('runtime_guard_reason', '') or 'none'}`",
        f"- report: `{payload.get('runtime_guard_report', '')}`",
        '',
        '## Capacity policy',
        f"- capacity_model_version: `{payload.get('capacity_model_version')}` compat_epoch=`{payload.get('capacity_compat_epoch')}`",
        f"- selected_target_bytes: `{payload.get('capacity_selected_target_bytes')}` published_budget_bytes=`{payload.get('capacity_published_budget_bytes')}`",
        f"- transient_stage_window_bytes: `{payload.get('capacity_transient_stage_window_bytes')}` backend_allocation_quantum_bytes=`{payload.get('capacity_backend_allocation_quantum_bytes')}`",
        f"- planned_peak_extra_bytes: `{payload.get('capacity_planned_peak_extra_bytes')}` host_reserve_bytes=`{payload.get('capacity_host_reserve_bytes')}` reserve_ratio_pct=`{payload.get('capacity_reserve_ratio_pct')}`",
        f"- admission_required_free_bytes: `{payload.get('capacity_admission_required_free_bytes')}`",
        f"- admission_ok: `{payload.get('capacity_admission_ok')}` runtime_safe=`{payload.get('capacity_runtime_safe')}` comparable_run_ok=`{payload.get('capacity_comparable_run_ok')}` status=`{payload.get('capacity_comparable_run_status')}`",
        f"- blocking_stage: `{payload.get('capacity_blocking_stage', '') or 'none'}` blocking_reason=`{payload.get('capacity_blocking_reason', '') or 'none'}`",
        f"- plan_report: `{payload.get('capacity_plan_report', '')}` verdict_report=`{payload.get('capacity_verdict_report', '')}` samples_report=`{payload.get('capacity_runtime_samples_report', '')}`",
        '',
        '## /dev/shm janitor',
        f"- age_sec: `{payload.get('shm_janitor_age_sec')}`",
        f"- prefixes: `{','.join(payload.get('shm_janitor_prefixes', []))}`",
        f"- pre_status: `{payload.get('shm_janitor_pre_status', 'not_run')}`",
        f"- pre_report: `{payload.get('shm_janitor_pre_report', '')}`",
        f"- post_status: `{payload.get('shm_janitor_post_status', 'not_run')}`",
        f"- post_report: `{payload.get('shm_janitor_post_report', '')}`",
        '',
        '## Correctness',
        f"- matrix_rc: `{payload['matrix_rc']}`",
        f"- successful_profiles: `{payload['successful_profiles']}` / `{payload['profile_count']}`",
        f"- all_profile_rc_zero: `{payload['all_profile_rc_zero']}`",
        f"- all_profile_recommendations_ready: `{payload['all_profile_recommendations_ready']}`",
        f"- all_correctness_clean: `{payload['all_correctness_clean']}`",
        f"- manifest_truth_status: `{payload.get('manifest_truth_status', 'unknown')}`",
        f"- manifest_truth_summary: `{payload.get('manifest_truth_summary', 'unknown')}`",
        '',
        '## Completion Contract',
        f"- foreground_completion_time_sec_max: `{payload.get('foreground_completion_time_sec_max')}`",
        f"- foreground_completion_source_summary: `{payload.get('foreground_completion_source_summary', '')}`",
        f"- background_object_store_completion_time_sec_max: `{payload.get('background_object_store_completion_time_sec_max')}`",
        f"- background_object_store_completion_source_summary: `{payload.get('background_object_store_completion_source_summary', '')}`",
        f"- background_object_store_completion_after_foreground_time_sec_max: `{payload.get('background_object_store_completion_after_foreground_time_sec_max')}`",
        f"- background_object_store_completion_observed_all: `{payload.get('background_object_store_completion_observed_all')}`",
        f"- background_completion_checkpoint_all_reached: `{payload.get('background_completion_checkpoint_all_reached')}`",
        f"- background_completion_contract_status_summary: `{payload.get('background_completion_contract_status_summary', '')}`",
        f"- backend_drain_completed_all: `{payload.get('backend_drain_completed_all')}`",
        f"- backend_drain_activity_observed_all: `{payload.get('backend_drain_activity_observed_all')}`",
        f"- backend_drain_completion_time_sec_max: `{payload.get('backend_drain_completion_time_sec_max')}`",
        f"- backend_drain_after_foreground_time_sec_max: `{payload.get('backend_drain_after_foreground_time_sec_max')}`",
        f"- backend_drain_last_queue_pending_max: `{payload.get('backend_drain_last_queue_pending_max')}`",
        f"- backend_drain_last_queue_inflight_max: `{payload.get('backend_drain_last_queue_inflight_max')}`",
        '',
        '## Pressure liveness',
        f"- pressure_liveness_status: `{payload.get('pressure_liveness_status', 'unknown')}`",
        f"- pressure_liveness_summary: `{payload.get('pressure_liveness_summary', 'unknown')}`",
        f"- pressure_terminal_outcome: `{payload.get('pressure_terminal_outcome', 'UNKNOWN')}`",
        f"- pressure_authority_enter_throttled_events_max: `{payload.get('pressure_authority_enter_throttled_events_max')}`",
        f"- pressure_authority_terminal_open_events_max: `{payload.get('pressure_authority_terminal_open_events_max')}`",
        f"- pressure_authority_terminal_explicit_fail_events_max: `{payload.get('pressure_authority_terminal_explicit_fail_events_max')}`",
        f"- pressure_gate_throttled_count_max: `{payload.get('pressure_gate_throttled_count_max')}`",
        f"- pressure_backpressure_enter_throttled_total_max: `{payload.get('pressure_backpressure_enter_throttled_total_max')}`",
        f"- pressure_backpressure_exit_throttled_total_max: `{payload.get('pressure_backpressure_exit_throttled_total_max')}`",
        f"- pressure_backpressure_wait_wakeup_total_max: `{payload.get('pressure_backpressure_wait_wakeup_total_max')}`",
        f"- pressure_backpressure_wait_timeout_total_max: `{payload.get('pressure_backpressure_wait_timeout_total_max')}`",
        f"- pressure_queue_pending_max: `{payload.get('pressure_queue_pending_max')}`",
        f"- pressure_queue_inflight_max: `{payload.get('pressure_queue_inflight_max')}`",
        '',
        '## 稳态',
        f"- max_read_miss_total: `{payload.get('max_read_miss_total')}`",
        f"- max_range_get_requests: `{payload.get('max_range_get_requests')}`",
        f"- max_queue_depth_peak: `{payload.get('max_queue_depth_peak')}`",
        f"- min_free_pages: `{payload.get('min_free_pages')}`",
        f"- max_dirty_pages: `{payload.get('max_dirty_pages')}`",
        f"- max_pinned_pages: `{payload.get('max_pinned_pages')}`",
        f"- max_oldest_dirty_age_proxy_sec: `{payload.get('max_oldest_dirty_age_proxy_sec')}`",
        f"- max_worker_rss_kib: `{payload.get('max_worker_rss_kib')}`",
        f"- max_worker_fd_count: `{payload.get('max_worker_fd_count')}`",
        '',
        '## Profile 明细',
    ]
    for row in profile_rows:
        lines.append(
            f"- `{row['profile']}`: ws_scope=`{row['ws_scope']}` run_rc=`{row['run_rc']}` recommendation=`{row['recommendation']}` foreground_completion_time_sec=`{row.get('foreground_completion_time_sec')}` foreground_completion_source=`{row.get('foreground_completion_source', '')}` background_object_store_completion_time_sec=`{row.get('background_object_store_completion_time_sec')}` background_object_store_completion_source=`{row.get('background_object_store_completion_source', '')}` background_object_store_completion_after_foreground_time_sec=`{row.get('background_object_store_completion_after_foreground_time_sec')}` background_completion_checkpoint_reached=`{row.get('background_completion_checkpoint_reached')}` background_completion_contract_status=`{row.get('background_completion_contract_status', '')}` drain_completed=`{row.get('backend_drain_completed')}` drain_activity_observed=`{row.get('backend_drain_activity_observed')}` drain_last_queue_pending=`{row.get('backend_drain_last_queue_pending')}` drain_last_queue_inflight=`{row.get('backend_drain_last_queue_inflight')}` read_miss_max=`{row['read_miss_max']}` range_get_requests_max=`{row['range_get_requests_max']}` queue_depth_peak_max=`{row['queue_depth_peak_max']}` oldest_dirty_age_proxy_sec_max=`{row['oldest_dirty_age_proxy_sec_max']}` rss_max_kib=`{row['worker_rss_kib_max']}` fd_max=`{row['worker_fd_count_max']}` correctness=`{row['bench_correctness_summary']}` mechanism_consistency=`{row.get('mechanism_consistency_summary', '')}`"
        )
    lines.extend([
        '',
        '## 结论',
        f"- final_status: `{payload['final_status']}`",
        f"- decision: `{payload['decision']}`",
        '',
        '## 产物',
        '- `matrix_summary.tsv` / `matrix_summary.json` / `status.env` / `decision.out` / `shim_wait_config.env`',
        '- `system_timeseries.csv`',
        '- `runs/*/pool_timeseries.csv` / `mechanism_timeseries.csv` / `tail_latency_timeseries.csv`',
        '- `runs/*/derived_stability_timeseries.csv`',
        '- `stability_summary.csv`',
        '- `shm_janitor_*.env` / `shm_janitor_*.stdout.log` / `shm_janitor_*.stderr.log`',
    ])
    path.write_text('\n'.join(lines) + '\n', encoding='utf-8')
