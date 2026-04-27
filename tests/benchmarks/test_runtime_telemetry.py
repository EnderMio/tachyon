#!/usr/bin/env python3
from __future__ import annotations

import csv
import json
import pathlib
import re
import sys
import tempfile
import unittest
from unittest import mock


SCRIPT_DIR = pathlib.Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import runtime_telemetry
import run_cfitsio_suite
import run_fits_real_world_suite
import run_thesis_final_suite
import build_paper_supplement_bundle
import render_f4_realworld_write_p95


class _FakeStdout:
    def __init__(self, lines):
        self._lines = list(lines)
        self.closed = False

    def __iter__(self):
        return iter(self._lines)

    def close(self):
        self.closed = True


class _FakePopen:
    def __init__(self, lines):
        self.pid = 4242
        self.stdout = _FakeStdout(lines)


class RuntimeCompletionContractTest(unittest.TestCase):
    def test_svg_postprocess_converts_to_monochrome_and_scales_fonts(self) -> None:
        svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" width="400" height="300" viewBox="0 0 400 300">'
            '<rect width="100%" height="100%" fill="#fffdf8"/>'
            '<rect x="120" y="80" width="100" height="50" fill="#5b8ff9" stroke="#61dDAa"/>'
            '<text x="170" y="110" font-size="10" fill="#f6bd16">hello</text>'
            '</svg>'
        )

        rendered = build_paper_supplement_bundle.postprocess_svg_for_print(svg)

        self.assertTrue(build_paper_supplement_bundle.svg_uses_only_monochrome_palette(rendered))
        self.assertNotIn("#5b8ff9", rendered.lower())
        self.assertNotIn("#61ddaa", rendered.lower())
        self.assertNotIn("#f6bd16", rendered.lower())
        self.assertRegex(rendered, r'font-size="12(?:\.0+)?"')

    def test_bundle_postprocess_preserves_ppt_overlay_color(self) -> None:
        with tempfile.TemporaryDirectory(dir="/var/tmp") as tmp_dir:
            root = pathlib.Path(tmp_dir)
            figures = root / "figures"
            figures.mkdir()
            (figures / "f4_api_k_distribution_density.svg").write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="80" viewBox="0 0 100 80">'
                '<rect width="100%" height="100%" fill="#ffffff"/>'
                '<path d="M 10 70 C 20 60 30 50 40 40" fill="none" stroke="#2563eb" stroke-width="2"/>'
                '<text x="10" y="20" font-size="10">ppt</text>'
                '</svg>',
                encoding="utf-8",
            )
            (figures / "paper.svg").write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="80" viewBox="0 0 100 80">'
                '<rect width="100%" height="100%" fill="#ffffff"/>'
                '<path d="M 10 70 L 40 40" fill="none" stroke="#2563eb" stroke-width="2"/>'
                '<text x="10" y="20" font-size="10">paper</text>'
                '</svg>',
                encoding="utf-8",
            )

            build_paper_supplement_bundle.postprocess_bundle_svgs_for_print(root)

            ppt = (figures / "f4_api_k_distribution_density.svg").read_text(encoding="utf-8")
            paper = (figures / "paper.svg").read_text(encoding="utf-8")

        self.assertIn("#2563eb", ppt)
        self.assertFalse(build_paper_supplement_bundle.svg_uses_only_monochrome_palette(ppt))
        self.assertNotIn("#2563eb", paper)
        self.assertTrue(build_paper_supplement_bundle.svg_uses_only_monochrome_palette(paper))

    def test_worker_telemetry_capture_exports_mu_evict_fields(self) -> None:
        with tempfile.TemporaryDirectory(dir="/var/tmp") as tmp_dir:
            root = pathlib.Path(tmp_dir)
            raw_log = root / "worker.log"
            mechanism_csv = root / "mechanism.csv"
            proc = _FakePopen(
                [
                    "bench_q3_v1 reason_tag=success pool_total_pages=100 pool_used_pages=70 "
                    "pool_free_pages=30 mpu_queue_pending=0 mpu_queue_inflight=0 "
                    "remote_closeout_queue_observed=1 remote_closeout_queue_pending=0 "
                    "remote_closeout_queue_inflight=0 put_object_requests=0 "
                    "create_multipart_upload_requests=1 upload_part_requests=4 "
                    "complete_multipart_upload_requests=1 abort_multipart_upload_requests=0 "
                    "range_get_requests=0 range_get_bytes=0 event_read_miss_total=0 "
                    "backpressure_enter_throttled_total=1 backpressure_exit_throttled_total=1 "
                    "backpressure_wait_wakeup_total=1 backpressure_wait_timeout_total=0 "
                    "backpressure_gate_state=OPEN gate_episode_count=1 "
                    "gate_episode_duration_ns_mean=84000000 "
                    "evicted_pages_during_gate_episode_mean=21 "
                    "mu_evict_observed_mib_per_s=1000 "
                    "notify_open_source=adaptive_uploaded_clean\n"
                ]
            )

            capture = runtime_telemetry.WorkerTelemetryCapture(raw_log, mechanism_csv)
            capture.start(proc)  # type: ignore[arg-type]
            capture.stop()

            with mechanism_csv.open("r", encoding="utf-8", newline="") as fh:
                rows = list(csv.DictReader(fh))

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["gate_episode_count"], "1")
        self.assertEqual(rows[0]["gate_episode_duration_ns_mean"], "84000000")
        self.assertEqual(rows[0]["evicted_pages_during_gate_episode_mean"], "21.0")
        self.assertEqual(rows[0]["mu_evict_observed_mib_per_s"], "1000.0")
        self.assertEqual(rows[0]["notify_open_source"], "adaptive_uploaded_clean")

    def test_compact_svg_canvas_reduces_empty_border(self) -> None:
        svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" width="400" height="300" viewBox="0 0 400 300">'
            '<rect width="100%" height="100%" fill="#fffdf8"/>'
            '<rect x="120" y="80" width="100" height="50" fill="#333333"/>'
            '<text x="170" y="110" font-size="12">hello</text>'
            '</svg>'
        )

        rendered = build_paper_supplement_bundle.compact_svg_canvas(svg, padding=10)

        match = re.search(r'viewBox="([^"]+)"', rendered)
        self.assertIsNotNone(match)
        assert match is not None
        _x, _y, width, height = [float(value) for value in match.group(1).split()]
        self.assertLess(width, 400.0)
        self.assertLess(height, 300.0)
        self.assertIn(f'width="{build_paper_supplement_bundle.format_svg_number(width)}"', rendered)
        self.assertIn(f'height="{build_paper_supplement_bundle.format_svg_number(height)}"', rendered)
        self.assertRegex(rendered, r'<rect x="[^"]+" y="[^"]+" width="[^"]+" height="[^"]+" fill="#ffffff"/>')

    def test_compact_svg_canvas_ignores_existing_background_rect(self) -> None:
        svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" width="440" height="320" viewBox="20 -10 440 320">'
            '<rect x="20" y="-10" width="440" height="320" fill="#ffffff"/>'
            '<rect x="120" y="80" width="100" height="50" fill="#333333"/>'
            '<text x="170" y="110" font-size="12">hello</text>'
            '</svg>'
        )

        rendered = build_paper_supplement_bundle.compact_svg_canvas(svg, padding=10)

        match = re.search(r'viewBox="([^"]+)"', rendered)
        self.assertIsNotNone(match)
        assert match is not None
        _x, _y, width, height = [float(value) for value in match.group(1).split()]
        self.assertLess(width, 440.0)
        self.assertLess(height, 320.0)

    def test_api_k_vector_figure_uses_summary_table_instead_of_overlapping_point_labels(self) -> None:
        rows = []
        for backend, value in (("native_posix", 1.0), ("shm_only", 0.8)):
            rows.append((backend, "write", value, "r1", "logical_4k"))

        rendered = build_paper_supplement_bundle.svg_api_k_vector_figure(rows)

        self.assertNotIn(">p50<", rendered)
        self.assertNotIn(">p95<", rendered)
        self.assertNotIn(">p99<", rendered)
        self.assertIn(">k_N(us)<", rendered)
        self.assertIn(">k_T(us)<", rendered)
        self.assertIn(">N/T<", rendered)

    def test_api_k_vector_figure_uses_global_log_scale(self) -> None:
        rows = [
            ("native_posix", "write", 1.0, "r1", "logical_4k"),
            ("shm_only", "write", 0.5, "r1", "logical_4k"),
            ("native_posix", "fsync", 7000.0, "r1", "logical_4k"),
            ("shm_only", "fsync", 1000.0, "r1", "logical_4k"),
        ]

        rendered = build_paper_supplement_bundle.svg_api_k_vector_figure(rows)

        self.assertIn("全局 log scale", rendered)
        self.assertNotIn("每个测试项独立线性刻度", rendered)
        self.assertIn("单位开销 k (us/op)", rendered)
        self.assertIn(">1<", rendered)
        self.assertIn(">1000<", rendered)
        self.assertIn(">10000<", rendered)
        self.assertNotIn('fill="#64748b">0</text>', rendered)
        self.assertNotIn('fill="#64748b">7000.0</text>', rendered)

    def test_api_k_vector_figure_keeps_readable_performance_numbers(self) -> None:
        rows = [
            ("native_posix", "write", 0.766007267, "r1", "logical_4k"),
            ("shm_only", "write", 0.408556150, "r1", "logical_4k"),
            ("native_posix", "fsync", 7283.383603233, "r1", "logical_4k"),
            ("shm_only", "fsync", 0.164706250, "r1", "logical_4k"),
        ]

        rendered = build_paper_supplement_bundle.svg_api_k_vector_figure(rows)

        self.assertIn(">0.766<", rendered)
        self.assertIn(">0.409<", rendered)
        self.assertIn(">7283<", rendered)
        self.assertIn(">0.165<", rendered)
        self.assertIn(">1.9x<", rendered)
        self.assertIn(">44220.4x<", rendered)

    def test_api_k_distribution_ecdf_uses_empirical_samples_for_paper(self) -> None:
        rows = []
        for backend, base in (("native_posix", 0.8), ("shm_only", 0.4)):
            for repeat_id in range(1, 6):
                rows.append((backend, "write", repeat_id, base + repeat_id / 100.0, "dist-r1", "logical_4k"))

        rendered = build_paper_supplement_bundle.svg_api_k_distribution_ecdf_figure(rows)

        self.assertIn("批量拟合", rendered)
        self.assertIn("经验 ECDF", rendered)
        self.assertIn("累计概率", rendered)
        self.assertIn(">N: k", rendered)
        self.assertIn(">T: k", rendered)
        self.assertIn('baseline-shift="sub"', rendered)
        self.assertIn(">write,N<", rendered)
        self.assertIn(">write,T<", rendered)
        self.assertNotIn(">a,N<", rendered)
        self.assertNotIn(">a,T<", rendered)
        self.assertNotIn("k_N", rendered)
        self.assertNotIn("k_T", rendered)
        self.assertIn(">p50=", rendered)
        self.assertIn(" L ", rendered)
        self.assertNotIn(" C ", rendered)
        self.assertNotIn("拟合 CDF", rendered)
        self.assertNotIn(">POSIX<", rendered)
        self.assertNotIn(">SHM<", rendered)
        self.assertNotIn("median", rendered)
        self.assertNotIn("Clock::now", rendered)

    def test_api_k_distribution_ecdf_path_uses_declared_x_domain(self) -> None:
        path = build_paper_supplement_bundle.empirical_ecdf_svg_path(
            [5.597598418, 5.598233975, 5.614167541, 5.614992033, 5.634319393],
            min_x=5.278062484,
            max_x=5.634319393,
            margin_l=112.0,
            plot_top=1112.0,
            plot_bottom=1202.0,
            plot_w=560.0,
        )

        self.assertIn("672.0 1112.0", path)
        self.assertNotIn("127.9 1112.0", path)

    def test_api_k_distribution_ecdf_filters_iqr_outliers_for_paper(self) -> None:
        rows = []
        native_values = [5.23 + index * 0.002 for index in range(29)] + [6.70]
        shm_values = [4.50] + [5.58 + index * 0.002 for index in range(29)]
        for repeat_id, value in enumerate(native_values, start=1):
            rows.append(("native_posix", "unlink", repeat_id, value, "dist-r1", "logical_4k"))
        for repeat_id, value in enumerate(shm_values, start=1):
            rows.append(("shm_only", "unlink", repeat_id, value, "dist-r1", "logical_4k"))

        rendered = build_paper_supplement_bundle.svg_api_k_distribution_ecdf_figure(rows)

        self.assertIn("IQR 离群点", rendered)
        self.assertNotIn(">4.50<", rendered)
        self.assertNotIn(">6.70<", rendered)
        self.assertIn(">5.23<", rendered)
        self.assertIn(">5.64<", rendered)

    def test_api_k_distribution_ecdf_uses_linear_x_axis(self) -> None:
        rows = []
        for backend, values in (
            ("native_posix", [1.0, 2.0, 3.0]),
            ("shm_only", [4.0, 5.0, 6.0]),
        ):
            for repeat_id, value in enumerate(values, start=1):
                rows.append((backend, "write", repeat_id, value, "dist-r1", "logical_4k"))

        rendered = build_paper_supplement_bundle.svg_api_k_distribution_ecdf_figure(rows)

        self.assertNotIn("log scale", rendered)
        self.assertIn(">3.50<", rendered)

    def test_api_k_distribution_density_plot_uses_density_curves_for_ppt(self) -> None:
        rows = []
        for api, base in (("write", 0.4), ("read", 0.7)):
            for backend, offset in (("native_posix", 0.4), ("shm_only", 0.0)):
                for repeat_id in range(1, 6):
                    rows.append((backend, api, repeat_id, base + offset + repeat_id / 100.0, "dist-r1", "logical_4k"))

        rendered = build_paper_supplement_bundle.svg_api_k_distribution_density_figure(rows)

        self.assertIn("接口单位代价密度分布", rendered)
        self.assertIn("核密度估计", rendered)
        self.assertIn("概率密度", rendered)
        self.assertIn("write,N", rendered)
        self.assertIn("read,T", rendered)
        self.assertIn("p50", rendered)
        self.assertIn("log scale", rendered)
        self.assertIn("单位开销 k (us/op, log scale)", rendered)
        self.assertIn("fill-opacity", rendered)
        self.assertIn(" C ", rendered)
        self.assertIn(" Z", rendered)
        self.assertIn("统一坐标系", rendered)
        self.assertIn("曲线颜色区分测试项", rendered)
        self.assertEqual(rendered.count('stroke="#e5e7eb"'), 0)
        self.assertEqual(rendered.count(", p50="), 0)
        self.assertNotIn("累计概率 F(k)", rendered)
        self.assertNotIn("拟合 CDF", rendered)
        self.assertFalse(build_paper_supplement_bundle.svg_uses_only_monochrome_palette(rendered))
        self.assertRegex(rendered, r"#[0-9a-fA-F]{6}")
        self.assertNotIn(">POSIX<", rendered)
        self.assertNotIn(">SHM<", rendered)
        self.assertNotIn("Clock::now", rendered)

    def test_api_k_distribution_cdf_trims_saturated_fitted_tails(self) -> None:
        path = build_paper_supplement_bundle.fitted_lognormal_cdf_svg_path(
            [0.400, 0.405, 0.410, 0.415, 0.420],
            min_x=0.400,
            max_x=0.900,
            margin_l=100.0,
            plot_top=10.0,
            plot_bottom=110.0,
            plot_w=500.0,
        )
        coordinates = [float(item) for item in re.findall(r"-?\d+\.\d+", path)]
        xs = coordinates[0::2]

        self.assertLess(max(xs) - min(xs), 500.0 * 0.75)
        self.assertIn(" C ", path)
        self.assertNotIn(" L ", path)

    def test_api_k_distribution_cdf_does_not_draw_top_saturation_line(self) -> None:
        plot_top = 10.0
        path = build_paper_supplement_bundle.fitted_lognormal_cdf_svg_path(
            [5.375131844, 5.361669762, 5.347647730, 5.329921984, 5.278062484],
            min_x=5.278062484,
            max_x=5.634319393,
            margin_l=100.0,
            plot_top=plot_top,
            plot_bottom=110.0,
            plot_w=500.0,
        )
        coordinates = [float(item) for item in re.findall(r"-?\d+\.\d+", path)]
        ys = coordinates[1::2]

        self.assertIn(" C ", path)
        self.assertLess(sum(1 for y in ys if abs(y - plot_top) < 0.15), 4)

    def test_api_k_distribution_cdf_stops_after_near_one_probability(self) -> None:
        plot_top = 10.0
        plot_bottom = 110.0
        path = build_paper_supplement_bundle.fitted_lognormal_cdf_svg_path(
            [5.375131844, 5.361669762, 5.347647730, 5.329921984, 5.278062484],
            min_x=5.278062484,
            max_x=5.634319393,
            margin_l=100.0,
            plot_top=plot_top,
            plot_bottom=plot_bottom,
            plot_w=500.0,
        )
        coordinates = [float(item) for item in re.findall(r"-?\d+\.\d+", path)]
        xs = coordinates[0::2]
        ys = coordinates[1::2]
        final_probability = (plot_bottom - ys[-1]) / (plot_bottom - plot_top)

        self.assertLess(max(xs), 600.0)
        self.assertGreater(max(xs), 100.0)
        self.assertGreaterEqual(final_probability, 0.998)

    def test_chapter5_builders_emit_required_data_rows(self) -> None:
        with tempfile.TemporaryDirectory(dir="/var/tmp") as tmp_dir:
            root = pathlib.Path(tmp_dir)
            k_run = root / "api-k-vector-r1"
            k_run.mkdir()
            (k_run / "k_vector.csv").write_text(
                "\n".join(
                    [
                        "backend,api,k_us",
                        *[
                            f"{backend},{api},{2.0 if backend == 'native_posix' else 1.0}"
                            for backend in ("native_posix", "shm_only")
                            for api in build_paper_supplement_bundle.API_K_VECTOR_APIS
                        ],
                        "",
                    ]
                ),
                encoding="utf-8",
            )
            (k_run / "fit_summary.json").write_text(
                json.dumps(
                    {
                        "run_id": "api-k-vector-r1",
                        "iterations": 10000,
                        "bytes_per_op": 4096,
                        "alignment_bytes": 4096,
                        "warmup_mode": "logical_4k",
                        "backends": ["native_posix", "shm_only"],
                        "cases": list(build_paper_supplement_bundle.API_K_VECTOR_FORMAL_CASES),
                        "collect_latency_samples": False,
                        "cpu_governors": {"governor_warning": ""},
                        "fits": {
                            "native_posix": {"rank": 16, "columns": 16},
                            "shm_only": {"rank": 16, "columns": 16},
                        },
                    }
                ),
                encoding="utf-8",
            )
            dist_run = root / "api-k-distribution-r1"
            dist_run.mkdir()
            (dist_run / "k_distribution.csv").write_text(
                "\n".join(
                    [
                        "backend,api,repeat_id,k_us,source_cases,batch_sizes,r2,run_id,warmup_mode,bytes_per_op,alignment_bytes",
                        *[
                            f"{backend},{api},{repeat_id},{0.8 if backend == 'native_posix' else 0.4},{api},\"1000,5000,10000\",0.99,api-k-distribution-r1,logical_4k,4096,4096"
                            for backend in ("native_posix", "shm_only")
                            for api in build_paper_supplement_bundle.CHAPTER5_API_ORDER
                            for repeat_id in range(1, 31)
                        ],
                        "",
                    ]
                ),
                encoding="utf-8",
            )
            (dist_run / "fit_summary.json").write_text(
                json.dumps(
                    {
                        "run_id": "api-k-distribution-r1",
                        "distribution_method": "batch_linear_fit",
                        "k_estimator": "per_repeat_nnls",
                        "repeats": 30,
                        "batch_sizes": [1000, 5000, 10000],
                        "tachyon_max_files": 32768,
                        "build_type": "RelWithDebInfo",
                        "bytes_per_op": 4096,
                        "alignment_bytes": 4096,
                        "warmup_mode": "logical_4k",
                        "backends": ["native_posix", "shm_only"],
                        "collect_latency_samples": False,
                        "cpu_governors": {"governor_warning": ""},
                        "cases": list(build_paper_supplement_bundle.API_K_VECTOR_FORMAL_CASES),
                    }
                ),
                encoding="utf-8",
            )
            thesis = root / "thesis"
            thesis.mkdir()
            (thesis / "results.csv").write_text(
                "\n".join(
                    [
                        "backend,workload,status,sample_kind,write_ops,read_ops,fsync_count,strace_open_calls,strace_read_calls,strace_write_calls,strace_seek_calls,strace_fsync_calls,strace_close_calls,op_count,elapsed_seconds,write_seconds,read_seconds,barrier_seconds,close_seconds,sync_wait_seconds,object_putobject_calls,object_upload_part_calls,object_complete_multipart_calls,foreground_completion_seconds,background_object_store_completion_seconds,backend_drain_after_foreground_seconds",
                        "native_posix,sequential,ok,measured,2,3,1,1,3,2,4,1,1,9,1.0,0.2,0.3,0.01,0.02,0.03,0,0,0,,,",
                        "tachyon,sequential,ok,measured,2,3,1,1,3,2,4,1,1,9,1.5,0.21,0.31,0.02,0.03,0.05,1,2,1,1.1,1.4,0.3",
                        "",
                    ]
                ),
                encoding="utf-8",
            )
            realworld = root / "realworld"
            realworld.mkdir()
            (realworld / "results.csv").write_text("backend,workload,status,sample_kind\n", encoding="utf-8")
            w4 = root / "w4"
            measured = w4 / "suite_runs" / "w4" / "measured01"
            measured.mkdir(parents=True)
            (measured / "results.csv").write_text(
                "\n".join(
                    [
                        "backend,workload,status,data_write_ops,verify_sample_count,flush_count,close_seconds",
                        "tachyon,create,ok,5,2,1,0.1",
                        "",
                    ]
                ),
                encoding="utf-8",
            )

            api_k_rows = build_paper_supplement_bundle.build_chapter5_api_k_vector_rows(search_root=root)
            api_k_distribution_rows = build_paper_supplement_bundle.build_chapter5_api_k_distribution_rows(search_root=root)
            call_rows = build_paper_supplement_bundle.build_chapter5_api_call_vector_rows(
                thesis_dir=thesis,
                realworld_dir=realworld,
                w4_dir=w4,
            )
            residual_rows = build_paper_supplement_bundle.build_chapter5_residual_breakdown_rows(
                thesis_dir=thesis,
                realworld_dir=realworld,
                w4_dir=root / "missing-w4",
            )

        self.assertEqual(len(api_k_rows), len(build_paper_supplement_bundle.CHAPTER5_API_ORDER) * 2)
        self.assertGreaterEqual(len(api_k_distribution_rows), 2)
        self.assertIn(("sequential", "native_posix", 1, 3, 2, 4, 0, 1, 1, 0, 0, 12), call_rows)
        self.assertIn(("sequential", "tachyon", 1, 3, 2, 4, 0, 1, 1, 0, 0, 12), call_rows)
        self.assertIn(("create", "tachyon", 0, 2, 5, 0, 0, 1, 1, 0, 0, 9), call_rows)
        self.assertTrue(any(row[0] == "thesis:sequential" and row[1] == "tachyon" for row in residual_rows))

    def test_chapter5_api_k_source_rejects_incomplete_sample_run(self) -> None:
        with tempfile.TemporaryDirectory(dir="/var/tmp") as tmp_dir:
            root = pathlib.Path(tmp_dir)
            incomplete_run = root / "api-k-vector-incomplete"
            incomplete_run.mkdir()
            (incomplete_run / "k_vector.csv").write_text(
                "backend,api,k_us\nnative_posix,write,1.0\nshm_only,write,0.8\n",
                encoding="utf-8",
            )
            (incomplete_run / "fit_summary.json").write_text(
                json.dumps(
                    {
                        "run_id": "api-k-vector-incomplete",
                        "iterations": 10000,
                        "bytes_per_op": 4096,
                        "alignment_bytes": 4096,
                        "warmup_mode": "logical_4k",
                        "backends": ["native_posix", "shm_only"],
                        "cases": ["write"],
                        "collect_latency_samples": True,
                        "cpu_governors": {"governor_warning": ""},
                        "fits": {
                            "native_posix": {"rank": 1, "columns": 16},
                            "shm_only": {"rank": 1, "columns": 16},
                        },
                    }
                ),
                encoding="utf-8",
            )

            rows = build_paper_supplement_bundle.build_chapter5_api_k_vector_rows(search_root=root)

        self.assertEqual(rows, [])

    def test_chapter5_api_k_distribution_rejects_unoptimized_build(self) -> None:
        with tempfile.TemporaryDirectory(dir="/var/tmp") as tmp_dir:
            run = pathlib.Path(tmp_dir) / "api-k-distribution-debug"
            run.mkdir()
            (run / "k_distribution.csv").write_text(
                "\n".join(
                    [
                        "backend,api,repeat_id,k_us",
                        *[
                            f"{backend},{api},{repeat_id},1.0"
                            for backend in ("native_posix", "shm_only")
                            for api in build_paper_supplement_bundle.CHAPTER5_API_K_DISTRIBUTION_REQUIRED_APIS
                            for repeat_id in range(1, 31)
                        ],
                        "",
                    ]
                ),
                encoding="utf-8",
            )
            (run / "fit_summary.json").write_text(
                json.dumps(
                    {
                        "run_id": "api-k-distribution-debug",
                        "distribution_method": "batch_linear_fit",
                        "k_estimator": "per_repeat_nnls",
                        "repeats": 30,
                        "batch_sizes": [1000, 5000, 10000],
                        "tachyon_max_files": 32768,
                        "build_type": "",
                        "bytes_per_op": 4096,
                        "alignment_bytes": 4096,
                        "warmup_mode": "logical_4k",
                        "backends": ["native_posix", "shm_only"],
                        "collect_latency_samples": False,
                        "cpu_governors": {"governor_warning": ""},
                    }
                ),
                encoding="utf-8",
            )

            reason = build_paper_supplement_bundle._formal_api_k_distribution_reason(run)

        self.assertEqual(reason, "build_type must be Release or RelWithDebInfo")

    def test_recover_stats_sampler_uses_remote_commit_gap_for_generation_gap(self) -> None:
        with tempfile.TemporaryDirectory(dir="/var/tmp") as tmp_dir:
            pool_csv_path = pathlib.Path(tmp_dir) / "pool.csv"
            sampler = runtime_telemetry.RecoverStatsSampler(
                repo_root=pathlib.Path("/repo"),
                pool_csv_path=pool_csv_path,
                env={},
                tracked_paths=["/tachyon/test.dat"],
                sample_interval_sec=60.0,
            )
            sampler.start()
            sampler._append_rows(
                {
                    "session_id": 7,
                    "system_state": {"name": "READY"},
                    "pool": {
                        "used_pages": 4,
                        "free_pages": 12,
                        "dirty_pages": 1,
                        "pinned_pages": 0,
                        "dirty_orphan_files": 0,
                    },
                    "backpressure": {
                        "gate_state": "idle",
                        "high_pages": 32,
                        "low_pages": 16,
                    },
                    "pressure_authority": {
                        "phase": "idle",
                        "owner": "none",
                    },
                    "tracked_files": [
                        {
                            "filename": "/tachyon/test.dat",
                            "sync_request_seq": 9,
                            "sync_ack_seq": 9,
                            "local_visible_generation": 17,
                            "remote_committed_generation": 5,
                            "max_write_epoch": 11,
                            "max_committed_epoch": 4,
                            "resident_pages": 1,
                            "dirty_pages": 1,
                            "pinned_pages": 0,
                            "dirty_orphan": False,
                        }
                    ],
                }
            )
            sampler.stop()

            with pool_csv_path.open(newline="", encoding="utf-8") as fh:
                rows = list(csv.DictReader(fh))

        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["sync_gap"], "0")
        self.assertNotIn("sync_requested_generation", row)
        self.assertNotIn("sync_acked_generation", row)
        self.assertEqual(row["local_visible_generation"], "17")
        self.assertEqual(row["remote_committed_generation"], "5")
        self.assertEqual(row["generation_gap"], "12")

    def test_case_isolation_uses_var_tmp_manifest_journal_by_default(self) -> None:
        with mock.patch.dict(run_fits_real_world_suite.os.environ, {}, clear=True):
            isolation = run_fits_real_world_suite.build_case_isolation(
                "f4_case_run",
                "tachyon",
                "pipeline_transform",
            )

        self.assertIsNotNone(isolation)
        assert isolation is not None
        self.assertEqual(
            isolation.env["TACHYON_MANIFEST_JOURNAL_PATH"],
            "/var/tmp/tachyon_manifest_journal_tachyon_shm_pool_f4_case_run_tachyon_pipeline_transform.bin",
        )
        self.assertFalse(isolation.env["TACHYON_MANIFEST_JOURNAL_PATH"].startswith("/tmp/"))

    def test_thesis_backend_env_uses_var_tmp_manifest_journal_by_default(self) -> None:
        with mock.patch.dict(run_thesis_final_suite.os.environ, {}, clear=True):
            env = run_thesis_final_suite.backend_env(
                "tachyon",
                run_id="thesis_case_run",
                case_id="random64k",
                unique_suffix="sample01",
            )

        self.assertIsNotNone(env)
        assert env is not None
        self.assertEqual(
            env["TACHYON_MANIFEST_JOURNAL_PATH"],
            "/var/tmp/tachyon_manifest_journal_tachyon_shm_pool_thesis_case_run_random64k_sample01.bin",
        )
        self.assertFalse(env["TACHYON_MANIFEST_JOURNAL_PATH"].startswith("/tmp/"))

    def test_cleanup_case_isolation_removes_manifest_journal_and_payload(self) -> None:
        with tempfile.TemporaryDirectory(dir="/var/tmp") as tmp_dir:
            root = pathlib.Path(tmp_dir)
            shm_path = root / "tachyon_shm_pool_case"
            journal_path = root / "journal.bin"
            payload_path = pathlib.Path(str(journal_path) + ".payload")
            shm_path.write_text("", encoding="utf-8")
            journal_path.write_text("", encoding="utf-8")
            payload_path.write_text("", encoding="utf-8")

            isolation = run_fits_real_world_suite.CaseIsolation(
                shm_name="tachyon_shm_pool_case",
                shm_object_path=str(shm_path),
                env={"TACHYON_MANIFEST_JOURNAL_PATH": str(journal_path)},
            )
            run_fits_real_world_suite.cleanup_case_isolation(pathlib.Path("/"), isolation)

            self.assertFalse(shm_path.exists())
            self.assertFalse(journal_path.exists())
            self.assertFalse(payload_path.exists())

    def test_realworld_case_paths_use_configurable_disk_source_root(self) -> None:
        paths = run_fits_real_world_suite.case_paths(
            "native_posix",
            "pipeline_transform",
            "disk_source_contract",
            target_root="/var/tmp/tachyon-realworld-targets",
            baseline_source_root="/var/tmp/tachyon-realworld-sources",
        )

        self.assertTrue(paths.baseline_source_path.startswith("/var/tmp/tachyon-realworld-sources/"))
        self.assertTrue(paths.target_source_path.startswith("/var/tmp/tachyon-realworld-targets/"))
        self.assertEqual(paths.source_path, paths.baseline_source_path)
        self.assertFalse(paths.baseline_source_path.startswith("/tmp/"))

    def test_realworld_planned_cases_record_configurable_disk_source_root(self) -> None:
        cases = run_fits_real_world_suite.planned_cases(
            ["native_posix"],
            ["pipeline_transform"],
            "disk_source_contract",
            target_root="/var/tmp/tachyon-realworld-targets",
            baseline_source_root="/var/tmp/tachyon-realworld-sources",
        )

        self.assertEqual(len(cases), 1)
        self.assertTrue(cases[0]["baseline_source_path"].startswith("/var/tmp/tachyon-realworld-sources/"))
        self.assertEqual(cases[0]["source_path"], cases[0]["baseline_source_path"])

    def test_f4_write_p95_loader_rejects_tmpfs_paths(self) -> None:
        with tempfile.TemporaryDirectory(dir="/var/tmp") as tmp_dir:
            run_dir = pathlib.Path(tmp_dir)
            (run_dir / "results.csv").write_text(
                "\n".join(
                    [
                        "backend,sample_kind,status,write_p95_latency_us,baseline_source_path,target_source_path,target_transformed_path",
                        "tachyon,measured,ok,30.0,/tmp/source.fits,/tachyon/source.fits,/tachyon/source.fits.xform.fits",
                        "",
                    ]
                ),
                encoding="utf-8",
            )

            with self.assertRaisesRegex(ValueError, "tmpfs"):
                render_f4_realworld_write_p95.load_measured_write_p95(run_dir, "tachyon")

    def test_f4_write_p95_loader_uses_transform_write_as_primary_metric(self) -> None:
        with tempfile.TemporaryDirectory(dir="/var/tmp") as tmp_dir:
            run_dir = pathlib.Path(tmp_dir)
            (run_dir / "results.csv").write_text(
                "\n".join(
                    [
                        "backend,sample_kind,status,write_p95_latency_us,source_write_p95_us,transform_write_p95_us,baseline_source_path,target_source_path,target_transformed_path",
                        "tachyon,measured,ok,90.0,90.0,10.0,/var/tmp/source.fits,/tachyon/source.fits,/tachyon/source.fits.xform.fits",
                        "tachyon,measured,ok,80.0,80.0,20.0,/var/tmp/source2.fits,/tachyon/source2.fits,/tachyon/source2.fits.xform.fits",
                        "",
                    ]
                ),
                encoding="utf-8",
            )

            write_p95_us, samples = render_f4_realworld_write_p95.load_measured_write_p95(
                run_dir,
                "tachyon",
            )

        self.assertEqual(write_p95_us, 15.0)
        self.assertEqual(samples, [10.0, 20.0])

    def test_realworld_primary_write_latency_excludes_source_initialization_write(self) -> None:
        row = run_fits_real_world_suite.result_row_from_parsed(
            timestamp="2026-04-24T00:00:00Z",
            backend="tachyon",
            workload="pipeline_transform",
            paths=run_fits_real_world_suite.CasePaths(
                baseline_source_path="/var/tmp/source.fits",
                target_source_path="/tachyon/source.fits",
                target_transformed_path="/tachyon/source.fits.xform.fits",
            ),
            parsed={
                "elapsed_seconds": "1.0",
                "source_write_avg_us": "90.0",
                "source_write_p50_us": "91.0",
                "source_write_p95_us": "92.0",
                "source_write_p99_us": "93.0",
                "transform_write_avg_us": "10.0",
                "transform_write_p50_us": "11.0",
                "transform_write_p95_us": "12.0",
                "transform_write_p99_us": "13.0",
            },
            width=1,
            height=1,
            flush_interval_rows=0,
            result_parser="fits",
            strace_summary=None,
        )

        self.assertEqual(row.write_avg_latency_us, 10.0)
        self.assertEqual(row.write_p50_latency_us, 11.0)
        self.assertEqual(row.write_p95_latency_us, 12.0)
        self.assertEqual(row.write_p99_latency_us, 13.0)

    def test_derive_runtime_completion_contract_separates_checkpoint_from_drain(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = pathlib.Path(tmp_dir)
            application_events = root / "application_events.jsonl"
            application_events.write_text(
                "\n".join(
                    [
                        '{"ts_monotonic_ns": 1000000000, "event": "start"}',
                        '{"ts_monotonic_ns": 5200000000, "event": "result"}',
                        "",
                    ]
                ),
                encoding="utf-8",
            )
            mechanism_csv = root / "mechanism_timeseries.csv"
            mechanism_csv.write_text(
                "\n".join(
                    [
                        "ts_monotonic_ns,ts_since_start_sec,put_object_requests,complete_multipart_upload_requests,upload_part_requests,mpu_queue_pending,mpu_queue_inflight",
                        "1000000000,0.0,0,0,1,3,1",
                        "5600000000,4.6,0,1,2,1,1",
                        "7000000000,6.0,0,1,2,0,0",
                        "",
                    ]
                ),
                encoding="utf-8",
            )

            contract = runtime_telemetry.derive_runtime_completion_contract(
                application_events,
                mechanism_csv,
            )

        self.assertEqual(contract["foreground_completion_observed"], 1)
        self.assertEqual(contract["foreground_completion_event"], "result")
        self.assertAlmostEqual(contract["foreground_completion_seconds"], 4.2)
        self.assertEqual(contract["background_completion_checkpoint_reached"], 1)
        self.assertEqual(contract["background_object_store_completion_source"], "complete_multipart_upload")
        self.assertAlmostEqual(contract["background_object_store_completion_seconds"], 4.6)
        self.assertAlmostEqual(contract["background_completion_after_foreground_seconds"], 0.4)
        self.assertEqual(contract["backend_drain_completed"], 1)
        self.assertAlmostEqual(contract["backend_drain_completion_seconds"], 6.0)
        self.assertAlmostEqual(contract["backend_drain_after_foreground_seconds"], 1.8)
        self.assertEqual(contract["completion_contract_status"], "ok")

    def test_derive_runtime_completion_contract_waits_for_remote_closeout_queue_drain(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = pathlib.Path(tmp_dir)
            application_events = root / "application_events.jsonl"
            application_events.write_text(
                "\n".join(
                    [
                        '{"ts_monotonic_ns": 1000000000, "event": "start"}',
                        '{"ts_monotonic_ns": 5200000000, "event": "result"}',
                        "",
                    ]
                ),
                encoding="utf-8",
            )
            mechanism_csv = root / "mechanism_timeseries.csv"
            mechanism_csv.write_text(
                "\n".join(
                    [
                        "ts_monotonic_ns,ts_since_start_sec,put_object_requests,complete_multipart_upload_requests,upload_part_requests,mpu_queue_pending,mpu_queue_inflight,remote_closeout_queue_observed,remote_closeout_queue_pending,remote_closeout_queue_inflight",
                        "1000000000,0.0,0,0,0,0,0,1,1,0",
                        "5600000000,4.6,1,0,0,0,0,1,0,1",
                        "7000000000,6.0,1,0,0,0,0,1,0,1",
                        "8200000000,7.2,1,0,0,0,0,1,0,0",
                        "",
                    ]
                ),
                encoding="utf-8",
            )

            contract = runtime_telemetry.derive_runtime_completion_contract(
                application_events,
                mechanism_csv,
            )

        self.assertEqual(contract["background_object_store_completion_source"], "put_object")
        self.assertEqual(contract["backend_drain_completed"], 1)
        self.assertAlmostEqual(contract["backend_drain_completion_seconds"], 7.2)
        self.assertAlmostEqual(contract["backend_drain_after_foreground_seconds"], 3.0)
        self.assertEqual(contract["completion_contract_status"], "ok")

    def test_derive_runtime_completion_contract_keeps_checkpoint_fields_absent_without_object_store_artifact(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = pathlib.Path(tmp_dir)
            application_events = root / "application_events.jsonl"
            application_events.write_text(
                "\n".join(
                    [
                        '{"ts_monotonic_ns": 1000000000, "event": "start"}',
                        '{"ts_monotonic_ns": 5200000000, "event": "result"}',
                        "",
                    ]
                ),
                encoding="utf-8",
            )
            mechanism_csv = root / "mechanism_timeseries.csv"
            mechanism_csv.write_text(
                "\n".join(
                    [
                        "ts_monotonic_ns,ts_since_start_sec,put_object_requests,complete_multipart_upload_requests,upload_part_requests,mpu_queue_pending,mpu_queue_inflight",
                        "1000000000,0.0,0,0,1,3,1",
                        "7000000000,6.0,0,0,2,0,0",
                        "",
                    ]
                ),
                encoding="utf-8",
            )

            contract = runtime_telemetry.derive_runtime_completion_contract(
                application_events,
                mechanism_csv,
            )

        self.assertEqual(contract["foreground_completion_observed"], 1)
        self.assertEqual(contract["background_completion_checkpoint_reached"], 0)
        self.assertIsNone(contract["background_object_store_completion_seconds"])
        self.assertEqual(contract["background_object_store_completion_source"], "")
        self.assertIsNone(contract["background_completion_after_foreground_seconds"])
        self.assertEqual(contract["backend_drain_completed"], 0)
        self.assertIsNone(contract["backend_drain_completion_seconds"])
        self.assertIsNone(contract["backend_drain_after_foreground_seconds"])
        self.assertEqual(contract["completion_contract_status"], "insufficient_evidence")

    def test_realworld_results_export_split_completion_columns(self) -> None:
        columns = run_fits_real_world_suite.result_columns()
        for expected in (
            "foreground_completion_seconds",
            "foreground_completion_event",
            "background_object_store_completion_seconds",
            "background_object_store_completion_source",
            "background_completion_after_foreground_seconds",
            "backend_drain_completion_seconds",
            "backend_drain_after_foreground_seconds",
            "completion_contract_status",
        ):
            self.assertIn(expected, columns)

        row = run_fits_real_world_suite.ResultRow(
            timestamp_utc="2026-04-24T00:00:00Z",
            backend="tachyon",
            workload="pipeline_transform",
            mode="pipeline_transform",
            baseline_source_path="/var/tmp/a",
            target_source_path="/tachyon/b",
            target_transformed_path="/tachyon/b.xform",
            width=1,
            height=1,
            flush_interval_rows=0,
            result_parser="fits",
            elapsed_seconds=1.0,
            write_seconds=0.1,
            read_transform_seconds=0.2,
            source_read_seconds=0.21,
            transform_compute_seconds=0.22,
            transform_write_seconds=0.23,
            verify_seconds=0.3,
            flush_seconds=0.4,
            close_seconds=0.5,
            source_create_close_seconds=0.51,
            source_read_close_seconds=0.52,
            transform_close_seconds=0.53,
            verify_close_seconds=0.54,
            source_write_ops=1,
            source_read_ops=1,
            transform_write_ops=1,
            verify_read_ops=1,
            source_write_avg_us=1.0,
            source_write_p50_us=1.0,
            source_write_p95_us=1.0,
            source_write_p99_us=1.0,
            source_read_avg_us=1.0,
            source_read_p50_us=1.0,
            source_read_p95_us=1.0,
            source_read_p99_us=1.0,
            transform_write_avg_us=1.0,
            transform_write_p50_us=1.0,
            transform_write_p95_us=1.0,
            transform_write_p99_us=1.0,
            verify_read_avg_us=1.0,
            verify_read_p50_us=1.0,
            verify_read_p95_us=1.0,
            verify_read_p99_us=1.0,
            write_avg_latency_us=1.0,
            write_p50_latency_us=1.0,
            write_p95_latency_us=1.0,
            write_p99_latency_us=1.0,
            read_avg_latency_us=1.0,
            read_p50_latency_us=1.0,
            read_p95_latency_us=1.0,
            read_p99_latency_us=1.0,
            sync_wait_seconds=0.9,
            image_bytes=1,
            transfer_bytes=1,
            logical_write_bytes=1,
            throughput_mib_per_s=1.0,
            image_mib=1.0,
            checksum=1,
            verify_checksum=1,
            flush_count=1,
            source_reopen_ok=1,
            transformed_reopen_ok=1,
            data_ok=1,
            relative_speedup=1.0,
            app_user_cpu_seconds=1.0,
            app_system_cpu_seconds=1.0,
            app_maxrss_kib=1,
            app_voluntary_ctx_switches=1,
            app_involuntary_ctx_switches=1,
            worker_user_cpu_seconds=1.0,
            worker_system_cpu_seconds=1.0,
            worker_maxrss_kib=1,
            worker_voluntary_ctx_switches=1,
            worker_involuntary_ctx_switches=1,
            strace_capture_status="ok",
            strace_total_calls=1,
            strace_total_errors=0,
            strace_open_calls=1,
            strace_read_calls=1,
            strace_write_calls=1,
            strace_seek_calls=1,
            strace_fsync_calls=1,
            strace_close_calls=1,
            strace_network_calls=1,
            status="ok",
            error="",
            foreground_completion_seconds=1.25,
            foreground_completion_event="result",
            background_object_store_completion_seconds=1.75,
            background_object_store_completion_source="put_object",
            background_completion_after_foreground_seconds=0.5,
            backend_drain_completion_seconds=2.25,
            backend_drain_after_foreground_seconds=1.0,
            completion_contract_status="ok",
        )
        csv_row = run_fits_real_world_suite.row_to_csv(row)
        mapping = dict(zip(columns, csv_row))
        self.assertEqual(mapping["foreground_completion_event"], "result")
        self.assertEqual(mapping["background_object_store_completion_source"], "put_object")
        self.assertEqual(mapping["completion_contract_status"], "ok")
        self.assertEqual(mapping["foreground_completion_seconds"], "1.250000")
        self.assertEqual(mapping["background_object_store_completion_seconds"], "1.750000")
        self.assertEqual(mapping["backend_drain_completion_seconds"], "2.250000")

    def test_thesis_results_export_split_completion_columns(self) -> None:
        columns = run_thesis_final_suite.result_columns()
        for expected in (
            "foreground_completion_seconds",
            "foreground_completion_event",
            "background_object_store_completion_seconds",
            "background_object_store_completion_source",
            "background_completion_after_foreground_seconds",
            "backend_drain_completion_seconds",
            "backend_drain_after_foreground_seconds",
            "completion_contract_status",
        ):
            self.assertIn(expected, columns)

    def test_worker_artifact_parsers_ignore_corrupted_bench_q3_numeric_tokens(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            log_path = pathlib.Path(tmp_dir) / "worker.log"
            log_path.write_text(
                "\n".join(
                    [
                        "bench_q3_v1 reason_tag=REMOTE_CLOSEOUT "
                        "put_object_requests=1 retry_max=REMOTE_CLOSEOUT_DRAIN2 "
                        "retries_triggered=not_an_int logical_dirty_bytes=1024 "
                        "upload_bytes=2048",
                        "bench_q3_v1 reason_tag=LOCAL_DURABLE "
                        "put_object_requests=2 retry_max=3 retries_triggered=1 "
                        "logical_dirty_bytes=4096 upload_bytes=8192",
                        "",
                    ]
                ),
                encoding="utf-8",
            )

            for suite in (run_fits_real_world_suite, run_cfitsio_suite):
                metrics = suite.parse_worker_artifact_metrics(log_path, "tachyon")
                self.assertEqual(metrics["object_putobject_calls"], 3)
                self.assertEqual(metrics["logical_dirty_bytes"], 5120)
                self.assertEqual(metrics["upload_bytes"], 10240)
                self.assertEqual(metrics["worker_retry_events"], 1)
                self.assertEqual(metrics["worker_retry_max"], 3)

    def test_worker_artifact_fields_use_pending_remote_commit_name(self) -> None:
        self.assertIn(
            "file_pending_remote_commit_pages",
            run_fits_real_world_suite.WORKER_ARTIFACT_FIELD_NAMES,
        )
        self.assertIn(
            "file_pending_remote_commit_pages",
            run_thesis_final_suite.WORKER_LOG_RESULT_FIELDS,
        )
        self.assertNotIn(
            "file_dirty_pages",
            run_fits_real_world_suite.WORKER_ARTIFACT_FIELD_NAMES,
        )
        self.assertNotIn(
            "file_dirty_pages",
            run_thesis_final_suite.WORKER_LOG_RESULT_FIELDS,
        )

    def test_paper_supplement_t3_exports_split_completion_columns(self) -> None:
        self.assertIn(
            "foreground_completion_seconds_mean",
            build_paper_supplement_bundle.T3_MAIN_RESULT_FIELDS,
        )
        self.assertIn(
            "background_object_store_completion_seconds_mean",
            build_paper_supplement_bundle.T3_MAIN_RESULT_FIELDS,
        )
        self.assertIn(
            "backend_drain_completion_seconds_mean",
            build_paper_supplement_bundle.T3_MAIN_RESULT_FIELDS,
        )

        with tempfile.TemporaryDirectory() as tmp_dir:
            root = pathlib.Path(tmp_dir)
            thesis_dir = root / "thesis"
            realworld_dir = root / "realworld"
            w4_dir = root / "w4"
            thesis_dir.mkdir()
            realworld_dir.mkdir()
            (w4_dir / "suite_runs" / "w4" / "measured1").mkdir(parents=True)
            (thesis_dir / "results.csv").write_text(
                "\n".join(
                    [
                        "workload,backend,status,elapsed_seconds,throughput_mib_per_s,write_seconds,write_ops,read_seconds,read_ops,barrier_seconds,close_seconds,foreground_completion_seconds,background_object_store_completion_seconds,background_completion_after_foreground_seconds,backend_drain_completion_seconds,backend_drain_after_foreground_seconds,completion_contract_status",
                        "seq,tachyon,ok,10,1,2,4,1,2,0.2,0.3,4.0,6.0,2.0,7.0,3.0,ok",
                        "",
                    ]
                ),
                encoding="utf-8",
            )
            (realworld_dir / "results.csv").write_text("workload,backend,status\n", encoding="utf-8")
            (w4_dir / "suite_runs" / "w4" / "measured1" / "results.csv").write_text(
                "workload,backend,status\n",
                encoding="utf-8",
            )

            rows = build_paper_supplement_bundle.build_t3_long_rows(
                thesis_dir,
                realworld_dir,
                w4_dir,
            )

        self.assertEqual(len(rows), 1)
        mapping = dict(zip(build_paper_supplement_bundle.T3_MAIN_RESULT_FIELDS, rows[0]))
        self.assertEqual(mapping["sync_wait_seconds_mean"], "0.500000")
        self.assertEqual(mapping["foreground_completion_seconds_mean"], "4.000000")
        self.assertEqual(mapping["background_object_store_completion_seconds_mean"], "6.000000")
        self.assertEqual(mapping["backend_drain_completion_seconds_mean"], "7.000000")
        self.assertEqual(mapping["completion_contract_ok_count"], "1")


if __name__ == "__main__":
    unittest.main()
