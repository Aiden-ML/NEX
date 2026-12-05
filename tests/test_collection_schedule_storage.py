"""Exercise schedule persistence with a fake PostgreSQL session contract."""

import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from threading import RLock
from types import SimpleNamespace
from unittest.mock import Mock

from psycopg import OperationalError
from psycopg.pq import TransactionStatus
from test_data_lease_storage import translate_add_column

from agentic_rag.persistence.collection_schedules import (
    CollectionSchedule,
    CollectionScheduleBusy,
    PostgresCollectionSchedules,
)
from agentic_rag.persistence.postgres import PostgresDatabase
from agentic_rag.persistence.sqlite import SQLiteDatabase


class FakePostgres:
    """Run row operations in SQLite and simulate PostgreSQL session locks and time."""

    def __init__(self):
        self.sql = sqlite3.connect(
            ":memory:", isolation_level=None, check_same_thread=False
        )
        self.sql.row_factory = sqlite3.Row
        self.time = datetime(2026, 11, 28, tzinfo=UTC)
        self.sql.create_function(
            "statement_timestamp", 0, lambda: self.time.isoformat()
        )
        self.sql.create_function(
            "schedule_after",
            1,
            lambda seconds: (self.time + timedelta(seconds=seconds)).isoformat(),
        )
        self.locks = {}

    def connect(self):
        session = FakeSession(self)
        database = PostgresDatabase.__new__(PostgresDatabase)
        database._connection = database.connection = session
        database._lock = RLock()
        database._is_closed = False
        database._connect = Mock(
            side_effect=AssertionError("session must not reconnect")
        )
        return database


class FakeSession:
    def __init__(self, server):
        self.server = server
        self.autocommit = True
        self.closed = False
        self.info = SimpleNamespace(transaction_status=TransactionStatus.IDLE)
        self.fail_unlock = False

    def execute(self, sql, parameters=()):
        if self.closed:
            raise OperationalError("fake session terminated")
        if sql.startswith("SELECT pg_try_advisory_lock"):
            owner = self.server.locks.setdefault(parameters, self)
            return FakeCursor([{"acquired": owner is self}])
        if sql.startswith("SELECT pg_advisory_lock"):
            self.server.locks[parameters] = self
            return FakeCursor([])
        if sql.startswith("SELECT pg_advisory_unlock"):
            released = (
                not self.fail_unlock and self.server.locks.get(parameters) is self
            )
            if released:
                del self.server.locks[parameters]
            return FakeCursor([{"released": released}])
        statement = sql.replace(
            "statement_timestamp() + make_interval(secs => %s)", "schedule_after(?)"
        ).replace("%s", "?")
        statement = translate_add_column(statement, self.server.sql)
        if statement is None:
            return FakeCursor([])
        cursor = self.server.sql.execute(statement, parameters)
        rows = [dict(row) for row in cursor.fetchall()]
        for row in rows:
            if "next_due_at" in row:
                row["next_due_at"] = datetime.fromisoformat(row["next_due_at"])
            if "enabled" in row:
                row["enabled"] = bool(row["enabled"])
        return FakeCursor(rows, cursor.rowcount)

    @contextmanager
    def transaction(self):
        self.info.transaction_status = TransactionStatus.INTRANS
        try:
            with self.server.sql:
                self.server.sql.execute("BEGIN")
                yield
        finally:
            self.info.transaction_status = TransactionStatus.IDLE

    def close(self):
        for key, owner in list(self.server.locks.items()):
            if owner is self:
                del self.server.locks[key]
        self.closed = True


class FakeCursor:
    def __init__(self, rows, rowcount=-1):
        self.rows = rows
        self.rowcount = rowcount

    def fetchone(self):
        return next(iter(self.rows), None)

    def fetchall(self):
        return self.rows


class CollectionScheduleStorageTests(unittest.TestCase):
    def setUp(self):
        self.server = FakePostgres()
        self.addCleanup(self.server.sql.close)
        self.database = self.server.connect()
        self.database._create_schema()
        self.schedules = PostgresCollectionSchedules(self.database)

    def test_v8_upgrade_adds_schedules_only_to_postgres(self):
        self.server.sql.execute("DROP TABLE collection_schedules")
        self.server.sql.execute("DELETE FROM schema_migrations WHERE version >= 9")
        self.database._create_schema()
        self.database._create_schema()
        versions = self.database.fetch_all(
            "SELECT version FROM schema_migrations ORDER BY version"
        )
        self.assertEqual([row["version"] for row in versions], list(range(1, 15)))
        self.assertIsNone(self.schedules.get_schedule("a", "source"))
        sqlite = SQLiteDatabase(":memory:")
        self.addCleanup(sqlite.close)
        self.assertEqual(sqlite.fetch_one("PRAGMA user_version")[0], 13)
        self.assertEqual(
            sqlite.fetch_all(
                "SELECT name FROM sqlite_master WHERE name = 'collection_schedules'"
            ),
            [],
        )

    def test_due_order_idempotent_set_and_pause_across_sessions(self):
        self.schedules.set_schedule("a", "source", "editor", 120)
        self.assertEqual(
            self.schedules.get_schedule("a", "source").next_due_at, self.server.time
        )
        self.server.time += timedelta(seconds=1)
        self.schedules.set_schedule("b", "source", "editor", 120)
        self.schedules.set_schedule("a", "other", "editor", 120, enabled=False)
        with self.schedules.claim("a", "source") as schedule:
            self.schedules.complete(schedule, job_id="job_1")
        status = self.schedules.get_schedule("a", "source")
        self.assertEqual(status.next_due_at, self.server.time + timedelta(seconds=120))
        self.database.close()
        peer = PostgresCollectionSchedules(self.server.connect())
        peer.set_schedule("a", "source", "editor", 120)
        self.assertEqual(peer.get_schedule("a", "source"), status)
        peer.set_schedule("a", "source", "replacement", 120)
        self.assertEqual(peer.list_due(limit=1), [("a", "source")])
        self.assertTrue(peer.pause_schedule("a", "source"))
        self.assertFalse(peer.pause_schedule("a", "source"))
        self.assertFalse(peer.pause_schedule("missing", "source"))
        self.assertEqual(peer.list_due(limit=2), [("b", "source")])
        with peer.claim("a", "source") as paused:
            self.assertIsNone(paused)
        peer.set_schedule("a", "source", "replacement", 120)
        self.assertEqual(peer.list_due(limit=2), [("a", "source"), ("b", "source")])
        self.assertEqual(peer.get_schedule("a", "source").last_job_id, "job_1")

    def test_claim_excludes_competitors_allows_intake_thread_and_checks_fresh_due(self):
        self.schedules.set_schedule("a", "source", "editor", 30)
        peer = PostgresCollectionSchedules(self.server.connect())
        same_session = PostgresCollectionSchedules(self.database)
        pool = ThreadPoolExecutor(max_workers=1)
        self.addCleanup(pool.shutdown)
        self.assertEqual(peer.list_due(limit=2), [("a", "source")])
        with self.schedules.claim("a", "source") as schedule:
            self.assertEqual(schedule, CollectionSchedule("a", "source", "editor", 30))
            self.assertEqual(
                self.database.connection.info.transaction_status, TransactionStatus.IDLE
            )
            with peer.claim("a", "source") as competing:
                self.assertIsNone(competing)
            with same_session.claim("a", "source") as nested:
                self.assertIsNone(nested)
            with self.assertRaises(CollectionScheduleBusy):
                peer.set_schedule("a", "source", "editor", 60)
            with self.assertRaises(CollectionScheduleBusy):
                peer.pause_schedule("a", "source")
            future = pool.submit(self.database.fetch_one, "SELECT 1 AS result")
            self.assertEqual(future.result(timeout=2), {"result": 1})
            with self.assertRaises(ValueError):
                self.schedules.complete(replace(schedule))
            self.schedules.complete(schedule)
            with self.assertRaises(ValueError):
                self.schedules.complete(schedule)
        with peer.claim("a", "source") as stale_candidate:
            self.assertIsNone(stale_candidate)

    def test_completion_records_fixed_errors_and_preserves_last_successful_job(self):
        self.schedules.set_schedule("a", "source", "editor", 120)
        with self.schedules.claim("a", "source") as schedule:
            self.schedules.complete(schedule, job_id="job_ok")
        self.server.time += timedelta(seconds=120)
        for error, expected in (
            ("original_store_unavailable", "original_store_unavailable"),
            ("intake_rejected", "intake_rejected"),
            ("dsn=secret", "collection_failed"),
        ):
            with self.schedules.claim("a", "source") as schedule:
                self.schedules.complete(schedule, error=error)
            status = self.schedules.get_schedule("a", "source")
            self.assertEqual(status.last_error, expected)
            self.assertEqual(status.last_job_id, "job_ok")
            self.assertEqual(
                status.next_due_at, self.server.time + timedelta(seconds=60)
            )
            self.server.time = status.next_due_at
        with self.schedules.claim("a", "source") as schedule:
            self.schedules.complete(schedule, job_id="job_next")
        status = self.schedules.get_schedule("a", "source")
        self.assertIsNone(status.last_error)
        self.assertEqual(status.last_job_id, "job_next")

    def test_terminated_pin_blocks_reconnect_and_leaves_schedule_due(self):
        self.schedules.set_schedule("a", "source", "editor", 60)
        with (
            self.assertRaisesRegex(OperationalError, "session is closed"),
            self.schedules.claim("a", "source"),
        ):
            self.database.connection.close()
            self.database.execute("CREATE TABLE stale_intake (id INTEGER)")
        self.database._connect.assert_not_called()
        self.assertEqual(self.database._session_depth, 0)
        with self.assertRaises(OperationalError):
            self.schedules.list_due(limit=1)
        self.database._connect.assert_not_called()
        peer = PostgresCollectionSchedules(self.server.connect())
        with peer.claim("a", "source") as schedule:
            self.assertIsNotNone(schedule)
        self.assertEqual(peer.list_due(limit=1), [("a", "source")])

    def test_ambiguous_unlock_retires_session_and_preserves_body_error(self):
        self.schedules.set_schedule("a", "source", "editor", 60)
        with (
            self.assertRaisesRegex(ValueError, "intake failed"),
            self.schedules.claim("a", "source"),
        ):
            self.database.connection.fail_unlock = True
            raise ValueError("intake failed")
        self.assertTrue(self.database.connection.closed)
        self.assertEqual(self.server.locks, {})

    def test_invalid_bounds_and_transaction_are_rejected_before_writes(self):
        for interval in (0, 604_801, True):
            with self.assertRaises(ValueError):
                self.schedules.set_schedule("a", "source", "editor", interval)
        for limit in (0, 2001, True):
            with self.assertRaises(ValueError):
                self.schedules.list_due(limit=limit)
        with self.assertRaises(ValueError):
            self.schedules.set_schedule("a", "source", "\x00", 30)
        with (
            self.database.connection.transaction(),
            self.assertRaises(ValueError),
            self.schedules.claim("a", "source"),
        ):
            self.fail("A claim must start outside SQL transactions")
        self.assertEqual(self.schedules.list_due(limit=2), [])
