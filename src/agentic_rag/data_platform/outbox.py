"""Transactional delivery intent and a bounded, crash-recoverable Redis relay.

The caller records intent in the same transaction as a queued job. The relay
holds the document guard across queue I/O, never a SQL transaction. A crash
after enqueue but before marking delivery can repeat a message; execution
leases and terminal idempotency handle that unavoidable at-least-once window.
"""

import logging
from dataclasses import replace
from datetime import datetime, timedelta
from uuid import NAMESPACE_URL, uuid5

from agentic_rag.data_platform.contracts import (
    DocumentStatus,
    JobStatus,
    ProcessingJob,
    utc_now,
)
from agentic_rag.data_platform.jobs import JobService
from agentic_rag.data_platform.outbox_contracts import DispatchStatus, OutboxMessage
from agentic_rag.data_platform.queue import JobQueue, ProcessingTask
from agentic_rag.data_platform.store import DataPlatformStore

LOGGER = logging.getLogger(__name__)


def delivery_id(job: ProcessingJob) -> str:
    """Return the stable intent ID for a tenant/job execution attempt."""
    identity = uuid5(
        NAMESPACE_URL, f"processing-delivery:{job.tenant_id}:{job.id}:{job.attempt}"
    )
    return f"delivery_{identity.hex}"


class OutboxRelay:
    """Record one intent per execution attempt and replay due intents in batches.

    Store enumeration is an internal, cross-tenant worker privilege. Do not
    expose it through tenant APIs. Queue errors retain pending intent with
    capped exponential backoff; only safe exception types are persisted/logged.
    """

    def __init__(self, store: DataPlatformStore, queue: JobQueue) -> None:
        self._store, self._queue = store, queue

    def record(self, job: ProcessingJob) -> OutboxMessage:
        """Persist intent inside the caller's job transaction; performs no I/O.

        Repeating the same job attempt returns its existing record unchanged.
        The caller must commit the outermost unit before invoking dispatch.
        """
        message_id = delivery_id(job)
        try:
            return self._store.get_outbox(job.tenant_id, message_id)
        except KeyError:
            message = OutboxMessage(
                message_id,
                job.tenant_id,
                job.id,
                job.resource_id,
                job.operation,
                job.attempt,
            )
            self._store.save_outbox(message)
            return message

    def dispatch(
        self, tenant_id: str, message_id: str, *, now: datetime | None = None
    ) -> bool:
        """Deliver one due intent; return True only for an accepted queue write.

        Concurrent relays re-read under the document guard. Queue failure returns
        False after durable backoff. Database/validation errors propagate, leaving
        uncertain delivery eligible for replay. Process interruption propagates.
        """
        now = now or utc_now()
        message = self._store.get_outbox(tenant_id, message_id)
        version = self._store.get_version(tenant_id, message.version_id)
        with self._store.document_guard(tenant_id, version.document_key):
            message = self._store.get_outbox(tenant_id, message_id)
            if message.status != DispatchStatus.PENDING or message.available_at > now:
                return False
            job = self._store.get_job(tenant_id, message.job_id)
            version = self._store.get_version(tenant_id, message.version_id)
            deleted = (
                version.status == DocumentStatus.DELETED
                and message.operation == "process_document"
            )
            obsolete = (
                job.attempt != message.job_attempt
                or job.status in (JobStatus.SUCCEEDED, JobStatus.CANCELLED)
                or (job.status == JobStatus.FAILED and job.attempt >= job.max_attempts)
            )
            if deleted or obsolete:
                with self._store.document_transaction(tenant_id, version.document_key):
                    if deleted:
                        JobService(self._store).cancel_deleted(tenant_id, job.id)
                    self._store.save_outbox(
                        replace(message, status=DispatchStatus.CANCELLED)
                    )
                return False
            try:
                self._queue.enqueue(
                    ProcessingTask(tenant_id, job.id, version.id, job.operation)
                )
            except Exception as exc:  # noqa: BLE001 - transport failures keep durable intent
                attempts = message.delivery_attempts + 1
                updated = replace(
                    message,
                    delivery_attempts=attempts,
                    available_at=now
                    + timedelta(seconds=min(2 ** min(attempts, 6), 60)),
                    last_error=f"Queue delivery failed ({type(exc).__name__})",
                )
                with self._store.document_transaction(tenant_id, version.document_key):
                    self._store.save_outbox(updated)
                LOGGER.warning(
                    "outbox delivery deferred",
                    extra={"job_id": job.id, "error_type": type(exc).__name__},
                )
                return False
            with self._store.document_transaction(tenant_id, version.document_key):
                self._store.save_outbox(
                    replace(
                        message,
                        status=DispatchStatus.DELIVERED,
                        delivery_attempts=message.delivery_attempts + 1,
                        delivered_at=now,
                        last_error=None,
                    )
                )
            return True

    def flush(self, *, limit: int = 32, now: datetime | None = None) -> int:
        """Replay a bounded due batch across tenants; return accepted write count.

        Listing failures propagate. An individual storage/record failure is logged
        safely and does not hide other records. A transport failure ends this
        batch after persisting backoff, avoiding repeated network timeout waits.
        """
        now = now or utc_now()
        delivered = 0
        for message in self._store.list_pending_outbox(now=now, limit=limit):
            try:
                accepted = self.dispatch(message.tenant_id, message.id, now=now)
                delivered += accepted
                if not accepted:
                    current = self._store.get_outbox(message.tenant_id, message.id)
                    if current.status == DispatchStatus.PENDING and current.last_error:
                        # One failed transport probe per batch avoids multiplying
                        # network deadlines by the batch size during an outage.
                        break
            except Exception as exc:  # noqa: BLE001 - isolate one replay without losing it
                LOGGER.error(
                    "outbox replay failed",
                    extra={"job_id": message.job_id, "error_type": type(exc).__name__},
                )
        return delivered
