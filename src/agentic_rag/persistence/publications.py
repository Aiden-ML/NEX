"""Publication ledger on the existing SQLite/PostgreSQL intake connection."""

import json
from datetime import UTC, datetime

from agentic_rag.data_platform.publication_contracts import (
    IndexPublication,
    PublicationStatus,
)
from agentic_rag.data_platform.publication_storage import (
    COLUMNS,
    IDENTITY,
    MUTABLE,
    PublicationStorageMixin,
)

PUBLICATIONS_SCHEMA = """
CREATE TABLE IF NOT EXISTS index_publications (
    version_id TEXT NOT NULL, tenant_id TEXT NOT NULL, source_id TEXT NOT NULL,
    document_key TEXT NOT NULL, owner_id TEXT NOT NULL,
    upstream_user_id TEXT NOT NULL, store_id TEXT NOT NULL,
    kb_name TEXT NOT NULL, external_record_id TEXT NOT NULL,
    payload_sha256 TEXT NOT NULL CHECK (length(payload_sha256) = 64),
    chunk_ids TEXT NOT NULL, status TEXT NOT NULL CHECK (status IN
        ('planned', 'creating', 'create_rejected', 'kb_ready', 'pushing', 'submitted', 'indexed', 'deleting', 'deleted')),
    kb_id TEXT, record_id TEXT, content_rev TEXT, last_error TEXT,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
    PRIMARY KEY (store_id, version_id),
    UNIQUE (store_id, record_id),
    FOREIGN KEY (version_id) REFERENCES document_versions (id)
);
CREATE INDEX IF NOT EXISTS idx_publications_tenant ON index_publications (tenant_id, store_id, status);
"""


class SQLPublicationMixin(PublicationStorageMixin):
    """SQL hooks; one savepoint contains each validation and state transition."""

    @property
    def _publication_lock(self):
        return self._database._lock

    def _find_publication(self, store_id, version_id):
        rows = self._database.fetch_all(
            "SELECT * FROM index_publications WHERE store_id = ? AND version_id = ?",
            (store_id, version_id),
        )
        return _decode(rows[0]) if rows else None

    def _find_record_publication(self, store_id, record_id):
        rows = self._database.fetch_all(
            "SELECT * FROM index_publications WHERE store_id = ? AND record_id = ?",
            (store_id, record_id),
        )
        return _decode(rows[0]) if rows else None

    def _write_publication(self, value):
        assignments = ", ".join(f"{name} = excluded.{name}" for name in MUTABLE)
        identity = " AND ".join(
            f"index_publications.{name} = excluded.{name}" for name in IDENTITY
        )
        self._database.execute(
            f"""INSERT INTO index_publications ({", ".join(COLUMNS)})
            VALUES ({", ".join("?" for _ in COLUMNS)})
            ON CONFLICT (store_id, version_id) DO UPDATE SET {assignments} WHERE {identity}""",
            tuple(_encode(getattr(value, name)) for name in COLUMNS),
        )
        if self._find_publication(value.store_id, value.version_id) != value:
            raise ValueError("Publication identity conflict")


def _encode(value):
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat(timespec="microseconds")
    if isinstance(value, tuple):
        return json.dumps(value, separators=(",", ":"))
    return value


def _decode(row):
    values = {name: row[name] for name in COLUMNS}
    values.update(
        status=PublicationStatus(values["status"]),
        chunk_ids=tuple(json.loads(values["chunk_ids"])),
    )
    for name in ("created_at", "updated_at"):
        values[name] = datetime.fromisoformat(values[name])
    return IndexPublication(**values)
