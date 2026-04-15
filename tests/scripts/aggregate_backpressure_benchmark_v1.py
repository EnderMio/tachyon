#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import json
import pathlib
from typing import Any, Dict, List, Optional, Sequence

from longtest_common import (
    load_csv_rows,
    parse_kv_tokens,
    parse_optional_int,
    read_env_file,
    resolve_path,
    utc_iso,
    write_json,
)


SUMMARY_FIELDS: Sequence[str] = (
    'run_id',
    'alpha_pct',
    'ws_scope',
    'bp_mode',
    'profile_target_sec',
    'rc',
    'final_status',
    'decision',
    'failure_stage',
    'failure_reason',
    'pressure_liveness_status',
    'pressure_terminal_outcome',
    'pressure_authority_enter_throttled_events_max',
    'pressure_authority_terminal_open_events_max',
    'pressure_authority_terminal_explicit_fail_events_max',
    'pool_gate_throttled_count_max',
    'backpressure_enter_max',
    'backpressure_exit_max',
    'backpressure_wait_wakeup_max',
    'backpressure_wait_timeout_max',
    'queue_pending_max',
    'queue_inflight_max',
    'max_read_miss_total',
    'capacity_comparable_run_status',
    'manifest_truth_status',
    'throughput_mib_per_s',
    'read_p99_us',
    'write_p99_us',
    'run_dir',
)


def repo_root_from_script() -> pathlib.Path:
    return pathlib.Path(__file__).resolve().parents[2]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description='Aggregate LT2 backpressure benchmark v1 sweep outputs.')
    parser.add_argument('--sweep-root', required=True, help='Benchmark root containing sweep_plan.tsv and run directories.')
    parser.add_argument('--plan-tsv', help='Explicit sweep plan TSV. Defaults to <sweep-root>/sweep_plan.tsv.')
    parser.add_argument('--summary-tsv', help='Explicit output TSV. Defaults to <sweep-root>/sweep_summary.tsv.')
    parser.add_argument('--summary-json', help='Explicit output JSON. Defaults to <sweep-root>/sweep_summary.json.')
    parser.add_argument('--strict-missing', action='store_true', help='Return non-zero if any planned run lacks summary.json.')
    return parser.parse_args()


def read_summary_payload(run_dir: pathlib.Path) -> Optional[Dict[str, Any]]:
    path = run_dir / 'summary.json'
    try:
        payload = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def fallback_payload(run_dir: pathlib.Path) -> Dict[str, Any]:
    status_env = read_env_file(run_dir / 'status.env')
    decision_env = read_env_file(run_dir / 'decision.out')

    def first_nonempty(*values: Optional[str]) -> str:
        for value in values:
            if value is not None and str(value).strip():
                return str(value)
        return ''

    matrix_rc = parse_optional_int(first_nonempty(status_env.get('LT2_MATRIX_RC')))
    final_status = first_nonempty(
        status_env.get('LT2_STATUS'),
        decision_env.get('status'),
    )
    if final_status == 'SUCCESS':
        rc: Any = 0
    elif matrix_rc is not None:
        rc = matrix_rc
    else:
        rc = ''

    return {
        'rc': rc,
        'final_status': final_status,
        'decision': first_nonempty(status_env.get('LT2_DECISION'), decision_env.get('recommendation')),
        'failure_stage': first_nonempty(status_env.get('LT2_FAILURE_STAGE'), decision_env.get('failure_stage')),
        'failure_reason': first_nonempty(status_env.get('LT2_FAILURE_REASON'), decision_env.get('failure_reason')),
        'pressure_liveness_status': first_nonempty(
            status_env.get('LT2_PRESSURE_LIVENESS_STATUS'),
            decision_env.get('pressure_liveness_status'),
        ),
        'pressure_terminal_outcome': first_nonempty(
            status_env.get('LT2_PRESSURE_TERMINAL_OUTCOME'),
            decision_env.get('pressure_terminal_outcome'),
        ),
        'pressure_authority_enter_throttled_events_max': first_nonempty(
            status_env.get('LT2_PRESSURE_AUTHORITY_ENTER_THROTTLED_EVENTS_MAX'),
            decision_env.get('pressure_authority_enter_throttled_events_max'),
        ),
        'pressure_authority_terminal_open_events_max': first_nonempty(
            status_env.get('LT2_PRESSURE_AUTHORITY_TERMINAL_OPEN_EVENTS_MAX'),
            decision_env.get('pressure_authority_terminal_open_events_max'),
        ),
        'pressure_authority_terminal_explicit_fail_events_max': first_nonempty(
            status_env.get('LT2_PRESSURE_AUTHORITY_TERMINAL_EXPLICIT_FAIL_EVENTS_MAX'),
            decision_env.get('pressure_authority_terminal_explicit_fail_events_max'),
        ),
        'pressure_gate_throttled_count_max': first_nonempty(
            status_env.get('LT2_PRESSURE_GATE_THROTTLED_COUNT_MAX'),
            decision_env.get('pressure_gate_throttled_count_max'),
        ),
        'pressure_backpressure_enter_throttled_total_max': first_nonempty(
            status_env.get('LT2_PRESSURE_BACKPRESSURE_ENTER_THROTTLED_TOTAL_MAX'),
            decision_env.get('pressure_backpressure_enter_throttled_total_max'),
        ),
        'pressure_backpressure_exit_throttled_total_max': first_nonempty(
            status_env.get('LT2_PRESSURE_BACKPRESSURE_EXIT_THROTTLED_TOTAL_MAX'),
            decision_env.get('pressure_backpressure_exit_throttled_total_max'),
        ),
        'pressure_backpressure_wait_wakeup_total_max': first_nonempty(
            status_env.get('LT2_PRESSURE_BACKPRESSURE_WAIT_WAKEUP_TOTAL_MAX'),
            decision_env.get('pressure_backpressure_wait_wakeup_total_max'),
        ),
        'pressure_backpressure_wait_timeout_total_max': first_nonempty(
            status_env.get('LT2_PRESSURE_BACKPRESSURE_WAIT_TIMEOUT_TOTAL_MAX'),
            decision_env.get('pressure_backpressure_wait_timeout_total_max'),
        ),
        'pressure_queue_pending_max': first_nonempty(
            status_env.get('LT2_PRESSURE_QUEUE_PENDING_MAX'),
            decision_env.get('pressure_queue_pending_max'),
        ),
        'pressure_queue_inflight_max': first_nonempty(
            status_env.get('LT2_PRESSURE_QUEUE_INFLIGHT_MAX'),
            decision_env.get('pressure_queue_inflight_max'),
        ),
        'max_read_miss_total': first_nonempty(status_env.get('LT2_MAX_READ_MISS_TOTAL')),
        'capacity_comparable_run_status': first_nonempty(
            status_env.get('LT2_CAPACITY_COMPARABLE_RUN_STATUS'),
            decision_env.get('capacity_comparable_run_status'),
        ),
        'manifest_truth_status': first_nonempty(
            status_env.get('LT2_MANIFEST_TRUTH_STATUS'),
            decision_env.get('manifest_truth_status'),
        ),
    }


def read_matrix_metrics(run_dir: pathlib.Path) -> Dict[str, str]:
    rows = load_csv_rows(run_dir / 'matrix_summary.tsv', delimiter='\t')
    if not rows:
        return {}
    if len(rows) != 1:
        raise ValueError(
            f'backpressure benchmark v1 expects exactly 1 profile row in {run_dir / "matrix_summary.tsv"} '
            f'(got {len(rows)})'
        )
    row = rows[0]
    profile_run_dir_text = str(row.get('run_dir', '') or '').strip()
    if not profile_run_dir_text:
        raise ValueError(f'matrix_summary.tsv missing run_dir for {run_dir}')
    profile_run_dir = pathlib.Path(profile_run_dir_text)

    metrics: Dict[str, str] = {
        'throughput_mib_per_s': '',
        'read_p99_us': '',
        'write_p99_us': '',
    }

    tail_rows = load_csv_rows(profile_run_dir / 'tail_latency_timeseries.csv')
    if tail_rows:
        last_tail = tail_rows[-1]
        metrics['read_p99_us'] = str(last_tail.get('read_p99_us', '') or '')
        metrics['write_p99_us'] = str(last_tail.get('write_p99_us', '') or '')

    bench_log = profile_run_dir / 'round_1_single_session_bench.log'
    try:
        lines = bench_log.read_text(encoding='utf-8', errors='replace').splitlines()
    except OSError:
        lines = []
    for line in reversed(lines):
        if not line.startswith('bench_v1 '):
            continue
        parsed = parse_kv_tokens(line[len('bench_v1 '):])
        metrics['throughput_mib_per_s'] = str(parsed.get('throughput_mib_per_s', '') or '')
        if not metrics['read_p99_us']:
            metrics['read_p99_us'] = str(parsed.get('read_p99_us', '') or '')
        if not metrics['write_p99_us']:
            metrics['write_p99_us'] = str(parsed.get('write_p99_us', '') or '')
        break

    return metrics


def build_summary_row(plan_row: Dict[str, str]) -> tuple[Dict[str, Any], bool]:
    run_dir = pathlib.Path(plan_row['output_dir'])
    payload = read_summary_payload(run_dir)
    missing = payload is None
    if payload is None:
        payload = fallback_payload(run_dir)

    matrix_metrics = read_matrix_metrics(run_dir)
    final_status = str(payload.get('final_status', '') or '')
    matrix_rc = parse_optional_int(payload.get('matrix_rc'))
    rc_value: Any
    if final_status == 'SUCCESS':
        rc_value = 0
    elif matrix_rc is not None:
        rc_value = matrix_rc
    else:
        rc_value = payload.get('rc', '')
        if rc_value in (None, ''):
            rc_value = 'MISSING' if missing else ''

    row = {
        'run_id': plan_row['run_id'],
        'alpha_pct': plan_row['alpha_pct'],
        'ws_scope': plan_row['ws_scope'],
        'bp_mode': plan_row['bp_mode'],
        'profile_target_sec': plan_row.get('profile_target_sec', ''),
        'rc': rc_value,
        'final_status': final_status,
        'decision': payload.get('decision', ''),
        'failure_stage': payload.get('failure_stage') or ('missing_summary_json' if missing else ''),
        'failure_reason': payload.get('failure_reason', ''),
        'pressure_liveness_status': payload.get('pressure_liveness_status', ''),
        'pressure_terminal_outcome': payload.get('pressure_terminal_outcome', ''),
        'pressure_authority_enter_throttled_events_max': payload.get('pressure_authority_enter_throttled_events_max', ''),
        'pressure_authority_terminal_open_events_max': payload.get('pressure_authority_terminal_open_events_max', ''),
        'pressure_authority_terminal_explicit_fail_events_max': payload.get(
            'pressure_authority_terminal_explicit_fail_events_max',
            '',
        ),
        'pool_gate_throttled_count_max': payload.get('pressure_gate_throttled_count_max', ''),
        'backpressure_enter_max': payload.get('pressure_backpressure_enter_throttled_total_max', ''),
        'backpressure_exit_max': payload.get('pressure_backpressure_exit_throttled_total_max', ''),
        'backpressure_wait_wakeup_max': payload.get('pressure_backpressure_wait_wakeup_total_max', ''),
        'backpressure_wait_timeout_max': payload.get('pressure_backpressure_wait_timeout_total_max', ''),
        'queue_pending_max': payload.get('pressure_queue_pending_max', ''),
        'queue_inflight_max': payload.get('pressure_queue_inflight_max', ''),
        'max_read_miss_total': payload.get('max_read_miss_total', ''),
        'capacity_comparable_run_status': payload.get('capacity_comparable_run_status', ''),
        'manifest_truth_status': payload.get('manifest_truth_status', ''),
        'throughput_mib_per_s': matrix_metrics.get('throughput_mib_per_s', ''),
        'read_p99_us': matrix_metrics.get('read_p99_us', ''),
        'write_p99_us': matrix_metrics.get('write_p99_us', ''),
        'run_dir': str(run_dir),
    }
    return row, missing


def write_summary_tsv(path: pathlib.Path, rows: List[Dict[str, Any]]) -> None:
    with path.open('w', newline='', encoding='utf-8') as fp:
        writer = csv.DictWriter(fp, fieldnames=list(SUMMARY_FIELDS), delimiter='\t')
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def main() -> int:
    args = parse_args()
    repo_root = repo_root_from_script()
    sweep_root = resolve_path(repo_root, args.sweep_root)
    plan_tsv = resolve_path(repo_root, args.plan_tsv) if args.plan_tsv else sweep_root / 'sweep_plan.tsv'
    summary_tsv = resolve_path(repo_root, args.summary_tsv) if args.summary_tsv else sweep_root / 'sweep_summary.tsv'
    summary_json = resolve_path(repo_root, args.summary_json) if args.summary_json else sweep_root / 'sweep_summary.json'

    plan_rows = load_csv_rows(plan_tsv, delimiter='\t')
    rows: List[Dict[str, Any]] = []
    missing_count = 0
    for plan_row in plan_rows:
        try:
            row, missing = build_summary_row(plan_row)
        except ValueError as exc:
            print(f'[bpv1-aggregate] CONTRACT_FAIL run_id={plan_row.get("run_id", "")} reason={exc}')
            return 1
        rows.append(row)
        if missing:
            missing_count += 1

    write_summary_tsv(summary_tsv, rows)
    success_count = sum(1 for row in rows if str(row.get('final_status') or '') == 'SUCCESS')
    failure_count = sum(1 for row in rows if str(row.get('final_status') or '') == 'FAILED')
    payload = {
        'kind': 'backpressure_benchmark_v1_summary',
        'generated_at_utc': utc_iso(),
        'sweep_root': str(sweep_root),
        'row_count': len(rows),
        'success_count': success_count,
        'failure_count': failure_count,
        'missing_count': missing_count,
        'rows': rows,
    }
    write_json(summary_json, payload)
    print(
        f"[bpv1-aggregate] sweep_root={sweep_root} rows={len(rows)} "
        f"success={success_count} failure={failure_count} missing={missing_count}"
    )
    print(f"[bpv1-aggregate] summary_tsv={summary_tsv}")
    print(f"[bpv1-aggregate] summary_json={summary_json}")
    if args.strict_missing and missing_count > 0:
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
