#!/usr/bin/env python3
from __future__ import annotations

import csv
import pathlib
import re
import tempfile
import unittest


SCRIPT_DIR = pathlib.Path(__file__).resolve().parent
import sys

if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import build_paper_supplement_bundle as bundle


class PaperSupplementBundleFigureTest(unittest.TestCase):
    def test_default_thesis_dir_uses_repeat30_w2_dropcache_macro_suite(self) -> None:
        self.assertEqual(bundle.DEFAULT_THESIS_DIR.name, "paper_t3_thesis_r30_w2_dropcache_20260429_perf_r2")

    def test_default_x8_dir_uses_20260429_perf_sweep(self) -> None:
        self.assertEqual(bundle.DEFAULT_X8_JOINT_SWEEP_DIR.name, "paper_x8_joint_sweep_20260429_perf")

    def test_d2_thesis_statistics_do_not_merge_legacy_extra_runs(self) -> None:
        self.assertEqual(bundle.DEFAULT_D2_THESIS_BASE_DIRS, (bundle.DEFAULT_THESIS_DIR,))
        self.assertEqual(bundle.DEFAULT_D2_THESIS_EXTRA_PREFIXES, ())

    def test_discover_benchmark_run_dirs_empty_prefixes_disable_discovery(self) -> None:
        with tempfile.TemporaryDirectory(dir="/var/tmp") as tmp:
            root = pathlib.Path(tmp)
            run_dir = root / "paper_d2_thesis_legacy"
            run_dir.mkdir()
            (run_dir / "results.csv").write_text("status\nok\n", encoding="utf-8")

            self.assertEqual(bundle.discover_benchmark_run_dirs(root, ()), [])

    def test_t6_performance_evidence_uses_repeat30_w2_dropcache_thesis_suite(self) -> None:
        rows = bundle.build_t6_rows(pathlib.Path("/missing-ke6"), pathlib.Path("/missing-fluctuation"))
        evidence_by_claim = {claim: evidence for claim, _, _, _, _, evidence in rows}

        self.assertIn("thesis_r30_w2_dropcache", evidence_by_claim["性能收益区间"])
        self.assertNotIn("thesis_r4", evidence_by_claim["性能收益区间"])

    def test_final_figure_filter_excludes_low_signal_or_rhetorical_figures(self) -> None:
        paths = [
            "figures/f1_system_architecture.svg",
            "figures/f2_write_confirmation_lifecycle.svg",
            "figures/f4_thesis_elapsed.svg",
            "figures/f4_api_k_vector.svg",
            "figures/f4_residual_breakdown.svg",
            "figures/f6_boundary_decoupling.svg",
            "figures/f2_write_path_sequence.svg",
            "figures/f3_recovery_flow.svg",
            "figures/f4_realworld_throughput.svg",
            "figures/f5_sync_frequency_throughput.svg",
            "figures/f6_research_problem_scope.svg",
            "figures/f8_stage_synchronous_timeline.svg",
            "figures/f9_minimal_contract_layers.svg",
            "figures/f10_state_transition.svg",
            "figures/f11_confirmation_boundary.svg",
            "figures/f12_module_observability_map.svg",
            "figures/f24_object_request_mix.svg",
            "figures/f4_rt_gate_closure.svg",
            "figures/f4_rt_wan_evict_decoupling.svg",
            "figures/x8_workingset_sync_heatmap.svg",
            "figures/f4_api_call_vector.svg",
            "figures/f4_api_k_ecdf.svg",
            "figures/f4_api_k_distribution_density.svg",
            "figures/x6_queue_depth_sync_wait_correlation.svg",
            "figures/x7_dirty_ratio_throughput_correlation.svg",
            "figures/f22_ablation_contribution.svg",
            "figures/f23_workingset_offset_heatmap.svg",
            "figures/w4_tachyon_matrix.svg",
            "figures/w4_backend_comparison_matrix.svg",
            "figures/w4_parameter_matrix.svg",
            "figures/x5_ke6_fault_heatmap.svg",
        ]

        filtered = bundle.filter_paper_figure_paths(paths)

        self.assertEqual(
            filtered,
            [
                "figures/f1_system_architecture.svg",
                "figures/f2_write_confirmation_lifecycle.svg",
                "figures/f4_thesis_elapsed.svg",
                "figures/f4_api_k_vector.svg",
                "figures/f4_residual_breakdown.svg",
                "figures/f6_boundary_decoupling.svg",
            ],
        )

    def test_final_figure_directory_is_main_slot_only(self) -> None:
        with tempfile.TemporaryDirectory(dir="/var/tmp") as tmp:
            root = pathlib.Path(tmp)
            figures_dir = root / "figures"
            figures_dir.mkdir()
            for relative_path in [
                *bundle.MAIN_PAPER_FIGURES,
                "figures/f4_rt_gate_closure.svg",
                "figures/f4_rt_wan_evict_decoupling.svg",
                "figures/x8_workingset_sync_heatmap.svg",
                "figures/f4_api_k_ecdf.svg",
            ]:
                path = root / relative_path
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("<svg/>\n", encoding="utf-8")

            bundle.remove_non_main_paper_figures(root)

            remaining = sorted(path.name for path in figures_dir.glob("*.svg"))

        self.assertEqual(
            remaining,
            sorted(pathlib.Path(relative_path).name for relative_path in bundle.MAIN_PAPER_FIGURES),
        )

    def test_final_figure_filter_accepts_generated_absolute_paths(self) -> None:
        with tempfile.TemporaryDirectory(dir="/var/tmp") as tmp:
            root = pathlib.Path(tmp)
            paths = []
            for relative_path in [
                "figures/f1_system_architecture.svg",
                "figures/f4_rt_gate_closure.svg",
                "figures/f6_boundary_decoupling.svg",
            ]:
                path = root / relative_path
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("<svg/>\n", encoding="utf-8")
                paths.append(str(path))

            filtered = bundle.filter_paper_figure_paths(paths, root)

        self.assertEqual(
            filtered,
            [
                "figures/f1_system_architecture.svg",
                "figures/f6_boundary_decoupling.svg",
            ],
        )

    def test_paper_figure_source_provenance_flags_unoptimized_benchmark_runs(self) -> None:
        with tempfile.TemporaryDirectory(dir="/var/tmp") as tmp:
            root = pathlib.Path(tmp)
            run_dir = root / "thesis"
            run_dir.mkdir()
            (run_dir / "env_summary.json").write_text(
                '{"bench_entry":"/repo/build/tests/thesis_io_workload","bench_build_type":""}\n',
                encoding="utf-8",
            )

            rows = bundle.paper_figure_source_provenance_rows(thesis_dir=run_dir)
            by_figure = {row[0]: row for row in rows}

        self.assertEqual(by_figure["figures/f4_thesis_elapsed.svg"][3], "")
        self.assertEqual(by_figure["figures/f4_thesis_elapsed.svg"][4], "unoptimized_or_unknown_build")
        self.assertEqual(by_figure["figures/f4_residual_breakdown.svg"][4], "unoptimized_or_unknown_build")

    def test_chapter5_residual_figure_uses_only_fresh_thesis_representatives(self) -> None:
        rows = [
            ("thesis:sequential", "tachyon", "10", "1", "1", "1", "1", "2", "3", "4", "1", "1", "1"),
            ("thesis:random64k", "tachyon", "10", "1", "1", "1", "1", "2", "3", "4", "1", "1", "1"),
            ("thesis:mixed", "tachyon", "10", "1", "1", "1", "1", "2", "3", "4", "1", "1", "1"),
            ("thesis:w3_cfitsio_trace", "tachyon", "10", "1", "1", "1", "1", "2", "3", "4", "1", "1", "1"),
            ("realworld:pipeline_transform", "tachyon", "10", "1", "1", "1", "1", "2", "3", "4", "1", "1", "1"),
            ("w4:create", "tachyon", "10", "1", "1", "1", "1", "2", "3", "4", "1", "1", "1"),
        ]

        rendered = bundle.svg_residual_breakdown_figure(rows)

        self.assertIn("顺序大文件", rendered)
        self.assertIn("随机 64KiB", rendered)
        self.assertIn("混合 I/O", rendered)
        self.assertIn("CFITSIO 轨迹重放", rendered)
        self.assertNotIn("图像转换流水线", rendered)
        self.assertNotIn("CFITSIO 创建", rendered)

    def test_formal_api_k_vector_rejects_unoptimized_build_type(self) -> None:
        with tempfile.TemporaryDirectory(dir="/var/tmp") as tmp:
            run_dir = pathlib.Path(tmp)
            (run_dir / "fit_summary.json").write_text(
                '{"schema_version":1,'
                '"run_id":"api-k-vector-debug",'
                '"iterations":10000,'
                '"build_type":"",'
                '"bytes_per_op":4096,'
                '"alignment_bytes":4096,'
                '"warmup_mode":"logical_4k",'
                '"collect_latency_samples":false,'
                '"backends":["native_posix","shm_only"],'
                '"cases":["write","read","lseek","lseek64","fstat","fstat64","fsync","fdatasync","open_only","open64_only","close_only","stat","access","unlink","unlinkat","remove","write_lseek_alternating"],'
                '"cpu_governors":{"governor_warning":""},'
                '"fits":{'
                '"native_posix":{"rank":16,"columns":16},'
                '"shm_only":{"rank":16,"columns":16}}}\n',
                encoding="utf-8",
            )
            rows = ["backend,api,k_us"]
            for backend in ("native_posix", "shm_only"):
                for api in bundle.API_K_VECTOR_APIS:
                    rows.append(f"{backend},{api},1.0")
            (run_dir / "k_vector.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")

            reason = bundle._formal_api_k_vector_reason(run_dir)

        self.assertEqual(reason, "build_type must be Release or RelWithDebInfo")

    def test_generate_f2_write_confirmation_lifecycle_merges_contract_sources(self) -> None:
        with tempfile.TemporaryDirectory(dir="/var/tmp") as tmp:
            root = pathlib.Path(tmp)

            produced = bundle.generate_f2_write_confirmation_lifecycle(root)
            rendered = (root / "figures/f2_write_confirmation_lifecycle.svg").read_text(encoding="utf-8")

        self.assertEqual([pathlib.Path(path).name for path in produced], ["f2_write_confirmation_lifecycle.svg"])
        self.assertIn("写入与确认生命周期", rendered)
        self.assertIn("前台接纳", rendered)
        self.assertIn("本地受管状态", rendered)
        self.assertIn("后台上传", rendered)
        self.assertIn("阶段同步或关闭", rendered)
        self.assertIn("确认边界推进", rendered)
        self.assertIn("最近确认版本", rendered)
        self.assertIn("故障恢复", rendered)
        for source_title in ("写路径时序图", "阶段同步型工作负载时间线图", "确认边界推进图", "恢复流程图", "最小语义契约层级图", "状态转移图"):
            self.assertNotIn(source_title, rendered)

    def test_write_figure_curation_decision_records_lifecycle_merge(self) -> None:
        with tempfile.TemporaryDirectory(dir="/var/tmp") as tmp:
            root = pathlib.Path(tmp)

            path = bundle.write_figure_curation_decision(root)
            with path.open(encoding="utf-8") as fp:
                rows = list(csv.DictReader(fp))

        self.assertEqual(path.name, "figure_curation_decision.csv")
        by_asset = {row["asset"]: row for row in rows}
        self.assertEqual(by_asset["figures/f2_write_confirmation_lifecycle.svg"]["decision"], "main")
        self.assertEqual(by_asset["figures/f2_write_path_sequence.svg"]["decision"], "absorbed_source")
        self.assertIn("Fig.2", by_asset["figures/f2_write_confirmation_lifecycle.svg"]["slot"])
        self.assertIn("fsync", by_asset["figures/f4_api_k_vector.svg"]["next_action"])
        self.assertEqual(by_asset["figures/f6_boundary_decoupling.svg"]["decision"], "main")
        self.assertEqual(by_asset["figures/x6_queue_depth_sync_wait_correlation.svg"]["decision"], "table_only")
        self.assertEqual(by_asset["figures/x7_dirty_ratio_throughput_correlation.svg"]["decision"], "table_only")
        pending_prefixes = ("Keep but", "Keep as", "Redraw", "Move to", "Appendix only", "Prefer", "Convert to")
        for row in rows:
            self.assertFalse(
                row["next_action"].startswith(pending_prefixes),
                f"{row['asset']} still records a pending action: {row['next_action']}",
            )

    def test_x8_heatmap_marks_effective_and_ineffective_regions(self) -> None:
        with tempfile.TemporaryDirectory(dir="/var/tmp") as tmp:
            root = pathlib.Path(tmp)
            summary_rows = [
                "status,working_set_mib,total_bytes,fsync_interval_ops,throughput_mib_per_s,sync_wait_seconds,avg_latency_us,p99_us,elapsed_seconds,run_dir,result_csv,aggregate_summary_json,decision_out,manifest_json"
            ]
            plan_rows = ["working_set_mib,fsync_interval_ops"]
            for ws in bundle.X8_EXPECTED_WORKING_SET_MIB:
                for fsync in bundle.X8_EXPECTED_FSYNC_INTERVAL_OPS:
                    throughput = 100.0 if fsync in (0, 32) else 2.0
                    sync_wait = 0.1 if fsync in (0, 32) else 20.0
                    summary_rows.append(
                        f"SUCCESS,{ws},{ws * 1048576},{fsync},{throughput},{sync_wait},10.0,20.0,1.0,,,,,"
                    )
                    plan_rows.append(f"{ws},{fsync}")
            (root / "sweep_summary.csv").write_text("\n".join(summary_rows) + "\n", encoding="utf-8")
            (root / "plan.csv").write_text("\n".join(plan_rows) + "\n", encoding="utf-8")
            (root / "decision.out").write_text("X8_JOINT_SWEEP_STATUS=SUCCESS\n", encoding="utf-8")
            (root / "sweep_summary.json").write_text(
                '{"status":"SUCCESS","point_count":16,"successful_point_count":16,'
                '"working_set_mib":[8,16,24,32],"fsync_interval_ops":[0,1,8,32]}\n',
                encoding="utf-8",
            )

            bundle.generate_x8_joint_sweep_heatmap(root / "bundle", root)
            rendered = (root / "bundle/figures/x8_workingset_sync_heatmap.svg").read_text(encoding="utf-8")

        self.assertIn("有效区", rendered)
        self.assertIn("失效区", rendered)
        self.assertIn("有效: 高吞吐且低同步等待", rendered)
        self.assertIn("失效: 低吞吐且高同步等待", rendered)

    def test_generate_boundary_decoupling_figure_combines_rt_and_x8_panels(self) -> None:
        decoupling_rows = [
            ("moderate", 3, 3, 28.0, 1.0, 300.0, 5.0, 3, 280.0, 4.0, 250.0),
            ("heavy", 3, 3, 27.0, 1.0, 310.0, 5.0, 3, 290.0, 4.0, 250.0),
        ]
        x8_rows = [
            {"working_set_mib": "8", "fsync_interval_ops": "0", "throughput_mib_per_s": "100", "sync_wait_seconds": "0.1"},
            {"working_set_mib": "8", "fsync_interval_ops": "1", "throughput_mib_per_s": "2", "sync_wait_seconds": "20"},
            {"working_set_mib": "16", "fsync_interval_ops": "0", "throughput_mib_per_s": "90", "sync_wait_seconds": "0.2"},
            {"working_set_mib": "16", "fsync_interval_ops": "1", "throughput_mib_per_s": "1", "sync_wait_seconds": "30"},
        ]

        rendered = bundle.svg_f6_boundary_decoupling_figure(decoupling_rows, x8_rows)

        self.assertIn("收益边界与解耦", rendered)
        self.assertIn("A. 远端上传与本地释放", rendered)
        self.assertIn("B. 工作集 × 同步频率边界", rendered)
        self.assertIn("有效区", rendered)
        self.assertIn("失效区", rendered)

    def test_generate_boundary_decoupling_figure_writes_combined_main_slot(self) -> None:
        with tempfile.TemporaryDirectory(dir="/var/tmp") as tmp:
            root = pathlib.Path(tmp)
            data_dir = root / "data"
            data_dir.mkdir()
            (data_dir / "F4_rt_wan_evict_decoupling.csv").write_text(
                "\n".join(
                    [
                        "rate_label,mu_evict_episode_count,mu_wan_sample_count,mu_wan_mean_mib_per_s,mu_wan_stddev_mib_per_s,mu_evict_mean_mib_per_s,mu_evict_stddev_mib_per_s,mu_evict_effective_sample_count,mu_evict_effective_mib_per_s,mu_evict_effective_stddev_mib_per_s,lambda_in_mean_mib_per_s",
                        "moderate,3,3,28.0,1.0,300.0,5.0,3,280.0,4.0,250.0",
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            (data_dir / "X8_workingset_sync_heatmap.csv").write_text(
                "\n".join(
                    [
                        "working_set_mib,fsync_interval_ops,throughput_mib_per_s,sync_wait_seconds",
                        "8,0,100,0.1",
                        "8,1,2,20",
                        "16,0,90,0.2",
                        "16,1,1,30",
                    ]
                )
                + "\n",
                encoding="utf-8",
            )

            produced = bundle.generate_f6_boundary_decoupling_figure(root)
            rendered = (root / "figures/f6_boundary_decoupling.svg").read_text(encoding="utf-8")

        self.assertEqual([pathlib.Path(path).name for path in produced], ["f6_boundary_decoupling.svg"])
        self.assertIn("收益边界与解耦", rendered)
        self.assertIn("有效区", rendered)
        self.assertIn("失效区", rendered)

    def test_postprocess_bundle_svgs_for_print_only_touches_requested_figures(self) -> None:
        with tempfile.TemporaryDirectory(dir="/var/tmp") as tmp:
            root = pathlib.Path(tmp)
            figures_dir = root / "figures"
            figures_dir.mkdir()
            figure_path = figures_dir / "example.svg"
            untouched_path = figures_dir / "archived.svg"
            figure_path.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="50">'
                '<text x="10" y="20" font-size="10">abc</text></svg>',
                encoding="utf-8",
            )
            figure_original = figure_path.read_text(encoding="utf-8")
            untouched_path.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="50">'
                '<text x="10" y="20" font-size="10">archived</text></svg>',
                encoding="utf-8",
            )
            untouched_original = untouched_path.read_text(encoding="utf-8")

            bundle.postprocess_bundle_svgs_for_print(root, ["figures/example.svg"])

            self.assertNotEqual(figure_path.read_text(encoding="utf-8"), figure_original)
            self.assertEqual(untouched_path.read_text(encoding="utf-8"), untouched_original)

    def test_generate_w4_parameter_matrix_returns_legacy_alias_for_postprocess(self) -> None:
        with tempfile.TemporaryDirectory(dir="/var/tmp") as tmp:
            root = pathlib.Path(tmp)
            data_dir = root / "data"
            data_dir.mkdir()
            (data_dir / "W4_parameter_matrix.csv").write_text(
                "\n".join(
                    [
                        "profile,workload,backend,case_label,image_bytes,block_bytes,header_update_interval_bytes,flush_interval_ops,update_bytes,update_count,status,failure_class,elapsed_seconds,throughput_mib_per_s,sync_wait_seconds,write_p95_us,write_p99_us,source_result_csv",
                        "default,create,native_posix,create | image=256MiB | block=64KiB | header=16MiB | flush=0 | update=4KiB x 1024,268435456,65536,16777216,0,4096,1024,ok,,1.0,256.0,0.0,1.0,2.0,results.csv",
                        "default,create,shm_only,create | image=256MiB | block=64KiB | header=16MiB | flush=0 | update=4KiB x 1024,268435456,65536,16777216,0,4096,1024,ok,,1.1,230.0,0.0,1.0,2.0,results.csv",
                        "default,create,tachyon,create | image=256MiB | block=64KiB | header=16MiB | flush=0 | update=4KiB x 1024,268435456,65536,16777216,0,4096,1024,ok,,1.2,210.0,0.0,1.0,2.0,results.csv",
                    ]
                )
                + "\n",
                encoding="utf-8",
            )

            produced = [pathlib.Path(path).name for path in bundle.generate_w4_parameter_matrix_figures(root)]

            self.assertIn("w4_backend_comparison_matrix.svg", produced)
            self.assertIn("w4_parameter_matrix.svg", produced)

    def test_backend_fluctuation_sample_rows_compute_dirty_ratio_from_file_dirty_pages(self) -> None:
        with tempfile.TemporaryDirectory(dir="/var/tmp") as tmp:
            root = pathlib.Path(tmp)
            run_dir = root / "bf0/thesis_run"
            run_dir.mkdir(parents=True)
            (root / "sweep_summary.csv").write_text(
                "\n".join(
                    [
                        "label,delay_ms,jitter_ms,throughput_mib_per_s,elapsed_seconds,avg_latency_us,p95_us,p99_us,sync_wait_seconds,suite_status,failed_cases,run_dir,result_csv,aggregate_summary_json,decision_out,manifest_json,runner_stdout,runner_stderr",
                        f"bf0,0,0,184.5,5.5,0,0,0,2.3,SUCCESS,0,{run_dir},{run_dir / 'results.csv'},,,,,",
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            (root / "decision.out").write_text("F5_BACKEND_FLUCTUATION_STATUS=SUCCESS\n", encoding="utf-8")
            (root / "manifest.json").write_text("{}\n", encoding="utf-8")
            (run_dir / "results.csv").write_text(
                "\n".join(
                    [
                        "backend,sample_kind,status,sample_index,sample_sequence,temperature_label,mpu_queue_depth_peak,mpu_queue_depth_sum,mpu_queue_depth_samples,barrier_seconds,throughput_mib_per_s,file_dirty_pages,pool_total_pages",
                        "tachyon,measured,ok,1,1,cold,7,21,3,2.3,184.5,15,255",
                    ]
                )
                + "\n",
                encoding="utf-8",
            )

            rows = bundle.collect_f5_backend_fluctuation_sample_rows(root)

            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["dirty_pages"], 15.0)
            self.assertAlmostEqual(rows[0]["dirty_ratio"], 15.0 / 255.0)
            self.assertEqual(rows[0]["point_label"], "0ms #1")

    def test_backend_fluctuation_point_label_uses_delay_jitter_and_sample(self) -> None:
        self.assertEqual(bundle.format_backend_fluctuation_point_label(40, 15, 3), "40ms±15ms #3")
        self.assertEqual(bundle.format_backend_fluctuation_point_label(5, 1, 2), "5ms±1ms #2")
        self.assertEqual(bundle.format_backend_fluctuation_point_label(0, 0, 1), "0ms #1")

    def test_backend_fluctuation_aggregate_points_label_groups_not_each_sample(self) -> None:
        rows = [
            {"delay_ms": 40.0, "jitter_ms": 15.0, "dirty_ratio": 0.30, "throughput_mib_per_s": 100.0},
            {"delay_ms": 40.0, "jitter_ms": 15.0, "dirty_ratio": 0.50, "throughput_mib_per_s": 120.0},
            {"delay_ms": 5.0, "jitter_ms": 1.0, "dirty_ratio": 0.10, "throughput_mib_per_s": 180.0},
        ]

        points = bundle.aggregate_backend_fluctuation_sample_points(
            rows,
            x_key="dirty_ratio",
            y_key="throughput_mib_per_s",
        )

        self.assertEqual(len(points), 2)
        self.assertEqual(points[0]["point_label"], "5ms±1ms")
        self.assertEqual(points[1]["point_label"], "40ms±15ms")
        self.assertAlmostEqual(points[1]["dirty_ratio"], 0.40)
        self.assertAlmostEqual(points[1]["throughput_mib_per_s"], 110.0)
        self.assertNotIn("#", points[1]["point_label"])

    def test_backend_fluctuation_figures_remove_stale_x7_when_dirty_ratio_missing(self) -> None:
        with tempfile.TemporaryDirectory(dir="/var/tmp") as tmp:
            root = pathlib.Path(tmp)
            fluctuation_dir = root / "fluctuation"
            run_dir = fluctuation_dir / "bf0/thesis_run"
            run_dir.mkdir(parents=True)
            (fluctuation_dir / "sweep_summary.csv").write_text(
                "\n".join(
                    [
                        "label,delay_ms,jitter_ms,throughput_mib_per_s,elapsed_seconds,avg_latency_us,p95_us,p99_us,sync_wait_seconds,suite_status,failed_cases,run_dir,result_csv,aggregate_summary_json,decision_out,manifest_json,runner_stdout,runner_stderr",
                        f"bf0,0,0,184.5,5.5,0,0,0,2.3,SUCCESS,0,{run_dir},{run_dir / 'results.csv'},,,,,",
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            (fluctuation_dir / "decision.out").write_text("F5_BACKEND_FLUCTUATION_STATUS=SUCCESS\n", encoding="utf-8")
            (fluctuation_dir / "manifest.json").write_text("{}\n", encoding="utf-8")
            (run_dir / "results.csv").write_text(
                "\n".join(
                    [
                        "backend,sample_kind,status,sample_index,sample_sequence,temperature_label,mpu_queue_depth_peak,mpu_queue_depth_sum,mpu_queue_depth_samples,barrier_seconds,throughput_mib_per_s,pool_total_pages",
                        "tachyon,measured,ok,1,1,cold,7,21,3,2.3,184.5,255",
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            output_dir = root / "bundle"
            stale_svg = output_dir / "figures/x7_dirty_ratio_throughput_correlation.svg"
            stale_svg.parent.mkdir(parents=True)
            stale_svg.write_text("<svg>stale</svg>\n", encoding="utf-8")

            bundle.generate_f5_backend_fluctuation_figures(output_dir, fluctuation_dir)

            self.assertFalse(stale_svg.exists())

    def test_readme_describes_curated_paper_figures_not_full_legacy_number_range(self) -> None:
        with tempfile.TemporaryDirectory(dir="/var/tmp") as tmp:
            root = pathlib.Path(tmp)

            bundle.build_readme(
                root,
                [
                    "figures/f1_system_architecture.svg",
                    "figures/f4_rt_gate_closure.svg",
                    "figures/x8_workingset_sync_heatmap.svg",
                ],
                {"completed": True, "workloads": ["thesis:w3_cfitsio_trace", "realworld:pipeline_transform"]},
                None,
            )
            readme = (root / "README.md").read_text(encoding="utf-8")

        self.assertIn("论文主图候选", readme)
        self.assertIn("CFITSIO 轨迹重放", readme)
        self.assertIn("图像转换流水线", readme)
        self.assertIn("只保留论文正文 Figure Slots 的 6 张 SVG", readme)
        self.assertIn("附录、面板源和低信息图只保留数据表与索引", readme)
        self.assertIn("figures/f1_system_architecture.svg", readme)
        self.assertNotIn("figures/f4_rt_gate_closure.svg", readme)
        self.assertNotIn("figures/x8_workingset_sync_heatmap.svg", readme)
        self.assertNotIn("F6-F26", readme)
        self.assertNotIn("X8 仍未纳入主包", readme)
        self.assertNotIn("thesis:", readme)
        self.assertNotIn("realworld:", readme)
        self.assertNotIn("当前已经覆盖补图清单中的全部图项", readme)
        self.assertNotIn("Shim wait", readme)
        self.assertNotIn("WAN/proxy", readme)
        self.assertNotIn("mu_evict", readme)

    def test_generate_f4_rt_closure_figures_writes_prediction_and_decoupling_artifacts(self) -> None:
        with tempfile.TemporaryDirectory(dir="/var/tmp") as tmp:
            root = pathlib.Path(tmp)
            run_dir = root / "runs/rt-closure-10x"
            run_dir.mkdir(parents=True)
            (run_dir / "rt_closure_run_level_statistics.csv").write_text(
                "\n".join(
                    [
                        "sample_id,episode_count,residual_mean_ms,residual_stddev_ms,wait_mean_ms,predicted_gate_mean_ms",
                        "s01,2,0.600,0.100,101.0,100.4",
                        "s02,2,0.700,0.120,102.0,101.3",
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            (run_dir / "rt_closure_episode_residuals.csv").write_text(
                "\n".join(
                    [
                        "rate_label,rate_limit_mib_per_s,sample_id,episode_index,episode_id,source,wait_duration_ns,gate_episode_duration_ns,predicted_gate_duration_ns,residual_ns,residual_ms,wait_duration_ms,predicted_gate_duration_ms,evicted_pages_during_gate_episode,used_pages_enter_throttled,used_pages_notify_open,page_size_bytes,mu_evict_observed_mib_per_s,lambda_in_mib_per_s,high_pages,low_pages",
                        "control_above_lambda,300,s01,1,1,adaptive_uploaded_clean,101000000,100400000,100400000,600000,0.600,101.000,100.400,12,53,41,4194304,1000000.0,250.0,53,44",
                        "control_above_lambda,300,s02,1,1,adaptive_uploaded_clean,102000000,101300000,101300000,700000,0.700,102.000,101.300,12,53,41,4194304,473.8,250.0,53,44",
                        "heavy,120,s01,1,1,adaptive_uploaded_clean,151000000,150400000,150400000,600000,0.600,151.000,150.400,12,53,41,4194304,319.1,250.0,53,44",
                        "heavy,120,s02,1,1,adaptive_uploaded_clean,152000000,151300000,151300000,700000,0.700,152.000,151.300,12,53,41,4194304,317.2,250.0,53,44",
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            for sample in ("s01", "s02"):
                sample_dir = root / f"runs/rt-closure-10x-{sample}"
                sample_dir.mkdir()
                (sample_dir / "results.csv").write_text(
                    "\n".join(
                        [
                            "timestamp_utc,rate_label,rate_limit_mib_per_s,status,mu_wan_observed_mib_per_s,lambda_in_mib_per_s",
                            "2026-04-27T00:00:00Z,control_above_lambda,300,ok,28.5,250.0",
                            "2026-04-27T00:00:00Z,heavy,120,ok,27.9,250.0",
                        ]
                    )
                    + "\n",
                    encoding="utf-8",
                )

            output_dir = root / "bundle"
            produced = bundle.generate_f4_rt_closure_figures(output_dir, run_dir)

            self.assertEqual(
                produced,
                [
                    str(output_dir / "figures/f4_rt_gate_closure.svg"),
                    str(output_dir / "figures/f4_rt_wan_evict_decoupling.svg"),
                ],
            )
            closure_csv = output_dir / "data/F4_rt_gate_closure.csv"
            decoupling_csv = output_dir / "data/F4_rt_wan_evict_decoupling.csv"
            self.assertTrue(closure_csv.is_file())
            self.assertTrue(decoupling_csv.is_file())

            with closure_csv.open(encoding="utf-8") as fp:
                closure_rows = list(csv.DictReader(fp))
            self.assertEqual([row["rate_label"] for row in closure_rows], ["control_above_lambda", "heavy"])
            self.assertAlmostEqual(float(closure_rows[0]["wait_mean_ms"]), 101.5)
            self.assertAlmostEqual(float(closure_rows[0]["predicted_gate_mean_ms"]), 100.85)
            self.assertAlmostEqual(float(closure_rows[0]["residual_mean_ms"]), 0.65)

            with decoupling_csv.open(encoding="utf-8") as fp:
                decoupling_rows = list(csv.DictReader(fp))
            self.assertEqual([row["rate_label"] for row in decoupling_rows], ["control_above_lambda", "heavy"])
            self.assertAlmostEqual(float(decoupling_rows[0]["mu_wan_mean_mib_per_s"]), 28.5)
            self.assertAlmostEqual(float(decoupling_rows[0]["mu_evict_effective_mib_per_s"]), 475.964, places=3)
            self.assertNotIn("calibration_unshaped", [row["rate_label"] for row in decoupling_rows])

            closure_svg = (output_dir / "figures/f4_rt_gate_closure.svg").read_text(encoding="utf-8")
            decoupling_svg = (output_dir / "figures/f4_rt_wan_evict_decoupling.svg").read_text(encoding="utf-8")
            self.assertIn("实测等待", closure_svg)
            self.assertIn("理论预测", closure_svg)
            self.assertIn("差值=0.650 ms", closure_svg)
            self.assertIn("远端上传速率", decoupling_svg)
            self.assertIn("本地释放速率", decoupling_svg)
            self.assertIsNone(re.search(r">[1-9][0-9]{4,}<", decoupling_svg))


if __name__ == "__main__":
    unittest.main()
