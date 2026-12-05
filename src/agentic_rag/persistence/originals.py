"""Remote-original ledger shared by memory, SQLite and PostgreSQL stores.

Reservations precede remote PUTs. Catalog commits and cleanup scheduling share
the host's lock and transaction; this module never deletes remote objects.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from agentic_rag.data_platform.original_contracts import OriginalStatus, OriginalUpload
from agentic_rag.data_platform.original_storage import (
    _COLUMNS,
    _IDENTITY,
    _MUTABLE,
    _TIMESTAMPS,
    OriginalStorageMixin,
)

if TYPE_CHECKING:
    from agentic_rag.persistence.sqlite import SQLiteDatabase


ORIGINALS_SCHEMA = """
CREATE TABLE IF NOT EXISTS original_uploads (
    raw_object_id TEXT PRIMARY KEY NOT NULL,
    tenant_id TEXT NOT NULL, source_id TEXT NOT NULL,
    document_key TEXT NOT NULL, uploader_id TEXT NOT NULL,
    store_id TEXT NOT NULL, object_key TEXT NOT NULL,
    size_bytes INTEGER NOT NULL CHECK (size_bytes BETWEEN 1 AND 8388608),
    sha256 TEXT NOT NULL CHECK (length(sha256) = 64),
    cleanup_at TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('pending', 'committed', 'retired')),
    cleanup_attempts INTEGER NOT NULL CHECK (cleanup_attempts >= 0),
    last_error TEXT, cleaned_at TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
    FOREIGN KEY (source_id) REFERENCES data_sources (id)
);
CREATE INDEX IF NOT EXISTS idx_original_uploads_due
    ON original_uploads (cleanup_at, raw_object_id)
    WHERE status IN ('pending', 'retired');
"""


class SQLOriginalsMixin(OriginalStorageMixin):
    """Portable SQL hooks using the host's existing intake connection/savepoints."""

    _database: SQLiteDatabase

    @property
    def _original_lock(self):
        return self._database._lock

    def _find_original_upload(self, raw_id: str) -> OriginalUpload | None:
        rows = self._database.fetch_all(
            "SELECT * FROM original_uploads WHERE raw_object_id = ?", (raw_id,)
        )
        return _original_upload(rows[0]) if rows else None

    def _write_original_upload(self, upload: OriginalUpload) -> None:
        # Immutable columns never appear in SET. The guard also rejects ID
        # takeover if a writer outside this mixin races the advisory lock.
        assignments = ", ".join(f"{name} = excluded.{name}" for name in _MUTABLE)
        identity = " AND ".join(
            f"original_uploads.{name} = excluded.{name}" for name in _IDENTITY
        )
        self._database.execute(
            f"""INSERT INTO original_uploads ({", ".join(_COLUMNS)})
            VALUES ({", ".join("?" for _ in _COLUMNS)})
            ON CONFLICT (raw_object_id) DO UPDATE SET {assignments}
            WHERE {identity}
              AND (original_uploads.status = 'pending'
                OR original_uploads.status = excluded.status)
            """,
            tuple(_encode_value(getattr(upload, name)) for name in _COLUMNS),
        )
        stored = self._find_original_upload(upload.raw_object_id)
        if stored != upload:
            raise ValueError("Conflicting original reservation write")

    def _due_original_uploads(self, now: datetime, limit: int) -> list[OriginalUpload]:
        return [
            _original_upload(row)
            for row in self._database.fetch_all(
                """SELECT * FROM original_uploads
                WHERE status IN ('pending', 'retired') AND cleanup_at <= ?
                ORDER BY cleanup_at, raw_object_id LIMIT ?""",
                (_encode_value(now), limit),
            )
        ]

    def _has_global_raw_reference(self, raw_id: str) -> bool:
        return bool(
            self._database.fetch_one(
                """SELECT (EXISTS (SELECT 1 FROM raw_objects WHERE id = ?)
                    OR EXISTS (SELECT 1 FROM document_versions WHERE raw_object_id = ?))
                    AS has_reference""",
                (raw_id, raw_id),
            )["has_reference"]
        )

    def _has_upload_revision(self, upload: OriginalUpload) -> bool:
        return bool(
            self._database.fetch_one(
                """SELECT EXISTS (SELECT 1 FROM document_versions
                   WHERE tenant_id = ? AND document_key = ?
                     AND raw_object_id = ? AND source_id = ?) AS has_reference""",
                (
                    upload.tenant_id,
                    upload.document_key,
                    upload.raw_object_id,
                    upload.source_id,
                ),
            )["has_reference"]
        )


def _encode_value(value: Any) -> Any:
    """Use fixed-width UTC text for SQL time ordering across timezone offsets."""
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat(timespec="microseconds")
    if isinstance(value, OriginalStatus):
        return value.value
    return value


def _original_upload(row: Any) -> OriginalUpload:
    """Decode SQLite rows or PostgreSQL mappings into the unchanged contract."""
    values = {name: row[name] for name in _COLUMNS}
    values["status"] = OriginalStatus(values["status"])
    for name in _TIMESTAMPS:
        if values[name] is not None:
            values[name] = datetime.fromisoformat(values[name])
    return OriginalUpload(**values)
