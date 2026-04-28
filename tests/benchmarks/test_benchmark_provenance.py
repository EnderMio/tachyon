#!/usr/bin/env python3
from __future__ import annotations

import pathlib
import sys
import tempfile
import unittest


SCRIPT_DIR = pathlib.Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import benchmark_provenance as provenance


class BenchmarkProvenanceTest(unittest.TestCase):
    def test_read_cmake_build_type_reads_cache(self) -> None:
        with tempfile.TemporaryDirectory(dir="/var/tmp") as tmp_dir:
            build_dir = pathlib.Path(tmp_dir)
            (build_dir / "CMakeCache.txt").write_text(
                "OTHER:STRING=x\nCMAKE_BUILD_TYPE:STRING=RelWithDebInfo\n",
                encoding="utf-8",
            )

            self.assertEqual(provenance.read_cmake_build_type(build_dir), "RelWithDebInfo")

    def test_read_cmake_build_type_returns_empty_for_missing_cache(self) -> None:
        with tempfile.TemporaryDirectory(dir="/var/tmp") as tmp_dir:
            self.assertEqual(provenance.read_cmake_build_type(pathlib.Path(tmp_dir)), "")

    def test_require_paper_build_type_accepts_release_builds(self) -> None:
        self.assertEqual(provenance.paper_build_type_reason("Release"), "")
        self.assertEqual(provenance.paper_build_type_reason("RelWithDebInfo"), "")

    def test_require_paper_build_type_rejects_unoptimized_builds(self) -> None:
        self.assertEqual(
            provenance.paper_build_type_reason(""),
            "build_type must be Release or RelWithDebInfo",
        )
        self.assertEqual(
            provenance.paper_build_type_reason("Debug"),
            "build_type must be Release or RelWithDebInfo",
        )


if __name__ == "__main__":
    unittest.main()
