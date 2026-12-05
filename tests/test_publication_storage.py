"""Durable publication identity, rollback, tombstone and migration invariants."""

import sqlite3
import tempfile
import unittest
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from threading import RLock
from unittest.mock import patch

from test_data_lease_storage import PostgresContractConnection

from agentic_rag.contracts import Principal
from agentic_rag.data_platform.access_contracts import ResourceKind
from agentic_rag.data_platform.contracts import SourceKind
from agentic_rag.data_platform.processing import InMemoryIndexPublisher
from agentic_rag.data_platform.publication_contracts import (
    IndexPublication,
)
from agentic_rag.data_platform.publication_contracts import (
    PublicationStatus as State,
)
from agentic_rag.data_platform.service import DataPlatformService
from agentic_rag.data_platform.store import InMemoryDataPlatformStore
from agentic_rag.persistence.postgres import PostgresDatabase, PostgresDataPlatformStore
from agentic_rag.persistence.sqlite import SQLiteDatabase, SQLiteDataPlatformStore


class PublicationStorageContract:
    def setUp(self):
        self.store = self.make_store()
        self.owner = Principal("tenant", "owner")
        self.service = DataPlatformService(self.store, InMemoryIndexPublisher())
        self.source = self.service.register_source(
            self.owner, name="Source", kind=SourceKind.FILE
        )
        self.version = self.ingest("key")
        self.intent = IndexPublication(
            version_id=self.version.id,
            tenant_id="tenant",
            source_id=self.source.id,
            document_key="key",
            owner_id="owner",
            upstream_user_id="native-owner",
            store_id="native-one",
            kb_name="nex-private-version",
            external_record_id="nex-version-one",
            payload_sha256="1" * 64,
            chunk_ids=("chunk_1", "chunk_2"),
        )

    def ingest(self, key):
        return self.service.ingest_text(
            self.owner,
            source_id=self.source.id,
            document_key=key,
            name="Financial report",
            text="A meaningful synthetic financial report.",
        )[0]

    def save(self, value):
        self.store.save_publication(value)
        self.assertEqual(self.get(), value)
        return value

    def get(self):
        return self.store.get_publication("tenant", self.version.id, "native-one")

    def submitted(self):
        value = self.save(self.intent)
        for status, refs in (
            (State.CREATING, {}),
            (State.KB_READY, {"kb_id": "kb_1"}),
            (State.PUSHING, {}),
            (State.SUBMITTED, {"record_id": "record_1", "content_rev": "2" * 16}),
        ):
            value = self.save(replace(value, status=status, **refs))
        return value

    def test_lookup_hides_foreign_tenants_and_backends(self):
        self.assertIsNone(self.get())
        value = self.submitted()
        self.assertEqual(
            self.store.get_record_publication("tenant", "record_1", "native-one"), value
        )
        for tenant, store in (("foreign", "native-one"), ("tenant", "another-store")):
            self.assertIsNone(
                self.store.get_publication(tenant, self.version.id, store)
            )
            self.assertIsNone(
                self.store.get_record_publication(tenant, "record_1", store)
            )

    def test_full_transition_chain_and_identical_retries(self):
        value = self.submitted()
        self.save(value)
        self.assertIsNone(self.version.published_at)
        for state in (State.INDEXED, State.DELETING, State.DELETED):
            value = self.save(replace(value, status=state))
            self.save(value)
        for state in (State.PLANNED, State.CREATING, State.INDEXED):
            with self.assertRaises(ValueError):
                self.store.save_publication(replace(value, status=state))

    def test_all_nonterminal_states_can_enter_cleanup(self):
        value = self.intent
        self.save(value)
        self.save(replace(value, status=State.DELETING))
        self.save(replace(value, status=State.DELETED))

    def test_unknown_create_survives_and_cannot_rewind_or_skip(self):
        value = self.save(replace(self.save(self.intent), status=State.CREATING))
        self.save(replace(value, last_error="unknown_create"))
        for status in (State.PLANNED, State.PUSHING, State.INDEXED):
            with self.assertRaises(ValueError):
                self.store.save_publication(replace(value, status=status))

    def test_plan_required_before_remote_state(self):
        with self.assertRaises(ValueError):
            self.store.save_publication(replace(self.intent, status=State.CREATING))
        self.assertIsNone(self.get())

    def test_explicit_create_refusal_has_a_separate_retry_state(self):
        value = self.save(self.intent)
        for state in (State.CREATING, State.CREATE_REJECTED, State.CREATING):
            value = self.save(replace(value, status=state))
        with self.assertRaises(ValueError):
            self.store.save_publication(replace(value, status=State.PLANNED))

    def test_owner_and_local_version_binding_are_verified(self):
        for changes, error in (
            ({"owner_id": "attacker"}, PermissionError),
            ({"source_id": "other-source"}, ValueError),
            ({"document_key": "other-key"}, ValueError),
            ({"tenant_id": "foreign"}, (PermissionError, KeyError)),
            ({"version_id": "missing"}, KeyError),
        ):
            with self.subTest(changes=changes), self.assertRaises(error):
                self.store.save_publication(replace(self.intent, **changes))
        self.assertIsNone(self.get())

    def test_payload_names_account_and_order_are_immutable(self):
        self.save(self.intent)
        for changes in (
            {"payload_sha256": "3" * 64},
            {"chunk_ids": ("chunk_2", "chunk_1")},
            {"kb_name": "replacement"},
            {"external_record_id": "replacement"},
            {"upstream_user_id": "another-native-owner"},
            {"created_at": self.intent.created_at - timedelta(seconds=1)},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.store.save_publication(replace(self.intent, **changes))
        self.assertEqual(self.get(), self.intent)

    def test_native_identity_is_bound_once(self):
        value = self.submitted()
        for changes in (
            {"kb_id": "kb_2"},
            {"record_id": "record_2"},
            {"content_rev": "3" * 16},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.store.save_publication(replace(value, **changes))
        self.assertEqual(self.get(), value)

    def test_one_record_cannot_alias_another_local_version(self):
        self.submitted()
        other = self.ingest("other")
        value = replace(self.intent, version_id=other.id, document_key="other")
        self.store.save_publication(value)
        for status, refs in (
            (State.CREATING, {}),
            (State.KB_READY, {"kb_id": "kb_2"}),
            (State.PUSHING, {}),
        ):
            value = replace(value, status=status, **refs)
            self.store.save_publication(value)
        with self.assertRaises(ValueError):
            self.store.save_publication(
                replace(
                    value,
                    status=State.SUBMITTED,
                    record_id="record_1",
                    content_rev="2" * 16,
                )
            )
        self.assertEqual(
            self.store.get_publication("tenant", other.id, "native-one"), value
        )

    def test_outer_rollback_and_nested_savepoint_restore_publication(self):
        with (
            self.assertRaises(RuntimeError),
            self.store.document_transaction("tenant", "key"),
        ):
            self.save(self.intent)
            raise RuntimeError("Synthetic failure")
        self.assertIsNone(self.get())
        with self.store.document_transaction("tenant", "key"):
            self.save(self.intent)
            with (
                self.assertRaises(RuntimeError),
                self.store.document_transaction("tenant", "key"),
            ):
                self.save(replace(self.intent, status=State.CREATING))
                raise RuntimeError("Synthetic nested failure")
            self.assertEqual(self.get(), self.intent)
        self.assertEqual(self.get(), self.intent)

    def test_validation_rejects_unsafe_errors_ids_timestamps_and_chunks(self):
        for changes in (
            {"last_error": "https://secret.invalid/key?token=redacted"},
            {"chunk_ids": ([],)},
            {"chunk_ids": ("duplicate", "duplicate")},
            {"chunk_ids": ()},
            {"payload_sha256": "bad"},
            {"status": "planned"},
            {"kb_id": "../escape"},
            {"record_id": True},
            {"updated_at": self.intent.created_at.replace(tzinfo=None)},
            {"updated_at": self.intent.created_at - timedelta(seconds=1)},
            {"status": State.SUBMITTED, "kb_id": "kb_1", "record_id": "record_1"},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.store.save_publication(replace(self.intent, **changes))
        self.assertIsNone(self.get())


class MemoryPublicationTests(PublicationStorageContract, unittest.TestCase):
    def make_store(self):
        return InMemoryDataPlatformStore()


class SQLitePublicationTests(PublicationStorageContract, unittest.TestCase):
    def make_store(self):
        self.database = SQLiteDatabase(":memory:")
        self.addCleanup(self.database.close)
        return SQLiteDataPlatformStore(self.database)

    def test_v7_migration_marker_failure_rolls_back_and_preserves_v6_rows(self):
        connection = self.database.connection
        before = list(connection.execute("SELECT * FROM document_versions"))
        connection.executescript(
            "DROP TABLE index_publications; PRAGMA user_version = 6;"
        )

        class FailedMarker:
            def __getattr__(self, name):
                return getattr(connection, name)

            def execute(self, statement, *args):
                if statement == "PRAGMA user_version = 7":
                    raise sqlite3.OperationalError("Synthetic migration marker failure")
                return connection.execute(statement, *args)

        self.database.connection = FailedMarker()
        try:
            with self.assertRaises(sqlite3.OperationalError):
                self.database._create_schema()
        finally:
            self.database.connection = connection
        self.assertEqual(connection.execute("PRAGMA user_version").fetchone()[0], 6)
        self.assertFalse(
            list(
                connection.execute(
                    "SELECT name FROM sqlite_master WHERE name='index_publications'"
                )
            )
        )
        self.assertEqual(
            list(connection.execute("SELECT * FROM document_versions")), before
        )
        self.database._create_schema()
        self.assertEqual(connection.execute("PRAGMA user_version").fetchone()[0], 13)
        self.submitted()

    def test_restart_retains_receipt_without_credentials_or_body(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "intake.db"
            database = SQLiteDatabase(path)
            try:
                store = SQLiteDataPlatformStore(database)
                store.save_source(self.source)
                store.save_version(self.version)
                policy = self.store.get_resource_policy(
                    "tenant", ResourceKind.DOCUMENT, "key"
                )
                store.save_resource_policy(policy)
                for value in (self.intent, replace(self.intent, status=State.CREATING)):
                    store.save_publication(value)
            finally:
                database.close()
            reopened = SQLiteDatabase(path)
            try:
                self.assertEqual(
                    SQLiteDataPlatformStore(reopened).get_publication(
                        "tenant", self.version.id, "native-one"
                    ),
                    value,
                )
                row = reopened.fetch_one("SELECT * FROM index_publications")
                self.assertNotIn("token", row.keys())
                self.assertNotIn("text", row.keys())
            finally:
                reopened.close()


class PostgresPublicationContractTests(PublicationStorageContract, unittest.TestCase):
    """PG SQL/savepoint contract; native PG acceptance is a separate script."""

    def make_store(self):
        connection = self.connection = PostgresContractConnection()
        self.addCleanup(connection.close)
        self.database = PostgresDatabase.__new__(PostgresDatabase)
        self.database._connection = self.database.connection = connection
        self.database._lock = RLock()
        self.database._create_schema()
        return PostgresDataPlatformStore(self.database)

    def test_v7_ddl_and_marker_are_one_transaction_and_unlock_on_error(self):
        self.database.execute("DROP TABLE index_publications")
        self.database.execute("DROP TABLE collection_checkpoints")
        self.database.execute("DELETE FROM schema_migrations WHERE version >= 7")
        execute = self.connection.execute

        def fail(statement, parameters=()):
            if "INSERT INTO schema_migrations" in statement:
                raise RuntimeError("Synthetic migration failure")
            return execute(statement, parameters)

        with (
            patch.object(self.connection, "execute", side_effect=fail),
            self.assertRaises(RuntimeError),
        ):
            self.database._create_schema()
        self.assertEqual(
            self.database.fetch_one(
                "SELECT MAX(version) AS version FROM schema_migrations"
            )["version"],
            6,
        )
        self.assertEqual(
            self.database.fetch_all(
                "SELECT name FROM sqlite_master WHERE name = 'index_publications'"
            ),
            [],
        )
        self.assertTrue(
            any("pg_advisory_unlock" in call[0] for call in self.connection.calls)
        )
        self.database._create_schema()
        self.submitted()
