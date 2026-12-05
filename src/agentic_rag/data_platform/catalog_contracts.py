"""Bounded, body-free catalog requests and pages, independent of HTTP/storage."""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from agentic_rag.data_platform.contracts import DocumentStatus, JobStatus

SourceCategory = Literal["knowledge", "databases"]


@dataclass(frozen=True, slots=True)
class CatalogQuery:
    """Select visible latest revisions, with literal case-sensitive substring search.

    Pagination uses document_key ascending and excludes after_key. Filters apply
    to the latest revision, so deleting it never exposes an older revision as
    current. A page is a current-state read, not a cross-request snapshot.
    """

    source_id: str | None = None
    status: DocumentStatus | None = None
    job_status: JobStatus | None = None
    query: str | None = None
    after_key: str | None = None
    limit: int = 50
    source_category: SourceCategory | None = None

    def __post_init__(self) -> None:
        validate_page_limit(self.limit)
        if self.source_category not in (None, "knowledge", "databases"):
            raise ValueError("Invalid source category")
        for name, maximum in (("source_id", 256), ("query", 200), ("after_key", 500)):
            value = getattr(self, name)
            if value is not None:
                validate_catalog_text(value, maximum)
        if self.status is not None and not isinstance(self.status, DocumentStatus):
            raise ValueError("Catalog status must be a DocumentStatus")
        if self.job_status is not None and not isinstance(self.job_status, JobStatus):
            raise ValueError("Catalog job_status must be a JobStatus")


@dataclass(frozen=True, slots=True)
class CatalogJob:
    """Latest task state; detailed error/retry/delivery inspection uses the job API."""

    id: str
    operation: str
    status: JobStatus
    attempt: int
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class CatalogEntry:
    """Authorized metadata and the caller's edit permission, without document bodies."""

    id: str
    source_id: str
    document_key: str
    version: int
    name: str
    content_type: str
    status: DocumentStatus
    created_at: datetime
    published_at: datetime | None
    raw_object_id: str
    sha256: str | None
    original_size_bytes: int | None
    original_storage: str
    quality_status: str | None
    job: CatalogJob | None
    can_edit: bool


@dataclass(frozen=True, slots=True)
class CatalogPage:
    """Only visible items contribute to pagination; no tenant-wide total is exposed."""

    items: tuple[CatalogEntry, ...]
    next_after_key: str | None


@dataclass(frozen=True, slots=True)
class VersionPage:
    """Descending revisions of one already authorized document, including tombstones."""

    items: tuple[CatalogEntry, ...]
    next_before_version: int | None


def validate_catalog_text(value: str, maximum: int) -> None:
    """Reject empty, NUL-containing or excessive query values before storage I/O."""
    if (
        not isinstance(value, str)
        or not value.strip()
        or "\x00" in value
        or len(value) > maximum
    ):
        raise ValueError("Invalid catalog query text")


def validate_page_limit(limit: int) -> None:
    """Bound every public page to 1..100; bool is not an integer page size."""
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("Catalog page limit must be an integer in 1..100")


def validate_history(document_key: str, before_version: int | None, limit: int) -> None:
    """Validate revision pagination before any store queries."""
    validate_catalog_text(document_key, 500)
    validate_revision_page(before_version, limit)


def validate_revision_page(before_version: int | None, limit: int) -> None:
    """Bound revision cursors to the production integer version range."""
    validate_page_limit(limit)
    if before_version is not None and (
        type(before_version) is not int or not 1 <= before_version <= 2147483647
    ):
        raise ValueError("Catalog before_version must be a positive INTEGER")


def quality_status(report: dict) -> str | None:
    """Return only the known quality state, excluding arbitrary custom report values."""
    status = report.get("status") if isinstance(report, dict) else None
    return (
        status
        if isinstance(status, str) and status in {"passed", "rejected", "unknown"}
        else None
    )
