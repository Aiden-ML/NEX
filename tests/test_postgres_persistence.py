import unittest
from contextlib import contextmanager
from unittest.mock import MagicMock, patch

import psycopg
from fastapi.testclient import TestClient
from psycopg.pq import ConnStatus, TransactionStatus

from agentic_rag.api.app import create_app
from agentic_rag.persistence.postgres import PostgresDatabase, _translate_sql
from agentic_rag.runtime.config import AppSettings


class PostgresPersistenceTests(unittest.TestCase):
    def test_upsert_translation_preserves_shared_store_contract(self):
        sql = _translate_sql(
            "INSERT OR REPLACE INTO data_sources VALUES (?, ?, ?, ?, ?, ?, ?, ?)"
        )

        self.assertIn("INSERT INTO data_sources VALUES (%s, %s", sql)
        self.assertIn("ON CONFLICT (id) DO UPDATE SET", sql)
        self.assertIn("metadata_json = EXCLUDED.metadata_json", sql)

    def test_composite_index_upsert_translation_names_conflict_key(self):
        sql = _translate_sql(
            "INSERT OR REPLACE INTO index_records VALUES (?, ?, ?, ?, ?, ?)"
        )

        self.assertIn("ON CONFLICT (tenant_id, chunk_id) DO UPDATE SET", sql)

    def test_select_translation_uses_psycopg_placeholders(self):
        self.assertEqual(
            _translate_sql("SELECT * FROM data_sources WHERE id = ?"),
            "SELECT * FROM data_sources WHERE id = %s",
        )

    def test_database_url_is_read_from_environment(self):
        environment = {
            "AGENTIC_RAG_ENV": "production",
            "AGENTIC_RAG_AUTH_MODE": "bearer",
            "AGENTIC_RAG_AUTH_SECRET": "production-secret-that-is-long-enough",
            "AGENTIC_RAG_CORS_ORIGINS": "https://app.example.com",
            "AGENTIC_RAG_DATABASE_URL": "postgresql://app:secret@db/app",
        }
        with patch.dict("os.environ", environment, clear=False):
            settings = AppSettings.from_env()

        self.assertEqual(settings.database_url, environment["AGENTIC_RAG_DATABASE_URL"])

    def test_database_connection_retries_are_bounded(self):
        connection = MagicMock()
        with (
            patch(
                "psycopg.Connection.connect",
                side_effect=[psycopg.OperationalError("not ready"), connection],
            ) as connect,
            patch("agentic_rag.persistence.postgres.time.sleep") as sleep,
            patch.object(PostgresDatabase, "_create_schema"),
        ):
            database = PostgresDatabase(
                "postgresql://app:secret@db/app",
                connect_retries=1,
                connect_retry_delay_seconds=0,
            )

        self.assertIs(database.connection, connection)
        self.assertEqual(connect.call_count, 2)
        sleep.assert_called_once_with(0)
        database.close()


class PostgresReconnectTests(unittest.TestCase):
    """Exercise the adapter and native transaction wrapper with a stub transport."""

    def setUp(self):
        self.connect = MagicMock(side_effect=self.make_session)

        def connect(connection_type, *args, **kwargs):
            return self.connect(connection_type, *args, **kwargs)

        self.enterContext(
            patch.object(psycopg.Connection, "connect", classmethod(connect))
        )
        self.enterContext(
            patch.object(psycopg.Connection, "transaction", self.driver_transaction)
        )
        self.create_schema = self.enterContext(
            patch.object(PostgresDatabase, "_create_schema")
        )

    @staticmethod
    @contextmanager
    def driver_transaction(connection, savepoint_name, force_rollback):
        previous_status = connection.pgconn.transaction_status
        connection.pgconn.transaction_status = TransactionStatus.INTRANS
        try:
            yield connection
        finally:
            connection.pgconn.transaction_status = previous_status

    @staticmethod
    def make_session(connection_type, dsn, *, autocommit, row_factory, **kwargs):
        pgconn = MagicMock(
            status=ConnStatus.OK, transaction_status=TransactionStatus.IDLE
        )
        pgconn.finish.side_effect = lambda: setattr(pgconn, "status", ConnStatus.BAD)
        connection = connection_type(pgconn, row_factory=row_factory)
        cursor = MagicMock()
        cursor.fetchone.return_value = {"value": 1}
        cursor.fetchall.return_value = [{"value": 1}]

        def execute(statement, parameters=()):
            if connection.closed:
                raise psycopg.OperationalError("session lost")
            return cursor

        connection.execute = MagicMock(side_effect=execute)
        return connection

    def open_database(self):
        database = PostgresDatabase("dbname=stub", connect_retries=0)
        self.addCleanup(database.close)
        return database

    def test_failed_write_surfaces_once_and_next_read_reconnects(self):
        database = self.open_database()
        failed = database.connection
        error = psycopg.OperationalError("write outcome unknown")

        def lose_session(statement, parameters):
            failed.pgconn.status = ConnStatus.BAD
            raise error

        failed.execute.side_effect = lose_session
        with self.assertRaises(psycopg.OperationalError) as raised:
            database.execute("DELETE FROM data_sources WHERE id = ?", ("source",))
        self.assertIs(raised.exception, error)
        failed.execute.assert_called_once_with(
            "DELETE FROM data_sources WHERE id = %s", ("source",)
        )
        self.assertEqual(self.connect.call_count, 1)

        self.assertEqual(database.fetch_one("SELECT 1 AS value"), {"value": 1})
        replacement = database.connection
        self.assertIsNot(replacement, failed)
        replacement.execute.assert_called_once_with("SELECT 1 AS value", ())
        self.assertEqual(self.connect.call_count, 2)
        self.create_schema.assert_called_once()

    def test_reconnect_attempt_is_bounded_and_later_operation_can_recover(self):
        database = self.open_database()
        failed = database.connection
        failed.close()
        self.connect.side_effect = psycopg.OperationalError("unavailable")
        with self.assertRaisesRegex(psycopg.OperationalError, "unavailable"):
            database.fetch_all("SELECT 1 AS value")
        self.assertIs(database.connection, failed)
        self.assertEqual(self.connect.call_count, 2)
        self.assertEqual(self.connect.call_args.kwargs["connect_timeout"], 5)
        failed.execute.assert_not_called()

        self.connect.side_effect = self.make_session
        self.assertEqual(database.fetch_all("SELECT 1 AS value"), [{"value": 1}])
        self.assertEqual(self.connect.call_count, 3)

    def test_native_transaction_pins_session_after_nested_transaction_unwinds(self):
        database = self.open_database()
        failed = database.connection
        with (
            self.assertRaisesRegex(psycopg.OperationalError, "session is closed"),
            database.connection.transaction(),
        ):
            with (
                self.assertRaisesRegex(psycopg.OperationalError, "session lost"),
                database.document_transaction("tenant", "document"),
            ):
                failed.pgconn.status = ConnStatus.BAD
                failed.execute("SELECT 1")
            with self.assertRaisesRegex(psycopg.OperationalError, "session is closed"):
                database.fetch_one("SELECT 1")
            self.assertIs(database.connection, failed)
            self.assertEqual(self.connect.call_count, 1)

        database.execute("SELECT 1")
        self.assertEqual(self.connect.call_count, 2)

    def test_uncertain_commit_surfaces_without_replaying_transaction(self):
        database = self.open_database()
        failed = database.connection
        error = psycopg.OperationalError("commit outcome unknown")

        @contextmanager
        def lose_session_on_commit(connection, savepoint_name, force_rollback):
            yield connection
            connection.pgconn.status = ConnStatus.BAD
            raise error

        with (
            patch.object(psycopg.Connection, "transaction", lose_session_on_commit),
            self.assertRaises(psycopg.OperationalError) as raised,
            database.document_transaction("tenant", "document"),
        ):
            database.execute("DELETE FROM data_sources")

        self.assertIs(raised.exception, error)
        self.assertEqual(self.connect.call_count, 1)
        self.assertEqual(
            [call.args[0] for call in failed.execute.call_args_list],
            ["SELECT pg_advisory_xact_lock(%s)", "DELETE FROM data_sources"],
        )
        database.execute("SELECT 1")
        database.connection.execute.assert_called_once_with("SELECT 1", ())
        self.assertEqual(self.connect.call_count, 2)

    def test_guard_keeps_original_exception_when_unlock_fails(self):
        database = self.open_database()
        failed = database.connection
        with (
            self.assertRaisesRegex(RuntimeError, "guard body failed"),
            database.document_guard("tenant", "document"),
        ):
            failed.pgconn.status = ConnStatus.BAD
            with (
                self.assertRaisesRegex(psycopg.OperationalError, "session is closed"),
                database.document_transaction("tenant", "document"),
            ):
                self.fail("entered a transaction after session loss")
            self.assertEqual(self.connect.call_count, 1)
            raise RuntimeError("guard body failed")

        lock, unlock = failed.execute.call_args_list
        self.assertEqual(lock.args[0], "SELECT pg_advisory_lock(%s)")
        self.assertEqual(unlock.args[0], "SELECT pg_advisory_unlock(%s)")
        self.assertEqual(lock.args[1], unlock.args[1])
        with database.document_transaction(
            "tenant", "document", require_outermost=True
        ):
            database.execute("SELECT 1")
        self.assertEqual(self.connect.call_count, 2)

    def test_failed_unlock_retires_session_even_if_transport_is_open(self):
        database = self.open_database()
        failed = database.connection
        failed.execute.side_effect = [None, psycopg.OperationalError("unlock failed")]
        with (
            self.assertRaisesRegex(psycopg.OperationalError, "unlock failed"),
            database.document_guard("tenant", "document"),
        ):
            pass

        self.assertTrue(failed.closed)
        self.assertEqual(self.connect.call_count, 1)
        with database.document_guard("tenant", "document"):
            self.assertIsNot(database.connection, failed)
        self.assertEqual(self.connect.call_count, 2)

    def test_shutdown_closure_does_not_reopen_database(self):
        database = self.open_database()
        database.close()
        with self.assertRaisesRegex(psycopg.OperationalError, "session is closed"):
            database.execute("SELECT 1")
        self.assertEqual(self.connect.call_count, 1)

    def test_readiness_recovers_on_next_probe_after_session_loss(self):
        app = create_app(AppSettings(database_url="dbname=stub", auth_mode="header"))
        database = app.state.platform.database
        failed = database.connection

        def lose_session(statement, parameters):
            failed.pgconn.status = ConnStatus.BAD
            raise psycopg.OperationalError("session lost")

        failed.execute.side_effect = lose_session
        # Isolate these HTTP probes: lifespan workers must not consume the stub's
        # single failed session and reconnect before the first readiness request.
        client = TestClient(app)
        self.addCleanup(database.close)
        self.addCleanup(client.close)
        self.assertEqual(client.get("/health/ready").status_code, 503)
        self.assertEqual(self.connect.call_count, 1)
        self.assertEqual(client.get("/health/ready").status_code, 200)
        self.assertEqual(self.connect.call_count, 2)


if __name__ == "__main__":
    unittest.main()
