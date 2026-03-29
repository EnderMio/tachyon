#!/usr/bin/env python3
from __future__ import annotations

import csv
import datetime as dt
import json
import os
import pathlib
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
DEFAULT_SEAWEED_VACUUM_THRESHOLDS = (0.95, 0.90, 0.80, 0.70, 0.50, 0.40, 0.30, 0.20, 0.10, 0.00)
DEFAULT_SEAWEED_VACUUM_POLL_ITERATIONS = 6
DEFAULT_SEAWEED_VACUUM_POLL_INTERVAL_SEC = 10
DEFAULT_SEAWEED_EMPTY_VOLUME_DELETE_TIMEOUT_SEC = 20
DEFAULT_RESETTABLE_TEST_COLLECTION_BUCKETS = {'tachyon-data'}
DEFAULT_SEAWEED_MASTER_URL_CANDIDATES = (
    'http://host.docker.internal:9333',
    'http://127.0.0.1:9333',
)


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


def detect_seaweed_volume_dir(repo_root: pathlib.Path, env: Optional[Dict[str, str]] = None) -> Optional[pathlib.Path]:
    base_env = os.environ if env is None else env
    candidates: List[pathlib.Path] = []
    for key in ('LONGTEST_SEAWEED_VOLUME_DIR', 'TACHYON_SEAWEED_VOLUME_DIR'):
        raw = str(base_env.get(key, '') or '').strip()
        if raw:
            candidates.append(pathlib.Path(raw).expanduser())
    search_roots = [repo_root, *repo_root.parents]
    for root in search_roots:
        candidates.extend([
            root / '.seaweed-extra-volume',
            root / '.seaweed-volume',
        ])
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


def parse_seaweed_vacuum_thresholds(env: Dict[str, str]) -> List[float]:
    raw = str(env.get('LONGTEST_SEAWEED_VACUUM_THRESHOLDS', '') or env.get('TACHYON_SEAWEED_VACUUM_THRESHOLDS', '') or '').strip()
    if not raw:
        return list(DEFAULT_SEAWEED_VACUUM_THRESHOLDS)
    thresholds: List[float] = []
    for chunk in raw.replace(',', ' ').split():
        try:
            value = float(chunk)
        except ValueError:
            continue
        if 0.0 <= value <= 1.0:
            thresholds.append(value)
    return thresholds or list(DEFAULT_SEAWEED_VACUUM_THRESHOLDS)


def _http_get_json(url: str, *, timeout: int = 10) -> Dict[str, Any]:
    with urllib.request.urlopen(url, timeout=timeout) as response:
        payload = response.read().decode('utf-8', errors='replace').strip()
    return json.loads(payload) if payload else {}


def detect_seaweed_master_url(env: Dict[str, str]) -> Optional[str]:
    candidates: List[str] = []
    for key in ('LONGTEST_SEAWEED_MASTER_URL', 'TACHYON_SEAWEED_MASTER_URL'):
        raw = str(env.get(key, '') or '').strip()
        if raw:
            candidates.append(raw.rstrip('/'))
    s3_endpoint = str(env.get('S3_ENDPOINT', '') or '').strip()
    if s3_endpoint:
        parsed = urllib.parse.urlparse(s3_endpoint)
        if parsed.scheme and parsed.hostname:
            candidates.append(f'{parsed.scheme}://{parsed.hostname}:9333')
    candidates.extend(DEFAULT_SEAWEED_MASTER_URL_CANDIDATES)

    seen: set[str] = set()
    for candidate in candidates:
        if candidate in seen:
            continue
        seen.add(candidate)
        try:
            payload = _http_get_json(f'{candidate}/cluster/status', timeout=5)
        except Exception:
            continue
        if payload:
            return candidate
    return None


def enable_default_test_collection_reset(env: Dict[str, str]) -> None:
    bucket = str(env.get('S3_BUCKET', '') or '').strip()
    if bucket not in DEFAULT_RESETTABLE_TEST_COLLECTION_BUCKETS:
        return
    env.setdefault('LONGTEST_SEAWEED_RESET_COLLECTION_VOLUMES', '1')
    env.setdefault('LONGTEST_SEAWEED_RESET_COLLECTION', bucket)


def is_allowlisted_test_collection_bucket(env: Dict[str, str]) -> bool:
    bucket = str(
        env.get('LONGTEST_SEAWEED_RESET_COLLECTION', '')
        or env.get('TACHYON_SEAWEED_RESET_COLLECTION', '')
        or env.get('S3_BUCKET', '')
        or ''
    ).strip()
    return bucket in DEFAULT_RESETTABLE_TEST_COLLECTION_BUCKETS


def _env_flag_enabled(env: Dict[str, str], keys: Sequence[str], *, default: bool = False) -> bool:
    for key in keys:
        raw = str(env.get(key, '') or '').strip().lower()
        if not raw:
            continue
        return raw in {'1', 'true', 'yes', 'on'}
    return default


def _protobuf_encode_varint(value: int) -> bytes:
    number = int(value)
    if number < 0:
        raise ValueError('protobuf varint only supports non-negative integers here')
    encoded = bytearray()
    while True:
        chunk = number & 0x7F
        number >>= 7
        if number:
            encoded.append(chunk | 0x80)
        else:
            encoded.append(chunk)
            return bytes(encoded)


def build_seaweed_volume_delete_frame(volume_id: int, *, only_empty: bool = True) -> bytes:
    payload = bytearray()
    payload.append(0x08)
    payload.extend(_protobuf_encode_varint(volume_id))
    if only_empty:
        payload.extend(b'\x10\x01')
    return bytes([0]) + len(payload).to_bytes(4, 'big') + bytes(payload)


def _iter_seaweed_volume_entries(volume_status_payload: Dict[str, Any]) -> Iterable[tuple[str, Dict[str, Any]]]:
    volumes = volume_status_payload.get('Volumes', {})
    data_centers = volumes.get('DataCenters', {}) if isinstance(volumes, dict) else {}
    for data_center in data_centers.values():
        if not isinstance(data_center, dict):
            continue
        for rack in data_center.values():
            if not isinstance(rack, dict):
                continue
            for server_url, entries in rack.items():
                if not isinstance(entries, list):
                    continue
                for entry in entries:
                    if isinstance(entry, dict):
                        yield str(server_url), entry


def _parse_seaweed_server_endpoint(server_url: str) -> tuple[str, Optional[int], str]:
    raw = str(server_url or '').strip()
    if not raw:
        return '', None, ''
    parsed = urllib.parse.urlsplit(raw if '://' in raw else f'//{raw}')
    host = parsed.hostname or ''
    try:
        port = parsed.port
    except ValueError:
        port = None
    authority = parsed.netloc or parsed.path or raw
    return host, port, authority


def _lookup_seaweed_volume_grpc_location(master_url: str,
                                         volume_id: int,
                                         *,
                                         preferred_server_url: str = '',
                                         request_timeout: int = 10) -> tuple[str, int]:
    lookup_payload = _http_get_json(f'{master_url}/dir/lookup?volumeId={volume_id}', timeout=request_timeout)
    locations = lookup_payload.get('locations') if isinstance(lookup_payload, dict) else None
    if not isinstance(locations, list) or not locations:
        raise RuntimeError(f'lookup returned no locations for volume_id={volume_id}')
    preferred_host, preferred_port, preferred_authority = _parse_seaweed_server_endpoint(preferred_server_url)
    location: Dict[str, Any] = {}
    fallback_location: Dict[str, Any] = {}
    selected_server_url = ''
    fallback_server_url = ''
    for candidate in locations:
        if not isinstance(candidate, dict):
            continue
        grpc_port = parse_optional_int(candidate.get('grpcPort'))
        candidate_urls = [
            str(candidate.get('url', '') or '').strip(),
            str(candidate.get('publicUrl', '') or '').strip(),
        ]
        resolved_server_url = next((value for value in candidate_urls if value), '')
        if not resolved_server_url or grpc_port is None or grpc_port <= 0:
            continue
        if not fallback_location:
            fallback_location = candidate
            fallback_server_url = resolved_server_url
        for candidate_url in candidate_urls:
            if not candidate_url:
                continue
            candidate_host, candidate_port, candidate_authority = _parse_seaweed_server_endpoint(candidate_url)
            if preferred_authority and candidate_authority == preferred_authority:
                location = candidate
                selected_server_url = candidate_url
                break
            if preferred_host and candidate_host == preferred_host and preferred_port == candidate_port:
                location = candidate
                selected_server_url = candidate_url
                break
        if location:
            break
    if not location:
        location = fallback_location
        selected_server_url = fallback_server_url
    grpc_port = parse_optional_int(location.get('grpcPort'))
    server_url = selected_server_url or str(location.get('url', '') or location.get('publicUrl', '') or '').strip()
    if not server_url:
        raise RuntimeError(f'lookup returned empty server url for volume_id={volume_id}')
    if grpc_port is None or grpc_port <= 0:
        raise RuntimeError(f'lookup returned invalid grpc port for volume_id={volume_id}')
    return server_url, grpc_port


def collect_empty_seaweed_volumes(master_url: str,
                                  collection: str,
                                  *,
                                  request_timeout: int = 10) -> List[Dict[str, Any]]:
    candidates = collect_seaweed_collection_volumes(
        master_url,
        collection,
        include_nonempty=False,
        request_timeout=request_timeout,
    )
    return candidates


def collect_seaweed_collection_volumes(master_url: str,
                                       collection: str,
                                       *,
                                       include_nonempty: bool = True,
                                       request_timeout: int = 10) -> List[Dict[str, Any]]:
    normalized_collection = str(collection or '').strip()
    if not master_url or not normalized_collection:
        return []

    volume_status_payload = _http_get_json(f'{master_url}/vol/status?pretty=y', timeout=request_timeout)
    candidates: List[Dict[str, Any]] = []
    for server_url, entry in _iter_seaweed_volume_entries(volume_status_payload):
        if str(entry.get('Collection', '') or '').strip() != normalized_collection:
            continue
        if not include_nonempty and int(entry.get('FileCount', 0) or 0) != 0:
            continue
        volume_id = parse_optional_int(entry.get('Id'))
        if volume_id is None:
            continue
        lookup_server_url, grpc_port = _lookup_seaweed_volume_grpc_location(
            master_url,
            volume_id,
            preferred_server_url=server_url,
            request_timeout=request_timeout,
        )
        candidates.append(
            {
                'volume_id': volume_id,
                'collection': normalized_collection,
                'server_url': lookup_server_url or server_url,
                'grpc_port': grpc_port,
                'file_count': int(entry.get('FileCount', 0) or 0),
                'delete_count': int(entry.get('DeleteCount', 0) or 0),
                'deleted_byte_count': int(entry.get('DeletedByteCount', 0) or 0),
                'size': int(entry.get('Size', 0) or 0),
            }
        )
    candidates.sort(key=lambda candidate: int(candidate.get('volume_id', 0) or 0))
    return candidates


def _parse_grpc_headers(header_text: str) -> Dict[str, str]:
    parsed: Dict[str, str] = {}
    for raw_line in header_text.splitlines():
        line = raw_line.strip()
        if not line or ':' not in line or line.startswith('HTTP/'):
            continue
        key, value = line.split(':', 1)
        parsed[key.strip().lower()] = value.strip()
    return parsed


def detect_seaweed_volume_delete_curl_args() -> Optional[List[str]]:
    curl_path = shutil.which('curl')
    if curl_path is None:
        return None

    try:
        proc = subprocess.run(
            [curl_path, '--help', 'all'],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ['--http2-prior-knowledge']

    help_text = f'{proc.stdout}\n{proc.stderr}'
    if '--http2-prior-knowledge' in help_text:
        return ['--http2-prior-knowledge']
    if '--http2' in help_text:
        return ['--http2']
    return []


def delete_seaweed_volume_over_grpc_http(repo_root: pathlib.Path,
                                         grpc_host: str,
                                         grpc_port: int,
                                         volume_id: int,
                                         *,
                                         only_empty: bool = True,
                                         timeout_sec: int = DEFAULT_SEAWEED_EMPTY_VOLUME_DELETE_TIMEOUT_SEC) -> Dict[str, Any]:
    result: Dict[str, Any] = {
        'volume_id': int(volume_id),
        'grpc_host': str(grpc_host),
        'grpc_port': int(grpc_port),
        'only_empty': 1 if only_empty else 0,
        'ok': 0,
        'grpc_status': '',
        'grpc_message': '',
        'error': '',
    }
    curl_args = detect_seaweed_volume_delete_curl_args()
    if curl_args is None:
        result['error'] = 'curl_missing'
        return result
    if not curl_args:
        result['error'] = 'curl_http2_unsupported'
        return result

    frame = build_seaweed_volume_delete_frame(volume_id, only_empty=only_empty)
    fd_payload, payload_path_raw = tempfile.mkstemp(prefix='tachyon-seaweed-volume-delete-', suffix='.bin')
    fd_headers, headers_path_raw = tempfile.mkstemp(prefix='tachyon-seaweed-volume-delete-', suffix='.headers')
    fd_body, body_path_raw = tempfile.mkstemp(prefix='tachyon-seaweed-volume-delete-', suffix='.body')
    payload_path = pathlib.Path(payload_path_raw)
    headers_path = pathlib.Path(headers_path_raw)
    body_path = pathlib.Path(body_path_raw)
    os.close(fd_payload)
    os.close(fd_headers)
    os.close(fd_body)
    try:
        payload_path.write_bytes(frame)
        endpoint = f'http://{grpc_host}:{int(grpc_port)}/volume_server_pb.VolumeServer/VolumeDelete'
        proc = subprocess.run(
            [
                'curl',
                *curl_args,
                '-sS',
                '-D', str(headers_path),
                '-H', 'content-type: application/grpc',
                '-H', 'te: trailers',
                '--data-binary', f'@{payload_path}',
                endpoint,
                '-o', str(body_path),
            ],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            timeout=timeout_sec,
            check=False,
        )
        header_text = headers_path.read_text(encoding='utf-8', errors='replace')
        parsed_headers = _parse_grpc_headers(header_text)
        result['grpc_status'] = str(parsed_headers.get('grpc-status', '') or '')
        result['grpc_message'] = str(parsed_headers.get('grpc-message', '') or '')
        if proc.returncode != 0:
            result['error'] = (proc.stderr or proc.stdout or '').strip() or f'curl_rc_{proc.returncode}'
            return result
        if result['grpc_status'] != '0':
            result['error'] = result['grpc_message'] or f'grpc_status_{result["grpc_status"] or "unknown"}'
            return result
        result['ok'] = 1
        return result
    except subprocess.TimeoutExpired:
        result['error'] = f'timeout_after_{timeout_sec}s'
        return result
    except OSError as exc:
        result['error'] = repr(exc)
        return result
    finally:
        for path in (payload_path, headers_path, body_path):
            try:
                path.unlink()
            except OSError:
                pass


def delete_empty_seaweed_volume_over_grpc_http(repo_root: pathlib.Path,
                                               grpc_host: str,
                                               grpc_port: int,
                                               volume_id: int,
                                               *,
                                               timeout_sec: int = DEFAULT_SEAWEED_EMPTY_VOLUME_DELETE_TIMEOUT_SEC) -> Dict[str, Any]:
    return delete_seaweed_volume_over_grpc_http(
        repo_root,
        grpc_host,
        grpc_port,
        volume_id,
        only_empty=True,
        timeout_sec=timeout_sec,
    )


def maybe_prune_empty_seaweed_volumes(
    *,
    repo_root: pathlib.Path,
    env: Dict[str, str],
    floor_bytes: int,
    volume_dir: Optional[pathlib.Path],
    free_before_prune: Optional[int],
) -> Dict[str, Any]:
    result: Dict[str, Any] = {
        'empty_volume_prune_status': 'not_run',
        'empty_volume_master_url': '',
        'empty_volume_collection': '',
        'empty_volume_candidate_count': 0,
        'empty_volume_candidate_ids': [],
        'empty_volume_remaining_candidate_count': 0,
        'empty_volume_remaining_candidate_ids': [],
        'empty_volume_delete_attempted_count': 0,
        'empty_volume_deleted_count': 0,
        'empty_volume_delete_error_count': 0,
        'empty_volume_delete_errors': [],
        'empty_volume_free_bytes_before': free_before_prune,
        'empty_volume_free_bytes_after': free_before_prune,
        'empty_volume_error_detail': '',
    }
    if volume_dir is None or floor_bytes <= 0 or free_before_prune is None or free_before_prune >= floor_bytes:
        return result
    if not _env_flag_enabled(
        env,
        ('LONGTEST_SEAWEED_PRUNE_EMPTY_VOLUMES', 'TACHYON_SEAWEED_PRUNE_EMPTY_VOLUMES'),
        default=True,
    ):
        result['empty_volume_prune_status'] = 'disabled'
        return result

    collection = str(
        env.get('LONGTEST_SEAWEED_EMPTY_VOLUME_COLLECTION', '')
        or env.get('TACHYON_SEAWEED_EMPTY_VOLUME_COLLECTION', '')
        or env.get('S3_BUCKET', '')
        or ''
    ).strip()
    master_url = detect_seaweed_master_url(env)
    result['empty_volume_master_url'] = master_url or ''
    result['empty_volume_collection'] = collection
    if not master_url:
        result['empty_volume_prune_status'] = 'error'
        result['empty_volume_error_detail'] = 'master_unreachable'
        return result
    if not collection:
        result['empty_volume_prune_status'] = 'error'
        result['empty_volume_error_detail'] = 'collection_missing'
        return result

    request_timeout = parse_optional_int(env.get('LONGTEST_SEAWEED_EMPTY_VOLUME_DELETE_TIMEOUT_SEC'))
    if request_timeout is None or request_timeout <= 0:
        request_timeout = DEFAULT_SEAWEED_EMPTY_VOLUME_DELETE_TIMEOUT_SEC
    try:
        candidates = collect_empty_seaweed_volumes(master_url, collection, request_timeout=request_timeout)
    except Exception as exc:  # noqa: BLE001
        result['empty_volume_prune_status'] = 'error'
        result['empty_volume_error_detail'] = repr(exc)
        return result

    result['empty_volume_candidate_count'] = len(candidates)
    result['empty_volume_candidate_ids'] = [candidate['volume_id'] for candidate in candidates]
    if not candidates:
        result['empty_volume_prune_status'] = 'ok'
        return result

    for candidate in candidates:
        delete_result = delete_empty_seaweed_volume_over_grpc_http(
            repo_root,
            _parse_seaweed_server_endpoint(str(candidate.get('server_url', '') or ''))[0],
            int(candidate.get('grpc_port', 0) or 0),
            int(candidate.get('volume_id', 0) or 0),
            timeout_sec=request_timeout,
        )
        result['empty_volume_delete_attempted_count'] = int(result['empty_volume_delete_attempted_count']) + 1
        if int(delete_result.get('ok', 0) or 0) != 0:
            result['empty_volume_deleted_count'] = int(result['empty_volume_deleted_count']) + 1
        else:
            result['empty_volume_delete_error_count'] = int(result['empty_volume_delete_error_count']) + 1
            result['empty_volume_delete_errors'].append(delete_result)

    try:
        remaining_candidates = collect_empty_seaweed_volumes(master_url, collection, request_timeout=request_timeout)
    except Exception as exc:  # noqa: BLE001
        result['empty_volume_prune_status'] = 'error'
        result['empty_volume_error_detail'] = repr(exc)
        result['empty_volume_free_bytes_after'] = stat_path_free_bytes(volume_dir)
        return result

    result['empty_volume_remaining_candidate_count'] = len(remaining_candidates)
    result['empty_volume_remaining_candidate_ids'] = [candidate['volume_id'] for candidate in remaining_candidates]
    result['empty_volume_free_bytes_after'] = stat_path_free_bytes(volume_dir)
    result['empty_volume_prune_status'] = 'ok' if (
        int(result['empty_volume_delete_error_count']) == 0 and
        int(result['empty_volume_remaining_candidate_count']) == 0
    ) else 'error'
    return result


def maybe_reset_seaweed_collection_volumes(
    *,
    repo_root: pathlib.Path,
    env: Dict[str, str],
    floor_bytes: int,
    volume_dir: Optional[pathlib.Path],
    free_before_reset: Optional[int],
    object_count_after: int,
    multipart_upload_count_after: int,
) -> Dict[str, Any]:
    result: Dict[str, Any] = {
        'collection_volume_reset_status': 'not_run',
        'collection_volume_reset_collection': '',
        'collection_volume_candidate_count': 0,
        'collection_volume_candidate_ids': [],
        'collection_volume_remaining_candidate_count': 0,
        'collection_volume_remaining_candidate_ids': [],
        'collection_volume_delete_attempted_count': 0,
        'collection_volume_deleted_count': 0,
        'collection_volume_delete_error_count': 0,
        'collection_volume_delete_errors': [],
        'collection_volume_free_bytes_before': free_before_reset,
        'collection_volume_free_bytes_after': free_before_reset,
        'collection_volume_error_detail': '',
    }
    strict_zero_occupancy = is_allowlisted_test_collection_bucket(env)
    reset_already_above_floor = (
        free_before_reset is not None
        and free_before_reset >= floor_bytes
    )
    if (
        volume_dir is None
        or (floor_bytes <= 0 and not strict_zero_occupancy)
        or (free_before_reset is None and not strict_zero_occupancy)
        or (reset_already_above_floor and not strict_zero_occupancy)
    ):
        return result
    if not _env_flag_enabled(
        env,
        ('LONGTEST_SEAWEED_RESET_COLLECTION_VOLUMES', 'TACHYON_SEAWEED_RESET_COLLECTION_VOLUMES'),
        default=strict_zero_occupancy,
    ):
        result['collection_volume_reset_status'] = 'disabled'
        return result

    collection = str(
        env.get('LONGTEST_SEAWEED_RESET_COLLECTION', '')
        or env.get('TACHYON_SEAWEED_RESET_COLLECTION', '')
        or env.get('S3_BUCKET', '')
        or ''
    ).strip()
    master_url = detect_seaweed_master_url(env)
    result['collection_volume_reset_collection'] = collection
    if not master_url:
        result['collection_volume_reset_status'] = 'error'
        result['collection_volume_error_detail'] = 'master_unreachable'
        return result
    if not collection:
        result['collection_volume_reset_status'] = 'error'
        result['collection_volume_error_detail'] = 'collection_missing'
        return result
    if int(object_count_after) != 0 or int(multipart_upload_count_after) != 0:
        result['collection_volume_reset_status'] = 'not_run'
        result['collection_volume_error_detail'] = 'objects_or_uploads_remaining'
        return result

    request_timeout = parse_optional_int(env.get('LONGTEST_SEAWEED_EMPTY_VOLUME_DELETE_TIMEOUT_SEC'))
    if request_timeout is None or request_timeout <= 0:
        request_timeout = DEFAULT_SEAWEED_EMPTY_VOLUME_DELETE_TIMEOUT_SEC
    try:
        candidates = collect_seaweed_collection_volumes(master_url, collection, request_timeout=request_timeout)
    except Exception as exc:  # noqa: BLE001
        result['collection_volume_reset_status'] = 'error'
        result['collection_volume_error_detail'] = repr(exc)
        return result

    result['collection_volume_candidate_count'] = len(candidates)
    result['collection_volume_candidate_ids'] = [candidate['volume_id'] for candidate in candidates]
    if not candidates:
        result['collection_volume_reset_status'] = 'ok'
        return result

    for candidate in candidates:
        delete_result = delete_seaweed_volume_over_grpc_http(
            repo_root,
            _parse_seaweed_server_endpoint(str(candidate.get('server_url', '') or ''))[0],
            int(candidate.get('grpc_port', 0) or 0),
            int(candidate.get('volume_id', 0) or 0),
            only_empty=False,
            timeout_sec=request_timeout,
        )
        result['collection_volume_delete_attempted_count'] = int(result['collection_volume_delete_attempted_count']) + 1
        if int(delete_result.get('ok', 0) or 0) != 0:
            result['collection_volume_deleted_count'] = int(result['collection_volume_deleted_count']) + 1
        else:
            result['collection_volume_delete_error_count'] = int(result['collection_volume_delete_error_count']) + 1
            result['collection_volume_delete_errors'].append(delete_result)

    try:
        remaining_candidates = collect_seaweed_collection_volumes(master_url, collection, request_timeout=request_timeout)
    except Exception as exc:  # noqa: BLE001
        result['collection_volume_reset_status'] = 'error'
        result['collection_volume_error_detail'] = repr(exc)
        result['collection_volume_free_bytes_after'] = stat_path_free_bytes(volume_dir)
        return result

    result['collection_volume_remaining_candidate_count'] = len(remaining_candidates)
    result['collection_volume_remaining_candidate_ids'] = [candidate['volume_id'] for candidate in remaining_candidates]
    result['collection_volume_free_bytes_after'] = stat_path_free_bytes(volume_dir)
    result['collection_volume_reset_status'] = 'ok' if (
        int(result['collection_volume_delete_error_count']) == 0 and
        int(result['collection_volume_remaining_candidate_count']) == 0
    ) else 'error'
    return result


def maybe_vacuum_seaweed_volumes(
    *,
    env: Dict[str, str],
    floor_bytes: int,
    volume_dir: Optional[pathlib.Path],
    free_before_vacuum: Optional[int],
) -> Dict[str, Any]:
    result: Dict[str, Any] = {
        'vacuum_master_url': '',
        'vacuum_thresholds': [],
        'vacuum_trigger_count': 0,
        'vacuum_reached_target': 0,
        'vacuum_last_error': '',
        'vacuum_free_bytes_before': free_before_vacuum,
        'vacuum_free_bytes_after': free_before_vacuum,
    }
    if volume_dir is None or floor_bytes <= 0 or free_before_vacuum is None or free_before_vacuum >= floor_bytes:
        return result

    master_url = detect_seaweed_master_url(env)
    result['vacuum_master_url'] = master_url or ''
    thresholds = parse_seaweed_vacuum_thresholds(env)
    result['vacuum_thresholds'] = thresholds
    if not master_url:
        result['vacuum_last_error'] = 'master_unreachable'
        return result

    poll_iterations = parse_optional_int(env.get('LONGTEST_SEAWEED_VACUUM_POLL_ITERATIONS')) or DEFAULT_SEAWEED_VACUUM_POLL_ITERATIONS
    poll_interval_sec = parse_optional_float(env.get('LONGTEST_SEAWEED_VACUUM_POLL_INTERVAL_SEC')) or DEFAULT_SEAWEED_VACUUM_POLL_INTERVAL_SEC
    request_timeout = parse_optional_int(env.get('LONGTEST_SEAWEED_VACUUM_REQUEST_TIMEOUT_SEC')) or 240
    current_free = free_before_vacuum

    for threshold in thresholds:
        result['vacuum_trigger_count'] = int(result['vacuum_trigger_count']) + 1
        trigger_url = f'{master_url}/vol/vacuum?garbageThreshold={threshold:.2f}'
        try:
            with urllib.request.urlopen(trigger_url, timeout=request_timeout) as response:
                response.read()
        except Exception as exc:  # noqa: BLE001
            result['vacuum_last_error'] = repr(exc)
        for _ in range(max(1, poll_iterations)):
            time.sleep(max(0.0, poll_interval_sec))
            current_free = stat_path_free_bytes(volume_dir)
            result['vacuum_free_bytes_after'] = current_free
            if current_free is not None and current_free >= floor_bytes:
                result['vacuum_reached_target'] = 1
                return result
    result['vacuum_free_bytes_after'] = current_free
    return result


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


def run_longtest_s3_capacity_guard(
    *,
    repo_root: pathlib.Path,
    output_dir: pathlib.Path,
    env: Optional[Dict[str, str]],
    current_run_tokens: Sequence[str],
    object_prefixes: Sequence[str],
    required_free_bytes: Optional[int] = None,
    default_min_free_gib: int = 24,
    report_name: str = 'seaweed_s3_guard.json',
) -> Dict[str, Any]:
    ensure_dir(output_dir)
    base_env = dict(os.environ if env is None else env)
    enable_default_test_collection_reset(base_env)
    report_path = output_dir / report_name
    keep_tokens = [token for token in current_run_tokens if token]
    prefixes = [prefix for prefix in object_prefixes if prefix]
    configured_min_free_gib = parse_optional_float(base_env.get('LONGTEST_SEAWEED_MIN_FREE_GIB'))
    if configured_min_free_gib is None:
        configured_min_free_gib = parse_optional_float(base_env.get('TACHYON_SEAWEED_MIN_FREE_GIB'))
    floor_bytes = int(default_min_free_gib * LONGTEST_GIB)
    if configured_min_free_gib is not None and configured_min_free_gib > 0:
        floor_bytes = max(floor_bytes, int(configured_min_free_gib * LONGTEST_GIB))
    if required_free_bytes is not None:
        floor_bytes = max(floor_bytes, int(required_free_bytes))
    volume_dir = detect_seaweed_volume_dir(repo_root, base_env)
    free_before = stat_path_free_bytes(volume_dir)
    report: Dict[str, Any] = {
        'guard_status': 'ok',
        'blocked_reason': '',
        'report_path': str(report_path),
        'checked_utc': utc_iso(),
        's3_endpoint': str(base_env.get('S3_ENDPOINT', '') or ''),
        's3_bucket': str(base_env.get('S3_BUCKET', '') or ''),
        'object_prefixes': prefixes,
        'current_run_tokens': keep_tokens,
        'volume_dir': '' if volume_dir is None else str(volume_dir),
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
        'prefix_summaries': [],
        'prefix_summaries_after_cleanup': [],
        'vacuum_master_url': '',
        'vacuum_thresholds': [],
        'vacuum_trigger_count': 0,
        'vacuum_reached_target': 0,
        'vacuum_last_error': '',
        'vacuum_free_bytes_before': free_before,
        'vacuum_free_bytes_after': free_before,
        'empty_volume_prune_status': 'not_run',
        'empty_volume_master_url': '',
        'empty_volume_collection': '',
        'empty_volume_candidate_count': 0,
        'empty_volume_candidate_ids': [],
        'empty_volume_remaining_candidate_count': 0,
        'empty_volume_remaining_candidate_ids': [],
        'empty_volume_delete_attempted_count': 0,
        'empty_volume_deleted_count': 0,
        'empty_volume_delete_error_count': 0,
        'empty_volume_delete_errors': [],
        'empty_volume_error_detail': '',
        'empty_volume_free_bytes_before': free_before,
        'empty_volume_free_bytes_after': free_before,
        'collection_volume_reset_status': 'not_run',
        'collection_volume_reset_collection': '',
        'collection_volume_candidate_count': 0,
        'collection_volume_candidate_ids': [],
        'collection_volume_remaining_candidate_count': 0,
        'collection_volume_remaining_candidate_ids': [],
        'collection_volume_delete_attempted_count': 0,
        'collection_volume_deleted_count': 0,
        'collection_volume_delete_error_count': 0,
        'collection_volume_delete_errors': [],
        'collection_volume_error_detail': '',
        'collection_volume_free_bytes_before': free_before,
        'collection_volume_free_bytes_after': free_before,
    }
    if str(base_env.get('LONGTEST_SEAWEED_GUARD_DISABLE', '') or '').strip().lower() in {'1', 'true', 'yes'}:
        report['guard_status'] = 'disabled'
        write_json(report_path, report)
        return report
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
                repo_root=repo_root, env=base_env, endpoint=endpoint, bucket=bucket, keys=delete_keys
            )
        if abort_uploads:
            report['aborted_multipart_upload_count'] = abort_s3_multipart_uploads(
                repo_root=repo_root, env=base_env, endpoint=endpoint, bucket=bucket, uploads=abort_uploads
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
        report['cleanup_verified'] = 1 if (remaining_objects == 0 and remaining_uploads == 0) else 0
    except Exception as exc:  # noqa: BLE001
        report['guard_status'] = 'error'
        report['blocked_reason'] = 'aws_guard_failed'
        report['error_detail'] = repr(exc)
        write_json(report_path, report)
        return report
    free_after = stat_path_free_bytes(volume_dir)
    report['volume_free_bytes_after'] = free_after
    strict_zero_occupancy = is_allowlisted_test_collection_bucket(base_env)
    if strict_zero_occupancy and int(report.get('cleanup_verified') or 0) == 0:
        report['guard_status'] = 'blocked'
        report['blocked_reason'] = 'objects_or_uploads_remaining_after_cleanup'
        write_json(report_path, report)
        return report
    if free_after is not None and free_after < floor_bytes:
        empty_volume_report = maybe_prune_empty_seaweed_volumes(
            repo_root=repo_root,
            env=base_env,
            floor_bytes=floor_bytes,
            volume_dir=volume_dir,
            free_before_prune=free_after,
        )
        report.update(empty_volume_report)
        free_after = empty_volume_report.get('empty_volume_free_bytes_after')
        report['volume_free_bytes_after'] = free_after
        if report.get('empty_volume_prune_status') == 'error':
            report['guard_status'] = 'blocked'
            report['blocked_reason'] = 'empty_volume_prune_incomplete'
            write_json(report_path, report)
            return report
    should_attempt_collection_reset = False
    if free_after is not None and free_after < floor_bytes:
        should_attempt_collection_reset = True
    elif strict_zero_occupancy:
        should_attempt_collection_reset = True
    if should_attempt_collection_reset:
        collection_reset_report = maybe_reset_seaweed_collection_volumes(
            repo_root=repo_root,
            env=base_env,
            floor_bytes=floor_bytes,
            volume_dir=volume_dir,
            free_before_reset=free_after,
            object_count_after=int(report.get('object_count_after') or 0),
            multipart_upload_count_after=int(report.get('multipart_upload_count_after') or 0),
        )
        report.update(collection_reset_report)
        free_after = collection_reset_report.get('collection_volume_free_bytes_after')
        report['volume_free_bytes_after'] = free_after
        if report.get('collection_volume_reset_status') == 'error' or (
            strict_zero_occupancy and report.get('collection_volume_reset_status') != 'ok'
        ):
            report['guard_status'] = 'blocked'
            report['blocked_reason'] = 'collection_volume_reset_incomplete'
            write_json(report_path, report)
            return report
    if free_after is not None and free_after < floor_bytes:
        vacuum_report = maybe_vacuum_seaweed_volumes(
            env=base_env,
            floor_bytes=floor_bytes,
            volume_dir=volume_dir,
            free_before_vacuum=free_after,
        )
        report.update(vacuum_report)
        free_after = vacuum_report.get('vacuum_free_bytes_after')
        report['volume_free_bytes_after'] = free_after
    if free_after is not None and free_after < floor_bytes:
        report['guard_status'] = 'blocked'
        report['blocked_reason'] = 'insufficient_volume_free_bytes_after_cleanup'
    write_json(report_path, report)
    return report
