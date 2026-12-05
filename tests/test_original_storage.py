"""Original-ledger contracts on memory, real SQLite and the PG SQL harness.

The PostgreSQL harness translates SQL to SQLite and records advisory calls; it
does not establish acceptance against a running PostgreSQL server.
"""

import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import fields, replace
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, RLock
from unittest.mock import patch

from test_data_lease_storage import PostgresContractConnection

from agentic_rag.data_platform.access_contracts import (
    AccessAuditEvent,
    AccessRole,
    ResourceGrant,
    ResourceKind,
    ResourcePolicy,
)
from agentic_rag.data_platform.contracts import (
    DataSource,
    DocumentStatus,
    DocumentVersion,
    ExecutionLease,
    ProcessingJob,
    RawObject,
    SourceKind,
)
from agentic_rag.data_platform.original_contracts import OriginalStatus, OriginalUpload
from agentic_rag.data_platform.outbox_contracts import OutboxMessage
from agentic_rag.data_platform.store import InMemoryDataPlatformStore
from agentic_rag.persistence.originals import ORIGINALS_SCHEMA
from agentic_rag.persistence.postgres import (
    _MIGRATION_LOCK_KEY,
    PostgresDatabase,
    PostgresDataPlatformStore,
    _document_lock_id,
)
from agentic_rag.persistence.sqlite import SQLiteDatabase, SQLiteDataPlatformStore


class OriginalStorageContract:
    """Run identical state/identity/transaction requirements on all adapters."""

    def setUp(self):
        self.now = datetime(2026, 11, 28, tzinfo=UTC)
        self.source = DataSource("source", "tenant-a", "Files", SourceKind.FILE)
        for source in (
            self.source,
            replace(self.source, id="other-source"),
            replace(self.source, id="foreign-source", tenant_id="tenant-b"),
        ):
            self.store.save_source(source)
        self.upload = OriginalUpload(
            "raw",
            "tenant-a",
            "source",
            "doc",
            "uploader",
            "remote",
            "originals/tenant-a/raw",
            7,
            "a" * 64,
            self.now,
            created_at=self.now,
            updated_at=self.now,
        )

    def add_catalog(self, upload=None, *, raw_changes=None, version_changes=None):
        """Create real raw/version rows, allowing deliberately conflicting fixtures."""
        upload = upload or self.upload
        raw = RawObject(
            upload.raw_object_id,
            upload.tenant_id,
            upload.source_id,
            "file.txt",
            "text/plain",
            b"",
            upload.sha256,
        )
        version = DocumentVersion(
            f"version-{upload.raw_object_id}",
            upload.tenant_id,
            upload.source_id,
            upload.raw_object_id,
            upload.document_key,
            1,
            "file.txt",
            "text/plain",
        )
        self.store.save_raw_object(replace(raw, **(raw_changes or {})))
        self.store.save_version(replace(version, **(version_changes or {})))

    def remove_catalog(self, raw_id="raw"):
        if isinstance(self.store, InMemoryDataPlatformStore):
            self.store.raw_objects.pop(raw_id, None)
            for version in list(self.store.versions.values()):
                if version.raw_object_id == raw_id or version.id == f"version-{raw_id}":
                    self.store.versions.pop(version.id)
        else:
            self.database.execute("DELETE FROM raw_objects WHERE id = ?", (raw_id,))
            self.database.execute(
                "DELETE FROM document_versions WHERE raw_object_id = ? OR id = ?",
                (raw_id, f"version-{raw_id}"),
            )

    def test_scoped_roundtrip_and_global_identity_cannot_be_taken_over(self):
        self.assertIsNone(self.store.get_original_upload("tenant-a", "missing"))
        self.store.save_original_upload(self.upload)
        self.assertEqual(self.store.get_original_upload("tenant-a", "raw"), self.upload)
        self.assertIsNone(self.store.get_original_upload("tenant-b", "raw"))
        foreign = replace(self.upload, tenant_id="tenant-b", source_id="foreign-source")
        with self.assertRaises(PermissionError):
            self.store.save_original_upload(foreign)
        self.assertEqual(self.store.get_original_upload("tenant-a", "raw"), self.upload)

    def test_every_nonkey_identity_field_is_immutable_including_created_at(self):
        self.store.save_original_upload(self.upload)
        changes = {
            "source_id": "other-source",
            "document_key": "other-doc",
            "uploader_id": "other-uploader",
            "store_id": "other-store",
            "object_key": "other-key",
            "size_bytes": 8,
            "sha256": "b" * 64,
            "created_at": self.now + timedelta(microseconds=1),
        }
        for name, value in changes.items():
            with self.subTest(field=name), self.assertRaises(ValueError):
                self.store.save_original_upload(replace(self.upload, **{name: value}))
            self.assertEqual(
                self.store.get_original_upload("tenant-a", "raw"), self.upload
            )

    def test_missing_and_foreign_sources_reject_before_reservation(self):
        for source_id, error in (
            ("missing", KeyError),
            ("foreign-source", PermissionError),
        ):
            with self.subTest(source=source_id), self.assertRaises(error):
                self.store.save_original_upload(
                    replace(self.upload, source_id=source_id)
                )
        self.assertIsNone(self.store.get_original_upload("tenant-a", "raw"))

    def test_bounded_input_and_all_timestamps_are_validated(self):
        invalid = {
            "size_bytes": [0, -1, True, 1.5, "1", 8 * 1024**2 + 1],
            "sha256": ["a" * 63, "g" * 64, "a" * 65, None],
            "store_id": ["", "  ", "s" * 257, "bad\x00id", None],
            "object_key": ["", "k" * 1025, "中" * 342, "key\x00", None],
            "raw_object_id": ["", "r" * 257],
            "tenant_id": ["", "t" * 257],
            "source_id": ["", "s" * 257],
            "document_key": ["", "d" * 501],
            "uploader_id": ["", "u" * 257],
            "status": ["invalid", None],
            "cleanup_attempts": [-1, True, 1.5, "1", 2**31],
            "last_error": [1, "e" * 4097, "err\x00or"],
        }
        for name in ("cleanup_at", "created_at", "updated_at", "cleaned_at"):
            invalid[name] = [datetime(2026, 11, 28), "2026-11-28"]
        for name, values in invalid.items():
            for value in values:
                with (
                    self.subTest(field=name, value=str(value)[:40]),
                    self.assertRaises(ValueError),
                ):
                    self.store.save_original_upload(
                        replace(self.upload, **{name: value})
                    )
        self.assertIsNone(self.store.get_original_upload("tenant-a", "raw"))

    def test_input_boundaries_and_hex_case_are_portable(self):
        upload = replace(
            self.upload,
            raw_object_id="r" * 256,
            uploader_id="u" * 256,
            document_key="d" * 500,
            store_id="s" * 256,
            object_key="k" * 1024,
            size_bytes=8 * 1024**2,
            sha256="A" * 64,
            cleanup_attempts=2**31 - 1,
            last_error="e" * 4096,
        )
        self.store.save_original_upload(upload)
        self.assertEqual(
            self.store.get_original_upload("tenant-a", upload.raw_object_id), upload
        )

    def test_committed_requires_raw_then_version_and_keeps_pending_on_failure(self):
        self.store.save_original_upload(self.upload)
        committed = replace(self.upload, status=OriginalStatus.COMMITTED)
        with self.assertRaises(ValueError):
            self.store.save_original_upload(committed)
        self.add_catalog(version_changes={"raw_object_id": "another-raw"})
        with self.assertRaises(ValueError):
            self.store.save_original_upload(committed)
        self.assertEqual(self.store.get_original_upload("tenant-a", "raw"), self.upload)
        self.remove_catalog()
        self.add_catalog()
        self.store.save_original_upload(committed)
        self.assertEqual(self.store.get_original_upload("tenant-a", "raw"), committed)
        self.assertEqual(self.store.list_due_original_uploads(now=self.now), [])

    def test_commit_rejects_wrong_raw_source_hash_body_or_tenant(self):
        self.store.save_original_upload(self.upload)
        for changes, error in (
            ({"source_id": "other-source"}, ValueError),
            ({"sha256": "b" * 64}, ValueError),
            ({"content": b"inline"}, ValueError),
            ({"tenant_id": "tenant-b"}, PermissionError),
        ):
            self.remove_catalog()
            self.add_catalog(raw_changes=changes)
            with self.subTest(changes=changes), self.assertRaises(error):
                self.store.save_original_upload(
                    replace(self.upload, status=OriginalStatus.COMMITTED)
                )
        self.assertEqual(self.store.get_original_upload("tenant-a", "raw"), self.upload)

    def test_commit_rejects_wrong_version_source_document_or_tenant(self):
        for changes in (
            {"source_id": "other-source"},
            {"document_key": "other-doc"},
            {"tenant_id": "tenant-b"},
        ):
            self.remove_catalog()
            self.add_catalog(version_changes=changes)
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.store.save_original_upload(
                    replace(self.upload, status=OriginalStatus.COMMITTED)
                )

    def test_state_machine_is_one_way_and_referenced_retirement_is_rejected(self):
        self.store.save_original_upload(self.upload)
        self.store.save_original_upload(self.upload)
        self.add_catalog()
        committed = replace(self.upload, status=OriginalStatus.COMMITTED)
        self.store.save_original_upload(committed)
        self.store.save_original_upload(committed)
        for target in (OriginalStatus.PENDING, OriginalStatus.RETIRED):
            with self.subTest(target=target), self.assertRaises(ValueError):
                self.store.save_original_upload(replace(self.upload, status=target))
        self.remove_catalog()
        with self.assertRaises(ValueError):
            self.store.save_original_upload(
                replace(self.upload, status=OriginalStatus.RETIRED)
            )

    def test_retired_reservations_never_revive_and_can_schedule_rechecks(self):
        self.store.save_original_upload(self.upload)
        retired = replace(self.upload, status=OriginalStatus.RETIRED)
        self.store.save_original_upload(retired)
        # Even when matching metadata appears late, a retired ID never revives.
        self.add_catalog()
        for target in (OriginalStatus.PENDING, OriginalStatus.COMMITTED):
            with self.subTest(target=target), self.assertRaises(ValueError):
                self.store.save_original_upload(replace(retired, status=target))
        updated = replace(
            retired, cleanup_attempts=1, cleanup_at=self.now + timedelta(minutes=1)
        )
        self.store.save_original_upload(updated)
        self.assertEqual(self.store.get_original_upload("tenant-a", "raw"), updated)
        self.assertTrue(self.store.has_raw_reference("tenant-a", "raw"))

    def test_raw_or_version_only_references_also_protect_foreign_ids_and_deleted_versions(
        self,
    ):
        self.store.save_original_upload(self.upload)
        self.assertFalse(self.store.has_raw_reference("tenant-a", "raw"))
        for tenant in ("tenant-a", "tenant-b"):
            self.remove_catalog()
            self.store.save_raw_object(
                RawObject("raw", tenant, "source", "f", "text/plain", b"", "a" * 64)
            )
            self.assertTrue(self.store.has_raw_reference("tenant-a", "raw"))
            with self.assertRaises(ValueError):
                self.store.save_original_upload(
                    replace(self.upload, status=OriginalStatus.RETIRED)
                )
            self.remove_catalog()
            self.store.save_version(
                DocumentVersion(
                    "reference",
                    tenant,
                    "source",
                    "raw",
                    "doc",
                    1,
                    "f",
                    "text/plain",
                    status=DocumentStatus.DELETED,
                )
            )
            self.assertTrue(self.store.has_raw_reference("tenant-a", "raw"))
            with self.assertRaises(ValueError):
                self.store.save_original_upload(
                    replace(self.upload, status=OriginalStatus.RETIRED)
                )

    def test_reference_query_failure_cannot_authorize_retirement(self):
        self.store.save_original_upload(self.upload)
        with patch.object(
            self.store,
            "_has_global_raw_reference",
            side_effect=PermissionError("conflict"),
        ):
            with self.assertRaises(PermissionError):
                self.store.has_raw_reference("tenant-a", "raw")
            with self.assertRaises(PermissionError):
                self.store.save_original_upload(
                    replace(self.upload, status=OriginalStatus.RETIRED)
                )
        self.assertEqual(self.store.get_original_upload("tenant-a", "raw"), self.upload)

    def test_due_global_order_default_limit_offsets_and_backoff(self):
        offset = timezone(timedelta(hours=8))
        early = replace(
            self.upload,
            raw_object_id="early",
            cleanup_at=self.now - timedelta(seconds=1),
        )
        tied_a = replace(
            self.upload, raw_object_id="a", cleanup_at=self.now.astimezone(offset)
        )
        tied_b = replace(
            self.upload,
            raw_object_id="b",
            tenant_id="tenant-b",
            source_id="foreign-source",
            status=OriginalStatus.RETIRED,
            cleaned_at=self.now,
        )
        future = replace(
            self.upload,
            raw_object_id="future",
            cleanup_at=self.now + timedelta(microseconds=1),
        )
        for upload in (tied_b, future, tied_a, early):
            self.store.save_original_upload(upload)
        self.assertEqual(self.store.list_due_original_uploads(now=self.now), [early])
        self.assertEqual(
            self.store.list_due_original_uploads(now=self.now, limit=1000),
            [early, tied_a, tied_b],
        )
        self.assertEqual(
            self.store.list_due_original_uploads(now=future.cleanup_at, limit=1000),
            [early, tied_a, tied_b, future],
        )
        delayed = replace(
            early,
            cleanup_at=self.now + timedelta(minutes=1),
            cleanup_attempts=2,
            last_error="retry",
            updated_at=self.now,
        )
        self.store.save_original_upload(delayed)
        self.assertEqual(
            self.store.list_due_original_uploads(now=self.now, limit=1000),
            [tied_a, tied_b],
        )
        self.assertEqual(
            self.store.list_due_original_uploads(now=delayed.cleanup_at, limit=1000),
            [tied_a, tied_b, future, delayed],
        )

    def test_due_rejects_invalid_limit_and_naive_clock(self):
        for limit in (0, -1, 1001, True, 1.5, "2", None):
            with self.subTest(limit=limit), self.assertRaises(ValueError):
                self.store.list_due_original_uploads(now=self.now, limit=limit)
        for now in (datetime(2026, 11, 28), None, "2026-11-28"):
            with self.subTest(now=now), self.assertRaises(ValueError):
                self.store.list_due_original_uploads(now=now)

    def test_outer_rollback_restores_pending_and_all_catalog_job_outbox_rows(self):
        self.store.save_original_upload(self.upload)
        job = ProcessingJob("job", "tenant-a", "process_document", "version-raw")
        message = OutboxMessage(
            "message", "tenant-a", job.id, job.resource_id, job.operation, 0
        )
        with (
            self.assertRaises(KeyboardInterrupt),
            self.store.document_transaction("tenant-a", "doc"),
        ):
            self.add_catalog()
            self.store.save_job(job)
            self.store.save_outbox(message)
            self.store.save_original_upload(
                replace(self.upload, status=OriginalStatus.COMMITTED)
            )
            self.store.save_original_upload(
                replace(self.upload, raw_object_id="temporary")
            )
            raise KeyboardInterrupt()
        self.assertEqual(self.store.get_original_upload("tenant-a", "raw"), self.upload)
        self.assertIsNone(self.store.get_original_upload("tenant-a", "temporary"))
        self.assertFalse(self.store.has_raw_reference("tenant-a", "raw"))
        for lookup, resource_id in (
            (self.store.get_job, "job"),
            (self.store.get_outbox, "message"),
        ):
            with self.assertRaises(KeyError):
                lookup("tenant-a", resource_id)

    def test_nested_rollback_and_after_write_failure_leave_outer_unit_usable(self):
        self.store.save_original_upload(self.upload)
        updated = replace(self.upload, cleanup_attempts=1)
        with self.store.document_transaction("tenant-a", "doc"):
            self.store.save_original_upload(updated)
            with (
                self.assertRaises(RuntimeError),
                self.store.document_transaction("tenant-a", "nested"),
            ):
                self.store.save_original_upload(replace(updated, cleanup_attempts=2))
                raise RuntimeError("abort nested")
            self.assertEqual(self.store.get_original_upload("tenant-a", "raw"), updated)
            write = self.store._write_original_upload

            def fail_after_write(upload):
                write(upload)
                raise KeyboardInterrupt()

            with (
                patch.object(
                    self.store, "_write_original_upload", side_effect=fail_after_write
                ),
                self.assertRaises(KeyboardInterrupt),
            ):
                self.store.save_original_upload(replace(updated, cleanup_attempts=3))
            self.assertEqual(self.store.get_original_upload("tenant-a", "raw"), updated)
        self.assertEqual(self.store.get_original_upload("tenant-a", "raw"), updated)


class SharedLockContract:
    """Exercise read/write blocking on the real reentrant transaction lock."""

    def test_original_methods_share_transaction_lock(self):
        self.store.save_original_upload(self.upload)
        with ThreadPoolExecutor(max_workers=1) as pool:
            for operation in (
                lambda: self.store.save_original_upload(self.upload),
                lambda: self.store.get_original_upload("tenant-a", "raw"),
                lambda: self.store.list_due_original_uploads(now=self.now),
                lambda: self.store.has_raw_reference("tenant-a", "raw"),
            ):
                started, finished = Event(), Event()

                def run(operation=operation, started=started, finished=finished):
                    started.set()
                    operation()
                    finished.set()

                with self.store.document_transaction("tenant-a", "doc"):
                    pending = pool.submit(run)
                    self.assertTrue(started.wait(2))
                    self.assertFalse(finished.wait(0.05))
                pending.result(timeout=2)
                self.assertTrue(finished.is_set())


class InMemoryOriginalStorageTests(
    SharedLockContract, OriginalStorageContract, unittest.TestCase
):
    def setUp(self):
        self.store = InMemoryDataPlatformStore()
        super().setUp()


class Migration5Contract:
    """Seed native v4 tables and prove additive v5 migration preserves their rows."""

    def seed_v4_records(self):
        self.add_catalog(raw_changes={"content": b"legacy\x00\xff"})
        job = ProcessingJob("job", "tenant-a", "process_document", "version-raw")
        self.store.save_job(job)
        self.store.save_lease(ExecutionLease(job.id, "tenant-a", "token", self.now))
        self.store.save_outbox(
            OutboxMessage(
                "message", "tenant-a", job.id, job.resource_id, job.operation, 0
            )
        )
        self.store.save_resource_policy(
            ResourcePolicy(
                "tenant-a", ResourceKind.DOCUMENT, "doc", "owner", "source", True
            )
        )
        self.store.save_resource_grant(
            ResourceGrant(
                "tenant-a", ResourceKind.DOCUMENT, "doc", "reader", AccessRole.READER
            )
        )
        self.store.save_access_event(
            AccessAuditEvent(
                "event", "tenant-a", ResourceKind.DOCUMENT, "doc", "owner", "grant"
            )
        )

    def v4_snapshot(self):
        return {
            table: (
                [
                    tuple(row)
                    for row in self.database.fetch_all(f"SELECT * FROM {table}")
                ],
                [
                    tuple(row)
                    for row in self.database.fetch_all(f"PRAGMA table_info({table})")
                ],
            )
            for table in (
                "data_sources",
                "raw_objects",
                "document_versions",
                "processing_jobs",
                "processing_leases",
                "processing_outbox",
                "resource_policies",
                "resource_grants",
                "resource_access_events",
            )
        }

    def test_v5_contract_columns_due_index_and_foreign_key(self):
        self.assertEqual(
            [
                row["name"]
                for row in self.database.fetch_all(
                    "PRAGMA table_info(original_uploads)"
                )
            ],
            [field.name for field in fields(OriginalUpload)],
        )
        indexes = self.database.fetch_all("PRAGMA index_list(original_uploads)")
        self.assertIn("idx_original_uploads_due", [row["name"] for row in indexes])
        plan = self.database.fetch_all(
            "EXPLAIN QUERY PLAN SELECT * FROM original_uploads WHERE status IN ('pending', 'retired') AND cleanup_at <= ? ORDER BY cleanup_at, raw_object_id LIMIT ?",
            (self.now.isoformat(), 1),
        )
        self.assertTrue(
            any("idx_original_uploads_due" in row["detail"] for row in plan)
        )
        self.assertTrue(
            any(
                row["table"] == "data_sources" and row["from"] == "source_id"
                for row in self.database.fetch_all(
                    "PRAGMA foreign_key_list(original_uploads)"
                )
            )
        )
        self.store.save_original_upload(self.upload)
        with self.assertRaises(sqlite3.IntegrityError):
            self.database.execute("UPDATE original_uploads SET source_id = 'missing'")


class SQLiteOriginalStorageTests(
    SharedLockContract, Migration5Contract, OriginalStorageContract, unittest.TestCase
):
    def setUp(self):
        self.database = SQLiteDatabase(":memory:")
        self.addCleanup(self.database.close)
        self.store = SQLiteDataPlatformStore(self.database)
        super().setUp()

    def test_v4_upgrade_preserves_native_rows_bytes_and_column_layout(self):
        self.seed_v4_records()
        self.database.execute("DROP TABLE original_uploads")
        self.database.execute("DROP INDEX IF EXISTS idx_catalog_jobs_resource")
        self.database.execute("DROP INDEX IF EXISTS idx_catalog_versions_source")
        self.database.execute("PRAGMA user_version = 4")
        before = self.v4_snapshot()
        self.database._create_schema()
        self.assertEqual(self.database.fetch_one("PRAGMA user_version")[0], 13)
        self.assertEqual(self.v4_snapshot(), before)
        self.store.save_original_upload(self.upload)
        self.database._create_schema()
        self.assertEqual(self.store.get_original_upload("tenant-a", "raw"), self.upload)

    def test_v5_ddl_failure_rolls_back_table_index_and_version_marker(self):
        self.database.execute("DROP TABLE original_uploads")
        self.database.execute("DROP INDEX IF EXISTS idx_catalog_jobs_resource")
        self.database.execute("DROP INDEX IF EXISTS idx_catalog_versions_source")
        self.database.execute("PRAGMA user_version = 4")
        with (
            patch(
                "agentic_rag.persistence.sqlite.ORIGINALS_SCHEMA",
                ORIGINALS_SCHEMA + "; SELECT missing_column FROM original_uploads;",
            ),
            self.assertRaises(sqlite3.OperationalError),
        ):
            self.database._create_schema()
        self.assertEqual(self.database.fetch_one("PRAGMA user_version")[0], 4)
        self.assertEqual(
            self.database.fetch_all(
                "SELECT name FROM sqlite_master WHERE name IN ('original_uploads', 'idx_original_uploads_due')"
            ),
            [],
        )
        self.database._create_schema()
        self.assertEqual(self.database.fetch_one("PRAGMA user_version")[0], 13)

    def test_persisted_ledger_reopens_and_concurrent_foreign_id_writes_serialize(self):
        with TemporaryDirectory() as directory:
            databases = [
                SQLiteDatabase(Path(directory) / "shared.db") for _ in range(2)
            ]
            try:
                stores = [SQLiteDataPlatformStore(database) for database in databases]
                stores[0].save_source(self.source)
                stores[0].save_source(
                    replace(self.source, id="foreign-source", tenant_id="tenant-b")
                )
                foreign = replace(
                    self.upload, tenant_id="tenant-b", source_id="foreign-source"
                )

                def save(index):
                    upload = (self.upload, foreign)[index]
                    try:
                        stores[index].save_original_upload(upload)
                        return upload
                    except PermissionError:
                        return None

                with ThreadPoolExecutor(max_workers=2) as pool:
                    winners = [
                        result
                        for result in pool.map(save, range(2))
                        if result is not None
                    ]
                self.assertEqual(len(winners), 1)
                winner = winners[0]
            finally:
                for database in databases:
                    database.close()
            reopened = SQLiteDatabase(Path(directory) / "shared.db")
            try:
                self.assertEqual(
                    SQLiteDataPlatformStore(reopened).get_original_upload(
                        winner.tenant_id, "raw"
                    ),
                    winner,
                )
            finally:
                reopened.close()


class PostgresOriginalStorageTests(
    Migration5Contract, OriginalStorageContract, unittest.TestCase
):
    """PG migration/SQL contract only: no network or actual PostgreSQL server."""

    def setUp(self):
        self.connection = PostgresContractConnection()
        self.connection.sql.execute("PRAGMA foreign_keys = ON")
        self.addCleanup(self.connection.close)
        self.database = PostgresDatabase.__new__(PostgresDatabase)
        self.database._connection = self.database.connection = self.connection
        self.database._lock = RLock()
        self.database._create_schema()
        self.store = PostgresDataPlatformStore(self.database)
        super().setUp()

    def downgrade_to_v4(self):
        self.database.execute("DROP TABLE original_uploads")
        self.database.execute("DROP INDEX IF EXISTS idx_catalog_jobs_resource")
        self.database.execute("DROP INDEX IF EXISTS idx_catalog_versions_source")
        self.database.execute("DELETE FROM schema_migrations WHERE version >= 5")

    def test_v4_upgrade_preserves_rows_and_is_idempotent(self):
        self.seed_v4_records()
        self.downgrade_to_v4()
        before = self.v4_snapshot()
        self.database._create_schema()
        self.assertEqual(self.v4_snapshot(), before)
        self.assertEqual(
            [
                row["version"]
                for row in self.database.fetch_all(
                    "SELECT version FROM schema_migrations ORDER BY version"
                )
            ],
            [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14],
        )
        self.store.save_original_upload(self.upload)
        self.connection.calls.clear()
        self.database._create_schema()
        self.assertFalse(
            any(
                "CREATE TABLE IF NOT EXISTS original_uploads" in sql
                for sql, _ in self.connection.calls
            )
        )
        self.assertEqual(self.store.get_original_upload("tenant-a", "raw"), self.upload)

    def test_v5_marker_or_index_failure_rolls_back_ddl_and_unlocks(self):
        for failure in ("marker", "index"):
            self.downgrade_to_v4()
            execute = self.connection.execute

            def fail(statement, parameters=(), failure=failure, execute=execute):
                if (
                    failure == "marker" and "INSERT INTO schema_migrations" in statement
                ) or (failure == "index" and "CREATE INDEX" in statement):
                    raise RuntimeError("v5 failure")
                return execute(statement, parameters)

            with (
                self.subTest(failure=failure),
                patch.object(self.connection, "execute", side_effect=fail),
                self.assertRaisesRegex(RuntimeError, "v5 failure"),
            ):
                self.database._create_schema()
            self.assertEqual(
                self.connection.calls[-1],
                ("SELECT pg_advisory_unlock(%s)", (_MIGRATION_LOCK_KEY,)),
            )
            self.assertEqual(
                self.database.fetch_one(
                    "SELECT MAX(version) AS version FROM schema_migrations"
                )["version"],
                4,
            )
            self.assertEqual(
                self.database.fetch_all(
                    "SELECT name FROM sqlite_master WHERE name = 'original_uploads'"
                ),
                [],
            )
            self.database._create_schema()

    def test_global_raw_lock_is_independent_of_tenant_and_shares_outer_transaction(
        self,
    ):
        self.connection.calls.clear()
        with self.store.document_transaction("tenant-a", "doc"):
            self.store.save_original_upload(self.upload)
            with self.assertRaises(PermissionError):
                self.store.save_original_upload(
                    replace(
                        self.upload, tenant_id="tenant-b", source_id="foreign-source"
                    )
                )
        original_locks = [
            parameters
            for statement, parameters in self.connection.calls
            if statement == "SELECT pg_advisory_xact_lock(%s)"
        ]
        self.assertEqual(
            original_locks[1:], [(_document_lock_id("", "original-upload:raw"),)] * 2
        )


if __name__ == "__main__":
    unittest.main()
