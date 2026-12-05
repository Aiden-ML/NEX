"""SQLite persistence adapters implementing the platform storage contracts.

SQLite is a durable single-node deployment option and a reference adapter for
the production storage boundary. The application services do not depend on
SQLite-specific types, so a PostgreSQL adapter can replace this module later.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from threading import RLock
from typing import Any

from filelock import FileLock

from agentic_rag.data_platform.contracts import (
    Chunk,
    DataSource,
    DocumentStatus,
    DocumentVersion,
    ExecutionLease,
    JobStatus,
    LineageEvent,
    ProcessingJob,
    RawObject,
    SourceKind,
)
from agentic_rag.data_platform.processing import IndexPublisher
from agentic_rag.data_platform.store import DataPlatformStore
from agentic_rag.evaluation.contracts import (
    EvaluationCase,
    EvaluationDataset,
    EvaluationRun,
    HumanReview,
    TraceRun,
)
from agentic_rag.evaluation.store import EvaluationStore
from agentic_rag.persistence.access import ACCESS_SCHEMA, SQLAccessMixin
from agentic_rag.persistence.catalog import CATALOG_SCHEMA, SQLCatalogMixin
from agentic_rag.persistence.collection_checkpoints import (
    COLLECTION_CHECKPOINT_SCHEMA,
    SQLCollectionCheckpointMixin,
)
from agentic_rag.persistence.enterprise_access import (
    ENTERPRISE_ACCESS_SCHEMA,
    ENTERPRISE_OVERRIDE_SCHEMA,
    ENTERPRISE_SERVICE_SCHEMA,
)
from agentic_rag.persistence.evaluation_rows import (
    evaluation_case,
    evaluation_run,
    trace_run,
)
from agentic_rag.persistence.originals import ORIGINALS_SCHEMA, SQLOriginalsMixin
from agentic_rag.persistence.outbox import (
    OUTBOX_ARCHIVE_SCHEMA,
    OUTBOX_SCHEMA,
    SQLOutboxMixin,
)
from agentic_rag.persistence.publications import (
    PUBLICATIONS_SCHEMA,
    SQLPublicationMixin,
)


class SQLiteDatabase:
    """Own one SQLite connection and initialize the platform schema by default."""

    def __init__(self, path: str | Path, *, initialize_schema: bool = True) -> None:
        """Open path, requiring an existing file when initialization is disabled."""
        self.path = str(path)
        if initialize_schema:
            if self.path != ":memory:":
                Path(self.path).parent.mkdir(parents=True, exist_ok=True)
            self.connection = sqlite3.connect(self.path, check_same_thread=False)
        else:
            uri = Path(self.path).absolute().as_uri() + "?mode=rw"
            self.connection = sqlite3.connect(uri, uri=True, check_same_thread=False)
        self.connection.row_factory = sqlite3.Row
        self._lock = RLock()
        self._transaction_depth = 0
        self._document_locks: dict[str, FileLock] = {}
        self._guard_directory = Path(f"{Path(self.path).resolve()}.locks")
        self._configure(initialize_schema=initialize_schema)
        if initialize_schema:
            self._create_schema()

    def close(self) -> None:
        with self._lock:
            self.connection.close()

    def _configure(self, *, initialize_schema: bool) -> None:
        with self.connection:
            self.connection.execute("PRAGMA foreign_keys = ON")
            if initialize_schema:
                self.connection.execute("PRAGMA journal_mode = WAL")
            self.connection.execute("PRAGMA busy_timeout = 5000")

    def _create_schema(self) -> None:
        schema = """
        CREATE TABLE IF NOT EXISTS data_sources (
            id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, name TEXT NOT NULL,
            kind TEXT NOT NULL, endpoint TEXT, read_only INTEGER NOT NULL,
            metadata_json TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS raw_objects (
            id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, source_id TEXT NOT NULL,
            name TEXT NOT NULL, content_type TEXT NOT NULL, content BLOB NOT NULL,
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
        CREATE TABLE IF NOT EXISTS processing_leases (
            job_id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL,
            token TEXT NOT NULL, expires_at TEXT NOT NULL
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
            steps_json TEXT NOT NULL, status TEXT NOT NULL, latency_ms REAL,
            prompt_tokens INTEGER, completion_tokens INTEGER, cost_usd REAL,
            error TEXT, created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS evaluation_runs (
            id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, dataset_id TEXT NOT NULL,
            target_version TEXT NOT NULL, trace_ids_json TEXT NOT NULL, metrics_json TEXT NOT NULL,
            gate_json TEXT, passed INTEGER, created_at TEXT NOT NULL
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
            version = self.connection.execute("PRAGMA user_version").fetchone()[0]
            if version > 13:
                raise RuntimeError(
                    f"database schema version {version} is newer than supported version 13"
                )
            self.connection.executescript(schema + OUTBOX_SCHEMA)
            if version < 4:
                # Existing unversioned/v3 databases retain all intake records.
                # ACL DDL and its version marker roll back as one short unit.
                with self.document_transaction("", "schema-access-v4"):
                    for statement in ACCESS_SCHEMA.split(";"):
                        if statement.strip():
                            self.connection.execute(statement)
                    self.connection.execute("PRAGMA user_version = 4")
            if version < 5:
                with self.document_transaction("", "schema-originals-v5"):
                    for statement in ORIGINALS_SCHEMA.split(";"):
                        if statement.strip():
                            self.connection.execute(statement)
                    self.connection.execute("PRAGMA user_version = 5")
            if version < 6:
                with self.document_transaction("", "schema-catalog-v6"):
                    for statement in CATALOG_SCHEMA.split(";"):
                        if statement.strip():
                            self.connection.execute(statement)
                    self.connection.execute("PRAGMA user_version = 6")
            if version < 7:
                with self.document_transaction("", "schema-publications-v7"):
                    for statement in PUBLICATIONS_SCHEMA.split(";"):
                        if statement.strip():
                            self.connection.execute(statement)
                    self.connection.execute("PRAGMA user_version = 7")
            if version < 8:
                with self.document_transaction("", "schema-collection-checkpoints-v8"):
                    self.connection.execute(COLLECTION_CHECKPOINT_SCHEMA)
                    self.connection.execute("PRAGMA user_version = 8")
            if version < 9:
                with self.document_transaction("", "schema-outbox-archive-v9"):
                    for statement in OUTBOX_ARCHIVE_SCHEMA.split(";"):
                        if statement.strip():
                            self.connection.execute(statement)
                    self.connection.execute("PRAGMA user_version = 9")
            if version < 10:
                with self.document_transaction("", "schema-evaluation-ownership-v10"):
                    for table in ("trace_runs", "evaluation_runs"):
                        columns = self.connection.execute(f"PRAGMA table_info({table})")
                        if all(column["name"] != "owner_id" for column in columns):
                            self.connection.execute(
                                f"ALTER TABLE {table} ADD COLUMN owner_id TEXT"
                            )
                    self.connection.execute("PRAGMA user_version = 10")
            if version < 11:
                with self.document_transaction("", "schema-enterprise-access-v11"):
                    for statement in ENTERPRISE_ACCESS_SCHEMA.split(";"):
                        if statement.strip():
                            self.connection.execute(statement)
                    self.connection.execute("PRAGMA user_version = 11")
            if version < 12:
                with self.document_transaction("", "schema-enterprise-overrides-v12"):
                    for statement in ENTERPRISE_OVERRIDE_SCHEMA.split(";"):
                        if statement.strip():
                            self.connection.execute(statement)
                    self.connection.execute("PRAGMA user_version = 12")
            if version < 13:
                with self.document_transaction("", "schema-enterprise-services-v13"):
                    for statement in ENTERPRISE_SERVICE_SCHEMA.split(";"):
                        if statement.strip():
                            self.connection.execute(statement)
                    self.connection.execute("PRAGMA user_version = 13")

    def execute(self, sql: str, parameters: tuple[Any, ...] = ()) -> None:
        with self._lock:
            if self._transaction_depth:
                self.connection.execute(sql, parameters)
            else:
                with self.connection:
                    self.connection.execute(sql, parameters)

    def lock_outbox_id(self, message_id: str) -> None:
        """The enclosing BEGIN IMMEDIATE already serializes writes for every ID."""

    @contextmanager
    def document_guard(self, tenant_id: str, document_key: str) -> Iterator[None]:
        """Hold an OS-backed document lock, allowing short SQL units inside.

        Native FileLock releases on process exit; stable hashed paths are shared
        by connections/processes opening the same database. FileLock owns native
        lock-file cleanup; application code must not remove these paths.
        In-memory databases use only their connection's reentrant lock.
        """
        with self._lock:
            if self._transaction_depth or self.connection.in_transaction:
                raise ValueError("Document guard must enter outside a transaction")
            if self.path == ":memory:":
                yield
                return
            key = json.dumps([tenant_id, document_key], ensure_ascii=False).encode()
            digest = sha256(key).hexdigest()
            lock = self._document_locks.get(digest)
            if lock is None:
                self._guard_directory.mkdir(parents=True, exist_ok=True)
                lock = FileLock(self._guard_directory / f"{digest}.lock")
                self._document_locks[digest] = lock
            with lock:
                yield

    @contextmanager
    def document_transaction(
        self, tenant_id: str, document_key: str, *, require_outermost: bool = False
    ) -> Iterator[None]:
        """Lock allocation across SQLite connections and atomically commit intake.

        SQLite reserves its writer lock before reading revisions. Nested units
        use savepoints, so a store call never commits an outer intake halfway.
        The lock is database-wide; keep this unit free of network/file work.
        """
        with self._lock:
            depth = self._transaction_depth
            if require_outermost and depth:
                raise ValueError("Document intake must own the outermost transaction")
            savepoint = f"data_intake_{depth}"
            self.connection.execute(
                "BEGIN IMMEDIATE" if depth == 0 else f"SAVEPOINT {savepoint}"
            )
            self._transaction_depth += 1
            try:
                yield
                if depth == 0:
                    self.connection.commit()
                else:
                    self.connection.execute(f"RELEASE SAVEPOINT {savepoint}")
            except BaseException:
                if depth == 0:
                    self.connection.rollback()
                else:
                    self.connection.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
                    self.connection.execute(f"RELEASE SAVEPOINT {savepoint}")
                raise
            finally:
                self._transaction_depth -= 1

    def fetch_one(self, sql: str, parameters: tuple[Any, ...] = ()) -> sqlite3.Row:
        with self._lock:
            row = self.connection.execute(sql, parameters).fetchone()
        if row is None:
            raise KeyError("stored resource was not found")
        return row

    def fetch_all(
        self, sql: str, parameters: tuple[Any, ...] = ()
    ) -> list[sqlite3.Row]:
        with self._lock:
            return list(self.connection.execute(sql, parameters).fetchall())


class SQLiteDataPlatformStore(
    SQLCollectionCheckpointMixin,
    SQLPublicationMixin,
    SQLCatalogMixin,
    SQLOriginalsMixin,
    SQLAccessMixin,
    SQLOutboxMixin,
    DataPlatformStore,
):
    """Durable tenant-scoped data platform store."""

    def __init__(self, database: SQLiteDatabase) -> None:
        self._database = database

    def document_guard(self, tenant_id: str, document_key: str):
        """Serialize document I/O without holding a database transaction."""
        return self._database.document_guard(tenant_id, document_key)

    def document_transaction(
        self, tenant_id: str, document_key: str, *, require_outermost: bool = False
    ):
        """Use the backend's transaction and document-allocation lock."""
        return self._database.document_transaction(
            tenant_id, document_key, require_outermost=require_outermost
        )

    def save_source(self, source: DataSource) -> None:
        self._database.execute(
            "INSERT OR REPLACE INTO data_sources VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                source.id,
                source.tenant_id,
                source.name,
                source.kind.value,
                source.endpoint,
                int(source.read_only),
                _json(source.metadata),
                _timestamp(source.created_at),
            ),
        )

    def get_source(self, tenant_id: str, source_id: str) -> DataSource:
        row = self._owned("data_sources", tenant_id, source_id)
        return DataSource(
            row["id"],
            row["tenant_id"],
            row["name"],
            SourceKind(row["kind"]),
            row["endpoint"],
            bool(row["read_only"]),
            _loads(row["metadata_json"]),
            _datetime(row["created_at"]),
        )

    def list_sources(self, tenant_id: str) -> list[DataSource]:
        return [
            self.get_source(tenant_id, row["id"])
            for row in self._database.fetch_all(
                "SELECT id FROM data_sources WHERE tenant_id = ? ORDER BY created_at",
                (tenant_id,),
            )
        ]

    def save_raw_object(self, raw_object: RawObject) -> None:
        self._database.execute(
            "INSERT OR REPLACE INTO raw_objects VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                raw_object.id,
                raw_object.tenant_id,
                raw_object.source_id,
                raw_object.name,
                raw_object.content_type,
                raw_object.content,
                raw_object.sha256,
                _timestamp(raw_object.created_at),
            ),
        )

    def get_raw_object(self, tenant_id: str, raw_object_id: str) -> RawObject:
        row = self._owned("raw_objects", tenant_id, raw_object_id)
        return RawObject(
            row["id"],
            row["tenant_id"],
            row["source_id"],
            row["name"],
            row["content_type"],
            bytes(row["content"]),
            row["sha256"],
            _datetime(row["created_at"]),
        )

    def save_version(self, version: DocumentVersion) -> None:
        existing = self._database.fetch_all(
            "SELECT tenant_id, source_id, raw_object_id, document_key, version FROM document_versions WHERE id = ?",
            (version.id,),
        )
        if existing and any(
            existing[0][key] != getattr(version, key)
            for key in (
                "tenant_id",
                "source_id",
                "raw_object_id",
                "document_key",
                "version",
            )
        ):
            raise ValueError("Document revision identity cannot change")
        self._database.execute(
            """INSERT INTO document_versions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (id) DO UPDATE SET
                name = excluded.name, content_type = excluded.content_type,
                cleaned_text = excluded.cleaned_text, status = excluded.status,
                metadata_json = excluded.metadata_json, cleaning_report_json = excluded.cleaning_report_json,
                published_at = excluded.published_at
            """,
            (
                version.id,
                version.tenant_id,
                version.source_id,
                version.raw_object_id,
                version.document_key,
                version.version,
                version.name,
                version.content_type,
                version.cleaned_text,
                version.status.value,
                _json(version.metadata),
                _json(version.cleaning_report),
                _timestamp(version.created_at),
                _timestamp(version.published_at) if version.published_at else None,
            ),
        )

    def get_version(self, tenant_id: str, version_id: str) -> DocumentVersion:
        row = self._owned("document_versions", tenant_id, version_id)
        return _document_version(row)

    def list_versions(self, tenant_id: str, document_key: str) -> list[DocumentVersion]:
        return [
            _document_version(row)
            for row in self._database.fetch_all(
                "SELECT * FROM document_versions WHERE tenant_id = ? AND document_key = ? ORDER BY version",
                (tenant_id, document_key),
            )
        ]

    def get_intake_head(
        self, tenant_id: str, document_key: str, source_id: str
    ) -> tuple[DocumentVersion | None, bool]:
        """Load one revision body and check source identity without decoding earlier revisions."""
        rows = self._database.fetch_all(
            """SELECT latest.*, EXISTS (
                   SELECT 1 FROM document_versions AS prior
                   WHERE prior.tenant_id = latest.tenant_id
                     AND prior.document_key = latest.document_key AND prior.source_id <> ?
               ) AS has_other_source
               FROM document_versions AS latest
               WHERE latest.tenant_id = ? AND latest.document_key = ?
               ORDER BY latest.version DESC LIMIT 1""",
            (source_id, tenant_id, document_key),
        )
        return (
            (_document_version(rows[0]), bool(rows[0]["has_other_source"]))
            if rows
            else (None, False)
        )

    def save_chunk(self, chunk: Chunk) -> None:
        self._database.execute(
            "INSERT OR REPLACE INTO chunks VALUES (?, ?, ?, ?, ?, ?)",
            (
                chunk.id,
                chunk.tenant_id,
                chunk.document_version_id,
                chunk.ordinal,
                chunk.text,
                _json(chunk.metadata),
            ),
        )

    def list_chunks(self, tenant_id: str, version_id: str) -> list[Chunk]:
        return [
            Chunk(
                row["id"],
                row["tenant_id"],
                row["document_version_id"],
                row["ordinal"],
                row["text"],
                _loads(row["metadata_json"]),
            )
            for row in self._database.fetch_all(
                "SELECT * FROM chunks WHERE tenant_id = ? AND document_version_id = ? ORDER BY ordinal",
                (tenant_id, version_id),
            )
        ]

    def save_job(self, job: ProcessingJob) -> None:
        self._database.execute(
            "INSERT OR REPLACE INTO processing_jobs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                job.id,
                job.tenant_id,
                job.operation,
                job.resource_id,
                job.status.value,
                job.attempt,
                job.max_attempts,
                job.error,
                _timestamp(job.created_at),
                _timestamp(job.updated_at),
            ),
        )

    def get_job(self, tenant_id: str, job_id: str) -> ProcessingJob:
        row = self._owned("processing_jobs", tenant_id, job_id)
        return ProcessingJob(
            row["id"],
            row["tenant_id"],
            row["operation"],
            row["resource_id"],
            JobStatus(row["status"]),
            row["attempt"],
            row["max_attempts"],
            row["error"],
            _datetime(row["created_at"]),
            _datetime(row["updated_at"]),
        )

    def get_lease(self, tenant_id: str, job_id: str) -> ExecutionLease | None:
        """Read a tenant-filtered lease inside a short, nestable SQL unit."""
        with self.document_transaction(tenant_id, job_id):
            rows = self._database.fetch_all(
                "SELECT * FROM processing_leases WHERE tenant_id = ? AND job_id = ?",
                (tenant_id, job_id),
            )
            if not rows:
                return None
            row = rows[0]
            return ExecutionLease(
                row["job_id"],
                row["tenant_id"],
                row["token"],
                _datetime(row["expires_at"]),
            )

    def save_lease(self, lease: ExecutionLease) -> None:
        """Upsert a lease atomically without taking over another tenant's ID."""
        with self.document_transaction(lease.tenant_id, lease.job_id):
            self.get_job(lease.tenant_id, lease.job_id)
            self._database.execute(
                """INSERT INTO processing_leases VALUES (?, ?, ?, ?)
                ON CONFLICT (job_id) DO UPDATE SET
                    token = excluded.token, expires_at = excluded.expires_at
                WHERE processing_leases.tenant_id = excluded.tenant_id""",
                (
                    lease.job_id,
                    lease.tenant_id,
                    lease.token,
                    _timestamp(lease.expires_at),
                ),
            )
            row = self._database.fetch_one(
                "SELECT tenant_id FROM processing_leases WHERE job_id = ?",
                (lease.job_id,),
            )
            if row["tenant_id"] != lease.tenant_id:
                raise PermissionError("resource belongs to another tenant")

    def delete_lease(self, tenant_id: str, job_id: str) -> None:
        """Delete only the matching tenant/job pair; missing leases are ignored."""
        with self.document_transaction(tenant_id, job_id):
            self._database.execute(
                "DELETE FROM processing_leases WHERE tenant_id = ? AND job_id = ?",
                (tenant_id, job_id),
            )

    def replace_chunks(
        self, tenant_id: str, version_id: str, chunks: list[Chunk]
    ) -> None:
        """Commit a complete replacement or restore all previous chunks on error."""
        version = self.get_version(tenant_id, version_id)
        with self.document_transaction(tenant_id, version.document_key):
            for chunk in chunks:
                if (chunk.tenant_id, chunk.document_version_id) != (
                    tenant_id,
                    version_id,
                ):
                    raise ValueError("Replacement chunk belongs to another version")
                existing = self._database.fetch_all(
                    "SELECT tenant_id, document_version_id FROM chunks WHERE id = ?",
                    (chunk.id,),
                )
                if existing and (
                    existing[0]["tenant_id"],
                    existing[0]["document_version_id"],
                ) != (tenant_id, version_id):
                    raise ValueError("Replacement chunk ID belongs to another version")
            self._database.execute(
                "DELETE FROM chunks WHERE tenant_id = ? AND document_version_id = ?",
                (tenant_id, version_id),
            )
            for chunk in chunks:
                self.save_chunk(chunk)

    def save_lineage(self, event: LineageEvent) -> None:
        self._database.execute(
            "INSERT OR REPLACE INTO lineage_events VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                event.id,
                event.tenant_id,
                event.job_id,
                event.event_type,
                _json(event.input_ids),
                _json(event.output_ids),
                _json(event.metadata),
                _timestamp(event.created_at),
            ),
        )

    def list_lineage(self, tenant_id: str, resource_id: str) -> list[LineageEvent]:
        events = self._database.fetch_all(
            "SELECT * FROM lineage_events WHERE tenant_id = ? ORDER BY created_at",
            (tenant_id,),
        )
        return [
            LineageEvent(
                row["id"],
                row["tenant_id"],
                row["job_id"],
                row["event_type"],
                tuple(_loads(row["input_ids_json"])),
                tuple(_loads(row["output_ids_json"])),
                _loads(row["metadata_json"]),
                _datetime(row["created_at"]),
            )
            for row in events
            if resource_id
            in (*_loads(row["input_ids_json"]), *_loads(row["output_ids_json"]))
        ]

    def _owned(self, table: str, tenant_id: str, resource_id: str) -> sqlite3.Row:
        row = self._database.fetch_one(
            f"SELECT * FROM {table} WHERE id = ?", (resource_id,)
        )
        if row["tenant_id"] != tenant_id:
            raise PermissionError("resource belongs to another tenant")
        return row


class SQLiteIndexPublisher(IndexPublisher):
    """Durable reference index for single-node deployments and recovery tests."""

    def __init__(self, database: SQLiteDatabase) -> None:
        self._database = database

    def publish(
        self, tenant_id: str, version: DocumentVersion, chunks: list[Chunk]
    ) -> None:
        self._database.execute(
            "DELETE FROM index_records WHERE tenant_id = ? AND document_version_id = ?",
            (tenant_id, version.id),
        )
        for chunk in chunks:
            self._database.execute(
                "INSERT OR REPLACE INTO index_records VALUES (?, ?, ?, ?, ?, ?)",
                (
                    tenant_id,
                    version.id,
                    chunk.id,
                    chunk.ordinal,
                    chunk.text,
                    _json(chunk.metadata),
                ),
            )

    def delete(self, tenant_id: str, version: DocumentVersion) -> None:
        self._database.execute(
            "DELETE FROM index_records WHERE tenant_id = ? AND document_version_id = ?",
            (tenant_id, version.id),
        )


class SQLiteEvaluationStore(EvaluationStore):
    """Durable tenant-scoped evaluation store."""

    def __init__(self, database: SQLiteDatabase) -> None:
        self._database = database
        from agentic_rag.persistence.evaluation_results import initialize_results

        initialize_results(database)

    def save_scored_run(self, run, results):
        """Persist the summary and immutable per-case scores in one transaction."""
        from agentic_rag.persistence.evaluation_results import save_results

        save_results(self._database, run, results, self.save_run)

    def get_run_results(self, run):
        """Read original per-case scores; legacy summaries have no snapshot."""
        from agentic_rag.persistence.evaluation_results import load_results

        return load_results(self._database, run)

    def save_dataset(self, dataset: EvaluationDataset) -> None:
        self._database.execute(
            "INSERT OR REPLACE INTO evaluation_datasets VALUES (?, ?, ?, ?, ?, ?)",
            (
                dataset.id,
                dataset.tenant_id,
                dataset.name,
                dataset.version,
                dataset.description,
                _timestamp(dataset.created_at),
            ),
        )

    def get_dataset(self, tenant_id: str, dataset_id: str) -> EvaluationDataset:
        row = self._owned("evaluation_datasets", tenant_id, dataset_id)
        return EvaluationDataset(
            row["id"],
            row["tenant_id"],
            row["name"],
            row["version"],
            row["description"],
            _datetime(row["created_at"]),
        )

    def list_datasets(self, tenant_id: str) -> list[EvaluationDataset]:
        return [
            self.get_dataset(tenant_id, row["id"])
            for row in self._database.fetch_all(
                "SELECT id FROM evaluation_datasets WHERE tenant_id = ? ORDER BY created_at",
                (tenant_id,),
            )
        ]

    def save_case(self, case: EvaluationCase) -> None:
        self._database.execute(
            "INSERT OR REPLACE INTO evaluation_cases VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                case.id,
                case.dataset_id,
                case.tenant_id,
                case.prompt,
                case.expected_answer,
                _json(case.expected_evidence_ids),
                _json(case.metadata),
            ),
        )

    def get_case(self, tenant_id: str, case_id: str) -> EvaluationCase:
        row = self._owned("evaluation_cases", tenant_id, case_id)
        return evaluation_case(row)

    def list_cases(self, tenant_id: str, dataset_id: str) -> list[EvaluationCase]:
        return [
            evaluation_case(row)
            for row in self._database.fetch_all(
                "SELECT * FROM evaluation_cases WHERE tenant_id = ? AND dataset_id = ? ORDER BY id",
                (tenant_id, dataset_id),
            )
        ]

    def save_trace(self, trace: TraceRun) -> None:
        self._database.execute(
            "INSERT OR REPLACE INTO trace_runs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                trace.id,
                trace.tenant_id,
                trace.case_id,
                trace.target_version,
                trace.prompt,
                trace.answer,
                _json(
                    [asdict(step) | {"kind": step.kind.value} for step in trace.steps]
                ),
                trace.status,
                trace.latency_ms,
                trace.prompt_tokens,
                trace.completion_tokens,
                trace.cost_usd,
                trace.error,
                _timestamp(trace.created_at),
                trace.owner_id,
            ),
        )

    def get_trace(self, tenant_id: str, trace_id: str) -> TraceRun:
        row = self._owned("trace_runs", tenant_id, trace_id)
        return trace_run(row)

    def list_traces(self, tenant_id: str, case_id: str | None = None) -> list[TraceRun]:
        sql = "SELECT * FROM trace_runs WHERE tenant_id = ?"
        parameters: tuple[Any, ...] = (tenant_id,)
        if case_id is not None:
            sql += " AND case_id = ?"
            parameters += (case_id,)
        sql += " ORDER BY created_at"
        return [trace_run(row) for row in self._database.fetch_all(sql, parameters)]

    def list_scoring_traces(
        self, tenant_id: str, dataset_id: str, target_version: str, user_id: str
    ) -> list[TraceRun]:
        """Read only shared or caller-owned traces for one dataset and target."""
        rows = self._database.fetch_all(
            "SELECT trace.* FROM trace_runs AS trace "
            "JOIN evaluation_cases AS case_row "
            "ON case_row.id = trace.case_id AND case_row.tenant_id = trace.tenant_id "
            "WHERE trace.tenant_id = ? AND case_row.dataset_id = ? "
            "AND trace.target_version = ? AND (trace.owner_id IS NULL OR trace.owner_id = ?) "
            "ORDER BY trace.created_at",
            (tenant_id, dataset_id, target_version, user_id),
        )
        return [trace_run(row) for row in rows]

    def save_run(self, run: EvaluationRun) -> None:
        self._database.execute(
            "INSERT OR REPLACE INTO evaluation_runs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                run.id,
                run.tenant_id,
                run.dataset_id,
                run.target_version,
                _json(run.trace_ids),
                _json([asdict(metric) for metric in run.metrics]),
                _json(asdict(run.gate)) if run.gate else None,
                run.passed,
                _timestamp(run.created_at),
                run.owner_id,
            ),
        )

    def get_run(self, tenant_id: str, run_id: str) -> EvaluationRun:
        return evaluation_run(self._owned("evaluation_runs", tenant_id, run_id))

    def list_runs(
        self, tenant_id: str, dataset_id: str | None = None
    ) -> list[EvaluationRun]:
        sql = "SELECT * FROM evaluation_runs WHERE tenant_id = ?"
        parameters: tuple[Any, ...] = (tenant_id,)
        if dataset_id is not None:
            sql += " AND dataset_id = ?"
            parameters += (dataset_id,)
        sql += " ORDER BY created_at"
        return [
            evaluation_run(row) for row in self._database.fetch_all(sql, parameters)
        ]

    def save_review(self, review: HumanReview) -> None:
        self._database.execute(
            "INSERT OR REPLACE INTO human_reviews VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                review.id,
                review.tenant_id,
                review.trace_id,
                review.reviewer_id,
                review.label,
                review.comment,
                _timestamp(review.created_at),
            ),
        )

    def list_reviews(self, tenant_id: str, trace_id: str) -> list[HumanReview]:
        return [
            HumanReview(
                id=row["id"],
                tenant_id=row["tenant_id"],
                trace_id=row["trace_id"],
                reviewer_id=row["reviewer_id"],
                label=row["label"],
                comment=row["comment"],
                created_at=_datetime(row["created_at"]),
            )
            for row in self._database.fetch_all(
                "SELECT * FROM human_reviews WHERE tenant_id = ? AND trace_id = ? "
                "ORDER BY created_at DESC, id DESC",
                (tenant_id, trace_id),
            )
        ]

    def _owned(self, table: str, tenant_id: str, resource_id: str) -> sqlite3.Row:
        row = self._database.fetch_one(
            f"SELECT * FROM {table} WHERE id = ?", (resource_id,)
        )
        if row["tenant_id"] != tenant_id:
            raise PermissionError("evaluation resource belongs to another tenant")
        return row


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)


def _loads(value: str) -> Any:
    return json.loads(value)


def _timestamp(value: datetime) -> str:
    return value.isoformat()


def _datetime(value: str) -> datetime:
    return datetime.fromisoformat(value)


def _document_version(row: sqlite3.Row) -> DocumentVersion:
    return DocumentVersion(
        row["id"],
        row["tenant_id"],
        row["source_id"],
        row["raw_object_id"],
        row["document_key"],
        row["version"],
        row["name"],
        row["content_type"],
        row["cleaned_text"],
        DocumentStatus(row["status"]),
        _loads(row["metadata_json"]),
        _loads(row["cleaning_report_json"]),
        _datetime(row["created_at"]),
        _datetime(row["published_at"]) if row["published_at"] else None,
    )
