#!/usr/bin/env python3
from __future__ import annotations

import pathlib
import subprocess
import unittest


class LT2StructureContractTest(unittest.TestCase):
    def test_h6b2_window_resolves_binaries_from_tachyon_build_dir(self) -> None:
        repo_root = pathlib.Path(__file__).resolve().parents[2]
        script_text = (repo_root / 'tests' / 'scripts' / 'run_h6b2_10h_window.sh').read_text(encoding='utf-8')

        self.assertIn('BUILD_DIR_RAW="${TACHYON_BUILD_DIR:-./build}"', script_text)
        self.assertIn('RECOVER_BIN="${BUILD_DIR}/src/tachyon_recover"', script_text)
        self.assertIn('SHIM_LIB="${BUILD_DIR}/src/libtachyon_shim.so"', script_text)
        self.assertIn('BENCH_BIN="${BUILD_DIR}/tests/thesis_io_workload"', script_text)
        self.assertIn('cmake --build "${BUILD_DIR}"', script_text)

        self.assertNotIn('./build/src/tachyon_recover', script_text)
        self.assertNotIn('./build/src/libtachyon_shim.so', script_text)
        self.assertNotIn('./build/tests/thesis_io_workload', script_text)
        self.assertNotIn('cmake --build build', script_text)

    def test_historical_gate_defaults_to_single_300s_contract_run(self) -> None:
        repo_root = pathlib.Path(__file__).resolve().parents[2]
        script_text = (repo_root / 'tests' / 'scripts' / 'run_lt2_historical_gate.sh').read_text(encoding='utf-8')

        self.assertIn('REPEAT=1', script_text)
        self.assertIn('PROFILE_TARGET_SEC=300', script_text)
        self.assertIn('Short contract lane pinned by this wrapper:', script_text)

    def test_acceptance_live_wrapper_exists_with_2h_gt_shm_defaults(self) -> None:
        repo_root = pathlib.Path(__file__).resolve().parents[2]
        script_path = repo_root / 'tests' / 'scripts' / 'run_lt2_acceptance_live.sh'

        self.assertTrue(script_path.exists(), msg='missing dedicated LT2 acceptance live wrapper')
        script_text = script_path.read_text(encoding='utf-8')

        self.assertIn('PROFILE_TARGET_SEC=7200', script_text)
        self.assertIn("--profile-scope 'gt_shm'", script_text)
        self.assertIn("--mixed-read-pcts '50'", script_text)
        self.assertIn("--gt-shm-ratio-pct '150'", script_text)
        self.assertIn("--bp-wait-timeout-ms '30000'", script_text)

    def test_v2_protocol_pins_lt2_gate_to_single_300s_contract_lane(self) -> None:
        repo_root = pathlib.Path(__file__).resolve().parents[2]
        script_text = (repo_root / 'tests' / 'scripts' / 'run_v2_protocol_suite.sh').read_text(encoding='utf-8')

        self.assertIn("'lt2_contract_gate' \\", script_text)
        self.assertIn('--repeat 1', script_text)
        self.assertIn('--profile-target-sec 300', script_text)

    def test_tachyon_env_preserves_explicit_tachyon_build_dir(self) -> None:
        repo_root = pathlib.Path(__file__).resolve().parents[2]
        result = subprocess.run(
            [
                'bash',
                '-lc',
                'export TACHYON_BUILD_DIR=build-clean-lt2; source tachyon.env >/dev/null 2>&1; printf "%s" "${TACHYON_BUILD_DIR}"',
            ],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        )

        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(result.stdout, 'build-clean-lt2')

    def test_tachyon_env_defaults_tachyon_build_dir_when_unset(self) -> None:
        repo_root = pathlib.Path(__file__).resolve().parents[2]
        result = subprocess.run(
            [
                'bash',
                '-lc',
                'unset TACHYON_BUILD_DIR; source tachyon.env >/dev/null 2>&1; printf "%s" "${TACHYON_BUILD_DIR}"',
            ],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        )

        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(result.stdout, './build')

    def test_tests_cmakelists_prefers_repo_local_cfitsio_without_pkgconfig_only_dependency(self) -> None:
        repo_root = pathlib.Path(__file__).resolve().parents[2]
        cmake_text = (repo_root / 'tests' / 'CMakeLists.txt').read_text(encoding='utf-8')

        self.assertIn('find_library(', cmake_text)
        self.assertIn('TACHYON_LOCAL_CFITSIO_LIBRARY', cmake_text)
        self.assertIn('set(TACHYON_CFITSIO_TARGET tachyon_repo_local_cfitsio)', cmake_text)
        self.assertIn('target_link_libraries(demo_cfitsio PRIVATE', cmake_text)
        self.assertIn('${TACHYON_CFITSIO_TARGET}', cmake_text)

    def test_h6b2_pid_reader_guards_missing_runtime_guard_pid_file(self) -> None:
        repo_root = pathlib.Path(__file__).resolve().parents[2]
        script_text = (repo_root / 'tests' / 'scripts' / 'run_h6b2_10h_window.sh').read_text(encoding='utf-8')

        self.assertIn('if [[ -f "${file}" ]]; then', script_text)
        self.assertIn('value="$(tr -d \'[:space:]\' < "${file}" 2>/dev/null || true)"', script_text)

    def test_h6b2_runtime_guard_sync_restores_last_known_pid_for_artifacts(self) -> None:
        repo_root = pathlib.Path(__file__).resolve().parents[2]
        script_text = (repo_root / 'tests' / 'scripts' / 'run_h6b2_10h_window.sh').read_text(encoding='utf-8')

        self.assertIn(
            'RUNTIME_GUARD_PID="$(pid_file_value "${RUNTIME_GUARD_PID_FILE}" "$(read_kv_file "${RUNTIME_GUARD_FILE}" \'PID\' "${RUNTIME_GUARD_PID}")")"',
            script_text,
        )
        self.assertIn(
            'runtime_guard_pid_value="$(pid_file_value "${RUNTIME_GUARD_PID_FILE}" "${RUNTIME_GUARD_PID}")"',
            script_text,
        )

    def test_h6b2_window_compacts_worker_and_bench_logs_before_persisting(self) -> None:
        repo_root = pathlib.Path(__file__).resolve().parents[2]
        script_text = (repo_root / 'tests' / 'scripts' / 'run_h6b2_10h_window.sh').read_text(encoding='utf-8')

        self.assertIn("tests/scripts/compact_h6b2_log.py", script_text)
        self.assertIn("--mode worker", script_text)
        self.assertIn("--mode bench", script_text)
        self.assertIn('> >(python3', script_text)

    def test_h6b2_finalize_does_not_retrigger_runtime_guard_after_round_verdict(self) -> None:
        repo_root = pathlib.Path(__file__).resolve().parents[2]
        script_text = (repo_root / 'tests' / 'scripts' / 'run_h6b2_10h_window.sh').read_text(encoding='utf-8')

        self.assertIn("stop_runtime_guard_sidecar", script_text)
        self.assertNotIn("append_runtime_guard_sample", script_text.split("stop_runtime_guard_sidecar", 1)[1])
        self.assertIn("RUNTIME_GUARD_STATUS='STOPPED'", script_text)


if __name__ == '__main__':
    raise SystemExit(unittest.main())
