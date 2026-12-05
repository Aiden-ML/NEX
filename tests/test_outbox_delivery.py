"""SQLite transaction, relay recovery and worker retry behavior across crash boundaries."""

import sqlite3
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
from agentic_rag.data_platform.outbox import OutboxRelay
from agentic_rag.data_platform.outbox_contracts import DispatchStatus
from agentic_rag.data_platform.processing import InMemoryIndexPublisher
from agentic_rag.data_platform.queue import QueueMessage
from agentic_rag.data_platform.service import DataPlatformService
from agentic_rag.data_platform.worker import DataPlatformWorker
from agentic_rag.persistence.sqlite import SQLiteDatabase, SQLiteDataPlatformStore


class RecordingQueue:
    """Controllable transport with pending/ACK tracking and uncertain acceptance."""

    def __init__(self):
        self.messages, self.accepted, self.acked = [], [], []
        self.fail = False
        self.interrupt_after_accept = False
        self.entered, self.release = None, None

    def enqueue(self, task):
        if self.fail:
            raise ConnectionError("provider-secret-token")
        if self.entered is not None:
            self.entered.set()
            if not self.release.wait(3):
                raise TimeoutError("Test did not release queue write")
        message = QueueMessage(f"{len(self.accepted) + 1}-0", task)
        self.messages.append(message)
        self.accepted.append(message)
        if self.interrupt_after_accept:
            raise KeyboardInterrupt()
        return message.message_id

    def receive(self, timeout_seconds=0):
        return self.messages.pop(0) if self.messages else None

    def acknowledge(self, message):
        self.acked.append(message.message_id)


class OnceFailingPublisher(InMemoryIndexPublisher):
    def publish(self, tenant_id, version, chunks):
        if not hasattr(self, "failed"):
            self.failed = True
            raise RuntimeError("provider-private-error")
        super().publish(tenant_id, version, chunks)


class OutboxDeliveryTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.path = Path(self.temporary.name) / "data.db"
        self.databases = [SQLiteDatabase(self.path) for _ in range(2)]
        for database in self.databases:
            self.addCleanup(database.close)
        self.stores = [SQLiteDataPlatformStore(database) for database in self.databases]
        self.queue = RecordingQueue()
        self.publisher = InMemoryIndexPublisher()
        self.services = [
            DataPlatformService(s, self.publisher, queue=self.queue)
            for s in self.stores
        ]
        self.owner = Principal("tenant", "owner")
        self.source = self.services[0].register_source(
            self.owner, name="fixture", kind=SourceKind.FILE
        )

    def ingest(self, key="fixture", service=None):
        return (service or self.services[0]).ingest_text(
            self.owner,
            source_id=self.source.id,
            document_key=key,
            name="fixture.txt",
            text="Synthetic enterprise delivery text",
        )

    def messages(self):
        return [
            self.stores[0].get_outbox(self.owner.tenant_id, row["id"])
            for row in self.databases[0].fetch_all(
                "SELECT id FROM processing_outbox ORDER BY job_attempt, id"
            )
        ]

    def due(self, message):
        self.stores[0].save_outbox(
            replace(message, available_at=utc_now() - timedelta(seconds=1))
        )

    def worker(self, service=None):
        return DataPlatformWorker(
            service or self.services[1],
            self.queue,
            consumer="recovery",
            heartbeat_path=str(Path(self.temporary.name) / "heartbeat"),
        )

    def test_intake_outbox_sql_error_rolls_back_all_related_records(self):
        original = self.services[0]._outbox.record

        def fail_after_write(job):
            message = original(job)
            self.databases[0].execute(
                "INSERT INTO processing_outbox SELECT * FROM processing_outbox WHERE id = ?",
                (message.id,),
            )

        with (
            patch.object(
                self.services[0]._outbox, "record", side_effect=fail_after_write
            ),
            self.assertRaises(sqlite3.IntegrityError),
        ):
            self.ingest()
        for table in (
            "raw_objects",
            "document_versions",
            "processing_jobs",
            "processing_outbox",
            "lineage_events",
        ):
            self.assertEqual(
                self.databases[1].fetch_one(f"SELECT COUNT(*) AS total FROM {table}")[
                    "total"
                ],
                0,
            )
        self.assertEqual(self.queue.accepted, [])

    def test_post_commit_interruption_is_replayed_by_worker(self):
        with (
            patch.object(self.services[0], "_dispatch", side_effect=KeyboardInterrupt),
            self.assertRaises(KeyboardInterrupt),
        ):
            self.ingest()
        intent = self.messages()[0]
        self.assertEqual(intent.status, DispatchStatus.PENDING)
        self.assertEqual(self.queue.accepted, [])
        self.assertTrue(self.worker().run_once(0))
        self.assertEqual(
            self.services[1].get_job(self.owner, intent.job_id).status,
            JobStatus.SUCCEEDED,
        )
        self.assertEqual(self.messages()[0].status, DispatchStatus.DELIVERED)
        self.assertEqual(len(self.queue.acked), 1)

    def test_uncertain_acceptance_replays_without_duplicate_processing(self):
        self.queue.interrupt_after_accept = True
        with self.assertRaises(KeyboardInterrupt):
            self.ingest()
        self.assertEqual(self.messages()[0].status, DispatchStatus.PENDING)
        self.queue.interrupt_after_accept = False
        worker = self.worker()
        self.assertTrue(worker.run_once(0))
        self.assertTrue(worker.run_once(0))
        self.assertEqual(len(self.queue.accepted), 2)
        self.assertEqual(len(self.queue.acked), 2)
        intent = self.messages()[0]
        job = self.services[0].get_job(self.owner, intent.job_id)
        self.assertEqual((job.status, job.attempt), (JobStatus.SUCCEEDED, 0))
        self.assertEqual(
            len(self.services[0].get_lineage(self.owner, intent.version_id)), 2
        )

    def test_transport_backoff_does_not_consume_job_attempts_or_reject_intake(self):
        self.queue.fail = True
        version, job_id = self.ingest()
        intent = self.messages()[0]
        self.assertEqual(
            (intent.status, intent.delivery_attempts), (DispatchStatus.PENDING, 1)
        )
        self.assertNotIn("secret", intent.last_error)
        self.assertEqual(self.services[0].get_job(self.owner, job_id).attempt, 0)
        self.assertEqual(self.services[0].dispatch_pending(), 0)
        self.assertEqual(self.messages()[0].delivery_attempts, 1)
        self.queue.fail = False
        self.due(intent)
        self.assertTrue(self.worker().run_once(0))
        self.assertEqual(
            self.services[0].get_version(self.owner, version.id).status,
            DocumentStatus.PUBLISHED,
        )
        self.assertEqual(self.messages()[0].delivery_attempts, 2)

    def test_batch_stops_after_one_failed_transport_probe(self):
        with patch.object(self.services[0], "_dispatch"):
            for index in range(3):
                self.ingest(f"fixture-{index}")
        self.queue.fail = True
        with patch.object(self.queue, "enqueue", wraps=self.queue.enqueue) as enqueue:
            self.assertEqual(self.services[1].dispatch_pending(), 0)
        self.assertEqual(enqueue.call_count, 1)
        self.assertEqual(sum(row.delivery_attempts for row in self.messages()), 1)

    def test_concurrent_relays_recheck_after_guard_and_send_once(self):
        with patch.object(self.services[0], "_dispatch"):
            self.ingest()
        intent = self.messages()[0]
        self.queue.entered, self.queue.release = Event(), Event()
        relays = [OutboxRelay(store, self.queue) for store in self.stores]
        with ThreadPoolExecutor(max_workers=2) as executor:
            first = executor.submit(relays[0].dispatch, self.owner.tenant_id, intent.id)
            try:
                self.assertTrue(self.queue.entered.wait(2))
                second = executor.submit(
                    relays[1].dispatch, self.owner.tenant_id, intent.id
                )
                self.assertFalse(second.done())
            finally:
                self.queue.release.set()
            self.assertTrue(first.result(timeout=3))
            self.assertFalse(second.result(timeout=3))
        self.assertEqual(len(self.queue.accepted), 1)

    def test_retry_ack_is_backed_by_pending_intent_when_enqueue_fails(self):
        service = DataPlatformService(
            self.stores[0], OnceFailingPublisher(), queue=self.queue
        )
        _, job_id = self.ingest(service=service)
        self.queue.fail = True
        worker = self.worker(service)
        self.assertTrue(worker.run_once(0))
        job = service.get_job(self.owner, job_id)
        self.assertEqual((job.status, job.attempt), (JobStatus.QUEUED, 1))
        self.assertEqual(len(self.queue.acked), 1)
        intents = self.messages()
        self.assertEqual(
            [row.status for row in intents],
            [DispatchStatus.DELIVERED, DispatchStatus.PENDING],
        )
        self.queue.fail = False
        self.due(intents[1])
        self.assertTrue(worker.run_once(0))
        self.assertEqual(
            service.get_job(self.owner, job_id).status, JobStatus.SUCCEEDED
        )
        self.assertEqual(len(self.queue.acked), 2)

    def test_delete_crash_retains_intent_tombstone_and_recovers_after_expiry(self):
        manual = DataPlatformService(self.stores[0], self.publisher)
        version, process_job = self.ingest(service=manual)
        manual.process_document(self.owner, version.id, process_job)
        with (
            patch.object(self.publisher, "delete", side_effect=KeyboardInterrupt),
            self.assertRaises(KeyboardInterrupt),
        ):
            self.services[0].delete_version(self.owner, version.id)
        intent = self.messages()[0]
        self.assertEqual(intent.operation, "delete_document")
        self.assertEqual(
            self.services[1].get_version(self.owner, version.id).status,
            DocumentStatus.DELETED,
        )
        lease = self.stores[0].get_lease(self.owner.tenant_id, intent.job_id)
        self.stores[0].save_lease(
            replace(lease, expires_at=utc_now() - timedelta(seconds=1))
        )
        self.assertTrue(self.worker().run_once(0))
        self.assertEqual(
            self.services[1].get_job(self.owner, intent.job_id).status,
            JobStatus.SUCCEEDED,
        )
        self.assertNotIn(version.id, self.publisher.published)

    def test_obsolete_and_deleted_intents_cancel_without_enqueue(self):
        with patch.object(self.services[0], "_dispatch"):
            version, job_id = self.ingest()
        manual = DataPlatformService(self.stores[1], self.publisher)
        manual.delete_version(self.owner, version.id)
        self.assertEqual(self.services[0].dispatch_pending(), 0)
        self.assertEqual(self.messages()[0].status, DispatchStatus.CANCELLED)
        self.assertEqual(manual.get_job(self.owner, job_id).status, JobStatus.CANCELLED)
        self.assertEqual(self.queue.accepted, [])

    def test_manual_mode_does_not_record_or_replay_queue_intent(self):
        manual = DataPlatformService(self.stores[0], self.publisher)
        self.ingest(service=manual)
        self.assertEqual(self.messages(), [])
        self.assertEqual(manual.dispatch_pending(), 0)
