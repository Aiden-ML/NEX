"""Relational storage for organization credentials and tenant membership."""

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from agentic_rag.contracts import Principal

if TYPE_CHECKING:
    from agentic_rag.persistence.postgres import PostgresDatabase
    from agentic_rag.persistence.sqlite import SQLiteDatabase


_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS auth_organizations (
        id TEXT PRIMARY KEY, slug TEXT NOT NULL UNIQUE, name TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS auth_accounts (
        id TEXT PRIMARY KEY,
        tenant_id TEXT NOT NULL REFERENCES auth_organizations(id),
        username TEXT NOT NULL,
        role TEXT NOT NULL CHECK (role IN ('admin', 'member')),
        salt TEXT NOT NULL,
        password_hash TEXT NOT NULL,
        UNIQUE (tenant_id, username)
    )""",
    """CREATE TABLE IF NOT EXISTS auth_password_sessions (
        id TEXT PRIMARY KEY,
        tenant_id TEXT NOT NULL,
        user_id TEXT NOT NULL REFERENCES auth_accounts(id) ON DELETE CASCADE,
        expires_at BIGINT NOT NULL
    )""",
    """CREATE INDEX IF NOT EXISTS auth_password_sessions_expiry
        ON auth_password_sessions (expires_at)""",
)


class AccountConflict(ValueError):
    """The requested organization code or account name is already in use."""


@dataclass(frozen=True, slots=True)
class OrganizationAccount:
    """Safe account summary for an organization's member roster."""

    id: str
    username: str
    role: Literal["admin", "member"]


class OrganizationAccountStore:
    """Store credentials in the configured database using scoped lookups."""

    def __init__(self, database: "SQLiteDatabase | PostgresDatabase") -> None:
        self._db = database
        with database.document_transaction("organization-accounts-schema", "v1"):
            for statement in _SCHEMA:
                database.execute(statement)

    def register(
        self,
        tenant_id: str,
        slug: str,
        name: str,
        admin: OrganizationAccount,
        salt: str,
        password_hash: str,
        *,
        password_session: tuple[str, int, int] | None = None,
    ) -> None:
        """Insert the organization and first administrator with any initial password session."""
        with self._db.document_transaction("organization-registration", slug):
            rows = self._db.fetch_all(
                """INSERT INTO auth_organizations (id, slug, name) VALUES (?, ?, ?)
                   ON CONFLICT (slug) DO NOTHING RETURNING id""",
                (tenant_id, slug, name),
            )
            if not rows:
                raise AccountConflict("Organization code is already registered")
            self.create_account(tenant_id, admin, salt, password_hash)
            if password_session is not None:
                self.create_session(Principal(tenant_id, admin.id), *password_session)

    def create_account(
        self,
        tenant_id: str,
        account: OrganizationAccount,
        salt: str,
        password_hash: str,
    ) -> None:
        """Store a credential hash for a tenant or raise a duplicate-account conflict."""
        with self._db.document_transaction(tenant_id, "organization-accounts"):
            rows = self._db.fetch_all(
                """INSERT INTO auth_accounts (id, tenant_id, username, role, salt, password_hash)
                   VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT (tenant_id, username) DO NOTHING RETURNING id""",
                (
                    account.id,
                    tenant_id,
                    account.username,
                    account.role,
                    salt,
                    password_hash,
                ),
            )
            if not rows:
                raise AccountConflict(
                    "Account name is already in use in this organization"
                )

    def credential(self, slug: str, username: str) -> tuple[Principal, str, str] | None:
        """Return the scoped identity and hash for internal password verification."""
        try:
            row = self._db.fetch_one(
                """SELECT account.id, account.tenant_id, account.salt, account.password_hash
                   FROM auth_accounts account JOIN auth_organizations org
                   ON account.tenant_id = org.id WHERE org.slug = ? AND account.username = ?""",
                (slug, username),
            )
        except KeyError:
            return None
        return Principal(row["tenant_id"], row["id"]), row["salt"], row["password_hash"]

    def create_session(
        self, principal: Principal, session_id: str, expires_at: int, now: int
    ) -> None:
        """Store one signed password session and discard expired records."""
        with self._db.document_transaction(principal.tenant_id, "password-sessions"):
            self._db.execute(
                "DELETE FROM auth_password_sessions WHERE expires_at <= ?", (now,)
            )
            self._db.execute(
                """INSERT INTO auth_password_sessions (id, tenant_id, user_id, expires_at)
                   VALUES (?, ?, ?, ?)""",
                (session_id, principal.tenant_id, principal.user_id, expires_at),
            )

    def has_session(self, principal: Principal, session_id: str) -> bool:
        """Check the current session belongs to the exact tenant and account."""
        return bool(
            self._db.fetch_all(
                "SELECT 1 FROM auth_password_sessions WHERE id = ? AND tenant_id = ? AND user_id = ?",
                (session_id, principal.tenant_id, principal.user_id),
            )
        )

    def delete_session(self, principal: Principal, session_id: str) -> None:
        """Remove one session owned by the caller. Repeated removal has no effect."""
        self._db.execute(
            "DELETE FROM auth_password_sessions WHERE id = ? AND tenant_id = ? AND user_id = ?",
            (session_id, principal.tenant_id, principal.user_id),
        )

    def organization_slug(self, tenant_id: str) -> str | None:
        """Identify a self-registered tenant by its server-assigned ID."""
        try:
            return self._db.fetch_one(
                "SELECT slug FROM auth_organizations WHERE id = ?", (tenant_id,)
            )["slug"]
        except KeyError:
            return None

    def session_identity(self, principal: Principal) -> tuple[str | None, str | None]:
        """Return the displayable organization code and login name for a managed account."""
        try:
            row = self._db.fetch_one(
                """SELECT org.slug, account.username
                   FROM auth_accounts account JOIN auth_organizations org
                   ON account.tenant_id = org.id WHERE account.tenant_id = ? AND account.id = ?""",
                (principal.tenant_id, principal.user_id),
            )
        except KeyError:
            return None, None
        return row["slug"], row["username"]

    def is_grant_recipient(self, recipient: Principal) -> bool:
        """Require an account in registered organizations and accept deployment-managed IDs elsewhere."""
        _, username = self.session_identity(recipient)
        return (
            username is not None or self.organization_slug(recipient.tenant_id) is None
        )

    def is_admin(self, principal: Principal) -> bool:
        """Check the principal's persisted role in the same tenant."""
        return bool(
            self._db.fetch_all(
                "SELECT 1 FROM auth_accounts WHERE tenant_id = ? AND id = ? AND role = 'admin'",
                (principal.tenant_id, principal.user_id),
            )
        )

    def account(self, principal: Principal) -> OrganizationAccount:
        """Read the exact tenant member's safe summary, or raise KeyError."""
        row = self._db.fetch_one(
            "SELECT id, username, role FROM auth_accounts WHERE tenant_id=? AND id=?",
            (principal.tenant_id, principal.user_id),
        )
        return OrganizationAccount(row["id"], row["username"], row["role"])

    def accounts(
        self, tenant_id: str, limit: int, offset: int
    ) -> list[OrganizationAccount]:
        """List account identifiers and roles for one organization without credentials."""
        rows = self._db.fetch_all(
            """SELECT id, username, role FROM auth_accounts WHERE tenant_id = ?
               ORDER BY username LIMIT ? OFFSET ?""",
            (tenant_id, limit, offset),
        )
        return [
            OrganizationAccount(row["id"], row["username"], row["role"]) for row in rows
        ]
