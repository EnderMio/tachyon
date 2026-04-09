#!/usr/bin/env python3
from __future__ import annotations

import pathlib
import subprocess
import unittest


class NoLegacyBackendMarkerTest(unittest.TestCase):
    def assert_repo_pattern_absent(self, pattern: str, *, paths: list[pathlib.Path], flags: list[str] | None = None) -> None:
        repo_root = pathlib.Path(__file__).resolve().parents[2]
        proc = subprocess.run(
            ['rg', '-n', *(flags or []), pattern, *(str(path) for path in paths)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(
            proc.returncode,
            1,
            msg=f"repo still contains banned pattern {pattern!r}:\n" + (proc.stdout or proc.stderr or ''),
        )

    def test_active_program_tree_contains_no_legacy_backend_markers(self) -> None:
        repo_root = pathlib.Path(__file__).resolve().parents[2]
        banned_marker = ''.join(['sea', 'weed'])
        self.assert_repo_pattern_absent(
            banned_marker,
            paths=[
                repo_root / 'src',
                repo_root / 'tests' / 'scripts',
                repo_root / 'tachyon.env',
            ],
            flags=['-i'],
        )

    def test_active_program_tree_contains_no_legacy_h6_or_benchmark_contract_markers(self) -> None:
        repo_root = pathlib.Path(__file__).resolve().parents[2]
        checks = (
            (
                "H6/H6B legacy aliases",
                r'H6B2_RECOMMENDATION_LEGACY|recommendation_legacy|LAST_CLASS_LEGACY|CLASS_LEGACY',
                [repo_root / 'tests' / 'scripts' / 'run_h6b2_10h_window.sh'],
            ),
            (
                "benchmark legacy output contract",
                r'legacy_output_csv|legacy_results\.csv|parse_legacy_stdout|legacy_stdout',
                [
                    repo_root / 'tests' / 'benchmarks',
                    repo_root / 'tests' / 'scripts' / 'run_v2_protocol_suite.sh',
                ],
            ),
        )
        for _label, pattern, paths in checks:
            self.assert_repo_pattern_absent(pattern, paths=paths)

    def test_current_docs_and_debug_notes_do_not_reference_legacy_backends(self) -> None:
        repo_root = pathlib.Path(__file__).resolve().parents[2]
        self.assert_repo_pattern_absent(
            ''.join(['sea', 'weed']) + r'|MinIO|minioadmin',
            paths=[
                repo_root / 'docs' / 'architecture' / 'TACHYON_CURRENT_IMPLEMENTATION_SPEC.md',
                repo_root / 'docs' / 'architecture' / 'TACHYON_SYSTEM_DIAGRAMS.md',
                repo_root / 'docs' / 'review' / 'LT2_ARCHITECTURE_RISK_ASSESSMENT.md',
                repo_root / 'LT2_DEBUG.md',
            ],
            flags=['-i'],
        )

    def test_read_miss_rollback_contract_uses_single_pass_marker(self) -> None:
        repo_root = pathlib.Path(__file__).resolve().parents[2]
        self.assert_repo_pattern_absent(
            r'READ_MISS rollback validation: PASS',
            paths=[
                repo_root / 'tests' / 'scripts' / 'test_read_miss_rollback.sh',
                repo_root / 'tests' / 'scripts' / 'test_read_miss_rollback_stress.sh',
            ],
        )


if __name__ == '__main__':
    raise SystemExit(unittest.main())
