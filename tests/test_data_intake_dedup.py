"""Exercise opt-in intake reuse, ACL and atomicity on memory and real SQLite."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier, Event
from unittest.mock import Mock, patch

from agentic_rag.contracts import Principal
from agentic_rag.data_platform.access_contracts import AccessRole
from agentic_rag.data_platform.contracts import (
    DocumentStatus,
    JobStatus,
    LineageEvent,
    SourceKind,
    new_id,
)
from agentic_rag.data_platform.object_storage import InMemoryObjectStore
from agentic_rag.data_platform.original_contracts import OriginalStatus
from agentic_rag.data_platform.processing import InMemoryIndexPublisher
from agentic_rag.data_platform.service import DataPlatformService
from agentic_rag.data_platform.store import InMemoryDataPlatformStore
from agentic_rag.persistence.sqlite import SQLiteDatabase, SQLiteDataPlatformStore


class DedupChecks:
    """Run identical intake contracts on both storage implementations."""

    def setUp(self):
        self.owner = Principal("tenant", "owner")
        self.peer = Principal("tenant", "peer")
        self.publisher = InMemoryIndexPublisher()
        self.queue = Mock()
        self.queue.enqueue.return_value = "message-1"
        self.service = DataPlatformService(self.store, self.publisher, queue=self.queue)
        self.source = self.service.register_source(
            self.owner, name="fixture", kind=SourceKind.FILE
        )

    def ingest(self, *, principal=None, service=None, **overrides):
        options = {
            "source_id": self.source.id,
            "document_key": "fixture",
            "name": "fixture.txt",
            "text": "Synthetic original content for intake deduplication.",
            "deduplicate": True,
            **overrides,
        }
        return (service or self.service).ingest_text(principal or self.owner, **options)

    def counts(self):
        if isinstance(self.store, InMemoryDataPlatformStore):
            return tuple(
                len(table)
                for table in (
                    self.store.raw_objects,
                    self.store.versions,
                    self.store.jobs,
                    self.store.lineage,
                    self.store.outbox,
                    self.store.original_uploads,
                    self.store.resource_policies,
                    self.store.access_events,
                )
            )
        return tuple(
            self.database.fetch_one(f"SELECT COUNT(*) AS total FROM {table}")["total"]
            for table in (
                "raw_objects",
                "document_versions",
                "processing_jobs",
                "lineage_events",
                "processing_outbox",
                "original_uploads",
                "resource_policies",
                "resource_access_events",
            )
        )

    def test_default_and_explicit_false_always_create_new_revisions(self):
        first = self.ingest(deduplicate=False)
        second = self.service.ingest_text(
            self.owner,
            source_id=self.source.id,
            document_key="fixture",
            name="fixture.txt",
            text="Synthetic original content for intake deduplication.",
        )
        self.assertEqual([first[0].version, second[0].version], [1, 2])
        self.assertNotEqual(first[0].raw_object_id, second[0].raw_object_id)
        self.assertNotEqual(first[1], second[1])
        self.assertEqual(self.ingest(), second)

    def test_intake_and_rebuild_do_not_load_full_revision_history(self):
        first, _ = self.ingest()
        latest, _ = self.ingest(text="A newer synthetic revision.")
        remote = DataPlatformService(
            self.store, self.publisher, original_store=InMemoryObjectStore()
        )
        with patch.object(self.store, "list_versions", side_effect=AssertionError):
            self.assertEqual(self.ingest(text="A newer synthetic revision.")[0], latest)
            rebuilt, _ = self.service.rebuild_document(self.owner, first.id)
            uploaded, _ = self.ingest(service=remote, text="A remote revision.")
            self.assertEqual(
                self.ingest(service=remote, text="A remote revision.")[0], uploaded
            )
        self.assertEqual((rebuilt.version, uploaded.version), (3, 4))

    def test_duplicate_has_no_persistence_dispatch_parse_or_raw_read_side_effects(self):
        first = self.ingest()
        before = self.counts()
        self.queue.reset_mock()
        with (
            patch.object(self.service._parser, "parse", side_effect=AssertionError),
            patch.object(self.service.originals, "resolve", side_effect=AssertionError),
            patch.object(self.store, "save_raw_object", side_effect=AssertionError),
            patch.object(self.store, "save_version", side_effect=AssertionError),
            patch.object(self.store, "save_job", side_effect=AssertionError),
            patch.object(self.store, "save_lineage", side_effect=AssertionError),
            patch.object(self.store, "save_outbox", side_effect=AssertionError),
        ):
            self.assertEqual(self.ingest(), first)
        self.assertEqual(self.counts(), before)
        self.queue.enqueue.assert_not_called()

    def test_text_and_file_share_exact_utf8_identity_and_normalized_mime(self):
        first = self.ingest(
            text="精确原文\r\n", content_type="text/plain; charset=UTF-8"
        )
        same = self.service.ingest_file(
            self.owner,
            source_id=self.source.id,
            document_key="fixture",
            name="fixture.txt",
            content="精确原文\r\n".encode(),
            content_type="text/plain",
            deduplicate=True,
        )
        self.assertEqual(same, first)
        changed = self.ingest(text="精确原文\n")
        self.assertEqual(changed[0].version, 2)
        self.assertNotEqual(changed[0].raw_object_id, first[0].raw_object_id)

    def test_every_intake_identity_component_prevents_reuse_when_changed(self):
        for index, changes in enumerate(
            (
                {"name": "renamed.txt"},
                {"content_type": "text/markdown"},
                {"text": "different bytes"},
                {"metadata": {"classification": "private"}},
            )
        ):
            key = f"identity-{index}"
            with self.subTest(changes=changes):
                original, job = self.ingest(document_key=key)
                changed, changed_job = self.ingest(document_key=key, **changes)
                self.assertEqual(changed.version, 2)
                self.assertNotEqual(changed_job, job)
                self.assertNotEqual(changed.raw_object_id, original.raw_object_id)

    def test_metadata_order_is_irrelevant_but_nested_values_types_and_lists_matter(
        self,
    ):
        first = self.ingest(
            metadata={"nested": {"enabled": True, "rank": 1}, "tags": [1, 2]}
        )
        self.assertEqual(
            self.ingest(
                metadata={"tags": [1, 2], "nested": {"rank": 1, "enabled": True}}
            ),
            first,
        )
        for changes in (
            {"nested": {"enabled": 1, "rank": 1}, "tags": [1, 2]},
            {"nested": {"enabled": True, "rank": 1}, "tags": [2, 1]},
        ):
            with self.subTest(metadata=changes):
                changed, _ = self.ingest(metadata=changes)
                self.assertNotEqual(changed.id, first[0].id)

    def test_processed_provenance_does_not_hide_changed_user_metadata(self):
        metadata = {
            "classification": "internal",
            "parsing": {"parser": "user-supplied"},
        }
        version, job = self.ingest(metadata=metadata, deduplicate=False)
        published = self.service.process_document(self.owner, version.id, job)
        self.assertNotEqual(published.metadata["parsing"], metadata["parsing"])
        before = self.counts()
        self.assertEqual(self.ingest(metadata=metadata), (published, job))
        self.assertEqual(self.counts(), before)
        changed, _ = self.ingest(
            metadata={**metadata, "parsing": {"parser": "changed"}}
        )
        self.assertEqual(changed.version, 2)

    def test_rebuild_reuses_latest_revision_and_its_own_initial_job(self):
        first, job = self.ingest(metadata={"category": "policy"})
        self.service.process_document(self.owner, first.id, job)
        rebuilt, rebuilt_job = self.service.rebuild_document(self.owner, first.id)
        self.assertEqual(
            self.ingest(metadata={"category": "policy"}), (rebuilt, rebuilt_job)
        )
        published = self.service.process_document(self.owner, rebuilt.id, rebuilt_job)
        self.assertEqual(
            self.ingest(metadata={"category": "policy"}), (published, rebuilt_job)
        )

    def test_old_matching_content_is_never_returned_when_latest_differs(self):
        first, _ = self.ingest()
        second, _ = self.ingest(text="newest content")
        third, _ = self.ingest()
        self.assertEqual([first.version, second.version, third.version], [1, 2, 3])
        self.assertNotEqual(third.id, first.id)

    def test_deleting_latest_creates_new_revision_even_with_older_live_match(self):
        first, _ = self.ingest()
        latest, _ = self.ingest(deduplicate=False)
        self.service.delete_version(self.owner, latest.id)
        fresh, _ = self.ingest()
        self.assertEqual(fresh.version, 3)
        self.assertNotIn(fresh.id, {first.id, latest.id})
        self.assertNotEqual(fresh.raw_object_id, latest.raw_object_id)
        self.assertEqual(
            self.service.get_version(self.owner, latest.id).status,
            DocumentStatus.DELETED,
        )

    def test_same_bytes_are_not_shared_across_documents_sources_or_tenants(self):
        first, _ = self.ingest()
        second, _ = self.ingest(document_key="second")
        other_source = self.service.register_source(
            self.owner, name="other", kind=SourceKind.FILE
        )
        third, _ = self.ingest(source_id=other_source.id, document_key="third")
        outsider = Principal("other-tenant", "owner")
        foreign_source = self.service.register_source(
            outsider, name="foreign", kind=SourceKind.FILE
        )
        fourth, _ = self.ingest(principal=outsider, source_id=foreign_source.id)
        self.assertEqual(
            len({item.raw_object_id for item in (first, second, third, fourth)}), 4
        )
        with self.assertRaises(ValueError):
            self.ingest(source_id=other_source.id)
        with self.assertRaises(PermissionError):
            self.ingest(principal=outsider)

    def test_matching_content_never_bypasses_source_or_document_editor(self):
        version, _ = self.ingest()
        self.service.access.grant(
            self.owner, self.source, self.peer.user_id, AccessRole.READER
        )
        with self.assertRaises(PermissionError):
            self.ingest(principal=self.peer)
        self.service.access.grant(
            self.owner, self.source, self.peer.user_id, AccessRole.EDITOR
        )
        self.service.access.set_inheritance(self.owner, version, False)
        before = self.counts()
        with self.assertRaises(PermissionError):
            self.ingest(principal=self.peer)
        self.service.access.grant(
            self.owner, version, self.peer.user_id, AccessRole.READER
        )
        with self.assertRaises(PermissionError):
            self.ingest(principal=self.peer)
        self.service.access.grant(
            self.owner, version, self.peer.user_id, AccessRole.EDITOR
        )
        self.assertEqual(self.ingest(principal=self.peer)[0], version)
        self.service.access.revoke(self.owner, self.source, self.peer.user_id)
        with self.assertRaises(PermissionError):
            self.ingest(principal=self.peer)
        self.assertEqual(self.counts()[:6], before[:6])

    def test_permissions_are_rechecked_inside_allocation_transaction(self):
        self.ingest()
        self.service.access.grant(
            self.owner, self.source, self.peer.user_id, AccessRole.EDITOR
        )
        original = self.service._save_intake

        def revoke_before_transaction(*args, **kwargs):
            self.service.access.revoke(self.owner, self.source, self.peer.user_id)
            return original(*args, **kwargs)

        with (
            patch.object(
                self.service, "_save_intake", side_effect=revoke_before_transaction
            ),
            self.assertRaises(PermissionError),
        ):
            self.ingest(principal=self.peer)
        self.assertEqual(len(self.store.list_versions("tenant", "fixture")), 1)

    def test_failed_running_and_cancelled_jobs_are_returned_without_retry(self):
        first = self.ingest()
        for status in (JobStatus.FAILED, JobStatus.RUNNING, JobStatus.CANCELLED):
            with self.subTest(status=status):
                self.store.save_job(
                    replace(self.service.get_job(self.owner, first[1]), status=status)
                )
                before = self.counts()
                self.queue.reset_mock()
                self.assertEqual(self.ingest(), first)
                self.assertEqual(
                    self.service.get_job(self.owner, first[1]).status, status
                )
                self.assertEqual(self.counts(), before)
                self.queue.enqueue.assert_not_called()

    def test_missing_or_wrong_initial_job_never_returns_an_unrelated_job(self):
        first, job_id = self.ingest()
        for operation, resource_id in (
            ("delete_document", first.id),
            ("process_document", "other"),
        ):
            with self.subTest(operation=operation, resource_id=resource_id):
                self.store.save_job(
                    replace(
                        self.service.get_job(self.owner, job_id),
                        operation=operation,
                        resource_id=resource_id,
                    )
                )
                changed, _ = self.ingest()
                self.assertNotEqual(changed.id, first.id)
                # Put the first revision back on top for the next corruption case.
                first, job_id = (
                    changed,
                    self.service.get_lineage(self.owner, changed.id)[0].job_id,
                )
        with patch.object(
            self.store, "get_job", side_effect=KeyError("missing initial job")
        ):
            # No queue: Outbox validation would also need get_job for the new job.
            manual = DataPlatformService(self.store, self.publisher)
            changed, _ = self.ingest(service=manual)
        self.assertNotEqual(changed.id, first.id)

    def test_ambiguous_creation_lineage_prevents_reuse(self):
        first, job = self.ingest()
        self.store.save_lineage(
            LineageEvent(
                new_id("lineage"),
                "tenant",
                job,
                "ingested",
                (self.source.id,),
                (first.id,),
            )
        )
        self.assertEqual(self.ingest()[0].version, 2)

    def test_legacy_published_metadata_without_snapshot_is_not_guessed(self):
        first, job = self.ingest()
        self.service.process_document(self.owner, first.id, job)
        event = self.service.get_lineage(self.owner, first.id)[0]
        self.store.save_lineage(replace(event, metadata={}))
        changed, _ = self.ingest()
        self.assertEqual(changed.version, 2)

    def test_rebuilding_legacy_published_version_does_not_guess_intake_metadata(self):
        first, job = self.ingest()
        published = self.service.process_document(self.owner, first.id, job)
        event = self.service.get_lineage(self.owner, first.id)[0]
        self.store.save_lineage(replace(event, metadata={}))
        rebuilt, _ = self.service.rebuild_document(self.owner, first.id)
        accepted, _ = self.ingest(metadata=dict(published.metadata))
        self.assertEqual(accepted.version, rebuilt.version + 1)

    def test_same_digest_and_length_do_not_match_different_inline_bytes(self):
        first, _ = self.ingest()
        raw = self.store.get_raw_object(self.owner.tenant_id, first.raw_object_id)
        self.store.save_raw_object(replace(raw, content=b"!" * len(raw.content)))
        accepted, _ = self.ingest()
        self.assertEqual(accepted.version, first.version + 1)

    def test_nested_duplicate_is_rejected_before_any_write_or_dispatch(self):
        self.ingest()
        before = self.counts()
        self.queue.reset_mock()
        with (
            self.store.document_transaction("tenant", "fixture"),
            self.assertRaisesRegex(ValueError, "outermost"),
        ):
            self.ingest()
        self.assertEqual(self.counts(), before)
        self.queue.enqueue.assert_not_called()

    def test_creation_rolls_back_then_later_duplicate_reuses_successful_retry(self):
        before = self.counts()
        with (
            patch.object(
                self.store, "save_lineage", side_effect=RuntimeError("injected")
            ),
            self.assertRaisesRegex(RuntimeError, "injected"),
        ):
            self.ingest()
        self.assertEqual(self.counts(), before)
        first = self.ingest()
        self.assertEqual(first[0].version, 1)
        self.assertEqual(self.ingest(), first)

    def test_duplicate_preserves_pending_outbox_without_redis_replay(self):
        self.queue.enqueue.side_effect = ConnectionError("offline")
        with self.assertLogs("agentic_rag.data_platform.outbox", level="WARNING"):
            first = self.ingest()
        before = self.service.get_delivery(self.owner, first[1])
        self.assertEqual(before.status, "pending")
        self.queue.reset_mock()
        self.assertEqual(self.ingest(), first)
        self.assertEqual(self.service.get_delivery(self.owner, first[1]), before)
        self.queue.enqueue.assert_not_called()

    def test_remote_duplicate_has_no_reservation_put_read_or_dispatch(self):
        remote = InMemoryObjectStore()
        service = DataPlatformService(
            self.store, self.publisher, original_store=remote, queue=self.queue
        )
        first = self.ingest(service=service)
        before = self.counts()
        self.queue.reset_mock()
        with (
            patch.object(remote, "put", side_effect=AssertionError("duplicate PUT")),
            patch.object(remote, "read", side_effect=AssertionError("duplicate GET")),
            patch.object(
                self.store,
                "save_original_upload",
                side_effect=AssertionError("duplicate reserve"),
            ),
        ):
            self.assertEqual(self.ingest(service=service), first)
        self.assertEqual(self.counts(), before)
        self.queue.enqueue.assert_not_called()
        with patch.object(remote, "put", wraps=remote.put) as put:
            second = self.ingest(service=service, deduplicate=False)
            self.assertEqual(put.call_count, 1)
            self.assertEqual(second[0].version, first[0].version + 1)

    def test_remote_duplicate_after_processing_and_rebuild_returns_current_job(self):
        remote = InMemoryObjectStore()
        service = DataPlatformService(self.store, self.publisher, original_store=remote)
        first, job = self.ingest(
            service=service, metadata={"classification": "internal"}
        )
        service.process_document(self.owner, first.id, job)
        rebuilt, rebuilt_job = service.rebuild_document(self.owner, first.id)
        with patch.object(remote, "read", side_effect=AssertionError("duplicate GET")):
            self.assertEqual(
                self.ingest(service=service, metadata={"classification": "internal"}),
                (rebuilt, rebuilt_job),
            )

    def test_remote_deleted_latest_and_changed_metadata_create_committed_uploads(self):
        remote = InMemoryObjectStore()
        service = DataPlatformService(self.store, self.publisher, original_store=remote)
        first, _ = self.ingest(service=service)
        service.delete_version(self.owner, first.id)
        with patch.object(remote, "put", wraps=remote.put) as put:
            second, _ = self.ingest(service=service)
            third, _ = self.ingest(
                service=service, metadata={"classification": "restricted"}
            )
            self.assertEqual([second.version, third.version], [2, 3])
            self.assertEqual(put.call_count, 2)
        for version in (first, second, third):
            self.assertEqual(
                self.store.get_original_upload("tenant", version.raw_object_id).status,
                OriginalStatus.COMMITTED,
            )
        self.assertEqual(
            len({version.raw_object_id for version in (first, second, third)}), 3
        )

    def test_remote_configuration_changes_cannot_reuse_old_backend_or_key(self):
        original = DataPlatformService(
            self.store,
            self.publisher,
            original_store=InMemoryObjectStore(store_id="original"),
        )
        for index, backend in enumerate(
            (
                InMemoryObjectStore(store_id="changed"),
                InMemoryObjectStore(store_id="original", prefix="changed-prefix"),
            )
        ):
            with self.subTest(backend=index):
                key = f"config-{index}"
                first, _ = self.ingest(service=original, document_key=key)
                changed = DataPlatformService(
                    self.store, self.publisher, original_store=backend
                )
                with patch.object(
                    backend, "read", side_effect=AssertionError("configuration GET")
                ):
                    second = self.ingest(service=changed, document_key=key)
                    self.assertEqual(second[0].version, first.version + 1)
                    self.assertEqual(
                        self.ingest(service=changed, document_key=key), second
                    )

    def test_remote_invalid_reference_status_identity_digest_or_size_is_not_reused(
        self,
    ):
        remote = InMemoryObjectStore()
        service = DataPlatformService(self.store, self.publisher, original_store=remote)
        read_upload = self.store.get_original_upload
        for index, changes in enumerate(
            (
                {"status": OriginalStatus.PENDING},
                {"status": OriginalStatus.RETIRED},
                {"sha256": "0" * 64},
                {"size_bytes": 1},
                {"object_key": "wrong"},
                {"source_id": "other-source"},
                {"document_key": "other-document"},
            )
        ):
            key = f"invalid-ref-{index}"
            first, _ = self.ingest(service=service, document_key=key)
            invalid = replace(read_upload("tenant", first.raw_object_id), **changes)

            def corrupted(
                tenant_id, raw_id, *, invalid=invalid, original_id=first.raw_object_id
            ):
                return (
                    invalid if raw_id == original_id else read_upload(tenant_id, raw_id)
                )

            with (
                self.subTest(changes=changes),
                patch.object(self.store, "get_original_upload", side_effect=corrupted),
            ):
                second, _ = self.ingest(service=service, document_key=key)
                self.assertEqual(second.version, 2)
                self.assertEqual(
                    read_upload("tenant", second.raw_object_id).status,
                    OriginalStatus.COMMITTED,
                )

    def test_remote_matching_content_still_requires_source_and_document_editor(self):
        remote = InMemoryObjectStore()
        service = DataPlatformService(self.store, self.publisher, original_store=remote)
        first, _ = self.ingest(service=service)
        service.access.grant(
            self.owner, self.source, self.peer.user_id, AccessRole.READER
        )
        before = self.counts()
        with patch.object(remote, "put", side_effect=AssertionError("denied PUT")):
            with self.assertRaises(PermissionError):
                self.ingest(service=service, principal=self.peer)
            service.access.grant(
                self.owner, self.source, self.peer.user_id, AccessRole.EDITOR
            )
            service.access.set_inheritance(self.owner, first, False)
            with self.assertRaises(PermissionError):
                self.ingest(service=service, principal=self.peer)
        self.assertEqual(self.counts()[:6], before[:6])

    def test_remote_can_reuse_readable_inline_original_without_migration_put(self):
        first = self.ingest()
        remote = InMemoryObjectStore()
        service = DataPlatformService(self.store, self.publisher, original_store=remote)
        with patch.object(
            remote, "put", side_effect=AssertionError("unneeded migration")
        ):
            self.assertEqual(self.ingest(service=service), first)

    def test_inline_intake_does_not_reuse_an_unconfigured_remote_original(self):
        remote = DataPlatformService(
            self.store, self.publisher, original_store=InMemoryObjectStore()
        )
        first, _ = self.ingest(service=remote, deduplicate=False)
        inline, _ = self.ingest()
        self.assertEqual(inline.version, first.version + 1)
        self.assertNotEqual(inline.raw_object_id, first.raw_object_id)
        self.assertIsNone(
            self.store.get_original_upload("tenant", inline.raw_object_id)
        )
        self.assertTrue(
            self.service.originals.resolve("tenant", inline.raw_object_id).content
        )


class MemoryDedupTests(DedupChecks, unittest.TestCase):
    def setUp(self):
        self.store = InMemoryDataPlatformStore()
        super().setUp()

    def test_parallel_opt_in_requests_share_one_committed_version_and_job(self):
        barrier = Barrier(8)

        def ingest(index):
            barrier.wait(timeout=5)
            return self.ingest()

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(ingest, range(8)))
        self.assertTrue(all(result == results[0] for result in results))
        self.assertEqual(self.counts()[:6], (1, 1, 1, 1, 1, 0))
        self.assertEqual(self.queue.enqueue.call_count, 1)


class SQLiteDedupTests(DedupChecks, unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.path = Path(self.temporary.name) / "dedup.db"
        self.database = SQLiteDatabase(self.path)
        self.addCleanup(self.database.close)
        self.store = SQLiteDataPlatformStore(self.database)
        super().setUp()

    def test_intake_rejects_legacy_history_with_a_different_source(self):
        first, _ = self.ingest()
        latest, _ = self.ingest(
            text="The newest revision belongs to the expected source."
        )
        other = self.service.register_source(
            self.owner, name="legacy", kind=SourceKind.FILE
        )
        self.database.execute(
            "UPDATE document_versions SET source_id = ? WHERE tenant_id = ? AND id = ?",
            (other.id, first.tenant_id, first.id),
        )
        before = self.counts()
        with self.assertRaisesRegex(ValueError, "different source"):
            self.ingest(deduplicate=False)
        with self.assertRaisesRegex(ValueError, "different source"):
            self.service.rebuild_document(self.owner, latest.id)
        self.assertEqual(self.counts(), before)

    def test_parallel_remote_connections_share_one_upload_without_sql_during_put(self):
        backend = InMemoryObjectStore()
        barrier = Barrier(4)
        databases = [SQLiteDatabase(self.path) for _ in range(4)]
        for database in databases:
            self.addCleanup(database.close)
        services = [
            DataPlatformService(
                SQLiteDataPlatformStore(database),
                self.publisher,
                original_store=backend,
                queue=self.queue,
            )
            for database in databases
        ]
        original_put = backend.put

        def put(*args):
            self.assertTrue(
                all(not database.connection.in_transaction for database in databases)
            )
            return original_put(*args)

        def ingest(index):
            barrier.wait(timeout=5)
            return self.ingest(service=services[index])

        with (
            patch.object(backend, "put", side_effect=put) as recording,
            ThreadPoolExecutor(max_workers=4) as pool,
        ):
            results = list(pool.map(ingest, range(4)))
            self.assertEqual(recording.call_count, 1)
        self.assertTrue(all(result == results[0] for result in results))
        self.assertEqual(self.counts()[:6], (1, 1, 1, 1, 1, 1))
        self.assertEqual(self.queue.enqueue.call_count, 1)

    def test_remote_miss_commits_pending_even_when_inline_or_rebuild_writes_during_put(
        self,
    ):
        database = SQLiteDatabase(self.path)
        self.addCleanup(database.close)
        backend = InMemoryObjectStore()
        remote = DataPlatformService(
            SQLiteDataPlatformStore(database), self.publisher, original_store=backend
        )
        original_put = backend.put
        for mode in ("inline", "rebuild"):
            key = f"interleaved-{mode}"
            original, _ = self.ingest(document_key=key)
            text = (
                "changed during upload" if mode == "rebuild" else "concurrent content"
            )

            def put(*args, key=key, text=text, mode=mode):
                self.assertFalse(database.connection.in_transaction)
                inline = self.ingest(document_key=key, text=text)
                if mode == "rebuild":
                    self.service.rebuild_document(self.owner, inline[0].id)
                return original_put(*args)

            with self.subTest(mode=mode), patch.object(backend, "put", side_effect=put):
                accepted, _ = self.ingest(service=remote, document_key=key, text=text)
            self.assertEqual(accepted.version, 4 if mode == "rebuild" else 3)
            self.assertNotEqual(accepted.raw_object_id, original.raw_object_id)
            upload = self.store.get_original_upload("tenant", accepted.raw_object_id)
            self.assertEqual(upload.status, OriginalStatus.COMMITTED)
            self.assertEqual(
                remote.originals.resolve("tenant", accepted.raw_object_id).content,
                text.encode(),
            )

    def test_parallel_connections_share_one_commit_and_survive_restart(self):
        barrier = Barrier(6)

        def ingest(index):
            database = SQLiteDatabase(self.path)
            try:
                service = DataPlatformService(
                    SQLiteDataPlatformStore(database), self.publisher, queue=self.queue
                )
                barrier.wait(timeout=5)
                return self.ingest(service=service, metadata={"category": "policy"})
            finally:
                database.close()

        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(ingest, range(6)))
        self.assertTrue(all(result == results[0] for result in results))
        self.assertEqual(self.counts()[:6], (1, 1, 1, 1, 1, 0))
        self.assertEqual(self.queue.enqueue.call_count, 1)
        first, job = results[0]
        published = self.service.process_document(self.owner, first.id, job)
        database = SQLiteDatabase(self.path)
        try:
            restarted = DataPlatformService(
                SQLiteDataPlatformStore(database), self.publisher
            )
            self.assertEqual(
                self.ingest(service=restarted, metadata={"category": "policy"}),
                (published, job),
            )
        finally:
            database.close()

    def test_delete_serializes_with_duplicate_and_next_request_allocates_new_version(
        self,
    ):
        first, _ = self.ingest()
        database = SQLiteDatabase(self.path)
        self.addCleanup(database.close)
        deleting = DataPlatformService(
            SQLiteDataPlatformStore(database), self.publisher
        )
        entered, release = Event(), Event()
        original = self.store.get_raw_object

        def pause_match(*args):
            entered.set()
            if not release.wait(5):
                raise TimeoutError("match was not released")
            return original(*args)

        with (
            ThreadPoolExecutor(max_workers=2) as pool,
            patch.object(self.store, "get_raw_object", side_effect=pause_match),
        ):
            duplicate = pool.submit(self.ingest)
            self.assertTrue(entered.wait(5))
            deletion = pool.submit(deleting.delete_version, self.owner, first.id)
            release.set()
            self.assertEqual(duplicate.result(timeout=5)[0].id, first.id)
            deletion.result(timeout=5)
        self.assertEqual(self.ingest()[0].version, 2)


if __name__ == "__main__":
    unittest.main()
