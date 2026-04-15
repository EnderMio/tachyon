#!/usr/bin/env python3
from __future__ import annotations

import pathlib
import re
from typing import Any, Dict, List, Optional, Sequence

from longtest_common import parse_optional_int

PRESSURE_TERMINAL_OPEN_RE = re.compile(r'\bterminal_outcome=OPEN\b')
PRESSURE_NOTIFY_OPEN_RE = re.compile(r'\bevent=notify_open\b.*\bgate_state=OPEN\b')
PRESSURE_ENTER_THROTTLED_RE = re.compile(r'\bevent=enter_throttled\b')
PRESSURE_BENCH_ENTER_THROTTLED_RE = re.compile(r'\[Shim\]\[Backpressure\] event=enter_throttled\b')
PRESSURE_BENCH_EXIT_THROTTLED_RE = re.compile(r'\[Shim\]\[Backpressure\] event=exit_throttled\b')
PRESSURE_BENCH_AUTHORITY_OPEN_RE = re.compile(
    r'\[Shim\]\[Backpressure\] event=authority_open\b.*\bterminal_outcome=OPEN\b'
)
PRESSURE_BENCH_AUTHORITY_FAIL_RE = re.compile(r'\[Shim\]\[Backpressure\] event=authority_fail\b')
PRESSURE_BENCH_TIMEOUT_RE = re.compile(
    r'(\[Shim\]\[Backpressure\].*event=timeout|benchmark: Connection timed out)'
)
PRESSURE_BENCH_RESULT_RE = re.compile(r'^RESULT\b')
PRESSURE_AUTHORITY_ENTER_THROTTLED_EVENT_RE = re.compile(r'\[Worker\]\[PressureAuthority\] event=enter_throttled\b')
PRESSURE_AUTHORITY_TERMINAL_OPEN_EVENT_RE = re.compile(r'\[Worker\]\[PressureAuthority\] event=terminal_open\b')
PRESSURE_AUTHORITY_TERMINAL_EXPLICIT_FAIL_EVENT_RE = re.compile(r'\[Worker\]\[PressureAuthority\] event=terminal_explicit_fail\b')
PRESSURE_REQUIRED_NUMERIC_KEYS = (
    'pool_gate_throttled_count',
    'mechanism_backpressure_enter_throttled_total_max',
    'mechanism_backpressure_exit_throttled_total_max',
    'mechanism_backpressure_wait_wakeup_total_max',
    'mechanism_backpressure_wait_timeout_total_max',
    'mechanism_queue_pending_max',
    'mechanism_queue_inflight_max',
)


def read_worker_log_lines(run_dir: pathlib.Path) -> List[str]:
    worker_log = run_dir / 'single_session_worker.log'
    if not worker_log.is_file():
        return []
    try:
        return worker_log.read_text(encoding='utf-8', errors='replace').splitlines()
    except OSError:
        return []


def find_latest_bench_log_path(run_dir: pathlib.Path) -> Optional[pathlib.Path]:
    candidates = list(run_dir.glob('round_*_single_session_bench.log'))
    if not candidates:
        return None

    def sort_key(path: pathlib.Path) -> tuple[int, str]:
        match = re.match(r'round_(\d+)_single_session_bench\.log$', path.name)
        if match:
            return int(match.group(1)), path.name
        return -1, path.name

    return max(candidates, key=sort_key)


def read_latest_bench_log_lines(run_dir: pathlib.Path) -> List[str]:
    bench_log = find_latest_bench_log_path(run_dir)
    if bench_log is None or not bench_log.is_file():
        return []
    try:
        return bench_log.read_text(encoding='utf-8', errors='replace').splitlines()
    except OSError:
        return []


def scan_bench_backpressure_terminal_contract(run_dir: pathlib.Path) -> Dict[str, int]:
    counts = {
        'bench_backpressure_enter_throttled_events': 0,
        'bench_backpressure_exit_throttled_events': 0,
        'bench_backpressure_authority_open_events': 0,
        'bench_backpressure_authority_fail_events': 0,
        'bench_backpressure_timeout_events': 0,
        'bench_result_present': 0,
    }
    for line in read_latest_bench_log_lines(run_dir):
        if PRESSURE_BENCH_ENTER_THROTTLED_RE.search(line):
            counts['bench_backpressure_enter_throttled_events'] += 1
        if PRESSURE_BENCH_EXIT_THROTTLED_RE.search(line):
            counts['bench_backpressure_exit_throttled_events'] += 1
        if PRESSURE_BENCH_AUTHORITY_OPEN_RE.search(line):
            counts['bench_backpressure_authority_open_events'] += 1
        if PRESSURE_BENCH_AUTHORITY_FAIL_RE.search(line):
            counts['bench_backpressure_authority_fail_events'] += 1
        if PRESSURE_BENCH_TIMEOUT_RE.search(line):
            counts['bench_backpressure_timeout_events'] += 1
        if PRESSURE_BENCH_RESULT_RE.search(line):
            counts['bench_result_present'] = 1
    return counts


def bench_backpressure_tail_completed(run_dir: pathlib.Path) -> bool:
    counts = scan_bench_backpressure_terminal_contract(run_dir)
    enter_total = counts['bench_backpressure_enter_throttled_events']
    terminal_success_total = (
        counts['bench_backpressure_exit_throttled_events'] +
        counts['bench_backpressure_authority_open_events']
    )
    if counts['bench_result_present'] != 1:
        return False
    if counts['bench_backpressure_authority_fail_events'] > 0:
        return False
    if counts['bench_backpressure_timeout_events'] > 0:
        return False
    if enter_total <= 0:
        return False
    return terminal_success_total >= enter_total


def scan_pressure_authority_event_counts(run_dir: pathlib.Path) -> Dict[str, int]:
    counts = {
        'pressure_authority_enter_throttled_events': 0,
        'pressure_authority_terminal_open_events': 0,
        'pressure_authority_terminal_explicit_fail_events': 0,
    }
    for line in read_worker_log_lines(run_dir):
        if PRESSURE_AUTHORITY_ENTER_THROTTLED_EVENT_RE.search(line):
            counts['pressure_authority_enter_throttled_events'] += 1
        if PRESSURE_AUTHORITY_TERMINAL_OPEN_EVENT_RE.search(line):
            counts['pressure_authority_terminal_open_events'] += 1
        if PRESSURE_AUTHORITY_TERMINAL_EXPLICIT_FAIL_EVENT_RE.search(line):
            counts['pressure_authority_terminal_explicit_fail_events'] += 1
    return counts


def profile_has_decision(row: Dict[str, Any]) -> bool:
    return str(row.get('decision_present') or '').strip() == '1'


def profile_evidence_complete(row: Dict[str, Any]) -> bool:
    evidence_status = str(row.get('decision_evidence_status') or '').strip().upper()
    return bool(evidence_status) and evidence_status == 'COMPLETE'


def evidence_missing_items_set(row: Dict[str, Any]) -> set[str]:
    raw = str(row.get('decision_evidence_missing_items') or '').strip()
    if not raw:
        return set()
    return {
        token.strip().lower()
        for token in raw.split(',')
        if token.strip()
    }


def first_nonempty(*values: Any) -> str:
    for value in values:
        if value is None:
            continue
        text = str(value).strip()
        if text:
            return text
    return ''


def extract_original_failure_metadata(*mappings: Dict[str, str]) -> Dict[str, str]:
    original_failure_class = first_nonempty(*[
        mapping.get('original_failure_class', '')
        or mapping.get('W5_KE7_ORIGINAL_FAILURE_CLASS', '')
        or mapping.get('H6B2_ORIGINAL_FAILURE_CLASS', '')
        or mapping.get('H6B2_LAST_CLASS', '')
        or mapping.get('LAST_CLASS', '')
        for mapping in mappings
    ])
    original_failure_stage = first_nonempty(*[
        mapping.get('original_failure_stage', '')
        or mapping.get('W5_KE7_ORIGINAL_FAILURE_STAGE', '')
        or mapping.get('H6B2_ORIGINAL_FAILURE_STAGE', '')
        or mapping.get('H6B2_LAST_CASE', '')
        or mapping.get('LAST_CASE', '')
        for mapping in mappings
    ])
    original_failure_rc = first_nonempty(*[
        mapping.get('original_failure_rc', '')
        or mapping.get('W5_KE7_ORIGINAL_FAILURE_RC', '')
        or mapping.get('H6B2_ORIGINAL_FAILURE_RC', '')
        or mapping.get('LAST_RC', '')
        for mapping in mappings
    ])
    original_failure_source = first_nonempty(*[
        mapping.get('original_failure_source', '')
        or mapping.get('W5_KE7_ORIGINAL_FAILURE_SOURCE', '')
        or mapping.get('H6B2_ORIGINAL_FAILURE_SOURCE', '')
        or mapping.get('LAST_LOG', '')
        for mapping in mappings
    ])
    original_failure_reason = first_nonempty(*[
        mapping.get('original_failure_reason', '')
        or mapping.get('W5_KE7_ORIGINAL_FAILURE_REASON', '')
        or mapping.get('H6B2_ORIGINAL_FAILURE_REASON', '')
        or mapping.get('failure_reason', '')
        or mapping.get('WORKER_EXIT_REASON', '')
        for mapping in mappings
    ])
    original_failure_signature = first_nonempty(*[
        mapping.get('original_failure_signature', '')
        or mapping.get('W5_KE7_ORIGINAL_FAILURE_SIGNATURE', '')
        or mapping.get('H6B2_ORIGINAL_FAILURE_SIGNATURE', '')
        for mapping in mappings
    ])
    if not original_failure_signature and any(
        (original_failure_class, original_failure_stage, original_failure_rc, original_failure_source)
    ):
        original_failure_signature = (
            f'class={original_failure_class};stage={original_failure_stage};'
            f'rc={original_failure_rc};source={original_failure_source}'
        )
    return {
        'original_failure_class': original_failure_class,
        'original_failure_stage': original_failure_stage,
        'original_failure_signature': original_failure_signature,
        'original_failure_rc': original_failure_rc,
        'original_failure_source': original_failure_source,
        'original_failure_reason': original_failure_reason,
    }


def scan_pressure_authority_terminal_open_after_sample(run_dir: pathlib.Path) -> int:
    lines = read_worker_log_lines(run_dir)
    if not lines:
        return 0

    last_bench_idx = -1
    for idx, line in enumerate(lines):
        if 'bench_q3_v1' in line:
            last_bench_idx = idx
    if last_bench_idx < 0:
        return 0

    saw_terminal_open = False
    saw_notify_open = False
    for line in lines[last_bench_idx + 1:]:
        if PRESSURE_ENTER_THROTTLED_RE.search(line):
            return 0
        if PRESSURE_TERMINAL_OPEN_RE.search(line):
            saw_terminal_open = True
        if PRESSURE_NOTIFY_OPEN_RE.search(line):
            saw_notify_open = True
    return 1 if saw_terminal_open and saw_notify_open else 0


def has_conflicting_bench_failure_provenance(row: Dict[str, Any]) -> bool:
    failure_class = str(row.get('original_failure_class') or '').strip().upper()
    failure_stage = str(row.get('original_failure_stage') or '').strip().lower()
    failure_rc = parse_optional_int(row.get('original_failure_rc'))
    if failure_class != 'CASE_FAIL':
        return False
    if failure_stage != 'single_session_bench':
        return False
    if failure_rc is None or failure_rc == 0:
        return False
    return True


def list_concrete_bench_failure_profiles(profile_rows: Sequence[Dict[str, Any]]) -> List[str]:
    conflicts: List[str] = []
    for row in profile_rows:
        if not has_conflicting_bench_failure_provenance(row):
            continue
        profile = str(row.get('profile') or 'unknown_profile')
        failure_rc = str(row.get('original_failure_rc') or 'NA')
        conflicts.append(f'{profile}:single_session_bench_case_fail(rc={failure_rc})')
    return conflicts


def pressure_row_metrics(row: Dict[str, Any]) -> Dict[str, Optional[int]]:
    return {
        key: parse_optional_int(row.get(key))
        for key in PRESSURE_REQUIRED_NUMERIC_KEYS
    }


def pressure_evidence_override_applicable(row: Dict[str, Any]) -> bool:
    if str(row.get('ws_scope') or '').strip() != '>SHM':
        return False
    if not profile_has_decision(row):
        return False
    if has_conflicting_bench_failure_provenance(row):
        return False
    sample_count = parse_optional_int(row.get('mechanism_sample_count'))
    if sample_count is None or sample_count <= 0:
        return False

    evidence_status = str(row.get('decision_evidence_status') or '').strip().upper()
    if evidence_status == 'COMPLETE':
        return False

    missing_items = evidence_missing_items_set(row)
    if not missing_items or not missing_items.issubset({'bench', 'tail_latency'}):
        return False

    metrics = pressure_row_metrics(row)
    for key in PRESSURE_REQUIRED_NUMERIC_KEYS:
        value = metrics.get(key)
        if value is None or value < 0:
            return False

    gate_state = str(row.get('mechanism_last_gate_state') or '').strip().upper()
    if not gate_state or gate_state in {'NA', 'UNKNOWN'}:
        return False

    gate_throttled_count = int(metrics['pool_gate_throttled_count'] or 0)
    enter_total = int(metrics['mechanism_backpressure_enter_throttled_total_max'] or 0)
    exit_total = int(metrics['mechanism_backpressure_exit_throttled_total_max'] or 0)
    wait_wakeup_total = int(metrics['mechanism_backpressure_wait_wakeup_total_max'] or 0)
    wait_timeout_total = int(metrics['mechanism_backpressure_wait_timeout_total_max'] or 0)
    queue_pending_max = int(metrics['mechanism_queue_pending_max'] or 0)
    queue_inflight_max = int(metrics['mechanism_queue_inflight_max'] or 0)
    metadata_present = any(
        str(row.get(field) or '').strip()
        for field in (
            'original_failure_class',
            'original_failure_stage',
            'original_failure_signature',
        )
    )

    throttled_seen = gate_throttled_count > 0 or enter_total > 0
    if not throttled_seen:
        return False
    if gate_throttled_count > 0 and enter_total == 0:
        return False
    if enter_total > 0 and gate_throttled_count == 0:
        return False

    queue_or_wait_signal = (
        queue_pending_max > 0
        or queue_inflight_max > 0
        or wait_wakeup_total > 0
        or wait_timeout_total > 0
    )
    if not queue_or_wait_signal:
        return False

    if wait_timeout_total > 0:
        return metadata_present

    if metadata_present and exit_total == 0 and gate_state == 'THROTTLED':
        return True

    return exit_total > 0 and gate_state == 'OPEN'


def recommendation_ready(row: Dict[str, Any]) -> bool:
    if has_conflicting_bench_failure_provenance(row):
        return False
    evidence_ready = profile_evidence_complete(row) or pressure_evidence_override_applicable(row)
    if not profile_has_decision(row) or not evidence_ready:
        return False
    recommendation = str(row.get('recommendation') or '').strip().upper()
    return recommendation in {'COMPLETED', 'READY', 'PASS'}


def correctness_clean(row: Dict[str, Any]) -> bool:
    evidence_ready = profile_evidence_complete(row) or pressure_evidence_override_applicable(row)
    if not profile_has_decision(row) or not evidence_ready:
        return False
    summary = (row.get('bench_correctness_summary') or '').lower()
    if summary in {'missing_decision', 'missing_status_and_decision', 'insufficient_evidence'}:
        if summary == 'insufficient_evidence' and pressure_evidence_override_applicable(row):
            return True
        return False
    if 'mismatch' not in summary:
        return True
    for token in summary.replace(';', ' ').replace(',', ' ').split():
        if 'mismatch' in token and '=' in token:
            if not token.endswith('=0'):
                return False
    return True


def manifest_truth_clean(row: Dict[str, Any]) -> bool:
    status, _ = classify_manifest_truth_row(row)
    return status == 'ok'


def classify_manifest_truth_row(row: Dict[str, Any]) -> tuple[str, str]:
    profile = str(row.get('profile') or 'unknown_profile')
    evidence_status = str(row.get('decision_evidence_status') or '').strip().upper() or 'MISSING'
    summary = str(row.get('mechanism_consistency_summary') or '').strip() or 'missing'
    summary_lower = summary.lower()
    sample_count = parse_optional_int(row.get('mechanism_sample_count'))
    sample_text = 'NA' if sample_count is None else str(sample_count)
    if not profile_has_decision(row):
        return 'incomplete_evidence', (
            f'{profile}:incomplete_evidence(decision_present=0,decision_evidence_status={evidence_status},'
            f'samples={sample_text},summary={summary})'
        )
    evidence_ready = evidence_status == 'COMPLETE' or pressure_evidence_override_applicable(row)
    if not evidence_ready or sample_count is None or sample_count <= 0:
        return 'incomplete_evidence', (
            f'{profile}:incomplete_evidence(decision_evidence_status={evidence_status},'
            f'samples={sample_text},summary={summary})'
        )
    if summary_lower in {
        'missing',
        'na',
        'n/a',
        'unknown',
        'missing_decision',
        'missing_status_and_decision',
        'insufficient_evidence',
    }:
        return 'incomplete_evidence', (
            f'{profile}:incomplete_evidence(decision_evidence_status={evidence_status},'
            f'samples={sample_text},summary={summary})'
        )
    if summary_lower == 'ok':
        return 'ok', 'ok'
    return 'regressed', f'{profile}:{summary}'


def summarize_manifest_truth(profile_rows: Sequence[Dict[str, Any]]) -> tuple[str, str]:
    if not profile_rows:
        return 'unknown', 'no_profiles'
    regressions: List[str] = []
    incomplete: List[str] = []
    for row in profile_rows:
        status, summary = classify_manifest_truth_row(row)
        if status == 'regressed':
            regressions.append(summary)
        elif status == 'incomplete_evidence':
            incomplete.append(summary)
    if regressions:
        return 'regressed', ';'.join(regressions)
    if incomplete:
        return 'incomplete_evidence', ';'.join(incomplete)
    return 'ok', 'ok'


def classify_pressure_liveness_row(row: Dict[str, Any]) -> tuple[str, str, str, Dict[str, Optional[int]]]:
    profile = str(row.get('profile') or 'unknown_profile')
    ws_scope = str(row.get('ws_scope') or '')
    metrics = pressure_row_metrics(row)
    gate_state = str(row.get('mechanism_last_gate_state') or '').strip().upper()

    if not profile_has_decision(row):
        return 'incomplete_evidence', f'{profile}:pressure_evidence_incomplete(decision_present=0)', 'UNKNOWN', metrics
    evidence_ready = profile_evidence_complete(row) or pressure_evidence_override_applicable(row)
    if not evidence_ready:
        evidence_status = str(row.get('decision_evidence_status') or '').strip().upper() or 'MISSING'
        return 'incomplete_evidence', (
            f'{profile}:pressure_evidence_incomplete(decision_evidence_status={evidence_status})'
        ), 'UNKNOWN', metrics

    missing: List[str] = []
    for key in PRESSURE_REQUIRED_NUMERIC_KEYS:
        value = metrics.get(key)
        if value is None or value < 0:
            missing.append(f'{key}={row.get(key, "")}')
    if not gate_state or gate_state in {'NA', 'UNKNOWN'}:
        missing.append(f'mechanism_last_gate_state={gate_state or "MISSING"}')
    if missing:
        return 'incomplete_evidence', f'{profile}:pressure_evidence_incomplete({";".join(missing)})', 'UNKNOWN', metrics

    gate_throttled_count = int(metrics['pool_gate_throttled_count'] or 0)
    enter_total = int(metrics['mechanism_backpressure_enter_throttled_total_max'] or 0)
    exit_total = int(metrics['mechanism_backpressure_exit_throttled_total_max'] or 0)
    wait_wakeup_total = int(metrics['mechanism_backpressure_wait_wakeup_total_max'] or 0)
    wait_timeout_total = int(metrics['mechanism_backpressure_wait_timeout_total_max'] or 0)
    queue_pending_max = int(metrics['mechanism_queue_pending_max'] or 0)
    queue_inflight_max = int(metrics['mechanism_queue_inflight_max'] or 0)
    authority_terminal_open_after_sample = parse_optional_int(row.get('pressure_authority_terminal_open_after_sample')) == 1
    run_dir_text = str(row.get('run_dir') or '').strip()
    run_dir = pathlib.Path(run_dir_text) if run_dir_text else None
    bench_tail_completed = bench_backpressure_tail_completed(run_dir) if run_dir else False
    original_failure = extract_original_failure_metadata(row)
    metadata_present = any(
        original_failure.get(field, '').strip()
        for field in (
            'original_failure_class',
            'original_failure_stage',
            'original_failure_signature',
        )
    )

    if exit_total > enter_total:
        return 'regressed', (
            f'{profile}:backpressure_exit_gt_enter(exit_total={exit_total};enter_total={enter_total})'
        ), 'UNBOUNDED', metrics

    throttled_seen = gate_throttled_count > 0 or enter_total > 0
    queue_signal_seen = queue_pending_max > 0 or queue_inflight_max > 0
    wait_timeout_seen = wait_timeout_total > 0

    if gate_throttled_count > 0 and enter_total == 0:
        return 'regressed', (
            f'{profile}:throttled_samples_without_enter_counter('
            f'pool_gate_throttled_count={gate_throttled_count};enter_total={enter_total})'
        ), 'UNBOUNDED', metrics
    if enter_total > 0 and gate_throttled_count == 0:
        return 'regressed', (
            f'{profile}:enter_counter_without_throttled_samples('
            f'pool_gate_throttled_count={gate_throttled_count};enter_total={enter_total})'
        ), 'UNBOUNDED', metrics

    if ws_scope == '>SHM' and not throttled_seen:
        return 'regressed', f'{profile}:no_throttled_pressure_signal(ws_scope=>SHM)', 'UNBOUNDED', metrics

    if throttled_seen and not queue_signal_seen and not wait_timeout_seen and wait_wakeup_total <= 0:
        return 'regressed', (
            f'{profile}:throttled_without_queue_or_wait_signal('
            f'queue_pending_max={queue_pending_max};queue_inflight_max={queue_inflight_max};'
            f'wait_wakeup_total={wait_wakeup_total};wait_timeout_total={wait_timeout_total})'
        ), 'UNBOUNDED', metrics

    if wait_timeout_seen:
        if not metadata_present:
            return 'regressed', (
                f'{profile}:missing_original_failure_metadata_for_wait_timeout('
                f'wait_timeout_total={wait_timeout_total})'
            ), 'EXPLICIT_FAIL', metrics
        return 'ok', 'ok', 'EXPLICIT_FAIL', metrics

    if throttled_seen:
        if exit_total <= 0 and gate_state == 'THROTTLED' and metadata_present:
            return 'ok', 'ok', 'EXPLICIT_FAIL', metrics
        if gate_state == 'THROTTLED' and authority_terminal_open_after_sample:
            return 'ok', 'ok', 'OPEN', metrics
        if gate_state == 'THROTTLED' and bench_tail_completed:
            return 'ok', 'ok', 'OPEN', metrics
        if exit_total <= 0 or gate_state == 'THROTTLED':
            return 'regressed', (
                f'{profile}:unbounded_throttled_without_terminal_outcome('
                f'enter_total={enter_total};exit_total={exit_total};last_gate_state={gate_state})'
            ), 'UNBOUNDED', metrics
        if gate_state != 'OPEN':
            return 'regressed', (
                f'{profile}:unexpected_terminal_gate_state(last_gate_state={gate_state})'
            ), 'UNBOUNDED', metrics
        return 'ok', 'ok', 'OPEN', metrics

    if gate_state == 'OPEN':
        return 'ok', 'ok', 'OPEN', metrics
    return 'regressed', f'{profile}:unexpected_terminal_gate_state(last_gate_state={gate_state})', 'UNBOUNDED', metrics


def evaluate_pressure_liveness(profile_rows: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    aggregate_metrics: Dict[str, Optional[int]] = {
        key: None
        for key in PRESSURE_REQUIRED_NUMERIC_KEYS
    }
    if not profile_rows:
        return {
            'status': 'unknown',
            'summary': 'no_profiles',
            'terminal_outcome': 'UNKNOWN',
            'metrics': aggregate_metrics,
        }

    regressions: List[str] = []
    incomplete: List[str] = []
    terminals: List[str] = []
    for row in profile_rows:
        status, summary, terminal_outcome, row_metrics = classify_pressure_liveness_row(row)
        for key, value in row_metrics.items():
            if value is None:
                continue
            previous = aggregate_metrics.get(key)
            if previous is None or value > previous:
                aggregate_metrics[key] = value
        if terminal_outcome:
            terminals.append(terminal_outcome)
        if status == 'regressed':
            regressions.append(summary)
        elif status == 'incomplete_evidence':
            incomplete.append(summary)

    terminal_outcome = 'UNKNOWN'
    if 'UNBOUNDED' in terminals:
        terminal_outcome = 'UNBOUNDED'
    elif 'EXPLICIT_FAIL' in terminals:
        terminal_outcome = 'EXPLICIT_FAIL'
    elif 'OPEN' in terminals:
        terminal_outcome = 'OPEN'
    elif 'NO_PRESSURE' in terminals:
        terminal_outcome = 'NO_PRESSURE'

    if regressions:
        return {
            'status': 'regressed',
            'summary': ';'.join(regressions),
            'terminal_outcome': terminal_outcome,
            'metrics': aggregate_metrics,
        }
    if incomplete:
        return {
            'status': 'incomplete_evidence',
            'summary': ';'.join(incomplete),
            'terminal_outcome': terminal_outcome,
            'metrics': aggregate_metrics,
        }
    return {
        'status': 'ok',
        'summary': 'ok',
        'terminal_outcome': terminal_outcome,
        'metrics': aggregate_metrics,
    }


def summarize_pressure_liveness(profile_rows: Sequence[Dict[str, Any]]) -> tuple[str, str]:
    aggregate = evaluate_pressure_liveness(profile_rows)
    return str(aggregate['status']), str(aggregate['summary'])


def profile_ready(row: Dict[str, Any]) -> bool:
    rc = row.get('run_rc')
    return rc is not None and int(rc) == 0 and recommendation_ready(row) and correctness_clean(row) and manifest_truth_clean(row)


def evaluate_capacity_comparable_run(
    payload: Dict[str, Any],
    *,
    capacity_plan: Dict[str, Any],
) -> Dict[str, Any]:
    selected_target_bytes = parse_optional_int(capacity_plan.get('selected_target_bytes')) or 0
    pool_size_bytes = parse_optional_int(payload.get('pool_size_bytes')) or 0
    pool_total_pages = parse_optional_int(capacity_plan.get('pool_total_pages')) or 0
    min_free_pages = parse_optional_int(payload.get('min_free_pages'))
    used_pages_peak = None
    used_pages_ratio = None
    if pool_total_pages > 0 and min_free_pages is not None:
        used_pages_peak = max(0, pool_total_pages - min_free_pages)
        used_pages_ratio = used_pages_peak / pool_total_pages
    queue_depth_peak = parse_optional_int(payload.get('max_queue_depth_peak')) or 0
    upload_parallelism = parse_optional_int(capacity_plan.get('upload_parallelism')) or 0
    queue_depth_vs_parallelism = None
    if upload_parallelism > 0:
        queue_depth_vs_parallelism = queue_depth_peak / upload_parallelism
    raw_peak_drop_bytes = parse_optional_int(payload.get('runtime_guard_peak_drop_bytes')) or 0
    artifact_adjusted_peak_drop_bytes = parse_optional_int(payload.get('runtime_guard_artifact_adjusted_peak_drop_bytes'))
    artifact_same_fs_growth_bytes = parse_optional_int(payload.get('runtime_guard_artifact_same_fs_growth_bytes'))
    peak_drop_bytes = (
        artifact_adjusted_peak_drop_bytes
        if artifact_adjusted_peak_drop_bytes is not None
        else raw_peak_drop_bytes
    )
    planned_peak_extra_bytes = parse_optional_int(capacity_plan.get('planned_peak_extra_bytes')) or 0
    free_drop_vs_plan = None
    if planned_peak_extra_bytes > 0:
        free_drop_vs_plan = peak_drop_bytes / planned_peak_extra_bytes
    comparable_pressure_pages = parse_optional_int(capacity_plan.get('comparable_pressure_pages'))
    if comparable_pressure_pages is None:
        comparable_pressure_pages = parse_optional_int(capacity_plan.get('backpressure_low_pages'))
    throttle_signal = any(
        (parse_optional_int(payload.get(key)) or 0) > 0
        for key in (
            'pressure_gate_throttled_count_max',
            'pressure_backpressure_enter_throttled_total_max',
        )
    )
    queue_signal = any(
        (parse_optional_int(payload.get(key)) or 0) > 0
        for key in (
            'pressure_queue_pending_max',
            'pressure_queue_inflight_max',
            'pressure_backpressure_wait_wakeup_total_max',
            'pressure_backpressure_wait_timeout_total_max',
        )
    )
    raw_metrics_summary = {
        'pressure_liveness_status': payload.get('pressure_liveness_status'),
        'pressure_terminal_outcome': payload.get('pressure_terminal_outcome'),
        'pressure_gate_throttled_count_max': payload.get('pressure_gate_throttled_count_max'),
        'pressure_queue_pending_max': payload.get('pressure_queue_pending_max'),
        'pressure_queue_inflight_max': payload.get('pressure_queue_inflight_max'),
    }
    normalized_metrics_summary = {
        'used_pages_peak': used_pages_peak,
        'used_pages_ratio': used_pages_ratio,
        'queue_depth_vs_parallelism': queue_depth_vs_parallelism,
        'peak_drop_bytes': peak_drop_bytes,
        'raw_peak_drop_bytes': raw_peak_drop_bytes,
        'artifact_same_fs_growth_bytes': artifact_same_fs_growth_bytes,
        'free_drop_vs_plan': free_drop_vs_plan,
    }

    if payload.get('capacity_admission_ok') != 1:
        return {
            'capacity_runtime_safe': 0,
            'capacity_comparable_run_ok': 0,
            'capacity_comparable_run_status': 'insufficient_evidence',
            'capacity_blocking_stage': payload.get('capacity_blocking_stage') or 'capacity_admission',
            'capacity_blocking_reason': payload.get('capacity_blocking_reason') or 'admission_not_satisfied',
            'raw_metrics_summary': raw_metrics_summary,
            'normalized_metrics_summary': normalized_metrics_summary,
        }

    runtime_safe = 1 if int(payload.get('runtime_guard_tripped') or 0) == 0 else 0
    if payload.get('runtime_guard_status') == 'volume_dir_missing':
        runtime_safe = 0
    if runtime_safe != 1:
        return {
            'capacity_runtime_safe': 0,
            'capacity_comparable_run_ok': 0,
            'capacity_comparable_run_status': 'host_limited',
            'capacity_blocking_stage': 'runtime_capacity_guard',
            'capacity_blocking_reason': payload.get('runtime_guard_reason', ''),
            'raw_metrics_summary': raw_metrics_summary,
            'normalized_metrics_summary': normalized_metrics_summary,
        }

    if parse_optional_int(payload.get('profile_count')) in {None, 0}:
        return {
            'capacity_runtime_safe': 1,
            'capacity_comparable_run_ok': 0,
            'capacity_comparable_run_status': 'insufficient_evidence',
            'capacity_blocking_stage': 'comparable_run',
            'capacity_blocking_reason': 'profile_count=0',
            'raw_metrics_summary': raw_metrics_summary,
            'normalized_metrics_summary': normalized_metrics_summary,
        }

    if payload.get('pressure_liveness_status') != 'ok':
        return {
            'capacity_runtime_safe': 1,
            'capacity_comparable_run_ok': 0,
            'capacity_comparable_run_status': 'insufficient_evidence',
            'capacity_blocking_stage': 'comparable_run',
            'capacity_blocking_reason': f"pressure_liveness_status={payload.get('pressure_liveness_status')}",
            'raw_metrics_summary': raw_metrics_summary,
            'normalized_metrics_summary': normalized_metrics_summary,
        }

    if free_drop_vs_plan is not None and free_drop_vs_plan > 1.5:
        return {
            'capacity_runtime_safe': 1,
            'capacity_comparable_run_ok': 0,
            'capacity_comparable_run_status': 'over_stressed',
            'capacity_blocking_stage': 'comparable_run',
            'capacity_blocking_reason': f'free_drop_vs_plan={free_drop_vs_plan:.3f}',
            'raw_metrics_summary': raw_metrics_summary,
            'normalized_metrics_summary': normalized_metrics_summary,
        }

    expects_gt_pressure = selected_target_bytes > pool_size_bytes if pool_size_bytes > 0 else False
    if expects_gt_pressure:
        if not throttle_signal or not queue_signal:
            return {
                'capacity_runtime_safe': 1,
                'capacity_comparable_run_ok': 0,
                'capacity_comparable_run_status': 'under_stressed',
                'capacity_blocking_stage': 'comparable_run',
                'capacity_blocking_reason': 'missing_gt_pressure_signals',
                'raw_metrics_summary': raw_metrics_summary,
                'normalized_metrics_summary': normalized_metrics_summary,
            }
        if comparable_pressure_pages is not None and used_pages_peak is not None and used_pages_peak < comparable_pressure_pages:
            return {
                'capacity_runtime_safe': 1,
                'capacity_comparable_run_ok': 0,
                'capacity_comparable_run_status': 'under_stressed',
                'capacity_blocking_stage': 'comparable_run',
                'capacity_blocking_reason': (
                    f'used_pages_peak={used_pages_peak} comparable_pressure_pages={comparable_pressure_pages}'
                ),
                'raw_metrics_summary': raw_metrics_summary,
                'normalized_metrics_summary': normalized_metrics_summary,
            }
    elif used_pages_ratio is not None and used_pages_ratio < 0.25 and queue_depth_peak <= 0:
        return {
            'capacity_runtime_safe': 1,
            'capacity_comparable_run_ok': 0,
            'capacity_comparable_run_status': 'under_stressed',
            'capacity_blocking_stage': 'comparable_run',
            'capacity_blocking_reason': f'used_pages_ratio={used_pages_ratio:.3f}',
            'raw_metrics_summary': raw_metrics_summary,
            'normalized_metrics_summary': normalized_metrics_summary,
        }

    return {
        'capacity_runtime_safe': 1,
        'capacity_comparable_run_ok': 1,
        'capacity_comparable_run_status': 'ok',
        'capacity_blocking_stage': '',
        'capacity_blocking_reason': '',
        'raw_metrics_summary': raw_metrics_summary,
        'normalized_metrics_summary': normalized_metrics_summary,
    }
