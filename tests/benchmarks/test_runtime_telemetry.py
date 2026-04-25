#!/usr/bin/env python3
from __future__ import annotations

import csv
import pathlib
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


class RuntimeCompletionContractTest(unittest.TestCase):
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
