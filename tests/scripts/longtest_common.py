#!/usr/bin/env python3
from __future__ import annotations

import ast
import csv
import datetime as dt
import json
import os
import pathlib
import re
import shlex
import shutil
import signal
import subprocess
import tempfile
import time
import urllib.parse
import urllib.request
from typing import Any, Dict, Iterable, List, Optional, Sequence


def utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def utc_iso(ts: Optional[float] = None) -> str:
    moment = utc_now() if ts is None else dt.datetime.fromtimestamp(ts, tz=dt.timezone.utc)
    return moment.replace(microsecond=0).isoformat().replace('+00:00', 'Z')


def default_run_id(prefix: str) -> str:
    return utc_now().strftime(f"{prefix}-%Y%m%dT%H%M%SZ")


def ensure_dir(path: pathlib.Path) -> pathlib.Path:
    path.mkdir(parents=True, exist_ok=True)
    return path


def resolve_path(repo_root: pathlib.Path, raw: str) -> pathlib.Path:
    path = pathlib.Path(raw).expanduser()
    if not path.is_absolute():
        path = repo_root / path
    return path.resolve()


def shell_join(parts: Sequence[str]) -> str:
    return " ".join(shlex.quote(part) for part in parts)


def parse_kv_tokens(text: str) -> Dict[str, str]:
    parsed: Dict[str, str] = {}
    for token in text.split():
        if '=' not in token:
            continue
        key, value = token.split('=', 1)
        parsed[key.strip()] = value.strip().rstrip(',')
    return parsed


def parse_result_line(text: str) -> Optional[Dict[str, str]]:
    for line in reversed(text.splitlines()):
        if line.startswith('RESULT '):
            return parse_kv_tokens(line[len('RESULT '):])
    return None


def parse_optional_int(value: Any) -> Optional[int]:
    if value in (None, '', 'NA', 'na', 'None'):
        return None
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return None


def parse_optional_float(value: Any) -> Optional[float]:
    if value in (None, '', 'NA', 'na', 'None'):
        return None
    try:
        return float(str(value))
    except (TypeError, ValueError):
        return None


def numeric_percentile(values: Sequence[float], q: float) -> Optional[float]:
    if not values:
        return None
    ordered = sorted(float(value) for value in values)
    if q <= 0.0:
        return ordered[0]
    if q >= 1.0:
        return ordered[-1]
    position = (len(ordered) - 1) * q
    low = int(position)
    high = min(low + 1, len(ordered) - 1)
    if low == high:
        return ordered[low]
    fraction = position - low
    return ordered[low] * (1.0 - fraction) + ordered[high] * fraction


def json_dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True)


def write_json(path: pathlib.Path, payload: Any) -> None:
    path.write_text(json_dumps(payload) + '\n', encoding='utf-8')


def append_jsonl(path: pathlib.Path, payload: Dict[str, Any]) -> None:
    with path.open('a', encoding='utf-8') as fp:
        fp.write(json_dumps(payload))
        fp.write('\n')


def write_env_file(path: pathlib.Path, mapping: Dict[str, Any]) -> None:
    lines: List[str] = []
    for key, value in mapping.items():
        if value is None:
            rendered = ''
        else:
            rendered = str(value)
        lines.append(f'{key}={rendered}')
    path.write_text('\n'.join(lines) + '\n', encoding='utf-8')


def read_env_file(path: pathlib.Path) -> Dict[str, str]:
    data: Dict[str, str] = {}
    try:
        lines = path.read_text(encoding='utf-8', errors='replace').splitlines()
    except OSError:
        return data
    for line in lines:
        if '=' not in line:
            continue
        key, value = line.split('=', 1)
        data[key.strip()] = value.strip()
    return data


def trim_unquoted_inline_comment(value: str) -> str:
    hash_index = value.find('#')
    if hash_index <= 0:
        return value.strip()
    prefix = value[:hash_index]
    if not prefix or not prefix[-1].isspace():
        return value.strip()
    return prefix.strip()


def eval_shell_arithmetic_literal(value: str) -> Optional[str]:
    text = value.strip()
    if not (text.startswith('$((') and text.endswith('))')):
        return None
    expr_text = text[3:-2].strip()
    if not expr_text:
        return None

    allowed_bin_ops = {
        ast.Add: lambda a, b: a + b,
        ast.Sub: lambda a, b: a - b,
        ast.Mult: lambda a, b: a * b,
        ast.Div: lambda a, b: a // b,
        ast.FloorDiv: lambda a, b: a // b,
        ast.Mod: lambda a, b: a % b,
        ast.LShift: lambda a, b: a << b,
        ast.RShift: lambda a, b: a >> b,
        ast.BitOr: lambda a, b: a | b,
        ast.BitAnd: lambda a, b: a & b,
        ast.BitXor: lambda a, b: a ^ b,
    }
    allowed_unary_ops = {
        ast.UAdd: lambda a: +a,
        ast.USub: lambda a: -a,
    }

    def eval_node(node: ast.AST) -> int:
        if isinstance(node, ast.Expression):
            return eval_node(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, int):
            return int(node.value)
        if isinstance(node, ast.UnaryOp):
            op_fn = allowed_unary_ops.get(type(node.op))
            if op_fn is None:
                raise ValueError('unsupported_unary_operator')
            return op_fn(eval_node(node.operand))
        if isinstance(node, ast.BinOp):
            op_fn = allowed_bin_ops.get(type(node.op))
            if op_fn is None:
                raise ValueError('unsupported_binary_operator')
            return op_fn(eval_node(node.left), eval_node(node.right))
        raise ValueError('unsupported_expression')

    try:
        parsed = ast.parse(expr_text, mode='eval')
        resolved = eval_node(parsed)
    except Exception:
        return None
    return str(int(resolved))


SHELL_DEFAULT_LITERAL_RE = re.compile(r'^\$\{([A-Za-z_][A-Za-z0-9_]*)(:-|-)([^}]*)\}$')


def resolve_shell_default_literal(value: str, env: Dict[str, str]) -> Optional[str]:
    match = SHELL_DEFAULT_LITERAL_RE.match(value.strip())
    if match is None:
        return None
    key, operator, default = match.groups()
    current = env.get(key)
    if operator == ':-':
        use_default = current is None or str(current) == ''
    else:
        use_default = current is None
    return str(default if use_default else current)


def build_repo_runtime_env(repo_root: pathlib.Path, *, base_env: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    env = os.environ.copy() if base_env is None else dict(base_env)
    try:
        env_lines = (repo_root / 'tachyon.env').read_text(encoding='utf-8', errors='replace').splitlines()
    except OSError:
        env_lines = []
    for raw_line in env_lines:
        line = raw_line.strip()
        if not line or line.startswith('#') or '=' not in line:
            continue
        if line.startswith('export '):
            line = line[len('export '):].strip()
        key, value = line.split('=', 1)
        key = key.strip()
        value = trim_unquoted_inline_comment(value)
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
            value = value[1:-1]
        shell_default_value = resolve_shell_default_literal(value, env)
        if shell_default_value is not None:
            value = shell_default_value
        else:
            arithmetic_value = eval_shell_arithmetic_literal(value)
            if arithmetic_value is not None:
                value = arithmetic_value
        if key and (key not in env or not str(env.get(key, '')).strip()):
            env[key] = value
    return env


def normalize_s3_endpoint_host_alias(endpoint: str) -> str:
    normalized = str(endpoint or '').strip().lower()
    if normalized.startswith('http://'):
        normalized = normalized[len('http://'):]
    elif normalized.startswith('https://'):
        normalized = normalized[len('https://'):]
    normalized = normalized.split('/', 1)[0].rstrip('/')
    return normalized


def deprecated_s3_endpoint_block_reason(endpoint: str) -> Optional[str]:
    if normalize_s3_endpoint_host_alias(endpoint) != DEPRECATED_REPO_LOCAL_S3_ENDPOINT_ALIAS:
        return None
    return (
        f"blocked legacy S3 endpoint alias '{endpoint}'; "
        f"use '{CANONICAL_REPO_LOCAL_S3_ENDPOINT}'"
    )


def load_csv_rows(path: pathlib.Path, delimiter: str = ',') -> List[Dict[str, str]]:
    try:
        with path.open(newline='', encoding='utf-8') as fp:
            return list(csv.DictReader(fp, delimiter=delimiter))
    except OSError:
        return []


def process_alive(pid: Optional[int]) -> bool:
    if pid is None or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    proc_stat = pathlib.Path('/proc') / str(pid) / 'stat'
    try:
        stat_text = proc_stat.read_text(encoding='utf-8', errors='replace').strip()
    except OSError:
        return True
    fields = stat_text.split()
    if len(fields) >= 3 and fields[2] == 'Z':
        return False
    return True


def sample_pid_rss_kib(pid: Optional[int]) -> Optional[int]:
    if not process_alive(pid):
        return None
    try:
        proc = subprocess.run(
            ['ps', '-o', 'rss=', '-p', str(pid)],
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    text = proc.stdout.strip().splitlines()
    if not text:
        return None
    try:
        return int(text[-1].strip())
    except ValueError:
        return None


def sample_pid_fd_count(pid: Optional[int]) -> Optional[int]:
    if not process_alive(pid):
        return None
    lsof = shutil.which('lsof')
    if lsof is None:
        return None
    try:
        proc = subprocess.run(
            [lsof, '-p', str(pid)],
            capture_output=True,
            text=True,
            check=False,
            timeout=20,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode not in (0, 1):
        return None
    lines = [line for line in proc.stdout.splitlines() if line.strip()]
    if not lines:
        return None
    return max(0, len(lines) - 1)


def run_capture(
    cmd: Sequence[str],
    *,
    cwd: pathlib.Path,
    env: Optional[Dict[str, str]] = None,
    timeout: Optional[int] = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        list(cmd),
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=timeout,
    )


def start_process(
    cmd: Sequence[str],
    *,
    cwd: pathlib.Path,
    env: Optional[Dict[str, str]] = None,
    stdout_path: pathlib.Path,
    stderr_path: Optional[pathlib.Path] = None,
) -> subprocess.Popen[str]:
    ensure_dir(stdout_path.parent)
    stdout_fp = stdout_path.open('a', encoding='utf-8')
    if stderr_path is None:
        stderr_fp = subprocess.STDOUT
        stderr_handle = None
    else:
        ensure_dir(stderr_path.parent)
        stderr_handle = stderr_path.open('a', encoding='utf-8')
        stderr_fp = stderr_handle
    proc = subprocess.Popen(
        list(cmd),
        cwd=str(cwd),
        env=env,
        stdout=stdout_fp,
        stderr=stderr_fp,
        text=True,
        preexec_fn=os.setsid,
    )
    proc._tachyon_stdout_fp = stdout_fp  # type: ignore[attr-defined]
    proc._tachyon_stderr_fp = stderr_handle  # type: ignore[attr-defined]
    return proc


def stop_process_group(proc: Optional[subprocess.Popen[str]], sig: int = signal.SIGKILL) -> None:
    if proc is None:
        return
    try:
        pgid = os.getpgid(proc.pid)
    except OSError:
        pgid = None
    if pgid is not None:
        try:
            os.killpg(pgid, sig)
        except OSError:
            pass
    else:
        try:
            proc.kill()
        except OSError:
            pass
    try:
        proc.wait(timeout=30)
    except Exception:
        pass
    for attr in ('_tachyon_stdout_fp', '_tachyon_stderr_fp'):
        handle = getattr(proc, attr, None)
        if handle is not None:
            try:
                handle.close()
            except Exception:
                pass


def maybe_float_text(value: Optional[float], digits: int = 6) -> str:
    if value is None:
        return ''
    return f'{float(value):.{digits}f}'


def maybe_int_text(value: Optional[int]) -> str:
    if value is None:
        return ''
    return str(int(value))


def monotonic_sleep(stop_time: float, step: float = 0.2) -> None:
    while True:
        now = time.monotonic()
        if now >= stop_time:
            return
        time.sleep(min(step, stop_time - now))


LONGTEST_GIB = 1024 * 1024 * 1024
DEFAULT_TACHYON_TEST_OBJECT_PREFIXES = (
    'tachyon/lt1_',
    'tachyon/h6b2_single_bench_',
    'tachyon/recovery_auto_',
    'tachyon/regression_',
    'tachyon/tachyon_thesis_',
    'tachyon/manual_',
    'tachyon/prefill_probe_',
    'tachyon/read_miss_retry',
)
DEFAULT_RUNTIME_ROOT_DIR_CANDIDATES = (
    '.localstack-volume',
    '.local-s3-volume',
    '.s3-runtime',
)
CANONICAL_REPO_LOCAL_S3_ENDPOINT = 'http://127.0.0.1:4566'
DEPRECATED_REPO_LOCAL_S3_ENDPOINT_ALIAS = 'host.orb.internal:9000'


def stat_path_free_bytes(path: Optional[pathlib.Path]) -> Optional[int]:
    if path is None:
        return None
    try:
        stats = os.statvfs(str(path))
    except OSError:
        return None
    return int(stats.f_bavail * stats.f_frsize)


def tachyon_test_object_prefixes(extra_prefixes: Optional[Sequence[str]] = None) -> List[str]:
    merged: List[str] = [str(prefix) for prefix in DEFAULT_TACHYON_TEST_OBJECT_PREFIXES]
    for raw_prefix in extra_prefixes or ():
        prefix = str(raw_prefix)
        if prefix and prefix not in merged:
            merged.append(prefix)
    return merged


def _aws_cli_env(base_env: Dict[str, str]) -> Dict[str, str]:
    env = dict(base_env)
    if env.get('S3_ACCESS_KEY') and not env.get('AWS_ACCESS_KEY_ID'):
        env['AWS_ACCESS_KEY_ID'] = env['S3_ACCESS_KEY']
    if env.get('S3_SECRET_KEY') and not env.get('AWS_SECRET_ACCESS_KEY'):
        env['AWS_SECRET_ACCESS_KEY'] = env['S3_SECRET_KEY']
    if env.get('S3_REGION') and not env.get('AWS_DEFAULT_REGION'):
        env['AWS_DEFAULT_REGION'] = env['S3_REGION']
    if not env.get('AWS_DEFAULT_REGION'):
        env['AWS_DEFAULT_REGION'] = 'us-east-1'
    return env


def _run_aws_json(
    cmd: Sequence[str],
    *,
    cwd: pathlib.Path,
    env: Dict[str, str],
    timeout: int = 180,
) -> Dict[str, Any]:
    proc = run_capture(cmd, cwd=cwd, env=_aws_cli_env(env), timeout=timeout)
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or '').strip()
        raise RuntimeError(f'aws command failed rc={proc.returncode}: {detail}')
    payload = (proc.stdout or '').strip()
    if not payload:
        return {}
    return json.loads(payload)


def list_s3_objects(
    *,
    repo_root: pathlib.Path,
    env: Dict[str, str],
    endpoint: str,
    bucket: str,
    prefix: str,
) -> List[Dict[str, Any]]:
    objects: List[Dict[str, Any]] = []
    continuation: Optional[str] = None
    while True:
        cmd = [
            'aws', '--endpoint-url', endpoint, 's3api', 'list-objects-v2',
            '--bucket', bucket, '--prefix', prefix, '--output', 'json',
        ]
        if continuation:
            cmd.extend(['--continuation-token', continuation])
        payload = _run_aws_json(cmd, cwd=repo_root, env=env)
        objects.extend(payload.get('Contents', []) or [])
        if not payload.get('IsTruncated'):
            break
        continuation = payload.get('NextContinuationToken')
        if not continuation:
            break
    return objects


def list_s3_multipart_uploads(
    *,
    repo_root: pathlib.Path,
    env: Dict[str, str],
    endpoint: str,
    bucket: str,
    prefix: str,
) -> List[Dict[str, Any]]:
    uploads: List[Dict[str, Any]] = []
    key_marker: Optional[str] = None
    upload_id_marker: Optional[str] = None
    while True:
        cmd = [
            'aws', '--endpoint-url', endpoint, 's3api', 'list-multipart-uploads',
            '--bucket', bucket, '--prefix', prefix, '--output', 'json',
        ]
        if key_marker:
            cmd.extend(['--key-marker', key_marker])
        if upload_id_marker:
            cmd.extend(['--upload-id-marker', upload_id_marker])
        payload = _run_aws_json(cmd, cwd=repo_root, env=env)
        uploads.extend(payload.get('Uploads', []) or [])
        if not payload.get('IsTruncated'):
            break
        key_marker = payload.get('NextKeyMarker')
        upload_id_marker = payload.get('NextUploadIdMarker')
        if not key_marker:
            break
    return uploads


def collect_s3_prefix_inventory(
    *,
    repo_root: pathlib.Path,
    env: Dict[str, str],
    endpoint: str,
    bucket: str,
    prefixes: Sequence[str],
) -> tuple[Dict[str, Dict[str, Any]], Dict[str, Dict[str, Any]], List[Dict[str, Any]]]:
    object_by_key: Dict[str, Dict[str, Any]] = {}
    uploads_by_key: Dict[str, Dict[str, Any]] = {}
    prefix_summaries: List[Dict[str, Any]] = []
    for prefix in prefixes:
        objects = list_s3_objects(repo_root=repo_root, env=env, endpoint=endpoint, bucket=bucket, prefix=prefix)
        uploads = list_s3_multipart_uploads(repo_root=repo_root, env=env, endpoint=endpoint, bucket=bucket, prefix=prefix)
        prefix_summaries.append({
            'prefix': prefix,
            'object_count': len(objects),
            'object_bytes': sum(int(obj.get('Size', 0) or 0) for obj in objects),
            'multipart_upload_count': len(uploads),
        })
        for obj in objects:
            key = str(obj.get('Key', '') or '')
            if key:
                object_by_key[key] = obj
        for upload in uploads:
            key = str(upload.get('Key', '') or '')
            upload_id = str(upload.get('UploadId', '') or '')
            if key and upload_id:
                uploads_by_key[f'{key}\x00{upload_id}'] = {'Key': key, 'UploadId': upload_id}
    return object_by_key, uploads_by_key, prefix_summaries


def delete_s3_objects(
    *,
    repo_root: pathlib.Path,
    env: Dict[str, str],
    endpoint: str,
    bucket: str,
    keys: Sequence[str],
) -> int:
    deleted = 0
    unique_keys = [key for key in dict.fromkeys(keys) if key]
    for offset in range(0, len(unique_keys), 1000):
        chunk = unique_keys[offset:offset + 1000]
        if not chunk:
            continue
        payload = {'Objects': [{'Key': key} for key in chunk], 'Quiet': True}
        fd, tmp_path_raw = tempfile.mkstemp(prefix='tachyon-s3-guard-', suffix='.json')
        tmp_path = pathlib.Path(tmp_path_raw)
        os.close(fd)
        try:
            tmp_path.write_text(json.dumps(payload), encoding='utf-8')
            response = _run_aws_json(
                [
                    'aws', '--endpoint-url', endpoint, 's3api', 'delete-objects',
                    '--bucket', bucket, '--delete', f'file://{tmp_path}', '--output', 'json',
                ],
                cwd=repo_root,
                env=env,
            )
            deleted += len(response.get('Deleted', []) or chunk)
        finally:
            try:
                tmp_path.unlink()
            except OSError:
                pass
    return deleted


def abort_s3_multipart_uploads(
    *,
    repo_root: pathlib.Path,
    env: Dict[str, str],
    endpoint: str,
    bucket: str,
    uploads: Sequence[Dict[str, Any]],
) -> int:
    aborted = 0
    seen: set[str] = set()
    for upload in uploads:
        key = str(upload.get('Key', '') or '')
        upload_id = str(upload.get('UploadId', '') or '')
        if not key or not upload_id:
            continue
        dedupe_key = f'{key}\x00{upload_id}'
        if dedupe_key in seen:
            continue
        seen.add(dedupe_key)
        proc = run_capture(
            [
                'aws', '--endpoint-url', endpoint, 's3api', 'abort-multipart-upload',
                '--bucket', bucket, '--key', key, '--upload-id', upload_id,
            ],
            cwd=repo_root,
            env=_aws_cli_env(env),
            timeout=180,
        )
        if proc.returncode == 0:
            aborted += 1
    return aborted


def parse_runtime_root_dirs(raw: str) -> List[pathlib.Path]:
    if not raw:
        return []
    normalized = raw.replace(',', os.pathsep).replace('\n', os.pathsep)
    runtime_roots: List[pathlib.Path] = []
    for chunk in normalized.split(os.pathsep):
        token = chunk.strip()
        if token:
            runtime_roots.append(pathlib.Path(token).expanduser())
    return runtime_roots


def detect_backend_runtime_root(
    repo_root: pathlib.Path,
    env: Dict[str, str],
) -> Optional[pathlib.Path]:
    candidates: List[pathlib.Path] = []
    for key in (
        'LT2_RUNTIME_ROOTS',
        'LONGTEST_RUNTIME_ROOTS',
        'TACHYON_RUNTIME_ROOTS',
        'LOCALSTACK_VOLUME_DIR',
    ):
        candidates.extend(parse_runtime_root_dirs(str(env.get(key, '') or '').strip()))
    search_roots = [repo_root, *repo_root.parents]
    for root in search_roots:
        for dirname in DEFAULT_RUNTIME_ROOT_DIR_CANDIDATES:
            candidates.append(root / dirname)
    seen: set[str] = set()
    for candidate in candidates:
        try:
            resolved = candidate.resolve()
        except OSError:
            resolved = candidate
        key = str(resolved)
        if key in seen:
            continue
        seen.add(key)
        try:
            if resolved.exists():
                return resolved
        except OSError:
            continue
    return None


def run_longtest_backend_s3_cleanup(
    *,
    repo_root: pathlib.Path,
    output_dir: pathlib.Path,
    env: Optional[Dict[str, str]],
    current_run_tokens: Sequence[str],
    object_prefixes: Sequence[str],
    required_free_bytes: Optional[int] = None,
    default_min_free_gib: int = 24,
    report_name: str = 'backend_s3_cleanup.json',
    backend_kind: str = 'generic_s3',
) -> Dict[str, Any]:
    normalized_backend_kind = str(backend_kind or '').strip().lower() or 'generic_s3'
    ensure_dir(output_dir)
    base_env = dict(os.environ if env is None else env)
    report_path = output_dir / report_name
    keep_tokens = [token for token in current_run_tokens if token]
    prefixes = [prefix for prefix in object_prefixes if prefix]
    if required_free_bytes is not None:
        floor_bytes = max(0, int(required_free_bytes))
    else:
        floor_bytes = int(default_min_free_gib * LONGTEST_GIB)

    runtime_root = detect_backend_runtime_root(repo_root, base_env)
    free_before = stat_path_free_bytes(runtime_root)
    report: Dict[str, Any] = {
        'backend_kind': normalized_backend_kind,
        'guard_status': 'ok',
        'blocked_reason': '',
        'report_path': str(report_path),
        'checked_utc': utc_iso(),
        's3_endpoint': str(base_env.get('S3_ENDPOINT', '') or ''),
        's3_bucket': str(base_env.get('S3_BUCKET', '') or ''),
        'object_prefixes': prefixes,
        'current_run_tokens': keep_tokens,
        'volume_dir': '' if runtime_root is None else str(runtime_root),
        'runtime_root': '' if runtime_root is None else str(runtime_root),
        'volume_free_bytes_before': free_before,
        'volume_free_bytes_after': free_before,
        'required_free_bytes': floor_bytes,
        'object_count_before': 0,
        'object_bytes_before': 0,
        'object_count_after': 0,
        'object_bytes_after': 0,
        'candidate_delete_count': 0,
        'candidate_delete_bytes': 0,
        'deleted_object_count': 0,
        'multipart_upload_count_before': 0,
        'multipart_upload_count_after': 0,
        'candidate_abort_count': 0,
        'aborted_multipart_upload_count': 0,
        'cleanup_verified': 0,
        'remaining_object_count_after_cleanup': 0,
        'remaining_multipart_upload_count_after_cleanup': 0,
        'prefix_summaries': [],
        'prefix_summaries_after_cleanup': [],
    }
    if shutil.which('aws') is None:
        report['guard_status'] = 'error'
        report['blocked_reason'] = 'aws_cli_missing'
        write_json(report_path, report)
        return report
    endpoint = str(base_env.get('S3_ENDPOINT', '') or '').strip()
    bucket = str(base_env.get('S3_BUCKET', '') or '').strip()
    if not endpoint or not bucket:
        report['guard_status'] = 'error'
        report['blocked_reason'] = 's3_endpoint_or_bucket_missing'
        write_json(report_path, report)
        return report
    deprecated_reason = deprecated_s3_endpoint_block_reason(endpoint)
    if deprecated_reason is not None:
        report['guard_status'] = 'error'
        report['blocked_reason'] = 'deprecated_s3_endpoint_alias'
        report['error_detail'] = deprecated_reason
        write_json(report_path, report)
        return report
    try:
        object_by_key, uploads_by_key, prefix_summaries = collect_s3_prefix_inventory(
            repo_root=repo_root,
            env=base_env,
            endpoint=endpoint,
            bucket=bucket,
            prefixes=prefixes,
        )
        report['prefix_summaries'] = prefix_summaries
        report['object_count_before'] = len(object_by_key)
        report['object_bytes_before'] = sum(int(obj.get('Size', 0) or 0) for obj in object_by_key.values())
        report['multipart_upload_count_before'] = len(uploads_by_key)
        delete_keys: List[str] = []
        abort_uploads: List[Dict[str, Any]] = []
        for key, obj in sorted(object_by_key.items()):
            if keep_tokens and any(token in key for token in keep_tokens):
                continue
            delete_keys.append(key)
            report['candidate_delete_bytes'] += int(obj.get('Size', 0) or 0)
        for upload in uploads_by_key.values():
            key = str(upload.get('Key', '') or '')
            if keep_tokens and any(token in key for token in keep_tokens):
                continue
            abort_uploads.append(upload)
        report['candidate_delete_count'] = len(delete_keys)
        report['candidate_abort_count'] = len(abort_uploads)
        if delete_keys:
            report['deleted_object_count'] = delete_s3_objects(
                repo_root=repo_root,
                env=base_env,
                endpoint=endpoint,
                bucket=bucket,
                keys=delete_keys,
            )
        if abort_uploads:
            report['aborted_multipart_upload_count'] = abort_s3_multipart_uploads(
                repo_root=repo_root,
                env=base_env,
                endpoint=endpoint,
                bucket=bucket,
                uploads=abort_uploads,
            )
        object_after, uploads_after, prefix_summaries_after = collect_s3_prefix_inventory(
            repo_root=repo_root,
            env=base_env,
            endpoint=endpoint,
            bucket=bucket,
            prefixes=prefixes,
        )
        report['prefix_summaries_after_cleanup'] = prefix_summaries_after
        report['object_count_after'] = len(object_after)
        report['object_bytes_after'] = sum(int(obj.get('Size', 0) or 0) for obj in object_after.values())
        report['multipart_upload_count_after'] = len(uploads_after)
        remaining_objects = 0
        remaining_uploads = 0
        for key in object_after:
            if keep_tokens and any(token in key for token in keep_tokens):
                continue
            remaining_objects += 1
        for upload in uploads_after.values():
            key = str(upload.get('Key', '') or '')
            if keep_tokens and any(token in key for token in keep_tokens):
                continue
            remaining_uploads += 1
        report['remaining_object_count_after_cleanup'] = remaining_objects
        report['remaining_multipart_upload_count_after_cleanup'] = remaining_uploads
        report['cleanup_verified'] = 1 if (remaining_objects == 0 and remaining_uploads == 0) else 0
    except Exception as exc:  # noqa: BLE001
        report['guard_status'] = 'error'
        report['blocked_reason'] = 'aws_guard_failed'
        report['error_detail'] = repr(exc)
        write_json(report_path, report)
        return report
    free_after = stat_path_free_bytes(runtime_root)
    report['volume_free_bytes_after'] = free_after
    if int(report.get('cleanup_verified') or 0) == 0:
        report['guard_status'] = 'blocked'
        report['blocked_reason'] = 'objects_or_uploads_remaining_after_cleanup'
        write_json(report_path, report)
        return report
    if free_after is not None and free_after < floor_bytes:
        report['guard_status'] = 'blocked'
        report['blocked_reason'] = 'insufficient_runtime_root_free_bytes_after_cleanup'
    write_json(report_path, report)
    return report
