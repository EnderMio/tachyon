#!/usr/bin/env python3
from __future__ import annotations

import pathlib
import subprocess
import unittest


class CompactH6B2LogTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.repo_root = pathlib.Path(__file__).resolve().parents[2]
        cls.script = cls.repo_root / 'tests' / 'scripts' / 'compact_h6b2_log.py'

    def run_filter(self, mode: str, lines: list[str]) -> str:
        proc = subprocess.run(
            ['python3', str(self.script), '--mode', mode],
            cwd=self.repo_root,
            input=''.join(f'{line}\n' for line in lines),
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        return proc.stdout

    def test_worker_mode_keeps_runtime_contract_lines_and_drops_raw_read_miss_trace(self) -> None:
        output = self.run_filter(
            'worker',
            [
                '[Config] Pool: 134217728, Page: 1048576, Persistence: localstack',
                '[Worker][Config] component=worker key=TACHYON_UPLOAD_PARALLELISM value=4 source=env',
                'lt2_read_miss_v1 stage=handler_start page_offset=0',
                'lt2_read_miss_v1 stage=dispatcher_pop page_offset=0',
                '[Worker][PressureAuthority] event=terminal_open source=adaptive_emergency_finalize owner=WORKER phase=TERMINAL terminal_outcome=OPEN episode_id=28',
                '[Worker][Backpressure] event=notify_open source=adaptive_emergency_finalize used_pages=74 high_pages=216 low_pages=178 wakeup_seq=41 notify_open_total=28 gate_state=OPEN',
                'bench_q3_v1 result=success backpressure_gate_state=THROTTLED backpressure_enter_throttled_total=41 backpressure_exit_throttled_total=40',
                'runtime_mechanism_v1 reason_tag=LOCAL_DURABLE_STAGE result=published mode=local_durable wal_allocated_bytes=1048576 wal_segments_removed=2 wal_bytes_removed=2097152 backpressure_gate_state=OPEN',
                '[Recover] wait_ms=12',
                'random noise line that should disappear',
                'terminate called after throwing an instance of std::runtime_error',
            ],
        )

        self.assertIn('[Config] Pool: 134217728, Page: 1048576, Persistence: localstack', output)
        self.assertIn('[Worker][Config] component=worker key=TACHYON_UPLOAD_PARALLELISM value=4 source=env', output)
        self.assertIn('[Worker][PressureAuthority] event=terminal_open', output)
        self.assertIn('[Worker][Backpressure] event=notify_open', output)
        self.assertIn('bench_q3_v1 result=success', output)
        self.assertIn('runtime_mechanism_v1 reason_tag=LOCAL_DURABLE_STAGE', output)
        self.assertIn('wait_ms=12', output)
        self.assertIn('terminate called after throwing an instance', output)
        self.assertNotIn('lt2_read_miss_v1 stage=handler_start', output)
        self.assertNotIn('lt2_read_miss_v1 stage=dispatcher_pop', output)
        self.assertNotIn('random noise line that should disappear', output)

    def test_bench_mode_keeps_result_and_failure_contract_and_drops_raw_read_miss_trace(self) -> None:
        output = self.run_filter(
            'bench',
            [
                'PHASE warmup start=1',
                '[Shim][Backpressure] event=enter_throttled used_pages=217 high_pages=216 low_pages=178 wakeup_seq=40 gate_state=THROTTLED',
                '[Shim][ReadMissWait] event=queue_read_miss timeout_ms=30000 page_offset=1048576 meta_offset=123 cursor=7 file_offset=1048576 path=/tachyon/data.bin',
                '[Shim] Read Miss! Triggering download for page at offset 1048576',
                '[Shim][ReadMissWait] event=timeout phase=queue_read_miss timeout_ms=30000 waited_ms=30009 page_offset=1048576 path=/tachyon/data.bin',
                '[Shim][ReadMissWait] event=authority_fail wait_phase=queue_read_miss episode_id=28 owner=WORKER authority_phase=TERMINAL terminal_outcome=EXPLICIT_FAIL terminal_errno=28 authority_errno=28 original_failure_errno=28 original_failure_class=1347569235 original_failure_signature=99 page_offset=1048576 path=/tachyon/data.bin',
                'benchmark: Connection timed out while waiting for fd lock',
                'RESULT throughput_mib_per_s=12.5 elapsed_seconds=120 transfer_bytes=1048576 logical_write_bytes=524288 write_ops=1 read_ops=1 seq_read_ops=0 rand_read_ops=1 hot_write_ops=1 cold_write_ops=0 mixed_read_verify_ok=1 mixed_read_verify_samples=1 mixed_read_verify_mismatches=0 mixed_read_verify_sample_stride=1 mixed_read_verify_expected_tag_bytes=16 write_p95_us=1 write_p99_us=2 read_p95_us=3 read_p99_us=4 fsync_p95_us=5 fsync_p99_us=6',
                'random bench line that should disappear',
            ],
        )

        self.assertIn('PHASE warmup start=1', output)
        self.assertIn('[Shim][Backpressure] event=enter_throttled', output)
        self.assertIn('[Shim][ReadMissWait] event=timeout', output)
        self.assertIn('[Shim][ReadMissWait] event=authority_fail', output)
        self.assertIn('original_failure_class=1347569235', output)
        self.assertIn('benchmark: Connection timed out while waiting for fd lock', output)
        self.assertIn('RESULT throughput_mib_per_s=12.5', output)
        self.assertNotIn('[Shim][ReadMissWait] event=queue_read_miss', output)
        self.assertNotIn('[Shim] Read Miss! Triggering download', output)
        self.assertNotIn('random bench line that should disappear', output)


if __name__ == '__main__':
    raise SystemExit(unittest.main())
