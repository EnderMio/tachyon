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
        self.assertIn("BENCH_TIMESERIES_FILE", self.script)
        self.assertIn("bench_timeseries.csv", self.script)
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
        self.assertIn('export TACHYON_LOCAL_WAL_PATH TACHYON_MANIFEST_JOURNAL_PATH TACHYON_LOCAL_WAL_RETENTION_MODE TACHYON_LOCAL_WAL_SEGMENT_BYTES', self.script)
        self.assertIn("H6B2_LOCAL_WAL_PATH", self.script)
        self.assertIn("H6B2_MANIFEST_JOURNAL_PATH", self.script)
        self.assertIn('MANIFEST_PAYLOAD_STORE_PATH="${TACHYON_MANIFEST_JOURNAL_PATH}.payload"', self.script)

    def test_longrun_defaults_to_segmented_bounded_wal_retention(self) -> None:
        for snippet in (
            'WAL_RETENTION_MODE="${H6B2_WAL_RETENTION_MODE:-bounded}"',
            'LOCAL_WAL_SEGMENT_BYTES="${TACHYON_LOCAL_WAL_SEGMENT_BYTES:-${H6B2_LOCAL_WAL_SEGMENT_BYTES:-67108864}}"',
            'TACHYON_LOCAL_WAL_SEGMENT_BYTES="${LOCAL_WAL_SEGMENT_BYTES}"',
            "bounded_wal_retention_requires_segment_bytes",
            "TACHYON_LOCAL_WAL_SEGMENT_BYTES must be an integer greater than 16 when H6B2_WAL_RETENTION_MODE=bounded",
            "TACHYON_LOCAL_WAL_SEGMENT_BYTES <= 16",
            "H6B2_LOCAL_WAL_SEGMENT_BYTES",
            "H6B2_WAL_SEGMENT_BYTES",
            "local_wal_segment_bytes=${TACHYON_LOCAL_WAL_SEGMENT_BYTES}",
        ):
            self.assertIn(snippet, self.script)

    def test_longrun_capacity_preflight_accounts_for_explicit_append_only_wal(self) -> None:
        for snippet in (
            'DURABLE_PREFLIGHT_HEADROOM_PCT="${H6B2_DURABLE_PREFLIGHT_HEADROOM_PCT:-150}"',
            'durable_store_required_bytes()',
            'longrun_durable_store_preflight()',
            "DURABLE_PREFLIGHT_REASON='SKIPPED_NON_LONGRUN'",
            "DURABLE_PREFLIGHT_REASON='duration_bench_requires_explicit_durable_capacity'",
            "log '__H6B2_DURABLE_PREFLIGHT_OK=0'",
            "log '__H6B2_DURABLE_PREFLIGHT_REASON=insufficient_durable_store_space'",
            'log "__H6B2_DURABLE_PREFLIGHT_REQUIRED_BYTES=${DURABLE_PREFLIGHT_REQUIRED_BYTES}"',
            'log "__H6B2_DURABLE_PREFLIGHT_AVAILABLE_BYTES=${DURABLE_PREFLIGHT_AVAILABLE_BYTES}"',
            'log "__ENOSPC_CLASSIFIED_AS_BLOCKED_ENV case=longrun_durable_store_preflight',
        ):
            self.assertIn(snippet, self.script)

    def test_bench_timeseries_is_not_gated_by_tail_latency_samples(self) -> None:
        self.assertIn("bench_timeseries_sample_count", self.script)
        self.assertIn("timeseries_sample_count=", self.script)
        self.assertIn('if [[ "${timeseries_sample_count}" -gt 0 ]]; then', self.script)

    def test_benchmark_samples_preserve_actual_accepted_write_bytes(self) -> None:
        self.assertIn("accepted_payload_bytes", self.script)
        self.assertIn("logical_write_bytes", self.script)
        self.assertIn("H6B2_ACCEPTED_PAYLOAD_BYTES", self.script)
        self.assertIn("bench_accepted_payload_bytes", self.script)
        self.assertIn('sum_from_bench_samples "${BENCH_SAMPLES_FILE}" 20', self.script)

    def test_single_session_target_requires_successful_round(self) -> None:
        self.assertIn('target_reached_without_successful_round', self.script)
        self.assertNotIn('if (( target_reached == 1 )); then\n      FINAL_SUCCESS_ROUND=1\n      break\n    fi', self.script)

    def test_longrun_recovery_does_not_override_missing_bench_evidence(self) -> None:
        self.assertIn('LONGRUN_RECOVERY_EVIDENCE_MISSING_ITEMS', self.script)
        self.assertIn('longrun_recovery_missing=', self.script)
        self.assertIn('longrun_recovery_contract_incomplete', self.script)
        self.assertIn('bench_timeseries', self.script)

    def test_pressure_windows_use_actual_fault_elapsed_time(self) -> None:
        self.assertIn("H6B2_FAULT_RECOVERY_TRIGGER_ELAPSED_SEC", self.script)
        self.assertIn('LONGRUN_RECOVERY_TRIGGER_ELAPSED_SEC=$((LONGRUN_RECOVERY_START_EPOCH - START_EPOCH))', self.script)
        self.assertIn('pressure_fault_elapsed_sec="${LONGRUN_RECOVERY_TRIGGER_ELAPSED_SEC}"', self.script)

    def test_decision_file_exposes_single_run_evidence_keys(self) -> None:
        for key in (
            "H6B2_LONGRUN_RECOVERY_ENABLED",
            "H6B2_FAULT_INJECT_AT_SEC",
            "H6B2_FAULT_RECOVERY_TRIGGER_ELAPSED_SEC",
            "H6B2_DURABLE_PREFLIGHT_OK",
            "H6B2_DURABLE_PREFLIGHT_REASON",
            "H6B2_DURABLE_PREFLIGHT_AVAILABLE_BYTES",
            "H6B2_DURABLE_PREFLIGHT_REQUIRED_BYTES",
            "H6B2_DURABLE_PREFLIGHT_EXPECTED_ACCEPTED_BYTES",
            "H6B2_DURABLE_PREFLIGHT_HEADROOM_PCT",
            "H6B2_WAL_RETENTION_MODE",
            "H6B2_WAL_SEGMENT_BYTES",
            "H6B2_WAL_BYTES",
            "H6B2_WAL_LOGICAL_BYTES",
            "H6B2_WAL_ALLOCATED_BYTES",
            "H6B2_MANIFEST_JOURNAL_BYTES",
            "H6B2_MANIFEST_PAYLOAD_BYTES",
            "H6B2_ACCEPTED_PAYLOAD_BYTES",
            "H6B2_MANIFEST_PAYLOAD_TO_ACCEPTED_RATIO",
            "H6B2_DURABLE_STORE_SUMMARY",
            "H6B2_FAULT_RECOVERY_TIMELINE_FILE",
            "H6B2_FAULT_RECOVERY_EVENT_FILE",
            "H6B2_FAULT_RECOVERY_RESULT",
            "H6B2_FAULT_RECOVERY_DURATION_SEC",
            "H6B2_FAULT_RECOVERY_TAKEOVER_WAIT_SEC",
            "H6B2_FAULT_RECOVERY_OWNER_SESSION_BEFORE",
            "H6B2_FAULT_RECOVERY_OWNER_SESSION_AFTER",
            "H6B2_POST_RECOVERY_ROUNDS",
            "H6B2_BENCH_TIMESERIES_FILE",
            "H6B2_PRESSURE_EVIDENCE_BEFORE_FAULT_OK",
            "H6B2_PRESSURE_EVIDENCE_AFTER_RECOVERY_OK",
            "H6B2_PRESSURE_EVIDENCE_WINDOW_SEC",
            "H6B2_PRESSURE_EVIDENCE_SUMMARY",
            "H6B2_SINGLE_RUN_RECOVERY_EVIDENCE_OK",
        ):
            self.assertIn(key, self.script)

    def test_bounded_wal_evidence_is_segment_aware(self) -> None:
        for snippet in (
            'TACHYON_LOCAL_WAL_RETENTION_MODE="${WAL_RETENTION_MODE}"',
            "wal_segment_allocated_bytes()",
            "wal_segment_logical_bytes()",
            'WAL_ALLOCATED_BYTES="$(wal_segment_allocated_bytes "${TACHYON_LOCAL_WAL_PATH}")"',
            'WAL_LOGICAL_BYTES="$(wal_segment_logical_bytes "${TACHYON_LOCAL_WAL_PATH}")"',
            "wal_logical_bytes=${WAL_LOGICAL_BYTES}",
            "wal_allocated_bytes=${WAL_ALLOCATED_BYTES}",
            "H6B2_WAL_LOGICAL_BYTES=${WAL_LOGICAL_BYTES}",
            "H6B2_WAL_ALLOCATED_BYTES=${WAL_ALLOCATED_BYTES}",
        ):
            self.assertIn(snippet, self.script)

    def test_mechanism_sampling_accepts_runtime_mechanism_v1_events(self) -> None:
        for snippet in (
            "mechanism_contract_grep_pattern()",
            "runtime_mechanism_v1",
            "bench_q3_v1",
            'grep -hE "$(mechanism_contract_grep_pattern)"',
            'grep -E "$(mechanism_contract_grep_pattern)"',
        ):
            self.assertIn(snippet, self.script)

    def test_mechanism_timeseries_carries_runtime_durable_fields(self) -> None:
        for snippet in (
            "local_durable_bytes",
            "manifest_visible_generation",
            "wal_logical_bytes",
            "wal_allocated_bytes",
            "wal_segments_removed",
            "MECHANISM_TIMESERIES_MAX_LOCAL_DURABLE_BYTES",
            "MECHANISM_TIMESERIES_MAX_WAL_ALLOCATED_BYTES",
            "mechanism_timeseries_max_wal_segments_removed",
            "kv_line_metric \"${mechanism_line}\" 'local_durable_bytes' '0'",
            "kv_line_metric \"${mechanism_line}\" 'wal_allocated_bytes' '0'",
        ):
            self.assertIn(snippet, self.script)


if __name__ == "__main__":
    unittest.main()
