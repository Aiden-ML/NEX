"""Verify opt-in delivery archival through the actual operator command."""

import json
import os
import subprocess
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

from agentic_rag.contracts import Principal
from agentic_rag.data_platform.contracts import ExecutionLease, JobStatus, SourceKind
from agentic_rag.data_platform.outbox_contracts import DispatchStatus, OutboxMessage
from agentic_rag.data_platform.service import DataPlatformService
from agentic_rag.persistence.postgres import (
    PostgresDatabase,
    PostgresDataPlatformStore,
    PostgresIndexPublisher,
)
from agentic_rag.persistence.sqlite import (
    SQLiteDatabase,
    SQLiteDataPlatformStore,
    SQLiteIndexPublisher,
)

POSTGRES_DSN = os.getenv("TEST_OUTBOX_RETENTION_POSTGRES_DSN")
CLI = Path(__file__).resolve().parents[1] / "scripts" / "archive_data_outbox.py"
OLD = datetime(2026, 1, 1, tzinfo=UTC)
CUTOFF = datetime(2026, 1, 2, tzinfo=UTC)


class OutboxArchiveOperatorTests(unittest.TestCase):
    def test_sqlite_preview_and_atomic_move(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        database_path = directory / "archive fixture.sqlite3"
        database = self.enterContext(closing(SQLiteDatabase(database_path)))
        self.exercise(
            database,
            SQLiteDataPlatformStore(database),
            SQLiteIndexPublisher(database),
            {"database_path": str(database_path)},
        )
        missing = directory / "missing.sqlite3"
        self.call(
            {
                "database_path": str(missing),
                "tenant_id": "archive-owner",
                "before": CUTOFF.isoformat(),
            },
            succeeds=False,
        )
        self.assertFalse(missing.exists())

    @unittest.skipUnless(POSTGRES_DSN, "requires a disposable PostgreSQL test database")
    def test_postgres_preview_and_atomic_move(self):
        schema_name = "outbox_retention_fixture_" + uuid4().hex
        schema = sql.Identifier(schema_name)
        admin = self.enterContext(
            psycopg.connect(POSTGRES_DSN, autocommit=True, connect_timeout=5)
        )
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(schema))
        self.addCleanup(admin.execute, sql.SQL("DROP SCHEMA {} CASCADE").format(schema))
        dsn = make_conninfo(POSTGRES_DSN, options=f"-c search_path={schema_name}")
        database = self.enterContext(closing(PostgresDatabase(dsn)))
        self.exercise(
            database,
            PostgresDataPlatformStore(database),
            PostgresIndexPublisher(database),
            {"database_url": dsn},
        )

    def exercise(self, database, store, publisher, location):
        service = DataPlatformService(store, publisher)
        owner = Principal("archive-owner", "operator-fixture")
        peer = Principal("archive-neighbor", "operator-fixture")
        source = service.register_source(
            owner, name="Outbox source", kind=SourceKind.FILE
        )
        peer_source = service.register_source(
            peer, name="Foreign source", kind=SourceKind.FILE
        )
        first, first_latest = self.seed(service, store, owner, source.id, "first")
        second, _ = self.seed(service, store, owner, source.id, "second")
        third, _ = self.seed(service, store, owner, source.id, "third")
        pending, _ = self.seed(
            service, store, owner, source.id, "pending", DispatchStatus.PENDING
        )
        recoverable, _ = self.seed(
            service, store, owner, source.id, "retry", terminal=JobStatus.FAILED
        )
        leased, _ = self.seed(service, store, owner, source.id, "leased")
        store.save_lease(ExecutionLease(leased.job_id, owner.tenant_id, "fixture", OLD))
        cancelled, _ = self.seed(
            service, store, owner, source.id, "cancelled", DispatchStatus.CANCELLED
        )
        unrelated, _ = self.seed(service, store, peer, peer_source.id, "foreign")
        request = {
            **location,
            "tenant_id": owner.tenant_id,
            "before": CUTOFF.isoformat(),
            "limit": 8,
        }
        self.assertEqual(
            self.call(request), {"passed": True, "selected": 3, "moved": 0}
        )
        self.assertEqual(self.ids(database, archived=True), set())
        self.assertNotIn("job-", json.dumps(self.call(request)))
        self.assertEqual(
            self.call({**request, "before": OLD.isoformat()}),
            {"passed": True, "selected": 0, "moved": 0},
        )
        self.call({**request, "before": "2026-01-02T00:00:00"}, succeeds=False)
        self.assertEqual(store.get_outbox(owner.tenant_id, first.id), first)

        # Fail between copying and removing the source of an eligible row.
        if "database_url" in location:
            database.execute(
                """CREATE FUNCTION reject_removal() RETURNS trigger LANGUAGE plpgsql AS $$
                   BEGIN RAISE EXCEPTION 'synthetic archive removal failure'; END $$"""
            )
            database.execute(
                """CREATE TRIGGER reject_removal BEFORE DELETE ON processing_outbox
                   FOR EACH ROW EXECUTE FUNCTION reject_removal()"""
            )
            remove_trigger = "DROP TRIGGER reject_removal ON processing_outbox"
        else:
            database.execute(
                """CREATE TRIGGER reject_removal BEFORE DELETE ON processing_outbox
                   BEGIN SELECT RAISE(ABORT, 'synthetic archive removal failure'); END"""
            )
            remove_trigger = "DROP TRIGGER reject_removal"
        self.call({**request, "apply": True}, succeeds=False)
        self.assertEqual(self.ids(database, archived=True), set())
        eligible_ids = {first.id, second.id, third.id}
        self.assertTrue(eligible_ids.issubset(self.ids(database)))
        database.execute(remove_trigger)

        with ThreadPoolExecutor(max_workers=2) as pool:
            both = [
                pool.submit(self.call, {**request, "apply": True}) for _ in range(2)
            ]
            self.assertEqual(
                sum(result.result(timeout=25)["moved"] for result in both), 3
            )
        self.assertEqual(self.ids(database, archived=True), eligible_ids)
        self.assertTrue(
            {
                unrelated.id,
                pending.id,
                recoverable.id,
                first_latest.id,
                leased.id,
                cancelled.id,
            }.issubset(self.ids(database))
        )
        self.assertEqual(store.get_outbox(owner.tenant_id, first.id), first)
        self.assertEqual(
            store.get_job_delivery(owner.tenant_id, first.job_id), first_latest
        )
        with self.assertRaises(PermissionError):
            store.get_outbox(peer.tenant_id, first.id)
        with self.assertRaises(ValueError):
            store.save_outbox(first)
        with self.assertRaises(ValueError):
            store.save_outbox(replace(first, id="would-reuse-archived-attempt"))
        self.assertEqual(
            self.call({**request, "apply": True}),
            {"passed": True, "selected": 0, "moved": 0},
        )

    def seed(
        self,
        service,
        store,
        principal,
        source_id,
        key,
        prior_status=DispatchStatus.DELIVERED,
        *,
        terminal=JobStatus.SUCCEEDED,
    ):
        version, job_id = service.ingest_file(
            principal,
            source_id=source_id,
            document_key=key,
            name=key + ".txt",
            content=b"Existing fixture files stay in the data platform.",
            content_type="text/plain",
        )
        job = store.get_job(principal.tenant_id, job_id)
        first = OutboxMessage(
            id="archive-" + job.id,
            tenant_id=principal.tenant_id,
            job_id=job.id,
            version_id=version.id,
            operation=job.operation,
            job_attempt=0,
            status=prior_status,
            delivery_attempts=1 if prior_status is DispatchStatus.DELIVERED else 0,
            available_at=OLD,
            created_at=OLD,
            delivered_at=OLD if prior_status is DispatchStatus.DELIVERED else None,
        )
        store.save_outbox(first)
        store.save_job(replace(job, attempt=1))
        later = replace(
            first,
            id="latest-" + job.id,
            job_attempt=1,
            status=DispatchStatus.DELIVERED,
            delivered_at=OLD,
            delivery_attempts=1,
        )
        store.save_outbox(later)
        store.save_job(replace(job, status=terminal, attempt=1))
        return first, later

    def ids(self, database, *, archived=False):
        table = "processing_outbox_archive" if archived else "processing_outbox"
        return {row["id"] for row in database.fetch_all(f"SELECT id FROM {table}")}

    def call(self, request, *, succeeds=True):
        result = subprocess.run(
            [sys.executable, "-B", str(CLI)],
            input=json.dumps(request) + "\n",
            text=True,
            encoding="utf-8",
            capture_output=True,
            timeout=20,
            check=False,
        )
        status = json.loads(result.stdout)
        self.assertEqual(result.returncode, 0 if succeeds else 1, status)
        self.assertIs(status["passed"], succeeds)
        if request.get("database_url"):
            self.assertNotIn(request["database_url"], result.stdout)
        return status
