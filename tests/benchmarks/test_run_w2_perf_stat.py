#!/usr/bin/env python3
from __future__ import annotations

import pathlib
import sys
import unittest


SCRIPT_DIR = pathlib.Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import run_w2_perf_stat as w2perf


class W2PerfStatRunnerTest(unittest.TestCase):
    def test_defaults_lock_fixed_w2_workload_parameters(self) -> None:
        self.assertEqual(w2perf.DEFAULT_WORKLOAD, "w2_small_random_seek")
        self.assertEqual(w2perf.DEFAULT_TOTAL_BYTES, 512 * 1024 * 1024)
        self.assertEqual(w2perf.DEFAULT_SEED, 20260226)
        self.assertEqual(w2perf.DEFAULT_FSYNC_INTERVAL_OPS, 1_000_000_000)
        self.assertTrue(w2perf.DEFAULT_SKIP_FINAL_FSYNC)

    def test_default_perf_events_include_llc_load_misses(self) -> None:
        self.assertIn("LLC-load-misses", w2perf.DEFAULT_PERF_EVENTS)

        command = w2perf.build_perf_command(
            perf_output_path=pathlib.Path("/repo/out/perf_raw/native_posix_run1.txt"),
            app_command=["/repo/build/tests/thesis_io_workload", "/var/tmp/w2.dat"],
        )

        self.assertEqual(command[:2], ["perf", "stat"])
        self.assertIn("-x,", command)
        self.assertIn("--output", command)
        self.assertIn("LLC-load-misses", command[command.index("-e") + 1])

    def test_default_bench_bin_uses_perf_build(self) -> None:
        args = w2perf.parse_args([])

        self.assertEqual(args.bench_bin, "build-perf-relwithdebinfo/tests/thesis_io_workload")

    def test_build_run_paths_includes_required_artifacts(self) -> None:
        paths = w2perf.build_run_paths(
            repo_root=pathlib.Path("/repo"),
            output_root=pathlib.Path("tests/benchmarks/runs"),
            run_id="w2-perf-test",
        )

        self.assertEqual(paths.output_dir, pathlib.Path("/repo/tests/benchmarks/runs/w2-perf-test"))
        self.assertEqual(paths.results_csv, paths.output_dir / "results.csv")
        self.assertEqual(paths.aggregate_summary_json, paths.output_dir / "aggregate_summary.json")
        self.assertEqual(paths.analysis_json, paths.output_dir / "analysis.json")
        self.assertEqual(paths.manifest_json, paths.output_dir / "manifest.json")
        self.assertEqual(paths.perf_raw_dir, paths.output_dir / "perf_raw")

    def test_normalize_metric_value_supports_all_output_modes(self) -> None:
        row = {
            "write_ops": 2048,
            "total_bytes": 16 * 1024 * 1024,
        }

        self.assertEqual(w2perf.normalize_metric_value(320.0, "per_run", row), 320.0)
        self.assertAlmostEqual(w2perf.normalize_metric_value(320.0, "per_write_op", row), 320.0 / 2048.0)
        self.assertAlmostEqual(w2perf.normalize_metric_value(320.0, "per_mib_written", row), 20.0)

    def test_build_analysis_reports_native_minus_shm_only_deltas_and_ratios(self) -> None:
        aggregate_summary = {
            "groups": [
                {
                    "backend": "native_posix",
                    "metrics": {
                        "context-switches": {"mean": 100.0},
                        "branch-misses": {"mean": 50.0},
                        "L1-dcache-load-misses": {"mean": 80.0},
                    },
                },
                {
                    "backend": "shm_only",
                    "metrics": {
                        "context-switches": {"mean": 40.0},
                        "branch-misses": {"mean": 25.0},
                        "L1-dcache-load-misses": {"mean": 20.0},
                    },
                },
            ]
        }

        analysis = w2perf.build_analysis(aggregate_summary, normalization="per_run")

        self.assertEqual(analysis["normalization"], "per_run")
        self.assertEqual(analysis["delta_context_switches"], 60.0)
        self.assertEqual(analysis["delta_branch_misses"], 25.0)
        self.assertEqual(analysis["delta_l1d_load_misses"], 60.0)
        self.assertEqual(analysis["ratio_context_switches"], 2.5)
        self.assertEqual(analysis["ratio_branch_misses"], 2.0)
        self.assertEqual(analysis["ratio_l1d_load_misses"], 4.0)

    def test_parse_perf_metrics_sums_hybrid_pmu_domains(self) -> None:
        perf_text = """\
98,,context-switches,5725421537,100.00,,
2450877783,,cpu_atom/branches/,3253150808,53.00,,
2037966123,,cpu_core/branches/,2798286030,46.00,,
2718777,,cpu_atom/branch-misses/,3253150808,53.00,0.11,of all branches
3391405,,cpu_core/branch-misses/,2798286030,46.00,0.17,of all branches
19317326295,,cpu_atom/L1-dcache-loads/,3253150808,53.00,,
16010893086,,cpu_core/L1-dcache-loads/,2798286030,46.00,,
<not supported>,,cpu_atom/L1-dcache-load-misses/,0,100.00,,
9851854,,cpu_core/L1-dcache-load-misses/,2798286030,46.00,0.06,of all L1-dcache accesses
92354,,cpu_atom/LLC-load-misses/,3253150808,53.00,,
619752,,cpu_core/LLC-load-misses/,2798286030,46.00,,
22053693712,,cpu_atom/cycles/,3253150808,53.00,,
26724771997,,cpu_core/cycles/,2798286030,46.00,,
30477334324,,cpu_atom/instructions/,3253150808,53.00,1.38,insn per cycle
25495585822,,cpu_core/instructions/,2798286030,46.00,0.95,insn per cycle
132826,,page-faults,6051436838,100.00,,
"""
        metrics = w2perf.parse_perf_metrics(perf_text)

        self.assertEqual(metrics["context-switches"], 98.0)
        self.assertEqual(metrics["branches"], 2450877783.0 + 2037966123.0)
        self.assertEqual(metrics["branch-misses"], 2718777.0 + 3391405.0)
        self.assertEqual(metrics["L1-dcache-loads"], 19317326295.0 + 16010893086.0)
        self.assertEqual(metrics["L1-dcache-load-misses"], 9851854.0)
        self.assertEqual(metrics["LLC-load-misses"], 92354.0 + 619752.0)
        self.assertEqual(metrics["cycles"], 22053693712.0 + 26724771997.0)
        self.assertEqual(metrics["instructions"], 30477334324.0 + 25495585822.0)
        self.assertEqual(metrics["page-faults"], 132826.0)

    def test_parse_perf_metrics_ignores_hybrid_not_counted_rows(self) -> None:
        perf_text = """\
<not counted>,,cpu_atom/branches/,0,0.00,,
<not counted>,,cpu_core/branches/,0,0.00,,
"""
        metrics = w2perf.parse_perf_metrics(perf_text)
        self.assertEqual(metrics, {})


if __name__ == "__main__":
    unittest.main()
