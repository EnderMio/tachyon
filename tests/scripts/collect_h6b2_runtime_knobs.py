#!/usr/bin/env python3
"""Collect runtime knob evidence for H6B2 single-session lanes."""

from __future__ import annotations

import argparse
import pathlib
import re
import struct
import sys


TACHYON_MAGIC = 0x54414348
S3_MULTIPART_MIN_PART_SIZE = 5 * 1024 * 1024
S3_MULTIPART_PREFERRED_PART_SIZE = 8 * 1024 * 1024

PAGE_SIZE_RE = re.compile(r"\[Config\] Pool:\s*(\d+), Page:\s*(\d+), Persistence:")
PART_SIZE_RE = re.compile(
    r"\[Worker\]\[Config\] component=worker key=TACHYON_S3_MULTIPART_PART_SIZE_BYTES value=(\d+) source=([^\s]+)"
)
UPLOAD_PARALLELISM_RE = re.compile(
    r"\[Worker\]\[Config\] component=worker key=TACHYON_UPLOAD_PARALLELISM value=(\d+) source=([^\s]+)"
)
PAGE_SIZE_CONTEXT_RE = re.compile(r"\bpage_size=(\d+)\b")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker-log", required=True, help="Path to single_session_worker.log")
    parser.add_argument(
        "--shm-path",
        default="",
        help="Optional shared-memory file path used as a page-size fallback when the log lacks the debug marker.",
    )
    return parser.parse_args()


def read_worker_log(worker_log: pathlib.Path) -> dict[str, object]:
    result: dict[str, object] = {
        "effective_page_size_bytes": "N/A",
        "effective_page_size_source": "N/A",
        "effective_page_size_marker_count": 0,
        "effective_part_size_bytes": "N/A",
        "effective_part_size_source": "N/A",
        "effective_part_size_marker_count": 0,
        "effective_upload_parallelism": "N/A",
        "effective_upload_parallelism_source": "N/A",
        "effective_upload_parallelism_marker_count": 0,
    }
    if not worker_log.is_file():
        return result

    page_size = None
    page_source = "N/A"
    page_markers = 0
    page_size_from_part_marker = None
    page_context_source = "N/A"
    page_context_markers = 0
    part_size = None
    part_source = "N/A"
    part_markers = 0
    upload_parallelism = None
    upload_source = "N/A"
    upload_markers = 0

    with worker_log.open("r", encoding="utf-8", errors="replace") as fp:
        for line in fp:
            page_match = PAGE_SIZE_RE.search(line)
            if page_match:
                page_size = int(page_match.group(2))
                page_source = "worker_debug_log"
                page_markers += 1

            part_match = PART_SIZE_RE.search(line)
            if part_match:
                part_size = int(part_match.group(1))
                part_source = f"worker_runtime_config_log:{part_match.group(2)}"
                part_markers += 1
                page_context_match = PAGE_SIZE_CONTEXT_RE.search(line)
                if page_context_match:
                    page_size_from_part_marker = int(page_context_match.group(1))
                    page_context_source = (
                        f"worker_runtime_config_log:part_size_page_context:{part_match.group(2)}"
                    )
                    page_context_markers += 1

            upload_match = UPLOAD_PARALLELISM_RE.search(line)
            if upload_match:
                upload_parallelism = int(upload_match.group(1))
                upload_source = f"worker_runtime_config_log:{upload_match.group(2)}"
                upload_markers += 1

    if page_size is not None:
        result["effective_page_size_bytes"] = page_size
        result["effective_page_size_source"] = page_source
        result["effective_page_size_marker_count"] = page_markers
    elif page_size_from_part_marker is not None:
        result["effective_page_size_bytes"] = page_size_from_part_marker
        result["effective_page_size_source"] = page_context_source
        result["effective_page_size_marker_count"] = page_context_markers

    if part_size is not None:
        result["effective_part_size_bytes"] = part_size
        result["effective_part_size_source"] = part_source
        result["effective_part_size_marker_count"] = part_markers

    if upload_parallelism is not None:
        result["effective_upload_parallelism"] = upload_parallelism
        result["effective_upload_parallelism_source"] = upload_source
        result["effective_upload_parallelism_marker_count"] = upload_markers

    return result


def read_page_size_from_shm(shm_path: pathlib.Path) -> int | None:
    if not shm_path.is_file():
        return None
    try:
        with shm_path.open("rb") as fp:
            header = fp.read(16)
    except OSError:
        return None
    if len(header) < 12:
        return None
    magic, _version, page_size = struct.unpack("<III", header[:12])
    if magic != TACHYON_MAGIC or page_size <= 0:
        return None
    return int(page_size)


def compute_part_size_bytes(page_size: int) -> int:
    part_size = max(S3_MULTIPART_MIN_PART_SIZE, page_size)
    if part_size < S3_MULTIPART_PREFERRED_PART_SIZE:
        aligned_preferred = (
            (S3_MULTIPART_PREFERRED_PART_SIZE + page_size - 1) // page_size
        ) * page_size
        part_size = max(part_size, aligned_preferred)
    return max(part_size, S3_MULTIPART_MIN_PART_SIZE)


def main() -> int:
    args = parse_args()
    worker_log = pathlib.Path(args.worker_log)
    evidence = read_worker_log(worker_log)

    page_size = evidence["effective_page_size_bytes"]
    if page_size == "N/A" and args.shm_path:
        shm_page_size = read_page_size_from_shm(pathlib.Path(args.shm_path))
        if shm_page_size is not None:
            evidence["effective_page_size_bytes"] = shm_page_size
            evidence["effective_page_size_source"] = "shm_superblock"
            evidence["effective_page_size_marker_count"] = 1
            page_size = shm_page_size

    if evidence["effective_part_size_bytes"] == "N/A" and page_size != "N/A":
        part_size = compute_part_size_bytes(int(page_size))
        evidence["effective_part_size_bytes"] = part_size
        evidence["effective_part_size_source"] = (
            f"derived_from_effective_page_size:{evidence['effective_page_size_source']}"
        )
        evidence["effective_part_size_marker_count"] = evidence[
            "effective_page_size_marker_count"
        ]

    evidence["runtime_knob_evidence_source"] = ",".join(
        (
            f"page_size:{evidence['effective_page_size_source']}",
            f"part_size:{evidence['effective_part_size_source']}",
            f"upload_parallelism:{evidence['effective_upload_parallelism_source']}",
        )
    )
    evidence["runtime_knob_evidence_marker_count"] = (
        int(evidence["effective_page_size_marker_count"])
        + int(evidence["effective_part_size_marker_count"])
        + int(evidence["effective_upload_parallelism_marker_count"])
    )

    evidence["runtime_knob_evidence_ok"] = int(
        evidence["effective_page_size_bytes"] != "N/A"
        and evidence["effective_part_size_bytes"] != "N/A"
        and evidence["effective_upload_parallelism"] != "N/A"
    )

    for key in (
        "runtime_knob_evidence_ok",
        "runtime_knob_evidence_source",
        "runtime_knob_evidence_marker_count",
        "effective_page_size_bytes",
        "effective_page_size_source",
        "effective_page_size_marker_count",
        "effective_part_size_bytes",
        "effective_part_size_source",
        "effective_part_size_marker_count",
        "effective_upload_parallelism",
        "effective_upload_parallelism_source",
        "effective_upload_parallelism_marker_count",
    ):
        sys.stdout.write(f"{key}={evidence[key]}\n")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
