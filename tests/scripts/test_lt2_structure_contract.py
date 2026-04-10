#!/usr/bin/env python3
from __future__ import annotations

import pathlib
import unittest


class LT2StructureContractTest(unittest.TestCase):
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


if __name__ == '__main__':
    raise SystemExit(unittest.main())
