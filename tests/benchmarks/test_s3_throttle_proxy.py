#!/usr/bin/env python3
from __future__ import annotations

import pathlib
import sys
import unittest


SCRIPT_DIR = pathlib.Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import s3_throttle_proxy as proxy


class S3ThrottleProxyTest(unittest.TestCase):
    def test_token_bucket_reserve_returns_expected_wait(self) -> None:
        bucket = proxy.TokenBucket(rate_bytes_per_sec=100.0, capacity_bytes=100.0)

        self.assertEqual(bucket.reserve(50, now=0.0), 0.0)
        self.assertAlmostEqual(bucket.reserve(100, now=0.0), 0.5)

    def test_token_bucket_refills_after_idle_period(self) -> None:
        bucket = proxy.TokenBucket(rate_bytes_per_sec=200.0, capacity_bytes=200.0)

        self.assertEqual(bucket.reserve(200, now=0.0), 0.0)
        self.assertEqual(bucket.reserve(200, now=1.0), 0.0)

    def test_build_ready_payload_reports_effective_endpoint(self) -> None:
        payload = proxy.build_ready_payload(
            listen_host="127.0.0.1",
            listen_port=9001,
            upstream_host="127.0.0.1",
            upstream_port=4566,
            rate_limit_mib_per_s=120.0,
        )

        self.assertEqual(payload["listen_endpoint"], "http://127.0.0.1:9001")
        self.assertEqual(payload["upstream_endpoint"], "http://127.0.0.1:4566")
        self.assertEqual(payload["rate_limit_mib_per_s"], 120.0)


if __name__ == "__main__":
    unittest.main()
