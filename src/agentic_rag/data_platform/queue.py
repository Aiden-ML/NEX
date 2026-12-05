"""Durable Redis Streams boundary for asynchronous data-processing jobs."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from typing import Any, Protocol

# Redis 7.4 runs the ownership check, ACK and delete without interleaving.
_ACK_AND_PRUNE = """
local stream = KEYS[1]
local group, consumer, message_id = ARGV[1], ARGV[2], ARGV[3]
if redis.call('EXISTS', stream) == 0 then
    return
end

local groups = redis.call('XINFO', 'GROUPS', stream)
local group_exists = false
for _, info in ipairs(groups) do
    -- In RESP2 each group's first field and value are 'name' and its name.
    if info[1] == 'name' and info[2] == group then
        group_exists = true
        break
    end
end
if not group_exists then
    return
end

local pending = redis.call('XPENDING', stream, group, message_id, message_id, 1)[1]
if not pending or pending[1] ~= message_id or pending[2] ~= consumer then
    return
end

-- Scripts do not roll back on errors. Check delete permission before ACK.
local can_prune = #groups == 1
if can_prune and not redis.acl_check_cmd('XDEL', stream, message_id) then
    return redis.error_reply('NOPERM queue history retention requires XDEL')
end
local acknowledged = redis.call('XACK', stream, group, message_id)
if acknowledged == 1 and can_prune then
    redis.call('XDEL', stream, message_id)
end
"""


@dataclass(frozen=True, slots=True)
class ProcessingTask:
    """Serializable work item claimed by one data-platform worker."""

    tenant_id: str
    job_id: str
    version_id: str
    operation: str = "process_document"


@dataclass(frozen=True, slots=True)
class QueueMessage:
    """A claimed stream message that stays pending until acknowledged."""

    message_id: str
    task: ProcessingTask


class JobQueue(Protocol):
    """Queue contract used by ingestion and the worker process."""

    def enqueue(self, task: ProcessingTask) -> str: ...

    def receive(self, timeout_seconds: int = 5) -> QueueMessage | None: ...

    def acknowledge(self, message: QueueMessage) -> None: ...


class RedisJobQueue:
    """Redis Streams queue with consumer-group delivery semantics.

    Enable delete_after_ack only for a dedicated stream with one consumer group.
    Workers sharing that group must use distinct consumer names. Redis must
    allow EVAL and its stream commands, including XDEL for a single group.
    """

    def __init__(
        self,
        url: str,
        *,
        stream: str = "agentic-rag:processing",
        group: str = "agentic-rag-workers",
        consumer: str = "worker-1",
        reclaim_idle_ms: int = 60_000,
        delete_after_ack: bool = False,
        client: Any | None = None,
    ) -> None:
        if not url.strip():
            raise ValueError("Redis URL must not be empty")
        if reclaim_idle_ms < 0:
            raise ValueError("Redis reclaim idle time must not be negative")
        if client is None:
            try:
                import redis
                from redis.backoff import NoBackoff
                from redis.retry import Retry
            except ImportError as exc:  # pragma: no cover - depends on deployment extra
                raise RuntimeError(
                    "Redis queue support requires the redis package"
                ) from exc
            client = redis.Redis.from_url(
                url,
                decode_responses=True,
                socket_connect_timeout=5,
                socket_timeout=30,
                retry=Retry(NoBackoff(), 0),
            )
        self._redis = client
        self._stream = stream
        self._group = group
        self._consumer = consumer
        self._reclaim_idle_ms = reclaim_idle_ms
        self._delete_after_ack = delete_after_ack
        self._group_ready = False

    def enqueue(self, task: ProcessingTask) -> str:
        """Append one task to the durable stream and return its message id."""

        message_id = self._redis.xadd(
            self._stream,
            {"task": json.dumps(asdict(task), separators=(",", ":"))},
        )
        return str(message_id)

    def receive(self, timeout_seconds: int = 5) -> QueueMessage | None:
        """Reclaim one stale task or read one new task.

        Nonpositive timeouts poll without blocking. Positive timeouts limit
        only the new-message read, in seconds. The default client also applies
        a 30-second socket deadline; injected clients own their network limits.
        """

        reclaimed = self.reclaim_idle(count=1)
        if reclaimed:
            return reclaimed[0]

        read_options = {}
        if timeout_seconds > 0:
            read_options["block"] = timeout_seconds * 1000
        result = self._redis.xreadgroup(
            self._group,
            self._consumer,
            {self._stream: ">"},
            count=1,
            **read_options,
        )
        if not result:
            return None
        _, messages = result[0]
        return self._decode_message(messages[0])

    def reclaim_idle(self, *, count: int = 10) -> list[QueueMessage]:
        """Claim messages left pending by a worker past the idle threshold."""

        if count <= 0:
            raise ValueError("reclaim count must be positive")
        self._ensure_group()
        pending = self._redis.xpending_range(
            self._stream,
            self._group,
            min="-",
            max="+",
            count=count,
            idle=self._reclaim_idle_ms,
        )
        message_ids = [
            item["message_id"]
            for item in pending
            if int(item.get("time_since_delivered", 0)) >= self._reclaim_idle_ms
        ]
        if not message_ids:
            return []
        claimed = self._redis.xclaim(
            self._stream,
            self._group,
            self._consumer,
            self._reclaim_idle_ms,
            message_ids,
        )
        return [self._decode_message(message) for message in claimed]

    def acknowledge(self, message: QueueMessage) -> None:
        """Acknowledge a successfully handled delivery; Redis errors propagate.

        With retention enabled, acknowledge only a delivery still owned by
        this consumer. Delete it only if ACK succeeds and this is the sole group.
        """

        if not self._delete_after_ack:
            self._redis.xack(self._stream, self._group, message.message_id)
            return
        self._redis.eval(
            _ACK_AND_PRUNE,
            1,
            self._stream,
            self._group,
            self._consumer,
            message.message_id,
        )

    def ping(self) -> bool:
        """Check the configured Redis connection for readiness probes."""

        return bool(self._redis.ping())

    def close(self) -> None:
        """Release the Redis client connection pool."""

        close = getattr(self._redis, "close", None)
        if close is not None:
            close()

    def _ensure_group(self) -> None:
        """Initialize on consumption so intake startup needs no live Redis."""
        if self._group_ready:
            return
        try:
            self._redis.xgroup_create(self._stream, self._group, id="0", mkstream=True)
        except Exception as exc:
            if "BUSYGROUP" not in str(exc):
                raise
        self._group_ready = True

    @staticmethod
    def _decode_message(message: tuple[str, dict[str, str]]) -> QueueMessage:
        message_id, fields = message
        task_data = json.loads(fields["task"])
        return QueueMessage(str(message_id), ProcessingTask(**task_data))
