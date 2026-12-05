"""Shared ACL schema and mapping on the intake SQLite/PostgreSQL connection.

SQL updates only mutable columns. Every permission write uses the resource's
document transaction key, so PostgreSQL guards and ACL writes serialize with
document lifecycle operations. No resource existence or authorization is inferred.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from agentic_rag.data_platform.access_contracts import (
    AccessAuditEvent,
    AccessRole,
    ResourceGrant,
    ResourceKind,
    ResourcePolicy,
)
from agentic_rag.data_platform.store import (
    _reject_owner_grant,
    _validate_access_event,
    _validate_access_limit,
    _validate_access_text,
    _validate_resource_grant,
    _validate_resource_policy,
)

if TYPE_CHECKING:
    from agentic_rag.persistence.sqlite import SQLiteDatabase


ACCESS_SCHEMA = """
CREATE TABLE IF NOT EXISTS resource_policies (
    tenant_id TEXT NOT NULL CHECK (length(trim(tenant_id)) BETWEEN 1 AND 256),
    kind TEXT NOT NULL CHECK (kind IN ('source', 'document')),
    resource_id TEXT NOT NULL CHECK (length(trim(resource_id)) BETWEEN 1 AND 500),
    owner_id TEXT NOT NULL CHECK (length(trim(owner_id)) BETWEEN 1 AND 256),
    parent_source_id TEXT,
    inherit_from_source INTEGER NOT NULL CHECK (inherit_from_source IN (0, 1)),
    created_at TEXT NOT NULL,
    PRIMARY KEY (tenant_id, kind, resource_id),
    CHECK ((kind = 'source' AND parent_source_id IS NULL AND inherit_from_source = 0)
        OR (kind = 'document' AND parent_source_id IS NOT NULL
            AND length(trim(parent_source_id)) BETWEEN 1 AND 500))
);
CREATE TABLE IF NOT EXISTS resource_grants (
    tenant_id TEXT NOT NULL, kind TEXT NOT NULL, resource_id TEXT NOT NULL,
    user_id TEXT NOT NULL CHECK (length(trim(user_id)) BETWEEN 1 AND 256),
    role TEXT NOT NULL CHECK (role IN ('reader', 'editor', 'manager')),
    PRIMARY KEY (tenant_id, kind, resource_id, user_id),
    FOREIGN KEY (tenant_id, kind, resource_id)
        REFERENCES resource_policies (tenant_id, kind, resource_id)
);
CREATE TABLE IF NOT EXISTS resource_access_events (
    id TEXT PRIMARY KEY CHECK (length(trim(id)) BETWEEN 1 AND 256),
    tenant_id TEXT NOT NULL, kind TEXT NOT NULL, resource_id TEXT NOT NULL,
    actor_id TEXT NOT NULL CHECK (length(trim(actor_id)) BETWEEN 1 AND 256),
    action TEXT NOT NULL CHECK (length(trim(action)) BETWEEN 1 AND 64),
    subject_id TEXT CHECK (subject_id IS NULL OR length(trim(subject_id)) BETWEEN 1 AND 256),
    role TEXT CHECK (role IS NULL OR role IN ('reader', 'editor', 'manager')),
    inherit_from_source INTEGER CHECK (inherit_from_source IS NULL OR inherit_from_source IN (0, 1)),
    created_at TEXT NOT NULL,
    FOREIGN KEY (tenant_id, kind, resource_id)
        REFERENCES resource_policies (tenant_id, kind, resource_id)
);
CREATE INDEX IF NOT EXISTS idx_resource_access_events_recent
    ON resource_access_events (tenant_id, kind, resource_id, created_at DESC, id DESC);
"""


class SQLAccessMixin:
    """Add ACL storage before DataPlatformStore in the concrete store MRO.

    The host provides _database and document_transaction; nested writes use
    savepoints on the existing connection and never commit the caller's unit.
    """

    _database: SQLiteDatabase

    def save_resource_policy(self, policy: ResourcePolicy) -> None:
        """Validate immutable ownership before and after a guarded upsert.

        The SQL conflict clause cannot replace owner, parent or creation time,
        including concurrent first inserts. A lost insert with a different
        identity raises ValueError and rolls back without changing its winner.
        """
        _validate_resource_policy(policy, None)
        with self.document_transaction(policy.tenant_id, policy.resource_id):
            existing = self.get_resource_policy(
                policy.tenant_id, policy.kind, policy.resource_id
            )
            _validate_resource_policy(policy, existing)
            self._database.execute(
                """INSERT INTO resource_policies VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (tenant_id, kind, resource_id) DO UPDATE SET
                    inherit_from_source = excluded.inherit_from_source
                WHERE resource_policies.owner_id = excluded.owner_id
                  AND (resource_policies.parent_source_id = excluded.parent_source_id
                    OR (resource_policies.parent_source_id IS NULL AND excluded.parent_source_id IS NULL))
                  AND resource_policies.created_at = excluded.created_at""",
                (
                    policy.tenant_id,
                    ResourceKind(policy.kind).value,
                    policy.resource_id,
                    policy.owner_id,
                    policy.parent_source_id,
                    int(policy.inherit_from_source),
                    _timestamp(policy.created_at),
                ),
            )
            _validate_resource_policy(
                policy,
                self.get_resource_policy(
                    policy.tenant_id, policy.kind, policy.resource_id
                ),
            )

    def get_resource_policy(
        self, tenant_id: str, kind: ResourceKind, resource_id: str
    ) -> ResourcePolicy | None:
        """Read only a composite tenant identity; never provision missing ACLs."""
        rows = self._database.fetch_all(
            "SELECT * FROM resource_policies WHERE tenant_id = ? AND kind = ? AND resource_id = ?",
            (tenant_id, ResourceKind(kind).value, resource_id),
        )
        return _resource_policy(rows[0]) if rows else None

    def save_resource_grant(self, grant: ResourceGrant) -> None:
        """Upsert only a role after verifying an existing non-owner policy."""
        with self.document_transaction(grant.tenant_id, grant.resource_id):
            policy = self.get_resource_policy(
                grant.tenant_id, grant.kind, grant.resource_id
            )
            _validate_resource_grant(grant, policy)
            self._database.execute(
                """INSERT INTO resource_grants VALUES (?, ?, ?, ?, ?)
                ON CONFLICT (tenant_id, kind, resource_id, user_id) DO UPDATE SET
                    role = excluded.role""",
                (
                    grant.tenant_id,
                    ResourceKind(grant.kind).value,
                    grant.resource_id,
                    grant.user_id,
                    AccessRole(grant.role).value,
                ),
            )

    def list_resource_grants(
        self, tenant_id: str, kind: ResourceKind, resource_id: str
    ) -> list[ResourceGrant]:
        """Return a tenant-scoped user_id-ordered snapshot."""
        return [
            ResourceGrant(
                row["tenant_id"],
                ResourceKind(row["kind"]),
                row["resource_id"],
                row["user_id"],
                AccessRole(row["role"]),
            )
            for row in self._database.fetch_all(
                """SELECT * FROM resource_grants
                WHERE tenant_id = ? AND kind = ? AND resource_id = ? ORDER BY user_id""",
                (tenant_id, ResourceKind(kind).value, resource_id),
            )
        ]

    def delete_resource_grant(
        self, tenant_id: str, kind: ResourceKind, resource_id: str, user_id: str
    ) -> None:
        """Delete only a non-owner grant; absence is a no-op, ownership is not."""
        _validate_access_text(user_id, "user_id")
        with self.document_transaction(tenant_id, resource_id):
            _reject_owner_grant(
                self.get_resource_policy(tenant_id, kind, resource_id), user_id
            )
            self._database.execute(
                """DELETE FROM resource_grants
                WHERE tenant_id = ? AND kind = ? AND resource_id = ? AND user_id = ?""",
                (tenant_id, ResourceKind(kind).value, resource_id, user_id),
            )

    def get_resource_grant(
        self, tenant_id: str, kind: ResourceKind, resource_id: str, user_id: str
    ) -> ResourceGrant | None:
        """Use the composite primary key for constant-size authorization reads."""
        rows = self._database.fetch_all(
            """SELECT * FROM resource_grants
            WHERE tenant_id = ? AND kind = ? AND resource_id = ? AND user_id = ?""",
            (tenant_id, ResourceKind(kind).value, resource_id, user_id),
        )
        if not rows:
            return None
        row = rows[0]
        return ResourceGrant(
            row["tenant_id"],
            ResourceKind(row["kind"]),
            row["resource_id"],
            row["user_id"],
            AccessRole(row["role"]),
        )

    def has_enterprise_source_access(
        self, tenant_id: str, source_id: str, user_id: str
    ) -> bool:
        """Check the same tenant-scoped readership view used by the catalog."""
        return bool(
            self._database.fetch_all(
                """SELECT 1 FROM enterprise_source_readers
                WHERE tenant_id = ? AND source_id = ? AND user_id = ? LIMIT 1""",
                (tenant_id, source_id, user_id),
            )
        )

    def save_access_event(self, event: AccessAuditEvent) -> None:
        """Insert once; duplicate IDs never replace even identical events."""
        _validate_access_event(event)
        with self.document_transaction(event.tenant_id, event.resource_id):
            if (
                self.get_resource_policy(event.tenant_id, event.kind, event.resource_id)
                is None
            ):
                raise KeyError("Resource policy was not found")
            rows = self._database.fetch_all(
                """INSERT INTO resource_access_events VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (id) DO NOTHING RETURNING id""",
                (
                    event.id,
                    event.tenant_id,
                    ResourceKind(event.kind).value,
                    event.resource_id,
                    event.actor_id,
                    event.action,
                    event.subject_id,
                    AccessRole(event.role).value if event.role is not None else None,
                    int(event.inherit_from_source)
                    if event.inherit_from_source is not None
                    else None,
                    _timestamp(event.created_at),
                ),
            )
            if not rows:
                raise ValueError("Access event already exists")

    def list_access_events(
        self, tenant_id: str, kind: ResourceKind, resource_id: str, *, limit: int = 100
    ) -> list[AccessAuditEvent]:
        """Read a bounded newest-first audit snapshot for one tenant identity."""
        _validate_access_limit(limit)
        return [
            _access_event(row)
            for row in self._database.fetch_all(
                """SELECT * FROM resource_access_events
                WHERE tenant_id = ? AND kind = ? AND resource_id = ?
                ORDER BY created_at DESC, id DESC LIMIT ?""",
                (tenant_id, ResourceKind(kind).value, resource_id, limit),
            )
        ]


def _timestamp(value: datetime) -> str:
    """Canonical UTC text preserves audit ordering across offsets and precision."""
    return value.astimezone(UTC).isoformat(timespec="microseconds")


def _resource_policy(row: Any) -> ResourcePolicy:
    """Decode either SQL backend's row without retaining mutable SQL state."""
    return ResourcePolicy(
        row["tenant_id"],
        ResourceKind(row["kind"]),
        row["resource_id"],
        row["owner_id"],
        row["parent_source_id"],
        bool(row["inherit_from_source"]),
        datetime.fromisoformat(row["created_at"]),
    )


def _access_event(row: Any) -> AccessAuditEvent:
    """Preserve optional audit values, including explicit inheritance=False."""
    return AccessAuditEvent(
        row["id"],
        row["tenant_id"],
        ResourceKind(row["kind"]),
        row["resource_id"],
        row["actor_id"],
        row["action"],
        row["subject_id"],
        AccessRole(row["role"]) if row["role"] is not None else None,
        bool(row["inherit_from_source"])
        if row["inherit_from_source"] is not None
        else None,
        datetime.fromisoformat(row["created_at"]),
    )
