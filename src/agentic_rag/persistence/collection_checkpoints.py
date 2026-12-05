"""Private HTTP checkpoint storage shared by SQLite and PostgreSQL."""

from agentic_rag.data_platform.collection_checkpoint import (
    CollectionCheckpoint,
    collection_document_key,
)

COLLECTION_CHECKPOINT_SCHEMA = """
CREATE TABLE IF NOT EXISTS collection_checkpoints (
    tenant_id TEXT NOT NULL, source_id TEXT NOT NULL,
    binding_fingerprint TEXT NOT NULL, version_id TEXT NOT NULL,
    etag TEXT, sha256 TEXT NOT NULL, size_bytes INTEGER NOT NULL CHECK(size_bytes > 0),
    PRIMARY KEY (tenant_id, source_id)
);
"""

_CURRENT_HEAD = """
v.status <> 'deleted' AND NOT EXISTS (
    SELECT 1 FROM document_versions newer
    WHERE newer.tenant_id = v.tenant_id AND newer.document_key = v.document_key
      AND newer.version > v.version
)
"""


class SQLCollectionCheckpointMixin:
    """Access private checkpoint rows on the caller's document transaction."""

    def get_collection_checkpoint(
        self, tenant_id: str, source_id: str
    ) -> CollectionCheckpoint | None:
        """Read only a checkpoint whose collected version is still current."""
        rows = self._database.fetch_all(
            """SELECT c.* FROM collection_checkpoints c
                JOIN document_versions v ON v.id = c.version_id
                    AND v.tenant_id = c.tenant_id AND v.source_id = c.source_id
                WHERE c.tenant_id = ? AND c.source_id = ? AND v.document_key = ? AND """
            + _CURRENT_HEAD,
            (tenant_id, source_id, collection_document_key(source_id)),
        )
        return CollectionCheckpoint(**dict(rows[0])) if rows else None

    def save_collection_checkpoint(self, checkpoint: CollectionCheckpoint) -> None:
        """Attach a checkpoint only if its accepted version is still current."""
        self._database.execute(
            """INSERT INTO collection_checkpoints
                    (tenant_id, source_id, binding_fingerprint, version_id, etag, sha256, size_bytes)
                SELECT v.tenant_id, v.source_id, ?, v.id, ?, ?, ?
                FROM document_versions v
                WHERE v.tenant_id = ? AND v.source_id = ? AND v.id = ? AND v.document_key = ? AND """
            + _CURRENT_HEAD
            + """ ON CONFLICT (tenant_id, source_id) DO UPDATE SET
                    binding_fingerprint = excluded.binding_fingerprint,
                    version_id = excluded.version_id, etag = excluded.etag,
                    sha256 = excluded.sha256, size_bytes = excluded.size_bytes""",
            (
                checkpoint.binding_fingerprint,
                checkpoint.etag,
                checkpoint.sha256,
                checkpoint.size_bytes,
                checkpoint.tenant_id,
                checkpoint.source_id,
                checkpoint.version_id,
                collection_document_key(checkpoint.source_id),
            ),
        )
