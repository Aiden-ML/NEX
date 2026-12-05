"""Durable upstream publication intent; never store credentials or document bodies."""

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from agentic_rag.data_platform.contracts import utc_now


class PublicationStatus(StrEnum):
    """Unknown KB creation stays CREATING until reconciled, never blindly retried."""

    PLANNED = "planned"
    CREATING = "creating"
    CREATE_REJECTED = "create_rejected"
    KB_READY = "kb_ready"
    PUSHING = "pushing"
    SUBMITTED = "submitted"
    INDEXED = "indexed"
    DELETING = "deleting"
    DELETED = "deleted"


@dataclass(frozen=True, slots=True)
class IndexPublication:
    """One immutable local revision mapped to one immutable native blocks push.

    Identity, target/account, deterministic names, payload digest and ordered
    local chunk ids never change. Remote ids are bound once. SUBMITTED means
    accepted, INDEXED requires separate native status verification; neither
    replaces local PUBLISHED or authorization checks. A deletion intent persists
    before remote I/O, and DELETED cannot revive. Tokens/bodies never belong here.
    """

    version_id: str
    tenant_id: str
    source_id: str
    document_key: str
    owner_id: str
    upstream_user_id: str
    store_id: str
    kb_name: str
    external_record_id: str
    payload_sha256: str
    chunk_ids: tuple[str, ...]
    status: PublicationStatus = PublicationStatus.PLANNED
    kb_id: str | None = None
    record_id: str | None = None
    content_rev: str | None = None
    last_error: str | None = None
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)
