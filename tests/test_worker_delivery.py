"""Verify worker ACK decisions against durable state and controlled delivery faults."""

import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import TimeoutError as RedisTimeoutError

from agentic_rag.contracts import Principal
from agentic_rag.data_platform.contracts import JobStatus, ProcessingJob
from agentic_rag.data_platform.jobs import JobBusy, JobExhausted, LeaseLost
from agentic_rag.data_platform.queue import ProcessingTask, QueueMessage
from agentic_rag.data_platform.worker import DataPlatformWorker


class DeliveryQueue:
    """Track pending messages until an explicit ACK, without external services."""

    def __init__(self, task, events):
        self.messages = [QueueMessage("message-1", task)]
        self.pending = {}
        self.acknowledged = []
        self.events = events

    def receive(self, timeout_seconds=5):
        if not self.messages:
            return None
        message = self.messages.pop(0)
        self.pending[message.message_id] = message
        return message

    def acknowledge(self, message):
        self.events.append(("ack", message.message_id))
        self.pending.pop(message.message_id)
        self.acknowledged.append(message.message_id)


class DeliveryService:
    """Model idempotent terminal work and retry commit/dispatch as separate steps."""

    def __init__(self, task, events):
        self.job = ProcessingJob(
            id=task.job_id,
            tenant_id=task.tenant_id,
            operation=task.operation,
            resource_id=task.version_id,
        )
        self.events = events
        self.calls = []
        self.work_error = None
        self.retry_error = None
        self.read_error = None
        self.retry_status = None
        self.effects = 0
        self.dispatched = []

    def process_document(self, principal, version_id, job_id):
        """Return terminal jobs unchanged; otherwise apply one controlled effect."""

        self._execute("process_document", principal, version_id, job_id)

    def dispatch_pending(self):
        """The delivery fixture has no durable outbox records."""
        return 0

    def collect_orphan_originals(self):
        """The delivery fixture has no remote upload reservations."""
        return 0

    def delete_version(self, principal, version_id, job_id):
        """Use the supplied delete job rather than allocating a separate job."""

        self._execute("delete_document", principal, version_id, job_id)

    def _execute(self, operation, principal, version_id, job_id):
        self.calls.append((operation, principal, version_id, job_id))
        if self.work_error is not None:
            raise self.work_error
        if self.job.status in {JobStatus.SUCCEEDED, JobStatus.CANCELLED}:
            return
        self.effects += 1
        self.job = replace(self.job, status=JobStatus.SUCCEEDED)

    def retry_job(self, principal, job_id):
        """Optionally commit a status before failing to publish the retry."""

        self.calls.append(("retry", principal, job_id))
        if self.retry_status is not None:
            self.job = replace(self.job, status=self.retry_status)
        if self.retry_error is not None:
            raise self.retry_error
        self.job = replace(
            self.job, status=JobStatus.QUEUED, attempt=self.job.attempt + 1
        )
        self.dispatched.append(job_id)
        self.events.append(("dispatch", job_id))
        return self.job

    def get_job(self, principal, job_id):
        """Read the simulated durable row or raise a controlled database failure."""

        self.calls.append(("read", principal, job_id))
        if self.read_error is not None:
            raise self.read_error
        return self.job


class WorkerDeliveryTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.heartbeat = str(Path(directory.name) / "worker.heartbeat")
        self.principal = Principal("tenant-a", "worker:consumer-1", is_system=True)

    def make_worker(self, operation="process_document"):
        task = ProcessingTask("tenant-a", "job-1", "version-1", operation)
        events = []
        service = DeliveryService(task, events)
        queue = DeliveryQueue(task, events)
        worker = DataPlatformWorker(
            service, queue, consumer="consumer-1", heartbeat_path=self.heartbeat
        )
        return worker, service, queue

    def test_same_worker_recovers_after_redis_disconnect_or_timeout(self):
        for error_type in (RedisConnectionError, RedisTimeoutError):
            with self.subTest(error_type=error_type):
                worker, service, queue = self.make_worker()
                stopped = Event()
                receive, acknowledge = queue.receive, queue.acknowledge
                calls = 0

                def receive_after_failure(
                    timeout_seconds, error_type=error_type, receive=receive
                ):
                    nonlocal calls
                    calls += 1
                    if calls == 1:
                        raise error_type("provider-secret-body")
                    return receive(timeout_seconds)

                def acknowledge_and_stop(
                    message, acknowledge=acknowledge, stopped=stopped
                ):
                    acknowledge(message)
                    stopped.set()

                with (
                    patch.object(queue, "receive", side_effect=receive_after_failure),
                    patch.object(
                        queue, "acknowledge", side_effect=acknowledge_and_stop
                    ),
                    self.assertLogs(
                        "agentic_rag.data_platform.worker", level="WARNING"
                    ) as logs,
                ):
                    worker.run_forever(stop_event=stopped, error_delay_seconds=0.001)
                self.assertEqual(calls, 2)
                self.assertEqual(service.effects, 1)
                self.assertEqual(queue.acknowledged, ["message-1"])
                self.assertNotIn("provider-secret", str(logs.output))

    def test_worker_loop_requires_bounded_positive_retry_delay(self):
        worker, _, _ = self.make_worker()
        for delay in (0, -1, float("nan"), float("inf")):
            with self.subTest(delay=delay), self.assertRaises(ValueError):
                worker.run_forever(error_delay_seconds=delay)

    def assert_pending(self, queue):
        self.assertEqual(queue.acknowledged, [])
        self.assertEqual(list(queue.pending), ["message-1"])

    def fail_work_and_retry(self, service, status, *, attempt=1):
        service.job = replace(service.job, status=status, attempt=attempt)
        service.work_error = RuntimeError("provider secret-token")
        service.retry_error = RuntimeError("dispatch secret-token")

    def test_lease_conflicts_neither_retry_nor_ack_for_both_operations(self):
        for operation in ("process_document", "delete_document"):
            for error_type in (JobBusy, LeaseLost):
                with self.subTest(operation=operation, error_type=error_type):
                    worker, service, queue = self.make_worker(operation)
                    service.work_error = error_type("sensitive lease detail")
                    self.assertTrue(worker.run_once(0))
                    self.assert_pending(queue)
                    self.assertEqual(
                        service.calls,
                        [(operation, self.principal, "version-1", "job-1")],
                    )

    def test_duplicate_terminal_deliveries_ack_without_repeating_effects(self):
        for operation in ("process_document", "delete_document"):
            for status in (JobStatus.SUCCEEDED, JobStatus.CANCELLED):
                with self.subTest(operation=operation, status=status):
                    worker, service, queue = self.make_worker(operation)
                    service.job = replace(service.job, status=status)
                    queue.messages.append(
                        QueueMessage("message-2", queue.messages[0].task)
                    )
                    self.assertTrue(worker.run_once(0))
                    self.assertTrue(worker.run_once(0))
                    self.assertEqual(queue.acknowledged, ["message-1", "message-2"])
                    self.assertEqual(queue.pending, {})
                    self.assertEqual(service.effects, 0)
                    self.assertEqual(
                        [call[0] for call in service.calls], [operation] * 2
                    )

    def test_success_dispatches_correct_operation_and_acks(self):
        for operation in ("process_document", "delete_document"):
            with self.subTest(operation=operation):
                worker, service, queue = self.make_worker(operation)
                self.assertTrue(worker.run_once(0))
                self.assertEqual(
                    service.calls,
                    [(operation, self.principal, "version-1", "job-1")],
                )
                self.assertEqual(service.effects, 1)
                self.assertEqual(service.job.status, JobStatus.SUCCEEDED)
                self.assertEqual(queue.acknowledged, ["message-1"])
                self.assertEqual(queue.pending, {})

    def test_retry_dispatch_precedes_ack_and_does_not_read_status(self):
        for operation in ("process_document", "delete_document"):
            with self.subTest(operation=operation):
                worker, service, queue = self.make_worker(operation)
                service.work_error = RuntimeError("provider error")
                service.job = replace(service.job, status=JobStatus.FAILED)
                worker.run_once(0)
                self.assertEqual(service.dispatched, ["job-1"])
                self.assertEqual(
                    queue.events, [("dispatch", "job-1"), ("ack", "message-1")]
                )
                self.assertEqual(service.calls[-1], ("retry", self.principal, "job-1"))
                self.assertEqual(queue.pending, {})

    def test_retry_failure_keeps_nonterminal_durable_states_pending(self):
        for status in (JobStatus.QUEUED, JobStatus.RUNNING, JobStatus.FAILED):
            with self.subTest(status=status):
                worker, service, queue = self.make_worker()
                self.fail_work_and_retry(service, status)
                worker.run_once(0)
                self.assert_pending(queue)
                self.assertEqual(service.dispatched, [])
                self.assertEqual(
                    service.calls[1:],
                    [
                        ("retry", self.principal, "job-1"),
                        ("read", self.principal, "job-1"),
                    ],
                )

    def test_dispatch_failure_after_retry_commit_keeps_message_pending(self):
        for status in (JobStatus.QUEUED, JobStatus.FAILED):
            with self.subTest(status=status):
                worker, service, queue = self.make_worker()
                self.fail_work_and_retry(service, JobStatus.FAILED)
                service.retry_status = status
                worker.run_once(0)
                self.assertEqual(service.job.status, status)
                self.assert_pending(queue)
                self.assertEqual(service.dispatched, [])

    def test_failed_status_read_never_acks_even_if_job_was_terminal(self):
        worker, service, queue = self.make_worker()
        self.fail_work_and_retry(service, JobStatus.SUCCEEDED)
        service.read_error = OSError("database secret-token")
        worker.run_once(0)
        self.assert_pending(queue)
        self.assertEqual(service.calls[-1], ("read", self.principal, "job-1"))

    def test_retry_lease_conflict_defers_without_reading_or_acknowledging(self):
        for error_type in (JobBusy, LeaseLost):
            with self.subTest(error_type=error_type):
                worker, service, queue = self.make_worker()
                self.fail_work_and_retry(service, JobStatus.SUCCEEDED)
                service.retry_error = error_type("sensitive lease detail")
                worker.run_once(0)
                self.assert_pending(queue)
                self.assertEqual(
                    [call[0] for call in service.calls], ["process_document", "retry"]
                )

    def test_retry_failure_acks_only_confirmed_terminal_or_exhausted_jobs(self):
        for status, attempt in (
            (JobStatus.SUCCEEDED, 0),
            (JobStatus.CANCELLED, 0),
            (JobStatus.FAILED, 3),
            (JobStatus.FAILED, 4),
        ):
            with self.subTest(status=status, attempt=attempt):
                worker, service, queue = self.make_worker()
                self.fail_work_and_retry(service, status, attempt=attempt)
                worker.run_once(0)
                self.assertEqual(service.calls[-1], ("read", self.principal, "job-1"))
                self.assertEqual(queue.acknowledged, ["message-1"])
                self.assertEqual(queue.pending, {})

    def test_attempt_limit_does_not_make_queued_or_running_jobs_terminal(self):
        for status in (JobStatus.QUEUED, JobStatus.RUNNING):
            with self.subTest(status=status):
                worker, service, queue = self.make_worker()
                self.fail_work_and_retry(service, status, attempt=3)
                worker.run_once(0)
                self.assert_pending(queue)

    def test_exhaustion_error_requires_confirmed_durable_attempt_limit(self):
        for attempt in (4, 5):
            with self.subTest(attempt=attempt):
                worker, service, queue = self.make_worker()
                self.fail_work_and_retry(service, JobStatus.FAILED, attempt=attempt)
                service.job = replace(service.job, max_attempts=5)
                service.retry_error = JobExhausted("retry limit reached")
                worker.run_once(0)
                self.assertEqual(service.calls[-1], ("read", self.principal, "job-1"))
                if attempt < service.job.max_attempts:
                    self.assert_pending(queue)
                else:
                    self.assertEqual(queue.acknowledged, ["message-1"])
                    self.assertEqual(queue.pending, {})

    def test_pending_delivery_can_retry_after_dispatch_recovers(self):
        worker, service, queue = self.make_worker()
        self.fail_work_and_retry(service, JobStatus.FAILED)
        worker.run_once(0)
        self.assert_pending(queue)
        queue.messages.append(queue.pending["message-1"])
        service.retry_error = None
        worker.run_once(0)
        self.assertEqual(service.dispatched, ["job-1"])
        self.assertEqual(queue.acknowledged, ["message-1"])
        self.assertEqual(queue.pending, {})

    def test_unknown_operation_logs_safe_error_and_remains_pending(self):
        worker, service, queue = self.make_worker("unknown secret-token")
        with self.assertLogs("agentic_rag.data_platform.worker", level="ERROR") as logs:
            worker.run_once(0)
        self.assert_pending(queue)
        self.assertEqual(service.calls, [])
        self.assertNotIn("secret-token", " ".join(logs.output))
        self.assertEqual(logs.records[0].error_type, "UnsupportedOperation")
        self.assertEqual(logs.records[0].job_id, "job-1")

    def test_failure_logs_expose_only_error_types_and_job_id(self):
        worker, service, queue = self.make_worker()
        self.fail_work_and_retry(service, JobStatus.FAILED)
        service.read_error = OSError("database secret-token")
        with self.assertLogs("agentic_rag.data_platform.worker", level="ERROR") as logs:
            worker.run_once(0)
        self.assert_pending(queue)
        self.assertNotIn("secret-token", " ".join(logs.output))
        self.assertEqual(
            [record.error_type for record in logs.records],
            ["RuntimeError", "RuntimeError", "OSError"],
        )
        for record in logs.records:
            self.assertEqual(record.job_id, "job-1")
            self.assertIsNone(record.exc_info)
            self.assertIsNone(record.stack_info)

    def test_empty_queue_returns_false_and_updates_heartbeat(self):
        worker, service, queue = self.make_worker()
        queue.messages.clear()
        Path(self.heartbeat).unlink()
        self.assertFalse(worker.run_once(0))
        self.assertTrue(Path(self.heartbeat).exists())
        self.assertEqual(service.calls, [])
        self.assertEqual(queue.acknowledged, [])


if __name__ == "__main__":
    unittest.main()
