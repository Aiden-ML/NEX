"""Worker entry point for durable data-platform processing tasks."""

from __future__ import annotations

import logging
import math
import os
import tempfile
from pathlib import Path
from threading import Event

from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import TimeoutError as RedisTimeoutError

from agentic_rag.api.app import create_app
from agentic_rag.contracts import Principal
from agentic_rag.data_platform.contracts import JobStatus
from agentic_rag.data_platform.jobs import JobBusy, LeaseLost
from agentic_rag.data_platform.queue import QueueMessage
from agentic_rag.runtime.config import AppSettings

LOGGER = logging.getLogger(__name__)


class DataPlatformWorker:
    """Consume queued document tasks and apply bounded retry policy."""

    def __init__(
        self, service, queue, *, consumer: str, heartbeat_path: str | None = None
    ) -> None:
        self._service = service
        self._queue = queue
        self._consumer = consumer
        default_path = Path(tempfile.gettempdir()) / "agentic-rag-worker.heartbeat"
        self._heartbeat_path = Path(
            heartbeat_path
            or os.getenv("AGENTIC_RAG_WORKER_HEARTBEAT_FILE", str(default_path))
        )
        self._touch_heartbeat()

    def run_once(self, timeout_seconds: int = 5) -> bool:
        """Receive at most one task, retaining pending delivery on unsafe outcomes.

        Return whether a message was received, including deferred deliveries.
        Queue and heartbeat failures propagate to the caller.
        """

        self._touch_heartbeat()
        self._service.collect_orphan_originals()
        self._service.dispatch_pending()
        message = self._queue.receive(timeout_seconds)
        if message is None:
            self._touch_heartbeat()
            return False
        self._handle(message)
        self._touch_heartbeat()
        return True

    def _touch_heartbeat(self) -> None:
        """Record that the worker loop is alive for the container probe."""

        self._heartbeat_path.parent.mkdir(parents=True, exist_ok=True)
        self._heartbeat_path.touch()

    def run_forever(
        self, *, stop_event: Event | None = None, error_delay_seconds: float = 1
    ) -> None:
        """Consume until stopped, retrying Redis disconnects on the same worker.

        Network errors wait before retrying and log no provider error body.
        Other failures propagate for supervisor recovery, including database
        connection loss. KeyboardInterrupt propagates to the CLI's shutdown.
        stop_event supports bounded service shutdown; its wait is interruptible.
        """
        if not math.isfinite(error_delay_seconds) or error_delay_seconds <= 0:
            raise ValueError("Worker retry delay must be finite and positive")
        stop_event = stop_event or Event()
        while not stop_event.is_set():
            try:
                self.run_once()
            except (RedisConnectionError, RedisTimeoutError) as exc:
                LOGGER.warning(
                    "worker Redis connection deferred",
                    extra={"error_type": type(exc).__name__},
                )
                stop_event.wait(error_delay_seconds)

    def _handle(self, message: QueueMessage) -> None:
        """ACK completed or durably retried work; defer conflicts and uncertainty."""

        task = message.task
        if task.operation not in {"process_document", "delete_document"}:
            LOGGER.error(
                "unsupported data platform task operation",
                extra={"job_id": task.job_id, "error_type": "UnsupportedOperation"},
            )
            return
        principal = Principal(
            tenant_id=task.tenant_id, user_id=f"worker:{self._consumer}", is_system=True
        )
        try:
            if task.operation == "delete_document":
                self._service.delete_version(principal, task.version_id, task.job_id)
            else:
                self._service.process_document(principal, task.version_id, task.job_id)
        except (JobBusy, LeaseLost) as exc:
            LOGGER.info(
                "data platform task deferred",
                extra={"job_id": task.job_id, "error_type": type(exc).__name__},
            )
            return
        except Exception as exc:  # noqa: BLE001 - provider failures need safe retry handling
            LOGGER.error(
                "data platform task failed",
                extra={"job_id": task.job_id, "error_type": type(exc).__name__},
            )
            if not self._retry_or_is_terminal(principal, task.job_id):
                return
        self._queue.acknowledge(message)

    def _retry_or_is_terminal(self, principal: Principal, job_id: str) -> bool:
        """Allow ACK after durable retry acceptance or a confirmed terminal state.

        DataPlatformService commits a retry and its outbox intent atomically;
        queue unavailability can defer that delivery without losing the retry.
        Retry lease conflicts and unreadable state always leave delivery pending.
        Log only exception types, since provider errors may contain credentials.
        """

        try:
            self._service.retry_job(principal, job_id)
            return True
        except (JobBusy, LeaseLost) as exc:
            LOGGER.info(
                "data platform task retry deferred",
                extra={"job_id": job_id, "error_type": type(exc).__name__},
            )
            return False
        except Exception as exc:  # noqa: BLE001 - dispatch failure requires a durable read
            LOGGER.error(
                "data platform task retry was not scheduled",
                extra={"job_id": job_id, "error_type": type(exc).__name__},
            )
        try:
            job = self._service.get_job(principal, job_id)
        except Exception as exc:  # noqa: BLE001 - unreadable state must remain pending
            LOGGER.error(
                "data platform task status could not be read",
                extra={"job_id": job_id, "error_type": type(exc).__name__},
            )
            return False
        return job.status in {JobStatus.SUCCEEDED, JobStatus.CANCELLED} or (
            job.status == JobStatus.FAILED and job.attempt >= job.max_attempts
        )


def main() -> None:
    """Run the worker using the same settings and stores as the API."""

    settings = AppSettings.from_env()
    app = create_app(settings)
    state = app.state.platform
    if state.queue is None:
        raise RuntimeError("AGENTIC_RAG_QUEUE_URL is required for the worker")
    worker = DataPlatformWorker(
        state.data_service,
        state.queue,
        consumer=settings.queue_consumer,
    )
    try:
        worker.run_forever()
    except KeyboardInterrupt:
        LOGGER.info("data platform worker stopped")
    finally:
        state.queue.close()
        state.database.close()


if __name__ == "__main__":
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
    main()
