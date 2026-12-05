"""Lease recovery, stale owners and deletion races on real SQLite/file locks."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

from agentic_rag.contracts import Principal
from agentic_rag.data_platform.contracts import (
    DocumentStatus,
    JobStatus,
    SourceKind,
    utc_now,
)
from agentic_rag.data_platform.jobs import JobBusy, JobExhausted, LeaseLost
from agentic_rag.data_platform.parsing import StandardDocumentParser
from agentic_rag.data_platform.processing import InMemoryIndexPublisher
from agentic_rag.data_platform.service import DataPlatformService
from agentic_rag.persistence.sqlite import SQLiteDatabase, SQLiteDataPlatformStore
from agentic_rag.runtime.config import AppSettings


class CountingPublisher(InMemoryIndexPublisher):
    def __init__(self):
        super().__init__()
        self.calls = []
        self.fail_delete = False
        self.entered, self.release = None, None

    def publish(self, tenant_id, version, chunks):
        if self.entered is not None:
            self.entered.set()
            if not self.release.wait(3):
                raise TimeoutError("Test did not release publication")
        chunks = list(chunks)
        self.calls.append([item.id for item in chunks])
        super().publish(tenant_id, version, chunks)

    def delete(self, tenant_id, version):
        if self.fail_delete:
            raise RuntimeError("private-provider-detail")
        super().delete(tenant_id, version)


class PausedParser(StandardDocumentParser):
    def __init__(self, entered, release):
        super().__init__()
        self.entered, self.release = entered, release

    def parse(self, raw):
        self.entered.set()
        if not self.release.wait(3):
            raise TimeoutError("Test did not release parser")
        return super().parse(raw)


class DocumentLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        path = Path(self.directory.name) / "lifecycle.db"
        self.dbs = [SQLiteDatabase(path), SQLiteDatabase(path)]
        self.stores = [SQLiteDataPlatformStore(db) for db in self.dbs]
        self.publisher = CountingPublisher()
        self.services = [
            DataPlatformService(store, self.publisher) for store in self.stores
        ]
        self.owner = Principal("tenant-a", "owner")
        source = self.services[0].register_source(
            self.owner, name="Source", kind=SourceKind.FILE
        )
        self.version, self.job = self.services[0].ingest_text(
            self.owner,
            source_id=source.id,
            document_key="document",
            name="record.txt",
            text="Original document for lifecycle tests and index publication.",
        )

    def tearDown(self):
        for db in self.dbs:
            db.close()
        self.directory.cleanup()

    def claim(self, *, expired=False):
        service, store = self.services[0], self.stores[0]
        with (
            store.document_guard(self.owner.tenant_id, self.version.document_key),
            store.document_transaction(self.owner.tenant_id, self.version.document_key),
        ):
            return service._jobs.claim(
                self.owner.tenant_id,
                self.job,
                seconds=120,
                now=utc_now() - timedelta(seconds=121) if expired else None,
            )

    def test_expired_crashed_execution_recovers_and_terminal_duplicate_is_noop(self):
        self.claim(expired=True)
        result = self.services[1].process_document(
            self.owner, self.version.id, self.job
        )
        self.assertEqual(result.status, DocumentStatus.PUBLISHED)
        self.assertEqual(self.services[1].get_job(self.owner, self.job).attempt, 1)
        self.assertIsNone(self.stores[1].get_lease(self.owner.tenant_id, self.job))
        again = self.services[0].process_document(self.owner, self.version.id, self.job)
        self.assertEqual(result, again)
        self.assertEqual(len(self.publisher.calls), 1)

    def test_active_owner_is_not_reclaimed_and_exhausted_expiry_is_durable(self):
        self.claim()
        with self.assertRaises(JobBusy):
            self.services[1].process_document(self.owner, self.version.id, self.job)
        lease = self.stores[0].get_lease(self.owner.tenant_id, self.job)
        self.stores[0].save_lease(
            replace(lease, expires_at=utc_now() - timedelta(seconds=1))
        )
        job = self.services[0].get_job(self.owner, self.job)
        self.stores[0].save_job(replace(job, attempt=job.max_attempts))
        with self.assertRaises(JobExhausted):
            self.services[1].process_document(self.owner, self.version.id, self.job)
        self.assertEqual(
            self.services[1].get_job(self.owner, self.job).status, JobStatus.FAILED
        )
        self.assertIsNone(self.stores[1].get_lease(self.owner.tenant_id, self.job))
        self.assertEqual(self.publisher.calls, [])

    def test_stale_parser_cannot_overwrite_new_owner_success(self):
        entered, release = Event(), Event()
        self.services[0]._lifecycle.parser = PausedParser(entered, release)
        with ThreadPoolExecutor(max_workers=1) as pool:
            old = pool.submit(
                self.services[0].process_document, self.owner, self.version.id, self.job
            )
            try:
                self.assertTrue(entered.wait(2))
                lease = self.stores[1].get_lease(self.owner.tenant_id, self.job)
                self.stores[1].save_lease(
                    replace(lease, expires_at=utc_now() - timedelta(seconds=1))
                )
                self.services[1].process_document(self.owner, self.version.id, self.job)
            finally:
                release.set()
            with self.assertRaises(LeaseLost):
                old.result(timeout=2)
        self.assertEqual(len(self.publisher.calls), 1)
        self.assertEqual(
            self.services[0].get_job(self.owner, self.job).status, JobStatus.SUCCEEDED
        )

    def test_deleted_queued_and_parsing_jobs_never_republish(self):
        entered, release = Event(), Event()
        self.services[0]._lifecycle.parser = PausedParser(entered, release)
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(
                self.services[0].process_document, self.owner, self.version.id, self.job
            )
            try:
                self.assertTrue(entered.wait(2))
                self.services[1].delete_version(self.owner, self.version.id)
            finally:
                release.set()
            self.assertEqual(pending.result(timeout=2).status, DocumentStatus.DELETED)
        self.assertEqual(
            self.services[0].get_job(self.owner, self.job).status, JobStatus.CANCELLED
        )
        self.assertEqual(
            self.services[1]
            .process_document(self.owner, self.version.id, self.job)
            .status,
            DocumentStatus.DELETED,
        )
        self.assertEqual(self.publisher.calls, [])
        self.assertEqual(
            self.stores[0].list_chunks(self.owner.tenant_id, self.version.id), []
        )

    def test_delete_waits_for_publication_and_removes_its_result(self):
        entered, release, delete_started, deleted = Event(), Event(), Event(), Event()
        self.publisher.entered, self.publisher.release = entered, release

        def delete():
            delete_started.set()
            self.services[1].delete_version(self.owner, self.version.id)
            deleted.set()

        with ThreadPoolExecutor(max_workers=2) as pool:
            publication = pool.submit(
                self.services[0].process_document, self.owner, self.version.id, self.job
            )
            self.assertTrue(entered.wait(2))
            deletion = pool.submit(delete)
            try:
                self.assertTrue(delete_started.wait(2))
                self.assertFalse(deleted.wait(0.05))
            finally:
                release.set()
            publication.result(timeout=3)
            deletion.result(timeout=3)
        self.assertEqual(
            self.services[0].get_version(self.owner, self.version.id).status,
            DocumentStatus.DELETED,
        )
        self.assertNotIn(self.version.id, self.publisher.published)

    def test_failed_delete_retains_tombstone_and_can_retry_cleanup(self):
        self.services[0].process_document(self.owner, self.version.id, self.job)
        self.publisher.fail_delete = True
        with self.assertRaises(RuntimeError):
            self.services[1].delete_version(self.owner, self.version.id)
        self.assertEqual(
            self.services[0].get_version(self.owner, self.version.id).status,
            DocumentStatus.DELETED,
        )
        delete_id = self.dbs[0].fetch_one(
            "SELECT id FROM processing_jobs WHERE operation = ?", ("delete_document",)
        )["id"]
        self.assertEqual(
            self.services[0].get_job(self.owner, delete_id).status, JobStatus.FAILED
        )
        self.assertNotIn(
            "private", self.services[0].get_job(self.owner, delete_id).error
        )
        self.services[0].retry_job(self.owner, delete_id)
        self.publisher.fail_delete = False
        self.services[0].delete_version(self.owner, self.version.id, delete_id)
        self.assertNotIn(self.version.id, self.publisher.published)
        self.assertEqual(
            self.services[0].get_job(self.owner, delete_id).status, JobStatus.SUCCEEDED
        )
        self.stores[0].get_raw_object(self.owner.tenant_id, self.version.raw_object_id)

    def test_post_publish_failure_retries_without_duplicate_chunks(self):
        original = self.stores[0].save_version

        def fail_completed(version):
            if version.status == DocumentStatus.PUBLISHED:
                raise RuntimeError("simulated crash boundary")
            original(version)

        with (
            patch.object(self.stores[0], "save_version", side_effect=fail_completed),
            self.assertRaises(RuntimeError),
        ):
            self.services[0].process_document(self.owner, self.version.id, self.job)
        self.assertEqual(
            self.stores[1].list_chunks(self.owner.tenant_id, self.version.id), []
        )
        self.services[1].retry_job(self.owner, self.job)
        self.services[1].process_document(self.owner, self.version.id, self.job)
        self.assertEqual(self.publisher.calls[0], self.publisher.calls[1])
        chunks = self.stores[0].list_chunks(self.owner.tenant_id, self.version.id)
        self.assertEqual(len(chunks), len(self.publisher.calls[0]))

    def test_wrong_delete_job_and_invalid_lease_limits_reject(self):
        with self.assertRaises(ValueError):
            self.services[0].delete_version(self.owner, self.version.id, self.job)
        self.assertEqual(
            self.services[0].get_version(self.owner, self.version.id).status,
            DocumentStatus.DRAFT,
        )
        for seconds in (0, -1, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                AppSettings(processing_lease_seconds=seconds).validate()
