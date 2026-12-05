"""PostgreSQL persistence adapters for multi-instance deployments.

The business services depend on the storage protocols, not on SQLite.  This
module supplies a PostgreSQL database boundary with the same small surface as
the reference SQLite adapter, then reuses the tenant-scoped store mappings.
Each API process owns one PostgreSQL connection; replicas share state through
the database instead of a local file.
"""

from __future__ import annotations

import json
import logging
import re
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from functools import partial
from hashlib import sha256
from threading import RLock
from typing import Any

from agentic_rag.persistence.access import ACCESS_SCHEMA
from agentic_rag.persistence.catalog import CATALOG_SCHEMA
from agentic_rag.persistence.collection_checkpoints import COLLECTION_CHECKPOINT_SCHEMA
from agentic_rag.persistence.collection_schedules import COLLECTION_SCHEDULE_SCHEMA
from agentic_rag.persistence.enterprise_access import (
    ENTERPRISE_ACCESS_SCHEMA,
    ENTERPRISE_OVERRIDE_SCHEMA,
    ENTERPRISE_SERVICE_SCHEMA,
)
from agentic_rag.persistence.originals import ORIGINALS_SCHEMA
from agentic_rag.persistence.outbox import OUTBOX_ARCHIVE_SCHEMA, OUTBOX_SCHEMA
from agentic_rag.persistence.publications import PUBLICATIONS_SCHEMA
from agentic_rag.persistence.sqlite import (
    SQLiteDataPlatformStore,
    SQLiteEvaluationStore,
    SQLiteIndexPublisher,
)

_TABLE_COLUMNS: dict[str, tuple[str, ...]] = {
    "data_sources": (
        "id",
        "tenant_id",
        "name",
        "kind",
        "endpoint",
        "read_only",
        "metadata_json",
        "created_at",
    ),
    "raw_objects": (
        "id",
        "tenant_id",
        "source_id",
        "name",
        "content_type",
        "content",
        "sha256",
        "created_at",
    ),
    "document_versions": (
        "id",
        "tenant_id",
        "source_id",
        "raw_object_id",
        "document_key",
        "version",
        "name",
        "content_type",
        "cleaned_text",
        "status",
        "metadata_json",
        "cleaning_report_json",
        "created_at",
        "published_at",
    ),
    "chunks": (
        "id",
        "tenant_id",
        "document_version_id",
        "ordinal",
        "text",
        "metadata_json",
    ),
    "processing_jobs": (
        "id",
        "tenant_id",
        "operation",
        "resource_id",
        "status",
        "attempt",
        "max_attempts",
        "error",
        "created_at",
        "updated_at",
    ),
    "processing_leases": ("job_id", "tenant_id", "token", "expires_at"),
    "lineage_events": (
        "id",
        "tenant_id",
        "job_id",
        "event_type",
        "input_ids_json",
        "output_ids_json",
        "metadata_json",
        "created_at",
    ),
    "index_records": (
        "tenant_id",
        "document_version_id",
        "chunk_id",
        "ordinal",
        "text",
        "metadata_json",
    ),
    "evaluation_datasets": (
        "id",
        "tenant_id",
        "name",
        "version",
        "description",
        "created_at",
    ),
    "evaluation_cases": (
        "id",
        "dataset_id",
        "tenant_id",
        "prompt",
        "expected_answer",
        "expected_evidence_ids_json",
        "metadata_json",
    ),
    "trace_runs": (
        "id",
        "tenant_id",
        "case_id",
        "target_version",
        "prompt",
        "answer",
        "steps_json",
        "status",
        "latency_ms",
        "prompt_tokens",
        "completion_tokens",
        "cost_usd",
        "error",
        "created_at",
        "owner_id",
    ),
    "evaluation_runs": (
        "id",
        "tenant_id",
        "dataset_id",
        "target_version",
        "trace_ids_json",
        "metrics_json",
        "gate_json",
        "passed",
        "created_at",
        "owner_id",
    ),
    "human_reviews": (
        "id",
        "tenant_id",
        "trace_id",
        "reviewer_id",
        "label",
        "comment",
        "created_at",
    ),
}

_TABLE_CONFLICT_COLUMNS: dict[str, tuple[str, ...]] = {
    table: (
        ("tenant_id", "chunk_id")
        if table == "index_records"
        else ("job_id",)
        if table == "processing_leases"
        else ("id",)
    )
    for table in _TABLE_COLUMNS
}

_INSERT_REPLACE = re.compile(
    r"^INSERT OR REPLACE INTO (?P<table>[a-z_]+) VALUES \((?P<values>.*)\)$",
    re.IGNORECASE,
)

LOGGER = logging.getLogger(__name__)
_SCHEMA_VERSION = 14
_MIGRATION_LOCK_KEY = 704_631_902
_RECONNECT_TIMEOUT_SECONDS = 5


class PostgresDatabase:
    """Initialize the schema and own one PostgreSQL session at a time.

    A new independent operation can replace a closed session. Statement and
    commit failures propagate to the current caller.

    Parameters:
        dsn: PostgreSQL connection string. The caller owns secret injection and
            must not put credentials in source control.
        initialize_schema: Apply migrations on startup. Disable to open an
            already migrated schema without acquiring the migration lock.

    Raises:
        RuntimeError: if the optional ``psycopg`` dependency is not installed.
        psycopg.Error: if the DSN is unreachable or schema initialization fails.
    """

    _session_depth = 0

    def __init__(
        self,
        dsn: str,
        *,
        connect_retries: int = 5,
        connect_retry_delay_seconds: float = 1.0,
        initialize_schema: bool = True,
    ) -> None:
        if not dsn.strip():
            raise ValueError("PostgreSQL DSN must not be empty")
        if connect_retries < 0:
            raise ValueError("connect_retries must not be negative")
        if connect_retry_delay_seconds < 0:
            raise ValueError("connect_retry_delay_seconds must not be negative")
        try:
            import psycopg
            from psycopg.rows import dict_row
        except ImportError as exc:  # pragma: no cover - exercised in image probe
            raise RuntimeError(
                "PostgreSQL support requires the psycopg package"
            ) from exc

        self._lock = RLock()
        self._is_closed = False
        pin_session = self._pin_session

        class SessionConnection(psycopg.Connection):
            """Keep native transaction callers pinned through commit or rollback."""

            @contextmanager
            def transaction(
                self, savepoint_name: str | None = None, force_rollback: bool = False
            ) -> Iterator[psycopg.Transaction]:
                """Yield the native transaction while the adapter session is pinned."""

                with (
                    pin_session(),
                    super().transaction(savepoint_name, force_rollback) as transaction,
                ):
                    yield transaction
                    if self.closed:
                        raise psycopg.OperationalError("PostgreSQL session is closed")

        self._connect = partial(
            SessionConnection.connect, dsn, autocommit=True, row_factory=dict_row
        )
        self._connection = _connect_with_retry(
            self._connect,
            psycopg.OperationalError,
            retries=connect_retries,
            delay_seconds=connect_retry_delay_seconds,
        )
        self.connection = self._connection
        if initialize_schema:
            self._create_schema()

    def close(self) -> None:
        """Close the process-local connection after the server stops."""

        with self._lock:
            self._is_closed = True
            self._connection.close()

    @contextmanager
    def _pin_session(self) -> Iterator[None]:
        """Prevent replacement and concurrent use until the scope unwinds."""

        with self._lock:
            self._session_depth += 1
            try:
                yield
            finally:
                self._session_depth -= 1

    @contextmanager
    def pin_collection_session(self) -> Iterator[Any | None]:
        """Pin a dedicated collector session without holding the thread lock.

        Yield None when the session is already pinned. Callers must finish all
        intake work on this database before leaving the scope. A closed session
        raises OperationalError, and nested intake cannot reconnect during the pin.
        """
        from psycopg import OperationalError
        from psycopg.pq import TransactionStatus

        with self._lock:
            connection = None
            if not self._session_depth:
                if self._connection.closed or self._is_closed:
                    raise OperationalError("PostgreSQL collection session is closed")
                connection = self._get_connection()
                if (
                    not connection.autocommit
                    or connection.info.transaction_status != TransactionStatus.IDLE
                ):
                    raise ValueError(
                        "Collection scheduling requires an idle autocommit session"
                    )
                self._session_depth += 1
        try:
            yield connection
        finally:
            if connection is not None:
                with self._lock:
                    self._session_depth -= 1

    def _get_connection(self) -> Any:
        """Select the session before a new operation, with the lock held."""

        if self._connection.closed:
            if self._session_depth or self._is_closed:
                from psycopg import OperationalError

                raise OperationalError("PostgreSQL session is closed")
            connection = self._connect(connect_timeout=_RECONNECT_TIMEOUT_SECONDS)
            self._connection = self.connection = connection
        return self._connection

    def execute(self, sql: str, parameters: tuple[Any, ...] = ()) -> None:
        """Execute one translated statement with PostgreSQL placeholders."""

        translated = _translate_sql(sql)
        with self._lock:
            self._get_connection().execute(translated, parameters)

    def lock_outbox_id(self, message_id: str) -> None:
        """Lock an ID across jobs and tenants after taking the job lock.

        The two-argument key space is separate from document and job locks.
        The transaction must cover both the identity checks and the write.
        """
        key = json.dumps(["processing-outbox-id-v1", message_id]).encode()
        digest = sha256(key).digest()
        self.execute(
            "SELECT pg_advisory_xact_lock(?, ?)",
            (
                int.from_bytes(digest[:4], "big", signed=True),
                int.from_bytes(digest[4:8], "big", signed=True),
            ),
        )

    @contextmanager
    def document_guard(self, tenant_id: str, document_key: str) -> Iterator[None]:
        """Hold the document's session advisory lock across external I/O.

        Enter outside SQL transactions. Short document transactions may nest
        inside and commit independently; the session lock survives their commit.
        The connection lock is reentrant and prevents another thread using this
        session until the matching advisory unlock in finally.
        """
        from psycopg.pq import TransactionStatus

        lock_id = _document_lock_id(tenant_id, document_key)
        with self._lock:
            connection = self._get_connection()
            if connection.info.transaction_status != TransactionStatus.IDLE:
                raise ValueError("Document guard must enter outside a transaction")
            with self._pin_session():
                try:
                    connection.execute("SELECT pg_advisory_lock(%s)", (lock_id,))
                except BaseException:
                    # The session may own the lock even if acquisition raised.
                    connection.close()
                    raise
                body_failed = False
                try:
                    yield
                except BaseException:
                    body_failed = True
                    raise
                finally:
                    try:
                        connection.execute("SELECT pg_advisory_unlock(%s)", (lock_id,))
                    except BaseException:
                        # Retire the session if we cannot confirm it released the lock.
                        connection.close()
                        if not body_failed:
                            raise

    @contextmanager
    def document_transaction(
        self, tenant_id: str, document_key: str, *, require_outermost: bool = False
    ) -> Iterator[None]:
        """Serialize a tenant/document's revision allocation across API replicas.

        Uses PostgreSQL transaction-scoped advisory locks; rollback releases the
        lock even on connection/process failure. Lock collisions only serialize
        unrelated documents; revision queries remain tenant/document filtered.
        Native psycopg transactions also provide nested savepoint semantics.
        """
        lock_id = _document_lock_id(tenant_id, document_key)
        from psycopg.pq import TransactionStatus

        with self._lock:
            connection = self._get_connection()
            if (
                require_outermost
                and connection.info.transaction_status != TransactionStatus.IDLE
            ):
                raise ValueError("Document intake must own the outermost transaction")
            with connection.transaction():
                connection.execute("SELECT pg_advisory_xact_lock(%s)", (lock_id,))
                yield

    def fetch_one(self, sql: str, parameters: tuple[Any, ...] = ()) -> dict[str, Any]:
        """Return one mapping row or raise the store's standard missing error."""

        translated = _translate_sql(sql)
        with self._lock:
            row = self._get_connection().execute(translated, parameters).fetchone()
        if row is None:
            raise KeyError("stored resource was not found")
        return dict(row)

    def fetch_all(
        self, sql: str, parameters: tuple[Any, ...] = ()
    ) -> list[dict[str, Any]]:
        """Return all rows as ordinary mappings for shared store mappers."""

        translated = _translate_sql(sql)
        with self._lock:
            rows = self._get_connection().execute(translated, parameters).fetchall()
        return [dict(row) for row in rows]

    def _create_schema(self) -> None:
        schema = """
        CREATE TABLE IF NOT EXISTS data_sources (
            id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, name TEXT NOT NULL,
            kind TEXT NOT NULL, endpoint TEXT, read_only INTEGER NOT NULL,
            metadata_json TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS raw_objects (
            id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, source_id TEXT NOT NULL,
            name TEXT NOT NULL, content_type TEXT NOT NULL, content BYTEA NOT NULL,
            sha256 TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS document_versions (
            id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, source_id TEXT NOT NULL,
            raw_object_id TEXT NOT NULL, document_key TEXT NOT NULL, version INTEGER NOT NULL,
            name TEXT NOT NULL, content_type TEXT NOT NULL, cleaned_text TEXT NOT NULL,
            status TEXT NOT NULL, metadata_json TEXT NOT NULL, cleaning_report_json TEXT NOT NULL,
            created_at TEXT NOT NULL, published_at TEXT,
            UNIQUE (tenant_id, document_key, version)
        );
        CREATE TABLE IF NOT EXISTS chunks (
            id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, document_version_id TEXT NOT NULL,
            ordinal INTEGER NOT NULL, text TEXT NOT NULL, metadata_json TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS processing_jobs (
            id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, operation TEXT NOT NULL,
            resource_id TEXT NOT NULL, status TEXT NOT NULL, attempt INTEGER NOT NULL,
            max_attempts INTEGER NOT NULL, error TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS lineage_events (
            id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, job_id TEXT NOT NULL,
            event_type TEXT NOT NULL, input_ids_json TEXT NOT NULL, output_ids_json TEXT NOT NULL,
            metadata_json TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS index_records (
            tenant_id TEXT NOT NULL, document_version_id TEXT NOT NULL,
            chunk_id TEXT NOT NULL, ordinal INTEGER NOT NULL, text TEXT NOT NULL,
            metadata_json TEXT NOT NULL, PRIMARY KEY (tenant_id, chunk_id)
        );
        CREATE TABLE IF NOT EXISTS evaluation_datasets (
            id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, name TEXT NOT NULL,
            version INTEGER NOT NULL, description TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS evaluation_cases (
            id TEXT PRIMARY KEY, dataset_id TEXT NOT NULL, tenant_id TEXT NOT NULL,
            prompt TEXT NOT NULL, expected_answer TEXT NOT NULL,
            expected_evidence_ids_json TEXT NOT NULL, metadata_json TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS trace_runs (
            id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, case_id TEXT NOT NULL,
            target_version TEXT NOT NULL, prompt TEXT NOT NULL, answer TEXT NOT NULL,
            steps_json TEXT NOT NULL, status TEXT NOT NULL, latency_ms DOUBLE PRECISION,
            prompt_tokens INTEGER, completion_tokens INTEGER, cost_usd DOUBLE PRECISION,
            error TEXT, created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS evaluation_runs (
            id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, dataset_id TEXT NOT NULL,
            target_version TEXT NOT NULL, trace_ids_json TEXT NOT NULL, metrics_json TEXT NOT NULL,
            gate_json TEXT, passed BOOLEAN, created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS human_reviews (
            id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, trace_id TEXT NOT NULL,
            reviewer_id TEXT NOT NULL, label TEXT NOT NULL, comment TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_sources_tenant ON data_sources(tenant_id);
        CREATE INDEX IF NOT EXISTS idx_versions_tenant_key ON document_versions(tenant_id, document_key);
        CREATE INDEX IF NOT EXISTS idx_jobs_tenant_status ON processing_jobs(tenant_id, status);
        CREATE INDEX IF NOT EXISTS idx_cases_dataset ON evaluation_cases(tenant_id, dataset_id);
        CREATE INDEX IF NOT EXISTS idx_traces_target ON trace_runs(tenant_id, target_version);
        """
        with self._lock:
            self._connection.execute(
                "SELECT pg_advisory_lock(%s)", (_MIGRATION_LOCK_KEY,)
            )
            try:
                self._connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS schema_migrations (
                        version INTEGER PRIMARY KEY,
                        applied_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
                    )
                    """
                )
                row = self._connection.execute(
                    "SELECT version FROM schema_migrations ORDER BY version DESC LIMIT 1"
                ).fetchone()
                current_version = int(row["version"]) if row else 0
                if current_version > _SCHEMA_VERSION:
                    raise RuntimeError(
                        f"database schema version {current_version} is newer than "
                        f"supported version {_SCHEMA_VERSION}"
                    )
                migrations = (
                    (1, schema),
                    (
                        2,
                        """
                    CREATE TABLE IF NOT EXISTS processing_leases (
                        job_id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL,
                        token TEXT NOT NULL, expires_at TEXT NOT NULL
                    );
                    """,
                    ),
                    (3, OUTBOX_SCHEMA),
                    (4, ACCESS_SCHEMA),
                    (5, ORIGINALS_SCHEMA),
                    (6, CATALOG_SCHEMA),
                    (7, PUBLICATIONS_SCHEMA),
                    (8, COLLECTION_CHECKPOINT_SCHEMA),
                    (9, COLLECTION_SCHEDULE_SCHEMA),
                    (10, OUTBOX_ARCHIVE_SCHEMA),
                    (
                        11,
                        """
                    ALTER TABLE trace_runs ADD COLUMN IF NOT EXISTS owner_id TEXT;
                    ALTER TABLE evaluation_runs ADD COLUMN IF NOT EXISTS owner_id TEXT;
                    """,
                    ),
                    (12, ENTERPRISE_ACCESS_SCHEMA),
                    (13, ENTERPRISE_OVERRIDE_SCHEMA),
                    (14, ENTERPRISE_SERVICE_SCHEMA),
                )
                for version, migration in migrations:
                    if version <= current_version:
                        continue
                    # DDL and its version marker commit together. Additive
                    # migrations preserve existing job and lease columns/data.
                    with self._connection.transaction():
                        for statement in migration.split(";"):
                            if statement.strip():
                                self._connection.execute(statement)
                        self._connection.execute(
                            "INSERT INTO schema_migrations (version) VALUES (%s)",
                            (version,),
                        )
            finally:
                self._connection.execute(
                    "SELECT pg_advisory_unlock(%s)", (_MIGRATION_LOCK_KEY,)
                )


class PostgresDataPlatformStore(SQLiteDataPlatformStore):
    """PostgreSQL-backed data platform mapper sharing the stable contract."""

    _catalog_collation = '"C"'
    _catalog_contains = "strpos"
    _catalog_quality = "(v.cleaning_report_json::jsonb ->> 'status')"


class PostgresEvaluationStore(SQLiteEvaluationStore):
    """PostgreSQL-backed evaluation mapper sharing the stable contract."""


class PostgresIndexPublisher(SQLiteIndexPublisher):
    """PostgreSQL-backed index record publisher for durable task recovery."""


def _document_lock_id(tenant_id: str, document_key: str) -> int:
    """Use one stable advisory key for session guards and short transactions."""
    key = json.dumps(
        ["data-document-v1", tenant_id, document_key], ensure_ascii=False
    ).encode()
    return int.from_bytes(sha256(key).digest()[:8], "big", signed=True)


def _connect_with_retry(
    connect: Callable[[], Any],
    operational_error: type[Exception],
    *,
    retries: int,
    delay_seconds: float,
) -> Any:
    """Connect with bounded startup retry for database readiness races.

    Only connection establishment is retried. Schema errors and request-time
    database failures still surface immediately so deployments do not hide
    invalid migrations or credentials behind an unbounded startup loop.
    """

    for attempt in range(retries + 1):
        try:
            return connect()
        except operational_error:
            if attempt >= retries:
                raise
            LOGGER.warning(
                "PostgreSQL is not ready; retrying connection (%d/%d)",
                attempt + 1,
                retries,
            )
            time.sleep(delay_seconds)
    raise AssertionError("unreachable")


def _translate_sql(sql: str) -> str:
    """Translate the intentionally small SQLite SQL dialect to PostgreSQL."""

    match = _INSERT_REPLACE.match(sql.strip())
    if match:
        table = match.group("table")
        columns = _TABLE_COLUMNS.get(table)
        if columns is None:
            raise ValueError(f"unsupported PostgreSQL upsert table: {table}")
        assignments = ", ".join(f"{column} = EXCLUDED.{column}" for column in columns)
        conflict_columns = ", ".join(_TABLE_CONFLICT_COLUMNS[table])
        sql = (
            f"INSERT INTO {table} VALUES ({match.group('values')}) "
            f"ON CONFLICT ({conflict_columns}) DO UPDATE SET {assignments}"
        )
    return sql.replace("?", "%s")
