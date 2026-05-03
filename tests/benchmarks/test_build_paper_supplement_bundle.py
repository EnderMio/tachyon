#!/usr/bin/env python3
from __future__ import annotations

import csv
import contextlib
import pathlib
import re
import tempfile
import unittest
from unittest import mock


SCRIPT_DIR = pathlib.Path(__file__).resolve().parent
import sys

if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import build_paper_supplement_bundle as bundle


def write_single_run_recovery_fixture(root: pathlib.Path, *, valid: bool = True) -> pathlib.Path:
    run_dir = root / "h6b2_single_run_recovery"
    run_dir.mkdir(parents=True)
    target_sec = "43200" if valid else "120"
    evidence_ok = "1" if valid else "0"
    (run_dir / "decision.out").write_text(
        "\n".join(
            [
                "H6B2_RUN_ID=h6b2_fixture",
                "H6B2_START_UTC=2026-04-30T00:00:00Z",
                f"H6B2_TARGET_SEC={target_sec}",
                "H6B2_WINDOW_OK=1",
                "H6B2_FAULT_INJECT_AT_SEC=21600",
                "H6B2_LONGRUN_RECOVERY_ENABLED=1",
                f"H6B2_SINGLE_RUN_RECOVERY_EVIDENCE_OK={evidence_ok}",
                "H6B2_FAULT_RECOVERY_DURATION_SEC=8.5",
                "H6B2_FAULT_RECOVERY_TAKEOVER_WAIT_SEC=5.0",
                "H6B2_FAULT_RECOVERY_OWNER_SESSION_BEFORE=101",
                "H6B2_FAULT_RECOVERY_OWNER_SESSION_AFTER=101",
                "H6B2_FAULT_RECOVERY_WORKER_PID_BEFORE=123",
                "H6B2_FAULT_RECOVERY_WORKER_PID_AFTER=456",
                "H6B2_FAULT_RECOVERY_WORKER_PID_SWITCHED=1",
                "H6B2_POST_RECOVERY_THROUGHPUT_SAMPLE_COUNT=120",
                "H6B2_PRESSURE_EVIDENCE_BEFORE_FAULT_OK=1",
                "H6B2_PRESSURE_EVIDENCE_AFTER_RECOVERY_OK=1",
                "H6B2_PRESSURE_EVIDENCE_WINDOW_SEC=600",
                "H6B2_PRESSURE_EVIDENCE_SUMMARY=before_dirty=3;after_dirty=2",
                "",
            ]
        ),
        encoding="utf-8",
    )
    (run_dir / "real_time_throughput.csv").write_text(
        "run_id,bucket_start_sec,bucket_end_sec,bucket_mid_sec,elapsed_hours,workload,completed_mib,throughput_mib_per_s,source_round,source_log\n"
        "h6b2_fixture,0,60,30,0.008333,mixed,600,10,1,round_1.log\n"
        "h6b2_fixture,21600,21660,21630,6.008333,mixed,0,0,2,fault_window\n"
        "h6b2_fixture,43140,43200,43170,11.991667,mixed,600,10,3,round_3.log\n",
        encoding="utf-8",
    )
    (run_dir / "pool_timeseries.csv").write_text(
        "sample_epoch,sample_utc,sample_rc,shm_name,state,state_code,ring_has_data,total_pages,used_pages,free_pages,dirty_pages,pinned_pages,dirty_orphan_files,backpressure_gate_state,backpressure_gate_state_code,backpressure_high_pages,backpressure_low_pages,sample_error,abnormal_state,anomaly\n"
        "1777507200,2026-04-30T00:00:00Z,0,tachyon,READY,2,1,100,10,90,3,1,0,OPEN,0,80,40,0,0,none\n"
        "1777550400,2026-04-30T12:00:00Z,0,tachyon,READY,2,1,100,8,92,2,1,0,OPEN,0,80,40,0,0,none\n",
        encoding="utf-8",
    )
    (run_dir / "mechanism_timeseries.csv").write_text(
        "round,sample_epoch,sample_utc,source,event_read_miss_total,range_get_requests,range_get_bytes,range_get_avg_bytes,mpu_queue_depth_samples,mpu_queue_depth_sum,mpu_queue_depth_peak,backpressure_gate_state,file_pending_remote_commit_pages,file_pinned_pages,mpu_queue_pending,mpu_queue_inflight,mpu_queue_pending_peak,mpu_queue_inflight_peak,mpu_queue_depth_nonzero_samples,mpu_queue_depth_ge_2_samples,mpu_queue_depth_ge_4_samples,backpressure_high_pages,backpressure_low_pages,backpressure_notify_open_total,backpressure_enter_throttled_total,backpressure_exit_throttled_total,backpressure_wait_wakeup_total,backpressure_wait_timeout_total,event_write_total,event_fsync_total,event_close_total,upload_part_requests,write_amplification,emergency_finalize_total,read_miss_pool_pending,read_miss_pool_inflight,read_miss_pool_pending_peak,read_miss_pool_inflight_peak,dispatcher_fsync_wait_pending_ms_max,dispatcher_fsync_total_ms_max,dispatcher_file_close_wait_pending_ms_max,dispatcher_file_close_total_ms_max,dispatcher_eviction_pressure_ms_max,reason_tag,dirty_write_amplification,remote_closeout_queue_observed,remote_closeout_queue_pending,remote_closeout_queue_inflight,remote_closeout_queue_pending_peak,remote_closeout_queue_inflight_peak,remote_closeout_queue_depth_samples,remote_closeout_queue_depth_sum,remote_closeout_queue_depth_nonzero_samples,remote_closeout_queue_depth_ge_2_samples,remote_closeout_queue_depth_ge_4_samples,remote_closeout_queue_depth_peak\n"
        "1,1777528800,2026-04-30T06:00:00Z,fixture,1,1,4096,4096,1,1,1,OPEN,1,1,1,0,1,0,1,0,0,80,40,0,1,1,0,0,1,1,1,1,1.0,0,0,0,0,0,0,0,0,0,0,fixture,1.0,1,1,0,1,0,1,1,1,0,0,1\n",
        encoding="utf-8",
    )
    (run_dir / "fault_recovery_timeline.csv").write_text(
        "run_id,event,phase,event_epoch,event_utc,elapsed_sec,duration_since_prev_sec,recovery_elapsed_sec,worker_pid,owner_session,detail\n"
        "h6b2_fixture,fault_inject_start,fault,1777528800,2026-04-30T06:00:00Z,21600,,0,123,101,kill_worker\n"
        "h6b2_fixture,recover_done,recover,1777528808,2026-04-30T06:00:08Z,21608,8,8,123,101,recover-orphans\n"
        "h6b2_fixture,worker_ready_after_recovery,restart,1777528810,2026-04-30T06:00:10Z,21610,2,10,456,101,READY\n",
        encoding="utf-8",
    )
    return run_dir


def write_single_run_recovery_smoke_fixture(root: pathlib.Path) -> pathlib.Path:
    run_dir = write_single_run_recovery_fixture(root, valid=True)
    decision_path = run_dir / "decision.out"
    decision_text = decision_path.read_text(encoding="utf-8")
    decision_text = decision_text.replace("H6B2_TARGET_SEC=43200", "H6B2_TARGET_SEC=300")
    decision_text = decision_text.replace("H6B2_FAULT_INJECT_AT_SEC=21600", "H6B2_FAULT_INJECT_AT_SEC=120")
    decision_path.write_text(decision_text, encoding="utf-8")
    (run_dir / "real_time_throughput.csv").write_text(
        "run_id,bucket_start_sec,bucket_end_sec,bucket_mid_sec,elapsed_hours,workload,completed_mib,throughput_mib_per_s,source_round,source_log\n"
        "h6b2_fixture,0,60,30,0.008333,mixed,600,10,1,round_1.log\n"
        "h6b2_fixture,120,128,124,0.034444,mixed,0,0,2,fault_window\n"
        "h6b2_fixture,240,300,270,0.075000,mixed,600,10,3,round_3.log\n",
        encoding="utf-8",
    )
    (run_dir / "fault_recovery_timeline.csv").write_text(
        "run_id,event,phase,event_epoch,event_utc,elapsed_sec,duration_since_prev_sec,recovery_elapsed_sec,worker_pid,owner_session,detail\n"
        "h6b2_fixture,fault_inject_start,fault,1777507320,2026-04-30T00:02:00Z,120,,0,123,101,kill_worker\n"
        "h6b2_fixture,recover_done,recover,1777507328,2026-04-30T00:02:08Z,128,8,8,123,101,recover-orphans\n"
        "h6b2_fixture,worker_ready_after_recovery,restart,1777507330,2026-04-30T00:02:10Z,130,2,10,456,101,READY\n",
        encoding="utf-8",
    )
    return run_dir


def write_three_fault_pool_timeseries_fixture(run_dir: pathlib.Path) -> None:
    (run_dir / "pool_timeseries.csv").write_text(
        "sample_epoch,sample_utc,sample_rc,shm_name,state,state_code,ring_has_data,total_pages,used_pages,free_pages,dirty_pages,pinned_pages,dirty_orphan_files,backpressure_gate_state,backpressure_gate_state_code,backpressure_high_pages,backpressure_low_pages,sample_error,abnormal_state,anomaly\n"
        "1777517940,2026-04-30T02:59:00Z,0,tachyon,READY,3,1,255,7,248,3,0,0,OPEN,1,216,178,0,0,none\n"
        "1777518000,2026-04-30T03:00:00Z,0,tachyon,READY,3,1,255,9,246,4,0,0,OPEN,1,216,178,0,0,none\n"
        "1777518090,2026-04-30T03:01:30Z,0,tachyon,READY,3,1,255,8,247,3,0,0,OPEN,1,216,178,0,0,none\n"
        "1777528740,2026-04-30T05:59:00Z,0,tachyon,READY,3,1,255,7,248,3,0,0,OPEN,1,216,178,0,0,none\n"
        "1777528800,2026-04-30T06:00:00Z,0,tachyon,READY,3,1,255,9,246,4,0,0,OPEN,1,216,178,0,0,none\n"
        "1777528890,2026-04-30T06:01:30Z,0,tachyon,READY,3,1,255,8,247,3,0,0,OPEN,1,216,178,0,0,none\n"
        "1777539540,2026-04-30T08:59:00Z,0,tachyon,READY,3,1,255,7,248,3,0,0,OPEN,1,216,178,0,0,none\n"
        "1777539600,2026-04-30T09:00:00Z,0,tachyon,READY,3,1,255,9,246,4,0,0,OPEN,1,216,178,0,0,none\n"
        "1777539690,2026-04-30T09:01:30Z,0,tachyon,READY,3,1,255,8,247,3,0,0,OPEN,1,216,178,0,0,none\n",
        encoding="utf-8",
    )


class PaperSupplementBundleFigureTest(unittest.TestCase):
    def test_default_thesis_dir_uses_repeat30_w2_dropcache_macro_suite(self) -> None:
        self.assertEqual(bundle.DEFAULT_THESIS_DIR.name, "paper_t3_thesis_r30_w2_dropcache_20260429_perf_r2")

    def test_default_x8_dir_uses_20260429_perf_sweep(self) -> None:
        self.assertEqual(bundle.DEFAULT_X8_JOINT_SWEEP_DIR.name, "paper_x8_joint_sweep_20260429_perf")

    def test_residual_breakdown_uses_dedicated_completion_evidence_dir(self) -> None:
        self.assertEqual(
            bundle.DEFAULT_COMPLETION_EVIDENCE_DIR.name,
            "paper_t3_completion_evidence_20260429_perf",
        )
        self.assertNotEqual(bundle.DEFAULT_COMPLETION_EVIDENCE_DIR, bundle.DEFAULT_THESIS_DIR)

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

    def test_display_figure_filter_keeps_explicit_f26_evidence_without_readding_low_value_auxiliary_figures(self) -> None:
        paths = bundle.filter_display_figure_paths(
            [
                "figures/f1_system_architecture.svg",
                "figures/f26_single_run_longrun_recovery.svg",
                "figures/f4_rt_gate_closure.svg",
            ]
        )

        self.assertEqual(
            paths,
            [
                "figures/f1_system_architecture.svg",
                "figures/f26_single_run_longrun_recovery.svg",
            ],
        )

    def test_single_run_recovery_dir_requires_explicit_source(self) -> None:
        with mock.patch.dict("os.environ", {"H6B2_LONGRUN_RECOVERY_RUN_DIR": ""}, clear=False):
            self.assertIsNone(bundle.resolve_single_run_longrun_recovery_dir(None))

    def test_single_run_recovery_missing_evidence_writes_diagnostic_without_svg(self) -> None:
        with tempfile.TemporaryDirectory(dir="/var/tmp") as tmp:
            root = pathlib.Path(tmp)
            run_dir = write_single_run_recovery_fixture(root, valid=False)
            output_dir = root / "bundle"

            produced = bundle.generate_f26_single_run_longrun_recovery(output_dir, run_dir)

            missing_path = output_dir / "data/F26_single_run_longrun_recovery_missing.csv"
            self.assertEqual(produced, [])
            self.assertTrue(missing_path.is_file())
            self.assertFalse((output_dir / "figures/f26_single_run_longrun_recovery.svg").exists())
            reasons = missing_path.read_text(encoding="utf-8")
            self.assertIn("H6B2_SINGLE_RUN_RECOVERY_EVIDENCE_OK", reasons)

    def test_single_run_recovery_valid_fixture_exports_csv_and_svg(self) -> None:
        with tempfile.TemporaryDirectory(dir="/var/tmp") as tmp:
            root = pathlib.Path(tmp)
            run_dir = write_single_run_recovery_fixture(root, valid=True)
            output_dir = root / "bundle"

            produced = bundle.generate_f26_single_run_longrun_recovery(output_dir, run_dir)

            self.assertEqual(produced, ["figures/f26_single_run_longrun_recovery.svg"])
            self.assertTrue((output_dir / "data/F26_single_run_longrun_recovery.csv").is_file())
            self.assertTrue((output_dir / "data/F26_single_run_longrun_recovery_timeline.csv").is_file())
            svg = (output_dir / "figures/f26_single_run_longrun_recovery.svg").read_text(encoding="utf-8")
            self.assertIn("12 小时", svg)
            self.assertIn("故障", svg)
            self.assertIn("最大恢复耗时", svg)
            self.assertNotIn("worker PID 123 -&gt; 456", svg)
            self.assertNotIn("owner session retained=101", svg)
            self.assertIn("页池容量", svg)
            self.assertNotIn("故障前窗口 OK", svg)

    def test_single_run_recovery_explicit_evidence_figure_is_not_auxiliary_gated(self) -> None:
        with tempfile.TemporaryDirectory(dir="/var/tmp") as tmp:
            root = pathlib.Path(tmp)
            run_dir = write_single_run_recovery_fixture(root, valid=True)
            output_dir = root / "bundle"

            produced = bundle.generate_f26_single_run_longrun_recovery(
                output_dir,
                run_dir,
                write_auxiliary_figures=False,
            )

            self.assertEqual(produced, ["figures/f26_single_run_longrun_recovery.svg"])
            self.assertTrue((output_dir / "figures/f26_single_run_longrun_recovery.svg").is_file())

    def test_single_run_recovery_exports_caption_explaining_frontend_backend_decoupling(self) -> None:
        with tempfile.TemporaryDirectory(dir="/var/tmp") as tmp:
            root = pathlib.Path(tmp)
            run_dir = write_single_run_recovery_fixture(root, valid=True)
            output_dir = root / "bundle"

            bundle.generate_f26_single_run_longrun_recovery(output_dir, run_dir)

            caption = (output_dir / "data/F26_single_run_longrun_recovery_caption.csv").read_text(encoding="utf-8")
            self.assertIn("后台进程终止", caption)
            self.assertIn("服务重新就绪", caption)
            self.assertIn("前后台解耦", caption)
            self.assertIn("共享内存页池", caption)
            self.assertIn("本地缓冲", caption)
            self.assertIn("重建可见清单", caption)
            self.assertIn("切换服务会话", caption)

    def test_single_run_recovery_svg_renders_multiple_fault_recovery_cycles(self) -> None:
        with tempfile.TemporaryDirectory(dir="/var/tmp") as tmp:
            root = pathlib.Path(tmp)
            run_dir = write_single_run_recovery_fixture(root, valid=True)
            decision_path = run_dir / "decision.out"
            decision_text = decision_path.read_text(encoding="utf-8")
            decision_text += "\n".join(
                [
                    "H6B2_FAULT_INJECT_AT_SECS=10800,21600,32400",
                    "H6B2_FAULT_INJECTION_COUNT=3",
                    "H6B2_FAULT_RECOVERY_COMPLETED_COUNT=3",
                    "H6B2_FAULT_RECOVERY_RECOVER_OK_COUNT=3",
                    "H6B2_FAULT_RECOVERY_WORKER_READY_COUNT=3",
                    "H6B2_FAULT_RECOVERY_TRIGGER_ELAPSED_SECS=10800,21600,32400",
                    "H6B2_FAULT_RECOVERY_DURATION_SECS=7,8,7",
                    "H6B2_FAULT_RECOVERY_TAKEOVER_WAIT_SECS=5,5,4",
                    "",
                ]
            )
            decision_path.write_text(decision_text, encoding="utf-8")
            (run_dir / "fault_recovery_timeline.csv").write_text(
                "run_id,event,phase,event_epoch,event_utc,elapsed_sec,duration_since_prev_sec,recovery_elapsed_sec,worker_pid,owner_session,detail\n"
                "h6b2_fixture,fault_inject_start,fault,1777518000,2026-04-30T03:00:00Z,10800,,0,123,101,kill_worker\n"
                "h6b2_fixture,recover_done,recover,1777518007,2026-04-30T03:00:07Z,10807,7,7,123,101,recover-orphans\n"
                "h6b2_fixture,worker_ready_after_recovery,restart,1777518009,2026-04-30T03:00:09Z,10809,2,9,456,101,READY\n"
                "h6b2_fixture,fault_inject_start,fault,1777528800,2026-04-30T06:00:00Z,21600,10791,0,456,101,kill_worker\n"
                "h6b2_fixture,recover_done,recover,1777528808,2026-04-30T06:00:08Z,21608,8,8,456,101,recover-orphans\n"
                "h6b2_fixture,worker_ready_after_recovery,restart,1777528810,2026-04-30T06:00:10Z,21610,2,10,789,101,READY\n"
                "h6b2_fixture,fault_inject_start,fault,1777539600,2026-04-30T09:00:00Z,32400,10790,0,789,101,kill_worker\n"
                "h6b2_fixture,recover_done,recover,1777539607,2026-04-30T09:00:07Z,32407,7,7,789,101,recover-orphans\n"
                "h6b2_fixture,worker_ready_after_recovery,restart,1777539609,2026-04-30T09:00:09Z,32409,2,9,987,101,READY\n",
                encoding="utf-8",
            )
            output_dir = root / "bundle"

            produced = bundle.generate_f26_single_run_longrun_recovery(output_dir, run_dir)

            self.assertEqual(produced, ["figures/f26_single_run_longrun_recovery.svg"])
            svg = (output_dir / "figures/f26_single_run_longrun_recovery.svg").read_text(encoding="utf-8")
            self.assertIn("故障注入 3 次", svg)
            self.assertIn("故障 3", svg)
            self.assertNotIn("恢复 #3", svg)
            self.assertEqual(svg.count('data-role="fault-marker-triangle"'), 3)
            self.assertNotIn("<circle ", svg)

    def test_single_run_recovery_resource_panel_shows_watermarks_without_gate_activity_panel(self) -> None:
        with tempfile.TemporaryDirectory(dir="/var/tmp") as tmp:
            root = pathlib.Path(tmp)
            run_dir = write_single_run_recovery_fixture(root, valid=True)
            output_dir = root / "bundle"

            bundle.generate_f26_single_run_longrun_recovery(output_dir, run_dir)

            svg = (output_dir / "figures/f26_single_run_longrun_recovery.svg").read_text(encoding="utf-8")
            self.assertIn("共享页池容量", svg)
            self.assertIn("高水位", svg)
            self.assertIn("低水位", svg)
            self.assertNotIn("背压活动", svg)
            self.assertNotIn("后台排空", svg)
            self.assertIn("故障恢复局部窗口", svg)

    def test_single_run_recovery_svg_uses_window_aggregation_with_raw_insets(self) -> None:
        with tempfile.TemporaryDirectory(dir="/var/tmp") as tmp:
            root = pathlib.Path(tmp)
            run_dir = write_single_run_recovery_fixture(root, valid=True)
            output_dir = root / "bundle"

            bundle.generate_f26_single_run_longrun_recovery(output_dir, run_dir)

            svg = (output_dir / "figures/f26_single_run_longrun_recovery.svg").read_text(encoding="utf-8")
            self.assertIn("60 秒滑动平均", svg)
            self.assertIn("60 秒最小-最大包络", svg)
            self.assertIn("吞吐量（MiB/秒）", svg)
            self.assertIn('data-role="raw-throughput-line"', svg)
            self.assertNotIn("60s activity rate", svg)
            self.assertIn("fill-opacity=", svg)
            self.assertLessEqual(svg.count("<circle "), 3)

    def test_single_run_recovery_capacity_panel_uses_observed_page_scale_not_watermark_scale(self) -> None:
        with tempfile.TemporaryDirectory(dir="/var/tmp") as tmp:
            root = pathlib.Path(tmp)
            run_dir = write_single_run_recovery_fixture(root, valid=True)
            (run_dir / "pool_timeseries.csv").write_text(
                "sample_epoch,sample_utc,sample_rc,shm_name,state,state_code,ring_has_data,total_pages,used_pages,free_pages,dirty_pages,pinned_pages,dirty_orphan_files,backpressure_gate_state,backpressure_gate_state_code,backpressure_high_pages,backpressure_low_pages,sample_error,abnormal_state,anomaly\n"
                "1777507200,2026-04-30T00:00:00Z,0,tachyon,READY,2,0,255,0,255,0,0,0,DISABLED,0,255,255,0,0,none\n"
                "1777507205,2026-04-30T00:00:05Z,0,tachyon,READY,2,1,255,8,247,3,0,0,OPEN,0,216,178,0,0,none\n"
                "1777507265,2026-04-30T00:01:05Z,0,tachyon,READY,2,1,255,8,247,4,0,0,OPEN,0,216,178,0,0,none\n"
                "1777550400,2026-04-30T12:00:00Z,0,tachyon,READY,2,1,255,8,247,2,0,0,OPEN,0,216,178,0,0,none\n",
                encoding="utf-8",
            )
            output_dir = root / "bundle"

            bundle.generate_f26_single_run_longrun_recovery(output_dir, run_dir)

            svg = (output_dir / "figures/f26_single_run_longrun_recovery.svg").read_text(encoding="utf-8")
            self.assertIn("页池容量，本地观测刻度", svg)
            self.assertIn('data-role="capacity-observed-summary"', svg)
            self.assertIn("均值 8.00 页", svg)
            self.assertIn("范围 8.00-8.00 页", svg)
            self.assertIn("水位线：低水位 178.0 / 高水位 216.0 页", svg)
            self.assertNotIn(">127.4</text>", svg)
            self.assertNotIn(">254.9</text>", svg)

    def test_single_run_recovery_svg_uses_global_local_recovery_inset_array(self) -> None:
        with tempfile.TemporaryDirectory(dir="/var/tmp") as tmp:
            root = pathlib.Path(tmp)
            run_dir = write_single_run_recovery_fixture(root, valid=True)
            decision_path = run_dir / "decision.out"
            decision_text = decision_path.read_text(encoding="utf-8")
            decision_text += "\n".join(
                [
                    "H6B2_FAULT_INJECT_AT_SECS=10800,21600,32400",
                    "H6B2_FAULT_INJECTION_COUNT=3",
                    "H6B2_FAULT_RECOVERY_DURATION_SECS=55,56,55",
                    "",
                ]
            )
            decision_path.write_text(decision_text, encoding="utf-8")
            (run_dir / "real_time_throughput.csv").write_text(
                "run_id,bucket_start_sec,bucket_end_sec,bucket_mid_sec,elapsed_hours,workload,completed_mib,throughput_mib_per_s,source_round,source_log\n"
                "h6b2_fixture,10740,10741,10740.5,2.983472,mixed,10,10,single_run,before_1\n"
                "h6b2_fixture,10800,10801,10800.5,3.000139,mixed,0,0,single_run,fault_1\n"
                "h6b2_fixture,10855,10856,10855.5,3.015417,mixed,10,10,single_run,after_1\n"
                "h6b2_fixture,21540,21541,21540.5,5.983472,mixed,10,10,single_run,before_2\n"
                "h6b2_fixture,21600,21601,21600.5,6.000139,mixed,0,0,single_run,fault_2\n"
                "h6b2_fixture,21656,21657,21656.5,6.015694,mixed,10,10,single_run,after_2\n"
                "h6b2_fixture,32340,32341,32340.5,8.983472,mixed,10,10,single_run,before_3\n"
                "h6b2_fixture,32400,32401,32400.5,9.000139,mixed,0,0,single_run,fault_3\n"
                "h6b2_fixture,32455,32456,32455.5,9.015417,mixed,10,10,single_run,after_3\n",
                encoding="utf-8",
            )
            (run_dir / "fault_recovery_timeline.csv").write_text(
                "run_id,event,phase,event_epoch,event_utc,elapsed_sec,duration_since_prev_sec,recovery_elapsed_sec,worker_pid,owner_session,detail\n"
                "h6b2_fixture,fault_inject_start,fault,1777518000,2026-04-30T03:00:00Z,10800,,0,123,101,kill_worker\n"
                "h6b2_fixture,recover_done,recover,1777518055,2026-04-30T03:00:55Z,10855,55,55,123,101,recover-orphans\n"
                "h6b2_fixture,worker_ready_after_recovery,restart,1777518056,2026-04-30T03:00:56Z,10856,1,56,456,101,READY\n"
                "h6b2_fixture,fault_inject_start,fault,1777528800,2026-04-30T06:00:00Z,21600,10744,0,456,101,kill_worker\n"
                "h6b2_fixture,recover_done,recover,1777528856,2026-04-30T06:00:56Z,21656,56,56,456,101,recover-orphans\n"
                "h6b2_fixture,worker_ready_after_recovery,restart,1777528857,2026-04-30T06:00:57Z,21657,1,57,789,101,READY\n"
                "h6b2_fixture,fault_inject_start,fault,1777539600,2026-04-30T09:00:00Z,32400,10743,0,789,101,kill_worker\n"
                "h6b2_fixture,recover_done,recover,1777539655,2026-04-30T09:00:55Z,32455,55,55,789,101,recover-orphans\n"
                "h6b2_fixture,worker_ready_after_recovery,restart,1777539656,2026-04-30T09:00:56Z,32456,1,56,987,101,READY\n",
                encoding="utf-8",
            )
            write_three_fault_pool_timeseries_fixture(run_dir)
            output_dir = root / "bundle"

            bundle.generate_f26_single_run_longrun_recovery(output_dir, run_dir)

            svg = (output_dir / "figures/f26_single_run_longrun_recovery.svg").read_text(encoding="utf-8")
            self.assertIn('data-role="global-throughput-panel"', svg)
            self.assertIn('data-role="global-capacity-panel"', svg)
            self.assertEqual(svg.count('data-role="recovery-inset"'), 3)
            self.assertEqual(svg.count("吞吐量（MiB/秒）"), 1)
            self.assertEqual(svg.count("服务重新就绪"), 3)
            self.assertEqual(svg.count('data-role="worker-ready-line"'), 3)
            self.assertNotIn(">恢复</text>", svg)
            self.assertIn("-10 秒", svg)
            self.assertIn("+80 秒", svg)
            self.assertNotIn("-60 秒", svg)
            self.assertNotIn("+90 秒", svg)
            self.assertIn("相对时间（秒）", svg)
            self.assertIn('data-role="fault-marker-triangle"', svg)
            self.assertNotIn("后台活动", svg)
            self.assertNotIn("READY #", svg)
            self.assertNotIn("恢复完成", svg)

    def test_single_run_recovery_svg_uses_chinese_labels_and_nonduplicated_inset_axis_labels(self) -> None:
        with tempfile.TemporaryDirectory(dir="/var/tmp") as tmp:
            root = pathlib.Path(tmp)
            run_dir = write_single_run_recovery_fixture(root, valid=True)
            decision_path = run_dir / "decision.out"
            decision_text = decision_path.read_text(encoding="utf-8")
            decision_text += "\n".join(
                [
                    "H6B2_FAULT_INJECT_AT_SECS=10800,21600,32400",
                    "H6B2_FAULT_INJECTION_COUNT=3",
                    "H6B2_FAULT_RECOVERY_DURATION_SECS=55,56,55",
                    "",
                ]
            )
            decision_path.write_text(decision_text, encoding="utf-8")
            (run_dir / "fault_recovery_timeline.csv").write_text(
                "run_id,event,phase,event_epoch,event_utc,elapsed_sec,duration_since_prev_sec,recovery_elapsed_sec,worker_pid,owner_session,detail\n"
                "h6b2_fixture,fault_inject_start,fault,1777518000,2026-04-30T03:00:00Z,10800,,0,123,101,kill_worker\n"
                "h6b2_fixture,recover_done,recover,1777518055,2026-04-30T03:00:55Z,10855,55,55,123,101,recover-orphans\n"
                "h6b2_fixture,worker_ready_after_recovery,restart,1777518056,2026-04-30T03:00:56Z,10856,1,56,456,101,READY\n"
                "h6b2_fixture,fault_inject_start,fault,1777528800,2026-04-30T06:00:00Z,21600,10744,0,456,101,kill_worker\n"
                "h6b2_fixture,recover_done,recover,1777528856,2026-04-30T06:00:56Z,21656,56,56,456,101,recover-orphans\n"
                "h6b2_fixture,worker_ready_after_recovery,restart,1777528857,2026-04-30T06:00:57Z,21657,1,57,789,101,READY\n"
                "h6b2_fixture,fault_inject_start,fault,1777539600,2026-04-30T09:00:00Z,32400,10743,0,789,101,kill_worker\n"
                "h6b2_fixture,recover_done,recover,1777539655,2026-04-30T09:00:55Z,32455,55,55,789,101,recover-orphans\n"
                "h6b2_fixture,worker_ready_after_recovery,restart,1777539656,2026-04-30T09:00:56Z,32456,1,56,987,101,READY\n",
                encoding="utf-8",
            )
            write_three_fault_pool_timeseries_fixture(run_dir)
            output_dir = root / "bundle"

            bundle.generate_f26_single_run_longrun_recovery(output_dir, run_dir)

            svg = (output_dir / "figures/f26_single_run_longrun_recovery.svg").read_text(encoding="utf-8")
            self.assertIn("吞吐趋势", svg)
            self.assertIn("页池容量", svg)
            self.assertIn("吞吐量（MiB/秒）", svg)
            self.assertIn("已用容量（页）", svg)
            self.assertIn("相对时间（秒）", svg)
            self.assertEqual(svg.count('data-role="raw-capacity-line"'), 3)
            self.assertIn("-10 秒", svg)
            self.assertIn("0 秒", svg)
            self.assertIn("+80 秒", svg)
            self.assertNotIn("-60 秒", svg)
            self.assertNotIn("+90 秒", svg)
            self.assertEqual(svg.count("吞吐量（MiB/秒）"), 1)
            self.assertEqual(svg.count("已用容量（页）"), 1)
            self.assertNotIn("raw 1s throughput", svg)
            self.assertNotIn("Time Window (s)", svg)
            self.assertNotIn("Event Rate", svg)
            self.assertNotIn("Page Pool Capacity", svg)
            self.assertNotIn("Used Capacity", svg)
            self.assertNotIn("Relative Time", svg)
            self.assertNotIn("Fault", svg)
            self.assertNotIn("Recovered", svg)
            self.assertNotIn("Window ", svg)
            self.assertNotIn("moving average", svg)
            self.assertNotIn("min-max envelope", svg)
            self.assertNotIn("Watermarks", svg)
            self.assertNotIn("MiB/s", svg)
            self.assertNotIn(">throughput<", svg)
            self.assertNotIn(">used_pages<", svg)

    def test_single_run_recovery_inset_marks_worker_kill_and_ready_not_recover_done(self) -> None:
        with tempfile.TemporaryDirectory(dir="/var/tmp") as tmp:
            root = pathlib.Path(tmp)
            run_dir = write_single_run_recovery_fixture(root, valid=True)
            decision_path = run_dir / "decision.out"
            decision_text = decision_path.read_text(encoding="utf-8")
            decision_text += "\n".join(
                [
                    "H6B2_FAULT_INJECT_AT_SECS=10800,21600,32400",
                    "H6B2_FAULT_INJECTION_COUNT=3",
                    "H6B2_FAULT_RECOVERY_DURATION_SECS=55,56,55",
                    "",
                ]
            )
            decision_path.write_text(decision_text, encoding="utf-8")
            (run_dir / "fault_recovery_timeline.csv").write_text(
                "run_id,event,phase,event_epoch,event_utc,elapsed_sec,duration_since_prev_sec,recovery_elapsed_sec,worker_pid,owner_session,detail\n"
                "h6b2_fixture,fault_inject_start,fault,1777518000,2026-04-30T03:00:00Z,10800,,0,123,101,kill_worker\n"
                "h6b2_fixture,recover_done,recover,1777518049,2026-04-30T03:00:49Z,10849,49,49,123,101,recover-orphans\n"
                "h6b2_fixture,worker_ready_after_recovery,restart,1777518055,2026-04-30T03:00:55Z,10855,6,55,456,101,READY\n"
                "h6b2_fixture,fault_inject_start,fault,1777528800,2026-04-30T06:00:00Z,21600,10745,0,456,101,kill_worker\n"
                "h6b2_fixture,recover_done,recover,1777528849,2026-04-30T06:00:49Z,21649,49,49,456,101,recover-orphans\n"
                "h6b2_fixture,worker_ready_after_recovery,restart,1777528856,2026-04-30T06:00:56Z,21656,7,56,789,101,READY\n"
                "h6b2_fixture,fault_inject_start,fault,1777539600,2026-04-30T09:00:00Z,32400,10744,0,789,101,kill_worker\n"
                "h6b2_fixture,recover_done,recover,1777539648,2026-04-30T09:00:48Z,32448,48,48,789,101,recover-orphans\n"
                "h6b2_fixture,worker_ready_after_recovery,restart,1777539655,2026-04-30T09:00:55Z,32455,7,55,987,101,READY\n",
                encoding="utf-8",
            )
            write_three_fault_pool_timeseries_fixture(run_dir)
            output_dir = root / "bundle"

            bundle.generate_f26_single_run_longrun_recovery(output_dir, run_dir)

            svg = (output_dir / "figures/f26_single_run_longrun_recovery.svg").read_text(encoding="utf-8")
            self.assertIn("后台进程终止", svg)
            self.assertEqual(svg.count("服务重新就绪"), 3)
            self.assertNotIn("recover-orphans", svg)
            self.assertNotIn(">恢复</text>", svg)
            self.assertIn("-10 秒", svg)
            self.assertIn("+80 秒", svg)
            self.assertNotIn("-60 秒", svg)
            self.assertNotIn("+90 秒", svg)

    def test_single_run_recovery_12h_svg_uses_monochrome_academic_layout(self) -> None:
        with tempfile.TemporaryDirectory(dir="/var/tmp") as tmp:
            root = pathlib.Path(tmp)
            run_dir = write_single_run_recovery_fixture(root, valid=True)
            decision_path = run_dir / "decision.out"
            decision_text = decision_path.read_text(encoding="utf-8")
            decision_text += "\n".join(
                [
                    "H6B2_FAULT_INJECT_AT_SECS=10800,21600,32400",
                    "H6B2_FAULT_INJECTION_COUNT=3",
                    "H6B2_FAULT_RECOVERY_DURATION_SECS=55,56,55",
                    "",
                ]
            )
            decision_path.write_text(decision_text, encoding="utf-8")
            (run_dir / "fault_recovery_timeline.csv").write_text(
                "run_id,event,phase,event_epoch,event_utc,elapsed_sec,duration_since_prev_sec,recovery_elapsed_sec,worker_pid,owner_session,detail\n"
                "h6b2_fixture,fault_inject_start,fault,1777518000,2026-04-30T03:00:00Z,10800,,0,123,101,kill_worker\n"
                "h6b2_fixture,recover_done,recover,1777518055,2026-04-30T03:00:55Z,10855,55,55,123,101,recover-orphans\n"
                "h6b2_fixture,worker_ready_after_recovery,restart,1777518056,2026-04-30T03:00:56Z,10856,1,56,456,101,READY\n"
                "h6b2_fixture,fault_inject_start,fault,1777528800,2026-04-30T06:00:00Z,21600,10744,0,456,101,kill_worker\n"
                "h6b2_fixture,recover_done,recover,1777528856,2026-04-30T06:00:56Z,21656,56,56,456,101,recover-orphans\n"
                "h6b2_fixture,worker_ready_after_recovery,restart,1777528857,2026-04-30T06:00:57Z,21657,1,57,789,101,READY\n"
                "h6b2_fixture,fault_inject_start,fault,1777539600,2026-04-30T09:00:00Z,32400,10743,0,789,101,kill_worker\n"
                "h6b2_fixture,recover_done,recover,1777539655,2026-04-30T09:00:55Z,32455,55,55,789,101,recover-orphans\n"
                "h6b2_fixture,worker_ready_after_recovery,restart,1777539656,2026-04-30T09:00:56Z,32456,1,56,987,101,READY\n",
                encoding="utf-8",
            )
            output_dir = root / "bundle"

            bundle.generate_f26_single_run_longrun_recovery(output_dir, run_dir)

            svg = (output_dir / "figures/f26_single_run_longrun_recovery.svg").read_text(encoding="utf-8")
            self.assertIn("0 小时", svg)
            self.assertIn("2 小时", svg)
            self.assertIn("12 小时", svg)
            self.assertNotIn("10000", svg)
            self.assertNotIn("来源", svg)
            self.assertNotRegex(svg, r"#[0-9a-fA-F]{6}")
            self.assertIn('stroke-dasharray="7 5"', svg)
            self.assertEqual(svg.count("故障 1"), 1)
            self.assertEqual(svg.count("故障 2"), 1)
            self.assertEqual(svg.count("故障 3"), 1)
            self.assertNotIn("恢复 #", svg)
            self.assertIn("Times New Roman", svg)
            self.assertIn("SimSun", svg)
            self.assertIn('stroke-width="3.2"', svg)
            self.assertNotIn("High watermark", svg)
            self.assertNotIn("Low watermark", svg)
            self.assertIn("高水位", svg)
            self.assertIn("低水位", svg)
            self.assertLessEqual(svg.count("<circle "), 3)
            self.assertNotIn('y="78.0"', svg)
            self.assertIn('data-role="fault-label-bg"', svg)

    def test_single_run_recovery_12h_svg_trims_outer_canvas_whitespace(self) -> None:
        with tempfile.TemporaryDirectory(dir="/var/tmp") as tmp:
            root = pathlib.Path(tmp)
            run_dir = write_single_run_recovery_fixture(root, valid=True)
            output_dir = root / "bundle"

            bundle.generate_f26_single_run_longrun_recovery(output_dir, run_dir)

            svg = (output_dir / "figures/f26_single_run_longrun_recovery.svg").read_text(encoding="utf-8")
            svg_open = re.search(r'<svg [^>]*width="(?P<width>[0-9]+)" height="(?P<height>[0-9]+)"', svg)
            self.assertIsNotNone(svg_open)
            width = int(svg_open.group("width"))
            height = int(svg_open.group("height"))
            title = re.search(r'单次连续长稳态与恢复</text>', svg)
            self.assertIsNotNone(title)
            title_tag = svg[svg.rfind("<text", 0, title.start()) : title.end()]
            title_y = float(re.search(r'y="([0-9.]+)"', title_tag).group(1))
            relative_time_label = re.search(r'相对时间（秒）</text>', svg)
            self.assertIsNotNone(relative_time_label)
            relative_time_tag = svg[svg.rfind("<text", 0, relative_time_label.start()) : relative_time_label.end()]
            relative_time_y = float(re.search(r'y="([0-9.]+)"', relative_time_tag).group(1))
            left_ticks = [float(value) for value in re.findall(r'<text x="([0-9.]+)" y="[0-9.]+" text-anchor="end"', svg)]
            right_labels = [float(value) for value in re.findall(r'<text x="([0-9.]+)" y="[0-9.]+"[^>]*>水位线：', svg)]

            self.assertLessEqual(title_y, 24.0)
            self.assertLessEqual(height - relative_time_y, 12.0)
            self.assertLessEqual(min(left_ticks), 52.0)
            self.assertTrue(all(x <= width - 4 for x in right_labels))

    def test_parse_args_accepts_single_run_recovery_dir(self) -> None:
        args = bundle.parse_args(["--single-run-longrun-recovery-dir", "/tmp/h6b2-run"])

        self.assertEqual(args.single_run_longrun_recovery_dir, pathlib.Path("/tmp/h6b2-run"))

    def test_parse_args_accepts_single_run_recovery_smoke_flag(self) -> None:
        args = bundle.parse_args(["--allow-single-run-recovery-smoke"])

        self.assertTrue(args.allow_single_run_recovery_smoke)

    def test_remove_excluded_figures_keeps_auxiliary_figures_when_requested(self) -> None:
        with tempfile.TemporaryDirectory(dir="/var/tmp") as tmp:
            root = pathlib.Path(tmp)
            aux_path = root / "figures/f26_single_run_longrun_recovery.svg"
            excluded_path = root / "figures/f26_applicability_map.svg"
            aux_path.parent.mkdir(parents=True)
            aux_path.write_text("<svg></svg>\n", encoding="utf-8")
            excluded_path.write_text("<svg></svg>\n", encoding="utf-8")

            bundle.remove_excluded_paper_figures(root, keep_auxiliary_figures=True)

            self.assertTrue(aux_path.is_file())
            self.assertFalse(excluded_path.exists())

    def test_single_run_recovery_smoke_uses_actual_window_in_svg(self) -> None:
        with tempfile.TemporaryDirectory(dir="/var/tmp") as tmp:
            root = pathlib.Path(tmp)
            run_dir = write_single_run_recovery_smoke_fixture(root)
            output_dir = root / "bundle"

            produced = bundle.generate_f26_single_run_longrun_recovery(output_dir, run_dir, allow_smoke=True)

            self.assertEqual(produced, ["figures/f26_single_run_longrun_recovery.svg"])
            svg = (output_dir / "figures/f26_single_run_longrun_recovery.svg").read_text(encoding="utf-8")
            self.assertIn("5.0 分钟验证窗口", svg)
            self.assertIn("5 分钟", svg)
            self.assertIn("0</text>", svg)
            self.assertNotIn("12 小时高压窗口", svg)

    def test_single_run_recovery_one_hour_target_keeps_30s_aggregation_when_samples_overshoot(self) -> None:
        with tempfile.TemporaryDirectory(dir="/var/tmp") as tmp:
            root = pathlib.Path(tmp)
            run_dir = write_single_run_recovery_fixture(root, valid=True)
            decision_path = run_dir / "decision.out"
            decision_text = decision_path.read_text(encoding="utf-8")
            decision_text = decision_text.replace("H6B2_TARGET_SEC=43200", "H6B2_TARGET_SEC=3600")
            decision_text = decision_text.replace("H6B2_FAULT_INJECT_AT_SEC=21600", "H6B2_FAULT_INJECT_AT_SEC=1800")
            decision_path.write_text(decision_text, encoding="utf-8")
            (run_dir / "real_time_throughput.csv").write_text(
                "run_id,bucket_start_sec,bucket_end_sec,bucket_mid_sec,elapsed_hours,workload,completed_mib,throughput_mib_per_s,source_round,source_log\n"
                "h6b2_fixture,0,1,0.5,0.000139,mixed,1,1,1,round_1.log\n"
                "h6b2_fixture,1800,1801,1800.5,0.500139,mixed,0,0,1,fault_window\n"
                "h6b2_fixture,3604,3605,3604.5,1.001250,mixed,1,1,1,round_1.log\n",
                encoding="utf-8",
            )
            (run_dir / "fault_recovery_timeline.csv").write_text(
                "run_id,event,phase,event_epoch,event_utc,elapsed_sec,duration_since_prev_sec,recovery_elapsed_sec,worker_pid,owner_session,detail\n"
                "h6b2_fixture,fault_inject_start,fault,1777509000,2026-04-30T00:30:00Z,1800,,0,123,101,kill_worker\n"
                "h6b2_fixture,recover_done,recover,1777509023,2026-04-30T00:30:23Z,1823,23,23,123,101,recover-orphans\n"
                "h6b2_fixture,worker_ready_after_recovery,restart,1777509023,2026-04-30T00:30:23Z,1823,0,23,456,101,READY\n",
                encoding="utf-8",
            )
            output_dir = root / "bundle"

            bundle.generate_f26_single_run_longrun_recovery(output_dir, run_dir, allow_smoke=True)

            svg = (output_dir / "figures/f26_single_run_longrun_recovery.svg").read_text(encoding="utf-8")
            self.assertIn("30 秒滑动平均", svg)
            self.assertNotIn("60 秒滑动平均", svg)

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

    def test_main_generation_does_not_write_non_main_svg_slots(self) -> None:
        with tempfile.TemporaryDirectory(dir="/var/tmp") as tmp:
            root = pathlib.Path(tmp)
            output_dir = root / "bundle"
            required_dirs = {
                "thesis": root / "thesis",
                "completion": root / "completion",
                "realworld": root / "realworld",
                "w4": root / "w4",
                "fluctuation": root / "fluctuation",
                "sweep": root / "sweep",
                "rt": root / "rt",
                "x8": root / "x8",
            }
            for path in required_dirs.values():
                path.mkdir(parents=True)

            original_write_text = bundle.write_text
            written_svgs = []

            def recording_write_text(path: pathlib.Path, text: str) -> None:
                if path.suffix == ".svg" and path.parent.name == "figures":
                    written_svgs.append(str(path.resolve().relative_to(output_dir.resolve())))
                original_write_text(path, text)

            def write_svgs(out_dir: pathlib.Path, relative_paths) -> list[str]:
                written = []
                for relative_path in relative_paths:
                    path = out_dir / relative_path
                    bundle.write_text(path, "<svg/>\n")
                    written.append(str(path))
                return written

            def f123_stub(out_dir: pathlib.Path, *, write_auxiliary_figures: bool = True) -> list[str]:
                paths = ["figures/f1_system_architecture.svg"]
                if write_auxiliary_figures:
                    paths.extend(["figures/f2_write_path_sequence.svg", "figures/f3_recovery_flow.svg"])
                return write_svgs(out_dir, paths)

            def f4_stub(out_dir: pathlib.Path, *_args, write_auxiliary_figures: bool = True) -> list[str]:
                paths = ["figures/f4_thesis_elapsed.svg"]
                if write_auxiliary_figures:
                    paths.extend(["figures/f4_realworld_throughput.svg", "figures/f4_realworld_sync_wait.svg"])
                return write_svgs(out_dir, paths)

            def chapter5_stub(out_dir: pathlib.Path, *_args, write_auxiliary_figures: bool = True, **_kwargs) -> list[str]:
                paths = ["figures/f4_api_k_vector.svg", "figures/f4_residual_breakdown.svg"]
                if write_auxiliary_figures:
                    paths.extend(["figures/f4_api_k_ecdf.svg", "figures/f4_api_call_vector.svg"])
                return write_svgs(out_dir, paths)

            def optional_extra_stub(relative_path: str):
                def _stub(
                    out_dir: pathlib.Path,
                    *_args,
                    write_auxiliary_figures: bool = True,
                    write_figures: bool = True,
                    write_figure: bool = True,
                    **_kwargs,
                ):
                    if not write_auxiliary_figures or not write_figures or not write_figure:
                        return []
                    return write_svgs(out_dir, [relative_path])
                return _stub

            def runtime_stub(out_dir: pathlib.Path, *, write_auxiliary_figures: bool = True):
                figure_paths = write_svgs(out_dir, ["figures/f14_runtime_overview.svg"]) if write_auxiliary_figures else []
                return {"figure_paths": figure_paths, "data_paths": [], "sources": {}}

            patches = [
                mock.patch.object(bundle, "parse_args", return_value=type("Args", (), {"output_dir": output_dir})()),
                mock.patch.object(bundle, "DEFAULT_THESIS_DIR", required_dirs["thesis"]),
                mock.patch.object(bundle, "DEFAULT_COMPLETION_EVIDENCE_DIR", required_dirs["completion"]),
                mock.patch.object(bundle, "DEFAULT_REALWORLD_DIR", required_dirs["realworld"]),
                mock.patch.object(bundle, "DEFAULT_W4_DIR", required_dirs["w4"]),
                mock.patch.object(bundle, "DEFAULT_F5_BACKEND_FLUCTUATION_DIR", required_dirs["fluctuation"]),
                mock.patch.object(bundle, "DEFAULT_F5_SWEEP_DIR", required_dirs["sweep"]),
                mock.patch.object(bundle, "DEFAULT_F4_RT_CLOSURE_RUN_DIR", required_dirs["rt"]),
                mock.patch.object(bundle, "DEFAULT_X8_JOINT_SWEEP_DIR", required_dirs["x8"]),
                mock.patch.object(bundle, "DEFAULT_RECOVERY_SMOKE_DIR", root / "missing_recovery"),
                mock.patch.object(bundle, "DEFAULT_KE6_DIR", root / "missing_ke6"),
                mock.patch.object(bundle, "DEFAULT_F5_STAGE_LENGTH_RUNS", ()),
                mock.patch.object(bundle, "DEFAULT_F5_SYNC_FREQUENCY_RUNS", ()),
                mock.patch.object(bundle, "write_text", side_effect=recording_write_text),
                mock.patch.object(bundle, "archived_supplement_bundle_path", return_value=None),
                mock.patch.object(bundle, "archived_supplement_bundle_candidates", return_value=[]),
                mock.patch.object(bundle, "discover_child_dirs_with_file", return_value=[]),
                mock.patch.object(bundle, "collect_t1_rows", return_value=[]),
                mock.patch.object(bundle, "collect_t2_rows", return_value=[]),
                mock.patch.object(bundle, "build_t3_long_rows", return_value=[]),
                mock.patch.object(bundle, "build_t3_wide_rows", return_value=[]),
                mock.patch.object(bundle, "build_d2_rows", return_value=[]),
                mock.patch.object(bundle, "build_d2_effect_rows", return_value=[]),
                mock.patch.object(bundle, "build_w4_parameter_matrix_rows", return_value=[]),
                mock.patch.object(bundle, "build_t5_rows", return_value=[]),
                mock.patch.object(bundle, "build_t5_metadata", return_value={"completed": False, "workloads": []}),
                mock.patch.object(bundle, "build_t6_rows", return_value=[]),
                mock.patch.object(bundle, "build_data_indexes", return_value=None),
                mock.patch.object(bundle, "build_f5_index", return_value=[]),
                mock.patch.object(bundle, "write_figure_curation_decision", return_value=output_dir / "indexes/figure_curation_decision.csv"),
                mock.patch.object(bundle, "postprocess_bundle_svgs_for_print", return_value=None),
                mock.patch.object(bundle, "restore_t4_outputs_from_archive", return_value=[]),
                mock.patch.object(bundle, "restore_outputs_from_archives", return_value=[]),
                mock.patch.object(bundle, "generate_f123_sources", side_effect=f123_stub),
                mock.patch.object(bundle, "generate_f2_write_confirmation_lifecycle", side_effect=lambda out_dir: write_svgs(out_dir, ["figures/f2_write_confirmation_lifecycle.svg"])),
                mock.patch.object(bundle, "generate_f6_f13_sources", side_effect=optional_extra_stub("figures/f9_minimal_contract_layers.svg")),
                mock.patch.object(bundle, "generate_f4_figures", side_effect=f4_stub),
                mock.patch.object(bundle, "generate_chapter5_materials", side_effect=chapter5_stub),
                mock.patch.object(bundle, "generate_f4_rt_closure_figures", side_effect=optional_extra_stub("figures/f4_rt_gate_closure.svg")),
                mock.patch.object(bundle, "generate_f4_write_p95_from_current_data", side_effect=optional_extra_stub("figures/f4_realworld_write_p95.svg")),
                mock.patch.object(bundle, "write_f5_stage_length_summary", return_value=None),
                mock.patch.object(bundle, "write_f5_backend_fluctuation_summary", return_value=None),
                mock.patch.object(bundle, "write_f5_sync_frequency_summary", return_value=None),
                mock.patch.object(bundle, "generate_f5_figures", side_effect=optional_extra_stub("figures/f5_workingset_throughput.svg")),
                mock.patch.object(bundle, "generate_f5_backend_fluctuation_figures", side_effect=optional_extra_stub("figures/f5_backend_fluctuation_throughput.svg")),
                mock.patch.object(bundle, "generate_f5_sync_frequency_figures", side_effect=optional_extra_stub("figures/f5_sync_frequency_throughput.svg")),
                mock.patch.object(bundle, "generate_f23_workingset_offset_heatmap", side_effect=optional_extra_stub("figures/f23_workingset_offset_heatmap.svg")),
                mock.patch.object(bundle, "generate_x8_joint_sweep_heatmap", side_effect=optional_extra_stub("figures/x8_workingset_sync_heatmap.svg")),
                mock.patch.object(bundle, "generate_f6_boundary_decoupling_figure", side_effect=lambda out_dir: write_svgs(out_dir, ["figures/f6_boundary_decoupling.svg"])),
                mock.patch.object(bundle, "generate_f15_frontend_resource_figure", side_effect=optional_extra_stub("figures/f15_frontend_resource_evolution.svg")),
                mock.patch.object(bundle, "generate_f16_backend_writeback_figure", side_effect=optional_extra_stub("figures/f16_backend_writeback_evolution.svg")),
                mock.patch.object(bundle, "generate_f22_ablation_contribution_figure", side_effect=optional_extra_stub("figures/f22_ablation_contribution.svg")),
                mock.patch.object(bundle, "generate_runtime_figure_artifacts", side_effect=runtime_stub),
                mock.patch.object(bundle, "generate_f26_applicability_map", side_effect=optional_extra_stub("figures/f26_applicability_map.svg")),
                mock.patch.object(bundle, "generate_x5_ke6_fault_heatmap", side_effect=optional_extra_stub("figures/x5_ke6_fault_heatmap.svg")),
                mock.patch.object(bundle, "generate_w4_parameter_matrix_figure", side_effect=optional_extra_stub("figures/w4_parameter_matrix.svg")),
            ]

            with contextlib.ExitStack() as stack:
                for patcher in patches:
                    stack.enter_context(patcher)
                bundle.main()

        self.assertEqual(sorted(set(written_svgs)), sorted(bundle.MAIN_PAPER_FIGURES))

    def test_paper_figure_source_provenance_flags_unoptimized_benchmark_runs(self) -> None:
        with tempfile.TemporaryDirectory(dir="/var/tmp") as tmp:
            root = pathlib.Path(tmp)
            run_dir = root / "thesis"
            run_dir.mkdir()
            (run_dir / "env_summary.json").write_text(
                '{"bench_entry":"/repo/build/tests/thesis_io_workload","bench_build_type":""}\n',
                encoding="utf-8",
            )

            rows = bundle.paper_figure_source_provenance_rows(
                thesis_dir=run_dir,
                completion_evidence_dir=run_dir,
            )
            by_figure = {row[0]: row for row in rows}

        self.assertEqual(by_figure["figures/f4_thesis_elapsed.svg"][3], "")
        self.assertEqual(by_figure["figures/f4_thesis_elapsed.svg"][4], "unoptimized_or_unknown_build")
        self.assertEqual(by_figure["figures/f4_residual_breakdown.svg"][4], "unoptimized_or_unknown_build")

    def test_paper_figure_source_provenance_records_residual_completion_evidence_source(self) -> None:
        with tempfile.TemporaryDirectory(dir="/var/tmp") as tmp:
            root = pathlib.Path(tmp)
            thesis_dir = root / "thesis"
            completion_dir = root / "completion"
            thesis_dir.mkdir()
            completion_dir.mkdir()
            (thesis_dir / "env_summary.json").write_text(
                '{"bench_entry":"/repo/build-perf-relwithdebinfo/tests/thesis_io_workload","bench_build_type":"RelWithDebInfo"}\n',
                encoding="utf-8",
            )
            (completion_dir / "env_summary.json").write_text(
                '{"bench_entry":"/repo/build-perf-relwithdebinfo/tests/thesis_io_workload","bench_build_type":"RelWithDebInfo"}\n',
                encoding="utf-8",
            )

            rows = bundle.paper_figure_source_provenance_rows(
                thesis_dir=thesis_dir,
                completion_evidence_dir=completion_dir,
            )
            by_figure = {row[0]: row for row in rows}

        self.assertEqual(by_figure["figures/f4_thesis_elapsed.svg"][1], bundle.relpath(thesis_dir))
        self.assertEqual(by_figure["figures/f4_residual_breakdown.svg"][1], bundle.relpath(completion_dir))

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

    def test_residual_breakdown_value_labels_have_white_backing_boxes(self) -> None:
        rows = [
            (
                "thesis:sequential",
                "tachyon",
                "10",
                "0.001",
                "0.001",
                "0.025",
                "0.002",
                "0",
                "0.030",
                "0.055",
                "0.025",
                "0.056",
                "0.026",
                "1",
                "0",
                "1",
            ),
        ]

        rendered = bundle.svg_residual_breakdown_figure(rows)

        self.assertRegex(rendered, r'<rect\b[^>]*data-label-box="stage_wait"[^>]*fill="#ffffff"[^>]*stroke="#111111"')
        self.assertRegex(rendered, r'<rect\b[^>]*data-label-box="object_done"[^>]*fill="#ffffff"[^>]*stroke="#111111"')

    def test_residual_breakdown_tiny_foreground_segments_get_external_value_labels(self) -> None:
        rows = [
            (
                "thesis:random64k",
                "tachyon",
                "10",
                "0.0002",
                "0.0001",
                "0.020",
                "0.002",
                "0",
                "0.030",
                "0.055",
                "0.025",
                "0.056",
                "0.026",
                "1",
                "0",
                "1",
            ),
        ]

        rendered = bundle.svg_residual_breakdown_figure(rows)

        self.assertRegex(rendered, r'<rect\b[^>]*data-label-box="foreground"[^>]*fill="#ffffff"[^>]*stroke="#111111"')
        self.assertRegex(rendered, r'<text\b[^>]*data-label="foreground"[^>]*>0\.0003<')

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
        self.assertNotIn("只", rendered)
        for source_title in ("写路径时序图", "阶段同步型工作负载时间线图", "确认边界推进图", "恢复流程图", "最小语义契约层级图", "状态转移图"):
            self.assertNotIn(source_title, rendered)

    def test_elapsed_dot_chart_uses_distinct_print_shapes_and_shared_first_four_axis(self) -> None:
        values_by_group = {
            "sequential": {
                "native_posix": 1.0,
                "shm_only": 2.0,
                "tachyon": 4.0,
            },
            "random64k": {
                "native_posix": 1.5,
                "shm_only": 3.0,
                "tachyon": 6.0,
            },
            "mixed": {
                "native_posix": 2.0,
                "shm_only": 4.0,
                "tachyon": 8.0,
            },
            "w2_small_random_seek": {
                "native_posix": 2.5,
                "shm_only": 5.0,
                "tachyon": 10.0,
            },
            "w3_cfitsio_trace": {
                "native_posix": 0.1,
                "shm_only": 0.2,
                "tachyon": 0.3,
            },
        }

        rendered = bundle.svg_elapsed_dot_chart_for_test(
            ["sequential", "random64k", "mixed", "w2_small_random_seek", "w3_cfitsio_trace"],
            ["native_posix", "shm_only", "tachyon"],
            values_by_group,
        )

        self.assertIn('data-marker="native_posix"', rendered)
        self.assertIn('data-marker="shm_only"', rendered)
        self.assertIn('data-marker="tachyon"', rendered)
        self.assertIn('data-axis-max="顺序大文件"', rendered)
        self.assertEqual(len(re.findall(r'<text\b[^>]*data-axis-max="[^"]+"[^>]*>上限 10\.00 s<', rendered)), 4)
        self.assertIn(">上限 0.30 s<", rendered)
        self.assertNotRegex(rendered, r'data-marker="tachyon"[^>]*(?:cx|x)="930\.0"')
        self.assertNotIn("只", rendered)

    def test_elapsed_dot_chart_places_right_edge_value_label_next_to_marker(self) -> None:
        rendered = bundle.svg_elapsed_dot_chart_for_test(
            ["w3_cfitsio_trace"],
            ["native_posix", "shm_only", "tachyon"],
            {
                "w3_cfitsio_trace": {
                    "native_posix": 0.10,
                    "shm_only": 0.20,
                    "tachyon": 0.30,
                },
            },
        )

        match = re.search(
            r'<polygon data-marker="tachyon" points="(?P<points>[^"]+)"[^>]*/>\n'
            r'<text x="(?P<label_x>[0-9.]+)" y="(?P<label_y>[0-9.]+)"[^>]*>0\.30 s</text>',
            rendered,
        )
        self.assertIsNotNone(match)
        assert match is not None
        marker_ys = [float(pair.split(",")[1]) for pair in match.group("points").split()]
        marker_xs = [float(pair.split(",")[0]) for pair in match.group("points").split()]
        marker_center_y = (min(marker_ys) + max(marker_ys)) / 2.0
        marker_left = min(marker_xs)
        label_x = float(match.group("label_x"))
        label_y = float(match.group("label_y"))

        self.assertLessEqual(label_x, marker_left - 6.0)
        self.assertAlmostEqual(label_y, marker_center_y + 4.0, places=1)

    def test_elapsed_dot_chart_avoids_axis_max_label_overlap_on_cfitsio_right_edge_marker(self) -> None:
        rendered = bundle.svg_elapsed_dot_chart_for_test(
            ["w3_cfitsio_trace"],
            ["native_posix", "shm_only", "tachyon"],
            {
                "w3_cfitsio_trace": {
                    "native_posix": 0.10,
                    "shm_only": 0.20,
                    "tachyon": 0.30,
                },
            },
        )

        axis_match = re.search(
            r'<text data-axis-max="CFITSIO 轨迹重放" x="(?P<x>[0-9.]+)" y="(?P<y>[0-9.]+)" '
            r'text-anchor="(?P<anchor>[^"]+)"[^>]*>上限 0\.30 s</text>',
            rendered,
        )
        marker_match = re.search(
            r'<polygon data-marker="tachyon" points="(?P<points>[^"]+)"[^>]*/>',
            rendered[axis_match.end():] if axis_match is not None else "",
        )
        self.assertIsNotNone(axis_match)
        self.assertIsNotNone(marker_match)
        assert axis_match is not None
        assert marker_match is not None
        marker_xs = [float(pair.split(",")[0]) for pair in marker_match.group("points").split()]
        marker_ys = [float(pair.split(",")[1]) for pair in marker_match.group("points").split()]
        axis_x = float(axis_match.group("x"))
        axis_y = float(axis_match.group("y"))

        self.assertEqual(axis_match.group("anchor"), "start")
        self.assertGreaterEqual(axis_x, max(marker_xs) + 4.0)
        self.assertLessEqual(axis_y, min(marker_ys) - 2.0)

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

    def test_boundary_decoupling_black_bars_use_visible_white_value_labels(self) -> None:
        decoupling_rows = [
            ("moderate", 3, 3, 28.0, 1.0, 300.0, 5.0, 3, 280.0, 4.0, 250.0),
        ]
        x8_rows = [
            {"working_set_mib": "8", "fsync_interval_ops": "0", "throughput_mib_per_s": "100", "sync_wait_seconds": "0.1"},
        ]

        rendered = bundle.svg_f6_boundary_decoupling_figure(decoupling_rows, x8_rows)

        self.assertIn('id="f6-remote-hatch"', rendered)
        self.assertIn('id="f6-effective-fill"', rendered)
        self.assertRegex(rendered, r'<text\b[^>]*data-series="local-release"[^>]*data-print-fill="white"[^>]*fill="#ffffff"[^>]*>280\.0<')
        self.assertRegex(rendered, r'<text\b[^>]*data-series="remote-upload"[^>]*fill="#000000"[^>]*>28\.00<')
        postprocessed = bundle.postprocess_svg_for_print(rendered)
        self.assertRegex(postprocessed, r'<text\b[^>]*data-series="local-release"[^>]*fill="#ffffff"[^>]*>280\.0<')
        self.assertNotIn("rgb(", postprocessed)

    def test_boundary_decoupling_region_labels_have_white_backing_boxes(self) -> None:
        decoupling_rows = [
            ("moderate", 3, 3, 28.0, 1.0, 300.0, 5.0, 3, 280.0, 4.0, 250.0),
        ]
        x8_rows = [
            {"working_set_mib": "8", "fsync_interval_ops": "0", "throughput_mib_per_s": "100", "sync_wait_seconds": "0.1"},
            {"working_set_mib": "8", "fsync_interval_ops": "1", "throughput_mib_per_s": "2", "sync_wait_seconds": "20"},
        ]

        rendered = bundle.svg_f6_boundary_decoupling_figure(decoupling_rows, x8_rows)

        self.assertRegex(rendered, r'<rect\b[^>]*data-region-label-box="effective"[^>]*fill="#ffffff"[^>]*stroke="#111111"')
        self.assertRegex(rendered, r'<rect\b[^>]*data-region-label-box="failed"[^>]*fill="#ffffff"[^>]*stroke="#111111"')
        self.assertRegex(rendered, r'<text\b[^>]*data-region-label="effective"[^>]*fill="#111111"[^>]*>有效区<')
        self.assertRegex(rendered, r'<text\b[^>]*data-region-label="failed"[^>]*fill="#111111"[^>]*>失效区<')

    def test_boundary_decoupling_uses_readable_font_sizes_and_bottom_spacing(self) -> None:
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

        font_sizes = [float(value) for value in re.findall(r'font-size="([0-9.]+)"', rendered)]
        self.assertTrue(font_sizes)
        self.assertGreaterEqual(min(font_sizes), 14.0)
        self.assertRegex(rendered, r'<text\b[^>]*>同步间隔 \(每 N 次操作\)</text>')
        tick_match = re.search(r'<text x="[0-9.]+" y="(?P<y>[0-9.]+)" text-anchor="middle" font-size="[0-9.]+"[^>]*>0</text>', rendered)
        axis_match = re.search(r'<text x="[0-9.]+" y="(?P<y>[0-9.]+)" text-anchor="middle" font-size="[0-9.]+"[^>]*>同步间隔 \(每 N 次操作\)</text>', rendered)
        note_match = re.search(r'<text x="[0-9.]+" y="(?P<y>[0-9.]+)" font-size="[0-9.]+"[^>]*>有效区=高吞吐且低同步等待；失效区=低吞吐且高同步等待。</text>', rendered)
        self.assertIsNotNone(tick_match)
        self.assertIsNotNone(axis_match)
        self.assertIsNotNone(note_match)
        assert tick_match is not None
        assert axis_match is not None
        assert note_match is not None
        self.assertGreaterEqual(float(axis_match.group("y")) - float(tick_match.group("y")), 32.0)
        self.assertGreaterEqual(float(note_match.group("y")) - float(axis_match.group("y")), 42.0)
        value_box_heights = [
            float(value)
            for value in re.findall(r'<rect\b[^>]*data-value-label-box="f6-boundary"[^>]* height="([0-9.]+)"', rendered)
        ]
        region_box_heights = [
            float(value)
            for value in re.findall(r'<rect\b[^>]*data-region-label-box="(?:effective|failed)"[^>]* height="([0-9.]+)"', rendered)
        ]
        self.assertTrue(value_box_heights)
        self.assertTrue(region_box_heights)
        self.assertGreaterEqual(min(value_box_heights), 30.0)
        self.assertGreaterEqual(min(region_box_heights), 32.0)

    def test_postprocess_preserves_explicit_white_print_text(self) -> None:
        rendered = bundle.postprocess_svg_for_print(
            '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="50">'
            '<rect width="100%" height="100%" fill="#ffffff"/>'
            '<rect x="10" y="10" width="80" height="20" fill="#111111" stroke="#111111"/>'
            '<text data-print-fill="white" x="50" y="25" fill="#ffffff">42</text>'
            '</svg>'
        )

        self.assertRegex(rendered, r'<text\b[^>]*data-print-fill="white"[^>]*fill="#ffffff"[^>]*>42<')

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
                    "figures/f26_single_run_longrun_recovery.svg",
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
        self.assertIn("正文 Figure Slots 的 6 张 SVG", readme)
        self.assertIn("显式长稳态恢复证据图", readme)
        self.assertIn("附录、面板源和低信息图只保留数据表与索引", readme)
        self.assertIn("figures/f1_system_architecture.svg", readme)
        self.assertIn("figures/f26_single_run_longrun_recovery.svg", readme)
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
