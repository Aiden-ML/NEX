import hashlib
import tempfile
import unittest
from pathlib import Path

from agentic_rag.contracts import Principal
from agentic_rag.data_platform.cleaning import (
    CleaningError,
    CleaningPolicy,
    StandardTextCleaner,
)
from agentic_rag.data_platform.contracts import DocumentStatus, JobStatus, SourceKind
from agentic_rag.data_platform.processing import InMemoryIndexPublisher, TextChunker
from agentic_rag.data_platform.queue import QueueMessage
from agentic_rag.data_platform.service import DataPlatformService
from agentic_rag.data_platform.store import InMemoryDataPlatformStore
from agentic_rag.data_platform.worker import DataPlatformWorker


class FailingPublisher(InMemoryIndexPublisher):
    def publish(self, tenant_id, version, chunks):
        raise RuntimeError("index unavailable")


class RecordingQueue:
    def __init__(self, *, fail_enqueue=False):
        self.tasks = []
        self.acknowledged = []
        self.fail_enqueue = fail_enqueue

    def enqueue(self, task):
        if self.fail_enqueue:
            raise RuntimeError("queue unavailable")
        self.tasks.append(task)
        return f"message-{len(self.tasks)}"

    def receive(self, timeout_seconds=5):
        if not self.tasks:
            return None
        task = self.tasks.pop(0)
        return QueueMessage("message-1", task)

    def acknowledge(self, message):
        self.acknowledged.append(message.message_id)


class DataPlatformTests(unittest.TestCase):
    def setUp(self):
        self.store = InMemoryDataPlatformStore()
        self.publisher = InMemoryIndexPublisher()
        self.service = DataPlatformService(
            self.store,
            self.publisher,
            chunker=TextChunker(max_chars=12, overlap_chars=2),
        )
        self.principal = Principal("tenant-a", "user-a")

    def test_ingest_process_publish_and_lineage(self):
        source = self.service.register_source(
            self.principal, name="政策文件", kind=SourceKind.FILE
        )
        version, job_id = self.service.ingest_text(
            self.principal,
            source_id=source.id,
            document_key="policy/travel",
            name="差旅制度.txt",
            text="联系 alice@example.com。\n差旅报销需要发票，核验预算与费用归属，审批通过后凭原始票据报销。\n"
            * 4,
        )

        raw = self.store.get_raw_object("tenant-a", version.raw_object_id)
        self.assertEqual(raw.sha256, hashlib.sha256(raw.content).hexdigest())
        published = self.service.process_document(self.principal, version.id, job_id)

        self.assertEqual(published.status, DocumentStatus.PUBLISHED)
        self.assertEqual(
            self.store.get_job("tenant-a", job_id).status, JobStatus.SUCCEEDED
        )
        self.assertTrue(self.publisher.published[version.id])
        self.assertTrue(
            all(
                "alice@example.com" not in item.text
                for item in self.publisher.published[version.id]
            )
        )
        self.assertGreaterEqual(len(self.store.list_lineage("tenant-a", version.id)), 2)

    def test_cross_tenant_access_is_rejected(self):
        source = self.service.register_source(
            self.principal, name="企业资料", kind=SourceKind.FILE
        )
        with self.assertRaises(PermissionError):
            self.service.ingest_text(
                Principal("tenant-b", "user-b"),
                source_id=source.id,
                document_key="secret",
                name="secret.txt",
                text="private",
            )

    def test_failed_job_records_error(self):
        service = DataPlatformService(
            self.store,
            FailingPublisher(),
            chunker=TextChunker(max_chars=20, overlap_chars=2),
        )
        source = service.register_source(
            self.principal, name="文件", kind=SourceKind.FILE
        )
        version, job_id = service.ingest_text(
            self.principal,
            source_id=source.id,
            document_key="failure",
            name="failure.txt",
            text="will fail",
        )

        with self.assertRaisesRegex(RuntimeError, "index unavailable"):
            service.process_document(self.principal, version.id, job_id)
        job = self.store.get_job("tenant-a", job_id)
        self.assertEqual(job.status, JobStatus.FAILED)
        self.assertEqual(job.error, "Document execution failed (RuntimeError)")

    def test_queue_dispatch_failure_retains_queued_job_and_outbox(self):
        queue = RecordingQueue(fail_enqueue=True)
        service = DataPlatformService(self.store, self.publisher, queue=queue)
        source = service.register_source(
            self.principal, name="文件", kind=SourceKind.FILE
        )

        service.ingest_text(
            self.principal,
            source_id=source.id,
            document_key="dispatch-failure",
            name="dispatch-failure.txt",
            text="will eventually dispatch",
        )

        job = next(iter(self.store.jobs.values()))
        self.assertEqual(job.status, JobStatus.QUEUED)
        self.assertIsNone(job.error)
        intent = next(iter(self.store.outbox.values()))
        self.assertEqual(intent.job_id, job.id)
        self.assertEqual(intent.status, "pending")
        self.assertIn("Queue delivery failed", intent.last_error)

    def test_manual_retry_dispatches_one_task(self):
        queue = RecordingQueue()
        service = DataPlatformService(self.store, FailingPublisher(), queue=queue)
        source = service.register_source(
            self.principal, name="文件", kind=SourceKind.FILE
        )
        version, job_id = service.ingest_text(
            self.principal,
            source_id=source.id,
            document_key="manual-retry",
            name="manual-retry.txt",
            text="will fail once",
        )

        with self.assertRaisesRegex(RuntimeError, "index unavailable"):
            service.process_document(self.principal, version.id, job_id)
        service.retry_job(self.principal, job_id)

        self.assertEqual(len(queue.tasks), 2)
        self.assertEqual(
            self.store.get_job(self.principal.tenant_id, job_id).status,
            JobStatus.QUEUED,
        )

    def test_worker_failure_retries_without_duplicate_dispatch(self):
        queue = RecordingQueue()
        service = DataPlatformService(self.store, FailingPublisher(), queue=queue)
        source = service.register_source(
            self.principal, name="文件", kind=SourceKind.FILE
        )
        _version, job_id = service.ingest_text(
            self.principal,
            source_id=source.id,
            document_key="worker-retry",
            name="worker-retry.txt",
            text="will fail once",
        )
        with tempfile.TemporaryDirectory() as directory:
            heartbeat_path = str(Path(directory) / "worker.heartbeat")
            worker = DataPlatformWorker(
                service,
                queue,
                consumer="worker-1",
                heartbeat_path=heartbeat_path,
            )

            self.assertTrue(worker.run_once(timeout_seconds=0))
            self.assertTrue(Path(heartbeat_path).exists())

        self.assertEqual(len(queue.tasks), 1)
        self.assertEqual(queue.acknowledged, ["message-1"])
        self.assertEqual(
            self.store.get_job(self.principal.tenant_id, job_id).status,
            JobStatus.QUEUED,
        )

    def test_cleaning_policy_is_deterministic_and_auditable(self):
        cleaner = StandardTextCleaner(CleaningPolicy(max_redaction_ratio=0.9))
        result = cleaner.clean("Ａlice@example.com\x00  联系 13800138000")

        self.assertNotIn("Alice@example.com", result.text)
        self.assertNotIn("13800138000", result.text)
        self.assertEqual(result.report.policy_version, "standard-text-v2")
        self.assertEqual(result.report.status, "passed")
        self.assertTrue(
            all("@example.com" not in item.message for item in result.report.findings)
        )

    def test_cleaning_quality_gate_rejects_over_redacted_content(self):
        cleaner = StandardTextCleaner(CleaningPolicy(max_redaction_ratio=0.01))

        with self.assertRaises(CleaningError):
            cleaner.clean("alice@example.com")

    def test_rebuild_uses_raw_version_and_delete_removes_index(self):
        source = self.service.register_source(
            self.principal, name="版本文件", kind=SourceKind.FILE
        )
        version, job_id = self.service.ingest_text(
            self.principal,
            source_id=source.id,
            document_key="versioned",
            name="versioned.txt",
            text="first version",
        )
        self.service.process_document(self.principal, version.id, job_id)
        rebuilt, rebuild_job_id = self.service.rebuild_document(
            self.principal, version.id
        )

        self.assertEqual(rebuilt.raw_object_id, version.raw_object_id)
        self.assertEqual(rebuilt.version, 2)
        self.service.process_document(self.principal, rebuilt.id, rebuild_job_id)
        self.service.delete_version(self.principal, rebuilt.id)

        self.assertEqual(
            self.store.get_version("tenant-a", rebuilt.id).status,
            DocumentStatus.DELETED,
        )
        self.assertIn(rebuilt.id, self.publisher.deleted)


if __name__ == "__main__":
    unittest.main()
