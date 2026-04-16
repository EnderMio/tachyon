#!/usr/bin/env python3
from __future__ import annotations

import csv
import json
import math
import os
import pathlib
import shutil
import subprocess
from statistics import fmean, stdev
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple


REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
DEFAULT_OUTPUT_DIR = REPO_ROOT / "docs/review/paper_supplement_bundle"
DEFAULT_THESIS_DIR = REPO_ROOT / "tests/benchmarks/runs/paper_t3_thesis_r4_20260416"
DEFAULT_REALWORLD_DIR = REPO_ROOT / "tests/benchmarks/runs/paper_t3_realworld_r4_20260416_homefs"
DEFAULT_W4_DIR = REPO_ROOT / "tests/benchmarks/runs/v2_protocol/paper_t3_w4_r1_20260416"
DEFAULT_RECOVERY_SMOKE_DIR = REPO_ROOT / ".tachyon-validation/recovery_smokes/paper_t4_smoke_20260416_e"
DEFAULT_KE6_DIR = REPO_ROOT / ".tachyon-validation/ke6_smokes/paper_t4_ke6_full_20260416"
DEFAULT_F5_SWEEP_DIR = REPO_ROOT / ".tachyon-validation/experiments/bpv1_full_after_off_fix_20260415"
DEFAULT_LT2_DIR = REPO_ROOT / ".tachyon-validation/longtests/lt2_acceptance_12h_head_76cb322_20260411_003824"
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
DEFAULT_T5_THESIS_RUNS: Dict[str, pathlib.Path] = {
    "baseline": REPO_ROOT / "tests/benchmarks/runs/paper_t5_thesis_baseline_20260416",
    "sync_persist": REPO_ROOT / "tests/benchmarks/runs/paper_t5_thesis_sync_persist_20260416",
    "upload_done_ack": REPO_ROOT / "tests/benchmarks/runs/paper_t5_thesis_upload_done_ack_20260416",
    "frontend_managed_off": REPO_ROOT / "tests/benchmarks/runs/paper_t5_thesis_frontend_managed_off_20260416",
}
DEFAULT_T5_REALWORLD_RUNS: Dict[str, pathlib.Path] = {
    "baseline": REPO_ROOT / "tests/benchmarks/runs/paper_t5_realworld_baseline_20260416",
    "sync_persist": REPO_ROOT / "tests/benchmarks/runs/paper_t5_realworld_sync_persist_20260416",
    "upload_done_ack": REPO_ROOT / "tests/benchmarks/runs/paper_t5_realworld_upload_done_ack_20260416",
    "frontend_managed_off": REPO_ROOT / "tests/benchmarks/runs/paper_t5_realworld_frontend_managed_off_20260416",
}
T5_LANE_METADATA: Dict[str, Dict[str, str]] = {
    "sync_persist": {
        "ablation_item": "去掉异步写回",
        "benefit_breakdown": "收益主要来自异步写回把对象上传从应用关键路径移走；关闭后，写入后的同步等待与 close/barrier 等待重新回到前台。",
        "lane_definition": "TACHYON_EXPERIMENT_WRITEBACK_MODE=sync_persist",
        "validity_note": "真实 lane；同一产品代码路径下运行，不使用 shm_only/native_posix 代替。当前数值来自最小 workload，适合说明方向与收益来源，不直接替代主结果量级。",
    },
    "upload_done_ack": {
        "ablation_item": "改变阶段确认策略",
        "benefit_breakdown": "收益主要来自把确认点前移到上传完成，减少应用等待 manifest publish 的时间；代价是确认语义不再等同于严格 publish-ack。",
        "lane_definition": "TACHYON_EXPERIMENT_CONFIRMATION_MODE=upload_done_ack",
        "validity_note": "真实 lane；它改变的是 ack 时点，不代表更强语义，必须与 baseline 的 strict_publish_ack 区分解释。当前数值来自最小 workload，适合说明方向与收益来源，不直接替代主结果量级。",
    },
    "frontend_managed_off": {
        "ablation_item": "去掉前端受管状态",
        "benefit_breakdown": "收益主要来自前端受管页态、共享页池与后台数据面复用；关闭后，前端改为本地 stage 文件，再由 worker 整文件提交到对象存储。",
        "lane_definition": "TACHYON_EXPERIMENT_FRONTEND_MANAGED=off + TACHYON_EXPERIMENT_FRONTEND_STAGE_ROOT=<run-specific stage root>",
        "validity_note": "真实 lane；不使用 native_posix/shm_only 冒充。当前实现用本地 stage 文件替代前端共享页态，保留 worker/S3 后端链路，属于工程上最接近目标语义的最小实现。当前数值来自最小 workload，适合说明方向与收益来源，不直接替代主结果量级。",
    },
}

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


def optional_float(value: Any) -> Optional[float]:
    if value in (None, ""):
        return None
    return float(value)


def optional_int(value: Any) -> Optional[int]:
    if value in (None, ""):
        return None
    return int(float(value))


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
    result: List[Dict[str, Any]] = []
    for key, metric_lists in sorted(grouped.items()):
        item: Dict[str, Any] = {group_keys[idx]: key[idx] for idx in range(len(group_keys))}
        item["metrics"] = {name: stats_summary(values) for name, values in metric_lists.items() if values}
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
            for lane in ("frontend_managed_off", "sync_persist", "upload_done_ack"):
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
    result = load_json(ke6_dir / "result.json")
    rows = []
    expected_map = {
        "kill_write": "recover_success_and_restart_ready",
        "kill_barrier": "recover_success_and_restart_ready",
        "kill_close": "recover_success_and_restart_ready",
        "runtime_netem_blackhole": "runtime_fault_observed_or_explicit_env_block",
        "endpoint_unreachable": "recover_fault_observed",
        "bucket_invalid": "recover_fault_observed",
        "permission_denied": "recover_fault_observed",
        "object_missing": "verify_fault_observed",
    }
    for scenario in result["scenarios"]:
        run_dir = pathlib.Path(scenario["decision_file"]).resolve().parent
        scenario_result = load_json(run_dir / "result.json") if (run_dir / "result.json").is_file() else {}
        fault_phase_name, fault_snapshot, fault_file = select_fault_time_snapshot(scenario_result)
        rows.append(
            (
                scenario["scenario"],
                scenario["kill_phase_requested"],
                scenario["kill_phase_triggered"],
                scenario["kill_phase_gate_ok"],
                scenario["fault_class"],
                scenario["fault_stage"],
                expected_map.get(scenario["scenario"], "unspecified"),
                scenario["recover_result"],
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


def build_t6_rows() -> List[Tuple[str, str, str, str, str, str]]:
    return [
        ("前端接纳语义", "架构规格 + 白盒测试", "第3/4章", "F2/T6", "已支撑", "docs/architecture/TACHYON_CURRENT_IMPLEMENTATION_SPEC.md; tests/internal/test_sync_barrier_recovery.cpp"),
        ("局部可见性", "架构规格 + 白盒测试", "第3/4章", "F2/F3/T6", "已支撑", "docs/architecture/TACHYON_CURRENT_IMPLEMENTATION_SPEC.md; tests/internal/test_overlay_read_visibility.cpp"),
        ("阶段确认语义", "恢复证据 + KE6 matrix", "第4章", "T4/F3/T6", "已支撑", "paper_t4_smoke_20260416_e; paper_t4_ke6_full_20260416 (6 PASS / 2 FAIL)"),
        ("已确认版本安全", "恢复证据 + formal/spec", "第4章", "T4/F3/T6", "已支撑", "paper_t4_smoke_20260416_e; docs/formal/H5I_SPEC.md"),
        ("性能收益区间", "主结果表 + 性能图组", "第5章", "T3/F4/T6", "已支撑", "thesis_r4 + realworld_r4_homefs + W4"),
        ("收益边界", "边界趋势图", "第5/6章", "F5/T6", "部分支撑", "bpv1_full_after_off_fix_20260415 working-set 轴 + LT2 stage-length runs + paper_f5_syncfreq_v2/v3 同步频率轴；backend-fluctuation 仍待补"),
    ]


def copy_file(src: pathlib.Path, dst: pathlib.Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)


def write_mermaid_figure(path: pathlib.Path, title: str, source: str) -> None:
    text = "\n".join(
        [
            f"# {title}",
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


def generate_f4_figures(output_dir: pathlib.Path, thesis_dir: pathlib.Path, realworld_dir: pathlib.Path) -> List[str]:
    thesis_data = load_json(thesis_dir / "aggregate_summary.json")
    realworld_data = load_json(realworld_dir / "aggregate_summary.json")

    def svg_bar_chart(title: str, x_labels: Sequence[str], values: Sequence[float], y_label: str, colors: Sequence[str]) -> str:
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
            f'<text x="{width/2:.1f}" y="24" text-anchor="middle" font-size="20" font-family="Helvetica">{title}</text>',
            f'<text x="18" y="{margin_t + plot_h/2:.1f}" transform="rotate(-90 18 {margin_t + plot_h/2:.1f})" text-anchor="middle" font-size="14" font-family="Helvetica">{y_label}</text>',
        ]
        for tick in range(6):
            yv = vmax * tick / 5.0
            y = margin_t + plot_h - plot_h * tick / 5.0
            lines.append(f'<line x1="{margin_l}" y1="{y:.1f}" x2="{margin_l + plot_w}" y2="{y:.1f}" stroke="#e8e1d8" stroke-width="1"/>')
            lines.append(f'<text x="{margin_l - 8}" y="{y + 4:.1f}" text-anchor="end" font-size="11" font-family="Helvetica">{yv:.1f}</text>')
        n = len(values)
        bar_w = max(18.0, plot_w / max(1, n) * 0.65)
        step = plot_w / max(1, n)
        for i, (label, value, color) in enumerate(zip(x_labels, values, colors)):
            cx = margin_l + step * (i + 0.5)
            bh = 0 if vmax == 0 else (value / vmax) * plot_h
            x = cx - bar_w / 2
            y = margin_t + plot_h - bh
            lines.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{bar_w:.1f}" height="{bh:.1f}" fill="{color}" stroke="#6b5b4d" stroke-width="0.5"/>')
            lines.append(f'<text x="{cx:.1f}" y="{y - 6:.1f}" text-anchor="middle" font-size="11" font-family="Helvetica">{value:.2f}</text>')
            lines.append(f'<text x="{cx:.1f}" y="{margin_t + plot_h + 18:.1f}" transform="rotate(35 {cx:.1f} {margin_t + plot_h + 18:.1f})" text-anchor="start" font-size="11" font-family="Helvetica">{label}</text>')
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
        f'<text x="{width/2:.1f}" y="24" text-anchor="middle" font-size="20" font-family="Helvetica">{title}</text>',
        f'<text x="18" y="{margin_t + plot_h/2:.1f}" transform="rotate(-90 18 {margin_t + plot_h/2:.1f})" text-anchor="middle" font-size="14" font-family="Helvetica">{y_label}</text>',
        f'<text x="{margin_l + plot_w/2:.1f}" y="{height - 18}" text-anchor="middle" font-size="14" font-family="Helvetica">{x_label}</text>',
    ]
    for tick in range(6):
        yv = min_y + (max_y - min_y) * tick / 5.0
        y = margin_t + plot_h - plot_h * tick / 5.0
        lines.append(f'<line x1="{margin_l}" y1="{y:.1f}" x2="{margin_l + plot_w}" y2="{y:.1f}" stroke="#e8e1d8" stroke-width="1"/>')
        lines.append(f'<text x="{margin_l - 8}" y="{y + 4:.1f}" text-anchor="end" font-size="11" font-family="Helvetica">{yv:.1f}</text>')
    for tick in range(5):
        xv = min_x + (max_x - min_x) * tick / 4.0
        x = margin_l + plot_w * tick / 4.0
        lines.append(f'<line x1="{x:.1f}" y1="{margin_t}" x2="{x:.1f}" y2="{margin_t + plot_h}" stroke="#f0ebe2" stroke-width="1"/>')
        lines.append(f'<text x="{x:.1f}" y="{margin_t + plot_h + 18:.1f}" text-anchor="middle" font-size="11" font-family="Helvetica">{xv:.0f}</text>')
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
        lines.append(f'<text x="{lx + 26}" y="{legend_y + 4}" font-size="12" font-family="Helvetica">{name}</text>')
    lines.append("</svg>")
    return "\n".join(lines) + "\n"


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


def build_f5_index(output_dir: pathlib.Path,
                   sweep_dir: pathlib.Path,
                   stage_runs: Sequence[Tuple[str, pathlib.Path]],
                   stage_summary_csv: pathlib.Path,
                   sync_summary_csv: pathlib.Path,
                   sync_runs: Sequence[Tuple[str, int, pathlib.Path]]) -> List[Tuple[str, str]]:
    rows = [
        ("working_set_sweep_summary_tsv", relpath(sweep_dir / "sweep_summary.tsv")),
        ("working_set_sweep_summary_json", relpath(sweep_dir / "sweep_summary.json")),
        ("stage_length_summary_csv", relpath(stage_summary_csv)),
        ("sync_frequency_summary_csv", relpath(sync_summary_csv)),
    ]
    for duration_label, run_dir in stage_runs:
        if (run_dir / "summary.json").is_file():
            rows.append((f"stage_length_{duration_label}_summary_json", relpath(run_dir / "summary.json")))
        if (run_dir / "matrix_summary.tsv").is_file():
            rows.append((f"stage_length_{duration_label}_matrix_summary_tsv", relpath(run_dir / "matrix_summary.tsv")))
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
                       t5_completed: bool) -> None:
    rows = [
        ("thesis_results_csv", relpath(thesis_dir / "results.csv")),
        ("thesis_aggregate_summary", relpath(thesis_dir / "aggregate_summary.json")),
        ("thesis_logs_dir", relpath(thesis_dir / "logs")),
        ("realworld_results_csv", relpath(realworld_dir / "results.csv")),
        ("realworld_aggregate_summary", relpath(realworld_dir / "aggregate_summary.json")),
        ("realworld_logs_dir", relpath(realworld_dir / "logs")),
        ("w4_protocol_summary", relpath(w4_dir / "protocol_summary.json")),
        ("w4_suite_runs_dir", relpath(w4_dir / "suite_runs/w4")),
        ("recovery_result_json", relpath(recovery_dir / "result.json")),
        ("recovery_decision", relpath(recovery_dir / "decision.out")),
        ("recovery_phase_snapshots_dir", relpath(recovery_dir / "phase_snapshots")),
        ("ke6_result_json", relpath(ke6_dir / "result.json")),
        ("ke6_result_tsv", relpath(ke6_dir / "result.tsv")),
        ("f5_stage_length_summary_csv", relpath(output_dir / "data/F5_stage_length_summary.csv")),
        ("f5_sync_frequency_summary_csv", relpath(output_dir / "data/F5_sync_frequency_summary.csv")),
    ]
    if t5_completed:
        rows.append(("t5_ablation_results_csv", relpath(output_dir / "tables/T5_ablation_results.csv")))
        for suite_name, run_dirs in (("t5_thesis", DEFAULT_T5_THESIS_RUNS), ("t5_realworld", DEFAULT_T5_REALWORLD_RUNS)):
            for lane, run_dir in run_dirs.items():
                rows.append((f"{suite_name}_{lane}_run", relpath(run_dir)))
    write_csv(output_dir / "indexes/data_index.csv", ("artifact", "path"), rows)
    d1_rows = [
        ("thesis", relpath(thesis_dir), "results.csv; aggregate_summary.json; logs/"),
        ("realworld", relpath(realworld_dir), "results.csv; aggregate_summary.json; logs/"),
        ("w4", relpath(w4_dir), "protocol_summary.json; suite_runs/w4/*/results.csv"),
        ("recovery", relpath(recovery_dir), "decision.out; result.json; phase_snapshots/"),
        ("ke6", relpath(ke6_dir), "result.tsv; result.json; scenario subdirs"),
        ("f5_working_set", relpath(DEFAULT_F5_SWEEP_DIR), "sweep_summary.tsv; per-run dirs"),
        ("f5_stage_length", "; ".join(relpath(run_dir) for _, run_dir in DEFAULT_F5_STAGE_LENGTH_RUNS), "summary.json; matrix_summary.tsv; runs/*"),
        (
            "f5_sync_frequency",
            "; ".join(relpath(run_dir) for _, _, run_dir in DEFAULT_F5_SYNC_FREQUENCY_RUNS),
            "results.csv; aggregate_summary.json; manifest.json; decision.out; logs/",
        ),
        ("lt2_runtime", relpath(DEFAULT_LT2_DIR), "plots/ and runtime telemetry"),
    ]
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
        ("lt2_pool_timeseries", relpath(DEFAULT_LT2_DIR / "pool_timeseries.csv")),
        ("lt2_mechanism_timeseries", relpath(DEFAULT_LT2_DIR / "mechanism_timeseries.csv")),
        ("lt2_tail_latency_timeseries", relpath(DEFAULT_LT2_DIR / "tail_latency_timeseries.csv")),
        ("lt2_system_timeseries", relpath(DEFAULT_LT2_DIR / "system_timeseries.csv")),
        ("lt2_runtime_guard_timeseries", relpath(DEFAULT_LT2_DIR / "runtime_guard_timeseries.csv")),
        ("lt2_capacity_runtime", relpath(DEFAULT_LT2_DIR / "capacity_runtime.jsonl")),
        ("recovery_phase_snapshots", relpath(recovery_dir / "phase_snapshots")),
    ]
    write_csv(output_dir / "indexes/D3_runtime_state_index.csv", ("artifact", "path"), d3_rows)


def build_readme(output_dir: pathlib.Path, figure_paths: Sequence[str], t5_completed: bool) -> None:
    table_line = "- `tables/`：T1、T2、T3、T4、T6" if not t5_completed else "- `tables/`：T1、T2、T3、T4、T5、T6"
    t5_limit = (
        "- T5 已完成最小真实版：三条 lane 均为真实 run，当前表基于 thesis sequential + FITS pipeline_transform 两个最小 workload。"
        if t5_completed
        else "- T5 仍未完成，未在本主包中伪装成交付项。"
    )
    text = "\n".join(
        [
            "# Tachyon 论文补件主包",
            "",
            "本目录按 `~/论文补件清单.md` 组织当前仓库里已经真实存在的补件材料。",
            "",
            "子目录：",
            table_line,
            "- `figures/`：F1-F5 图源或导出图；F5 当前覆盖 working-set、LT2 阶段长度、sync-frequency 三条真实轴",
            "- `data/`：D2/D4 等直接可引用表",
            "- `indexes/`：原始产物与证据路径索引",
            "",
            "当前限制：",
            "- T3 同时保留长表和宽表。宽表中的 `avg/p95/p99 latency` 取同一 backend 下读写两侧均值中的较大值，读写拆分列也一并保留。",
            "- T4 的 KE6 表已补故障时系统状态和 sync/session 现场列，但 `runtime_netem_blackhole` 与 `permission_denied` 仍未绿。",
            t5_limit,
            "- F5 当前覆盖 working-set 规模、LT2 阶段长度、sync-frequency 三条真实轴；backend fluctuation 仍待补。",
            "- 收益边界相关主张目前只能写成“部分支撑”。",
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
        ("workload", "backend", "elapsed_seconds_mean", "throughput_mib_per_s_mean", "write_avg_latency_us_mean", "read_avg_latency_us_mean", "write_p95_us_mean", "write_p99_us_mean", "read_p95_us_mean", "read_p99_us_mean", "sync_wait_seconds_mean"),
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
        build_t6_rows(),
    )

    write_csv(
        output_dir / "data/D4_recovery_contract_summary.csv",
        ("phase", "session_id", "system_state", "sync_request_seq", "sync_ack_seq", "sync_ack_errno", "resident_pages", "dirty_pages", "pinned_pages", "max_write_epoch", "max_committed_epoch", "dirty_orphan", "length_expected", "length_recovered", "hash_match"),
        build_t4_recovery_rows(recovery_dir),
    )

    figure_paths: List[str] = []
    figure_paths.extend(generate_f123_sources(output_dir))
    figure_paths.extend(generate_f4_figures(output_dir, thesis_dir, realworld_dir))
    stage_summary_csv = write_f5_stage_length_summary(output_dir, DEFAULT_F5_STAGE_LENGTH_RUNS)
    sync_summary_csv = write_f5_sync_frequency_summary(output_dir, DEFAULT_F5_SYNC_FREQUENCY_RUNS)
    figure_paths.extend(generate_f5_figures(output_dir, sweep_dir, DEFAULT_F5_STAGE_LENGTH_RUNS))
    figure_paths.extend(generate_f5_sync_frequency_figures(output_dir, DEFAULT_F5_SYNC_FREQUENCY_RUNS))
    build_f5_index(
        output_dir,
        sweep_dir,
        DEFAULT_F5_STAGE_LENGTH_RUNS,
        stage_summary_csv,
        sync_summary_csv,
        DEFAULT_F5_SYNC_FREQUENCY_RUNS,
    )
    build_data_indexes(output_dir, thesis_dir, realworld_dir, w4_dir, recovery_dir, ke6_dir, bool(t5_rows))
    build_readme(output_dir, figure_paths, bool(t5_rows))

    index_payload = {
        "tables": sorted(str(path.relative_to(output_dir)) for path in (output_dir / "tables").glob("*.csv")),
        "figures": sorted(str(path.relative_to(output_dir)) for path in (output_dir / "figures").glob("*.svg")),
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
            "f5_sync_frequency_runs": {label: relpath(run_dir) for label, _, run_dir in DEFAULT_F5_SYNC_FREQUENCY_RUNS},
            "t5_thesis_runs": {lane: relpath(path) for lane, path in DEFAULT_T5_THESIS_RUNS.items()} if t5_rows else {},
            "t5_realworld_runs": {lane: relpath(path) for lane, path in DEFAULT_T5_REALWORLD_RUNS.items()} if t5_rows else {},
        },
    }
    write_json(output_dir / "indexes/bundle_index.json", index_payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
