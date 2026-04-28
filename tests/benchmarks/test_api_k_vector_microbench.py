#!/usr/bin/env python3
from __future__ import annotations

import json
import pathlib
import sys
import tempfile
import unittest
from unittest import mock


SCRIPT_DIR = pathlib.Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import run_api_k_vector_microbench as kbench
import run_api_k_distribution as kdist


class ApiKVectorMicrobenchTest(unittest.TestCase):
    def test_default_cases_include_write_lseek_alternating(self) -> None:
        self.assertIn("write_lseek_alternating", kbench.DEFAULT_CASES)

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

    def test_fit_line_recovers_batch_slope_and_intercept(self) -> None:
        fit = kdist.fit_line_us_per_op(
            [
                {"iterations": 100, "net_us": 70.0},
                {"iterations": 500, "net_us": 270.0},
                {"iterations": 1000, "net_us": 520.0},
            ]
        )

        self.assertAlmostEqual(fit.slope_us_per_op, 0.5, places=9)
        self.assertAlmostEqual(fit.intercept_us, 20.0, places=9)
        self.assertGreater(fit.r2, 0.999)

    def test_derive_k_distribution_rows_uses_per_repeat_nnls_for_dependent_cases(self) -> None:
        case_fits = {
            "write": kdist.CaseFit("write", 0.40, 1.0, 0.99),
            "close_only": kdist.CaseFit("close_only", 0.20, 1.0, 0.99),
            "open_only": kdist.CaseFit("open_only", 0.90, 1.0, 0.98),
            "fsync": kdist.CaseFit("fsync", 10.40, 1.0, 0.97),
        }
        case_counts = {
            "write": {"write": 1},
            "close_only": {"close": 1},
            "open_only": {"open": 1, "close": 1},
            "fsync": {"write": 1, "fsync": 1},
        }

        rows = kdist.derive_api_k_rows(
            backend="native_posix",
            repeat_id=3,
            case_fits=case_fits,
            case_counts=case_counts,
            batch_sizes=[100, 500, 1000],
            run_id="dist-r1",
            warmup_mode="logical_4k",
            bytes_per_op=4096,
            alignment=4096,
        )
        by_api = {row["api"]: row for row in rows}

        self.assertAlmostEqual(float(by_api["write"]["k_us"]), 0.40, places=9)
        self.assertAlmostEqual(float(by_api["close"]["k_us"]), 0.20, places=9)
        self.assertAlmostEqual(float(by_api["open"]["k_us"]), 0.70, places=9)
        self.assertAlmostEqual(float(by_api["fsync"]["k_us"]), 10.00, places=9)
        self.assertEqual(by_api["open"]["source_cases"], "per_repeat_nnls")
        self.assertEqual(by_api["open"]["estimator"], "per_repeat_nnls")

    def test_derive_k_distribution_rows_allows_chapter5_case_subset(self) -> None:
        case_fits = {
            "write": kdist.CaseFit("write", 0.40, 1.0, 0.99),
            "read": kdist.CaseFit("read", 0.45, 1.0, 0.99),
            "lseek": kdist.CaseFit("lseek", 0.05, 1.0, 0.99),
            "fstat": kdist.CaseFit("fstat", 0.08, 1.0, 0.99),
            "fsync": kdist.CaseFit("fsync", 10.40, 1.0, 0.99),
            "fdatasync": kdist.CaseFit("fdatasync", 5.40, 1.0, 0.99),
            "open_only": kdist.CaseFit("open_only", 0.90, 1.0, 0.99),
            "close_only": kdist.CaseFit("close_only", 0.20, 1.0, 0.99),
            "unlink": kdist.CaseFit("unlink", 2.00, 1.0, 0.99),
        }
        case_counts = {
            "write": {"write": 1},
            "read": {"read": 1},
            "lseek": {"lseek": 1},
            "fstat": {"fstat": 1},
            "fsync": {"write": 1, "fsync": 1},
            "fdatasync": {"write": 1, "fdatasync": 1},
            "open_only": {"open": 1, "close": 1},
            "close_only": {"close": 1},
            "unlink": {"unlink": 1},
        }

        rows = kdist.derive_api_k_rows(
            backend="native_posix",
            repeat_id=1,
            case_fits=case_fits,
            case_counts=case_counts,
            batch_sizes=[100, 500],
            run_id="dist-r1",
            warmup_mode="logical_4k",
            bytes_per_op=4096,
            alignment=4096,
        )
        apis = {row["api"] for row in rows}

        self.assertEqual(apis, {"write", "read", "lseek", "fstat", "fsync", "fdatasync", "open", "close", "unlink"})

    def test_k_distribution_default_repeats_support_stable_ecdf(self) -> None:
        self.assertGreaterEqual(kdist.DEFAULT_REPEATS, 30)

    def test_k_distribution_default_cases_are_chapter5_lightweight_dimensions(self) -> None:
        self.assertEqual(
            tuple(kdist.DEFAULT_CASES),
            ("write", "read", "lseek", "fstat", "open_only", "close_only", "unlink"),
        )
        self.assertNotIn("fsync", kdist.DEFAULT_CASES)
        self.assertNotIn("fdatasync", kdist.DEFAULT_CASES)

    def test_k_distribution_default_max_files_covers_unlink_batches(self) -> None:
        self.assertGreaterEqual(kdist.DEFAULT_TACHYON_MAX_FILES, 32768)

    def test_backend_env_accepts_tachyon_max_files_override(self) -> None:
        env = kbench.backend_env(
            "shm_only",
            "run1",
            "unlink",
            pathlib.Path("/repo/build"),
            base_env={},
            tachyon_max_files=32768,
        )

        self.assertEqual(env["TACHYON_MAX_FILES"], "32768")

    def test_k_vector_default_max_files_covers_unlink_iterations(self) -> None:
        self.assertGreaterEqual(kbench.DEFAULT_TACHYON_MAX_FILES, kbench.DEFAULT_ITERATIONS)

    def test_parse_args_accepts_tachyon_max_files(self) -> None:
        args = kbench.parse_args(["--tachyon-max-files", "65536"])

        self.assertEqual(args.tachyon_max_files, 65536)

    def test_api_k_vector_default_bench_bin_uses_perf_build(self) -> None:
        args = kbench.parse_args([])

        self.assertEqual(args.bench_bin, "build-perf-relwithdebinfo/tests/api_k_vector_microbench")

    def test_api_k_distribution_default_bench_bin_uses_perf_build(self) -> None:
        args = kdist.parse_args([])

        self.assertEqual(args.bench_bin, "build-perf-relwithdebinfo/tests/api_k_vector_microbench")

    def test_read_cmake_build_type_reads_cache(self) -> None:
        with tempfile.TemporaryDirectory(dir="/var/tmp") as tmp_dir:
            build_dir = pathlib.Path(tmp_dir) / "build"
            build_dir.mkdir()
            (build_dir / "CMakeCache.txt").write_text(
                "OTHER:STRING=x\nCMAKE_BUILD_TYPE:STRING=RelWithDebInfo\n",
                encoding="utf-8",
            )

            self.assertEqual(kbench.read_cmake_build_type(build_dir), "RelWithDebInfo")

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

    def test_normalize_raw_record_preserves_warmup_metadata(self) -> None:
        row = kbench.normalize_raw_record(
            backend="shm_only",
            raw={
                "case": "write",
                "iterations": 4,
                "bytes_per_op": 4096,
                "alignment_bytes": 4096,
                "warmup_mode": "logical_4k",
                "warmup_bytes": 16384,
                "warmup_step_bytes": 4096,
                "warmup_us": 123.5,
                "baseline_us": 10.0,
                "measured_us": 50.0,
                "api_counts": {"write": 4},
            },
        )

        self.assertEqual(row["warmup_mode"], "logical_4k")
        self.assertEqual(row["warmup_bytes"], 16384)
        self.assertEqual(row["warmup_step_bytes"], 4096)
        self.assertEqual(row["warmup_us"], 123.5)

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

    def test_default_run_paths_use_repo_runs_and_var_tmp_data_root(self) -> None:
        paths = kbench.build_run_paths(
            repo_root=pathlib.Path("/repo"),
            output_root=pathlib.Path("tests/benchmarks/runs"),
            data_root=pathlib.Path("/var/tmp/tachyon-api-k-vector"),
            run_id="api-k-vector-test",
        )

        self.assertEqual(paths.output_dir, pathlib.Path("/repo/tests/benchmarks/runs/api-k-vector-test"))
        self.assertEqual(paths.raw_samples_csv, paths.output_dir / "raw_samples.csv")
        self.assertEqual(paths.api_latency_samples_csv, paths.output_dir / "api_latency_samples.csv")
        self.assertEqual(paths.k_vector_csv, paths.output_dir / "k_vector.csv")
        self.assertEqual(paths.fit_summary_json, paths.output_dir / "fit_summary.json")
        self.assertEqual(paths.data_root, pathlib.Path("/var/tmp/tachyon-api-k-vector/api-k-vector-test"))
        self.assertFalse(str(paths.data_root).startswith("/tmp/"))

    def test_normalize_latency_sample_rows_adds_run_metadata(self) -> None:
        rows = kbench.normalize_latency_sample_rows(
            backend="native_posix",
            case_name="write",
            run_id="hot-r1",
            warmup_mode="logical_4k",
            raw_rows=[
                {"api": "write", "sample_index": "1", "latency_us": "2.5"},
                {"api": "write", "sample_index": "2", "latency_us": "3.5"},
            ],
        )

        self.assertEqual(
            rows,
            [
                {
                    "backend": "native_posix",
                    "api": "write",
                    "case": "write",
                    "run_id": "hot-r1",
                    "warmup_mode": "logical_4k",
                    "sample_index": 1,
                    "latency_us": 2.5,
                },
                {
                    "backend": "native_posix",
                    "api": "write",
                    "case": "write",
                    "run_id": "hot-r1",
                    "warmup_mode": "logical_4k",
                    "sample_index": 2,
                    "latency_us": 3.5,
                },
            ],
        )

    def test_build_command_keeps_shm_only_unwrapped(self) -> None:
        command = kbench.build_command(
            repo_root=pathlib.Path("/repo"),
            bench_bin=pathlib.Path("/repo/build/tests/api_k_vector_microbench"),
            backend="shm_only",
            case_name="write",
            data_path=pathlib.Path("/tachyon/k-vector-write.dat"),
            json_out=pathlib.Path("/repo/out/write.json"),
            iterations=8,
            bytes_per_op=4096,
            alignment=4096,
        )

        self.assertEqual(command[0], "/repo/build/tests/api_k_vector_microbench")
        self.assertNotIn("/repo/run_shim.sh", command)
        self.assertIn("--case", command)
        self.assertIn("write", command)
        self.assertIn("/tachyon/k-vector-write.dat", command)

    def test_build_command_passes_sample_output_path(self) -> None:
        command = kbench.build_command(
            repo_root=pathlib.Path("/repo"),
            bench_bin=pathlib.Path("/repo/build/tests/api_k_vector_microbench"),
            backend="native_posix",
            case_name="write",
            data_path=pathlib.Path("/var/tmp/k-vector-write.dat"),
            json_out=pathlib.Path("/repo/out/write.json"),
            iterations=8,
            bytes_per_op=4096,
            alignment=4096,
            sample_out=pathlib.Path("/repo/out/write.samples.csv"),
        )

        self.assertIn("--samples-out", command)
        self.assertEqual(command[command.index("--samples-out") + 1], "/repo/out/write.samples.csv")

    def test_parse_args_disables_latency_samples_by_default(self) -> None:
        args = kbench.parse_args([])

        self.assertFalse(args.collect_latency_samples)

    def test_parse_args_can_enable_latency_samples_for_auxiliary_runs(self) -> None:
        args = kbench.parse_args(["--collect-latency-samples"])

        self.assertTrue(args.collect_latency_samples)

    def test_run_case_skips_latency_sample_collection_by_default(self) -> None:
        with tempfile.TemporaryDirectory(dir="/var/tmp") as tmp_dir:
            root = pathlib.Path(tmp_dir)
            paths = kbench.build_run_paths(
                repo_root=root,
                output_root=root / "runs",
                data_root=root / "data",
                run_id="api-k-vector-formal",
            )
            artifacts = kbench.BuildArtifacts(
                build_dir=root / "build-perf-relwithdebinfo",
                worker_bin=root / "build-perf-relwithdebinfo" / "src" / "tachyon_worker",
                shim_lib=root / "build-perf-relwithdebinfo" / "src" / "libtachyon_shim.so",
            )

            def fake_run(command, **_kwargs):
                self.assertNotIn("--samples-out", command)
                json_out = pathlib.Path(command[command.index("--json-out") + 1])
                json_out.parent.mkdir(parents=True, exist_ok=True)
                json_out.write_text(
                    json.dumps(
                        {
                            "case": "write",
                            "iterations": 8,
                            "bytes_per_op": 4096,
                            "alignment_bytes": 4096,
                            "warmup_mode": "logical_4k",
                            "baseline_us": 1.0,
                            "measured_us": 9.0,
                            "api_counts": {"write": 8},
                        }
                    ),
                    encoding="utf-8",
                )
                return kbench.subprocess.CompletedProcess(command, 0, "", "")

            with mock.patch.object(kbench.subprocess, "run", side_effect=fake_run):
                row = kbench.run_case(
                    repo_root=root,
                    bench_bin=root / "build-perf-relwithdebinfo" / "tests" / "api_k_vector_microbench",
                    artifacts=artifacts,
                    paths=paths,
                    run_id="api-k-vector-formal",
                    backend="native_posix",
                    case_name="write",
                    iterations=8,
                    bytes_per_op=4096,
                    alignment=4096,
                    warmup_mode="logical_4k",
                    collect_latency_samples=False,
                )

        self.assertNotIn("_api_latency_samples", row)
        self.assertAlmostEqual(row["unit_us"], 1.0)

    def test_build_command_passes_warmup_mode(self) -> None:
        command = kbench.build_command(
            repo_root=pathlib.Path("/repo"),
            bench_bin=pathlib.Path("/repo/build/tests/api_k_vector_microbench"),
            backend="native_posix",
            case_name="write",
            data_path=pathlib.Path("/var/tmp/k-vector-write.dat"),
            json_out=pathlib.Path("/repo/out/write.json"),
            iterations=8,
            bytes_per_op=4096,
            alignment=4096,
            warmup_mode="logical_4k",
        )

        self.assertIn("--warmup-mode", command)
        self.assertEqual(command[command.index("--warmup-mode") + 1], "logical_4k")

    def test_build_command_keeps_native_unwrapped(self) -> None:
        command = kbench.build_command(
            repo_root=pathlib.Path("/repo"),
            bench_bin=pathlib.Path("/repo/build/tests/api_k_vector_microbench"),
            backend="native_posix",
            case_name="write",
            data_path=pathlib.Path("/var/tmp/k-vector-write.dat"),
            json_out=pathlib.Path("/repo/out/write.json"),
            iterations=8,
            bytes_per_op=4096,
            alignment=4096,
        )

        self.assertEqual(command[0], "/repo/build/tests/api_k_vector_microbench")
        self.assertNotIn("/repo/run_shim.sh", command)

    def test_data_parent_is_created_only_for_real_filesystem_backends(self) -> None:
        with tempfile.TemporaryDirectory(dir="/var/tmp") as tmp_dir:
            root = pathlib.Path(tmp_dir)
            paths = kbench.build_run_paths(
                repo_root=pathlib.Path("/repo"),
                output_root=root / "runs",
                data_root=root / "data",
                run_id="api-k-vector-test",
            )

            kbench.ensure_data_parent(paths, "native_posix", pathlib.Path("/var/tmp/native.dat"))
            self.assertTrue(pathlib.Path("/var/tmp").exists())

            kbench.ensure_data_parent(paths, "shm_only", pathlib.Path("/tachyon/shm.dat"))
            self.assertFalse(pathlib.Path("/tachyon").exists())

    def test_backend_env_sets_shm_only_mode_and_unique_name(self) -> None:
        env = kbench.backend_env(
            "shm_only",
            "run-a",
            "case-b",
            build_dir=pathlib.Path("/repo/build-perf"),
            base_env={"PATH": "/bin"},
        )

        self.assertEqual(env["PATH"], "/bin")
        self.assertEqual(env["TACHYON_BUILD_DIR"], "/repo/build-perf")
        self.assertEqual(env["TACHYON_PERSISTENCE_MODE"], "shm_only")
        self.assertEqual(env["TACHYON_SHM_NAME"], "tachyon_api_k_vector_run_a_case_b")
        self.assertEqual(env["TACHYON_PAGE_SIZE"], str(4 * 1024 * 1024))
        self.assertEqual(env["TACHYON_POOL_SIZE"], str(1024 * 1024 * 1024))
        self.assertEqual(env["TACHYON_MAX_FILES"], str(kbench.DEFAULT_TACHYON_MAX_FILES))
        self.assertEqual(env["TACHYON_PREFIX"], "/tachyon/")
        self.assertEqual(
            env["TACHYON_MANIFEST_JOURNAL_PATH"],
            "/var/tmp/tachyon_manifest_journal_tachyon_api_k_vector_run_a_case_b.bin",
        )
        self.assertNotIn("LD_PRELOAD", env)

    def test_backend_env_preserves_explicit_resource_limits(self) -> None:
        env = kbench.backend_env(
            "shm_only",
            "run-a",
            "case-b",
            build_dir=pathlib.Path("/repo/build-perf"),
            base_env={
                "PATH": "/bin",
                "TACHYON_POOL_SIZE": str(2 * 1024 * 1024 * 1024),
                "TACHYON_MAX_FILES": "32768",
            },
        )

        self.assertEqual(env["TACHYON_POOL_SIZE"], str(2 * 1024 * 1024 * 1024))
        self.assertEqual(env["TACHYON_MAX_FILES"], "32768")

    def test_shim_command_env_sets_ld_preload_without_polluting_worker_env(self) -> None:
        worker_env = kbench.backend_env(
            "shm_only",
            "run-a",
            "case-b",
            build_dir=pathlib.Path("/repo/build-perf"),
            base_env={"PATH": "/bin"},
        )

        command_env = kbench.shim_command_env(worker_env, pathlib.Path("/repo/build-perf/src/libtachyon_shim.so"))

        self.assertNotIn("LD_PRELOAD", worker_env)
        self.assertEqual(command_env["LD_PRELOAD"], "/repo/build-perf/src/libtachyon_shim.so")
        self.assertEqual(command_env["TACHYON_BUILD_DIR"], "/repo/build-perf")

    def test_cleanup_shm_removes_manifest_journal_and_payload_store(self) -> None:
        with tempfile.TemporaryDirectory(dir="/var/tmp") as tmp_dir:
            root = pathlib.Path(tmp_dir)
            journal_path = root / "manifest.bin"
            payload_path = pathlib.Path(str(journal_path) + ".payload")
            journal_path.write_text("", encoding="utf-8")
            payload_path.write_text("", encoding="utf-8")

            kbench.cleanup_shm(
                {
                    "TACHYON_SHM_NAME": "tachyon_shm_pool_test",
                    "TACHYON_MANIFEST_JOURNAL_PATH": str(journal_path),
                }
            )

            self.assertFalse(journal_path.exists())
            self.assertFalse(payload_path.exists())

    def test_build_artifacts_are_derived_from_benchmark_binary(self) -> None:
        artifacts = kbench.build_artifacts_from_bench_bin(
            pathlib.Path("/repo/build-perf-relwithdebinfo/tests/api_k_vector_microbench")
        )

        self.assertEqual(artifacts.build_dir, pathlib.Path("/repo/build-perf-relwithdebinfo"))
        self.assertEqual(artifacts.worker_bin, pathlib.Path("/repo/build-perf-relwithdebinfo/src/tachyon_worker"))
        self.assertEqual(artifacts.shim_lib, pathlib.Path("/repo/build-perf-relwithdebinfo/src/libtachyon_shim.so"))

    def test_backend_env_rejects_unknown_backend(self) -> None:
        with self.assertRaises(ValueError):
            kbench.backend_env("tachyon", "run-a", "case-b", build_dir=pathlib.Path("/repo/build"), base_env={})

    def test_parse_args_accepts_warmup_mode(self) -> None:
        args = kbench.parse_args(["--warmup-mode", "logical_4k"])

        self.assertEqual(args.warmup_mode, "logical_4k")

    def test_parse_args_accepts_alternating_analysis_mode(self) -> None:
        args = kbench.parse_args(
            [
                "--analysis",
                "alternating_write_lseek",
                "--cases",
                "write,lseek,write_lseek_alternating",
            ]
        )

        self.assertEqual(args.analysis, "alternating_write_lseek")
        self.assertEqual(args.cases, ["write", "lseek", "write_lseek_alternating"])

    def test_summarize_alternating_write_lseek_analysis_reports_penalty(self) -> None:
        summary = kbench.summarize_alternating_write_lseek_analysis(
            [
                {
                    "backend": "native_posix",
                    "case": "write",
                    "iterations": 10,
                    "unit_us": 4.0,
                    "net_us": 40.0,
                    "api_counts": {"write": 10},
                },
                {
                    "backend": "native_posix",
                    "case": "lseek",
                    "iterations": 10,
                    "unit_us": 1.0,
                    "net_us": 10.0,
                    "api_counts": {"lseek": 10},
                },
                {
                    "backend": "native_posix",
                    "case": "write_lseek_alternating",
                    "iterations": 10,
                    "unit_us": 7.5,
                    "net_us": 75.0,
                    "api_counts": {"write": 10, "lseek": 10},
                },
            ]
        )

        backend_summary = summary["backends"]["native_posix"]
        self.assertAlmostEqual(backend_summary["linear_sum_us_per_pair"], 5.0)
        self.assertAlmostEqual(backend_summary["measured_us_per_pair"], 7.5)
        self.assertAlmostEqual(backend_summary["nonlinear_penalty_us_per_pair"], 2.5)
        self.assertAlmostEqual(backend_summary["absolute_penalty_us"], 2.5)
        self.assertAlmostEqual(backend_summary["penalty_ratio"], 1.5)


if __name__ == "__main__":
    unittest.main()
