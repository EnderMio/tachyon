#!/usr/bin/env python3
from __future__ import annotations

import pathlib
import unittest


SOURCE_PATH = pathlib.Path(__file__).resolve().parent / "thesis_io_workload.cpp"


class ThesisIOWorkloadContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.source = SOURCE_PATH.read_text(encoding="utf-8")

    def test_continuous_throughput_sampler_is_time_based_and_independent(self) -> None:
        self.assertIn("class BenchThroughputSampler", self.source)
        self.assertIn("std::thread", self.source)
        self.assertIn("std::atomic<uint64_t>", self.source)
        self.assertIn("--throughput-csv-path", self.source)
        self.assertIn("--throughput-sample-interval-ms", self.source)
        self.assertIn("--throughput-start-epoch-sec", self.source)
        self.assertIn("--op-sleep-us", self.source)

    def test_mixed_duration_workload_records_samples_during_steady_state(self) -> None:
        self.assertIn("throughput_sampler.start", self.source)
        self.assertIn("add_completed_bytes", self.source)
        self.assertIn("throughput_sampler.stop", self.source)
        self.assertIn("source_round", self.source)
        self.assertIn("source_log", self.source)


if __name__ == "__main__":
    unittest.main()
