"""Shared SQLite/PostgreSQL dispatch mapping on the intake database connection."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from agentic_rag.contracts import Principal
from agentic_rag.data_platform.outbox_contracts import (
    DispatchStatus,
    OutboxBacklog,
    OutboxMessage,
)
from agentic_rag.data_platform.store import _validate_outbox, _validate_outbox_limit
from agentic_rag.persistence.catalog import (
    DOCUMENT_VISIBILITY_SQL,
    document_visibility_parameters,
)

if TYPE_CHECKING:
    from agentic_rag.persistence.sqlite import SQLiteDatabase


OUTBOX_ARCHIVE_TABLE = "processing_outbox_archive"

# Keep the positional layout identical so a move can copy raw SQL values.
_OUTBOX_COLUMNS = """(
    id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, job_id TEXT NOT NULL,
    version_id TEXT NOT NULL, operation TEXT NOT NULL,
    job_attempt INTEGER NOT NULL CHECK (job_attempt >= 0),
    status TEXT NOT NULL,
    delivery_attempts INTEGER NOT NULL CHECK (delivery_attempts >= 0),
    available_at TEXT NOT NULL, created_at TEXT NOT NULL,
    delivered_at TEXT, last_error TEXT,
    UNIQUE (job_id, job_attempt)
)"""

OUTBOX_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS processing_outbox {_OUTBOX_COLUMNS};
CREATE INDEX IF NOT EXISTS idx_outbox_pending
    ON processing_outbox (available_at, created_at, id) WHERE status = 'pending';
"""

OUTBOX_ARCHIVE_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {OUTBOX_ARCHIVE_TABLE} {_OUTBOX_COLUMNS};
CREATE INDEX IF NOT EXISTS idx_outbox_archive_candidates
    ON processing_outbox (tenant_id, delivered_at, id) WHERE status = 'delivered';
"""

_OUTBOX_BY_ID = f"""
SELECT * FROM processing_outbox WHERE id = ?
UNION ALL
SELECT * FROM {OUTBOX_ARCHIVE_TABLE} WHERE id = ?
"""

# A higher intent must belong to this exact job/version and represent a
# recorded attempt no later than the job's current attempt. Any lease blocks a
# move, including an expired or malformed lease linked by the global job ID.
_ARCHIVE_CANDIDATES = """
SELECT o.id, o.job_id, v.document_key
FROM processing_outbox o
JOIN processing_jobs j ON j.id = o.job_id AND j.tenant_id = o.tenant_id
    AND j.resource_id = o.version_id AND j.operation = o.operation
JOIN document_versions v ON v.id = o.version_id AND v.tenant_id = o.tenant_id
WHERE o.tenant_id = ? AND o.status = 'delivered' AND o.delivered_at < ?
    AND o.job_attempt < j.attempt
    AND (j.status IN ('succeeded', 'cancelled')
        OR (j.status = 'failed' AND j.attempt >= j.max_attempts))
    AND NOT EXISTS (SELECT 1 FROM processing_leases l WHERE l.job_id = j.id)
    AND EXISTS (
        SELECT 1 FROM processing_outbox newer
        WHERE newer.job_id = o.job_id AND newer.tenant_id = o.tenant_id
            AND newer.version_id = o.version_id AND newer.operation = o.operation
            AND newer.job_attempt > o.job_attempt AND newer.job_attempt <= j.attempt
            AND newer.status IN ('pending', 'delivered', 'cancelled')
    )
"""


@dataclass(frozen=True, slots=True)
class OutboxArchiveResult:
    """Initial eligible matches and moves committed by one archive invocation."""

    selected: int
    moved: int


class SQLOutboxMixin:
    """Add dispatch methods before DataPlatformStore in the concrete store MRO.

    The host supplies _database, get_job, document_guard and document_transaction.
    Regular writes reuse caller transactions. Archive moves each own a transaction.
    """

    _database: SQLiteDatabase

    def save_outbox(self, message: OutboxMessage) -> None:
        """Validate then upsert transport state, preserving all identity columns.

        Serialize identity checks across the hot and archive tables and reject
        writes to an archived ID. The guarded upsert preserves active identity.
        """
        with self.document_transaction(message.tenant_id, message.job_id):
            job = self.get_job(message.tenant_id, message.job_id)
            self._database.lock_outbox_id(message.id)
            archived = self._database.fetch_all(
                f"SELECT tenant_id FROM {OUTBOX_ARCHIVE_TABLE} WHERE id = ?",
                (message.id,),
            )
            if archived:
                if archived[0]["tenant_id"] != message.tenant_id:
                    raise PermissionError("resource belongs to another tenant")
                raise ValueError("Archived outbox messages cannot be updated")
            rows = self._database.fetch_all(
                "SELECT * FROM processing_outbox WHERE id = ?", (message.id,)
            )
            _validate_outbox(message, job, _outbox_message(rows[0]) if rows else None)
            duplicates = self._database.fetch_all(
                f"""SELECT id FROM processing_outbox
                WHERE job_id = ? AND job_attempt = ? AND id <> ?
                UNION ALL
                SELECT id FROM {OUTBOX_ARCHIVE_TABLE}
                WHERE job_id = ? AND job_attempt = ?""",
                (
                    message.job_id,
                    message.job_attempt,
                    message.id,
                    message.job_id,
                    message.job_attempt,
                ),
            )
            if duplicates:
                raise ValueError("Outbox job attempt already exists")
            self._database.execute(
                """INSERT INTO processing_outbox VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (id) DO UPDATE SET
                    status = excluded.status,
                    delivery_attempts = excluded.delivery_attempts,
                    available_at = excluded.available_at,
                    delivered_at = excluded.delivered_at,
                    last_error = excluded.last_error
                WHERE processing_outbox.tenant_id = excluded.tenant_id
                  AND processing_outbox.job_id = excluded.job_id
                  AND processing_outbox.version_id = excluded.version_id
                  AND processing_outbox.operation = excluded.operation
                  AND processing_outbox.job_attempt = excluded.job_attempt
                  AND processing_outbox.created_at = excluded.created_at""",
                (
                    message.id,
                    message.tenant_id,
                    message.job_id,
                    message.version_id,
                    message.operation,
                    message.job_attempt,
                    DispatchStatus(message.status).value,
                    message.delivery_attempts,
                    _timestamp(message.available_at),
                    _timestamp(message.created_at),
                    _timestamp(message.delivered_at) if message.delivered_at else None,
                    message.last_error,
                ),
            )
            _validate_outbox(
                message, job, self.get_outbox(message.tenant_id, message.id)
            )

    def get_outbox(self, tenant_id: str, message_id: str) -> OutboxMessage:
        """Return an owned message, with the same missing/foreign errors as jobs."""
        row = self._database.fetch_one(_OUTBOX_BY_ID, (message_id, message_id))
        if row["tenant_id"] != tenant_id:
            raise PermissionError("resource belongs to another tenant")
        return _outbox_message(row)

    def archive_delivered_outbox(
        self, tenant_id: str, *, before: datetime, limit: int = 32, apply: bool = False
    ) -> OutboxArchiveResult:
        """Preview or move a tenant's eligible deliveries, oldest first.

        The cutoff requires a timezone and is exclusive. The batch size must
        be 1–256. Preview reads a single snapshot without creating guard files.
        Apply must run outside a transaction. Each move checks eligibility under
        the document guard and job lock, and commits independently. Invalid
        inputs raise ValueError. Storage errors propagate after rolling back
        the current move. Repeating the call can resume a partially moved batch.
        """
        if not isinstance(tenant_id, str) or not tenant_id.strip():
            raise ValueError("Outbox archive requires an explicit tenant ID")
        if type(limit) is not int or not 1 <= limit <= 256:
            raise ValueError(
                "Outbox archive limit must be an integer between 1 and 256"
            )
        if not isinstance(before, datetime) or before.utcoffset() is None:
            raise ValueError("Outbox archive cutoff must include a timezone")
        if type(apply) is not bool:
            raise ValueError("Outbox archive apply must be a boolean")
        cutoff = _timestamp(before)
        candidates = self._database.fetch_all(
            _ARCHIVE_CANDIDATES + " ORDER BY o.delivered_at, o.id LIMIT ?",
            (tenant_id, cutoff, limit),
        )
        moved = 0
        if apply:
            for candidate in candidates:
                if self._archive_outbox_candidate(
                    tenant_id,
                    cutoff,
                    candidate["id"],
                    candidate["job_id"],
                    candidate["document_key"],
                ):
                    moved += 1
        return OutboxArchiveResult(len(candidates), moved)

    def _archive_outbox_candidate(
        self,
        tenant_id: str,
        cutoff: str,
        message_id: str,
        job_id: str,
        document_key: str,
    ) -> bool:
        """Recheck under the normal lock order and move the exact stored row."""
        with (
            self.document_guard(tenant_id, document_key),
            self.document_transaction(tenant_id, job_id, require_outermost=True),
        ):
            self._database.lock_outbox_id(message_id)
            eligible = self._database.fetch_all(
                _ARCHIVE_CANDIDATES
                + " AND o.id = ? AND o.job_id = ? AND v.document_key = ?",
                (tenant_id, cutoff, message_id, job_id, document_key),
            )
            if not eligible:
                return False
            self._database.fetch_one(
                f"""INSERT INTO {OUTBOX_ARCHIVE_TABLE}
                SELECT * FROM processing_outbox WHERE id = ? RETURNING id""",
                (message_id,),
            )
            self._database.fetch_one(
                "DELETE FROM processing_outbox WHERE id = ? RETURNING id", (message_id,)
            )
        return True

    def list_pending_outbox(
        self, *, now: datetime, limit: int = 32
    ) -> list[OutboxMessage]:
        """Scan all tenants for the internal relay without mutating delivery state."""
        _validate_outbox_limit(limit)
        return [
            _outbox_message(row)
            for row in self._database.fetch_all(
                """SELECT * FROM processing_outbox
                WHERE status = ? AND available_at <= ?
                ORDER BY available_at, created_at, id LIMIT ?""",
                (DispatchStatus.PENDING.value, _timestamp(now), limit),
            )
        ]

    def get_job_delivery(self, tenant_id: str, job_id: str) -> OutboxMessage | None:
        """Read the latest intent, including the prior delivery used by recovery."""
        self.get_job(tenant_id, job_id)
        rows = self._database.fetch_all(
            """SELECT * FROM processing_outbox WHERE tenant_id = ? AND job_id = ?
            ORDER BY job_attempt DESC LIMIT 1""",
            (tenant_id, job_id),
        )
        return _outbox_message(rows[0]) if rows else None

    def get_source_outbox_backlog(
        self, principal: Principal, source_id: str, *, now: datetime
    ) -> OutboxBacklog:
        """Return a single aggregate row using the current ACL and job attempt."""
        stats = self._database.fetch_one(
            """SELECT COUNT(*) AS pending,
                COUNT(CASE WHEN o.available_at <= ? THEN 1 END) AS ready,
                COUNT(CASE WHEN o.delivery_attempts > 0 THEN 1 END) AS retrying,
                MIN(o.created_at) AS oldest_created_at,
                MIN(o.available_at) AS next_available_at
            FROM processing_outbox o
            JOIN document_versions v ON v.id = o.version_id AND v.tenant_id = o.tenant_id
            JOIN processing_jobs j ON j.id = o.job_id AND j.tenant_id = o.tenant_id
              AND j.resource_id = o.version_id AND j.operation = o.operation
              AND j.attempt = o.job_attempt
            WHERE o.status = 'pending' AND v.tenant_id = ? AND v.source_id = ?
              AND j.status NOT IN ('succeeded', 'cancelled')
              AND (j.status <> 'failed' OR j.attempt < j.max_attempts)
              AND (v.status <> 'deleted' OR o.operation <> 'process_document') AND """
            + DOCUMENT_VISIBILITY_SQL,
            (
                _timestamp(now),
                principal.tenant_id,
                source_id,
                *document_visibility_parameters(principal),
            ),
        )
        return OutboxBacklog(
            stats["pending"],
            stats["ready"],
            stats["retrying"],
            datetime.fromisoformat(stats["oldest_created_at"])
            if stats["oldest_created_at"]
            else None,
            datetime.fromisoformat(stats["next_available_at"])
            if stats["next_available_at"]
            else None,
        )


def _timestamp(value: datetime) -> str:
    """Use fixed-width UTC text so SQL ordering matches datetime ordering."""
    return value.astimezone(UTC).isoformat(timespec="microseconds")


def _outbox_message(row: Any) -> OutboxMessage:
    """Decode either a SQLite row or the shared PostgreSQL mapping."""
    return OutboxMessage(
        id=row["id"],
        tenant_id=row["tenant_id"],
        job_id=row["job_id"],
        version_id=row["version_id"],
        operation=row["operation"],
        job_attempt=row["job_attempt"],
        status=DispatchStatus(row["status"]),
        delivery_attempts=row["delivery_attempts"],
        available_at=datetime.fromisoformat(row["available_at"]),
        created_at=datetime.fromisoformat(row["created_at"]),
        delivered_at=(
            datetime.fromisoformat(row["delivered_at"]) if row["delivered_at"] else None
        ),
        last_error=row["last_error"],
    )
