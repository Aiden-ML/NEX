"""Real SQLite transactions around a controllable external-byte port, without S3 claims."""

import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

from agentic_rag.contracts import Principal
from agentic_rag.data_platform.access_contracts import AccessRole
from agentic_rag.data_platform.contracts import (
    DocumentStatus,
    JobStatus,
    SourceKind,
    utc_now,
)
from agentic_rag.data_platform.object_storage import (
    InMemoryObjectStore,
    ObjectIntegrityError,
    ObjectNotFoundError,
    ObjectStoreError,
)
from agentic_rag.data_platform.original_contracts import OriginalStatus
from agentic_rag.data_platform.originals import OriginalUploadError
from agentic_rag.data_platform.processing import InMemoryIndexPublisher
from agentic_rag.data_platform.service import DataPlatformService
from agentic_rag.persistence.sqlite import SQLiteDatabase, SQLiteDataPlatformStore


class RecordingOriginalStore(InMemoryObjectStore):
    """Keep actual bytes outside SQL and expose transport crash boundaries."""

    def __init__(self):
        super().__init__(store_id="remote-test")
        self.puts, self.reads, self.deletes = [], [], []
        self.interrupt_before_put = False
        self.fail_after_put = False
        self.fail_delete = False
        self.after_put = None
        self.assert_outside_sql = lambda: None

    def put(self, tenant_id, object_id, content, content_type):
        self.assert_outside_sql()
        self.puts.append(object_id)
        if self.interrupt_before_put:
            raise KeyboardInterrupt()
        reference = super().put(tenant_id, object_id, content, content_type)
        if self.after_put:
            self.after_put()
        if self.fail_after_put:
            raise ObjectStoreError("provider-private-body")
        return reference

    def read(self, tenant_id, object_id, **options):
        self.assert_outside_sql()
        self.reads.append(object_id)
        return super().read(tenant_id, object_id, **options)

    def delete(self, tenant_id, object_id):
        self.assert_outside_sql()
        self.deletes.append(object_id)
        if self.fail_delete:
            raise ObjectStoreError("provider-private-body")
        super().delete(tenant_id, object_id)


class RemoteOriginalTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        path = Path(self.temporary.name) / "originals.db"
        self.databases = [SQLiteDatabase(path) for _ in range(2)]
        for database in self.databases:
            self.addCleanup(database.close)
        self.stores = [SQLiteDataPlatformStore(database) for database in self.databases]
        self.backend = RecordingOriginalStore()
        self.publisher = InMemoryIndexPublisher()
        self.services = [
            DataPlatformService(store, self.publisher, original_store=self.backend)
            for store in self.stores
        ]
        self.owner = Principal("tenant", "owner")
        self.source = self.services[0].register_source(
            self.owner, name="Remote originals", kind=SourceKind.FILE
        )
        self.body = b"Synthetic original stored outside the catalog."
        self.backend.assert_outside_sql = lambda: self.assertFalse(
            self.databases[0].connection.in_transaction
        )

    def ingest(self, *, principal=None, service=None, key="fixture"):
        return (service or self.services[0]).ingest_file(
            principal or self.owner,
            source_id=self.source.id,
            document_key=key,
            name="fixture.txt",
            content=self.body,
            content_type="text/plain",
        )

    def upload(self):
        row = self.databases[1].fetch_one("SELECT raw_object_id FROM original_uploads")
        return self.stores[1].get_original_upload("tenant", row["raw_object_id"])

    def assert_no_catalog(self):
        for table in (
            "raw_objects",
            "document_versions",
            "processing_jobs",
            "lineage_events",
        ):
            self.assertEqual(
                self.databases[1].fetch_one(f"SELECT COUNT(*) AS total FROM {table}")[
                    "total"
                ],
                0,
            )

    def test_remote_intake_materializes_processes_and_rebuilds_without_duplicate_put(
        self,
    ):
        version, job = self.ingest()
        raw = self.stores[1].get_raw_object("tenant", version.raw_object_id)
        self.assertEqual(raw.content, b"")
        self.assertEqual(self.upload().status, OriginalStatus.COMMITTED)
        self.assertEqual(
            self.services[1].originals.resolve("tenant", raw.id).content, self.body
        )
        self.assertEqual(
            self.services[1].process_document(self.owner, version.id, job).status,
            DocumentStatus.PUBLISHED,
        )
        rebuilt, retry = self.services[1].rebuild_document(self.owner, version.id)
        self.services[1].process_document(self.owner, rebuilt.id, retry)
        self.assertEqual(self.backend.puts, [raw.id])
        self.assertEqual(rebuilt.raw_object_id, raw.id)
        self.assertEqual(
            self.services[0]
            .get_lineage(self.owner, version.id)[0]
            .metadata["original"]["sha256"],
            raw.sha256,
        )

    def test_delete_retains_referenced_original_and_collector_never_touches_it(self):
        version, job = self.ingest()
        self.services[0].process_document(self.owner, version.id, job)
        self.services[0].delete_version(self.owner, version.id)
        self.assertEqual(
            self.services[1].originals.collect(now=utc_now() + timedelta(days=2)), 0
        )
        self.assertEqual(
            self.services[1].originals.resolve("tenant", version.raw_object_id).content,
            self.body,
        )
        self.assertEqual(self.backend.deletes, [])
        self.assertEqual(self.upload().status, OriginalStatus.COMMITTED)

    def test_real_sql_error_rolls_back_catalog_but_leaves_tracked_orphan(self):
        original = self.stores[0].save_lineage

        def fail_after_write(event):
            original(event)
            self.databases[0].execute(
                "INSERT INTO raw_objects SELECT * FROM raw_objects WHERE id = ?",
                (event.output_ids[0],),
            )

        with (
            patch.object(self.stores[0], "save_lineage", side_effect=fail_after_write),
            self.assertRaises(sqlite3.IntegrityError),
        ):
            self.ingest()
        self.assert_no_catalog()
        upload = self.upload()
        self.assertEqual(upload.status, OriginalStatus.PENDING)
        self.assertEqual(
            self.services[1].originals.collect(now=utc_now() + timedelta(hours=2)), 1
        )
        retired = self.upload()
        self.assertEqual(retired.status, OriginalStatus.RETIRED)
        self.assertIsNotNone(retired.cleaned_at)
        with self.assertRaises(ObjectNotFoundError):
            self.backend.read(
                "tenant",
                upload.raw_object_id,
                max_bytes=upload.size_bytes,
                expected_sha256=upload.sha256,
            )

    def test_interrupt_before_put_and_after_put_before_commit_are_recoverable_orphans(
        self,
    ):
        self.backend.interrupt_before_put = True
        with self.assertRaises(KeyboardInterrupt):
            self.ingest()
        self.assert_no_catalog()
        self.assertEqual(
            self.services[1].originals.collect(now=utc_now() + timedelta(hours=2)), 1
        )
        self.assertEqual(self.upload().status, OriginalStatus.RETIRED)

    def test_interrupt_after_put_before_commit_keeps_pending_identity(self):
        with (
            patch.object(
                self.services[0], "_save_intake", side_effect=KeyboardInterrupt
            ),
            self.assertRaises(KeyboardInterrupt),
        ):
            self.ingest()
        upload = self.upload()
        self.assert_no_catalog()
        self.assertEqual(
            self.backend.read(
                "tenant",
                upload.raw_object_id,
                max_bytes=upload.size_bytes,
                expected_sha256=upload.sha256,
            ),
            self.body,
        )
        self.assertEqual(
            self.services[1].originals.collect(now=utc_now() + timedelta(hours=2)), 1
        )

    def test_uncertain_put_returns_safe_id_and_no_accepted_catalog(self):
        self.backend.fail_after_put = True
        with self.assertRaises(OriginalUploadError) as caught:
            self.ingest()
        self.assertEqual(caught.exception.upload_id, self.upload().raw_object_id)
        self.assertNotIn("private", str(caught.exception))
        self.assert_no_catalog()
        self.assertEqual(self.upload().status, OriginalStatus.PENDING)
        self.assertNotIn("private", self.upload().last_error)

    def test_retired_reservations_recheck_and_delete_a_late_write(self):
        self.backend.fail_after_put = True
        with self.assertRaises(OriginalUploadError):
            self.ingest()
        upload = self.upload()
        now = utc_now() + timedelta(hours=2)
        self.assertEqual(self.services[1].originals.collect(now=now), 1)
        self.backend.fail_after_put = False
        self.backend.put("tenant", upload.raw_object_id, self.body, "text/plain")
        self.assertEqual(
            self.services[1].originals.collect(now=now + timedelta(seconds=1)), 0
        )
        self.assertEqual(
            self.services[1].originals.collect(now=now + timedelta(days=2)), 1
        )
        self.assertEqual(self.upload().cleanup_attempts, 2)
        with self.assertRaises(ObjectNotFoundError):
            self.backend.read(
                "tenant",
                upload.raw_object_id,
                max_bytes=upload.size_bytes,
                expected_sha256=upload.sha256,
            )

    def test_cleanup_failure_stays_retired_and_retries_after_backoff(self):
        self.backend.fail_after_put = True
        with self.assertRaises(OriginalUploadError):
            self.ingest()
        self.backend.fail_delete = True
        now = utc_now() + timedelta(hours=2)
        self.assertEqual(self.services[1].originals.collect(now=now), 0)
        self.assertEqual(self.upload().status, OriginalStatus.RETIRED)
        self.assertEqual(self.upload().cleanup_attempts, 1)
        self.assertNotIn("private", self.upload().last_error)
        self.backend.fail_delete = False
        self.assertEqual(
            self.services[1].originals.collect(now=now + timedelta(seconds=61)), 1
        )

    def test_revoke_during_put_is_rechecked_before_catalog_commit(self):
        peer = Principal("tenant", "editor")
        self.services[0].access.grant(
            self.owner, self.source, peer.user_id, AccessRole.EDITOR
        )
        self.backend.after_put = lambda: self.services[0].access.revoke(
            self.owner, self.source, peer.user_id
        )
        with self.assertRaises(PermissionError):
            self.ingest(principal=peer)
        self.assert_no_catalog()
        self.assertEqual(self.upload().status, OriginalStatus.PENDING)

    def test_upload_state_is_manager_only_and_backend_mismatch_is_fail_closed(self):
        version, _ = self.ingest()
        peer = Principal("tenant", "reader")
        self.services[0].access.grant(
            self.owner, self.source, peer.user_id, AccessRole.READER
        )
        with self.assertRaises(PermissionError):
            self.services[0].get_original_upload(peer, version.raw_object_id)
        with self.assertRaises(KeyError):
            self.services[0].get_original_upload(
                Principal("other", "owner"), version.raw_object_id
            )
        missing = DataPlatformService(self.stores[1], self.publisher)
        with self.assertRaises(ObjectStoreError):
            missing.originals.resolve("tenant", version.raw_object_id)
        wrong = DataPlatformService(
            self.stores[1],
            self.publisher,
            original_store=InMemoryObjectStore(
                store_id="remote-test", prefix="changed-prefix"
            ),
        )
        with self.assertRaises(ObjectStoreError):
            wrong.originals.resolve("tenant", version.raw_object_id)

    def test_inline_legacy_originals_remain_readable_with_remote_enabled(self):
        inline = DataPlatformService(self.stores[0], self.publisher)
        version, _ = self.ingest(service=inline)
        self.assertEqual(
            self.services[1].originals.resolve("tenant", version.raw_object_id).content,
            self.body,
        )
        self.assertIsNone(
            self.stores[1].get_original_upload("tenant", version.raw_object_id)
        )
        self.assertEqual(self.backend.puts, [])

    def test_corruption_and_nested_remote_intake_reject_before_publication(self):
        with (
            self.stores[0].document_transaction("tenant", "fixture"),
            self.assertRaises(ValueError),
        ):
            self.ingest()
        self.assertEqual(self.backend.puts, [])
        self.assert_no_catalog()
        version, job = self.ingest()
        self.backend._objects[self.backend.key_for("tenant", version.raw_object_id)] = (
            b"corrupt"
        )
        with self.assertRaises(ObjectIntegrityError):
            self.services[0].process_document(self.owner, version.id, job)
        self.assertEqual(
            self.services[0].get_job(self.owner, job).status, JobStatus.FAILED
        )
        self.assertEqual(self.publisher.published, {})

    def test_inflight_put_does_not_hold_sql_transaction_and_blocks_orphan_delete(self):
        uploaded, release, cleanup_started = Event(), Event(), Event()

        def pause_after_put():
            uploaded.set()
            if not release.wait(5):
                raise TimeoutError("Test upload release was not received")

        def collect():
            cleanup_started.set()
            return self.services[1].originals.collect(
                now=utc_now() + timedelta(hours=2)
            )

        self.backend.after_put = pause_after_put
        with ThreadPoolExecutor(max_workers=2) as executor:
            upload_future = executor.submit(self.ingest)
            try:
                self.assertTrue(uploaded.wait(3))
                # A second SQLite connection can commit unrelated writes while
                # the first waits on remote bytes: no long SQL write lock.
                self.services[1].register_source(
                    self.owner, name="Concurrent source", kind=SourceKind.FILE
                )
                cleanup_future = executor.submit(collect)
                self.assertTrue(cleanup_started.wait(3))
                self.assertEqual(self.backend.deletes, [])
            finally:
                release.set()
            version, _ = upload_future.result(timeout=5)
            self.assertEqual(cleanup_future.result(timeout=5), 0)
        self.assertEqual(self.backend.deletes, [])
        self.assertEqual(
            self.services[1].originals.resolve("tenant", version.raw_object_id).content,
            self.body,
        )
