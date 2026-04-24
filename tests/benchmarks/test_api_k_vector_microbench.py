#!/usr/bin/env python3
from __future__ import annotations

import pathlib
import sys
import tempfile
import unittest


SCRIPT_DIR = pathlib.Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import run_api_k_vector_microbench as kbench


class ApiKVectorMicrobenchTest(unittest.TestCase):
    def test_diff_cost_us_subtracts_baseline_and_divides_by_iterations(self) -> None:
        self.assertAlmostEqual(kbench.diff_cost_us(1100.0, 100.0, 100), 10.0)

    def test_diff_cost_us_rejects_zero_iterations(self) -> None:
        with self.assertRaises(ValueError):
            kbench.diff_cost_us(1.0, 0.0, 0)

    def test_fit_k_vector_returns_non_negative_coefficients(self) -> None:
        rows = [
            {
                "backend": "native_posix",
                "case": "write",
                "net_us": 100.0,
                "api_counts": {"write": 10, "lseek": 0},
            },
            {
                "backend": "native_posix",
                "case": "lseek",
                "net_us": 5.0,
                "api_counts": {"write": 0, "lseek": 10},
            },
            {
                "backend": "native_posix",
                "case": "mixed",
                "net_us": 105.0,
                "api_counts": {"write": 10, "lseek": 10},
            },
        ]

        result = kbench.fit_k_vector(rows, ["write", "lseek"])

        self.assertEqual(result.api_names, ["write", "lseek"])
        self.assertGreaterEqual(result.coefficients_us["write"], 0.0)
        self.assertGreaterEqual(result.coefficients_us["lseek"], 0.0)
        self.assertAlmostEqual(result.coefficients_us["write"], 10.0, places=6)
        self.assertAlmostEqual(result.coefficients_us["lseek"], 0.5, places=6)
        self.assertGreaterEqual(result.residual_sum_squares, 0.0)
        self.assertIn(result.solver, {"scipy.optimize.nnls", "numpy.linalg.lstsq_clipped", "coordinate_descent_nnls"})

    def test_normalize_raw_record_preserves_alignment(self) -> None:
        row = kbench.normalize_raw_record(
            backend="shm_only",
            raw={
                "case": "write",
                "iterations": 4,
                "bytes_per_op": 4096,
                "alignment_bytes": 4096,
                "baseline_us": 10.0,
                "measured_us": 50.0,
                "api_counts": {"write": 4},
            },
        )

        self.assertEqual(row["backend"], "shm_only")
        self.assertEqual(row["alignment_bytes"], 4096)
        self.assertEqual(row["net_us"], 40.0)
        self.assertEqual(row["unit_us"], 10.0)
        self.assertEqual(row["api_counts"]["write"], 4)

    def test_read_cpu_governors_summarizes_non_performance_values(self) -> None:
        with tempfile.TemporaryDirectory(dir="/var/tmp") as tmp_dir:
            root = pathlib.Path(tmp_dir)
            cpu0 = root / "cpu0" / "cpufreq"
            cpu1 = root / "cpu1" / "cpufreq"
            cpu0.mkdir(parents=True)
            cpu1.mkdir(parents=True)
            (cpu0 / "scaling_governor").write_text("performance\n", encoding="utf-8")
            (cpu1 / "scaling_governor").write_text("powersave\n", encoding="utf-8")

            summary = kbench.read_cpu_governors(root)

        self.assertEqual(summary["observed"], 1)
        self.assertEqual(summary["governors"], {"performance": 1, "powersave": 1})
        self.assertEqual(summary["governor_warning"], "non_performance_governor:powersave")


if __name__ == "__main__":
    unittest.main()
