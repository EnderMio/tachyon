#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import pathlib
import statistics
from dataclasses import dataclass
from typing import Dict, Iterable, List, Sequence


REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
DEFAULT_OUTPUT_DIR = REPO_ROOT / "docs/review/paper_supplement_bundle"
DEFAULT_RUN = REPO_ROOT / "tests/benchmarks/runs/paper_current_f4_realworld_write_p95"

TITLE_FONT_FAMILY = "Times New Roman, SimSun, Songti SC, STSong, Noto Serif CJK SC, serif"
BODY_FONT_FAMILY = "Times New Roman, SimSun, Songti SC, STSong, Noto Serif CJK SC, serif"
BACKENDS = ("native_posix", "shm_only", "tachyon")
BACKEND_COLORS = {
    "native_posix": "#5b8ff9",
    "shm_only": "#61dDAa",
    "tachyon": "#f6bd16",
}
BACKEND_LABELS = {
    "native_posix": "native_posix",
    "shm_only": "shm_only",
    "tachyon": "tachyon",
}
RESULT_PATH_FIELDS = (
    "baseline_source_path",
    "target_source_path",
    "target_transformed_path",
    "source_path",
    "transformed_path",
)


@dataclass(frozen=True)
class WriteStats:
    write_p95_us: float
    source_write_p95_us: float
    transform_write_p95_us: float
    samples: List[float]
    source_samples: List[float]
    transform_samples: List[float]


def svg_escape(value: object) -> str:
    text = str(value)
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def is_tmpfs_tmp_path(value: str) -> bool:
    if not value:
        return False
    path = pathlib.PurePosixPath(value)
    return len(path.parts) >= 2 and path.parts[0] == "/" and path.parts[1] == "tmp"


def reject_tmpfs_result_paths(row: Dict[str, str], results_path: pathlib.Path) -> None:
    for field in RESULT_PATH_FIELDS:
        value = row.get(field) or ""
        if is_tmpfs_tmp_path(value):
            raise ValueError(f"tmpfs path is not valid for F4 input: {results_path}:{field}={value}")


def load_measured_write_stats(run_dir: pathlib.Path, backend: str) -> WriteStats:
    results_path = run_dir / "results.csv"
    source_values: List[float] = []
    transform_values: List[float] = []
    with results_path.open("r", encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            if row.get("backend") != backend:
                continue
            if row.get("sample_kind") != "measured" or row.get("status") != "ok":
                continue
            reject_tmpfs_result_paths(row, results_path)
            raw_source = row.get("source_write_p95_us")
            if raw_source:
                source_values.append(float(raw_source))
            raw_transform = row.get("transform_write_p95_us")
            if raw_transform:
                transform_values.append(float(raw_transform))
    if not source_values:
        raise RuntimeError(f"missing measured source_write_p95_us for {backend} in {results_path}")
    if not transform_values:
        raise RuntimeError(f"missing measured transform_write_p95_us for {backend} in {results_path}")
    return WriteStats(
        write_p95_us=statistics.fmean(transform_values),
        source_write_p95_us=statistics.fmean(source_values),
        transform_write_p95_us=statistics.fmean(transform_values),
        samples=transform_values,
        source_samples=source_values,
        transform_samples=transform_values,
    )


def load_measured_write_p95(run_dir: pathlib.Path, backend: str):
    stats = load_measured_write_stats(run_dir, backend)
    return stats.write_p95_us, stats.samples


def load_current_values(run_dir: pathlib.Path) -> Dict[str, WriteStats]:
    return {backend: load_measured_write_stats(run_dir, backend) for backend in BACKENDS}


def load_current_values_from_csv(path: pathlib.Path) -> Dict[str, WriteStats]:
    values: Dict[str, WriteStats] = {}
    with path.open("r", encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            if row.get("series") != "current_disk_source_512m":
                continue
            backend = str(row.get("backend") or "")
            if backend not in BACKENDS:
                continue
            samples = [float(value) for value in str(row.get("measured_samples_us") or "").split(";") if value]
            source_samples = [float(value) for value in str(row.get("source_samples_us") or "").split(";") if value]
            transform_samples = [float(value) for value in str(row.get("transform_samples_us") or "").split(";") if value]
            values[backend] = WriteStats(
                write_p95_us=float(row["write_p95_us"]),
                source_write_p95_us=float(row["source_write_p95_us"]),
                transform_write_p95_us=float(row["transform_write_p95_us"]),
                samples=samples,
                source_samples=source_samples,
                transform_samples=transform_samples,
            )
    missing = [backend for backend in BACKENDS if backend not in values]
    if missing:
        raise RuntimeError(f"missing current F4 values for {','.join(missing)} in {path}")
    return values


def write_csv_file(path: pathlib.Path, header: Sequence[str], rows: Iterable[Sequence[object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(header)
        writer.writerows(rows)


def render_current_svg(current: Dict[str, WriteStats]) -> str:
    width = 1080
    height = 480
    margin_l = 80
    margin_r = 28
    margin_t = 58
    margin_b = 132
    plot_w = width - margin_l - margin_r
    plot_h = height - margin_t - margin_b
    max_y = max(stats.write_p95_us for stats in current.values())
    if max_y <= 0:
        max_y = 1.0
    max_y *= 1.18

    bars = (
        ("native_posix", "native_posix", current["native_posix"], BACKEND_COLORS["native_posix"]),
        ("shm_only", "shm_only", current["shm_only"], BACKEND_COLORS["shm_only"]),
        ("tachyon", "tachyon", current["tachyon"], BACKEND_COLORS["tachyon"]),
    )
    group_w = plot_w / len(bars)
    bar_w = min(96.0, group_w * 0.45)
    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#fffdf8"/>',
        f'<text x="{width/2:.1f}" y="28" text-anchor="middle" font-size="20" font-family="{TITLE_FONT_FAMILY}">Real-World 写 p95 延迟</text>',
        f'<text x="22" y="{margin_t + plot_h/2:.1f}" transform="rotate(-90 22 {margin_t + plot_h/2:.1f})" text-anchor="middle" font-size="14" font-family="{BODY_FONT_FAMILY}">us</text>',
    ]
    for tick in range(6):
        value = max_y * tick / 5.0
        y = margin_t + plot_h - plot_h * tick / 5.0
        lines.append(f'<line x1="{margin_l}" y1="{y:.1f}" x2="{margin_l + plot_w}" y2="{y:.1f}" stroke="#e8e1d8" stroke-width="1"/>')
        lines.append(f'<text x="{margin_l - 8}" y="{y + 4:.1f}" text-anchor="end" font-size="11" font-family="{BODY_FONT_FAMILY}">{value:.1f}</text>')

    legend_y = 44
    legend_x = width - 420
    lines.append(f'<rect x="{legend_x}" y="{legend_y - 10}" width="16" height="10" fill="#5b8ff9" stroke="#6b5b4d" stroke-width="0.5"/>')
    lines.append(f'<text x="{legend_x + 24}" y="{legend_y}" font-size="12" font-family="{BODY_FONT_FAMILY}">native_posix</text>')
    lines.append(f'<rect x="{legend_x + 132}" y="{legend_y - 10}" width="16" height="10" fill="#61dDAa" stroke="#6b5b4d" stroke-width="0.5"/>')
    lines.append(f'<text x="{legend_x + 156}" y="{legend_y}" font-size="12" font-family="{BODY_FONT_FAMILY}">shm_only</text>')
    lines.append(f'<rect x="{legend_x + 250}" y="{legend_y - 10}" width="16" height="10" fill="#f6bd16" stroke="#6b5b4d" stroke-width="0.5"/>')
    lines.append(f'<text x="{legend_x + 274}" y="{legend_y}" font-size="12" font-family="{BODY_FONT_FAMILY}">tachyon</text>')

    for idx, (_key, label, stats, color) in enumerate(bars):
        center_x = margin_l + group_w * (idx + 0.5)
        value = stats.write_p95_us
        h = (value / max_y) * plot_h
        x = center_x - bar_w / 2
        y = margin_t + plot_h - h
        lines.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{bar_w:.1f}" height="{h:.1f}" fill="{color}" stroke="#6b5b4d" stroke-width="0.5"/>')
        lines.append(f'<text x="{center_x:.1f}" y="{y - 6:.1f}" text-anchor="middle" font-size="11" font-family="{BODY_FONT_FAMILY}">{value:.2f}</text>')
        lines.append(
            f'<text x="{center_x:.1f}" y="{margin_t + plot_h + 24:.1f}" text-anchor="middle" font-size="12" font-family="{BODY_FONT_FAMILY}">{svg_escape(label)}</text>'
        )
        lines.append(
            f'<text x="{center_x:.1f}" y="{margin_t + plot_h + 42:.1f}" text-anchor="middle" font-size="10" font-family="{BODY_FONT_FAMILY}">n=3</text>'
        )

    source_note = "512 MiB real-world pipeline transform workload"
    lines.append(f'<text x="{width/2:.1f}" y="{height - 22:.1f}" text-anchor="middle" font-size="11" font-family="{BODY_FONT_FAMILY}">{svg_escape(source_note)}</text>')
    lines.append("</svg>")
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Render F4 real-world write p95 latency from current measured run artifacts."
    )
    parser.add_argument("--output-dir", type=pathlib.Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--run", type=pathlib.Path, default=DEFAULT_RUN)
    args = parser.parse_args()
    run_dir = args.run

    current = load_current_values(run_dir)

    data_rows = []
    for backend in BACKENDS:
        stats = current[backend]
        data_rows.append((
            "current_disk_source_512m",
            backend,
            f"{stats.write_p95_us:.6f}",
            f"{stats.source_write_p95_us:.6f}",
            f"{stats.transform_write_p95_us:.6f}",
            run_dir.name,
            ";".join(f"{value:.3f}" for value in stats.samples),
            ";".join(f"{value:.3f}" for value in stats.source_samples),
            ";".join(f"{value:.3f}" for value in stats.transform_samples),
            "disk_source_no_tmpfs_paths",
        ))

    data_dir = args.output_dir / "data"
    figures_dir = args.output_dir / "figures"
    write_csv_file(
        data_dir / "F4_realworld_write_p95.csv",
        (
            "series",
            "backend",
            "write_p95_us",
            "source_write_p95_us",
            "transform_write_p95_us",
            "source",
            "measured_samples_us",
            "source_samples_us",
            "transform_samples_us",
            "path_contract",
        ),
        data_rows,
    )
    figures_dir.mkdir(parents=True, exist_ok=True)
    (figures_dir / "f4_realworld_write_p95.svg").write_text(
        render_current_svg(current),
        encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
