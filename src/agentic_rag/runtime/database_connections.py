"""Managed PostgreSQL connections using the existing bounded read-only collector."""

import base64
import csv
import hashlib
import io
import json
from typing import Any

from cryptography.fernet import Fernet, InvalidToken
from psycopg.conninfo import make_conninfo
from starlette.concurrency import run_in_threadpool

from agentic_rag.contracts import Principal
from agentic_rag.data_platform.access_contracts import AccessRole
from agentic_rag.data_platform.collection_service import SourceCollectionBinding
from agentic_rag.data_platform.contracts import SourceKind
from agentic_rag.data_platform.postgres_collection import (
    PostgresCollectionAdapter,
    PostgresCollectionConfig,
    PostgresCollectionSnapshot,
)
from agentic_rag.data_platform.service import DataPlatformService
from agentic_rag.persistence.postgres import PostgresDatabase
from agentic_rag.persistence.sqlite import SQLiteDatabase


class DatabaseConfigurationChanged(ValueError):
    """The connection revision changed before or during a database read."""


class DatabaseConnectionStore:
    """Keep encrypted connection definitions separate from public source metadata.

    The deployment must retain the authentication secret across restarts. A key
    change makes saved connections unavailable until explicitly reconfigured.
    No connection password or DSN is returned by the public representation.
    """

    def __init__(self, database: SQLiteDatabase | PostgresDatabase, secret: str):
        self.database = database
        key = hashlib.sha256(
            b"nex-database-connections-v1\0" + secret.encode()
        ).digest()
        self._cipher = Fernet(base64.urlsafe_b64encode(key))
        with database.document_transaction("database-connections-schema", "v1"):
            database.execute("""CREATE TABLE IF NOT EXISTS managed_database_connections (
                tenant_id TEXT NOT NULL, source_id TEXT NOT NULL, revision INTEGER NOT NULL,
                encrypted_config TEXT NOT NULL, PRIMARY KEY(tenant_id,source_id)
            )""")

    def load(self, tenant_id: str, source_id: str) -> tuple[int, dict[str, Any]]:
        row = self.database.fetch_one(
            "SELECT revision,encrypted_config FROM managed_database_connections WHERE tenant_id=? AND source_id=?",
            (tenant_id, source_id),
        )
        try:
            config = json.loads(self._cipher.decrypt(row["encrypted_config"].encode()))
        except (InvalidToken, ValueError):
            raise ValueError(
                "Saved database connection cannot be decrypted; reconfigure it"
            ) from None
        return row["revision"], config

    def save(self, tenant_id: str, source_id: str, config: dict[str, Any]) -> None:
        token = self._cipher.encrypt(json.dumps(config).encode()).decode()
        self.database.execute(
            """INSERT INTO managed_database_connections
               (tenant_id,source_id,revision,encrypted_config) VALUES (?,?,1,?)
               ON CONFLICT(tenant_id,source_id) DO UPDATE SET
               revision=managed_database_connections.revision+1,
               encrypted_config=excluded.encrypted_config""",
            (tenant_id, source_id, token),
        )


class DatabaseConnections:
    """Apply current resource ACLs before and after every upstream database read.

    Each source selects one fixed table or view and an explicit column list.
    Grant different view sources to different roles for business isolation.
    User-supplied SQL is never executed. Upstream PostgreSQL row policies remain
    enabled, and the shared collector enforces read-only transactions and limits.
    """

    def __init__(self, store: DatabaseConnectionStore, data: DataPlatformService):
        self.store, self.data = store, data

    def _source(self, principal: Principal, source_id: str, role: AccessRole):
        source = self.data.get_source(principal, source_id)
        self.data.access.require(principal, source, role)
        if source.kind != SourceKind.DATABASE:
            raise ValueError("This resource is not a database")
        return source

    def authorize_source(self, principal: Principal, source_id: str, role: AccessRole):
        """Return a database source only while the caller has the requested current role."""
        return self._source(principal, source_id, role)

    @staticmethod
    def collector_config(config: dict[str, Any]) -> PostgresCollectionConfig:
        """Build a safe driver DSN from separate fields, never from a client URL."""
        return PostgresCollectionConfig(
            dsn=make_conninfo(
                host=config["host"],
                port=config["port"],
                dbname=config["database"],
                user=config["username"],
                password=config["password"],
                sslmode=config["sslmode"],
            ),
            schema=config["schema"],
            relation=config["relation"],
            columns=tuple(config["columns"]),
            order_by=tuple(config["order_by"]),
            max_rows=config["max_rows"],
        )

    def inspect(self, principal: Principal, source_id: str) -> dict[str, Any]:
        """Managers may read connection fields; credentials stay server-side."""
        self._source(principal, source_id, AccessRole.MANAGER)
        try:
            revision, config = self.store.load(principal.tenant_id, source_id)
        except KeyError:
            return {"configured": False, "read_only": True}
        public = {key: value for key, value in config.items() if key != "password"}
        return {
            **public,
            "configured": True,
            "has_password": bool(config["password"]),
            "read_only": True,
            "revision": revision,
        }

    def configure(self, principal: Principal, source_id: str, config: dict[str, Any]):
        """Persist a validated connection; omitting password retains an existing one."""
        with self.store.database.document_transaction(
            principal.tenant_id, "database:" + source_id
        ):
            self._source(principal, source_id, AccessRole.MANAGER)
            if config["password"] is None:
                try:
                    config["password"] = self.store.load(
                        principal.tenant_id, source_id
                    )[1]["password"]
                except KeyError:
                    config["password"] = ""
            self.collector_config(config)
            self.store.save(principal.tenant_id, source_id, config)
        return self.inspect(principal, source_id)

    async def capture(
        self,
        principal: Principal,
        source_id: str,
        *,
        expected_revision: int | None = None,
    ) -> PostgresCollectionSnapshot:
        """Capture with current read access and a stable connection revision.

        Supply expected_revision when the caller has validated columns against a
        specific connection. A revision change rejects the read before issuing
        it or discards the result if the change occurs during capture.
        """
        await run_in_threadpool(self._source, principal, source_id, AccessRole.READER)
        revision, config = await run_in_threadpool(
            self.store.load, principal.tenant_id, source_id
        )
        if expected_revision is not None and revision != expected_revision:
            raise DatabaseConfigurationChanged(
                "Database configuration changed; retry the read"
            )
        snapshot = await run_in_threadpool(
            PostgresCollectionAdapter(self.collector_config(config)).capture
        )
        await run_in_threadpool(self._source, principal, source_id, AccessRole.READER)
        latest, _ = await run_in_threadpool(
            self.store.load, principal.tenant_id, source_id
        )
        if latest != revision:
            raise DatabaseConfigurationChanged(
                "Database configuration changed; retry the read"
            )
        return snapshot

    async def query(
        self,
        principal: Principal,
        source_id: str,
        *,
        limit: int = 50,
        filters: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """Read configured columns and apply exact-value filters to a bounded snapshot."""
        self._source(principal, source_id, AccessRole.READER)
        revision, config = self.store.load(principal.tenant_id, source_id)
        filters = filters or {}
        if not 1 <= limit <= 200 or not set(filters).issubset(config["columns"]):
            raise ValueError("Query filters must use configured columns")
        snapshot = await self.capture(principal, source_id, expected_revision=revision)
        reader = csv.reader(io.StringIO(snapshot.content.decode("utf-8")))
        columns = next(reader)
        matches = [
            row
            for row in reader
            if all(
                row[columns.index(column)] == value for column, value in filters.items()
            )
        ]
        return {
            "source_id": source_id,
            "columns": columns,
            "rows": matches[:limit],
            "row_count": len(matches),
            "truncated": len(matches) > limit,
            "read_only": True,
        }

    def collection_binding(
        self, principal: Principal, source_id: str
    ) -> SourceCollectionBinding | None:
        """Let the existing intake service use a connection saved in the workbench."""
        source = self._source(principal, source_id, AccessRole.EDITOR)
        try:
            self.store.load(principal.tenant_id, source_id)
        except KeyError:
            return None

        async def fetch() -> bytes:
            return (await self.capture(principal, source_id)).content

        return SourceCollectionBinding(
            SourceKind.DATABASE,
            source.name + ".csv",
            "text/csv",
            fetch,
            {"transport": "postgresql"},
        )
