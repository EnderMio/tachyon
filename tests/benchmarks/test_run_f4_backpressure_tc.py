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
            width=16384,
            height=16384,
        )

        rendered = " ".join(command)
        self.assertIn("/repo/tests/benchmarks/run_fits_real_world_suite.py", rendered)
        self.assertIn("--width 16384", rendered)
        self.assertIn("--height 16384", rendered)
        self.assertIn("--output-dir /repo/out/f4", rendered)

    def test_build_result_row_prefers_proxy_metrics_for_observed_mu_out(self) -> None:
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

        self.assertAlmostEqual(row["mu_out_observed_mib_per_s"], 44.36106945973445)
        self.assertEqual(row["proxy_upload_bytes"], 1200000571)
        self.assertAlmostEqual(row["proxy_elapsed_seconds"], 25.797613496994018)
        self.assertAlmostEqual(row["proxy_throttle_sleep_seconds"], 4.047085344893569)


if __name__ == "__main__":
    unittest.main()
