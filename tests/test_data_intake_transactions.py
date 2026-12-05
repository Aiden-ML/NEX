"""Check atomic intake, rollback and allocation against real SQLite connections."""

import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from agentic_rag.contracts import Principal
from agentic_rag.data_platform.contracts import DocumentStatus, JobStatus, SourceKind
from agentic_rag.data_platform.processing import InMemoryIndexPublisher
from agentic_rag.data_platform.service import DataPlatformService
from agentic_rag.data_platform.store import InMemoryDataPlatformStore
from agentic_rag.persistence.sqlite import SQLiteDatabase, SQLiteDataPlatformStore


class IntakeTransactionTests(unittest.TestCase):
    def test_nested_intake_and_rebuild_are_rejected_before_dispatch(self):
        db = SQLiteDatabase(":memory:")
        try:
            store = SQLiteDataPlatformStore(db)
            service = self.service(store)
            owner = Principal("tenant-a", "owner")
            source = service.register_source(owner, name="source", kind=SourceKind.FILE)
            first, _ = self.ingest(service, source.id)
            with patch.object(service, "_dispatch") as dispatch:
                for operation in (
                    lambda: self.ingest(service, source.id),
                    lambda: service.rebuild_document(owner, first.id),
                ):
                    with (
                        store.document_transaction(owner.tenant_id, first.document_key),
                        self.assertRaisesRegex(ValueError, "outermost"),
                    ):
                        operation()
                dispatch.assert_not_called()
            self.assertEqual(
                len(store.list_versions(owner.tenant_id, first.document_key)), 1
            )
            self.assertEqual(
                db.fetch_one("SELECT COUNT(*) AS total FROM processing_jobs")["total"],
                1,
            )
        finally:
            db.close()

    def service(self, store):
        return DataPlatformService(store, InMemoryIndexPublisher())

    def ingest(self, service, source_id, *, tenant="tenant-a", text="original"):
        return service.ingest_text(
            Principal(tenant, "owner"),
            source_id=source_id,
            document_key="shared-document",
            name="record.txt",
            text=text,
        )

    def test_two_sqlite_connections_allocate_ingest_and_rebuild_without_loss(self):
        with TemporaryDirectory() as directory:
            dbs = [SQLiteDatabase(Path(directory) / "shared.db") for _ in range(2)]
            try:
                stores = [SQLiteDataPlatformStore(db) for db in dbs]
                services = [self.service(store) for store in stores]
                owner = Principal("tenant-a", "owner")
                source = services[0].register_source(
                    owner, name="shared", kind=SourceKind.FILE
                )
                first, _ = self.ingest(services[0], source.id)

                def allocate(index):
                    service = services[index % 2]
                    if index % 3 == 0:
                        return service.rebuild_document(owner, first.id)
                    return self.ingest(service, source.id, text=f"version {index}")

                with ThreadPoolExecutor(max_workers=8) as pool:
                    created = list(pool.map(allocate, range(24)))
                versions = stores[0].list_versions(owner.tenant_id, "shared-document")
                self.assertEqual(
                    [version.version for version in versions], list(range(1, 26))
                )
                self.assertEqual(len({version.id for version in versions}), 25)
                self.assertEqual(
                    {version.id for version, _ in created},
                    {version.id for version in versions if version.id != first.id},
                )
                self.assertEqual(
                    dbs[0].fetch_one("SELECT COUNT(*) AS total FROM processing_jobs")[
                        "total"
                    ],
                    25,
                )
                self.assertEqual(
                    dbs[0].fetch_one("SELECT COUNT(*) AS total FROM lineage_events")[
                        "total"
                    ],
                    25,
                )
                for version in versions:
                    stores[1].get_raw_object(owner.tenant_id, version.raw_object_id)
            finally:
                for db in dbs:
                    db.close()

    def test_all_intake_records_rollback_on_each_persistence_failure(self):
        for memory in (False, True):
            for failing_method in (
                "save_raw_object",
                "save_version",
                "save_job",
                "save_lineage",
            ):
                with self.subTest(memory=memory, failure=failing_method):
                    db = SQLiteDatabase(":memory:") if not memory else None
                    store = (
                        SQLiteDataPlatformStore(db)
                        if db
                        else InMemoryDataPlatformStore()
                    )
                    service = self.service(store)
                    owner = Principal("tenant-a", "owner")
                    source = service.register_source(
                        owner, name="source", kind=SourceKind.FILE
                    )
                    original = getattr(store, failing_method)

                    def fail_after_save(record, original=original):
                        original(record)
                        raise RuntimeError("injected storage failure")

                    try:
                        with (
                            patch.object(
                                store, failing_method, side_effect=fail_after_save
                            ),
                            self.assertRaisesRegex(RuntimeError, "injected"),
                        ):
                            self.ingest(service, source.id)
                        self.assertEqual(
                            store.list_versions(owner.tenant_id, "shared-document"), []
                        )
                        if db:
                            for table in (
                                "raw_objects",
                                "document_versions",
                                "processing_jobs",
                                "lineage_events",
                            ):
                                self.assertEqual(
                                    db.fetch_one(
                                        f"SELECT COUNT(*) AS total FROM {table}"
                                    )["total"],
                                    0,
                                )
                        else:
                            self.assertTrue(
                                all(
                                    not table
                                    for table in (
                                        store.raw_objects,
                                        store.versions,
                                        store.jobs,
                                        store.lineage,
                                    )
                                )
                            )
                        version, job_id = self.ingest(service, source.id)
                        self.assertEqual(version.version, 1)
                        self.assertEqual(
                            store.get_job(owner.tenant_id, job_id).status,
                            JobStatus.QUEUED,
                        )
                    finally:
                        if db:
                            db.close()

    def test_rebuild_rolls_back_and_revision_conflicts_never_replace_original(self):
        db = SQLiteDatabase(":memory:")
        try:
            store = SQLiteDataPlatformStore(db)
            service = self.service(store)
            owner = Principal("tenant-a", "owner")
            source = service.register_source(owner, name="source", kind=SourceKind.FILE)
            first, job = self.ingest(service, source.id)
            with self.assertRaises(sqlite3.IntegrityError):
                store.save_version(replace(first, id="colliding-id"))
            self.assertEqual(store.get_version(owner.tenant_id, first.id), first)
            with self.assertRaisesRegex(ValueError, "identity"):
                store.save_version(replace(first, tenant_id="other"))
            with (
                patch.object(
                    store, "save_lineage", side_effect=RuntimeError("failure")
                ),
                self.assertRaises(RuntimeError),
            ):
                service.rebuild_document(owner, first.id)
            self.assertEqual(
                len(store.list_versions(owner.tenant_id, first.document_key)), 1
            )
            self.assertEqual(
                db.fetch_one("SELECT COUNT(*) AS total FROM processing_jobs")["total"],
                1,
            )
            service.process_document(owner, first.id, job)
            self.assertEqual(
                store.get_version(owner.tenant_id, first.id).status,
                DocumentStatus.PUBLISHED,
            )
            store.save_version(replace(first, id="historical-gap", version=7))
            latest, _ = self.ingest(service, source.id)
            self.assertEqual(latest.version, 8)
            other = service.register_source(
                Principal("other", "owner"), name="source", kind=SourceKind.FILE
            )
            other_version, _ = self.ingest(service, other.id, tenant="other")
            self.assertEqual(other_version.version, 1)
        finally:
            db.close()

    def test_dispatch_happens_after_commit_and_failure_retains_pending_intent(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "data.db"
            writer, reader = SQLiteDatabase(path), SQLiteDatabase(path)
            store, observer = (
                SQLiteDataPlatformStore(writer),
                SQLiteDataPlatformStore(reader),
            )

            class Queue:
                def enqueue(queue, task):
                    observer.get_job(task.tenant_id, task.job_id)
                    observer.get_version(task.tenant_id, task.version_id)
                    raise RuntimeError("queue unavailable")

            try:
                service = DataPlatformService(
                    store, InMemoryIndexPublisher(), queue=Queue()
                )
                source = service.register_source(
                    Principal("tenant-a", "owner"), name="source", kind=SourceKind.FILE
                )
                self.ingest(service, source.id)
                self.assertEqual(
                    len(store.list_versions("tenant-a", "shared-document")), 1
                )
                self.assertEqual(
                    reader.fetch_one("SELECT status FROM processing_jobs")["status"],
                    "queued",
                )
                pending = reader.fetch_one("SELECT * FROM processing_outbox")
                self.assertEqual(pending["status"], "pending")
                self.assertEqual(pending["delivery_attempts"], 1)
            finally:
                writer.close()
                reader.close()

    def test_nested_sqlite_transaction_rolls_back_only_inner_savepoint(self):
        db = SQLiteDatabase(":memory:")
        try:
            store = SQLiteDataPlatformStore(db)
            service = self.service(store)
            owner = Principal("tenant-a", "owner")
            with store.document_transaction(owner.tenant_id, "outer"):
                source = service.register_source(
                    owner, name="preserved", kind=SourceKind.FILE
                )
                with (
                    self.assertRaises(RuntimeError),
                    store.document_transaction(owner.tenant_id, "inner"),
                ):
                    service.register_source(
                        owner, name="rolled back", kind=SourceKind.FILE
                    )
                    raise RuntimeError("abort nested")
            self.assertEqual(
                [item.id for item in service.list_sources(owner)], [source.id]
            )
        finally:
            db.close()
