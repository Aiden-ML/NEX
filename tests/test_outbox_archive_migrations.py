"""Check the archive migrations against SQLite and the PostgreSQL SQL harness."""

import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from test_data_lease_storage import PostgresContractConnection

from agentic_rag.persistence.outbox import OUTBOX_ARCHIVE_TABLE
from agentic_rag.persistence.postgres import _MIGRATION_LOCK_KEY, PostgresDatabase
from agentic_rag.persistence.sqlite import SQLiteDatabase

_ACTIVE_ROW = (
    "intent",
    "tenant",
    "job",
    "version",
    "process_document",
    0,
    "delivered",
    3,
    "2026-01-01T02:03:04.000005+00:00",
    "2026-01-01T00:00:00.000000+00:00",
    "2026-01-01T02:03:04.000006+00:00",
    "raw error\n",
)
_CANDIDATE_INDEX = "idx_outbox_archive_candidates"


def _reset_archive_migration(connection):
    connection.execute(f"DROP TABLE {OUTBOX_ARCHIVE_TABLE}")
    connection.execute(f"DROP INDEX {_CANDIDATE_INDEX}")
    connection.execute(
        "INSERT INTO processing_outbox VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        _ACTIVE_ROW,
    )


class OutboxArchiveMigrationContract:
    def assert_schema(self, *, migrated):
        """Check the new objects, exact active row and archive column layout."""
        connection = self.raw_connection
        archived_objects = connection.execute(
            "SELECT name FROM sqlite_master WHERE name IN (?, ?) ORDER BY type",
            (OUTBOX_ARCHIVE_TABLE, _CANDIDATE_INDEX),
        ).fetchall()
        self.assertEqual(
            [row[0] for row in archived_objects],
            [_CANDIDATE_INDEX, OUTBOX_ARCHIVE_TABLE] if migrated else [],
        )
        active = connection.execute("SELECT * FROM processing_outbox").fetchone()
        self.assertEqual(tuple(active), _ACTIVE_ROW)
        if migrated:
            archived_columns = connection.execute(
                f"PRAGMA table_info({OUTBOX_ARCHIVE_TABLE})"
            ).fetchall()
            active_columns = connection.execute(
                "PRAGMA table_info(processing_outbox)"
            ).fetchall()
            self.assertEqual(archived_columns, active_columns)
            self.assertIsNone(
                connection.execute(f"SELECT * FROM {OUTBOX_ARCHIVE_TABLE}").fetchone()
            )


class SQLiteOutboxArchiveMigrationTests(
    OutboxArchiveMigrationContract, unittest.TestCase
):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "old archive #.db"
        with closing(SQLiteDatabase(self.path)) as database:
            _reset_archive_migration(database)
            database.execute("PRAGMA user_version = 8")
            database.execute("PRAGMA journal_mode = DELETE")
        self.database = SQLiteDatabase(self.path, initialize_schema=False)
        self.addCleanup(self.database.close)

    @property
    def raw_connection(self):
        return self.database.connection

    def test_existing_file_open_skips_schema_and_journal_changes(self):
        self.assertEqual(self.database.fetch_one("PRAGMA user_version")[0], 8)
        self.assertEqual(self.database.fetch_one("PRAGMA journal_mode")[0], "delete")
        self.assert_schema(migrated=False)
        missing_parent = self.path.parent / "missing"
        with self.assertRaises(sqlite3.OperationalError):
            SQLiteDatabase(missing_parent / "new.db", initialize_schema=False)
        self.assertFalse(missing_parent.exists())

    def test_v9_marker_failure_rolls_back_ddl_and_recovers(self):
        def deny_version_marker(action, argument, value, *unused):
            if action == sqlite3.SQLITE_PRAGMA and (argument, value) == (
                "user_version",
                "9",
            ):
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        self.raw_connection.set_authorizer(deny_version_marker)
        try:
            with self.assertRaisesRegex(sqlite3.DatabaseError, "not authorized"):
                self.database._create_schema()
        finally:
            self.raw_connection.set_authorizer(None)
        self.assertEqual(self.database.fetch_one("PRAGMA user_version")[0], 8)
        self.assert_schema(migrated=False)
        self.database._create_schema()
        self.database._create_schema()
        self.assertEqual(self.database.fetch_one("PRAGMA user_version")[0], 13)
        self.assert_schema(migrated=True)


class PostgresOutboxArchiveMigrationTests(
    OutboxArchiveMigrationContract, unittest.TestCase
):
    def setUp(self):
        self.connection = PostgresContractConnection()
        with patch(
            "agentic_rag.persistence.postgres._connect_with_retry",
            return_value=self.connection,
        ):
            self.database = PostgresDatabase("unused", initialize_schema=False)
        self.addCleanup(self.database.close)
        self.startup_calls = tuple(self.connection.calls)
        self.database._create_schema()
        _reset_archive_migration(self.database)
        self.database.execute("DELETE FROM schema_migrations WHERE version >= 10")

    @property
    def raw_connection(self):
        return self.connection.sql

    def test_existing_database_open_skips_migration_statements(self):
        self.assertEqual(self.startup_calls, ())

    def test_v10_marker_failure_rolls_back_ddl_and_recovers(self):
        execute = self.connection.execute

        def fail_version_marker(statement, parameters=()):
            if "INSERT INTO schema_migrations" in statement and parameters == (10,):
                raise RuntimeError("archive migration marker failure")
            return execute(statement, parameters)

        with (
            patch.object(self.connection, "execute", side_effect=fail_version_marker),
            self.assertRaisesRegex(RuntimeError, "archive migration marker failure"),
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
            9,
        )
        self.assert_schema(migrated=False)
        self.database._create_schema()
        self.database._create_schema()
        self.assertEqual(
            self.database.fetch_one(
                "SELECT MAX(version) AS version FROM schema_migrations"
            )["version"],
            14,
        )
        self.assert_schema(migrated=True)
