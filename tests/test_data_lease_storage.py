"""Lease isolation, crash-safe guards and additive PostgreSQL migration contracts."""

import multiprocessing
import sqlite3
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import FrozenInstanceError, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, RLock
from types import SimpleNamespace
from unittest.mock import patch

from psycopg.pq import TransactionStatus

from agentic_rag.data_platform.contracts import (
    Chunk,
    DocumentVersion,
    ExecutionLease,
    ProcessingJob,
)
from agentic_rag.data_platform.store import InMemoryDataPlatformStore
from agentic_rag.persistence.postgres import (
    _MIGRATION_LOCK_KEY,
    PostgresDatabase,
    PostgresDataPlatformStore,
    _translate_sql,
)
from agentic_rag.persistence.sqlite import SQLiteDatabase, SQLiteDataPlatformStore


def _guard_process(path, tenant, key, started, entered, release):
    """Enter a real file guard in a spawned process until released or killed."""
    database = SQLiteDatabase(path)
    try:
        started.set()
        with database.document_guard(tenant, key):
            entered.set()
            deadline = time.monotonic() + 15
            # Avoid killing a process while it owns a multiprocessing.Event's
            # condition lock: parent cleanup must remain independent of it.
            while not Path(release).exists():
                if time.monotonic() >= deadline:
                    raise TimeoutError("Guard test parent did not release child")
                time.sleep(0.01)
    finally:
        database.close()


class LeaseStorageContract:
    """Run the same record and transaction contract on both storage backends."""

    def setUp(self):
        self.lease = ExecutionLease(
            "job", "tenant-a", "owner-token", datetime.now(UTC) + timedelta(minutes=1)
        )
        self.version = DocumentVersion(
            "version",
            "tenant-a",
            "source",
            "raw",
            "document",
            1,
            "record.txt",
            "text/plain",
        )
        self.store.save_version(self.version)
        self.store.save_job(
            ProcessingJob("job", "tenant-a", "process_document", "version")
        )
        self.original = Chunk("original", "tenant-a", "version", 0, "old")
        self.store.save_chunk(self.original)

    def test_lease_is_frozen_and_roundtrips_without_changing_job(self):
        job = ProcessingJob("job", "tenant-a", "process_document", "version")
        self.store.save_job(job)
        self.assertIsNone(self.store.get_lease("tenant-a", "missing"))
        self.store.save_lease(self.lease)
        self.assertEqual(self.store.get_lease("tenant-a", "job"), self.lease)
        self.assertEqual(self.store.get_job("tenant-a", "job"), job)
        with self.assertRaises(FrozenInstanceError):
            self.lease.token = "changed"
        updated = replace(self.lease, token="new", expires_at=datetime.now(UTC))
        self.store.save_lease(updated)
        self.assertEqual(self.store.get_lease("tenant-a", "job"), updated)
        self.store.delete_lease("tenant-a", "job")
        self.store.delete_lease("tenant-a", "missing")
        self.assertIsNone(self.store.get_lease("tenant-a", "job"))
        self.assertEqual(self.store.get_job("tenant-a", "job"), job)

    def test_lease_tenant_filter_prevents_reads_deletes_and_takeover(self):
        self.store.save_lease(self.lease)
        self.assertIsNone(self.store.get_lease("tenant-b", "job"))
        self.store.delete_lease("tenant-b", "job")
        with self.assertRaises(PermissionError):
            self.store.save_lease(replace(self.lease, tenant_id="tenant-b"))
        self.assertEqual(self.store.get_lease("tenant-a", "job"), self.lease)

    def test_replace_chunks_replaces_and_clears_only_owned_version(self):
        other = replace(self.version, id="other", document_key="other")
        self.store.save_version(other)
        neighbor = Chunk("neighbor", "tenant-a", "other", 0, "preserved")
        self.store.save_chunk(neighbor)
        chunks = [
            Chunk("second", "tenant-a", "version", 1, "second"),
            Chunk("first", "tenant-a", "version", 0, "first"),
        ]
        self.store.replace_chunks("tenant-a", "version", chunks)
        self.assertEqual(self.store.list_chunks("tenant-a", "version"), chunks[::-1])
        self.assertEqual(self.store.list_chunks("tenant-a", "other"), [neighbor])
        self.store.replace_chunks("tenant-a", "version", [])
        self.assertEqual(self.store.list_chunks("tenant-a", "version"), [])
        self.assertEqual(self.store.list_chunks("tenant-a", "other"), [neighbor])

    def test_lease_requires_existing_owned_job_before_first_lease(self):
        with self.assertRaises(PermissionError):
            self.store.save_lease(replace(self.lease, tenant_id="tenant-b"))
        with self.assertRaises(KeyError):
            self.store.save_lease(replace(self.lease, job_id="missing"))
        self.assertIsNone(self.store.get_lease("tenant-a", "job"))

    def test_replace_chunks_rejects_foreign_targets_and_chunk_id_collisions(self):
        foreign = replace(self.version, id="foreign", tenant_id="tenant-b")
        self.store.save_version(foreign)
        foreign_chunk = Chunk("foreign-chunk", "tenant-b", "foreign", 0, "secret")
        self.store.save_chunk(foreign_chunk)
        with self.assertRaises(PermissionError):
            self.store.replace_chunks("tenant-b", "version", [])
        with self.assertRaises(KeyError):
            self.store.replace_chunks("tenant-a", "missing", [])
        for invalid in (
            replace(self.original, tenant_id="tenant-b"),
            replace(self.original, document_version_id="foreign"),
            replace(self.original, id=foreign_chunk.id),
        ):
            with self.subTest(chunk=invalid), self.assertRaises(ValueError):
                self.store.replace_chunks("tenant-a", "version", [invalid])
        self.assertEqual(self.store.list_chunks("tenant-a", "version"), [self.original])
        self.assertEqual(self.store.list_chunks("tenant-b", "foreign"), [foreign_chunk])

    def test_replacement_failure_rolls_back_delete_and_partial_inserts(self):
        save_chunk = self.store.save_chunk

        def fail_after_write(chunk):
            save_chunk(chunk)
            raise KeyboardInterrupt()

        with (
            patch.object(self.store, "save_chunk", side_effect=fail_after_write),
            self.assertRaises(KeyboardInterrupt),
        ):
            self.store.replace_chunks(
                "tenant-a", "version", [replace(self.original, id="partial")]
            )
        self.assertEqual(self.store.list_chunks("tenant-a", "version"), [self.original])

    def test_nested_lease_and_chunk_changes_roll_back_with_outer_unit(self):
        self.store.save_lease(self.lease)
        with (
            self.assertRaisesRegex(RuntimeError, "abort"),
            self.store.document_transaction("tenant-a", "document"),
        ):
            self.store.save_lease(replace(self.lease, token="uncommitted"))
            self.store.delete_lease("tenant-a", "job")
            self.assertIsNone(self.store.get_lease("tenant-a", "job"))
            self.store.replace_chunks("tenant-a", "version", [])
            raise RuntimeError("abort")
        self.assertEqual(self.store.get_lease("tenant-a", "job"), self.lease)
        self.assertEqual(self.store.list_chunks("tenant-a", "version"), [self.original])

    def test_guard_allows_short_outermost_transactions_and_does_not_roll_back(self):
        with (
            self.assertRaises(KeyboardInterrupt),
            self.store.document_guard("tenant-a", "document"),
        ):
            with (
                self.store.document_guard("tenant-a", "document"),
                self.store.document_transaction(
                    "tenant-a", "document", require_outermost=True
                ),
            ):
                self.store.save_lease(self.lease)
            raise KeyboardInterrupt()
        self.assertEqual(self.store.get_lease("tenant-a", "job"), self.lease)
        with (
            self.store.document_transaction("tenant-a", "document"),
            self.assertRaisesRegex(ValueError, "outside a transaction"),
            self.store.document_guard("tenant-a", "document"),
        ):
            self.fail("A guard may not enter within a transaction")


class InMemoryLeaseStorageTests(LeaseStorageContract, unittest.TestCase):
    def setUp(self):
        self.store = InMemoryDataPlatformStore()
        super().setUp()

    def test_new_store_operations_share_the_transaction_rlock(self):
        self.store.save_lease(self.lease)
        operations = (
            lambda: self.store.get_lease("tenant-a", "job"),
            lambda: self.store.save_lease(self.lease),
            lambda: self.store.delete_lease("tenant-a", "job"),
            lambda: self.store.replace_chunks("tenant-a", "version", []),
        )
        with ThreadPoolExecutor(max_workers=1) as pool:
            for operation in operations:
                started, finished = Event(), Event()

                def run(operation=operation, started=started, finished=finished):
                    started.set()
                    operation()
                    finished.set()

                with self.store.document_transaction("tenant-a", "document"):
                    pending = pool.submit(run)
                    self.assertTrue(started.wait(2))
                    self.assertFalse(finished.wait(0.05))
                pending.result(timeout=2)


class SQLiteLeaseStorageTests(LeaseStorageContract, unittest.TestCase):
    def setUp(self):
        self.database = SQLiteDatabase(":memory:")
        self.addCleanup(self.database.close)
        self.store = SQLiteDataPlatformStore(self.database)
        super().setUp()

    def test_existing_sqlite_database_gets_additive_table_without_job_changes(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "existing.db"
            database = SQLiteDatabase(path)
            columns = [
                row["name"]
                for row in database.fetch_all("PRAGMA table_info(processing_jobs)")
            ]
            job = ProcessingJob("job", "tenant-a", "process_document", "version")
            SQLiteDataPlatformStore(database).save_job(job)
            for table in (
                "original_uploads",
                "resource_access_events",
                "resource_grants",
                "resource_policies",
                "processing_outbox",
                "processing_leases",
            ):
                database.execute(f"DROP TABLE {table}")
            database.execute("DROP INDEX IF EXISTS idx_catalog_jobs_resource")
            database.execute("DROP INDEX IF EXISTS idx_catalog_versions_source")
            database.execute("PRAGMA user_version = 1")
            database.close()
            upgraded = SQLiteDatabase(path)
            try:
                store = SQLiteDataPlatformStore(upgraded)
                self.assertEqual(upgraded.fetch_one("PRAGMA user_version")[0], 13)
                self.assertEqual(store.get_job("tenant-a", "job"), job)
                self.assertEqual(
                    [
                        row["name"]
                        for row in upgraded.fetch_all(
                            "PRAGMA table_info(processing_jobs)"
                        )
                    ],
                    columns,
                )
                store.save_lease(self.lease)
                self.assertEqual(store.get_lease("tenant-a", "job"), self.lease)
            finally:
                upgraded.close()

    def test_guard_rejects_manually_opened_sql_transaction(self):
        self.database.connection.execute("BEGIN")
        try:
            with (
                self.assertRaises(ValueError),
                self.store.document_guard("tenant-a", "document"),
            ):
                self.fail("Raw SQL transaction must also be detected")
        finally:
            self.database.connection.rollback()


class SQLiteFileGuardTests(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "shared.db"
        self.database = SQLiteDatabase(self.path)
        self.addCleanup(self.database.close)
        self.context = multiprocessing.get_context("spawn")

    def start_guard(self, tenant="tenant-a", key="document"):
        started, entered = self.context.Event(), self.context.Event()
        release = self.path.parent / f"release-{time.monotonic_ns()}"
        process = self.context.Process(
            target=_guard_process,
            args=(str(self.path), tenant, key, started, entered, str(release)),
        )
        process.start()

        def cleanup():
            release.touch()
            process.join(5)
            if process.is_alive():
                process.terminate()
                process.join(5)
            process.close()

        self.addCleanup(cleanup)
        self.assertTrue(started.wait(8), "Child did not open the database")
        return process, entered, release

    def test_different_connections_serialize_but_sql_commits_inside_guard(self):
        other = SQLiteDatabase(self.path)
        self.addCleanup(other.close)
        observer = SQLiteDatabase(self.path)
        self.addCleanup(observer.close)
        started, entered = Event(), Event()

        def acquire():
            started.set()
            with other.document_guard("tenant-a", "document"):
                entered.set()

        with ThreadPoolExecutor(max_workers=1) as pool:
            with self.database.document_guard("tenant-a", "document"):
                pending = pool.submit(acquire)
                self.assertTrue(started.wait(2))
                self.assertFalse(entered.wait(0.15))
                self.assertFalse(self.database.connection.in_transaction)
                with self.database.document_transaction("tenant-a", "document"):
                    self.database.execute(
                        "INSERT INTO processing_leases VALUES (?, ?, ?, ?)",
                        ("job", "tenant-a", "token", "2026-11-28T00:00:00+00:00"),
                    )
                self.assertFalse(self.database.connection.in_transaction)
                self.assertEqual(
                    observer.fetch_one("SELECT token FROM processing_leases")["token"],
                    "token",
                )
                # An unrelated SQL writer can commit while external I/O holds
                # this guard, proving the guard itself retains no SQL write lock.
                observer.execute("UPDATE processing_leases SET token = ?", ("visible",))
                self.assertFalse(entered.is_set())
            pending.result(timeout=3)
        self.assertTrue(entered.is_set())
        self.assertEqual(
            [lock.lock_file for lock in self.database._document_locks.values()],
            [lock.lock_file for lock in other._document_locks.values()],
        )

    def test_spawned_process_waits_for_same_document_and_acquires_after_release(self):
        with self.database.document_guard("tenant-a", "document"):
            process, entered, release = self.start_guard()
            self.assertFalse(entered.wait(0.2))
        self.assertTrue(entered.wait(5))
        release.touch()
        process.join(5)
        self.assertEqual(process.exitcode, 0)

    def test_native_file_lock_releases_after_abrupt_process_termination(self):
        holder, entered, _ = self.start_guard()
        self.assertTrue(entered.wait(5))
        waiter, acquired, release = self.start_guard()
        self.assertFalse(acquired.wait(0.2))
        holder.terminate()
        holder.join(5)
        self.assertIsNotNone(holder.exitcode)
        self.assertTrue(
            acquired.wait(5), "Native lock remained held after process death"
        )
        release.touch()
        waiter.join(5)
        self.assertEqual(waiter.exitcode, 0)

    def test_distinct_tenants_and_document_keys_have_independent_file_locks(self):
        with self.database.document_guard("tenant-a", "document"):
            for tenant, key in (("tenant-b", "document"), ("tenant-a", "other/../key")):
                process, entered, release = self.start_guard(tenant, key)
                self.assertTrue(entered.wait(5))
                release.touch()
                process.join(5)
                self.assertEqual(process.exitcode, 0)


def translate_add_column(sql, connection):
    """Translate repeatable PostgreSQL column additions for SQLite fixtures."""
    if " ADD COLUMN IF NOT EXISTS " not in sql:
        return sql
    table_clause, column_clause = sql.split(" ADD COLUMN IF NOT EXISTS ", maxsplit=1)
    table = table_clause.split()[-1]
    column = column_clause.split()[0]
    columns = connection.execute(f"PRAGMA table_info({table})")
    if any(existing["name"] == column for existing in columns):
        return None
    return f"{table_clause} ADD COLUMN {column_clause}"


class PostgresContractConnection:
    """Execute portable PG migration/mapper SQL on SQLite; record advisory calls.

    This validates SQL contracts and rollback without claiming a live PG test.
    """

    closed = False

    def __init__(self):
        self.sql = sqlite3.connect(":memory:", isolation_level=None)
        self.sql.row_factory = sqlite3.Row
        self.calls = []
        self.depth = 0
        self.info = SimpleNamespace(transaction_status=TransactionStatus.IDLE)

    def execute(self, statement, parameters=()):
        self.calls.append((statement.strip(), parameters))
        if statement.startswith("SELECT pg_advisory_"):
            return None
        statement = translate_add_column(statement, self.sql)
        if statement is None:
            return None
        return self.sql.execute(statement.replace("%s", "?"), parameters)

    @contextmanager
    def transaction(self):
        depth = self.depth
        savepoint = f"contract_{depth}"
        self.sql.execute("BEGIN" if depth == 0 else f"SAVEPOINT {savepoint}")
        self.depth += 1
        self.info.transaction_status = TransactionStatus.INTRANS
        try:
            yield
            self.sql.execute(
                "COMMIT" if depth == 0 else f"RELEASE SAVEPOINT {savepoint}"
            )
        except BaseException:
            self.sql.execute(
                "ROLLBACK" if depth == 0 else f"ROLLBACK TO SAVEPOINT {savepoint}"
            )
            if depth:
                self.sql.execute(f"RELEASE SAVEPOINT {savepoint}")
            raise
        finally:
            self.depth -= 1
            if not self.depth:
                self.info.transaction_status = TransactionStatus.IDLE

    def close(self):
        self.sql.close()


class PostgresLeaseStorageTests(LeaseStorageContract, unittest.TestCase):
    """Exercise the shared mapper with PostgreSQL's actual SQL translation."""

    def setUp(self):
        self.connection = PostgresContractConnection()
        self.addCleanup(self.connection.close)
        self.database = PostgresDatabase.__new__(PostgresDatabase)
        self.database._connection = self.database.connection = self.connection
        self.database._lock = RLock()
        self.database._create_schema()
        self.store = PostgresDataPlatformStore(self.database)
        super().setUp()

    def test_session_and_transaction_advisory_locks_share_key_and_unlock_on_error(self):
        self.connection.calls.clear()
        with (
            self.assertRaises(KeyboardInterrupt),
            self.database.document_guard("tenant-a", "document"),
        ):
            self.assertEqual(
                self.connection.info.transaction_status, TransactionStatus.IDLE
            )
            with self.database.document_transaction("tenant-a", "document"):
                self.assertEqual(
                    self.connection.info.transaction_status, TransactionStatus.INTRANS
                )
            self.assertEqual(
                self.connection.info.transaction_status, TransactionStatus.IDLE
            )
            raise KeyboardInterrupt()
        calls = self.connection.calls
        self.assertEqual(
            [statement for statement, _ in calls],
            [
                "SELECT pg_advisory_lock(%s)",
                "SELECT pg_advisory_xact_lock(%s)",
                "SELECT pg_advisory_unlock(%s)",
            ],
        )
        self.assertEqual(calls[0][1], calls[1][1])
        self.assertEqual(calls[0][1], calls[2][1])

    def test_fresh_schema_applies_all_migrations_once(self):
        self.assertEqual(
            [
                row["version"]
                for row in self.connection.execute(
                    "SELECT version FROM schema_migrations ORDER BY version"
                )
            ],
            [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14],
        )
        self.connection.calls.clear()
        self.database._create_schema()
        self.assertFalse(
            any(
                "CREATE TABLE IF NOT EXISTS processing_leases" in statement
                for statement, _ in self.connection.calls
            )
        )
        self.assertEqual(self.connection.calls[0][1], (_MIGRATION_LOCK_KEY,))
        self.assertEqual(self.connection.calls[-1][0], "SELECT pg_advisory_unlock(%s)")

    def test_v1_migration_preserves_existing_jobs_and_column_order(self):
        job = ProcessingJob("existing", "tenant-a", "process_document", "version")
        self.store.save_job(job)
        for table in (
            "original_uploads",
            "resource_access_events",
            "resource_grants",
            "resource_policies",
            "processing_outbox",
            "processing_leases",
        ):
            self.connection.execute(f"DROP TABLE {table}")
        self.connection.execute("DROP INDEX IF EXISTS idx_catalog_jobs_resource")
        self.connection.execute("DROP INDEX IF EXISTS idx_catalog_versions_source")
        self.connection.execute("DELETE FROM schema_migrations WHERE version >= 2")
        before = list(
            self.connection.execute("SELECT * FROM processing_jobs").fetchone()
        )
        columns = [
            row["name"]
            for row in self.connection.execute("PRAGMA table_info(processing_jobs)")
        ]
        self.connection.calls.clear()
        self.database._create_schema()
        migration_calls = list(self.connection.calls)
        self.assertEqual(
            list(self.connection.execute("SELECT * FROM processing_jobs").fetchone()),
            before,
        )
        self.assertEqual(self.store.get_job("tenant-a", "existing"), job)
        self.assertEqual(
            [
                row["name"]
                for row in self.connection.execute("PRAGMA table_info(processing_jobs)")
            ],
            columns,
        )
        self.assertTrue(
            any(
                "CREATE TABLE IF NOT EXISTS processing_leases" in sql
                for sql, _ in migration_calls
            )
        )
        self.assertFalse(
            any(
                "CREATE TABLE IF NOT EXISTS processing_jobs" in sql
                for sql, _ in migration_calls
            )
        )
        self.store.save_lease(self.lease)
        self.assertEqual(self.store.get_lease("tenant-a", "job"), self.lease)

    def test_migration_marker_failure_rolls_back_ddl_and_releases_init_lock(self):
        for table in (
            "original_uploads",
            "resource_access_events",
            "resource_grants",
            "resource_policies",
            "processing_outbox",
            "processing_leases",
        ):
            self.connection.execute(f"DROP TABLE {table}")
        self.connection.execute("DROP INDEX IF EXISTS idx_catalog_jobs_resource")
        self.connection.execute("DROP INDEX IF EXISTS idx_catalog_versions_source")
        self.connection.execute("DELETE FROM schema_migrations WHERE version >= 2")
        execute = self.connection.execute

        def fail_marker(statement, parameters=()):
            if "INSERT INTO schema_migrations" in statement:
                raise RuntimeError("marker failure")
            return execute(statement, parameters)

        with (
            patch.object(self.connection, "execute", side_effect=fail_marker),
            self.assertRaisesRegex(RuntimeError, "marker failure"),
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
            1,
        )
        self.assertIsNone(
            self.connection.execute(
                "SELECT name FROM sqlite_master WHERE name = 'processing_leases'"
            ).fetchone()
        )
        self.database._create_schema()
        self.store.save_lease(self.lease)

    def test_lease_upsert_translation_uses_job_primary_key(self):
        translated = _translate_sql(
            "INSERT OR REPLACE INTO processing_leases VALUES (?, ?, ?, ?)"
        )
        self.assertIn("ON CONFLICT (job_id)", translated)
        self.assertIn("expires_at = EXCLUDED.expires_at", translated)


if __name__ == "__main__":
    unittest.main()
