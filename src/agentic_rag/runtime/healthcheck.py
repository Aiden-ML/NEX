"""Container healthcheck for API and worker process modes."""

from __future__ import annotations

import os
import time
import urllib.request
from pathlib import Path

DEFAULT_HEARTBEAT_PATH = "/tmp/agentic-rag-worker.heartbeat"
COLLECTION_HEARTBEAT_PATH = "/tmp/agentic-rag-source-collector.heartbeat"


def is_worker_process(command_line: bytes) -> bool:
    """Return whether the PID 1 command is the data-platform worker."""

    return b"agentic_rag.data_platform.worker" in command_line


def worker_is_ready(
    heartbeat_path: str | Path | None = None,
    *,
    now: float | None = None,
    max_age_seconds: float = 30.0,
) -> bool:
    """Check that a worker heartbeat exists and is newer than the probe window."""

    path = Path(
        heartbeat_path
        or os.getenv("AGENTIC_RAG_WORKER_HEARTBEAT_FILE", DEFAULT_HEARTBEAT_PATH)
    )
    if not path.exists():
        return False
    current_time = time.time() if now is None else now
    return current_time - path.stat().st_mtime < max_age_seconds


def api_is_ready() -> bool:
    """Check the API dependency-readiness endpoint from inside the container."""

    try:
        urllib.request.urlopen(
            "http://127.0.0.1:8000/health/ready",
            timeout=3,
        ).read()
    except OSError:
        return False
    return True


def main() -> int:
    """Select the health probe based on the process running as PID 1."""

    command_line_path = Path("/proc/1/cmdline")
    command_line = command_line_path.read_bytes() if command_line_path.exists() else b""
    if b"agentic_rag.runtime.collection_scheduler" in command_line:
        return int(not worker_is_ready(COLLECTION_HEARTBEAT_PATH, max_age_seconds=600))
    return int(
        not (worker_is_ready() if is_worker_process(command_line) else api_is_ready())
    )


if __name__ == "__main__":
    raise SystemExit(main())
