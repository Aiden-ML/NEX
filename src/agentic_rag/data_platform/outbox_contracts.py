"""Durable queue-delivery intent, separate from document execution attempts."""

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from agentic_rag.data_platform.contracts import utc_now


class DispatchStatus(StrEnum):
    """A pending intent is delivered to Redis or cancelled as obsolete."""

    PENDING = "pending"
    DELIVERED = "delivered"
    CANCELLED = "cancelled"


@dataclass(frozen=True, slots=True)
class OutboxMessage:
    """One immutable job-attempt identity with mutable transport delivery state.

    Persist with the job transaction, before any queue I/O. available_at controls
    bounded transport backoff; delivery_attempts never consumes job retry budget.
    DELIVERED means the queue accepted a task, not that processing has succeeded.
    The trusted relay may cancel obsolete attempts; this is not user cancellation.
    """

    id: str
    tenant_id: str
    job_id: str
    version_id: str
    operation: str
    job_attempt: int
    status: DispatchStatus = DispatchStatus.PENDING
    delivery_attempts: int = 0
    available_at: datetime = field(default_factory=utc_now)
    created_at: datetime = field(default_factory=utc_now)
    delivered_at: datetime | None = None
    last_error: str | None = None


@dataclass(frozen=True, slots=True)
class OutboxBacklog:
    """Pending delivery counts for a caller's visible documents in one source."""

    pending: int
    ready: int
    retrying: int
    oldest_created_at: datetime | None
    next_available_at: datetime | None
