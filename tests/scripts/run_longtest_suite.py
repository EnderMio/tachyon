#!/usr/bin/env python3
from __future__ import annotations

import argparse
import pathlib
import subprocess
from typing import Any, Dict, List, Optional

from longtest_common import (
    default_run_id,
    ensure_dir,
    json_dumps,
    read_env_file,
    resolve_path,
    utc_iso,
    write_env_file,
    write_json,
)

DEFAULT_OUTPUT_ROOT = pathlib.Path('/Users/ender/Workspace/.tachyon-validation/longtests')


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description='Run the longtest suite described by longtest_patch.md (LT1 then LT2).')
    parser.add_argument('--output-root', default=str(DEFAULT_OUTPUT_ROOT), help='Disk-backed root for suite artifacts.')
    parser.add_argument('--output-dir', help='Explicit suite output directory.')
    parser.add_argument('--run-id', help='Stable suite run identifier.')
    parser.add_argument('--lt1-target-sec', type=int, default=2 * 60 * 60, help='LT1 measured duration.')
    parser.add_argument('--lt2-profile-target-sec', type=int, default=4 * 60 * 60, help='LT2 per-profile duration; default yields 8h total with two profiles.')
    parser.add_argument('--max-attempts', type=int, default=2, help='Retry budget per suite item.')
    parser.add_argument('--smoke', action='store_true', help='Use short smoke durations.')
    return parser.parse_args()


def repo_root_from_script() -> pathlib.Path:
    return pathlib.Path(__file__).resolve().parents[2]


def make_suite_dir(repo_root: pathlib.Path, args: argparse.Namespace) -> pathlib.Path:
    if args.output_dir:
        return resolve_path(repo_root, args.output_dir)
    root = pathlib.Path(args.output_root).expanduser()
    run_id = args.run_id or default_run_id('longtest-suite')
    return (root / run_id).resolve()


def run_item(name: str, cmd: List[str], cwd: pathlib.Path, output_dir: pathlib.Path) -> Dict[str, Any]:
    ensure_dir(output_dir)
    proc = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, check=False)
    (output_dir / f'{name}.stdout.log').write_text(proc.stdout, encoding='utf-8')
    (output_dir / f'{name}.stderr.log').write_text(proc.stderr, encoding='utf-8')
    status = read_env_file(output_dir / 'status.env')
    return {
        'name': name,
        'rc': proc.returncode,
        'status_env': status,
        'output_dir': str(output_dir),
    }


def render_report(path: pathlib.Path, payload: Dict[str, Any], items: List[Dict[str, Any]]) -> None:
    lines = [
        '# Longtest Suite 总报告',
        '',
        '## 协议',
        f"- suite_run_id: `{payload['suite_run_id']}`",
        f"- output_dir: `{payload['output_dir']}`",
        f"- lt1_target_sec: `{payload['lt1_target_sec']}`",
        f"- lt2_profile_target_sec: `{payload['lt2_profile_target_sec']}`",
        f"- max_attempts: `{payload['max_attempts']}`",
        '',
        '## 子实验结果',
    ]
    for item in items:
        lines.append(f"- `{item['name']}`: attempt=`{item['attempt']}` rc=`{item['rc']}` status=`{item['status']}` output_dir=`{item['output_dir']}`")
    lines.extend([
        '',
        '## 结论',
        f"- final_status: `{payload['final_status']}`",
        f"- decision: `{payload['decision']}`",
    ])
    path.write_text('\n'.join(lines) + '\n', encoding='utf-8')


def main() -> int:
    args = parse_args()
    if args.smoke:
        args.lt1_target_sec = 120
        args.lt2_profile_target_sec = 120
    repo_root = repo_root_from_script()
    suite_dir = make_suite_dir(repo_root, args)
    suite_run_id = args.run_id or suite_dir.name
    ensure_dir(suite_dir)
    write_json(suite_dir / 'manifest.json', {
        'suite_run_id': suite_run_id,
        'output_dir': str(suite_dir),
        'lt1_target_sec': args.lt1_target_sec,
        'lt2_profile_target_sec': args.lt2_profile_target_sec,
        'max_attempts': args.max_attempts,
        'smoke': int(args.smoke),
    })

    items_summary: List[Dict[str, Any]] = []
    suite_failed = False
    for item_name, script_name, item_args in (
        ('LT1', 'run_lt1_w4_longtest.py', ['--target-sec', str(args.lt1_target_sec)]),
        ('LT2', 'run_lt2_w5_longtest.py', ['--profile-target-sec', str(args.lt2_profile_target_sec)]),
    ):
        item_success = False
        for attempt in range(1, args.max_attempts + 1):
            output_dir = suite_dir / f'{item_name.lower()}_attempt{attempt}'
            child_run_id = f'{suite_run_id}-{item_name.lower()}-attempt{attempt}'
            cmd = ['python3', str(repo_root / 'tests' / 'scripts' / script_name), '--output-dir', str(output_dir), '--run-id', child_run_id, *item_args]
            result = run_item(item_name.lower(), cmd, repo_root, output_dir)
            status_env = result['status_env']
            status = status_env.get(f'{item_name}_STATUS', 'UNKNOWN')
            item_record = {
                'name': item_name,
                'attempt': attempt,
                'rc': result['rc'],
                'status': status,
                'output_dir': str(output_dir),
            }
            items_summary.append(item_record)
            if result['rc'] == 0 and status == 'SUCCESS':
                item_success = True
                break
        if not item_success:
            suite_failed = True
            break

    payload = {
        'suite_run_id': suite_run_id,
        'output_dir': str(suite_dir),
        'lt1_target_sec': args.lt1_target_sec,
        'lt2_profile_target_sec': args.lt2_profile_target_sec,
        'max_attempts': args.max_attempts,
        'final_status': 'SUCCESS' if not suite_failed else 'FAILED',
        'decision': 'PASS' if not suite_failed else 'FAIL',
        'completed_utc': utc_iso(),
    }
    write_json(suite_dir / 'summary.json', payload)
    write_env_file(suite_dir / 'status.env', {
        'LONGTEST_SUITE_RUN_ID': suite_run_id,
        'LONGTEST_SUITE_STATUS': payload['final_status'],
        'LONGTEST_SUITE_DECISION': payload['decision'],
        'LONGTEST_SUITE_OUTPUT_DIR': suite_dir,
    })
    write_env_file(suite_dir / 'decision.out', {
        'recommendation': payload['decision'],
        'status': payload['final_status'],
    })
    render_report(suite_dir / 'report.md', payload, items_summary)
    print(json_dumps(payload))
    return 0 if payload['final_status'] == 'SUCCESS' else 1


if __name__ == '__main__':
    raise SystemExit(main())
