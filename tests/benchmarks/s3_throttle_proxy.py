#!/usr/bin/env python3
from __future__ import annotations

import argparse
import asyncio
import json
import pathlib
import signal
import time
from dataclasses import dataclass
from typing import Any, Dict, Optional


MIB_BYTES = 1024 * 1024
DEFAULT_CHUNK_BYTES = 64 * 1024


@dataclass
class TokenBucket:
    rate_bytes_per_sec: float
    capacity_bytes: float
    tokens: Optional[float] = None
    last_time: float = 0.0

    def __post_init__(self) -> None:
        if self.rate_bytes_per_sec <= 0.0:
            raise ValueError("rate_bytes_per_sec must be positive")
        if self.capacity_bytes <= 0.0:
            raise ValueError("capacity_bytes must be positive")
        if self.tokens is None:
            self.tokens = float(self.capacity_bytes)

    def reserve(self, byte_count: int, now: float) -> float:
        if byte_count <= 0:
            return 0.0
        assert self.tokens is not None
        elapsed = max(0.0, now - self.last_time)
        self.tokens = min(self.capacity_bytes, self.tokens + elapsed * self.rate_bytes_per_sec)
        self.last_time = now
        if float(byte_count) <= self.tokens:
            self.tokens -= float(byte_count)
            return 0.0
        deficit = float(byte_count) - self.tokens
        wait_seconds = deficit / self.rate_bytes_per_sec
        self.tokens = 0.0
        self.last_time = now + wait_seconds
        return wait_seconds


def build_ready_payload(
    *,
    listen_host: str,
    listen_port: int,
    upstream_host: str,
    upstream_port: int,
    rate_limit_mib_per_s: float,
) -> Dict[str, Any]:
    return {
        "listen_host": listen_host,
        "listen_port": int(listen_port),
        "listen_endpoint": f"http://{listen_host}:{listen_port}",
        "upstream_host": upstream_host,
        "upstream_port": int(upstream_port),
        "upstream_endpoint": f"http://{upstream_host}:{upstream_port}",
        "rate_limit_mib_per_s": float(rate_limit_mib_per_s),
    }


class ProxyRuntime:
    def __init__(self, rate_mib_per_s: float) -> None:
        rate_bytes_per_sec = float(rate_mib_per_s) * float(MIB_BYTES)
        self.bucket = TokenBucket(rate_bytes_per_sec=rate_bytes_per_sec, capacity_bytes=float(DEFAULT_CHUNK_BYTES))
        self.bucket_lock = asyncio.Lock()
        self.client_to_upstream_bytes = 0
        self.upstream_to_client_bytes = 0
        self.throttle_sleep_seconds = 0.0
        self.accepted_connections = 0
        self.closed_connections = 0
        self.start_time = time.monotonic()

    async def throttle_upload(self, byte_count: int) -> None:
        async with self.bucket_lock:
            wait_seconds = self.bucket.reserve(byte_count, now=time.monotonic())
        if wait_seconds > 0.0:
            self.throttle_sleep_seconds += wait_seconds
            await asyncio.sleep(wait_seconds)

    def metrics_payload(self) -> Dict[str, Any]:
        elapsed = max(0.0, time.monotonic() - self.start_time)
        return {
            "client_to_upstream_bytes": self.client_to_upstream_bytes,
            "upstream_to_client_bytes": self.upstream_to_client_bytes,
            "throttle_sleep_seconds": self.throttle_sleep_seconds,
            "accepted_connections": self.accepted_connections,
            "closed_connections": self.closed_connections,
            "elapsed_seconds": elapsed,
            "client_to_upstream_mib_per_s": 0.0 if elapsed <= 0.0 else self.client_to_upstream_bytes / float(MIB_BYTES) / elapsed,
        }


async def pipe_client_to_upstream(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    runtime: ProxyRuntime,
) -> None:
    while True:
        chunk = await reader.read(DEFAULT_CHUNK_BYTES)
        if not chunk:
            break
        await runtime.throttle_upload(len(chunk))
        runtime.client_to_upstream_bytes += len(chunk)
        writer.write(chunk)
        await writer.drain()
    try:
        writer.write_eof()
    except (AttributeError, OSError):
        pass


async def pipe_upstream_to_client(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    runtime: ProxyRuntime,
) -> None:
    while True:
        chunk = await reader.read(DEFAULT_CHUNK_BYTES)
        if not chunk:
            break
        runtime.upstream_to_client_bytes += len(chunk)
        writer.write(chunk)
        await writer.drain()


async def handle_connection(
    client_reader: asyncio.StreamReader,
    client_writer: asyncio.StreamWriter,
    *,
    upstream_host: str,
    upstream_port: int,
    runtime: ProxyRuntime,
) -> None:
    runtime.accepted_connections += 1
    upstream_reader: Optional[asyncio.StreamReader] = None
    upstream_writer: Optional[asyncio.StreamWriter] = None
    try:
        upstream_reader, upstream_writer = await asyncio.open_connection(upstream_host, upstream_port)
        upload_task = asyncio.create_task(pipe_client_to_upstream(client_reader, upstream_writer, runtime))
        download_task = asyncio.create_task(pipe_upstream_to_client(upstream_reader, client_writer, runtime))
        done, pending = await asyncio.wait(
            {upload_task, download_task},
            return_when=asyncio.FIRST_EXCEPTION,
        )
        for task in done:
            exc = task.exception()
            if exc is not None:
                raise exc
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
    finally:
        runtime.closed_connections += 1
        if upstream_writer is not None:
            upstream_writer.close()
            await upstream_writer.wait_closed()
        client_writer.close()
        await client_writer.wait_closed()


async def run_proxy(args: argparse.Namespace) -> int:
    runtime = ProxyRuntime(rate_mib_per_s=float(args.rate_mib_per_s))
    stop_event = asyncio.Event()

    async def _handler(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await handle_connection(
            reader,
            writer,
            upstream_host=str(args.upstream_host),
            upstream_port=int(args.upstream_port),
            runtime=runtime,
        )

    server = await asyncio.start_server(_handler, host=str(args.listen_host), port=int(args.listen_port))
    sockets = server.sockets or []
    if not sockets:
        raise RuntimeError("proxy server did not bind any socket")
    listen_port = int(sockets[0].getsockname()[1])
    ready_payload = build_ready_payload(
        listen_host=str(args.listen_host),
        listen_port=listen_port,
        upstream_host=str(args.upstream_host),
        upstream_port=int(args.upstream_port),
        rate_limit_mib_per_s=float(args.rate_mib_per_s),
    )
    pathlib.Path(args.ready_json).write_text(json.dumps(ready_payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            pass

    try:
        await stop_event.wait()
    finally:
        server.close()
        await server.wait_closed()
        pathlib.Path(args.metrics_json).write_text(
            json.dumps(runtime.metrics_payload(), indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
    return 0


def parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Throttle S3 upload traffic through a local TCP proxy.")
    parser.add_argument("--listen-host", default="127.0.0.1")
    parser.add_argument("--listen-port", type=int, default=0)
    parser.add_argument("--upstream-host", required=True)
    parser.add_argument("--upstream-port", type=int, required=True)
    parser.add_argument("--rate-mib-per-s", type=float, required=True)
    parser.add_argument("--ready-json", type=pathlib.Path, required=True)
    parser.add_argument("--metrics-json", type=pathlib.Path, required=True)
    return parser.parse_args(argv)


def main(argv: Optional[list[str]] = None) -> int:
    args = parse_args(argv)
    args.ready_json.parent.mkdir(parents=True, exist_ok=True)
    args.metrics_json.parent.mkdir(parents=True, exist_ok=True)
    return asyncio.run(run_proxy(args))


if __name__ == "__main__":
    raise SystemExit(main())
