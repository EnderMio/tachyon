#!/usr/bin/env python3
from __future__ import annotations

import pathlib
import unittest


SCRIPT = pathlib.Path(__file__).resolve().parent / "perf_api_write_path.sh"


class PerfApiWritePathScriptTest(unittest.TestCase):
    def test_shm_perf_path_launches_directly_with_explicit_environment(self) -> None:
        script = SCRIPT.read_text(encoding="utf-8")

        self.assertNotIn("run_shim.sh", script)
        self.assertIn('"TACHYON_PERSISTENCE_MODE=shm_only"', script)
        self.assertIn('"TACHYON_SHM_NAME=${TACHYON_SHM_NAME}"', script)
        self.assertIn('"LD_PRELOAD=${SHIM_LIB}"', script)
        self.assertIn('-- env \\', script)
        self.assertIn('"${BENCH_BIN}"', script)

    def test_worker_launches_binary_directly(self) -> None:
        script = SCRIPT.read_text(encoding="utf-8")

        self.assertNotIn("run_worker.sh", script)
        self.assertIn('"${WORKER_BIN}"', script)
        self.assertIn("[write-perf] worker_env_begin", script)
        self.assertIn('>"${OUT_DIR}/logs/${tag}.worker.log" 2>&1 &', script)

    def test_sudo_can_be_disabled_for_local_smoke_runs(self) -> None:
        script = SCRIPT.read_text(encoding="utf-8")

        self.assertIn("run_privileged()", script)
        self.assertIn('if [[ -n "${SUDO}" ]]; then', script)
        self.assertNotIn('"${SUDO}" "${PERF_BIN}"', script)

    def test_shm_object_is_made_cross_uid_writable_for_sudo_perf(self) -> None:
        script = SCRIPT.read_text(encoding="utf-8")

        self.assertIn('chmod 0666 "${shm_path}"', script)
        self.assertIn('stat -c "[write-perf] shm_object owner=%U group=%G mode=%a size=%s path=%n"', script)

    def test_each_perf_phase_requires_json_output(self) -> None:
        script = SCRIPT.read_text(encoding="utf-8")

        self.assertIn("require_json_output()", script)
        self.assertIn('require_json_output "${OUT_DIR}/raw_json/${tag}.json" "${tag}"', script)

    def test_write_perf_script_forwards_warmup_mode(self) -> None:
        script = SCRIPT.read_text(encoding="utf-8")

        self.assertIn('WARMUP_MODE="${WARMUP_MODE:-cold}"', script)
        self.assertIn('echo "warmup_mode=${WARMUP_MODE}"', script)
        self.assertIn('--warmup-mode "${WARMUP_MODE}"', script)

    def test_external_prewarm_mode_reuses_existing_target_under_perf(self) -> None:
        script = SCRIPT.read_text(encoding="utf-8")

        self.assertIn('EXTERNAL_PREWARM="${EXTERNAL_PREWARM:-0}"', script)
        self.assertIn('echo "external_prewarm=${EXTERNAL_PREWARM}"', script)
        self.assertIn('run_prewarm_native()', script)
        self.assertIn('run_prewarm_shm()', script)
        self.assertIn('--prewarm-only', script)
        self.assertIn('measurement_file_mode()', script)
        self.assertIn('printf \'reuse\\n\'', script)
        self.assertIn('--file-mode "${measure_file_mode}"', script)
        self.assertIn('measurement_warmup_mode', script)

    def test_attach_after_prewarm_records_same_process_measured_phase(self) -> None:
        script = SCRIPT.read_text(encoding="utf-8")

        self.assertIn('ATTACH_AFTER_PREWARM="${ATTACH_AFTER_PREWARM:-0}"', script)
        self.assertIn('echo "attach_after_prewarm=${ATTACH_AFTER_PREWARM}"', script)
        self.assertIn('run_perf_record_attach()', script)
        self.assertIn('--ready-file "${ready_file}"', script)
        self.assertIn('--resume-file "${resume_file}"', script)
        self.assertIn('"${PERF_BIN}" record', script)
        self.assertIn('-p "${bench_pid}"', script)
        self.assertIn('kill -STOP "${bench_pid}"', script)
        self.assertIn('touch "${resume_file}"', script)
        self.assertIn('kill -CONT "${bench_pid}"', script)


if __name__ == "__main__":
    unittest.main()
