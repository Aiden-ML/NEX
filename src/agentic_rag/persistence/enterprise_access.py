"""Tenant-scoped enterprise entitlements and approval records for SQLite/PostgreSQL."""

import json
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from agentic_rag.persistence.postgres import PostgresDatabase
    from agentic_rag.persistence.sqlite import SQLiteDatabase


ENTERPRISE_ACCESS_SCHEMA = """
CREATE TABLE IF NOT EXISTS enterprise_sources (
    tenant_id TEXT NOT NULL, source_id TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'source' CHECK (kind = 'source'),
    PRIMARY KEY (tenant_id, source_id),
    FOREIGN KEY (tenant_id, kind, source_id)
        REFERENCES resource_policies (tenant_id, kind, resource_id)
);
CREATE TABLE IF NOT EXISTS enterprise_roles (
    tenant_id TEXT NOT NULL, id TEXT NOT NULL, name TEXT NOT NULL,
    PRIMARY KEY (tenant_id, id)
);
CREATE TABLE IF NOT EXISTS enterprise_role_sources (
    tenant_id TEXT NOT NULL, role_id TEXT NOT NULL, source_id TEXT NOT NULL,
    PRIMARY KEY (tenant_id, role_id, source_id),
    FOREIGN KEY (tenant_id, role_id) REFERENCES enterprise_roles (tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, source_id) REFERENCES enterprise_sources (tenant_id, source_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_enterprise_role_sources ON enterprise_role_sources (tenant_id, source_id);
CREATE TABLE IF NOT EXISTS enterprise_member_roles (
    tenant_id TEXT NOT NULL, user_id TEXT NOT NULL, role_id TEXT NOT NULL,
    PRIMARY KEY (tenant_id, user_id),
    FOREIGN KEY (tenant_id, role_id) REFERENCES enterprise_roles (tenant_id, id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_enterprise_member_roles ON enterprise_member_roles (tenant_id, role_id);
CREATE TABLE IF NOT EXISTS enterprise_access_requests (
    tenant_id TEXT NOT NULL, id TEXT NOT NULL, applicant_id TEXT NOT NULL,
    source_ids TEXT NOT NULL, reason TEXT NOT NULL, status TEXT NOT NULL,
    created_at TEXT NOT NULL, reviewer_id TEXT, decided_at TEXT, note TEXT,
    granted_source_ids TEXT NOT NULL DEFAULT '[]',
    PRIMARY KEY (tenant_id, id),
    CHECK (status IN ('pending', 'approved', 'partial', 'rejected'))
);
CREATE INDEX IF NOT EXISTS idx_enterprise_access_inbox ON enterprise_access_requests (tenant_id, created_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_enterprise_access_applicant ON enterprise_access_requests (tenant_id, applicant_id, created_at DESC, id DESC);
CREATE TABLE IF NOT EXISTS enterprise_approval_grants (
    tenant_id TEXT NOT NULL, user_id TEXT NOT NULL, source_id TEXT NOT NULL, request_id TEXT NOT NULL,
    PRIMARY KEY (tenant_id, user_id, source_id),
    FOREIGN KEY (tenant_id, source_id) REFERENCES enterprise_sources (tenant_id, source_id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, request_id) REFERENCES enterprise_access_requests (tenant_id, id)
);
CREATE INDEX IF NOT EXISTS idx_enterprise_approval_sources ON enterprise_approval_grants (tenant_id, source_id);
DROP VIEW IF EXISTS enterprise_source_readers;
CREATE VIEW enterprise_source_readers AS
    SELECT mr.tenant_id, mr.user_id, rs.source_id
    FROM enterprise_member_roles mr JOIN enterprise_role_sources rs
      ON rs.tenant_id = mr.tenant_id AND rs.role_id = mr.role_id
    UNION ALL
    SELECT tenant_id, user_id, source_id FROM enterprise_approval_grants;
"""

# A separate migration also upgrades databases whose enterprise schema already exists.
ENTERPRISE_OVERRIDE_SCHEMA = """
CREATE TABLE IF NOT EXISTS enterprise_member_source_overrides (
    tenant_id TEXT NOT NULL, user_id TEXT NOT NULL, source_id TEXT NOT NULL,
    mode TEXT NOT NULL CHECK (mode IN ('allow', 'deny')),
    PRIMARY KEY (tenant_id, user_id, source_id),
    FOREIGN KEY (tenant_id, source_id) REFERENCES enterprise_sources (tenant_id, source_id) ON DELETE CASCADE
);
DROP VIEW IF EXISTS enterprise_source_readers;
CREATE VIEW enterprise_source_readers AS
    SELECT readers.tenant_id, readers.user_id, readers.source_id FROM (
        SELECT mr.tenant_id, mr.user_id, rs.source_id
        FROM enterprise_member_roles mr JOIN enterprise_role_sources rs
          ON rs.tenant_id = mr.tenant_id AND rs.role_id = mr.role_id
        UNION ALL
        SELECT tenant_id, user_id, source_id FROM enterprise_approval_grants
        UNION ALL
        SELECT tenant_id, user_id, source_id FROM enterprise_member_source_overrides WHERE mode = 'allow'
    ) readers WHERE NOT EXISTS (
        SELECT 1 FROM enterprise_member_source_overrides denied
        WHERE denied.tenant_id = readers.tenant_id AND denied.user_id = readers.user_id
          AND denied.source_id = readers.source_id AND denied.mode = 'deny'
    );
"""

# Separate from prior migrations so existing deployments receive service rules.
ENTERPRISE_SERVICE_SCHEMA = """
CREATE TABLE IF NOT EXISTS enterprise_role_services (
    tenant_id TEXT NOT NULL, role_id TEXT NOT NULL, kind TEXT NOT NULL,
    resource_id TEXT NOT NULL,
    PRIMARY KEY (tenant_id, role_id, kind, resource_id),
    CHECK (kind IN ('model', 'mcp', 'subagent', 'search_engine')),
    FOREIGN KEY (tenant_id, role_id) REFERENCES enterprise_roles (tenant_id, id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS enterprise_member_service_overrides (
    tenant_id TEXT NOT NULL, user_id TEXT NOT NULL, kind TEXT NOT NULL,
    resource_id TEXT NOT NULL, mode TEXT NOT NULL CHECK (mode IN ('allow', 'deny')),
    PRIMARY KEY (tenant_id, user_id, kind, resource_id),
    CHECK (kind IN ('model', 'mcp', 'subagent', 'search_engine'))
);
"""


class EnterpriseAccessStore:
    """Persist enterprise sharing settings; callers authorize writes in a tenant transaction."""

    def __init__(self, database: "SQLiteDatabase | PostgresDatabase") -> None:
        self.database = database

    def transaction(self, tenant_id: str):
        """Serialize role, inventory and approval writes for one tenant."""
        return self.database.document_transaction(
            tenant_id, "workspace:enterprise-access"
        )

    def role_services(self, tenant_id: str, role_id: str):
        """Read a rule's service references without connection configuration."""
        return self.database.fetch_all(
            "SELECT kind, resource_id FROM enterprise_role_services WHERE tenant_id=? AND role_id=? ORDER BY kind,resource_id",
            (tenant_id, role_id),
        )

    def save_role_services(self, tenant_id: str, role_id: str, refs) -> None:
        """Replace service selections inside the caller's role transaction."""
        self.database.execute(
            "DELETE FROM enterprise_role_services WHERE tenant_id=? AND role_id=?",
            (tenant_id, role_id),
        )
        for kind, resource_id in refs:
            self.database.execute(
                "INSERT INTO enterprise_role_services VALUES (?,?,?,?)",
                (tenant_id, role_id, kind, resource_id),
            )

    def service_overrides(self, tenant_id: str, user_id: str):
        """Read explicit service exceptions for the specified organization member."""
        return self.database.fetch_all(
            "SELECT kind,resource_id,mode FROM enterprise_member_service_overrides WHERE tenant_id=? AND user_id=? ORDER BY kind,resource_id",
            (tenant_id, user_id),
        )

    def set_service_override(self, tenant_id, user_id, kind, resource_id, mode):
        """Patch one exception; inheritance removes it rather than granting access."""
        if mode == "inherit":
            self.database.execute(
                "DELETE FROM enterprise_member_service_overrides WHERE tenant_id=? AND user_id=? AND kind=? AND resource_id=?",
                (tenant_id, user_id, kind, resource_id),
            )
        else:
            self.database.execute(
                """INSERT INTO enterprise_member_service_overrides VALUES (?,?,?,?,?)
                ON CONFLICT (tenant_id,user_id,kind,resource_id) DO UPDATE SET mode=excluded.mode""",
                (tenant_id, user_id, kind, resource_id, mode),
            )

    def service_access(self, tenant_id, user_id, kind, resource_id, legacy_allowed):
        """Resolve current deny/allow, then role-or-legacy grants without caching."""
        overrides = self.database.fetch_all(
            "SELECT mode FROM enterprise_member_service_overrides WHERE tenant_id=? AND user_id=? AND kind=? AND resource_id=?",
            (tenant_id, user_id, kind, resource_id),
        )
        if overrides:
            return overrides[0]["mode"] == "allow"
        if legacy_allowed:
            return True
        return bool(
            self.database.fetch_all(
                """SELECT 1 FROM enterprise_member_roles mr JOIN enterprise_role_services rs
                ON rs.tenant_id=mr.tenant_id AND rs.role_id=mr.role_id
                WHERE mr.tenant_id=? AND mr.user_id=? AND rs.kind=? AND rs.resource_id=?""",
                (tenant_id, user_id, kind, resource_id),
            )
        )

    def set_source(self, tenant_id: str, source_id: str, *, listed: bool) -> None:
        """Publish a source to the application catalog or remove its derived grants."""
        if listed:
            self.database.execute(
                """INSERT INTO enterprise_sources (tenant_id, source_id) VALUES (?, ?)
                ON CONFLICT DO NOTHING""",
                (tenant_id, source_id),
            )
        else:
            self.database.execute(
                "DELETE FROM enterprise_sources WHERE tenant_id = ? AND source_id = ?",
                (tenant_id, source_id),
            )

    def sources(self, tenant_id: str, limit: int, offset: int):
        """List application choices without exposing connection settings or contents."""
        return self.database.fetch_all(
            """SELECT s.id, s.name, s.kind FROM data_sources s JOIN enterprise_sources es
                ON es.tenant_id = s.tenant_id AND es.source_id = s.id
                WHERE es.tenant_id = ? ORDER BY s.id LIMIT ? OFFSET ?""",
            (tenant_id, limit, offset),
        )

    def source_ids(self, tenant_id: str) -> frozenset[str]:
        """Read enrollment IDs for a visible-source projection without pagination loss."""
        return frozenset(
            row["source_id"]
            for row in self.database.fetch_all(
                "SELECT source_id FROM enterprise_sources WHERE tenant_id = ?",
                (tenant_id,),
            )
        )

    def require_sources(self, tenant_id: str, source_ids: tuple[str, ...]) -> None:
        """Raise KeyError when any unique ID is absent from this tenant's inventory."""
        if not source_ids:
            return
        placeholders = ", ".join("?" for _ in source_ids)
        rows = self.database.fetch_all(
            "SELECT source_id FROM enterprise_sources WHERE tenant_id = ? "
            f"AND source_id IN ({placeholders})",
            (tenant_id, *source_ids),
        )
        if len(rows) != len(source_ids):
            raise KeyError("an enterprise source was not found")

    def roles(self, tenant_id: str, limit: int, offset: int):
        """Read role definitions and their resource selections in one statement."""
        return self.database.fetch_all(
            """SELECT selected.id, selected.name, rs.source_id FROM (
                SELECT id, name FROM enterprise_roles WHERE tenant_id = ?
                ORDER BY id LIMIT ? OFFSET ?
            ) selected LEFT JOIN enterprise_role_sources rs
              ON rs.tenant_id = ? AND rs.role_id = selected.id ORDER BY selected.id, rs.source_id""",
            (tenant_id, limit, offset, tenant_id),
        )

    def save_role(
        self,
        tenant_id: str,
        role_id: str,
        name: str,
        source_ids: tuple[str, ...],
        *,
        create: bool,
    ) -> None:
        """Replace one rule atomically within the caller's transaction."""
        if create:
            self.database.execute(
                "INSERT INTO enterprise_roles VALUES (?, ?, ?)",
                (tenant_id, role_id, name),
            )
        else:
            self.require_role(tenant_id, role_id)
            self.database.execute(
                "UPDATE enterprise_roles SET name = ? WHERE tenant_id = ? AND id = ?",
                (name, tenant_id, role_id),
            )
            self.database.execute(
                "DELETE FROM enterprise_role_sources WHERE tenant_id = ? AND role_id = ?",
                (tenant_id, role_id),
            )
        for source_id in source_ids:
            self.database.execute(
                "INSERT INTO enterprise_role_sources VALUES (?, ?, ?)",
                (tenant_id, role_id, source_id),
            )

    def require_role(self, tenant_id: str, role_id: str) -> None:
        """Verify that a role ID belongs to the current tenant."""
        self.database.fetch_one(
            "SELECT id FROM enterprise_roles WHERE tenant_id = ? AND id = ?",
            (tenant_id, role_id),
        )

    def delete_role(self, tenant_id: str, role_id: str) -> None:
        """Remove a role and its resource and member associations."""
        self.database.execute(
            "DELETE FROM enterprise_roles WHERE tenant_id = ? AND id = ?",
            (tenant_id, role_id),
        )

    def members(self, tenant_id: str, limit: int, offset: int):
        """List role assignments keyed by deployment-managed user ID."""
        return self.database.fetch_all(
            """SELECT user_id, role_id FROM enterprise_member_roles WHERE tenant_id = ?
                ORDER BY user_id LIMIT ? OFFSET ?""",
            (tenant_id, limit, offset),
        )

    def assign_role(self, tenant_id: str, user_id: str, role_id: str | None) -> None:
        """Replace or clear a member's sole role without changing direct grants."""
        if role_id is None:
            self.database.execute(
                "DELETE FROM enterprise_member_roles WHERE tenant_id = ? AND user_id = ?",
                (tenant_id, user_id),
            )
            return
        self.require_role(tenant_id, role_id)
        self.database.execute(
            """INSERT INTO enterprise_member_roles VALUES (?, ?, ?)
                ON CONFLICT (tenant_id, user_id) DO UPDATE SET role_id = excluded.role_id""",
            (tenant_id, user_id, role_id),
        )

    def overrides(self, tenant_id: str, user_id: str):
        """Read explicit enterprise readership overrides for a single tenant member."""
        return self.database.fetch_all(
            "SELECT source_id, mode FROM enterprise_member_source_overrides WHERE tenant_id = ? AND user_id = ? ORDER BY source_id",
            (tenant_id, user_id),
        )

    def set_override(
        self, tenant_id: str, user_id: str, source_id: str, mode: str
    ) -> None:
        """Set an allow/deny exception, or remove it to restore dynamic inheritance."""
        if mode == "inherit":
            self.database.execute(
                "DELETE FROM enterprise_member_source_overrides WHERE tenant_id = ? AND user_id = ? AND source_id = ?",
                (tenant_id, user_id, source_id),
            )
        else:
            self.database.execute(
                """INSERT INTO enterprise_member_source_overrides VALUES (?, ?, ?, ?)
                   ON CONFLICT (tenant_id, user_id, source_id) DO UPDATE SET mode = excluded.mode""",
                (tenant_id, user_id, source_id, mode),
            )

    def active_approval_sources(
        self, tenant_id: str, request_id: str
    ) -> tuple[str, ...]:
        """Return grants still owned by this decision and not masked by a newer denial."""
        return tuple(
            row["source_id"]
            for row in self.database.fetch_all(
                """SELECT grant_row.source_id FROM enterprise_approval_grants grant_row
               WHERE grant_row.tenant_id = ? AND grant_row.request_id = ? AND NOT EXISTS (
                   SELECT 1 FROM enterprise_member_source_overrides denied
                   WHERE denied.tenant_id = grant_row.tenant_id AND denied.user_id = grant_row.user_id
                     AND denied.source_id = grant_row.source_id AND denied.mode = 'deny'
               ) ORDER BY grant_row.source_id""",
                (tenant_id, request_id),
            )
        )

    def create_request(
        self,
        tenant_id: str,
        request_id: str,
        applicant_id: str,
        source_ids: tuple[str, ...],
        reason: str,
        created_at: str,
    ) -> None:
        """Persist exact requested source IDs and the verified applicant identity."""
        self.database.execute(
            """INSERT INTO enterprise_access_requests
                (tenant_id, id, applicant_id, source_ids, reason, status, created_at)
                VALUES (?, ?, ?, ?, ?, 'pending', ?)""",
            (
                tenant_id,
                request_id,
                applicant_id,
                json.dumps(source_ids),
                reason,
                created_at,
            ),
        )

    def request(self, tenant_id: str, request_id: str):
        """Read the request within its tenant, raising KeyError if absent."""
        return self.database.fetch_one(
            "SELECT * FROM enterprise_access_requests WHERE tenant_id = ? AND id = ?",
            (tenant_id, request_id),
        )

    def requests(
        self, tenant_id: str, applicant_id: str | None, limit: int, offset: int
    ):
        """Read an administrator inbox or an applicant's history."""
        statement = "SELECT * FROM enterprise_access_requests WHERE tenant_id = ?"
        parameters = (tenant_id,)
        if applicant_id is not None:
            statement += " AND applicant_id = ?"
            parameters += (applicant_id,)
        return self.database.fetch_all(
            statement + " ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
            (*parameters, limit, offset),
        )

    def decide(
        self,
        tenant_id: str,
        request_id: str,
        applicant_id: str,
        reviewer_id: str,
        status: str,
        source_ids: tuple[str, ...],
        note: str,
        decided_at: str,
    ) -> None:
        """Persist a terminal decision and its active grants in the caller's transaction."""
        self.database.execute(
            """UPDATE enterprise_access_requests
                SET reviewer_id = ?, status = ?, granted_source_ids = ?, note = ?, decided_at = ?
                WHERE tenant_id = ? AND id = ? AND status = 'pending'""",
            (
                reviewer_id,
                status,
                json.dumps(source_ids),
                note,
                decided_at,
                tenant_id,
                request_id,
            ),
        )
        for source_id in source_ids:
            # A new explicit approval supersedes an older per-member denial.
            self.database.execute(
                "DELETE FROM enterprise_member_source_overrides WHERE tenant_id = ? AND user_id = ? AND source_id = ? AND mode = 'deny'",
                (tenant_id, applicant_id, source_id),
            )
            self.database.execute(
                """INSERT INTO enterprise_approval_grants VALUES (?, ?, ?, ?)
                    ON CONFLICT (tenant_id, user_id, source_id)
                    DO UPDATE SET request_id = excluded.request_id""",
                (tenant_id, applicant_id, source_id, request_id),
            )

    def revoke_approval(self, tenant_id: str, source_id: str, user_id: str) -> None:
        """Revoke an active approval while preserving its recorded decision."""
        self.database.execute(
            "DELETE FROM enterprise_approval_grants WHERE tenant_id = ? AND user_id = ? AND source_id = ?",
            (tenant_id, user_id, source_id),
        )
