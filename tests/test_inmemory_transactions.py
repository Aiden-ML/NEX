"""Exercise memory-store isolation, rollback and outermost intake ownership."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Event
from unittest.mock import Mock

from agentic_rag.contracts import Principal
from agentic_rag.data_platform.contracts import (
    Chunk,
    DocumentVersion,
    LineageEvent,
    ProcessingJob,
    RawObject,
    SourceKind,
)
from agentic_rag.data_platform.processing import InMemoryIndexPublisher
from agentic_rag.data_platform.service import DataPlatformService
from agentic_rag.data_platform.store import InMemoryDataPlatformStore


class InMemoryTransactionTests(unittest.TestCase):
    def setUp(self):
        self.store = InMemoryDataPlatformStore()
        self.queue = Mock()
        self.service = DataPlatformService(
            self.store, InMemoryIndexPublisher(), queue=self.queue
        )
        self.owner = Principal("tenant-a", "owner")
        self.source = self.service.register_source(
            self.owner, name="original", kind=SourceKind.FILE
        )

    def test_rollback_preserves_successful_parallel_registration(self):
        started, completed = Event(), Event()

        def register():
            started.set()
            source = self.service.register_source(
                self.owner, name="parallel", kind=SourceKind.FILE
            )
            completed.set()
            return source

        # Keep the executor outside the transaction: joining a blocked writer
        # while still holding the store lock would deadlock even a correct store.
        with ThreadPoolExecutor(max_workers=1) as pool:
            with (
                self.assertRaisesRegex(RuntimeError, "abort"),
                self.store.document_transaction("tenant-a", "document"),
            ):
                rolled_back = self.service.register_source(
                    self.owner, name="rolled back", kind=SourceKind.FILE
                )
                pending = pool.submit(register)
                self.assertTrue(started.wait(2))
                self.assertFalse(completed.wait(0.05))
                raise RuntimeError("abort")
            registered = pending.result(timeout=2)

        self.assertTrue(completed.is_set())
        self.assertEqual(self.store.get_source("tenant-a", registered.id), registered)
        with self.assertRaises(KeyError):
            self.store.get_source("tenant-a", rolled_back.id)
        self.assertEqual(self.store.list_sources("tenant-a"), [self.source, registered])

    def test_all_reads_wait_for_rollback_and_observe_restored_records(self):
        raw = RawObject(
            "raw", "tenant-a", self.source.id, "file.txt", "text/plain", b"body", "hash"
        )
        version = DocumentVersion(
            "version",
            "tenant-a",
            self.source.id,
            raw.id,
            "document",
            1,
            "file.txt",
            "text/plain",
        )
        chunk = Chunk("chunk", "tenant-a", version.id, 0, "original")
        job = ProcessingJob("job", "tenant-a", "process_document", version.id)
        lineage = LineageEvent(
            "lineage", "tenant-a", job.id, "original", (raw.id,), (version.id,)
        )
        writes = (
            ("save_source", self.source, replace(self.source, name="uncommitted")),
            ("save_raw_object", raw, replace(raw, content=b"uncommitted")),
            ("save_version", version, replace(version, name="uncommitted")),
            ("save_chunk", chunk, replace(chunk, text="uncommitted")),
            ("save_job", job, replace(job, error="uncommitted")),
            ("save_lineage", lineage, replace(lineage, event_type="uncommitted")),
        )
        for method, original, _ in writes:
            getattr(self.store, method)(original)
        reads = (
            ("get_source", (self.source.id,), self.source),
            ("list_sources", (), [self.source]),
            ("get_raw_object", (raw.id,), raw),
            ("get_version", (version.id,), version),
            ("list_versions", (version.document_key,), [version]),
            ("list_chunks", (version.id,), [chunk]),
            ("get_job", (job.id,), job),
            ("list_lineage", (version.id,), [lineage]),
        )
        with ThreadPoolExecutor(max_workers=1) as pool:
            for method, arguments, expected in reads:
                with self.subTest(method=method):
                    started, completed = Event(), Event()

                    def read(
                        method=method,
                        arguments=arguments,
                        started=started,
                        completed=completed,
                    ):
                        started.set()
                        result = getattr(self.store, method)("tenant-a", *arguments)
                        completed.set()
                        return result

                    with (
                        self.assertRaisesRegex(RuntimeError, "abort"),
                        self.store.document_transaction("tenant-a", "document"),
                    ):
                        for writer, _, updated in writes:
                            getattr(self.store, writer)(updated)
                        pending = pool.submit(read)
                        self.assertTrue(started.wait(2))
                        self.assertFalse(completed.wait(0.05))
                        raise RuntimeError("abort")
                    # Wait for completion only after rollback releases the lock.
                    self.assertEqual(pending.result(timeout=2), expected)

    def test_nested_intake_is_rejected_before_writes_or_dispatch(self):
        for operation in ("ingest", "rebuild"):
            with self.subTest(operation=operation):
                first, _ = self.service.ingest_text(
                    self.owner,
                    source_id=self.source.id,
                    document_key=operation,
                    name="file.txt",
                    text="original",
                )
                tables = (
                    self.store.sources,
                    self.store.raw_objects,
                    self.store.versions,
                    self.store.chunks,
                    self.store.jobs,
                    self.store.lineage,
                )
                before = [dict(table) for table in tables]
                self.queue.reset_mock()
                with self.store.document_transaction("tenant-a", "outer"):
                    with self.assertRaisesRegex(ValueError, "outermost"):
                        if operation == "ingest":
                            self.service.ingest_text(
                                self.owner,
                                source_id=self.source.id,
                                document_key=operation,
                                name="file.txt",
                                text="new",
                            )
                        else:
                            self.service.rebuild_document(self.owner, first.id)
                    self.assertEqual([dict(table) for table in tables], before)
                    self.queue.enqueue.assert_not_called()

    def test_ordinary_nested_rollback_preserves_outer_transaction(self):
        with self.store.document_transaction(
            "tenant-a", "outer", require_outermost=True
        ):
            preserved = self.service.register_source(
                self.owner, name="preserved", kind=SourceKind.FILE
            )
            with (
                self.assertRaisesRegex(RuntimeError, "inner"),
                self.store.document_transaction("tenant-a", "inner"),
            ):
                rolled_back = self.service.register_source(
                    self.owner, name="rolled back", kind=SourceKind.FILE
                )
                raise RuntimeError("inner")
            with (
                self.assertRaisesRegex(ValueError, "outermost"),
                self.store.document_transaction(
                    "tenant-a", "different-document", require_outermost=True
                ),
            ):
                self.fail("nested strict transaction must not yield")
        self.assertEqual(self.store.get_source("tenant-a", preserved.id), preserved)
        with self.assertRaises(KeyError):
            self.store.get_source("tenant-a", rolled_back.id)
        with self.store.document_transaction(
            "tenant-a", "next", require_outermost=True
        ):
            self.assertEqual(self.store.get_source("tenant-a", preserved.id), preserved)

    def test_cancellation_releases_depth_and_lock(self):
        with (
            self.assertRaises(KeyboardInterrupt),
            self.store.document_transaction(
                "tenant-a", "document", require_outermost=True
            ),
        ):
            self.store.save_source(replace(self.source, name="uncommitted"))
            raise KeyboardInterrupt

        def enter_from_another_thread():
            with self.store.document_transaction(
                "tenant-a", "document", require_outermost=True
            ):
                return self.store.get_source("tenant-a", self.source.id)

        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(enter_from_another_thread)
            self.assertEqual(pending.result(timeout=2), self.source)
