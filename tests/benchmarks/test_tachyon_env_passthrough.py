#!/usr/bin/env python3
from __future__ import annotations

import pathlib
import subprocess
import unittest


REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]


class TachyonEnvPassthroughTest(unittest.TestCase):
    def test_tachyon_env_keeps_preexported_pool_size(self) -> None:
        proc = subprocess.run(
            [
                "bash",
                "-lc",
                "export TACHYON_POOL_SIZE=268435456; source tachyon.env; printf '%s' \"$TACHYON_POOL_SIZE\"",
            ],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            check=False,
        )

        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout, "268435456")


if __name__ == "__main__":
    unittest.main()
