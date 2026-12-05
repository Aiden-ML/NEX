"""Shared original-ledger state, validation and in-memory storage hooks.

This core module depends only on contracts. Persistence adapters supply SQL hooks
without pulling the persistence package into the in-memory store import graph.
"""

from __future__ import annotations

import re
from dataclasses import fields
from datetime import datetime

from agentic_rag.data_platform.original_contracts import OriginalStatus, OriginalUpload

_COLUMNS = tuple(field.name for field in fields(OriginalUpload))
_MUTABLE = (
    "status",
    "cleanup_attempts",
    "last_error",
    "cleaned_at",
    "updated_at",
    "cleanup_at",
)
_IDENTITY = tuple(name for name in _COLUMNS if name not in _MUTABLE)
_TIMESTAMPS = ("cleanup_at", "cleaned_at", "created_at", "updated_at")


class OriginalStorageMixin:
    """Common validation and state machine; hosts provide locked storage hooks.

    The host supplies source and raw metadata reads, a matching-version check,
    and a reentrant transaction. All reads and writes use the same store lock.
    """

    def save_original_upload(self, upload: OriginalUpload) -> None:
        """Save an owned reservation or update only cleanup/state fields.

        Missing sources raise KeyError, foreign sources/IDs PermissionError,
        invalid input or transitions ValueError. COMMITTED requires matching
        empty-body raw metadata and a corresponding version, regardless of its
        lifecycle status. The caller commits job/outbox in the outer transaction.
        RETIRED cannot revive; later references do not prevent scheduling rechecks.
        """
        _validate_upload(upload)
        # A global raw-ID lock also serializes different tenants on PostgreSQL.
        with self.document_transaction("", f"original-upload:{upload.raw_object_id}"):
            existing = self._find_original_upload(upload.raw_object_id)
            _validate_transition(upload, existing)
            self.get_source(upload.tenant_id, upload.source_id)
            if upload.status == OriginalStatus.COMMITTED:
                self._require_original_catalog(upload)
            if (
                upload.status == OriginalStatus.RETIRED
                and (existing is None or existing.status != OriginalStatus.RETIRED)
                and self.has_raw_reference(upload.tenant_id, upload.raw_object_id)
            ):
                raise ValueError("Referenced originals cannot be retired")
            self._write_original_upload(upload)

    def get_original_upload(
        self, tenant_id: str, raw_object_id: str
    ) -> OriginalUpload | None:
        """Return an owned reservation; missing and foreign identities return None."""
        with self._original_lock:
            upload = self._find_original_upload(raw_object_id)
            return upload if upload and upload.tenant_id == tenant_id else None

    def list_due_original_uploads(
        self, *, now: datetime, limit: int = 1
    ) -> list[OriginalUpload]:
        """Read global PENDING/RETIRED candidates ordered by cleanup_at/raw ID.

        now must be aware, limit an integer in 1..1000 (otherwise ValueError).
        Includes cleaned tombstones for late-PUT rechecks. Does not claim work or
        prove it unreferenced: the cleanup caller must check references again.
        """
        _validate_timestamp(now)
        if type(limit) is not int or not 1 <= limit <= 1000:
            raise ValueError("Original cleanup limit must be an integer in 1..1000")
        with self._original_lock:
            return self._due_original_uploads(now, limit)

    def has_raw_reference(self, tenant_id: str, raw_id: str) -> bool:
        """Protect any raw metadata OR version reference, including foreign rows.

        tenant_id identifies the cleanup caller, not a filter: raw IDs are global.
        Document status never makes bytes safe to delete. Storage/query errors
        propagate so a failed lookup cannot authorize deletion.
        """
        with self._original_lock:
            return self._has_global_raw_reference(raw_id)

    def _require_original_catalog(self, upload: OriginalUpload) -> None:
        """Reject committing bytes without this reservation's catalog metadata."""
        try:
            raw = self.get_raw_object(upload.tenant_id, upload.raw_object_id)
        except KeyError as exc:
            raise ValueError("Committed original requires raw metadata") from exc
        if (
            raw.source_id != upload.source_id
            or raw.sha256.lower() != upload.sha256.lower()
            or raw.content != b""
        ):
            raise ValueError("Original raw metadata does not match reservation")
        if not self._has_upload_revision(upload):
            raise ValueError("Committed original requires a matching document version")


class MemoryOriginalsMixin(OriginalStorageMixin):
    """Dictionary hooks; the host includes original_uploads in rollback snapshots."""

    original_uploads: dict[str, OriginalUpload]

    @property
    def _original_lock(self):
        return self._lock

    def _find_original_upload(self, raw_id: str) -> OriginalUpload | None:
        return self.original_uploads.get(raw_id)

    def _write_original_upload(self, upload: OriginalUpload) -> None:
        self.original_uploads[upload.raw_object_id] = upload

    def _has_upload_revision(self, upload: OriginalUpload) -> bool:
        return any(
            version.tenant_id == upload.tenant_id
            and version.document_key == upload.document_key
            and version.raw_object_id == upload.raw_object_id
            and version.source_id == upload.source_id
            for version in self.versions.values()
        )

    def _due_original_uploads(self, now: datetime, limit: int) -> list[OriginalUpload]:
        return sorted(
            (
                upload
                for upload in self.original_uploads.values()
                if upload.status in (OriginalStatus.PENDING, OriginalStatus.RETIRED)
                and upload.cleanup_at <= now
            ),
            key=lambda upload: (upload.cleanup_at, upload.raw_object_id),
        )[:limit]

    def _has_global_raw_reference(self, raw_id: str) -> bool:
        return raw_id in self.raw_objects or any(
            version.raw_object_id == raw_id for version in self.versions.values()
        )


def _validate_timestamp(value: datetime) -> None:
    """Require aware times before encoding or comparing cleanup deadlines."""
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("Original timestamps must be timezone-aware datetimes")


def _validate_upload(upload: OriginalUpload) -> None:
    """Bound every persisted input without normalizing immutable identity.

    IDs/store_id allow 256 characters, document keys 500, object keys 1024 UTF-8
    bytes, errors 4096 characters, and positive sizes at most 8 MiB. Counters fit
    PostgreSQL INTEGER. All present timestamps must include a timezone.
    """
    for name in _IDENTITY:
        if name in ("size_bytes", "sha256", "created_at"):
            continue
        value = getattr(upload, name)
        maximum = (
            1024 if name == "object_key" else 500 if name == "document_key" else 256
        )
        if (
            not isinstance(value, str)
            or not value.strip()
            or "\x00" in value
            or len(value) > maximum
            or (name == "object_key" and len(value.encode("utf-8")) > maximum)
        ):
            raise ValueError(f"Invalid original {name} (maximum {maximum})")
    if type(upload.size_bytes) is not int or not 1 <= upload.size_bytes <= 8 * 1024**2:
        raise ValueError("Original size_bytes must be an integer in 1..8 MiB")
    if not isinstance(upload.sha256, str) or not re.fullmatch(
        r"[0-9a-fA-F]{64}", upload.sha256
    ):
        raise ValueError("Original sha256 must contain 64 hexadecimal characters")
    OriginalStatus(upload.status)
    if (
        type(upload.cleanup_attempts) is not int
        or not 0 <= upload.cleanup_attempts <= 2**31 - 1
    ):
        raise ValueError("Original cleanup_attempts must be a nonnegative INTEGER")
    if upload.last_error is not None and (
        not isinstance(upload.last_error, str)
        or len(upload.last_error) > 4096
        or "\x00" in upload.last_error
    ):
        raise ValueError("Original last_error must be text of at most 4096 characters")
    for name in _TIMESTAMPS:
        value = getattr(upload, name)
        if name != "cleaned_at" or value is not None:
            _validate_timestamp(value)


def _validate_transition(
    upload: OriginalUpload, existing: OriginalUpload | None
) -> None:
    """Preserve all identity fields, especially creation time, and prevent revival."""
    if existing is None:
        return
    if upload.tenant_id != existing.tenant_id:
        raise PermissionError("Original reservation belongs to another tenant")
    if any(getattr(upload, name) != getattr(existing, name) for name in _IDENTITY):
        raise ValueError("Original reservation identity cannot change")
    if (
        existing.status == OriginalStatus.RETIRED
        and upload.status != OriginalStatus.RETIRED
    ) or (
        existing.status == OriginalStatus.COMMITTED
        and upload.status != OriginalStatus.COMMITTED
    ):
        raise ValueError("Original reservation cannot return to an earlier state")
