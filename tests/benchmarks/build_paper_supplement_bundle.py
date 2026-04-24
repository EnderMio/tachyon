#!/usr/bin/env python3
from __future__ import annotations

import csv
import json
import math
import os
import pathlib
import shutil
import subprocess
from collections import defaultdict
from statistics import fmean, stdev
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple


REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
DEFAULT_OUTPUT_DIR = REPO_ROOT / "docs/review/paper_supplement_bundle"
DEFAULT_THESIS_DIR = REPO_ROOT / "tests/benchmarks/runs/paper_t3_thesis_r4_20260416"
DEFAULT_REALWORLD_DIR = REPO_ROOT / "tests/benchmarks/runs/paper_t3_realworld_r4_20260416_homefs"
DEFAULT_W4_DIR = REPO_ROOT / "tests/benchmarks/runs/v2_protocol/paper_t3_w4_r1_20260416"
DEFAULT_RECOVERY_SMOKE_DIR = REPO_ROOT / ".tachyon-validation/recovery_smokes/paper_t4_smoke_20260416_e"
DEFAULT_KE6_DIR = REPO_ROOT / ".tachyon-validation/ke6_smokes/paper_t4_ke6_full_20260416_fixnetem"
DEFAULT_F5_SWEEP_DIR = REPO_ROOT / ".tachyon-validation/experiments/bpv1_full_after_off_fix_20260415"
DEFAULT_LT2_DIR = REPO_ROOT / ".tachyon-validation/longtests/lt2_acceptance_12h_worker_split_20260413_230436"
DEFAULT_LT2_RUN_DIR = (
    DEFAULT_LT2_DIR /
    "runs/lt2_acceptance_12h_worker_split_20260413_230436_gt_shm_read50_write50"
)
RUNTIME_TELEMETRY_MANIFEST_NAME = "runtime_telemetry_manifest.json"
DEFAULT_RUNTIME_TELEMETRY_RUN_DIRS: Sequence[pathlib.Path] = (
    REPO_ROOT / "tests/benchmarks/runs/runtime_telemetry_smoke_thesis_triplet_v1",
    REPO_ROOT / "tests/benchmarks/runs/runtime_telemetry_smoke_realworld",
)
DEFAULT_RUNTIME_RECOVERY_SEARCH_ROOT = REPO_ROOT / ".tachyon-validation/recovery_smokes"
DEFAULT_RUNTIME_KE6_SEARCH_ROOT = REPO_ROOT / ".tachyon-validation/ke6_smokes"
DEFAULT_F5_STAGE_LENGTH_RUNS: Sequence[Tuple[str, pathlib.Path]] = (
    ("1m", REPO_ROOT / ".tachyon-validation/longtests/lt2_acceptance_live/lt2_acceptance_1m_runtime_guard_pid_r2"),
    ("10m", REPO_ROOT / ".tachyon-validation/longtests/lt2_acceptance_live/lt2_acceptance_10m_main_altbuild_r1"),
    ("30m", REPO_ROOT / ".tachyon-validation/longtests/lt2_acceptance_live/lt2_acceptance_live_30m_20260411_231832"),
    ("2h", REPO_ROOT / ".tachyon-validation/longtests/lt2_acceptance_live_r1"),
    ("12h", REPO_ROOT / ".tachyon-validation/longtests/lt2_acceptance_12h_worker_split_20260413_230436"),
)
DEFAULT_F5_SYNC_FREQUENCY_RUNS: Sequence[Tuple[str, int, pathlib.Path]] = (
    ("f0", 0, REPO_ROOT / "tests/benchmarks/runs/paper_f5_syncfreq_v2_f0_20260416"),
    ("f1", 1, REPO_ROOT / "tests/benchmarks/runs/paper_f5_syncfreq_v2_f1_20260416"),
    ("f8", 8, REPO_ROOT / "tests/benchmarks/runs/paper_f5_syncfreq_v3_f8_20260416"),
    ("f32", 32, REPO_ROOT / "tests/benchmarks/runs/paper_f5_syncfreq_v3_f32_20260416"),
)
DEFAULT_F5_BACKEND_FLUCTUATION_DIR = REPO_ROOT / ".tachyon-validation/experiments/paper_f5_backend_fluctuation_20260416"
DEFAULT_X8_JOINT_SWEEP_DIR = REPO_ROOT / "tests/benchmarks/runs/paper_x8_joint_sweep_v1"
X8_EXPECTED_WORKING_SET_MIB: Sequence[int] = (8, 16, 24, 32)
X8_EXPECTED_FSYNC_INTERVAL_OPS: Sequence[int] = (0, 1, 8, 32)
DEFAULT_T5_THESIS_RUNS: Dict[str, pathlib.Path] = {}
DEFAULT_T5_REALWORLD_RUNS: Dict[str, pathlib.Path] = {}
T5_LANE_METADATA: Dict[str, Dict[str, str]] = {}

T1_FIELDS = (
    "CPU 型号/核数",
    "内存",
    "磁盘/文件系统",
    "对象存储后端类型/版本",
    "网络环境",
    "Linux 版本",
    "编译器/运行时版本",
    "页大小",
    "页池容量",
    "对象分段大小",
    "后台并发度",
    "背压阈值",
)
BACKEND_ALIAS = {
    "native_posix": "posix",
    "shm_only": "ramfs",
    "tachyon": "gateway",
}
TITLE_FONT_FAMILY = "KaiTi, STKaiti, Kaiti SC, KaiTi_GB2312, serif"
BODY_FONT_FAMILY = "STSong, Songti SC, SimSun, Noto Serif CJK SC, serif"
FIGURE_TITLE_PREFIXES = (
    "F1 ",
    "F2 ",
    "F3 ",
    "F4-1 ",
    "F4-2 ",
    "F4-3 ",
    "F4-4 ",
    "F5-1 ",
    "F5-2 ",
    "F5-3 ",
    "F5-4 ",
    "F5-5 ",
    "F5-6 ",
    "F5-7 ",
    "F5-8 ",
)
T4_KE6_PRODUCT_SCENARIOS: Sequence[str] = (
    "kill_write",
    "kill_barrier",
    "kill_close",
    "runtime_netem_blackhole",
    "endpoint_unreachable",
    "bucket_invalid",
    "object_missing",
)
T4_KE6_PRODUCT_SCENARIO_SET = frozenset(T4_KE6_PRODUCT_SCENARIOS)
SPLIT_COMPLETION_METRICS: Dict[str, str] = {
    "foreground_completion_seconds": "foreground_completion_seconds",
    "background_object_store_completion_seconds": "background_object_store_completion_seconds",
    "background_completion_after_foreground_seconds": "background_completion_after_foreground_seconds",
    "backend_drain_completion_seconds": "backend_drain_completion_seconds",
    "backend_drain_after_foreground_seconds": "backend_drain_after_foreground_seconds",
}
T3_MAIN_RESULT_FIELDS: Tuple[str, ...] = (
    "workload",
    "backend",
    "elapsed_seconds_mean",
    "throughput_mib_per_s_mean",
    "write_avg_latency_us_mean",
    "read_avg_latency_us_mean",
    "write_p95_us_mean",
    "write_p99_us_mean",
    "read_p95_us_mean",
    "read_p99_us_mean",
    "sync_wait_seconds_mean",
    "foreground_completion_seconds_mean",
    "background_object_store_completion_seconds_mean",
    "background_completion_after_foreground_seconds_mean",
    "backend_drain_completion_seconds_mean",
    "backend_drain_after_foreground_seconds_mean",
    "completion_contract_ok_count",
    "completion_contract_checkpoint_only_count",
    "completion_contract_insufficient_evidence_count",
)
T4_KE6_EXPECTED_RESULTS: Dict[str, str] = {
    "kill_write": "recover_success_and_restart_ready",
    "kill_barrier": "recover_success_and_restart_ready",
    "kill_close": "recover_success_and_restart_ready",
    "runtime_netem_blackhole": "runtime_fault_observed_or_explicit_env_block",
    "endpoint_unreachable": "recover_fault_observed",
    "bucket_invalid": "recover_fault_observed",
    "object_missing": "verify_fault_observed",
}


def load_t4_ke6_product_scenarios(ke6_dir: pathlib.Path) -> List[Dict[str, Any]]:
    result = load_json(ke6_dir / "result.json")
    scenarios = result.get("scenarios", [])
    scenario_map: Dict[str, Dict[str, Any]] = {}
    duplicates: List[str] = []
    unexpected: List[str] = []
    for item in scenarios:
        name = str(item.get("scenario") or "").strip()
        if not name:
            continue
        if name not in T4_KE6_PRODUCT_SCENARIO_SET:
            unexpected.append(name)
            continue
        if name in scenario_map:
            duplicates.append(name)
            continue
        scenario_map[name] = item

    missing = [name for name in T4_KE6_PRODUCT_SCENARIOS if name not in scenario_map]
    if missing or duplicates or unexpected:
        detail = []
        if missing:
            detail.append(f"missing={missing}")
        if duplicates:
            detail.append(f"duplicates={duplicates}")
        if unexpected:
            detail.append(f"unexpected={unexpected}")
        raise RuntimeError(f"KE6 product-scope scenario set mismatch: {'; '.join(detail)}")
    return [scenario_map[name] for name in T4_KE6_PRODUCT_SCENARIOS]


def derive_t4_ke6_actual_result(scenario: Dict[str, Any]) -> str:
    scenario_name = str(scenario.get("scenario") or "").strip()
    final_result = str(scenario.get("final_result") or "").strip().upper()
    scenario_result = str(scenario.get("scenario_result") or "").strip().upper()
    recover_result = str(scenario.get("recover_result") or "").strip()
    fault_observed_stage = str(scenario.get("fault_observed_stage") or "").strip()
    session_id_after_restart_ready = str(scenario.get("session_id_after_restart_ready") or "").strip()

    if final_result == "SKIP" or scenario_result == "SKIP":
        return "explicit_env_block"
    if (
        scenario_name in {"kill_write", "kill_barrier", "kill_close"}
        and recover_result == "success"
        and session_id_after_restart_ready
        and session_id_after_restart_ready != "NA"
    ):
        return "recover_success_and_restart_ready"
    if scenario_name == "runtime_netem_blackhole" and fault_observed_stage == "runtime":
        return "runtime_fault_observed"
    if fault_observed_stage == "recover" and recover_result == "expected_fault":
        return "recover_fault_observed"
    if fault_observed_stage == "verify" and final_result == "PASS":
        return "verify_fault_observed"
    return recover_result or final_result or "unknown"


def collect_t4_ke6_product_counts(ke6_dir: pathlib.Path) -> Dict[str, int]:
    counts: Dict[str, int] = {"PASS": 0, "FAIL": 0, "SKIP": 0}
    for scenario in load_t4_ke6_product_scenarios(ke6_dir):
        key = str(scenario.get("scenario_result") or "").strip().upper()
        if key in counts:
            counts[key] += 1
    return counts


def format_t4_ke6_product_summary(ke6_dir: pathlib.Path) -> str:
    counts = collect_t4_ke6_product_counts(ke6_dir)
    parts = [f"{counts[key]} {key}" for key in ("PASS", "FAIL", "SKIP") if counts[key] > 0]
    return " / ".join(parts) if parts else "0 scenarios"


def load_json(path: pathlib.Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def read_csv_rows(path: pathlib.Path) -> List[Dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def read_tsv_rows(path: pathlib.Path) -> List[Dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


def write_csv(path: pathlib.Path, header: Sequence[str], rows: Iterable[Sequence[Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(list(header))
        for row in rows:
            writer.writerow(list(row))


def write_text(path: pathlib.Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def write_json(path: pathlib.Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def relpath(path: pathlib.Path) -> str:
    try:
        return str(path.resolve().relative_to(REPO_ROOT))
    except Exception:
        return str(path.resolve())


def file_mtime(path: pathlib.Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def safe_load_json(path: pathlib.Path) -> Dict[str, Any]:
    if not path.is_file():
        return {}
    data = load_json(path)
    if isinstance(data, dict):
        return data
    return {}


def safe_read_csv_rows(path: pathlib.Path) -> List[Dict[str, str]]:
    if not path.is_file():
        return []
    return read_csv_rows(path)


def safe_read_jsonl(path: pathlib.Path) -> List[Dict[str, Any]]:
    if not path.is_file():
        return []
    rows: List[Dict[str, Any]] = []
    for raw_line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        raw_line = raw_line.strip()
        if not raw_line:
            continue
        try:
            item = json.loads(raw_line)
        except json.JSONDecodeError:
            continue
        if isinstance(item, dict):
            rows.append(item)
    return rows


def strip_figure_prefix(title: str) -> str:
    for prefix in FIGURE_TITLE_PREFIXES:
        if title.startswith(prefix):
            return title[len(prefix):]
    return title


def optional_float(value: Any) -> Optional[float]:
    if value in (None, ""):
        return None
    return float(value)


def optional_int(value: Any) -> Optional[int]:
    if value in (None, ""):
        return None
    return int(float(value))


def read_env_key(path: pathlib.Path, key: str) -> str:
    if not path.is_file():
        return ""
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith(f"{key}="):
            return line.split("=", 1)[1]
    return ""


def format_num(value: Optional[float], digits: int = 3) -> str:
    if value is None:
        return ""
    return f"{value:.{digits}f}"


def format_pct(value: Optional[float], digits: int = 3) -> str:
    if value is None:
        return ""
    return f"{value:.{digits}f}"


def first_non_empty(*values: Any) -> str:
    for value in values:
        text = str(value or "").strip()
        if text:
            return text
    return ""


def resolve_artifact_path(raw_path: Any, *, base_dir: pathlib.Path) -> pathlib.Path:
    path = pathlib.Path(str(raw_path or "").strip())
    if not path.is_absolute():
        path = (base_dir / path).resolve()
    return path


def stats_summary(values: Sequence[float]) -> Dict[str, float]:
    count = len(values)
    mean_value = fmean(values)
    std = 0.0 if count < 2 else stdev(values)
    ci95 = 0.0 if count < 2 else (1.96 * std / math.sqrt(count))
    return {
        "count": float(count),
        "mean": mean_value,
        "stddev": std,
        "ci95_half_width": ci95,
        "ci95_lower": mean_value - ci95,
        "ci95_upper": mean_value + ci95,
    }


def shell_output(cmd: Sequence[str]) -> str:
    return subprocess.check_output(cmd, cwd=str(REPO_ROOT), text=True).strip()


def collect_t1_rows() -> List[Tuple[str, str, str]]:
    cpu_model = shell_output(["bash", "-lc", "lscpu | sed -n 's/^Model name:[[:space:]]*//p' | head -n1"])
    cpu_logical = shell_output(["bash", "-lc", "lscpu | sed -n 's/^CPU(s):[[:space:]]*//p' | head -n1"])
    cpu_cores = shell_output(["bash", "-lc", "lscpu | sed -n 's/^Core(s) per socket:[[:space:]]*//p' | head -n1"])
    sockets = shell_output(["bash", "-lc", "lscpu | sed -n 's/^Socket(s):[[:space:]]*//p' | head -n1"])
    mem_line = shell_output(["bash", "-lc", "free -h | awk '/^Mem:/ {print $2 \" RAM, \"} /^Swap:/ {print $2 \" swap\"}' | paste -sd '' -"])
    disk_line = shell_output(["bash", "-lc", "df -Th /home | awk 'NR==2 {print $1 \", \" $2 \", total=\" $3 \", avail=\" $5 \", mount=\" $7}'"])
    linux_line = shell_output(["uname", "-a"])
    gpp_line = shell_output(["bash", "-lc", "g++ --version | head -n1"])
    cmake_line = shell_output(["bash", "-lc", "cmake --version | head -n1 | sed 's/cmake version //'"])

    env_lines: Dict[str, str] = {}
    tachyon_env = (REPO_ROOT / "tachyon.env").read_text(encoding="utf-8")
    for raw in tachyon_env.splitlines():
        raw = raw.strip()
        if not raw.startswith("export "):
            continue
        key, _, value = raw[len("export "):].partition("=")
        env_lines[key.strip()] = value.strip().strip('"')

    part_size = "8388608"
    upload_parallelism = "10"
    page_size = env_lines.get("TACHYON_PAGE_SIZE", "4194304")
    pool_size = env_lines.get("TACHYON_POOL_SIZE", "1073741824")
    backend_kind = env_lines.get("LT2_BACKEND_KIND", "localstack_s3")
    backpressure_high = "high=216 pages, low=178 pages"

    return [
        ("CPU 型号/核数", f"{cpu_model}; {cpu_logical} logical CPUs; {cpu_cores} cores/socket; {sockets} socket(s)", "lscpu"),
        ("内存", mem_line, "free -h"),
        ("磁盘/文件系统", disk_line, "df -Th /home"),
        ("对象存储后端类型/版本", f"{backend_kind}; endpoint={env_lines.get('S3_ENDPOINT', '')}; bucket={env_lines.get('S3_BUCKET', 'tachyon-data')}", "tachyon.env"),
        ("网络环境", "单机 loopback，本地 S3 兼容服务", "tachyon.env"),
        ("Linux 版本", linux_line, "uname -a"),
        ("编译器/运行时版本", f"{gpp_line}; CMake {cmake_line}", "g++ --version; cmake --version"),
        ("页大小", page_size, "tachyon.env"),
        ("页池容量", pool_size, "tachyon.env"),
        ("对象分段大小", f"{part_size} (8 MiB)", "worker logs"),
        ("后台并发度", upload_parallelism, "worker runtime config"),
        ("背压阈值", backpressure_high, "worker runtime config"),
    ]


def collect_t2_rows() -> List[Tuple[str, str, str, str, str, str, str, str, str, str]]:
    return [
        ("顺序大文件读写", "run_thesis_final_suite.py:sequential", "512 MiB", "1", "写满后顺序读回", "64 KiB", "1", "无周期 fsync", "3", "thesis 主结果"),
        ("随机 64 KiB 写", "run_thesis_final_suite.py:random64k", "512 MiB", "1", "随机写后读回", "64 KiB", "1", "无周期 fsync", "3", "thesis 主结果"),
        ("混合 I/O", "run_thesis_final_suite.py:mixed", "512 MiB", "1", "25% 读 / 75% 写", "64 KiB", "1", "无周期 fsync", "3", "thesis 主结果"),
        ("CFITSIO trace replay", "run_thesis_final_suite.py:w3_cfitsio_trace", "trace 驱动", "1", "按 trace 重放", "trace 粒度", "1", "trace 驱动", "3", "thesis 主结果"),
        ("CFITSIO create", "run_cfitsio_suite.py:create", "64 MiB", "1", "以写为主", "64 KiB", "1", "close-only", "1 x 3 measured samples", "W4"),
        ("CFITSIO update", "run_cfitsio_suite.py:update", "64 MiB", "1", "1024 次 4 KiB 覆盖写", "4 KiB", "1", "close-only", "1 x 3 measured samples", "W4"),
        ("FITS 真实流水线", "run_fits_real_world_suite.py:pipeline_transform", "512 MiB image", "2", "读源图并写转换图", "按行，约 64 KiB", "1", "flush_interval_rows=0", "3", "real-world 主结果"),
    ]


def aggregate_metric_groups(rows: Sequence[Dict[str, str]], group_keys: Sequence[str], metrics: Dict[str, str]) -> List[Dict[str, Any]]:
    grouped: Dict[Tuple[str, ...], Dict[str, List[float]]] = {}
    status_counts: Dict[Tuple[str, ...], Dict[str, int]] = {}
    for row in rows:
        if row.get("status") not in ("ok", "SUCCESS", "PASS", None, ""):
            continue
        key = tuple(row.get(k, "") for k in group_keys)
        bucket = grouped.setdefault(key, {metric_name: [] for metric_name in metrics})
        for metric_name, field_name in metrics.items():
            value = row.get(field_name, "")
            if value in ("", None):
                continue
            try:
                bucket[metric_name].append(float(value))
            except ValueError:
                continue
        contract_status = str(row.get("completion_contract_status") or "").strip()
        if contract_status:
            counts = status_counts.setdefault(key, defaultdict(int))
            counts[contract_status] += 1
    result: List[Dict[str, Any]] = []
    for key, metric_lists in sorted(grouped.items()):
        item: Dict[str, Any] = {group_keys[idx]: key[idx] for idx in range(len(group_keys))}
        item["metrics"] = {name: stats_summary(values) for name, values in metric_lists.items() if values}
        item["completion_contract_status_counts"] = dict(status_counts.get(key, {}))
        result.append(item)
    return result


def build_thesis_derived_rows(thesis_dir: pathlib.Path) -> List[Dict[str, str]]:
    rows = read_csv_rows(thesis_dir / "results.csv")
    derived: List[Dict[str, str]] = []
    for row in rows:
        item = dict(row)
        write_seconds = optional_float(row.get("write_seconds"))
        write_ops = optional_float(row.get("write_ops"))
        read_seconds = optional_float(row.get("read_seconds"))
        read_ops = optional_float(row.get("read_ops"))
        barrier_seconds = optional_float(row.get("barrier_seconds")) or 0.0
        close_seconds = optional_float(row.get("close_seconds")) or 0.0
        item["write_avg_latency_us"] = "" if not write_seconds or not write_ops else f"{(write_seconds / write_ops) * 1_000_000.0:.6f}"
        item["read_avg_latency_us"] = "" if not read_seconds or not read_ops else f"{(read_seconds / read_ops) * 1_000_000.0:.6f}"
        item["sync_wait_seconds"] = f"{(barrier_seconds + close_seconds):.6f}"
        derived.append(item)
    return derived


def build_realworld_derived_rows(realworld_dir: pathlib.Path) -> List[Dict[str, str]]:
    rows = read_csv_rows(realworld_dir / "results.csv")
    derived: List[Dict[str, str]] = []
    for row in rows:
        item = dict(row)
        item["write_p95_us"] = first_non_empty(row.get("write_p95_us"), row.get("write_p95_latency_us"))
        item["write_p99_us"] = first_non_empty(row.get("write_p99_us"), row.get("write_p99_latency_us"))
        item["read_p95_us"] = first_non_empty(row.get("read_p95_us"), row.get("read_p95_latency_us"))
        item["read_p99_us"] = first_non_empty(row.get("read_p99_us"), row.get("read_p99_latency_us"))
        derived.append(item)
    return derived


def build_w4_derived_rows(w4_dir: pathlib.Path) -> List[Dict[str, str]]:
    rows: List[Dict[str, str]] = []
    for result_csv in sorted((w4_dir / "suite_runs/w4").glob("measured*/results.csv")):
        for row in read_csv_rows(result_csv):
            item = dict(row)
            write_stage_seconds = optional_float(row.get("write_stage_seconds"))
            data_write_ops = optional_float(row.get("data_write_ops"))
            verify_read_seconds = optional_float(row.get("verify_read_seconds"))
            verify_sample_count = optional_float(row.get("verify_sample_count"))
            flush_seconds = optional_float(row.get("flush_seconds")) or 0.0
            close_seconds = optional_float(row.get("close_seconds")) or 0.0
            item["write_avg_latency_us"] = "" if not write_stage_seconds or not data_write_ops else f"{(write_stage_seconds / data_write_ops) * 1_000_000.0:.6f}"
            item["read_avg_latency_us"] = "" if not verify_read_seconds or not verify_sample_count else f"{(verify_read_seconds / verify_sample_count) * 1_000_000.0:.6f}"
            item["sync_wait_seconds"] = f"{(flush_seconds + close_seconds):.6f}"
            if row.get("write_stage_throughput_mib_per_s"):
                item["throughput_mib_per_s"] = row["write_stage_throughput_mib_per_s"]
            elif row.get("application_write_throughput_mib_per_s"):
                item["throughput_mib_per_s"] = row["application_write_throughput_mib_per_s"]
            rows.append(item)
    return rows


def build_t3_long_rows(thesis_dir: pathlib.Path, realworld_dir: pathlib.Path, w4_dir: pathlib.Path) -> List[Tuple[str, ...]]:
    rows: List[Tuple[str, ...]] = []
    for group in collect_t3_group_entries(thesis_dir, realworld_dir, w4_dir):
        m = group["metrics"]
        rows.append(
            (
                f"{group['suite']}:{group['workload']}",
                group["backend"],
                format_num(m.get("elapsed_seconds", {}).get("mean")),
                format_num(m.get("throughput_mib_per_s", {}).get("mean")),
                format_num(m.get("write_avg_latency_us", {}).get("mean")),
                format_num(m.get("read_avg_latency_us", {}).get("mean")),
                format_num(m.get("write_p95_us", {}).get("mean")),
                format_num(m.get("write_p99_us", {}).get("mean")),
                format_num(m.get("read_p95_us", {}).get("mean")),
                format_num(m.get("read_p99_us", {}).get("mean")),
                format_num(m.get("sync_wait_seconds", {}).get("mean"), 6),
                format_num(m.get("foreground_completion_seconds", {}).get("mean"), 6),
                format_num(m.get("background_object_store_completion_seconds", {}).get("mean"), 6),
                format_num(m.get("background_completion_after_foreground_seconds", {}).get("mean"), 6),
                format_num(m.get("backend_drain_completion_seconds", {}).get("mean"), 6),
                format_num(m.get("backend_drain_after_foreground_seconds", {}).get("mean"), 6),
                str(int(group.get("completion_contract_status_counts", {}).get("ok", 0))),
                str(int(group.get("completion_contract_status_counts", {}).get("checkpoint_only", 0))),
                str(int(group.get("completion_contract_status_counts", {}).get("insufficient_evidence", 0))),
            )
        )
    return rows


def collect_t3_group_entries(thesis_dir: pathlib.Path,
                             realworld_dir: pathlib.Path,
                             w4_dir: pathlib.Path) -> List[Dict[str, Any]]:
    entries: List[Dict[str, Any]] = []
    suite_specs = [
        (
            "thesis",
            thesis_dir.name,
            aggregate_metric_groups(
                build_thesis_derived_rows(thesis_dir),
                ("workload", "backend"),
                {
                    "elapsed_seconds": "elapsed_seconds",
                    "throughput_mib_per_s": "throughput_mib_per_s",
                    "write_avg_latency_us": "write_avg_latency_us",
                    "read_avg_latency_us": "read_avg_latency_us",
                    "write_p95_us": "write_p95_us",
                    "write_p99_us": "write_p99_us",
                    "read_p95_us": "read_p95_us",
                    "read_p99_us": "read_p99_us",
                    "sync_wait_seconds": "sync_wait_seconds",
                    **SPLIT_COMPLETION_METRICS,
                },
            ),
        ),
        (
            "realworld",
            realworld_dir.name,
            aggregate_metric_groups(
                build_realworld_derived_rows(realworld_dir),
                ("workload", "backend"),
                {
                    "elapsed_seconds": "elapsed_seconds",
                    "throughput_mib_per_s": "throughput_mib_per_s",
                    "write_avg_latency_us": "write_avg_latency_us",
                    "read_avg_latency_us": "read_avg_latency_us",
                    "write_p95_us": "write_p95_latency_us",
                    "write_p99_us": "write_p99_latency_us",
                    "read_p95_us": "read_p95_latency_us",
                    "read_p99_us": "read_p99_latency_us",
                    "sync_wait_seconds": "sync_wait_seconds",
                    **SPLIT_COMPLETION_METRICS,
                },
            ),
        ),
        (
            "w4",
            w4_dir.name,
            aggregate_metric_groups(
                build_w4_derived_rows(w4_dir),
                ("workload", "backend"),
                {
                    "elapsed_seconds": "elapsed_seconds",
                    "throughput_mib_per_s": "throughput_mib_per_s",
                    "write_avg_latency_us": "write_avg_latency_us",
                    "read_avg_latency_us": "read_avg_latency_us",
                    "write_p95_us": "write_p95_us",
                    "write_p99_us": "write_p99_us",
                    "read_p95_us": "read_p95_us",
                    "read_p99_us": "read_p99_us",
                    "sync_wait_seconds": "sync_wait_seconds",
                    **SPLIT_COMPLETION_METRICS,
                },
            ),
        ),
    ]
    for suite_name, source_run, groups in suite_specs:
        for group in groups:
            item = dict(group)
            item["suite"] = suite_name
            item["source_run"] = source_run
            entries.append(item)
    return entries


def max_metric_mean(metrics: Dict[str, Dict[str, float]], names: Sequence[str]) -> Optional[float]:
    values = [
        metric.get("mean")
        for name, metric in metrics.items()
        if name in names and isinstance(metric, dict) and metric.get("mean") is not None
    ]
    if not values:
        return None
    return max(float(value) for value in values)


def pct_delta(baseline_value: Optional[float], variant_value: Optional[float]) -> Optional[float]:
    if baseline_value in (None, 0.0) or variant_value is None:
        return None
    return ((float(variant_value) - float(baseline_value)) / float(baseline_value)) * 100.0


def t5_run_dirs_complete(run_dirs: Dict[str, pathlib.Path]) -> bool:
    required_files = ("results.csv", "aggregate_summary.json", "manifest.json", "decision.out")
    for run_dir in run_dirs.values():
        if not run_dir.is_dir():
            return False
        for filename in required_files:
            if not (run_dir / filename).is_file():
                return False
    return True


def summarize_t5_run_rows(rows: Sequence[Dict[str, str]]) -> Dict[str, Dict[str, Any]]:
    groups = aggregate_metric_groups(
        rows,
        ("workload",),
        {
            "elapsed_seconds": "elapsed_seconds",
            "throughput_mib_per_s": "throughput_mib_per_s",
            "write_avg_latency_us": "write_avg_latency_us",
            "read_avg_latency_us": "read_avg_latency_us",
            "write_p95_us": "write_p95_us",
            "write_p99_us": "write_p99_us",
            "read_p95_us": "read_p95_us",
            "read_p99_us": "read_p99_us",
            "sync_wait_seconds": "sync_wait_seconds",
        },
    )
    summaries: Dict[str, Dict[str, Any]] = {}
    for group in groups:
        metrics = group["metrics"]
        summaries[group["workload"]] = {
            "elapsed_seconds": metrics.get("elapsed_seconds", {}).get("mean"),
            "throughput_mib_per_s": metrics.get("throughput_mib_per_s", {}).get("mean"),
            "avg_latency_us": max_metric_mean(metrics, ("write_avg_latency_us", "read_avg_latency_us")),
            "p95_us": max_metric_mean(metrics, ("write_p95_us", "read_p95_us")),
            "p99_us": max_metric_mean(metrics, ("write_p99_us", "read_p99_us")),
            "sync_wait_seconds": metrics.get("sync_wait_seconds", {}).get("mean"),
        }
    return summaries


def build_t5_suite_summary(run_dirs: Dict[str, pathlib.Path],
                           row_loader: Any) -> Dict[str, Dict[str, Dict[str, Any]]]:
    summary: Dict[str, Dict[str, Dict[str, Any]]] = {}
    for lane, run_dir in run_dirs.items():
        rows = [row for row in row_loader(run_dir) if row.get("backend") == "tachyon"]
        workload_summary = summarize_t5_run_rows(rows)
        for workload, metrics in workload_summary.items():
            lane_bucket = summary.setdefault(workload, {})
            lane_bucket[lane] = {
                "metrics": metrics,
                "run_dir": run_dir,
            }
    return summary


def build_t5_rows() -> List[Tuple[str, ...]]:
    if not DEFAULT_T5_THESIS_RUNS or not DEFAULT_T5_REALWORLD_RUNS:
        return []
    if not t5_run_dirs_complete(DEFAULT_T5_THESIS_RUNS):
        return []
    if not t5_run_dirs_complete(DEFAULT_T5_REALWORLD_RUNS):
        return []

    suite_summaries = [
        ("thesis", build_t5_suite_summary(DEFAULT_T5_THESIS_RUNS, build_thesis_derived_rows)),
        ("realworld", build_t5_suite_summary(DEFAULT_T5_REALWORLD_RUNS, build_realworld_derived_rows)),
    ]
    rows: List[Tuple[str, ...]] = []
    for suite_name, suite_summary in suite_summaries:
        for workload, lane_entries in sorted(suite_summary.items()):
            baseline_entry = lane_entries.get("baseline")
            if baseline_entry is None:
                continue
            baseline_metrics = baseline_entry["metrics"]
            for lane in tuple(T5_LANE_METADATA.keys()):
                variant_entry = lane_entries.get(lane)
                if variant_entry is None:
                    continue
                variant_metrics = variant_entry["metrics"]
                meta = T5_LANE_METADATA[lane]
                rows.append(
                    (
                        meta["ablation_item"],
                        lane,
                        "baseline",
                        f"{suite_name}:{workload}",
                        format_pct(pct_delta(baseline_metrics.get("elapsed_seconds"), variant_metrics.get("elapsed_seconds"))),
                        format_pct(pct_delta(baseline_metrics.get("throughput_mib_per_s"), variant_metrics.get("throughput_mib_per_s"))),
                        format_pct(pct_delta(baseline_metrics.get("avg_latency_us"), variant_metrics.get("avg_latency_us"))),
                        format_pct(pct_delta(baseline_metrics.get("p95_us"), variant_metrics.get("p95_us"))),
                        format_pct(pct_delta(baseline_metrics.get("p99_us"), variant_metrics.get("p99_us"))),
                        format_pct(pct_delta(baseline_metrics.get("sync_wait_seconds"), variant_metrics.get("sync_wait_seconds"))),
                        meta["benefit_breakdown"],
                        meta["lane_definition"],
                        meta["validity_note"],
                        f"baseline={relpath(baseline_entry['run_dir'])}; variant={relpath(variant_entry['run_dir'])}",
                    )
                )
    return rows


def build_t3_wide_rows(thesis_dir: pathlib.Path,
                       realworld_dir: pathlib.Path,
                       w4_dir: pathlib.Path) -> List[Tuple[str, ...]]:
    grouped_rows: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for entry in collect_t3_group_entries(thesis_dir, realworld_dir, w4_dir):
        key = (entry["suite"], entry["workload"])
        row = grouped_rows.setdefault(
            key,
            {
                "suite": entry["suite"],
                "workload": entry["workload"],
                "source_run": entry["source_run"],
            },
        )
        alias = BACKEND_ALIAS.get(entry["backend"], entry["backend"])
        metrics = entry["metrics"]
        row[f"{alias}_total_time_s"] = format_num(metrics.get("elapsed_seconds", {}).get("mean"), 6)
        row[f"{alias}_throughput_mib_s"] = format_num(metrics.get("throughput_mib_per_s", {}).get("mean"), 6)
        row[f"{alias}_avg_latency_us"] = format_num(
            max_metric_mean(metrics, ("write_avg_latency_us", "read_avg_latency_us")),
            6,
        )
        row[f"{alias}_p95_us"] = format_num(
            max_metric_mean(metrics, ("write_p95_us", "read_p95_us")),
            6,
        )
        row[f"{alias}_p99_us"] = format_num(
            max_metric_mean(metrics, ("write_p99_us", "read_p99_us")),
            6,
        )
        row[f"{alias}_sync_wait_s"] = format_num(metrics.get("sync_wait_seconds", {}).get("mean"), 6)
        row[f"{alias}_write_avg_latency_us"] = format_num(metrics.get("write_avg_latency_us", {}).get("mean"), 6)
        row[f"{alias}_read_avg_latency_us"] = format_num(metrics.get("read_avg_latency_us", {}).get("mean"), 6)
        row[f"{alias}_write_p95_us"] = format_num(metrics.get("write_p95_us", {}).get("mean"), 6)
        row[f"{alias}_read_p95_us"] = format_num(metrics.get("read_p95_us", {}).get("mean"), 6)
        row[f"{alias}_write_p99_us"] = format_num(metrics.get("write_p99_us", {}).get("mean"), 6)
        row[f"{alias}_read_p99_us"] = format_num(metrics.get("read_p99_us", {}).get("mean"), 6)
    rows: List[Tuple[str, ...]] = []
    for key in sorted(grouped_rows):
        row = grouped_rows[key]
        rows.append(
            (
                row["suite"],
                row["workload"],
                row.get("posix_total_time_s", ""),
                row.get("posix_throughput_mib_s", ""),
                row.get("posix_avg_latency_us", ""),
                row.get("posix_p95_us", ""),
                row.get("posix_p99_us", ""),
                row.get("posix_sync_wait_s", ""),
                row.get("posix_write_avg_latency_us", ""),
                row.get("posix_read_avg_latency_us", ""),
                row.get("posix_write_p95_us", ""),
                row.get("posix_read_p95_us", ""),
                row.get("posix_write_p99_us", ""),
                row.get("posix_read_p99_us", ""),
                row.get("ramfs_total_time_s", ""),
                row.get("ramfs_throughput_mib_s", ""),
                row.get("ramfs_avg_latency_us", ""),
                row.get("ramfs_p95_us", ""),
                row.get("ramfs_p99_us", ""),
                row.get("ramfs_sync_wait_s", ""),
                row.get("ramfs_write_avg_latency_us", ""),
                row.get("ramfs_read_avg_latency_us", ""),
                row.get("ramfs_write_p95_us", ""),
                row.get("ramfs_read_p95_us", ""),
                row.get("ramfs_write_p99_us", ""),
                row.get("ramfs_read_p99_us", ""),
                row.get("gateway_total_time_s", ""),
                row.get("gateway_throughput_mib_s", ""),
                row.get("gateway_avg_latency_us", ""),
                row.get("gateway_p95_us", ""),
                row.get("gateway_p99_us", ""),
                row.get("gateway_sync_wait_s", ""),
                row.get("gateway_write_avg_latency_us", ""),
                row.get("gateway_read_avg_latency_us", ""),
                row.get("gateway_write_p95_us", ""),
                row.get("gateway_read_p95_us", ""),
                row.get("gateway_write_p99_us", ""),
                row.get("gateway_read_p99_us", ""),
                row["source_run"],
            )
        )
    return rows


def build_d2_rows(thesis_dir: pathlib.Path, realworld_dir: pathlib.Path, w4_dir: pathlib.Path) -> List[Tuple[str, ...]]:
    rows: List[Tuple[str, ...]] = []
    suites = [
        ("thesis", aggregate_metric_groups(build_thesis_derived_rows(thesis_dir), ("workload", "backend"), {
            "elapsed_seconds": "elapsed_seconds",
            "throughput_mib_per_s": "throughput_mib_per_s",
            "write_avg_latency_us": "write_avg_latency_us",
            "read_avg_latency_us": "read_avg_latency_us",
            "write_p95_us": "write_p95_us",
            "write_p99_us": "write_p99_us",
            "sync_wait_seconds": "sync_wait_seconds",
        })),
        ("realworld", aggregate_metric_groups(build_realworld_derived_rows(realworld_dir), ("workload", "backend"), {
            "elapsed_seconds": "elapsed_seconds",
            "throughput_mib_per_s": "throughput_mib_per_s",
            "write_avg_latency_us": "write_avg_latency_us",
            "read_avg_latency_us": "read_avg_latency_us",
            "write_p95_us": "write_p95_latency_us",
            "write_p99_us": "write_p99_latency_us",
            "sync_wait_seconds": "sync_wait_seconds",
        })),
        ("w4", aggregate_metric_groups(build_w4_derived_rows(w4_dir), ("workload", "backend"), {
            "elapsed_seconds": "elapsed_seconds",
            "throughput_mib_per_s": "throughput_mib_per_s",
            "write_avg_latency_us": "write_avg_latency_us",
            "read_avg_latency_us": "read_avg_latency_us",
            "write_p95_us": "write_p95_us",
            "write_p99_us": "write_p99_us",
            "sync_wait_seconds": "sync_wait_seconds",
        })),
    ]
    for suite_name, groups in suites:
        for group in groups:
            for metric_name, summary in group["metrics"].items():
                rows.append(
                    (
                        suite_name,
                        group["workload"],
                        group["backend"],
                        metric_name,
                        int(summary["count"]),
                        format_num(summary["mean"], 6),
                        format_num(summary["stddev"], 6),
                        format_num(summary["ci95_half_width"], 6),
                        format_num(summary["ci95_lower"], 6),
                        format_num(summary["ci95_upper"], 6),
                    )
                )
    return rows


def build_t4_recovery_rows(recovery_dir: pathlib.Path) -> List[Tuple[Any, ...]]:
    result = load_json(recovery_dir / "result.json")
    target = result["target_file"]
    phase_rows = []
    for phase in result["phase_snapshots"]:
        snap = load_json(pathlib.Path(phase["path"]))
        tracked = next((row for row in snap["tracked_files"] if row["filename"] == target), None)
        if tracked is None:
            continue
        phase_rows.append(
            (
                phase["phase"],
                snap["session_id"],
                snap["system_state"]["name"],
                tracked["sync_request_seq"],
                tracked["sync_ack_seq"],
                tracked["sync_ack_errno"],
                tracked["resident_pages"],
                tracked["dirty_pages"],
                tracked["pinned_pages"],
                tracked["max_write_epoch"],
                tracked["max_committed_epoch"],
                int(tracked["dirty_orphan"]),
                result["object_verification"]["length_expected"],
                result["object_verification"]["length_recovered"],
                int(result["object_verification"]["hash_match"]),
            )
        )
    return phase_rows


def build_t4_ke6_rows(ke6_dir: pathlib.Path) -> List[Tuple[Any, ...]]:
    rows = []
    for scenario in load_t4_ke6_product_scenarios(ke6_dir):
        run_dir = pathlib.Path(scenario["decision_file"]).resolve().parent
        scenario_result = load_json(run_dir / "result.json") if (run_dir / "result.json").is_file() else {}
        fault_phase_name, fault_snapshot, fault_file = select_fault_time_snapshot(scenario_result)
        actual_result = derive_t4_ke6_actual_result(scenario)
        rows.append(
            (
                scenario["scenario"],
                scenario["kill_phase_requested"],
                scenario["kill_phase_triggered"],
                scenario["kill_phase_gate_ok"],
                scenario["fault_class"],
                scenario["fault_stage"],
                T4_KE6_EXPECTED_RESULTS.get(scenario["scenario"], "unspecified"),
                actual_result,
                scenario["recover_result"],
                scenario["final_result"],
                scenario["fault_observed_stage"],
                fault_phase_name,
                fault_snapshot.get("system_state", {}).get("name", ""),
                fault_snapshot.get("session_id", ""),
                fault_file.get("sync_request_seq", ""),
                fault_file.get("sync_ack_seq", ""),
                fault_file.get("sync_ack_errno", ""),
                fault_file.get("max_write_epoch", ""),
                fault_file.get("max_committed_epoch", ""),
                fault_file.get("dirty_pages", ""),
                fault_file.get("pinned_pages", ""),
                int(bool(fault_file["dirty_orphan"])) if "dirty_orphan" in fault_file else "",
                scenario["session_id_before"],
                scenario["session_id_after_kill"],
                scenario["session_id_after_recover"],
                scenario["session_id_after_restart_ready"],
                scenario["scenario_result"],
                scenario["phase_snapshots_dir"],
            )
        )
    return rows


def select_fault_time_snapshot(run_result: Dict[str, Any]) -> Tuple[str, Dict[str, Any], Dict[str, Any]]:
    target_file = str(run_result.get("target_file") or "").strip()
    snapshot_paths = {
        str(item.get("phase") or "").strip(): pathlib.Path(str(item.get("path") or ""))
        for item in (run_result.get("phase_snapshots") or [])
        if str(item.get("phase") or "").strip() and str(item.get("path") or "").strip()
    }
    for phase_name in ("after_kill", "before_kill"):
        path = snapshot_paths.get(phase_name)
        if not path or not path.is_file():
            continue
        snapshot = load_json(path)
        return phase_name, snapshot, select_fault_time_file(snapshot, target_file)
    return "", {}, {}


def select_fault_time_file(snapshot: Dict[str, Any], target_file: str) -> Dict[str, Any]:
    tracked_files = snapshot.get("tracked_files") or []
    if target_file:
        for row in tracked_files:
            if str(row.get("filename") or "").strip() == target_file:
                return row
        target_name = pathlib.Path(target_file).name
        for row in tracked_files:
            if pathlib.Path(str(row.get("filename") or "")).name == target_name:
                return row
    return {}


def build_t6_rows(ke6_dir: pathlib.Path,
                  fluctuation_dir: pathlib.Path) -> List[Tuple[str, str, str, str, str, str]]:
    ke6_summary = format_t4_ke6_product_summary(ke6_dir)
    ke6_run_id = ke6_dir.name
    fluctuation_run_id = fluctuation_dir.name
    return [
        ("前端接纳语义", "架构规格 + 白盒测试", "第3/4章", "F2/T6", "已支撑", "docs/architecture/TACHYON_CURRENT_IMPLEMENTATION_SPEC.md; tests/internal/test_sync_barrier_recovery.cpp"),
        ("局部可见性", "架构规格 + 白盒测试", "第3/4章", "F2/F3/T6", "已支撑", "docs/architecture/TACHYON_CURRENT_IMPLEMENTATION_SPEC.md; tests/internal/test_overlay_read_visibility.cpp"),
        ("阶段确认语义", "恢复证据 + KE6 matrix", "第4章", "T4/F3/T6", "已支撑", f"paper_t4_smoke_20260416_e; {ke6_run_id} (product-scope KE6: {ke6_summary})"),
        ("已确认版本安全", "恢复证据 + formal/spec", "第4章", "T4/F3/T6", "已支撑", "paper_t4_smoke_20260416_e; docs/formal/H5I_SPEC.md"),
        ("性能收益区间", "主结果表 + 性能图组", "第5章", "T3/F4/T6", "已支撑", "thesis_r4 + realworld_r4_homefs + W4"),
        (
            "收益边界",
            "边界趋势图 + 联合 sweep",
            "第5/6章",
            "F5/X8/T6",
            "已支撑",
            f"bpv1_full_after_off_fix_20260415 working-set 轴 + LT2 stage-length runs + paper_f5_syncfreq_v2/v3 同步频率轴 + {fluctuation_run_id} backend fluctuation 轴 + X8_workingset_sync_heatmap.csv + x8_workingset_sync_heatmap.svg",
        ),
    ]


def copy_file(src: pathlib.Path, dst: pathlib.Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)


def write_mermaid_figure(path: pathlib.Path, title: str, source: str) -> None:
    text = "\n".join(
        [
            f"# {strip_figure_prefix(title)}",
            "",
            "```mermaid",
            source.strip(),
            "```",
            "",
        ]
    )
    write_text(path, text)


def generate_f123_sources(output_dir: pathlib.Path) -> List[str]:
    figures_dir = output_dir / "figures"
    f1 = """
flowchart LR
    App[Legacy App / CFITSIO / POSIX caller] -->|LD_PRELOAD| Shim[tachyon_shim]
    Shim -->|intercepted path| Shm[POSIX shared memory data plane]
    Shim -->|non-intercept path| Host[host libc / kernel VFS]
    Shm --> Worker[tachyon_worker]
    Worker --> S3[(S3-compatible object store)]
    Recover[tachyon_recover] --> Shm
    Recover --> S3
"""
    f2 = """
sequenceDiagram
    participant App
    participant Shim as tachyon_shim
    participant Meta as FileMeta
    participant RB as SharedRingBuffer
    participant Worker as tachyon_worker

    App->>Shim: write()/fsync()/fclose()
    Shim->>Meta: locate or allocate pages
    Shim->>Meta: update write_epoch and file size
    Shim->>RB: push WRITE_PAGE / FSYNC / FILE_CLOSE
    Worker->>RB: pop event
    Worker->>Worker: stage extents and upload
    Worker->>Meta: advance sync_ack_seq / publish manifest
    Shim-->>App: return success or errno
"""
    f3 = """
flowchart LR
    Crash[owner lost or stale] --> Detect[recover inspects owner tuple]
    Detect --> Session[decide takeover and keep old session_id until recovery finishes]
    Session --> Sweep[recover orphan pages and anchor to latest committed object state]
    Sweep --> Restart[new worker starts]
    Restart --> Rotate[session_id changes on restart-ready]
    Rotate --> Ready[state returns to READY]
"""
    mapping = [
        ("f1_system_architecture.md", "F1 系统总体架构图", f1),
        ("f2_write_path_sequence.md", "F2 写路径时序图", f2),
        ("f3_recovery_flow.md", "F3 恢复流程图", f3),
    ]
    written: List[str] = []
    for filename, title, source in mapping:
        path = figures_dir / filename
        write_mermaid_figure(path, title, source)
        written.append(relpath(path))
    return written


def generate_f6_f13_sources(output_dir: pathlib.Path) -> List[str]:
    figures_dir = output_dir / "figures"
    mapping = [
        (
            "f6_research_problem_scope.md",
            "研究问题落点图",
            """
flowchart LR
    A[对象存储后端\\n低成本 扩展性 强] --> Q[研究问题\\n如何让对象后端承接\\n阶段同步型遗留文件工作负载]
    B[遗留文件型应用\\nCFITSIO POSIX 调用 依赖文件接口] --> Q
    C[阶段同步型工作负载\\n阶段内反复改写\\n阶段边界确认\\n阶段后文件级校验] --> Q
    Q --> D[目标\\n不伪装成块设备\\n而是在最小语义契约下\\n实现可运行 可确认 可恢复]
""",
        ),
        (
            "f7_three_layer_tension.md",
            "三层矛盾统一图",
            """
flowchart TD
    I[接口层矛盾\\n应用期待 open read write seek fsync close\\n对象后端只提供 object API]
    S[语义层矛盾\\n应用期待局部改写与阶段确认\\n对象后端更偏向整对象与不可变发布]
    R[恢复层矛盾\\n应用期待崩溃后回到最近已确认版本\\n对象后端存在上传中间态和异步落后]
    I --> C[最小语义契约]
    S --> C
    R --> C
    C --> P[前端接纳语义]
    C --> B[阶段确认语义]
    C --> K[已确认版本安全]
""",
        ),
        (
            "f8_stage_synchronous_timeline.md",
            "阶段同步型工作负载时间线图",
            """
sequenceDiagram
    participant App as 应用
    participant Shim as tachyon_shim
    participant Worker as tachyon_worker
    participant Store as 对象后端

    rect rgb(245,245,245)
    Note over App,Store: 阶段 N：持续修改
    App->>Shim: open / write / seek / read
    Shim-->>App: 前端接纳成立
    Shim->>Worker: WRITE_PAGE 事件持续发布
    Worker->>Store: 后台异步上传与发布
    end

    rect rgb(255,248,235)
    Note over App,Store: 阶段边界：确认锚点
    App->>Shim: fsync / close
    Shim->>Worker: FSYNC / FILE_CLOSE
    Worker->>Store: 收敛未完成上传
    Worker-->>Shim: sync_ack_seq 推进
    Shim-->>App: 阶段确认返回
    end

    rect rgb(245,255,245)
    Note over App,Store: 阶段后：结果可校验
    App->>Shim: 下一阶段继续读写
    App->>App: 文件级校验 / 下游消费
    end
""",
        ),
        (
            "f9_minimal_contract_layers.md",
            "最小语义契约层级图",
            """
flowchart TD
    A[前端接纳语义\\nwrite 返回前 数据已进入受管状态\\n不会把成功仅建立在网络完成之上]
    B[阶段确认语义\\nsync_request_seq / sync_ack_seq\\n把阶段边界变成可判定确认点]
    C[已确认版本安全\\n故障或恢复之后\\n回到最近已确认版本]
    A --> B --> C
""",
        ),
        (
            "f10_state_transition.md",
            "状态转移图",
            """
stateDiagram-v2
    [*] --> 前端受管: write 被接纳
    前端受管 --> 待写回: WRITE_PAGE 入事件环
    待写回 --> 已写回: 后台完成对象上传/发布准备
    已写回 --> 已确认: sync_ack_seq 推进
    已确认 --> 前端受管: 下一阶段继续改写
    前端受管 --> [*]: 文件释放或删除
""",
        ),
        (
            "f11_confirmation_boundary.md",
            "确认边界推进图",
            """
sequenceDiagram
    participant App as 应用
    participant Shim as shim
    participant Meta as FileMeta
    participant Ring as 事件环
    participant Worker as worker

    App->>Shim: fsync()
    Shim->>Meta: sync_request_seq += 1
    Shim->>Ring: push(meta_offset, req_seq)
    Worker->>Ring: pop(FSYNC)
    Worker->>Worker: 完成当前阶段收敛
    Worker->>Meta: sync_ack_seq = req_seq
    Worker->>Meta: sync_ack_errno = 0
    Shim->>Meta: poll ack 序列
    Meta-->>Shim: ack_seq >= req_seq
    Shim-->>App: barrier 确认成立
""",
        ),
        (
            "f12_module_observability_map.md",
            "模块—数据结构—可观测量映射图",
            """
flowchart LR
    subgraph M[运行模块]
        Shim[shim]
        Worker[worker]
        Recover[recover]
    end

    subgraph D[核心数据结构]
        FM[FileMeta\\nsync_request_seq\\nsync_ack_seq\\nwrite_epoch]
        SB[SuperBlock\\npage pool\\nbackpressure gate\\nowner tuple]
        MVH[ManifestVisibleHead\\ngeneration\\nvisible extents]
        BL[BackendBudgetLedger\\nvisible retired orphan]
    end

    subgraph O[可观测量]
        Obs1[sync gap\\nack errno\\nwrite/commit lag]
        Obs2[dirty pages\\nqueue depth\\nbackpressure state]
        Obs3[recovery state\\nsession_id\\nREADY / SYNCING]
    end

    Shim --> FM
    Shim --> SB
    Worker --> MVH
    Worker --> BL
    Worker --> SB
    Recover --> SB
    Recover --> FM

    FM --> Obs1
    MVH --> Obs1
    SB --> Obs2
    BL --> Obs2
    SB --> Obs3
    FM --> Obs3
""",
        ),
        (
            "f13_observation_pipeline.md",
            "实验观测框架图",
            """
flowchart LR
    W[workload / benchmark / longtest] --> R[运行时产物\\npool_timeseries\\nmechanism_timeseries\\ntail_latency\\nphase snapshots]
    R --> P[解析与汇总\\nbuild_paper_supplement_bundle.py]
    P --> T[表\\nT1-T6 / D2 / D4]
    P --> F[图\\nF1-F5 + 新增补图]
    P --> I[索引\\nbundle_index / data_index / D1]
    R --> A[review 审计文档\\nartifact dictionary / runtime audit]
""",
        ),
    ]
    written: List[str] = []
    for filename, title, source in mapping:
        path = figures_dir / filename
        write_mermaid_figure(path, title, source)
        written.append(relpath(path))
    return written


def generate_f4_figures(output_dir: pathlib.Path, thesis_dir: pathlib.Path, realworld_dir: pathlib.Path) -> List[str]:
    thesis_data = load_json(thesis_dir / "aggregate_summary.json")
    realworld_data = load_json(realworld_dir / "aggregate_summary.json")

    def svg_bar_chart(title: str, x_labels: Sequence[str], values: Sequence[float], y_label: str, colors: Sequence[str]) -> str:
        clean_title = strip_figure_prefix(title)
        width = 960
        height = 420
        margin_l = 70
        margin_r = 20
        margin_t = 40
        margin_b = 120
        plot_w = width - margin_l - margin_r
        plot_h = height - margin_t - margin_b
        vmax = max(values) if values else 1.0
        if vmax <= 0:
            vmax = 1.0
        lines = [
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
            '<rect width="100%" height="100%" fill="#fffdf8"/>',
            f'<text x="{width/2:.1f}" y="24" text-anchor="middle" font-size="20" font-family="{TITLE_FONT_FAMILY}">{clean_title}</text>',
            f'<text x="18" y="{margin_t + plot_h/2:.1f}" transform="rotate(-90 18 {margin_t + plot_h/2:.1f})" text-anchor="middle" font-size="14" font-family="{BODY_FONT_FAMILY}">{y_label}</text>',
        ]
        for tick in range(6):
            yv = vmax * tick / 5.0
            y = margin_t + plot_h - plot_h * tick / 5.0
            lines.append(f'<line x1="{margin_l}" y1="{y:.1f}" x2="{margin_l + plot_w}" y2="{y:.1f}" stroke="#e8e1d8" stroke-width="1"/>')
            lines.append(f'<text x="{margin_l - 8}" y="{y + 4:.1f}" text-anchor="end" font-size="11" font-family="{BODY_FONT_FAMILY}">{yv:.1f}</text>')
        n = len(values)
        bar_w = max(18.0, plot_w / max(1, n) * 0.65)
        step = plot_w / max(1, n)
        for i, (label, value, color) in enumerate(zip(x_labels, values, colors)):
            cx = margin_l + step * (i + 0.5)
            bh = 0 if vmax == 0 else (value / vmax) * plot_h
            x = cx - bar_w / 2
            y = margin_t + plot_h - bh
            lines.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{bar_w:.1f}" height="{bh:.1f}" fill="{color}" stroke="#6b5b4d" stroke-width="0.5"/>')
            lines.append(f'<text x="{cx:.1f}" y="{y - 6:.1f}" text-anchor="middle" font-size="11" font-family="{BODY_FONT_FAMILY}">{value:.2f}</text>')
            lines.append(f'<text x="{cx:.1f}" y="{margin_t + plot_h + 18:.1f}" transform="rotate(35 {cx:.1f} {margin_t + plot_h + 18:.1f})" text-anchor="start" font-size="11" font-family="{BODY_FONT_FAMILY}">{label}</text>')
        lines.append("</svg>")
        return "\n".join(lines) + "\n"

    figures_dir = output_dir / "figures"
    figures_dir.mkdir(parents=True, exist_ok=True)
    written: List[str] = []

    thesis_labels: List[str] = []
    thesis_elapsed: List[float] = []
    thesis_colors: List[str] = []
    color_map = {"native_posix": "#5b8ff9", "shm_only": "#61dDAa", "tachyon": "#f6bd16"}
    for group in thesis_data["groups"]:
        thesis_labels.append(f"{group['workload']}:{group['backend']}")
        thesis_elapsed.append(float(group["metrics"]["elapsed_seconds"]["mean"]))
        thesis_colors.append(color_map.get(group["backend"], "#999999"))
    thesis_svg = svg_bar_chart("F4-1 Thesis 总完成时间", thesis_labels, thesis_elapsed, "seconds", thesis_colors)
    thesis_path = figures_dir / "f4_thesis_elapsed.svg"
    write_text(thesis_path, thesis_svg)
    written.append(relpath(thesis_path))

    rw_labels: List[str] = []
    rw_tp: List[float] = []
    rw_colors: List[str] = []
    for group in realworld_data["groups"]:
        if "throughput_mib_per_s" not in group["metrics"]:
            continue
        rw_labels.append(group["backend"])
        rw_tp.append(float(group["metrics"]["throughput_mib_per_s"]["mean"]))
        rw_colors.append(color_map.get(group["backend"], "#999999"))
    rw_svg = svg_bar_chart("F4-2 Real-World 吞吐", rw_labels, rw_tp, "MiB/s", rw_colors)
    rw_path = figures_dir / "f4_realworld_throughput.svg"
    write_text(rw_path, rw_svg)
    written.append(relpath(rw_path))

    latency_labels: List[str] = []
    latency_values: List[float] = []
    latency_colors: List[str] = []
    for group in realworld_data["groups"]:
        if "write_p95_latency_us" not in group["metrics"]:
            continue
        latency_labels.append(group["backend"])
        latency_values.append(float(group["metrics"]["write_p95_latency_us"]["mean"]))
        latency_colors.append(color_map.get(group["backend"], "#999999"))
    lat_svg = svg_bar_chart("F4-3 Real-World 写 p95 延迟", latency_labels, latency_values, "us", latency_colors)
    lat_path = figures_dir / "f4_realworld_write_p95.svg"
    write_text(lat_path, lat_svg)
    written.append(relpath(lat_path))

    sync_labels: List[str] = []
    sync_values: List[float] = []
    sync_colors: List[str] = []
    for group in realworld_data["groups"]:
        if "sync_wait_seconds" not in group["metrics"]:
            continue
        sync_labels.append(group["backend"])
        sync_values.append(float(group["metrics"]["sync_wait_seconds"]["mean"]))
        sync_colors.append(color_map.get(group["backend"], "#999999"))
    sync_svg = svg_bar_chart("F4-4 Real-World 同步等待", sync_labels, sync_values, "seconds", sync_colors)
    sync_path = figures_dir / "f4_realworld_sync_wait.svg"
    write_text(sync_path, sync_svg)
    written.append(relpath(sync_path))
    return written


def svg_line_chart(title: str,
                   series: Dict[str, List[Tuple[float, float]]],
                   y_label: str,
                   x_label: str,
                   colors: Optional[Dict[str, str]] = None) -> str:
    clean_title = strip_figure_prefix(title)
    width = 960
    height = 420
    margin_l = 70
    margin_r = 20
    margin_t = 40
    margin_b = 70
    plot_w = width - margin_l - margin_r
    plot_h = height - margin_t - margin_b
    all_x = [x for values in series.values() for x, _ in values] or [0.0]
    all_y = [y for values in series.values() for _, y in values] or [1.0]
    min_x, max_x = min(all_x), max(all_x)
    min_y, max_y = min(all_y), max(all_y)
    if max_x == min_x:
        max_x += 1.0
    if max_y == min_y:
        max_y += 1.0
    palette = colors or {"auto": "#0f766e", "off": "#b45309", "lt2": "#1d4ed8"}
    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#fffdf8"/>',
        f'<text x="{width/2:.1f}" y="24" text-anchor="middle" font-size="20" font-family="{TITLE_FONT_FAMILY}">{clean_title}</text>',
        f'<text x="18" y="{margin_t + plot_h/2:.1f}" transform="rotate(-90 18 {margin_t + plot_h/2:.1f})" text-anchor="middle" font-size="14" font-family="{BODY_FONT_FAMILY}">{y_label}</text>',
        f'<text x="{margin_l + plot_w/2:.1f}" y="{height - 18}" text-anchor="middle" font-size="14" font-family="{BODY_FONT_FAMILY}">{x_label}</text>',
    ]
    for tick in range(6):
        yv = min_y + (max_y - min_y) * tick / 5.0
        y = margin_t + plot_h - plot_h * tick / 5.0
        lines.append(f'<line x1="{margin_l}" y1="{y:.1f}" x2="{margin_l + plot_w}" y2="{y:.1f}" stroke="#e8e1d8" stroke-width="1"/>')
        lines.append(f'<text x="{margin_l - 8}" y="{y + 4:.1f}" text-anchor="end" font-size="11" font-family="{BODY_FONT_FAMILY}">{yv:.1f}</text>')
    for tick in range(5):
        xv = min_x + (max_x - min_x) * tick / 4.0
        x = margin_l + plot_w * tick / 4.0
        lines.append(f'<line x1="{x:.1f}" y1="{margin_t}" x2="{x:.1f}" y2="{margin_t + plot_h}" stroke="#f0ebe2" stroke-width="1"/>')
        lines.append(f'<text x="{x:.1f}" y="{margin_t + plot_h + 18:.1f}" text-anchor="middle" font-size="11" font-family="{BODY_FONT_FAMILY}">{xv:.0f}</text>')
    legend_y = margin_t + 16
    legend_x = margin_l + 8
    for idx, (name, points) in enumerate(sorted(series.items())):
        if not points:
            continue
        color = palette.get(name, "#666666")
        path_cmd = []
        for px, py in points:
            x = margin_l + ((px - min_x) / (max_x - min_x)) * plot_w
            y = margin_t + plot_h - ((py - min_y) / (max_y - min_y)) * plot_h
            path_cmd.append(f"{'M' if not path_cmd else 'L'} {x:.1f} {y:.1f}")
            lines.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3.5" fill="{color}"/>')
        lines.append(f'<path d="{" ".join(path_cmd)}" fill="none" stroke="{color}" stroke-width="2"/>')
        lx = legend_x + idx * 160
        lines.append(f'<line x1="{lx}" y1="{legend_y}" x2="{lx + 20}" y2="{legend_y}" stroke="{color}" stroke-width="2"/>')
        lines.append(f'<text x="{lx + 26}" y="{legend_y + 4}" font-size="12" font-family="{BODY_FONT_FAMILY}">{name}</text>')
    lines.append("</svg>")
    return "\n".join(lines) + "\n"


def svg_escape(text: Any) -> str:
    return (
        str(text)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def build_runtime_color_palette() -> Dict[str, str]:
    return {
        "completed_ops": "#0f766e",
        "rows_completed[source]": "#0f766e",
        "rows_completed[transform]": "#1d4ed8",
        "write_p99_us": "#b45309",
        "read_p99_us": "#7c3aed",
        "fsync_p99_us": "#dc2626",
        "row_duration_us": "#b45309",
        "free_pages": "#0f766e",
        "dirty_pages": "#dc2626",
        "pinned_pages": "#7c3aed",
        "sync_gap": "#1d4ed8",
        "commit_lag": "#9333ea",
        "mpu_queue_pending": "#b45309",
        "mpu_queue_inflight": "#ea580c",
        "event_read_miss_total": "#475569",
        "sync_request_seq": "#0f766e",
        "sync_ack_seq": "#1d4ed8",
        "max_write_epoch": "#0f766e",
        "max_committed_epoch": "#1d4ed8",
        "recover_duration_sec": "#0f766e",
        "verify_duration_sec": "#b45309",
        "restart_ready_duration_sec": "#1d4ed8",
        "total_duration_sec": "#7c3aed",
    }


def normalize_series_points(series: Dict[str, List[Tuple[float, float]]]) -> Dict[str, List[Tuple[float, float]]]:
    normalized: Dict[str, List[Tuple[float, float]]] = {}
    for name, points in series.items():
        cleaned = sorted((float(x), float(y)) for x, y in points)
        if cleaned:
            normalized[name] = cleaned
    return normalized


def svg_panel_line_figure(
    title: str,
    panels: Sequence[Tuple[str, Dict[str, List[Tuple[float, float]]]]],
    *,
    x_label: str = "时间 (s)",
    markers: Optional[Sequence[Tuple[float, str, str]]] = None,
    colors: Optional[Dict[str, str]] = None,
) -> str:
    cleaned_panels = [(label, normalize_series_points(series)) for label, series in panels if normalize_series_points(series)]
    if not cleaned_panels:
        return ""
    width = 1080
    panel_height = 180
    panel_gap = 56
    margin_l = 78
    margin_r = 24
    margin_t = 72
    margin_b = 48
    plot_w = width - margin_l - margin_r
    plot_h = panel_height
    height = margin_t + len(cleaned_panels) * (panel_height + panel_gap) - panel_gap + margin_b
    palette = build_runtime_color_palette()
    if colors:
        palette.update(colors)
    all_x = [x for _, series in cleaned_panels for points in series.values() for x, _ in points] or [0.0, 1.0]
    min_x = min(all_x)
    max_x = max(all_x)
    if max_x <= min_x:
        max_x = min_x + 1.0
    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#fffdf8"/>',
        f'<text x="{width/2:.1f}" y="34" text-anchor="middle" font-size="24" font-family="{TITLE_FONT_FAMILY}">{svg_escape(title)}</text>',
    ]
    for panel_idx, (panel_label, panel_series) in enumerate(cleaned_panels):
        panel_top = margin_t + panel_idx * (panel_height + panel_gap)
        panel_bottom = panel_top + plot_h
        panel_y = [y for points in panel_series.values() for _, y in points] or [0.0, 1.0]
        min_y = min(panel_y)
        max_y = max(panel_y)
        if max_y <= min_y:
            max_y = min_y + 1.0
        lines.append(f'<text x="{margin_l}" y="{panel_top - 18}" font-size="16" font-family="{BODY_FONT_FAMILY}">{svg_escape(panel_label)}</text>')
        for tick in range(6):
            y_value = min_y + (max_y - min_y) * tick / 5.0
            y = panel_bottom - plot_h * tick / 5.0
            lines.append(f'<line x1="{margin_l}" y1="{y:.1f}" x2="{margin_l + plot_w}" y2="{y:.1f}" stroke="#e8e1d8" stroke-width="1"/>')
            lines.append(
                f'<text x="{margin_l - 8}" y="{y + 4:.1f}" text-anchor="end" font-size="11" font-family="{BODY_FONT_FAMILY}">{svg_escape(f"{y_value:.1f}")}</text>'
            )
        for tick in range(5):
            x_value = min_x + (max_x - min_x) * tick / 4.0
            x = margin_l + plot_w * tick / 4.0
            lines.append(f'<line x1="{x:.1f}" y1="{panel_top}" x2="{x:.1f}" y2="{panel_bottom}" stroke="#f0ebe2" stroke-width="1"/>')
            lines.append(
                f'<text x="{x:.1f}" y="{panel_bottom + 18:.1f}" text-anchor="middle" font-size="11" font-family="{BODY_FONT_FAMILY}">{svg_escape(f"{x_value:.2f}")}</text>'
            )
        if markers:
            for marker_x, marker_label, marker_color in markers:
                x = margin_l + ((marker_x - min_x) / (max_x - min_x)) * plot_w
                lines.append(f'<line x1="{x:.1f}" y1="{panel_top}" x2="{x:.1f}" y2="{panel_bottom}" stroke="{marker_color}" stroke-dasharray="4 4" stroke-width="1.5"/>')
                lines.append(
                    f'<text x="{x + 4:.1f}" y="{panel_top + 14:.1f}" font-size="10" font-family="{BODY_FONT_FAMILY}" fill="{marker_color}">{svg_escape(marker_label)}</text>'
                )
        legend_x = margin_l + 8
        legend_y = panel_top + 18
        for series_idx, (series_name, points) in enumerate(panel_series.items()):
            color = palette.get(series_name, "#666666")
            path_cmd: List[str] = []
            for px, py in points:
                x = margin_l + ((px - min_x) / (max_x - min_x)) * plot_w
                y = panel_bottom - ((py - min_y) / (max_y - min_y)) * plot_h
                path_cmd.append(f"{'M' if not path_cmd else 'L'} {x:.1f} {y:.1f}")
                lines.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="2.8" fill="{color}"/>')
            lines.append(f'<path d="{" ".join(path_cmd)}" fill="none" stroke="{color}" stroke-width="2"/>')
            lx = legend_x + series_idx * 165
            lines.append(f'<line x1="{lx}" y1="{legend_y}" x2="{lx + 20}" y2="{legend_y}" stroke="{color}" stroke-width="2"/>')
            lines.append(f'<text x="{lx + 26}" y="{legend_y + 4}" font-size="11" font-family="{BODY_FONT_FAMILY}">{svg_escape(series_name)}</text>')
    lines.append(
        f'<text x="{width/2:.1f}" y="{height - 14:.1f}" text-anchor="middle" font-size="13" font-family="{BODY_FONT_FAMILY}">{svg_escape(x_label)}</text>'
    )
    lines.append("</svg>")
    return "\n".join(lines) + "\n"


def svg_simple_bar_chart(title: str, rows: Sequence[Tuple[str, float]], *, y_label: str) -> str:
    filtered = [(label, float(value)) for label, value in rows if value is not None]
    if not filtered:
        return ""
    width = 980
    height = 420
    margin_l = 72
    margin_r = 24
    margin_t = 72
    margin_b = 90
    plot_w = width - margin_l - margin_r
    plot_h = height - margin_t - margin_b
    max_y = max(value for _, value in filtered)
    if max_y <= 0:
        max_y = 1.0
    bar_w = plot_w / max(len(filtered) * 1.8, 1)
    gap = bar_w * 0.8
    colors = ["#0f766e", "#1d4ed8", "#b45309", "#7c3aed", "#dc2626", "#475569"]
    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#fffdf8"/>',
        f'<text x="{width/2:.1f}" y="34" text-anchor="middle" font-size="24" font-family="{TITLE_FONT_FAMILY}">{svg_escape(title)}</text>',
        f'<text x="22" y="{margin_t + plot_h/2:.1f}" transform="rotate(-90 22 {margin_t + plot_h/2:.1f})" text-anchor="middle" font-size="13" font-family="{BODY_FONT_FAMILY}">{svg_escape(y_label)}</text>',
    ]
    for tick in range(6):
        y_value = max_y * tick / 5.0
        y = margin_t + plot_h - plot_h * tick / 5.0
        lines.append(f'<line x1="{margin_l}" y1="{y:.1f}" x2="{margin_l + plot_w}" y2="{y:.1f}" stroke="#e8e1d8" stroke-width="1"/>')
        lines.append(
            f'<text x="{margin_l - 8}" y="{y + 4:.1f}" text-anchor="end" font-size="11" font-family="{BODY_FONT_FAMILY}">{svg_escape(f"{y_value:.2f}")}</text>'
        )
    for idx, (label, value) in enumerate(filtered):
        x = margin_l + gap / 2 + idx * (bar_w + gap)
        h = (value / max_y) * plot_h
        y = margin_t + plot_h - h
        color = colors[idx % len(colors)]
        lines.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{bar_w:.1f}" height="{h:.1f}" rx="4" fill="{color}"/>')
        lines.append(
            f'<text x="{x + bar_w/2:.1f}" y="{margin_t + plot_h + 20:.1f}" text-anchor="middle" font-size="11" font-family="{BODY_FONT_FAMILY}">{svg_escape(label)}</text>'
        )
        lines.append(
            f'<text x="{x + bar_w/2:.1f}" y="{y - 6:.1f}" text-anchor="middle" font-size="11" font-family="{BODY_FONT_FAMILY}">{svg_escape(f"{value:.2f}")}</text>'
        )
    lines.append("</svg>")
    return "\n".join(lines) + "\n"


def svg_event_timeline(
    title: str,
    events: Sequence[Dict[str, Any]],
    *,
    subtitle: str = "",
) -> str:
    filtered = [row for row in events if optional_float(row.get("ts_since_start_sec")) is not None]
    if not filtered:
        return ""
    width = 1120
    height = 300
    margin_l = 88
    margin_r = 28
    margin_t = 76
    margin_b = 110
    plot_w = width - margin_l - margin_r
    axis_y = 170
    min_x = min(optional_float(row.get("ts_since_start_sec")) or 0.0 for row in filtered)
    max_x = max(optional_float(row.get("ts_since_start_sec")) or 0.0 for row in filtered)
    if max_x <= min_x:
        max_x = min_x + 1.0
    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#fffdf8"/>',
        f'<text x="{width/2:.1f}" y="34" text-anchor="middle" font-size="24" font-family="{TITLE_FONT_FAMILY}">{svg_escape(title)}</text>',
    ]
    if subtitle:
        lines.append(f'<text x="{width/2:.1f}" y="56" text-anchor="middle" font-size="12" font-family="{BODY_FONT_FAMILY}" fill="#475569">{svg_escape(subtitle)}</text>')
    lines.append(f'<line x1="{margin_l}" y1="{axis_y}" x2="{margin_l + plot_w}" y2="{axis_y}" stroke="#475569" stroke-width="2"/>')
    for tick in range(6):
        x_value = min_x + (max_x - min_x) * tick / 5.0
        x = margin_l + plot_w * tick / 5.0
        lines.append(f'<line x1="{x:.1f}" y1="{axis_y - 6}" x2="{x:.1f}" y2="{axis_y + 6}" stroke="#475569" stroke-width="1"/>')
        lines.append(f'<text x="{x:.1f}" y="{axis_y + 24:.1f}" text-anchor="middle" font-size="11" font-family="{BODY_FONT_FAMILY}">{svg_escape(f"{x_value:.2f}")}</text>')
    for idx, row in enumerate(filtered):
        x_value = optional_float(row.get("ts_since_start_sec")) or 0.0
        x = margin_l + ((x_value - min_x) / (max_x - min_x)) * plot_w
        color = "#b45309" if "fault" in str(row.get("event") or "") else "#1d4ed8"
        if "recover" in str(row.get("event") or ""):
            color = "#0f766e"
        lines.append(f'<line x1="{x:.1f}" y1="{axis_y}" x2="{x:.1f}" y2="{margin_t + 18}" stroke="{color}" stroke-width="1.6"/>')
        lines.append(f'<circle cx="{x:.1f}" cy="{axis_y:.1f}" r="4.5" fill="{color}"/>')
        label_y = margin_t + 22 + (idx % 2) * 32
        lines.append(f'<text x="{x + 4:.1f}" y="{label_y:.1f}" font-size="11" font-family="{BODY_FONT_FAMILY}" fill="{color}">{svg_escape(str(row.get("event") or ""))}</text>')
        annotation = str(row.get("annotation") or "").strip()
        if annotation:
            lines.append(f'<text x="{x + 4:.1f}" y="{label_y + 14:.1f}" font-size="10" font-family="{BODY_FONT_FAMILY}" fill="#475569">{svg_escape(annotation)}</text>')
    lines.append(f'<text x="{width/2:.1f}" y="{height - 18:.1f}" text-anchor="middle" font-size="13" font-family="{BODY_FONT_FAMILY}">时间 (s)</text>')
    lines.append("</svg>")
    return "\n".join(lines) + "\n"


def svg_scatter_chart(
    title: str,
    rows: Sequence[Dict[str, Any]],
    *,
    x_key: str,
    y_key: str,
    x_label: str,
    y_label: str,
    label_key: str = "point_label",
    color_key: str = "color",
) -> str:
    points: List[Dict[str, Any]] = []
    for row in rows:
        x_value = optional_float(row.get(x_key))
        y_value = optional_float(row.get(y_key))
        if x_value is None or y_value is None:
            continue
        points.append(
            {
                "x": x_value,
                "y": y_value,
                "label": str(row.get(label_key) or ""),
                "color": str(row.get(color_key) or "#0f766e"),
            }
        )
    if not points:
        return ""
    width = 1040
    height = 480
    margin_l = 82
    margin_r = 28
    margin_t = 68
    margin_b = 92
    plot_w = width - margin_l - margin_r
    plot_h = height - margin_t - margin_b
    min_x = min(point["x"] for point in points)
    max_x = max(point["x"] for point in points)
    min_y = min(point["y"] for point in points)
    max_y = max(point["y"] for point in points)
    if max_x <= min_x:
        max_x = min_x + 1.0
    if max_y <= min_y:
        max_y = min_y + 1.0
    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#fffdf8"/>',
        f'<text x="{width/2:.1f}" y="34" text-anchor="middle" font-size="24" font-family="{TITLE_FONT_FAMILY}">{svg_escape(title)}</text>',
        f'<text x="24" y="{margin_t + plot_h/2:.1f}" transform="rotate(-90 24 {margin_t + plot_h/2:.1f})" text-anchor="middle" font-size="13" font-family="{BODY_FONT_FAMILY}">{svg_escape(y_label)}</text>',
        f'<text x="{margin_l + plot_w/2:.1f}" y="{height - 20:.1f}" text-anchor="middle" font-size="13" font-family="{BODY_FONT_FAMILY}">{svg_escape(x_label)}</text>',
    ]
    for tick in range(6):
        x_value = min_x + (max_x - min_x) * tick / 5.0
        x = margin_l + plot_w * tick / 5.0
        lines.append(f'<line x1="{x:.1f}" y1="{margin_t}" x2="{x:.1f}" y2="{margin_t + plot_h}" stroke="#f0ebe2" stroke-width="1"/>')
        lines.append(f'<text x="{x:.1f}" y="{margin_t + plot_h + 18:.1f}" text-anchor="middle" font-size="11" font-family="{BODY_FONT_FAMILY}">{svg_escape(f"{x_value:.2f}")}</text>')
    for tick in range(6):
        y_value = min_y + (max_y - min_y) * tick / 5.0
        y = margin_t + plot_h - plot_h * tick / 5.0
        lines.append(f'<line x1="{margin_l}" y1="{y:.1f}" x2="{margin_l + plot_w}" y2="{y:.1f}" stroke="#e8e1d8" stroke-width="1"/>')
        lines.append(f'<text x="{margin_l - 8}" y="{y + 4:.1f}" text-anchor="end" font-size="11" font-family="{BODY_FONT_FAMILY}">{svg_escape(f"{y_value:.2f}")}</text>')
    for idx, point in enumerate(points):
        x = margin_l + ((point["x"] - min_x) / (max_x - min_x)) * plot_w
        y = margin_t + plot_h - ((point["y"] - min_y) / (max_y - min_y)) * plot_h
        color = point["color"]
        lines.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="5.5" fill="{color}" fill-opacity="0.9"/>')
        if point["label"]:
            dy = -9 if idx % 2 == 0 else 15
            lines.append(f'<text x="{x + 6:.1f}" y="{y + dy:.1f}" font-size="10" font-family="{BODY_FONT_FAMILY}" fill="{color}">{svg_escape(point["label"])}</text>')
    lines.append("</svg>")
    return "\n".join(lines) + "\n"


def resolve_runtime_manifest_run_dirs(run_dirs: Sequence[pathlib.Path]) -> List[pathlib.Path]:
    seen: set[pathlib.Path] = set()
    resolved: List[pathlib.Path] = []
    for run_dir in run_dirs:
        candidate = run_dir.resolve()
        manifest = candidate / RUNTIME_TELEMETRY_MANIFEST_NAME
        if not manifest.is_file():
            continue
        if candidate in seen:
            continue
        seen.add(candidate)
        resolved.append(candidate)
    return resolved


def discover_latest_child_dir_with_file(search_root: pathlib.Path, filename: str) -> Optional[pathlib.Path]:
    if not search_root.is_dir():
        return None
    candidates = sorted(search_root.glob(f"*/{filename}"), key=file_mtime, reverse=True)
    if not candidates:
        return None
    return candidates[0].parent.resolve()


def load_runtime_telemetry_manifest(run_dir: pathlib.Path) -> List[Dict[str, Any]]:
    manifest_path = run_dir / RUNTIME_TELEMETRY_MANIFEST_NAME
    if not manifest_path.is_file():
        return []
    payload = load_json(manifest_path)
    if not isinstance(payload, dict):
        return []
    entries = payload.get("entries") or []
    normalized: List[Dict[str, Any]] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        item = dict(entry)
        item["_run_dir"] = str(run_dir.resolve())
        item["_manifest_path"] = str(manifest_path.resolve())
        normalized.append(item)
    return normalized


def select_runtime_manifest_entry(run_dirs: Sequence[pathlib.Path], workload: str) -> Optional[Dict[str, Any]]:
    candidates: List[Tuple[float, int, int, Dict[str, Any]]] = []
    for run_dir in run_dirs:
        for entry in load_runtime_telemetry_manifest(run_dir):
            if str(entry.get("backend") or "") != "tachyon":
                continue
            if str(entry.get("sample_kind") or "") != "measured":
                continue
            if str(entry.get("workload") or "") != workload:
                continue
            sample_sequence = optional_int(entry.get("sample_sequence")) or 999999
            sample_index = optional_int(entry.get("sample_index")) or 999999
            candidates.append((file_mtime(run_dir), sample_sequence, sample_index, entry))
    if not candidates:
        return None
    candidates.sort(key=lambda item: (-item[0], item[1], item[2]))
    return candidates[0][3]


def load_runtime_entry_frames(entry: Dict[str, Any]) -> Dict[str, Any]:
    run_dir = pathlib.Path(str(entry.get("_run_dir") or REPO_ROOT))
    application_path = resolve_artifact_path(entry.get("application_timeseries_csv"), base_dir=run_dir)
    pool_path = resolve_artifact_path(entry.get("pool_timeseries_csv"), base_dir=run_dir)
    mechanism_path = resolve_artifact_path(entry.get("mechanism_timeseries_csv"), base_dir=run_dir)
    return {
        "entry": entry,
        "run_dir": run_dir,
        "application_rows": safe_read_csv_rows(application_path),
        "pool_rows": safe_read_csv_rows(pool_path),
        "mechanism_rows": safe_read_csv_rows(mechanism_path),
        "application_path": application_path,
        "pool_path": pool_path,
        "mechanism_path": mechanism_path,
    }


def choose_primary_tracked_path(pool_rows: Sequence[Dict[str, str]]) -> str:
    if not pool_rows:
        return ""
    scores: Dict[str, float] = defaultdict(float)
    for row in pool_rows:
        tracked_path = str(row.get("tracked_path") or "").strip()
        if not tracked_path:
            continue
        scores[tracked_path] += 1.0
        if "/tachyon/" in tracked_path:
            scores[tracked_path] += 12.0
        if ".xform" in tracked_path:
            scores[tracked_path] += 6.0
        if row.get("sync_request_seq") not in ("", None):
            scores[tracked_path] += 8.0
        scores[tracked_path] += (optional_float(row.get("resident_pages")) or 0.0) / 16.0
        scores[tracked_path] += (
            optional_float(row.get("file_pending_remote_commit_pages")) or 0.0
        ) / 16.0
    if not scores:
        return ""
    return max(scores.items(), key=lambda item: item[1])[0]


def series_points(rows: Sequence[Dict[str, Any]], x_key: str, y_key: str, *, match: Optional[Dict[str, str]] = None) -> List[Tuple[float, float]]:
    points: List[Tuple[float, float]] = []
    for row in rows:
        if match:
            keep = True
            for key, expected in match.items():
                if str(row.get(key) or "") != expected:
                    keep = False
                    break
            if not keep:
                continue
        x_value = optional_float(row.get(x_key))
        y_value = optional_float(row.get(y_key))
        if x_value is None or y_value is None:
            continue
        points.append((x_value, y_value))
    return points


def marker_points_from_application_rows(application_rows: Sequence[Dict[str, str]]) -> List[Tuple[float, str, str]]:
    markers: List[Tuple[float, str, str]] = []
    marker_map = {
        "barrier_start": ("barrier start", "#b45309"),
        "barrier_end": ("barrier end", "#0f766e"),
        "phase_start": ("phase start", "#7c3aed"),
        "phase_end": ("phase end", "#9333ea"),
    }
    for row in application_rows:
        event_name = str(row.get("event") or "")
        if event_name not in marker_map:
            continue
        x_value = optional_float(row.get("ts_since_start_sec"))
        if x_value is None:
            continue
        label, color = marker_map[event_name]
        phase = str(row.get("phase") or row.get("stage") or "").strip()
        markers.append((x_value, f"{label} {phase}".strip(), color))
    return markers


def build_runtime_panels(entry: Dict[str, Any]) -> Dict[str, Any]:
    frames = load_runtime_entry_frames(entry)
    pool_rows = frames["pool_rows"]
    primary_path = choose_primary_tracked_path(pool_rows)
    primary_pool_rows = [row for row in pool_rows if str(row.get("tracked_path") or "").strip() == primary_path] if primary_path else list(pool_rows)
    application_rows = frames["application_rows"]
    mechanism_rows = frames["mechanism_rows"]

    application_panel: Dict[str, List[Tuple[float, float]]] = {}
    if any(row.get("completed_ops") not in ("", None) for row in application_rows):
        application_panel["completed_ops"] = series_points(application_rows, "ts_since_start_sec", "completed_ops")
    row_targets = sorted({str(row.get("target") or "").strip() for row in application_rows if str(row.get("target") or "").strip()})
    for target in row_targets:
        points = series_points(application_rows, "ts_since_start_sec", "rows_completed", match={"target": target})
        if points:
            application_panel["rows_completed[transform]" if target == "transform" else "rows_completed[source]"] = points

    latency_panel: Dict[str, List[Tuple[float, float]]] = {}
    for field_name, series_name in (
        ("write_p99_us", "write_p99_us"),
        ("read_p99_us", "read_p99_us"),
        ("fsync_p99_us", "fsync_p99_us"),
        ("duration_us", "row_duration_us"),
    ):
        points = series_points(application_rows, "ts_since_start_sec", field_name)
        if points:
            latency_panel[series_name] = points

    pool_panel: Dict[str, List[Tuple[float, float]]] = {}
    for field_name, series_name in (
        ("free_pages", "free_pages"),
        ("dirty_pages", "dirty_pages"),
        ("pinned_pages", "pinned_pages"),
    ):
        points = series_points(primary_pool_rows, "ts_since_start_sec", field_name)
        if points:
            pool_panel[series_name] = points

    control_panel: Dict[str, List[Tuple[float, float]]] = {}
    for field_name, series_name in (
        ("sync_gap", "sync_gap"),
        ("commit_lag", "commit_lag"),
        ("mpu_queue_pending", "mpu_queue_pending"),
        ("mpu_queue_inflight", "mpu_queue_inflight"),
        ("event_read_miss_total", "event_read_miss_total"),
    ):
        source_rows = primary_pool_rows if field_name in ("sync_gap", "commit_lag") else mechanism_rows
        points = series_points(source_rows, "ts_since_start_sec", field_name)
        if points:
            control_panel[series_name] = points

    return {
        "entry": entry,
        "run_dir": frames["run_dir"],
        "primary_tracked_path": primary_path,
        "application_rows": application_rows,
        "primary_pool_rows": primary_pool_rows,
        "mechanism_rows": mechanism_rows,
        "panels": [
            ("应用推进", application_panel),
            ("延迟 / 单步耗时", latency_panel),
            ("页池状态", pool_panel),
            ("同步 / 后台机制", control_panel),
        ],
        "markers": marker_points_from_application_rows(application_rows),
    }


def write_runtime_panel_csv(path: pathlib.Path, workload: str, panel_info: Dict[str, Any]) -> None:
    rows: List[Tuple[Any, ...]] = []
    source_run = relpath(panel_info["run_dir"])
    for panel_label, panel_series in panel_info["panels"]:
        for series_name, points in panel_series.items():
            for x_value, y_value in points:
                rows.append((workload, source_run, panel_label, series_name, x_value, y_value, ""))
    for x_value, label, color in panel_info["markers"]:
        rows.append((workload, source_run, "marker", label, x_value, "", color))
    write_csv(path, ("workload", "source_run", "panel", "series", "ts_since_start_sec", "value", "annotation"), rows)


def build_sync_sequence_rows(panel_info: Dict[str, Any]) -> List[Tuple[Any, ...]]:
    rows: List[Tuple[Any, ...]] = []
    for row in panel_info["primary_pool_rows"]:
        ts = optional_float(row.get("ts_since_start_sec"))
        request_seq = optional_int(row.get("sync_request_seq"))
        ack_seq = optional_int(row.get("sync_ack_seq"))
        sync_gap = optional_int(row.get("sync_gap"))
        if ts is None or request_seq is None or ack_seq is None:
            continue
        rows.append((ts, request_seq, ack_seq, sync_gap if sync_gap is not None else "", panel_info["primary_tracked_path"]))
    return rows


def build_epoch_progress_rows(panel_info: Dict[str, Any]) -> List[Tuple[Any, ...]]:
    rows: List[Tuple[Any, ...]] = []
    for row in panel_info["primary_pool_rows"]:
        ts = optional_float(row.get("ts_since_start_sec"))
        write_epoch = optional_int(row.get("max_write_epoch"))
        committed_epoch = optional_int(row.get("max_committed_epoch"))
        commit_lag = optional_int(row.get("commit_lag"))
        if ts is None or write_epoch is None or committed_epoch is None:
            continue
        rows.append((ts, write_epoch, committed_epoch, commit_lag if commit_lag is not None else "", panel_info["primary_tracked_path"]))
    return rows


def build_barrier_window_rows(panel_info: Dict[str, Any]) -> List[Tuple[Any, ...]]:
    start_ts: Optional[float] = None
    end_ts: Optional[float] = None
    for marker_ts, label, _ in panel_info["markers"]:
        if label.startswith("barrier start"):
            start_ts = marker_ts
        if label.startswith("barrier end"):
            end_ts = marker_ts
    if start_ts is None or end_ts is None:
        return []
    rows: List[Tuple[Any, ...]] = []
    for source_name, source_rows, series_names in (
        ("pool", panel_info["primary_pool_rows"], ("dirty_pages", "free_pages", "sync_gap")),
        ("mechanism", panel_info["mechanism_rows"], ("mpu_queue_pending", "mpu_queue_inflight")),
    ):
        for row in source_rows:
            ts = optional_float(row.get("ts_since_start_sec"))
            if ts is None or ts < start_ts or ts > end_ts:
                continue
            for series_name in series_names:
                value = optional_float(row.get(series_name))
                if value is None:
                    continue
                rows.append((source_name, series_name, ts, value, start_ts, end_ts))
    return rows


def summarize_request_mix(workload: str, panel_info: Dict[str, Any]) -> List[Tuple[Any, ...]]:
    mechanism_rows = panel_info["mechanism_rows"]
    if not mechanism_rows:
        return []
    upload_part_requests = max((optional_float(row.get("upload_part_requests")) or 0.0) for row in mechanism_rows)
    range_get_requests = max((optional_float(row.get("range_get_requests")) or 0.0) for row in mechanism_rows)
    range_get_bytes = max((optional_float(row.get("range_get_bytes")) or 0.0) for row in mechanism_rows)
    read_miss_total = max((optional_float(row.get("event_read_miss_total")) or 0.0) for row in mechanism_rows)
    return [
        (workload, "upload_part_requests", upload_part_requests),
        (workload, "range_get_requests", range_get_requests),
        (workload, "range_get_bytes_mib", range_get_bytes / (1024.0 * 1024.0)),
        (workload, "event_read_miss_total", read_miss_total),
    ]


def load_recovery_lifecycle(recovery_dir: pathlib.Path) -> Dict[str, Any]:
    result = safe_load_json(recovery_dir / "result.json")
    if not result:
        return {}
    lifecycle_events_path = pathlib.Path(str(result.get("lifecycle_events_file") or recovery_dir / "lifecycle_events.jsonl"))
    lifecycle_summary_path = pathlib.Path(str(result.get("lifecycle_summary_file") or recovery_dir / "lifecycle_summary.json"))
    events = safe_read_jsonl(lifecycle_events_path)
    summary = safe_load_json(lifecycle_summary_path)
    snapshots: Dict[str, Dict[str, Any]] = {}
    for item in result.get("phase_snapshots") or []:
        path_text = str(item.get("path") or "").strip()
        phase_name = str(item.get("phase") or "").strip()
        if not path_text or not phase_name:
            continue
        snapshot = safe_load_json(pathlib.Path(path_text))
        if snapshot:
            snapshots[phase_name] = snapshot
    target_file = str(result.get("target_file") or "").strip()
    fault_info = result.get("fault") or {}
    recover_info = result.get("recover") or {}
    worker_info = result.get("worker") or {}
    base_ts = None
    normalized_events: List[Dict[str, Any]] = []
    for event in events:
        ts = event.get("ts_monotonic_ns")
        if not isinstance(ts, int):
            continue
        if base_ts is None:
            base_ts = ts
        event_name = str(event.get("event") or "")
        phase_name = event_name[:-len("_snapshot")] if event_name.endswith("_snapshot") else ""
        snapshot = snapshots.get(phase_name) or {}
        tracked = select_fault_time_file(snapshot, target_file) if snapshot else {}
        pool = snapshot.get("pool") or {}
        owner = snapshot.get("owner") or {}
        sync_request_seq = tracked.get("sync_request_seq", "")
        sync_ack_seq = tracked.get("sync_ack_seq", "")
        max_write_epoch = tracked.get("max_write_epoch", "")
        max_committed_epoch = tracked.get("max_committed_epoch", "")
        sync_gap = ""
        if sync_request_seq not in ("", None) and sync_ack_seq not in ("", None):
            sync_gap = int(sync_request_seq) - int(sync_ack_seq)
        commit_lag = ""
        if max_write_epoch not in ("", None) and max_committed_epoch not in ("", None):
            commit_lag = int(max_write_epoch) - int(max_committed_epoch)
        error_detail = ""
        sync_ack_errno = tracked.get("sync_ack_errno", "")
        if sync_ack_errno not in ("", None, 0, "0"):
            error_detail = f"sync_ack_errno={sync_ack_errno}"
        if event_name.startswith("fault_apply"):
            error_detail = str(fault_info.get("detail") or error_detail)
        elif event_name == "recover_done":
            recover_result = str(recover_info.get("result") or "").strip()
            if recover_result and recover_result not in ("success", "expected_fault"):
                error_detail = recover_result
        elif event_name == "run_end" and str((result.get("final") or {}).get("result") or "").upper() == "FAIL":
            error_detail = first_non_empty(worker_info.get("error"), recover_info.get("result"), fault_info.get("detail"), error_detail)
        annotation_parts: List[str] = []
        if event_name.endswith("_snapshot"):
            annotation_parts.extend(
                part
                for part in (
                    f"state={str((snapshot.get('system_state') or {}).get('name') or '')}" if snapshot else "",
                    f"session={snapshot.get('session_id')}" if snapshot.get("session_id") not in ("", None) else "",
                    f"sync={sync_request_seq}/{sync_ack_seq}" if sync_request_seq not in ("", None) and sync_ack_seq not in ("", None) else "",
                    f"epoch={max_write_epoch}/{max_committed_epoch}" if max_write_epoch not in ("", None) and max_committed_epoch not in ("", None) else "",
                    f"dirty={tracked.get('dirty_pages')}" if tracked.get("dirty_pages") not in ("", None) else "",
                    f"orphans={pool.get('dirty_orphan_files')}" if pool.get("dirty_orphan_files") not in ("", None) else "",
                )
                if part
            )
        elif event_name.startswith("fault_apply"):
            annotation_parts.append("fault_applied")
        elif event_name == "restart_takeover_ready":
            annotation_parts.append("takeover_ready")
        elif event_name == "restart_ready":
            annotation_parts.append("worker_ready_again")
        annotation = " ".join(annotation_parts)
        normalized_events.append(
            {
                "event": event_name,
                "phase": str(event.get("phase") or ""),
                "ts_monotonic_ns": ts,
                "ts_since_start_sec": round((ts - base_ts) / 1_000_000_000.0, 6),
                "annotation": annotation,
                "event_category": (
                    "snapshot"
                    if event_name.endswith("_snapshot")
                    else "fault"
                    if "fault" in event_name
                    else "recover"
                    if "recover" in event_name
                    else "restart"
                    if "restart" in event_name
                    else "runtime"
                ),
                "error_detail": error_detail,
                "session_id": snapshot.get("session_id", ""),
                "system_state": str((snapshot.get("system_state") or {}).get("name") or ""),
                "dirty_orphan_files": pool.get("dirty_orphan_files", ""),
                "tracked_path": tracked.get("filename", ""),
                "sync_request_seq": sync_request_seq,
                "sync_ack_seq": sync_ack_seq,
                "sync_gap": sync_gap,
                "sync_ack_errno": sync_ack_errno,
                "resident_pages": tracked.get("resident_pages", ""),
                "dirty_pages": tracked.get("dirty_pages", ""),
                "pinned_pages": tracked.get("pinned_pages", ""),
                "max_write_epoch": max_write_epoch,
                "max_committed_epoch": max_committed_epoch,
                "commit_lag": commit_lag,
                "owner_status": owner.get("status", ""),
                "owner_heartbeat_age_ms": owner.get("heartbeat_age_ms", ""),
                "owner_takeover_eligible": owner.get("takeover_eligible", ""),
            }
        )
    return {
        "recovery_dir": recovery_dir,
        "result": result,
        "summary": summary,
        "events": normalized_events,
        "snapshots": snapshots,
        "lifecycle_events_path": lifecycle_events_path,
        "lifecycle_summary_path": lifecycle_summary_path,
    }


def select_ke6_runtime_lifecycle(ke6_dir: pathlib.Path) -> Optional[Tuple[str, Dict[str, Any], Dict[str, Any]]]:
    result = safe_load_json(ke6_dir / "result.json")
    if not result:
        return None
    preferred = (
        "runtime_netem_blackhole",
        "endpoint_unreachable",
        "bucket_invalid",
        "object_missing",
        "kill_write",
        "kill_barrier",
        "kill_close",
    )
    scenarios = [item for item in (result.get("scenarios") or []) if isinstance(item, dict)]
    scenarios.sort(key=lambda item: preferred.index(str(item.get("scenario") or "")) if str(item.get("scenario") or "") in preferred else len(preferred))
    for scenario in scenarios:
        if str(scenario.get("scenario_result") or "").upper() != "PASS":
            continue
        lifecycle_path = pathlib.Path(str(scenario.get("lifecycle_events_file") or "").strip())
        if not lifecycle_path.is_file():
            decision_file = pathlib.Path(str(scenario.get("decision_file") or "").strip())
            if decision_file.is_file():
                candidate = decision_file.parent / "lifecycle_events.jsonl"
                if candidate.is_file():
                    lifecycle_path = candidate
        if not lifecycle_path.is_file():
            continue
        scenario_dir = lifecycle_path.parent
        lifecycle = load_recovery_lifecycle(scenario_dir)
        if lifecycle:
            return str(scenario.get("scenario") or scenario_dir.name), scenario, lifecycle
    return None


def build_lifecycle_export_rows(lifecycle: Dict[str, Any]) -> List[Tuple[Any, ...]]:
    rows: List[Tuple[Any, ...]] = []
    for row in lifecycle.get("events") or []:
        rows.append(
            (
                row.get("event", ""),
                row.get("phase", ""),
                row.get("event_category", ""),
                row.get("ts_since_start_sec", ""),
                row.get("annotation", ""),
                row.get("error_detail", ""),
                row.get("session_id", ""),
                row.get("system_state", ""),
                row.get("dirty_orphan_files", ""),
                row.get("tracked_path", ""),
                row.get("sync_request_seq", ""),
                row.get("sync_ack_seq", ""),
                row.get("sync_gap", ""),
                row.get("sync_ack_errno", ""),
                row.get("resident_pages", ""),
                row.get("dirty_pages", ""),
                row.get("pinned_pages", ""),
                row.get("max_write_epoch", ""),
                row.get("max_committed_epoch", ""),
                row.get("commit_lag", ""),
                row.get("owner_status", ""),
                row.get("owner_heartbeat_age_ms", ""),
                row.get("owner_takeover_eligible", ""),
            )
        )
    return rows


def build_abnormal_case_snapshot_rows(scenario_name: str,
                                      scenario_row: Dict[str, Any],
                                      lifecycle: Dict[str, Any]) -> List[Tuple[Any, ...]]:
    rows: List[Tuple[Any, ...]] = []
    for row in lifecycle.get("events") or []:
        event_name = str(row.get("event") or "")
        if not event_name.endswith("_snapshot"):
            continue
        rows.append(
            (
                scenario_name,
                scenario_row.get("fault_class", ""),
                scenario_row.get("fault_stage", ""),
                scenario_row.get("fault_observed_stage", ""),
                scenario_row.get("scenario_result", ""),
                event_name,
                row.get("phase", ""),
                row.get("ts_since_start_sec", ""),
                row.get("session_id", ""),
                row.get("system_state", ""),
                row.get("sync_request_seq", ""),
                row.get("sync_ack_seq", ""),
                row.get("sync_gap", ""),
                row.get("sync_ack_errno", ""),
                row.get("resident_pages", ""),
                row.get("dirty_pages", ""),
                row.get("pinned_pages", ""),
                row.get("max_write_epoch", ""),
                row.get("max_committed_epoch", ""),
                row.get("commit_lag", ""),
                row.get("dirty_orphan_files", ""),
                row.get("owner_status", ""),
                row.get("owner_heartbeat_age_ms", ""),
                row.get("owner_takeover_eligible", ""),
                row.get("tracked_path", ""),
                relpath(lifecycle["recovery_dir"]),
            )
        )
    return rows


def svg_abnormal_case_snapshot_figure(title: str,
                                      events: Sequence[Dict[str, Any]],
                                      *,
                                      subtitle: str = "") -> str:
    snapshot_events = [row for row in events if str(row.get("event") or "").endswith("_snapshot")]
    if not snapshot_events:
        return ""

    phase_label_map = {
        "before_kill_snapshot": "故障前",
        "after_kill_snapshot": "故障后",
        "after_recover_snapshot": "恢复后",
        "after_restart_ready_snapshot": "重启就绪",
    }
    phase_color_map = {
        "before_kill_snapshot": "#2563eb",
        "after_kill_snapshot": "#b45309",
        "after_recover_snapshot": "#0f766e",
        "after_restart_ready_snapshot": "#7c3aed",
    }

    width = 1380
    height = 430
    margin_l = 60
    margin_r = 60
    margin_t = 92
    card_gap = 20
    card_w = (width - margin_l - margin_r - card_gap * (len(snapshot_events) - 1)) / max(1, len(snapshot_events))
    card_h = 230
    card_y = 130
    title_y = 34
    subtitle_y = 58
    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#fffdf8"/>',
        f'<text x="{width/2:.1f}" y="{title_y}" text-anchor="middle" font-size="24" font-family="{TITLE_FONT_FAMILY}">{svg_escape(title)}</text>',
    ]
    if subtitle:
        lines.append(
            f'<text x="{width/2:.1f}" y="{subtitle_y}" text-anchor="middle" font-size="12" font-family="{BODY_FONT_FAMILY}" fill="#475569">{svg_escape(subtitle)}</text>'
        )

    axis_y = card_y - 34
    lines.append(
        f'<line x1="{margin_l:.1f}" y1="{axis_y:.1f}" x2="{width - margin_r:.1f}" y2="{axis_y:.1f}" stroke="#cbd5e1" stroke-width="2"/>'
    )

    for idx, row in enumerate(snapshot_events):
        event_name = str(row.get("event") or "")
        card_x = margin_l + idx * (card_w + card_gap)
        color = phase_color_map.get(event_name, "#1f2937")
        phase_label = phase_label_map.get(event_name, event_name)
        ts_value = optional_float(row.get("ts_since_start_sec"))
        ts_label = f"{ts_value:.2f}s" if ts_value is not None else "NA"
        center_x = card_x + card_w / 2.0
        if idx < len(snapshot_events) - 1:
            next_center_x = card_x + card_w + card_gap + card_w / 2.0
            lines.append(
                f'<line x1="{center_x:.1f}" y1="{axis_y:.1f}" x2="{next_center_x:.1f}" y2="{axis_y:.1f}" stroke="#94a3b8" stroke-width="2"/>'
            )
            lines.append(
                f'<polygon points="{next_center_x - 8:.1f},{axis_y - 5:.1f} {next_center_x:.1f},{axis_y:.1f} {next_center_x - 8:.1f},{axis_y + 5:.1f}" fill="#94a3b8"/>'
            )
        lines.extend(
            [
                f'<circle cx="{center_x:.1f}" cy="{axis_y:.1f}" r="6" fill="{color}"/>',
                f'<text x="{center_x:.1f}" y="{axis_y - 12:.1f}" text-anchor="middle" font-size="11" font-family="{BODY_FONT_FAMILY}" fill="#334155">{svg_escape(ts_label)}</text>',
                f'<rect x="{card_x:.1f}" y="{card_y:.1f}" width="{card_w:.1f}" height="{card_h:.1f}" rx="12" fill="#ffffff" stroke="{color}" stroke-width="2"/>',
                f'<rect x="{card_x:.1f}" y="{card_y:.1f}" width="{card_w:.1f}" height="40" rx="12" fill="{color}" opacity="0.10"/>',
                f'<text x="{card_x + 18:.1f}" y="{card_y + 26:.1f}" font-size="16" font-family="{BODY_FONT_FAMILY}" fill="{color}">{svg_escape(phase_label)}</text>',
            ]
        )
        details = [
            f"state={row.get('system_state') or 'NA'}",
            f"session={row.get('session_id') or 'NA'}",
            f"sync={row.get('sync_request_seq') or 'NA'}/{row.get('sync_ack_seq') or 'NA'}  gap={row.get('sync_gap') or 'NA'}",
            f"dirty={row.get('dirty_pages') or 'NA'}  resident={row.get('resident_pages') or 'NA'}",
            f"epoch={row.get('max_write_epoch') or 'NA'}/{row.get('max_committed_epoch') or 'NA'}  lag={row.get('commit_lag') or 'NA'}",
            f"orphans={row.get('dirty_orphan_files') or 'NA'}  owner={row.get('owner_status') or 'NA'}",
        ]
        ack_errno = row.get("sync_ack_errno")
        if ack_errno not in ("", None, 0, "0"):
            details.append(f"sync_ack_errno={ack_errno}")
        tracked_path = str(row.get("tracked_path") or "").strip()
        if tracked_path:
            details.append(f"path={tracked_path}")
        for line_idx, detail in enumerate(details):
            lines.append(
                f'<text x="{card_x + 18:.1f}" y="{card_y + 68 + line_idx * 24:.1f}" font-size="11" font-family="{BODY_FONT_FAMILY}" fill="#0f172a">{svg_escape(detail)}</text>'
            )

    lines.append("</svg>")
    return "\n".join(lines) + "\n"


def generate_runtime_figure_artifacts(output_dir: pathlib.Path) -> Dict[str, Any]:
    data_dir = output_dir / "data"
    figures_dir = output_dir / "figures"
    data_dir.mkdir(parents=True, exist_ok=True)
    figures_dir.mkdir(parents=True, exist_ok=True)

    figure_paths: List[str] = []
    data_paths: List[str] = []
    sources: Dict[str, Any] = {}

    # Paper runtime figures must come from an explicit source set. Many other
    # benchmark runs also emit runtime telemetry manifests, so whole-tree
    # discovery would silently mix unrelated telemetry into the paper bundle.
    runtime_run_dirs = resolve_runtime_manifest_run_dirs(DEFAULT_RUNTIME_TELEMETRY_RUN_DIRS)
    if runtime_run_dirs:
        sources["runtime_telemetry_run_dirs"] = [relpath(path) for path in runtime_run_dirs]

    panel_cache: Dict[str, Dict[str, Any]] = {}
    for workload in ("sequential", "random64k", "mixed", "pipeline_transform"):
        entry = select_runtime_manifest_entry(runtime_run_dirs, workload)
        if not entry:
            continue
        panel_info = build_runtime_panels(entry)
        panel_cache[workload] = panel_info
        sources[f"runtime_{workload}_run_dir"] = relpath(panel_info["run_dir"])

    sequential_panels = panel_cache.get("sequential")
    if sequential_panels is not None:
        f14_data_path = data_dir / "F14_runtime_overview.csv"
        write_runtime_panel_csv(f14_data_path, "sequential", sequential_panels)
        data_paths.append(relpath(f14_data_path))
        f14_svg = svg_panel_line_figure("运行总览", sequential_panels["panels"], markers=sequential_panels["markers"])
        if f14_svg:
            f14_path = figures_dir / "f14_runtime_overview.svg"
            write_text(f14_path, f14_svg)
            figure_paths.append(relpath(f14_path))

        f17_rows = build_sync_sequence_rows(sequential_panels)
        if f17_rows:
            f17_data_path = data_dir / "F17_sync_sequence_timeseries.csv"
            write_csv(
                f17_data_path,
                ("ts_since_start_sec", "sync_request_seq", "sync_ack_seq", "sync_gap", "tracked_path"),
                f17_rows,
            )
            data_paths.append(relpath(f17_data_path))
            f17_svg = svg_panel_line_figure(
                "同步序列推进",
                [
                    ("请求与确认序列", {
                        "sync_request_seq": [(float(row[0]), float(row[1])) for row in f17_rows],
                        "sync_ack_seq": [(float(row[0]), float(row[2])) for row in f17_rows],
                    }),
                    ("同步 gap", {"sync_gap": [(float(row[0]), float(row[3])) for row in f17_rows if row[3] != ""]}),
                ],
                markers=sequential_panels["markers"],
            )
            if f17_svg:
                f17_path = figures_dir / "f17_sync_sequence.svg"
                write_text(f17_path, f17_svg)
                figure_paths.append(relpath(f17_path))

        f18_rows = build_epoch_progress_rows(sequential_panels)
        if f18_rows:
            f18_data_path = data_dir / "F18_epoch_progress_timeseries.csv"
            write_csv(
                f18_data_path,
                ("ts_since_start_sec", "max_write_epoch", "max_committed_epoch", "commit_lag", "tracked_path"),
                f18_rows,
            )
            data_paths.append(relpath(f18_data_path))
            f18_svg = svg_panel_line_figure(
                "页面版本推进",
                [
                    ("写入与已提交 epoch", {
                        "max_write_epoch": [(float(row[0]), float(row[1])) for row in f18_rows],
                        "max_committed_epoch": [(float(row[0]), float(row[2])) for row in f18_rows],
                    }),
                    ("commit lag", {"commit_lag": [(float(row[0]), float(row[3])) for row in f18_rows if row[3] != ""]}),
                ],
                markers=sequential_panels["markers"],
            )
            if f18_svg:
                f18_path = figures_dir / "f18_epoch_progress.svg"
                write_text(f18_path, f18_svg)
                figure_paths.append(relpath(f18_path))

        f19_rows = build_barrier_window_rows(sequential_panels)
        if f19_rows:
            f19_data_path = data_dir / "F19_barrier_window_timeseries.csv"
            write_csv(
                f19_data_path,
                ("source", "series", "ts_since_start_sec", "value", "barrier_start_sec", "barrier_end_sec"),
                f19_rows,
            )
            data_paths.append(relpath(f19_data_path))
            barrier_start = float(f19_rows[0][4])
            barrier_end = float(f19_rows[0][5])
            f19_panels: List[Tuple[str, Dict[str, List[Tuple[float, float]]]]] = []
            for panel_label, desired_series in (
                ("同步边界", ("sync_gap", "dirty_pages", "free_pages")),
                ("后台队列", ("mpu_queue_pending", "mpu_queue_inflight")),
            ):
                series: Dict[str, List[Tuple[float, float]]] = {}
                for _, series_name, ts_value, value, _, _ in f19_rows:
                    if series_name in desired_series:
                        series.setdefault(series_name, []).append((float(ts_value), float(value)))
                if series:
                    f19_panels.append((panel_label, series))
            f19_svg = svg_panel_line_figure(
                "同步边界收敛",
                f19_panels,
                markers=[(barrier_start, "barrier start", "#b45309"), (barrier_end, "barrier end", "#0f766e")],
            )
            if f19_svg:
                f19_path = figures_dir / "f19_barrier_window.svg"
                write_text(f19_path, f19_svg)
                figure_paths.append(relpath(f19_path))

        x1_data_path = data_dir / "X1_sequential_single_run_timeseries.csv"
        write_runtime_panel_csv(x1_data_path, "sequential", sequential_panels)
        data_paths.append(relpath(x1_data_path))
        x1_svg = svg_panel_line_figure("单次 run 时序：sequential", sequential_panels["panels"], markers=sequential_panels["markers"])
        if x1_svg:
            x1_path = figures_dir / "x1_sequential_single_run.svg"
            write_text(x1_path, x1_svg)
            figure_paths.append(relpath(x1_path))

    for workload, data_name, figure_name, title in (
        ("random64k", "X2_random64k_single_run_timeseries.csv", "x2_random64k_single_run.svg", "单次 run 时序：random64k"),
        ("mixed", "X3_mixed_single_run_timeseries.csv", "x3_mixed_single_run.svg", "单次 run 时序：mixed"),
        ("pipeline_transform", "X4_pipeline_transform_single_run_timeseries.csv", "x4_pipeline_transform_single_run.svg", "单次 run 时序：pipeline_transform"),
    ):
        panel_info = panel_cache.get(workload)
        if panel_info is None:
            continue
        data_path = data_dir / data_name
        write_runtime_panel_csv(data_path, workload, panel_info)
        data_paths.append(relpath(data_path))
        svg_text = svg_panel_line_figure(title, panel_info["panels"], markers=panel_info["markers"])
        if svg_text:
            figure_path = figures_dir / figure_name
            write_text(figure_path, svg_text)
            figure_paths.append(relpath(figure_path))

    request_rows: List[Tuple[Any, ...]] = []
    for workload, panel_info in panel_cache.items():
        request_rows.extend(summarize_request_mix(workload, panel_info))
    if request_rows:
        f24_data_path = data_dir / "F24_object_request_mix.csv"
        write_csv(f24_data_path, ("workload", "metric", "value"), request_rows)
        data_paths.append(relpath(f24_data_path))
        count_rows = [
            (f"{workload}:{metric.replace('_total', '').replace('_', ' ')}", float(value))
            for workload, metric, value in request_rows
            if metric in ("upload_part_requests", "range_get_requests", "event_read_miss_total")
        ]
        f24_svg = svg_simple_bar_chart("对象请求组成", count_rows, y_label="请求数")
        if f24_svg:
            f24_path = figures_dir / "f24_object_request_mix.svg"
            write_text(f24_path, f24_svg)
            figure_paths.append(relpath(f24_path))

    recovery_runtime_dir = discover_latest_child_dir_with_file(DEFAULT_RUNTIME_RECOVERY_SEARCH_ROOT, "lifecycle_summary.json")
    if recovery_runtime_dir is not None:
        sources["runtime_recovery_dir"] = relpath(recovery_runtime_dir)
        recovery_lifecycle = load_recovery_lifecycle(recovery_runtime_dir)
        if recovery_lifecycle:
            lifecycle_rows = build_lifecycle_export_rows(recovery_lifecycle)
            f21_data_path = data_dir / "F21_recovery_convergence_timeline.csv"
            write_csv(
                f21_data_path,
                (
                    "event",
                    "phase",
                    "event_category",
                    "ts_since_start_sec",
                    "annotation",
                    "error_detail",
                    "session_id",
                    "system_state",
                    "dirty_orphan_files",
                    "tracked_path",
                    "sync_request_seq",
                    "sync_ack_seq",
                    "sync_gap",
                    "sync_ack_errno",
                    "resident_pages",
                    "dirty_pages",
                    "pinned_pages",
                    "max_write_epoch",
                    "max_committed_epoch",
                    "commit_lag",
                    "owner_status",
                    "owner_heartbeat_age_ms",
                    "owner_takeover_eligible",
                    "source_run",
                ),
                [
                    (*row, relpath(recovery_runtime_dir))
                    for row in lifecycle_rows
                ],
            )
            data_paths.append(relpath(f21_data_path))
            f21_svg = svg_event_timeline(
                "恢复收敛过程",
                recovery_lifecycle["events"],
                subtitle=relpath(recovery_runtime_dir),
            )
            if f21_svg:
                f21_path = figures_dir / "f21_recovery_convergence.svg"
                write_text(f21_path, f21_svg)
                figure_paths.append(relpath(f21_path))

            summary = recovery_lifecycle["summary"]
            duration_rows = [
                ("recover_duration_sec", optional_float(summary.get("recover_duration_sec"))),
                ("restart_takeover_wait_sec", optional_float(summary.get("restart_takeover_wait_sec"))),
                ("verify_duration_sec", optional_float(summary.get("verify_duration_sec"))),
                ("restart_ready_duration_sec", optional_float(summary.get("restart_ready_duration_sec"))),
                ("total_duration_sec", optional_float(summary.get("total_duration_sec"))),
            ]
            compact_duration_rows = [(name, value) for name, value in duration_rows if value is not None]
            if compact_duration_rows:
                f25_data_path = data_dir / "F25_recovery_stage_durations.csv"
                write_csv(
                    f25_data_path,
                    ("stage", "duration_sec", "source_run"),
                    [(name, value, relpath(recovery_runtime_dir)) for name, value in compact_duration_rows],
                )
                data_paths.append(relpath(f25_data_path))
                f25_svg = svg_simple_bar_chart("恢复子阶段耗时", compact_duration_rows, y_label="秒")
                if f25_svg:
                    f25_path = figures_dir / "f25_recovery_stage_durations.svg"
                    write_text(f25_path, f25_svg)
                    figure_paths.append(relpath(f25_path))

    ke6_runtime_dir = discover_latest_child_dir_with_file(DEFAULT_RUNTIME_KE6_SEARCH_ROOT, "result.json")
    if ke6_runtime_dir is not None:
        sources["runtime_ke6_dir"] = relpath(ke6_runtime_dir)
        selected = select_ke6_runtime_lifecycle(ke6_runtime_dir)
        if selected is not None:
            scenario_name, scenario_row, lifecycle = selected
            lifecycle_rows = build_lifecycle_export_rows(lifecycle)
            f20_data_path = data_dir / "F20_fault_injection_timeline.csv"
            write_csv(
                f20_data_path,
                (
                    "scenario",
                    "fault_class",
                    "fault_stage",
                    "fault_observed_stage",
                    "scenario_result",
                    "event",
                    "phase",
                    "event_category",
                    "ts_since_start_sec",
                    "annotation",
                    "error_detail",
                    "session_id",
                    "system_state",
                    "dirty_orphan_files",
                    "tracked_path",
                    "sync_request_seq",
                    "sync_ack_seq",
                    "sync_gap",
                    "sync_ack_errno",
                    "resident_pages",
                    "dirty_pages",
                    "pinned_pages",
                    "max_write_epoch",
                    "max_committed_epoch",
                    "commit_lag",
                    "owner_status",
                    "owner_heartbeat_age_ms",
                    "owner_takeover_eligible",
                    "source_run",
                ),
                [
                    (
                        scenario_name,
                        scenario_row.get("fault_class", ""),
                        scenario_row.get("fault_stage", ""),
                        scenario_row.get("fault_observed_stage", ""),
                        scenario_row.get("scenario_result", ""),
                        *row,
                        relpath(lifecycle["recovery_dir"]),
                    )
                    for row in lifecycle_rows
                ],
            )
            data_paths.append(relpath(f20_data_path))
            f20_svg = svg_event_timeline(
                "故障注入演化",
                lifecycle["events"],
                subtitle=f"{scenario_name} / {scenario_row.get('fault_class', '')}:{scenario_row.get('fault_stage', '')}",
            )
            if f20_svg:
                f20_path = figures_dir / "f20_fault_injection_timeline.svg"
                write_text(f20_path, f20_svg)
                figure_paths.append(relpath(f20_path))

            x10_rows = build_abnormal_case_snapshot_rows(scenario_name, scenario_row, lifecycle)
            if x10_rows:
                x10_data_path = data_dir / "X10_abnormal_sample_snapshots.csv"
                write_csv(
                    x10_data_path,
                    (
                        "scenario",
                        "fault_class",
                        "fault_stage",
                        "fault_observed_stage",
                        "scenario_result",
                        "event",
                        "phase",
                        "ts_since_start_sec",
                        "session_id",
                        "system_state",
                        "sync_request_seq",
                        "sync_ack_seq",
                        "sync_gap",
                        "sync_ack_errno",
                        "resident_pages",
                        "dirty_pages",
                        "pinned_pages",
                        "max_write_epoch",
                        "max_committed_epoch",
                        "commit_lag",
                        "dirty_orphan_files",
                        "owner_status",
                        "owner_heartbeat_age_ms",
                        "owner_takeover_eligible",
                        "tracked_path",
                        "source_run",
                    ),
                    x10_rows,
                )
                data_paths.append(relpath(x10_data_path))
                x10_svg = svg_abnormal_case_snapshot_figure(
                    "异常样本状态个例",
                    lifecycle["events"],
                    subtitle=f"{scenario_name} / {scenario_row.get('fault_class', '')}:{scenario_row.get('fault_stage', '')}",
                )
                if x10_svg:
                    x10_path = figures_dir / "x10_abnormal_sample_snapshots.svg"
                    write_text(x10_path, x10_svg)
                    figure_paths.append(relpath(x10_path))

    return {
        "figure_paths": figure_paths,
        "data_paths": data_paths,
        "sources": sources,
    }


def build_elapsed_series(rows: Sequence[Dict[str, str]],
                         value_field: str,
                         *,
                         epoch_field: str = "sample_epoch",
                         scale: float = 1.0) -> List[Tuple[float, float]]:
    if not rows:
        return []
    start_epoch = optional_float(rows[0].get(epoch_field))
    if start_epoch is None:
        return []
    series: List[Tuple[float, float]] = []
    for row in rows:
        sample_epoch = optional_float(row.get(epoch_field))
        value = optional_float(row.get(value_field))
        if sample_epoch is None or value is None:
            continue
        series.append(((sample_epoch - start_epoch) / 3600.0, value * scale))
    return series


def build_positive_delta_rate_series(rows: Sequence[Dict[str, str]],
                                     value_field: str,
                                     *,
                                     epoch_field: str = "sample_epoch",
                                     scale: float = 1.0) -> List[Tuple[float, float]]:
    if len(rows) < 2:
        return []
    start_epoch = optional_float(rows[0].get(epoch_field))
    prev_epoch = optional_float(rows[0].get(epoch_field))
    prev_value = optional_float(rows[0].get(value_field))
    if start_epoch is None or prev_epoch is None or prev_value is None:
        return []
    series: List[Tuple[float, float]] = [(0.0, 0.0)]
    for row in rows[1:]:
        sample_epoch = optional_float(row.get(epoch_field))
        value = optional_float(row.get(value_field))
        if sample_epoch is None or value is None:
            continue
        delta_time = sample_epoch - prev_epoch
        if delta_time <= 0:
            prev_epoch = sample_epoch
            prev_value = value
            continue
        delta_value = max(0.0, value - prev_value)
        series.append(((sample_epoch - start_epoch) / 3600.0, (delta_value / delta_time) * scale))
        prev_epoch = sample_epoch
        prev_value = value
    return series


def runtime_step_series(rows: Sequence[Dict[str, str]],
                        value_field: str,
                        mapping: Dict[str, float],
                        *,
                        epoch_field: str = "sample_epoch") -> List[Tuple[float, float]]:
    if not rows:
        return []
    start_epoch = optional_float(rows[0].get(epoch_field))
    if start_epoch is None:
        return []
    series: List[Tuple[float, float]] = []
    for row in rows:
        sample_epoch = optional_float(row.get(epoch_field))
        value = mapping.get(str(row.get(value_field) or "").strip())
        if sample_epoch is None or value is None:
            continue
        series.append(((sample_epoch - start_epoch) / 3600.0, value))
    return series


def runtime_step_path(points: Sequence[Tuple[float, float]],
                      *,
                      x0: float,
                      y0: float,
                      width: float,
                      height: float,
                      min_x: float,
                      max_x: float,
                      min_y: float,
                      max_y: float) -> str:
    if not points:
        return ""

    def to_x(value: float) -> float:
        return x0 + ((value - min_x) / (max_x - min_x)) * width

    def to_y(value: float) -> float:
        return y0 + height - ((value - min_y) / (max_y - min_y)) * height

    commands: List[str] = []
    first_x, first_y = points[0]
    commands.append(f"M {to_x(first_x):.1f} {to_y(first_y):.1f}")
    prev_y = first_y
    for x_value, y_value in points[1:]:
        commands.append(f"L {to_x(x_value):.1f} {to_y(prev_y):.1f}")
        commands.append(f"L {to_x(x_value):.1f} {to_y(y_value):.1f}")
        prev_y = y_value
    return " ".join(commands)


def format_runtime_axis_label(value: float) -> str:
    abs_value = abs(value)
    if abs_value >= 100:
        return f"{value:.0f}"
    if abs_value >= 10:
        return f"{value:.1f}"
    return f"{value:.2f}"


def write_runtime_series_csv(path: pathlib.Path,
                             *,
                             source: str,
                             panels: Sequence[Dict[str, Any]]) -> None:
    rows: List[Tuple[Any, ...]] = []
    for panel in panels:
        panel_title = str(panel.get("title") or "")
        series = panel.get("series")
        if isinstance(series, dict):
            for series_name, points in series.items():
                for elapsed_hours, value in points:
                    rows.append((source, panel_title, series_name, elapsed_hours, value, "measurement", ""))
        elif isinstance(series, list):
            series_name = str(panel.get("series_name") or "value")
            for elapsed_hours, value in series:
                rows.append((source, panel_title, series_name, elapsed_hours, value, "measurement", ""))
        for reference_name, reference_points, _ in panel.get("references", []):
            for elapsed_hours, value in reference_points:
                rows.append((source, panel_title, reference_name, elapsed_hours, value, "reference", ""))
    write_csv(
        path,
        ("source", "panel", "series", "elapsed_hours", "value", "role", "annotation"),
        rows,
    )


def generate_f15_frontend_resource_figure(output_dir: pathlib.Path,
                                          lt2_run_dir: pathlib.Path) -> List[str]:
    pool_path = lt2_run_dir / "pool_timeseries.csv"
    if not pool_path.is_file():
        return []
    rows = read_csv_rows(pool_path)
    if not rows:
        return []

    figures_dir = output_dir / "figures"
    figures_dir.mkdir(parents=True, exist_ok=True)

    page_panel = {
        "title": "页池占用与积压",
        "series": {
            "used_pages": build_elapsed_series(rows, "used_pages"),
            "free_pages": build_elapsed_series(rows, "free_pages"),
            "dirty_pages": build_elapsed_series(rows, "dirty_pages"),
            "pinned_pages": build_elapsed_series(rows, "pinned_pages"),
        },
        "colors": {
            "used_pages": "#1d4ed8",
            "free_pages": "#0f766e",
            "dirty_pages": "#b45309",
            "pinned_pages": "#7c3aed",
        },
        "height": 190,
        "references": [],
    }
    threshold_panel = {
        "title": "可用页与背压高低水位",
        "series": {
            "free_pages": build_elapsed_series(rows, "free_pages"),
        },
        "colors": {
            "free_pages": "#0f766e",
        },
        "height": 170,
        "references": [
            ("high watermark", build_elapsed_series(rows, "backpressure_high_pages"), "#b45309"),
            ("low watermark", build_elapsed_series(rows, "backpressure_low_pages"), "#dc2626"),
        ],
    }
    gate_panel = {
        "title": "背压 gate 状态",
        "series": runtime_step_series(
            rows,
            "backpressure_gate_state",
            {"DISABLED": 0.0, "OPEN": 1.0, "THROTTLED": 2.0},
        ),
        "series_name": "backpressure_gate_state",
        "height": 120,
    }
    panels = [page_panel, threshold_panel, gate_panel]
    write_runtime_series_csv(
        output_dir / "data/F15_frontend_resource_evolution.csv",
        source=relpath(pool_path),
        panels=panels,
    )

    width = 1240
    margin_l = 86
    margin_r = 28
    margin_t = 78
    margin_b = 52
    panel_gap = 34
    total_plot_h = sum(int(panel["height"]) for panel in panels) + panel_gap * (len(panels) - 1)
    height = margin_t + total_plot_h + margin_b + 36
    plot_w = width - margin_l - margin_r

    max_x = 0.0
    for panel in panels:
        if panel.get("series") and isinstance(panel["series"], dict):
            for values in panel["series"].values():
                if values:
                    max_x = max(max_x, max(point[0] for point in values))
        elif panel.get("series"):
            values = panel["series"]
            max_x = max(max_x, max(point[0] for point in values))
        for _, ref_series, _ in panel.get("references", []):
            if ref_series:
                max_x = max(max_x, max(point[0] for point in ref_series))
    if max_x <= 0.0:
        max_x = 1.0

    x_ticks = [max_x * tick / 4.0 for tick in range(5)]

    def map_x(value: float) -> float:
        return margin_l + (value / max_x) * plot_w

    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#fffdf8"/>',
        f'<text x="{width/2:.1f}" y="30" text-anchor="middle" font-size="20" font-family="{TITLE_FONT_FAMILY}">前端资源演化图组</text>',
        f'<text x="{width/2:.1f}" y="54" text-anchor="middle" font-size="12" font-family="{BODY_FONT_FAMILY}">来源：12h LT2 worker-split gt_shm read50/write50 run 的 pool_timeseries.csv</text>',
    ]

    panel_top = margin_t
    for index, panel in enumerate(panels):
        panel_h = int(panel["height"])
        lines.append(f'<text x="{margin_l:.1f}" y="{panel_top - 10:.1f}" font-size="14" font-family="{BODY_FONT_FAMILY}">{panel["title"]}</text>')
        lines.append(f'<rect x="{margin_l:.1f}" y="{panel_top:.1f}" width="{plot_w:.1f}" height="{panel_h:.1f}" fill="#fffefb" stroke="#e6dfd5"/>')

        if index < len(panels) - 1:
            for tick in x_ticks:
                x = map_x(tick)
                lines.append(f'<line x1="{x:.1f}" y1="{panel_top:.1f}" x2="{x:.1f}" y2="{panel_top + panel_h:.1f}" stroke="#f0ebe2" stroke-width="1"/>')

        if index < 2:
            numeric_series = panel["series"]
            reference_series = panel["references"]
            all_values = [point[1] for values in numeric_series.values() for point in values]
            all_values.extend(point[1] for _, values, _ in reference_series for point in values)
            max_y = max(all_values) if all_values else 1.0
            if max_y <= 0:
                max_y = 1.0
            max_y *= 1.05

            def map_y(value: float) -> float:
                return panel_top + panel_h - (value / max_y) * panel_h

            for tick in range(6):
                value = max_y * tick / 5.0
                y = map_y(value)
                lines.append(f'<line x1="{margin_l:.1f}" y1="{y:.1f}" x2="{margin_l + plot_w:.1f}" y2="{y:.1f}" stroke="#e8e1d8" stroke-width="1"/>')
                lines.append(f'<text x="{margin_l - 8:.1f}" y="{y + 4:.1f}" text-anchor="end" font-size="11" font-family="{BODY_FONT_FAMILY}">{format_runtime_axis_label(value)}</text>')

            legend_x = margin_l + 8
            legend_y = panel_top + 18
            legend_items: List[Tuple[str, str]] = []
            for name, color in panel["colors"].items():
                legend_items.append((name, color))
            for name, _, color in reference_series:
                legend_items.append((name, color))
            for legend_index, (name, color) in enumerate(legend_items):
                lx = legend_x + legend_index * 140
                dash = ' stroke-dasharray="6 4"' if "watermark" in name else ""
                lines.append(f'<line x1="{lx:.1f}" y1="{legend_y:.1f}" x2="{lx + 18:.1f}" y2="{legend_y:.1f}" stroke="{color}" stroke-width="2"{dash}/>')
                lines.append(f'<text x="{lx + 24:.1f}" y="{legend_y + 4:.1f}" font-size="11" font-family="{BODY_FONT_FAMILY}">{name}</text>')

            for name, values in numeric_series.items():
                if not values:
                    continue
                points = " ".join(f"{map_x(x):.1f},{map_y(y):.1f}" for x, y in values)
                lines.append(f'<polyline points="{points}" fill="none" stroke="{panel["colors"][name]}" stroke-width="1.6"/>')
            for _, values, color in reference_series:
                if not values:
                    continue
                points = " ".join(f"{map_x(x):.1f},{map_y(y):.1f}" for x, y in values)
                lines.append(f'<polyline points="{points}" fill="none" stroke="{color}" stroke-width="1.4" stroke-dasharray="6 4"/>')
        else:
            state_bands = [
                ("DISABLED", 0.0, "#e5e7eb"),
                ("OPEN", 1.0, "#d1fae5"),
                ("THROTTLED", 2.0, "#fed7aa"),
            ]
            state_y = {
                0.0: panel_top + panel_h - (0.0 / 2.0) * panel_h,
                1.0: panel_top + panel_h - (1.0 / 2.0) * panel_h,
                2.0: panel_top + panel_h - (2.0 / 2.0) * panel_h,
            }
            band_h = panel_h / 3.0
            for band_index, (label, _, color) in enumerate(state_bands):
                y = panel_top + panel_h - (band_index + 1) * band_h
                lines.append(f'<rect x="{margin_l:.1f}" y="{y:.1f}" width="{plot_w:.1f}" height="{band_h:.1f}" fill="{color}" fill-opacity="0.45"/>')
                lines.append(f'<text x="{margin_l - 8:.1f}" y="{y + band_h/2 + 4:.1f}" text-anchor="end" font-size="11" font-family="{BODY_FONT_FAMILY}">{label}</text>')
            for tick in x_ticks:
                x = map_x(tick)
                lines.append(f'<line x1="{x:.1f}" y1="{panel_top:.1f}" x2="{x:.1f}" y2="{panel_top + panel_h:.1f}" stroke="#f0ebe2" stroke-width="1"/>')
            path = runtime_step_path(
                panel["series"],
                x0=margin_l,
                y0=panel_top,
                width=plot_w,
                height=panel_h,
                min_x=0.0,
                max_x=max_x,
                min_y=0.0,
                max_y=2.0,
            )
            if path:
                lines.append(f'<path d="{path}" fill="none" stroke="#7c2d12" stroke-width="1.8"/>')

        if index == len(panels) - 1:
            axis_y = panel_top + panel_h + 18
            for tick in x_ticks:
                x = map_x(tick)
                lines.append(f'<text x="{x:.1f}" y="{axis_y:.1f}" text-anchor="middle" font-size="11" font-family="{BODY_FONT_FAMILY}">{tick:.1f}</text>')
            lines.append(f'<text x="{margin_l + plot_w/2:.1f}" y="{axis_y + 22:.1f}" text-anchor="middle" font-size="12" font-family="{BODY_FONT_FAMILY}">elapsed_hours</text>')
        panel_top += panel_h + panel_gap

    lines.append("</svg>")
    figure_path = figures_dir / "f15_frontend_resource_evolution.svg"
    write_text(figure_path, "\n".join(lines) + "\n")
    return [relpath(figure_path)]


def generate_f16_backend_writeback_figure(output_dir: pathlib.Path,
                                          lt2_run_dir: pathlib.Path) -> List[str]:
    mechanism_path = lt2_run_dir / "mechanism_timeseries.csv"
    if not mechanism_path.is_file():
        return []
    rows = read_csv_rows(mechanism_path)
    if not rows:
        return []

    figures_dir = output_dir / "figures"
    figures_dir.mkdir(parents=True, exist_ok=True)

    panels = [
        {
            "title": "后台队列与上传并发",
            "height": 180,
            "series": {
                "mpu_queue_pending": build_elapsed_series(rows, "mpu_queue_pending"),
                "mpu_queue_inflight": build_elapsed_series(rows, "mpu_queue_inflight"),
            },
            "colors": {
                "mpu_queue_pending": "#b45309",
                "mpu_queue_inflight": "#1d4ed8",
            },
        },
        {
            "title": "对象请求活动速率（由累计计数差分得到）",
            "height": 180,
            "series": {
                "read_miss_per_s": build_positive_delta_rate_series(rows, "event_read_miss_total"),
                "range_get_req_per_s": build_positive_delta_rate_series(rows, "range_get_requests"),
                "upload_part_req_per_s": build_positive_delta_rate_series(rows, "upload_part_requests"),
            },
            "colors": {
                "read_miss_per_s": "#7c3aed",
                "range_get_req_per_s": "#0f766e",
                "upload_part_req_per_s": "#dc2626",
            },
        },
        {
            "title": "远端读取字节速率",
            "height": 180,
            "series": {
                "range_get_bytes_mib_per_s": build_positive_delta_rate_series(
                    rows,
                    "range_get_bytes",
                    scale=1.0 / (1024.0 * 1024.0),
                ),
            },
            "colors": {
                "range_get_bytes_mib_per_s": "#1f2937",
            },
        },
    ]
    write_runtime_series_csv(
        output_dir / "data/F16_backend_writeback_evolution.csv",
        source=relpath(mechanism_path),
        panels=panels,
    )

    width = 1240
    margin_l = 86
    margin_r = 28
    margin_t = 78
    margin_b = 52
    panel_gap = 34
    total_plot_h = sum(int(panel["height"]) for panel in panels) + panel_gap * (len(panels) - 1)
    height = margin_t + total_plot_h + margin_b + 36
    plot_w = width - margin_l - margin_r

    max_x = 0.0
    for panel in panels:
        for values in panel["series"].values():
            if values:
                max_x = max(max_x, max(point[0] for point in values))
    if max_x <= 0.0:
        max_x = 1.0
    x_ticks = [max_x * tick / 4.0 for tick in range(5)]

    def map_x(value: float) -> float:
        return margin_l + (value / max_x) * plot_w

    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#fffdf8"/>',
        f'<text x="{width/2:.1f}" y="30" text-anchor="middle" font-size="20" font-family="{TITLE_FONT_FAMILY}">后台写回演化图组</text>',
        f'<text x="{width/2:.1f}" y="54" text-anchor="middle" font-size="12" font-family="{BODY_FONT_FAMILY}">来源：12h LT2 worker-split gt_shm read50/write50 run 的 mechanism_timeseries.csv</text>',
    ]

    panel_top = margin_t
    for index, panel in enumerate(panels):
        panel_h = int(panel["height"])
        lines.append(f'<text x="{margin_l:.1f}" y="{panel_top - 10:.1f}" font-size="14" font-family="{BODY_FONT_FAMILY}">{panel["title"]}</text>')
        lines.append(f'<rect x="{margin_l:.1f}" y="{panel_top:.1f}" width="{plot_w:.1f}" height="{panel_h:.1f}" fill="#fffefb" stroke="#e6dfd5"/>')

        all_values = [point[1] for values in panel["series"].values() for point in values]
        max_y = max(all_values) if all_values else 1.0
        if max_y <= 0:
            max_y = 1.0
        max_y *= 1.05

        def map_y(value: float) -> float:
            return panel_top + panel_h - (value / max_y) * panel_h

        for tick in x_ticks:
            x = map_x(tick)
            lines.append(f'<line x1="{x:.1f}" y1="{panel_top:.1f}" x2="{x:.1f}" y2="{panel_top + panel_h:.1f}" stroke="#f0ebe2" stroke-width="1"/>')
        for tick in range(6):
            value = max_y * tick / 5.0
            y = map_y(value)
            lines.append(f'<line x1="{margin_l:.1f}" y1="{y:.1f}" x2="{margin_l + plot_w:.1f}" y2="{y:.1f}" stroke="#e8e1d8" stroke-width="1"/>')
            lines.append(f'<text x="{margin_l - 8:.1f}" y="{y + 4:.1f}" text-anchor="end" font-size="11" font-family="{BODY_FONT_FAMILY}">{format_runtime_axis_label(value)}</text>')

        legend_x = margin_l + 8
        legend_y = panel_top + 18
        for legend_index, (name, color) in enumerate(panel["colors"].items()):
            lx = legend_x + legend_index * 180
            lines.append(f'<line x1="{lx:.1f}" y1="{legend_y:.1f}" x2="{lx + 18:.1f}" y2="{legend_y:.1f}" stroke="{color}" stroke-width="2"/>')
            lines.append(f'<text x="{lx + 24:.1f}" y="{legend_y + 4:.1f}" font-size="11" font-family="{BODY_FONT_FAMILY}">{name}</text>')

        for name, values in panel["series"].items():
            if not values:
                continue
            points = " ".join(f"{map_x(x):.1f},{map_y(y):.1f}" for x, y in values)
            lines.append(f'<polyline points="{points}" fill="none" stroke="{panel["colors"][name]}" stroke-width="1.6"/>')

        if index == len(panels) - 1:
            axis_y = panel_top + panel_h + 18
            for tick in x_ticks:
                x = map_x(tick)
                lines.append(f'<text x="{x:.1f}" y="{axis_y:.1f}" text-anchor="middle" font-size="11" font-family="{BODY_FONT_FAMILY}">{tick:.1f}</text>')
            lines.append(f'<text x="{margin_l + plot_w/2:.1f}" y="{axis_y + 22:.1f}" text-anchor="middle" font-size="12" font-family="{BODY_FONT_FAMILY}">elapsed_hours</text>')
        panel_top += panel_h + panel_gap

    lines.append("</svg>")
    figure_path = figures_dir / "f16_backend_writeback_evolution.svg"
    write_text(figure_path, "\n".join(lines) + "\n")
    return [relpath(figure_path)]


def generate_f22_ablation_contribution_figure(output_dir: pathlib.Path) -> List[str]:
    path = output_dir / "tables/T5_ablation_results.csv"
    if not path.is_file():
        return []
    rows = read_csv_rows(path)
    if not rows:
        return []

    order = [
        ("thesis:sequential", "去掉前端受管状态"),
        ("thesis:sequential", "去掉异步写回"),
        ("thesis:sequential", "改变阶段确认策略"),
        ("realworld:pipeline_transform", "去掉前端受管状态"),
        ("realworld:pipeline_transform", "去掉异步写回"),
        ("realworld:pipeline_transform", "改变阶段确认策略"),
    ]
    label_map = {
        ("thesis:sequential", "去掉前端受管状态"): "thesis:前端",
        ("thesis:sequential", "去掉异步写回"): "thesis:写回",
        ("thesis:sequential", "改变阶段确认策略"): "thesis:确认",
        ("realworld:pipeline_transform", "去掉前端受管状态"): "real:前端",
        ("realworld:pipeline_transform", "去掉异步写回"): "real:写回",
        ("realworld:pipeline_transform", "改变阶段确认策略"): "real:确认",
    }
    row_map = {
        (str(row.get("workload") or ""), str(row.get("ablation_item") or "")): row
        for row in rows
    }
    plotted: List[Tuple[str, str, str, float, float]] = []
    for key in order:
        row = row_map.get(key)
        if not row:
            continue
        throughput_loss = max(0.0, -(optional_float(row.get("throughput_delta_pct")) or 0.0))
        sync_wait_delta = optional_float(row.get("sync_wait_delta_pct")) or 0.0
        plotted.append((label_map[key], key[0], key[1], throughput_loss, sync_wait_delta))
    if not plotted:
        return []

    data_dir = output_dir / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    data_path = data_dir / "F22_ablation_contribution.csv"
    write_csv(
        data_path,
        ("label", "workload", "ablation_item", "throughput_loss_pct", "sync_wait_delta_pct", "source_table"),
        [
            (label, workload, ablation_item, format_num(throughput_loss, 6), format_num(sync_wait_delta, 6), relpath(path))
            for label, workload, ablation_item, throughput_loss, sync_wait_delta in plotted
        ],
    )

    width = 1200
    height = 120 + len(plotted) * 56
    margin_l = 170
    margin_r = 40
    margin_t = 70
    margin_b = 40
    center_gap = 90
    row_h = 42
    left_w = 380
    right_w = 380
    left_origin = margin_l
    right_origin = margin_l + left_w + center_gap
    max_loss = max(value for _, _, _, value, _ in plotted) or 1.0
    max_wait = max(abs(value) for _, _, _, _, value in plotted) or 1.0
    figures_dir = output_dir / "figures"
    figures_dir.mkdir(parents=True, exist_ok=True)

    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#fffdf8"/>',
        f'<text x="{width/2:.1f}" y="28" text-anchor="middle" font-size="20" font-family="{TITLE_FONT_FAMILY}">消融贡献拆分图</text>',
        f'<text x="{left_origin + left_w/2:.1f}" y="56" text-anchor="middle" font-size="13" font-family="{BODY_FONT_FAMILY}">吞吐下降百分比（越大表示失去更多收益）</text>',
        f'<text x="{right_origin + right_w/2:.1f}" y="56" text-anchor="middle" font-size="13" font-family="{BODY_FONT_FAMILY}">同步等待变化百分比（正值表示等待更长）</text>',
    ]

    for idx, (label, _, _, throughput_loss, sync_wait_delta) in enumerate(plotted):
        y = margin_t + idx * row_h
        cy = y + 18
        lines.append(f'<text x="{margin_l - 12:.1f}" y="{cy + 4:.1f}" text-anchor="end" font-size="12" font-family="{BODY_FONT_FAMILY}">{label}</text>')

        left_bar_w = 0.0 if max_loss <= 0 else (throughput_loss / max_loss) * (left_w - 20)
        lines.append(f'<rect x="{left_origin:.1f}" y="{y:.1f}" width="{left_bar_w:.1f}" height="22" fill="#d97706" rx="3"/>')
        lines.append(f'<text x="{left_origin + left_bar_w + 8:.1f}" y="{cy + 4:.1f}" font-size="11" font-family="{BODY_FONT_FAMILY}">{throughput_loss:.1f}%</text>')

        zero_x = right_origin + right_w / 2.0
        lines.append(f'<line x1="{zero_x:.1f}" y1="{y - 3:.1f}" x2="{zero_x:.1f}" y2="{y + 25:.1f}" stroke="#b8b0a8" stroke-width="1"/>')
        wait_bar_w = 0.0 if max_wait <= 0 else (abs(sync_wait_delta) / max_wait) * ((right_w / 2.0) - 16)
        if sync_wait_delta >= 0:
            bar_x = zero_x
            color = "#b45309"
            value_x = bar_x + wait_bar_w + 8
            anchor = "start"
        else:
            bar_x = zero_x - wait_bar_w
            color = "#0f766e"
            value_x = bar_x - 8
            anchor = "end"
        lines.append(f'<rect x="{bar_x:.1f}" y="{y:.1f}" width="{wait_bar_w:.1f}" height="22" fill="{color}" rx="3"/>')
        lines.append(f'<text x="{value_x:.1f}" y="{cy + 4:.1f}" text-anchor="{anchor}" font-size="11" font-family="{BODY_FONT_FAMILY}">{sync_wait_delta:.1f}%</text>')

    legend_y = height - 18
    lines.extend(
        [
            f'<rect x="{left_origin:.1f}" y="{legend_y - 10:.1f}" width="14" height="14" fill="#d97706" rx="2"/>',
            f'<text x="{left_origin + 20:.1f}" y="{legend_y + 1:.1f}" font-size="12" font-family="{BODY_FONT_FAMILY}">吞吐下降</text>',
            f'<rect x="{left_origin + 130:.1f}" y="{legend_y - 10:.1f}" width="14" height="14" fill="#b45309" rx="2"/>',
            f'<text x="{left_origin + 150:.1f}" y="{legend_y + 1:.1f}" font-size="12" font-family="{BODY_FONT_FAMILY}">同步等待增加</text>',
            f'<rect x="{left_origin + 290:.1f}" y="{legend_y - 10:.1f}" width="14" height="14" fill="#0f766e" rx="2"/>',
            f'<text x="{left_origin + 310:.1f}" y="{legend_y + 1:.1f}" font-size="12" font-family="{BODY_FONT_FAMILY}">同步等待减少</text>',
        ]
    )
    lines.append("</svg>")
    figure_path = figures_dir / "f22_ablation_contribution.svg"
    write_text(figure_path, "\n".join(lines) + "\n")
    return [relpath(figure_path)]


def generate_f26_applicability_map(output_dir: pathlib.Path, sweep_dir: pathlib.Path) -> List[str]:
    working_rows = read_tsv_rows(sweep_dir / "sweep_summary.tsv") if (sweep_dir / "sweep_summary.tsv").is_file() else []
    stage_rows = read_csv_rows(output_dir / "data/F5_stage_length_summary.csv") if (output_dir / "data/F5_stage_length_summary.csv").is_file() else []
    sync_rows = read_csv_rows(output_dir / "data/F5_sync_frequency_summary.csv") if (output_dir / "data/F5_sync_frequency_summary.csv").is_file() else []
    fluctuation_rows = read_csv_rows(output_dir / "data/F5_backend_fluctuation_summary.csv") if (output_dir / "data/F5_backend_fluctuation_summary.csv").is_file() else []
    if not working_rows or not stage_rows or not sync_rows or not fluctuation_rows:
        return []

    figures_dir = output_dir / "figures"
    figures_dir.mkdir(parents=True, exist_ok=True)
    width = 1220
    height = 520
    margin_l = 150
    margin_t = 90
    cell_w = 240
    cell_h = 90
    columns = [
        ("工作集规模", ("alpha=50", "alpha=95-125", "alpha=150-200")),
        ("阶段长度", ("10m-12h 稳定", "1m 轻微波动", "已测窗口未见强退化")),
        ("同步频率", ("f0 / f32", "f8", "f1")),
        ("后端波动", ("0-5ms", "15ms", "40ms")),
    ]
    row_labels = ["收益保持", "敏感退化", "明显退化"]
    row_colors = ["#d1fae5", "#fef3c7", "#fee2e2"]
    text_colors = ["#065f46", "#92400e", "#991b1b"]

    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#fffdf8"/>',
        f'<text x="{width/2:.1f}" y="30" text-anchor="middle" font-size="20" font-family="{TITLE_FONT_FAMILY}">成功区间—敏感因素—退化条件地图</text>',
        f'<text x="{width/2:.1f}" y="56" text-anchor="middle" font-size="12" font-family="{BODY_FONT_FAMILY}">基于 F5 四条真实边界轴的已测点摘要，不引入新的 gate 判据</text>',
    ]

    for idx, (label, _) in enumerate(columns):
        x = margin_l + idx * cell_w
        lines.append(f'<text x="{x + cell_w/2:.1f}" y="{margin_t - 18:.1f}" text-anchor="middle" font-size="14" font-family="{BODY_FONT_FAMILY}">{label}</text>')

    for row_idx, row_label in enumerate(row_labels):
        y = margin_t + row_idx * cell_h
        lines.append(f'<text x="{margin_l - 18:.1f}" y="{y + cell_h/2 + 5:.1f}" text-anchor="end" font-size="13" font-family="{BODY_FONT_FAMILY}">{row_label}</text>')
        for col_idx, (_, values) in enumerate(columns):
            x = margin_l + col_idx * cell_w
            lines.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{cell_w - 12:.1f}" height="{cell_h - 12:.1f}" fill="{row_colors[row_idx]}" stroke="#d8d1c7" rx="8"/>')
            lines.append(f'<text x="{x + (cell_w - 12)/2:.1f}" y="{y + 34:.1f}" text-anchor="middle" font-size="15" font-family="{BODY_FONT_FAMILY}" fill="{text_colors[row_idx]}">{values[row_idx]}</text>')

    note_y = margin_t + len(row_labels) * cell_h + 24
    note_text = (
        "工作集规模列来自 bpv1 working-set sweep；阶段长度列来自 1m/10m/30m/2h/12h LT2；"
        "同步频率列来自 f0/f1/f8/f32；后端波动列来自 0/5/15/40ms delay sweep。"
    )
    lines.append(f'<text x="{margin_l:.1f}" y="{note_y:.1f}" font-size="12" font-family="{BODY_FONT_FAMILY}">{note_text}</text>')
    lines.append("</svg>")
    figure_path = figures_dir / "f26_applicability_map.svg"
    write_text(figure_path, "\n".join(lines) + "\n")
    return [relpath(figure_path)]


def generate_f23_workingset_offset_heatmap(output_dir: pathlib.Path, w4_dir: pathlib.Path) -> List[str]:
    event_paths = sorted(w4_dir.glob("suite_runs/w4/*/logs/tachyon_single_update_*.events.jsonl"))
    if not event_paths:
        return []

    raw_rows: List[Tuple[Any, ...]] = []
    max_offset_end = 0
    prepare_boundaries: List[float] = []
    x_bins = 24
    y_bins = 16
    heat: Dict[Tuple[int, int], int] = defaultdict(int)

    for event_path in event_paths:
        events = safe_read_jsonl(event_path)
        write_events = [event for event in events if str(event.get("event") or "") == "data_write"]
        if not write_events:
            continue
        sample_label = event_path.parent.parent.name
        max_ts = max(optional_float(event.get("ts_us")) or 0.0 for event in write_events)
        if max_ts <= 0.0:
            continue
        prepare_candidates = [
            (optional_float(event.get("ts_us")) or 0.0)
            for event in write_events
            if str(event.get("phase") or "") == "prepare"
        ]
        prepare_ts = max(prepare_candidates) if prepare_candidates else 0.0
        prepare_boundaries.append(prepare_ts / max_ts)
        for event in write_events:
            ts_us = optional_float(event.get("ts_us"))
            offset_bytes = optional_int(event.get("offset_bytes"))
            length_bytes = optional_int(event.get("length_bytes"))
            if ts_us is None or offset_bytes is None:
                continue
            if length_bytes is None:
                length_bytes = 0
            max_offset_end = max(max_offset_end, offset_bytes + length_bytes)
            time_pct = ts_us / max_ts
            raw_rows.append(
                (
                    sample_label,
                    relpath(event_path),
                    str(event.get("phase") or ""),
                    format_num(ts_us, 3),
                    format_num(time_pct * 100.0, 6),
                    offset_bytes,
                    format_num(offset_bytes / (1024.0 * 1024.0), 6),
                    length_bytes,
                )
            )

    if not raw_rows or max_offset_end <= 0:
        return []

    for _, _, _, _, time_pct_text, offset_bytes, _, _ in raw_rows:
        time_pct = float(time_pct_text) / 100.0
        x_bin = min(x_bins - 1, int(time_pct * x_bins))
        y_bin = min(y_bins - 1, int((float(offset_bytes) / float(max_offset_end)) * y_bins))
        heat[(y_bin, x_bin)] += 1

    data_dir = output_dir / "data"
    figures_dir = output_dir / "figures"
    data_dir.mkdir(parents=True, exist_ok=True)
    figures_dir.mkdir(parents=True, exist_ok=True)

    data_path = data_dir / "F23_workingset_offset_heatmap.csv"
    write_csv(
        data_path,
        (
            "sample_label",
            "source_event_log",
            "phase",
            "ts_us",
            "normalized_time_pct",
            "offset_bytes",
            "offset_mib",
            "length_bytes",
        ),
        raw_rows,
    )

    width = 1220
    height = 700
    margin_l = 120
    margin_r = 90
    margin_t = 110
    margin_b = 84
    plot_w = width - margin_l - margin_r
    plot_h = height - margin_t - margin_b
    cell_w = plot_w / x_bins
    cell_h = plot_h / y_bins
    max_count = max(heat.values()) if heat else 1
    prepare_boundary = fmean(prepare_boundaries) if prepare_boundaries else 0.5

    def cell_color(count: int) -> str:
        ratio = 0.0 if max_count <= 0 else min(1.0, count / max_count)
        start = (255, 247, 237)
        end = (180, 83, 9)
        rgb = tuple(int(start[idx] + (end[idx] - start[idx]) * ratio) for idx in range(3))
        return f"rgb({rgb[0]},{rgb[1]},{rgb[2]})"

    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#fffdf8"/>',
        f'<text x="{width/2:.1f}" y="34" text-anchor="middle" font-size="24" font-family="{TITLE_FONT_FAMILY}">工作集/偏移访问热力图</text>',
        f'<text x="{width/2:.1f}" y="60" text-anchor="middle" font-size="12" font-family="{BODY_FONT_FAMILY}" fill="#475569">来源：W4 CFITSIO single_update 真实事件日志，按归一化时间 × 文件偏移聚合</text>',
        f'<rect x="{margin_l:.1f}" y="{margin_t:.1f}" width="{plot_w:.1f}" height="{plot_h:.1f}" fill="#fffefb" stroke="#e7dccd"/>',
    ]

    for y_bin in range(y_bins):
        for x_bin in range(x_bins):
            count = heat.get((y_bin, x_bin), 0)
            x = margin_l + x_bin * cell_w
            y = margin_t + (y_bins - 1 - y_bin) * cell_h
            lines.append(
                f'<rect x="{x:.1f}" y="{y:.1f}" width="{cell_w + 0.4:.1f}" height="{cell_h + 0.4:.1f}" fill="{cell_color(count)}" stroke="#f4ede4" stroke-width="0.5"/>'
            )

    boundary_x = margin_l + prepare_boundary * plot_w
    lines.append(f'<line x1="{boundary_x:.1f}" y1="{margin_t:.1f}" x2="{boundary_x:.1f}" y2="{margin_t + plot_h:.1f}" stroke="#0f766e" stroke-width="2" stroke-dasharray="6 5"/>')
    lines.append(f'<text x="{boundary_x + 8:.1f}" y="{margin_t + 18:.1f}" font-size="11" font-family="{BODY_FONT_FAMILY}" fill="#0f766e">prepare/update 分界</text>')

    for tick in range(5):
        tick_pct = tick / 4.0
        x = margin_l + tick_pct * plot_w
        lines.append(f'<line x1="{x:.1f}" y1="{margin_t + plot_h:.1f}" x2="{x:.1f}" y2="{margin_t + plot_h + 6:.1f}" stroke="#6b7280"/>')
        lines.append(f'<text x="{x:.1f}" y="{margin_t + plot_h + 24:.1f}" text-anchor="middle" font-size="11" font-family="{BODY_FONT_FAMILY}">{int(tick_pct * 100)}%</text>')
    lines.append(f'<text x="{margin_l + plot_w/2:.1f}" y="{height - 24:.1f}" text-anchor="middle" font-size="13" font-family="{BODY_FONT_FAMILY}">归一化执行时间</text>')

    offset_step_mib = (max_offset_end / (1024.0 * 1024.0)) / y_bins
    for tick in range(5):
        tick_ratio = tick / 4.0
        y = margin_t + plot_h - tick_ratio * plot_h
        label_mib = tick_ratio * (max_offset_end / (1024.0 * 1024.0))
        lines.append(f'<line x1="{margin_l - 6:.1f}" y1="{y:.1f}" x2="{margin_l:.1f}" y2="{y:.1f}" stroke="#6b7280"/>')
        lines.append(f'<text x="{margin_l - 10:.1f}" y="{y + 4:.1f}" text-anchor="end" font-size="11" font-family="{BODY_FONT_FAMILY}">{label_mib:.0f}</text>')
    lines.append(
        f'<text x="26" y="{margin_t + plot_h/2:.1f}" transform="rotate(-90 26 {margin_t + plot_h/2:.1f})" text-anchor="middle" font-size="13" font-family="{BODY_FONT_FAMILY}">文件偏移 (MiB)</text>'
    )

    legend_x = width - margin_r + 12
    legend_y = margin_t
    legend_h = 220
    for idx in range(100):
        ratio = idx / 99.0
        y = legend_y + legend_h - (idx + 1) * (legend_h / 100.0)
        lines.append(f'<rect x="{legend_x:.1f}" y="{y:.1f}" width="18" height="{legend_h / 100.0 + 0.6:.1f}" fill="{cell_color(int(ratio * max_count))}" stroke="none"/>')
    lines.append(f'<rect x="{legend_x:.1f}" y="{legend_y:.1f}" width="18" height="{legend_h:.1f}" fill="none" stroke="#d6cdbf"/>')
    lines.append(f'<text x="{legend_x + 9:.1f}" y="{legend_y - 10:.1f}" text-anchor="middle" font-size="11" font-family="{BODY_FONT_FAMILY}">访问计数</text>')
    lines.append(f'<text x="{legend_x + 26:.1f}" y="{legend_y + 4:.1f}" font-size="11" font-family="{BODY_FONT_FAMILY}">{max_count}</text>')
    lines.append(f'<text x="{legend_x + 26:.1f}" y="{legend_y + legend_h:.1f}" font-size="11" font-family="{BODY_FONT_FAMILY}">0</text>')
    note_y = height - 54
    note = f"聚合样本数={len(event_paths)}；纵向分箱约 {offset_step_mib:.1f} MiB/格；原始事件行数={len(raw_rows)}。"
    lines.append(f'<text x="{margin_l:.1f}" y="{note_y:.1f}" font-size="12" font-family="{BODY_FONT_FAMILY}" fill="#475569">{svg_escape(note)}</text>')
    lines.append("</svg>")

    figure_path = figures_dir / "f23_workingset_offset_heatmap.svg"
    write_text(figure_path, "\n".join(lines) + "\n")
    return [relpath(figure_path)]


def _parse_x8_coord(row: Dict[str, str], key: str, *, context: str) -> int:
    raw = str(row.get(key) or "").strip()
    if not raw:
        raise RuntimeError(f"X8 canonical summary malformed: missing {key} ({context})")
    try:
        return int(raw)
    except ValueError as exc:
        raise RuntimeError(f"X8 canonical summary malformed: non-integer {key}={raw} ({context})") from exc


def _load_validated_x8_rows(sweep_dir: pathlib.Path) -> List[Dict[str, str]]:
    summary_path = sweep_dir / "sweep_summary.csv"
    summary_json_path = sweep_dir / "sweep_summary.json"
    decision_path = sweep_dir / "decision.out"
    plan_path = sweep_dir / "plan.csv"
    required_paths = (summary_path, summary_json_path, decision_path, plan_path)
    missing = [str(path) for path in required_paths if not path.is_file()]
    if missing:
        raise RuntimeError(f"X8 canonical artifacts missing: {', '.join(missing)}")
    if read_env_key(decision_path, "X8_JOINT_SWEEP_STATUS") != "SUCCESS":
        raise RuntimeError(f"X8 decision status is not SUCCESS: {decision_path}")

    expected_points = {
        (ws, fsync)
        for ws in X8_EXPECTED_WORKING_SET_MIB
        for fsync in X8_EXPECTED_FSYNC_INTERVAL_OPS
    }

    plan_rows = read_csv_rows(plan_path)
    if not plan_rows:
        raise RuntimeError(f"X8 canonical plan is empty: {plan_path}")
    plan_points_list = [
        (
            _parse_x8_coord(row, "working_set_mib", context=f"plan.csv line {idx}"),
            _parse_x8_coord(row, "fsync_interval_ops", context=f"plan.csv line {idx}"),
        )
        for idx, row in enumerate(plan_rows, start=2)
    ]
    if len(plan_points_list) != len(expected_points):
        raise RuntimeError(
            "X8 canonical plan row count mismatch: "
            f"expected={len(expected_points)} actual={len(plan_points_list)}"
        )
    plan_points = set(plan_points_list)
    if len(plan_points) != len(plan_points_list):
        raise RuntimeError(f"X8 canonical plan has duplicate point rows: {plan_path}")
    if plan_points != expected_points:
        raise RuntimeError(
            "X8 canonical plan point set mismatch: "
            f"expected={sorted(expected_points)} actual={sorted(plan_points)}"
        )

    success_rows = [row for row in read_csv_rows(summary_path) if str(row.get("status") or "").upper() == "SUCCESS"]
    if len(success_rows) != len(expected_points):
        raise RuntimeError(
            f"X8 canonical summary row count mismatch: expected={len(expected_points)} actual={len(success_rows)}"
        )
    summary_points = {
        (
            _parse_x8_coord(row, "working_set_mib", context=f"sweep_summary.csv line {idx}"),
            _parse_x8_coord(row, "fsync_interval_ops", context=f"sweep_summary.csv line {idx}"),
        )
        for idx, row in enumerate(success_rows, start=2)
    }
    if summary_points != expected_points:
        raise RuntimeError(
            "X8 canonical summary point set mismatch: "
            f"expected={sorted(expected_points)} actual={sorted(summary_points)}"
        )

    try:
        summary_payload = load_json(summary_json_path)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"X8 canonical summary json unreadable: {summary_json_path}") from exc
    if not isinstance(summary_payload, dict) or not summary_payload:
        raise RuntimeError(f"X8 canonical summary json is not a non-empty object: {summary_json_path}")
    if str(summary_payload.get("status") or "").upper() != "SUCCESS":
        raise RuntimeError(f"X8 canonical summary json status is not SUCCESS: {summary_json_path}")
    if int(summary_payload.get("point_count", -1)) != len(expected_points):
        raise RuntimeError(
            "X8 canonical summary json point_count mismatch: "
            f"expected={len(expected_points)} actual={summary_payload.get('point_count')}"
        )
    if int(summary_payload.get("successful_point_count", -1)) != len(expected_points):
        raise RuntimeError(
            "X8 canonical summary json successful_point_count mismatch: "
            f"expected={len(expected_points)} actual={summary_payload.get('successful_point_count')}"
        )
    payload_ws = tuple(int(value) for value in (summary_payload.get("working_set_mib") or []))
    payload_fsync = tuple(int(value) for value in (summary_payload.get("fsync_interval_ops") or []))
    if payload_ws != tuple(X8_EXPECTED_WORKING_SET_MIB):
        raise RuntimeError(
            "X8 canonical summary json working_set_mib mismatch: "
            f"expected={tuple(X8_EXPECTED_WORKING_SET_MIB)} actual={payload_ws}"
        )
    if payload_fsync != tuple(X8_EXPECTED_FSYNC_INTERVAL_OPS):
        raise RuntimeError(
            "X8 canonical summary json fsync_interval_ops mismatch: "
            f"expected={tuple(X8_EXPECTED_FSYNC_INTERVAL_OPS)} actual={payload_fsync}"
        )

    return sorted(
        success_rows,
        key=lambda row: (
            int(str(row.get("working_set_mib") or "0")),
            int(str(row.get("fsync_interval_ops") or "0")),
        ),
    )


def generate_x8_joint_sweep_heatmap(output_dir: pathlib.Path, sweep_dir: pathlib.Path) -> List[str]:
    rows = _load_validated_x8_rows(sweep_dir)

    working_set_values = sorted({int(row["working_set_mib"]) for row in rows})
    fsync_values = sorted({int(row["fsync_interval_ops"]) for row in rows})
    if not working_set_values or not fsync_values:
        return []

    data_dir = output_dir / "data"
    figures_dir = output_dir / "figures"
    data_dir.mkdir(parents=True, exist_ok=True)
    figures_dir.mkdir(parents=True, exist_ok=True)

    data_path = data_dir / "X8_workingset_sync_heatmap.csv"
    write_csv(
        data_path,
        (
            "working_set_mib",
            "total_bytes",
            "fsync_interval_ops",
            "throughput_mib_per_s",
            "sync_wait_seconds",
            "avg_latency_us",
            "p99_us",
            "elapsed_seconds",
            "run_dir",
            "result_csv",
            "aggregate_summary_json",
            "decision_out",
            "manifest_json",
            "source_sweep_dir",
        ),
        [
            (
                row.get("working_set_mib", ""),
                row.get("total_bytes", ""),
                row.get("fsync_interval_ops", ""),
                row.get("throughput_mib_per_s", ""),
                row.get("sync_wait_seconds", ""),
                row.get("avg_latency_us", ""),
                row.get("p99_us", ""),
                row.get("elapsed_seconds", ""),
                relpath(pathlib.Path(str(row.get("run_dir") or "")).resolve()) if str(row.get("run_dir") or "").strip() else "",
                relpath(pathlib.Path(str(row.get("result_csv") or "")).resolve()) if str(row.get("result_csv") or "").strip() else "",
                relpath(pathlib.Path(str(row.get("aggregate_summary_json") or "")).resolve()) if str(row.get("aggregate_summary_json") or "").strip() else "",
                relpath(pathlib.Path(str(row.get("decision_out") or "")).resolve()) if str(row.get("decision_out") or "").strip() else "",
                relpath(pathlib.Path(str(row.get("manifest_json") or "")).resolve()) if str(row.get("manifest_json") or "").strip() else "",
                relpath(sweep_dir),
            )
            for row in rows
        ],
    )

    metric_values: Dict[Tuple[int, int], Dict[str, float]] = {}
    for row in rows:
        ws = int(row["working_set_mib"])
        fsync = int(row["fsync_interval_ops"])
        metric_values[(ws, fsync)] = {
            "throughput": float(row["throughput_mib_per_s"]),
            "sync_wait": float(row["sync_wait_seconds"]),
        }

    max_throughput = max(value["throughput"] for value in metric_values.values())
    max_sync_wait = max(value["sync_wait"] for value in metric_values.values())

    def metric_color(value: float, max_value: float, palette: str) -> str:
        ratio = 0.0 if max_value <= 0 else min(1.0, value / max_value)
        if palette == "throughput":
            start = (239, 246, 255)
            end = (3, 105, 161)
        else:
            start = (255, 247, 237)
            end = (180, 83, 9)
        rgb = tuple(int(start[idx] + (end[idx] - start[idx]) * ratio) for idx in range(3))
        return f"rgb({rgb[0]},{rgb[1]},{rgb[2]})"

    width = 1320
    height = 620
    margin_l = 150
    margin_t = 110
    panel_gap = 80
    panel_w = 440
    panel_h = 320
    cell_w = panel_w / len(fsync_values)
    cell_h = panel_h / len(working_set_values)
    panels = [
        ("吞吐 (MiB/s)", "throughput", max_throughput, 0),
        ("同步等待 (s)", "sync_wait", max_sync_wait, panel_w + panel_gap),
    ]

    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#fffdf8"/>',
        f'<text x="{width/2:.1f}" y="34" text-anchor="middle" font-size="24" font-family="{TITLE_FONT_FAMILY}">工作集规模 × 同步频率二维热力图</text>',
        f'<text x="{width/2:.1f}" y="60" text-anchor="middle" font-size="12" font-family="{BODY_FONT_FAMILY}" fill="#475569">来源：tachyon sequential 联合 sweep，working_set_mib × fsync_interval_ops 的真实测量均值</text>',
    ]

    for panel_title, metric_key, max_value, x_offset in panels:
        panel_x = margin_l + x_offset
        panel_y = margin_t
        lines.append(f'<text x="{panel_x + panel_w/2:.1f}" y="{panel_y - 18:.1f}" text-anchor="middle" font-size="16" font-family="{BODY_FONT_FAMILY}">{panel_title}</text>')
        lines.append(f'<rect x="{panel_x:.1f}" y="{panel_y:.1f}" width="{panel_w:.1f}" height="{panel_h:.1f}" fill="#fffefb" stroke="#e7dccd"/>')
        for row_idx, ws in enumerate(reversed(working_set_values)):
            y = panel_y + row_idx * cell_h
            lines.append(f'<text x="{panel_x - 14:.1f}" y="{y + cell_h/2 + 4:.1f}" text-anchor="end" font-size="12" font-family="{BODY_FONT_FAMILY}">{ws} MiB</text>')
            for col_idx, fsync in enumerate(fsync_values):
                x = panel_x + col_idx * cell_w
                value = metric_values[(ws, fsync)][metric_key]
                fill = metric_color(value, max_value, metric_key)
                lines.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{cell_w:.1f}" height="{cell_h:.1f}" fill="{fill}" stroke="#f5eee7"/>')
                text_color = "#ffffff" if value > max_value * 0.55 else "#111827"
                value_text = f"{value:.1f}" if metric_key == "throughput" else f"{value:.2f}"
                lines.append(f'<text x="{x + cell_w/2:.1f}" y="{y + cell_h/2 + 4:.1f}" text-anchor="middle" font-size="12" font-family="{BODY_FONT_FAMILY}" fill="{text_color}">{value_text}</text>')
        for col_idx, fsync in enumerate(fsync_values):
            x = panel_x + col_idx * cell_w + cell_w / 2.0
            lines.append(f'<text x="{x:.1f}" y="{panel_y + panel_h + 24:.1f}" text-anchor="middle" font-size="12" font-family="{BODY_FONT_FAMILY}">{fsync}</text>')
        lines.append(f'<text x="{panel_x + panel_w/2:.1f}" y="{panel_y + panel_h + 50:.1f}" text-anchor="middle" font-size="13" font-family="{BODY_FONT_FAMILY}">fsync_interval_ops</text>')

        legend_x = panel_x + panel_w + 16
        legend_y = panel_y + 14
        legend_h = 180
        for idx in range(100):
            ratio = idx / 99.0
            y = legend_y + legend_h - (idx + 1) * (legend_h / 100.0)
            lines.append(
                f'<rect x="{legend_x:.1f}" y="{y:.1f}" width="14" height="{legend_h / 100.0 + 0.6:.1f}" fill="{metric_color(ratio * max_value, max_value, metric_key)}" stroke="none"/>'
            )
        lines.append(f'<rect x="{legend_x:.1f}" y="{legend_y:.1f}" width="14" height="{legend_h:.1f}" fill="none" stroke="#d6cdbf"/>')
        lines.append(f'<text x="{legend_x + 22:.1f}" y="{legend_y + 4:.1f}" font-size="11" font-family="{BODY_FONT_FAMILY}">{max_value:.1f}</text>')
        lines.append(f'<text x="{legend_x + 22:.1f}" y="{legend_y + legend_h:.1f}" font-size="11" font-family="{BODY_FONT_FAMILY}">0</text>')

    lines.append(
        f'<text x="42" y="{margin_t + panel_h/2:.1f}" transform="rotate(-90 42 {margin_t + panel_h/2:.1f})" text-anchor="middle" font-size="13" font-family="{BODY_FONT_FAMILY}">working_set_mib</text>'
    )
    note = f"联合 sweep 根目录：{relpath(sweep_dir)}；点位数={len(rows)}。"
    lines.append(f'<text x="{margin_l:.1f}" y="{height - 28:.1f}" font-size="12" font-family="{BODY_FONT_FAMILY}" fill="#475569">{svg_escape(note)}</text>')
    lines.append("</svg>")

    figure_path = figures_dir / "x8_workingset_sync_heatmap.svg"
    write_text(figure_path, "\n".join(lines) + "\n")
    return [relpath(figure_path)]


def generate_x5_ke6_fault_heatmap(output_dir: pathlib.Path, ke6_dir: pathlib.Path) -> List[str]:
    table_path = output_dir / "tables/T4_ke6_fault_matrix.csv"
    if not table_path.is_file():
        return []
    rows = read_csv_rows(table_path)
    if not rows:
        return []

    figures_dir = output_dir / "figures"
    figures_dir.mkdir(parents=True, exist_ok=True)
    width = 1180
    height = 150 + len(rows) * 48
    margin_l = 260
    margin_t = 90
    cell_w = 150
    cell_h = 34
    columns = [
        ("fault_stage", "故障阶段"),
        ("actual_result", "实际结果"),
        ("recover_result", "恢复结果"),
        ("final_result", "最终判定"),
        ("contract_ok", "契约符合"),
    ]
    color_map = {
        "runtime": "#dbeafe",
        "recover": "#ede9fe",
        "verify": "#e5e7eb",
        "recover_success_and_restart_ready": "#d1fae5",
        "runtime_fault_observed": "#bfdbfe",
        "recover_fault_observed": "#fde68a",
        "verify_fault_observed": "#e5e7eb",
        "explicit_env_block": "#fed7aa",
        "success": "#d1fae5",
        "expected_fault": "#fef3c7",
        "PASS": "#bbf7d0",
        "FAIL": "#fecaca",
        "NA": "#f3f4f6",
    }

    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#fffdf8"/>',
        f'<text x="{width/2:.1f}" y="30" text-anchor="middle" font-size="20" font-family="{TITLE_FONT_FAMILY}">KE6 故障矩阵热力图</text>',
        f'<text x="{width/2:.1f}" y="56" text-anchor="middle" font-size="12" font-family="{BODY_FONT_FAMILY}">基于 product-scope KE6 实测矩阵摘要</text>',
    ]

    for idx, (_, col_label) in enumerate(columns):
        x = margin_l + idx * cell_w
        lines.append(f'<text x="{x + cell_w/2:.1f}" y="{margin_t - 18:.1f}" text-anchor="middle" font-size="13" font-family="{BODY_FONT_FAMILY}">{col_label}</text>')

    for row_idx, row in enumerate(rows):
        y = margin_t + row_idx * 48
        scenario = str(row.get("scenario") or "")
        lines.append(f'<text x="{margin_l - 16:.1f}" y="{y + 22:.1f}" text-anchor="end" font-size="12" font-family="{BODY_FONT_FAMILY}">{scenario}</text>')
        for col_idx, (field, _) in enumerate(columns):
            value = str(row.get(field) or "")
            x = margin_l + col_idx * cell_w
            fill = color_map.get(value, "#f8fafc")
            lines.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{cell_w - 10:.1f}" height="{cell_h:.1f}" fill="{fill}" stroke="#d8d1c7" rx="6"/>')
            lines.append(f'<text x="{x + (cell_w - 10)/2:.1f}" y="{y + 21:.1f}" text-anchor="middle" font-size="11" font-family="{BODY_FONT_FAMILY}">{value}</text>')

    legend_items = [
        ("runtime", "#dbeafe"),
        ("recover", "#ede9fe"),
        ("verify", "#e5e7eb"),
        ("recover_success_and_restart_ready", "#d1fae5"),
        ("recover_fault_observed", "#fde68a"),
        ("runtime_fault_observed", "#bfdbfe"),
        ("explicit_env_block", "#fed7aa"),
        ("PASS", "#bbf7d0"),
    ]
    legend_y = height - 26
    legend_x = margin_l
    for idx, (label, color) in enumerate(legend_items):
        x = legend_x + idx * 135
        lines.append(f'<rect x="{x:.1f}" y="{legend_y - 12:.1f}" width="14" height="14" fill="{color}" rx="2"/>')
        lines.append(f'<text x="{x + 20:.1f}" y="{legend_y:.1f}" font-size="11" font-family="{BODY_FONT_FAMILY}">{label}</text>')

    lines.append("</svg>")
    figure_path = figures_dir / "x5_ke6_fault_heatmap.svg"
    write_text(figure_path, "\n".join(lines) + "\n")
    return [relpath(figure_path)]


def collect_f5_stage_length_rows(stage_runs: Sequence[Tuple[str, pathlib.Path]]) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for duration_label, run_dir in stage_runs:
        summary_path = run_dir / "summary.json"
        matrix_path = run_dir / "matrix_summary.tsv"
        if not summary_path.is_file() or not matrix_path.is_file():
            continue
        summary = load_json(summary_path)
        if str(summary.get("final_status") or "").upper() != "SUCCESS":
            continue
        if str(summary.get("decision") or "").upper() != "PASS":
            continue

        matrix_rows = read_tsv_rows(matrix_path)
        if not matrix_rows:
            continue
        row = matrix_rows[0]
        target_sec = optional_float(first_non_empty(row.get("target_sec"), row.get("bench_duration_sec")))
        io_size_bytes = optional_float(row.get("io_size_bytes"))
        total_ops = sum(
            optional_int(row.get(field)) or 0
            for field in (
                "bench_seq_read_ops_total",
                "bench_rand_read_ops_total",
                "bench_hot_write_ops_total",
                "bench_cold_write_ops_total",
            )
        )
        derived_throughput_mib_per_s = None
        if target_sec not in (None, 0.0) and io_size_bytes not in (None, 0.0) and total_ops > 0:
            derived_throughput_mib_per_s = (
                (float(total_ops) * float(io_size_bytes)) / (1024.0 * 1024.0 * float(target_sec))
            )

        tail_path = resolve_artifact_path(row.get("tail_latency_timeseries"), base_dir=run_dir)
        tail_rows = read_csv_rows(tail_path) if tail_path.is_file() else []
        tail_last = tail_rows[-1] if tail_rows else {}
        read_p99_us = optional_float(tail_last.get("read_p99_us"))

        rows.append(
            {
                "duration_label": duration_label,
                "duration_minutes": None if target_sec is None else float(target_sec) / 60.0,
                "duration_seconds": target_sec,
                "run_id": str(summary.get("run_id") or run_dir.name),
                "decision": str(summary.get("decision") or ""),
                "final_status": str(summary.get("final_status") or ""),
                "profile": str(row.get("profile") or ""),
                "derived_throughput_mib_per_s": derived_throughput_mib_per_s,
                "read_p99_us": read_p99_us,
                "tail_latency_timeseries": relpath(tail_path),
                "matrix_summary_tsv": relpath(matrix_path),
                "summary_json": relpath(summary_path),
                "run_dir": relpath(run_dir),
            }
        )
    rows.sort(key=lambda item: (item["duration_seconds"] or 0.0, item["duration_label"]))
    return rows


def collect_f5_sync_frequency_rows(sync_runs: Sequence[Tuple[str, int, pathlib.Path]]) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for label, fsync_interval_ops, run_dir in sync_runs:
        result_csv = run_dir / "results.csv"
        aggregate_path = run_dir / "aggregate_summary.json"
        decision_path = run_dir / "decision.out"
        manifest_path = run_dir / "manifest.json"
        if not result_csv.is_file() or not aggregate_path.is_file() or not decision_path.is_file() or not manifest_path.is_file():
            continue
        derived_rows = [
            row
            for row in build_thesis_derived_rows(run_dir)
            if row.get("backend") == "tachyon" and row.get("workload") == "sequential" and row.get("status") == "ok"
        ]
        summary = summarize_t5_run_rows(derived_rows).get("sequential")
        if not summary:
            continue
        rows.append(
            {
                "label": label,
                "fsync_interval_ops": fsync_interval_ops,
                "throughput_mib_per_s": summary.get("throughput_mib_per_s"),
                "elapsed_seconds": summary.get("elapsed_seconds"),
                "avg_latency_us": summary.get("avg_latency_us"),
                "p95_us": summary.get("p95_us"),
                "p99_us": summary.get("p99_us"),
                "sync_wait_seconds": summary.get("sync_wait_seconds"),
                "run_dir": relpath(run_dir),
                "result_csv": relpath(result_csv),
                "aggregate_summary_json": relpath(aggregate_path),
                "decision_out": relpath(decision_path),
                "manifest_json": relpath(manifest_path),
            }
        )
    rows.sort(key=lambda item: (item["fsync_interval_ops"], item["label"]))
    return rows


def collect_f5_backend_fluctuation_rows(fluctuation_dir: pathlib.Path) -> List[Dict[str, Any]]:
    summary_path = fluctuation_dir / "sweep_summary.csv"
    decision_path = fluctuation_dir / "decision.out"
    manifest_path = fluctuation_dir / "manifest.json"
    if not summary_path.is_file() or not decision_path.is_file() or not manifest_path.is_file():
        return []
    if read_env_key(decision_path, "F5_BACKEND_FLUCTUATION_STATUS") != "SUCCESS":
        return []

    rows: List[Dict[str, Any]] = []
    for row in read_csv_rows(summary_path):
        if str(row.get("suite_status") or "").upper() != "SUCCESS":
            continue
        rows.append(
            {
                "label": str(row.get("label") or ""),
                "delay_ms": optional_float(row.get("delay_ms")),
                "jitter_ms": optional_float(row.get("jitter_ms")),
                "throughput_mib_per_s": optional_float(row.get("throughput_mib_per_s")),
                "elapsed_seconds": optional_float(row.get("elapsed_seconds")),
                "avg_latency_us": optional_float(row.get("avg_latency_us")),
                "p95_us": optional_float(row.get("p95_us")),
                "p99_us": optional_float(row.get("p99_us")),
                "sync_wait_seconds": optional_float(row.get("sync_wait_seconds")),
                "suite_status": str(row.get("suite_status") or ""),
                "failed_cases": str(row.get("failed_cases") or ""),
                "run_dir": relpath(pathlib.Path(str(row.get("run_dir") or ""))),
                "result_csv": relpath(pathlib.Path(str(row.get("result_csv") or ""))),
                "aggregate_summary_json": relpath(pathlib.Path(str(row.get("aggregate_summary_json") or ""))),
                "decision_out": relpath(pathlib.Path(str(row.get("decision_out") or ""))),
                "manifest_json": relpath(pathlib.Path(str(row.get("manifest_json") or ""))),
                "runner_stdout": relpath(pathlib.Path(str(row.get("runner_stdout") or ""))),
                "runner_stderr": relpath(pathlib.Path(str(row.get("runner_stderr") or ""))),
            }
        )
    rows.sort(key=lambda item: ((item["delay_ms"] or 0.0), (item["jitter_ms"] or 0.0), item["label"]))
    return rows


def collect_f5_backend_fluctuation_sample_rows(fluctuation_dir: pathlib.Path) -> List[Dict[str, Any]]:
    palette = ["#0f766e", "#1d4ed8", "#b45309", "#7c3aed", "#dc2626", "#475569"]
    sample_rows: List[Dict[str, Any]] = []
    group_rows = collect_f5_backend_fluctuation_rows(fluctuation_dir)
    for index, group in enumerate(group_rows):
        result_csv = REPO_ROOT / str(group["result_csv"])
        if not result_csv.is_file():
            continue
        color = palette[index % len(palette)]
        for row in read_csv_rows(result_csv):
            if str(row.get("backend") or "").strip() != "tachyon":
                continue
            if str(row.get("sample_kind") or "").strip() != "measured":
                continue
            if str(row.get("status") or "").strip() != "ok":
                continue
            queue_depth_peak = optional_float(row.get("mpu_queue_depth_peak"))
            queue_depth_sum = optional_float(row.get("mpu_queue_depth_sum"))
            queue_depth_samples = optional_float(row.get("mpu_queue_depth_samples"))
            barrier_seconds = optional_float(row.get("barrier_seconds"))
            throughput = optional_float(row.get("throughput_mib_per_s"))
            file_pending_remote_commit_pages = optional_float(
                row.get("file_pending_remote_commit_pages")
            )
            pool_total_pages = optional_float(row.get("pool_total_pages"))
            dirty_ratio = None
            if file_pending_remote_commit_pages is not None and pool_total_pages not in (None, 0.0):
                dirty_ratio = file_pending_remote_commit_pages / pool_total_pages
            queue_depth_mean = None
            if queue_depth_sum is not None and queue_depth_samples not in (None, 0.0):
                queue_depth_mean = queue_depth_sum / queue_depth_samples
            sample_rows.append(
                {
                    "label": group["label"],
                    "delay_ms": group["delay_ms"],
                    "jitter_ms": group["jitter_ms"],
                    "sample_index": optional_int(row.get("sample_index")),
                    "sample_sequence": optional_int(row.get("sample_sequence")),
                    "temperature_label": str(row.get("temperature_label") or ""),
                    "queue_depth_peak": queue_depth_peak,
                    "queue_depth_mean": queue_depth_mean,
                    "sync_wait_seconds": barrier_seconds,
                    "throughput_mib_per_s": throughput,
                    "dirty_pages": file_pending_remote_commit_pages,
                    "pool_total_pages": pool_total_pages,
                    "dirty_ratio": dirty_ratio,
                    "point_label": f"{group['label']}-s{row.get('sample_index')}",
                    "color": color,
                    "result_csv": relpath(result_csv),
                }
            )
    sample_rows.sort(
        key=lambda item: (
            item["delay_ms"] if item["delay_ms"] is not None else -1.0,
            item["sample_sequence"] if item["sample_sequence"] is not None else 999999,
            item["point_label"],
        )
    )
    return sample_rows


def write_f5_stage_length_summary(output_dir: pathlib.Path,
                                  stage_runs: Sequence[Tuple[str, pathlib.Path]]) -> pathlib.Path:
    rows = collect_f5_stage_length_rows(stage_runs)
    path = output_dir / "data/F5_stage_length_summary.csv"
    write_csv(
        path,
        (
            "duration_label",
            "duration_minutes",
            "duration_seconds",
            "run_id",
            "decision",
            "final_status",
            "profile",
            "derived_throughput_mib_per_s",
            "read_p99_us",
            "run_dir",
            "summary_json",
            "matrix_summary_tsv",
            "tail_latency_timeseries",
        ),
        [
            (
                row["duration_label"],
                format_num(row["duration_minutes"], 3),
                format_num(row["duration_seconds"], 3),
                row["run_id"],
                row["decision"],
                row["final_status"],
                row["profile"],
                format_num(row["derived_throughput_mib_per_s"], 6),
                format_num(row["read_p99_us"], 6),
                row["run_dir"],
                row["summary_json"],
                row["matrix_summary_tsv"],
                row["tail_latency_timeseries"],
            )
            for row in rows
        ],
    )
    return path


def write_f5_sync_frequency_summary(output_dir: pathlib.Path,
                                    sync_runs: Sequence[Tuple[str, int, pathlib.Path]]) -> pathlib.Path:
    rows = collect_f5_sync_frequency_rows(sync_runs)
    path = output_dir / "data/F5_sync_frequency_summary.csv"
    write_csv(
        path,
        (
            "label",
            "fsync_interval_ops",
            "throughput_mib_per_s",
            "elapsed_seconds",
            "avg_latency_us",
            "p95_us",
            "p99_us",
            "sync_wait_seconds",
            "run_dir",
            "result_csv",
            "aggregate_summary_json",
            "decision_out",
            "manifest_json",
        ),
        [
            (
                row["label"],
                row["fsync_interval_ops"],
                format_num(row["throughput_mib_per_s"], 6),
                format_num(row["elapsed_seconds"], 6),
                format_num(row["avg_latency_us"], 6),
                format_num(row["p95_us"], 6),
                format_num(row["p99_us"], 6),
                format_num(row["sync_wait_seconds"], 6),
                row["run_dir"],
                row["result_csv"],
                row["aggregate_summary_json"],
                row["decision_out"],
                row["manifest_json"],
            )
            for row in rows
        ],
    )
    return path


def write_f5_backend_fluctuation_summary(output_dir: pathlib.Path,
                                         fluctuation_dir: pathlib.Path) -> pathlib.Path:
    rows = collect_f5_backend_fluctuation_rows(fluctuation_dir)
    path = output_dir / "data/F5_backend_fluctuation_summary.csv"
    write_csv(
        path,
        (
            "label",
            "delay_ms",
            "jitter_ms",
            "throughput_mib_per_s",
            "elapsed_seconds",
            "avg_latency_us",
            "p95_us",
            "p99_us",
            "sync_wait_seconds",
            "suite_status",
            "failed_cases",
            "run_dir",
            "result_csv",
            "aggregate_summary_json",
            "decision_out",
            "manifest_json",
            "runner_stdout",
            "runner_stderr",
        ),
        [
            (
                row["label"],
                format_num(row["delay_ms"], 3),
                format_num(row["jitter_ms"], 3),
                format_num(row["throughput_mib_per_s"], 6),
                format_num(row["elapsed_seconds"], 6),
                format_num(row["avg_latency_us"], 6),
                format_num(row["p95_us"], 6),
                format_num(row["p99_us"], 6),
                format_num(row["sync_wait_seconds"], 6),
                row["suite_status"],
                row["failed_cases"],
                row["run_dir"],
                row["result_csv"],
                row["aggregate_summary_json"],
                row["decision_out"],
                row["manifest_json"],
                row["runner_stdout"],
                row["runner_stderr"],
            )
            for row in rows
        ],
    )
    return path


def generate_f5_figures(output_dir: pathlib.Path,
                        sweep_dir: pathlib.Path,
                        stage_runs: Sequence[Tuple[str, pathlib.Path]]) -> List[str]:
    rows = read_tsv_rows(sweep_dir / "sweep_summary.tsv")
    figures_dir = output_dir / "figures"
    figures_dir.mkdir(parents=True, exist_ok=True)

    grouped: Dict[str, List[Tuple[float, float]]] = {"auto": [], "off": []}
    grouped_p99: Dict[str, List[Tuple[float, float]]] = {"auto": [], "off": []}
    for row in rows:
        mode = row["bp_mode"]
        try:
            alpha = float(row["alpha_pct"])
            tp = float(row["throughput_mib_per_s"])
            p99 = float(row["read_p99_us"])
        except ValueError:
            continue
        grouped.setdefault(mode, []).append((alpha, tp))
        grouped_p99.setdefault(mode, []).append((alpha, p99))
    for values in grouped.values():
        values.sort()
    for values in grouped_p99.values():
        values.sort()

    throughput_svg = svg_line_chart("F5-1 Working-Set 对吞吐的影响", grouped, "MiB/s", "alpha_pct")
    throughput_path = figures_dir / "f5_workingset_throughput.svg"
    write_text(throughput_path, throughput_svg)
    p99_svg = svg_line_chart("F5-2 Working-Set 对 read p99 的影响", grouped_p99, "us", "alpha_pct")
    p99_path = figures_dir / "f5_workingset_read_p99.svg"
    write_text(p99_path, p99_svg)
    written = [relpath(throughput_path), relpath(p99_path)]

    stage_rows = collect_f5_stage_length_rows(stage_runs)
    if stage_rows:
        stage_throughput = {
            "lt2": [
                (float(row["duration_minutes"]), float(row["derived_throughput_mib_per_s"]))
                for row in stage_rows
                if row["duration_minutes"] is not None and row["derived_throughput_mib_per_s"] is not None
            ]
        }
        stage_read_p99 = {
            "lt2": [
                (float(row["duration_minutes"]), float(row["read_p99_us"]))
                for row in stage_rows
                if row["duration_minutes"] is not None and row["read_p99_us"] is not None
            ]
        }
        stage_tp_svg = svg_line_chart(
            "F5-3 LT2 阶段长度对派生吞吐的影响",
            stage_throughput,
            "MiB/s",
            "stage_length_minutes",
            {"lt2": "#1d4ed8"},
        )
        stage_tp_path = figures_dir / "f5_stage_length_throughput.svg"
        write_text(stage_tp_path, stage_tp_svg)
        written.append(relpath(stage_tp_path))

        stage_p99_svg = svg_line_chart(
            "F5-4 LT2 阶段长度对 read p99 的影响",
            stage_read_p99,
            "us",
            "stage_length_minutes",
            {"lt2": "#1d4ed8"},
        )
        stage_p99_path = figures_dir / "f5_stage_length_read_p99.svg"
        write_text(stage_p99_path, stage_p99_svg)
        written.append(relpath(stage_p99_path))

    return written


def generate_f5_sync_frequency_figures(output_dir: pathlib.Path,
                                       sync_runs: Sequence[Tuple[str, int, pathlib.Path]]) -> List[str]:
    rows = collect_f5_sync_frequency_rows(sync_runs)
    if not rows:
        return []
    figures_dir = output_dir / "figures"
    figures_dir.mkdir(parents=True, exist_ok=True)

    throughput_series = {
        "gateway": [
            (float(row["fsync_interval_ops"]), float(row["throughput_mib_per_s"]))
            for row in rows
            if row["throughput_mib_per_s"] is not None
        ]
    }
    sync_wait_series = {
        "gateway": [
            (float(row["fsync_interval_ops"]), float(row["sync_wait_seconds"]))
            for row in rows
            if row["sync_wait_seconds"] is not None
        ]
    }
    written: List[str] = []
    throughput_svg = svg_line_chart(
        "F5-5 同步频率对吞吐的影响",
        throughput_series,
        "MiB/s",
        "fsync_interval_ops",
        {"gateway": "#7c3aed"},
    )
    throughput_path = figures_dir / "f5_sync_frequency_throughput.svg"
    write_text(throughput_path, throughput_svg)
    written.append(relpath(throughput_path))

    sync_wait_svg = svg_line_chart(
        "F5-6 同步频率对同步等待的影响",
        sync_wait_series,
        "seconds",
        "fsync_interval_ops",
        {"gateway": "#c2410c"},
    )
    sync_wait_path = figures_dir / "f5_sync_frequency_sync_wait.svg"
    write_text(sync_wait_path, sync_wait_svg)
    written.append(relpath(sync_wait_path))
    return written


def generate_f5_backend_fluctuation_figures(output_dir: pathlib.Path,
                                            fluctuation_dir: pathlib.Path) -> List[str]:
    rows = collect_f5_backend_fluctuation_rows(fluctuation_dir)
    if not rows:
        return []
    figures_dir = output_dir / "figures"
    figures_dir.mkdir(parents=True, exist_ok=True)

    throughput_series = {
        "gateway": [
            (float(row["delay_ms"]), float(row["throughput_mib_per_s"]))
            for row in rows
            if row["delay_ms"] is not None and row["throughput_mib_per_s"] is not None
        ]
    }
    sync_wait_series = {
        "gateway": [
            (float(row["delay_ms"]), float(row["sync_wait_seconds"]))
            for row in rows
            if row["delay_ms"] is not None and row["sync_wait_seconds"] is not None
        ]
    }
    written: List[str] = []
    throughput_svg = svg_line_chart(
        "F5-7 后端波动对吞吐的影响",
        throughput_series,
        "MiB/s",
        "delay_ms",
        {"gateway": "#0f766e"},
    )
    throughput_path = figures_dir / "f5_backend_fluctuation_throughput.svg"
    write_text(throughput_path, throughput_svg)
    written.append(relpath(throughput_path))

    sync_wait_svg = svg_line_chart(
        "F5-8 后端波动对同步等待的影响",
        sync_wait_series,
        "seconds",
        "delay_ms",
        {"gateway": "#c2410c"},
    )
    sync_wait_path = figures_dir / "f5_backend_fluctuation_sync_wait.svg"
    write_text(sync_wait_path, sync_wait_svg)
    written.append(relpath(sync_wait_path))

    x9_svg = svg_line_chart(
        "后端波动与同步等待",
        sync_wait_series,
        "seconds",
        "delay_ms",
        {"gateway": "#c2410c"},
    )
    x9_path = figures_dir / "x9_backend_fluctuation_sync_wait.svg"
    write_text(x9_path, x9_svg)
    written.append(relpath(x9_path))

    sample_rows = collect_f5_backend_fluctuation_sample_rows(fluctuation_dir)
    if sample_rows:
        data_dir = output_dir / "data"
        data_dir.mkdir(parents=True, exist_ok=True)

        x6_data_path = data_dir / "X6_queue_depth_sync_wait_correlation.csv"
        write_csv(
            x6_data_path,
            (
                "label",
                "delay_ms",
                "jitter_ms",
                "sample_index",
                "sample_sequence",
                "temperature_label",
                "queue_depth_peak",
                "queue_depth_mean",
                "sync_wait_seconds",
                "point_label",
                "result_csv",
            ),
            [
                (
                    row["label"],
                    format_num(row["delay_ms"], 3),
                    format_num(row["jitter_ms"], 3),
                    row["sample_index"],
                    row["sample_sequence"],
                    row["temperature_label"],
                    format_num(row["queue_depth_peak"], 6),
                    format_num(row["queue_depth_mean"], 6),
                    format_num(row["sync_wait_seconds"], 6),
                    row["point_label"],
                    row["result_csv"],
                )
                for row in sample_rows
            ],
        )
        x6_svg = svg_scatter_chart(
            "队列深度峰值与同步等待",
            sample_rows,
            x_key="queue_depth_peak",
            y_key="sync_wait_seconds",
            x_label="队列深度峰值",
            y_label="同步等待 / barrier 时间 (s)",
        )
        if x6_svg:
            x6_path = figures_dir / "x6_queue_depth_sync_wait_correlation.svg"
            write_text(x6_path, x6_svg)
            written.append(relpath(x6_path))

        x7_data_path = data_dir / "X7_dirty_ratio_throughput_correlation.csv"
        write_csv(
            x7_data_path,
            (
                "label",
                "delay_ms",
                "jitter_ms",
                "sample_index",
                "sample_sequence",
                "temperature_label",
                "dirty_pages",
                "pool_total_pages",
                "dirty_ratio",
                "throughput_mib_per_s",
                "point_label",
                "result_csv",
            ),
            [
                (
                    row["label"],
                    format_num(row["delay_ms"], 3),
                    format_num(row["jitter_ms"], 3),
                    row["sample_index"],
                    row["sample_sequence"],
                    row["temperature_label"],
                    format_num(row["dirty_pages"], 6),
                    format_num(row["pool_total_pages"], 6),
                    format_num(row["dirty_ratio"], 6),
                    format_num(row["throughput_mib_per_s"], 6),
                    row["point_label"],
                    row["result_csv"],
                )
                for row in sample_rows
            ],
        )
        x7_svg = svg_scatter_chart(
            "脏页占比与吞吐",
            sample_rows,
            x_key="dirty_ratio",
            y_key="throughput_mib_per_s",
            x_label="脏页占比 (dirty_pages / pool_total_pages)",
            y_label="吞吐 (MiB/s)",
        )
        if x7_svg:
            x7_path = figures_dir / "x7_dirty_ratio_throughput_correlation.svg"
            write_text(x7_path, x7_svg)
            written.append(relpath(x7_path))
    return written


def build_f5_index(output_dir: pathlib.Path,
                   sweep_dir: pathlib.Path,
                   stage_runs: Sequence[Tuple[str, pathlib.Path]],
                   stage_summary_csv: pathlib.Path,
                   fluctuation_dir: pathlib.Path,
                   fluctuation_summary_csv: pathlib.Path,
                   sync_summary_csv: pathlib.Path,
                    sync_runs: Sequence[Tuple[str, int, pathlib.Path]]) -> List[Tuple[str, str]]:
    rows = [
        ("working_set_sweep_summary_tsv", relpath(sweep_dir / "sweep_summary.tsv")),
        ("working_set_sweep_summary_json", relpath(sweep_dir / "sweep_summary.json")),
        ("stage_length_summary_csv", relpath(stage_summary_csv)),
        ("backend_fluctuation_decision_out", relpath(fluctuation_dir / "decision.out")),
        ("backend_fluctuation_manifest_json", relpath(fluctuation_dir / "manifest.json")),
        ("backend_fluctuation_summary_csv", relpath(fluctuation_summary_csv)),
        ("backend_fluctuation_summary_json", relpath(fluctuation_dir / "sweep_summary.json")),
        ("sync_frequency_summary_csv", relpath(sync_summary_csv)),
    ]
    for duration_label, run_dir in stage_runs:
        if (run_dir / "summary.json").is_file():
            rows.append((f"stage_length_{duration_label}_summary_json", relpath(run_dir / "summary.json")))
        if (run_dir / "matrix_summary.tsv").is_file():
            rows.append((f"stage_length_{duration_label}_matrix_summary_tsv", relpath(run_dir / "matrix_summary.tsv")))
    for row in collect_f5_backend_fluctuation_rows(fluctuation_dir):
        label = str(row["label"])
        rows.append((f"backend_fluctuation_{label}_result_csv", row["result_csv"]))
        rows.append((f"backend_fluctuation_{label}_aggregate_summary_json", row["aggregate_summary_json"]))
        rows.append((f"backend_fluctuation_{label}_runner_stdout", row["runner_stdout"]))
        rows.append((f"backend_fluctuation_{label}_runner_stderr", row["runner_stderr"]))
    for label, fsync_interval_ops, run_dir in sync_runs:
        if (run_dir / "decision.out").is_file():
            rows.append((f"sync_frequency_{label}_decision_out", relpath(run_dir / "decision.out")))
        if (run_dir / "results.csv").is_file():
            rows.append((f"sync_frequency_{label}_results_csv", relpath(run_dir / "results.csv")))
        if (run_dir / "aggregate_summary.json").is_file():
            rows.append((f"sync_frequency_{label}_aggregate_summary_json", relpath(run_dir / "aggregate_summary.json")))
    write_csv(output_dir / "indexes/f5_index.csv", ("artifact", "path"), rows)
    return rows


def build_data_indexes(output_dir: pathlib.Path,
                       thesis_dir: pathlib.Path,
                       realworld_dir: pathlib.Path,
                       w4_dir: pathlib.Path,
                       recovery_dir: pathlib.Path,
                       ke6_dir: pathlib.Path,
                       fluctuation_dir: pathlib.Path,
                       t5_completed: bool,
                       runtime_context: Optional[Dict[str, Any]] = None) -> None:
    rows = [
        ("thesis_results_csv", relpath(thesis_dir / "results.csv")),
        ("thesis_aggregate_summary", relpath(thesis_dir / "aggregate_summary.json")),
        ("thesis_logs_dir", relpath(thesis_dir / "logs")),
        ("realworld_results_csv", relpath(realworld_dir / "results.csv")),
        ("realworld_aggregate_summary", relpath(realworld_dir / "aggregate_summary.json")),
        ("realworld_logs_dir", relpath(realworld_dir / "logs")),
        ("w4_protocol_summary", relpath(w4_dir / "protocol_summary.json")),
        ("w4_suite_runs_dir", relpath(w4_dir / "suite_runs/w4")),
        ("w4_event_logs_dir", relpath(w4_dir / "suite_runs/w4")),
        ("recovery_result_json", relpath(recovery_dir / "result.json")),
        ("recovery_decision", relpath(recovery_dir / "decision.out")),
        ("recovery_phase_snapshots_dir", relpath(recovery_dir / "phase_snapshots")),
        ("ke6_result_json", relpath(ke6_dir / "result.json")),
        ("ke6_result_tsv", relpath(ke6_dir / "result.tsv")),
        ("f5_stage_length_summary_csv", relpath(output_dir / "data/F5_stage_length_summary.csv")),
        ("f5_backend_fluctuation_summary_csv", relpath(output_dir / "data/F5_backend_fluctuation_summary.csv")),
        ("f5_sync_frequency_summary_csv", relpath(output_dir / "data/F5_sync_frequency_summary.csv")),
        ("x8_joint_sweep_dir", relpath(DEFAULT_X8_JOINT_SWEEP_DIR)),
        ("x6_queue_depth_sync_wait_csv", relpath(output_dir / "data/X6_queue_depth_sync_wait_correlation.csv")),
        ("x7_dirty_ratio_throughput_csv", relpath(output_dir / "data/X7_dirty_ratio_throughput_correlation.csv")),
        ("f23_workingset_offset_heatmap_csv", relpath(output_dir / "data/F23_workingset_offset_heatmap.csv")),
        ("x8_workingset_sync_heatmap_csv", relpath(output_dir / "data/X8_workingset_sync_heatmap.csv")),
        ("f15_frontend_resource_evolution_csv", relpath(output_dir / "data/F15_frontend_resource_evolution.csv")),
        ("f16_backend_writeback_evolution_csv", relpath(output_dir / "data/F16_backend_writeback_evolution.csv")),
        ("f22_ablation_contribution_csv", relpath(output_dir / "data/F22_ablation_contribution.csv")),
    ]
    if t5_completed:
        rows.append(("t5_ablation_results_csv", relpath(output_dir / "tables/T5_ablation_results.csv")))
        for suite_name, run_dirs in (("t5_thesis", DEFAULT_T5_THESIS_RUNS), ("t5_realworld", DEFAULT_T5_REALWORLD_RUNS)):
            for lane, run_dir in run_dirs.items():
                rows.append((f"{suite_name}_{lane}_run", relpath(run_dir)))
    if runtime_context:
        for source_name, source_value in sorted((runtime_context.get("sources") or {}).items()):
            if isinstance(source_value, list):
                rows.append((source_name, "; ".join(str(item) for item in source_value)))
            else:
                rows.append((source_name, str(source_value)))
        for data_path in runtime_context.get("data_paths") or []:
            rows.append((f"runtime_data_{pathlib.Path(str(data_path)).stem}", str(data_path)))
    write_csv(output_dir / "indexes/data_index.csv", ("artifact", "path"), rows)
    d1_rows = [
        ("thesis", relpath(thesis_dir), "results.csv; aggregate_summary.json; logs/"),
        ("realworld", relpath(realworld_dir), "results.csv; aggregate_summary.json; logs/"),
        ("w4", relpath(w4_dir), "protocol_summary.json; suite_runs/w4/*/results.csv"),
        ("w4_protocol_events", relpath(w4_dir / "suite_runs/w4"), "*/logs/*.events.jsonl"),
        ("recovery", relpath(recovery_dir), "decision.out; result.json; phase_snapshots/"),
        ("ke6", relpath(ke6_dir), "result.tsv; result.json; scenario subdirs"),
        ("f5_working_set", relpath(DEFAULT_F5_SWEEP_DIR), "sweep_summary.tsv; per-run dirs"),
        ("f5_stage_length", "; ".join(relpath(run_dir) for _, run_dir in DEFAULT_F5_STAGE_LENGTH_RUNS), "summary.json; matrix_summary.tsv; runs/*"),
        ("f5_backend_fluctuation", relpath(fluctuation_dir), "decision.out; manifest.json; sweep_summary.csv; sweep_summary.json; per-profile thesis runs"),
        (
            "f5_sync_frequency",
            "; ".join(relpath(run_dir) for _, _, run_dir in DEFAULT_F5_SYNC_FREQUENCY_RUNS),
            "results.csv; aggregate_summary.json; manifest.json; decision.out; logs/",
        ),
        (
            "x8_joint_sweep",
            relpath(DEFAULT_X8_JOINT_SWEEP_DIR),
            "plan.csv; sweep_summary.csv; sweep_summary.json; decision.out; runs/*",
        ),
        (
            "lt2_runtime",
            relpath(DEFAULT_LT2_DIR),
            "summary.json; decision.out; system_timeseries.csv; capacity_runtime.jsonl; "
            "runs/lt2_acceptance_12h_worker_split_20260413_230436_gt_shm_read50_write50/*timeseries.csv",
        ),
    ]
    if runtime_context and runtime_context.get("sources"):
        runtime_paths = runtime_context["sources"].get("runtime_telemetry_run_dirs") or []
        if runtime_paths:
            d1_rows.append(("runtime_telemetry_runs", "; ".join(str(item) for item in runtime_paths), "runtime_telemetry_manifest.json; runtime_telemetry/*"))
        if runtime_context["sources"].get("runtime_recovery_dir"):
            d1_rows.append(("runtime_recovery", str(runtime_context["sources"]["runtime_recovery_dir"]), "result.json; lifecycle_events.jsonl; lifecycle_summary.json"))
        if runtime_context["sources"].get("runtime_ke6_dir"):
            d1_rows.append(("runtime_ke6", str(runtime_context["sources"]["runtime_ke6_dir"]), "result.json; result.tsv; per-scenario lifecycle_events.jsonl"))
    if t5_completed:
        d1_rows.append(
            (
                "t5_ablation_runs",
                "; ".join(
                    [relpath(run_dir) for run_dir in DEFAULT_T5_THESIS_RUNS.values()] +
                    [relpath(run_dir) for run_dir in DEFAULT_T5_REALWORLD_RUNS.values()]
                ),
                "results.csv; aggregate_summary.json; manifest.json; decision.out; logs/",
            )
        )
    write_csv(output_dir / "indexes/D1_raw_data_index.csv", ("dataset", "path", "key_artifacts"), d1_rows)
    d3_rows = [
        ("lt2_pool_timeseries", relpath(DEFAULT_LT2_RUN_DIR / "pool_timeseries.csv")),
        ("lt2_mechanism_timeseries", relpath(DEFAULT_LT2_RUN_DIR / "mechanism_timeseries.csv")),
        ("lt2_tail_latency_timeseries", relpath(DEFAULT_LT2_RUN_DIR / "tail_latency_timeseries.csv")),
        ("lt2_system_timeseries", relpath(DEFAULT_LT2_DIR / "system_timeseries.csv")),
        ("lt2_runtime_guard_timeseries", relpath(DEFAULT_LT2_RUN_DIR / "runtime_guard_timeseries.csv")),
        ("lt2_capacity_runtime", relpath(DEFAULT_LT2_DIR / "capacity_runtime.jsonl")),
        ("x6_queue_depth_sync_wait_csv", relpath(output_dir / "data/X6_queue_depth_sync_wait_correlation.csv")),
        ("x7_dirty_ratio_throughput_csv", relpath(output_dir / "data/X7_dirty_ratio_throughput_correlation.csv")),
        ("f15_frontend_resource_evolution_csv", relpath(output_dir / "data/F15_frontend_resource_evolution.csv")),
        ("f16_backend_writeback_evolution_csv", relpath(output_dir / "data/F16_backend_writeback_evolution.csv")),
        ("recovery_phase_snapshots", relpath(recovery_dir / "phase_snapshots")),
    ]
    if runtime_context:
        for data_path in runtime_context.get("data_paths") or []:
            d3_rows.append((f"runtime_{pathlib.Path(str(data_path)).stem}", str(data_path)))
        if runtime_context.get("sources", {}).get("runtime_recovery_dir"):
            runtime_recovery_dir = REPO_ROOT / str(runtime_context["sources"]["runtime_recovery_dir"])
            d3_rows.append(("runtime_recovery_lifecycle", relpath(runtime_recovery_dir / "lifecycle_events.jsonl")))
    write_csv(output_dir / "indexes/D3_runtime_state_index.csv", ("artifact", "path"), d3_rows)


def build_readme(output_dir: pathlib.Path,
                 figure_paths: Sequence[str],
                 t5_completed: bool,
                 ke6_dir: pathlib.Path,
                 runtime_context: Optional[Dict[str, Any]] = None) -> None:
    table_line = "- `tables/`：T1、T2、T3、T4、T6" if not t5_completed else "- `tables/`：T1、T2、T3、T4、T5、T6"
    t5_limit = (
        "- T5 已完成最小真实版：三条 lane 均为真实 run，当前表基于 thesis sequential + FITS pipeline_transform 两个最小 workload。"
        if t5_completed
        else "- T5 仍未完成，未在本主包中伪装成交付项。"
    )
    ke6_counts = collect_t4_ke6_product_counts(ke6_dir)
    ke6_summary = format_t4_ke6_product_summary(ke6_dir)
    t4_limit = (
        f"- T4 的 KE6 表按产品相关故障口径纳入 {len(T4_KE6_PRODUCT_SCENARIOS)} 个 scenario；当前统计为 {ke6_summary}。"
        if ke6_counts["FAIL"] > 0 or ke6_counts["SKIP"] > 0
        else ""
    )
    limit_lines = [
        "- T3 同时保留长表和宽表。宽表中的 `avg/p95/p99 latency` 取同一 backend 下读写两侧均值中的较大值，读写拆分列也一并保留。"
    ]
    if t4_limit:
        limit_lines.append(t4_limit)
    runtime_line = "- 运行过程图已接入结构化 runtime telemetry 子流水线；是否实际出图取决于本机是否存在 fresh telemetry run。"
    if runtime_context and runtime_context.get("figure_paths"):
        runtime_line = f"- 运行过程图已接入结构化 runtime telemetry 子流水线；本次额外生成 {len(runtime_context['figure_paths'])} 张 runtime figure。"
    x10_generated = any(str(path).endswith("x10_abnormal_sample_snapshots.svg") for path in figure_paths)
    f23_generated = any(str(path).endswith("f23_workingset_offset_heatmap.svg") for path in figure_paths)
    x8_generated = any(str(path).endswith("x8_workingset_sync_heatmap.svg") for path in figure_paths)
    pending_runtime_items: List[str] = []
    if not f23_generated:
        pending_runtime_items.append("F23")
    if not x8_generated:
        pending_runtime_items.append("X8")
    if not x10_generated:
        pending_runtime_items.append("X10")
    limit_lines.extend(
        [
            t5_limit,
            runtime_line,
            "- F5 当前覆盖 working-set 规模、LT2 阶段长度、sync-frequency、backend fluctuation 四条真实轴。",
            "- 收益边界相关主张已有四条单轴趋势和 X8 联合 sweep 共同支撑。",
        ]
    )
    if pending_runtime_items:
        limit_lines.append(
            f"- {'、'.join(pending_runtime_items)} 仍未纳入主包：现阶段要么证据口径不干净，要么缺少足够直接的原始导出，不做硬图。"
        )
    else:
        limit_lines.append("- 当前已经覆盖补图清单中的全部图项。")
    appendix_range = "X1-X10" if x8_generated and x10_generated else "X1-X7、X9、X10" if x10_generated else "X1-X7、X9"
    text = "\n".join(
        [
            "# Tachyon 论文补件主包",
            "",
            "本目录按 `~/论文补件清单.md` 组织当前仓库里已经真实存在的补件材料；其中图项部分同时对齐 `~/论文补图清单.md`。",
            "",
            "子目录：",
            table_line,
            f"- `figures/`：F1-F5 基础图与边界图，F6-F26 结构/运行/边界图，以及 {appendix_range} 附录图",
            "- `data/`：D2/D4 等直接可引用表",
            "- `indexes/`：原始产物与证据路径索引",
            "",
            "当前限制：",
            *limit_lines,
            "",
            "已生成图：",
            *[f"- `{p}`" for p in figure_paths],
            "",
        ]
    )
    write_text(output_dir / "README.md", text + "\n")


def main() -> int:
    output_dir = DEFAULT_OUTPUT_DIR
    thesis_dir = DEFAULT_THESIS_DIR
    realworld_dir = DEFAULT_REALWORLD_DIR
    w4_dir = DEFAULT_W4_DIR
    recovery_dir = DEFAULT_RECOVERY_SMOKE_DIR
    ke6_dir = DEFAULT_KE6_DIR
    sweep_dir = DEFAULT_F5_SWEEP_DIR
    fluctuation_dir = DEFAULT_F5_BACKEND_FLUCTUATION_DIR

    if not thesis_dir.is_dir():
        raise SystemExit(f"missing thesis dir: {thesis_dir}")
    if not realworld_dir.is_dir():
        raise SystemExit(f"missing real-world dir: {realworld_dir}")
    if not w4_dir.is_dir():
        raise SystemExit(f"missing w4 dir: {w4_dir}")
    if not recovery_dir.is_dir():
        raise SystemExit(f"missing recovery dir: {recovery_dir}")
    if not ke6_dir.is_dir():
        raise SystemExit(f"missing ke6 dir: {ke6_dir}")
    if not fluctuation_dir.is_dir():
        raise SystemExit(f"missing f5 backend fluctuation dir: {fluctuation_dir}")

    output_dir.mkdir(parents=True, exist_ok=True)

    write_csv(output_dir / "tables/T1_experiment_platform.csv", ("字段", "当前值", "来源"), collect_t1_rows())
    write_csv(
        output_dir / "tables/T2_workload_definition.csv",
        ("负载", "入口", "文件规模", "文件数量", "读写比例", "请求粒度", "并发度", "同步频率", "重复次数", "说明"),
        collect_t2_rows(),
    )

    t3_rows = build_t3_long_rows(thesis_dir, realworld_dir, w4_dir)
    write_csv(
        output_dir / "tables/T3_main_results.csv",
        T3_MAIN_RESULT_FIELDS,
        t3_rows,
    )
    write_csv(
        output_dir / "tables/T3_main_results_wide.csv",
        (
            "suite",
            "workload",
            "posix_total_time_s",
            "posix_throughput_mib_s",
            "posix_avg_latency_us",
            "posix_p95_us",
            "posix_p99_us",
            "posix_sync_wait_s",
            "posix_write_avg_latency_us",
            "posix_read_avg_latency_us",
            "posix_write_p95_us",
            "posix_read_p95_us",
            "posix_write_p99_us",
            "posix_read_p99_us",
            "ramfs_total_time_s",
            "ramfs_throughput_mib_s",
            "ramfs_avg_latency_us",
            "ramfs_p95_us",
            "ramfs_p99_us",
            "ramfs_sync_wait_s",
            "ramfs_write_avg_latency_us",
            "ramfs_read_avg_latency_us",
            "ramfs_write_p95_us",
            "ramfs_read_p95_us",
            "ramfs_write_p99_us",
            "ramfs_read_p99_us",
            "gateway_total_time_s",
            "gateway_throughput_mib_s",
            "gateway_avg_latency_us",
            "gateway_p95_us",
            "gateway_p99_us",
            "gateway_sync_wait_s",
            "gateway_write_avg_latency_us",
            "gateway_read_avg_latency_us",
            "gateway_write_p95_us",
            "gateway_read_p95_us",
            "gateway_write_p99_us",
            "gateway_read_p99_us",
            "source_run",
        ),
        build_t3_wide_rows(thesis_dir, realworld_dir, w4_dir),
    )
    write_csv(
        output_dir / "data/D2_summary_statistics.csv",
        ("suite", "workload", "backend", "metric", "count", "mean", "stddev", "ci95_half_width", "ci95_lower", "ci95_upper"),
        build_d2_rows(thesis_dir, realworld_dir, w4_dir),
    )

    write_csv(
        output_dir / "tables/T4_recovery_phase_matrix.csv",
        ("phase", "session_id", "system_state", "sync_request_seq", "sync_ack_seq", "sync_ack_errno", "resident_pages", "dirty_pages", "pinned_pages", "max_write_epoch", "max_committed_epoch", "dirty_orphan", "length_expected", "length_recovered", "hash_match"),
        build_t4_recovery_rows(recovery_dir),
    )
    write_csv(
        output_dir / "tables/T4_ke6_fault_matrix.csv",
        (
            "scenario",
            "kill_phase_requested",
            "kill_phase_triggered",
            "kill_phase_gate_ok",
            "fault_class",
            "fault_stage",
            "expected_result",
            "actual_result",
            "recover_result",
            "final_result",
            "fault_observed_stage",
            "fault_time_snapshot_phase",
            "fault_time_system_state",
            "fault_time_session_id",
            "fault_time_sync_request_seq",
            "fault_time_sync_ack_seq",
            "fault_time_sync_ack_errno",
            "fault_time_write_epoch",
            "fault_time_committed_epoch",
            "fault_time_dirty_pages",
            "fault_time_pinned_pages",
            "fault_time_dirty_orphan",
            "session_id_before",
            "session_id_after_kill",
            "session_id_after_recover",
            "session_id_after_restart_ready",
            "contract_ok",
            "phase_snapshots_dir",
        ),
        build_t4_ke6_rows(ke6_dir),
    )
    t5_rows = build_t5_rows()
    if t5_rows:
        write_csv(
            output_dir / "tables/T5_ablation_results.csv",
            (
                "ablation_item",
                "variant",
                "baseline_variant",
                "workload",
                "elapsed_delta_pct",
                "throughput_delta_pct",
                "avg_latency_delta_pct",
                "p95_delta_pct",
                "p99_delta_pct",
                "sync_wait_delta_pct",
                "benefit_breakdown",
                "lane_definition",
                "validity_note",
                "source_run",
            ),
            t5_rows,
        )
    else:
        t5_path = output_dir / "tables/T5_ablation_results.csv"
        if t5_path.exists():
            t5_path.unlink()
    write_csv(
        output_dir / "tables/T6_claim_evidence_mapping.csv",
        ("主张", "证据类型", "章节", "图表编号", "状态", "当前证据"),
        build_t6_rows(ke6_dir, fluctuation_dir),
    )

    write_csv(
        output_dir / "data/D4_recovery_contract_summary.csv",
        ("phase", "session_id", "system_state", "sync_request_seq", "sync_ack_seq", "sync_ack_errno", "resident_pages", "dirty_pages", "pinned_pages", "max_write_epoch", "max_committed_epoch", "dirty_orphan", "length_expected", "length_recovered", "hash_match"),
        build_t4_recovery_rows(recovery_dir),
    )

    figure_paths: List[str] = []
    figure_paths.extend(generate_f123_sources(output_dir))
    figure_paths.extend(generate_f6_f13_sources(output_dir))
    figure_paths.extend(generate_f4_figures(output_dir, thesis_dir, realworld_dir))
    stage_summary_csv = write_f5_stage_length_summary(output_dir, DEFAULT_F5_STAGE_LENGTH_RUNS)
    fluctuation_summary_csv = write_f5_backend_fluctuation_summary(output_dir, fluctuation_dir)
    sync_summary_csv = write_f5_sync_frequency_summary(output_dir, DEFAULT_F5_SYNC_FREQUENCY_RUNS)
    figure_paths.extend(generate_f5_figures(output_dir, sweep_dir, DEFAULT_F5_STAGE_LENGTH_RUNS))
    figure_paths.extend(generate_f5_backend_fluctuation_figures(output_dir, fluctuation_dir))
    figure_paths.extend(generate_f5_sync_frequency_figures(output_dir, DEFAULT_F5_SYNC_FREQUENCY_RUNS))
    figure_paths.extend(generate_f23_workingset_offset_heatmap(output_dir, w4_dir))
    figure_paths.extend(generate_x8_joint_sweep_heatmap(output_dir, DEFAULT_X8_JOINT_SWEEP_DIR))
    figure_paths.extend(generate_f15_frontend_resource_figure(output_dir, DEFAULT_LT2_RUN_DIR))
    figure_paths.extend(generate_f16_backend_writeback_figure(output_dir, DEFAULT_LT2_RUN_DIR))
    figure_paths.extend(generate_f22_ablation_contribution_figure(output_dir))
    runtime_context = generate_runtime_figure_artifacts(output_dir)
    figure_paths.extend(runtime_context.get("figure_paths") or [])
    figure_paths.extend(generate_f26_applicability_map(output_dir, sweep_dir))
    figure_paths.extend(generate_x5_ke6_fault_heatmap(output_dir, ke6_dir))
    build_f5_index(
        output_dir,
        sweep_dir,
        DEFAULT_F5_STAGE_LENGTH_RUNS,
        stage_summary_csv,
        fluctuation_dir,
        fluctuation_summary_csv,
        sync_summary_csv,
        DEFAULT_F5_SYNC_FREQUENCY_RUNS,
    )
    build_data_indexes(output_dir, thesis_dir, realworld_dir, w4_dir, recovery_dir, ke6_dir, fluctuation_dir, bool(t5_rows), runtime_context)
    build_readme(output_dir, figure_paths, bool(t5_rows), ke6_dir, runtime_context)

    index_payload = {
        "tables": sorted(str(path.relative_to(output_dir)) for path in (output_dir / "tables").glob("*.csv")),
        "figures": sorted(
            str(path.relative_to(output_dir))
            for path in (output_dir / "figures").glob("*")
            if path.is_file()
        ),
        "data": sorted(str(path.relative_to(output_dir)) for path in (output_dir / "data").glob("*.csv")),
        "indexes": sorted(str(path.relative_to(output_dir)) for path in (output_dir / "indexes").glob("*")),
        "sources": {
            "thesis": relpath(thesis_dir),
            "realworld": relpath(realworld_dir),
            "w4": relpath(w4_dir),
            "recovery": relpath(recovery_dir),
            "ke6": relpath(ke6_dir),
            "f5_working_set": relpath(sweep_dir),
            "f5_stage_length_runs": [relpath(run_dir) for _, run_dir in DEFAULT_F5_STAGE_LENGTH_RUNS],
            "f5_backend_fluctuation": relpath(fluctuation_dir),
            "f5_sync_frequency_runs": {label: relpath(run_dir) for label, _, run_dir in DEFAULT_F5_SYNC_FREQUENCY_RUNS},
            "x8_joint_sweep": relpath(DEFAULT_X8_JOINT_SWEEP_DIR),
            "t5_thesis_runs": {lane: relpath(path) for lane, path in DEFAULT_T5_THESIS_RUNS.items()} if t5_rows else {},
            "t5_realworld_runs": {lane: relpath(path) for lane, path in DEFAULT_T5_REALWORLD_RUNS.items()} if t5_rows else {},
            "runtime_context": runtime_context.get("sources") or {},
        },
    }
    write_json(output_dir / "indexes/bundle_index.json", index_payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
