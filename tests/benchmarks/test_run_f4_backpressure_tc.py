#!/usr/bin/env python3
from __future__ import annotations

import pathlib
import tempfile
import sys
import unittest


SCRIPT_DIR = pathlib.Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import run_f4_backpressure_tc as f4tc


class F4BackpressureTcRunnerTest(unittest.TestCase):
    def test_build_rate_plan_scales_from_lambda(self) -> None:
        plan = f4tc.build_rate_plan(100.0)

        self.assertEqual([row["rate_label"] for row in plan], [
            "control_above_lambda",
            "near_threshold",
            "moderate",
            "heavy",
        ])
        self.assertEqual([row["rate_limit_mib_per_s"] for row in plan], [120.0, 90.0, 70.0, 50.0])

    def test_predict_backpressure_contract(self) -> None:
        prediction = f4tc.predict_backpressure(
            lambda_in_mib_per_s=100.0,
            mu_out_configured_mib_per_s=50.0,
            mu_out_observed_mib_per_s=40.0,
            high_pages=90,
            low_pages=70,
            page_size_bytes=4 * 1024 * 1024,
        )

        self.assertEqual(prediction["delta_watermark_bytes"], 20 * 4 * 1024 * 1024)
        self.assertAlmostEqual(prediction["t_block_pred_configured"], 1.6)
        self.assertAlmostEqual(prediction["t_block_pred_observed"], 2.0)
        self.assertAlmostEqual(prediction["p_block_pred"], 0.5)
        self.assertEqual(prediction["delta_watermark_gate_bytes"], 21 * 4 * 1024 * 1024)
        self.assertAlmostEqual(prediction["t_block_fluid_pred_configured"], 1.6)
        self.assertAlmostEqual(prediction["t_block_gate_pred_configured"], 1.68)
        self.assertAlmostEqual(prediction["t_block_fluid_pred_observed"], 2.0)
        self.assertAlmostEqual(prediction["t_block_gate_pred_observed"], 2.1)
        self.assertAlmostEqual(prediction["p_block_pred_configured"], 0.5)
        self.assertAlmostEqual(prediction["p_block_pred_observed"], 0.6)

    def test_parse_docker_proxy_targets_discovers_container_hop(self) -> None:
        ps_text = "\n".join(
            [
                "root 265920 1750 0 08:16 ? 00:00:03 "
                "/usr/bin/docker-proxy -proto tcp -host-ip 0.0.0.0 "
                "-host-port 4566 -container-ip 172.17.0.2 -container-port 4566 -use-listen-fd",
                "root 265927 1750 0 08:16 ? 00:00:00 "
                "/usr/bin/docker-proxy -proto tcp -host-ip :: "
                "-host-port 4566 -container-ip 172.17.0.2 -container-port 4566 -use-listen-fd",
            ]
        )

        targets = f4tc.parse_docker_proxy_targets(ps_text)

        self.assertEqual(
            targets,
            [f4tc.TcTarget(dev="docker0", dst_ip="172.17.0.2", dst_port=4566)],
        )

    def test_build_tc_commands_cover_loopback_and_docker_proxy_hop(self) -> None:
        commands = f4tc.build_tc_apply_commands(
            70.0,
            [
                f4tc.TcTarget(dev="lo", dst_ip="127.0.0.1", dst_port=4566),
                f4tc.TcTarget(dev="docker0", dst_ip="172.17.0.2", dst_port=4566),
            ],
        )

        rendered = "\n".join(" ".join(command) for command in commands)
        self.assertIn(" dev lo ", f" {rendered} ")
        self.assertIn(" dev docker0 ", f" {rendered} ")
        self.assertIn(" 127.0.0.1/32 ", f" {rendered} ")
        self.assertIn(" 172.17.0.2/32 ", f" {rendered} ")
        self.assertIn(" 4566 ", f" {rendered} ")
        self.assertNotIn("eth0", rendered)

    def test_build_run_paths_covers_required_artifacts(self) -> None:
        paths = f4tc.build_run_paths(
            repo_root=pathlib.Path("/repo"),
            output_root=pathlib.Path("tests/benchmarks/runs"),
            run_id="f4-tc-test",
        )

        self.assertEqual(paths.output_dir, pathlib.Path("/repo/tests/benchmarks/runs/f4-tc-test"))
        self.assertEqual(paths.results_csv, paths.output_dir / "results.csv")
        self.assertEqual(paths.aggregate_summary_json, paths.output_dir / "aggregate_summary.json")
        self.assertEqual(paths.prediction_vs_observation_json, paths.output_dir / "prediction_vs_observation.json")
        self.assertEqual(paths.rate_plan_json, paths.output_dir / "rate_plan.json")
        self.assertEqual(paths.tc_state_before_txt, paths.output_dir / "tc_state_before.txt")
        self.assertEqual(paths.tc_state_after_txt, paths.output_dir / "tc_state_after.txt")
        self.assertEqual(paths.manifest_json, paths.output_dir / "manifest.json")
        self.assertEqual(paths.rt_closure_episode_residuals_csv, paths.output_dir / "rt_closure_episode_residuals.csv")
        self.assertEqual(paths.rt_closure_statistics_json, paths.output_dir / "rt_closure_statistics.json")
        self.assertEqual(paths.rt_closure_statistics_md, paths.output_dir / "rt_closure_statistics.md")

    def test_parse_backpressure_wait_metrics_summarizes_shim_wait_logs(self) -> None:
        stderr_text = "\n".join(
            [
                "[Shim][Backpressure] event=wait_complete outcome=open duration_ns=1000 wakeups=2 timeouts=0",
                "[Shim][Backpressure] event=wait_complete outcome=open duration_ns=2500 wakeups=1 timeouts=1",
            ]
        )

        metrics = f4tc.parse_backpressure_wait_metrics(stderr_text)

        self.assertEqual(metrics["backpressure_wait_episode_count"], 2)
        self.assertEqual(metrics["backpressure_wait_ns_total"], 3500)
        self.assertEqual(metrics["backpressure_wait_ns_max"], 2500)
        self.assertEqual(metrics["backpressure_wait_ns_mean"], 1750)

    def test_parse_evict_metrics_summarizes_worker_notify_open_logs(self) -> None:
        worker_text = "\n".join(
            [
                "[Worker][Backpressure] event=notify_open source=adaptive_uploaded_clean "
                "episode_id=7 used_pages_enter_throttled=90 used_pages_notify_open=69 "
                "evicted_pages_during_gate_episode=21 gate_episode_duration_ns=84000000 "
                "mu_evict_observed_mib_per_s=1000.0",
                "[Worker][Backpressure] event=notify_open source=adaptive_clean "
                "episode_id=8 used_pages_enter_throttled=91 used_pages_notify_open=70 "
                "evicted_pages_during_gate_episode=21 gate_episode_duration_ns=168000000 "
                "mu_evict_observed_mib_per_s=500.0",
            ]
        )

        metrics = f4tc.parse_evict_metrics(worker_text)

        self.assertEqual(metrics["gate_episode_count"], 2)
        self.assertEqual(metrics["gate_episode_duration_ns_total"], 252000000)
        self.assertEqual(metrics["gate_episode_duration_ns_mean"], 126000000.0)
        self.assertEqual(metrics["evicted_pages_during_gate_episode_total"], 42)
        self.assertEqual(metrics["evicted_pages_during_gate_episode_mean"], 21.0)
        self.assertEqual(metrics["notify_open_source"], "adaptive_uploaded_clean,adaptive_clean")
        self.assertAlmostEqual(metrics["mu_evict_observed_mib_per_s"], 666.6666666666666)

    def test_read_stderr_log_text_concatenates_repeat_logs(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = pathlib.Path(tmpdir)
            logs_dir = root / "logs"
            logs_dir.mkdir()
            (logs_dir / "tachyon_pipeline_transform__measured01_cold.stderr.log").write_text(
                "[Shim][Backpressure] event=wait_complete outcome=open duration_ns=1000 wakeups=1 timeouts=0\n",
                encoding="utf-8",
            )
            (logs_dir / "tachyon_pipeline_transform__measured02_cold.stderr.log").write_text(
                "[Shim][Backpressure] event=wait_complete outcome=open duration_ns=2500 wakeups=1 timeouts=0\n",
                encoding="utf-8",
            )

            text = f4tc.read_stderr_log_text(root)
            metrics = f4tc.parse_backpressure_wait_metrics(text)

        self.assertIn("duration_ns=1000", text)
        self.assertIn("duration_ns=2500", text)
        self.assertEqual(metrics["backpressure_wait_episode_count"], 2)
        self.assertEqual(metrics["backpressure_wait_ns_total"], 3500)

    def test_build_rt_closure_episode_rows_pairs_repeats_by_sample_log(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = pathlib.Path(tmpdir)
            logs_dir = root / "logs"
            logs_dir.mkdir()
            (logs_dir / "tachyon_pipeline_transform__measured01_cold.stderr.log").write_text(
                "[Shim][Backpressure] event=wait_complete outcome=open duration_ns=105000000 wakeups=1 timeouts=0\n",
                encoding="utf-8",
            )
            (logs_dir / "tachyon_pipeline_transform__measured01_cold.worker.log").write_text(
                "[Worker][Backpressure] event=notify_open source=adaptive_uploaded_clean "
                "episode_id=7 used_pages_enter_throttled=53 used_pages_notify_open=41 "
                "evicted_pages_during_gate_episode=12 gate_episode_duration_ns=104400000 "
                "mu_evict_observed_mib_per_s=459.77\n",
                encoding="utf-8",
            )
            (logs_dir / "tachyon_pipeline_transform__measured02_cold.stderr.log").write_text(
                "[Shim][Backpressure] event=wait_complete outcome=open duration_ns=99500000 wakeups=1 timeouts=0\n",
                encoding="utf-8",
            )
            (logs_dir / "tachyon_pipeline_transform__measured02_cold.worker.log").write_text(
                "[Worker][Backpressure] event=notify_open source=adaptive_uploaded_clean "
                "episode_id=8 used_pages_enter_throttled=53 used_pages_notify_open=41 "
                "evicted_pages_during_gate_episode=12 gate_episode_duration_ns=98800000 "
                "mu_evict_observed_mib_per_s=485.83\n",
                encoding="utf-8",
            )

            rows = f4tc.build_rt_closure_episode_rows(
                subrun_dir=root,
                rate_label="heavy",
                rate_limit_mib_per_s=50.0,
                lambda_in_mib_per_s=100.0,
                high_pages=53,
                low_pages=44,
                page_size_bytes=4 * 1024 * 1024,
            )
            summary = f4tc.build_rt_closure_statistics(rows)

        self.assertEqual([row["sample_id"] for row in rows], ["measured01_cold", "measured02_cold"])
        self.assertEqual([row["episode_index"] for row in rows], [1, 1])
        self.assertEqual([row["wait_duration_ns"] for row in rows], [105000000, 99500000])
        self.assertEqual([row["predicted_gate_duration_ns"] for row in rows], [104400000, 98800000])
        self.assertEqual([row["residual_ns"] for row in rows], [600000, 700000])
        self.assertAlmostEqual(summary["overall"]["residual_ms"]["mean"], 0.65)
        self.assertAlmostEqual(summary["overall"]["residual_ms"]["stddev"], 0.07071067811865475)
        self.assertAlmostEqual(summary["by_rate_label"]["heavy"]["residual_ms"]["mean"], 0.65)

    def test_build_proxy_env_redirects_s3_endpoint_to_local_proxy(self) -> None:
        env = f4tc.build_proxy_env(
            {"S3_ENDPOINT": "http://127.0.0.1:4566", "PATH": "/bin"},
            listen_host="127.0.0.1",
            listen_port=9001,
        )

        self.assertEqual(env["PATH"], "/bin")
        self.assertEqual(env["S3_ENDPOINT"], "http://127.0.0.1:9001")

    def test_apply_env_overrides_merges_proxy_and_tachyon_knobs(self) -> None:
        env = f4tc.apply_env_overrides(
            {"PATH": "/bin", "S3_ENDPOINT": "http://127.0.0.1:4566"},
            listen_host="127.0.0.1",
            listen_port=9001,
            raw_overrides=["TACHYON_POOL_SIZE=268435456", "TACHYON_BP_HIGH_PAGES=53"],
        )

        self.assertEqual(env["PATH"], "/bin")
        self.assertEqual(env["S3_ENDPOINT"], "http://127.0.0.1:9001")
        self.assertEqual(env["TACHYON_POOL_SIZE"], "268435456")
        self.assertEqual(env["TACHYON_BP_HIGH_PAGES"], "53")

    def test_baseline_env_can_override_full_run_pool_size(self) -> None:
        env = f4tc.build_baseline_env(
            {"PATH": "/bin", "TACHYON_POOL_SIZE": "1073741824"},
            full_overrides=["TACHYON_POOL_SIZE=268435456", "TACHYON_PAGE_SIZE=4194304"],
            baseline_overrides=["TACHYON_POOL_SIZE=1610612736"],
        )

        self.assertEqual(env["PATH"], "/bin")
        self.assertEqual(env["TACHYON_PAGE_SIZE"], "4194304")
        self.assertEqual(env["TACHYON_POOL_SIZE"], "1610612736")

    def test_build_proxy_command_points_to_localstack_upstream(self) -> None:
        command = f4tc.build_proxy_command(
            repo_root=pathlib.Path("/repo"),
            listen_host="127.0.0.1",
            listen_port=9001,
            upstream_host="127.0.0.1",
            upstream_port=4566,
            rate_limit_mib_per_s=120.0,
            ready_json=pathlib.Path("/repo/out/proxy.ready.json"),
            metrics_json=pathlib.Path("/repo/out/proxy.metrics.json"),
        )

        rendered = " ".join(command)
        self.assertEqual(command[0], sys.executable)
        self.assertIn("/repo/tests/benchmarks/s3_throttle_proxy.py", rendered)
        self.assertIn("--listen-port 9001", rendered)
        self.assertIn("--upstream-port 4566", rendered)
        self.assertIn("--rate-mib-per-s 120.0", rendered)

    def test_build_f4_suite_command_forwards_fits_dimensions(self) -> None:
        command = f4tc.build_f4_suite_command(
            repo_root=pathlib.Path("/repo"),
            output_dir=pathlib.Path("/repo/out/f4"),
            backend="shm_only",
            width=16384,
            height=16384,
        )

        rendered = " ".join(command)
        self.assertIn("/repo/tests/benchmarks/run_fits_real_world_suite.py", rendered)
        self.assertIn("--backends shm_only", rendered)
        self.assertIn("--width 16384", rendered)
        self.assertIn("--height 16384", rendered)
        self.assertIn("--output-dir /repo/out/f4", rendered)

    def test_load_first_measured_row_selects_requested_backend(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            results = pathlib.Path(tmpdir) / "results.csv"
            results.write_text(
                "backend,workload,sample_kind,write_p95_latency_us\n"
                "tachyon,pipeline_transform,measured,200\n"
                "shm_only,pipeline_transform,measured,150\n",
                encoding="utf-8",
            )

            row = f4tc.load_first_measured_row(results, backend="shm_only")

        self.assertEqual(row["backend"], "shm_only")
        self.assertEqual(row["write_p95_latency_us"], "150")

    def test_load_suite_summary_row_prefers_aggregate_ok_mean_and_marks_failed_subrun(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = pathlib.Path(tmpdir)
            (root / "aggregate_summary.json").write_text(
                """
                {
                  "groups": [
                    {
                      "backend": "tachyon",
                      "workload": "pipeline_transform",
                      "measured_rows": 3,
                      "measured_ok_rows": 2,
                      "measured_failed_rows": 1,
                      "metrics": {
                        "write_p95_latency_us": {"mean": 31.0, "median": 30.5},
                        "write_p99_latency_us": {"mean": 301.0},
                        "elapsed_seconds": {"mean": 4.0},
                        "foreground_completion_seconds": {"mean": 5.0},
                        "background_object_store_completion_seconds": {"mean": 12.0},
                        "backend_drain_after_foreground_seconds": {"mean": 7.0},
                        "sync_wait_seconds": {"mean": 0.6},
                        "logical_write_bytes": {"mean": 1073741824},
                        "worker_network_upload_bytes": {"mean": 536870912},
                        "backpressure_high_pages": {"mean": 53},
                        "backpressure_low_pages": {"mean": 44}
                      }
                    }
                  ]
                }
                """,
                encoding="utf-8",
            )

            row = f4tc.load_suite_summary_row(root, backend="tachyon")

        self.assertEqual(row["status"], "partial_failed")
        self.assertEqual(row["measured_rows"], "3")
        self.assertEqual(row["measured_ok_rows"], "2")
        self.assertEqual(row["measured_failed_rows"], "1")
        self.assertEqual(row["write_p95_latency_us"], "31.0")
        self.assertEqual(row["write_p99_latency_us"], "301.0")
        self.assertEqual(row["elapsed_seconds"], "4.0")
        self.assertEqual(row["foreground_completion_seconds"], "5.0")
        self.assertEqual(row["backpressure_high_pages"], "53")

    def test_load_suite_summary_row_falls_back_to_results_for_missing_watermarks(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = pathlib.Path(tmpdir)
            (root / "aggregate_summary.json").write_text(
                """
                {
                  "groups": [
                    {
                      "backend": "tachyon",
                      "workload": "pipeline_transform",
                      "measured_rows": 1,
                      "measured_ok_rows": 1,
                      "measured_failed_rows": 0,
                      "metrics": {
                        "write_p95_latency_us": {"mean": 31.0},
                        "logical_write_bytes": {"mean": 536870912}
                      }
                    }
                  ]
                }
                """,
                encoding="utf-8",
            )
            (root / "results.csv").write_text(
                "backend,workload,sample_kind,write_p95_latency_us,logical_write_bytes,"
                "backpressure_high_pages,backpressure_low_pages,status,error\n"
                "tachyon,pipeline_transform,measured,30.0,536870912,53,44,ok,\n",
                encoding="utf-8",
            )

            row = f4tc.load_suite_summary_row(root, backend="tachyon")

        self.assertEqual(row["write_p95_latency_us"], "31.0")
        self.assertEqual(row["logical_write_bytes"], "536870912")
        self.assertEqual(row["backpressure_high_pages"], "53")
        self.assertEqual(row["backpressure_low_pages"], "44")

    def test_lambda_in_prefers_foreground_and_falls_back_to_elapsed(self) -> None:
        logical_bytes = str(1024 * 1024 * 1024)

        self.assertAlmostEqual(
            f4tc.derive_lambda_in_mib_per_s(
                {"logical_write_bytes": logical_bytes, "foreground_completion_seconds": "4.0", "elapsed_seconds": "8.0"}
            ),
            256.0,
        )
        self.assertAlmostEqual(
            f4tc.derive_lambda_in_mib_per_s(
                {"logical_write_bytes": logical_bytes, "foreground_completion_seconds": "", "elapsed_seconds": "8.0"}
            ),
            128.0,
        )

    def test_build_result_row_prefers_proxy_metrics_for_observed_mu_wan(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            metrics_path = pathlib.Path(tmpdir) / "heavy.proxy.metrics.json"
            metrics_path.write_text(
                '{"client_to_upstream_bytes": 1200000571,'
                '"client_to_upstream_mib_per_s": 44.36106945973445,'
                '"elapsed_seconds": 25.797613496994018,'
                '"throttle_sleep_seconds": 4.047085344893569}\n',
                encoding="utf-8",
            )

            row = f4tc.build_result_row(
                rate_label="heavy",
                rate_limit_mib_per_s=132.266726,
                suite_row={
                    "logical_write_bytes": "1073741824",
                    "upload_bytes": "1199681728",
                    "background_object_store_completion_seconds": "1.796771",
                    "foreground_completion_seconds": "3.995986",
                    "status": "ok",
                    "error": "",
                },
                stderr_text="",
                page_size_bytes=4 * 1024 * 1024,
                high_pages=216,
                low_pages=178,
                lambda_in_mib_per_s=264.53345237338687,
                proxy_metrics_path=metrics_path,
            )

        self.assertAlmostEqual(row["mu_wan_observed_mib_per_s"], 44.36106945973445)
        self.assertAlmostEqual(row["mu_out_observed_mib_per_s"], 44.36106945973445)
        self.assertEqual(row["proxy_upload_bytes"], 1200000571)
        self.assertAlmostEqual(row["proxy_elapsed_seconds"], 25.797613496994018)
        self.assertAlmostEqual(row["proxy_throttle_sleep_seconds"], 4.047085344893569)

    def test_build_result_row_uses_mu_evict_for_gate_prediction_when_available(self) -> None:
        row = f4tc.build_result_row(
            rate_label="heavy",
            rate_limit_mib_per_s=50.0,
            suite_row={
                "logical_write_bytes": str(1024 * 1024 * 1024),
                "upload_bytes": str(1024 * 1024 * 1024),
                "write_p95_latency_us": "220.0",
                "write_p99_latency_us": "310.0",
                "foreground_completion_seconds": "4.0",
                "background_object_store_completion_seconds": "20.48",
                "backend_drain_after_foreground_seconds": "16.48",
                "sync_wait_seconds": "0.25",
                "status": "ok",
                "error": "",
            },
            baseline_row={
                "write_p95_latency_us": "170.0",
                "write_p99_latency_us": "260.0",
                "foreground_completion_seconds": "2.0",
                "logical_write_bytes": str(1024 * 1024 * 1024),
            },
            stderr_text=(
                "[Shim][Backpressure] event=wait_complete outcome=open "
                "duration_ns=84000000 wakeups=1 timeouts=0\n"
                "[Worker][Backpressure] event=notify_open source=adaptive_uploaded_clean "
                "episode_id=7 used_pages_enter_throttled=90 used_pages_notify_open=69 "
                "evicted_pages_during_gate_episode=21 gate_episode_duration_ns=84000000 "
                "mu_evict_observed_mib_per_s=1000.0\n"
            ),
            page_size_bytes=4 * 1024 * 1024,
            high_pages=90,
            low_pages=70,
            lambda_in_mib_per_s=1100.0,
            proxy_metrics_path=None,
        )

        self.assertEqual(row["gate_episode_count"], 1)
        self.assertEqual(row["gate_episode_duration_ns_mean"], 84000000.0)
        self.assertEqual(row["evicted_pages_during_gate_episode_mean"], 21.0)
        self.assertEqual(row["notify_open_source"], "adaptive_uploaded_clean")
        self.assertAlmostEqual(row["mu_evict_observed_mib_per_s"], 1000.0)
        self.assertEqual(row["predicted_rt_p95_source"], "evict_observed")
        self.assertAlmostEqual(row["t_block_gate_pred_evict_observed"], 0.084)
        self.assertAlmostEqual(row["predicted_rt_p95_gate_us"], 84000.0)
        self.assertAlmostEqual(row["wait_mean_vs_t_block_gate_residual_us"], 0.0)
        self.assertAlmostEqual(row["mu_wan_observed_mib_per_s"], 50.0)

    def test_build_result_row_emits_formal_rt_closure_metrics(self) -> None:
        row = f4tc.build_result_row(
            rate_label="heavy",
            rate_limit_mib_per_s=50.0,
            suite_row={
                "logical_write_bytes": str(1024 * 1024 * 1024),
                "upload_bytes": str(1024 * 1024 * 1024),
                "write_p95_latency_us": "220.0",
                "write_p99_latency_us": "310.0",
                "foreground_completion_seconds": "4.0",
                "background_object_store_completion_seconds": "20.48",
                "backend_drain_after_foreground_seconds": "16.48",
                "sync_wait_seconds": "0.25",
                "status": "ok",
                "error": "",
            },
            baseline_row={
                "write_p95_latency_us": "170.0",
                "write_p99_latency_us": "260.0",
                "foreground_completion_seconds": "2.0",
                "logical_write_bytes": str(1024 * 1024 * 1024),
            },
            stderr_text=(
                "[Shim][Backpressure] event=wait_complete outcome=open "
                "duration_ns=1600000000 wakeups=1 timeouts=0\n"
            ),
            page_size_bytes=4 * 1024 * 1024,
            high_pages=90,
            low_pages=70,
            lambda_in_mib_per_s=100.0,
            proxy_metrics_path=None,
        )

        self.assertEqual(row["write_p95_us"], 220.0)
        self.assertEqual(row["write_p99_us"], 310.0)
        self.assertEqual(row["baseline_write_p95_us"], 170.0)
        self.assertEqual(row["baseline_write_p99_us"], 260.0)
        self.assertEqual(row["reliability_tax_p95_us"], 50.0)
        self.assertEqual(row["reliability_tax_p99_us"], 50.0)
        self.assertEqual(row["high_pool_bytes"], 90 * 4 * 1024 * 1024)
        self.assertAlmostEqual(row["pool_penetration_ratio"], 1024 / 360)
        self.assertEqual(row["insufficient_pool_penetration"], 1)
        self.assertEqual(row["backpressure_wait_ns_mean"], 1600000000)
        self.assertEqual(row["backpressure_wait_observed_mean_us"], 1600000.0)
        self.assertEqual(row["predicted_rt_p95_source"], "observed")
        self.assertAlmostEqual(row["predicted_rt_p95_fluid_us"], 1600000.0)
        self.assertAlmostEqual(row["predicted_rt_p95_gate_us"], 1680000.0)
        self.assertAlmostEqual(row["residual_p95_fluid_us"], -1599950.0)
        self.assertAlmostEqual(row["residual_p95_gate_us"], -1679950.0)


if __name__ == "__main__":
    unittest.main()
