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
        self.assertIn('export TACHYON_LOCAL_WAL_PATH TACHYON_MANIFEST_JOURNAL_PATH TACHYON_LOCAL_WAL_RETENTION_MODE', self.script)
        self.assertIn("H6B2_LOCAL_WAL_PATH", self.script)
        self.assertIn("H6B2_MANIFEST_JOURNAL_PATH", self.script)
        self.assertIn('MANIFEST_PAYLOAD_STORE_PATH="${TACHYON_MANIFEST_JOURNAL_PATH}.payload"', self.script)

    def test_longrun_defaults_to_core_managed_bounded_wal_retention(self) -> None:
        self.assertNotIn("H6B2_LOCAL_WAL_SEGMENT_BYTES", self.script)
        self.assertNotIn("TACHYON_LOCAL_WAL_SEGMENT_BYTES", self.script)
        self.assertNotIn("bounded_wal_retention_requires_segment_bytes", self.script)
        for snippet in (
            'WAL_RETENTION_MODE="${H6B2_WAL_RETENTION_MODE:-bounded}"',
            'TACHYON_LOCAL_WAL_RETENTION_MODE="${WAL_RETENTION_MODE}"',
            'wal_retention_mode=${WAL_RETENTION_MODE}',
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

    def test_real_time_throughput_is_not_round_completion_series(self) -> None:
        self.assertIn("real_time_throughput_count", self.script)
        self.assertIn("--throughput-csv-path", self.script)
        self.assertIn("--throughput-start-epoch-sec", self.script)
        self.assertIn("--throughput-run-id", self.script)
        self.assertIn("--op-sleep-us", self.script)
        self.assertIn("completed_mib,throughput_mib_per_s", self.script)
        self.assertIn("run_single_session_continuous_recovery_benchmark", self.script)
        self.assertNotIn("append_real_time_throughput_buckets", self.script)
        self.assertNotIn("timeseries_sample_file=", self.script)

    def test_longrun_recovery_runs_one_continuous_benchmark_process(self) -> None:
        self.assertIn("run_single_session_continuous_recovery_benchmark", self.script)
        self.assertIn('bench_cmd+=("--duration-seconds" "${TARGET_SEC}")', self.script)
        self.assertIn('timeout "${SINGLE_SESSION_BENCH_TIMEOUT}" "${bench_cmd[@]}" &', self.script)
        self.assertIn("bench_pid=", self.script)
        self.assertIn("wait \"${bench_pid}\"", self.script)
        self.assertIn("single_session_continuous_bench", self.script)

    def test_longrun_recovery_fault_injection_runs_while_benchmark_is_alive(self) -> None:
        self.assertIn("perform_longrun_recovery_during_continuous_benchmark", self.script)
        self.assertIn("sleep_until_fault_inject_at_sec", self.script)
        self.assertIn("single_session_benchmark_alive", self.script)
        self.assertIn('if ! single_session_benchmark_alive "${bench_pid}"; then', self.script)
        self.assertIn("continuous_benchmark_exited_before_fault_injection", self.script)

    def test_longrun_recovery_supports_multiple_scheduled_faults(self) -> None:
        self.assertIn("H6B2_FAULT_INJECT_AT_SECS", self.script)
        self.assertIn("parse_fault_inject_schedule", self.script)
        self.assertIn("FAULT_INJECT_SCHEDULE_CSV", self.script)
        self.assertIn("FAULT_INJECT_COUNT", self.script)
        self.assertIn("LONGRUN_RECOVERY_TRIGGERED_COUNT", self.script)
        self.assertIn("LONGRUN_RECOVERY_COMPLETED_COUNT", self.script)
        self.assertIn("LONGRUN_RECOVERY_RECOVER_OK_COUNT", self.script)
        self.assertIn("LONGRUN_RECOVERY_WORKER_READY_COUNT", self.script)
        self.assertIn("perform_next_longrun_recovery_if_due", self.script)
        self.assertIn("while (( LONGRUN_RECOVERY_TRIGGERED_COUNT < FAULT_INJECT_COUNT ))", self.script)
        self.assertIn("TARGET_SEC + (FAULT_INJECT_COUNT * LONGRUN_RECOVERY_RECOVER_TIMEOUT_SEC) + 120", self.script)

    def test_fault_schedule_target_bound_is_scoped_to_longrun_recovery(self) -> None:
        self.assertIn('local enforce_target_bound="${3:-0}"', self.script)
        self.assertIn('if (( enforce_target_bound == 1 && token >= target_sec )); then', self.script)
        self.assertIn('parse_fault_inject_schedule "${FAULT_INJECT_AT_SECS_RAW}" "${TARGET_SEC}" "${LONGRUN_RECOVERY_ENABLE}"', self.script)

    def test_12h_longrun_recovery_defaults_to_three_faults(self) -> None:
        self.assertIn('if [[ -z "${H6B2_FAULT_INJECT_AT_SECS+x}" && -z "${H6B2_FAULT_INJECT_AT_SEC+x}" ]] && (( TARGET_SEC >= 43200 )) && [[ "${LONGRUN_RECOVERY_ENABLE}" == \'1\' ]]; then', self.script)
        self.assertIn("FAULT_INJECT_AT_SECS_RAW='10800,21600,32400'", self.script)

    def test_12h_longrun_recovery_has_disk_free_preflight(self) -> None:
        self.assertIn('MIN_FREE_GIB="${H6B2_MIN_FREE_GIB:-}"', self.script)
        self.assertIn('if [[ -z "${MIN_FREE_GIB}" ]] && (( TARGET_SEC >= 43200 )) && [[ "${LONGRUN_RECOVERY_ENABLE}" == \'1\' ]]; then', self.script)
        self.assertIn('MIN_FREE_GIB=24', self.script)
        self.assertIn("run_disk_space_preflight", self.script)
        self.assertIn("H6B2_DISK_PREFLIGHT_OK=${DISK_PREFLIGHT_OK}", self.script)
        self.assertIn("H6B2_DISK_PREFLIGHT_REQUIRED_KB=${DISK_PREFLIGHT_REQUIRED_KB}", self.script)

    def test_benchmark_samples_preserve_actual_accepted_write_bytes(self) -> None:
        self.assertIn("accepted_payload_bytes", self.script)
        self.assertIn("logical_write_bytes", self.script)
        self.assertIn("H6B2_ACCEPTED_PAYLOAD_BYTES", self.script)
        self.assertIn("bench_accepted_payload_bytes", self.script)
        self.assertIn('sum_from_bench_samples "${BENCH_SAMPLES_FILE}" 20', self.script)

    def test_single_session_target_requires_successful_round_for_non_recovery_mode(self) -> None:
        self.assertIn('target_reached_without_successful_round', self.script)
        self.assertNotIn('if (( target_reached == 1 )); then\n      FINAL_SUCCESS_ROUND=1\n      break\n    fi', self.script)

    def test_longrun_recovery_does_not_override_missing_bench_evidence(self) -> None:
        self.assertIn('LONGRUN_RECOVERY_EVIDENCE_MISSING_ITEMS', self.script)
        self.assertIn('longrun_recovery_missing=', self.script)
        self.assertIn('longrun_recovery_contract_incomplete', self.script)
        self.assertIn('real_time_throughput', self.script)

    def test_pressure_windows_use_actual_fault_elapsed_time(self) -> None:
        self.assertIn("H6B2_FAULT_RECOVERY_TRIGGER_ELAPSED_SEC", self.script)
        self.assertIn('LONGRUN_RECOVERY_FIRST_TRIGGER_ELAPSED_SEC=$((LONGRUN_RECOVERY_START_EPOCH - START_EPOCH))', self.script)
        self.assertIn('pressure_fault_elapsed_sec="${LONGRUN_RECOVERY_FIRST_TRIGGER_ELAPSED_SEC}"', self.script)
        self.assertIn('LONGRUN_RECOVERY_LAST_RECOVERY_DONE_ELAPSED_SEC', self.script)

    def test_decision_file_exposes_single_run_evidence_keys(self) -> None:
        for key in (
            "H6B2_LONGRUN_RECOVERY_ENABLED",
            "H6B2_FAULT_INJECT_AT_SEC",
            "H6B2_FAULT_INJECT_AT_SECS",
            "H6B2_FAULT_INJECTION_COUNT",
            "H6B2_FAULT_RECOVERY_COMPLETED_COUNT",
            "H6B2_FAULT_RECOVERY_RECOVER_OK_COUNT",
            "H6B2_FAULT_RECOVERY_WORKER_READY_COUNT",
            "H6B2_FAULT_RECOVERY_TRIGGER_ELAPSED_SEC",
            "H6B2_FAULT_RECOVERY_TRIGGER_ELAPSED_SECS",
            "H6B2_DURABLE_PREFLIGHT_OK",
            "H6B2_DURABLE_PREFLIGHT_REASON",
            "H6B2_DURABLE_PREFLIGHT_AVAILABLE_BYTES",
            "H6B2_DURABLE_PREFLIGHT_REQUIRED_BYTES",
            "H6B2_DURABLE_PREFLIGHT_EXPECTED_ACCEPTED_BYTES",
            "H6B2_DURABLE_PREFLIGHT_HEADROOM_PCT",
            "H6B2_WAL_RETENTION_MODE",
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
            "H6B2_FAULT_RECOVERY_DURATION_SECS",
            "H6B2_FAULT_RECOVERY_TAKEOVER_WAIT_SEC",
            "H6B2_FAULT_RECOVERY_TAKEOVER_WAIT_SECS",
            "H6B2_FAULT_RECOVERY_OWNER_SESSION_BEFORE",
            "H6B2_FAULT_RECOVERY_OWNER_SESSION_AFTER",
            "H6B2_FAULT_RECOVERY_WORKER_PID_BEFORE",
            "H6B2_FAULT_RECOVERY_WORKER_PID_AFTER",
            "H6B2_FAULT_RECOVERY_WORKER_PID_SWITCHED",
            "H6B2_POST_RECOVERY_THROUGHPUT_SAMPLE_COUNT",
            "H6B2_REAL_TIME_THROUGHPUT_FILE",
            "H6B2_REAL_TIME_THROUGHPUT_SAMPLE_COUNT",
            "H6B2_PRESSURE_EVIDENCE_BEFORE_FAULT_OK",
            "H6B2_PRESSURE_EVIDENCE_AFTER_RECOVERY_OK",
            "H6B2_PRESSURE_EVIDENCE_WINDOW_SEC",
            "H6B2_PRESSURE_EVIDENCE_SUMMARY",
            "H6B2_SINGLE_RUN_RECOVERY_EVIDENCE_OK",
        ):
            self.assertIn(key, self.script)

    def test_recovery_gate_uses_worker_pid_switch_not_session_switch(self) -> None:
        self.assertIn("worker_pid_switched", self.script)
        self.assertIn("worker_pid_switch", self.script)
        self.assertIn("H6B2_FAULT_RECOVERY_WORKER_PID_SWITCHED", self.script)
        self.assertNotIn("owner_session_switch", self.script)
        self.assertNotIn("owner_session_switched == 1", self.script)

    def test_worker_ready_wait_requires_new_owner_pid(self) -> None:
        self.assertIn("single_session_ready_stats.json", self.script)
        self.assertIn("owner_pid=", self.script)
        self.assertIn("stats_json_value \"${snapshot_file}\" 'owner.pid' 'NA'", self.script)
        self.assertIn('if [[ "${state}" == \'READY\' && "${owner_pid}" == "${worker_pid}" ]]; then', self.script)

    def test_continuous_recovery_exports_backpressure_wait_timeout(self) -> None:
        self.assertIn('BP_WAIT_TIMEOUT_MS="${H6B2_BP_WAIT_TIMEOUT_MS:-30000}"', self.script)
        self.assertIn("H6B2_BP_WAIT_TIMEOUT_MS must be a positive integer", self.script)
        self.assertIn('export TACHYON_BP_WAIT_TIMEOUT_MS="${BP_WAIT_TIMEOUT_MS}"', self.script)
        self.assertIn('bp_wait_timeout_ms=${BP_WAIT_TIMEOUT_MS}', self.script)
        self.assertIn("H6B2_BP_WAIT_TIMEOUT_MS=${BP_WAIT_TIMEOUT_MS}", self.script)

    def test_continuous_recovery_exports_read_miss_wait_timeout(self) -> None:
        self.assertIn("LONGRUN_RECOVERY_READ_MISS_TIMEOUT_MS", self.script)
        self.assertIn('SHIM_READ_MISS_TIMEOUT_MS="${H6B2_SHIM_READ_MISS_TIMEOUT_MS}"', self.script)
        self.assertIn('SHIM_READ_MISS_TIMEOUT_MS="${LONGRUN_RECOVERY_READ_MISS_TIMEOUT_MS}"', self.script)
        self.assertIn('SHIM_READ_MISS_TIMEOUT_MS="${BP_WAIT_TIMEOUT_MS}"', self.script)
        self.assertIn("H6B2_SHIM_READ_MISS_TIMEOUT_MS must be a positive integer", self.script)
        self.assertIn('export TACHYON_SHIM_READ_MISS_TIMEOUT_MS="${SHIM_READ_MISS_TIMEOUT_MS}"', self.script)
        self.assertIn("H6B2_SHIM_READ_MISS_TIMEOUT_MS=${SHIM_READ_MISS_TIMEOUT_MS}", self.script)

    def test_continuous_recovery_failure_path_collects_mechanism_evidence(self) -> None:
        failure_branch = self.script[self.script.index('bench_rc=$?'):self.script.index('FAIL_ROUNDS=1')]
        self.assertIn("collect_mechanism_samples", failure_branch)

    def test_worker_pid_switched_decision_reports_observed_takeover(self) -> None:
        self.assertIn("if (( LONGRUN_RECOVERY_WORKER_PID_SWITCHED_COUNT > 0 )); then", self.script)
        self.assertIn("if (( LONGRUN_RECOVERY_WORKER_PID_SWITCHED_COUNT < FAULT_INJECT_COUNT )); then", self.script)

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
