"""Tenant-scoped contracts for the data middle platform."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import uuid4

from agentic_rag.contracts import Principal


def utc_now() -> datetime:
    """Return a timezone-aware UTC timestamp for persisted records."""

    return datetime.now(UTC)


def new_id(prefix: str) -> str:
    """Create a readable platform identifier."""

    return f"{prefix}_{uuid4().hex}"


class SourceKind(StrEnum):
    """Persisted source categories; changing these string values requires data compatibility."""

    FILE = "file"
    DATABASE = "database"
    ENTERPRISE_SYSTEM = "enterprise_system"
    WEB = "web"


class JobStatus(StrEnum):
    """Persisted processing-attempt states; cancelled work is distinct from failed work."""

    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class DocumentStatus(StrEnum):
    """Document visibility lifecycle: drafts are unpublished and deleted versions are tombstoned."""

    DRAFT = "draft"
    PUBLISHED = "published"
    DELETED = "deleted"


@dataclass(frozen=True, slots=True)
class DataSource:
    """Registered data source, always owned by exactly one tenant."""

    id: str
    tenant_id: str
    name: str
    kind: SourceKind
    endpoint: str | None = None
    read_only: bool = True
    metadata: Mapping[str, Any] = field(default_factory=dict)
    created_at: datetime = field(default_factory=utc_now)


@dataclass(frozen=True, slots=True)
class RawObject:
    """Immutable raw input retained before parsing or cleaning."""

    id: str
    tenant_id: str
    source_id: str
    name: str
    content_type: str
    content: bytes
    sha256: str
    created_at: datetime = field(default_factory=utc_now)


@dataclass(frozen=True, slots=True)
class DocumentVersion:
    """Versioned, processed representation of one raw object."""

    id: str
    tenant_id: str
    source_id: str
    raw_object_id: str
    document_key: str
    version: int
    name: str
    content_type: str
    cleaned_text: str = ""
    status: DocumentStatus = DocumentStatus.DRAFT
    metadata: Mapping[str, Any] = field(default_factory=dict)
    cleaning_report: Mapping[str, Any] = field(default_factory=dict)
    created_at: datetime = field(default_factory=utc_now)
    published_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class Chunk:
    """Indexable text unit linked to a document version."""

    id: str
    tenant_id: str
    document_version_id: str
    ordinal: int
    text: str
    metadata: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ProcessingJob:
    """Durable state for an asynchronous data operation."""

    id: str
    tenant_id: str
    operation: str
    resource_id: str
    status: JobStatus = JobStatus.QUEUED
    attempt: int = 0
    max_attempts: int = 3
    error: str | None = None
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)


@dataclass(frozen=True, slots=True)
class ExecutionLease:
    """Worker ownership token and expiry, stored separately from job state."""

    job_id: str
    tenant_id: str
    token: str
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class LineageEvent:
    """One auditable edge in the data processing graph."""

    id: str
    tenant_id: str
    job_id: str
    event_type: str
    input_ids: tuple[str, ...]
    output_ids: tuple[str, ...]
    metadata: Mapping[str, Any] = field(default_factory=dict)
    created_at: datetime = field(default_factory=utc_now)


def require_tenant(principal: Principal, tenant_id: str) -> None:
    """Reject a cross-tenant access before touching a stored object."""

    if principal.tenant_id != tenant_id:
        raise PermissionError("resource belongs to another tenant")
