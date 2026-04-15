#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import json
import pathlib
import subprocess
import sys
from typing import Any, Dict, List, Sequence

from longtest_common import (
    default_run_id,
    ensure_dir,
    resolve_path,
    shell_join,
    utc_iso,
    write_json,
)


DEFAULT_OUTPUT_ROOT = pathlib.Path('.tachyon-validation/experiments')
DEFAULT_LT_ALPHA_PCTS = '50,95'
DEFAULT_GT_ALPHA_PCTS = '105,125,150,200'
DEFAULT_LT_BP_MODES = 'auto'
DEFAULT_GT_BP_MODES = 'auto,off'
PLAN_FIELDS: Sequence[str] = (
    'run_id',
    'alpha_pct',
    'ws_scope',
    'bp_mode',
    'profile_target_sec',
    'output_dir',
)
POINT_ARTIFACT_FILES: Sequence[str] = (
    'summary.json',
    'manifest.json',
    'matrix_summary.tsv',
)


def repo_root_from_script() -> pathlib.Path:
    return pathlib.Path(__file__).resolve().parents[2]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description='Run LT2 backpressure benchmark v1 sweep.')
    parser.add_argument('--output-root', default=str(DEFAULT_OUTPUT_ROOT), help='Parent root for experiment directories.')
    parser.add_argument('--output-dir', help='Explicit benchmark root.')
    parser.add_argument('--run-id', help='Stable benchmark run id.')
    parser.add_argument('--profile-target-sec', type=int, default=120, help='Per-point target seconds.')
    parser.add_argument('--mixed-read-pcts', default='50', help='Mixed read percentages passed through to LT2 runner.')
    parser.add_argument('--lt-alpha-pcts', default=DEFAULT_LT_ALPHA_PCTS, help='Comma/space separated <SHM alpha percentages.')
    parser.add_argument('--gt-alpha-pcts', default=DEFAULT_GT_ALPHA_PCTS, help='Comma/space separated >SHM alpha percentages.')
    parser.add_argument('--lt-bp-modes', default=DEFAULT_LT_BP_MODES, help='Comma/space separated bp modes for <SHM points.')
    parser.add_argument('--gt-bp-modes', default=DEFAULT_GT_BP_MODES, help='Comma/space separated bp modes for >SHM points.')
    parser.add_argument('--skip-existing', action='store_true', help='Skip points whose summary.json already exists.')
    parser.add_argument('--fail-fast', action='store_true', help='Stop after the first point whose child runner returns non-zero.')
    parser.add_argument('--dry-run', action='store_true', help='Only materialize plan/manifest without executing points.')
    return parser.parse_args()


def parse_csv_tokens(raw: str, *, kind: str) -> List[str]:
    values: List[str] = []
    for chunk in str(raw).split(','):
        for token in chunk.split():
            normalized = token.strip()
            if normalized:
                values.append(normalized)
    if not values:
        raise ValueError(f'{kind} must contain at least one token')
    return values


def parse_positive_int_tokens(raw: str, *, kind: str) -> List[int]:
    values: List[int] = []
    for token in parse_csv_tokens(raw, kind=kind):
        parsed = int(token)
        if parsed <= 0:
            raise ValueError(f'{kind} values must be positive integers (got {parsed})')
        values.append(parsed)
    return values


def parse_bp_modes(raw: str, *, kind: str) -> List[str]:
    values = parse_csv_tokens(raw, kind=kind)
    allowed = {'auto', 'off'}
    for value in values:
        if value not in allowed:
            raise ValueError(f'{kind} must contain only auto/off (got {value})')
    return values


def parse_single_mixed_read_pct(raw: str) -> str:
    values = parse_csv_tokens(raw, kind='mixed_read_pcts')
    if len(values) != 1:
        raise ValueError(
            'backpressure benchmark v1 requires exactly one mixed_read_pct token; '
            f'got {",".join(values)}'
        )
    return values[0]


def resolve_benchmark_root(repo_root: pathlib.Path, args: argparse.Namespace, run_id: str) -> pathlib.Path:
    if args.output_dir:
        return resolve_path(repo_root, args.output_dir)
    root = pathlib.Path(args.output_root).expanduser()
    if not root.is_absolute():
        root = repo_root / root
    return (root / run_id).resolve()


def expected_point_fingerprint(plan_row: Dict[str, str], mixed_read_pct: str) -> Dict[str, str]:
    return {
        'run_id': str(plan_row['run_id']),
        'profile_scope': str(plan_row['ws_scope']),
        'bp_mode': str(plan_row['bp_mode']),
        'profile_target_sec': str(plan_row['profile_target_sec']),
        'mixed_read_pcts': str(mixed_read_pct),
        'alpha_pct': str(plan_row['alpha_pct']),
    }


def read_json_payload(path: pathlib.Path) -> Dict[str, Any] | None:
    try:
        payload = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def artifact_paths(run_dir: pathlib.Path) -> List[pathlib.Path]:
    return [run_dir / name for name in POINT_ARTIFACT_FILES]


def run_dir_has_point_artifacts(run_dir: pathlib.Path) -> bool:
    return any(path.exists() for path in artifact_paths(run_dir))


def actual_point_fingerprint(run_dir: pathlib.Path) -> Dict[str, str] | None:
    summary_payload = read_json_payload(run_dir / 'summary.json') or {}
    manifest_payload = read_json_payload(run_dir / 'manifest.json') or {}
    if not summary_payload and not manifest_payload:
        return None

    profile_scope = str(
        manifest_payload.get('profile_scope')
        or summary_payload.get('profile_scope')
        or ''
    ).strip()
    alpha_key = 'lt_shm_ratio_pct' if profile_scope == 'lt_shm' else 'gt_shm_ratio_pct'
    alpha_value = manifest_payload.get(alpha_key)
    if alpha_value is None and profile_scope == 'gt_shm':
        alpha_value = summary_payload.get('gt_shm_ratio_pct')

    return {
        'run_id': str(
            summary_payload.get('run_id')
            or manifest_payload.get('run_id')
            or ''
        ).strip(),
        'profile_scope': profile_scope,
        'bp_mode': str(
            summary_payload.get('bp_mode')
            or manifest_payload.get('bp_mode')
            or ''
        ).strip(),
        'profile_target_sec': str(
            summary_payload.get('profile_target_sec')
            or manifest_payload.get('profile_target_sec')
            or ''
        ).strip(),
        'mixed_read_pcts': str(
            summary_payload.get('mixed_read_pcts')
            or manifest_payload.get('mixed_read_pcts')
            or ''
        ).strip(),
        'alpha_pct': '' if alpha_value is None else str(alpha_value).strip(),
    }


def fingerprint_mismatches(expected: Dict[str, str], actual: Dict[str, str]) -> List[str]:
    mismatches: List[str] = []
    for key, expected_value in expected.items():
        actual_value = str(actual.get(key, '')).strip()
        if actual_value != str(expected_value).strip():
            mismatches.append(f'{key}:expected={expected_value} actual={actual_value}')
    return mismatches


def preflight_existing_point_dir(run_dir: pathlib.Path, plan_row: Dict[str, str], mixed_read_pct: str) -> None:
    if not run_dir_has_point_artifacts(run_dir):
        return
    actual = actual_point_fingerprint(run_dir)
    if actual is None:
        present = ','.join(path.name for path in artifact_paths(run_dir) if path.exists()) or 'unknown'
        raise RuntimeError(
            f'existing point dir has unreadable artifacts: run_dir={run_dir} present={present}'
        )
    mismatches = fingerprint_mismatches(expected_point_fingerprint(plan_row, mixed_read_pct), actual)
    if mismatches:
        raise RuntimeError(
            f'existing point dir fingerprint mismatch: run_dir={run_dir} ' + '; '.join(mismatches)
        )


def make_plan_rows(
    *,
    benchmark_root: pathlib.Path,
    profile_target_sec: int,
    lt_alpha_pcts: Sequence[int],
    gt_alpha_pcts: Sequence[int],
    lt_bp_modes: Sequence[str],
    gt_bp_modes: Sequence[str],
) -> List[Dict[str, str]]:
    rows: List[Dict[str, str]] = []
    for alpha_pct in lt_alpha_pcts:
        for bp_mode in lt_bp_modes:
            run_id = f'bpv1_a{alpha_pct}_lt_{bp_mode}'
            rows.append({
                'run_id': run_id,
                'alpha_pct': str(alpha_pct),
                'ws_scope': 'lt_shm',
                'bp_mode': bp_mode,
                'profile_target_sec': str(profile_target_sec),
                'output_dir': str(benchmark_root / run_id),
            })
    for alpha_pct in gt_alpha_pcts:
        for bp_mode in gt_bp_modes:
            run_id = f'bpv1_a{alpha_pct}_gt_{bp_mode}'
            rows.append({
                'run_id': run_id,
                'alpha_pct': str(alpha_pct),
                'ws_scope': 'gt_shm',
                'bp_mode': bp_mode,
                'profile_target_sec': str(profile_target_sec),
                'output_dir': str(benchmark_root / run_id),
            })
    return rows


def write_plan_tsv(path: pathlib.Path, rows: Sequence[Dict[str, str]]) -> None:
    with path.open('w', newline='', encoding='utf-8') as fp:
        writer = csv.DictWriter(fp, fieldnames=list(PLAN_FIELDS), delimiter='\t')
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def child_runner_command(
    repo_root: pathlib.Path,
    plan_row: Dict[str, str],
    *,
    profile_target_sec: int,
    mixed_read_pct: str,
) -> List[str]:
    child = [
        sys.executable,
        str(repo_root / 'tests' / 'scripts' / 'run_lt2_w5_longtest.py'),
        '--output-dir', plan_row['output_dir'],
        '--run-id', plan_row['run_id'],
        '--profile-target-sec', str(profile_target_sec),
        '--mixed-read-pcts', mixed_read_pct,
        '--profile-scope', plan_row['ws_scope'],
        '--bp-mode', plan_row['bp_mode'],
    ]
    alpha_pct = plan_row['alpha_pct']
    if plan_row['ws_scope'] == 'lt_shm':
        child.extend(['--lt-shm-ratio-pct', alpha_pct])
    else:
        child.extend(['--gt-shm-ratio-pct', alpha_pct])
    shell_cmd = f"source ./tachyon.env >/dev/null 2>&1 && {shell_join(child)}"
    return ['bash', '-lc', shell_cmd]


def run_point(
    repo_root: pathlib.Path,
    plan_row: Dict[str, str],
    args: argparse.Namespace,
    *,
    mixed_read_pct: str,
) -> Dict[str, Any]:
    run_dir = pathlib.Path(plan_row['output_dir'])
    preflight_existing_point_dir(run_dir, plan_row, mixed_read_pct)
    if args.skip_existing and (run_dir / 'summary.json').is_file():
        print(f"[bpv1] SKIP run_id={plan_row['run_id']} reason=summary_exists run_dir={run_dir}")
        return {
            'rc': 0,
            'summary_exists': True,
            'fatal_contract_failure': False,
        }
    ensure_dir(run_dir)
    print(
        f"[bpv1] START run_id={plan_row['run_id']} alpha={plan_row['alpha_pct']} "
        f"ws_scope={plan_row['ws_scope']} bp_mode={plan_row['bp_mode']} out={run_dir}"
    )
    proc = subprocess.run(
        child_runner_command(
            repo_root,
            plan_row,
            profile_target_sec=args.profile_target_sec,
            mixed_read_pct=mixed_read_pct,
        ),
        cwd=str(repo_root),
        check=False,
    )
    summary_exists = (run_dir / 'summary.json').is_file()
    print(f"[bpv1] END run_id={plan_row['run_id']} rc={proc.returncode}")
    if not summary_exists:
        print(
            f"[bpv1] CONTRACT_FAIL run_id={plan_row['run_id']} "
            f"reason=missing_summary_json run_dir={run_dir}"
        )
    return {
        'rc': int(proc.returncode),
        'summary_exists': summary_exists,
        'fatal_contract_failure': not summary_exists,
    }


def main() -> int:
    args = parse_args()
    repo_root = repo_root_from_script()
    try:
        mixed_read_pct = parse_single_mixed_read_pct(args.mixed_read_pcts)
    except ValueError as exc:
        print(f'[bpv1] CONFIG_ERROR {exc}', file=sys.stderr)
        return 2
    run_id = args.run_id or default_run_id('backpressure-benchmark-v1')
    benchmark_root = resolve_benchmark_root(repo_root, args, run_id)
    ensure_dir(benchmark_root)

    lt_alpha_pcts = parse_positive_int_tokens(args.lt_alpha_pcts, kind='lt_alpha_pcts')
    gt_alpha_pcts = parse_positive_int_tokens(args.gt_alpha_pcts, kind='gt_alpha_pcts')
    lt_bp_modes = parse_bp_modes(args.lt_bp_modes, kind='lt_bp_modes')
    gt_bp_modes = parse_bp_modes(args.gt_bp_modes, kind='gt_bp_modes')

    plan_rows = make_plan_rows(
        benchmark_root=benchmark_root,
        profile_target_sec=args.profile_target_sec,
        lt_alpha_pcts=lt_alpha_pcts,
        gt_alpha_pcts=gt_alpha_pcts,
        lt_bp_modes=lt_bp_modes,
        gt_bp_modes=gt_bp_modes,
    )
    plan_path = benchmark_root / 'sweep_plan.tsv'
    write_plan_tsv(plan_path, plan_rows)
    manifest_path = benchmark_root / 'benchmark_manifest.json'
    write_json(
        manifest_path,
        {
            'kind': 'backpressure_benchmark_v1',
            'created_at_utc': utc_iso(),
            'run_id': run_id,
            'benchmark_root': str(benchmark_root),
            'profile_target_sec': args.profile_target_sec,
            'mixed_read_pcts': mixed_read_pct,
            'lt_alpha_pcts': lt_alpha_pcts,
            'gt_alpha_pcts': gt_alpha_pcts,
            'lt_bp_modes': lt_bp_modes,
            'gt_bp_modes': gt_bp_modes,
            'env_bootstrap': 'bash_source_tachyon.env',
            'child_runner': str(repo_root / 'tests' / 'scripts' / 'run_lt2_w5_longtest.py'),
            'aggregator': str(repo_root / 'tests' / 'scripts' / 'aggregate_backpressure_benchmark_v1.py'),
            'planned_point_count': len(plan_rows),
            'dry_run': 1 if args.dry_run else 0,
        },
    )

    print(f"[bpv1] benchmark_root={benchmark_root}")
    print(f"[bpv1] manifest={manifest_path}")
    print(f"[bpv1] plan_tsv={plan_path}")
    print(f"[bpv1] planned_point_count={len(plan_rows)}")

    if args.dry_run:
        print('[bpv1] dry_run=1; no child LT2 points executed')
        return 0

    runner_failure = False
    for plan_row in plan_rows:
        try:
            point_result = run_point(repo_root, plan_row, args, mixed_read_pct=mixed_read_pct)
        except RuntimeError as exc:
            print(f"[bpv1] PRECHECK_FAIL run_id={plan_row['run_id']} reason={exc}", file=sys.stderr)
            return 1
        if point_result['fatal_contract_failure']:
            runner_failure = True
            break
        point_rc = int(point_result['rc'])
        if point_rc != 0 and args.fail_fast:
            runner_failure = True
            print(f"[bpv1] FAIL_FAST run_id={plan_row['run_id']} rc={point_rc}")
            break

    aggregate_cmd = [
        sys.executable,
        str(repo_root / 'tests' / 'scripts' / 'aggregate_backpressure_benchmark_v1.py'),
        '--sweep-root', str(benchmark_root),
        '--strict-missing',
    ]
    aggregate_proc = subprocess.run(aggregate_cmd, cwd=str(repo_root), check=False)
    if aggregate_proc.returncode != 0:
        return aggregate_proc.returncode
    if runner_failure:
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
