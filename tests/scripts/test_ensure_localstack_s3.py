#!/usr/bin/env python3
from __future__ import annotations

import pathlib
import sys
import tempfile
import unittest
import urllib.error
from unittest import mock


SCRIPT_DIR = pathlib.Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import ensure_localstack_s3


class EnsureLocalstackContainerEnvTest(unittest.TestCase):
    def test_ensure_container_running_propagates_auth_token_to_container(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            repo_root = pathlib.Path(tmp_dir)
            runtime_root = repo_root / "runtime"
            captured: dict[str, object] = {}

            def fake_run_capture(cmd, *, cwd, env, timeout=180):
                del cwd, timeout
                command = list(cmd)
                if command[:3] == ["docker", "inspect", "-f"]:
                    return mock.Mock(returncode=1, stdout="", stderr="")
                if command[:3] == ["docker", "run", "-d"]:
                    captured["cmd"] = command
                    captured["env"] = dict(env)
                    return mock.Mock(returncode=0, stdout="container-id\n", stderr="")
                raise AssertionError(f"unexpected command: {command}")

            with mock.patch.object(ensure_localstack_s3.shutil, "which", return_value="/usr/bin/docker"), \
                    mock.patch.object(ensure_localstack_s3, "run_capture", side_effect=fake_run_capture):
                result = ensure_localstack_s3.ensure_container_running(
                    repo_root=repo_root,
                    env={"LOCALSTACK_AUTH_TOKEN": "token-123"},
                    container_name="tachyon-localstack-s3",
                    image="localstack/localstack:latest",
                    runtime_root=runtime_root,
                )

        self.assertEqual(result["status"], "ok")
        run_cmd = captured["cmd"]
        self.assertIn("-e", run_cmd)
        self.assertIn("LOCALSTACK_AUTH_TOKEN=token-123", run_cmd)


class EnsureLocalstackReadinessTest(unittest.TestCase):
    def test_wait_for_localstack_s3_retries_connection_reset_until_service_ready(self) -> None:
        responses = [
            ConnectionResetError(104, "Connection reset by peer"),
            mock.Mock(
                __enter__=mock.Mock(return_value=mock.Mock(read=mock.Mock(return_value=b'{"services":{"s3":"running"}}'))),
                __exit__=mock.Mock(return_value=False),
            ),
        ]

        def fake_urlopen(url, timeout=5):
            del url, timeout
            result = responses.pop(0)
            if isinstance(result, BaseException):
                raise result
            return result

        with mock.patch.object(ensure_localstack_s3.urllib.request, "urlopen", side_effect=fake_urlopen), \
                mock.patch.object(ensure_localstack_s3.time, "sleep", return_value=None):
            result = ensure_localstack_s3.wait_for_localstack_s3("http://127.0.0.1:4566", timeout_sec=2)

        self.assertEqual(result["status"], "ok")


if __name__ == "__main__":
    raise SystemExit(unittest.main())
