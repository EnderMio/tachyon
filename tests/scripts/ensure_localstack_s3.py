#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import pathlib
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from typing import Any, Dict


DEFAULT_OUTPUT_ROOT = pathlib.Path('/Users/ender/Workspace/.tachyon-validation/maintenance')
DEFAULT_ENDPOINT = 'http://127.0.0.1:4566'
DEFAULT_BUCKET = 'tachyon-data'
DEFAULT_REGION = 'us-east-1'
DEFAULT_ACCESS_KEY = 'test'
DEFAULT_SECRET_KEY = 'test'
DEFAULT_CONTAINER_NAME = 'tachyon-localstack-s3'
DEFAULT_IMAGE = 'localstack/localstack:latest'
DEFAULT_VOLUME_DIR_NAME = '.localstack-volume'
DEFAULT_READY_TIMEOUT_SEC = 120


def json_dumps(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True)


def write_json(path: pathlib.Path, payload: Any) -> None:
    path.write_text(json_dumps(payload) + '\n', encoding='utf-8')


def run_capture(
    cmd: list[str],
    *,
    cwd: pathlib.Path,
    env: Dict[str, str],
    timeout: int = 180,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=timeout,
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description='Ensure the authoritative LocalStack S3 backend is ready for LT2.'
    )
    parser.add_argument('--output-root', default=str(DEFAULT_OUTPUT_ROOT), help='Root directory for readiness reports.')
    parser.add_argument('--output-dir', help='Explicit output directory.')
    parser.add_argument('--run-id', help='Stable readiness run identifier.')
    parser.add_argument('--report-name', default='backend_ready.json', help='JSON report filename.')
    parser.add_argument('--container-name', default=DEFAULT_CONTAINER_NAME, help='Docker container name.')
    parser.add_argument('--image', default=DEFAULT_IMAGE, help='LocalStack image reference.')
    parser.add_argument('--ready-timeout-sec', type=int, default=DEFAULT_READY_TIMEOUT_SEC, help='Seconds to wait for LocalStack S3 readiness.')
    return parser.parse_args()


def repo_root_from_script() -> pathlib.Path:
    return pathlib.Path(__file__).resolve().parents[2]


def make_output_dir(repo_root: pathlib.Path, args: argparse.Namespace) -> pathlib.Path:
    if args.output_dir:
        return pathlib.Path(args.output_dir).expanduser().resolve()
    run_id = args.run_id or f'localstack-ready-{int(time.time())}'
    return (pathlib.Path(args.output_root).expanduser() / run_id).resolve()


def endpoint_health_url(endpoint: str) -> str:
    normalized = str(endpoint or '').rstrip('/')
    return f'{normalized}/_localstack/health'


def wait_for_localstack_s3(endpoint: str, *, timeout_sec: int) -> Dict[str, Any]:
    health_url = endpoint_health_url(endpoint)
    deadline = time.time() + max(1, int(timeout_sec))
    last_error = ''
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(health_url, timeout=5) as response:
                payload = json.loads(response.read().decode('utf-8', errors='replace'))
            services = payload.get('services') or {}
            if str(services.get('s3') or '').strip().lower() in {'available', 'running', 'enabled'}:
                return {'status': 'ok', 'detail': payload, 'health_url': health_url}
            last_error = f"s3_service_state={services.get('s3')}"
        except (urllib.error.URLError, TimeoutError, ValueError, json.JSONDecodeError, ConnectionResetError) as exc:
            last_error = f'{type(exc).__name__}:{exc}'
        time.sleep(1)
    return {'status': 'blocked', 'blocked_reason': f'localstack_health_timeout:{last_error}', 'health_url': health_url}


def ensure_bucket_exists(
    *,
    repo_root: pathlib.Path,
    env: Dict[str, str],
    endpoint: str,
    bucket: str,
) -> Dict[str, Any]:
    if shutil.which('aws') is None:
        return {'status': 'blocked', 'blocked_reason': 'aws_cli_missing'}
    aws_env = dict(env)
    aws_env.setdefault('AWS_ACCESS_KEY_ID', env.get('S3_ACCESS_KEY', DEFAULT_ACCESS_KEY))
    aws_env.setdefault('AWS_SECRET_ACCESS_KEY', env.get('S3_SECRET_KEY', DEFAULT_SECRET_KEY))
    aws_env.setdefault('AWS_DEFAULT_REGION', env.get('S3_REGION', DEFAULT_REGION))
    head = run_capture(
        ['aws', '--endpoint-url', endpoint, 's3api', 'head-bucket', '--bucket', bucket],
        cwd=repo_root,
        env=aws_env,
        timeout=60,
    )
    if head.returncode == 0:
        return {'status': 'ok', 'bucket_preexisting': 1}
    create = run_capture(
        ['aws', '--endpoint-url', endpoint, 's3api', 'create-bucket', '--bucket', bucket],
        cwd=repo_root,
        env=aws_env,
        timeout=60,
    )
    if create.returncode == 0:
        return {'status': 'ok', 'bucket_preexisting': 0}
    stderr_text = (create.stderr or head.stderr or create.stdout or head.stdout or '').strip()
    return {'status': 'blocked', 'blocked_reason': f'bucket_create_failed:{stderr_text}'}


def ensure_container_running(
    *,
    repo_root: pathlib.Path,
    env: Dict[str, str],
    container_name: str,
    image: str,
    runtime_root: pathlib.Path,
) -> Dict[str, Any]:
    if shutil.which('docker') is None:
        return {'status': 'blocked', 'blocked_reason': 'docker_missing'}
    runtime_root.mkdir(parents=True, exist_ok=True)
    inspect = run_capture(
        ['docker', 'inspect', '-f', '{{.State.Running}}', container_name],
        cwd=repo_root,
        env=env,
        timeout=30,
    )
    if inspect.returncode == 0 and inspect.stdout.strip() == 'true':
        return {'status': 'ok', 'started': 0}
    if inspect.returncode == 0:
        start = run_capture(['docker', 'start', container_name], cwd=repo_root, env=env, timeout=60)
        if start.returncode == 0:
            return {'status': 'ok', 'started': 1, 'reused_container': 1}

    run_cmd = [
        'docker', 'run', '-d',
        '--name', container_name,
        '-p', '4566:4566',
        '-e', 'SERVICES=s3',
        '-e', 'PERSISTENCE=1',
        '-e', f'LOCALSTACK_VOLUME_DIR=/var/lib/localstack',
        '-v', f'{runtime_root}:/var/lib/localstack',
    ]
    auth_token = str(env.get('LOCALSTACK_AUTH_TOKEN') or '').strip()
    if auth_token:
        run_cmd.extend(['-e', f'LOCALSTACK_AUTH_TOKEN={auth_token}'])
    run_cmd.append(image)
    run_proc = run_capture(run_cmd, cwd=repo_root, env=env, timeout=120)
    if run_proc.returncode == 0:
        return {'status': 'ok', 'started': 1, 'reused_container': 0}
    stderr_text = (run_proc.stderr or run_proc.stdout or '').strip()
    return {'status': 'blocked', 'blocked_reason': f'docker_run_failed:{stderr_text}'}


def main() -> int:
    args = parse_args()
    repo_root = repo_root_from_script()
    output_dir = make_output_dir(repo_root, args)
    output_dir.mkdir(parents=True, exist_ok=True)
    report_path = output_dir / args.report_name

    env = dict(os.environ)
    endpoint = str(env.get('S3_ENDPOINT') or DEFAULT_ENDPOINT).strip() or DEFAULT_ENDPOINT
    bucket = str(env.get('S3_BUCKET') or DEFAULT_BUCKET).strip() or DEFAULT_BUCKET
    runtime_dir_raw = str(env.get('LOCALSTACK_VOLUME_DIR') or '').strip()
    runtime_root = (
        pathlib.Path(runtime_dir_raw).expanduser()
        if runtime_dir_raw
        else (repo_root / DEFAULT_VOLUME_DIR_NAME)
    )
    try:
        runtime_root = runtime_root.resolve()
    except OSError:
        pass

    report: Dict[str, Any] = {
        'status': 'blocked',
        'blocked_reason': '',
        'report_path': str(report_path),
        'endpoint': endpoint,
        'bucket': bucket,
        'runtime_root': str(runtime_root),
        'container_name': args.container_name,
        'image': args.image,
    }

    container_result = ensure_container_running(
        repo_root=repo_root,
        env=env,
        container_name=args.container_name,
        image=args.image,
        runtime_root=runtime_root,
    )
    report.update({
        'container_started': int(container_result.get('started') or 0),
        'container_reused': int(container_result.get('reused_container') or 0),
    })
    if container_result.get('status') != 'ok':
        report['blocked_reason'] = str(container_result.get('blocked_reason') or 'docker_start_failed')
        write_json(report_path, report)
        print(json_dumps(report))
        return 1

    readiness = wait_for_localstack_s3(endpoint, timeout_sec=args.ready_timeout_sec)
    report['health_url'] = readiness.get('health_url')
    if readiness.get('status') != 'ok':
        report['blocked_reason'] = str(readiness.get('blocked_reason') or 'localstack_not_ready')
        write_json(report_path, report)
        print(json_dumps(report))
        return 1

    bucket_result = ensure_bucket_exists(
        repo_root=repo_root,
        env=env,
        endpoint=endpoint,
        bucket=bucket,
    )
    report['bucket_preexisting'] = int(bucket_result.get('bucket_preexisting') or 0)
    if bucket_result.get('status') != 'ok':
        report['blocked_reason'] = str(bucket_result.get('blocked_reason') or 'bucket_not_ready')
        write_json(report_path, report)
        print(json_dumps(report))
        return 1

    report['status'] = 'ok'
    write_json(report_path, report)
    print(json_dumps(report))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
