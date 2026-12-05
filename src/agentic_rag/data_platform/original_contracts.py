"""Durable remote-original reservations and persistent orphan cleanup tombstones."""

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from agentic_rag.data_platform.contracts import utc_now


class OriginalStatus(StrEnum):
    """Referenced originals are retained; retired reservations stay eligible for cleanup."""

    PENDING = "pending"
    COMMITTED = "committed"
    RETIRED = "retired"


@dataclass(frozen=True, slots=True)
class OriginalUpload:
    """Persist before PUT, commit with the catalog, retire before orphan deletion.

    Identity, uploader, backend/key, size, digest and created_at never change.
    RETIRED is a durable deletion intent, not proof that no late PUT can arrive;
    cleanup_at schedules periodic rechecks even after cleaned_at is recorded.
    Credentials and file bytes never belong in this record.
    """

    raw_object_id: str
    tenant_id: str
    source_id: str
    document_key: str
    uploader_id: str
    store_id: str
    object_key: str
    size_bytes: int
    sha256: str
    cleanup_at: datetime
    status: OriginalStatus = OriginalStatus.PENDING
    cleanup_attempts: int = 0
    last_error: str | None = None
    cleaned_at: datetime | None = None
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)
