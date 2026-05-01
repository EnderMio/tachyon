#!/usr/bin/env python3
from __future__ import annotations

import pathlib
import subprocess
import unittest


SCRIPT_PATH = pathlib.Path(__file__).resolve().parent / "run_h6b2_10h_window.sh"


class H6B2LongrunRecoveryContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.script = SCRIPT_PATH.read_text(encoding="utf-8")

    def test_script_syntax_is_valid(self) -> None:
        subprocess.run(["bash", "-n", str(SCRIPT_PATH)], check=True)

    def test_longrun_recovery_mode_is_separate_from_old_fault_injector(self) -> None:
        self.assertIn("H6B2_LONGRUN_RECOVERY_ENABLE", self.script)
        self.assertIn("LONGRUN_RECOVERY_ENABLE", self.script)
        self.assertIn("longrun_recovery_requires_single_session_soak", self.script)
        self.assertIn("old kill_worker fault injection", self.script)

    def test_single_run_recovery_artifacts_are_declared(self) -> None:
        self.assertIn("REAL_TIME_THROUGHPUT_FILE", self.script)
        self.assertIn("real_time_throughput.csv", self.script)
        self.assertNotIn("bench_timeseries.csv", self.script)
        self.assertIn("FAULT_RECOVERY_TIMELINE_FILE", self.script)
        self.assertIn("fault_recovery_timeline.csv", self.script)
        self.assertIn("FAULT_RECOVERY_EVENTS_FILE", self.script)
        self.assertIn("fault_recovery_events.jsonl", self.script)

    def test_recovery_path_uses_recover_orphans_and_owner_takeover(self) -> None:
        self.assertIn("wait_for_longrun_owner_takeover", self.script)
        self.assertIn("restart_takeover_ready", self.script)
        self.assertIn("run_longrun_recover_orphans", self.script)
        self.assertIn('"$2" recover-orphans', self.script)
        self.assertIn("worker_ready_after_recovery", self.script)

    def test_stats_and_recover_are_pinned_to_single_run_shared_memory(self) -> None:
        self.assertIn("H6B2_LONGRUN_SHM_NAME", self.script)
        self.assertIn('export TACHYON_SHM_NAME="${H6B2_LONGRUN_SHM_NAME}"', self.script)
        self.assertIn('local shm_name="${2:-${ACTIVE_SINGLE_SESSION_SHM_NAME:-${TACHYON_SHM_NAME:-}}}"', self.script)
        self.assertIn('local recover_log recover_rc shm_name', self.script)
        self.assertIn('export TACHYON_SHM_NAME="${single_shm_name}"\n  "${WORKER_BIN}"', self.script)
        self.assertIn('export TACHYON_SHM_NAME="${single_shm_name}"\n  "${WORKER_BIN}" > >(python3 -u "${COMPACT_LOG_FILTER_BIN}" --mode worker >>"${worker_log}")', self.script)

    def test_local_durable_paths_are_scoped_to_run_dir(self) -> None:
        self.assertIn('TACHYON_LOCAL_WAL_PATH="${TACHYON_LOCAL_WAL_PATH:-${RUN_DIR}/tachyon_local_wal.bin}"', self.script)
        self.assertIn('TACHYON_MANIFEST_JOURNAL_PATH="${TACHYON_MANIFEST_JOURNAL_PATH:-${RUN_DIR}/tachyon_manifest_journal.bin}"', self.script)
        self.assertIn('export TACHYON_LOCAL_WAL_PATH TACHYON_MANIFEST_JOURNAL_PATH', self.script)
        self.assertIn("H6B2_LOCAL_WAL_PATH", self.script)
        self.assertIn("H6B2_MANIFEST_JOURNAL_PATH", self.script)

    def test_real_time_throughput_is_not_round_completion_series(self) -> None:
        self.assertIn("real_time_throughput_count", self.script)
        self.assertIn("append_real_time_throughput_buckets", self.script)
        self.assertIn("completed_mib,throughput_mib_per_s", self.script)
        self.assertNotIn("timeseries_sample_file=", self.script)

    def test_single_session_target_requires_successful_round(self) -> None:
        self.assertIn('target_reached_without_successful_round', self.script)
        self.assertNotIn('if (( target_reached == 1 )); then\n      FINAL_SUCCESS_ROUND=1\n      break\n    fi', self.script)

    def test_longrun_recovery_does_not_override_missing_bench_evidence(self) -> None:
        self.assertIn('LONGRUN_RECOVERY_EVIDENCE_MISSING_ITEMS', self.script)
        self.assertIn('longrun_recovery_missing=', self.script)
        self.assertIn('longrun_recovery_contract_incomplete', self.script)
        self.assertIn('real_time_throughput', self.script)

    def test_pressure_windows_use_actual_fault_elapsed_time(self) -> None:
        self.assertIn("H6B2_FAULT_RECOVERY_TRIGGER_ELAPSED_SEC", self.script)
        self.assertIn('LONGRUN_RECOVERY_TRIGGER_ELAPSED_SEC=$((LONGRUN_RECOVERY_START_EPOCH - START_EPOCH))', self.script)
        self.assertIn('pressure_fault_elapsed_sec="${LONGRUN_RECOVERY_TRIGGER_ELAPSED_SEC}"', self.script)

    def test_decision_file_exposes_single_run_evidence_keys(self) -> None:
        for key in (
            "H6B2_LONGRUN_RECOVERY_ENABLED",
            "H6B2_FAULT_INJECT_AT_SEC",
            "H6B2_FAULT_RECOVERY_TRIGGER_ELAPSED_SEC",
            "H6B2_FAULT_RECOVERY_TIMELINE_FILE",
            "H6B2_FAULT_RECOVERY_EVENT_FILE",
            "H6B2_FAULT_RECOVERY_RESULT",
            "H6B2_FAULT_RECOVERY_DURATION_SEC",
            "H6B2_FAULT_RECOVERY_TAKEOVER_WAIT_SEC",
            "H6B2_FAULT_RECOVERY_OWNER_SESSION_BEFORE",
            "H6B2_FAULT_RECOVERY_OWNER_SESSION_AFTER",
            "H6B2_POST_RECOVERY_ROUNDS",
            "H6B2_REAL_TIME_THROUGHPUT_FILE",
            "H6B2_REAL_TIME_THROUGHPUT_SAMPLE_COUNT",
            "H6B2_PRESSURE_EVIDENCE_BEFORE_FAULT_OK",
            "H6B2_PRESSURE_EVIDENCE_AFTER_RECOVERY_OK",
            "H6B2_PRESSURE_EVIDENCE_WINDOW_SEC",
            "H6B2_PRESSURE_EVIDENCE_SUMMARY",
            "H6B2_SINGLE_RUN_RECOVERY_EVIDENCE_OK",
        ):
            self.assertIn(key, self.script)


if __name__ == "__main__":
    unittest.main()
