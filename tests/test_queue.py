"""Verify stream delivery, ACK retention, and bounded reclaim."""

import json
import unittest
from unittest.mock import Mock, patch

from agentic_rag.data_platform.queue import (
    _ACK_AND_PRUNE,
    ProcessingTask,
    QueueMessage,
    RedisJobQueue,
)
from agentic_rag.runtime.config import AppSettings


class FakeRedis:
    """Model one stream/group with explicit idle time and pending ownership."""

    def __init__(self):
        self.messages = []
        self.acknowledged = []
        self.pending = {}
        self.next_message_index = 0
        self.claims = []

    def xgroup_create(self, stream, group, *, id, mkstream):
        self.group = (stream, group, id, mkstream)

    def xadd(self, stream, fields):
        message_id = f"{len(self.messages) + 1}-0"
        self.messages.append((message_id, fields))
        return message_id

    def xreadgroup(self, group, consumer, streams, *, count, block=None):
        messages = self.messages[
            self.next_message_index : self.next_message_index + count
        ]
        if not messages:
            return []
        self.next_message_index += len(messages)
        for message_id, _ in messages:
            self.pending[message_id] = {
                "message_id": message_id,
                "consumer": consumer,
                "time_since_delivered": 0,
                "times_delivered": 1,
            }
        return [(next(iter(streams)), messages)]

    def xpending_range(self, stream, group, *, min, max, count, idle=None):
        eligible = [
            item
            for item in self.pending.values()
            if idle is None or item["time_since_delivered"] >= idle
        ]
        return eligible[:count]

    def xclaim(self, stream, group, consumer, min_idle_time, message_ids):
        self.claims.append((consumer, list(message_ids)))
        claimed = []
        for message_id in message_ids:
            pending = self.pending.get(message_id)
            if pending is None or pending["time_since_delivered"] < min_idle_time:
                continue
            pending["consumer"] = consumer
            pending["time_since_delivered"] = 0
            pending["times_delivered"] += 1
            claimed.append((message_id, dict(self.messages)[message_id]))
        return claimed

    def xack(self, stream, group, message_id):
        self.acknowledged.append((stream, group, message_id))
        self.pending.pop(message_id, None)

    def advance_idle(self, milliseconds):
        """Advance pending idle times deterministically without wall-clock sleeps."""

        for pending in self.pending.values():
            pending["time_since_delivered"] += milliseconds


class RedisJobQueueTests(unittest.TestCase):
    def test_retention_defaults_off_and_requires_explicit_opt_in(self):
        self.assertFalse(AppSettings().queue_delete_after_ack)
        variable = "AGENTIC_RAG_QUEUE_DELETE_AFTER_ACK"
        for value, expected in ((None, False), ("false", False), ("true", True)):
            with (
                self.subTest(value=value),
                patch.dict(
                    "os.environ", {} if value is None else {variable: value}, clear=True
                ),
            ):
                self.assertIs(AppSettings.from_env().queue_delete_after_ack, expected)

    def test_intake_client_does_not_connect_until_dispatch_or_consumption(self):
        redis = FakeRedis()
        with patch.object(
            redis, "xgroup_create", side_effect=ConnectionError("offline")
        ) as create:
            queue = RedisJobQueue("redis://unused", client=redis)
            create.assert_not_called()
            queue.enqueue(ProcessingTask("tenant", "job", "version"))
            create.assert_not_called()
            with self.assertRaises(ConnectionError):
                queue.receive(timeout_seconds=0)
        self.assertEqual(len(redis.messages), 1)
        self.assertIsNotNone(queue.receive(timeout_seconds=0))

    def test_stream_round_trip_and_ack(self):
        redis = FakeRedis()
        queue = RedisJobQueue("redis://unused", client=redis)
        task = ProcessingTask("tenant-a", "job-1", "version-1")

        message_id = queue.enqueue(task)
        self.assertEqual(
            json.loads(redis.messages[0][1]["task"]),
            {
                "tenant_id": "tenant-a",
                "job_id": "job-1",
                "version_id": "version-1",
                "operation": "process_document",
            },
        )
        message = queue.receive(timeout_seconds=1)

        self.assertEqual(message_id, "1-0")
        self.assertEqual(message.task, task)
        queue.acknowledge(message)
        self.assertEqual(redis.messages[0][0], message_id)
        self.assertEqual(
            redis.acknowledged,
            [("agentic-rag:processing", "agentic-rag-workers", "1-0")],
        )

    def test_retention_passes_delivery_identity_in_one_redis_call(self):
        redis = Mock()
        queue = RedisJobQueue(
            "redis://unused",
            stream="dedicated:processing",
            group="processors",
            consumer="worker-2",
            delete_after_ack=True,
            client=redis,
        )
        message = QueueMessage("1-0", ProcessingTask("tenant", "job", "version"))

        queue.acknowledge(message)

        redis.eval.assert_called_once_with(
            _ACK_AND_PRUNE, 1, "dedicated:processing", "processors", "worker-2", "1-0"
        )
        self.assertEqual(len(redis.mock_calls), 1)

    def test_reclaims_stale_pending_message(self):
        redis = FakeRedis()
        original = RedisJobQueue("redis://unused", consumer="original", client=redis)
        task = ProcessingTask("tenant-a", "job-2", "version-2")
        message_id = original.enqueue(task)
        original.receive(timeout_seconds=1)
        redis.advance_idle(60_000)

        queue = RedisJobQueue("redis://unused", consumer="replacement", client=redis)
        reclaimed = queue.reclaim_idle()

        self.assertEqual([message.message_id for message in reclaimed], [message_id])
        self.assertEqual(reclaimed[0].task, task)
        self.assertEqual(redis.pending[message_id]["consumer"], "replacement")
        self.assertEqual(redis.pending[message_id]["time_since_delivered"], 0)
        self.assertEqual(redis.pending[message_id]["times_delivered"], 2)

    def test_receive_only_claims_the_message_it_delivers(self):
        redis, message_ids = self._stale_pending_messages(3)
        receivers = [
            RedisJobQueue("redis://unused", consumer=consumer, client=redis)
            for consumer in ("replacement-a", "replacement-b")
        ]

        for index, message_id in enumerate(message_ids):
            receiver = receivers[index % len(receivers)]
            with patch.object(redis, "xreadgroup", wraps=redis.xreadgroup) as read:
                message = receiver.receive(timeout_seconds=0)
                read.assert_not_called()
            self.assertEqual(message.message_id, message_id)
            expected_consumer = f"replacement-{'a' if index % 2 == 0 else 'b'}"
            self.assertEqual(redis.claims[-1], (expected_consumer, [message_id]))
            self.assertEqual(redis.pending[message_id]["times_delivered"], 2)
            for untouched_id in message_ids[index + 1 :]:
                self.assertEqual(redis.pending[untouched_id]["consumer"], "original")
                self.assertEqual(
                    redis.pending[untouched_id]["time_since_delivered"], 60_000
                )
                self.assertEqual(redis.pending[untouched_id]["times_delivered"], 1)
            receiver.acknowledge(message)

        self.assertEqual(len(redis.claims), 3)
        self.assertEqual([entry[2] for entry in redis.acknowledged], message_ids)
        self.assertEqual(redis.pending, {})
        for receiver in receivers:
            self.assertIsNone(receiver.receive(timeout_seconds=0))

    def test_original_consumer_reclaims_after_restart_and_ack_prevents_redelivery(self):
        redis, message_ids = self._stale_pending_messages(1)
        restarted = RedisJobQueue("redis://unused", consumer="original", client=redis)

        message = restarted.receive(timeout_seconds=0)

        self.assertEqual(message.message_id, message_ids[0])
        self.assertEqual(redis.claims, [("original", message_ids)])
        self.assertEqual(redis.pending[message.message_id]["times_delivered"], 2)
        restarted.acknowledge(message)
        redis.advance_idle(60_000)
        self.assertIsNone(restarted.receive(timeout_seconds=0))
        self.assertEqual(redis.pending, {})
        self.assertEqual(len(redis.claims), 1)
        self.assertEqual(len(redis.acknowledged), 1)

    def test_recent_pending_message_waits_until_idle_threshold(self):
        redis, message_ids = self._stale_pending_messages(1, idle_ms=59_999)
        queue = RedisJobQueue("redis://unused", consumer="replacement", client=redis)

        self.assertIsNone(queue.receive(timeout_seconds=0))
        self.assertEqual(redis.claims, [])
        self.assertEqual(redis.pending[message_ids[0]]["consumer"], "original")
        redis.advance_idle(1)
        self.assertEqual(queue.receive(timeout_seconds=0).message_id, message_ids[0])

    def test_active_oldest_pending_does_not_hide_a_later_stale_message(self):
        redis, message_ids = self._stale_pending_messages(2)
        redis.pending[message_ids[0]]["time_since_delivered"] = 0
        queue = RedisJobQueue("redis://unused", consumer="replacement", client=redis)
        message = queue.receive(timeout_seconds=0)
        self.assertEqual(message.message_id, message_ids[1])
        self.assertEqual(redis.pending[message_ids[0]]["consumer"], "original")
        self.assertEqual(redis.claims, [("replacement", [message_ids[1]])])

    def test_public_reclaim_keeps_default_batch_size(self):
        redis, message_ids = self._stale_pending_messages(11)
        queue = RedisJobQueue("redis://unused", consumer="replacement", client=redis)

        reclaimed = queue.reclaim_idle()

        self.assertEqual(
            [message.message_id for message in reclaimed], message_ids[:10]
        )
        self.assertEqual(redis.claims, [("replacement", message_ids[:10])])
        self.assertEqual(redis.pending[message_ids[-1]]["consumer"], "original")
        self.assertEqual(redis.pending[message_ids[-1]]["time_since_delivered"], 60_000)

    def test_public_reclaim_respects_explicit_batch_size(self):
        redis, message_ids = self._stale_pending_messages(3)
        queue = RedisJobQueue("redis://unused", consumer="replacement", client=redis)

        reclaimed = queue.reclaim_idle(count=2)

        self.assertEqual([message.message_id for message in reclaimed], message_ids[:2])
        self.assertEqual(redis.claims, [("replacement", message_ids[:2])])
        self.assertEqual(redis.pending[message_ids[-1]]["consumer"], "original")

    def test_receive_omits_block_for_nonpositive_timeouts(self):
        for timeout in (0, -1):
            with self.subTest(timeout=timeout):
                redis = FakeRedis()
                queue = RedisJobQueue("redis://unused", client=redis)
                with patch.object(redis, "xreadgroup", wraps=redis.xreadgroup) as read:
                    self.assertIsNone(queue.receive(timeout_seconds=timeout))
                    read.assert_called_once_with(
                        "agentic-rag-workers",
                        "worker-1",
                        {"agentic-rag:processing": ">"},
                        count=1,
                    )

    def test_receive_converts_positive_timeouts_to_milliseconds(self):
        for timeout in (1, 5):
            with self.subTest(timeout=timeout):
                redis = FakeRedis()
                queue = RedisJobQueue("redis://unused", client=redis)
                with patch.object(redis, "xreadgroup", wraps=redis.xreadgroup) as read:
                    self.assertIsNone(queue.receive(timeout_seconds=timeout))
                    read.assert_called_once_with(
                        "agentic-rag-workers",
                        "worker-1",
                        {"agentic-rag:processing": ">"},
                        count=1,
                        block=timeout * 1000,
                    )

    def test_nonblocking_receive_delivers_new_message_once_after_ack(self):
        redis = FakeRedis()
        queue = RedisJobQueue("redis://unused", client=redis)
        task = ProcessingTask("tenant-a", "job-1", "version-1")
        message_id = queue.enqueue(task)

        message = queue.receive(timeout_seconds=0)

        self.assertEqual(message.message_id, message_id)
        self.assertEqual(message.task, task)
        queue.acknowledge(message)
        self.assertIsNone(queue.receive(timeout_seconds=0))
        self.assertEqual(len(redis.acknowledged), 1)

    def test_receive_reads_new_work_if_reclaim_loses_a_race(self):
        redis, _ = self._stale_pending_messages(1)
        queue = RedisJobQueue("redis://unused", client=redis)
        task = ProcessingTask("tenant-a", "job-new", "version-new")
        message_id = queue.enqueue(task)

        with patch.object(redis, "xclaim", return_value=[]) as claim:
            message = queue.receive(timeout_seconds=0)

        claim.assert_called_once()
        self.assertEqual(message.message_id, message_id)
        self.assertEqual(message.task, task)

    def _stale_pending_messages(self, count, *, idle_ms=60_000):
        """Leave delivered messages unacknowledged under the original consumer."""

        redis = FakeRedis()
        original = RedisJobQueue("redis://unused", consumer="original", client=redis)
        message_ids = []
        for index in range(count):
            task = ProcessingTask("tenant-a", f"job-{index}", f"version-{index}")
            message_ids.append(original.enqueue(task))
            self.assertEqual(
                original.receive(timeout_seconds=1).message_id, message_ids[-1]
            )
        redis.advance_idle(idle_ms)
        return redis, message_ids


if __name__ == "__main__":
    unittest.main()
