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
            self.assertIn("Shim 实测等待", closure_svg)
            self.assertIn("模型预测", closure_svg)
            self.assertIn("0.650 ms", closure_svg)
            self.assertIn("WAN", decoupling_svg)
            self.assertIn("mu_evict", decoupling_svg)
            self.assertIsNone(re.search(r">[1-9][0-9]{4,}<", decoupling_svg))


if __name__ == "__main__":
    unittest.main()
