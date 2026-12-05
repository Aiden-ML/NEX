"""Dispatch storage invariants, rollback and additive schema-3 migration checks."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import fields, replace
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, RLock
from unittest.mock import patch

from test_data_lease_storage import PostgresContractConnection

from agentic_rag.data_platform.contracts import (
    DocumentVersion,
    ExecutionLease,
    ProcessingJob,
)
from agentic_rag.data_platform.outbox_contracts import DispatchStatus, OutboxMessage
from agentic_rag.data_platform.store import InMemoryDataPlatformStore
from agentic_rag.persistence.postgres import (
    _MIGRATION_LOCK_KEY,
    PostgresDatabase,
    PostgresDataPlatformStore,
)
from agentic_rag.persistence.sqlite import SQLiteDatabase, SQLiteDataPlatformStore


class OutboxStorageContract:
    """Exercise the same dispatch contract against all three store adapters."""

    def setUp(self):
        self.now = datetime(2026, 11, 28, tzinfo=UTC)
        self.job = ProcessingJob("job", "tenant-a", "process_document", "version")
        self.message = OutboxMessage(
            "message",
            "tenant-a",
            "job",
            "version",
            "process_document",
            0,
            available_at=self.now,
            created_at=self.now,
        )
        self.store.save_job(self.job)

    def test_roundtrip_and_only_transport_fields_update(self):
        self.store.save_outbox(self.message)
        self.store.save_outbox(self.message)
        self.assertEqual(self.store.get_outbox("tenant-a", "message"), self.message)
        retry = replace(
            self.message,
            delivery_attempts=1,
            available_at=self.now + timedelta(seconds=30),
            last_error="queue unavailable",
        )
        self.store.save_outbox(retry)
        self.assertEqual(self.store.get_outbox("tenant-a", "message"), retry)
        delivered = replace(
            retry,
            status=DispatchStatus.DELIVERED,
            delivery_attempts=2,
            delivered_at=self.now + timedelta(seconds=30),
            last_error=None,
        )
        self.store.save_outbox(delivered)
        self.assertEqual(self.store.get_outbox("tenant-a", "message"), delivered)
        self.assertEqual(self.store.get_job("tenant-a", "job"), self.job)

    def test_owned_job_is_required_before_any_write(self):
        for invalid, error in (
            (replace(self.message, job_id="missing"), KeyError),
            (replace(self.message, tenant_id="tenant-b"), PermissionError),
            (replace(self.message, version_id="other"), ValueError),
            (replace(self.message, operation="other"), ValueError),
        ):
            with self.subTest(message=invalid), self.assertRaises(error):
                self.store.save_outbox(invalid)
        self.assertEqual(self.store.list_pending_outbox(now=self.now), [])
        with self.assertRaises(KeyError):
            self.store.get_outbox("tenant-a", "message")

    def test_reads_and_writes_cannot_take_over_another_tenants_id(self):
        self.store.save_outbox(self.message)
        self.store.save_job(replace(self.job, id="foreign-job", tenant_id="tenant-b"))
        with self.assertRaises(PermissionError):
            self.store.get_outbox("tenant-b", "message")
        with self.assertRaises(PermissionError):
            self.store.save_outbox(
                replace(
                    self.message,
                    tenant_id="tenant-b",
                    job_id="foreign-job",
                )
            )
        self.assertEqual(self.store.get_outbox("tenant-a", "message"), self.message)

    def test_identity_cannot_change_even_when_new_job_identity_is_valid(self):
        self.store.save_outbox(self.message)
        self.store.save_job(replace(self.job, id="second-job"))
        for changes in (
            {"version_id": "different"},
            {"job_id": "second-job"},
            {"operation": "delete_document"},
            {"job_attempt": 1},
            {"created_at": self.now + timedelta(microseconds=1)},
        ):
            with (
                self.subTest(changes=changes),
                self.assertRaisesRegex(ValueError, "identity"),
            ):
                self.store.save_outbox(replace(self.message, **changes))
        self.store.save_job(
            replace(self.job, resource_id="different", operation="other")
        )
        with self.assertRaisesRegex(ValueError, "identity"):
            self.store.save_outbox(
                replace(self.message, version_id="different", operation="other")
            )
        self.assertEqual(self.store.get_outbox("tenant-a", "message"), self.message)

    def test_attempt_pair_unique_but_old_attempt_can_update_after_job_retry(self):
        self.store.save_outbox(self.message)
        with self.assertRaises(ValueError):
            self.store.save_outbox(replace(self.message, id="duplicate"))
        with self.assertRaises(KeyError):
            self.store.get_outbox("tenant-a", "duplicate")
        self.store.save_job(replace(self.job, attempt=1))
        next_attempt = replace(self.message, id="next", job_attempt=1)
        self.store.save_outbox(next_attempt)
        cancelled = replace(
            self.message, status=DispatchStatus.CANCELLED, delivery_attempts=3
        )
        self.store.save_outbox(cancelled)
        self.assertEqual(self.store.get_outbox("tenant-a", "message"), cancelled)
        self.assertEqual(self.store.list_pending_outbox(now=self.now), [next_attempt])

    def test_negative_counters_and_invalid_status_never_change_records(self):
        for changes in (
            {"job_attempt": -1},
            {"delivery_attempts": -1},
            {"job_attempt": True},
            {"delivery_attempts": 1.5},
            {"available_at": self.now.replace(tzinfo=None)},
            {"created_at": self.now.replace(tzinfo=None)},
            {"delivered_at": self.now.replace(tzinfo=None)},
            {"status": "unknown"},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.store.save_outbox(replace(self.message, **changes))
        self.store.save_outbox(self.message)
        with self.assertRaises(ValueError):
            self.store.save_outbox(replace(self.message, delivery_attempts=-1))
        self.assertEqual(self.store.get_outbox("tenant-a", "message"), self.message)

    def test_latest_delivery_survives_lease_recovery_without_new_message(self):
        self.assertIsNone(self.store.get_job_delivery("tenant-a", self.job.id))
        self.store.save_outbox(self.message)
        self.store.save_job(replace(self.job, attempt=1))
        self.assertEqual(
            self.store.get_job_delivery("tenant-a", self.job.id), self.message
        )
        newer = replace(self.message, id="new-attempt", job_attempt=1)
        self.store.save_outbox(newer)
        self.assertEqual(self.store.get_job_delivery("tenant-a", self.job.id), newer)
        with self.assertRaises(PermissionError):
            self.store.get_job_delivery("tenant-b", self.job.id)
        with self.assertRaises(KeyError):
            self.store.get_job_delivery("tenant-a", "missing")

    def test_pending_scan_is_global_due_only_and_stably_ordered(self):
        self.store.save_job(replace(self.job, id="foreign", tenant_id="tenant-b"))
        early = self.now - timedelta(seconds=1)
        messages = [
            replace(
                self.message,
                id="future",
                job_attempt=1,
                available_at=self.now + timedelta(microseconds=1),
            ),
            replace(
                self.message,
                id="delivered",
                job_attempt=2,
                status=DispatchStatus.DELIVERED,
            ),
            replace(
                self.message,
                id="cancelled",
                job_attempt=3,
                status=DispatchStatus.CANCELLED,
            ),
            replace(self.message, id="z", job_attempt=4),
            replace(self.message, id="b", job_attempt=5),
            replace(
                self.message, id="earlier-created", job_attempt=6, created_at=early
            ),
            replace(
                self.message, id="earlier-available", job_attempt=7, available_at=early
            ),
            replace(self.message, id="a", tenant_id="tenant-b", job_id="foreign"),
        ]
        for message in messages:
            self.store.save_outbox(message)
        expected = ["earlier-available", "earlier-created", "a", "b", "z"]
        self.assertEqual(
            [item.id for item in self.store.list_pending_outbox(now=self.now)], expected
        )
        self.assertEqual(
            [item.id for item in self.store.list_pending_outbox(now=self.now, limit=2)],
            expected[:2],
        )

    def test_scan_limit_rejects_invalid_values_and_applies_default_and_bounds(self):
        for attempt in range(35):
            self.store.save_outbox(
                replace(self.message, id=f"message-{attempt:02}", job_attempt=attempt)
            )
        for invalid in (0, -1, 1001, True, 1.5, "2", None):
            with self.subTest(limit=invalid), self.assertRaises(ValueError):
                self.store.list_pending_outbox(now=self.now, limit=invalid)
        self.assertEqual(len(self.store.list_pending_outbox(now=self.now)), 32)
        self.assertEqual(len(self.store.list_pending_outbox(now=self.now, limit=1)), 1)
        self.assertEqual(
            len(self.store.list_pending_outbox(now=self.now, limit=1000)), 35
        )

    def test_utc_text_sorting_handles_offsets_and_fractional_seconds(self):
        local_zone = timezone(timedelta(hours=8))
        offset_message = replace(
            self.message,
            available_at=self.now.astimezone(local_zone),
            created_at=self.now.astimezone(local_zone),
        )
        self.store.save_outbox(offset_message)
        later = replace(
            self.message,
            id="later",
            job_attempt=1,
            available_at=self.now + timedelta(microseconds=1),
        )
        self.store.save_outbox(later)
        self.assertEqual(self.store.list_pending_outbox(now=self.now), [offset_message])
        self.assertEqual(
            self.store.list_pending_outbox(now=later.available_at),
            [offset_message, later],
        )

    def test_outer_rollback_restores_outbox_and_all_intake_records(self):
        version = DocumentVersion(
            "intake", "tenant-a", "source", "raw", "doc", 1, "record.txt", "text/plain"
        )
        job = replace(self.job, id="intake-job", resource_id=version.id)
        message = replace(
            self.message, id="intake-message", job_id=job.id, version_id=version.id
        )
        with (
            self.assertRaises(KeyboardInterrupt),
            self.store.document_transaction("tenant-a", "doc"),
        ):
            self.store.save_version(version)
            self.store.save_job(job)
            self.store.save_outbox(message)
            self.assertEqual(self.store.get_outbox("tenant-a", message.id), message)
            raise KeyboardInterrupt()
        for lookup, resource_id in (
            (self.store.get_version, version.id),
            (self.store.get_job, job.id),
            (self.store.get_outbox, message.id),
        ):
            with self.assertRaises(KeyError):
                lookup("tenant-a", resource_id)
        self.assertEqual(self.store.list_pending_outbox(now=self.now), [])

    def test_nested_rollback_and_failed_write_preserve_outer_transaction(self):
        self.store.save_outbox(self.message)
        with self.store.document_transaction("tenant-a", "doc"):
            updated = replace(self.message, delivery_attempts=1)
            self.store.save_outbox(updated)
            with (
                self.assertRaises(RuntimeError),
                self.store.document_transaction("tenant-a", "nested"),
            ):
                self.store.save_outbox(replace(updated, delivery_attempts=2))
                self.store.save_outbox(replace(self.message, id="inner", job_attempt=1))
                raise RuntimeError("rollback nested")
            with self.assertRaises(ValueError):
                self.store.save_outbox(replace(updated, version_id="invalid"))
            self.assertEqual(self.store.get_outbox("tenant-a", "message"), updated)
            with self.assertRaises(KeyError):
                self.store.get_outbox("tenant-a", "inner")
        self.assertEqual(self.store.get_outbox("tenant-a", "message"), updated)

    def test_failure_after_outbox_save_rolls_back_enclosing_intake(self):
        original = self.store.save_outbox

        def fail_after_write(message):
            original(message)
            raise RuntimeError("write failure")

        with (
            patch.object(self.store, "save_outbox", side_effect=fail_after_write),
            self.assertRaises(RuntimeError),
            self.store.document_transaction("tenant-a", "doc"),
        ):
            self.store.save_job(replace(self.job, attempt=1))
            self.store.save_outbox(self.message)
        self.assertEqual(self.store.get_job("tenant-a", "job"), self.job)
        self.assertEqual(self.store.list_pending_outbox(now=self.now), [])


class InMemoryOutboxStorageTests(OutboxStorageContract, unittest.TestCase):
    def setUp(self):
        self.store = InMemoryDataPlatformStore()
        super().setUp()

    def test_all_outbox_methods_share_the_transaction_lock(self):
        self.store.save_outbox(self.message)
        with ThreadPoolExecutor(max_workers=1) as pool:
            for operation in (
                lambda: self.store.save_outbox(self.message),
                lambda: self.store.get_outbox("tenant-a", "message"),
                lambda: self.store.list_pending_outbox(now=self.now),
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


class SQLiteOutboxStorageTests(OutboxStorageContract, unittest.TestCase):
    def setUp(self):
        self.database = SQLiteDatabase(":memory:")
        self.addCleanup(self.database.close)
        self.store = SQLiteDataPlatformStore(self.database)
        super().setUp()

    def test_schema_columns_match_contract_and_pending_index_is_present(self):
        columns = self.database.fetch_all("PRAGMA table_info(processing_outbox)")
        self.assertEqual(
            [row["name"] for row in columns],
            [field.name for field in fields(OutboxMessage)],
        )
        for row in columns:
            if row["name"] in ("status", "available_at", "created_at", "delivered_at"):
                self.assertEqual(row["type"], "TEXT")
        indexes = self.database.fetch_all("PRAGMA index_list(processing_outbox)")
        self.assertIn("idx_outbox_pending", [row["name"] for row in indexes])
        plan = self.database.fetch_all(
            "EXPLAIN QUERY PLAN SELECT * FROM processing_outbox WHERE status = ? AND available_at <= ? ORDER BY available_at, created_at, id LIMIT ?",
            ("pending", self.now.isoformat(), 32),
        )
        self.assertTrue(any("idx_outbox_pending" in row["detail"] for row in plan))

    def test_sql_write_failure_rolls_back_savepoint_without_poisoning_outer_unit(self):
        execute = self.database.execute

        def fail_after_insert(statement, parameters=()):
            execute(statement, parameters)
            if "INSERT INTO processing_outbox" in statement:
                raise RuntimeError("outbox insert failure")

        with self.store.document_transaction("tenant-a", "doc"):
            self.store.save_job(replace(self.job, attempt=1))
            with (
                patch.object(self.database, "execute", side_effect=fail_after_insert),
                self.assertRaises(RuntimeError),
            ):
                self.store.save_outbox(self.message)
            self.assertEqual(self.store.list_pending_outbox(now=self.now), [])
        self.assertEqual(self.store.get_job("tenant-a", "job").attempt, 1)
        self.store.save_outbox(self.message)

    def test_existing_sqlite_adds_outbox_and_preserves_jobs_and_leases(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "old.db"
            old = SQLiteDatabase(path)
            old_store = SQLiteDataPlatformStore(old)
            old_store.save_job(self.job)
            lease = ExecutionLease("job", "tenant-a", "token", self.now)
            old_store.save_lease(lease)
            for table in (
                "original_uploads",
                "resource_access_events",
                "resource_grants",
                "resource_policies",
                "processing_outbox",
            ):
                old.execute(f"DROP TABLE {table}")
            old.execute("DROP INDEX IF EXISTS idx_catalog_jobs_resource")
            old.execute("DROP INDEX IF EXISTS idx_catalog_versions_source")
            old.execute("PRAGMA user_version = 2")
            old.close()
            upgraded = SQLiteDatabase(path)
            try:
                store = SQLiteDataPlatformStore(upgraded)
                self.assertEqual(upgraded.fetch_one("PRAGMA user_version")[0], 13)
                self.assertEqual(store.get_job("tenant-a", "job"), self.job)
                self.assertEqual(store.get_lease("tenant-a", "job"), lease)
                store.save_outbox(self.message)
                upgraded._create_schema()
                self.assertEqual(store.get_outbox("tenant-a", "message"), self.message)
            finally:
                upgraded.close()

    def test_two_connections_cannot_take_over_id_or_duplicate_job_attempt(self):
        with TemporaryDirectory() as directory:
            databases = [
                SQLiteDatabase(Path(directory) / "shared.db") for _ in range(2)
            ]
            try:
                stores = [SQLiteDataPlatformStore(database) for database in databases]
                stores[0].save_job(self.job)
                stores[0].save_job(
                    replace(self.job, id="foreign", tenant_id="tenant-b")
                )
                foreign = replace(self.message, tenant_id="tenant-b", job_id="foreign")

                def save(index):
                    message = (self.message, foreign)[index]
                    try:
                        stores[index].save_outbox(message)
                        return message
                    except PermissionError:
                        return None

                with ThreadPoolExecutor(max_workers=2) as pool:
                    results = list(pool.map(save, range(2)))
                winners = [message for message in results if message is not None]
                self.assertEqual(len(winners), 1)
                winner = winners[0]
                self.assertEqual(
                    stores[0].get_outbox(winner.tenant_id, "message"), winner
                )
                with self.assertRaises(ValueError):
                    stores[1].save_outbox(replace(winner, id="duplicate"))
            finally:
                for database in databases:
                    database.close()


class PostgresOutboxStorageTests(OutboxStorageContract, unittest.TestCase):
    """Run PG translation and migrations on the existing SQL contract harness."""

    def setUp(self):
        self.connection = PostgresContractConnection()
        self.addCleanup(self.connection.close)
        self.database = PostgresDatabase.__new__(PostgresDatabase)
        self.database._connection = self.database.connection = self.connection
        self.database._lock = RLock()
        self.database._create_schema()
        self.store = PostgresDataPlatformStore(self.database)
        super().setUp()

    def downgrade_to_v2(self):
        """Recreate a v2 schema while keeping existing job and lease rows."""
        for table in (
            "original_uploads",
            "resource_access_events",
            "resource_grants",
            "resource_policies",
            "processing_outbox",
        ):
            self.connection.execute(f"DROP TABLE {table}")
        self.connection.execute("DROP INDEX IF EXISTS idx_catalog_jobs_resource")
        self.connection.execute("DROP INDEX IF EXISTS idx_catalog_versions_source")
        self.connection.execute("DELETE FROM schema_migrations WHERE version >= 3")

    def test_schema3_fresh_and_repeated_initialization_is_idempotent(self):
        self.assertEqual(
            [
                row[0]
                for row in self.connection.execute(
                    "SELECT version FROM schema_migrations ORDER BY version"
                )
            ],
            [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14],
        )
        self.store.save_outbox(self.message)
        self.connection.calls.clear()
        self.database._create_schema()
        self.assertFalse(
            any(
                "CREATE TABLE IF NOT EXISTS processing_outbox" in sql
                for sql, _ in self.connection.calls
            )
        )
        self.assertEqual(self.store.get_outbox("tenant-a", "message"), self.message)

    def test_v2_to_v3_preserves_job_and_lease_data_and_column_order(self):
        lease = ExecutionLease("job", "tenant-a", "token", self.now)
        self.store.save_lease(lease)
        before = {
            table: (
                [
                    tuple(row)
                    for row in self.connection.execute(f"SELECT * FROM {table}")
                ],
                [
                    row["name"]
                    for row in self.connection.execute(f"PRAGMA table_info({table})")
                ],
            )
            for table in ("processing_jobs", "processing_leases")
        }
        self.downgrade_to_v2()
        self.connection.calls.clear()
        self.database._create_schema()
        migration_calls = list(self.connection.calls)
        for table, (rows, columns) in before.items():
            self.assertEqual(
                [
                    tuple(row)
                    for row in self.connection.execute(f"SELECT * FROM {table}")
                ],
                rows,
            )
            self.assertEqual(
                [
                    row["name"]
                    for row in self.connection.execute(f"PRAGMA table_info({table})")
                ],
                columns,
            )
        self.assertFalse(
            any(
                "CREATE TABLE IF NOT EXISTS processing_jobs" in sql
                or "CREATE TABLE IF NOT EXISTS processing_leases" in sql
                for sql, _ in migration_calls
            )
        )
        self.assertEqual(self.store.get_lease("tenant-a", "job"), lease)
        self.store.save_outbox(self.message)
        self.assertEqual(self.store.get_outbox("tenant-a", "message"), self.message)
        self.assertEqual(
            [
                row["name"]
                for row in self.connection.execute(
                    "PRAGMA table_info(processing_outbox)"
                )
            ],
            [field.name for field in fields(OutboxMessage)],
        )

    def test_v3_marker_or_index_failure_rolls_back_ddl_and_unlocks(self):
        for failure in ("marker", "index"):
            with self.subTest(failure=failure):
                self.downgrade_to_v2()
                execute = self.connection.execute

                def fail_migration(
                    statement, parameters=(), failure=failure, execute=execute
                ):
                    if (
                        failure == "marker"
                        and "INSERT INTO schema_migrations" in statement
                    ) or (failure == "index" and "CREATE INDEX" in statement):
                        raise RuntimeError("v3 failure")
                    return execute(statement, parameters)

                with (
                    patch.object(
                        self.connection, "execute", side_effect=fail_migration
                    ),
                    self.assertRaisesRegex(RuntimeError, "v3 failure"),
                ):
                    self.database._create_schema()
                self.assertEqual(
                    self.connection.calls[-1],
                    ("SELECT pg_advisory_unlock(%s)", (_MIGRATION_LOCK_KEY,)),
                )
                self.assertEqual(
                    self.connection.execute(
                        "SELECT MAX(version) FROM schema_migrations"
                    ).fetchone()[0],
                    2,
                )
                self.assertIsNone(
                    self.connection.execute(
                        "SELECT name FROM sqlite_master WHERE name = 'processing_outbox'"
                    ).fetchone()
                )
                self.assertEqual(self.store.get_job("tenant-a", "job"), self.job)
                self.database._create_schema()
                self.store.save_outbox(self.message)


if __name__ == "__main__":
    unittest.main()
