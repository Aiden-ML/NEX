"""ACL storage, atomic audit and additive schema-v4 contracts on all adapters."""

import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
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
from agentic_rag.data_platform.contracts import ExecutionLease, ProcessingJob
from agentic_rag.data_platform.outbox_contracts import OutboxMessage
from agentic_rag.data_platform.store import InMemoryDataPlatformStore
from agentic_rag.persistence.postgres import (
    _MIGRATION_LOCK_KEY,
    PostgresDatabase,
    PostgresDataPlatformStore,
    _document_lock_id,
)
from agentic_rag.persistence.sqlite import SQLiteDatabase, SQLiteDataPlatformStore


class AccessStorageContract:
    """Native fixtures intentionally create ACL policies without resource rows."""

    def setUp(self):
        self.now = datetime(2026, 11, 28, tzinfo=UTC)
        self.policy = ResourcePolicy(
            "tenant-a",
            ResourceKind.DOCUMENT,
            "document",
            "owner",
            "source",
            True,
            self.now,
        )
        self.grant = ResourceGrant(
            "tenant-a", ResourceKind.DOCUMENT, "document", "reader", AccessRole.READER
        )
        self.event = AccessAuditEvent(
            "event",
            "tenant-a",
            ResourceKind.DOCUMENT,
            "document",
            "owner",
            "grant",
            "reader",
            AccessRole.READER,
            created_at=self.now,
        )

    def policy_for(
        self, tenant="tenant-a", kind=ResourceKind.DOCUMENT, resource="document"
    ):
        return self.store.get_resource_policy(tenant, kind, resource)

    def grants_for(
        self, tenant="tenant-a", kind=ResourceKind.DOCUMENT, resource="document"
    ):
        return self.store.list_resource_grants(tenant, kind, resource)

    def events_for(
        self,
        tenant="tenant-a",
        kind=ResourceKind.DOCUMENT,
        resource="document",
        **options,
    ):
        return self.store.list_access_events(tenant, kind, resource, **options)

    def test_missing_reads_do_not_provision_or_claim_ownership(self):
        self.assertIsNone(self.policy_for())
        self.assertEqual(self.grants_for(), [])
        self.assertEqual(self.events_for(), [])
        with self.assertRaises(KeyError):
            self.store.save_resource_grant(self.grant)
        with self.assertRaises(KeyError):
            self.store.save_access_event(self.event)
        self.assertIsNone(self.policy_for())
        self.store.delete_resource_grant(
            "tenant-a", ResourceKind.DOCUMENT, "document", "missing"
        )
        self.assertIsNone(self.policy_for())

    def test_composite_identity_isolates_tenants_kinds_grants_and_events(self):
        for tenant in ("tenant-a", "tenant-b"):
            for kind in ResourceKind:
                policy = replace(
                    self.policy,
                    tenant_id=tenant,
                    kind=kind,
                    parent_source_id="source"
                    if kind == ResourceKind.DOCUMENT
                    else None,
                    inherit_from_source=kind == ResourceKind.DOCUMENT,
                    owner_id=f"{tenant}-{kind}",
                )
                grant = replace(self.grant, tenant_id=tenant, kind=kind)
                event = replace(
                    self.event, id=f"{tenant}-{kind}", tenant_id=tenant, kind=kind
                )
                self.store.save_resource_policy(policy)
                self.store.save_resource_grant(grant)
                self.store.save_access_event(event)
                self.assertEqual(self.policy_for(tenant, kind), policy)
                self.assertEqual(self.grants_for(tenant, kind), [grant])
                self.assertEqual(self.events_for(tenant, kind), [event])
        self.store.delete_resource_grant(
            "tenant-b", ResourceKind.SOURCE, "document", "reader"
        )
        self.assertEqual(self.grants_for("tenant-b", ResourceKind.SOURCE), [])
        self.assertEqual(self.grants_for(), [self.grant])
        self.assertIsNone(self.policy_for("tenant-c"))
        self.assertEqual(self.events_for("tenant-c"), [])

    def test_foreign_policy_is_not_an_owned_policy_for_grants_or_audit(self):
        self.store.save_resource_policy(self.policy)
        self.assertIsNone(self.policy_for("tenant-b"))
        for operation in (
            lambda: self.store.save_resource_grant(
                replace(self.grant, tenant_id="tenant-b")
            ),
            lambda: self.store.save_access_event(
                replace(self.event, tenant_id="tenant-b")
            ),
        ):
            with self.assertRaises(KeyError):
                operation()
        self.assertEqual(self.grants_for(), [])
        self.assertEqual(self.events_for(), [])
        self.assertEqual(self.policy_for(), self.policy)

    def test_only_inheritance_can_update_existing_policy(self):
        self.store.save_resource_policy(self.policy)
        self.store.save_resource_policy(self.policy)
        for changes in (
            {"owner_id": "intruder"},
            {"parent_source_id": "other-source"},
            {"created_at": self.now + timedelta(microseconds=1)},
        ):
            with (
                self.subTest(changes=changes),
                self.assertRaisesRegex(ValueError, "identity"),
            ):
                self.store.save_resource_policy(replace(self.policy, **changes))
            self.assertEqual(self.policy_for(), self.policy)
        updated = replace(self.policy, inherit_from_source=False)
        self.store.save_resource_policy(updated)
        self.assertEqual(self.policy_for(), updated)
        # Different PKs create different identities and never move the old row.
        self.store.save_resource_policy(replace(self.policy, resource_id="other"))
        self.assertEqual(self.policy_for(), updated)

    def test_policy_shape_and_portable_identity_validation(self):
        for changes in (
            {"kind": "unknown"},
            {"tenant_id": ""},
            {"resource_id": " "},
            {"owner_id": "\t"},
            {"owner_id": "u" * 257},
            {"owner_id": None},
            {"parent_source_id": None},
            {"parent_source_id": ""},
            {"parent_source_id": "s" * 501},
            {"resource_id": "d" * 501},
            {"inherit_from_source": 1},
            {"created_at": self.now.replace(tzinfo=None)},
            {"kind": ResourceKind.SOURCE},
            {"kind": ResourceKind.SOURCE, "parent_source_id": None},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.store.save_resource_policy(replace(self.policy, **changes))
        self.assertIsNone(self.policy_for())
        source = replace(
            self.policy,
            kind=ResourceKind.SOURCE,
            parent_source_id=None,
            inherit_from_source=False,
        )
        self.store.save_resource_policy(source)
        self.assertEqual(self.policy_for(kind=ResourceKind.SOURCE), source)

    def test_grants_upsert_roles_sort_users_and_delete_idempotently(self):
        self.store.save_resource_policy(self.policy)
        expected = []
        for user, role in (
            ("z-user", AccessRole.MANAGER),
            ("a-user", AccessRole.EDITOR),
            ("reader", AccessRole.READER),
        ):
            grant = replace(self.grant, user_id=user, role=role)
            self.store.save_resource_grant(grant)
            expected.append(grant)
        self.assertEqual(
            self.grants_for(), sorted(expected, key=lambda grant: grant.user_id)
        )
        updated = replace(self.grant, role=AccessRole.EDITOR)
        self.store.save_resource_grant(updated)
        self.assertIn(updated, self.grants_for())
        for _ in range(2):
            self.store.delete_resource_grant(
                "tenant-a", ResourceKind.DOCUMENT, "document", "reader"
            )
        self.assertNotIn(updated, self.grants_for())
        self.assertEqual(self.policy_for(), self.policy)

    def test_owner_grants_and_deletions_always_rejected(self):
        self.store.save_resource_policy(self.policy)
        for _ in range(2):
            with self.assertRaises(PermissionError):
                self.store.save_resource_grant(replace(self.grant, user_id="owner"))
            with self.assertRaises(PermissionError):
                self.store.delete_resource_grant(
                    "tenant-a", ResourceKind.DOCUMENT, "document", "owner"
                )
            self.assertEqual(self.grants_for(), [])
        self.assertEqual(self.policy_for(), self.policy)

    def test_invalid_user_and_role_never_modify_grants(self):
        self.store.save_resource_policy(self.policy)
        self.store.save_resource_grant(self.grant)
        for user in ("", "\t", "u" * 257, None, 4, "null\x00byte"):
            with self.subTest(user=user), self.assertRaises(ValueError):
                self.store.save_resource_grant(replace(self.grant, user_id=user))
            with self.subTest(delete_user=user), self.assertRaises(ValueError):
                self.store.delete_resource_grant(
                    "tenant-a", ResourceKind.DOCUMENT, "document", user
                )
        for role in ("", "owner", "admin", None, "r" * 1000):
            with self.subTest(role=role), self.assertRaises(ValueError):
                self.store.save_resource_grant(replace(self.grant, role=role))
        self.assertEqual(self.grants_for(), [self.grant])

    def test_audit_is_append_only_even_for_identical_or_foreign_retries(self):
        self.store.save_resource_policy(self.policy)
        self.store.save_resource_policy(replace(self.policy, tenant_id="tenant-b"))
        self.store.save_access_event(self.event)
        for duplicate in (
            self.event,
            replace(self.event, action="revoke"),
            replace(self.event, tenant_id="tenant-b"),
        ):
            with self.subTest(duplicate=duplicate), self.assertRaises(ValueError):
                self.store.save_access_event(duplicate)
        self.assertEqual(self.events_for(), [self.event])
        self.assertEqual(self.events_for("tenant-b"), [])

    def test_audit_validation_and_newest_first_offset_and_tie_order(self):
        self.store.save_resource_policy(self.policy)
        for changes in (
            {"id": ""},
            {"actor_id": " "},
            {"actor_id": "u" * 257},
            {"action": "\n"},
            {"action": "a" * 65},
            {"subject_id": ""},
            {"role": "owner"},
            {"inherit_from_source": 1},
            {"created_at": self.now.replace(tzinfo=None)},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.store.save_access_event(replace(self.event, **changes))
        local = self.now.astimezone(timezone(timedelta(hours=8)))
        events = [
            replace(self.event, id="old", created_at=self.now - timedelta(seconds=1)),
            replace(self.event, id="a", created_at=local),
            replace(
                self.event,
                id="z",
                role=None,
                subject_id=None,
                inherit_from_source=False,
            ),
            replace(
                self.event,
                id="new",
                created_at=self.now + timedelta(microseconds=1),
                inherit_from_source=True,
            ),
        ]
        for event in events:
            self.store.save_access_event(event)
        self.assertEqual(self.events_for(), [events[index] for index in (3, 2, 1, 0)])
        self.assertEqual(self.events_for(limit=2), [events[3], events[2]])

    def test_audit_limit_default_and_bounds(self):
        self.store.save_resource_policy(self.policy)
        for index in range(105):
            self.store.save_access_event(replace(self.event, id=f"event-{index:03}"))
        self.assertEqual(len(self.events_for()), 100)
        self.assertEqual(len(self.events_for(limit=1000)), 105)
        self.assertEqual(self.events_for(limit=1)[0].id, "event-104")
        for invalid in (0, -1, 1001, True, 1.5, "2", None):
            with self.subTest(limit=invalid), self.assertRaises(ValueError):
                self.events_for(limit=invalid)

    def test_outer_rollback_restores_acl_audit_and_intake_together(self):
        self.store.save_resource_policy(self.policy)
        self.store.save_resource_grant(self.grant)
        self.store.save_access_event(self.event)
        with (
            self.assertRaises(KeyboardInterrupt),
            self.store.document_transaction("tenant-a", "document"),
        ):
            self.store.save_resource_policy(
                replace(self.policy, inherit_from_source=False)
            )
            self.store.delete_resource_grant(
                "tenant-a", ResourceKind.DOCUMENT, "document", "reader"
            )
            self.store.save_resource_grant(replace(self.grant, user_id="new-user"))
            self.store.save_access_event(replace(self.event, id="rolled-back"))
            self.store.save_resource_policy(
                replace(self.policy, resource_id="new-document")
            )
            self.store.save_job(
                ProcessingJob("job", "tenant-a", "process_document", "version")
            )
            self.store.save_lease(ExecutionLease("job", "tenant-a", "token", self.now))
            self.store.save_outbox(
                OutboxMessage(
                    "outbox", "tenant-a", "job", "version", "process_document", 0
                )
            )
            raise KeyboardInterrupt()
        self.assertEqual(self.policy_for(), self.policy)
        self.assertIsNone(self.policy_for(resource="new-document"))
        self.assertEqual(self.grants_for(), [self.grant])
        self.assertEqual(self.events_for(), [self.event])
        self.assertIsNone(self.store.get_lease("tenant-a", "job"))
        with self.assertRaises(KeyError):
            self.store.get_job("tenant-a", "job")
        with self.assertRaises(KeyError):
            self.store.get_outbox("tenant-a", "outbox")

    def test_nested_rollback_restores_only_its_snapshot(self):
        with self.store.document_transaction("tenant-a", "document"):
            self.store.save_resource_policy(self.policy)
            self.store.save_resource_grant(self.grant)
            with (
                self.assertRaises(RuntimeError),
                self.store.document_transaction("tenant-a", "document"),
            ):
                self.store.save_resource_policy(
                    replace(self.policy, inherit_from_source=False)
                )
                self.store.delete_resource_grant(
                    "tenant-a", ResourceKind.DOCUMENT, "document", "reader"
                )
                self.store.save_access_event(self.event)
                raise RuntimeError("inner failure")
            self.assertEqual(self.policy_for(), self.policy)
            self.assertEqual(self.grants_for(), [self.grant])
            self.assertEqual(self.events_for(), [])
            self.store.save_access_event(self.event)
        self.assertEqual(self.events_for(), [self.event])

    def test_every_acl_read_and_write_shares_the_transaction_lock(self):
        self.store.save_resource_policy(self.policy)
        with ThreadPoolExecutor(max_workers=1) as pool:
            for operation in (
                lambda: self.store.save_resource_policy(self.policy),
                self.policy_for,
                lambda: self.store.save_resource_grant(self.grant),
                self.grants_for,
                lambda: self.store.delete_resource_grant(
                    "tenant-a", ResourceKind.DOCUMENT, "document", "reader"
                ),
                lambda: self.store.save_access_event(self.event),
                self.events_for,
            ):
                started, finished = Event(), Event()

                def run(operation=operation, started=started, finished=finished):
                    started.set()
                    operation()
                    finished.set()

                with self.store.document_transaction("tenant-a", "document"):
                    pending = pool.submit(run)
                    self.assertTrue(started.wait(2))
                    self.assertFalse(finished.wait(0.03))
                pending.result(timeout=2)
                self.assertTrue(finished.is_set())


class InMemoryAccessStorageTests(AccessStorageContract, unittest.TestCase):
    def setUp(self):
        self.store = InMemoryDataPlatformStore()
        super().setUp()


class SQLAccessFailureContract:
    """Shared SQL failures must not partially commit a permission mutation."""

    def test_policy_upsert_cannot_replace_owner_even_if_precheck_is_stale(self):
        self.store.save_resource_policy(self.policy)
        get_policy = self.store.get_resource_policy
        with (
            patch.object(
                self.store, "get_resource_policy", side_effect=[None, self.policy]
            ),
            self.assertRaises(ValueError),
        ):
            self.store.save_resource_policy(replace(self.policy, owner_id="intruder"))
        self.assertEqual(
            get_policy("tenant-a", ResourceKind.DOCUMENT, "document"), self.policy
        )

    def test_audit_insert_failure_rolls_back_grant_change_in_caller_transaction(self):
        self.store.save_resource_policy(self.policy)
        fetch_all = self.database.fetch_all

        def fail_after_insert(statement, parameters=()):
            rows = fetch_all(statement, parameters)
            if "INSERT INTO resource_access_events" in statement:
                raise RuntimeError("audit write failure")
            return rows

        with (
            self.assertRaisesRegex(RuntimeError, "audit write failure"),
            self.store.document_transaction("tenant-a", "document"),
        ):
            self.store.save_resource_grant(self.grant)
            with patch.object(
                self.database, "fetch_all", side_effect=fail_after_insert
            ):
                self.store.save_access_event(self.event)
        self.assertEqual(self.grants_for(), [])
        self.assertEqual(self.events_for(), [])
        self.store.save_access_event(self.event)
        self.assertEqual(self.events_for(), [self.event])


class SQLiteAccessStorageTests(
    SQLAccessFailureContract, AccessStorageContract, unittest.TestCase
):
    def setUp(self):
        self.database = SQLiteDatabase(":memory:")
        self.addCleanup(self.database.close)
        self.store = SQLiteDataPlatformStore(self.database)
        super().setUp()

    def test_schema_has_composite_policy_pk_and_grant_and_audit_foreign_keys(self):
        columns = self.database.fetch_all("PRAGMA table_info(resource_policies)")
        self.assertEqual(
            [row["name"] for row in columns if row["pk"]],
            ["tenant_id", "kind", "resource_id"],
        )
        for table in ("resource_grants", "resource_access_events"):
            foreign_keys = self.database.fetch_all(f"PRAGMA foreign_key_list({table})")
            self.assertEqual(
                [row["from"] for row in foreign_keys],
                ["tenant_id", "kind", "resource_id"],
            )
        with self.assertRaises(sqlite3.IntegrityError):
            self.database.execute(
                "INSERT INTO resource_grants VALUES (?, ?, ?, ?, ?)",
                ("tenant-a", "document", "missing", "reader", "reader"),
            )

    def test_concurrent_connections_cannot_overwrite_policy_owner(self):
        with TemporaryDirectory() as directory:
            databases = [
                SQLiteDatabase(Path(directory) / "shared.db") for _ in range(2)
            ]
            try:
                stores = [SQLiteDataPlatformStore(database) for database in databases]

                def save(index):
                    policy = replace(self.policy, owner_id=f"owner-{index}")
                    try:
                        stores[index].save_resource_policy(policy)
                        return policy
                    except ValueError:
                        return None

                with ThreadPoolExecutor(max_workers=2) as pool:
                    winners = [
                        policy
                        for policy in pool.map(save, range(2))
                        if policy is not None
                    ]
                self.assertEqual(len(winners), 1)
                self.assertEqual(
                    stores[0].get_resource_policy(
                        "tenant-a", ResourceKind.DOCUMENT, "document"
                    ),
                    winners[0],
                )
            finally:
                for database in databases:
                    database.close()

    def test_sqlite_v3_upgrade_preserves_outbox_jobs_leases_and_reopens_acl(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "old.db"
            old = SQLiteDatabase(path)
            seed_existing_records(SQLiteDataPlatformStore(old), self.now)
            before = snapshot_existing(old.connection)
            for table in (
                "original_uploads",
                "resource_access_events",
                "resource_grants",
                "resource_policies",
            ):
                old.execute(f"DROP TABLE {table}")
            old.execute("DROP INDEX IF EXISTS idx_catalog_jobs_resource")
            old.execute("DROP INDEX IF EXISTS idx_catalog_versions_source")
            old.execute("PRAGMA user_version = 3")
            old.close()
            migrated = SQLiteDatabase(path)
            try:
                self.assertEqual(snapshot_existing(migrated.connection), before)
                self.assertEqual(migrated.fetch_one("PRAGMA user_version")[0], 13)
                store = SQLiteDataPlatformStore(migrated)
                store.save_resource_policy(self.policy)
                store.save_resource_grant(self.grant)
                store.save_access_event(self.event)
            finally:
                migrated.close()
            reopened = SQLiteDatabase(path)
            try:
                store = SQLiteDataPlatformStore(reopened)
                self.assertEqual(
                    store.get_resource_policy(
                        "tenant-a", ResourceKind.DOCUMENT, "document"
                    ),
                    self.policy,
                )
                self.assertEqual(
                    store.list_resource_grants(
                        "tenant-a", ResourceKind.DOCUMENT, "document"
                    ),
                    [self.grant],
                )
                self.assertEqual(
                    store.list_access_events(
                        "tenant-a", ResourceKind.DOCUMENT, "document"
                    ),
                    [self.event],
                )
            finally:
                reopened.close()


def seed_existing_records(store, now):
    """Use the native store contract to populate all pre-ACL reliability tables."""
    store.save_job(ProcessingJob("job", "tenant-a", "process_document", "version"))
    store.save_lease(ExecutionLease("job", "tenant-a", "token", now))
    store.save_outbox(
        OutboxMessage("outbox", "tenant-a", "job", "version", "process_document", 0)
    )


def snapshot_existing(connection):
    """Capture records and column order to detect destructive migration drift."""
    return {
        table: (
            [tuple(row) for row in connection.execute(f"SELECT * FROM {table}")],
            [tuple(row) for row in connection.execute(f"PRAGMA table_info({table})")],
        )
        for table in ("processing_jobs", "processing_leases", "processing_outbox")
    }


class PostgresAccessStorageTests(
    SQLAccessFailureContract, AccessStorageContract, unittest.TestCase
):
    """Exercise real PG SQL translation on the established SQLite contract harness."""

    def setUp(self):
        sql_connect = sqlite3.connect
        # Keep the existing PG contract harness; permit worker-thread access
        # only in this fixture so its real database RLock can be exercised.
        with patch(
            "test_data_lease_storage.sqlite3.connect",
            side_effect=lambda *args, **kwargs: sql_connect(
                *args, **kwargs, check_same_thread=False
            ),
        ):
            self.connection = PostgresContractConnection()
        self.addCleanup(self.connection.close)
        self.connection.sql.execute("PRAGMA foreign_keys = ON")
        self.database = PostgresDatabase.__new__(PostgresDatabase)
        self.database._connection = self.database.connection = self.connection
        self.database._lock = RLock()
        self.database._create_schema()
        self.store = PostgresDataPlatformStore(self.database)
        super().setUp()

    def downgrade_to_v3(self):
        for table in (
            "original_uploads",
            "resource_access_events",
            "resource_grants",
            "resource_policies",
        ):
            self.connection.execute(f"DROP TABLE {table}")
        self.connection.execute("DROP INDEX IF EXISTS idx_catalog_jobs_resource")
        self.connection.execute("DROP INDEX IF EXISTS idx_catalog_versions_source")
        self.connection.execute("DELETE FROM schema_migrations WHERE version >= 4")

    def test_acl_writers_use_document_lifecycle_advisory_key(self):
        self.connection.calls.clear()
        self.store.save_resource_policy(self.policy)
        self.store.save_resource_grant(self.grant)
        self.store.delete_resource_grant(
            "tenant-a", ResourceKind.DOCUMENT, "document", "reader"
        )
        self.store.save_access_event(self.event)
        keys = [
            params
            for statement, params in self.connection.calls
            if statement == "SELECT pg_advisory_xact_lock(%s)"
        ]
        self.assertEqual(keys, [(_document_lock_id("tenant-a", "document"),)] * 4)

    def test_v3_to_v4_is_additive_atomic_and_idempotent(self):
        seed_existing_records(self.store, self.now)
        before = snapshot_existing(self.connection)
        self.downgrade_to_v3()
        self.connection.calls.clear()
        self.database._create_schema()
        self.assertFalse(
            any(
                statement.startswith(f"CREATE TABLE IF NOT EXISTS {table} (")
                for statement, _ in self.connection.calls
                for table in before
            )
        )
        self.assertEqual(snapshot_existing(self.connection), before)
        self.assertEqual(
            [
                row[0]
                for row in self.connection.execute(
                    "SELECT version FROM schema_migrations ORDER BY version"
                )
            ],
            [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14],
        )
        self.store.save_resource_policy(self.policy)
        self.store.save_access_event(self.event)
        self.connection.calls.clear()
        self.database._create_schema()
        self.assertFalse(
            any(
                "CREATE TABLE IF NOT EXISTS resource_" in statement
                for statement, _ in self.connection.calls
            )
        )
        self.assertEqual(self.events_for(), [self.event])

    def test_v4_ddl_and_marker_failure_roll_back_and_release_migration_lock(self):
        seed_existing_records(self.store, self.now)
        before = snapshot_existing(self.connection)
        for failure in ("marker", "index"):
            self.downgrade_to_v3()
            execute = self.connection.execute

            def fail_migration(
                statement, parameters=(), failure=failure, execute=execute
            ):
                if (
                    failure == "marker" and "INSERT INTO schema_migrations" in statement
                ) or (failure == "index" and "CREATE INDEX" in statement):
                    raise RuntimeError("v4 failure")
                return execute(statement, parameters)

            with (
                patch.object(self.connection, "execute", side_effect=fail_migration),
                self.assertRaisesRegex(RuntimeError, "v4 failure"),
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
                3,
            )
            self.assertEqual(
                self.connection.execute(
                    "SELECT name FROM sqlite_master WHERE name IN ('resource_policies', 'resource_grants', 'resource_access_events')"
                ).fetchall(),
                [],
            )
            self.assertEqual(snapshot_existing(self.connection), before)
            self.database._create_schema()


if __name__ == "__main__":
    unittest.main()
